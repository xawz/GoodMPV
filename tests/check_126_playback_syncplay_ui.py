"""Exercise GoodMPV 1.2.6's real subtitle and Watch Together menus offscreen.

main.py/Qt Quick/Settings/Syncplay/libmpv are real. Only the native desktop
host attachment and audio/video *outputs* are replaced: no native window,
capture or sound. Inputs are scoped Qt events, synthetic media, and local
protocol fixtures. Timeout/retry transport timing is tested separately.
"""
import json
import os
from pathlib import Path
import sys
import tempfile
import traceback
from unittest.mock import patch

os.environ.update(QT_QPA_PLATFORM="offscreen", GOODMPV_QUICKAPI="software",
                  GOODMPV_NOFOCUS="1", QT_QUICK_CONTROLS_STYLE="Basic",
                  QT_QUICK_CONTROLS_HOVER_ENABLED="1")
os.environ.pop("GOODMPV_TESTSCREEN", None)
from PySide6.QtCore import QObject, QPointF, Qt, QTimer
os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"]) / "Fonts"))
from PySide6.QtGui import QGuiApplication
from PySide6.QtNetwork import QAbstractSocket
from PySide6.QtQml import QQmlExpression, qmlContext
from PySide6.QtTest import QTest
from check_ar_status_integration import walk, variant
from check_subtitle_style_render import embedded_fixture

ROOM, ME, PEER = "fixture", "Tester", "Peer"
LOCAL = "Synthetic.Show.S03E05.1080p-LCL.mkv"
PEER_FILENAME = "Synthetic.Show.S03E05." + "\u0639\u0631\u0628\u064a." + ("release-detail." * 11) + "1080p-GRP.mkv"


