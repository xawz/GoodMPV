"""Native mini-player regression through the actual GoodMPV entrypoint.

Historical pre-frame-bridge passive-window fixture. Starting with 1.3.4,
the moving native video cover requires real rendered swap proof, which
these deliberately invisible windows cannot provide. Use the current
private-desktop check_recorded_composite_134_ui.py (including --tracks-only
for selected external silent audio and SRT continuity) and
check_fullscreen_click_136_ui.py for authoritative live-render regression.
Retained for historical behavior; existing assertions are unchanged.

Uses only a synthetic silent MKV, a temporary profile, transparent passive
windows, and local QTest input. The fixture does not touch the desktop focus,
real taskbar, actual media, or real network. Only initial QML visibility is
deferred until the overlay has been made transparent.
"""
import argparse
import ctypes
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import traceback

from PySide6.QtCore import Qt, QPointF, QTimer, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from check_pause_geometry import fixture, rect
from goodmpv.video_target import physical_region


def run(base,args):
    media=base/"media";media.mkdir()
    a,b=media/"Synthetic Series S01E01.mkv",media/"Other Series S01E01.mkv"
    fixture(a,640,360);fixture(b,960,540)
    # External fixture tracks: all-zero PCM routed to mpv's null audio
    # output, never the computer's speakers; plain synthetic subtitle text.
    import wave
    audio=base/"silence.wav"; sub=base/"fixture.srt"
    with wave.open(str(audio),"wb") as f:
        f.setnchannels(1);f.setsampwidth(2);f.setframerate(8000);f.writeframes(bytes(8000*60*2))
    sub.write_text("1\n00:00:00,000 --> 00:00:55,000\nSynthetic regression subtitle\n",encoding="utf-8")
    os.environ.update(GOODMPV_HOME=str(base),GOODMPV_SELFTEST=str(base),
                      GOODMPV_NOFOCUS="1",GOODMPV_ONEWINDOW="1" if args.one_window else "0")
    os.environ.pop("GOODMPV_QUICKAPI",None)
    from goodmpv import paths,console
    from goodmpv.version import VERSION
    if args.lib_dir:paths.LIB=str(Path(args.lib_dir).resolve())
    (base/"settings.json").write_text(json.dumps(dict(
        firstRun=False,seenVersion=VERSION,libPath=str(media),winSize="Remember last size",
        winW=1000,winH=620,onTop="Never",autoUpdate=False,autoScan=False,posters=False,
        ssAuto=False,ssSync="Off",ssSave=False,subLang="Off",vol=0,remVol=False,
        hideDelay="Never",startFull=False,libraryMotion="full",miniWidth=360,miniX=1,miniY=1,extra="ao=null",
    )),encoding="utf-8")
    import urllib.request
    attempts=[]
    def no_network(*a,**kw):
        attempts.append(True);raise AssertionError("network forbidden in fixture")
    urllib.request.urlopen=console._real_urlopen=no_network
    sys.argv=["main.py",str(a)]
    import main
    from goodmpv.host import Host
    old_show=Host.show;old_attach=Host.attach
    passive=Qt.WindowDoesNotAcceptFocus|Qt.WindowTransparentForInput
    def show(self):
        self.setFlags(self.flags()|Qt.Tool|passive);self.setOpacity(0);old_show(self)
    def attach(self,overlay):
        overlay.setOpacity(0);old_attach(self,overlay);overlay.setOpacity(0)
    Host.show=show;Host.attach=attach
    Host._smooth=lambda self,change,target=None:change()
    Host._taskbar=lambda self:None
    Host._fullscreenTaskbars=lambda self:()
    class PassiveEngine(QQmlApplicationEngine):
        def load(self,path):
            text=Path(path).read_text(encoding="utf-8")
            assert "    visible: true" in text
            self.loadData(text.replace("    visible: true","    visible: false",1).encode("utf-8"),
                          QUrl.fromLocalFile(str(path)))
    main.QQmlApplicationEngine=PassiveEngine
    failed=[];checks=[]
    U=ctypes.windll.user32
    U.GetForegroundWindow.restype=W.HWND
    U.GetClassNameW.argtypes=[W.HWND,W.LPWSTR,ctypes.c_int]
    @ctypes.WINFUNCTYPE(W.BOOL,W.HWND,W.LPARAM)
    def visit(h,l):
        cn=ctypes.create_unicode_buffer(64);U.GetClassNameW(h,cn,64)
        if cn.value=="mpv":children.append(int(h))
        return True
    children=[]
    def kiddies(target):
        children.clear();U.EnumChildWindows(target,visit,0);return tuple(children)

    def selftest(engine,_):
        root=engine.rootObjects()[0];host=main.player.HOST
        player=root.findChild(main.MpvItem);st=engine.rootContext().contextProperty("settings")
        def require(ok,label):
            assert ok,label
            checks.append(label);print("PASS:",label,flush=True)
        def wait(pred,label,n=100):
            for _ in range(n):
                if pred():return
                yield 50
            raise AssertionError("Timeout "+label+" stage="+str(root.property("stageRect"))+
                                 " mini="+str(root.property("miniMode"))+
                                 " idle="+str(player.property("idle")))
        def rr():return root.property("stageRect")
        def command(s):root.setProperty("selftestCmd",s)
        def media_path():return player.property("path")
        def visual_item(name):
            def descend(item):
                if item.objectName()==name:return item
                for child in item.childItems():
                    found=descend(child)
                    if found:return found
                return None
            return root.findChild(QQuickItem,name) or descend(root.contentItem())
        def click(name):
            obj=visual_item(name);assert obj and obj.isVisible(),name
            p=obj.mapToScene(QPointF(obj.width()/2,obj.height()/2)).toPoint()
            QTest.mouseMove(root,p);QTest.qWait(100)
            QTest.mouseClick(root,Qt.LeftButton,Qt.NoModifier,p)
        def drag(name,dx,dy):
            obj=visual_item(name);assert obj and obj.isVisible(),name
            point=QPointF(obj.width()*.24,obj.height()*.48) if name=="miniDragRegion" else QPointF(obj.width()/2,obj.height()/2)
            p=obj.mapToScene(point).toPoint()
            QTest.mouseMove(root,p);QTest.mousePress(root,Qt.LeftButton,Qt.NoModifier,p)
            for i in range(1,7):
                q=p+QPointF(dx*i/6,dy*i/6).toPoint()
                QTest.mouseMove(root,q,16)
            QTest.mouseRelease(root,Qt.LeftButton,Qt.NoModifier,p+QPointF(dx,dy).toPoint())
        def bounded():
            r=rr();b=root.property("miniBounds")
            return (r.x()>=b.x()-.5 and r.y()>=b.y()-.5 and r.right()<=b.right()+.5 and
                    r.bottom()<=b.bottom()+.5 and abs(r.width()/r.height()-16/9)<.01)
        def native_exact():
            r=rr();h=int(host.winId());cr=rect(h,True)
            actual=physical_region((r.x(),r.y(),r.width(),r.height()),False,host.devicePixelRatio(),cr[2]-cr[0],cr[3]-cr[1])
            return host._videoTarget.physical==actual
        def settled_mini():
            return bool(root.property("miniMode") and not root.property("stageAnimating") and root.property("hubShown"))
        def settled_full():
            return bool(not root.property("miniMode") and not root.property("stageAnimating") and not root.property("stageOpening") and not root.property("hubShown") and not player.property("idle"))
        def valid_session(target,child,instance,path):
            return host._videoTarget.handle==target and kiddies(target)==child and player.mpv is instance and media_path()==path

        def cases():
            yield from wait(lambda:not player.property("idle") and player.property("duration")>0 and bool(root.property("nativeMiniAvailable")),"real native player")
            yield 500
            player.mpv.command("audio-add",str(audio),"select")
            player.mpv.command("sub-add",str(sub),"select")
            def selected():
                return tuple(player.mpv._get_property(k) for k in ("aid","sid"))
            yield from wait(lambda:all(isinstance(v,int) and v>0 for v in selected()),"synthetic audio/subtitle tracks selected")
            yield 250
            track_ids=selected()
            require(str(player.mpv._get_property("current-ao"))=="null","actual selected silence uses null audio output")
            target=host._videoTarget.handle;child=kiddies(target);instance=player.mpv;path=media_path()
            require(len(child)==1 and host._videoTarget.full and root.size()==host.size(),"single native libmpv child behind overlay")
            mini_ui=visual_item("miniPlayer")
            require(not mini_ui.property("feedActive") and mini_ui.property("position")==0 and mini_ui.property("duration")==0
                    and mini_ui.property("mediaTitle")=="","full playback leaves hidden mini feed inactive")
            before=player.property("position")
            command("mini")
            require(root.property("stageAnimating") and root.property("miniMode"),"full to mini enters real geometry animation")
            yield 150
            r=rr()
            require(360<r.width()<root.width() and not host._videoTarget.full,"native region moves during morph")
            yield from wait(settled_mini,"mini settle")
            yield from wait(lambda:player.drawSize() and abs(player.drawSize()[0]-host._videoTarget.physical[2])<=2,"native mini OSD settle")
            require(bounded() and native_exact() and valid_session(target,child,instance,path),"mini live target/decoder same exact child, bounded 16:9")
            yield 1100
            require(player.property("position")>before and not player.property("paused"),"playback advances while Library is visible")
            visual=mini_ui.property("position")
            require(mini_ui.property("feedActive") and abs(visual*4-round(visual*4))<1e-6
                    and abs(player.property("position")-visual)<.4,"visible mini feed is notification-sampled to quarter-seconds")
            img=root.grabWindow();assert not img.isNull()
            dpr=img.width()/root.width();r=rr()
            sample=img.pixelColor(round((r.x()+r.width()*.25)*dpr),round((r.y()+r.height()*.50)*dpr))
            outside=img.pixelColor(round(20*dpr),round(90*dpr))
            require(sample.alpha()<10 and outside.alpha()>200,"actual QSG alpha hole exposes live native region only")
            click("miniPlayPause")
            yield from wait(lambda:player.property("paused"),"mini explicit pause")
            paused_at=player.property("position")
            y0=rr().y();x0=rr().x()
            drag("miniDragRegion",-150,-100)
            yield 250
            require(rr().x()<x0-50 and rr().y()<y0-40 and bounded() and native_exact(),"actual mini drag clamps native video and preserves aspect")
            require(st.get("miniX")<.98 and st.get("miniY")<.98,"drag persisted normalized position at release")
            w0=rr().width();drag("miniResize-SE",70,40);yield 300
            require(rr().width()>w0+25 and bounded() and native_exact() and st.get("miniWidth")>w0+20,"actual corner resize persists independent width")
            drag_focus=visual_item("miniDragRegion");drag_focus.forceActiveFocus();yield 100
            x1=rr().x();QTest.keyClick(root,Qt.Key_Left);yield 120
            require(rr().x()<x1-4 and bounded() and native_exact(),"explicitly focused mini surface arrow moves within client")
            grip_focus=visual_item("miniResize-SE");grip_focus.forceActiveFocus();yield 100
            w1=rr().width();QTest.keyClick(root,Qt.Key_Right,Qt.ShiftModifier);yield 120
            require(rr().width()>w1+8 and bounded() and native_exact() and st.get("miniWidth")>w1+5,
                    "explicitly focused corner arrow resizes and persists 16:9")
            click("miniExpand")
            yield from wait(settled_full,"expand settled")
            require(valid_session(target,child,instance,path) and host._videoTarget.full and player.property("paused")
                    and selected()==track_ids and abs(player.property("position")-paused_at)<1.0,
                    "expand same paused decoder/position/selected audio and subtitle IDs")
            command("mini");yield 80;command("expand-mini")
            yield from wait(settled_full,"rapid reversal")
            require(valid_session(target,child,instance,path) and host._videoTarget.full,"rapid reverse leaves exactly one full surface")
            st.set("libraryMotion","off");command("mini")
            require(settled_mini() and native_exact(),"Off snaps immediately")
            command("expand-mini");require(settled_full(),"Off restore immediate")
            st.set("libraryMotion","reduced");command("mini")
            require(root.property("stageAnimating") and rr().width()<root.width()/2,"Reduced motion snaps geometry, fades chrome")
            yield from wait(settled_mini,"reduced settle")
            st.set("libraryMotion","full");click("miniClose")
            yield from wait(lambda:player.property("idle") and not root.property("stageMaskActive"),"explicit close stops")
            yield 500
            require(not root.property("miniMode") and host._videoTarget.handle==target and not kiddies(target),"close releases actual renderer and idle layer, not target identity")
            command("play:"+str(b))
            require(root.property("stageAnimating") and rr().width()<root.width()*.9,"fresh Play without visual origin uses noticeable center fallback")
            yield from wait(settled_full,"new title")
            require(host._videoTarget.handle==target and player.mpv is instance and Path(media_path()).name==b.name,"fresh title uses same libmpv instance and stable parent")
            path2=media_path();child2=kiddies(target)
            command("mini");yield from wait(settled_mini,"mini new title")
            prior_width=rr().width()
            host.resize(760,460);yield 350
            require(bounded() and native_exact() and valid_session(target,child2,instance,path2),"live mini remains bounded on host client resize")
            host.resize(1000,620);yield 350
            require(abs(rr().width()-prior_width)<1 and bounded() and native_exact(),"saved mini width restores when viewport grows")
            command("expand-mini");yield from wait(settled_full,"expand before maximize")
            host.toggleMaximized();yield from wait(lambda:host.maximized,"native maximize")
            host.toggleFullscreen();yield from wait(lambda:host.fullscreen,"native fullscreen")
            yield 250
            require(host._videoTarget.full and valid_session(target,child2,instance,path2),"maximized fullscreen preserves stable native target")
            command("mini");yield from wait(lambda:settled_mini() and not host.fullscreen and host.maximized,"mini from fullscreen")
            require(native_exact() and valid_session(target,child2,instance,path2),"mini from fullscreen restores prior maximize and keeps renderer")
            st.set("libraryMotion","off");command("fs")
            yield from wait(lambda:settled_full() and host.fullscreen,"Off mini fullscreen shortcut")
            require(host._videoTarget.full and valid_session(target,child2,instance,path2),"fullscreen shortcut from mini expands and enters native fullscreen")
            command("mini");yield from wait(lambda:settled_mini() and not host.fullscreen and host.maximized,"second mini fullscreen return")
            require(native_exact() and valid_session(target,child2,instance,path2),"second fullscreen handoff restores same live mini")
            require(not attempts and U.GetForegroundWindow() not in (int(host.winId()),int(root.winId())),"isolated no network/foreground")
        iterator=cases()
        def step():
            try:QTimer.singleShot(max(0,next(iterator)),step)
            except StopIteration:host.close()
            except Exception:
                failed.append(traceback.format_exc());print(failed[-1],flush=True);host.close()
        QTimer.singleShot(900,step)
    main._selftest=selftest
    code=main.main()
    print(f"{len(checks)} native mini assertions; oneWindow={args.one_window}",flush=True)
    return int(bool(code or failed or not checks))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--one-window",action="store_true")
    parser.add_argument("--lib-dir")
    with tempfile.TemporaryDirectory(prefix="goodmpv-mini-regression-",ignore_cleanup_errors=True) as folder:
        sys.exit(run(Path(folder),parser.parse_args()))
