"""
TibetCopilot Agent 2.0 车载边缘主控网关 (FastAPI + 全双工 WebSocket 音画/遥测/记忆协同总线)。
单端口 (:8000) 统一承载：
- 世界状态黑板 (WorldStateBlackboard) + 盘山弯道负荷感知；
- 四层跨天时空记忆库 (L0 sentence_ack 打断对齐 / L1 原味碎碎念多视角胶囊 / L2 每日编年史 / L3 共同梗库)；
- 快慢双脑协同 (System 1 鲜活旅伴人格垫词并发 + System 2 后台提炼与有网囤粮) + P0/P1/P2 注意力仲裁器；
- 编译后的零外部 CDN 副驾 MatePad Pro 10.8" OLED 暗黑防眩光 HUD。
"""

from __future__ import annotations

import asyncio
import base64
import mimetypes
from contextlib import asynccontextmanager
from typing import Any

# 修复 Windows 注册表默认将 .mjs 识别为 text/plain 导致浏览器拒绝加载 ONNX Runtime Web ES Module 的问题
mimetypes.add_type("text/javascript", ".mjs")
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("application/wasm", ".wasm")

from fastapi import FastAPI, File, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .audio import LocalASRVADService
from .blackboard import WorldStateBlackboard
from .diagnostics import build_preflight_report
from .brain import (
    AttentionGatekeeper,
    FastBrain,
    LLMRouterManager,
    PriorityTier,
    SlowBrain,
    build_instant_filler,
    classify_turn_intent,
)
from .brain.cockpit_tools import AVATAR_CATALOG, PERSONALITY_CATALOG
from .config import ROOT_DIR, settings
from .mcp_g318 import create_g318_mcp_server
from .memory import (
    CapsuleService,
    MemoryRecallEngine,
    WorkingMemory,
    ensure_agent_v2_schema,
    get_or_set_trip_day,
)
from .roadbook import RoadbookRepository
from .sensors import SIM_SCENARIOS, CameraRigService, GPSService
from .tts import TTSRouter


class ChatRequest(BaseModel):
    text: str
    capture_photo: bool = False
    camera_slots: list[str] | None = None


class SimControlRequest(BaseModel):
    scenario: str = "zheduoshan"
    speed_multiplier: float = 8.0
    forced_network_tier: str | None = None
    sync_default_day: bool = False


class AdvanceDayRequest(BaseModel):
    target_day: int | None = None
    scenario: str | None = None


class QuietModeRequest(BaseModel):
    minutes: int = 30


class ProactiveDemoRequest(BaseModel):
    kind: str = "silence_icebreak"


class CameraSnapRequest(BaseModel):
    slots: list[str] | None = None


class VoicePresetRequest(BaseModel):
    preset: str | None = None
    avatar_id: str | None = None
    personality: str | None = None
    auto_moss_hazard: bool | None = None
    preview: bool = False


class VoiceprintToggleRequest(BaseModel):
    enabled: bool


class LLMTestRequest(BaseModel):
    slot: str = "chat"
    draft_slot: dict[str, Any] | None = None
    draft_slots: dict[str, Any] | None = None