def run(base):
    os.environ.update(GOODMPV_HOME=str(base), GOODMPV_SELFTEST=str(base))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from goodmpv import paths, console
    from goodmpv.version import VERSION
    media = base / LOCAL
    embedded_fixture(media)
    settings_file = base / "settings.json"
    settings_file.write_text(json.dumps(dict(
        firstRun=False, seenVersion=VERSION, autoScan=False, autoUpdate=False,
        libPath=str(base/"empty-library"), posters=False, ssAuto=False,
        ssSync="Off", ssSave=False, subLang="Off", vol=0, hideDelay="Never",
        startFull=False, onTop="Never", winSize="Remember last size",
        spReady=False, spLeave=False)), encoding="utf-8")
    (base/"empty-library").mkdir()
    assert paths._data is None
    import urllib.request
    network_calls = []
    def block(*a, **kw):
        network_calls.append(True)
        raise AssertionError("external request in offscreen test")
    urllib.request.urlopen = console._real_urlopen = block
    sys.argv = ["main.py", str(media)]
    import main
    class NullOutputs(main.player.mpv.MPV):
        def __init__(self, *a, **kw):
            kw.pop("wid", None)
            kw.update(vo="null", ao="null", hwdec="no")
            super().__init__(*a, **kw)
    class OffscreenHost(main.Host):
        def showEvent(self, ev): pass
        def _taskbar(self): return None
        def _updateFullscreenZOrder(self, *args, **kw): pass
        def attach(self, overlay):
            assert QGuiApplication.platformName() == "offscreen"
            overlay.resize(720, 420)
    labels, errors = [], []
    def require(condition, label):
        assert condition, label
        print("PASS:",label,flush=True)
        labels.append(label)

    def selftest(engine,_):
        root = engine.rootObjects()[0]
        ctx = engine.rootContext()
        player = root.findChild(main.MpvItem)
        sync, settings = ctx.contextProperty("together"), ctx.contextProperty("settings")
        sync._send = lambda obj: None
        def all_items(name, parent=None):
            return [i for i in walk(parent if parent is not None else root.contentItem()) if i.objectName()==name]
        def item(name,parent=None):
            return next((i for i in all_items(name,parent) if i.isVisible()), None)
        def mouse_pt(obj):
            return obj.mapToScene(QPointF(obj.width()/2,obj.height()/2)).toPoint()
        def click(obj):
            assert obj is not None and obj.isVisible()
            QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier, mouse_pt(obj))
        def visible_filenames():
            return [x.property("text") for x in all_items("watchTogetherFilenameText") if x.isVisible()]
        def row(name):
            name = name+(" (you)" if name==ME else "")
            return next((r for r in all_items("watchTogetherUserRow") if r.isVisible() and
                any(i.metaObject().indexOfProperty("text") >= 0 and i.property("text")==name for i in walk(r))),None)
        def wait(pred,label):
            for _ in range(120):
                if pred(): return
                yield 30
            raise AssertionError("timeout: "+label)
        def file(name):
            return {"name":name,"size":42,"duration":30.0}
        def update(f):
            sync._msgList({ROOM:{ME:{"file":file(LOCAL),"isReady":True},
                                 PEER:{"file":file(f) if f else {},"isReady":True}}})
        def source_flag():
            return str(player.mpv["sub-ass-override"]).lower()
        def cases():
            yield from wait(lambda:not player.property("idle") and player.property("duration")>0,
                            "synthetic embedded ASS playing")
            player.setPaused(True)
            root.setProperty("selftestCmd","subs")
            yield from wait(lambda:item("forceSubtitleFontToggle") is not None, "actual subtitle menu")
            tog=item("forceSubtitleFontToggle")
            require(tog.property("checked") is True and settings.get("forceSubStyle") is True and source_flag()=="strip",
                    "legacy profile starts with checked force switch and forced mpv styling")
            click(tog)
            yield from wait(lambda: not tog.property("checked") and not settings.get("forceSubStyle")
                                   and source_flag() in ("false","no"),"source styling applied live")
            require(json.loads(settings_file.read_text(encoding="utf-8")).get("forceSubStyle") is False,
                    "switch OFF immediately persists and restores source ASS style mode in current libmpv")
            root.setProperty("selftestCmd","close");yield 100
            root.setProperty("selftestCmd","subs");yield 100
            require(not tog.property("checked"),"closed and reopened subtitle menu retains OFF")
            click(tog)
            yield from wait(lambda: tog.property("checked") and source_flag()=="strip","return to forced")
            require(settings.get("forceSubStyle") is True and
                    json.loads(settings_file.read_text(encoding="utf-8")).get("forceSubStyle") is True,
                    "switch ON immediately reapplies and persists GoodMPV styling")
            sync._me, sync._room, sync._server=ME,ROOM,"local-test"
            sync._set("in",""); update(PEER_FILENAME)
            root.setProperty("selftestCmd","close");yield 80
            click(item("watchTogetherButton"))
            yield from wait(lambda:row(ME) is not None and row(PEER) is not None,"actual Watch Together menu")
            for who,filename in ((ME,LOCAL),(PEER,PEER_FILENAME)):
                r=row(who); title=item("watchTogetherUserTitle",r)
                info=item("watchTogetherFilenameInfo",r)
                assert title is not None and info is not None and filename not in title.property("text")
                require(r.property("fileDetail")==filename and title.property("text")=="Synthetic Show S03E05",
                        who+" displays clean video title and exact original basename separately")
                edge=title.mapToItem(r,QPointF(title.width(),0)).x()
                left=info.mapToItem(r,QPointF(0,0)).x()
                info_right=info.mapToItem(r,QPointF(info.width(),0)).x()
                clock=item("watchTogetherUserClock",r)
                require(0<=left-edge<=5 and info_right<=r.width() and
                        (clock is None or clock.mapToItem(r,QPointF(0,0)).x()>=info_right-1),
                        who+" info icon immediately follows title without overlapping time at minimum window size")
                if who==PEER:
                    QTest.mouseMove(root,mouse_pt(info))
                    yield from wait(lambda:filename in visible_filenames(),"peer filename hover")
                else:
                    click(info)
                    yield from wait(lambda:filename in visible_filenames(),"filename button click")
                require(visible_filenames()==[filename],who+" is the only visible filename tooltip")
                t=item("watchTogetherFilenameText")
                expr=QQmlExpression(qmlContext(t),t,"Number(textFormat)")
                fmt=expr.evaluate();fmt=fmt[0] if isinstance(fmt,tuple) else fmt
                require(t.property("text")==filename and int(fmt)==Qt.PlainText.value and
                        t.width()<=root.width() and (who!=PEER or t.property("lineCount")>=2),
                        who+" tooltip shows complete plain-text filename and wraps long Unicode names")
                root.setProperty("selftestCmd","close");yield 80
                root.setProperty("selftestCmd","together");yield 80
            for hidden in ("**Hidden filename**","0123456789ab",""):
                update(hidden)
                yield from wait(lambda:row(PEER) is not None and item("watchTogetherFilenameInfo",row(PEER)) is None,
                                "peer without an original filename has no info")
                require(not row(PEER).property("fileDetail"),
                        "no filename info or stale disclosure for "+(hidden or "peer without media"))
            sync._set("reconnecting","Connection lost; retrying.")
            yield from wait(lambda:item("watchTogetherLeaveButton") is not None and
                                   item("watchTogetherLeaveButton").property("text")=="Cancel","reconnect UI")
            status=item("watchTogetherStartStatus")
            require(status is not None and status.property("text")=="Connection lost; retrying.",
                    "Watch Together displays current reconnect status and Cancel control")
            click(item("watchTogetherLeaveButton"))
            yield from wait(lambda:sync.property("state")=="off","cancel via room control")
            require((sync._sock is None or sync._sock.state()==QAbstractSocket.UnconnectedState) and not network_calls,
                    "actual Cancel exits reconnecting state without contacting any server")
        g=cases()
        def step():
            try: QTimer.singleShot(max(next(g),0),step)
            except StopIteration: QGuiApplication.instance().quit()
            except Exception:
                errors.append(traceback.format_exc()); print(errors[-1], flush=True)
                QGuiApplication.instance().quit()
        QTimer.singleShot(300,step)
    with patch.object(main,"_selftest",selftest), patch.object(main,"Host",OffscreenHost), \
         patch.object(main.player.mpv,"MPV",NullOutputs):
        rc=main.main()
    print(len(labels),"offscreen UI checks passed", flush=True)
    return int(bool(rc or errors or not labels))

if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="GoodMPV-126-ui-qa-",ignore_cleanup_errors=True) as p:
        sys.exit(run(Path(p)))
