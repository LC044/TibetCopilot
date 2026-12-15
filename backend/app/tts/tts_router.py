"""
多级超拟真语音合成路由器 (TTSRouter)：
- L1 (4G/5G 良好):
  1. 若配置了火山引擎豆包流式大模型 TTS -> WebSocket 二进制流式协议 (首包 <200ms)
  2. 免 Key 开箱默认 -> Edge Neural 超拟真对话真人女声 (强制 IPv4 长连接池防国内 IPv6 超时，支持「灵动少女·晓伊 / 温柔真人·晓晓 / 陕味俏皮·晓妮」秒切)
- L2 / L3 (弱网 / 无人区完全断网):
  1. 自动优先加载本地 Kokoro-multi-lang-v1.0 82M 拟真多音色离线神经语音 (zf_xiaoyi sid=48 / zf_xiaoxiao sid=47 / zf_xiaoni sid=46)，彻底淘汰生硬朗读腔 MeloTTS！
  2. 兼容 MeloTTS 与 Windows SAPI5 终极保底，确保 100% 离线发声驱动 Live2D 口型。
"""

from __future__ import annotations

import asyncio
import base64
import gzip
import io
import json
import os
import socket
import struct
import subprocess
import tempfile
import threading
import time
import uuid
import wave
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import numpy as np

VOICE_PRESET_MAP: dict[str, dict[str, Any]] = {
    "xiaoyi": {
        "label": "灵动少女·晓伊",
        "edge_voice": "zh-CN-XiaoyiNeural",
        "edge_rate": "+5%",
        "edge_pitch": "+2Hz",
        "kokoro_sid": 48,  # zf_xiaoyi
    },
    "xiaoxiao": {
        "label": "温柔真人·晓晓",
        "edge_voice": "zh-CN-XiaoxiaoNeural",
        "edge_rate": "+3%",
        "edge_pitch": "+0Hz",
        "kokoro_sid": 47,  # zf_xiaoxiao
    },
    "xiaoni": {
        "label": "西安乡党·晓妮",
        "edge_voice": "zh-CN-shaanxi-XiaoniNeural",
        "edge_rate": "+4%",
        "edge_pitch": "+0Hz",
        "kokoro_sid": 46,  # zf_xiaoni
        "kokoro_speed": 1.04,
    },
    "yunxi": {
        "label": "阳光少年·云希",
        "edge_voice": "zh-CN-YunxiNeural",
        "edge_rate": "+4%",
        "edge_pitch": "+0Hz",
        "kokoro_sid": 50,  # zm_yunxi 爽朗少年男声
        "kokoro_speed": 1.03,
    },
    "yunjian": {
        "label": "沉稳先生·云健",
        "edge_voice": "zh-CN-YunjianNeural",
        "edge_rate": "+0%",
        "edge_pitch": "-2Hz",
        "kokoro_sid": 49,  # zm_yunjian 沉稳磁性男声
        "kokoro_speed": 1.0,
    },
    "moss": {
        "label": "MOSS·550W科幻",
        "edge_voice": "zh-CN-YunyangNeural",
        "edge_rate": "-4%",
        "edge_pitch": "-8Hz",
        "kokoro_sid": 52,  # zm_yunyang 沉稳冷峻男低音
        "kokoro_speed": 0.96,
    },
}


