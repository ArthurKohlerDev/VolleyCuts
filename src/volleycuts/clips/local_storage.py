"""Local-volume validation, bounded probes and destination diagnostics."""

import ctypes
from ctypes import wintypes
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
from uuid import uuid4

from volleycuts.clips.download import checked_directory, managed_usage, DownloadError
from volleycuts.clips.winfiles import ManagedTemporary, UnsafePathError, managed_directories
from volleycuts.storage.local_clips import LocalStorageError

MIN_OUTPUT = 64 * 1024**2


def volume_serial(root: Path) -> str:
    if os.name != "nt":
        raise LocalStorageError("local_storage_unsupported")
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
    api.GetDriveTypeW.restype = wintypes.UINT
    if api.GetDriveTypeW(root.anchor) not in {2, 3, 6}:
        raise LocalStorageError("local_storage_unavailable")
    api.GetVolumeInformationW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
        wintypes.LPWSTR,
        wintypes.DWORD,
    ]
    api.GetVolumeInformationW.restype = wintypes.BOOL
    serial = wintypes.DWORD()
    if not api.GetVolumeInformationW(
        root.anchor, None, 0, ctypes.byref(serial), None, None, None, 0
    ):
        raise LocalStorageError("local_storage_unavailable")
    return f"{serial.value:08x}"


def local_directory(raw: str) -> Path:
    if (
        not isinstance(raw, str)
        or not raw
        or len(raw) > 1000
        or raw != raw.strip()
        or any(ord(c) < 32 for c in raw)
        or raw.startswith(("\\\\", "//"))
    ):
        raise LocalStorageError("local_storage_invalid_directory")
    path = Path(raw)
    if (
        not path.is_absolute()
        or not re.fullmatch(r"[A-Za-z]:", path.drive)
        or path == Path(path.anchor)
        or ".." in path.parts
        or any(
            p.endswith((".", " "))
            or any(c in p for c in '<>:"|?*')
            or PureWindowsPath(p).is_reserved()
            for p in path.parts[1:]
        )
    ):
        raise LocalStorageError("local_storage_invalid_directory")
    try:
        return checked_directory(path)
    except (DownloadError, OSError):
        raise LocalStorageError("local_storage_invalid_directory") from None


def separate_from_buffer(root: Path, buffers: list[Path]) -> None:
    for other in buffers:
        if root == other or root.is_relative_to(other) or other.is_relative_to(root):
            raise LocalStorageError("local_storage_buffer_overlap")


def inspect_destination(
    root: Path,
    *,
    expected_serial: str | None,
    limit: int,
    minimum_free: int,
    write_probe: bool = False,
) -> dict:
    try:
        serial = volume_serial(root)
        if expected_serial and serial != expected_serial:
            raise LocalStorageError("local_storage_volume_changed")
        checked_directory(root)
        free = shutil.disk_usage(root if root.exists() else Path(root.anchor)).free
        used = managed_usage(root) if root.exists() else 0
        if free < minimum_free + MIN_OUTPUT:
            raise LocalStorageError("local_storage_low_space", free_bytes=free, used_bytes=used)
        if limit - used < MIN_OUTPUT:
            raise LocalStorageError("local_storage_limit_reached", free_bytes=free, used_bytes=used)
        if write_probe:
            with managed_directories(root):
                for directory in (root / "temp", root / "originals"):
                    probe = ManagedTemporary(directory / (uuid4().hex + ".probe"))
                    try:
                        probe.file.write(b"VolleyCuts storage check")
                        probe.file.flush()
                        os.fsync(probe.file.fileno())
                    finally:
                        probe.close()
        # Status queries do not create directories or probe-write user disks.
        return {"volume_serial": serial, "free_bytes": free, "used_bytes": used}
    except LocalStorageError:
        raise
    except PermissionError:
        raise LocalStorageError("local_storage_permission_denied") from None
    except (DownloadError, UnsafePathError):
        raise LocalStorageError("local_storage_not_writable") from None
    except OSError:
        raise LocalStorageError("local_storage_unavailable") from None
