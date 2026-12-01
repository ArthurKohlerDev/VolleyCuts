"""Offline diagnostics for optional media tools; output is sanitized."""

import re
import shutil
import subprocess
import sys
from pathlib import Path


def _inspect(argv: list[str], pattern: str) -> dict:
    try:
        result = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        first = result.stdout.decode("utf-8", "replace").splitlines()[0][:160]
        match = re.search(pattern, first, flags=re.IGNORECASE)
        if result.returncode != 0 or not match:
            return {"available": False, "version": None}
        return {"available": True, "version": match.group(1)}
    except (OSError, subprocess.SubprocessError, IndexError):
        return {"available": False, "version": None}


def diagnostics() -> dict:
    """Inspect tools locally without fetching streams or returning executable paths."""
    streamlink = _inspect(
        [sys.executable, "-m", "streamlink", "--version"], r"streamlink\s+([\w.+-]+)"
    )
    result = {"streamlink": streamlink}
    for name in ("ffmpeg", "ffprobe"):
        executable = shutil.which(name)
        if executable and Path(executable).is_absolute():
            result[name] = _inspect([executable, "-version"], rf"^{name}\s+version\s+([\w.+-]+)")
        else:
            result[name] = {"available": False, "version": None}
    return result
