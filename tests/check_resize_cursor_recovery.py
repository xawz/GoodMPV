"""Native resize cursor message regression, entirely synthetic Win32 input.

The production Host methods receive real ctypes MSG/POINT/RECT structures but
all user32 entry points are replaced by a local fixture. No HWND creation,
desktop cursor movement, input/capture changes, foreground or profile access.
"""
import ctypes
from ctypes import wintypes as w
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from PySide6.QtCore import Qt

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv import host as h


HOST, OVERLAY, FOREIGN, OLD_OVERLAY = 0x100001, 0x100002, 0x100003, 0x100004
CHILD = 0x100005
RECT = (-1920, 100, -640, 820)
IDC_ARROW, IDC_IBEAM, IDC_HAND = 32512, 32513, 32649
IDC_SIZENWSE, IDC_SIZENESW, IDC_SIZEWE, IDC_SIZENS = 32642, 32643, 32644, 32645


def integer(value):
    return getattr(value, "value", value) or 0


def point_param(x, y):
    """Win32 MAKELPARAM with negative screen coordinates."""
    return (x & 0xFFFF) | ((y & 0xFFFF) << 16)


def message(hwnd, code, *, wparam=0, lparam=0):
    msg = w.MSG()
    msg.hWnd, msg.message, msg.wParam, msg.lParam = hwnd, code, wparam, lparam
    return msg


class LocalWin32:
    def __init__(self):
        self.point = (-1100, 400)
        self.over = OVERLAY
        self.current = 32512
        self.capture = 0
        self.calls = []
        self.valid_rect = True
        self.valid_point = True
        self.key_pressed = False

    def GetWindowRect(self, hwnd, out):
        if not self.valid_rect:
            return 0
        if integer(hwnd) not in (HOST, OVERLAY, OLD_OVERLAY):
            raise AssertionError("Unexpected foreign window rectangle")
        rc = ctypes.cast(out, ctypes.POINTER(w.RECT)).contents
        rc.left, rc.top, rc.right, rc.bottom = RECT
        return 1

    def GetClientRect(self, hwnd, out):
        rc = ctypes.cast(out, ctypes.POINTER(w.RECT)).contents
        rc.left, rc.top, rc.right, rc.bottom = 0, 0, RECT[2] - RECT[0], RECT[3] - RECT[1]
        return 1

    def ClientToScreen(self, hwnd, out):
        pt = ctypes.cast(out, ctypes.POINTER(w.POINT)).contents
        pt.x += RECT[0]
        pt.y += RECT[1]
        return 1

    def ScreenToClient(self, hwnd, out):
        pt = ctypes.cast(out, ctypes.POINTER(w.POINT)).contents
        pt.x -= RECT[0]
        pt.y -= RECT[1]
        return 1

    def GetCursorPos(self, out):
        if not self.valid_point:
            return 0
        pt = ctypes.cast(out, ctypes.POINTER(w.POINT)).contents
        pt.x, pt.y = self.point
        return 1

    def WindowFromPoint(self, pt):
        return self.over

    def GetCapture(self):
        return self.capture

    def GetKeyState(self, key):
        return -32768 if self.key_pressed else 0

    GetAsyncKeyState = GetKeyState

    def GetCursor(self):
        return self.current

    def LoadCursorW(self, instance, resource):
        return integer(resource)

    def SetCursor(self, cursor):
        prev = self.current
        self.current = integer(cursor)
        self.calls.append(self.current)
        return prev

    def GetParent(self, hwnd):
        return HOST if integer(hwnd) == CHILD else 0

    def IsChild(self, parent, hwnd):
        return integer(parent) == HOST and integer(hwnd) == CHILD

    def GetAncestor(self, hwnd, flag):
        return HOST if integer(hwnd) in (HOST, OVERLAY, CHILD) else hwnd

    def IsWindow(self, hwnd):
        return int(integer(hwnd) in (HOST, OVERLAY, CHILD))

    def IsWindowVisible(self, hwnd):
        return self.IsWindow(hwnd)

    def IsIconic(self, hwnd):
        return 0


class SyntheticHost:
    """Bind the real Host's native handlers without constructing a Qt window."""
    EDGE = 6
    _myHwnd = HOST
    _ovHwnd = OVERLAY
    oneWindow = False
    _cursorHidden = False
    _appActive = True
    _focusPending = False
    _focusClick = False
    _zOrderBusy = False
    _fsOn = False
    _zClosing = False
    _nativeSizing = False
    _overlay = None

    def __init__(self):
        self.maximized = False
        self.fullscreen = False
        self.dpr = 1.5
        self.shape = Qt.ArrowCursor
        self._overlay = SimpleNamespace(cursor=lambda: self.cursor())
        self._timerActive = False
        self._cursorRepairT = SimpleNamespace(
            isActive=lambda: self._timerActive,
            start=Mock(side_effect=lambda: setattr(self, "_timerActive", True)),
            stop=Mock(side_effect=lambda: setattr(self, "_timerActive", False)))
        self._systemCursorHandles = {}
        self._queueFullscreenContextCheck = Mock()
        self._queueFullscreenZOrder = Mock()
        self._sync = Mock()

    def _hwnd(self):
        return HOST

    def _max(self):
        return self.maximized

    def _min(self):
        return False

    def _fs(self):
        return self.fullscreen

    def devicePixelRatio(self):
        return self.dpr

    def isVisible(self):
        return True

    def cursor(self):
        return SimpleNamespace(shape=lambda: self.shape)

    def __getattr__(self, name):
        item = getattr(h.Host, name)
        if isinstance(h.Host.__dict__.get(name), staticmethod):
            return item
        return item.__get__(self, type(self)) if callable(item) else item

    def deliver(self, msg, *, overlay=False):
        handler = self.nativeEventFilter if overlay else self.nativeEvent
        return handler(b"windows_generic_MSG", ctypes.addressof(msg))


class CursorRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.u = LocalWin32()
        self.host = SyntheticHost()
        self.patch = patch.object(h, "_u", self.u)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.override_shape = None
        gui = SimpleNamespace(overrideCursor=lambda: None if self.override_shape is None else
                              SimpleNamespace(shape=lambda: self.override_shape))
        qt_patch = patch.object(h, "QGuiApplication", gui)
        qt_patch.start()
        self.addCleanup(qt_patch.stop)

    def test_edge_hit_is_confined_to_native_rect_at_150_percent_dpi(self):
        edge_cases = [
            ((-1920, 400), 10), ((-641, 400), 11),
            ((-1100, 100), 12), ((-1100, 819), 15),
            ((-1920, 100), 13), ((-641, 100), 14),
            ((-1920, 819), 16), ((-641, 819), 17),
            ((-1912, 400), 10), ((-1911, 400), 0),
            ((-1100, 400), 0), ((-1921, 400), 0),
            ((-640, 400), 0), ((-1100, 99), 0), ((-1100, 820), 0),
        ]
        for (x, y), expected in edge_cases:
            with self.subTest(point=(x, y), expected=expected):
                self.assertEqual(self.host._edgeAt(x, y), expected)

    def test_host_hit_uses_signed_message_point_not_current_pointer(self):
        self.u.point = (-1100, 400)  # independent of signed message point
        msg = message(HOST, h.WM_NCHITTEST, lparam=point_param(-1919, 101))
        self.assertEqual(self.host.deliver(msg), (True, 13))
        self.u.point = (-1919, 101)
        msg = message(HOST, h.WM_NCHITTEST, lparam=point_param(-1100, 400))
        self.assertEqual(self.host.deliver(msg), (True, 1))

    def test_overlay_passes_only_current_resize_edges_through(self):
        def hit(hwnd, x, y):
            return self.host.deliver(message(hwnd, h.WM_NCHITTEST,
                                             lparam=point_param(x, y)), overlay=True)
        self.assertEqual(hit(OVERLAY, -1919, 101), (True, h.HTTRANSPARENT))
        self.assertEqual(hit(OVERLAY, -1100, 400), (False, 0))
        self.assertEqual(hit(FOREIGN, -1919, 101), (False, 0))
        self.assertEqual(hit(OVERLAY, -1921, 400), (False, 0))
        self.host._ovHwnd = OLD_OVERLAY
        self.assertEqual(hit(OVERLAY, -1919, 101), (False, 0))
        self.assertEqual(hit(OLD_OVERLAY, -1919, 101), (True, h.HTTRANSPARENT))

    def test_disabled_resize_hit_when_maximized_or_fullscreen(self):
        for attr in ("maximized", "fullscreen"):
            setattr(self.host, attr, True)
            self.assertEqual(self.host._edgeAt(-1919, 101), 0)
            msg = message(HOST, h.WM_NCHITTEST, lparam=point_param(-1919, 101))
            self.assertEqual(self.host.deliver(msg), (True, 1))
            setattr(self.host, attr, False)

    def test_failed_pointer_or_native_rect_query_leaves_cursor_untouched(self):
        self.u.current = IDC_SIZENWSE
        self.u.valid_rect = False
        self.assertEqual(self.host._edgeAt(*self.u.point), 0)
        self.host._repairResizeCursor()
        self.assertEqual(self.u.calls, [])
        self.u.valid_rect = True
        self.u.valid_point = False
        self.host._repairResizeCursor()
        self.assertEqual(self.u.calls, [])

    def test_only_owned_client_receives_stale_native_cursor_repair(self):
        self.u.current = IDC_SIZEWE
        self.u.over = FOREIGN
        self.host._repairResizeCursor()
        self.assertEqual(self.u.calls, [])
        self.u.over = OLD_OVERLAY
        self.host._repairResizeCursor()
        self.assertEqual(self.u.calls, [])
        self.u.over = OVERLAY
        self.u.point = (-1919, 400)
        self.host._repairResizeCursor()
        self.assertEqual(self.u.calls, [])       # still physically on native edge
        self.u.point = (-1100, 400)
        self.u.capture = HOST
        self.host._repairResizeCursor()
        self.assertEqual(self.u.calls, [])       # own capture is still a real drag
        self.u.capture = 0
        self.host._nativeSizing = True
        self.host._repairResizeCursor()
        self.assertEqual(self.u.calls, [])
        self.host._nativeSizing = False
        self.host._cursorHidden = True
        self.host._repairResizeCursor()
        self.assertEqual(self.u.calls, [])
        self.host._cursorHidden = False
        self.host._repairResizeCursor()
        self.assertEqual(self.u.calls, [IDC_ARROW])

    def test_intentional_qt_cursors_and_managed_hiding_remain_intact(self):
        for shape, expected in ((Qt.PointingHandCursor, IDC_HAND), (Qt.IBeamCursor, IDC_IBEAM)):
            self.host.shape = shape
            self.u.current = IDC_SIZENS
            self.u.calls.clear()
            self.host._repairResizeCursor()
            self.assertEqual(self.u.calls, [expected])
        for shape in (Qt.SizeHorCursor, Qt.BlankCursor, Qt.BitmapCursor):
            self.host.shape = shape
            self.u.current = IDC_SIZEWE
            self.u.calls.clear()
            self.host._repairResizeCursor()
            self.assertEqual(self.u.calls, [])
        self.host.shape = Qt.ArrowCursor
        self.override_shape = Qt.BlankCursor
        self.u.current = IDC_SIZEWE
        self.host._repairResizeCursor()
        self.assertEqual(self.u.calls, [])

    def test_owned_mpv_child_may_recover_without_accepting_old_overlay(self):
        self.host.oneWindow = True
        self.u.current = IDC_SIZEWE
        self.u.over = OLD_OVERLAY
        self.host._repairResizeCursor()
        self.assertEqual(self.u.calls, [])
        self.u.over = CHILD
        self.host._repairResizeCursor()
        self.assertEqual(self.u.calls, [IDC_ARROW])

    def test_all_stale_native_resize_handles_recover_after_maximize(self):
        self.host.maximized = True
        self.u.point = (-1919, 101)             # old physical border now client
        for cursor in (IDC_SIZENWSE, IDC_SIZENESW, IDC_SIZEWE, IDC_SIZENS):
            self.u.current = cursor
            self.u.calls.clear()
            msg = message(OVERLAY, h.WM_SETCURSOR, wparam=OVERLAY,
                          lparam=point_param(h.HTCLIENT, h.WM_MOUSEMOVE))
            self.assertEqual(self.host.deliver(msg, overlay=True), (True, 1))
            self.assertEqual(self.u.calls, [IDC_ARROW])
        self.host.maximized = False
        self.u.point = (-1100, 400)
        self.u.current = IDC_HAND                 # non-resize native handle untouched
        self.u.calls.clear()
        self.host._repairResizeCursor()
        self.assertEqual(self.u.calls, [])

    def test_native_resize_loop_release_coalesces_one_safe_repair(self):
        # Existing host resize modal loop owns the cursor until exit.
        self.u.current = IDC_SIZEWE
        self.host.deliver(message(HOST, h.WM_ENTERSIZEMOVE))
        self.assertTrue(self.host._nativeSizing)
        self.host._cursorRepairT.stop.assert_called_once()
        for _ in range(8):
            self.host.deliver(message(HOST, h.WM_SIZE))
        self.host.deliver(message(OVERLAY, h.WM_SETCURSOR, wparam=OVERLAY,
                                  lparam=point_param(h.HTCLIENT, h.WM_MOUSEMOVE)), overlay=True)
        self.host._cursorRepairT.start.assert_not_called()
        self.assertEqual(self.u.calls, [])
        self.host.deliver(message(HOST, h.WM_EXITSIZEMOVE))
        self.assertFalse(self.host._nativeSizing)
        for _ in range(8):
            self.host.deliver(message(HOST, h.WM_SIZE))
        self.host._cursorRepairT.start.assert_called_once()
        self.host._timerActive = False
        self.assertTrue(self.host._repairResizeCursor())
        self.assertEqual(self.u.calls, [IDC_ARROW])

    def test_deferred_repair_rechecks_native_ownership_and_cursor_before_writing(self):
        self.u.current = IDC_SIZEWE
        with patch.object(self.u, "WindowFromPoint", side_effect=[OVERLAY, FOREIGN]):
            self.assertFalse(self.host._repairResizeCursor())
        self.assertEqual(self.u.calls, [])
        with patch.object(self.u, "GetCursor", side_effect=[IDC_SIZEWE, IDC_HAND]):
            self.assertFalse(self.host._repairResizeCursor())
        self.assertEqual(self.u.calls, [])
        original = self.u.GetCursorPos
        count = 0
        def moved(out):
            nonlocal count
            count += 1
            if count == 2:
                self.u.point = (-1099, 400)
            return original(out)
        with patch.object(self.u, "GetCursorPos", side_effect=moved):
            self.assertFalse(self.host._repairResizeCursor())
        self.assertEqual(self.u.calls, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
