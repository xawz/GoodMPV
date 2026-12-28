"""Scoped GUI test for the startup-console shortcut, through main.main().

Offscreen Qt (software), isolated temporary profiles and silent test media.
QTest events are sent exclusively to the test windows. Native desktop HWND
attachment/activation is not exercised. A separate offscreen QQuickWindow
models another window receiving keys; no global keyboard hooks or inputs.
The optional --baseline reports original behavior without requiring a pass.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import traceback
import urllib.request
import wave
from unittest.mock import patch

os.environ.update(QT_QPA_PLATFORM="offscreen", GOODMPV_QUICKAPI="software",
                  GOODMPV_NOFOCUS="1", QT_QUICK_CONTROLS_STYLE="Basic")
os.environ.pop("GOODMPV_TESTSCREEN", None)
os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"])/"Fonts"))
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QGuiApplication, QKeyEvent, QWindow
from PySide6.QtQuick import QQuickWindow
from PySide6.QtTest import QTest
from PySide6.QtNetwork import QNetworkRequest
from check_ar_status_integration import walk, variant

def run(base, one, baseline=False):
    os.environ.update(GOODMPV_HOME=str(base),GOODMPV_SELFTEST=str(base),
                      GOODMPV_ONEWINDOW="1" if one else "0")
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from goodmpv import console, host as native, library, netcache, paths
    from goodmpv.version import VERSION
    assert paths._data is None
    media=base/"media"/"TV"/"Quiet Fixture";media.mkdir(parents=True)
    sample=media/"Quiet Fixture S01E01.wav"
    with wave.open(str(sample),"wb") as f:
        f.setparams((1,2,8000,0,"NONE","not compressed"));f.writeframes(b"\0\0"*8000*90)
    # Indexed placeholder video only for the detail page; playback uses silent WAV.
    (media/"Quiet Fixture S01E02.mkv").write_bytes(b"synthetic media")
    cfg=dict(firstRun=False,seenVersion=VERSION,libPath=str(base/"media"),
             autoScan=False,autoUpdate=False,posters=False,ssAuto=False,
             ssKey="",ssSync="Off",ssSave=False,subLang="Off",skAuto=False,skLib=False,
             vol=0,startFull=False,onTop="Never",winW=1440,winH=850,
             oneWindow=one,hideDelay="Never")
    (base/"settings.json").write_text(json.dumps(cfg),encoding="utf-8")
    unexpected=[];checks=[];failures=[]
    def no_network(*a,**kw):
        unexpected.append("urllib");raise AssertionError("external requests blocked in QA")
    orig_qreq=netcache._Manager.createRequest
    def qreq(obj,op,request,data=None):
        if request.url().scheme() in ("http","https"):
            unexpected.append("Qt");request=QNetworkRequest(request);request.setUrl(QUrl.fromLocalFile(str(base/"blocked")))
        return orig_qreq(obj,op,request,data)
    sys.argv=["main.py"]
    import main
    activate=QWindow.requestActivate # before GOODMPV_NOFOCUS suppresses native requests
    class NullOutputs(main.player.mpv.MPV):
        def __init__(self,*a,**kw):
            kw.pop("wid",None);kw.update(vo="null",ao="null",hwdec="no");super().__init__(*a,**kw)
    class OffscreenHost(main.Host):
        def showEvent(self,ev):pass
        def _taskbar(self):return None
        def _updateFullscreenZOrder(self,*a,**kw):pass
        def attach(self,overlay):
            assert QGuiApplication.platformName()=="offscreen"
            self._overlay=overlay
            overlay.resize(1440,850)
            # Native host attachment is replaced, but both Qt window objects
            # exist and offscreen focus can be transferred normally.
            activate(overlay)

    def require(ok,label):
        if ok:
            print("PASS:",label,flush=True);checks.append(label)
        else:
            print("FAIL:",label,flush=True);failures.append(label)
            if not baseline:raise AssertionError(label)
    def selftest(engine,_):
        root=engine.rootObjects()[0];ctx=engine.rootContext();st=ctx.contextProperty("settings")
        lib=ctx.contextProperty("library")
        hub=next(i for i in walk(root.contentItem()) if i.objectName()=="libraryHub")
        video=root.findChild(main.MpvItem)
        def prop(o,k):return variant(o.property(k))
        def item(name):return next((i for i in walk(root.contentItem()) if i.objectName()==name and i.isVisible()),None)
        def named(tip):return next((i for i in walk(root.contentItem()) if i.property("tip")==tip and i.isVisible()),None)
        def wait(pred,label):
            for _ in range(180):
                if pred():return
                yield 25
            raise AssertionError("timeout "+label)
        def focus_label():
            f=root.activeFocusItem()
            return "<none>" if f is None else f.objectName() or f.metaObject().className()
        def click(x):
            assert x is not None and x.isVisible() and x.isEnabled()
            a=x.parentItem()
            while a is not None:
                if a.metaObject().indexOfProperty("contentY")>=0 and a.metaObject().indexOfProperty("contentItem")>=0:
                    pos=x.mapToItem(a.property("contentItem"),QPointF(0,0)).y()
                    if pos<a.property("contentY") or pos+x.height()>a.property("contentY")+a.height():
                        a.setProperty("contentY",max(0,min(pos-10,a.property("contentHeight")-a.height())));QGuiApplication.processEvents()
                    break
                a=a.parentItem()
            QTest.mouseClick(root,Qt.LeftButton,Qt.NoModifier,x.mapToScene(QPointF(x.width()/2,x.height()/2)).toPoint())
        def cmd(s):root.setProperty("selftestCmd",s)
        def press(k=Qt.Key_QuoteLeft,mods=Qt.NoModifier,win=root):QTest.keyClick(win,k,mods)
        def opened():return root.property("consoleOpen")
        def close_if_open():
            if opened():press(Qt.Key_Escape)
        def cases():
            require(main.player.HOST.oneWindow==one and root.property("hubShown") and hub.property("page")=="home",
                    "actual app started idle in expected topology")
            require(st.get("kConsole")==["`"],"default console shortcut is backtick")
            yield from wait(lambda:not lib.property("scanning"),"startup scan")
            print("Initial focus:",focus_label(),"active:",root.isActive(),flush=True)
            # Crucially no click, forceActiveFocus or navigation before this.
            press();yield 180
            require(opened(),"first default key opens console with no click after startup")
            # A held key's repeated event must not reverse the first press.
            QGuiApplication.sendEvent(root,QKeyEvent(QEvent.KeyPress,Qt.Key_QuoteLeft,Qt.NoModifier,"`",True));yield 100
            require(opened(),"auto-repeat does not close console opened by first press")
            close_if_open();yield 180
            require(not opened(),"Escape closes console")
            # Model a non-editable Library focus owner (window/content controls)
            # after platform focus handoff. This intentionally does not call
            # the console action directly.
            hub.forceActiveFocus();yield 100
            print("Non-editing focus:",focus_label(),flush=True)
            press();yield 180
            require(opened(),"default key opens even with ordinary Library focus owner")
            close_if_open();yield 120
            # The GoodMPV host can briefly own the keyboard before forwarding.
            h=main.player.HOST;h.setFlag(Qt.WindowDoesNotAcceptFocus,False);activate(h);yield 140
            require(QGuiApplication.focusWindow() is h,"test-only GoodMPV host owns focus")
            press(win=h);yield 160
            require(opened(),"console key works while own GoodMPV host has focus")
            press(win=h);yield 160
            require(not opened() and QGuiApplication.focusWindow() is h,"second console key to own Host closes without input handoff")
            activate(root);yield 150
            close_if_open();yield 100
            # Real key events to another offscreen window are not global.
            other=QQuickWindow();other.resize(300,200);other.show();activate(other);yield 150
            require(QGuiApplication.focusWindow() is other,"test-only second window receives focus")
            press(win=other);yield 100
            require(not opened(),"shortcut does not open GoodMPV while another window receives keys")
            activate(root);yield 150
            press();yield 150
            require(opened(),"focus return restores console shortcut without mouse click")
            close_if_open();other.close();yield 100
            # Self-test skips startup Welcome; show the same passive component
            # and allow its normal timer/fade to close it, with no click.
            cmd("welcome");yield 150
            press();yield 170
            require(opened(),"console opens over the passive Welcome splash without click")
            close_if_open();yield 2500
            press();yield 170
            require(opened(),"console works after Welcome expires with no mouse click")
            close_if_open();yield 120
            # Compare actual show navigation with startup behavior.
            local=next(i for i in walk(root.contentItem()) if i.isVisible() and isinstance(prop(i,"card"),dict) and prop(i,"card").get("title")=="Quiet Fixture")
            click(local);yield from wait(lambda:hub.property("page")=="show","click actual local show")
            press();yield 150
            require(opened(),"console shortcut still works after opening a show")
            close_if_open();yield 150
            cmd("home");yield 150
            # Actual search field owns ordinary printable key input.
            click(item("librarySearchToggle"));yield 180
            field=item("librarySearchField");assert field and field.hasActiveFocus(),focus_label()
            press();yield 100
            require(not opened() and field.property("text")=="`","Library search keeps typed backtick instead of toggling console")
            press(Qt.Key_Escape);yield 180
            press();yield 150
            require(opened(),"closing search returns shortcut ownership without click")
            close_if_open();yield 100
            # Settings and rename modal must keep their own shortcut scopes.
            click(item("librarySettingsButton"));yield from wait(lambda:root.property("settingsOpen"),"click Settings")
            press();yield 100
            require(not opened(),"ordinary Settings key does not open console through overlay")
            cmd("tab:library");yield 250
            click(item("libraryRenameSettingsAction"))
            yield 250
            press();yield 100
            require(not opened(),"modal rename review suppresses console shortcut")
            cancel=item("libraryRenameCancel");assert cancel is not None
            click(cancel);yield 180
            cmd("tab:keys");yield 250
            # Capture the same backtick key via the actual shortcut capture UI:
            # it belongs to capture, not global console.
            add=item("shortcutAdd-kConsole");click(add);yield 120
            require(root.property("keyCapture"),"actual shortcut editor enters capture")
            press();yield 100
            require(not opened() and not root.property("keyCapture") and st.get("kConsole")==["`"],
                    "default console key is captured without opening console")
            cmd("done");yield 180
            press();yield 150
            require(opened(),"after closing Settings shortcut works normally")
            close_if_open();yield 120
            # Actual loaded file and transition back to Library.
            cmd("play:"+str(sample));yield from wait(lambda:not video.property("idle"),"silent audio playback")
            press();yield 180
            require(opened(),"console opens during actual playback")
            press();yield 180
            require(not opened(),"pressing the same default key closes console")
            cmd("library");yield from wait(lambda:root.property("hubShown"),"return to Library")
            press();yield 180
            require(opened(),"console opens after return to Library without click")
            close_if_open();yield 120
            # Test edited configuration and key handling in the same real UI.
            st.set("kConsole",["Ctrl+F8"]);yield 80
            press();yield 150
            require(not opened(),"old default no longer opens console after changing binding")
            press(Qt.Key_F8);yield 100
            require(not opened(),"missing modifier does not match changed shortcut")
            press(Qt.Key_F8,Qt.ControlModifier);yield 180
            require(opened(),"configured Ctrl+F8 opens console")
            press();yield 100
            require(opened(),"old default key remains ordinary console command input after rebind")
            press(Qt.Key_F8,Qt.ControlModifier);yield 180
            require(not opened(),"configured Ctrl+F8 also closes console")
            close_if_open();yield 120
            # Earlier action must win the normal application keymap conflict.
            old=st.get("kPlay");st.set("kPlay",old+["Ctrl+F8"]);yield 120
            hub.forceActiveFocus();yield 100
            press(Qt.Key_F8,Qt.ControlModifier);yield 150
            require(not opened(),"earlier action wins configured shortcut conflict even with Library focus")
            st.set("kPlay",old);yield 100
            press(Qt.Key_F8,Qt.ControlModifier);yield 150
            require(opened(),"removing conflict restores configured console key without focus change")
            close_if_open();yield 100
            require(not unexpected,"no outside network requests escaped fixture")
        g=cases()
        def step():
            try:QTimer.singleShot(next(g),step)
            except StopIteration:QGuiApplication.instance().quit()
            except Exception:failures.append(traceback.format_exc());print(failures[-1],flush=True);QGuiApplication.instance().quit()
        QTimer.singleShot(250,step)
    with patch.object(main,"_selftest",selftest),patch.object(main,"Host",OffscreenHost),patch.object(main.player.mpv,"MPV",NullOutputs),\
         patch.object(library.Library,"_startThumbs",lambda self:None),patch.object(library.Library,"wantStills",lambda *a:None),\
         patch.object(console,"_real_urlopen",no_network),patch.object(urllib.request,"urlopen",no_network),patch.object(netcache._Manager,"createRequest",qreq):
        rc=main.main()
    print(len(checks),"focused console shortcut UI checks passed", "one-window" if one else "two-window",len(failures),"failures",flush=True)
    return int(bool(rc or (failures and not baseline) or unexpected or not checks))

if __name__=="__main__":
    baseline="--baseline" in sys.argv
    if "--child" in sys.argv:
        at=sys.argv.index("--child")
        sys.exit(run(Path(sys.argv[at+1]),sys.argv[at+2]=="one",baseline))
    with tempfile.TemporaryDirectory(prefix="GoodMPV-console-focus-qa-",ignore_cleanup_errors=True) as d:
        for mode in ("two","one"):
            folder=Path(d)/mode;folder.mkdir()
            proc=subprocess.run([sys.executable,"-B",str(Path(__file__).resolve()),"--child",str(folder),mode]+(["--baseline"] if baseline else []))
            if proc.returncode:sys.exit(proc.returncode)
