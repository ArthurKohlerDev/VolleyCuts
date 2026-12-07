"""Optional dependency discovery without importing native engines into startup."""

from importlib import metadata, util
import os
from pathlib import Path
import sys
import shutil

from volleycuts.capture.dependencies import _inspect


def model_directory() -> Path:
    return Path(
        os.environ.get("VOLLEYCUTS_TESSDATA_DIR", str(Path(sys.prefix) / "share" / "tessdata"))
    )


def diagnostics(toolchain=None) -> dict:
    packages = {}
    for package, module in (
        ("opencv-python-headless", "cv2"),
        ("numpy", "numpy"),
        ("tesserocr", "tesserocr"),
    ):
        try:
            version = metadata.version(package)
            available = util.find_spec(module) is not None
        except (metadata.PackageNotFoundError, ValueError, ImportError):
            version, available = None, False
        packages[module] = {"available": available, "version": version}
    try:
        model = model_directory() / "eng.traineddata"
        model_available = model.is_file() and 1024 <= model.stat().st_size <= 20 * 1024 * 1024
    except OSError:
        model_available = False
    packages["model_eng"] = {"available": model_available, "version": None}
    for name in ("ffmpeg", "ffprobe"):
        executable = getattr(toolchain, name, None) if toolchain else shutil.which(name)
        packages[name] = (
            _inspect([str(executable), "-version"], rf"^{name}\s+version\s+([\w.+-]+)")
            if executable and Path(executable).is_absolute()
            else {"available": False, "version": None}
        )
    return packages
