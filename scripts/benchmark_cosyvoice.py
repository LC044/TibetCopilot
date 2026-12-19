"""Measure real WAV arrival times and simulated immediate-playback underruns."""

import argparse
import io
import json
import struct
import time
import urllib.request
import wave


def measure(port, text, preset):
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/tts_stream",
        json.dumps({"text": text, "preset": preset}).encode(),
        {"Content-Type": "application/json"},
    )
    start = time.perf_counter()
    end = duration = gap = 0.0
    first = None
    with urllib.request.urlopen(request, timeout=60) as response:
        while True:
            header = response.read(5)
            if len(header) != 5:
                raise ValueError("Stream ended without a final WAV frame")
            last, length = struct.unpack(">BI", header)
            data = response.read(length)
            elapsed = time.perf_counter() - start
            if len(data) != length:
                raise ValueError("Truncated WAV frame")
            with wave.open(io.BytesIO(data)) as wav:
                seconds = wav.getnframes() / wav.getframerate()
            if first is None:
                first = elapsed
            else:
                gap += max(0, elapsed - end)
            end = max(end, elapsed) + seconds
            duration += seconds
            if last:
                break
    print(f"{preset} first={first:.3f}s elapsed={elapsed:.3f}s audio={duration:.3f}s "
          f"RTF={elapsed / duration:.3f} gap={gap:.3f}s", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=9880)
    parser.add_argument("--text", default="今天山里的天气很不错，沿途可以看到远处的雪山，还有山脚下缓缓流过的小河。")
    parser.add_argument("presets", nargs="*", default=["xiaoyi"])
    args = parser.parse_args()
    for voice in args.presets:
        measure(args.port, args.text, voice)
