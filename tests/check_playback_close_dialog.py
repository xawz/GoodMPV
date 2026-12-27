"""Actual Main.qml playback X, isolated profile and silent media, no real account writes.

Both Qt window layouts use offscreen QTest events; only the app's own test
windows receive them. Native desktop focus/taskbar attachment is not touched.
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
os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"]) / "Fonts"))
from PySide6.QtCore import QObject, QPoint, QPointF, Qt, QTimer, QUrl, Slot
from PySide6.QtGui import QGuiApplication, QWindow
from PySide6.QtNetwork import QNetworkRequest
from PySide6.QtTest import QTest

def run(base, one):
    os.environ.update(GOODMPV_HOME=str(base), GOODMPV_SELFTEST=str(base),
                      GOODMPV_ONEWINDOW="1" if one else "0")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from goodmpv import console, library, netcache, paths
    from goodmpv.version import VERSION
    assert paths._data is None
    media = base / "media"
    media.mkdir()
    sample = media / "Quiet Fixture.wav"
    with wave.open(str(sample), "wb") as f:
        f.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        f.writeframes(b"\0\0" * 8000 * 90)
    cfg = dict(firstRun=False, seenVersion=VERSION, libPath=str(media), autoScan=False,
               autoUpdate=False, posters=False, ssAuto=False, ssKey="", ssSync="Off",
               ssSave=False, subLang="Off", skAuto=False, skLib=False, vol=0,
               startFull=False, onTop="Never", winW=1440, winH=850, oneWindow=one,
               hideDelay="Never", resume=False)
    (base / "settings.json").write_text(json.dumps(cfg), encoding="utf-8")
    unexpected, checks, failures, close_calls = [], [], [], []
    def no_network(*a, **kw):
        unexpected.append("urllib")
        raise AssertionError("external requests blocked in fixture")
    orig_qreq = netcache._Manager.createRequest
    def qreq(obj, op, request, data=None):
        if request.url().scheme() in ("http", "https"):
            unexpected.append("Qt")
            request = QNetworkRequest(request)
            request.setUrl(QUrl.fromLocalFile(str(base / "blocked")))
        return orig_qreq(obj, op, request, data)
    sys.argv = ["main.py"]
    import main
    activate = QWindow.requestActivate
    class NullOutputs(main.player.mpv.MPV):
        def __init__(self, *a, **kw):
            kw.pop("wid", None)
            kw.update(vo="null", ao="null", hwdec="no")
            super().__init__(*a, **kw)
    class OffscreenHost(main.Host):
        def showEvent(self, ev): pass
        def _taskbar(self): return None
        def _updateFullscreenZOrder(self, *a, **kw): pass
        def attach(self, overlay):
            assert QGuiApplication.platformName() == "offscreen"
            self._overlay = overlay
            overlay.resize(1440, 850)
            activate(overlay)
        @Slot()
        def closeWindow(self):
            # Observe the real QML call separately from terminating the test.
            close_calls.append("host.closeWindow")
    def require(ok, label):
        if not ok:
            raise AssertionError(label)
        checks.append(label)
        print("PASS:", label, flush=True)
    def selftest(engine, _):
        root = engine.rootObjects()[0]
        ctx = engine.rootContext()
        st = ctx.contextProperty("settings")
        host = ctx.contextProperty("host")
        video = root.findChild(main.MpvItem)
        dlg = root.findChild(QObject, "playbackCloseDialog")
        assert dlg is not None
        def visible_dialog():
            return bool(dlg.property("opened"))
        def walk(item):
            yield item
            for child in item.childItems():
                yield from walk(child)
        def find(name):
            items = list(walk(root.contentItem()))
            obj = next((item for item in items if item.objectName() == name and item.isVisible()), None)
            if obj is not None:
                return obj
            obj = dlg.findChild(QObject, name) or root.findChild(QObject, name)
            assert obj is not None, (name, [item.objectName() for item in items if "WindowButtons" in item.objectName()])
            return obj
        def click(name, fy=0.5):
            obj = find(name)
            assert obj.isVisible() and obj.isEnabled(), name
            pos = obj.mapToScene(QPointF(obj.width() / 2, obj.height() * fy))
            QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier, QPoint(round(pos.x()), round(pos.y())))
        def wait(pred, label):
            for _ in range(160):
                if pred():
                    return
                yield 30
            raise AssertionError("timeout: " + label)
        def cmd(s):
            root.setProperty("selftestCmd", s)
        def play():
            cmd("play:" + str(sample))
            yield from wait(lambda: not video.property("idle"), "load actual silent fixture")
            cmd("poke")
            yield 120
        def close_x():
            click("playbackWindowButtonsClose")
            yield 120
        def current_pref():
            return st.get("playbackCloseAction")
        def persisted():
            return json.loads((base / "settings.json").read_text(encoding="utf-8")).get("playbackCloseAction", "Ask each time")
        def cases():
            yield from wait(lambda: root.property("hubShown"), "initial library")
            require(current_pref() == "Ask each time", "existing profile defaults to Ask")
            require(not visible_dialog(), "no dialog in library at startup")
            click("libraryWindowButtonsClose"); yield 100
            require(len(close_calls) == 1 and not visible_dialog(), "Library X still closes directly")
            yield from play()
            yield from close_x()
            require(visible_dialog() and len(close_calls) == 1, "playback X opens prompt only")
            require(not find("playbackCloseRemember").property("checked"), "Remember initially unchecked")
            require(root.property("noWindowDrag") and not root.property("pointerHidden"), "modal owns drag and cursor")
            QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier, QPoint(12, 12)); yield 100
            require(visible_dialog() and not video.property("idle"), "outside click cannot dismiss or stop playback")
            QTest.keyClick(root, Qt.Key_QuoteLeft); yield 100
            require(not root.property("consoleOpen") and visible_dialog(), "modal excludes app-level console shortcut")
            QTest.keyClick(root, Qt.Key_Escape); yield from wait(lambda: not visible_dialog(), "Escape closes")
            require(not video.property("idle") and current_pref() == "Ask each time", "Escape leaves playing and preference unchanged")
            yield from close_x()
            click("playbackCloseRemember")
            require(find("playbackCloseRemember").property("checked"), "Remember checkbox can toggle")
            click("playbackCloseCancel"); yield from wait(lambda: not visible_dialog(), "Cancel closes")
            require(current_pref() == "Ask each time" and not video.property("idle"), "Cancel does not remember choice")
            yield from close_x()
            require(not find("playbackCloseRemember").property("checked"), "Remember resets on next open")
            click("playbackCloseLibrary"); yield from wait(lambda: root.property("hubShown"), "one-time Library")
            require(len(close_calls) == 1 and current_pref() == "Ask each time", "Back to Library stops video without exit or persistence")
            yield from play()
            yield from close_x()
            click("playbackCloseRemember"); click("playbackCloseLibrary")
            yield from wait(lambda: root.property("hubShown"), "remembered Library")
            require(current_pref() == persisted() == "Back to Library", "checked Library choice persists")
            yield from play()
            yield from close_x()
            yield from wait(lambda: root.property("hubShown"), "remembered next X")
            require(not visible_dialog() and len(close_calls) == 1, "remembered Library skips prompt")
            click("libraryWindowButtonsClose"); yield 100
            require(len(close_calls) == 2 and not visible_dialog(), "Library X ignores remembered playback choice")
            # The underlying close route (e.g. updater or end of playlist) is
            # not routed through the playback X prompt.
            yield from play()
            host.closeWindow(); yield 100
            require(len(close_calls) == 3 and not visible_dialog(), "direct Host close remains unconditional")
            st.set("playbackCloseAction", "Ask each time"); yield 60
            yield from close_x()
            require(visible_dialog(), "settings Ask re-enables the prompt")
            click("playbackCloseExit"); yield 100
            require(len(close_calls) == 4 and current_pref() == "Ask each time" and not visible_dialog(), "one-time Close uses Host route and does not remember")
            yield from close_x()
            click("playbackCloseRemember"); click("playbackCloseExit"); yield 100
            require(len(close_calls) == 5 and current_pref() == persisted() == "Close GoodMPV", "checked Close choice persists")
            yield from close_x()
            require(len(close_calls) == 6 and not visible_dialog(), "remembered Close skips prompt")
            # A separate actual Settings object re-reads the on-disk value,
            # including rejection of malformed enum data.
            from goodmpv.settings import Settings
            reread = Settings()
            require(reread.get("playbackCloseAction") == "Close GoodMPV", "choice round-trips from settings file")
            st.set("playbackCloseAction", {"invalid": True})
            require(current_pref() == persisted() == "Ask each time", "invalid setting fails safely to Ask")
            cmd("library"); yield from wait(lambda: root.property("hubShown"), "return to library")
            root.setProperty("wantHub", False); yield 100
            # The pre-existing idle Settings icon overlaps the middle of this
            # top-right area. Click the exposed top of the actual X hit area.
            click("playbackWindowButtonsClose", 0.15); yield 100
            require(len(close_calls) == 7 and not visible_dialog(), "idle open-file screen X closes directly")
            require(not unexpected, "fixture emitted no external requests")
        g = cases()
        def step():
            try:
                QTimer.singleShot(next(g), step)
            except StopIteration:
                QGuiApplication.instance().quit()
            except Exception:
                failures.append(traceback.format_exc())
                print(failures[-1], flush=True)
                QGuiApplication.instance().quit()
        QTimer.singleShot(250, step)
    with patch.object(main, "_selftest", selftest), patch.object(main, "Host", OffscreenHost), patch.object(main.player.mpv, "MPV", NullOutputs), \
         patch.object(library.Library, "_startThumbs", lambda self: None), patch.object(library.Library, "wantStills", lambda *a: None), \
         patch.object(console, "_real_urlopen", no_network), patch.object(urllib.request, "urlopen", no_network), patch.object(netcache._Manager, "createRequest", qreq):
        rc = main.main()
    print(len(checks), "actual playback X checks passed", "one-window" if one else "two-window", len(failures), "failures", flush=True)
    return int(bool(rc or failures or unexpected or not checks))

if __name__ == "__main__":
    if "--child" in sys.argv:
        at = sys.argv.index("--child")
        sys.exit(run(Path(sys.argv[at + 1]), sys.argv[at + 2] == "one"))
    with tempfile.TemporaryDirectory(prefix="GoodMPV-close-dialog-qa-", ignore_cleanup_errors=True) as d:
        for mode in ("two", "one"):
            folder = Path(d) / mode
            folder.mkdir()
            proc = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--child", str(folder), mode])
            if proc.returncode:
                sys.exit(proc.returncode)
