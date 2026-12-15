"""
驾驶负荷感知的注意力仲裁器 (AttentionGatekeeper)：
- 基于 WorldStateBlackboard 的 `cognitive_load` (low / medium / high) 与 `quiet_mode` 进行三级中断仲裁：
  * P0 (高危暗冰/长下坡安全保命): 穿透静默与急弯高负荷，高负荷下强制 <30 字极简口令；
  * P1 (海拔跃升缺氧/连续驾驶疲劳关怀): 遇到急弯高负荷自动挂起进入待播池，俟出弯回落至平稳窗口再温和切入；
  * P2 (景观共鸣/跨天共同记忆接梗破冰): 静默与高负荷下完全抑制，且具备未回应指数退避 (15m -> 30m -> 60m)，绝不喋喋不休。
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

from ..blackboard import WorldStateBlackboard
from ..config import Settings
from ..memory import MemoryRecallEngine
from ..roadbook import RoadbookRepository

PriorityTier = Literal["P0", "P1", "P2"]


@dataclass
class ProactiveCandidate:
    priority: PriorityTier
    trigger_type: str
    prompt: str
    auto_photo: bool = False
    created_mono: float = 0.0


class AttentionGatekeeper:
    def __init__(
        self,
        cfg: Settings,
        blackboard: WorldStateBlackboard,
        roadbook: RoadbookRepository,
        recall_engine: MemoryRecallEngine,
        on_dispatch: Callable[[str, PriorityTier, str, bool], Awaitable[None]],
    ) -> None:
        self.cfg = cfg
        self.blackboard = blackboard
        self.roadbook = roadbook
        self.recall_engine = recall_engine
        self.on_dispatch = on_dispatch

        self.last_user_active_mono: float = time.monotonic()
        self.last_proactive_mono: float = 0.0
        self.awaiting_user_reply_since: float = 0.0
        self.unanswered_p2_streak: int = 0

        self.last_fatigue_alert_min: float = 0.0
        self.quiet_until_mono: float = 0.0
        self._crossed_altitudes: set[int] = set()
        self._triggered_milestones: set[int] = set()
        self._pending_p1: ProactiveCandidate | None = None

        self._running = False
        self._task: asyncio.Task[None] | None = None

    def mark_user_active(self, now_mono: float | None = None) -> None:
        mono = now_mono if now_mono is not None else time.monotonic()
        self.last_user_active_mono = mono
        # 车主主动开口或回应，立即重置 P2 未回应指数退避计数！
        self.awaiting_user_reply_since = 0.0
        self.unanswered_p2_streak = 0

    def set_quiet_mode(self, minutes: int, now_mono: float | None = None) -> None:
        mono = now_mono if now_mono is not None else time.monotonic()
        if minutes <= 0:
            self.quiet_until_mono = 0.0
        else:
            self.quiet_until_mono = mono + minutes * 60.0

    @property
    def quiet_remaining_min(self) -> int:
        rem = self.quiet_until_mono - time.monotonic()
        return max(0, int(round(rem / 60.0))) if rem > 0 else 0

    @property
    def current_p2_cooldown_minutes(self) -> float:
        """未回应指数退避：15m -> 30m -> 60m (最高 60m)。"""
        factor = min(4, 2 ** self.unanswered_p2_streak)
        return float(self.cfg.silence_trigger_minutes) * factor

    async def start(self) -> None:
        self._running = True
        self._task = asyncio.create_task(self._watch_loop())

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()

    async def _watch_loop(self) -> None:
        await asyncio.sleep(5.0)
        while self._running:
            try:
                await self.evaluate_once()
            except Exception:
                pass
            await asyncio.sleep(10.0)

    async def evaluate_once(self, now_mono: float | None = None) -> ProactiveCandidate | None:
        mono = now_mono if now_mono is not None else time.monotonic()
        is_quiet = mono < self.quiet_until_mono
        load = self.blackboard.cognitive_load

        # 检查上一次 P2 主动搭话是否满 45 秒未获车主回应 -> 计入退避连击
        if self.awaiting_user_reply_since > 0 and (mono - self.awaiting_user_reply_since) >= 45.0:
            self.unanswered_p2_streak = min(3, self.unanswered_p2_streak + 1)
            self.awaiting_user_reply_since = 0.0

        # 基础防刷屏间隔 30 秒（P0 高危安全预警除外）
        recent_gap = mono - max(self.last_user_active_mono, self.last_proactive_mono)

        nearest = self.blackboard.nearest_milestone

        # ==================== 1. P0 / P2 地理围栏评估 ====================
        if nearest and nearest["id"] not in self._triggered_milestones:
            radius = float(nearest.get("geofence_radius_km") or self.cfg.geofence_radius_km)
            if float(nearest["direct_dist_km"]) <= radius and nearest["category"] in ("pass", "viewpoint", "bridge", "tunnel"):
                is_p0_danger = nearest.get("winter_ice_risk") in ("high", "extreme")
                tips = nearest.get("driving_tips", "")
                no_photo = ("禁拍" in tips) or ("严禁拍照" in tips)

                if is_p0_danger:
                    # P0 安全保命：穿透静默与急弯高负荷！若正在劈弯高负荷，强制 25 字极简领航口令且不分神拍照
                    self._triggered_milestones.add(nearest["id"])
                    self.roadbook.mark_milestone_visited(nearest["id"])
                    concise_rule = (
                        "车主正在连续急弯高负荷驾驶，请用25字以内极简一句话提醒切雪地模式或低挡控速防暗冰，禁止展开讲故事！"
                        if load == "high"
                        else "请用2句干脆靠谱的旅伴口语提醒前方冬季暗冰与长下坡控速要点！"
                    )
                    cand = ProactiveCandidate(
                        priority="P0",
                        trigger_type="geofence_p0_safety",
                        prompt=(
                            f"【P0高危路况预警】已进入『{nearest['name']}』({nearest['direct_dist_km']}km，海拔{nearest['altitude_m']}m)。"
                            f"驾驶要点：{tips}。{concise_rule}"
                        ),
                        auto_photo=(not no_photo) and (load != "high"),
                        created_mono=mono,
                    )
                    await self._dispatch(cand, mono)
                    return cand

                # 普通观景台属 P2：仅在非静默、低/中负荷且冷却满足时触发
                if not is_quiet and load == "low" and recent_gap >= 35.0:
                    self._triggered_milestones.add(nearest["id"])
                    self.roadbook.mark_milestone_visited(nearest["id"])
                    cand = ProactiveCandidate(
                        priority="P2",
                        trigger_type="geofence_p2_scenic",
                        prompt=(
                            f"【P2风景共鸣打卡】抵达『{nearest['name']}』附近(海拔{nearest['altitude_m']}m)。"
                            f"看点：{nearest.get('photo_spot_hint') or nearest.get('cultural_story', '')}。"
                            "已自动定格窗外照片，请像鲜活旅伴一样感叹两句眼前风光，别背百科词条！"
                        ),
                        auto_photo=not no_photo,
                        created_mono=mono,
                    )
                    await self._dispatch(cand, mono, track_unanswered=True)
                    return cand

        if recent_gap < 30.0:
            return None

        # ==================== 2. P1 待播池释放（刚驶出急弯回到平稳路面） ====================
        if self._pending_p1 is not None and load != "high" and not is_quiet:
            cand = self._pending_p1
            self._pending_p1 = None
            await self._dispatch(cand, mono)
            return cand

        # ==================== 3. P1 海拔跨越与快速爬升关怀 ====================
        alt = float(self.blackboard.altitude_m)
        for threshold in (3500, 4000, 4500, 5000):
            if alt >= threshold and threshold not in self._crossed_altitudes:
                self._crossed_altitudes.add(threshold)
                if alt < threshold + 480:
                    cand = ProactiveCandidate(
                        priority="P1",
                        trigger_type="altitude_p1_care",
                        prompt=(
                            f"【P1高海拔关怀】实时海拔已跨过{threshold}米（当前{int(alt)}m，近30分钟爬升+{int(self.blackboard.climb_30m_m)}m）。"
                            "请结合车主之前的身体记忆基线，贴心提醒放慢呼吸节奏、留意是否头胀犯困。"
                        ),
                        auto_photo=False,
                        created_mono=mono,
                    )
                    if load == "high" or is_quiet:
                        self._pending_p1 = cand
                        return None
                    await self._dispatch(cand, mono)
                    return cand

        # ==================== 4. P1 连续驾驶疲劳劝休 ====================
        driving_min = float(self.blackboard.continuous_driving_min)
        fatigue_limit = 45.0 if self.blackboard.is_night_driving else float(self.cfg.fatigue_driving_minutes)
        if (driving_min - self.last_fatigue_alert_min) >= fatigue_limit:
            self.last_fatigue_alert_min = driving_min
            ahead_spot = self.blackboard.ahead_milestones[0]["name"] if self.blackboard.ahead_milestones else "前方安全观景台"
            cand = ProactiveCandidate(
                priority="P1",
                trigger_type="fatigue_p1_rest",
                prompt=(
                    f"【P1疲劳护航】车主已连续开了{int(driving_min)}分钟！"
                    f"请像老朋友一样劝他在前面『{ahead_spot}』或安全港湾停5分钟伸个懒腰、喝口热水吸两口氧。"
                ),
                auto_photo=False,
                created_mono=mono,
            )
            if load == "high":
                self._pending_p1 = cand
                return None
            if not is_quiet or driving_min >= fatigue_limit * 1.5:
                await self._dispatch(cand, mono)
                return cand

        # ==================== 5. P2 沉默破冰（结合跨天记忆/共同梗 + 指数退避） ====================
        if is_quiet or load != "low":
            return None

        effective_silence_min = (mono - max(self.last_user_active_mono, self.last_proactive_mono)) / 60.0
        if self.blackboard.speed_kmh > 15.0 and effective_silence_min >= self.current_p2_cooldown_minutes:
            recall = self.recall_engine.recall_for_turn(
                user_text="",
                current_day=self.blackboard.trip_day,
                current_alt_m=alt,
                current_section=self.blackboard.current_section,
                is_proactive_icebreak=True,
            )
            jokes = recall.get("inside_jokes") or []
            hook_hint = (
                f"可以顺嘴调侃一下咱们的共同梗（{jokes[0]['content']}）或前两天的经历，"
                if jokes or recall.get("past_chronicles_count", 0) > 0
                else ""
            )
            cand = ProactiveCandidate(
                priority="P2",
                trigger_type="silence_p2_icebreak",
                prompt=(
                    f"【P2旅伴沉默破冰】车主在{self.blackboard.current_section}平直路段闷头开了{int(effective_silence_min)}分钟没说话。"
                    f"{hook_hint}抛一个跟眼前路段有关的猎奇小故事或轻松二选一互动逗他聊两句防犯困！"
                ),
                auto_photo=False,
                created_mono=mono,
            )
            await self._dispatch(cand, mono, track_unanswered=True)
            return cand

        return None

    async def _dispatch(self, cand: ProactiveCandidate, now_mono: float, track_unanswered: bool = False) -> None:
        self.last_proactive_mono = now_mono
        if track_unanswered:
            self.awaiting_user_reply_since = now_mono
        await self.on_dispatch(cand.trigger_type, cand.priority, cand.prompt, cand.auto_photo)

    async def trigger_demo_event(self, kind: str) -> None:
        """供桌面仿真台一键体验 P0 险段预警 / P1 疲劳关怀 / P2 共同记忆接梗破冰。"""
        mono = time.monotonic()
        ahead = (
            self.blackboard.ahead_milestones[0]
            if self.blackboard.ahead_milestones
            else (self.blackboard.nearest_milestone or {"name": "折多山垭口", "altitude_m": 4298, "driving_tips": "背阴弯道防暗冰"})
        )
        if kind == "geofence":
            tips = ahead.get("driving_tips", "")
            no_photo = ("禁拍" in tips) or ("严禁拍照" in tips)
            await self._dispatch(
                ProactiveCandidate(
                    priority="P0",
                    trigger_type="geofence_p0_safety",
                    prompt=(
                        f"【P0地标围栏预警】前方即将抵达『{ahead['name']}』(海拔{ahead['altitude_m']}m)。"
                        f"驾驶要点：{tips}。故事：{ahead.get('cultural_story', '')}。请主动提醒车主！"
                    ),
                    auto_photo=not no_photo,
                    created_mono=mono,
                ),
                mono,
            )
        elif kind == "fatigue":
            await self._dispatch(
                ProactiveCandidate(
                    priority="P1",
                    trigger_type="fatigue_p1_rest",
                    prompt=(
                        f"【P1连续驾驶满90分钟】当前海拔{int(self.blackboard.altitude_m)}米，请劝车主在前方『{ahead['name']}』安全区停车吸氧活动5分钟！"
                    ),
                    auto_photo=False,
                    created_mono=mono,
                ),
                mono,
            )
        else:
            await self._dispatch(
                ProactiveCandidate(
                    priority="P2",
                    trigger_type="silence_p2_icebreak",
                    prompt=(
                        f"【P2旅伴接梗破冰】车主在{self.blackboard.current_section}开了一阵没说话，请结合你们之前的共同旅途记忆或专属梗，抛个有趣的G318二选一互动帮他提神！"
                    ),
                    auto_photo=False,
                    created_mono=mono,
                ),
                mono,
                track_unanswered=True,
            )
