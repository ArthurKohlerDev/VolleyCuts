"""Windows handle-based directory and file operations for managed media."""

import ctypes
import os
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path


class UnsafePathError(Exception):
    pass


class _Attributes(ctypes.Structure):
    _fields_ = [("attributes", wintypes.DWORD), ("tag", wintypes.DWORD)]


def _api():
    if os.name != "nt":
        raise UnsafePathError("Windows storage required")
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    api.CreateFileW.restype = wintypes.HANDLE
    api.GetFileInformationByHandleEx.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    ]
    api.GetFileInformationByHandleEx.restype = wintypes.BOOL
    api.SetFileInformationByHandle.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    ]
    api.SetFileInformationByHandle.restype = wintypes.BOOL
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    return api


def _is_invalid(handle):
    return handle == ctypes.c_void_p(-1).value or handle is None


def _check_handle(api, handle, *, directory: bool):
    info = _Attributes()
    if not api.GetFileInformationByHandleEx(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
        raise UnsafePathError("unable to inspect path")
    if info.attributes & 0x400 or bool(info.attributes & 0x10) != directory:
        raise UnsafePathError("reparse point or incorrect file type")


@contextmanager
def managed_directories(root: Path):
    """Hold ancestor handles without delete sharing while accessing managed dirs."""
    if (
        not root.is_absolute()
        or not root.drive
        or root.drive.startswith("\\")
        or any(p in {".", ".."} for p in root.parts)
    ):
        raise UnsafePathError("invalid root")
    api = _api()
    handles = []
    seen = set()

    def lock_path(path: Path):
        if str(path).casefold() in seen:
            return
        if path != Path(path.anchor):
            lock_path(path.parent)
        # The parent is already held, preventing path replacement during traversal.
        try:
            path.mkdir(exist_ok=True)
        except FileExistsError:
            pass
        except OSError:
            raise UnsafePathError("unable to create directory") from None
        handle = api.CreateFileW(str(path), 0, 3, None, 3, 0x02200000, None)
        if _is_invalid(handle):
            raise UnsafePathError("unable to lock directory")
        handles.append(handle)
        _check_handle(api, handle, directory=True)
        seen.add(str(path).casefold())

    try:
        lock_path(root)
        lock_path(root / "originals")
        lock_path(root / "temp")
        yield
    finally:
        for handle in reversed(handles):
            api.CloseHandle(handle)


@contextmanager
def managed_capture_epoch(root: Path, epoch: str, *, create: bool = True):
    """Hold the capture epoch directory without delete sharing or reparse following."""
    import re

    if not re.fullmatch(r"[0-9a-f]{32}", epoch):
        raise UnsafePathError("invalid capture epoch")
    api = _api()
    handles = []
    try:
        with managed_directories(root):
            parent = root / "originals"
            path = parent / epoch
            try:
                if create:
                    path.mkdir()
                elif not path.is_dir():
                    raise UnsafePathError("capture epoch does not exist")
            except FileExistsError:
                raise UnsafePathError("capture epoch already exists") from None
            except OSError:
                raise UnsafePathError("unable to create capture epoch") from None
            handle = api.CreateFileW(str(path), 0, 3, None, 3, 0x02200000, None)
            if _is_invalid(handle):
                raise UnsafePathError("unable to lock capture epoch")
            handles.append(handle)
            _check_handle(api, handle, directory=True)
            yield path
    finally:
        for handle in reversed(handles):
            api.CloseHandle(handle)


def remove_empty_capture_epoch(root: Path, epoch: str) -> bool:
    """Remove an empty application epoch through its checked directory handle."""
    import re

    if not re.fullmatch(r"[0-9a-f]{32}", epoch):
        raise UnsafePathError("invalid capture epoch")
    api = _api()
    path = root / "originals" / epoch
    with managed_directories(root):
        handle = api.CreateFileW(str(path), 0x00010000, 3, None, 3, 0x02200000, None)
        if _is_invalid(handle):
            return False
        try:
            _check_handle(api, handle, directory=True)
            with os.scandir(path) as entries:
                if next(entries, None) is not None:
                    return False
            delete = wintypes.BOOL(True)
            if not api.SetFileInformationByHandle(
                handle, 4, ctypes.byref(delete), ctypes.sizeof(delete)
            ):
                raise UnsafePathError("unable to remove empty capture epoch")
            return True
        finally:
            api.CloseHandle(handle)


class ManagedTemporary:
    """Exclusive file handle; atomic rename or deletion acts on the opened object."""

    def __init__(self, path: Path):
        import msvcrt

        self.api = _api()
        handle = self.api.CreateFileW(str(path), 0xC0010000, 0, None, 1, 0x00200080, None)
        if _is_invalid(handle):
            raise UnsafePathError("unable to create temporary file")
        try:
            _check_handle(self.api, handle, directory=False)
            fd = msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY)
            self.file = os.fdopen(fd, "w+b")
        except BaseException:
            self.api.CloseHandle(handle)
            raise
        self.handle = msvcrt.get_osfhandle(self.file.fileno())
        self.published = False

    def publish(self, target: Path):
        filename = str(target)

        class Rename(ctypes.Structure):
            _fields_ = [
                ("replace", wintypes.BOOL),
                ("root", wintypes.HANDLE),
                ("length", wintypes.DWORD),
                # Windows may inspect the DOS path as a terminated string while
                # resolving it, even though length excludes the terminator.
                ("name", wintypes.WCHAR * (len(filename) + 1)),
            ]

        info = Rename(False, None, len(filename.encode("utf-16-le")), filename)
        if not self.api.SetFileInformationByHandle(
            self.handle, 3, ctypes.byref(info), ctypes.sizeof(info)
        ):
            raise UnsafePathError("unable to publish file")
        self.published = True

    def close(self):
        failed = False
        if not self.published:
            delete = wintypes.BOOL(True)
            failed = not self.api.SetFileInformationByHandle(
                self.handle, 4, ctypes.byref(delete), ctypes.sizeof(delete)
            )
        self.file.close()
        if failed:
            raise UnsafePathError("unable to remove temporary file")


