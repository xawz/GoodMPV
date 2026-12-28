"""Focused native cursor/edge regression through GoodMPV's real Library entry point.

Qt runs offscreen, in an isolated temporary profile. Win32 MSGs are synthetic
and routed through the actual Host methods; user32 cursor, hit point, capture
and window visibility/ownership calls are simulated. No real desktop cursor,
window placement, focus or capture is changed. Both host topology modes run in
fresh processes to preserve actual Qt cursor/override state isolation.
"""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import traceback
from unittest.mock import patch

os.environ.update(QT_QPA_PLATFORM="offscreen", GOODMPV_QUICKAPI="software",
                  GOODMPV_NOFOCUS="1", QT_QUICK_CONTROLS_STYLE="Basic",
                  QT_QUICK_CONTROLS_HOVER_ENABLED="1")
os.environ.pop("GOODMPV_TESTSCREEN", None)
from PySide6.QtCore import QObject, QPoint, QPointF, Qt, QTimer
os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"])/"Fonts"))
from PySide6.QtGui import QCursor,QGuiApplication
from PySide6.QtTest import QTest
from check_ar_status_integration import walk

WM_NCHITTEST=0x0084;WM_SETCURSOR=0x0020;WM_MOUSEMOVE=0x0200
WM_NCMOUSEMOVE=0x00A0;WM_ENTERSIZEMOVE=0x0231;WM_EXITSIZEMOVE=0x0232
WM_CAPTURECHANGED=0x0215;WM_CANCELMODE=0x001F;WM_SIZE=0x0005
WM_MOVE=0x0003;WM_ACTIVATE=0x0006;HTCLIENT=1;HTTRANSPARENT=-1
IDC_ARROW=32512;IDC_IBEAM=32513;IDC_SIZEWE=32644;IDC_SIZENS=32645
IDC_SIZENWSE=32642;IDC_SIZENESW=32643;IDC_SIZEALL=32646;IDC_HAND=32649
HOST=10101;OVERLAY=10102;RECREATED=10103;OTHER=20201;SAME_PROCESS_OTHER=20202


def integer(v):
    return int(v.value or 0) if hasattr(v,"value") else int(v or 0)


def packed(x,y):
    return (x&0xffff)|((y&0xffff)<<16)


