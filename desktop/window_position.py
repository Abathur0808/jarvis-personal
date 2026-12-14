"""Recover the JARVIS desktop window after hiding it or disconnecting a screen."""

import ctypes
import sys
from ctypes import wintypes


def show_desktop_window(title: str, pid: int, *, center: bool = False) -> bool:
    if sys.platform != "win32":
        return False
    user32 = ctypes.windll.user32
    user32.FindWindowW.restype = wintypes.HWND
    hwnd = wintypes.HWND(user32.FindWindowW(None, title))
    if not hwnd:
        return False
    owner = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
    if owner.value != pid:
        return False

    if user32.IsIconic(hwnd) or (center and user32.IsZoomed(hwnd)):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    elif not user32.IsWindowVisible(hwnd):
        user32.ShowWindow(hwnd, 5)  # SW_SHOW

    bounds = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(bounds)):
        return False
    # A window may overlap the desktop while its title bar is unreachable.
    mid = (bounds.left + bounds.right) // 2
    grip = wintypes.RECT(mid - 40, bounds.top + 4, mid + 40, bounds.top + 28)
    if center or not user32.MonitorFromRect(ctypes.byref(grip), 0):
        work = wintypes.RECT()
        if not user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(work), 0):  # SPI_GETWORKAREA
            return False
        width = min(max(900, bounds.right - bounds.left), work.right - work.left)
        height = min(max(600, bounds.bottom - bounds.top), work.bottom - work.top)
        x = work.left + (work.right - work.left - width) // 2
        y = work.top + (work.bottom - work.top - height) // 2
        if not user32.SetWindowPos(hwnd, None, x, y, width, height, 0x0040):  # SWP_SHOWWINDOW
            return False
    user32.SetForegroundWindow(hwnd)
    return bool(user32.IsWindowVisible(hwnd))
