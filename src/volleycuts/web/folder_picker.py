"""Bounded helper for the Windows native folder picker; no file writes or logging."""

import asyncio
import json
import os
import sys

from volleycuts.capture.processes import ProcessTree
from volleycuts.vision.processes import command
from volleycuts.storage.local_clips import LocalStorageError


class FolderPicker:
    def __init__(self):
        self.lock = asyncio.Lock()

    async def pick(self) -> str | None:
        if self.lock.locked():
            raise LocalStorageError("folder_picker_busy")
        if os.name != "nt":
            raise LocalStorageError("folder_picker_unavailable")
        async with self.lock:
            tree = ProcessTree()
            try:
                payload = await command(
                    tree,
                    [sys.executable, "-B", "-m", "volleycuts.web.folder_picker"],
                    maximum=8192,
                    timeout=120,
                )
                result = json.loads(payload)
                directory = result["directory"]
                if directory is not None and (
                    not isinstance(directory, str) or len(directory) > 1000
                ):
                    raise ValueError("invalid selection")
                return directory
            except asyncio.CancelledError:
                raise
            except Exception:
                raise LocalStorageError("folder_picker_unavailable") from None
            finally:
                await tree.close()


def main() -> None:
    if os.name != "nt":
        raise SystemExit(1)
    import ctypes
    from ctypes import wintypes

    shell = ctypes.WinDLL("shell32", use_last_error=True)
    ole = ctypes.WinDLL("ole32", use_last_error=True)
    user = ctypes.WinDLL("user32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(
        ctypes.c_int, wintypes.HWND, wintypes.UINT, wintypes.LPARAM, wintypes.LPARAM
    )

    class BrowseInfo(ctypes.Structure):
        _fields_ = [
            ("hwndOwner", wintypes.HWND),
            ("pidlRoot", ctypes.c_void_p),
            ("pszDisplayName", wintypes.LPWSTR),
            ("lpszTitle", wintypes.LPCWSTR),
            ("ulFlags", wintypes.UINT),
            ("lpfn", callback_type),
            ("lParam", wintypes.LPARAM),
            ("iImage", ctypes.c_int),
        ]

    ole.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole.CoInitializeEx.restype = wintypes.LONG
    ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole.CoUninitialize.argtypes = []
    shell.SHBrowseForFolderW.argtypes = [ctypes.POINTER(BrowseInfo)]
    shell.SHBrowseForFolderW.restype = ctypes.c_void_p
    shell.SHGetPathFromIDListW.argtypes = [ctypes.c_void_p, wintypes.LPWSTR]
    shell.SHGetPathFromIDListW.restype = wintypes.BOOL
    user.SetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
    user.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user.SendMessageW.restype = wintypes.LPARAM
    initial = ctypes.create_unicode_buffer(os.getcwd())

    @callback_type
    def initialize(hwnd, message, lparam, data):
        if message == 1:  # BFFM_INITIALIZED
            user.SetWindowTextW(hwnd, "VolleyCuts — clipes locais")
            user.SendMessageW(hwnd, 0x467, 1, ctypes.cast(initial, ctypes.c_void_p).value)
        return 0

    if ole.CoInitializeEx(None, 2) < 0:  # Single-threaded COM apartment in this helper only.
        raise SystemExit(1)
    selected = None
    pidl = None
    try:
        name = ctypes.create_unicode_buffer(260)
        # Classic native picker avoids optional Tk and modern Shell service dependencies.
        info = BrowseInfo(
            None,
            None,
            ctypes.cast(name, wintypes.LPWSTR),
            "Escolha a pasta dos clipes locais. Confirme depois no painel.",
            0x1 | 0x10,
            initialize,
            0,
            0,
        )
        pidl = shell.SHBrowseForFolderW(ctypes.byref(info))
        if pidl:
            path = ctypes.create_unicode_buffer(32768)
            if not shell.SHGetPathFromIDListW(pidl, path):
                raise SystemExit(1)
            selected = path.value
        print(json.dumps({"directory": selected}, ensure_ascii=True), flush=True)
    finally:
        if pidl:
            ole.CoTaskMemFree(pidl)
        ole.CoUninitialize()


if __name__ == "__main__":
    main()
