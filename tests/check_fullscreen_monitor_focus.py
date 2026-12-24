"""Targeted native and actual-entrypoint fullscreen monitor focus tests.

Only test-owned HWNDs, no user taskbar manipulation or foreground activation.
Other-monitor and straddling foreground windows are real *hidden* HWNDs placed
at real physical monitor coordinates (visibility is simulated only for those
handles so the user's main monitor is untouched). Foreground selection and
WinEvent delivery are simulated inside the test process; Win32 ownership,
window rectangles, monitor selection and z-order changes remain real.
"""
import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import traceback

from PySide6.QtCore import Qt, QRect, QTimer
from PySide6.QtGui import QGuiApplication, QWindow
from PySide6.QtQuick import QQuickWindow
from PySide6.QtTest import QTest

from check_fullscreen_zorder import PassiveOverlay, HWND, U, hwnd, native_rect, topmost, above
from check_pause_geometry import fixture, rect as native_client_rect
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from goodmpv import host as hm
from goodmpv.host import Host, _MONITORINFO

EVENT_SYSTEM_FOREGROUND=0x0003
EVENT_OBJECT_LOCATIONCHANGE=0x800B
OBJID_WINDOW=0
SWP_NOSIZE,SWP_NOMOVE,SWP_NOZORDER,SWP_NOACTIVATE,SWP_NOOWNERZORDER=1,2,4,0x10,0x200
U.GetDesktopWindow.restype=HWND
U.IsWindowVisible.argtypes=(HWND,)
U.IsWindowVisible.restype=wintypes.BOOL
U.SetWindowLongPtrW.argtypes=(HWND,ctypes.c_int,ctypes.c_ssize_t)
U.SetWindowLongPtrW.restype=ctypes.c_ssize_t
# Separate binding avoids relying on any monkeypatched test-side visibility API.
REAL=ctypes.WinDLL("user32",use_last_error=True)
REAL.GetForegroundWindow.restype=HWND
REAL.IsWindowVisible.argtypes=(HWND,);REAL.IsWindowVisible.restype=wintypes.BOOL


def monitor_bounds(hm_handle):
    mi=_MONITORINFO();mi.cbSize=ctypes.sizeof(_MONITORINFO)
    assert U.GetMonitorInfoW(hm_handle,ctypes.byref(mi))
    r=mi.rcMonitor
    return (r.left,r.top,r.right,r.bottom)


def all_monitors():
    found=[]
    cbtype=ctypes.WINFUNCTYPE(wintypes.BOOL,wintypes.HMONITOR,wintypes.HDC,ctypes.POINTER(wintypes.RECT),wintypes.LPARAM)
    callback=cbtype(lambda mon,dc,rc,data: found.append(int(mon)) or True)
    U.EnumDisplayMonitors.argtypes=(wintypes.HDC,ctypes.POINTER(wintypes.RECT),cbtype,wintypes.LPARAM)
    U.EnumDisplayMonitors.restype=wintypes.BOOL
    assert U.EnumDisplayMonitors(None,None,callback,0)
    return found


def interior(r,w=300,h=200):
    return (r[0]+50,r[1]+50,r[0]+50+w,r[1]+50+h)


def intersects(a,b):
    return min(a[2],b[2])>max(a[0],b[0]) and min(a[3],b[3])>max(a[1],b[1])


def spanning(a,b):
    # Hidden test window occupying mostly the other monitor but overlapping
    # a few real pixels of the player monitor. A MonitorFromWindow-only
    # classification must fail this deliberately asymmetric case.
    cx,cy=(b[0]+b[2])//2,(b[1]+b[3])//2
    px,py=max(a[0]+8,min(a[2]-8,cx)),max(a[1]+8,min(a[3]-8,cy))
    q=(b[0]+20,b[1]+20,b[2]-20,b[3]-20)
    return (min(px,q[0]),min(py,q[1]),max(px+4,q[2]),max(py+4,q[3]))