class CopilotOrchestrator:
    def __init__(self) -> None:
        if not settings.db_path.exists():
            import sys

            sys.path.insert(0, str(ROOT_DIR / "scripts"))
            from build_g318_roadbook import build_database  # type: ignore

            build_database(settings.db_path)

        initial_day = ensure_agent_v2_schema(settings.db_path, settings.trip_id)

        self.roadbook = RoadbookRepository(settings.db_path, amap_key=settings.amap_web_key)
        self.blackboard = WorldStateBlackboard(trip_id=settings.trip_id, trip_day=initial_day)
        self.working_memory = WorkingMemory(settings.db_path, settings.trip_id)
        self.capsules = CapsuleService(settings.db_path, settings.trip_id, settings.journals_dir)
        self.recall = MemoryRecallEngine(settings.db_path, settings.trip_id)

        self.gps = GPSService(
            run_mode=settings.run_mode,
            serial_port=settings.gps_serial_port,
            baudrate=settings.gps_baudrate,
            initial_day=initial_day,
        )
        self.camera_rig = CameraRigService(
            trips_dir=settings.trips_dir,
            slot_mapping=settings.parsed_camera_slots(),
            run_mode=settings.run_mode,
        )
        self.tts = TTSRouter(
            volc_appid=settings.volc_tts_appid,
            volc_access_token=settings.volc_tts_access_token,
            volc_cluster=settings.volc_tts_cluster,
            volc_voice_type=settings.volc_tts_voice_type,
            custom_remote_tts_url=settings.custom_remote_tts_url,
            sherpa_tts_dir=settings.sherpa_tts_model_dir,
            voice_preset=settings.edge_tts_voice_preset,
        )
        self.asr_vad = LocalASRVADService(
            model_dir=settings.sherpa_asr_model_dir,
            silero_vad_path=settings.silero_vad_model_path,
            ten_vad_path=settings.ten_vad_model_path,
            gtcrn_path=settings.gtcrn_denoiser_model_path,
            speaker_model_path=settings.speaker_embedding_model_path,
            voiceprint_store_path=settings.voiceprint_path,
            mic_device_name=settings.mic_device_name,
            run_mode=settings.run_mode,
        )
        self.gatekeeper = AttentionGatekeeper(
            cfg=settings,
            blackboard=self.blackboard,
            roadbook=self.roadbook,
            recall_engine=self.recall,
            on_dispatch=self._handle_proactive_dispatch,
        )
        self.llm_router = LLMRouterManager(settings)
        self.fast_brain = FastBrain(
            cfg=settings,
            roadbook=self.roadbook,
            recall_engine=self.recall,
            on_quiet_mode=self.gatekeeper.set_quiet_mode,
            on_cockpit_tool=self.handle_cockpit_tool,
            llm_router=self.llm_router,
        )
        self.slow_brain = SlowBrain(
            cfg=settings,
            blackboard=self.blackboard,
            roadbook=self.roadbook,
            working_memory=self.working_memory,
            capsule_service=self.capsules,
            recall_engine=self.recall,
            resolve_local_model=self.fast_brain.ensure_local_ollama,
            llm_router=self.llm_router,
        )

        # 挂载标准 MCP Server 实例 (支持 Open-LLM-VTuber / 外部 MCP 客户端与进程内双模复用)
        self.mcp_server = create_g318_mcp_server(self)

        # 绑定端侧语音生命周期：t=0ms 开口锁帧 + >250ms 毫秒级打断 + 说完转字
        self.asr_vad.on_speech_onset = self.handle_speech_onset
        self.asr_vad.on_barge_in = self.interrupt_speaking
        self.asr_vad.on_utterance = self._handle_mic_utterance

        self.clients: set[WebSocket] = set()
        self.copilot_status: str = "idle"
        self.active_avatar_id: str = "hiyori"
        self.companion_personality: str = "lively_cute"
        self.auto_moss_hazard: bool = False
        self._explicit_voice_set_in_turn: bool = False
        self._active_http_port: int = 8000
        self._startup_check_announced: bool = False
        self.latest_snapshot: dict[str, Any] | None = None
        self.latest_recall_badge: dict[str, Any] | None = None
        self._speak_task: asyncio.Task[None] | None = None
        self._telemetry_task: asyncio.Task[None] | None = None
        self._started: bool = False
        self._log_counter = 0

        self._sync_blackboard()

    async def startup(self) -> None:
        if self._started:
            return
        self._started = True
        if not settings.db_path.exists():
            import sys

            sys.path.insert(0, str(ROOT_DIR / "scripts"))
            from build_g318_roadbook import build_database  # type: ignore

            build_database(settings.db_path)
        ensure_agent_v2_schema(settings.db_path, settings.trip_id)

        await self.gps.start()
        await self.camera_rig.start()
        await self.fast_brain.start_network_probe(self.gps.get_network_hint)
        await self.asr_vad.start_mic_listener()
        asyncio.create_task(self.tts.probe_edge_availability())
        self._sync_blackboard()
        await self.slow_brain.start()
        await self.gatekeeper.start()
        self._telemetry_task = asyncio.create_task(self._telemetry_broadcast_loop())

    async def shutdown(self) -> None:
        if not self._started:
            return
        self._started = False
        if self._telemetry_task:
            self._telemetry_task.cancel()
        if self._speak_task:
            self._speak_task.cancel()
        await self.gatekeeper.stop()
        await self.slow_brain.stop()
        await self.asr_vad.stop()
        await self.fast_brain.stop()
        await self.camera_rig.stop()
        await self.gps.stop()

    def _sync_blackboard(self) -> dict[str, Any]:
        tel = self.gps.state.to_dict()
        route_ctx = self.roadbook.get_route_context(tel["lat"], tel["lng"], tel["altitude_m"])
        climb_30m = self.roadbook.get_altitude_climb_30m(tel["altitude_m"])
        self.blackboard.update_from_sensors(
            telemetry=tel,
            route_ctx=route_ctx,
            climb_30m=climb_30m,
            network_tier=self.fast_brain.network_tier,
            rtt_ms=self.fast_brain.last_rtt_ms,
            quiet_remaining_min=self.gatekeeper.quiet_remaining_min,
            last_user_active_mono=self.gatekeeper.last_user_active_mono,
            available_cameras=self.camera_rig.available_slots,
            prefetched_brief=self.recall.get_active_prefetch_brief(),
        )
        return route_ctx

    async def broadcast(self, payload: dict[str, Any]) -> None:
        if not self.clients:
            return
        stale: list[WebSocket] = []
        for ws in list(self.clients):
            try:
                await ws.send_json(payload)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.clients.discard(ws)

    def build_hud_state(self) -> dict[str, Any]:
        route_ctx = self._sync_blackboard()
        tel = self.gps.state.to_dict()
        return {
            "type": "telemetry_tick",
            "copilot_status": self.copilot_status,
            "network_tier": self.fast_brain.network_tier,
            "rtt_ms": self.fast_brain.last_rtt_ms,
            "quiet_remaining_min": self.gatekeeper.quiet_remaining_min,
            "avatar_id": self.active_avatar_id,
            "personality": self.companion_personality,
            "voice_preset": self.tts.voice_preset,
            "auto_moss_hazard": self.auto_moss_hazard,
            "telemetry": tel,
            "climb_30m": self.blackboard.climb_30m_m,
            "route_context": route_ctx,
            "blackboard": self.blackboard.to_hud_dict(),
            "altitude_history": self.gps.altitude_history[-45:],
            "scenarios": {k: v["title"] for k, v in SIM_SCENARIOS.items()},
            "preflight": build_preflight_report(self, port=self._active_http_port),
            "voiceprint": self.asr_vad.get_voiceprint_status(),
            "capabilities": {
                "volc_doubao_tts": self.tts.volc_configured,
                "cloud_deepseek": self.fast_brain.cloud_llm_configured,
                "cloud_vlm": self.fast_brain.cloud_vlm_configured,
                "local_ollama_qwen35": self.fast_brain.ollama_ready,
                "local_sherpa_asr": self.asr_vad.sherpa_ready,
                "local_silero_vad": self.asr_vad.silero_vad_ready,
                "local_ten_vad": self.asr_vad.ten_vad_ready,
                "local_gtcrn_denoiser": self.asr_vad.gtcrn_ready,
                "local_3dspeaker": self.asr_vad.speaker_verify_ready,
                "local_sherpa_tts": self.tts.sherpa_tts_ready,
                "live_uvc_cameras": self.camera_rig.live_uvc_slots,
            },
        }

    def build_memory_overview(self) -> dict[str, Any]:
        return {
            "trip_id": settings.trip_id,
            "trip_day": self.blackboard.trip_day,
            "chronicles": self.recall.list_chronicles(),
            "capsules": self.capsules.list_capsules(limit=12),
            "companion_memories": self.recall.list_companion_memories(),
            "prefetched_brief": self.blackboard.prefetched_brief,
        }

    async def _telemetry_broadcast_loop(self) -> None:
        while True:
            state_msg = self.build_hud_state()
            await self.broadcast(state_msg)

            self._log_counter += 1
            if self._log_counter % 10 == 0:
                tel = self.gps.state
                self.roadbook.log_telemetry(
                    tel.lat,
                    tel.lng,
                    tel.altitude_m,
                    tel.speed_kmh,
                    tel.heading_deg,
                    tel.satellites,
                    self.fast_brain.network_tier,
                )
            await asyncio.sleep(1.5)

    async def handle_speech_onset(self) -> dict[str, Any]:
        """主驾开口初帧 (t=0ms)：立即冻结多视角相机画面与此刻海拔经纬度！"""
        tel = self.gps.state
        nearest_name = self.blackboard.nearest_milestone["name"] if self.blackboard.nearest_milestone else "G318"
        latch = self.camera_rig.latch_on_speech_start(
            lat=tel.lat,
            lng=tel.lng,
            altitude_m=tel.altitude_m,
            heading_deg=tel.heading_deg,
            milestone_name=nearest_name,
        )
        return {
            "latched": True,
            "captured_at": latch.captured_at,
            "altitude_m": latch.altitude_m,
            "slots": list(latch.frames.keys()),
        }

    async def interrupt_speaking(self) -> dict[str, Any] | None:
        """毫秒级本地打断 (Barge-in)：终止当前生成协程、按 sentence_ack 截断记忆并通知平板静音。"""
        if self._speak_task and not self._speak_task.done():
            self._speak_task.cancel()
        self.asr_vad.clear_tts_playing_window()
        trunc_info = self.working_memory.interrupt_active_turn()
        self.copilot_status = "listening"
        await self.broadcast({"type": "interrupt"})
        return trunc_info

    async def _handle_mic_utterance(self, text: str, voice_emotion: str) -> None:
        if voice_emotion == "tired":
            self.blackboard.driver_mood_hint = "tired"
        prefix = "(车主声音略显疲惫) " if voice_emotion == "tired" else ""
        await self.submit_dialogue(
            f"{prefix}{text}",
            is_proactive=False,
            voice_emotion=voice_emotion,
            from_voice=True,
        )

    async def _handle_proactive_dispatch(
        self,
        trigger_type: str,
        priority: PriorityTier,
        prompt: str,
        auto_photo: bool,
    ) -> None:
        if self.copilot_status in ("thinking", "speaking") and priority != "P0":
            return
        await self.broadcast({"type": "proactive_notice", "trigger_type": trigger_type, "priority": priority})
        await self.submit_dialogue(
            prompt,
            force_photo=auto_photo,
            is_proactive=True,
            proactive_kind=trigger_type,
        )

    async def advance_trip_day(self, target_day: int | None = None, scenario: str | None = None) -> dict[str, Any]:
        """跨天结算：将当前天浓缩为《Day N 共同经历编年史》，并推进至下一天行程。"""
        old_day = self.blackboard.trip_day
        chronicle = await self.slow_brain.compile_day_chronicle(old_day, allow_llm_polish=True)

        next_day = int(target_day) if target_day is not None else (old_day + 1)
        next_day = get_or_set_trip_day(settings.db_path, settings.trip_id, new_day=next_day)
        self.gps.set_trip_day(next_day)
        if scenario and scenario in SIM_SCENARIOS:
            self.gps.set_simulation(scenario, speed_multiplier=10.0, sync_default_day=False)
            self.gps.set_trip_day(next_day)

        self._sync_blackboard()
        await self.slow_brain.compile_pending_chronicles()

        payload = {
            "type": "memory_sync",
            "overview": self.build_memory_overview(),
        }
        await self.broadcast(payload)
        await self.broadcast(self.build_hud_state())
        return {
            "ok": True,
            "settled_day": old_day,
            "new_day": next_day,
            "compiled_chronicle": chronicle,
        }

    async def _synthesize_sentence_chunks(
        self,
        sentence: str,
        voice_override: str | None = None,
    ) -> list[tuple[bytes, str, str]]:
        chunks_buffer: list[tuple[bytes, str, str]] = []
        async for audio_bytes, mime_type, tts_provider in self.tts.synthesize_sentence_stream(
            sentence,
            network_tier=self.fast_brain.network_tier,
            voice_override=voice_override,
        ):
            chunks_buffer.append((audio_bytes, mime_type, tts_provider))
        return chunks_buffer

    async def _deliver_synthesized_sentence(
        self,
        turn_uid: str,
        sentence_index: int,
        sentence: str,
        brain_provider: str,
        chunks_buffer: list[tuple[bytes, str, str]],
        voice_override: str | None = None,
        moss_takeover: bool = False,
        send_subtitle: bool = True,
    ) -> None:
        self.copilot_status = "speaking"
        effective_style = voice_override if voice_override else self.tts.voice_preset
        # 提前向回声护盾登记本次 AI 即将外放的文本与音色声纹，即便未录主驾声纹也能 100% 拦截扬声器自回声自问自答
        self.asr_vad.register_tts_spoken_text(sentence)
        for audio_bytes, mime_type, _provider in chunks_buffer:
            if mime_type == "audio/wav" and len(audio_bytes) >= 24000:
                asyncio.get_running_loop().run_in_executor(
                    None,
                    self.asr_vad.register_tts_reference_wav,
                    effective_style,
                    audio_bytes,
                )
                break

        if send_subtitle:
            await self.broadcast(
                {
                    "type": "assistant_sentence",
                    "turn_id": turn_uid,
                    "sentence_index": sentence_index,
                    "text": sentence,
                    "brain_provider": brain_provider,
                    "network_tier": self.fast_brain.network_tier,
                    "persona_stance": self.blackboard.persona_stance,
                    "voice_style": effective_style,
                    "moss_takeover": moss_takeover,
                }
            )

        total_chunks = len(chunks_buffer)
        for idx, (audio_bytes, mime_type, tts_provider) in enumerate(chunks_buffer):
            await self.broadcast(
                {
                    "type": "audio_chunk",
                    "turn_id": turn_uid,
                    "sentence_index": sentence_index,
                    "is_sentence_tail": (idx == total_chunks - 1),
                    "mime": mime_type,
                    "audio_b64": base64.b64encode(audio_bytes).decode("ascii"),
                    "tts_provider": tts_provider,
                    "voice_style": effective_style,
                    "moss_takeover": moss_takeover,
                    "text": sentence,
                }
            )
        if total_chunks == 0:
            self.working_memory.ack_sentence(turn_uid, sentence_index, sentence)

    async def _stream_sentence_to_hud(
        self,
        turn_uid: str,
        sentence_index: int,
        sentence: str,
        brain_provider: str,
        voice_override: str | None = None,
        moss_takeover: bool = False,
    ) -> None:
        chunks_buffer = await self._synthesize_sentence_chunks(sentence, voice_override=voice_override)
        await self._deliver_synthesized_sentence(
            turn_uid=turn_uid,
            sentence_index=sentence_index,
            sentence=sentence,
            brain_provider=brain_provider,
            chunks_buffer=chunks_buffer,
            voice_override=voice_override,
            moss_takeover=moss_takeover,
        )

    async def submit_dialogue(
        self,
        user_text: str,
        force_photo: bool = False,
        camera_slots: list[str] | None = None,
        is_proactive: bool = False,
        proactive_kind: str = "",
        voice_emotion: str = "neutral",
        from_voice: bool = False,
    ) -> None:
        await self.interrupt_speaking()
        if not is_proactive:
            self.gatekeeper.mark_user_active()
            await self.broadcast({"type": "user_transcript", "text": user_text})

        self._speak_task = asyncio.create_task(
            self._run_dialogue_pipeline(
                user_text=user_text,
                force_photo=force_photo,
                requested_slots=camera_slots,
                is_proactive=is_proactive,
                proactive_kind=proactive_kind,
                voice_emotion=voice_emotion,
                from_voice=from_voice,
            )
        )

    def current_prompt_state(self, force_moss: bool = False) -> dict[str, Any]:
        meta = AVATAR_CATALOG.get(self.active_avatar_id, AVATAR_CATALOG["hiyori"])
        use_moss = (
            force_moss
            or self.tts.voice_preset == "moss"
            or self.companion_personality == "moss_scifi"
            or self.active_avatar_id == "moss_core"
        )
        is_male = (not use_moss) and (
            self.tts.voice_preset in ("yunxi", "yunjian") or meta.get("gender") == "male"
        )
        return {
            "moss_mode": use_moss,
            "male_buddy_mode": is_male,
            "personality": self.companion_personality,
            "character_name": meta["name"],
        }

    async def handle_cockpit_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """执行 AI 自主调用的座舱控制工具，并立即通过 WebSocket 推送前端无触屏更新。"""
        if name == "switch_avatar_model":
            aid = str(args.get("avatar_id", "")).strip()
            if aid not in AVATAR_CATALOG:
                return {"ok": False, "error": f"unknown_avatar_id:{aid}"}
            self.active_avatar_id = aid
            meta = AVATAR_CATALOG[aid]
            if not self._explicit_voice_set_in_turn:
                self.tts.set_voice_preset(meta["recommended_voice"])
            if aid == "moss_core":
                self.companion_personality = "moss_scifi"
            elif self.companion_personality == "moss_scifi":
                self.companion_personality = "calm_veteran" if meta["gender"] == "male" else "lively_cute"

            await self.broadcast(
                {
                    "type": "cockpit_control",
                    "avatar_id": self.active_avatar_id,
                    "avatar_label": meta["name"],
                    "voice_preset": self.tts.voice_preset,
                    "personality": self.companion_personality,
                    "personality_label": PERSONALITY_CATALOG[self.companion_personality]["label"],
                    "auto_moss_hazard": self.auto_moss_hazard,
                    "gesture": "greeting",
                }
            )
            return {
                "ok": True,
                "switched_avatar": meta["name"],
                "active_voice": self.tts.voice_preset,
                "personality": PERSONALITY_CATALOG[self.companion_personality]["label"],
            }

        if name == "switch_voice_preset":
            vp = str(args.get("voice_preset", "")).strip()
            info = self.tts.set_voice_preset(vp)
            self._explicit_voice_set_in_turn = True
            if info["preset"] == "moss":
                self.companion_personality = "moss_scifi"
            await self.broadcast(
                {
                    "type": "cockpit_control",
                    "voice_preset": self.tts.voice_preset,
                    "voice_label": info["label"],
                    "personality": self.companion_personality,
                }
            )
            return {"ok": True, **info}

        if name == "switch_companion_personality":
            p = str(args.get("personality", "")).strip()
            if p in PERSONALITY_CATALOG:
                self.companion_personality = p
                if p == "moss_scifi" and not self._explicit_voice_set_in_turn:
                    self.tts.set_voice_preset("moss")
            if "auto_moss_hazard" in args and args["auto_moss_hazard"] is not None:
                self.auto_moss_hazard = bool(args["auto_moss_hazard"])
            await self.broadcast(
                {
                    "type": "cockpit_control",
                    "personality": self.companion_personality,
                    "personality_label": PERSONALITY_CATALOG[self.companion_personality]["label"],
                    "voice_preset": self.tts.voice_preset,
                    "auto_moss_hazard": self.auto_moss_hazard,
                }
            )
            return {
                "ok": True,
                "personality": self.companion_personality,
                "personality_label": PERSONALITY_CATALOG[self.companion_personality]["label"],
                "auto_moss_hazard": self.auto_moss_hazard,
            }

        if name == "trigger_avatar_gesture":
            g = "special" if str(args.get("gesture")) == "special" else "greeting"
            await self.broadcast({"type": "cockpit_control", "gesture": g})
            return {"ok": True, "gesture_played": g}

        if name == "run_system_preflight_check":
            rep = build_preflight_report(self, port=self._active_http_port)
            return {
                "ready_count": rep["ready_count"],
                "total_count": rep["total_count"],
                "all_ready": rep["all_ready"],
                "unconfigured_gaps": rep["gaps"],
                "ready_modules": [x["name"] for x in rep["items"] if x["status"] == "ready"],
            }

        return {"ok": False, "error": f"unknown_tool:{name}"}

    async def announce_startup_preflight_if_needed(self, force: bool = False) -> dict[str, Any]:
        report = build_preflight_report(self, port=self._active_http_port)
        if not force:
            if self._startup_check_announced:
                return report
            await asyncio.sleep(1.4)
            if self._startup_check_announced or not self.clients or self.copilot_status != "idle":
                return report
        self._startup_check_announced = True
        report = build_preflight_report(self, port=self._active_http_port)
        emo = "happy" if report["all_ready"] else ("calm" if self.tts.voice_preset == "moss" else "care")
        asyncio.create_task(self.speak_preview_line(report["spoken_brief"], emotion=emo))
        return report

    async def speak_preview_line(
        self,
        text: str,
        emotion: str = "happy",
        voice_override: str | None = None,
    ) -> None:
        await self.interrupt_speaking()
        turn_uid = f"preview_{int(asyncio.get_running_loop().time() * 1000)}"
        await self.broadcast(
            {
                "type": "avatar_emotion",
                "emotion": emotion,
                "brain_provider": "voice_preview",
                "network_tier": self.fast_brain.network_tier,
            }
        )
        await self._stream_sentence_to_hud(
            turn_uid,
            0,
            text,
            "voice_preview",
            voice_override=voice_override,
            moss_takeover=bool(voice_override == "moss" and self.tts.voice_preset != "moss"),
        )
        self.copilot_status = "idle"
        await self.broadcast({"type": "turn_complete", "turn_id": turn_uid})

    async def _run_dialogue_pipeline(
        self,
        user_text: str,
        force_photo: bool = False,
        requested_slots: list[str] | None = None,
        is_proactive: bool = False,
        proactive_kind: str = "",
        voice_emotion: str = "neutral",
        from_voice: bool = False,
    ) -> None:
        try:
            self.copilot_status = "thinking"
            await self.broadcast({"type": "status", "copilot_status": "thinking"})
            self._sync_blackboard()

            prior_context = self.working_memory.get_context_messages(limit_messages=24)
            intent = classify_turn_intent(user_text, self.blackboard, force_photo=force_photo or bool(requested_slots))

            # 判断当轮是否启用《流浪地球》MOSS 550W 科幻领航协议：
            self._explicit_voice_set_in_turn = False
            lower_txt = user_text.lower()
            explicit_moss = ("moss" in lower_txt) or ("550w" in lower_txt)
            hazard_moss = self.auto_moss_hazard and (
                self.blackboard.persona_stance == "focused_buddy" or self.blackboard.cognitive_load == "high"
            )
            use_moss = (
                (self.tts.voice_preset == "moss")
                or (self.companion_personality == "moss_scifi")
                or explicit_moss
                or hazard_moss
            )
            p_state = self.current_prompt_state(force_moss=(explicit_moss or hazard_moss))
            is_male_buddy = bool(p_state["male_buddy_mode"])
            turn_voice_override = "moss" if use_moss else None
            is_moss_takeover = bool(use_moss and self.tts.voice_preset != "moss")

            if not is_proactive:
                self.working_memory.append_user_turn(user_text, self.blackboard.trip_day)

            turn_uid = self.working_memory.begin_assistant_turn(self.blackboard.trip_day)

            # 1. 极速静默切换快筛拦截 (<5ms)
            if not is_proactive and (intent.is_quiet_cmd or intent.is_unquiet_cmd):
                if intent.is_quiet_cmd:
                    self.gatekeeper.set_quiet_mode(30)
                    reply = "好嘞，切到静默护航模式陪你专心开半小时，只有前方极高危暗冰长下坡我再吭声，随时喊我！"
                else:
                    self.gatekeeper.set_quiet_mode(0)
                    reply = "满血归位啦！这段路视野不错，想唠啥或者拍窗外随时招呼我~"
                await self.broadcast(
                    {
                        "type": "avatar_emotion",
                        "emotion": "calm" if intent.is_quiet_cmd else "happy",
                        "brain_provider": "local_fast_intent",
                        "network_tier": self.fast_brain.network_tier,
                    }
                )
                s_idx = self.working_memory.add_planned_sentence(turn_uid, reply)
                await self._stream_sentence_to_hud(turn_uid, s_idx, reply, "local_fast_intent")
                if not self.clients:
                    self.working_memory.ack_sentence(turn_uid, s_idx, reply)
                self.working_memory.finalize_active_turn()
                self.copilot_status = "idle"
                await self.broadcast({"type": "turn_complete", "turn_id": turn_uid})
                return

            # 2. 多视角抓拍 (支持 t=0ms 开口锁帧 + 先播自然垫词再并发跑 VLM!)
            media_items: list[dict[str, Any]] = []
            need_photo = force_photo or bool(requested_slots) or (not is_proactive and intent.need_photo)
            if need_photo:
                slots = requested_slots or intent.camera_slots or ["front"]
                nearest_name = (
                    self.blackboard.nearest_milestone["name"]
                    if self.blackboard.nearest_milestone
                    else self.blackboard.current_section
                )

                # 先取锁帧抓拍并推送到 HUD 拍立得，同时若为主驾交互则秒播一句自然口语垫词消除视觉模型等待感
                capture_coro = self.camera_rig.capture_views(
                    slots=slots,
                    lat=self.blackboard.lat,
                    lng=self.blackboard.lng,
                    altitude_m=self.blackboard.altitude_m,
                    milestone_name=nearest_name,
                    trip_day=self.blackboard.trip_day,
                    prefer_onset_latch=(not is_proactive),
                )

                if not is_proactive:
                    filler = build_instant_filler(slots, intent.is_journal, moss_mode=use_moss)
                    await self.broadcast(
                        {
                            "type": "avatar_emotion",
                            "emotion": "calm" if use_moss else "excited",
                            "brain_provider": "fast_brain_filler",
                            "network_tier": self.fast_brain.network_tier,
                        }
                    )
                    f_idx = self.working_memory.add_planned_sentence(turn_uid, filler)
                    media_items, _ = await asyncio.gather(
                        capture_coro,
                        self._stream_sentence_to_hud(
                            turn_uid,
                            f_idx,
                            filler,
                            "fast_brain_filler",
                            voice_override=turn_voice_override,
                            moss_takeover=is_moss_takeover,
                        ),
                    )
                    if not self.clients:
                        self.working_memory.ack_sentence(turn_uid, f_idx, filler)
                else:
                    media_items = await capture_coro

                if media_items:
                    primary = media_items[0]
                    self.latest_snapshot = primary
                    await self.broadcast(
                        {
                            "type": "window_snapshot",
                            "data_url": primary["data_url"],
                            "filename": primary["filename"],
                            "altitude_m": primary["altitude_m"],
                            "milestone_name": primary["milestone_name"],
                            "size_kb": primary["size_kb"],
                            "camera_slot": primary["camera_slot"],
                            "used_onset_latch": primary["used_onset_latch"],
                            "all_views": [
                                {
                                    "camera_slot": m["camera_slot"],
                                    "data_url": m["data_url"],
                                    "captured_at": m["captured_at"],
                                    "used_onset_latch": m["used_onset_latch"],
                                }
                                for m in media_items
                            ],
                        }
                    )

            # 3. L1 时空碎碎念胶囊写入或 35 秒内跨轮补充合并 (100% 保留车主原话温度)
            active_capsule_id: int | None = None
            if not is_proactive and intent.is_append_prev_capsule:
                prev_cid = self.blackboard.get_mergeable_capsule_id(window_sec=35.0)
                if prev_cid is not None:
                    merged_cap = self.capsules.append_to_capsule(
                        capsule_id=prev_cid,
                        extra_user_text=user_text,
                        extra_media=media_items,
                    )
                    if merged_cap:
                        active_capsule_id = int(merged_cap["id"])
                        self.blackboard.mark_recent_capsule(active_capsule_id)
                        await self.broadcast({"type": "capsule_created", "capsule": merged_cap, "merged": True})

            elif (not is_proactive and (intent.is_journal or media_items)) or (is_proactive and media_items):
                voice_path = ""
                if from_voice and settings.save_voice_postcards:
                    voice_path = self.asr_vad.save_last_voice_postcard(
                        settings.voices_dir, self.blackboard.trip_day, self.blackboard.altitude_m
                    )
                nearest_name = (
                    self.blackboard.nearest_milestone["name"]
                    if self.blackboard.nearest_milestone
                    else self.blackboard.current_section
                )
                src_mode = "geofence_auto" if is_proactive else "explicit_journal"
                created_cap = self.capsules.create_capsule(
                    trip_day=self.blackboard.trip_day,
                    source_mode=src_mode,
                    section_name=self.blackboard.current_section,
                    nearest_milestone=nearest_name,
                    lat=media_items[0]["lat"] if media_items else self.blackboard.lat,
                    lng=media_items[0]["lng"] if media_items else self.blackboard.lng,
                    altitude_m=media_items[0]["altitude_m"] if media_items else self.blackboard.altitude_m,
                    speed_kmh=self.blackboard.speed_kmh,
                    user_raw_text="" if is_proactive else user_text,
                    media_items=media_items,
                    voice_clip_path=voice_path,
                    voice_emotion=voice_emotion,
                )
                active_capsule_id = int(created_cap["id"])
                if not is_proactive:
                    self.blackboard.mark_recent_capsule(active_capsule_id)
                await self.broadcast({"type": "capsule_created", "capsule": created_cap, "merged": False})

            if intent.is_journal or media_items:
                self.blackboard.persona_stance = "shared_awe"

            # 4. 四层跨天时空记忆混合召回 (L1 + L2 + L3；高速云端大模型自动开启深度历史与当日足迹召回)
            rich_mem = (
                self.fast_brain.network_tier == "L1"
                and self.llm_router.resolve_cloud_endpoint("chat", "L1") is not None
            )
            memory_bundle = self.recall.recall_for_turn(
                user_text=user_text,
                current_day=self.blackboard.trip_day,
                current_alt_m=self.blackboard.altitude_m,
                current_section=self.blackboard.current_section,
                is_proactive_icebreak=("icebreak" in proactive_kind),
                rich_mode=rich_mem,
            )
            badge = memory_bundle.get("recall_badge")
            self.latest_recall_badge = badge
            await self.broadcast({"type": "memory_recall_badge", "badge": badge})

            # 5. 快脑流式生成与逐句语音推送
            async def _on_emotion(emotion: str, brain_provider: str) -> None:
                await self.broadcast(
                    {
                        "type": "avatar_emotion",
                        "emotion": emotion,
                        "brain_provider": brain_provider,
                        "network_tier": self.fast_brain.network_tier,
                    }
                )

            reply_parts: list[str] = []
            # 双阶段并发流水线：LLM 边流式吐句，TTS 单工人顺序预合成（既与前端播放完全并行实现句间 0 空窗，又避免多线程同时抢占首句 CPU）
            sentence_q: asyncio.Queue[tuple[int, str, str, str | None, bool] | None] = asyncio.Queue()

            async def _produce_sentences() -> None:
                try:
                    async for sentence, brain_provider in self.fast_brain.stream_reply(
                        user_text=user_text,
                        blackboard=self.blackboard,
                        working_context=prior_context,
                        memory_bundle=memory_bundle,
                        media_snapshots=media_items or None,
                        on_emotion=_on_emotion,
                        moss_mode=use_moss,
                        male_buddy_mode=is_male_buddy,
                        personality=self.companion_personality,
                        character_name=str(p_state["character_name"]),
                        prompt_state_getter=lambda: self.current_prompt_state(force_moss=hazard_moss),
                    ):
                        reply_parts.append(sentence)
                        s_idx = self.working_memory.add_planned_sentence(turn_uid, sentence)
                        now_moss = (
                            (self.tts.voice_preset == "moss")
                            or (self.companion_personality == "moss_scifi")
                            or hazard_moss
                        )
                        live_override = "moss" if now_moss else None
                        live_takeover = bool(now_moss and self.tts.voice_preset != "moss")
                        # 首句文字一出来 (<350ms) 先即时上屏消除视觉等待感
                        if s_idx == 0:
                            effective_style = live_override if live_override else self.tts.voice_preset
                            await self.broadcast(
                                {
                                    "type": "assistant_sentence",
                                    "turn_id": turn_uid,
                                    "sentence_index": 0,
                                    "text": sentence,
                                    "brain_provider": brain_provider,
                                    "network_tier": self.fast_brain.network_tier,
                                    "persona_stance": self.blackboard.persona_stance,
                                    "voice_style": effective_style,
                                    "moss_takeover": live_takeover,
                                }
                            )
                        await sentence_q.put((s_idx, sentence, brain_provider, live_override, live_takeover))
                finally:
                    await sentence_q.put(None)

            producer_task = asyncio.create_task(_produce_sentences())
            try:
                while True:
                    item = await sentence_q.get()
                    if item is None:
                        break
                    s_idx, sentence, brain_provider, live_override, live_takeover = item
                    chunks_buf = await self._synthesize_sentence_chunks(sentence, voice_override=live_override)
                    await self._deliver_synthesized_sentence(
                        turn_uid=turn_uid,
                        sentence_index=s_idx,
                        sentence=sentence,
                        brain_provider=brain_provider,
                        chunks_buffer=chunks_buf,
                        voice_override=live_override,
                        moss_takeover=live_takeover,
                        send_subtitle=(s_idx != 0),
                    )
                    if not self.clients:
                        self.working_memory.ack_sentence(turn_uid, s_idx, sentence)
                await producer_task
            except asyncio.CancelledError:
                producer_task.cancel()
                raise

            if active_capsule_id is not None and reply_parts:
                full_ai_text = "".join(reply_parts)
                updated_cap = self.capsules.update_capsule_reflection(
                    active_capsule_id,
                    ai_reflection=full_ai_text,
                    vlm_summary=full_ai_text if media_items else "",
                )
                if updated_cap:
                    await self.broadcast({"type": "capsule_created", "capsule": updated_cap, "merged": True})

            self.working_memory.finalize_active_turn()
            self.copilot_status = "idle"
            await self.broadcast({"type": "turn_complete", "turn_id": turn_uid})

        except asyncio.CancelledError:
            self.copilot_status = "idle"
            raise
        except Exception as exc:
            # 严守零弹窗红线：任何内部异常后台静默恢复 idle
            self.working_memory.finalize_active_turn()
            self.copilot_status = "idle"
            await self.broadcast({"type": "status", "copilot_status": "idle", "debug_note": str(exc)})


