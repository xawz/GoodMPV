"""Actual-entrypoint grouped rename/ignore UI regression (offscreen, isolated).

Fresh processes verify exact-file Ignore persistence, restore, and replacement.
No native picker, real desktop input, real media, account access or network.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import traceback
from unittest.mock import patch

os.environ.update(QT_QPA_PLATFORM="offscreen",GOODMPV_QUICKAPI="software",GOODMPV_NOFOCUS="1",
                  QT_QUICK_CONTROLS_STYLE="Basic",QT_QUICK_CONTROLS_HOVER_ENABLED="1")
os.environ.pop("GOODMPV_TESTSCREEN",None);os.environ.pop("GOODMPV_ONEWINDOW",None)
from PySide6.QtCore import QObject,QPointF,QEvent,Qt,QTimer
os.environ.setdefault("QT_QPA_FONTDIR",str(Path(os.environ["WINDIR"])/"Fonts"))
from PySide6.QtGui import QGuiApplication,QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtQml import QQmlExpression,qmlContext
from check_ar_status_integration import walk,variant


def folders(base):
    root=base/"media"
    return root,root/"TV"/"Batch-Season",root/"Singles",root/"Other Folder"


def setup(base):
    root,batch,singles,extra=folders(base)
    for folder,names in ((batch,{"01.mkv","02.mkv","03.mkv","01.ar.srt"}),
                         (singles,{"video 99.mkv","video 99.en.srt","notes.txt"}),
                         (extra,{"video 99.mkv","video 99.ar.srt","Real Title (2020).mkv"})):
        folder.mkdir(parents=True)
        for name in names:(folder/name).write_bytes((folder.name+" synthetic "+name).encode())
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from goodmpv.version import VERSION
    (base/"settings.json").write_text(json.dumps(dict(firstRun=False,seenVersion=VERSION,libPath=str(root),autoScan=False,
        autoUpdate=False,posters=False,ssAuto=False,ssKey="",ssSync="Off",ssSave=False,subLang="Off",skAuto=False,skLib=False,
        libZoom="100%",vol=0,startFull=False,onTop="Never",winW=1280,winH=800)),encoding="utf-8")


def phase(base,restart):
    os.environ.update(GOODMPV_HOME=str(base),GOODMPV_SELFTEST=str(base))
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from goodmpv import paths,console,library
    root,batch,singles,extra=folders(base)
    target=singles/"video 99.mkv";other=extra/"video 99.mkv"
    def snapshot():return {str(p.relative_to(root)):p.read_bytes() for p in root.rglob("*") if p.is_file()}
    original=snapshot();calls=[];labels=[];errors=[]
    import urllib.request
    def block(*a,**kw):calls.append(True);raise AssertionError("unexpected external request in ignore fixture")
    sys.argv=["main.py"]
    import main
    class NullOutputs(main.player.mpv.MPV):
        def __init__(self,*a,**kw):kw.pop("wid",None);kw.update(vo="null",ao="null",hwdec="no");super().__init__(*a,**kw)
    class OffscreenHost(main.Host):
        def showEvent(self,ev):pass
        def _taskbar(self):return None
        def _updateFullscreenZOrder(self,*a,**kw):pass
        def attach(self,overlay):assert QGuiApplication.platformName()=="offscreen";overlay.resize(1280,800)
    def require(ok,label):assert ok,label;print("PASS:",label,flush=True);labels.append(label)
    def selftest(engine,_):
        win=engine.rootObjects()[0];ctx=engine.rootContext();lib=ctx.contextProperty("library")
        def item(name):return next((i for i in walk(win.contentItem()) if i.objectName()==name and i.isVisible()),None)
        def dialog():return win.findChild(QObject,"libraryRenameDialog")
        def val(obj,k):return variant(obj.property(k))
        def wait(pred,label):
            for _ in range(240):
                if pred():return
                yield 25
            raise AssertionError("timeout: "+label+" stage="+str(dialog().property("stage")))
        def click(obj):
            assert obj is not None and obj.isVisible() and obj.isEnabled(),obj
            a=obj.parentItem()
            while a is not None:
                if a.metaObject().indexOfProperty("contentY")>=0 and a.metaObject().indexOfProperty("contentItem")>=0:
                    pos=obj.mapToItem(a.property("contentItem"),QPointF(0,0)).y()
                    if pos<a.property("contentY") or pos+obj.height()>a.property("contentY")+a.height():
                        a.setProperty("contentY",max(0,min(pos-10,a.property("contentHeight")-a.height())));QGuiApplication.processEvents()
                    break
                a=a.parentItem()
            QTest.mouseClick(win,Qt.LeftButton,Qt.NoModifier,obj.mapToScene(QPointF(obj.width()/2,obj.height()/2)).toPoint())
        def enter(obj,txt):
            click(obj);obj.forceActiveFocus();QTest.keyClick(win,Qt.Key_A,Qt.ControlModifier);QTest.keyClick(win,Qt.Key_Backspace)
            for c in txt:
                k=Qt.Key_Space if c==" " else Qt.Key(ord(c.upper()));mods=Qt.ShiftModifier if c.isupper() else Qt.NoModifier
                QGuiApplication.sendEvent(win,QKeyEvent(QEvent.KeyPress,k,mods,c));QGuiApplication.sendEvent(win,QKeyEvent(QEvent.KeyRelease,k,mods,c))
            assert obj.property("text")==txt
        def open_review():
            if not win.property("settingsOpen"):win.setProperty("selftestCmd","settings")
            yield from wait(lambda:win.property("settingsOpen") and item("shortcutSettingsPanel") is not None,"Settings")
            win.setProperty("selftestCmd","tab:library")
            yield from wait(lambda:item("libraryRenameSettingsAction") is not None,"Settings Library review action")
            click(item("libraryRenameSettingsAction"))
            yield from wait(lambda:dialog() and dialog().property("opened"),"rename dialog open")
            yield 200
        def close_review():click(item("libraryRenameCancel"));yield from wait(lambda:not dialog().property("opened"),"review closed");yield 100
        def unresolved():return {Path(r["path"]) for r in val(lib,"unresolvedVideos") or []}
        def ignored():return {Path(r["path"]) for r in val(lib,"ignoredVideos") or [] if r.get("active",True)}
        def assert_bytes():assert snapshot()==original
        def ignore_file():
            rows=val(dialog(),"displayedFiles") or [];ix=next(i for i,r in enumerate(rows) if Path(r["path"])==target)
            click(item(f"libraryRenameIgnoreFile-{ix}"))
            yield from wait(lambda:item("libraryRenameConfirmIgnore") is not None,"exact Ignore confirmation")
            assert target not in ignored();assert_bytes()
            require(True,"Ignore only after separate confirmation; no changes during prompt")
            click(item("libraryRenameConfirmIgnore"))
            yield from wait(lambda:target in ignored() and target not in unresolved(),"ignored exact file hidden from review")
            require(other in unresolved() and snapshot()==original,"Ignore affects one exact file only, same filename in another folder remains; no rename/deletion")
        def cases():
            yield from wait(lambda:not lib.scanning and lib.scanState=="ready","real Library startup scan")
            yield from open_review()
            if not restart:
                require(target in unresolved() and other in unresolved(),"both same-named opaque fixture files independently reviewed")
                group=item("libraryRenameCandidate-0");row=item("libraryRenameFile-0")
                require(group is not None and row is not None and group.mapToScene(QPointF()).y()<row.mapToScene(QPointF()).y(),"grouped numbered season cards appear before individual file rows")
                fld=item("libraryRenameFileFilter");enter(fld,"Batch-Season");yield 120
                require(item("libraryRenameCandidate-0") is not None,"folder filter retains matching whole numbered group")
                enter(fld,"02");yield 120
                g=item("libraryRenameCandidate-0")
                require(g is not None and val(g,"modelData").get("count")==3,"member filter shows full three-file group, not a misleading partial batch")
                enter(fld,"Singles");yield 120
                require(item("libraryRenameCandidate-0") is None and all(Path(r["path"]).parent==singles for r in val(dialog(),"displayedFiles")),"filter also excludes unrelated numbered groups and individual files")
                enter(fld,"");yield 120
                yield from ignore_file()
                yield from close_review()
                require(target.exists() and not str(target) in lib._byPath,"ignored file remains intact on disk but is not cataloged")
            else:
                require(target in ignored() and target not in unresolved() and other in unresolved() and not str(target) in lib._byPath,"Ignore persists through fresh process scan without hiding same-named other file")
                click(item("libraryRenameIgnoredFiles"));yield from wait(lambda:item("libraryRenameRestoreFile-0") is not None,"Ignored files list");yield 250
                click(item("libraryRenameRestoreFile-0"));yield from wait(lambda:item("libraryRenameConfirmRestore") is not None,"restore confirmation")
                require(target in ignored() and snapshot()==original,"Restore also waits for confirmation and never moves bytes")
                click(item("libraryRenameConfirmRestore"));yield from wait(lambda:target not in ignored() and target in unresolved(),"restored file review eligibility")
                require(snapshot()==original,"Restore removes exact ignore marker without modifying media")
                if item("libraryRenameBack") is not None and dialog().property("stage")!="choose":click(item("libraryRenameBack"));yield 180
                yield from ignore_file()
                yield from close_review()
                # Same-path replacement is an independent physical synthetic file.
                target.unlink();target.write_bytes(b"replacement synthetic file of different length and identity")
                expected=snapshot();lib.scan();yield from wait(lambda:not lib.scanning and lib.scanState=="ready","replacement scan")
                stale=next((r for r in val(lib,"ignoredVideos") or [] if Path(r["path"])==target),None)
                require(target not in ignored() and target in unresolved() and (stale is None or stale.get("active") is False) and snapshots_unchanged_except(expected,original,target,root),"replacement at old path is no longer ignored; other bytes unchanged")
            require(not calls,"no real or mocked provider request needed for local Ignore/Restore")
        def snapshots_unchanged_except(a,b,path,parent):return all(a[k]==v for k,v in b.items() if k!=str(path.relative_to(parent)))
        g=cases()
        def step():
            try:QTimer.singleShot(next(g),step)
            except StopIteration:QGuiApplication.instance().quit()
            except Exception:errors.append(traceback.format_exc());print(errors[-1],flush=True);QGuiApplication.instance().quit()
        QTimer.singleShot(250,step)
    with patch.object(main,"_selftest",selftest),patch.object(main,"Host",OffscreenHost),patch.object(main.player.mpv,"MPV",NullOutputs),\
         patch.object(library.Library,"_startThumbs",lambda self:None),patch.object(library.Library,"wantStills",lambda *a:None),\
         patch.object(console,"_real_urlopen",block),patch.object(urllib.request,"urlopen",block):rc=main.main()
    print(len(labels),"focused Ignore UI checks passed","restart" if restart else "initial",flush=True)
    return int(bool(rc or errors or calls or not labels))

if __name__=="__main__":
    if len(sys.argv)>1:sys.exit(phase(Path(sys.argv[1]),sys.argv[2]=="restart"))
    with tempfile.TemporaryDirectory(prefix="GoodMPV-rename-ignore-qa-",ignore_cleanup_errors=True) as d:
        base=Path(d);setup(base)
        for mode in ("initial","restart"):
            r=subprocess.run([sys.executable,"-B",str(Path(__file__).resolve()),str(base),mode])
            if r.returncode:sys.exit(r.returncode)