def place(h,r):
    assert U.SetWindowPos(h,None,r[0],r[1],r[2]-r[0],r[3]-r[1],SWP_NOZORDER|SWP_NOACTIVATE|SWP_NOOWNERZORDER)
    assert native_rect(h)==r,(native_rect(h),r)


def mark_endpoint(records):
    def fn(_ptr,h,flag):records.append((int(h),bool(flag)));return 0
    return (None,lambda *a:0,lambda *a:0,fn)


class Candidates:
    def __init__(self, app, host, overlay, records):
        self.app,self.host,self.overlay,self.records=app,host,overlay,records
        self.h=hwnd(host); self.normal=native_rect(self.h)
        player_mon=int(U.MonitorFromWindow(self.h,2))
        self.player_rect=monitor_bounds(player_mon)
        others=[m for m in all_monitors() if m!=player_mon]
        assert others,"at least two physical monitors required"
        def distance(mon):
            r=monitor_bounds(mon);p=self.player_rect
            return (max(0,p[0]-r[2],r[0]-p[2])**2+max(0,p[1]-r[3],r[1]-p[3])**2)
        other=min(others,key=distance)
        self.other_rect=monitor_bounds(other)
        self.other_pos=interior(self.other_rect)
        self.cross_pos=spanning(self.player_rect,self.other_rect)
        assert not intersects(self.other_pos,self.player_rect) and intersects(self.cross_pos,self.player_rect) and intersects(self.cross_pos,self.other_rect)
        self.windows=[]; self.hidden=set(); self.selected=[self.h]
        self.saved_visibility=hm._u.IsWindowVisible
        self.saved_foreground=host._foregroundHwnd
        self.saved_own=host._ownNativeWindow
        self.original_foreground=REAL.GetForegroundWindow()
        self.same=self.make(interior(self.player_rect),visible=True)
        self.other=self.make(self.other_pos)
        self.cross=self.make(self.cross_pos)
        self.dialog=self.make(self.other_pos)
        assert int(U.MonitorFromWindow(self.cross,0))!=player_mon, "straddle must primarily be on foreign monitor"
        # Modal owner spans player monitor; small foreground dialog on the
        # other monitor must not conceal the overlapping application's root.
        U.SetWindowLongPtrW(self.dialog,-8,self.cross)
        assert int(U.GetWindow(self.dialog,4) or 0)==self.cross
        assert not REAL.IsWindowVisible(self.other) and not REAL.IsWindowVisible(self.cross) and not REAL.IsWindowVisible(self.dialog)
        # Only test-owned hidden HWNDs simulate foreground visibility. All
        # other class/owner/cloak/minimized/bounds checks execute normally.
        hm._u.IsWindowVisible=lambda value: 1 if int(getattr(value,"value",value) or 0) in self.hidden else self.saved_visibility(value)
        host._foregroundHwnd=lambda: self.selected[0]
        foreign={self.same,self.other,self.cross,self.dialog}
        # Only the four in-process synthetic stand-ins impersonate foreign
        # process windows; actual native geometry/class/root owner are real.
        host._ownNativeWindow=lambda value: False if int(getattr(value,"value",value) or 0) in foreign else self.saved_own(value)
        self.foreground_safe()

    def make(self,r,visible=False):
        w=QWindow();w.setTitle("Synthetic focus candidate")
        w.setFlags(Qt.Tool|Qt.FramelessWindowHint|Qt.WindowDoesNotAcceptFocus)
        w.create()
        h=hwnd(w)
        self.windows.append(w)
        place(h,r)
        if visible:
            w.show();self.app.processEvents();place(h,r)
        else:self.hidden.add(h)
        return h

    def foreground_safe(self):
        ids={self.h,hwnd(self.overlay),*(hwnd(w) for w in self.windows)}
        assert int(REAL.GetForegroundWindow() or 0) not in ids,"synthetic test stole actual foreground"

    def current_marks(self):
        result=set()
        for target,on in self.records:(result.add if on else result.discard)(target)
        return result

    def targets(self):return {self.h} if self.host.oneWindow else {self.h,hwnd(self.overlay)}
    def top(self):return topmost(self.h) and (self.host.oneWindow or topmost(hwnd(self.overlay)))
    def no_top(self):return not topmost(self.h) and (self.host.oneWindow or not topmost(hwnd(self.overlay)))
    def mode(self):return self.host._fullscreenPriorityMode()

    def event(self,selected,event=EVENT_SYSTEM_FOREGROUND):
        self.selected[0]=selected
        # Dispatch actual registered WinEvent callback; no Qt app activation
        # is synthesized for foreign-to-foreign focus changes.
        hook=self.host._fsForegroundHook if event==EVENT_SYSTEM_FOREGROUND else self.host._fsLocationHook
        self.host._onFullscreenWinEvent(hook,event,selected,OBJID_WINDOW,0,0,0)

    def activate(self):
        self.selected[0]=self.h
        self.host._appState(Qt.ApplicationActive)
        self.event(self.h)

    def deactivate(self,selected):
        self.selected[0]=selected
        self.host._appState(Qt.ApplicationInactive)
        self.event(selected)

    def cleanup(self):
        self.host._foregroundHwnd=self.saved_foreground
        self.host._ownNativeWindow=self.saved_own
        hm._u.IsWindowVisible=self.saved_visibility
        for w in reversed(self.windows):w.close()
        self.app.processEvents()


