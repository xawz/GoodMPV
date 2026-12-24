"""Isolated native fullscreen z-order smoke against a synthetic topmost dock.

Run: python -B tests/check_fullscreen_zorder.py --screen NAME [--one-window]
No GoodMPV profile, actual taskbar window manipulation, actual playback, or
foreground activation. Simulated active-foreground predicate and intercepted
COM for deterministic repair; one official COM mark/unmark smoke if available
only on the actual test-owned HWNDs, immediately reversed. Actual Windows
z-order, owner/child topology, geometry and delayed synthetic dock are real.
"""
import argparse
import ctypes
from ctypes import wintypes
from pathlib import Path
import sys
import time

from PySide6.QtCore import Qt, QRect, QTimer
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
    # Record exact Shell MarkFullscreenWindow calls without touching the real
    # taskbar or allowing a synthetic test to affect other applications.
    marks=[]
    real_taskbar=host._taskbar
    def mock_mark(_ptr, hwnd_, flag):
        marks.append((int(hwnd_), bool(flag), time.monotonic()))
        return 0  # HRESULT S_OK
    host._taskbar = lambda: (None,None,None,mock_mark)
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
    assert host._ownsWindow(h) and host._ownsWindow(hwnd(overlay)) and not host._ownsWindow(d)
    # Read the true current foreground family before substituting only the
    # active predicate: changing the user's foreground would be inappropriate.
    assert not host._foregroundOwned(), "test unexpectedly owns foreground"
    host._foregroundOwned = lambda: focused[0]
    host._foreignForegroundBounds = lambda _: None  # this test intentionally models unsafe/same-monitor deactivation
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

    def run_for(seconds):
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            app.processEvents();time.sleep(.012)

    def marked_now():
        current=set()
        for target,on,_ in marks:
            (current.add if on else current.discard)(target)
        return current

    def mark_candidates():
        return {h} if args.one_window else {h,hwnd(overlay)}

    def shell_smoke():
        # Official COM API-only smoke, not a taskbar HWND edit. Never activate
        # these windows, never address another application's HWND, and clear
        # each mark immediately before continuing the deterministic test.
        tb = real_taskbar()
        if tb is None:
            print("LIMIT: real shell fullscreen COM unavailable",flush=True)
            return False
        results=[]
        for target in sorted(mark_candidates()):
            assert target in host._fullscreenMarkTargets() and host._ownNativeWindow(target)
            role="host" if target==h else "owned interface"
            on_hr=off_hr=None
            try:
                on_hr=tb[3](tb[0],target,1)
            finally:
                off_hr=tb[3](tb[0],target,0)
                if off_hr != 0:off_hr=tb[3](tb[0],target,0)
            results.append((role,on_hr,off_hr))
            print(f"COM MarkFullscreenWindow own {role}: mark HRESULT={on_hr}, clear HRESULT={off_hr}",flush=True)
        own_foreground_not_stolen()
        assert all(off==0 for _,on,off in results if on==0), "could not clear actual synthetic shell mark"
        if not all(on==off==0 for _,on,off in results):
            print("LIMIT: one or more real shell marks unavailable",flush=True)
            return False
        return True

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
        require(not marks and host._ownsWindow(h) and host._ownsWindow(hwnd(overlay)) and not host._ownsWindow(d),
                "actual HWND ownership family exact; no shell marks from normal window")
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

        wait(lambda: marked_now()==mark_candidates(), "correct synthetic shell fullscreen marks")
        require(marked_now()==mark_candidates(), "only actual fullscreen top-level host and owned overlay marked; never child or dock")
        if shell_smoke():
            require(True, "genuine COM accepted and cleared marks on each exact test-owned top-level HWND")
        # Delayed topmost reassertion after real entry, with no artificial
        # activation queue after the dock raises. This previously escaped the
        # one-shot fullscreen priority repair.
        seen_above=[]
        def late_dock():
            raise_dock();seen_above.append(above(d,h))
        QTimer.singleShot(200,late_dock)
        wait(lambda:bool(seen_above), "synthetic external dock re-raised asynchronously")
        require(seen_above==[True], "late external dock actually occludes initially raised fullscreen")
        wait(lambda: above(h,d) and (args.one_window or above(hwnd(overlay),d)),
             "bounded fullscreen repair should restore both windows above delayed dock", timeout=1.6)
        require(True, "bounded fullscreen acquisition repairs a delayed topmost dock without extra activation")
        own_foreground_not_stolen()

        # Explorer can reassert its taskbar well after the initial finite settle.
        # Use only our test-owned dock, never modify a real taskbar.
        host._fullscreenTaskbars = lambda: (d,)
        run_for(1.5)
        raise_dock()
        require(above(d,h), "late taskbar reassertion occludes fullscreen after the settle expires")
        wait(lambda: above(h,d) and (args.one_window or above(hwnd(overlay),d)),
             "fullscreen must recover from a post-settle taskbar reassertion", timeout=2.0)
        require(True, "late taskbar stacking repaired without activating player")
        own_foreground_not_stolen()

        # Queue a fresh acquisition then deliberately deactivate before its
        # delayed stages. Old callbacks must not reclaim priority or marks.
        host._queueFullscreenZOrder()
        set_focus(False)
        host._updateFullscreenZOrder()
        wait(lambda: not topmost(h) and (args.one_window or not topmost(hwnd(overlay))),
             "deactivated fullscreen should release temporary topmost")
        rise_count=sum(on for _,on,_ in marks)
        raise_dock();run_for(1.4)
        require(above(d,h) and not topmost(h) and not marked_now() and sum(on for _,on,_ in marks)==rise_count
                and not host._fsTaskbarTimer.isActive(),
                "deactivation cancels delayed repair, unmarks shell and retains normal desktop ordering")
        own_foreground_not_stolen()

        set_focus(True)
        host._updateFullscreenZOrder()
        wait(lambda: topmost(h) and above(h, d), "reactivation restores fullscreen priority")
        host.toggleFullscreen()
        wait(lambda: not host._fs() and not topmost(h) and
             (args.one_window or not topmost(hwnd(overlay))), "exit must release temporary topmost")
        rise_count=sum(on for _,on,_ in marks)
        raise_dock();run_for(1.4)
        require(native_rect(h) == original_window_rect and not marked_now() and sum(on for _,on,_ in marks)==rise_count
                and above(d,h) and not host._fsTaskbarTimer.isActive(),
                "fullscreen exit restores prior geometry and cancels all delayed repairs/marks")
        own_foreground_not_stolen()

        # Explicit user-on-top remains distinct from temporary fullscreen
        # priority; deactivation and exit must not overwrite it.
        host.setOnTop(True)
        wait(lambda: topmost(h), "explicit on-top requested")
        host.toggleFullscreen()
        wait(lambda: host._fs(), "second fullscreen entry")
        set_focus(False)
        host._updateFullscreenZOrder()
        require(topmost(h) and not marked_now(), "explicit on-top retained when fullscreen deactivates, shell fullscreen marks released")
        host.toggleFullscreen()
        wait(lambda: not host._fs(), "second fullscreen exit")
        require(topmost(h), "explicit on-top retained after fullscreen exit")
        host.setOnTop(False)
        wait(lambda: not topmost(h), "explicit on-top removed")
        require(not marked_now(), "ordinary on-top preference remains independently controllable without fullscreen marks")
        # A maximized window is not already fullscreen, even when an auto-hidden
        # or replacement taskbar leaves the work area equal to the monitor.
        set_focus(True)
        host.showMaximized()
        wait(lambda: host._max(), "native maximize before fullscreen")
        host.toggleFullscreen()
        try:wait(lambda: host._fs() and topmost(h), "maximize-to-fullscreen must enter actual fullscreen")
        except AssertionError:
            print("MAX-FS-DIAG",native_rect(h),native_rect(hwnd(overlay)),host._fullscreenMonitorBounds(),
                  "mode",host._fullscreenPriorityMode(),"active",host._appActive,"own",host._foregroundOwned(),
                  "min",host._min(),"max",host._max(),"visible",host.isVisible(),flush=True)
            raise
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