class Win32:
    """Exact synthetic geometry/native ownership, never forwards a cursor call."""
    def __init__(self,mode):
        self.rect=(-1900,-250,-620,550)
        self.point=(-1300,150);self.hit_window=OVERLAY;self.foreground=HOST
        self.cursor=self.handle(IDC_ARROW);self.capture=0;self.writes=[]
        self.mode=mode;self.maximized=False;self.minimized=False;self.overlay=OVERLAY
        self.key_pressed=False;self.valid=True
    def handle(self,n):return 0x200000+integer(n)
    def LoadCursorW(self,instance,name):return self.handle(name)
    def GetCursor(self):return self.cursor
    def SetCursor(self,c):
        old=self.cursor;self.cursor=integer(c);self.writes.append(self.cursor);return old
    def GetCursorPos(self,p):
        dst=ctypes.cast(p,ctypes.POINTER(wintypes.POINT)).contents;dst.x,dst.y=self.point;return 1
    def GetMessagePos(self):return packed(*self.point)
    def WindowFromPoint(self,p):return self.hit_window
    def GetForegroundWindow(self):return self.foreground
    def GetCapture(self):return self.capture
    def GetAsyncKeyState(self,k):return -32768 if self.key_pressed else 0
    def GetKeyState(self,k):return self.GetAsyncKeyState(k)
    def GetWindowRect(self,h,p):
        if not self.valid:return 0
        r=ctypes.cast(p,ctypes.POINTER(wintypes.RECT)).contents;r.left,r.top,r.right,r.bottom=self.rect;return 1
    def GetClientRect(self,h,p):
        r=ctypes.cast(p,ctypes.POINTER(wintypes.RECT)).contents;r.left=r.top=0;r.right=self.rect[2]-self.rect[0];r.bottom=self.rect[3]-self.rect[1];return 1
    def ClientToScreen(self,h,p):
        q=ctypes.cast(p,ctypes.POINTER(wintypes.POINT)).contents;q.x+=self.rect[0];q.y+=self.rect[1];return 1
    def ScreenToClient(self,h,p):
        q=ctypes.cast(p,ctypes.POINTER(wintypes.POINT)).contents;q.x-=self.rect[0];q.y-=self.rect[1];return 1
    def GetParent(self,h):return HOST if self.mode and integer(h)==self.overlay else 0
    def GetWindow(self,h,cmd):return HOST if cmd==4 and integer(h)==self.overlay else 0
    def GetAncestor(self,h,cmd):return HOST if integer(h)==self.overlay and (self.mode or cmd==3) else integer(h)
    def IsWindow(self,h):return int(integer(h) in (HOST,self.overlay,OTHER,SAME_PROCESS_OTHER))
    def IsWindowVisible(self,h):return self.IsWindow(h)
    def IsZoomed(self,h):return self.maximized
    def IsIconic(self,h):return self.minimized
    def IsChild(self,parent,h):return self.mode and integer(parent)==HOST and integer(h)==self.overlay
    def GetWindowThreadProcessId(self,h,p):
        if p:ctypes.cast(p,ctypes.POINTER(wintypes.DWORD)).contents.value=os.getpid() if integer(h)!=OTHER else os.getpid()+1000
        return 1
    # Messages from the test may touch geometry/activation bookkeeping but must
    # never perform any physical window/capture operations.
    def SetWindowPos(self,*a):return 1
    def SendMessageW(self,*a):return 0
    def PostMessageW(self,*a):return 1
    def DefWindowProcW(self,*a):return 0
    def GetWindowLongPtrW(self,*a):return 0
    def SetWindowLongPtrW(self,*a):return 0


