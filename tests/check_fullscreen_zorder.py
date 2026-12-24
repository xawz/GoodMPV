"""Isolated native fullscreen z-order smoke against a synthetic topmost dock.

Run: python -B tests/check_fullscreen_zorder.py --screen NAME [--one-window]
No GoodMPV profile, real taskbar manipulation, actual playback, or foreground
activation. The foreground-family predicate alone is simulated; Windows z-order,
topmost flags, owner/child overlay and fullscreen geometry are real.
"""
import argparse
import ctypes
from ctypes import wintypes
from pathlib import Path
import sys
import time

from PySide6.QtCore import Qt, QRect
from PySide6.QtGui import QGuiApplication, QWindow
from PySide6.QtQuick import QQuickWindow

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv.host import Host, _MONITORINFO


U = ctypes.windll.user32
HWND = wintypes.HWND
TOPMOST, NOTOPMOST = HWND(-1), HWND(-2)
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 1, 2, 0x10
WS_EX_TOPMOST = 8
GW_HWNDNEXT, GW_CHILD, GW_OWNER = 2, 5, 4
U.GetForegroundWindow.restype = HWND
U.GetTopWindow.argtypes, U.GetTopWindow.restype = (HWND,), HWND
U.GetWindow.argtypes, U.GetWindow.restype = (HWND, ctypes.c_uint), HWND
U.GetParent.argtypes, U.GetParent.restype = (HWND,), HWND
U.GetWindowRect.argtypes, U.GetWindowRect.restype = (HWND, ctypes.POINTER(wintypes.RECT)), wintypes.BOOL
U.GetMonitorInfoW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_MONITORINFO))
U.MonitorFromWindow.argtypes, U.MonitorFromWindow.restype = (HWND, wintypes.DWORD), wintypes.HANDLE
U.GetWindowLongPtrW.argtypes, U.GetWindowLongPtrW.restype = (HWND, ctypes.c_int), ctypes.c_ssize_t
U.SetWindowPos.argtypes = (HWND, HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint)


def hwnd(w):
    return int(w.winId())


def native_rect(h):
    rc = wintypes.RECT()
    assert U.GetWindowRect(h, ctypes.byref(rc))
    return rc.left, rc.top, rc.right, rc.bottom


def topmost(h):
    return bool(U.GetWindowLongPtrW(h, -20) & WS_EX_TOPMOST)


def stack():
    """Desktop top-level windows, from front to back, with pointer-safe ctypes."""
    h = U.GetTopWindow(None)
    seen = set()
    ranks = {}
    while h:
        h = int(h)
        if h in seen:
            break
        seen.add(h)
        ranks[h] = len(ranks)
        h = U.GetWindow(h, GW_HWNDNEXT)
    return ranks


def above(h, other):
    rank = stack()
    return h in rank and other in rank and rank[h] < rank[other]


class PassiveOverlay(QQuickWindow):
    """Host.attach sets flags; retain no-activate only on this test window."""
    def setFlags(self, flags):
        super().setFlags(flags | Qt.WindowDoesNotAcceptFocus)

    def requestActivate(self):
        pass


