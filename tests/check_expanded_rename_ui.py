"""Expanded episode-placeholder recognition through the real GoodMPV Library UI.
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

GROUPS = (
    ("01 Parentheses", "Paren Series", {"(09).mkv":9,"(10).mkv":10,"(11).mp4":11}, {"(09).ar.srt":"(09).mkv"}),
    ("02 Letter Parentheses", "Letter Bracket Series", {"A (1).mkv":1,"A (02).mkv":2,"A (3).mkv":3}, {"A (1).en.ass":"A (1).mkv"}),
    ("03 Letter Numeric", "Letter Numeric Series", {"A01.mkv":1,"A02.mp4":2,"A03.mkv":3}, {"A02.srt":"A02.mp4"}),
    ("04 Episode Tags", "Episode Tag Series", {"E07.mkv":7,"Ep 08.mp4":8,"Episode 9.mkv":9}, {"E07.ar.srt":"E07.mkv"}),
)
MANUAL = ("05 Incomplete", "Incomplete Series", {"Ep 03.mkv":3,"Episode 7.mp4":7}, {"Ep 03.en.ass":"Ep 03.mkv"})
MIXED = {"A01.mkv","A02.mkv","A03.mp4","B04.mkv","B05.mp4","B06.mkv"}
LETTERS = {"A.mkv","B.mkv","C.mkv"}
MOVIES = {"21.mkv", "300 (2006).mkv", "1917 (2019).mkv", "Named Movie 1.mkv", "Named Movie (2020).mp4"}


def run(base):
    os.environ.update(GOODMPV_HOME=str(base), GOODMPV_SELFTEST=str(base))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from goodmpv import paths, console, library
    from goodmpv.version import VERSION
    media = base / "media"
    accepted_folders = {media / "TV" / name for name, *_ in GROUPS}
    folders = {}
    for name, _, videos, subs in GROUPS + (MANUAL,):
        folders[media / "TV" / name] = set(videos) | set(subs) | {"notes.txt", "unrelated.srt"}
    mixed_folder, letters_folder, movie_folder = media / "TV" / "06 Mixed", media / "TV" / "07 Letters", media / "Movies"
    folders.update({mixed_folder:MIXED, letters_folder:LETTERS, movie_folder:MOVIES})
    for folder, names in folders.items():
        folder.mkdir(parents=True)
        for name in names:
            (folder / name).write_bytes((folder.name + ": synthetic " + name).encode())
    def snapshot(folder):
        return {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}
    originals = {p:snapshot(p) for p in folders}
    (base / "settings.json").write_text(json.dumps(dict(
        firstRun=False, seenVersion=VERSION, autoScan=False, autoUpdate=False,
        libPath=str(media), posters=False, ssAuto=False, ssSync="Off", ssSave=False,
        subLang="Off", skAuto=False, skLib=False, libZoom="100%", vol=0,
        startFull=False, onTop="Never", winW=1280, winH=720)), encoding="utf-8")
    assert paths._data is None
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
        def dialog():
            return root.findChild(QObject, "libraryRenameDialog")
        def open_dialog():
            yield from wait(lambda: item("libraryRenameButton") is not None and item("libraryRenameButton").isEnabled(), "header rename button")
            click(item("libraryRenameButton"))
            yield from wait(lambda: dialog().property("opened"), "rename dialog opened")
            yield 180
        def select(folder, manual=False):
            yield from open_dialog()
            if not manual:
                index = next(i for i, d in enumerate(candidates()) if Path(d["folder"]) == folder)
                yield from wait(lambda: item("libraryRenameCandidate-" + str(index)) is not None, "candidate button")
                yield 180
                click(item("libraryRenameCandidate-" + str(index)))
            else:
                # Native chooser selection can't be injected while it is closed.
                # Execute its accepted-result handler using the exact synthetic
                # URL: actual URL conversion, bridge inspection, and dialog flow.
                # This leaves Windows' native file picker unexercised.
                from PySide6.QtQml import QQmlExpression, qmlContext
                d = dialog()
                exp = QQmlExpression(qmlContext(d), d, "choose(controller.inspectRenameFolder(localPath(" + json.dumps(folder.as_uri()) + ")))")
                exp.evaluate()
                assert not exp.hasError(), exp.error().toString()
            yield 150
        def close_dialog():
            click(item("libraryRenameCancel"))
            yield from wait(lambda: not dialog().property("opened"), "rename dialog closed")
            yield 100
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
            detected = {Path(d["folder"]):d for d in candidates()}
            require(set(detected)==accepted_folders and all(d["count"]==3 and str(d["season"])=="" for d in detected.values()),
                    "only four coherent contextual pattern families are suggested, with no guessed season")
            require(item("libraryRenameBanner") is not None, "actual Library automatically displays rename suggestion")
            paths_in_movies = {Path(v["path"]) for m in lib._items["movies"] for v in m["versions"]}
            require({movie_folder / n for n in MOVIES} <= paths_in_movies and all(p.parent not in accepted_folders for p in paths_in_movies),
                    "ordinary numeric and named movie titles remain, proven pattern batches have no fake movie cards")
            current = dict(originals)
            def prepare(group, manual=False):
                name, title, videos, subs = group
                folder = media / "TV" / name
                yield from select(folder, manual=manual)
                yield from wait(lambda: item("libraryRenameTitle") is not None and item("libraryRenameSeason") is not None, "show and season input")
                assert str(item("libraryRenameSeason").property("text")) == "", name
                enter(item("libraryRenameTitle"), title)
                enter(item("libraryRenameSeason"), "2")
                click(item("libraryRenamePreview"))
                yield from wait(lambda: item("libraryRenameApply") is not None and item("libraryRenameApply").isEnabled(), "valid pattern preview")
                mapping = plan_mapping(rows())
                require(ep_numbers(mapping, folder, title, 2) == videos, name + ": preview preserves each explicit episode number")
                require(set(mapping)==set(videos)|set(subs) and all(mapping[sub].startswith(Path(mapping[video]).stem + ".") and
                        mapping[sub][len(Path(mapping[video]).stem):] == sub[len(Path(video).stem):] for sub,video in subs.items()),
                        name + ": only exact companion subtitles, original suffixes preserved")
                return folder, mapping
            for group in GROUPS:
                folder, mapping = yield from prepare(group)
                assert snapshot(folder)==originals[folder]
                if group is GROUPS[0]:
                    yield from close_dialog()
                    require(all(snapshot(p)==originals[p] for p in folders), "cancelling a new-pattern preview leaves all fixtures untouched")
                    folder, mapping = yield from prepare(group)
                click(item("libraryRenameApply"))
                current[folder] = expected_snapshot(originals[folder], mapping)
                yield from wait(lambda: snapshot(folder)==current[folder] and not lib.scanning and lib.scanState=="ready" and
                                any(s["title"]==group[1] for s in lib._items["tv"]), "confirmed pattern rename and rescan")
                require(all(snapshot(p)==current[p] for p in folders), group[0]+": confirmed rename changes only exact selected files")
                yield from close_dialog()
            require(not candidates(), "all coherent automatic candidates removed after their confirmed rescans")
            # An incomplete group is available only when the user chooses the folder manually.
            folder, mapping = yield from prepare(MANUAL, manual=True)
            click(item("libraryRenameApply"))
            current[folder] = expected_snapshot(originals[folder],mapping)
            yield from wait(lambda: snapshot(folder)==current[folder] and not lib.scanning and
                            any(s["title"]==MANUAL[1] for s in lib._items["tv"]), "manual incomplete rename")
            show = next(s for s in lib._items["tv"] if s["title"]==MANUAL[1])
            require({(e["season"],e["episode"]) for e in show["eps"]}=={(2,3),(2,7)},
                    "explicit folder selection accepts gaps, never fills or renumbers missing episode indices")
            yield from close_dialog()
            for bad in (mixed_folder, letters_folder):
                yield from select(bad, manual=True)
                # Mixed contextual families may be rejected immediately or fenced
                # by a disabled Apply at preview; neither may yield a valid plan.
                if item("libraryRenameTitle") is not None:
                    enter(item("libraryRenameTitle"), "Unsafe Guess")
                    enter(item("libraryRenameSeason"), "2")
                    click(item("libraryRenamePreview"))
                    yield 350
                apply_btn = item("libraryRenameApply")
                require(apply_btn is None or not apply_btn.isEnabled(), bad.name + " cannot get an actionable guessed-number preview")
                assert snapshot(bad) == originals[bad]
                yield from close_dialog()
            require(all(snapshot(p)==current[p] for p in folders), "mixed prefixes, unnumbered alphabetic names and ordinary movies stay byte-identical")
            require(not network_calls, "actual UI runs offscreen without network or user profile access")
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
         patch.object(urllib.request, "urlopen", block), patch.object(console, "_real_urlopen", block):
        rc = main.main()
    print(len(labels), "focused rescan and rename UI checks passed", flush=True)
    return int(bool(rc or errors or not labels or network_calls))

if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="GoodMPV-expanded-rename-ui-", ignore_cleanup_errors=True) as p:
        sys.exit(run(Path(p)))