def wait(app,pred,label,timeout=2.5):
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        app.processEvents()
        if pred():return
        time.sleep(.012)
    raise AssertionError("timeout: "+label)


def run_for(app,secs):
    until=time.monotonic()+secs
    while time.monotonic()<until:app.processEvents();time.sleep(.012)


def native(args):
    app=QGuiApplication([]);app.setQuitOnLastWindowClosed(False)
    screen=next((s for s in app.screens() if args.screen in s.name()),None)
    assert screen is not None and screen is not app.primaryScreen(),"secondary monitor required"
    QWindow.requestActivate=lambda self:None
    QQuickWindow.requestActivate=lambda self:None
    host=Host();host.oneWindow=args.one_window
    host.setTitle("Isolated fullscreen focus policy")
    host.setFlag(Qt.WindowDoesNotAcceptFocus,True);host.setScreen(screen)
    records=[];host._taskbar=lambda:mark_endpoint(records)
    host._smooth=lambda change,target=None:change()
    g=screen.geometry();host.setGeometry(QRect(g.left()+120,g.top()+100,800,480));host.show();app.processEvents()
    overlay=PassiveOverlay();host.attach(overlay)
    c=Candidates(app,host,overlay,records)
    count=0
    def require(cond,label):
        nonlocal count
        assert cond,label
        count+=1;print("PASS:",label,flush=True)
    def reached(mode,mark=True):return c.mode()==mode and (c.top() if mode else c.no_top()) and (not mark or c.current_marks()==(c.targets() if mode=="active" else set()))
    try:
        require(host._ownsWindow(c.h) and host._ownsWindow(hwnd(overlay)) and not host._ownsWindow(c.same)
                and not host._ownsWindow(c.other),"real owned interface family and distinct synthetic foreground HWNDs")
        c.activate();host.toggleFullscreen()
        wait(app,lambda:host._fs() and reached("active"),"active own fullscreen")
        require(native_rect(c.h)==c.player_rect,"active host covers exact native monitor; temporary topmost and shell marks")
        c.foreground_safe()
        # A Qt activation notification can lag behind the real native foreground
        # (e.g. an owned transparent overlay takes focus during entry).
        host._appActive=False
        host._updateFullscreenZOrder()
        require(c.mode()=="active" and c.top() and c.current_marks()==c.targets(),
                "native foreground stays authoritative while Qt active state lags")
        host._appActive=True
        c.deactivate(c.other)
        wait(app,lambda:reached("other-monitor"),"other monitor foreground keeps fullscreen")
        require(not host._appActive and native_rect(c.h)==c.player_rect and host._fsForegroundHook and host._fsLocationHook
                and host._fsWatchedForeground==c.other and not c.current_marks(),
                "focus on disjoint monitor retains topmost without activation; active-only shell marks released, actual hooks scoped")
        c.foreground_safe()
        # Mimic ordinary OS foreground stacking *before* the foreground
        # callback. A demotion must not then put GoodMPV above that normal app.
        assert U.SetWindowPos(c.same,HWND(0),0,0,0,0,SWP_NOMOVE|SWP_NOSIZE|SWP_NOACTIVATE)
        assert not topmost(c.same)
        c.event(c.same)
        wait(app,lambda:reached(""),"same monitor foreground drops fullscreen priority")
        require(above(c.same,c.h) and (host.oneWindow or above(c.same,hwnd(overlay))),
                f"ordinary same-monitor foreground remains above both GoodMPV windows immediately after demotion; host={above(c.same,c.h)} overlay={above(c.same,hwnd(overlay))}")
        run_for(app,1.35)
        require(c.no_top() and above(c.same,c.h) and (host.oneWindow or above(c.same,hwnd(overlay))) and not c.current_marks() and not host._appActive,
                "same-monitor foreground app stays above fullscreen after settle; no temporary mark or raise")
        c.foreground_safe()
        c.event(c.other)
        wait(app,lambda:reached("other-monitor"),"foreign-to-foreign foreground re-acquires while Qt inactive")
        require(not host._appActive,"foreign-to-foreign monitor switch reacquires via event, no app activation")
        c.event(c.cross)
        wait(app,lambda:reached(""),"straddling foreign window releases fullscreen")
        require(c.no_top() and not c.current_marks(),"foreground rectangle spanning both monitors releases priority")
        c.event(c.dialog)
        wait(app,lambda:reached("") and host._fsWatchedForeground==c.dialog and host._fsWatchedRoot==c.cross,"owned modal has overlapping root")
        require(c.no_top() and not c.current_marks() and intersects(host._foreignForegroundBounds(c.dialog),c.player_rect),"disjoint dialog with spanning root-owner does not obscure same-monitor app")
        c.event(c.other)
        wait(app,lambda:reached("other-monitor"),"return disjoint foreign")
        place(c.other,c.cross_pos)
        c.event(c.other,EVENT_OBJECT_LOCATIONCHANGE)
        wait(app,lambda:reached(""),"foreground moved across player boundary")
        require(not host._appActive and c.no_top(),"same foreground crossing monitor boundary releases via location event")
        place(c.other,c.other_pos)
        c.event(c.other,EVENT_OBJECT_LOCATIONCHANGE)
        wait(app,lambda:reached("other-monitor"),"foreground geometry moved away")
        require(not host._appActive and c.top(),"same foreground moved away reacquires without activation")
        c.event(int(U.GetDesktopWindow()))
        try:wait(app,lambda:reached(""),"desktop foreground conservatively releases")
        except AssertionError:
            desktop=int(U.GetDesktopWindow())
            print("DESKTOP DIAG",desktop,c.mode(),c.top(),c.no_top(),c.current_marks(),host._fsWatchedForeground,
                  host._fsForegroundHook,host._fsLocationHook,host._foreignForegroundBounds(desktop),
                  U.MonitorFromWindow(desktop,0),host._fsLeaseMode,flush=True)
            raise
        require(c.no_top() and not c.current_marks(),"desktop/shell foreground is not a foreign app on another monitor")
        c.event(c.other)
        wait(app,lambda:reached("other-monitor"),"reacquire before missing foreground")
        c.selected[0]=0;host._queueFullscreenContextCheck()
        wait(app,lambda:reached(""),"unknown foreground conservatively releases")
        require(c.no_top() and not c.current_marks(),"unknown foreground releases temporary fullscreen priority")
        c.event(c.same);host.setOnTop(True)
        wait(app,c.top,"explicit Stay on top still honoured")
        require(c.mode()=="" and not c.current_marks(),"explicit Stay on top remains independent of fullscreen mode/marks")
        host.setOnTop(False)
        wait(app,c.no_top,"remove explicit Stay on top")
        c.event(c.other)
        wait(app,lambda:reached("other-monitor"),"other monitor before minimize")
        host.showMinimized()
        wait(app,lambda:host._min() and not c.top() and not c.current_marks(),"minimize releases temporary priority and marks")
        require(c.mode()=="" and not c.current_marks() and not host._fsForegroundHook and not host._fsLocationHook,"minimized fullscreen clears lease, marks and foreground/location hooks")
        host.showNormal()
        wait(app,lambda:not host._min(),"synthetic restore")
        if not host._fs():host.toggleFullscreen()
        c.event(c.other)
        app.processEvents()
        if native_rect(c.h)!=c.player_rect:
            # Direct Qt showNormal can produce an iconic restore rectangle
            # on this synthetic QRasterWindow. The new policy must fail
            # closed when this is not actually covering the monitor. Restore
            # our test-owned full-monitor geometry without taking focus.
            print("synthetic Qt restore rectangle",native_rect(c.h),"expected",c.player_rect,flush=True)
            require(c.mode()=="" and c.no_top() and not c.current_marks(),"non-fullmonitor restore geometry correctly fails closed")
            place(c.h,c.player_rect)
            app.processEvents()
        c.event(c.other)
        wait(app,lambda:host._fs() and reached("other-monitor"),"restore fullscreen disjoint monitor")
        require(host._fsForegroundHook and host._fsLocationHook,"fullscreen restore with genuine monitor geometry re-arms hooks and lease")
        host.toggleFullscreen()
        wait(app,lambda:not host._fs() and c.no_top() and not c.current_marks(),"fullscreen exit cleanup")
        # Late simulated foreign event can't reacquire outside fullscreen.
        c.event(c.other);run_for(app,1.35)
        require(c.mode()=="" and c.no_top() and not c.current_marks() and not host._fsForegroundHook and not host._fsLocationHook,"exit cancels watcher/settle priority; late foreground event cannot reassert")
        # Windows may retain a maximized padded/work-area OUTER rectangle
        # even when its native CLIENT and interface fill the full monitor.
        # The new background lease must recognize genuine physical client
        # fullscreen here, not regress maximized-to-fullscreen behavior.
        c.activate();host.showMaximized()
        wait(app,host._max,"maximized before fullscreen")
        host.toggleFullscreen()
        wait(app,lambda:host._fs() and c.mode()=="active" and c.top()
             and native_client_rect(c.h,True)==c.player_rect
             and (int(U.GetParent(hwnd(overlay)) or 0)==c.h and not topmost(hwnd(overlay)) if host.oneWindow
                  else native_rect(hwnd(overlay))==c.player_rect),
             "maximized fullscreen physical client covers monitor; overlay owned child or exact top-level")
        c.deactivate(c.other)
        wait(app,lambda:reached("other-monitor"),"maximized fullscreen disjoint foreground retains lease")
        require(not host._appActive and native_client_rect(c.h,True)==c.player_rect,
                "maximized-to-fullscreen retains disjoint-monitor topmost from exact client geometry")
        host.toggleFullscreen()
        wait(app,lambda:not host._fs() and host._max() and c.no_top(),"maximized fullscreen exit restores maximize and clears lease")
        host.showNormal()
        c.foreground_safe();require(True,"foreground remained outside every synthetic HWND throughout")
        print(f"{count} native fullscreen monitor-focus assertions passed",flush=True)
    finally:
        if host._fs():host._leaveFs()
        host.setOnTop(False);host.close();c.cleanup()
    return 0