def run(args):
    app = QGuiApplication([])
    app.setQuitOnLastWindowClosed(False)
    screen = next((s for s in app.screens() if args.screen in s.name()), None)
    if screen is None or screen is app.primaryScreen():
        raise RuntimeError("The requested secondary test monitor was not found; no windows created.")
    QWindow.requestActivate = lambda self: None
    QQuickWindow.requestActivate = lambda self: None
    initial_foreground = U.GetForegroundWindow()
    geo = screen.geometry()
    host = Host()
    host.oneWindow = args.one_window
    host.setTitle("Synthetic fullscreen z-order test")
    host.setFlag(Qt.WindowDoesNotAcceptFocus, True)
    host.setScreen(screen)
    # Disable COM taskbar marking on the synthetic test host only; our test
    # addresses other topmost windows, not changes to the real taskbar.
    host._taskbar = lambda: None
    host._smooth = lambda change, target=None: change()
    host.setGeometry(QRect(geo.left() + 120, geo.top() + 100, 800, 480))
    host.show()
    app.processEvents()
    overlay = PassiveOverlay()
    overlay.setTitle("Synthetic fullscreen interface")
    host.attach(overlay)
    dock = QWindow()
    dock.setTitle("Synthetic third-party topmost dock")
    dock.setFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus)
    dock.setScreen(screen)
    dock.setGeometry(QRect(geo.left() + 30, geo.bottom() - 70, min(700, geo.width() - 60), 45))
    dock.show()
    app.processEvents()

    h, d = hwnd(host), hwnd(dock)
    original_window_rect = native_rect(h)
    foreign_foreground = U.GetForegroundWindow()
    focused = [False]
    host._foregroundOwned = lambda: focused[0]
    def set_focus(value):
        focused[0] = bool(value)
        host._appActive = bool(value)
    checks = 0

    def require(condition, text):
        nonlocal checks
        assert condition, text
        checks += 1
        print("PASS:", text, flush=True)

    def wait(pred, label, timeout=2):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            app.processEvents()
            if pred():
                return
            time.sleep(.015)
        raise AssertionError(label + f": host top={topmost(h)}, dock top={topmost(d)}, "
                             f"host above={above(h,d)}, fs={host._fs()}")

    def raise_dock():
        assert U.SetWindowPos(d, TOPMOST, 0, 0, 0, 0,
                              SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

    def own_foreground_not_stolen():
        # A person may switch their own apps during the test. Never activate a
        # test window, and do not try to restore an unrelated foreground window.
        current = U.GetForegroundWindow()
        test_ids = {h, d, hwnd(overlay)}
        assert current not in test_ids, "a synthetic window stole focus"

    try:
        assert not topmost(h)
        raise_dock()
        wait(lambda: topmost(d) and above(d, h), "synthetic dock initially above normal host")
        require(True, "synthetic topmost dock sits above ordinary non-topmost host")
        own_foreground_not_stolen()

        set_focus(True)
        host.toggleFullscreen()
        wait(lambda: host._fs() and topmost(h) and above(h, d),
             "focused fullscreen should be above synthetic topmost dock")
        mi = _MONITORINFO(); mi.cbSize = ctypes.sizeof(_MONITORINFO)
        assert U.GetMonitorInfoW(U.MonitorFromWindow(h, 2), ctypes.byref(mi))
        monitor = (mi.rcMonitor.left, mi.rcMonitor.top, mi.rcMonitor.right, mi.rcMonitor.bottom)
        require(native_rect(h) == monitor, "actual fullscreen occupies exactly the test monitor")
        if args.one_window:
            wait(lambda: int(U.GetParent(hwnd(overlay)) or 0) == h and
                  int(U.GetWindow(h, GW_CHILD) or 0) == hwnd(overlay), "interface must remain topmost child")
            require(True, "one-window interface remains topmost native child, host above dock")
        else:
            wait(lambda: int(U.GetWindow(hwnd(overlay), GW_OWNER) or 0) == h and
                  above(hwnd(overlay), d), "owned interface must remain above synthetic dock")
            require(True, "two-window owned interface remains above synthetic dock")
        own_foreground_not_stolen()

        # Reproduce third-party dock reassertion, rather than merely the first
        # fullscreen HWND_TOPMOST transition.
        raise_dock()
        host._queueFullscreenZOrder()  # discrete own-window activation/ownership event
        wait(lambda: above(h, d), "active fullscreen should reassert priority after discrete activation")
        require(True, "discrete activation reasserts fullscreen priority over a re-raised topmost dock")
        own_foreground_not_stolen()

        set_focus(False)
        host._updateFullscreenZOrder()
        wait(lambda: not topmost(h) and (args.one_window or not topmost(hwnd(overlay))),
             "deactivated fullscreen should release temporary topmost")
        require(above(d, h), "deactivated fullscreen releases host/overlay above other apps")
        own_foreground_not_stolen()

        set_focus(True)
        host._updateFullscreenZOrder()
        wait(lambda: topmost(h) and above(h, d), "reactivation restores fullscreen priority")
        host.toggleFullscreen()
        wait(lambda: not host._fs() and not topmost(h) and
             (args.one_window or not topmost(hwnd(overlay))), "exit must release temporary topmost")
        require(native_rect(h) == original_window_rect, "fullscreen exit restores prior window geometry and z-order")
        own_foreground_not_stolen()

        # Explicit user-on-top remains distinct from temporary fullscreen
        # priority; deactivation and exit must not overwrite it.
        host.setOnTop(True)
        wait(lambda: topmost(h), "explicit on-top requested")
        host.toggleFullscreen()
        wait(lambda: host._fs(), "second fullscreen entry")
        set_focus(False)
        host._updateFullscreenZOrder()
        require(topmost(h), "explicit on-top retained when fullscreen deactivates")
        host.toggleFullscreen()
        wait(lambda: not host._fs(), "second fullscreen exit")
        require(topmost(h), "explicit on-top retained after fullscreen exit")
        host.setOnTop(False)
        wait(lambda: not topmost(h), "explicit on-top removed")
        require(True, "ordinary on-top preference remains independently controllable")
        # A maximized window is not already fullscreen, even when an auto-hidden
        # or replacement taskbar leaves the work area equal to the monitor.
        set_focus(True)
        host.showMaximized()
        wait(lambda: host._max(), "native maximize before fullscreen")
        host.toggleFullscreen()
        wait(lambda: host._fs() and topmost(h), "maximize-to-fullscreen must enter actual fullscreen")
        host.toggleFullscreen()
        wait(lambda: not host._fs() and host._max() and not topmost(h),
             "fullscreen exit must restore maximized state")
        require(True, "maximized-to-fullscreen transition restores maximized state and topmost policy")
        host.showNormal()

        own_foreground_not_stolen()
        require(True, "all priority transitions left keyboard focus outside the synthetic windows")
        print(f"{checks} synthetic fullscreen z-order assertions passed", flush=True)
    finally:
        set_focus(False)
        if host._fs():
            host._leaveFs()
        host.setOnTop(False)
        dock.close()
        host.close()
        app.processEvents()
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screen", required=True)
    parser.add_argument("--one-window", action="store_true")
    sys.exit(run(parser.parse_args()))




