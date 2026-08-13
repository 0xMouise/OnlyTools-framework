from __future__ import annotations

import ctypes

ERROR_ALREADY_EXISTS = 183


class SingleInstance:
    """Windows named mutex used to keep exactly one OnlySearch process alive."""

    def __init__(self, name: str = "Local\\OnlyTools.OnlySearch.Launcher"):
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_bool
        self.kernel32 = kernel32
        self.handle = kernel32.CreateMutexW(None, False, name)
        self.is_duplicate = kernel32.GetLastError() == ERROR_ALREADY_EXISTS

    def close(self) -> None:
        if self.handle:
            self.kernel32.CloseHandle(self.handle)
            self.handle = None