def entrypoint(args,base):
    media=base/"synthetic-silent.mkv";fixture(media,1280,720)
    os.environ.update(GOODMPV_HOME=str(base),GOODMPV_SELFTEST=str(base),GOODMPV_NOFOCUS="1",
                      GOODMPV_ONEWINDOW="1" if args.one_window else "0",GOODMPV_TESTSCREEN=args.screen)
    from goodmpv import paths,console
    assert paths._data is None or Path(paths._data)==base,"profile was initialized before isolation"
    assert Path(paths.data_folder())==base
    from goodmpv.version import VERSION
    (base/"settings.json").write_text(json.dumps(dict(firstRun=False,seenVersion=VERSION,
        autoUpdate=False,autoScan=False,posters=False,vol=0,remVol=False,ssAuto=False,ssSync="Off",ssSave=False,
        subLang="Off",hideDelay="Never",startFull=False,onTop="Never",winSize="Remember last size")),encoding="utf-8")
    if args.lib_dir:paths.LIB=str(Path(args.lib_dir).resolve())
    network=[]
    import urllib.request
    def no_network(*a,**kw):network.append(True);raise AssertionError("real network forbidden")
    urllib.request.urlopen=console._real_urlopen=no_network
    records=[];Host._taskbar=lambda self:mark_endpoint(records)
    sys.argv=["main.py",str(media)]
    import main
    passed,failed=[],[]
    def selftest(engine,_):
        root=engine.rootObjects()[0];host=main.player.HOST;p=root.findChild(main.MpvItem)
        c=Candidates(QGuiApplication.instance(),host,root,records)
        def require(cond,label):
            assert cond,label
            passed.append(label);print("PASS:",label,flush=True)
        def await_(pred,label,n=70):
            for _ in range(n):
                if pred():return
                yield 70
            raise AssertionError(f"timeout {label}: mode={c.mode()}, top={c.top()}, fullscreen={host._fs()}")
        def checks():
            yield from await_(lambda:not p.property("idle") and list(p.property("videoSize"))==[1280,720],"actual silent playback")
            assert host.oneWindow==args.one_window
            c.activate();QTest.keyClick(root,Qt.Key_F11)
            yield from await_(lambda:host._fs() and c.mode()=="active" and c.top() and c.current_marks()==c.targets(),"actual QML F11 fullscreen")
            require(native_rect(c.h)==c.player_rect,"actual QML F11 fullscreen covers exact monitor")
            c.deactivate(c.other)
            yield from await_(lambda:c.mode()=="other-monitor" and c.top(),"actual main retains fullscreen across disjoint foreground")
            require(not host._appActive and not c.current_marks() and host._fsForegroundHook and host._fsLocationHook,"actual app retains topmost when other monitor focused; active-only shell marks cleared")
            assert U.SetWindowPos(c.same,HWND(0),0,0,0,0,SWP_NOMOVE|SWP_NOSIZE|SWP_NOACTIVATE)
            c.event(c.same)
            yield from await_(lambda:c.mode()=="" and c.no_top() and not c.current_marks(),"actual main releases on same monitor foreign")
            require(not host._appActive and above(c.same,c.h) and (host.oneWindow or above(c.same,hwnd(root))),"actual app fullscreen releases temporary priority behind normal same-monitor foreground")
            c.event(c.other)
            yield from await_(lambda:c.mode()=="other-monitor" and c.top(),"actual main reacquire without app activation")
            c.activate();QTest.keyClick(root,Qt.Key_F11)
            yield from await_(lambda:not host._fs() and c.no_top() and not c.current_marks(),"actual QML F11 exit")
            c.foreground_safe()
            require(not network,"actual F11 exit cleans fullscreen, no foreground theft or real network")
        seq=checks()
        def close():
            if host._fs():host._leaveFs()
            host.close();c.cleanup()
        def step():
            try:QTimer.singleShot(max(0,next(seq)),step)
            except StopIteration:close()
            except Exception:failed.append(traceback.format_exc());print(failed[-1],flush=True);close()
        QTimer.singleShot(1000,step)
    main._selftest=selftest
    rc=main.main();print(f"{len(passed)} actual entrypoint fullscreen monitor-focus assertions passed",flush=True)
    return int(bool(rc or failed or not passed))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--screen",required=True)
    p.add_argument("--one-window",action="store_true");p.add_argument("--entrypoint",action="store_true");p.add_argument("--lib-dir")
    args=p.parse_args()
    if args.entrypoint:
        # Set the profile environment before importing app code that reads it.
        with tempfile.TemporaryDirectory(prefix="goodmpv-monitor-focus-",ignore_cleanup_errors=True) as folder:
            sys.exit(entrypoint(args,Path(folder)))
    sys.exit(native(args))
