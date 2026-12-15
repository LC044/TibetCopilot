"""
主动防困与高原护航状态机 (ProactiveEngine)：
涵盖沉默 15 分钟破冰、连续驾驶 90 分钟疲劳提醒、G318 重要垭口/地标 3km 地理围栏讲解（自动识别怒江大桥等禁拍区）、海拔跨越 3500/4000/4500/5000m 缺氧防困预警。
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

from ..config import Settings
from ..roadbook import RoadbookRepository


class ProactiveEngine:
    def __init__(
        self,
        cfg: Settings,
        roadbook: RoadbookRepository,
        get_telemetry: Callable[[], dict[str, Any]],
        on_trigger: Callable[[str, str, bool], Awaitable[None]],
    ) -> None:
        """
        on_trigger(trigger_type, prompt_instruction, auto_capture_photo)
        """
        self.cfg = cfg
        self.roadbook = roadbook
        self.get_telemetry = get_telemetry
        self.on_trigger = on_trigger

        self.last_interaction_ts: float = time.monotonic()
        self.last_fatigue_alert_min: float = 0.0
        self.quiet_until_ts: float = 0.0
        self._crossed_altitudes: set[int] = set()
        self._triggered_milestones: set[int] = set()
        self._running = False
        self._task: asyncio.Task[None] | None = None

    def mark_user_active(self) -> None:
        self.last_interaction_ts = time.monotonic()

    def set_quiet_mode(self, minutes: int) -> None:
        if minutes <= 0:
            self.quiet_until_ts = 0.0
        else:
            self.quiet_until_ts = time.monotonic() + minutes * 60.0

    @property
    def quiet_remaining_min(self) -> int:
        rem = self.quiet_until_ts - time.monotonic()
        return max(0, int(round(rem / 60.0))) if rem > 0 else 0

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
                await self._evaluate_once()
            except Exception:
                pass
            await asyncio.sleep(10.0)

    async def _evaluate_once(self) -> None:
        tel = self.get_telemetry()
        lat, lng, alt = tel["lat"], tel["lng"], float(tel["altitude_m"])
        speed = float(tel["speed_kmh"])
        driving_min = float(tel["continuous_driving_min"])
        now = time.monotonic()
        is_quiet = now < self.quiet_until_ts

        # 冷却保护：距上次对话不足 35 秒不连续打扰
        if (now - self.last_interaction_ts) < 35.0:
            return

        ctx = self.roadbook.get_route_context(lat, lng, alt)
        nearest = ctx.get("nearest")

        # 1. G318 核心垭口/大桥/观景台 3km 地理围栏触发 (安全高危暗冰不受静默抑制)
        if nearest and nearest["id"] not in self._triggered_milestones:
            radius = float(nearest.get("geofence_radius_km") or self.cfg.geofence_radius_km)
            if nearest["direct_dist_km"] <= radius and nearest["category"] in ("pass", "viewpoint", "bridge", "tunnel"):
                is_high_risk = nearest.get("winter_ice_risk") in ("high", "extreme")
                if not is_quiet or is_high_risk:
                    self._triggered_milestones.add(nearest["id"])
                    self.roadbook.mark_milestone_visited(nearest["id"])
                    self.last_interaction_ts = now

                    # 自动识别怒江大桥/检查站等禁拍提示，绝不在禁拍区自动调用摄像头！
                    tips = nearest.get("driving_tips", "")
                    no_photo = ("禁拍" in tips) or ("严禁拍照" in tips)
                    prompt = (
                        f"【系统主动事件：进入地标围栏】车辆已到达『{nearest['name']}』附近({nearest['direct_dist_km']}km)，"
                        f"海拔{nearest['altitude_m']}米。驾驶提示：{tips}。人文背景：{nearest.get('cultural_story', '')}。"
                        "请主动跟车主招呼播报，语气自然生动并提醒冬季路况要点！"
                    )
                    await self.on_trigger("geofence", prompt, not no_photo)
                    return

        # 2. 海拔跨越 3500 / 4000 / 4500 / 5000m 缺氧防困预警
        for threshold in (3500, 4000, 4500, 5000):
            if alt >= threshold and threshold not in self._crossed_altitudes:
                self._crossed_altitudes.add(threshold)
                # 仅对当前接近该阈值(避免起点就在高处一次连报4个)播报最高那个
                if alt < threshold + 480:
                    self.last_interaction_ts = now
                    prompt = (
                        f"【系统主动事件：海拔跨越{threshold}米关口】当前实时海拔已升至{int(alt)}米！"
                        "请主动温柔提醒车主深呼吸、留意是否有轻微缺氧犯困，必要时吸两口便携氧并注意保暖。"
                    )
                    await self.on_trigger("altitude", prompt, False)
                    return

        if is_quiet or speed > 98.0:
            return

        # 3. 连续驾驶满 90 分钟疲劳预警 (夜间 20:00 后缩短至 45 分钟)
        hour = time.localtime().tm_hour
        fatigue_limit = 45.0 if (hour >= 20 or hour < 6) else self.cfg.fatigue_driving_minutes
        if (driving_min - self.last_fatigue_alert_min) >= fatigue_limit:
            self.last_fatigue_alert_min = driving_min
            self.last_interaction_ts = now
            ahead_list = ctx.get("ahead") or []
            stop_spot = ahead_list[0]["name"] if ahead_list else "前方安全观景台"
            prompt = (
                f"【系统主动事件：连续驾驶疲劳提醒】车主已连续驾驶{int(driving_min)}分钟！"
                f"请贴心劝车主在前方『{stop_spot}』或安全停车带歇10分钟活动下腿脚、喝口热水提提神。"
            )
            await self.on_trigger("fatigue", prompt, False)
            return

        # 4. 连续沉默 15 分钟主动破冰互动防犯困
        silence_min = (now - self.last_interaction_ts) / 60.0
        if speed > 15.0 and silence_min >= self.cfg.silence_trigger_minutes:
            self.last_interaction_ts = now
            prompt = (
                f"【系统主动事件：行车沉默{int(silence_min)}分钟防困破冰】车主一个人开在{ctx.get('current_section')}路上好一会儿没说话了，"
                "容易犯困！请主动挑起一个跟眼前藏地雪山/G318历史有关的有趣冷知识快问快答，逗车主开口动动脑！"
            )
            await self.on_trigger("silence_icebreak", prompt, False)

    async def trigger_demo_event(self, kind: str) -> None:
        """供桌面联调面板一键立即触发四类主动关怀体验。"""
        self.last_interaction_ts = time.monotonic()
        tel = self.get_telemetry()
        ctx = self.roadbook.get_route_context(tel["lat"], tel["lng"], tel["altitude_m"])
        ahead = (ctx.get("ahead") or [ctx.get("nearest")])[0] or {"name": "折多山垭口", "altitude_m": 4298, "driving_tips": "背阴弯道防暗冰"}

        if kind == "geofence":
            tips = ahead.get("driving_tips", "")
            no_photo = ("禁拍" in tips) or ("严禁拍照" in tips)
            await self.on_trigger(
                "geofence",
                f"【系统主动事件：进入地标围栏】前方即将抵达『{ahead['name']}』(海拔{ahead['altitude_m']}m)。"
                f"提示：{tips}。故事：{ahead.get('cultural_story', '')}。请主动播报并提醒车主！",
                not no_photo,
            )
        elif kind == "fatigue":
            await self.on_trigger(
                "fatigue",
                f"【系统主动事件：连续驾驶满90分钟】当前海拔{int(tel['altitude_m'])}米，请劝车主在前方『{ahead['name']}』附近安全区停车吸氧活动5分钟！",
                False,
            )
        else:
            await self.on_trigger(
                "silence_icebreak",
                f"【系统主动事件：防困快问快答】车主在{ctx.get('current_section')}开了一阵没说话，请主动出一个关于G318川藏南线的趣味二选一问题帮车主提神！",
                False,
            )
