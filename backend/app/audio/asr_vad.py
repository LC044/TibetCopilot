"""
车规级开源声学与主驾声纹护盾 (sherpa-onnx 2.0.4 原生 C++ 流水线)：
1. GTCRN 神经网络实时语音降噪 (gtcrn_simple.onnx)：剥离 G318 高速风噪、胎噪、2.0T 发动机轰鸣与鸣笛杂音；
2. TEN-VAD + Silero-VAD 双擎神经人声边界检测 (ten-vad.onnx / silero_vad.onnx)；
3. 3D-Speaker (ERes2Net 512维中文声纹模型) 主驾声纹锁：
   - 未录入声纹时：默认 100% 放行所有人声；
   - 录入 4 秒主驾声纹后：自动拦截原车 8155 车机放歌人声与高德导航女声播报（支持平板自带麦 + 无线领夹麦多样本质心融合）；
4. SenseVoice-Small 离线语音情绪与文字极速识别 + 原声 WAV 明信片归档。
"""

from __future__ import annotations

import asyncio
import io
import json
import re
import threading
import time
import wave
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import numpy as np


class LocalASRVADService:
    def __init__(
        self,
        model_dir: str,
        silero_vad_path: str = "",
        ten_vad_path: str = "",
        gtcrn_path: str = "",
        speaker_model_path: str = "",
        voiceprint_store_path: Path | None = None,
        mic_device_name: str = "",
        run_mode: str = "mock_g318",
    ) -> None:
        self.model_dir = Path(model_dir)
        self.silero_vad_path = Path(silero_vad_path) if silero_vad_path else None
        self.ten_vad_path = Path(ten_vad_path) if ten_vad_path else None
        self.gtcrn_path = Path(gtcrn_path) if gtcrn_path else None
        self.speaker_model_path = Path(speaker_model_path) if speaker_model_path else None
        self.voiceprint_store_path = voiceprint_store_path
        self.mic_device_name = mic_device_name
        self.run_mode = run_mode

        self._recognizer: Any = None
        self._vad_config: Any = None
        self._vad_window_size: int = 512
        self._denoiser: Any = None
        self._speaker_extractor: Any = None
        self._onnx_lock = threading.Lock()

        self._running = False
        self._task: asyncio.Task[None] | None = None

        self.on_speech_onset: Callable[[], Awaitable[None]] | None = None
        self.on_barge_in: Callable[[], Awaitable[None]] | None = None
        self.on_utterance: Callable[[str, str], Awaitable[None]] | None = None

        self.sherpa_ready = False
        self.silero_vad_ready = False
        self.ten_vad_ready = False
        self.gtcrn_ready = False
        self.speaker_verify_ready = False

        # 主驾声纹库 (支持平板自带麦 + 无线领夹麦多次叠加样本，跨麦无缝匹配)
        self._enrolled_embeddings: list[np.ndarray] = []
        self.voiceprint_enabled: bool = False
        self.voiceprint_threshold: float = 0.38
        self._last_pcm16_wav: bytes | None = None

        # AI 自身 TTS 外放回声护盾 (无需用户预录声纹，开箱自动拦截平板扬声器自回声自问自答)：
        # 1) 缓存各 TTS 音色的 3D-Speaker 512 维声纹特征；
        # 2) 记录最近 35 秒已播报的 AI 文本与预计外放活跃时间窗。
        self._tts_voice_embeddings: dict[str, list[np.ndarray]] = {}
        self._recent_tts_texts: list[tuple[float, str]] = []
        self._tts_active_until_mono: float = 0.0
        self._tts_guard_lock = threading.Lock()

        self._load_persisted_voiceprint()

    def _load_persisted_voiceprint(self) -> None:
        if not self.voiceprint_store_path or not self.voiceprint_store_path.exists():
            return
        try:
            raw = json.loads(self.voiceprint_store_path.read_text(encoding="utf-8"))
            embs = raw.get("embeddings") or []
            loaded: list[np.ndarray] = []
            for vec in embs:
                arr = np.asarray(vec, dtype=np.float32)
                norm = float(np.linalg.norm(arr))
                if arr.ndim == 1 and arr.size >= 128 and norm > 1e-6:
                    loaded.append(arr / norm)
            self._enrolled_embeddings = loaded
            self.voiceprint_enabled = bool(raw.get("enabled", bool(loaded))) and bool(loaded)
        except Exception:
            self._enrolled_embeddings = []
            self.voiceprint_enabled = False

    def _save_persisted_voiceprint(self) -> None:
        if not self.voiceprint_store_path:
            return
        try:
            self.voiceprint_store_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "enabled": self.voiceprint_enabled,
                "threshold": self.voiceprint_threshold,
                "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "embeddings": [v.tolist() for v in self._enrolled_embeddings[-5:]],
            }
            self.voiceprint_store_path.write_text(json.dumps(payload), encoding="utf-8")
        except Exception:
            pass

    def get_voiceprint_status(self) -> dict[str, Any]:
        enrolled = len(self._enrolled_embeddings) > 0
        return {
            "enrolled": enrolled,
            "enabled": bool(enrolled and self.voiceprint_enabled),
            "sample_count": len(self._enrolled_embeddings),
            "threshold": self.voiceprint_threshold,
            "engine_ready": self.speaker_verify_ready,
            "gtcrn_denoiser_ready": self.gtcrn_ready,
            "ten_vad_ready": self.ten_vad_ready,
        }

    def set_voiceprint_enabled(self, enabled: bool) -> dict[str, Any]:
        if len(self._enrolled_embeddings) == 0:
            self.voiceprint_enabled = False
        else:
            self.voiceprint_enabled = bool(enabled)
        self._save_persisted_voiceprint()
        return self.get_voiceprint_status()

    def clear_voiceprint(self) -> dict[str, Any]:
        self._enrolled_embeddings = []
        self.voiceprint_enabled = False
        if self.voiceprint_store_path and self.voiceprint_store_path.exists():
            try:
                self.voiceprint_store_path.unlink()
            except Exception:
                pass
        return self.get_voiceprint_status()

    def init_models(self) -> bool:
        """加载 GTCRN 实时降噪、TEN-VAD / Silero-VAD、3D-Speaker 声纹提取器与 SenseVoice 识别引擎。"""
        try:
            import sherpa_onnx  # type: ignore
        except Exception:
            self.sherpa_ready = False
            return False

        # 1. 加载 TEN-VAD (优先) 与 Silero-VAD
        try:
            if self.silero_vad_path and self.silero_vad_path.exists():
                s_cfg = sherpa_onnx.VadModelConfig(
                    silero_vad=sherpa_onnx.SileroVadModelConfig(
                        model=str(self.silero_vad_path),
                        threshold=0.35,
                        min_silence_duration=0.48,
                        min_speech_duration=0.18,
                        window_size=512,
                    ),
                    sample_rate=16000,
                    num_threads=2,
                )
                _ = sherpa_onnx.VoiceActivityDetector(s_cfg, buffer_size_in_seconds=20)
                self._vad_config = s_cfg
                self._vad_window_size = 512
                self.silero_vad_ready = True
        except Exception:
            self.silero_vad_ready = False

        try:
            if self.ten_vad_path and self.ten_vad_path.exists() and self.ten_vad_path.stat().st_size > 10000:
                t_cfg = sherpa_onnx.VadModelConfig(
                    ten_vad=sherpa_onnx.TenVadModelConfig(
                        model=str(self.ten_vad_path),
                        threshold=0.40,
                        min_silence_duration=0.45,
                        min_speech_duration=0.18,
                        window_size=256,
                    ),
                    sample_rate=16000,
                    num_threads=2,
                )
                _ = sherpa_onnx.VoiceActivityDetector(t_cfg, buffer_size_in_seconds=20)
                self._vad_config = t_cfg
                self._vad_window_size = 256
                self.ten_vad_ready = True
        except Exception:
            self.ten_vad_ready = False

        # 2. 加载 GTCRN 车内风噪/胎噪/发动机轰鸣神经网络降噪器
        try:
            if self.gtcrn_path and self.gtcrn_path.exists():
                d_cfg = sherpa_onnx.OfflineSpeechDenoiserConfig(
                    model=sherpa_onnx.OfflineSpeechDenoiserModelConfig(
                        gtcrn=sherpa_onnx.OfflineSpeechDenoiserGtcrnModelConfig(model=str(self.gtcrn_path)),
                        num_threads=2,
                    )
                )
                self._denoiser = sherpa_onnx.OfflineSpeechDenoiser(d_cfg)
                self.gtcrn_ready = True
        except Exception:
            self._denoiser = None
            self.gtcrn_ready = False

        # 3. 加载阿里 3D-Speaker (ERes2Net) 512 维主驾声纹提取器
        try:
            if self.speaker_model_path and self.speaker_model_path.exists():
                sp_cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                    model=str(self.speaker_model_path),
                    num_threads=2,
                )
                self._speaker_extractor = sherpa_onnx.SpeakerEmbeddingExtractor(sp_cfg)
                self.speaker_verify_ready = True
        except Exception:
            self._speaker_extractor = None
            self.speaker_verify_ready = False

        # 4. 加载 SenseVoice-Small 离线多语种情绪语音识别
        model_onnx = self.model_dir / "model.int8.onnx"
        if not model_onnx.exists():
            model_onnx = self.model_dir / "model.onnx"
        tokens_txt = self.model_dir / "tokens.txt"

        if not (model_onnx.exists() and tokens_txt.exists()):
            self.sherpa_ready = False
            return False

        try:
            self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(model_onnx),
                tokens=str(tokens_txt),
                num_threads=4,
                use_itn=True,
                language="zh",
            )
            self.sherpa_ready = True
            return True
        except Exception:
            self.sherpa_ready = False
            return False

    @staticmethod
    def _resample_to_16k(samples_f32: np.ndarray, sample_rate: int) -> np.ndarray:
        if sample_rate == 16000 or len(samples_f32) == 0:
            return samples_f32.astype(np.float32, copy=False)
        new_len = max(1, int(round(len(samples_f32) * 16000 / sample_rate)))
        return np.interp(
            np.linspace(0, len(samples_f32) - 1, new_len),
            np.arange(len(samples_f32)),
            samples_f32,
        ).astype(np.float32)

    def denoise_16k(self, samples_16k: np.ndarray) -> np.ndarray:
        """运行 GTCRN 神经网络剥离风噪/胎噪/发动机噪声。"""
        if not self.gtcrn_ready or self._denoiser is None or len(samples_16k) < 1600:
            return samples_16k
        try:
            with self._onnx_lock:
                res = self._denoiser(samples_16k.tolist(), 16000)
            arr = np.asarray(res.samples, dtype=np.float32)
            return arr if len(arr) >= 800 else samples_16k
        except Exception:
            return samples_16k

    def extract_speaker_embedding(self, samples_16k: np.ndarray) -> np.ndarray | None:
        if not self.speaker_verify_ready or self._speaker_extractor is None or len(samples_16k) < 4800:
            return None
        try:
            with self._onnx_lock:
                stream = self._speaker_extractor.create_stream()
                stream.accept_waveform(16000, samples_16k.tolist())
                stream.input_finished()
                if not self._speaker_extractor.is_ready(stream):
                    return None
                emb = np.asarray(self._speaker_extractor.compute(stream), dtype=np.float32)
            norm = float(np.linalg.norm(emb))
            return (emb / norm) if norm > 1e-6 else None
        except Exception:
            return None

    @staticmethod
    def _normalize_echo_text(text: str) -> str:
        return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", text.lower())

    def register_tts_spoken_text(self, text: str, est_duration_sec: float | None = None) -> None:
        """登记即将下发给平板外放的 AI 播报文本与预计外放时长，供回声护盾做声纹+文本双模态核对。"""
        norm = self._normalize_echo_text(text)
        if len(norm) < 2:
            return
        now = time.monotonic()
        dur = est_duration_sec if (est_duration_sec is not None and est_duration_sec > 0) else max(1.2, len(norm) * 0.24 + 0.9)
        with self._tts_guard_lock:
            base = max(self._tts_active_until_mono, now)
            self._tts_active_until_mono = min(now + 24.0, base + dur)
            self._recent_tts_texts.append((now, norm))
            cutoff = now - 40.0
            self._recent_tts_texts = [(ts, s) for ts, s in self._recent_tts_texts if ts >= cutoff][-14:]

    def clear_tts_playing_window(self) -> None:
        """当发生打断停止外放时，缩短外放活跃保护窗至 1.8 秒残响尾窗（仍保留近期文本防在途回声包）。"""
        now = time.monotonic()
        with self._tts_guard_lock:
            if self._tts_active_until_mono > now + 1.8:
                self._tts_active_until_mono = now + 1.8

    def register_tts_reference_wav(self, voice_style: str, wav_bytes: bytes) -> bool:
        """从下发的本地合成 WAV 中自动提取 AI 自身音色的 3D-Speaker 512 维声纹（每个音色最多缓存 3 条均值质心）。"""
        if not self.speaker_verify_ready or not wav_bytes:
            return False
        with self._tts_guard_lock:
            existing = self._tts_voice_embeddings.get(voice_style, [])
            if len(existing) >= 3:
                return False
        try:
            with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
                sr = wf.getframerate()
                n_frames = wf.getnframes()
                if sr <= 0 or n_frames < int(sr * 0.75):
                    return False
                pcm = wf.readframes(n_frames)
                arr = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
                if wf.getnchannels() > 1:
                    arr = arr.reshape(-1, wf.getnchannels()).mean(axis=1)
            arr16 = self._resample_to_16k(arr, sr)
            emb = self.extract_speaker_embedding(arr16)
            if emb is None:
                return False
            with self._tts_guard_lock:
                bucket = self._tts_voice_embeddings.setdefault(voice_style, [])
                if len(bucket) < 3:
                    bucket.append(emb)
            return True
        except Exception:
            return False

    def compute_tts_self_similarity(self, emb: np.ndarray | None) -> float:
        """计算当前麦克风语音声纹与 AI 自身 TTS 音色库的最大余弦相似度。"""
        if emb is None:
            return 0.0
        with self._tts_guard_lock:
            if not self._tts_voice_embeddings:
                return 0.0
            refs = [vec for bucket in self._tts_voice_embeddings.values() for vec in bucket]
        if not refs:
            return 0.0
        return round(max(float(np.dot(emb, r)) for r in refs), 3)

    def is_tts_self_echo(self, transcript: str, tts_voice_sim: float, driver_sim: float = 0.0) -> bool:
        """
        声学声纹 + 播报文本双模态 AI 自回声判定（即使未开启主驾声纹锁也 100% 拦截平板外放自问自答）：
        1. 声纹直拦：在外放活跃及尾音窗内，若麦克风音频与 AI 自身 TTS 声纹高度吻合 (>=0.54) 且未更接近已录主驾声纹，直接判定自回声；
        2. 文本+声纹联防：若转写文字与最近 28 秒 AI 刚播报的句子高度重合（长句二元组重合 >=70%，或中短句重合 >=62% 且声纹偏像 TTS / 处于外放活跃窗），判定自回声；
        3. 真人短词复述豁免：若真人回答“牦牛火锅”等 2~4 字短词（声纹不像 TTS `tts_voice_sim < 0.42`），绝不误杀！
        """
        now = time.monotonic()
        with self._tts_guard_lock:
            in_active_window = now <= (self._tts_active_until_mono + 4.5)
            recent = [s for ts, s in self._recent_tts_texts if (now - ts) <= 28.0]

        # 1) 纯声学 AI 自声纹拦截
        if in_active_window and tts_voice_sim >= 0.54:
            if not (self.voiceprint_enabled and self._enrolled_embeddings and driver_sim >= tts_voice_sim - 0.04):
                return True

        norm = self._normalize_echo_text(transcript)
        if len(norm) < 2 or not recent:
            return False

        joined = "|".join(recent)
        if len(norm) >= 2:
            u_bigrams = {norm[i : i + 2] for i in range(len(norm) - 1)}
            r_bigrams: set[str] = set()
            for s in recent:
                for i in range(max(0, len(s) - 1)):
                    r_bigrams.add(s[i : i + 2])
            overlap = (len(u_bigrams & r_bigrams) / max(1, len(u_bigrams))) if u_bigrams else 0.0
        else:
            overlap = 1.0 if norm in joined else 0.0

        # 2) 长句高重合回声 (>=7 字且 70% 二元组重合于 AI 刚说的话，兼容 Edge-TTS MP3 与离线 Kokoro)
        if len(norm) >= 7 and (norm in joined or overlap >= 0.70):
            return True

        # 3) 中短句回声 (处于外放活跃期或声纹偏像 TTS，避免误伤真人在播报结束后复述关键词)
        if len(norm) >= 5 and in_active_window and (norm in joined or overlap >= 0.75):
            return True
        if len(norm) >= 3 and tts_voice_sim >= 0.42 and (norm in joined or overlap >= 0.62):
            return True

        return False

    def verify_driver_voiceprint(self, samples_16k: np.ndarray, precomputed_emb: np.ndarray | None = None) -> tuple[bool, float]:
        """
        核验当前语音段是否为主驾本人：
        - 未录入声纹或关闭声纹锁时：100% 放行 (True, 1.0)；
        - 开启声纹锁时：计算与已录各麦克风样本及质心的最高余弦相似度 (>= 0.38 放行，否则判定为车机导航或音乐人声拦截)。
        """
        if not self.voiceprint_enabled or len(self._enrolled_embeddings) == 0:
            return (True, 1.0)
        emb = precomputed_emb if precomputed_emb is not None else self.extract_speaker_embedding(samples_16k)
        if emb is None:
            # 极短口令 (<0.4s 如“停”) 声纹帧不足时不误杀，交由 ASR 词级判断
            return (True, 1.0)

        sims = [float(np.dot(emb, ref)) for ref in self._enrolled_embeddings]
        centroid = np.mean(np.stack(self._enrolled_embeddings, axis=0), axis=0)
        c_norm = float(np.linalg.norm(centroid))
        if c_norm > 1e-6:
            sims.append(float(np.dot(emb, centroid / c_norm)))
        best_sim = max(sims)
        return (best_sim >= self.voiceprint_threshold, round(best_sim, 3))

    async def enroll_voiceprint_wav_bytes(self, wav_bytes: bytes) -> dict[str, Any]:
        """接收 4 秒主驾原声 WAV，经 GTCRN 降噪后提取 512 维 3D-Speaker 声纹入库（自动开启声纹锁）。"""
        if not self.sherpa_ready and not self.speaker_verify_ready:
            self.init_models()
        if not self.speaker_verify_ready:
            return {"ok": False, "error": "speaker_model_not_ready"}

        def _enroll() -> dict[str, Any]:
            with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
                sr = wf.getframerate()
                pcm = wf.readframes(wf.getnframes())
                arr = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
                if wf.getnchannels() > 1:
                    arr = arr.reshape(-1, wf.getnchannels()).mean(axis=1)
            arr16 = self._resample_to_16k(arr, sr)
            clean16 = self.denoise_16k(arr16)
            if not self._has_human_speech_neural(clean16):
                return {"ok": False, "error": "no_clear_speech"}
            emb = self.extract_speaker_embedding(clean16)
            if emb is None:
                return {"ok": False, "error": "audio_too_short"}

            self._enrolled_embeddings.append(emb)
            if len(self._enrolled_embeddings) > 5:
                self._enrolled_embeddings = self._enrolled_embeddings[-5:]
            self.voiceprint_enabled = True
            self._save_persisted_voiceprint()
            return {"ok": True, "voiceprint": self.get_voiceprint_status()}

        return await asyncio.to_thread(_enroll)

    @staticmethod
    def encode_f32_to_wav_bytes(samples_f32: np.ndarray, sample_rate: int = 16000) -> bytes:
        clipped = np.clip(samples_f32, -1.0, 1.0)
        pcm16 = (clipped * 32767.0).astype(np.int16)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(pcm16.tobytes())
        return buf.getvalue()

    def save_last_voice_postcard(self, voices_dir: Path, trip_day: int, altitude_m: float) -> str:
        if not self._last_pcm16_wav:
            return ""
        voices_dir.mkdir(parents=True, exist_ok=True)
        fname = f"{time.strftime('%Y%m%d_%H%M%S')}_D{int(trip_day)}_{int(round(altitude_m))}m_voice.wav"
        out_path = voices_dir / fname
        out_path.write_bytes(self._last_pcm16_wav)
        return str(out_path)

    def transcribe_samples(self, samples_f32: np.ndarray, sample_rate: int = 16000) -> tuple[str, str]:
        self._last_pcm16_wav = self.encode_f32_to_wav_bytes(samples_f32, sample_rate)
        if not self.sherpa_ready or self._recognizer is None:
            return ("", "neutral")

        with self._onnx_lock:
            stream = self._recognizer.create_stream()
            stream.accept_waveform(sample_rate, samples_f32.tolist())
            self._recognizer.decode_stream(stream)
            raw_text: str = stream.result.text.strip()

        emotion = "neutral"
        if "<|HAPPY|>" in raw_text or "<|Laughter|>" in raw_text:
            emotion = "happy"
        elif "<|SAD|>" in raw_text or "<|Sigh|>" in raw_text or "<|Yawn|>" in raw_text:
            emotion = "tired"
        clean_text = re.sub(r"<\|[^|>]+\|>", "", raw_text).strip()
        return (clean_text, emotion)

    def _has_human_speech_neural(self, arr16: np.ndarray) -> bool:
        """使用 TEN-VAD (或 Silero-VAD) 神经网络精确核验是否含人类声带语音。"""
        if not (self.ten_vad_ready or self.silero_vad_ready) or self._vad_config is None:
            return True
        try:
            import sherpa_onnx  # type: ignore

            vad = sherpa_onnx.VoiceActivityDetector(self._vad_config, buffer_size_in_seconds=20)
            win = self._vad_window_size
            for start in range(0, len(arr16), win):
                seg = arr16[start : start + win]
                if len(seg) < win:
                    seg = np.pad(seg, (0, win - len(seg)))
                vad.accept_waveform(seg.tolist())
                if vad.is_speech_detected() or not vad.empty():
                    return True
            return False
        except Exception:
            return True

    async def transcribe_wav_bytes_detailed(self, wav_bytes: bytes) -> dict[str, Any]:
        """完整四阶车规识别链：GTCRN 降噪 -> TEN-VAD 验真 -> 3D-Speaker 声纹锁防导航/音乐串音 -> SenseVoice 转写。"""
        self._last_pcm16_wav = wav_bytes
        if not self.sherpa_ready:
            self.init_models()
        if not self.sherpa_ready:
            return {"ok": False, "text": "", "emotion": "neutral", "rejected_reason": "asr_not_ready"}

        def _pipeline() -> dict[str, Any]:
            with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
                sr = wf.getframerate()
                n_frames = wf.getnframes()
                if sr <= 0 or n_frames < int(sr * 0.20):
                    return {"ok": False, "text": "", "emotion": "neutral", "rejected_reason": "too_short"}
                pcm = wf.readframes(n_frames)
                arr = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
                if wf.getnchannels() > 1:
                    arr = arr.reshape(-1, wf.getnchannels()).mean(axis=1)

            arr16 = self._resample_to_16k(arr, sr)
            # 1) GTCRN 神经网络降噪 (剥离风噪/胎噪/发动机底噪)
            clean16 = self.denoise_16k(arr16)

            # 2) TEN-VAD / Silero-VAD 神经人声校验
            if not self._has_human_speech_neural(clean16):
                return {"ok": False, "text": "", "emotion": "neutral", "rejected_reason": "non_speech_noise"}

            # 3) 提取 3D-Speaker 512 维声纹：先做主驾声纹锁核验，再计算与 AI 自身 TTS 声纹相似度
            emb = self.extract_speaker_embedding(clean16)
            passed_vp, sim = self.verify_driver_voiceprint(clean16, precomputed_emb=emb)
            if not passed_vp:
                return {
                    "ok": False,
                    "text": "",
                    "emotion": "neutral",
                    "rejected_reason": "voiceprint_mismatch",
                    "voiceprint_similarity": sim,
                }

            tts_sim = self.compute_tts_self_similarity(emb)
            if self.is_tts_self_echo("", tts_voice_sim=tts_sim, driver_sim=(sim if self.voiceprint_enabled else 0.0)):
                return {
                    "ok": False,
                    "text": "",
                    "emotion": "neutral",
                    "rejected_reason": "tts_self_echo",
                    "tts_similarity": tts_sim,
                }

            # 4) SenseVoice 离线转写 + 播报文本双模态自回声终审
            txt, emo = self.transcribe_samples(clean16, 16000)
            stripped = re.sub(r"[\s\.,!?;:。，！？；：、~～…\-—]+", "", txt)
            if not stripped:
                return {"ok": False, "text": "", "emotion": "neutral", "rejected_reason": "empty_transcript"}
            if self.is_tts_self_echo(
                stripped,
                tts_voice_sim=tts_sim,
                driver_sim=(sim if self.voiceprint_enabled else 0.0),
            ):
                return {
                    "ok": False,
                    "text": "",
                    "emotion": "neutral",
                    "rejected_reason": "tts_self_echo",
                    "tts_similarity": tts_sim,
                }
            dur_sec = len(clean16) / 16000.0
            if dur_sec < 0.70 and stripped in {"嗯", "啊", "呃", "哦", "噢", "呵", "哈", "唉"}:
                return {"ok": False, "text": "", "emotion": "neutral", "rejected_reason": "short_filler"}

            return {
                "ok": True,
                "text": txt,
                "emotion": emo,
                "voiceprint_similarity": sim,
                "tts_similarity": tts_sim,
                "denoised": self.gtcrn_ready,
            }

        return await asyncio.to_thread(_pipeline)

    async def transcribe_wav_bytes(self, wav_bytes: bytes) -> tuple[str, str]:
        res = await self.transcribe_wav_bytes_detailed(wav_bytes)
        return (res.get("text", ""), res.get("emotion", "neutral"))

    async def start_mic_listener(self) -> None:
        self.init_models()
        if self.run_mode != "real":
            return
        self._running = True
        self._task = asyncio.create_task(self._mic_loop())

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()

    async def _mic_loop(self) -> None:
        """零刻主机直插 USB 无线领夹麦循环：TEN-VAD + GTCRN 降噪 + 3D-Speaker 声纹锁 + SenseVoice。"""
        try:
            import sherpa_onnx  # type: ignore
            import sounddevice as sd  # type: ignore
        except Exception:
            return

        sample_rate = 16000
        frame_samples = self._vad_window_size
        q: asyncio.Queue[np.ndarray] = asyncio.Queue(maxsize=256)
        loop = asyncio.get_running_loop()

        vad = (
            sherpa_onnx.VoiceActivityDetector(self._vad_config, buffer_size_in_seconds=30)
            if (self.ten_vad_ready or self.silero_vad_ready) and self._vad_config is not None
            else None
        )

        def _callback(indata: np.ndarray, _frames: int, _time_info: Any, _status: Any) -> None:
            chunk = indata[:, 0].copy()
            loop.call_soon_threadsafe(lambda: q.put_nowait(chunk) if not q.full() else None)

        device = self.mic_device_name or None
        speech_buf: list[np.ndarray] = []
        speaking = False
        voice_start_ts = 0.0
        last_voice_ts = 0.0
        onset_fired = False
        barge_fired = False

        try:
            with sd.InputStream(
                samplerate=sample_rate,
                channels=1,
                dtype="float32",
                blocksize=frame_samples,
                device=device,
                callback=_callback,
            ):
                while self._running:
                    chunk = await q.get()
                    now = time.monotonic()

                    if vad is not None:
                        vad.accept_waveform(chunk.tolist())
                        is_speech = bool(vad.is_speech_detected())
                    else:
                        rms = float(np.sqrt(np.mean(np.square(chunk))))
                        is_speech = rms >= 0.018

                    if is_speech:
                        if not speaking:
                            speaking = True
                            voice_start_ts = now
                            onset_fired = False
                            barge_fired = False
                            speech_buf.clear()
                        last_voice_ts = now
                        speech_buf.append(chunk)

                        if not onset_fired:
                            onset_fired = True
                            if self.on_speech_onset:
                                await self.on_speech_onset()

                        if not barge_fired and (now - voice_start_ts) >= 0.25 and not self.voiceprint_enabled:
                            barge_fired = True
                            if self.on_barge_in:
                                await self.on_barge_in()

                    elif speaking:
                        speech_buf.append(chunk)
                        if vad is not None and not vad.empty():
                            samples = np.array(vad.front.samples, dtype=np.float32)
                            vad.pop()
                            speaking = False
                            if len(samples) >= int(sample_rate * 0.25):
                                clean = await asyncio.to_thread(self.denoise_16k, samples)
                                emb = await asyncio.to_thread(self.extract_speaker_embedding, clean)
                                passed, sim = await asyncio.to_thread(self.verify_driver_voiceprint, clean, emb)
                                tts_sim = self.compute_tts_self_similarity(emb)
                                if passed and not self.is_tts_self_echo(
                                    "", tts_sim, sim if self.voiceprint_enabled else 0.0
                                ):
                                    text, emo = await asyncio.to_thread(self.transcribe_samples, clean, sample_rate)
                                    if (
                                        text
                                        and not self.is_tts_self_echo(
                                            text, tts_sim, sim if self.voiceprint_enabled else 0.0
                                        )
                                        and self.on_utterance
                                    ):
                                        await self.on_utterance(text, emo)
                            speech_buf.clear()
                        elif (now - last_voice_ts) >= 0.58:
                            speaking = False
                            if vad is not None:
                                vad.reset()
                            if (last_voice_ts - voice_start_ts) >= 0.25 and speech_buf:
                                full_audio = np.concatenate(speech_buf)
                                clean = await asyncio.to_thread(self.denoise_16k, full_audio)
                                emb = await asyncio.to_thread(self.extract_speaker_embedding, clean)
                                passed, sim = await asyncio.to_thread(self.verify_driver_voiceprint, clean, emb)
                                tts_sim = self.compute_tts_self_similarity(emb)
                                if passed and not self.is_tts_self_echo(
                                    "", tts_sim, sim if self.voiceprint_enabled else 0.0
                                ):
                                    text, emo = await asyncio.to_thread(self.transcribe_samples, clean, sample_rate)
                                    if (
                                        text
                                        and not self.is_tts_self_echo(
                                            text, tts_sim, sim if self.voiceprint_enabled else 0.0
                                        )
                                        and self.on_utterance
                                    ):
                                        await self.on_utterance(text, emo)
                            speech_buf.clear()
        except Exception:
            return
