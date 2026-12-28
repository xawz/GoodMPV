"""Regression for bare 01..26 numbered files via GoodMPV's Library UI.
Historical pre-1.2.11 UI fixture: the editable-title/header-button workflow
was replaced by exact catalog selection and Settings > Library > Rescan &
Rename. For the current supported UI use check_versioned_rename_ui.py
--all-patterns, check_rename_redesign_ui.py, and the pure planner/bridge
regressions; this older fixture is retained only as historical evidence.


Offscreen Qt, actual main.main / QML / Library scanner and rename backend.
Unique temporary fixtures only; no desktop input, real media/accounts, network,
or original settings. mpv's output devices and background thumbnails disabled.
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
os.environ.pop("GOODMPV_ONEWINDOW", None)
from PySide6.QtCore import QEvent, QObject, QPointF, Qt, QTimer
os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"]) / "Fonts"))
from PySide6.QtGui import QGuiApplication, QKeyEvent
from PySide6.QtTest import QTest
from check_ar_status_integration import walk, variant

A_FILES = {f"{n:02d}.mkv" for n in range(1, 27)} | {"01.ar.srt", "10.en.ass", "26.srt", "99.srt", "notes.txt"}
B_FILES = {"21.mkv", "300 (2006).mkv", "1917 (2019).mkv"}


def run(base):
    os.environ.update(GOODMPV_HOME=str(base), GOODMPV_SELFTEST=str(base))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from goodmpv import paths, console, library
    from goodmpv.version import VERSION
    media = base / "media"
    folder_a, folder_b = media / "TV" / "New folder", media / "Movies"
    for folder, names in ((folder_a, A_FILES), (folder_b, B_FILES)):
        folder.mkdir(parents=True)
        for name in names:
            (folder / name).write_bytes((folder.name + ": synthetic " + name).encode())
    def snapshot(folder):
        return {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}
    original_a, original_b = snapshot(folder_a), snapshot(folder_b)
    (base / "settings.json").write_text(json.dumps(dict(
        firstRun=False, seenVersion=VERSION, autoScan=False, autoUpdate=False,
        libPath=str(media), posters=True, ssAuto=False, ssSync="Off", ssSave=False,
        subLang="Off", skAuto=False, skLib=False, libZoom="100%", vol=0,
        startFull=False, onTop="Never", winW=1280, winH=720)), encoding="utf-8")
    # Explicitly reproduce old cached fake movies along with genuine numeric films.
    old_paths = [p for folder in (folder_a, folder_b) for p in folder.glob("*.mkv")]
    stale = [library.parse(str(p), str(media)) for p in old_paths]
    for p, row in zip(old_paths, stale):
        if p.parent == folder_a:
            row.update(kind="movie", category="movie", title=p.stem, year=0, edition="", quality="", hdr="", remux=False)
    (base / "library.json").write_text(json.dumps(dict(root=str(media), items=stale, art={})), encoding="utf-8")
    norm = lambda p: os.path.normcase(str(p))
    watched = {"watched": True, "pos": 60.0, "dur": 60.0, "last": 1000.0}
    partial = {"watched": False, "pos": 15.0, "dur": 60.0, "last": 2000.0}
    (base / "history.json").write_text(json.dumps({norm(folder_a / "01.mkv"): watched, norm(folder_a / "10.mkv"): partial}), encoding="utf-8")
    assert paths._data is None
    from goodmpv import posters
    poster_checks = []; poster_queries = []
    can_lookup = posters.can_lookup
    def lookup_gate(kind, title, year):
        poster_checks.append((kind, title, year))
        return can_lookup(kind, title, year)
    def poster_fixture(kind, title, year):
        poster_queries.append((kind, title, year))
        return None
    import urllib.request
    network_calls = []
    def block(*a, **kw):
        network_calls.append(True)
        raise AssertionError("unexpected network in isolated UI test")
    sys.argv = ["main.py"]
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
            overlay.resize(1280, 720)
    labels, errors = [], []
    def require(condition, label):
        assert condition, label
        print("PASS:", label, flush=True)
        labels.append(label)

    def selftest(engine, _):
        root = engine.rootObjects()[0]
        ctx = engine.rootContext()
        lib = ctx.contextProperty("library")
        hub = next(i for i in walk(root.contentItem()) if i.objectName() == "libraryHub")
        def items(name):
            return [i for i in walk(root.contentItem()) if i.objectName() == name]
        def item(name):
            return next((i for i in items(name) if i.isVisible()), None)
        def value(obj, key):
            return variant(obj.property(key))
        def mouse_pt(obj):
            return obj.mapToScene(QPointF(obj.width()/2, obj.height()/2)).toPoint()
        def click(obj):
            assert obj is not None and obj.isVisible() and obj.isEnabled(), obj
            QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier, mouse_pt(obj))
        def enter(obj, text):
            click(obj)
            obj.forceActiveFocus()
            QTest.keyClick(root, Qt.Key_A, Qt.ControlModifier)
            QTest.keyClick(root, Qt.Key_Backspace)
            for c in text:
                key = Qt.Key_Space if c == " " else Qt.Key(ord(c.upper()))
                mods = Qt.ShiftModifier if c.isupper() else Qt.NoModifier
                QGuiApplication.sendEvent(root, QKeyEvent(QEvent.KeyPress, key, mods, c))
                QGuiApplication.sendEvent(root, QKeyEvent(QEvent.KeyRelease, key, mods, c))
            assert str(obj.property("text")) == text, (obj.objectName(), obj.property("text"), text)
        def wait(pred, label):
            for _ in range(200):
                if pred(): return
                yield 25
            raise AssertionError("timeout: " + label)
        def candidates():
            return variant(lib.property("renameCandidates")) or []
        def select(folder):
            yield from wait(lambda: item("libraryRenameSuggested") is not None, "rename suggestion")
            click(item("libraryRenameSuggested"))
            index = next(i for i, d in enumerate(candidates()) if Path(d["folder"]) == folder)
            yield from wait(lambda: item("libraryRenameCandidate-" + str(index)) is not None, "candidate button")
            yield 350 # let the popup layout settle before the candidate click
            click(item("libraryRenameCandidate-" + str(index)))
            yield 150
            yield from wait(lambda: item("libraryRenameTitle") is not None and item("libraryRenameSeason") is not None,
                            "show title and season input")
        def rows():
            dialog = root.findChild(QObject, "libraryRenameDialog")
            result = value(dialog, "preview").get("rows", [])
            assert item("libraryRenameRows") is not None
            for i, row in enumerate(result):
                delegate = item("libraryRenameRow-" + str(i))
                assert delegate is not None, (i, row)
                visible_texts = [str(x.property("text")) for x in walk(delegate) if x.isVisible() and x.metaObject().indexOfProperty("text") >= 0]
                assert row["oldName"] in visible_texts and any(t.endswith(row["newName"]) for t in visible_texts), (row, visible_texts)
            return result
        def plan_mapping(data):
            return {r["oldName"]: r["newName"] for r in data}
        def assert_unchanged(a=original_a, b=original_b):
            assert snapshot(folder_a) == a and snapshot(folder_b) == b
        def expected_snapshot(initial, mapping):
            return {mapping.get(k, k): v for k, v in initial.items()}
        def ep_numbers(mapping, folder, title, season):
            actual = {}
            for old, new in mapping.items():
                if Path(old).suffix.lower() not in library.VIDEO_EXT:
                    continue
                parsed = library.parse(str(folder / new), str(media))
                assert parsed["kind"] == "episode" and parsed["show"] == title and parsed["season"] == season, parsed
                actual[old] = parsed["episode"]
            return actual
        def cases():
            yield from wait(lambda: hub.isVisible() and not lib.scanning and lib.scanState == "ready", "real Library startup scan")
            detected = candidates()
            require(len(detected) == 1 and Path(detected[0]["folder"]) == folder_a and detected[0]["count"] == 26 and str(detected[0]["season"]) == "",
                    "automatic scan detects exactly 26 bare-number videos and does not guess their season")
            require(item("libraryRenameBanner") is not None and item("libraryRenameSuggested") is not None,
                    "Library shows the Rescan & Rename entry for the unresolved batch")
            def visible_movie_paths():
                return {Path(v["path"]) for m in lib._items["movies"] for v in m["versions"]}
            legitimate = {folder_b / p for p in B_FILES}
            require(visible_movie_paths() == legitimate,
                    "stale cached 01..26 movie tiles disappear but genuine numeric movies remain")
            fields = [value(i, "card") for i in items("libraryShelfCard") if i.isVisible()]
            require(all(not card or not any(Path(p).parent == folder_a for p in card.get("paths", [])) for card in fields),
                    "no fake numeric titles remain in visible Library shelves")
            cont = value(lib, "continueItem") or {}
            require(not cont.get("path") or Path(cont["path"]).parent != folder_a,
                    "saved progress for a pending number is not shown as a movie Continue Watching card")
            yield from wait(lambda: not lib._postersBusy and poster_queries, "mocked posters for actual films")
            require(not any(kind == "movie" and title in {f"{n:02d}" for n in range(1,27)} - {"21"} for kind,title,_ in poster_checks + poster_queries),
                    "background poster lookup is never attempted on unresolved numbered files")
            require(poster_queries.count(("movie", "21", 0)) == 1 and all(k == "movie" and t in {"21", "300", "1917"} for k,t,_ in poster_queries),
                    "legitimate numeric titles alone receive ordinary mocked metadata lookup")
            def prepare():
                yield from select(folder_a)
                require(str(item("libraryRenameSeason").property("text")) == "", "bare filenames require explicit season input")
                enter(item("libraryRenameTitle"), "Synthetic Bare Series")
                enter(item("libraryRenameSeason"), "1")
                click(item("libraryRenamePreview"))
                yield from wait(lambda: item("libraryRenameApply") is not None and item("libraryRenameApply").isEnabled(), "valid 26-video preview")
            yield from prepare()
            mapping = plan_mapping(rows())
            require(ep_numbers(mapping, folder_a, "Synthetic Bare Series", 1) == {f"{n:02d}.mkv": n for n in range(1,27)},
                    "preview explicitly retains every original index 01 through 26, including 10 and 26")
            require(set(mapping) == {f"{n:02d}.mkv" for n in range(1,27)} | {"01.ar.srt", "10.en.ass", "26.srt"} and
                    all(mapping[side] == str(Path(mapping[video]).with_suffix(suffix)) for side,video,suffix in (
                        ("01.ar.srt","01.mkv",".ar.srt"),("10.en.ass","10.mkv",".en.ass"),("26.srt","26.mkv",".srt"))),
                    "exact matching subtitle sidecars are previewed while unmatched .srt and notes aren't")
            assert_unchanged()
            click(item("libraryRenameCancel"))
            yield from wait(lambda: item("libraryRenameApply") is None, "cancelled preview")
            assert_unchanged()
            require(lib._h(str(folder_a/"01.mkv")) == watched and lib._h(str(folder_a/"10.mkv")) == partial,
                    "cancel leaves all input bytes and existing history unchanged")
            yield from prepare()
            assert plan_mapping(rows()) == mapping
            click(item("libraryRenameApply"))
            after = expected_snapshot(original_a, mapping)
            yield from wait(lambda: snapshot(folder_a) == after and not lib.scanning and lib.scanState == "ready" and
                            any(s["title"] == "Synthetic Bare Series" for s in lib._items["tv"]), "actual confirm and scan")
            show = next(s for s in lib._items["tv"] if s["title"] == "Synthetic Bare Series")
            require({(e["season"],e["episode"]) for e in show["eps"]} == {(1,n) for n in range(1,27)} and visible_movie_paths() == legitimate,
                    "renamed batch appears as one show with exact S01E01..E26 and no phantom movies")
            require(lib._h(str(folder_a/mapping["01.mkv"])) == watched and lib._h(str(folder_a/mapping["10.mkv"])) == partial and
                    not lib._h(str(folder_a/"01.mkv")) and not lib._h(str(folder_a/"10.mkv")),
                    "watch/resume history follows the exact renamed files")
            require(not candidates() and snapshot(folder_b) == original_b and snapshot(folder_a) == after,
                    "all confirmed moves preserve bytes and other folders; no pending rename remains")
            click(item("libraryRenameCancel"))
            yield 300
            root.setProperty("selftestCmd", "show:" + show["id"])
            yield from wait(lambda: hub.property("page") == "show" and len([r for r in items("libraryEpisodeRow") if r.isVisible()]) >= 1, "show detail")
            require({(e["season"],e["episode"]) for s in value(hub, "seasonsAll") for e in s["eps"]} == {(1,n) for n in range(1,27)},
                    "recognized detail contains all 26 episodes")
            require(not network_calls, "actual UI runs offline with only the fixture and mocked posters")
        g = cases()
        def step():
            try: QTimer.singleShot(next(g), step)
            except StopIteration: QGuiApplication.instance().quit()
            except Exception:
                errors.append(traceback.format_exc()); print(errors[-1], flush=True)
                QGuiApplication.instance().quit()
        QTimer.singleShot(250, step)
    with patch.object(main, "_selftest", selftest), patch.object(main,"Host",OffscreenHost), \
         patch.object(main.player.mpv, "MPV", NullOutputs), patch.object(library.Library, "_startThumbs", lambda self: None), \
         patch.object(library.Library, "wantStills", lambda self, item_id: None), \
         patch.object(urllib.request, "urlopen", block), patch.object(console, "_real_urlopen", block), \
         patch.object(posters, "can_lookup", lookup_gate), patch.object(posters, "poster_url", poster_fixture):
        rc = main.main()
    print(len(labels), "focused rescan and rename UI checks passed", flush=True)
    return int(bool(rc or errors or not labels or network_calls))

if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="GoodMPV-bare-numeric-ui-", ignore_cleanup_errors=True) as p:
        sys.exit(run(Path(p)))
