"""One stable native parent for libmpv's existing GPU-next child.

The target is a black Win32 child, not a second renderer. Coordinates received
from Qt Quick are logical client units; all native placement is bounded to the
current host client in physical pixels. It never activates or changes z-order.
"""
from __future__ import annotations

import ctypes
import math
from ctypes import wintypes

_u = ctypes.windll.user32
_u.CreateWindowExW.restype = wintypes.HWND
_u.CreateWindowExW.argtypes = (
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
)
_u.GetParent.argtypes = (wintypes.HWND,)
_u.GetParent.restype = wintypes.HWND
_u.IsWindow.argtypes = (wintypes.HWND,)
_u.IsWindow.restype = wintypes.BOOL
_u.GetClientRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
_u.GetClientRect.restype = wintypes.BOOL
_u.SetWindowPos.argtypes = (
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, wintypes.UINT,
)
_u.SetWindowPos.restype = wintypes.BOOL
_u.IsIconic.argtypes = (wintypes.HWND,)
_u.IsIconic.restype = wintypes.BOOL


def physical_region(rect, full, dpr, client_w, client_h):
    """Pure rounded geometry, always inside the positive current client."""
    cw, ch = max(1, int(client_w)), max(1, int(client_h))
    if full or not rect:
        return 0, 0, cw, ch
    try:
        x, y, w, h = map(float, rect)
        scale = float(dpr)
    except (TypeError, ValueError):
        return 0, 0, cw, ch
    if not all(math.isfinite(v) for v in (x, y, w, h, scale)) or scale <= 0 or w <= 0 or h <= 0:
        return 0, 0, cw, ch
    l = min(cw - 1, max(0, round(x * scale)))
    t = min(ch - 1, max(0, round(y * scale)))
    r = min(cw, max(l + 1, round((x + w) * scale)))
    b = min(ch, max(t + 1, round((y + h) * scale)))
    return l, t, r - l, b - t


class VideoTarget:
    """The target HWND is created once before mpv exists and stays its parent."""

    def __init__(self, parent):
        self.parent = int(parent)
        self.logical = None
        self.full = True
        self.physical = None
        rc = wintypes.RECT()
        if not _u.GetClientRect(self.parent, ctypes.byref(rc)):
            raise OSError("video parent has no client")
        w, h = max(1, rc.right - rc.left), max(1, rc.bottom - rc.top)
        # Standard STATIC / SS_BLACKRECT paints the letterbox black; child
        # clipping means it cannot overpaint the actual mpv swapchain.
        style = 0x40000000 | 0x10000000 | 0x02000000 | 0x04000000 | 4
        handle = _u.CreateWindowExW(0, "STATIC", "", style, 0, 0, w, h,
                                    self.parent, None, None, None)
        if not handle or _u.GetParent(handle) != self.parent:
            raise OSError("could not create the video parent")
        self.handle = int(handle)
        self.physical = (0, 0, w, h)

    def valid(self):
        return bool(_u.IsWindow(self.handle) and _u.IsWindow(self.parent)
                    and _u.GetParent(self.handle) == self.parent)

    def set_region(self, x, y, w, h, full, dpr):
        self.logical = (x, y, w, h)
        self.full = bool(full)
        return self.sync(dpr)

    def sync(self, dpr):
        if not self.valid():
            return False
        # A minimized parent's transient 0x0 client is not a useful decoder
        # request. Keep the desired logical region and restore it later.
        if _u.IsIconic(self.parent):
            return True
        rc = wintypes.RECT()
        if not _u.GetClientRect(self.parent, ctypes.byref(rc)):
            return False
        cw, ch = rc.right - rc.left, rc.bottom - rc.top
        if cw <= 0 or ch <= 0:
            return True
        region = physical_region(self.logical, self.full, dpr, cw, ch)
        if region == self.physical:
            return True
        # NOZORDER | NOACTIVATE | NOOWNERZORDER. No child reparenting,
        # fullscreen flags or renderer switches, including during animation.
        if not _u.SetWindowPos(self.handle, None, *region, 0x0004 | 0x0010 | 0x0200):
            return False
        self.physical = region
        return True
