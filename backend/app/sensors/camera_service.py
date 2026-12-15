"""
车窗 UVC 广角摄像头低功耗环形缓冲抽帧 + GPS 海拔 EXIF 原图归档 + 720p 轻量推理压缩。
当桌面未接摄像头时，自动生成带实时海拔与地标戳记的高原雪山仿真风景帧，确保全链路随时可测。
"""

from __future__ import annotations

import asyncio
import base64
import io
import re
import time
from fractions import Fraction
from pathlib import Path
from typing import Any

import piexif
from PIL import Image, ImageDraw


def _to_deg_rational(value: float) -> tuple[tuple[int, int], tuple[int, int], tuple[int, int]]:
    abs_val = abs(value)
    deg = int(abs_val)
    min_float = (abs_val - deg) * 60.0
    minute = int(min_float)
    sec_float = (min_float - minute) * 60.0
    sec_frac = Fraction(sec_float).limit_denominator(10000)
    return ((deg, 1), (minute, 1), (sec_frac.numerator, sec_frac.denominator))


def build_gps_exif_bytes(lat: float, lng: float, altitude_m: float) -> bytes:
    gps_ifd: dict[int, Any] = {
        piexif.GPSIFD.GPSVersionID: (2, 0, 0, 0),
        piexif.GPSIFD.GPSLatitudeRef: b"N" if lat >= 0 else b"S",
        piexif.GPSIFD.GPSLatitude: _to_deg_rational(lat),
        piexif.GPSIFD.GPSLongitudeRef: b"E" if lng >= 0 else b"W",
        piexif.GPSIFD.GPSLongitude: _to_deg_rational(lng),
        piexif.GPSIFD.GPSAltitudeRef: 0 if altitude_m >= 0 else 1,
        piexif.GPSIFD.GPSAltitude: (max(0, int(round(abs(altitude_m) * 10))), 10),
    }
    exif_dict = {"0th": {}, "Exif": {}, "GPS": gps_ifd, "1st": {}, "thumbnail": None}
    return piexif.dump(exif_dict)


class WindowCameraService:
    def __init__(self, trips_dir: Path, device_index: int = 0, run_mode: str = "mock_g318") -> None:
        self.trips_dir = trips_dir
        self.device_index = device_index
        self.run_mode = run_mode
        self._latest_pil: Image.Image | None = None
        self._running = False
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if self.run_mode == "real":
            self._running = True
            self._task = asyncio.create_task(self._uvc_ring_buffer_loop())

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()

    async def _uvc_ring_buffer_loop(self) -> None:
        """实车模式：每秒读取 1 帧保留最新画面，不做编码，CPU 占用 < 1%。"""
        try:
            import cv2  # type: ignore

            cap = await asyncio.to_thread(cv2.VideoCapture, self.device_index)
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
            while self._running:
                ok, frame = await asyncio.to_thread(cap.read)
                if ok and frame is not None:
                    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                    self._latest_pil = Image.fromarray(rgb)
                await asyncio.sleep(1.0)
            cap.release()
        except Exception:
            self._latest_pil = None

    def _render_mock_plateau_view(self, milestone_name: str, altitude_m: float, lat: float, lng: float) -> Image.Image:
        """桌面无摄像头时的川藏南线雪山公路仿真风景卡片。"""
        w, h = 1280, 720
        img = Image.new("RGB", (w, h), (16, 28, 52))
        draw = ImageDraw.Draw(img)

        # 渐变高原深蓝天空
        for y in range(0, 440, 4):
            c = (
                min(255, int(18 + y * 0.12)),
                min(255, int(36 + y * 0.22)),
                min(255, int(78 + y * 0.32)),
            )
            draw.rectangle([(0, y), (w, y + 4)], fill=c)

        # 远景连绵雪山与日照金山高光
        draw.polygon([(0, 440), (220, 250), (430, 390), (680, 185), (930, 360), (1120, 220), (1280, 390), (1280, 440)], fill=(228, 236, 248))
        draw.polygon([(680, 185), (795, 275), (650, 290)], fill=(255, 210, 145))

        # 近景高原草甸与G318蜿蜒公路
        draw.rectangle([(0, 440), (w, h)], fill=(42, 48, 58))
        draw.polygon([(490, 440), (790, 440), (1160, h), (120, h)], fill=(62, 68, 78))
        draw.line([(640, 445), (640, h)], fill=(235, 190, 65), width=6)

        # HUD 水印标签 (ASCII / 数字确保无需系统特定中文字体亦零报错)
        stamp = f"G318 WINDOW CAM | ALT {int(altitude_m)}m | {lat:.4f}N {lng:.4f}E"
        draw.rectangle([(28, 28), (690, 82)], fill=(10, 14, 22))
        draw.text((44, 46), stamp, fill=(94, 234, 212))
        return img

    async def capture_snapshot(
        self,
        lat: float,
        lng: float,
        altitude_m: float,
        milestone_name: str = "G318",
    ) -> dict[str, Any]:
        """
        抓拍当前窗外画面：
        1. 写入精确 GPS 经纬度与海拔 EXIF 归档至 data/trips/
        2. 生成 720p (~70KB) Base64 缩略图供豆包视觉/本地 Qwen-VL 识别与副驾平板展示
        """
        img = (
            self._latest_pil.copy()
            if self._latest_pil is not None
            else await asyncio.to_thread(self._render_mock_plateau_view, milestone_name, altitude_m, lat, lng)
        )

        safe_name = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", milestone_name).strip("_") or "G318"
        ts = time.strftime("%Y%m%d_%H%M%S")
        filename = f"{ts}_{int(round(altitude_m))}m_{safe_name}.jpg"
        save_path = self.trips_dir / filename

        exif_bytes = build_gps_exif_bytes(lat, lng, altitude_m)
        await asyncio.to_thread(img.save, save_path, "JPEG", quality=90, exif=exif_bytes)

        # 720p 压缩给大模型与前端
        thumb = img.copy()
        thumb.thumbnail((1280, 720))
        buf = io.BytesIO()
        thumb.save(buf, format="JPEG", quality=75)
        b64_jpeg = base64.b64encode(buf.getvalue()).decode("ascii")

        return {
            "filename": filename,
            "saved_path": str(save_path),
            "size_kb": round(len(buf.getvalue()) / 1024.0, 1),
            "data_url": f"data:image/jpeg;base64,{b64_jpeg}",
            "base64_jpeg": b64_jpeg,
            "altitude_m": round(altitude_m, 1),
            "lat": lat,
            "lng": lng,
            "milestone_name": milestone_name,
        }
