"""The GoodMPV main window: a plain native window that mpv draws the video into
(like mpv.net), with the QML interface as a see-through window glued on top.

Why two windows: mpv's gpu-next renderer (Vulkan / D3D11) needs a real window of
its own; Qt Quick can't draw on top of another program's swapchain inside the
same window. So the interface lives in a frameless, transparent window owned by
this one. It is kept exactly over our client area (moved synchronously from the
window procedure, so it never lags behind while you drag), and our title bar
stays drawn as active while you use the interface.
"""
from __future__ import annotations

from .console import log as _log
import ctypes
import os
from ctypes import wintypes

from PySide6.QtCore import Property, QAbstractNativeEventFilter, QEvent, QObject, QPoint, QRect, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPlatformSurfaceEvent, QRasterWindow

from .native_taskbar import clear_taskbar, configure_taskbar

_u = ctypes.windll.user32
try:
    _dwm = ctypes.windll.dwmapi
except OSError:
    _dwm = None
_g32 = ctypes.windll.gdi32
WM_DWMSENDICONICTHUMBNAIL, WM_DWMSENDICONICLIVEPREVIEWBITMAP = 0x0323, 0x0326
_THUMBLOG = bool(__import__("os").environ.get("GOODMPV_THUMBLOG"))    # test copies: log taskbar / Alt+Tab requests


class _BMI(ctypes.Structure):
    _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32), ("biHeight", ctypes.c_int32),
                ("biPlanes", ctypes.c_uint16), ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
                ("biSizeImage", ctypes.c_uint32), ("biXPelsPerMeter", ctypes.c_int32), ("biYPelsPerMeter", ctypes.c_int32),
                ("biClrUsed", ctypes.c_uint32), ("biClrImportant", ctypes.c_uint32)]


def _hbitmap(img):
    """QImage -> a 32-bit top-down DIB section, what DWM wants for taskbar pictures."""
    from PySide6.QtGui import QImage
    img = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
    w, h = img.width(), img.height()
    bmi = _BMI(ctypes.sizeof(_BMI), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = ctypes.c_void_p()
    _g32.CreateDIBSection.restype = ctypes.c_void_p
    hb = _g32.CreateDIBSection(None, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    if not hb or not bits.value:
        return None
    src = img.constBits()
    stride = img.bytesPerLine()
    if stride == w * 4:
        ctypes.memmove(bits.value, bytes(src)[: w * h * 4], w * h * 4)
    else:
        raw = bytes(src)
        for y in range(h):
            ctypes.memmove(bits.value + y * w * 4, raw[y * stride: y * stride + w * 4], w * 4)
    return hb
_u.DefWindowProcW.restype = ctypes.c_ssize_t
_u.DefWindowProcW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
_u.SendMessageW.restype = ctypes.c_ssize_t
_u.SendMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
_u.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT)
_u.GetClientRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
_u.ClientToScreen.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.POINT))

WM_SETCURSOR, WM_MOUSEMOVE, WM_MOUSEACTIVATE = 0x0020, 0x0200, 0x0021
WM_LBUTTONDOWN, WM_LBUTTONDBLCLK = 0x0201, 0x0203
WM_RBUTTONDOWN, WM_RBUTTONDBLCLK = 0x0204, 0x0206
WM_MOVE, WM_SIZE, WM_ACTIVATE, WM_NCACTIVATE, WM_WINDOWPOSCHANGED = 0x0003, 0x0005, 0x0006, 0x0086, 0x0047
WM_DISPLAYCHANGE = 0x007E
WM_NCCALCSIZE, WM_NCHITTEST, WM_NCLBUTTONDOWN, WM_SYSCOMMAND = 0x0083, 0x0084, 0x00A1, 0x0112
WM_ENTERSIZEMOVE, WM_EXITSIZEMOVE, WM_CANCELMODE, WM_CAPTURECHANGED = 0x0231, 0x0232, 0x001F, 0x0215
HTCLIENT, HTCAPTION, HTTRANSPARENT = 1, 2, -1

# Native non-client resize handles are set by Windows, not Qt Quick. Only
# these four shared system cursors can be stale at the client handoff.
_SIZE_CURSOR_IDS = (32642, 32643, 32644, 32645)
_CLIENT_CURSOR_IDS = {
    Qt.ArrowCursor: 32512, Qt.IBeamCursor: 32513, Qt.WaitCursor: 32514,
    Qt.CrossCursor: 32515, Qt.UpArrowCursor: 32516, Qt.ForbiddenCursor: 32648,
    Qt.PointingHandCursor: 32649, Qt.BusyCursor: 32650, Qt.WhatsThisCursor: 32651,
}
GWL_STYLE, GWL_EXSTYLE = -16, -20
WS_EX_TOPMOST = 0x00000008
WS_CAPTION, WS_THICKFRAME, WS_MINIMIZEBOX, WS_MAXIMIZEBOX, WS_SYSMENU = 0x00C00000, 0x00040000, 0x00020000, 0x00010000, 0x00080000
_u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
_u.GetWindowLongPtrW.argtypes = (wintypes.HWND, ctypes.c_int)
_u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
_u.SetWindowLongPtrW.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t)
_u.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
_u.IsZoomed.argtypes = (wintypes.HWND,)
_u.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
_u.ShowWindow.restype = wintypes.BOOL
SW_SHOWNOACTIVATE = 4
_u.GetForegroundWindow.restype = wintypes.HWND
_u.GetDesktopWindow.restype = wintypes.HWND
_u.GetShellWindow.restype = wintypes.HWND
_u.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
_u.GetAncestor.restype = wintypes.HWND
_u.GetWindow.argtypes = (wintypes.HWND, wintypes.UINT)
_u.GetWindow.restype = wintypes.HWND
_u.FindWindowExW.argtypes = (wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR)
_u.FindWindowExW.restype = wintypes.HWND
_u.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
_u.GetCursor.argtypes = ()
_u.GetCursor.restype = wintypes.HANDLE
_u.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
_u.GetCursorPos.restype = wintypes.BOOL
_u.GetCapture.argtypes = ()
_u.GetCapture.restype = wintypes.HWND
_u.WindowFromPoint.argtypes = (wintypes.POINT,)
_u.WindowFromPoint.restype = wintypes.HWND
_u.IsChild.argtypes = (wintypes.HWND, wintypes.HWND)
_u.IsChild.restype = wintypes.BOOL
_u.LoadCursorW.argtypes = (wintypes.HINSTANCE, ctypes.c_void_p)
_u.LoadCursorW.restype = wintypes.HANDLE
_u.SetCursor.argtypes = (wintypes.HANDLE,)
_u.SetCursor.restype = wintypes.HANDLE
_u.IsWindow.argtypes = (wintypes.HWND,)
_u.IsWindowVisible.argtypes = (wintypes.HWND,)
_u.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
_u.GetWindowThreadProcessId.restype = wintypes.DWORD
_u.IsIconic.argtypes = (wintypes.HWND,)
_u.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
_u.GetClassNameW.restype = ctypes.c_int
_WinEventProc = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND,
                                  wintypes.LONG, wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
_u.SetWinEventHook.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, _WinEventProc,
                              wintypes.DWORD, wintypes.DWORD, wintypes.DWORD)
_u.SetWinEventHook.restype = wintypes.HANDLE
_u.UnhookWinEvent.argtypes = (wintypes.HANDLE,)
_u.UnhookWinEvent.restype = wintypes.BOOL
if _dwm is not None:
    _dwm.DwmGetWindowAttribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
    _dwm.DwmGetWindowAttribute.restype = ctypes.c_long


class _NCCALCSIZE_PARAMS(ctypes.Structure):
    _fields_ = [("rgrc", wintypes.RECT * 3), ("lppos", ctypes.c_void_p)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


class _WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [("length", wintypes.UINT), ("flags", wintypes.UINT), ("showCmd", wintypes.UINT),
                ("ptMin", wintypes.POINT), ("ptMax", wintypes.POINT), ("rc", wintypes.RECT)]


_u.GetWindowPlacement.argtypes = (wintypes.HWND, ctypes.POINTER(_WINDOWPLACEMENT))
_u.GetWindowPlacement.restype = wintypes.BOOL
_u.SetWindowPlacement.argtypes = (wintypes.HWND, ctypes.POINTER(_WINDOWPLACEMENT))
_u.SetWindowPlacement.restype = wintypes.BOOL

_u.MonitorFromWindow.restype = wintypes.HANDLE
_u.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
_u.GetMonitorInfoW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_MONITORINFO))
SWP_NOSIZE, SWP_NOMOVE = 0x0001, 0x0002
SWP_NOZORDER, SWP_NOACTIVATE, SWP_NOOWNERZORDER = 0x0004, 0x0010, 0x0200
HWND_TOPMOST, HWND_NOTOPMOST = wintypes.HWND(-1), wintypes.HWND(-2)
HWND_BOTTOM = wintypes.HWND(1)
GA_ROOTOWNER = 3
GW_OWNER = 4
WS_CHILD = 0x40000000
EVENT_SYSTEM_FOREGROUND, EVENT_OBJECT_LOCATIONCHANGE = 0x0003, 0x800B


class _EdgeFilter(QAbstractNativeEventFilter):
    def __init__(self, host):
        super().__init__()
        self.host = host

    def nativeEventFilter(self, eventType, message):
        return self.host.nativeEventFilter(eventType, message)


class _DragToMove(QObject):
    """Hold the left button and drag anywhere in the interface to move the window, unless the
    press started on something that drags by itself (sliders, the seek bar, text, scroll lists)."""
    SKIP = ("Slider", "ScrollBar", "TextInput", "TextEdit", "TextField", "SpinBox", "Dial", "TextArea")

    def __init__(self, host, overlay):
        super().__init__(overlay)
        self.host, self.ov = host, overlay
        self.start = None

    def _blocked(self, item):
        while item is not None:
            name = item.metaObject().className()
            if any(k in name for k in self.SKIP) or item.property("noWindowDrag"):
                return True
            if "Flickable" in name or "ListView" in name or "GridView" in name:
                if item.property("interactive"):
                    return True
            item = item.parentItem() if hasattr(item, "parentItem") else None
        return bool(self.ov.property("noWindowDrag"))

    def eventFilter(self, obj, ev):
        t = ev.type()
        if (t == QEvent.PlatformSurface and
                ev.surfaceEventType() == QPlatformSurfaceEvent.SurfaceAboutToBeDestroyed):
            self.host._retireFullscreenMark(self.host._ovHwnd)
        # Track wheel consumption before Qt Quick routes (or discards) a scroll update.
        # An item may never see a pixel-only touchpad event or a wheel over another control.
        if t in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick):
            self.host._wheeledButtons &= ~ev.button().value
        elif t == QEvent.Wheel and (not ev.angleDelta().isNull() or not ev.pixelDelta().isNull()):
            self.host._wheeledButtons |= ev.buttons().value
        if t == QEvent.MouseButtonPress and ev.button() == Qt.LeftButton:
            # The floating video owns its entire grip/drag rectangle. On
            # native delivery the optional Quick exclusive grabber may not
            # yet be exposed when the first movement reaches this filter.
            # Never hand an intentional mini gesture to the OS window drag.
            point = ev.globalPosition()
            self.start = None if self.host._videoRegionAtQtPoint(point) else point
        elif t in (QEvent.MouseButtonRelease, QEvent.Wheel):      # hold left + scroll is a shortcut, not a drag
            self.start = None
        elif t == QEvent.MouseMove and self.start is not None and ev.buttons() & Qt.LeftButton:
            d = ev.globalPosition() - self.start
            if abs(d.x()) + abs(d.y()) >= 6:
                grab = None
                try:
                    grab = ev.exclusiveGrabber(ev.point(0))
                except Exception:
                    pass
                self.start = None
                if not self._blocked(grab) and not self.host._fs():
                    self.host.startMove()
                    return True
        return False


