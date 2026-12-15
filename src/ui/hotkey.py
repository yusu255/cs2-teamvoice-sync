"""Register a Windows-wide shortcut for restoring the review window."""

from itertools import count
import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication, QKeySequence
from PySide6.QtWidgets import QWidget


if sys.platform == "win32":
    from ctypes import WinDLL, wintypes

    _user32 = WinDLL("user32")
    _user32.RegisterHotKey.argtypes = (wintypes.HWND, wintypes.INT, wintypes.UINT, wintypes.UINT)
    _user32.RegisterHotKey.restype = wintypes.BOOL
    _user32.UnregisterHotKey.argtypes = (wintypes.HWND, wintypes.INT)
    _user32.UnregisterHotKey.restype = wintypes.BOOL


WM_HOTKEY = 0x0312
MOD_NOREPEAT = 0x4000
_ids = count(1)
_modifiers = {
    Qt.KeyboardModifier.AltModifier: 0x0001,
    Qt.KeyboardModifier.ControlModifier: 0x0002,
    Qt.KeyboardModifier.ShiftModifier: 0x0004,
    Qt.KeyboardModifier.MetaModifier: 0x0008,
}


def windows_hotkey(sequence):
    if sequence.count() != 1:
        raise ValueError("请设置一组快捷键。")
    combo = sequence[0]
    modifiers = sum(value for flag, value in _modifiers.items() if combo.keyboardModifiers() & flag)
    key = combo.key()
    if key == Qt.Key.Key_F12:
        raise ValueError("F12 由 Windows 保留，请换一组快捷键。")
    if Qt.Key.Key_F1 <= key <= Qt.Key.Key_F24:
        return modifiers, 0x70 + key - Qt.Key.Key_F1
    if modifiers and combo.keyboardModifiers() & Qt.KeyboardModifier.KeypadModifier:
        if Qt.Key.Key_0 <= key <= Qt.Key.Key_9:
            return modifiers, 0x60 + key - Qt.Key.Key_0
        raise ValueError("数字键盘快捷键请选择 0 到 9。")
    if modifiers and (Qt.Key.Key_A <= key <= Qt.Key.Key_Z or Qt.Key.Key_0 <= key <= Qt.Key.Key_9):
        return modifiers, int(key)
    raise ValueError("请使用功能键，或用 Ctrl、Alt、Shift、Win 搭配字母或数字。")


class WindowHotkey(QWidget):
    def __init__(self, activate):
        # A hidden native window keeps the registration independent of the review window's flags.
        super().__init__(None, Qt.WindowType.Tool)
        self.activate = activate
        self.sequence = QKeySequence()
        self.binding = None
        self.supported = sys.platform == "win32" and QGuiApplication.platformName() == "windows"

    def set_sequence(self, sequence):
        if sequence == self.sequence:
            return
        if sequence.isEmpty():
            self._unregister()
            return
        if not self.supported:
            raise ValueError("全局快捷键仅在 Windows 桌面可用。")
        modifiers, key = windows_hotkey(sequence)
        binding = next(_ids)
        # Keep the old shortcut registered if Windows refuses the replacement.
        if not _user32.RegisterHotKey(self.winId(), binding, modifiers | MOD_NOREPEAT, key):
            raise ValueError("快捷键可能已被占用或由 Windows 保留。")
        self._unregister()
        self.binding = binding
        self.sequence = QKeySequence(sequence)

    def _unregister(self):
        if self.binding is not None:
            _user32.UnregisterHotKey(self.winId(), self.binding)
            self.binding = None
            self.sequence = QKeySequence()

    def release(self):
        self._unregister()

    def nativeEvent(self, event_type, message):
        if self.binding is not None and event_type == b"windows_generic_MSG":
            native = wintypes.MSG.from_address(int(message))
            if native.message == WM_HOTKEY and native.wParam == self.binding:
                QTimer.singleShot(0, self.activate)
                return True, 0
        return False, 0
