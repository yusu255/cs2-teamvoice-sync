"""Identify whether CS2 or TeamVoice Sync is active on the Windows desktop."""

from enum import Enum, auto
from os import getpid
from pathlib import PureWindowsPath
import sys


if sys.platform == "win32":
    from ctypes import Structure, WinDLL, byref, create_unicode_buffer, sizeof, wintypes

    class MonitorInfo(Structure):
        _fields_ = (("size", wintypes.DWORD), ("monitor", wintypes.RECT),
                    ("work", wintypes.RECT), ("flags", wintypes.DWORD))

    _user32 = WinDLL("user32")
    _kernel32 = WinDLL("kernel32")
    _user32.GetForegroundWindow.argtypes = ()
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, wintypes.LPDWORD)
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.GetWindowRect.argtypes = (wintypes.HWND, wintypes.LPRECT)
    _user32.GetWindowRect.restype = wintypes.BOOL
    _user32.GetWindowLongW.argtypes = (wintypes.HWND, wintypes.INT)
    _user32.GetWindowLongW.restype = wintypes.LONG
    _user32.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
    _user32.MonitorFromWindow.restype = wintypes.HANDLE
    _user32.GetMonitorInfoW.argtypes = (wintypes.HANDLE, wintypes.LPVOID)
    _user32.GetMonitorInfoW.restype = wintypes.BOOL
    _user32.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, wintypes.INT, wintypes.INT,
                                    wintypes.INT, wintypes.INT, wintypes.UINT)
    _user32.SetWindowPos.restype = wintypes.BOOL
    _kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.QueryFullProcessImageNameW.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, wintypes.LPDWORD,
    )
    _kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _kernel32.CloseHandle.restype = wintypes.BOOL

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    GWL_STYLE, GWL_EXSTYLE = -16, -20
    WS_CAPTION, WS_EX_TOPMOST = 0x00C00000, 0x00000008
    HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
    SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x0001, 0x0002, 0x0010


class ReviewFocus(Enum):
    CS2 = auto()
    CS2_FULLSCREEN = auto()
    COMPANION = auto()
    OTHER = auto()


def _covers_monitor(window):
    # A maximized window with a caption is still windowed, even with an auto-hidden taskbar.
    if _user32.GetWindowLongW(window, GWL_STYLE) & WS_CAPTION == WS_CAPTION:
        return False
    rect = wintypes.RECT()
    monitor = _user32.MonitorFromWindow(window, 0)
    info = MonitorInfo(size=sizeof(MonitorInfo))
    if not monitor or not _user32.GetWindowRect(window, byref(rect)):
        return False
    if not _user32.GetMonitorInfoW(monitor, byref(info)):
        return False
    return all(abs(getattr(rect, edge) - getattr(info.monitor, edge)) <= 2
               for edge in ("left", "top", "right", "bottom"))


def set_review_topmost(window, enabled):
    """Change only the review window's stacking order, without activating it."""
    if sys.platform != "win32":
        return
    if bool(_user32.GetWindowLongW(window, GWL_EXSTYLE) & WS_EX_TOPMOST) != enabled:
        position = HWND_TOPMOST if enabled else HWND_NOTOPMOST
        _user32.SetWindowPos(window, position, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)


def review_focus():
    if sys.platform != "win32":
        return ReviewFocus.CS2
    window = _user32.GetForegroundWindow()
    pid = wintypes.DWORD()
    if not window or not _user32.GetWindowThreadProcessId(window, byref(pid)):
        return ReviewFocus.OTHER
    if pid.value == getpid():
        return ReviewFocus.COMPANION
    process = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not process:
        return ReviewFocus.OTHER
    try:
        executable = create_unicode_buffer(32768)
        size = wintypes.DWORD(len(executable))
        if not _kernel32.QueryFullProcessImageNameW(process, 0, executable, byref(size)):
            return ReviewFocus.OTHER
        if PureWindowsPath(executable.value).name.casefold() != "cs2.exe":
            return ReviewFocus.OTHER
        return ReviewFocus.CS2_FULLSCREEN if _covers_monitor(window) else ReviewFocus.CS2
    finally:
        _kernel32.CloseHandle(process)
