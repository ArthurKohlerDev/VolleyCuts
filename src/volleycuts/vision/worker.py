"""Length-bounded local OCR protocol. Never print raw errors or recognized text."""

import base64
import json
import os
from pathlib import Path
import struct
import sys

MAX_MESSAGE = 3 * 1024 * 1024


def send(value):
    raw = json.dumps(value, separators=(",", ":"), allow_nan=False).encode()
    if len(raw) > MAX_MESSAGE:
        raise ValueError("response too large")
    sys.stdout.buffer.write(struct.pack("!I", len(raw)) + raw)
    sys.stdout.buffer.flush()


def read_exact(size):
    data = bytearray()
    while len(data) < size:
        part = sys.stdin.buffer.read(size - len(data))
        if not part:
            return None
        data.extend(part)
    return bytes(data)


def main():
    # Restrict native parallelism before loading OpenCV/Tesseract.
    os.environ["OMP_THREAD_LIMIT"] = "1"
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    try:
        import cv2
        import numpy as np
        import tesserocr
        from volleycuts.vision.models import Profile
        from volleycuts.vision.processing import analyze

        cv2.setNumThreads(1)
        data_dir = os.environ.get(
            "VOLLEYCUTS_TESSDATA_DIR", str(Path(sys.prefix) / "share" / "tessdata")
        )
        api = tesserocr.PyTessBaseAPI(
            path=data_dir, lang="eng", psm=tesserocr.PSM.SINGLE_LINE, oem=tesserocr.OEM.LSTM_ONLY
        )
        api.SetVariable("tessedit_char_whitelist", "0123456789")
        api.SetVariable("classify_enable_learning", "0")
    except Exception:
        send({"ok": False, "error": "ocr_initialization_failed"})
        return 1
    try:
        send({"ok": True, "engine": tesserocr.tesseract_version().splitlines()[0]})
        while prefix := read_exact(4):
            size = struct.unpack("!I", prefix)[0]
            if not 1 <= size <= MAX_MESSAGE:
                return 1
            payload = read_exact(size)
            if payload is None:
                return 1
            try:
                request = json.loads(payload)
                width, height = request["width"], request["height"]
                if (
                    type(width) is not int
                    or type(height) is not int
                    or not (4 <= width <= 960 and 4 <= height <= 540)
                ):
                    raise ValueError
                raw = base64.b64decode(request["rgb"], validate=True)
                if len(raw) != width * height * 3:
                    raise ValueError
                frame = np.frombuffer(raw, dtype=np.uint8).reshape((height, width, 3))
                profile = Profile.model_validate(request["profile"])
                result = analyze(frame, profile, api, preview=request.get("preview") is True)
                send({"ok": True, "observations": result})
            except Exception:
                send({"ok": False, "error": "vision_processing_failed"})
    finally:
        api.End()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
