from __future__ import annotations

import ctypes
from ctypes import wintypes

from PyQt6.QtCore import QAbstractNativeEventFilter, QObject, pyqtSignal

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

VK_CODES = {
    "SPACE": 0x20,
    "TAB": 0x09,
    "ESC": 0x1B,
    **{chr(code): code for code in range(ord("A"), ord("Z") + 1)},
    **{str(number): ord(str(number)) for number in range(10)},
    **{f"F{number}": 0x6F + number for number in range(1, 13)},
}


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", wintypes.POINT),
    ]


class HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, callback):
        super().__init__()
        self.callback = callback

    def nativeEventFilter(self, event_type, message):
        msg = ctypes.cast(int(message), ctypes.POINTER(_MSG)).contents
        if msg.message == WM_HOTKEY:
            self.callback()
            return True, 0
        return False, 0


class GlobalHotkey(QObject):
    activated = pyqtSignal()

    def __init__(self, app, shortcut: str):
        super().__init__()
        self.app = app
        self.shortcut = shortcut
        self.hotkey_id = 0xF017
        self.filter = HotkeyFilter(self.activated.emit)
        self.app.installNativeEventFilter(self.filter)

    def register(self) -> tuple[bool, str]:
        self.unregister()
        try:
            modifiers, key = parse_shortcut(self.shortcut)
        except ValueError as exc:
            return False, str(exc)
        ok = bool(
            ctypes.windll.user32.RegisterHotKey(
                None, self.hotkey_id, modifiers | MOD_NOREPEAT, key
            )
        )
        if not ok:
            return False, f"快捷键 {self.shortcut} 已被其他程序占用"
        return True, ""

    def update(self, shortcut: str) -> tuple[bool, str]:
        old = self.shortcut
        self.shortcut = shortcut
        ok, error = self.register()
        if not ok:
            self.shortcut = old
            self.register()
        return ok, error

    def unregister(self) -> None:
        ctypes.windll.user32.UnregisterHotKey(None, self.hotkey_id)


def parse_shortcut(shortcut: str) -> tuple[int, int]:
    parts = [part.strip().upper() for part in shortcut.split("+") if part.strip()]
    if len(parts) < 2:
        raise ValueError("快捷键必须包含修饰键，例如 Alt+Space")
    modifiers = 0
    for part in parts[:-1]:
        if part in {"CTRL", "CONTROL"}:
            modifiers |= MOD_CONTROL
        elif part == "ALT":
            modifiers |= MOD_ALT
        elif part == "SHIFT":
            modifiers |= MOD_SHIFT
        elif part in {"WIN", "META"}:
            modifiers |= MOD_WIN
        else:
            raise ValueError(f"不支持的修饰键：{part}")
    key_name = parts[-1]
    if key_name not in VK_CODES:
        raise ValueError(f"不支持的按键：{key_name}")
    return modifiers, VK_CODES[key_name]

