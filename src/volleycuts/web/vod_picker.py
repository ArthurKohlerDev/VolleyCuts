"""Native Windows file picker in a supervised, disposable process."""

import ctypes
from ctypes import wintypes
import json


def main():
    class OpenFileName(ctypes.Structure):
        _fields_ = [
            ("lStructSize", wintypes.DWORD),
            ("hwndOwner", wintypes.HWND),
            ("hInstance", wintypes.HINSTANCE),
            ("lpstrFilter", wintypes.LPCWSTR),
            ("lpstrCustomFilter", wintypes.LPWSTR),
            ("nMaxCustFilter", wintypes.DWORD),
            ("nFilterIndex", wintypes.DWORD),
            ("lpstrFile", wintypes.LPWSTR),
            ("nMaxFile", wintypes.DWORD),
            ("lpstrFileTitle", wintypes.LPWSTR),
            ("nMaxFileTitle", wintypes.DWORD),
            ("lpstrInitialDir", wintypes.LPCWSTR),
            ("lpstrTitle", wintypes.LPCWSTR),
            ("Flags", wintypes.DWORD),
            ("nFileOffset", wintypes.WORD),
            ("nFileExtension", wintypes.WORD),
            ("lpstrDefExt", wintypes.LPCWSTR),
            ("lCustData", wintypes.LPARAM),
            ("lpfnHook", ctypes.c_void_p),
            ("lpTemplateName", wintypes.LPCWSTR),
            ("pvReserved", ctypes.c_void_p),
            ("dwReserved", wintypes.DWORD),
            ("FlagsEx", wintypes.DWORD),
        ]

    api = ctypes.WinDLL("comdlg32", use_last_error=True)
    api.GetOpenFileNameW.argtypes = [ctypes.POINTER(OpenFileName)]
    api.GetOpenFileNameW.restype = wintypes.BOOL
    buffer = ctypes.create_unicode_buffer(1001)
    value = OpenFileName()
    value.lStructSize = ctypes.sizeof(value)
    value.lpstrFilter = "Vídeo MP4\0*.mp4\0\0"
    value.lpstrFile = ctypes.cast(buffer, wintypes.LPWSTR)
    value.nMaxFile = len(buffer)
    value.lpstrTitle = "VolleyCuts — importar MP4 autorizado"
    value.Flags = 0x00001000 | 0x00000800 | 0x00000008 | 0x00080000
    selected = buffer.value if api.GetOpenFileNameW(ctypes.byref(value)) else None
    print(json.dumps({"source": selected}, ensure_ascii=True))


if __name__ == "__main__":
    main()
