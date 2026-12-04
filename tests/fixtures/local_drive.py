"""Temporary drive letter backed by isolated test data, not a second physical HD."""

from contextlib import contextmanager
import ctypes
import os
from pathlib import Path
import subprocess


@contextmanager
def mapped_local_drive(backing: Path):
    backing.mkdir()
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    letter = next((chr(n + 65) for n in range(25, 15, -1) if not (mask & (1 << n))), None)
    if not letter:
        raise RuntimeError("No free isolated drive letter")
    alias = letter + ":"
    command = str(Path(os.environ["SystemRoot"]) / "System32/subst.exe")
    subprocess.run(
        [command, alias, str(backing)],
        check=True,
        capture_output=True,
        timeout=10,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    root = Path(alias + "\\")
    try:
        if not root.samefile(backing):
            raise RuntimeError("Test drive mapping mismatch")
        yield root
    finally:
        # Remove only this task's mapping; do not delete any files or a reused mapping.
        if root.exists() and root.samefile(backing):
            subprocess.run(
                [command, alias, "/D"],
                check=True,
                capture_output=True,
                timeout=10,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