class TTSRouter:
    def __init__(
        self,
        volc_appid: str = "",
        volc_access_token: str = "",
        volc_cluster: str = "volcano_tts",
        volc_voice_type: str = "zh_female_vv_uranus_bigtts",
        custom_remote_tts_url: str = "",
        sherpa_tts_dir: str = "",
        voice_preset: str = "xiaoyi",
    ) -> None:
        self.volc_appid = volc_appid
        self.volc_access_token = volc_access_token
        self.volc_cluster = volc_cluster
        self.volc_voice_type = volc_voice_type
        self.custom_remote_tts_url = custom_remote_tts_url
        self.sherpa_tts_dir = Path(sherpa_tts_dir) if sherpa_tts_dir else None
        self.voice_preset = voice_preset if voice_preset in VOICE_PRESET_MAP else "xiaoyi"

        self._offline_tts: Any = None
        self._is_kokoro: bool = False
        self.sherpa_tts_ready = False
        self._edge_connector: Any = None
        self._edge_loop: asyncio.AbstractEventLoop | None = None
        self._edge_cooldown_until: float = 0.0
        self._tts_lock = threading.Lock()
        self._init_sherpa_tts()

    def set_voice_preset(self, preset: str) -> dict[str, Any]:
        if preset in VOICE_PRESET_MAP:
            self.voice_preset = preset
        meta = VOICE_PRESET_MAP[self.voice_preset]
        return {
            "preset": self.voice_preset,
            "label": meta["label"],
            "edge_voice": meta["edge_voice"],
            "kokoro_sid": meta["kokoro_sid"],
            "offline_engine": "kokoro_v1" if self._is_kokoro else "sherpa_vits",
        }

    @property
    def volc_configured(self) -> bool:
        return bool(
            self.volc_appid
            and self.volc_access_token
            and not self.volc_appid.startswith("your-")
            and not self.volc_access_token.startswith("your-")
        )

    def _resolve_best_offline_dir(self) -> Path | None:
        """即使旧版 .env 指向 vits-melo-tts-zh_en，只要检测到同目录已下载更拟真的 Kokoro 模型即自动优先升级！"""
        if not self.sherpa_tts_dir:
            return None
        parent = self.sherpa_tts_dir.parent
        for candidate_name in ("kokoro-multi-lang-v1_1", "kokoro-multi-lang-v1_0"):
            cand = parent / candidate_name
            if (cand / "model.onnx").exists() and (cand / "voices.bin").exists():
                return cand
        if self.sherpa_tts_dir.exists():
            return self.sherpa_tts_dir
        return None

    def _init_sherpa_tts(self) -> None:
        target_dir = self._resolve_best_offline_dir()
        if not target_dir or not target_dir.exists():
            return
        try:
            import sherpa_onnx  # type: ignore

            model_onnx = target_dir / "model.onnx"
            tokens_txt = target_dir / "tokens.txt"
            voices_bin = target_dir / "voices.bin"
            lexicon_txt = target_dir / "lexicon.txt"

            # 1. 优先加载 Kokoro 82M 超自然多音色中英离线神经 TTS (含中文数字/日期/电话 FST 规则)
            if model_onnx.exists() and voices_bin.exists() and tokens_txt.exists():
                lex_files = [
                    str(p)
                    for p in (target_dir / "lexicon-zh.txt", target_dir / "lexicon-us-en.txt")
                    if p.exists()
                ]
                fst_files = [
                    str(p)
                    for p in (
                        target_dir / "phone-zh.fst",
                        target_dir / "date-zh.fst",
                        target_dir / "number-zh.fst",
                    )
                    if p.exists()
                ]
                cfg = sherpa_onnx.OfflineTtsConfig(
                    model=sherpa_onnx.OfflineTtsModelConfig(
                        kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(
                            model=str(model_onnx),
                            voices=str(voices_bin),
                            tokens=str(tokens_txt),
                            data_dir=str(target_dir / "espeak-ng-data"),
                            dict_dir=str(target_dir / "dict") if (target_dir / "dict").exists() else "",
                            lexicon=",".join(lex_files),
                        ),
                        num_threads=min(8, max(4, (os.cpu_count() or 8) // 2)),
                    ),
                    rule_fsts=",".join(fst_files) if fst_files else "",
                )
                self._offline_tts = sherpa_onnx.OfflineTts(cfg)
                self._is_kokoro = True
                self.sherpa_tts_ready = True
                return

            # 2. 兼容旧版 MeloTTS 中英混合离线 VITS 模型 (vits-melo-tts-zh_en)
            if model_onnx.exists() and tokens_txt.exists() and lexicon_txt.exists():
                dict_dir = target_dir / "dict"
                vits_kwargs: dict[str, Any] = {
                    "model": str(model_onnx),
                    "lexicon": str(lexicon_txt),
                    "tokens": str(tokens_txt),
                }
                if dict_dir.exists():
                    vits_kwargs["dict_dir"] = str(dict_dir)
                date_fst = target_dir / "date.fst"
                number_fst = target_dir / "number.fst"
                phone_fst = target_dir / "phone.fst"
                fsts = [str(p) for p in (phone_fst, date_fst, number_fst) if p.exists()]
                cfg = sherpa_onnx.OfflineTtsConfig(
                    model=sherpa_onnx.OfflineTtsModelConfig(
                        vits=sherpa_onnx.OfflineTtsVitsModelConfig(**vits_kwargs),
                        num_threads=4,
                    ),
                    rule_fsts=",".join(fsts) if fsts else "",
                )
                self._offline_tts = sherpa_onnx.OfflineTts(cfg)
                self._is_kokoro = False
                self.sherpa_tts_ready = True
        except Exception:
            self.sherpa_tts_ready = False

    async def synthesize_sentence_stream(
        self,
        text: str,
        network_tier: str = "L1",
        voice_override: str | None = None,
    ) -> AsyncIterator[tuple[bytes, str, str]]:
        """
        合成单句语音并以流式块产出 (audio_bytes, mime_type, provider_name)。
        支持 voice_override 在险段护航或呼叫 MOSS 场景下临时切入 MOSS 550W 科幻男低音。
        """
        clean = text.strip()
        if not clean:
            return

        active_preset = voice_override if (voice_override in VOICE_PRESET_MAP) else self.voice_preset

        if network_tier == "L1":
            if self.custom_remote_tts_url and active_preset != "moss":
                try:
                    async with httpx.AsyncClient(timeout=2.5) as client:
                        resp = await client.post(self.custom_remote_tts_url, json={"text": clean})
                        if resp.status_code == 200 and resp.content:
                            mime = resp.headers.get("content-type", "audio/wav").split(";")[0]
                            yield (resp.content, mime, "remote_4090_tts")
                            return
                except Exception:
                    pass

            if self.volc_configured and active_preset != "moss":
                got_chunk = False
                try:
                    async for chunk in self._volcano_doubao_ws_stream(clean):
                        got_chunk = True
                        yield (chunk, "audio/mpeg", "volc_doubao_bigtts")
                    if got_chunk:
                        return
                except Exception:
                    pass

            # 免 Key 默认 L1 真人对话神经语音：总耗时 >1.35s 极速熔断 + 300s 自动冷却直走本地 300ms Kokoro，彻底告别跨网超时卡顿！
            if time.monotonic() >= self._edge_cooldown_until:
                try:
                    mp3_bytes = await asyncio.wait_for(
                        self._synthesize_edge_neural(clean, preset=active_preset), timeout=1.35
                    )
                    if mp3_bytes:
                        yield (mp3_bytes, "audio/mpeg", f"edge_neural_{active_preset}")
                        return
                except Exception:
                    self._edge_cooldown_until = time.monotonic() + 300.0

        # L2 / L3 或云端降级 -> 本地 Kokoro / Sherpa 离线合成
        wav_bytes, provider = await self._synthesize_local_offline(clean, preset=active_preset)
        if wav_bytes:
            yield (wav_bytes, "audio/wav", provider)

    async def probe_edge_availability(self) -> bool:
        """开机后台无感预探测微软 Edge-TTS 链路延迟：若国内网络被限速 (>1.2s) 提前开启熔断，确保第一句对话就走 300ms 本地 Kokoro 零卡顿。"""
        if self.volc_configured:
            return True
        try:
            mp3 = await asyncio.wait_for(self._synthesize_edge_neural("好", preset=self.voice_preset), timeout=1.2)
            if mp3:
                self._edge_cooldown_until = 0.0
                return True
        except Exception:
            pass
        self._edge_cooldown_until = time.monotonic() + 300.0
        return False

    async def _get_edge_connector(self) -> Any:
        import aiohttp

        loop = asyncio.get_running_loop()
        if self._edge_connector is None or self._edge_connector.closed or self._edge_loop is not loop:
            self._edge_connector = aiohttp.TCPConnector(
                family=socket.AF_INET,
                limit=4,
                ttl_dns_cache=300,
                force_close=False,
            )
            self._edge_loop = loop
        return self._edge_connector

    async def _synthesize_edge_neural(self, text: str, preset: str | None = None) -> bytes:
        import edge_tts

        use_key = preset if (preset in VOICE_PRESET_MAP) else self.voice_preset
        meta = VOICE_PRESET_MAP.get(use_key, VOICE_PRESET_MAP["xiaoyi"])
        connector = await self._get_edge_connector()
        proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or None
        comm = edge_tts.Communicate(
            text=text,
            voice=meta["edge_voice"],
            rate=meta["edge_rate"],
            pitch=meta["edge_pitch"],
            connector=connector,
            proxy=proxy,
        )
        buf = bytearray()
        ait = comm.stream().__aiter__()
        got_first_audio = False
        while True:
            try:
                chunk = await asyncio.wait_for(ait.__anext__(), timeout=1.35 if not got_first_audio else 1.5)
            except StopAsyncIteration:
                break
            if chunk["type"] == "audio":
                got_first_audio = True
                buf.extend(chunk["data"])
        return bytes(buf)

    async def _volcano_doubao_ws_stream(self, text: str) -> AsyncIterator[bytes]:
        """
        火山引擎豆包语音合成官方 WebSocket 二进制流式协议 (wss://openspeech.bytedance.com/api/v1/tts/ws_binary)。
        """
        import websockets

        url = "wss://openspeech.bytedance.com/api/v1/tts/ws_binary"
        headers = {"Authorization": f"Bearer;{self.volc_access_token}"}
        payload = {
            "app": {
                "appid": self.volc_appid,
                "token": self.volc_access_token,
                "cluster": self.volc_cluster,
            },
            "user": {"uid": "tibet_copilot_g318"},
            "audio": {
                "voice_type": self.volc_voice_type,
                "encoding": "mp3",
                "speed_ratio": 1.03,
                "volume_ratio": 1.0,
                "pitch_ratio": 1.0,
            },
            "request": {
                "reqid": str(uuid.uuid4()),
                "text": text,
                "text_type": "plain",
                "operation": "submit",
            },
        }

        payload_gz = gzip.compress(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        header = bytearray([0x11, 0x10, 0x11, 0x00])
        frame = bytes(header) + struct.pack(">I", len(payload_gz)) + payload_gz

        async with websockets.connect(url, additional_headers=headers, open_timeout=1.8, close_timeout=1.0) as ws:
            await ws.send(frame)
            while True:
                res = await asyncio.wait_for(ws.recv(), timeout=2.5)
                if isinstance(res, str):
                    break
                header_size = res[0] & 0x0F
                msg_type = res[1] >> 4
                msg_flags = res[1] & 0x0F
                body = res[header_size * 4 :]

                if msg_type == 0x0B:
                    if msg_flags == 0:
                        continue
                    seq = struct.unpack(">i", body[:4])[0]
                    audio_size = struct.unpack(">I", body[4:8])[0]
                    audio_chunk = body[8 : 8 + audio_size]
                    if audio_chunk:
                        yield audio_chunk
                    if seq < 0:
                        break
                elif msg_type == 0x0F:
                    raise RuntimeError("Volcano TTS error frame received")
                else:
                    break

    async def _synthesize_local_offline(self, text: str, preset: str | None = None) -> tuple[bytes, str]:
        if self.sherpa_tts_ready and self._offline_tts is not None:
            wav = await asyncio.to_thread(self._run_sherpa_tts, text, preset)
            if wav:
                return (wav, "local_sherpa_onnx")

        wav = await asyncio.to_thread(self._run_windows_sapi_offline, text)
        return (wav, "local_windows_offline_tts")

    def _run_sherpa_tts(self, text: str, preset: str | None = None) -> bytes:
        use_key = preset if (preset in VOICE_PRESET_MAP) else self.voice_preset
        meta = VOICE_PRESET_MAP.get(use_key, VOICE_PRESET_MAP["xiaoyi"])
        sid = int(meta["kokoro_sid"]) if self._is_kokoro else 0
        spd = float(meta.get("kokoro_speed", 1.04))
        with self._tts_lock:
            audio = self._offline_tts.generate(text, sid=sid, speed=spd)
        samples = (np.clip(np.array(audio.samples, dtype=np.float32), -1.0, 1.0) * 32767.0).astype(np.int16)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(audio.sample_rate)
            wf.writeframes(samples.tobytes())
        return buf.getvalue()

    def _run_windows_sapi_offline(self, text: str) -> bytes:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp_path = Path(tmp.name)

        try:
            text_b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
            ps_script = (
                "Add-Type -AssemblyName System.Speech; "
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                "$zh = $s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -like 'zh-*' } | Select-Object -First 1; "
                "if ($zh) { $s.SelectVoice($zh.VoiceInfo.Name) }; "
                "$s.Rate = 1; "
                f"$t = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{text_b64}')); "
                f"$s.SetOutputToWaveFile('{str(tmp_path)}'); "
                "$s.Speak($t); "
                "$s.Dispose();"
            )
            subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                check=True,
                timeout=8,
                capture_output=True,
            )
            return tmp_path.read_bytes() if tmp_path.exists() else b""
        except Exception:
            return b""
        finally:
            tmp_path.unlink(missing_ok=True)
