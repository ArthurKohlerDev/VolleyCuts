"""Windows per-user DPAPI storage. Only encrypted bytes are written to disk."""

import ctypes
import json
import os
from ctypes import wintypes
from pathlib import Path
from typing import Protocol


class CredentialStore(Protocol):
    def load(self) -> dict | None: ...
    def save(self, value: dict) -> None: ...
    def clear(self) -> None: ...


class StorageError(Exception):
    """Secure storage is unavailable or corrupt."""


class Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_byte))]


def _dpapi(value: bytes, *, decrypt: bool) -> bytes:
    if os.name != "nt":
        raise StorageError("Windows secure storage unavailable")
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    raw = ctypes.create_string_buffer(value)
    source = Blob(len(value), ctypes.cast(raw, ctypes.POINTER(ctypes.c_byte)))
    result = Blob()
    function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    function.restype = wintypes.BOOL
    function.argtypes = [
        ctypes.POINTER(Blob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(Blob),
    ]
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise StorageError("Windows secure storage failed")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel.LocalFree(result.data)


class DPAPIStore:
    def __init__(self, directory: Path):
        self.path = directory / "twitch-credentials.dpapi"
        self._lock_file = None

    def acquire(self) -> None:
        # One instance per data directory prevents cross-process refresh races.
        if os.name != "nt":
            raise StorageError("Windows secure storage unavailable")
        import msvcrt

        handle = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle = (self.path.parent / "twitch-credentials.lock").open("a+b")
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            self._lock_file = handle
        except OSError:
            if handle is not None:
                handle.close()
            raise StorageError("Secure storage already in use or unavailable") from None

    def release(self) -> None:
        if self._lock_file is not None:
            import msvcrt

            try:
                self._lock_file.seek(0)
                msvcrt.locking(self._lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            finally:
                self._lock_file.close()
                self._lock_file = None

    def _ensure_locked(self) -> None:
        if self._lock_file is None:
            raise StorageError("Secure storage lock is not held")

    def load(self) -> dict | None:
        self._ensure_locked()
        try:
            if not self.path.exists():
                return None
            result = json.loads(_dpapi(self.path.read_bytes(), decrypt=True))
            if not isinstance(result, dict):
                raise ValueError
            return result
        except (OSError, ValueError, UnicodeError, StorageError):
            raise StorageError("Unable to read secure credentials") from None

    def save(self, value: dict) -> None:
        self._ensure_locked()
        try:
            encrypted = _dpapi(json.dumps(value, separators=(",", ":")).encode(), decrypt=False)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # This temporary file contains ciphertext only; replace keeps a complete record.
            temporary = self.path.with_suffix(".tmp")
            temporary.write_bytes(encrypted)
            os.replace(temporary, self.path)
        except (OSError, ValueError, TypeError, StorageError):
            raise StorageError("Unable to save secure credentials") from None

    def clear(self) -> None:
        self._ensure_locked()
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            raise StorageError("Unable to remove secure credentials") from None