def run(base,one_window):
    os.environ.update(GOODMPV_HOME=str(base),GOODMPV_SELFTEST=str(base),GOODMPV_ONEWINDOW="1" if one_window else "0")
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from goodmpv import paths, console, host as native
    from goodmpv.version import VERSION
    folder=base/"media"/"TV"/"Quiet Fixture";folder.mkdir(parents=True)
    (folder/"Quiet Fixture S01E01.mkv").write_bytes(b"synthetic metadata only")
    (base/"settings.json").write_text(json.dumps(dict(firstRun=False,seenVersion=VERSION,autoScan=False,autoUpdate=False,
        libPath=str(base/"media"),posters=False,ssAuto=False,ssSync="Off",ssSave=False,subLang="Off",skAuto=False,skLib=False,
        vol=0,startFull=False,onTop="Never",winW=1280,winH=800,oneWindow=one_window)),encoding="utf-8")
    assert paths._data is None
    import urllib.request
    network=[]
    def no_network(*a,**kw):network.append(True);raise AssertionError("unexpected external request")
    sys.argv=["main.py"]
    import main
    class NullOutputs(main.player.mpv.MPV):
        def __init__(self,*a,**kw):
            kw.pop("wid",None);kw.update(vo="null",ao="null",hwdec="no");super().__init__(*a,**kw)
    w=Win32(one_window)
    native_patch=patch.object(native,"_u",w)
    class OffscreenHost(main.Host):
        def showEvent(self,ev):pass
        def _taskbar(self):return None
        def _updateFullscreenZOrder(self,*a,**kw):pass
        def attach(self,overlay):
            assert QGuiApplication.platformName()=="offscreen"
            native_patch.start() # keep cursor APIs simulated for all async repairs until app quits
            self._overlay=overlay;self._myHwnd=HOST;self._ovHwnd=OVERLAY
            # Stub native child recreation timer: test explicitly installs the
            # new current child handle below, without creating a desktop HWND.
            self._resizeT=QTimer(self);self._resizeT.setSingleShot(True)
            overlay.resize(1280,800)
    checks=[];errors=[]
    def require(condition,label):
        assert condition,label
        print("PASS:",label,flush=True);checks.append(label)
    def selftest(engine,_):
        root=engine.rootObjects()[0];h=main.player.HOST
        hub=next(i for i in walk(root.contentItem()) if i.objectName()=="libraryHub")
        def msg(hwnd,message,wp=0,lp=0):
            m=wintypes.MSG();m.hWnd=hwnd;m.message=message;m.wParam=wp;m.lParam=lp;m.pt.x,m.pt.y=w.point
            if hwnd==HOST:return h.nativeEvent(b"windows_generic_MSG",ctypes.addressof(m))
            return h.nativeEventFilter(b"windows_generic_MSG",ctypes.addressof(m))
        def hit(hwnd,x,y):return msg(hwnd,WM_NCHITTEST,0,packed(x,y))
        def client_cursor(hwnd):return msg(hwnd,WM_SETCURSOR,hwnd,packed(HTCLIENT,WM_MOUSEMOVE))
        def point(x,y,owner=OVERLAY):w.point=(x,y);w.hit_window=owner
        def stale(cursor=IDC_SIZEWE):w.cursor=w.handle(cursor);w.writes.clear()
        def normal(shape=Qt.ArrowCursor):root.setCursor(QCursor(shape));w.cursor=w.handle(IDC_ARROW);w.writes.clear()
        def cases():
            assert hub.isVisible(),"actual Library not visible"
            require(h.oneWindow==one_window and root.property("hubShown") and not root.property("pointerHidden"),"actual Library idle in expected window topology; no hidden playback cursor")
            l,t,r,b=w.rect;cx,cy=(l+r)//2,(t+b)//2
            def visible(name):return next((x for x in walk(root.contentItem()) if x.objectName()==name and x.isVisible()),None)
            def center(obj):return obj.mapToScene(QPointF(obj.width()/2,obj.height()/2)).toPoint()
            def move(pos):
                QTest.mouseMove(root,pos)
                point(l+pos.x(),t+pos.y(),w.overlay)
            # Hover the actual idle Library background and actual controls.
            # QTest is scoped to the offscreen window, not the desktop cursor.
            move(QPoint(700,500));yield 40
            assert root.cursor().shape()==Qt.ArrowCursor
            w.point=(cx,cy)
            point(l+1,cy);require(hit(HOST,l+1,cy)==(True,10) and hit(OVERLAY,l+1,cy)==(True,HTTRANSPARENT),"real horizontal resize edge remains native")
            move(QPoint(700,500));yield 40
            stale();client_cursor(w.overlay)
            require(w.cursor==w.handle(IDC_ARROW),"moving from native horizontal edge into ordinary Library background repairs sticky resize cursor")
            # The redesigned header search button is a standard Qt Button
            # (not a hand-cursor MouseArea). Use a visible actual Library
            # card/control with explicit hand intent for that same check.
            hand=None
            for _ in range(100):
                for i in walk(hub):
                    if not (i.isVisible() and i.isEnabled() and i.width()>0 and i.height()>0
                            and i.property("cursorShape")==Qt.PointingHandCursor):
                        continue
                    p=center(i)
                    if 10<p.x()<root.width()-10 and 10<p.y()<root.height()-10:
                        hand=i;break
                if hand is not None:break
                yield 25
            assert hand is not None,"no visible Library control with hand intent"
            move(center(hand));yield 60
            # Offscreen cannot propagate the QML item's cursor to the
            # platform. Verify its real intent before supplying the shape.
            assert hand.property("cursorShape")==Qt.PointingHandCursor
            root.setCursor(QCursor(Qt.PointingHandCursor))
            stale();client_cursor(w.overlay)
            require(w.cursor==w.handle(IDC_HAND),"sticky native resize restores the expected Qt hand cursor for a Library control")
            toggle=visible("librarySearchToggle");assert toggle is not None
            QTest.mouseClick(root,Qt.LeftButton,Qt.NoModifier,center(toggle));yield 250
            field=visible("librarySearchField");assert field is not None
            move(center(field));yield 60
            assert field.metaObject().indexOfProperty("text")>=0
            root.setCursor(QCursor(Qt.IBeamCursor))
            stale();client_cursor(w.overlay)
            require(w.cursor==w.handle(IDC_IBEAM),"sticky native resize restores the expected Qt I-beam for Library text input")
            move(QPoint(700,500));yield 60
            root.setCursor(QCursor(Qt.ArrowCursor))
            # A resize exit/state transition must clear a stale cursor without
            # waiting for the next pointer movement, provided our client owns it.
            msg(HOST,WM_ENTERSIZEMOVE);stale();client_cursor(w.overlay)
            require(w.cursor==w.handle(IDC_SIZEWE) and not w.writes,"native resize loop still owns its resize cursor")
            msg(HOST,WM_EXITSIZEMOVE);yield 60
            require(w.cursor==w.handle(IDC_ARROW),"exit from active native resizing restores ordinary interior cursor")
            # Simulate maximized/fullscreen state changes on the same Host;
            # offscreen QWindow state creates no native shell/focus changes.
            stale();h.setWindowState(Qt.WindowMaximized);w.maximized=True;msg(HOST,WM_SIZE);yield 60
            require(w.cursor==w.handle(IDC_ARROW),"maximize clears stale edge cursor while interior remains owned")
            stale();h.setWindowState(Qt.WindowNoState);w.maximized=False;msg(HOST,WM_SIZE);yield 60
            require(w.cursor==w.handle(IDC_ARROW),"restore clears stale edge cursor without a new mouse move")
            # Intentional Qt choices must remain intact; repair is targeted to
            # Win32 size cursors only, never overriding a playback hide request.
            h.setCursorHidden(True);stale();client_cursor(w.overlay);yield 40
            require(not w.writes,"intentional playback blank cursor override is not replaced by arrow")
            h.setCursorHidden(False);yield 40
            w.cursor=w.handle(IDC_IBEAM);w.writes.clear();client_cursor(w.overlay)
            require(not w.writes and w.cursor==w.handle(IDC_IBEAM),"a normal existing text cursor is not overwritten by repair")
            # A recreated one-window child uses the current HWND rather than
            # retaining the destroyed HWND from before resize.
            if one_window:
                h._ovHwnd=RECREATED;w.overlay=RECREATED;point(cx,cy,RECREATED)
                stale();client_cursor(RECREATED)
                require(w.cursor==w.handle(IDC_ARROW),"recreated current child owns interior recovery after resize")
                stale();point(cx,cy,OVERLAY);client_cursor(OVERLAY)
                require(not w.writes,"destroyed previous child handle cannot affect cursor")
            require(not network,"actual app fixture made no external requests")
            yield 30
        g=cases()
        def step():
            try:
                QTimer.singleShot(next(g),step)
            except StopIteration:QGuiApplication.instance().quit()
            except Exception:errors.append(traceback.format_exc());print(errors[-1],flush=True);QGuiApplication.instance().quit()
        QTimer.singleShot(250,step)
    with patch.object(main,"_selftest",selftest),patch.object(main,"Host",OffscreenHost),patch.object(main.player.mpv,"MPV",NullOutputs),\
         patch.object(console,"_real_urlopen",no_network),patch.object(urllib.request,"urlopen",no_network):
        try:rc=main.main()
        finally:native_patch.stop()
    print(len(checks),"cursor checks passed", "one-window" if one_window else "owned-overlay",flush=True)
    return int(bool(rc or errors or network or not checks))

if __name__=="__main__":
    if len(sys.argv)>1:
        with tempfile.TemporaryDirectory(prefix="GoodMPV-cursor-qa-",ignore_cleanup_errors=True) as d:
            sys.exit(run(Path(d),sys.argv[1]=="one-window"))
    for mode in ("owned-overlay","one-window"):
        proc=subprocess.run([sys.executable,"-B",str(Path(__file__).resolve()),mode])
        if proc.returncode:sys.exit(proc.returncode)