class _Curtain(QRasterWindow):
    """Covers the window while it changes size (see Host._smooth)."""

    def __init__(self):
        super().__init__()
        self.setFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                      | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
        self._img = None
        self._bg = QColor(0, 0, 0)
        self._then = None
        self._rect = None
        self._generation = 0

    # It stays shown but see-through and tiny between uses: a window that is shown again first
    # puts its old picture on screen for a frame (the frame from the last switch).
    def show_at(self, l, t, w, h, img, bg, then, fit=True):
        self._generation += 1
        self._img, self._bg, self._then, self._rect, self._fit = img, bg, then, (l, t, w, h), fit
        if not self.isVisible():
            self.setOpacity(0.0)
            self.setVisible(True)
        self.setOpacity(0.0)
        # physical pixels, straight through Win32 (Qt would convert them for the screen's scaling)
        _u.SetWindowPos(int(self.winId()), wintypes.HWND(-1), l, t, w, h, 0x0010 | 0x0040)   # TOPMOST, NOACTIVATE | SHOWWINDOW
        self.update()

    def paintEvent(self, ev):
        p = QPainter(self)
        p.fillRect(QRect(0, 0, self.width(), self.height()), self._bg)
        if self._img is not None and not getattr(self, "_fit", True):
            self._img.setDevicePixelRatio(self.devicePixelRatio())
            p.drawImage(0, 0, self._img)
        elif self._img is not None:
            sz = self._img.size().scaled(self.size(), Qt.KeepAspectRatio)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawImage(QRect((self.width() - sz.width()) // 2, (self.height() - sz.height()) // 2, sz.width(), sz.height()), self._img)
        p.end()
        if self._then is not None and self._img is not None:
            then, self._then = self._then, None
            generation = self._generation
            QTimer.singleShot(0, lambda: self._reveal(then, generation))

    def _reveal(self, then, generation):
        if generation != self._generation:
            return
        flush = _dwm.DwmFlush if _dwm is not None else (lambda: None)
        flush()                                   # the new picture is in the window
        if generation != self._generation:
            return
        self.setOpacity(1.0)
        flush()                                   # ...and on screen: now change the window behind it
        if generation == self._generation:
            then()

    def lift(self):
        # Invalidate even a reveal already queued by paintEvent.
        self._generation += 1
        self._then = None
        self.setOpacity(0.0)
        self._img = None
        _u.SetWindowPos(int(self.winId()), wintypes.HWND(-1), -32000, -32000, 1, 1, 0x0010)


class _FramePaintRelay(QObject):
    def __init__(self, host, serial):
        super().__init__(host)
        self.host = host
        self.serial = serial
        self.active = True

    @Slot()
    def swapped(self):
        if self.active:
            self.host._bridgeFrameOnGui(self.serial)


class Host(QRasterWindow):
    closing = Signal()
    stateChanged = Signal()
    videoRegionChanged = Signal()
    videoRegionPixelsChanged = Signal()
    videoBridgePainted = Signal(int)
    windowTransitionChanged = Signal()

    def __init__(self):
        super().__init__()
        self.setTitle("GoodMPV")
        # No Windows title bar: the interface draws its own (like the mockups). The window keeps
        # its resize frame and caption style underneath, so Snap, Aero shake, the minimise /
        # maximise animations and the drop shadow all still work; WM_NCCALCSIZE below just
        # gives that frame's space to the client area.
        self.setFlags(Qt.Window | Qt.FramelessWindowHint)
        self.setMinimumSize(self.minimumSize().expandedTo(self.minimumSize()))
        self._overlay = None
        self._videoTarget = None
        self._videoTargetTried = False
        self._videoRegionFailed = False
        self._bridgePaintSerial = -1
        self._bridgePaintRelay = None
        self._bridgePaintOverlay = None
        self._bridgePaintCount = 0
        self._bridgePaintEpoch = 0
        self._windowTransitionBusy = False
        self._windowTransitionSerial = 0
        self._windowTransitionApplied = False
        self._windowPaintReady = False
        self._waitSerial = 0
        self.videoBridgePainted.connect(self._windowPaintSettled)
        self._childStamp = None
        self._childRefreshPending = False
        self._childRenewing = False
        self._ovHwnd = 0
        self._appActive = True
        self._nativeSizing = False
        self._systemCursorHandles = {}
        self._cursorRepairT = QTimer(self)
        self._cursorRepairT.setSingleShot(True)
        self._cursorRepairT.setInterval(0)
        self._cursorRepairT.timeout.connect(self._repairResizeCursor)
        # This is the configured Stay on top preference, not the temporary
        # fullscreen foreground priority.
        self._top = False
        self._fullscreenRaised = False
        self._fsLeaseMode = ""
        self._fsForegroundHook = None
        self._fsLocationHook = None
        self._fsWatchCb = None
        self._fsWatchedForeground = 0
        self._fsWatchedRoot = 0
        self._fsContextForeground = 0
        self._fsWatchEpoch = 0
        self._fsWatchPending = False
        self._fsWatchFailed = set()
        self._zOrderBusy = False
        self._zOrderFailed = False
        self._zClosing = False
        self._fsTaskbarTimer = QTimer(self)
        self._fsTaskbarTimer.setInterval(500)
        self._fsTaskbarTimer.timeout.connect(self._repairTaskbarOverlap)
        self._fsMarks = {}
        self._fsMarkFailures = set()
        self._fsMarkBusy = False
        self._fsSettleGeneration = 0
        self._fsSettlePending = False
        self._fsTransition = False
        self._fsWasMaximized = False
        self._fsNormalRect = None
        self._fsPlacement = None
        self._taskbarExecutable = None
        self._taskbarIdentityHwnd = 0
        self._taskbarIdentityBusy = False
        self.windowStateChanged.connect(lambda *_: self._stateChanged())
        self.screenChanged.connect(lambda *_: self._queueFullscreenContextCheck())
        self.activeChanged.connect(self._forwardFocus)
        QGuiApplication.instance().applicationStateChanged.connect(self._appState)

    # ------------------------------------------------------------ hiding the mouse pointer while you watch
    # The video and the interface are separate windows, so a hidden pointer is set app-wide.
    _cursorHidden = False
    _focusPending = False
    _focusClick = False
    _wheeledButtons = 0

    @Slot(int, result=bool)
    def clickScrolled(self, button):
        """True if this button was held through any wheel input since its last press."""
        return bool(self._wheeledButtons & button)

    @Slot(result=bool)
    def focusClick(self):
        """True while handling the press that brought GoodMPV to the front."""
        return self._focusClick

    @Slot(bool)
    def setCursorHidden(self, hide):
        if hide == self._cursorHidden:
            return
        self._cursorHidden = hide
        if hide:
            QGuiApplication.setOverrideCursor(Qt.BlankCursor)
        else:
            QGuiApplication.restoreOverrideCursor()

    # ------------------------------------------------------------ playback progress on the taskbar button
    # Explorer needs relaunch properties on the taskbar's actual top-level HWND
    # (not the owned/child Quick window). Set them before the first visible frame.
    def setTaskbarIdentity(self, executable):
        self._taskbarExecutable = executable
        return self._registerTaskbarIdentity()

    def _registerTaskbarIdentity(self):
        if not self._taskbarExecutable or self._taskbarIdentityBusy:
            return False
        self._taskbarIdentityBusy = True
        try:
            h = int(self.winId())
            # Remember the attempted HWND even if registration fails. The
            # helper can own partially written properties after a COM failure.
            self._taskbarIdentityHwnd = h
            return configure_taskbar(h, self._taskbarExecutable)
        finally:
            self._taskbarIdentityBusy = False

    def _clearTaskbarIdentity(self, final=False):
        h = getattr(self, "_taskbarIdentityHwnd", 0)
        if h and (clear_taskbar(h) or final):
            self._taskbarIdentityHwnd = 0

    def event(self, ev):
        # Qt can recreate a native surface. Never keep properties on a retired
        # HWND or call winId() while it is being destroyed.
        surface = ev.surfaceEventType() if ev.type() == QEvent.PlatformSurface else None
        if surface == QPlatformSurfaceEvent.SurfaceAboutToBeDestroyed:
            if hasattr(self, "_fsMarks"):
                self._cancelFullscreenSettle()
                self._unwatchFullscreen()
                self._markFs(False, final=True)
            self._clearTaskbarIdentity(final=True)
        result = super().event(ev)
        if (surface == QPlatformSurfaceEvent.SurfaceCreated
                and getattr(self, "_taskbarExecutable", None)):
            self._registerTaskbarIdentity()
        return result

    # Windows' own progress bar under the taskbar icon (ITaskbarList3), green while playing,
    # yellow while paused, none in the library.
    _tb = None
    _tbLast = None

    def _taskbar(self):
        if self._tb is None:
            self._tb = False
            try:
                ole = ctypes.windll.ole32
                class GUID(ctypes.Structure):
                    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]
                def guid(s):
                    g = GUID(); ole.CLSIDFromString(ctypes.c_wchar_p(s), ctypes.byref(g)); return g
                clsid, iid = guid("{56FDF344-FD6D-11d0-958A-006097C9A090}"), guid("{ea1afb91-9e28-4b86-90e9-9e9f8a5eefaf}")
                p = ctypes.c_void_p()
                if ole.CoCreateInstance(ctypes.byref(clsid), None, 1, ctypes.byref(iid), ctypes.byref(p)) == 0 and p.value:
                    vt = ctypes.cast(ctypes.cast(p, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
                    fn = lambda i, *args: ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *args)(vt[i])
                    fn(3)(p)                                                         # HrInit
                    self._tb = (p, fn(9, wintypes.HWND, ctypes.c_ulonglong, ctypes.c_ulonglong),   # SetProgressValue
                                fn(10, wintypes.HWND, ctypes.c_int),                 # SetProgressState
                                fn(8, wintypes.HWND, ctypes.c_int))                  # MarkFullscreenWindow
            except Exception as e:
                print("GoodMPV: taskbar progress unavailable:", e)
        return self._tb or None

    @Slot(float, bool)
    def setTaskProgress(self, frac, paused):
        """frac < 0 clears the bar."""
        tb = self._taskbar()
        if tb is None or not self._myHwnd:
            return
        p, setValue, setState = tb[:3]
        state = 0 if frac < 0 else (8 if paused else 2)       # NOPROGRESS / PAUSED / NORMAL
        val = 0 if frac < 0 else int(max(0.0, min(1.0, frac)) * 1000)
        if self._tbLast == (state, val):
            return
        if self._tbLast is None or self._tbLast[0] != state:
            setState(p, self._myHwnd, state)
        if state:
            setValue(p, self._myHwnd, val, 1000)
        self._tbLast = (state, val)

    # ------------------------------------------------------------ painting: black under the video
    def paintEvent(self, ev):
        p = QPainter(self)
        p.fillRect(ev.rect(), QColor(0, 0, 0))
        if self._still is not None:
            sz = self._still.size().scaled(self.size(), Qt.KeepAspectRatio)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawImage(QRect((self.width() - sz.width()) // 2, (self.height() - sz.height()) // 2, sz.width(), sz.height()), self._still)
        p.end()

    # ------------------------------------------------------------ stable native video region
    def videoTargetHwnd(self):
        """Create one nested parent before the single libmpv handle is made."""
        if not self._videoTargetTried:
            self._videoTargetTried = True
            try:
                from .video_target import VideoTarget
                self._videoTarget = VideoTarget(self._hwnd())
                _log("window", "Stable video region ready")
            except (OSError, ValueError):
                # Full playback remains available with the original HWND.
                _log("window", "Mini-player native region unavailable; using full video", "warn")
                self._videoTarget = None
            self.videoRegionChanged.emit()
        target = self._videoTarget
        return target.handle if target is not None and target.valid() else self._hwnd()

    @Property(bool, notify=videoRegionChanged)
    def videoRegionAvailable(self):
        return bool(self._videoTarget is not None and self._videoTarget.valid())

    @Slot()
    def cancelBridgePaint(self):
        overlay = self._bridgePaintOverlay
        relay = self._bridgePaintRelay
        self._bridgePaintEpoch += 1
        self._bridgePaintSerial = -1
        self._bridgePaintOverlay = None
        self._bridgePaintRelay = None
        self._bridgePaintCount = 0
        if relay is not None:
            # Disconnecting does not retract an already queued delivery.
            # Invalidate this immutable receiver first, before any destroy.
            relay.active = False
            if overlay is not None:
                try:
                    overlay.frameSwapped.disconnect(relay.swapped)
                except (RuntimeError, TypeError):
                    pass
            relay.deleteLater()

    @Slot(int)
    def armBridgePaint(self, serial):
        self.cancelBridgePaint()
        overlay = self._overlay
        if (self._zClosing or self._childRenewing or overlay is None
                or not overlay.isExposed()):
            return
        relay = _FramePaintRelay(self, serial)
        self._bridgePaintSerial = serial
        self._bridgePaintOverlay = overlay
        self._bridgePaintRelay = relay
        # Critical: never execute Python on the QQuick render thread. A
        # DirectConnection callback can contend for the GIL while the GUI is
        # inside QQuickWindow.destroy(), which waits for that render thread.
        overlay.frameSwapped.connect(relay.swapped, Qt.QueuedConnection)
        overlay.update()

    @Slot(int)
    def _bridgeFrameOnGui(self, serial):
        if serial != self._bridgePaintSerial or self._bridgePaintOverlay is None:
            return
        self._bridgePaintCount += 1
        if self._bridgePaintCount < 2:
            self._bridgePaintOverlay.update()
            return
        self.cancelBridgePaint()
        self.videoBridgePainted.emit(serial)

    @Property("QVariantList", notify=videoRegionPixelsChanged)
    def videoRegionPixels(self):
        target = getattr(self, "_videoTarget", None)
        return list(target.physical[2:]) if target is not None and target.physical else [0,0]

    def _syncVideoRegion(self):
        target = getattr(self, "_videoTarget", None)
        if target is not None:
            old_size = target.physical[2:] if target.physical else None
            ok = target.sync(self.devicePixelRatio())
            if target.physical and target.physical[2:] != old_size:
                self.videoRegionPixelsChanged.emit()
            if not ok and not self._videoRegionFailed:
                self._videoRegionFailed = True
                _log("window", "Video region placement failed", "warn")
            elif ok:
                self._videoRegionFailed = False

    @Slot(float, float, float, float, bool)
    def setVideoRegion(self, x, y, w, h, full):
        target = self._videoTarget
        if target is None:
            return
        old_size = target.physical[2:] if target.physical else None
        ok = target.set_region(x, y, w, h, full, self.devicePixelRatio())
        if target.physical and target.physical[2:] != old_size:
            self.videoRegionPixelsChanged.emit()
        if not ok and not self._videoRegionFailed:
            self._videoRegionFailed = True
            _log("window", "Video region placement failed", "warn")
        elif ok:
            self._videoRegionFailed = False

    def _videoRegionAtQtPoint(self, global_point):
        """Whether this Qt global press belongs to the restricted video UI.

        Map through the actual overlay (logical coordinates, including mixed
        monitor DPI) rather than interpreting global Qt points as Win32 pixels.
        Full playback/ordinary Library retain their existing drag behavior.
        """
        target = getattr(self, "_videoTarget", None)
        overlay = self._overlay
        if target is None or target.full or not target.logical or overlay is None:
            return False
        try:
            p = overlay.mapFromGlobal(global_point.toPoint() if hasattr(global_point, "toPoint") else global_point)
            x, y, w, h = target.logical
            return x - 0.5 <= p.x() < x + w + 0.5 and y - 0.5 <= p.y() < y + h + 0.5
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return False

    def _videoRegionAtPhysicalPoint(self, x, y, client_origin):
        """Use the exact placed Win32 rectangle for cursor handoff."""
        target = getattr(self, "_videoTarget", None)
        if target is None or target.full or not target.physical:
            return False
        l, t, w, h = target.physical
        px, py = x - client_origin.x, y - client_origin.y
        return l <= px < l + w and t <= py < t + h

    @Slot()
    def leaveFullscreenForLibrary(self):
        # The mini animation owns the visual transition; release all native
        # fullscreen marks and restore the prior maximized/normal placement.
        if self._fs() and not self._windowTransitionBusy:
            self._leaveFs()

    # ------------------------------------------------------------ the interface window
    # One-window mode (Settings > Advanced > Experimental): the interface is a see-through CHILD
    # window inside this one, above mpv's own child. Windows then sees one window with video and
    # interface together, so Alt+Tab and the taskbar show the real thing.
    oneWindow = False

    def attach(self, overlay):
        self._overlay = overlay
        overlay.activeChanged.connect(self._queueFullscreenZOrder)
        if self.oneWindow:
            self._attachChild(overlay)
            return
        overlay.setFlags(Qt.Tool | Qt.FramelessWindowHint)
        overlay.setTransientParent(self)
        overlay.show()
        self._syncVideoRegion()
        self._ovHwnd = int(overlay.winId())
        self._myHwnd = int(self.winId())
        # Make it a real Win32 owned window (Qt only does that when the parent is set before the
        # window exists): owned windows always stay above their owner, minimise and restore with
        # it, and have no taskbar button of their own.
        _u.SetWindowLongPtrW(self._ovHwnd, -8, self._myHwnd)          # GWLP_HWNDPARENT = owner
        self._drag = _DragToMove(self, overlay)
        overlay.installEventFilter(self._drag)
        self._filter = _EdgeFilter(self)
        QGuiApplication.instance().installNativeEventFilter(self._filter)
        self._sync()
        self._updateFullscreenZOrder()
        overlay.requestActivate()

    def _attachChild(self, overlay):
        self._myHwnd = int(self.winId())
        overlay.setFlags(Qt.Window | Qt.FramelessWindowHint)
        self._newChild()
        self._drag = _DragToMove(self, overlay)
        overlay.installEventFilter(self._drag)
        self._filter = _EdgeFilter(self)
        QGuiApplication.instance().installNativeEventFilter(self._filter)
        # mpv makes its own video window inside ours when playback starts, on top of ours:
        # put the interface back on top the moment it appears (and check now and then).
        self._winHookCb = _WinEventProc(self._onWinEvent)
        self._winHook = _u.SetWinEventHook(0x8000, 0x8002, None, self._winHookCb, os.getpid(), 0, 0)  # CREATE..SHOW, out of context
        self._topT = QTimer(self); self._topT.setInterval(500); self._topT.timeout.connect(self._keepOnTop); self._topT.start()
        self._resizeT = QTimer(self); self._resizeT.setSingleShot(True); self._resizeT.setInterval(0)
        self._resizeT.timeout.connect(self._renewChild)
        self._updateFullscreenZOrder()
        overlay.requestActivate()

    def _newChild(self):
        """(Re)make only the interface's native child, not the video target."""
        if self._childRenewing or self._zClosing:
            return
        self._childRenewing = True
        ov = self._overlay
        pending = self._bridgePaintSerial
        # A retiring HWND can never certify a new frame. Disarm BEFORE
        # Qt waits for its render thread inside destroy/reparent.
        self.cancelBridgePaint()
        epoch = self._bridgePaintEpoch
        if self._windowTransitionBusy:
            self._windowPaintReady = False
            self._waitOk = 0
        try:
            hadFocus = ov.isActive() if self._ovHwnd else True
            self._retireFullscreenMark(self._ovHwnd)
            self._ovHwnd = 0
            ov.destroy()
            ov.setParent(self)
            ov.setGeometry(0, 0, self.width(), self.height())
            ov.show()
            self._ovHwnd = int(ov.winId())
            self._childSize = (self.width(), self.height())
            self._childStamp = self._overlaySurfaceStamp()
            self._queueResizeCursorRepair()
            _log("window", f"Interface window made at {self._childSize[0]}x{self._childSize[1]}")
            self._keepOnTop()
            if hadFocus and self.isActive():
                ov.requestActivate()
        finally:
            self._childRenewing = False
        # Preserve an existing mini prepaint request only if QML did not
        # cancel/supersede it during the recreation. Native curtain proof is
        # separately armed by _waitTick after the final child is attached.
        if pending >= 0 and epoch == self._bridgePaintEpoch and self._ovHwnd and not self._zClosing:
            self.armBridgePaint(pending)

    def _overlaySurfaceStamp(self):
        rc = wintypes.RECT()
        physical = None
        if self._myHwnd and _u.GetClientRect(self._myHwnd, ctypes.byref(rc)):
            physical = (rc.right - rc.left, rc.bottom - rc.top)
        return ((self.width(), self.height()), physical, float(self.devicePixelRatio()),
                bool(self._fs()))

    def _childSurfaceStable(self):
        if not self.oneWindow:
            return True
        return bool(self._ovHwnd and not self._childRenewing and not self._fsTransition
                    and not self._childRefreshPending
                    and (not hasattr(self, "_resizeT") or not self._resizeT.isActive())
                    and self._childStamp == self._overlaySurfaceStamp())

    def _renewChild(self, force=False):
        # The old size-only guard missed actual same-size fullscreen
        # FRAMECHANGED. Recreate once, from this deferred GUI resize task,
        # never synchronously inside the native fullscreen placement stack.
        if self._zClosing or self._childRenewing or self._fsTransition:
            return
        if self.oneWindow and self._overlay is not None and self._ovHwnd:
            refresh = force or self._childRefreshPending or self._childStamp != self._overlaySurfaceStamp()
            self._childRefreshPending = False
            if refresh:
                self._newChild()

    def _refreshFullscreenChild(self):
        # Even identical physical sizes can require a fresh native alpha
        # surface. Coalesce native resize notifications and explicit
        # fullscreen refresh in the same zero-delay, GUI-only task.
        if self.oneWindow and self._overlay is not None and self._ovHwnd and not self._zClosing:
            self._childRefreshPending = True
            self._windowPaintReady = False
            if hasattr(self, "_resizeT"):
                self._resizeT.start()

    def _onWinEvent(self, hook, event, hwnd, idObject, idChild, thread, time):
        if idObject == 0 and hwnd and self._ovHwnd and hwnd != self._ovHwnd and _u.GetParent(hwnd) == self._myHwnd:
            QTimer.singleShot(0, self._keepOnTop)

    def _keepOnTop(self):
        if self._ovHwnd and _u.GetWindow(self._myHwnd, 5) != self._ovHwnd:         # GW_CHILD: the topmost child
            _u.SetWindowPos(self._ovHwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | SWP_NOACTIVATE)   # HWND_TOP

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if self.oneWindow and self._ovHwnd and not self._childRenewing and not self._zClosing:
            self._overlay.setGeometry(0, 0, self.width(), self.height())
            self._resizeT.start()

    _myHwnd = 0

    def _hwnd(self):
        # cached: asking Qt for winId() after the window closed would make it create a new one
        return self._myHwnd or int(self.winId())

    def _sync(self):
        """Put the interface exactly over our client area, in physical pixels."""
        if not self._ovHwnd or self.oneWindow:
            return
        h = self._hwnd()
        rc = wintypes.RECT()
        _u.GetClientRect(h, ctypes.byref(rc))
        pt = wintypes.POINT(0, 0)
        _u.ClientToScreen(h, ctypes.byref(pt))
        _u.SetWindowPos(self._ovHwnd, None, pt.x, pt.y, rc.right - rc.left, rc.bottom - rc.top,
                        SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOOWNERZORDER)

    def showEvent(self, ev):
        super().showEvent(ev)
        if not getattr(self, "_styled", False):
            self._styled = True
            h = int(self.winId())
            st = _u.GetWindowLongPtrW(h, GWL_STYLE)
            _u.SetWindowLongPtrW(h, GWL_STYLE, st | WS_CAPTION | WS_THICKFRAME | WS_MINIMIZEBOX | WS_MAXIMIZEBOX | WS_SYSMENU)
            _u.SetWindowPos(h, None, 0, 0, 0, 0, 0x0001 | 0x0002 | SWP_NOZORDER | SWP_NOACTIVATE | 0x0020)  # FRAMECHANGED
            if not self.oneWindow:
                self._iconic(h)

    def nativeEvent(self, eventType, message):
        try:
            msg = wintypes.MSG.from_address(int(message))
        except Exception:
            return False, 0
        m = msg.message
        if m == WM_NCCALCSIZE and msg.wParam:
            # Whole window is client area. Maximised windows hang their invisible frame off the
            # screen edges, so clip to the monitor's work area then.
            # Fullscreen uses an unmaximized native window covering the monitor;
            # a zoomed outer HWND still belongs to the maximized work area.
            if _u.IsZoomed(msg.hWnd):
                p = _NCCALCSIZE_PARAMS.from_address(msg.lParam)
                mi = _MONITORINFO(); mi.cbSize = ctypes.sizeof(_MONITORINFO)
                _u.GetMonitorInfoW(_u.MonitorFromWindow(msg.hWnd, 2), ctypes.byref(mi))
                p.rgrc[0] = mi.rcWork
            return True, 0
        if m == WM_NCHITTEST:
            return True, self._hit(msg.lParam)
        if m == WM_ENTERSIZEMOVE:
            self._nativeSizing = True
            self._cursorRepairT.stop()
        elif m in (WM_EXITSIZEMOVE, WM_CANCELMODE):
            self._nativeSizing = False
            self._queueResizeCursorRepair()
        elif m == WM_CAPTURECHANGED:
            self._queueResizeCursorRepair()
        elif m == WM_SETCURSOR and (msg.lParam & 0xFFFF) == HTCLIENT:
            if self._repairResizeCursor():
                return True, 1                       # Win32: cursor was set
        if m == WM_DWMSENDICONICTHUMBNAIL:
            self._sendThumb(msg.hWnd, (msg.lParam >> 16) & 0xFFFF, msg.lParam & 0xFFFF)
            return True, 0
        if m == WM_DWMSENDICONICLIVEPREVIEWBITMAP:
            self._sendPeek(msg.hWnd)
            return True, 0
        if m in (WM_MOVE, WM_SIZE, WM_WINDOWPOSCHANGED):
            self._syncVideoRegion()
            self._sync()
            if not self._nativeSizing:
                self._queueResizeCursorRepair()
            if m in (WM_MOVE, WM_SIZE) and not self._zOrderBusy:
                self._queueFullscreenContextCheck()
        elif m == WM_DISPLAYCHANGE:
            self._queueFullscreenContextCheck()
        elif m == WM_NCACTIVATE and not msg.wParam and self._appActive and not self.oneWindow:
            # The interface window took focus: keep our title bar looking active.
            return True, _u.DefWindowProcW(msg.hWnd, m, 1, msg.lParam)
        return False, 0

    # ------------------------------------------------------------ taskbar preview
    # Windows makes the taskbar preview from this window only, but what you see is drawn by the
    # interface window on top (the library, the controls). So we hand Windows the picture
    # ourselves: the interface over the current video frame.
    _shot = None

    def _iconic(self, h):
        if _dwm is None:
            return
        on = ctypes.c_int(1)
        try:
            _dwm.DwmSetWindowAttribute(wintypes.HWND(h), 7, ctypes.byref(on), 4)    # FORCE_ICONIC_REPRESENTATION
            _dwm.DwmSetWindowAttribute(wintypes.HWND(h), 10, ctypes.byref(on), 4)   # HAS_ICONIC_BITMAP
        except Exception:
            return
        self._thumbT = QTimer(self)
        self._thumbT.setInterval(1500)            # a preview that's open keeps up with the video
        self._thumbT.timeout.connect(lambda: _dwm.DwmInvalidateIconicBitmaps(wintypes.HWND(self._hwnd())))
        self._thumbT.start()

    def _picture(self):
        """The window as you see it, or the last one we made (minimised windows can't be drawn)."""
        from PySide6.QtGui import QImage
        ov = self._overlay
        ui = None
        if ov is not None and ov.isExposed() and ov.width() > 0:
            try:
                ui = ov.grabWindow()
            except Exception:
                ui = None
        if ui is None or ui.isNull():
            return self._shot if self._shot is not None else self._fallback()
        img = QImage(ui.size(), QImage.Format_ARGB32_Premultiplied)
        img.fill(QColor(0, 0, 0))
        p = QPainter(img)
        frame = None
        try:
            frame = self.grabFrame() if self.grabFrame is not None else None
        except Exception:
            frame = None
        frame = frame or self._still
        if (frame is None or frame.isNull()) and not self._hasContent(ui):
            p.end()                               # nothing playing and the grab came back blank
            return self._shot if self._shot is not None else self._fallback()
        if frame is not None and not frame.isNull():
            target_rect = QRect(0, 0, img.width(), img.height())
            target = self._videoTarget
            if target is not None and not target.full and target.physical:
                rc = wintypes.RECT()
                if _u.GetClientRect(self._hwnd(), ctypes.byref(rc)) and rc.right > 0 and rc.bottom > 0:
                    x, y, w, h = target.physical
                    sx, sy = img.width() / rc.right, img.height() / rc.bottom
                    target_rect = QRect(round(x*sx), round(y*sy), max(1, round(w*sx)), max(1, round(h*sy)))
            sz = frame.size().scaled(target_rect.size(), Qt.KeepAspectRatio)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawImage(QRect(target_rect.x() + (target_rect.width() - sz.width()) // 2,
                              target_rect.y() + (target_rect.height() - sz.height()) // 2,
                              sz.width(), sz.height()), frame)
        p.drawImage(0, 0, ui)
        p.end()
        if img.width() > 1600:                    # plenty for a taskbar picture, a third of the memory
            img = img.scaledToWidth(1600, Qt.SmoothTransformation)
        self._shot = img
        return img

    @staticmethod
    def _hasContent(ui):
        """False for a grab that came back blank (fully transparent): sending it would show black."""
        w, h = ui.width(), ui.height()
        for i in range(1, 8):
            for j in range(1, 8):
                if ui.pixelColor(w * i // 8, h * j // 8).alpha() > 0:
                    return True
        return False

    def _fallback(self):
        """No picture of the window yet: the GoodMPV logo on the library colour, never plain black."""
        from PySide6.QtGui import QImage
        img = QImage(640, 360, QImage.Format_ARGB32_Premultiplied)
        img.fill(QColor("#0F0F12"))
        p = QPainter(img)
        self.icon().paint(p, QRect(320 - 48, 180 - 48, 96, 96))
        p.end()
        return img

    def _send(self, h, img, peek):
        hb = _hbitmap(img)
        if not hb:
            return
        try:
            if peek:
                r = _dwm.DwmSetIconicLivePreviewBitmap(wintypes.HWND(h), ctypes.c_void_p(hb), None, 0)
            else:
                r = _dwm.DwmSetIconicThumbnail(wintypes.HWND(h), ctypes.c_void_p(hb), 0)
            if _THUMBLOG:
                print("thumb sent", "peek" if peek else "small", img.width(), img.height(), hex(r & 0xFFFFFFFF), flush=True)
        finally:
            _g32.DeleteObject(ctypes.c_void_p(hb))

    def _sendThumb(self, h, mw, mh):
        img = self._picture()
        if _THUMBLOG:
            print("thumb asked", mw, mh, "have", None if img is None else (img.width(), img.height()), flush=True)
        if img is None or not mw or not mh:
            return
        self._send(h, img.scaled(mw, mh, Qt.KeepAspectRatio, Qt.SmoothTransformation), False)

    def _sendPeek(self, h):
        img = self._picture()
        if img is None:
            return
        rc = wintypes.RECT()
        _u.GetClientRect(h, ctypes.byref(rc))
        w, hh = rc.right - rc.left, rc.bottom - rc.top
        if w > 0 and hh > 0 and (img.width(), img.height()) != (w, hh):
            img = img.scaled(w, hh, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        self._send(h, img, True)

    def _appState(self, state):
        active = state == Qt.ApplicationActive
        changed = active != self._appActive
        self._appActive = active
        if changed:
            # A genuine activation gets a new full settling window, not the
            # tail of a previous focus transition's generation.
            self._cancelFullscreenSettle()
            # On another monitor we can remain fullscreen/topmost without
            # taking focus; on this monitor we must expose the new foreground.
            self._watchFullscreen()
            self._updateFullscreenZOrder(force=active)
            self._queueFullscreenContextCheck()
            if self._fullscreenPriority():
                self._queueFullscreenZOrder()
        if not active and not self.oneWindow and self.isVisible() and not (self.windowStates() & Qt.WindowMinimized):
            try:
                self._picture()                   # leaving GoodMPV (Alt+Tab, a click elsewhere): keep a fresh picture
            except Exception:
                pass
        if not changed:
            return
        if self._ovHwnd and not self.oneWindow and self.isVisible():
            _u.SendMessageW(self._hwnd(), WM_NCACTIVATE, 1 if active else 0, 0)

    def _forwardFocus(self):
        # Clicking our title bar or the taskbar button activates us: hand the keyboard to the interface.
        if self.isActive() and self._overlay is not None:
            self._overlay.requestActivate()
        self._queueFullscreenZOrder()

    def _sx(self): return self.x()
    def _sy(self): return self.y()

    def closeEvent(self, ev):
        self.closing.emit()
        self._zClosing = True
        self._cancelWindowTransition()
        self.cancelBridgePaint()
        if hasattr(self, "_resizeT"):
            self._resizeT.stop()
        self._cursorRepairT.stop()
        self._cancelFullscreenSettle()
        self._unwatchFullscreen()
        self._updateFullscreenZOrder()
        self._markFs(False, final=True)
        if getattr(self, "_winHook", None):
            _u.UnhookWinEvent(self._winHook); self._winHook = None
        self._ovHwnd = 0
        self._taskbarExecutable = None
        self._clearTaskbarIdentity()
        super().closeEvent(ev)
        if self._overlay is not None:
            self._overlay.close()
        # The curtain stays "shown" (tiny, see-through) between uses, so Qt would think a window
        # is still open and keep GoodMPV running in the background: close it and quit.
        if self._curtain is not None:
            self._curtain.close()
        QTimer.singleShot(0, QGuiApplication.instance().quit)

    # ------------------------------------------------------------ resizing at the edges
    EDGE = 6

    def _edgeAt(self, x, y, rect=None):
        """Win32 hit code for a screen point near our border, or 0."""
        if self._fs() or self._max():
            return 0
        rc = rect if rect is not None else wintypes.RECT()
        if rect is None and not _u.GetWindowRect(self._hwnd(), ctypes.byref(rc)):
            return 0
        # A far-away point is never a resize edge. The Win32 message carries
        # physical screen pixels, including negative monitor coordinates.
        if not (rc.left <= x < rc.right and rc.top <= y < rc.bottom):
            return 0
        e = max(1, round(self.EDGE * self.devicePixelRatio()))
        l, r = x < rc.left + e, x >= rc.right - e
        t, b = y < rc.top + e, y >= rc.bottom - e
        return {(1, 0, 1, 0): 13, (0, 1, 1, 0): 14, (1, 0, 0, 1): 16, (0, 1, 0, 1): 17,
                (1, 0, 0, 0): 10, (0, 1, 0, 0): 11, (0, 0, 1, 0): 12, (0, 0, 0, 1): 15}.get((l, r, t, b), 0)

    @staticmethod
    def _screenPoint(lparam):
        return ctypes.c_short(lparam & 0xFFFF).value, ctypes.c_short((lparam >> 16) & 0xFFFF).value

    def _hit(self, lparam=None):
        if lparam is not None:
            x, y = self._screenPoint(lparam)
        else:
            pt = wintypes.POINT()
            if not _u.GetCursorPos(ctypes.byref(pt)):
                return HTCLIENT
            x, y = pt.x, pt.y
        return self._edgeAt(x, y) or HTCLIENT

    def _systemCursor(self, ident):
        if ident not in self._systemCursorHandles:
            self._systemCursorHandles[ident] = _u.LoadCursorW(None, ctypes.c_void_p(ident))
        return self._systemCursorHandles[ident]

    def _pointerWindow(self, hwnd):
        """The Qt window over a native hit HWND, never a foreign top-level."""
        if not hwnd or not self._myHwnd:
            return None
        if self._ovHwnd and self._overlay is not None and (hwnd == self._ovHwnd or _u.IsChild(self._ovHwnd, hwnd)):
            return self._overlay
        if hwnd == self._myHwnd or _u.IsChild(self._myHwnd, hwnd):
            return self
        return None

    def _repairResizeCursor(self):
        """Restore a stale native sizing handle only inside our actual client.

        Qt Quick may cache its intended cursor (arrow, hand, text, etc.) while
        the other HWND's non-client resize loop installed a system resize
        cursor. Reapplying that exact standard Qt shape closes the ownership
        gap without overriding hover events, custom cursors, or playback hide.
        """
        if (self._zClosing or not self._myHwnd or self._nativeSizing
                or self._cursorHidden or self._min()):
            return False
        current = _u.GetCursor()
        if not current or current not in {self._systemCursor(i) for i in _SIZE_CURSOR_IDS}:
            return False
        if _u.GetCapture():
            return False
        pt, outer = wintypes.POINT(), wintypes.RECT()
        if not (_u.GetCursorPos(ctypes.byref(pt)) and
                _u.GetWindowRect(self._myHwnd, ctypes.byref(outer))):
            return False
        if (not (outer.left <= pt.x < outer.right and outer.top <= pt.y < outer.bottom)
                or self._edgeAt(pt.x, pt.y, outer)):
            return False
        rc, origin = wintypes.RECT(), wintypes.POINT(0, 0)
        if not (_u.GetClientRect(self._myHwnd, ctypes.byref(rc)) and
                _u.ClientToScreen(self._myHwnd, ctypes.byref(origin))):
            return False
        if not (origin.x + rc.left <= pt.x < origin.x + rc.right and
                origin.y + rc.top <= pt.y < origin.y + rc.bottom):
            return False
        # An inner mini resize grip intentionally uses the same system
        # sizing cursors as a native border. Qt owns those hover shapes;
        # only repair stale handles after the pointer leaves the mini.
        if self._videoRegionAtPhysicalPoint(pt.x, pt.y, origin):
            return False
        under = _u.WindowFromPoint(pt)
        window = self._pointerWindow(under)
        if window is None:
            return False
        cursor = QGuiApplication.overrideCursor() or window.cursor()
        # Blank/custom and intentional Qt resize shapes aren't stale, and
        # must remain under Qt's control. These are just ordinary client shapes.
        wanted_id = _CLIENT_CURSOR_IDS.get(cursor.shape())
        wanted = self._systemCursor(wanted_id) if wanted_id else None
        if not wanted or wanted == current:
            return False
        # A geometry/activation callback can occur while another app is taking
        # over; never impose our client's cursor on another HWND.
        final = wintypes.POINT()
        if (_u.GetCapture() or self._nativeSizing or self._cursorHidden
                or not _u.GetCursorPos(ctypes.byref(final))
                or (final.x, final.y) != (pt.x, pt.y)
                or _u.WindowFromPoint(final) != under or _u.GetCursor() != current):
            return False
        _u.SetCursor(wanted)
        _log("window", "Cleared leftover native resize cursor.")
        return True

    def _queueResizeCursorRepair(self):
        """One deferred handoff after window geometry/state changes, no polling."""
        if (self._myHwnd and not self._zClosing and not self._nativeSizing
                and not self._cursorRepairT.isActive()):
            self._cursorRepairT.start()

    def nativeEventFilter(self, eventType, message):
        """App-wide filter: lets the border of the interface window fall through to us, so
        Windows resizes us with its own cursors and Snap behaviour."""
        try:
            msg = wintypes.MSG.from_address(int(message))
        except Exception:
            return False, 0
        if msg.message == WM_ACTIVATE and msg.hWnd in (self._myHwnd, self._ovHwnd):
            self._queueFullscreenZOrder()
        if self._ovHwnd and msg.hWnd == self._ovHwnd:
            if msg.message == WM_SETCURSOR and (msg.lParam & 0xFFFF) == HTCLIENT:
                if self._repairResizeCursor():
                    return True, 1                   # only the cursor message, never mouse motion
            elif msg.message == WM_MOUSEMOVE:
                # The handoff can have skipped a client WM_SETCURSOR when Qt
                # already cached that shape. Let normal hover delivery follow.
                self._repairResizeCursor()
        # Windows asks this before a click brings a window forward: remember when another app was in
        # front, so that click only focuses GoodMPV and doesn't also pause the video.
        if msg.message == WM_MOUSEACTIVATE:
            pid = wintypes.DWORD()
            _u.GetWindowThreadProcessId(wintypes.HWND(_u.GetForegroundWindow()), ctypes.byref(pid))
            self._focusPending = pid.value != os.getpid()
        elif msg.message in (WM_LBUTTONDOWN, WM_LBUTTONDBLCLK, WM_RBUTTONDOWN, WM_RBUTTONDBLCLK):
            self._focusClick, self._focusPending = self._focusPending, False
        if msg.message == WM_NCHITTEST and msg.hWnd == self._ovHwnd and self._ovHwnd:
            x, y = self._screenPoint(msg.lParam)
            if self._edgeAt(x, y):
                return True, HTTRANSPARENT
        return False, 0

    @Slot()
    def startMove(self):
        """Hand the drag to Windows (from a press in the interface): moves us with Snap."""
        if self._fs():
            return
        pt = wintypes.POINT()
        _u.GetCursorPos(ctypes.byref(pt))
        _u.ReleaseCapture()
        _u.PostMessageW(self._hwnd(), WM_NCLBUTTONDOWN, HTCAPTION, (pt.y << 16) | (pt.x & 0xFFFF))

    @Slot()
    def toggleMaximized(self):
        """The square button and double-click. From fullscreen it goes back to a normal window."""
        if self._fsTransition or self._windowTransitionBusy:
            return
        h = self._hwnd()
        mi = _MONITORINFO(); mi.cbSize = ctypes.sizeof(_MONITORINFO)
        _u.GetMonitorInfoW(_u.MonitorFromWindow(h, 2), ctypes.byref(mi))
        if self._max() and not self._fs():
            target = self._normalRect(mi)                 # restoring: back to its normal size and spot
        elif self._fs():
            target = self._fsNormalRect if self._fsWasMaximized else self._fsRect
        else:
            w = mi.rcWork; target = (w.left, w.top, w.right, w.bottom)
        # Windows' own grow/shrink animation would play over the curtain: off for this one change
        self._noAnim(True)
        self._smooth(self._toggleMax, target)
        QTimer.singleShot(900, lambda: self._noAnim(False))

    def _noAnim(self, off):
        if _dwm is None:
            return
        v = ctypes.c_int(1 if off else 0)
        try:
            _dwm.DwmSetWindowAttribute(wintypes.HWND(self._hwnd()), 3, ctypes.byref(v), 4)   # TRANSITIONS_FORCEDISABLED
        except Exception:
            pass

    def _placement(self):
        wp = _WINDOWPLACEMENT(); wp.length = ctypes.sizeof(wp)
        return wp if _u.GetWindowPlacement(self._hwnd(), ctypes.byref(wp)) else None

    @staticmethod
    def _rectTuple(r):
        return r.left, r.top, r.right, r.bottom

    def _nativeRect(self):
        rc = wintypes.RECT()
        return self._rectTuple(rc) if _u.GetWindowRect(self._hwnd(), ctypes.byref(rc)) else None

    def _nativeClientRect(self):
        h = self._hwnd()
        rc, pt = wintypes.RECT(), wintypes.POINT(0, 0)
        if not _u.GetClientRect(h, ctypes.byref(rc)) or not _u.ClientToScreen(h, ctypes.byref(pt)):
            return None
        return pt.x + rc.left, pt.y + rc.top, pt.x + rc.right, pt.y + rc.bottom

    def _normalRect(self, mi):
        wp = self._placement()
        if wp is None:
            return None
        dx, dy = mi.rcWork.left - mi.rcMonitor.left, mi.rcWork.top - mi.rcMonitor.top   # workspace -> screen
        r = wp.rc
        return (r.left + dx, r.top + dy, r.right + dx, r.bottom + dy)

    # Changing size (fullscreen on/off): until the video and the interface have drawn at the new
    # size, Windows shows whatever was in the window before: the video small in a corner, or a
    # piece of the big picture in the small window. So a "curtain" goes up first: a window on top
    # of everything, at the new size, showing the current frame scaled to fit. The real window
    # changes size behind it, and the curtain comes down once mpv has drawn at the new size.
    grabFrame = None
    videoSize = None          # () -> (w, h) mpv is drawing at now, or None while nothing plays
    _still = None
    _curtain = None

    @Property(bool, notify=windowTransitionChanged)
    def windowTransitionBusy(self):
        return self._windowTransitionBusy

    def _windowPaintSettled(self, serial):
        if self._windowTransitionBusy and serial == -1000-self._windowTransitionSerial:
            self._windowPaintReady = self._childSurfaceStable()

    def _armWindowPaintWhenStable(self):
        if not self._windowTransitionBusy or self._zClosing:
            return
        if self._overlay is None:
            self._windowPaintReady = True
            return
        if not self._childSurfaceStable():
            self._windowPaintReady = False
            return
        if not self._windowPaintReady and self._bridgePaintSerial == -1:
            self.armBridgePaint(-1000-self._windowTransitionSerial)

    def _finishWindowTransition(self, serial):
        if serial != self._windowTransitionSerial or not self._windowTransitionBusy:
            return
        if hasattr(self, "_waitT"):
            self._waitT.stop()
        if self._bridgePaintSerial == -1000-serial:
            self.cancelBridgePaint()
        if self._curtain is not None:
            self._curtain.lift()
        self._windowTransitionBusy = False
        self._windowTransitionApplied = False
        self._waitSerial = 0
        self.windowTransitionChanged.emit()
        if not self._zClosing:
            self._queueResizeCursorRepair()
            self._updateFullscreenZOrder(force=True)
            self._cancelFullscreenSettle()
            self._queueFullscreenZOrder()

    def _cancelWindowTransition(self):
        if self._windowTransitionBusy:
            self._finishWindowTransition(self._windowTransitionSerial)
        self._windowTransitionSerial += 1

    def _smooth(self, change, target=None):
        # Reserve from the first request, not merely the synchronous native
        # enter/leave. A burst cannot replace the curtain's paint callback
        # or alternate stale fullscreen changes at the same dimensions.
        if self._windowTransitionBusy or self._zClosing:
            return
        self._windowTransitionSerial += 1
        serial = self._windowTransitionSerial
        self._windowTransitionBusy = True
        self._windowTransitionApplied = False
        self._windowPaintReady = False
        self.windowTransitionChanged.emit()
        if serial != self._windowTransitionSerial or not self._windowTransitionBusy or self._zClosing:
            return
        if target is None or self._overlay is None:
            try:
                change()
            finally:
                self._finishWindowTransition(serial)
            return
        frame = None
        try:
            frame = self.grabFrame() if self.grabFrame is not None and (self._videoTarget is None or self._videoTarget.full) else None
        except Exception:
            frame = None
        img = None
        l, t, r, b = target
        w, h = r - l, b - t
        fit = True
        if self._videoTarget is not None and not self._videoTarget.full:
            try:
                img = self._picture()                     # library + floating video, not a full video curtain
            except Exception:
                img = None
            bg = QColor(0x0F, 0x0F, 0x12)
            fit = False
        elif frame is not None and not frame.isNull():
            img = frame
            bg = QColor(0, 0, 0)
        else:
            try:
                img = self._overlay.grabWindow()
            except Exception:
                img = None
            bg = QColor(0x0F, 0x0F, 0x12)
            fit = False
        if serial != self._windowTransitionSerial or not self._windowTransitionBusy or self._zClosing:
            return
        if img is None or img.isNull() or w <= 0 or h <= 0:
            self._afterCurtain(serial, change, w, h)
            return
        if self._curtain is None:
            self._curtain = _Curtain()
        try:
            self._curtain.show_at(l, t, w, h, img, bg, lambda: self._afterCurtain(serial, change, w, h), fit)
        except Exception:
            self._afterCurtain(serial, change, w, h)
            return
        # Unexposed/minimized surfaces may never paint the curtain. Do not
        # strand a queued action or allow its delayed reveal afterward.
        QTimer.singleShot(350, self, lambda: self._curtainStartDeadline(serial, change, w, h))

    def _curtainStartDeadline(self, serial, change, w, h):
        if serial != self._windowTransitionSerial or not self._windowTransitionBusy or self._windowTransitionApplied:
            return
        if self._curtain is not None:
            self._curtain.lift()
        self._afterCurtain(serial, change, w, h)

    def _afterCurtain(self, serial, change, w, h):
        if serial != self._windowTransitionSerial or not self._windowTransitionBusy or self._windowTransitionApplied:
            return
        self._windowTransitionApplied = True
        try:
            change()
        except Exception:
            self._finishWindowTransition(serial)
            return
        if serial != self._windowTransitionSerial or not self._windowTransitionBusy or self._zClosing:
            return
        self._waitN = 0
        self._waitOk = 0
        if not hasattr(self, "_waitT"):
            self._waitT = QTimer(self); self._waitT.setInterval(16); self._waitT.timeout.connect(self._waitTick)
        self._waitWant = (w, h)
        self._waitSerial = serial
        self._windowPaintReady = self._overlay is None
        # A native state change schedules deferred child renewal. Do not
        # arm frame proof on that retiring surface, even for idle Library.
        self._waitT.start()

    def _waitTick(self):
        """Release only after actual output size and fresh interface frames."""
        serial = self._waitSerial
        if serial != self._windowTransitionSerial or not self._windowTransitionBusy:
            self._waitT.stop()
            return
        self._waitN += 1
        self._armWindowPaintWhenStable()
        size = None
        try:
            size = self.videoSize() if self.videoSize is not None else None
        except Exception:
            # An unavailable size is not evidence of a drawn active video.
            size = (0,0)
        want = self._waitWant
        if self._videoTarget is not None and self._videoTarget.physical:
            want = self._videoTarget.physical[2:]
        ok = size is None or (size[0] > 0 and size[1] > 0 and abs(size[0]-want[0])<=2 and abs(size[1]-want[1])<=2)
        self._waitOk = self._waitOk + 1 if ok else 0
        if (self._waitOk >= 4 and self._windowPaintReady) or self._waitN >= 75:
            self._finishWindowTransition(serial)

    def _mpvWindows(self):
        out = []
        cb = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)(
            lambda h, _: out.append(h) or True)
        _u.EnumChildWindows(self._hwnd(), cb, 0)
        return out

    def _toggleMax(self):
        if self._fs():                       # square button in fullscreen: back to a normal window
            self._leaveFs()
            if self._max():
                self.showNormal()
            return
        self.showNormal() if self._max() else self.showMaximized()

    # ------------------------------------------------------------ which monitor
    def screenKey(self):
        from .settings import screen_key
        return screen_key(self.screen())

    @Slot(str, int, int, "QVariant", "QVariant", str)
    def placeOn(self, choice, w, h, x, y, last):
        """Startup placement. choice: 'last' (monitor and spot it was closed on), 'primary', or a monitor id."""
        from .settings import screen_key
        app = QGuiApplication.instance()
        screens = app.screens()
        want = last if choice == "last" else choice
        scr = next((s for s in screens if screen_key(s) == want), None) if want != "primary" else None
        if scr is None and want and want != "primary":            # same monitor, but its serial changed
            scr = next((s for s in screens if s.name() == want.split("|")[0]), None)
        scr = scr or app.primaryScreen()
        if os.environ.get("GOODMPV_TESTSCREEN"):                   # test copies only: stay off the monitor in use
            scr = next((s for s in screens if os.environ["GOODMPV_TESTSCREEN"] in s.name()), scr)
            choice = "test"
        a = scr.availableGeometry()
        w = max(self.minimumWidth(), min(int(w), int(a.width() * 0.95)))
        h = max(self.minimumHeight(), min(int(h), int(a.height() * 0.9)))
        if choice == "last" and x is not None and y is not None and a.contains(QRect(int(x), int(y), w, h)):
            px, py = int(x), int(y)                                # same spot as last time
        else:
            px, py = a.x() + (a.width() - w) // 2, a.y() + (a.height() - h) // 2
        self.setScreen(scr)
        self.setGeometry(px, py, w, h)

    # ------------------------------------------------------------ for QML
    def _stateChanged(self):
        if self._fsTransition:
            # Restoring from native maximize and moving to/from the monitor
            # produces intermediate Qt state signals. Keep the overlay in sync
            # but do not publish/mark an unfinished fullscreen transition.
            self._sync()
            return
        st = "fullscreen" if self._fs() else ("minimised" if self._min() else ("maximised" if self._max() else "normal"))
        if st != getattr(self, "_lastLogged", None):
            self._lastLogged = st
            _log("window", f"Window {st} · {self.width()}×{self.height()}")
        self.stateChanged.emit()
        self._sync()
        if self.oneWindow and self._ovHwnd and hasattr(self, "_resizeT") and self._childStamp != self._overlaySurfaceStamp():
            self._resizeT.start()
        self._queueResizeCursorRepair()
        if self._fsOn and not self._min():
            self._watchFullscreen()
        else:
            self._cancelFullscreenSettle()
            self._unwatchFullscreen()
        self._updateFullscreenZOrder()
        if self._fsOn and not self._min():
            self._queueFullscreenZOrder()

    # Fullscreen is done by hand on the same mpv host HWND. A native
    # maximized window is forced to the work
    # area by Windows even when its client claims monitor-sized geometry. Leave
    # WS_MAXIMIZE before placing it over the whole monitor. The curtain covers
    # the intermediate normal rect; preserve the original placement/state.
    _fsOn = False
    _fsRect = None

    def _fs(self): return self._fsOn
    def _max(self): return bool(self.windowState() & Qt.WindowMaximized)
    def _min(self): return bool(self.windowState() & Qt.WindowMinimized)
    fullscreen = Property(bool, _fs, notify=stateChanged)
    maximized = Property(bool, _max, notify=stateChanged)
    minimized = Property(bool, _min, notify=stateChanged)

    @Slot()
    def toggleFullscreen(self):
        if self._fsTransition or self._windowTransitionBusy:
            return
        h = self._hwnd()
        if self._fsOn:
            r = self._fsRect
            if r is not None and self._fsWasMaximized:    # back to maximised: the work area
                mi = _MONITORINFO(); mi.cbSize = ctypes.sizeof(_MONITORINFO)
                _u.GetMonitorInfoW(_u.MonitorFromWindow(h, 2), ctypes.byref(mi))
                w = mi.rcWork; r = (w.left, w.top, w.right, w.bottom)
            self._smooth(self._leaveFs, r)
        else:
            mi = _MONITORINFO(); mi.cbSize = ctypes.sizeof(_MONITORINFO)
            _u.GetMonitorInfoW(_u.MonitorFromWindow(h, 2), ctypes.byref(mi))
            m = mi.rcMonitor
            # Even if maximized already covers the monitor (auto-hide or a
            # replacement dock that reserves no work area), fullscreen has its
            # own foreground z-order and remains a separate explicit action.
            self._smooth(self._enterFs, (m.left, m.top, m.right, m.bottom))

    def _place(self, l, t, r, b):
        return bool(_u.SetWindowPos(self._hwnd(), None, l, t, r - l, b - t, SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOOWNERZORDER | 0x0020))  # FRAMECHANGED

    def _restoreFsRect(self):
        if not self._fsWasMaximized:
            if self._fsRect is not None:
                return self._place(*self._fsRect) and self._nativeRect() == self._fsRect
            return False
        # Maximizing directly from a monitor-sized normal window would leave
        # fullscreen as its restore-down geometry. Reinstall the actual old
        # normal rect first, then maximize on the native monitor as before.
        if self._fsNormalRect is not None:
            self._place(*self._fsNormalRect)
        self.showMaximized()
        # Preserve the exact native restore-placement (including workspace
        # coordinates for taskbars at any edge). Qt's maximize call usually
        # restores it already; correct only a genuine difference.
        original = self._fsPlacement
        current = self._placement()
        if original is not None and (current is None or not _u.IsZoomed(self._hwnd()) or
                                     self._rectTuple(current.rc) != self._rectTuple(original.rc)):
            original.showCmd = 3                           # SW_SHOWMAXIMIZED
            _u.SetWindowPlacement(self._hwnd(), ctypes.byref(original))
        return bool(_u.IsZoomed(self._hwnd()) and self._max())

    def _enterFs(self):
        if self._fsOn or self._fsTransition:
            return
        h = self._hwnd()
        mi = _MONITORINFO(); mi.cbSize = ctypes.sizeof(_MONITORINFO)
        previous = self._nativeRect()
        if previous is None or not _u.GetMonitorInfoW(_u.MonitorFromWindow(h, 2), ctypes.byref(mi)):
            return
        target = self._rectTuple(mi.rcMonitor)
        self._fsRect = previous
        self._fsWasMaximized = bool(self._max() or _u.IsZoomed(h))
        self._fsPlacement = self._placement() if self._fsWasMaximized else None
        self._fsNormalRect = self._normalRect(mi) if self._fsWasMaximized else None
        self._fsTransition = True
        self._fsOn = True
        was_maximized = self._fsWasMaximized
        if was_maximized:
            self._noAnim(True)
        try:
            if self._fsWasMaximized:
                # Unlike SW_RESTORE, this normalizes without foreground
                # activation (e.g. auto-fullscreen while another monitor
                # has focus). Qt observes the synchronous native state change.
                _u.ShowWindow(h, SW_SHOWNOACTIVATE)
                if _u.IsZoomed(h) or self._max():
                    raise RuntimeError("native maximize was not restored")
                # Read the real restored normal rectangle (screen pixels),
                # instead of guessing its workspace/DPI conversion.
                restored = self._nativeRect()
                if restored is not None:
                    self._fsNormalRect = restored
            if not self._place(*target) or self._nativeRect() != target or self._nativeClientRect() != target:
                raise RuntimeError("native fullscreen monitor bounds were not applied")
        except Exception:
            self._fsOn = False
            try:
                restored = self._restoreFsRect()
            except Exception:
                restored = False
            self._fsWasMaximized = False
            self._fsNormalRect = self._fsPlacement = None
            _log("window", "Fullscreen entry could not cover the complete monitor; " +
                 ("previous state restored." if restored else "could not verify previous window state."), "warn")
        finally:
            if was_maximized:
                self._noAnim(False)
            self._fsTransition = False
        self._refreshFullscreenChild()
        self._stateChanged()

    def _leaveFs(self):
        if not self._fsOn or self._fsTransition:
            return
        self._fsTransition = True
        self._fsOn = False
        self._cancelFullscreenSettle()
        self._unwatchFullscreen()
        self._markFs(False)             # remove the explicit Shell marks before moving
        was_maximized = self._fsWasMaximized
        if was_maximized:
            self._noAnim(True)
        try:
            if not self._restoreFsRect():
                _log("window", "Fullscreen ended; previous window state could not be verified.", "warn")
        finally:
            if was_maximized:
                self._noAnim(False)
            self._fsWasMaximized = False
            self._fsNormalRect = self._fsPlacement = None
            self._fsTransition = False
        self._refreshFullscreenChild()
        self._stateChanged()

    @staticmethod
    def _ownNativeWindow(h):
        if not h or not _u.IsWindow(h):
            return False
        pid = wintypes.DWORD()
        return bool(_u.GetWindowThreadProcessId(h, ctypes.byref(pid)) and pid.value == os.getpid())

    def _fullscreenMarkTargets(self):
        """Only the two real, visible top-level windows covering this monitor."""
        h = self._myHwnd
        if self._fullscreenPriorityMode() != "active" or not self._ownNativeWindow(h):
            return {}
        screen = self._fullscreenMonitorBounds()
        if screen is None:
            return {}
        _, bounds = screen
        def covers(hwnd):
            rc = wintypes.RECT()
            return (_u.IsWindowVisible(hwnd) and _u.GetWindowRect(hwnd, ctypes.byref(rc)) and
                    all(abs(a - b) <= 1 for a, b in zip(bounds, self._rectTuple(rc))))
        if _u.GetWindowLongPtrW(h, GWL_STYLE) & WS_CHILD or not covers(h):
            return {}
        targets = {h: "host"}
        o = self._ovHwnd
        if (not self.oneWindow and self._ownNativeWindow(o) and
                not (_u.GetWindowLongPtrW(o, GWL_STYLE) & WS_CHILD) and
                _u.GetWindow(o, GW_OWNER) == h and covers(o)):
            targets[o] = "interface"
        return targets

    def _setFullscreenMark(self, tb, hwnd, role, on, final=False):
        # Never use a dead/recycled foreign HWND, including during teardown.
        if hwnd not in (self._myHwnd, self._ovHwnd) or not self._ownNativeWindow(hwnd):
            self._fsMarks.pop(hwnd, None)
            return
        failure = (role, on)
        try:
            hr = tb[3](tb[0], hwnd, int(on)) if tb is not None else None
        except Exception:
            hr = None
        if hr == 0:
            self._fsMarkFailures.discard(failure)
            was_marked = hwnd in self._fsMarks
            if on:
                self._fsMarks[hwnd] = role
            else:
                self._fsMarks.pop(hwnd, None)
            if was_marked != on:
                _log("window", f"Shell fullscreen mark {'enabled' if on else 'released'} ({role})")
        elif failure not in self._fsMarkFailures:
            self._fsMarkFailures.add(failure)
            code = "unavailable" if hr is None else f"0x{int(hr) & 0xffffffff:08X}"
            _log("window", f"Shell fullscreen mark {'enable' if on else 'release'} failed ({role}, {code})", "warn")
        if final:
            self._fsMarks.pop(hwnd, None)

    def _retireFullscreenMark(self, hwnd):
        role = self._fsMarks.get(hwnd)
        if role is not None:
            self._setFullscreenMark(self._taskbar(), hwnd, role, False, final=True)

    def _markFs(self, on, force=False, final=False):
        """Mark the actual active-window family, not the curtain or a child HWND."""
        if self._fsMarkBusy:
            return
        targets = self._fullscreenMarkTargets() if on else {}
        if not targets and not self._fsMarks:
            return
        self._fsMarkBusy = True
        try:
            tb = self._taskbar()
            for hwnd, role in list(self._fsMarks.items()):
                if hwnd not in targets:
                    self._setFullscreenMark(tb, hwnd, role, False, final=final)
            for hwnd, role in targets.items():
                if force or hwnd not in self._fsMarks:
                    self._setFullscreenMark(tb, hwnd, role, True)
        finally:
            self._fsMarkBusy = False

    @Slot(str)
    def setWindowTitle(self, t):
        self.setTitle(t)

    # ------------------------------------------------------------ fullscreen z-order
    def _ownsWindow(self, hwnd):
        h = self._myHwnd
        return bool(self._ownNativeWindow(h) and self._ownNativeWindow(hwnd) and
                    (hwnd == h or hwnd == self._ovHwnd or
                     _u.GetAncestor(hwnd, GA_ROOTOWNER) == h))

    def _foregroundHwnd(self):
        return _u.GetForegroundWindow()

    def _foregroundOwned(self):
        # A foreground check at the native boundary also covers the owned QML
        # window (two-window mode) and child interface (one-window mode).
        return self._ownsWindow(self._foregroundHwnd())

    def _fullscreenHostVisible(self):
        h = self._myHwnd
        if not self._ownNativeWindow(h) or not _u.IsWindowVisible(h) or _u.IsIconic(h):
            return False
        if _dwm is not None:
            cloaked = wintypes.DWORD()
            if _dwm.DwmGetWindowAttribute(h, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)) == 0 and cloaked.value:
                return False
        return True

    def _fullscreenMonitorBounds(self):
        if not self._fullscreenHostVisible():
            return None
        h = self._myHwnd
        mon = _u.MonitorFromWindow(h, 2)
        mi = _MONITORINFO(); mi.cbSize = ctypes.sizeof(_MONITORINFO)
        rc = wintypes.RECT()
        outer = wintypes.RECT()
        pt = wintypes.POINT(0, 0)
        # A client rectangle alone is not a coverage proof: Windows clips
        # painting to a zoomed outer HWND, irrespective of custom NCCALCSIZE.
        # Require the real unmaximized outer *and* client monitor rectangle.
        if (_u.IsZoomed(h) or not mon or not _u.GetMonitorInfoW(mon, ctypes.byref(mi)) or
                not _u.GetWindowRect(h, ctypes.byref(outer)) or
                not _u.GetClientRect(h, ctypes.byref(rc)) or not _u.ClientToScreen(h, ctypes.byref(pt))):
            return None
        bounds = (mi.rcMonitor.left, mi.rcMonitor.top, mi.rcMonitor.right, mi.rcMonitor.bottom)
        rect = (pt.x + rc.left, pt.y + rc.top, pt.x + rc.right, pt.y + rc.bottom)
        if (any(abs(a - b) > 1 for a, b in zip(bounds, rect)) or
                any(abs(a - b) > 1 for a, b in zip(bounds, self._rectTuple(outer)))):
            return None
        return mon, bounds

    @staticmethod
    def _foreignForegroundBounds(hwnd):
        """Physical visible rectangle of a foreign foreground and its root owner.

        Never inspect a title or its content. Unknown/hidden windows and deliberate
        Shell surfaces are not safe candidates for an inactive topmost lease.
        """
        if not hwnd or not _u.IsWindow(hwnd):
            return None
        root = _u.GetAncestor(hwnd, GA_ROOTOWNER) or hwnd
        shell_classes = {"#32769", "shell_traywnd", "shell_secondarytraywnd", "progman", "workerw",
                         "notifyiconoverflowwindow", "toplevelwindowforoverflowxamlisland"}
        desktop_windows = (_u.GetDesktopWindow(), _u.GetShellWindow())
        rects = []
        for h in dict.fromkeys((hwnd, root)):
            # GetDesktopWindow can report only the primary monitor's rect,
            # even on a multi-monitor desktop. It is never an ordinary app.
            if h in desktop_windows or not _u.IsWindow(h):
                return None
            klass = ctypes.create_unicode_buffer(256)
            if not _u.GetClassNameW(h, klass, len(klass)) or klass.value.casefold() in shell_classes:
                return None
            # An invisible owner has no visible area. The actual foreground
            # itself, however, must be a real visible, nonminimized window.
            if not _u.IsWindowVisible(h):
                if h == hwnd:
                    return None
                continue
            if _u.IsIconic(h):
                return None
            rc = wintypes.RECT()
            have_frame = False
            if _dwm is not None:
                cloaked = wintypes.DWORD()
                if _dwm.DwmGetWindowAttribute(h, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)) != 0 or cloaked.value:
                    return None
                # Unlike GetWindowRect, this excludes the invisible resize
                # frame which can overhang the seam of adjacent monitors.
                have_frame = (_dwm.DwmGetWindowAttribute(h, 9, ctypes.byref(rc), ctypes.sizeof(rc)) == 0
                              and rc.right > rc.left and rc.bottom > rc.top)
            if not have_frame and not _u.GetWindowRect(h, ctypes.byref(rc)):
                return None
            if rc.right <= rc.left or rc.bottom <= rc.top:
                return None
            rects.append((rc.left, rc.top, rc.right, rc.bottom))
        if not rects:
            return None
        # Bounding the foreground family is conservative if its modal/owner
        # windows are on different displays: any possible overlap releases us.
        return (min(r[0] for r in rects), min(r[1] for r in rects),
                max(r[2] for r in rects), max(r[3] for r in rects))

    def _fullscreenPriorityMode(self):
        if (not self._fsOn or self._fsTransition or self._zClosing or not self.isVisible() or
                self._min() or not self._fullscreenHostVisible()):
            return ""
        # The actual foreground can always use the previous active fullscreen
        # behavior. Strict monitor coverage is for the inactive lease only.
        # Qt applicationStateChanged can lag the Win32 foreground transfer between
        # our host and its owned interface. Native ownership is authoritative.
        if self._foregroundOwned():
            return "active"
        screen = self._fullscreenMonitorBounds()
        if screen is None:
            return ""
        hwnd = self._foregroundHwnd()
        # The background lease is safe only while we can observe another
        # foreground window moving onto our monitor or losing foreground.
        if (not self._fsForegroundHook or not self._fsLocationHook or not hwnd or
                hwnd != self._fsWatchedForeground or self._ownNativeWindow(hwnd)):
            return ""
        monitor, m = screen
        if not self.oneWindow:
            # Raising an owner can also raise its owned interface. Do not
            # keep the inactive lease if the interface is no longer glued
            # to this monitor, e.g. while a native surface is changing.
            o = self._ovHwnd
            rc = wintypes.RECT()
            if (not self._ownNativeWindow(o) or not _u.IsWindowVisible(o) or
                    _u.GetWindowLongPtrW(o, GWL_STYLE) & WS_CHILD or _u.GetWindow(o, GW_OWNER) != self._myHwnd or
                    not _u.GetWindowRect(o, ctypes.byref(rc)) or
                    any(abs(a - b) > 1 for a, b in zip(m, (rc.left, rc.top, rc.right, rc.bottom)))):
                return ""
        other_monitor = _u.MonitorFromWindow(hwnd, 0)
        if not other_monitor or other_monitor == monitor:
            return ""
        r = self._foreignForegroundBounds(hwnd)
        if r is None:
            return ""
        overlaps = min(r[2], m[2]) > max(r[0], m[0]) and min(r[3], m[3]) > max(r[1], m[1])
        return "" if overlaps else "other-monitor"

    def _fullscreenPriority(self):
        return bool(self._fullscreenPriorityMode())

    def _watchFullscreen(self):
        if not self._fsOn or self._fsTransition or self._zClosing or self._min() or not self.isVisible():
            return
        if self._fsWatchCb is None:
            self._fsWatchCb = _WinEventProc(self._onFullscreenWinEvent)
        if not self._fsForegroundHook and "foreground" not in self._fsWatchFailed:
            self._fsForegroundHook = _u.SetWinEventHook(
                EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND, None, self._fsWatchCb, 0, 0, 0)
            if not self._fsForegroundHook:
                self._fsWatchFailed.add("foreground")
                _log("window", "Fullscreen foreground monitoring unavailable; inactive priority disabled.", "warn")
        if self._fsForegroundHook:
            self._trackFullscreenLocation(self._foregroundHwnd())

    def _trackFullscreenLocation(self, hwnd):
        hwnd = hwnd or 0
        root = (_u.GetAncestor(hwnd, GA_ROOTOWNER) or hwnd) if hwnd and _u.IsWindow(hwnd) else 0
        if (hwnd, root) == (self._fsWatchedForeground, self._fsWatchedRoot):
            return
        if self._fsLocationHook:
            _u.UnhookWinEvent(self._fsLocationHook)
            self._fsLocationHook = None
        self._fsWatchedForeground, self._fsWatchedRoot = hwnd, root
        if not hwnd or not root or self._ownNativeWindow(hwnd):
            return
        pid, root_pid = wintypes.DWORD(), wintypes.DWORD()
        if not (_u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)) and
                _u.GetWindowThreadProcessId(root, ctypes.byref(root_pid)) and
                pid.value and pid.value == root_pid.value):
            return
        # Restrict location notification to the current foreground process;
        # only its actual top-level foreground/owner rectangles matter.
        self._fsLocationHook = _u.SetWinEventHook(
            EVENT_OBJECT_LOCATIONCHANGE, EVENT_OBJECT_LOCATIONCHANGE, None,
            self._fsWatchCb, pid.value, 0, 0)
        if not self._fsLocationHook and "location" not in self._fsWatchFailed:
            self._fsWatchFailed.add("location")
            _log("window", "Fullscreen foreground geometry monitoring unavailable; inactive priority disabled.", "warn")

    def _unwatchFullscreen(self):
        self._fsTaskbarTimer.stop()
        self._fsWatchEpoch += 1
        self._fsWatchPending = False
        for name in ("_fsLocationHook", "_fsForegroundHook"):
            hook = getattr(self, name)
            if hook:
                _u.UnhookWinEvent(hook)
                setattr(self, name, None)
        self._fsWatchedForeground = self._fsWatchedRoot = 0
        self._fsContextForeground = 0
        self._fsWatchFailed.clear()

    def _onFullscreenWinEvent(self, hook, event, hwnd, idObject, idChild, thread, time):
        # Out-of-context callbacks arrive on our GUI thread. Do not change
        # z-order inside them; defer one actual current-foreground check.
        if (event == EVENT_SYSTEM_FOREGROUND and hook == self._fsForegroundHook or
                event == EVENT_OBJECT_LOCATIONCHANGE and hook == self._fsLocationHook and
                idObject == 0 and idChild == 0 and hwnd in (self._fsWatchedForeground, self._fsWatchedRoot)):
            self._queueFullscreenContextCheck()

    def _queueFullscreenContextCheck(self):
        if not self._fsOn or self._zClosing or self._min() or self._fsWatchPending:
            return
        self._fsWatchPending = True
        epoch = self._fsWatchEpoch
        QTimer.singleShot(0, self, lambda e=epoch: self._refreshFullscreenContext(e))

    def _refreshFullscreenContext(self, epoch):
        if epoch != self._fsWatchEpoch:
            return
        self._fsWatchPending = False
        if not self._fsOn or self._zClosing or self._min():
            return
        self._watchFullscreen()
        foreground = self._foregroundHwnd() or 0
        mode = self._fullscreenPriorityMode()
        changed = foreground != self._fsContextForeground or mode != self._fsLeaseMode
        self._fsContextForeground = foreground
        if changed:
            self._cancelFullscreenSettle()
        self._updateFullscreenZOrder(force=bool(changed and mode))
        if changed and mode:
            self._queueFullscreenZOrder()

    def _cancelFullscreenSettle(self):
        self._fsSettleGeneration += 1
        self._fsSettlePending = False

    def _queueFullscreenZOrder(self, *_):
        if (not self._fsOn or self._zClosing or self._zOrderBusy or
                self._min() or self._fsSettlePending):
            return
        self._fsSettleGeneration += 1
        gen = self._fsSettleGeneration
        self._fsSettlePending = True
        # Some taskbars reassert their z-order shortly after fullscreen entry.
        # A finite, coalesced settle window covers this race without a global
        # poll, interfering with other apps, or fighting indefinitely.
        for delay in (0, 150, 500, 1200):
            QTimer.singleShot(delay, self, lambda d=delay, g=gen: self._settleFullscreen(g, d))

    def _settleFullscreen(self, gen, delay):
        if gen != self._fsSettleGeneration:
            return
        if delay == 1200:
            self._fsSettlePending = False
        if not self._fsOn or self._zClosing or self._min():
            return
        # Check the actual foreground again: no delayed repair may cover a
        # window which moved onto this monitor or gained foreground here.
        self._watchFullscreen()
        if self._fullscreenPriority():
            self._updateFullscreenZOrder(force=True)
        elif delay == 0 or self._fullscreenRaised or self._fsMarks:
            self._updateFullscreenZOrder()

    @staticmethod
    def _fullscreenTaskbars():
        """Only Explorer taskbar HWNDs, refreshed so Explorer restarts are harmless."""
        result = []
        for name in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
            h = None
            for _ in range(8):
                h = _u.FindWindowExW(None, h, name, None)
                if not h:
                    break
                result.append(h)
        return result

    def _repairTaskbarOverlap(self):
        """A late Shell raise can happen long after the initial settle timer.

        Check only real taskbars on our actual fullscreen monitor, while the
        current foreground policy permits a lease. No taskbar or foreign window
        is changed; no focus is acquired. No timer in ordinary/windowed mode.
        """
        mode = self._fullscreenPriorityMode()
        if mode != self._fsLeaseMode:
            self._updateFullscreenZOrder()
        if not mode:
            self._fsTaskbarTimer.stop()
            return
        if self._zOrderBusy or (self._curtain is not None and self._curtain.opacity() > 0):
            return
        screen = self._fullscreenMonitorBounds()
        if screen is None:
            return
        _, (l, t, r, b) = screen
        bars = set()
        for taskbar in self._fullscreenTaskbars():
            rc = wintypes.RECT()
            if (_u.IsWindowVisible(taskbar) and _u.GetWindowRect(taskbar, ctypes.byref(rc))
                    and min(r, rc.right) > max(l, rc.left)
                    and min(b, rc.bottom) > max(t, rc.top)):
                bars.add(taskbar)
        if not bars:
            return
        # The owned Quick window is transparent. Compare the taskbar against
        # the video host, not the overlay's hit test, which can mask an overlap.
        h = self._myHwnd
        seen = set()
        for _ in range(256):
            h = _u.GetWindow(h, 3)   # GW_HWNDPREV: towards front of z-order
            if not h or h in seen:
                break
            if h in bars:
                self._updateFullscreenZOrder(force=True)
                break
            seen.add(h)

    @staticmethod
    def _isTopmost(hwnd):
        return bool(hwnd and _u.IsWindow(hwnd) and
                    _u.GetWindowLongPtrW(hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST)

    def _fullscreenDemoteAfter(self):
        # HWND_NOTOPMOST places a formerly topmost window ABOVE every normal
        # window, even with NOACTIVATE. Give a real foreign foreground/owner
        # precedence instead; only our own windows will be repositioned.
        fg = self._foregroundHwnd()
        desktop_windows = (_u.GetDesktopWindow(), _u.GetShellWindow())
        if (not fg or fg in desktop_windows or not _u.IsWindow(fg) or self._ownsWindow(fg) or
                not _u.IsWindowVisible(fg) or _u.IsIconic(fg)):
            return HWND_BOTTOM
        root = _u.GetAncestor(fg, GA_ROOTOWNER) or fg
        for anchor in dict.fromkeys((root, fg)):
            if (anchor not in desktop_windows and _u.IsWindow(anchor) and not self._ownsWindow(anchor) and
                    _u.IsWindowVisible(anchor) and not _u.IsIconic(anchor) and
                    not (_u.GetWindowLongPtrW(anchor, GWL_STYLE) & WS_CHILD) and
                    not self._isTopmost(anchor)):
                return anchor
        # A foreground topmost window is already above the normal band.
        return HWND_NOTOPMOST if self._isTopmost(fg) else HWND_BOTTOM

    def _updateFullscreenZOrder(self, force=False):
        # Keep the user's windowed Stay on top setting independent of the
        # temporary fullscreen lease. Do not recreate Qt's window or activate it.
        h = self._myHwnd
        if not self._ownNativeWindow(h) or self._zOrderBusy:
            return
        mode = self._fullscreenPriorityMode()
        priority = bool(mode)
        if priority:
            if not self._fsTaskbarTimer.isActive():
                self._fsTaskbarTimer.start()
        else:
            self._fsTaskbarTimer.stop()
        if mode != "active":
            self._markFs(False)
        want = self._top or priority
        old_priority = self._fullscreenRaised
        old_mode = self._fsLeaseMode
        overlay = self._ovHwnd if not self.oneWindow else 0
        overlay_valid = bool(self._ownNativeWindow(overlay) and
                             not (_u.GetWindowLongPtrW(overlay, GWL_STYLE) & WS_CHILD) and
                             _u.GetWindow(overlay, GW_OWNER) == h)
        needs_native = (self._isTopmost(h) != want or
                        (overlay_valid and self._isTopmost(overlay) != want))
        # Enter/reactivate above any existing topmost dock. Do not enumerate
        # other applications or run a global z-order polling loop.
        raise_again = priority and (force or not old_priority or mode != old_mode)
        release_behind = ((old_priority or (self._fsOn and needs_native)) and
                          not want and not self._foregroundOwned())
        if (needs_native or raise_again) and want and self._curtain is not None and self._curtain.opacity() > 0:
            return      # the transition frame must stay above us until it lifts
        ok = True
        if needs_native or raise_again or release_behind:
            self._zOrderBusy = True
            try:
                flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER
                insert = (self._fullscreenDemoteAfter() if release_behind else
                          HWND_TOPMOST if want else HWND_NOTOPMOST)
                ok = bool(_u.SetWindowPos(h, insert, 0, 0, 0, 0, flags))
                if not ok and release_behind and insert is not HWND_BOTTOM:
                    # The foreign anchor may have disappeared in the meantime.
                    # Release to the bottom instead of covering another app.
                    insert = HWND_BOTTOM
                    ok = bool(_u.SetWindowPos(h, insert, 0, 0, 0, 0, flags))
                # Ownership normally propagates the band change; explicitly
                # synchronize a real *owned top-level* interface if needed.
                # A one-window child is never a desktop topmost window.
                if overlay_valid and (raise_again or release_behind or self._isTopmost(overlay) != want):
                    # When yielding, put the owned interface behind the SAME
                    # foreground anchor (and hence above our host, not the app).
                    overlay_ok = bool(_u.SetWindowPos(overlay, insert, 0, 0, 0, 0, flags))
                    if not overlay_ok and release_behind and insert is not HWND_BOTTOM:
                        overlay_ok = bool(_u.SetWindowPos(overlay, HWND_BOTTOM, 0, 0, 0, 0, flags))
                    ok = overlay_ok and ok
            finally:
                self._zOrderBusy = False
        if mode == "active" and (self._curtain is None or self._curtain.opacity() <= 0):
            self._markFs(True, force=force)
        if not ok:
            if not self._zOrderFailed:
                _log("window", "Could not update fullscreen window priority.", "warn")
                self._zOrderFailed = True
            return
        self._zOrderFailed = False
        self._fullscreenRaised = priority
        self._fsLeaseMode = mode
        if mode != old_mode:
            message = {"active": "Fullscreen foreground priority enabled",
                       "other-monitor": "Fullscreen priority retained while focus is on another monitor",
                       "": "Fullscreen priority released" + (" (Stay on top retained)" if self._top else "")}
            _log("window", message[mode])

    @Slot(bool)
    def setOnTop(self, on):
        self._top = bool(on)
        self._updateFullscreenZOrder()

    @Slot(int, int)
    def resizeCentered(self, w, h):
        g = self.geometry()
        w, h = max(self.minimumWidth(), w), max(self.minimumHeight(), h)
        if w == g.width() and h == g.height():
            return
        # QRect.center() uses the inclusive right/bottom pixel, so subtracting
        # half an even size would creep up/left on every call. Use a consistent
        # half-open midpoint, reversible across odd/even dimensions.
        x = g.x() + g.width() // 2 - w // 2
        y = g.y() + g.height() // 2 - h // 2
        self.setGeometry(QRect(x, y, w, h))

    @Slot(int, int)
    def place(self, w, h):
        """Startup size, centred on the screen."""
        scr = self.screen().availableGeometry()
        w = max(self.minimumWidth(), min(int(w), int(scr.width() * 0.95)))
        h = max(self.minimumHeight(), min(int(h), int(scr.height() * 0.9)))
        self.setGeometry(scr.x() + (scr.width() - w) // 2, scr.y() + (scr.height() - h) // 2, w, h)

    @Slot(result=str)
    def currentScreen(self):
        return self.screenKey()

    @Slot()
    def closeWindow(self):
        self.close()

    @Slot()
    def minimize(self):
        self.showMinimized()