class ManagedRead:
    """Open an existing regular file without following a final reparse point."""

    def __init__(self, path: Path):
        import msvcrt

        api = _api()
        handle = api.CreateFileW(str(path), 0x80000000, 1, None, 3, 0x00200080, None)
        if _is_invalid(handle):
            raise UnsafePathError("unable to open media")
        try:
            _check_handle(api, handle, directory=False)
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
            self.file = os.fdopen(fd, "rb")
        except BaseException:
            api.CloseHandle(handle)
            raise

    def close(self):
        self.file.close()


class ManagedOutput(ManagedRead):
    """Exclusive handle for validating and atomically publishing a completed output."""

    def __init__(self, path: Path):
        import msvcrt

        self.api = _api()
        handle = self.api.CreateFileW(str(path), 0x80010000, 0, None, 3, 0x00200080, None)
        if _is_invalid(handle):
            raise UnsafePathError("unable to open completed media")
        try:
            _check_handle(self.api, handle, directory=False)
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
            self.file = os.fdopen(fd, "rb")
        except BaseException:
            self.api.CloseHandle(handle)
            raise
        self.handle = msvcrt.get_osfhandle(self.file.fileno())

    def publish(self, target: Path):
        filename = str(target)

        class Rename(ctypes.Structure):
            _fields_ = [
                ("replace", wintypes.BOOL),
                ("root", wintypes.HANDLE),
                ("length", wintypes.DWORD),
                ("name", wintypes.WCHAR * (len(filename) + 1)),
            ]

        info = Rename(False, None, len(filename.encode("utf-16-le")), filename)
        if not self.api.SetFileInformationByHandle(
            self.handle, 3, ctypes.byref(info), ctypes.sizeof(info)
        ):
            raise UnsafePathError("unable to publish completed media")

    def remove(self):
        delete = wintypes.BOOL(True)
        if not self.api.SetFileInformationByHandle(
            self.handle, 4, ctypes.byref(delete), ctypes.sizeof(delete)
        ):
            raise UnsafePathError("unable to remove incomplete media")


def remove_temporary(path: Path) -> None:
    """Delete a known incomplete regular file by handle, without following links."""
    api = _api()
    handle = api.CreateFileW(str(path), 0x00010000, 0, None, 3, 0x00200080, None)
    if _is_invalid(handle):
        raise UnsafePathError("unable to open temporary file")
    try:
        _check_handle(api, handle, directory=False)
        delete = wintypes.BOOL(True)
        if not api.SetFileInformationByHandle(
            handle, 4, ctypes.byref(delete), ctypes.sizeof(delete)
        ):
            raise UnsafePathError("unable to remove temporary file")
    finally:
        api.CloseHandle(handle)
