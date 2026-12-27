"""Maximize -> real fullscreen on the SAME native HWND, then restore.

All native fixtures are 100% transparent, input-transparent, nonactivating
tool windows. No real taskbar COM, foreground change, user media/profile, or
desktop mouse input. --entrypoint additionally exercises both actual QML
mouse triggers with a synthetic silent file. Only the test's visual curtain
is bypassed to avoid showing anything on the user's desktop.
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

from PySide6.QtCore import Qt, QRect, QPointF, QTimer, QUrl, QByteArray
from PySide6.QtGui import QGuiApplication, QWindow, QColor
from PySide6.QtQuick import QQuickWindow, QQuickItem
from PySide6.QtTest import QTest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv import host as hm
from goodmpv.host import Host
from check_fullscreen_zorder import above, topmost
from check_pause_geometry import fixture, rect

U = hm._u
HWND = wintypes.HWND
PASSIVE = Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput


def bounds(h):
    m = hm._MONITORINFO(); m.cbSize = ctypes.sizeof(m)
    assert U.GetMonitorInfoW(U.MonitorFromWindow(h, 2), ctypes.byref(m))
    return Host._rectTuple(m.rcMonitor), Host._rectTuple(m.rcWork)


def wait(app, pred, label, seconds=2.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if pred(): return
        time.sleep(.01)
    raise AssertionError(label)


def no_foreground(*windows):
    own = {int(w.winId()) for w in windows if w is not None}
    assert U.GetForegroundWindow() not in own, "a synthetic fixture took real foreground"


def make_window(screen, offset=50):
    w = QWindow()
    w.setFlags(Qt.Tool | Qt.FramelessWindowHint | PASSIVE)
    w.setOpacity(0)
    w.setScreen(screen)
    g = screen.geometry()
    w.setGeometry(g.left()+offset, g.top()+offset, 200, 120)
    w.show()
    return w


class SafeOverlay(QQuickWindow):
    def setFlags(self, flags):
        super().setFlags(flags | PASSIVE)
    def requestActivate(self): pass


def native():
    app = QGuiApplication([]); app.setQuitOnLastWindowClosed(False)
    screens = app.screens()
    checks = 0
    def require(cond, text):
        nonlocal checks
        assert cond, text
        checks += 1
        print("PASS:", text, flush=True)
    for screen in screens:
        for one in (False, True):
            host = Host(); host.oneWindow = one
            host.setFlags(Qt.Tool | Qt.FramelessWindowHint | PASSIVE)
            host.setOpacity(0); host.setScreen(screen)
            g = screen.geometry()
            host.setGeometry(g.left()+100, g.top()+100, 700, 450)
            overlay = SafeOverlay(); overlay.setOpacity(0); overlay.setColor(QColor(0,0,0,0))
            records = []
            def mark(_ptr, h, on): records.append((int(h),bool(on))); return 0
            host._taskbar = lambda: (None,None,None,mark)
            host._smooth = lambda change,target=None: change()
            host._fullscreenTaskbars = lambda: ()
            host.show(); app.processEvents(); host.attach(overlay); app.processEvents()
            hosthwnd = int(host.winId())
            normal = rect(hosthwnd)
            monitor, work = bounds(hosthwnd)
            selection = [hosthwnd]
            own = host._ownNativeWindow
            other_screen = next((s for s in screens if s != screen), None)
            other = make_window(other_screen) if other_screen else None
            same = make_window(screen,180)
            dock = make_window(screen,220)
            app.processEvents()
            foreign = {int(same.winId()), int(other.winId()) if other else 0}
            host._ownNativeWindow = lambda h: False if int(getattr(h,"value",h) or 0) in foreign else own(h)
            host._foregroundHwnd = lambda: selection[0]
            host._fullscreenTaskbars = lambda: (int(dock.winId()),)
            def current_marks():
                out=set()
                for h,on in records:(out.add if on else out.discard)(h)
                return out
            def targets(): return {hosthwnd} if one else {hosthwnd,int(overlay.winId())}
            def complete():
                return host._fs() and not host._max() and not U.IsZoomed(hosthwnd) and \
                    rect(hosthwnd)==rect(hosthwnd,True)==rect(int(overlay.winId()))==monitor and \
                    host._fullscreenMonitorBounds() is not None and current_marks()==targets()
            try:
                host.toggleFullscreen(); wait(app,complete,"ordinary fullscreen")
                require(True,"normal fullscreen exact outer/client/interface and marks")
                host.toggleFullscreen(); wait(app,lambda:not host._fs() and rect(hosthwnd)==normal and not current_marks(),"ordinary exit")
                require(True,"normal fullscreen exit restores exact prior rect")
                host.toggleMaximized(); wait(app,lambda:host._max() and bool(U.IsZoomed(hosthwnd)),"square maximize")
                maxrect = rect(hosthwnd); placement = Host._rectTuple(host._placement().rc)
                require(rect(hosthwnd,True)==work and not host._fs(),"real native maximize has work-area client")
                host.toggleFullscreen(); wait(app,complete,"maximized fullscreen")
                require(int(host.winId())==hosthwnd,"maximized fullscreen covers actual monitor on unchanged HWND, not native maximize")
                d=int(dock.winId())
                assert U.SetWindowPos(d,hm.HWND_TOPMOST,0,0,0,0,hm.SWP_NOMOVE|hm.SWP_NOSIZE|hm.SWP_NOACTIVATE)
                require(above(d,hosthwnd),"synthetic late dock is truly above fullscreen")
                host._repairTaskbarOverlap()
                wait(app,lambda:above(hosthwnd,d),"overlap repair")
                require(True,"late taskbar repair still raises only our own host")
                if other:
                    selection[0]=int(other.winId()); host._watchFullscreen(); host._updateFullscreenZOrder()
                    wait(app,lambda:host._fullscreenPriorityMode()=="other-monitor" and topmost(hosthwnd) and not current_marks(),"other monitor lease")
                    require(True,"disjoint other-monitor focus keeps topmost, active-only marks released")
                selection[0]=int(same.winId());host._watchFullscreen();host._updateFullscreenZOrder()
                wait(app,lambda:host._fullscreenPriorityMode()=="" and not topmost(hosthwnd) and not current_marks(),"same monitor release")
                require(True,"same-monitor foreign focus relinquishes temporary priority")
                selection[0]=hosthwnd;host._watchFullscreen();host._updateFullscreenZOrder(force=True)
                wait(app,complete,"focus reacquisition")
                host.toggleFullscreen();wait(app,lambda:not host._fs() and host._max() and U.IsZoomed(hosthwnd) and not current_marks(),"restore maximized")
                require(rect(hosthwnd)==maxrect and Host._rectTuple(host._placement().rc)==placement and not topmost(hosthwnd),"fullscreen exit restores maximize and original native restore placement")
                host.toggleMaximized();wait(app,lambda:not host._max() and rect(hosthwnd)==normal,"restore down")
                require(True,"subsequent restore-down returns original normal window")
                if other:
                    host.toggleMaximized();wait(app,lambda:host._max(),"background entry maximize")
                    selection[0]=int(other.winId());host.toggleFullscreen()
                    wait(app,lambda:host._fs() and not U.IsZoomed(hosthwnd) and rect(hosthwnd)==rect(hosthwnd,True)==monitor and host._fullscreenPriorityMode()=="other-monitor" and topmost(hosthwnd) and not current_marks(),"background maximize fullscreen")
                    require(True,"maximized fullscreen can enter under disjoint monitor focus without shell marks")
                    selection[0]=hosthwnd;host._watchFullscreen();host._updateFullscreenZOrder(force=True)
                    host.toggleFullscreen();wait(app,lambda:not host._fs() and host._max(),"background entry exit")
                    host.toggleMaximized();wait(app,lambda:not host._max() and rect(hosthwnd)==normal,"background entry restore down")
                host.toggleMaximized();wait(app,lambda:host._max(),"second maximize")
                host.toggleFullscreen();wait(app,complete,"second fullscreen")
                host.toggleMaximized();wait(app,lambda:not host._fs() and not host._max() and rect(hosthwnd)==normal,"square exit")
                require(True,"square from fullscreen still exits to the original normal rectangle")
                require(host.opacity()==0 and overlay.opacity()==0,"test windows remained invisible")
                no_foreground(host,overlay,same,dock,other)
                require(True,"test never acquired physical desktop focus")
            finally:
                selection[0]=0
                if host._fs(): host._leaveFs()
                host._zClosing=True;host._cancelFullscreenSettle();host._unwatchFullscreen();host._markFs(False,final=True)
                if getattr(host,"_winHook",None): U.UnhookWinEvent(host._winHook);host._winHook=None
                for timer_name in ("_topT","_resizeT","_cursorRepairT"):
                    timer=getattr(host,timer_name,None)
                    if timer:timer.stop()
                if getattr(host,"_filter",None):app.removeNativeEventFilter(host._filter)
                overlay.hide();overlay.destroy();host.hide();host.destroy()
                for w in (same,dock,other):
                    if w:w.hide();w.destroy()
                host.deleteLater();overlay.deleteLater();app.processEvents()
    print(f"{checks} native maximized-fullscreen checks passed",flush=True)


def entrypoint(args, base):
    media = base/"synthetic-silent.mkv"; fixture(media,640,360)
    os.environ.update(GOODMPV_HOME=str(base),GOODMPV_SELFTEST=str(base),GOODMPV_NOFOCUS="1",
                      GOODMPV_ONEWINDOW="1" if args.one_window else "0",GOODMPV_TESTSCREEN=args.screen)
    from goodmpv import paths,console,native_taskbar
    from goodmpv.version import VERSION
    (base/"settings.json").write_text(json.dumps(dict(firstRun=False,seenVersion=VERSION,
        autoUpdate=False,autoScan=False,posters=False,vol=0,remVol=False,ssAuto=False,ssSync="Off",ssSave=False,
        subLang="Off",hideDelay="Never",startFull=False,onTop="Never",winSize="Remember last size")),encoding="utf-8")
    if args.lib_dir: paths.LIB=str(Path(args.lib_dir).resolve())
    import urllib.request
    network=[]
    def no_network(*a,**k):network.append(True);raise AssertionError("network forbidden")
    urllib.request.urlopen=console._real_urlopen=no_network
    native_taskbar.set_process_identity=lambda: None
    records=[]
    def mark(_ptr,h,on):records.append((int(h),bool(on)));return 0
    original_init=Host.__init__
    def setup(self):
        original_init(self)
        self.setFlags(Qt.Tool|Qt.FramelessWindowHint|PASSIVE); self.setOpacity(0)
        self._smooth=lambda change,target=None:change()
        self._fullscreenTaskbars=lambda:()
    Host.__init__=setup
    Host._taskbar=lambda self:(None,lambda *a:0,lambda *a:0,mark)
    # The engine still instantiates the exact real QML controls and handlers.
    # Add invisible/no-focus flags at the initial QML construction, before
    # its normal visible:true, without modifying the source on disk.
    from PySide6.QtQml import QQmlApplicationEngine
    load=QQmlApplicationEngine.load
    def invisible_load(self,path):
        p=Path(path)
        if p.name!="Main.qml":return load(self,path)
        qml=p.read_text(encoding="utf-8").replace("    visible: true\n","    opacity: 0\n    visible: true\n",1)
        qml=qml.replace("flags: Qt.Tool | Qt.FramelessWindowHint\n","flags: Qt.Tool | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput\n",1)
        self.loadData(QByteArray(qml.encode("utf-8")),QUrl.fromLocalFile(str(p.resolve())))
    QQmlApplicationEngine.load=invisible_load
    flags=QQuickWindow.setFlags
    QQuickWindow.setFlags=lambda self,f:flags(self,f|PASSIVE)
    sys.argv=["main.py",str(media)]
    import main
    passed=[];failed=[]
    def selftest(engine,_):
        root=engine.rootObjects()[0];host=main.player.HOST; video=root.findChild(main.MpvItem)
        host._foregroundHwnd=lambda:host._myHwnd
        def require(cond,label):
            assert cond,label
            passed.append(label);print("PASS:",label,flush=True)
        def awaiting(pred,label,n=90):
            for _ in range(n):
                if pred():return
                yield 60
            raise AssertionError("timeout: "+label)
        def click(name):
            # Repeater-created button delegates are visual children, not
            # necessarily QObject descendants of the QQuickWindow.
            pending=[root.contentItem()]; candidates=[]
            while pending:
                it=pending.pop();pending.extend(it.childItems())
                if it.objectName()==name and it.isVisible() and it.width()>0 and it.height()>0:candidates.append(it)
            assert candidates,name
            item=candidates[0]
            point=item.mapToScene(QPointF(item.width()/2,item.height()/2)).toPoint()
            QTest.mouseClick(root,Qt.LeftButton,Qt.NoModifier,point)
        def double():
            root.setProperty("selftestCmd","poke")
            QTest.mouseDClick(root,Qt.LeftButton,Qt.NoModifier,QPointF(root.width()/2,root.height()/2).toPoint())
        def exact():
            h=int(host.winId()); return host._fs() and not host._max() and not U.IsZoomed(h) and rect(h)==rect(h,True)==rect(int(root.winId()))==bounds(h)[0]
        def checks():
            yield from awaiting(lambda:not video.property("idle") and list(video.property("videoSize"))==[640,360],"synthetic visual playback")
            yield 1200
            h=int(host.winId()); normal=rect(h)
            root.setProperty("selftestCmd","poke");yield 100
            click("windowMaximize");yield from awaiting(lambda:host._max() and U.IsZoomed(h),"actual titlebar square maximize")
            require(not host._fs() and rect(h,True)==bounds(h)[1],"actual square yields native maximize work area")
            double();yield from awaiting(exact,"actual video double-click from maximize")
            require(True,"actual QML double-click enters whole-monitor native fullscreen")
            double();yield from awaiting(lambda:not host._fs() and host._max() and U.IsZoomed(h),"actual double-click exits")
            require(True,"actual double-click exit restores maximize")
            root.setProperty("selftestCmd","poke");yield 120
            click("playbackFullscreen");yield from awaiting(exact,"actual fullscreen button from maximize")
            require(True,"actual QML fullscreen button enters whole-monitor native fullscreen")
            root.setProperty("selftestCmd","poke");yield 120
            click("playbackFullscreen");yield from awaiting(lambda:not host._fs() and host._max() and U.IsZoomed(h),"actual button exits")
            require(True,"actual fullscreen button exit restores maximize")
            click("windowMaximize");yield from awaiting(lambda:not host._max() and rect(h)==normal,"actual restore normal")
            require(host.opacity()==0 and root.opacity()==0 and not network,"both triggers verified; invisible, isolated, no network")
            no_foreground(host,root)
        seq=checks()
        def finish():
            if host._fs():host._leaveFs()
            host.close()
        def step():
            try:QTimer.singleShot(max(0,next(seq)),step)
            except StopIteration:finish()
            except Exception:failed.append(traceback.format_exc());print(failed[-1],flush=True);finish()
        QTimer.singleShot(600,step)
    main._selftest=selftest
    rc=main.main();print(f"{len(passed)} actual maximized-fullscreen entrypoint checks passed",flush=True)
    return int(bool(rc or failed or not passed))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entrypoint",action="store_true")
    parser.add_argument("--one-window",action="store_true")
    parser.add_argument("--screen")
    parser.add_argument("--lib-dir")
    args=parser.parse_args()
    if args.entrypoint:
        assert args.screen,"secondary monitor selector required"
        with tempfile.TemporaryDirectory(prefix="goodmpv-maxfullscreen-",ignore_cleanup_errors=True) as f:
            sys.exit(entrypoint(args,Path(f)))
    native()