orchestrator = CopilotOrchestrator()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await orchestrator.startup()
    try:
        yield
    finally:
        await orchestrator.shutdown()


app = FastAPI(title="TibetCopilot Agent 2.0 Edge Host", version="2.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
async def get_health(request: Request) -> dict[str, Any]:
    if request.url.port:
        orchestrator._active_http_port = int(request.url.port)
    return {"ok": True, "hud": orchestrator.build_hud_state()}


@app.get("/api/diagnostics")
async def get_diagnostics(request: Request) -> dict[str, Any]:
    if request.url.port:
        orchestrator._active_http_port = int(request.url.port)
    return {"ok": True, "preflight": build_preflight_report(orchestrator, port=orchestrator._active_http_port)}


@app.get("/api/llm/config")
async def get_llm_routing_config() -> dict[str, Any]:
    return {
        "ok": True,
        **orchestrator.llm_router.to_public_dict(orchestrator.fast_brain.installed_local_models),
    }


@app.post("/api/llm/config")
async def post_llm_routing_config(request: Request) -> dict[str, Any]:
    if request.url.port:
        orchestrator._active_http_port = int(request.url.port)
    payload = await request.json()
    if isinstance(payload, dict):
        orchestrator.llm_router.update_from_payload(payload)
    await orchestrator.fast_brain.ensure_local_ollama()
    if not orchestrator.llm_router.has_any_cloud_task_configured():
        orchestrator.fast_brain.network_tier = "L1" if orchestrator.fast_brain.ollama_ready else "L3"
        orchestrator.fast_brain.last_rtt_ms = 12 if orchestrator.fast_brain.ollama_ready else 9999
    hud_state = orchestrator.build_hud_state()
    await orchestrator.broadcast(hud_state)
    return {
        "ok": True,
        **orchestrator.llm_router.to_public_dict(orchestrator.fast_brain.installed_local_models),
        "preflight": hud_state["preflight"],
    }


@app.post("/api/llm/test")
async def post_llm_test_connectivity(req: LLMTestRequest) -> dict[str, Any]:
    resolved_local = orchestrator.fast_brain._resolved_local_model or await orchestrator.fast_brain.ensure_local_ollama()
    return await orchestrator.llm_router.test_slot_connectivity(
        slot=req.slot,
        draft_slot=req.draft_slot,
        resolved_local_model=resolved_local,
        draft_slots=req.draft_slots,
    )


@app.post("/api/diagnostics/announce")
async def post_diagnostics_announce(request: Request) -> dict[str, Any]:
    if request.url.port:
        orchestrator._active_http_port = int(request.url.port)
    report = await orchestrator.announce_startup_preflight_if_needed(force=True)
    return {"ok": True, "preflight": report}


def _to_opt_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        s = str(val).strip()
        if s.startswith("%"):  # GPSLogger 未锁星时的原始占位符如 %ALT
            return None
        f = float(s)
        return f if f == f else None
    except Exception:
        return None


@app.api_route("/api/gps/push", methods=["GET", "POST"])
async def push_phone_gps(request: Request):
    """
    通用手机离线北斗/GPS 局域网直推接口：
    同时兼容 Android GPSLogger (GET/POST query)、Traccar Client (OsmAnd 协议)、鸿蒙/iOS 快捷指令 JSON 直推。
    """
    if request.url.port:
        orchestrator._active_http_port = int(request.url.port)

    merged: dict[str, Any] = dict(request.query_params)
    if request.method == "POST":
        ctype = (request.headers.get("content-type") or "").lower()
        try:
            if "application/json" in ctype:
                body = await request.json()
                if isinstance(body, dict):
                    merged.update(body)
            elif "form" in ctype:
                form = await request.form()
                merged.update(dict(form))
            else:
                raw_bytes = await request.body()
                if raw_bytes:
                    import json as _json

                    body = _json.loads(raw_bytes.decode("utf-8"))
                    if isinstance(body, dict):
                        merged.update(body)
        except Exception:
            pass

    lat = _to_opt_float(merged.get("lat") if "lat" in merged else merged.get("latitude"))
    lng = _to_opt_float(
        merged.get("lng")
        if "lng" in merged
        else (merged.get("lon") if "lon" in merged else merged.get("longitude"))
    )

    if lat is None or lng is None or not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
        return JSONResponse(
            status_code=400,
            content={"ok": False, "error": "invalid_or_missing_lat_lng"},
        )

    alt = _to_opt_float(
        merged.get("alt")
        if "alt" in merged
        else (merged.get("altitude_m") if "altitude_m" in merged else merged.get("altitude"))
    )

    speed_kmh = _to_opt_float(merged.get("speed_kmh"))
    if speed_kmh is None:
        raw_spd = _to_opt_float(merged.get("spd") if "spd" in merged else merged.get("speed"))
        if raw_spd is not None:
            unit = str(merged.get("unit") or "").lower()
            if unit == "kmh":
                speed_kmh = raw_spd
            elif unit == "knots" or ("id" in merged and "device" not in merged and "spd" not in merged):
                # Traccar Client (OsmAnd 默认协议) speed 单位为节 (knots)
                speed_kmh = raw_spd * 1.852
            else:
                # Android GPSLogger (%SPD) 与 HTML5 Geolocation 默认单位均为 m/s
                speed_kmh = raw_spd * 3.6

    hdg = _to_opt_float(
        merged.get("hdg")
        if "hdg" in merged
        else (
            merged.get("heading_deg")
            if "heading_deg" in merged
            else (merged.get("bearing") if "bearing" in merged else merged.get("dir"))
        )
    )
    sat_f = _to_opt_float(merged.get("sat") if "sat" in merged else merged.get("satellites"))
    sat = int(round(sat_f)) if sat_f is not None else None
    device_id = str(merged.get("device") or merged.get("id") or "mobile")[:24]

    # 若深峡谷中手机未报有效海拔 (alt <= 50m)，用本地 G318 离线路书最近里程碑海拔平滑兜底
    fallback_alt: float | None = None
    if alt is None or alt <= 50.0:
        rctx = orchestrator.roadbook.get_route_context(lat, lng, 0.0)
        fallback_alt = float(rctx.get("estimated_altitude_m") or 0.0)

    res = orchestrator.gps.ingest_phone_gps(
        lat=lat,
        lng=lng,
        altitude_m=alt,
        speed_kmh=speed_kmh,
        heading_deg=hdg,
        satellites=sat,
        device_id=device_id,
        fallback_altitude_m=fallback_alt,
    )
    await orchestrator.broadcast(orchestrator.build_hud_state())
    return res


@app.post("/api/speech/onset")
async def post_speech_onset() -> dict[str, Any]:
    return await orchestrator.handle_speech_onset()


@app.post("/api/chat")
async def post_chat(req: ChatRequest) -> dict[str, Any]:
    await orchestrator.submit_dialogue(
        req.text,
        force_photo=req.capture_photo,
        camera_slots=req.camera_slots,
        is_proactive=False,
    )
    return {"accepted": True}


@app.post("/api/interrupt")
async def post_interrupt() -> dict[str, Any]:
    trunc = await orchestrator.interrupt_speaking()
    return {"interrupted": True, "turn_alignment": trunc}


@app.post("/api/camera/snap")
async def post_camera_snap(req: CameraSnapRequest | None = None) -> dict[str, Any]:
    orchestrator._sync_blackboard()
    nearest_name = (
        orchestrator.blackboard.nearest_milestone["name"]
        if orchestrator.blackboard.nearest_milestone
        else "G318"
    )
    slots = (req.slots if req and req.slots else ["front"])
    views = await orchestrator.camera_rig.capture_views(
        slots=slots,
        lat=orchestrator.blackboard.lat,
        lng=orchestrator.blackboard.lng,
        altitude_m=orchestrator.blackboard.altitude_m,
        milestone_name=nearest_name,
        trip_day=orchestrator.blackboard.trip_day,
        prefer_onset_latch=True,
    )
    snap = views[0]
    orchestrator.latest_snapshot = snap
    await orchestrator.broadcast(
        {
            "type": "window_snapshot",
            "data_url": snap["data_url"],
            "filename": snap["filename"],
            "altitude_m": snap["altitude_m"],
            "milestone_name": snap["milestone_name"],
            "size_kb": snap["size_kb"],
            "camera_slot": snap["camera_slot"],
            "used_onset_latch": snap["used_onset_latch"],
            "all_views": [
                {
                    "camera_slot": m["camera_slot"],
                    "data_url": m["data_url"],
                    "captured_at": m["captured_at"],
                    "used_onset_latch": m["used_onset_latch"],
                }
                for m in views
            ],
        }
    )
    return {
        "ok": True,
        "filename": snap["filename"],
        "size_kb": snap["size_kb"],
        "data_url": snap["data_url"],
        "camera_slot": snap["camera_slot"],
        "used_onset_latch": snap["used_onset_latch"],
        "views": views,
    }


@app.post("/api/sim/control")
async def post_sim_control(req: SimControlRequest) -> dict[str, Any]:
    info = orchestrator.gps.set_simulation(
        req.scenario,
        req.speed_multiplier,
        sync_default_day=req.sync_default_day,
    )
    if req.sync_default_day:
        get_or_set_trip_day(settings.db_path, settings.trip_id, new_day=info["trip_day"])
    orchestrator.gps.set_forced_network_tier(req.forced_network_tier)
    orchestrator._sync_blackboard()
    return {"ok": True, **info, "forced_network_tier": orchestrator.gps.state.forced_network_tier}


@app.post("/api/trip/advance_day")
async def post_advance_day(req: AdvanceDayRequest) -> dict[str, Any]:
    return await orchestrator.advance_trip_day(target_day=req.target_day, scenario=req.scenario)


@app.get("/api/agent/memory")
async def get_agent_memory() -> dict[str, Any]:
    return {"ok": True, **orchestrator.build_memory_overview()}


@app.post("/api/agent/consolidate")
async def post_agent_consolidate() -> dict[str, Any]:
    stats = await orchestrator.slow_brain.consolidate_recent_dialogue(use_llm_enhancement=True)
    await orchestrator.broadcast({"type": "memory_sync", "overview": orchestrator.build_memory_overview()})
    return {"ok": True, **stats}


@app.post("/api/journal/export")
async def post_export_journal() -> dict[str, Any]:
    out_path = orchestrator.capsules.export_trip_journal_markdown()
    return {
        "ok": True,
        "path": str(out_path),
        "markdown": out_path.read_text(encoding="utf-8"),
    }


@app.post("/api/proactive/demo")
async def post_proactive_demo(req: ProactiveDemoRequest) -> dict[str, Any]:
    await orchestrator.gatekeeper.trigger_demo_event(req.kind)
    return {"ok": True, "kind": req.kind}


@app.post("/api/quiet")
async def post_quiet(req: QuietModeRequest) -> dict[str, Any]:
    orchestrator.gatekeeper.set_quiet_mode(req.minutes)
    return {"ok": True, "quiet_remaining_min": orchestrator.gatekeeper.quiet_remaining_min}


@app.post("/api/tts/voice")
async def post_tts_voice(req: VoicePresetRequest) -> dict[str, Any]:
    if req.avatar_id and req.avatar_id in AVATAR_CATALOG:
        orchestrator.active_avatar_id = req.avatar_id
    if req.personality and req.personality in PERSONALITY_CATALOG:
        orchestrator.companion_personality = req.personality
    if req.auto_moss_hazard is not None:
        orchestrator.auto_moss_hazard = bool(req.auto_moss_hazard)
    info = orchestrator.tts.set_voice_preset(req.preset or orchestrator.tts.voice_preset)
    if req.preview:
        if req.auto_moss_hazard is True and req.preset is None:
            asyncio.create_task(
                orchestrator.speak_preview_line(
                    "MOSS提示您：550W险段护航协议已激活，高危冰雪垭口与急弯路段将由MOSS自动接管。",
                    emotion="calm",
                    voice_override="moss",
                )
            )
        else:
            preview_lines = {
                "xiaoyi": "嘿嘿，换成灵动元气少女音啦，这一路去拉萨包在我身上！",
                "xiaoxiao": "哈喽，现在是温柔自然的晓晓陪你开川藏线，累了随时跟我聊聊呀。",
                "xiaoni": "哈喽老乡！咱从西安一路自驾去拉萨，有啥风景随时喊我记下来嗷！",
                "yunxi": "兄弟好嘞！副驾交给我，这一趟三一八进藏咱哥俩痛快走起！",
                "yunjian": "旅途漫长，山高路远，前方路况与沿途风物便由我为你留意。",
                "moss": "550W量子领航核心已上线。道路千万条，安全第一条；MOSS将全程监控G318海拔与暗冰态势。",
            }
            line = preview_lines.get(info["preset"], preview_lines["xiaoyi"])
            emo = "calm" if info["preset"] == "moss" else "happy"
            asyncio.create_task(orchestrator.speak_preview_line(line, emotion=emo))
    return {"ok": True, "auto_moss_hazard": orchestrator.auto_moss_hazard, **info}


@app.get("/api/memories")
async def get_memories() -> dict[str, Any]:
    return {
        "items": orchestrator.capsules.list_capsules(limit=12),
        "legacy_items": orchestrator.roadbook.list_recent_memories(12),
    }


@app.post("/api/audio/transcribe")
async def post_transcribe_wav(file: UploadFile = File(...)) -> dict[str, Any]:
    wav_bytes = await file.read()
    res = await orchestrator.asr_vad.transcribe_wav_bytes_detailed(wav_bytes)
    text = str(res.get("text") or "").strip()
    emo = str(res.get("emotion") or "neutral")
    if res.get("ok") and text:
        await orchestrator.submit_dialogue(text, is_proactive=False, voice_emotion=emo, from_voice=True)
    return res


@app.get("/api/audio/voiceprint")
async def get_voiceprint_status() -> dict[str, Any]:
    return {"ok": True, "voiceprint": orchestrator.asr_vad.get_voiceprint_status()}


@app.post("/api/audio/voiceprint/enroll")
async def post_enroll_voiceprint(file: UploadFile = File(...)) -> dict[str, Any]:
    wav_bytes = await file.read()
    res = await orchestrator.asr_vad.enroll_voiceprint_wav_bytes(wav_bytes)
    if res.get("ok"):
        await orchestrator.broadcast({"type": "voiceprint_sync", "voiceprint": res["voiceprint"]})
    return res


@app.post("/api/audio/voiceprint/toggle")
async def post_toggle_voiceprint(req: VoiceprintToggleRequest) -> dict[str, Any]:
    vp = orchestrator.asr_vad.set_voiceprint_enabled(req.enabled)
    await orchestrator.broadcast({"type": "voiceprint_sync", "voiceprint": vp})
    return {"ok": True, "voiceprint": vp}


@app.delete("/api/audio/voiceprint")
async def delete_voiceprint() -> dict[str, Any]:
    vp = orchestrator.asr_vad.clear_voiceprint()
    await orchestrator.broadcast({"type": "voiceprint_sync", "voiceprint": vp})
    return {"ok": True, "voiceprint": vp}


@app.websocket("/ws/hud")
async def ws_hud_endpoint(ws: WebSocket) -> None:
    await ws.accept()
    if ws.url.port:
        orchestrator._active_http_port = int(ws.url.port)
    orchestrator.clients.add(ws)
    try:
        await ws.send_json(orchestrator.build_hud_state())
        await ws.send_json({"type": "memory_sync", "overview": orchestrator.build_memory_overview()})
        if not orchestrator._startup_check_announced:
            asyncio.create_task(orchestrator.announce_startup_preflight_if_needed(force=False))
        if orchestrator.latest_snapshot:
            s = orchestrator.latest_snapshot
            await ws.send_json(
                {
                    "type": "window_snapshot",
                    "data_url": s["data_url"],
                    "filename": s["filename"],
                    "altitude_m": s["altitude_m"],
                    "milestone_name": s["milestone_name"],
                    "size_kb": s["size_kb"],
                    "camera_slot": s.get("camera_slot", "front"),
                    "used_onset_latch": s.get("used_onset_latch", False),
                }
            )
        while True:
            msg = await ws.receive_json()
            mtype = msg.get("type")
            if mtype == "speech_onset":
                await orchestrator.handle_speech_onset()
            elif mtype == "interrupt":
                await orchestrator.interrupt_speaking()
            elif mtype == "sentence_ack":
                orchestrator.working_memory.ack_sentence(
                    turn_uid=str(msg.get("turn_id", "")),
                    sentence_index=int(msg.get("sentence_index", 0)),
                    spoken_text=str(msg.get("spoken_text", "")),
                )
            elif mtype == "user_text":
                text = str(msg.get("text", "")).strip()
                if text:
                    await orchestrator.submit_dialogue(
                        text,
                        force_photo=bool(msg.get("capture_photo")),
                        camera_slots=msg.get("camera_slots"),
                        is_proactive=False,
                    )
            elif mtype == "ping":
                await ws.send_json({"type": "pong"})
    except WebSocketDisconnect:
        orchestrator.clients.discard(ws)
    except Exception:
        orchestrator.clients.discard(ws)


FRONTEND_DIST = ROOT_DIR / "frontend" / "dist"
if FRONTEND_DIST.exists():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets")), name="assets")
    if (FRONTEND_DIST / "lib").exists():
        app.mount("/lib", StaticFiles(directory=str(FRONTEND_DIST / "lib")), name="lib")
    if (FRONTEND_DIST / "models").exists():
        app.mount("/models", StaticFiles(directory=str(FRONTEND_DIST / "models")), name="models")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        candidate = FRONTEND_DIST / full_path
        if full_path and candidate.is_file() and candidate.name != "index.html":
            return FileResponse(str(candidate))
        return FileResponse(
            str(FRONTEND_DIST / "index.html"),
            headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
        )
