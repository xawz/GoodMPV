"""Targeted Rescan & Rename integration through GoodMPV's real Library UI.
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

A_FILES = {"0 (1).mkv", "0 (2).mkv", "0 (10).mkv", "0 (1).ar.srt",
           "0 (2).en.ass", "0 (99).srt", "notes.txt", "Other Show S02E03.mkv"}
B_FILES = {"S01 (1).mp4", "S01 (1).srt", "unrelated.srt"}


def run(base):
    os.environ.update(GOODMPV_HOME=str(base), GOODMPV_SELFTEST=str(base))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from goodmpv import paths, console, library
    from goodmpv.version import VERSION
    media = base / "media"
    folder_a, folder_b = media / "Download batch A", media / "Download batch B"
    for folder, names in ((folder_a, A_FILES), (folder_b, B_FILES)):
        folder.mkdir(parents=True)
        for name in names:
            (folder / name).write_bytes((folder.name + ": synthetic " + name).encode())
    def snapshot(folder):
        return {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}
    original_a, original_b = snapshot(folder_a), snapshot(folder_b)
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
        def select(folder):
            yield from wait(lambda: item("libraryRenameButton") is not None, "header rename button")
            click(item("libraryRenameButton"))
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
            yield from wait(lambda: hub.isVisible() and not lib.scanning and lib.scanState == "ready", "actual Library startup scan")
            detected = {Path(d["folder"]): d for d in candidates()}
            require(set(detected) == {folder_a, folder_b}, "automatic scan identifies both numeric filename folders")
            require(detected[folder_a]["count"] == 3 and detected[folder_b]["count"] == 1,
                    "automatic detection counts actual placeholder videos (not sidecars or unrelated episodes)")
            def preview_a():
                yield from select(folder_a)
                title, season = item("libraryRenameTitle"), item("libraryRenameSeason")
                assert str(season.property("text")) == "", "ambiguous 0 prefix must not silently pick season 0"
                enter(title, "Synthetic One")
                enter(season, "2")
                apply_button = item("libraryRenameApply")
                assert apply_button is None or not apply_button.isEnabled(), "Apply must require preview"
                click(item("libraryRenamePreview"))
                yield from wait(lambda: item("libraryRenameApply") is not None and item("libraryRenameApply").isEnabled(),
                                "valid preview enables explicit confirmation")
            yield from preview_a()
            mapping_a = plan_mapping(rows())
            require(ep_numbers(mapping_a, folder_a, "Synthetic One", 2) == {
                        "0 (1).mkv": 1, "0 (2).mkv": 2, "0 (10).mkv": 10},
                    "preview uses exact numeric IDs 1/2/10 and chosen show/season, not alphabetical ordinals")
            require(set(mapping_a) == {"0 (1).mkv", "0 (2).mkv", "0 (10).mkv", "0 (1).ar.srt", "0 (2).en.ass"} and
                    mapping_a["0 (1).ar.srt"] == str(Path(mapping_a["0 (1).mkv"]).with_suffix(".ar.srt")) and
                    mapping_a["0 (2).en.ass"] == str(Path(mapping_a["0 (2).mkv"]).with_suffix(".en.ass")),
                    "preview displays exact associated subtitle moves, preserving language suffixes only")
            assert_unchanged()
            require(True, "preview has not altered a single input file")
            click(item("libraryRenameCancel"))
            yield from wait(lambda: item("libraryRenameApply") is None and item("libraryRenameCandidate-0") is None,
                            "cancel closes rename workflow")
            assert_unchanged()
            require(True, "Cancel after preview leaves both folders byte-identical")
            yield from preview_a()
            assert plan_mapping(rows()) == mapping_a, "preview should be deterministic on unchanged files"
            collision_name = mapping_a["0 (2).en.ass"]
            collision = folder_a / collision_name
            assert not collision.exists()
            collision.write_bytes(b"independent target must not be overwritten")
            before_collision = snapshot(folder_a)
            click(item("libraryRenameApply"))
            dialog = root.findChild(QObject, "libraryRenameDialog")
            yield from wait(lambda: dialog.property("stage") == "result", "collision result")
            assert value(dialog, "outcome").get("ok") is False and value(dialog, "outcome").get("error"), value(dialog, "outcome")
            assert_unchanged(before_collision, original_b)
            require(True, "late collision with an exact subtitle destination rejects the whole confirmed batch")
            collision.unlink()
            # A failed apply may remain in the preview or result; close it before re-previewing.
            if item("libraryRenameCancel") is not None:
                click(item("libraryRenameCancel"))
                yield 150
            yield from preview_a()
            assert plan_mapping(rows()) == mapping_a
            click(item("libraryRenameApply"))
            after_a = expected_snapshot(original_a, mapping_a)
            yield from wait(lambda: snapshot(folder_a) == after_a and lib.scanState == "ready" and not lib.scanning and
                            any(s["title"] == "Synthetic One" for s in lib._items["tv"]),
                            "confirmed rename and automatic Library rescan")
            require(snapshot(folder_b) == original_b, "successful rename leaves separate S01 folder untouched")
            show = next(s for s in lib._items["tv"] if s["title"] == "Synthetic One")
            require({(e["season"],e["episode"]) for e in show["eps"]} == {(2,1),(2,2),(2,10)} and
                    all(str(folder_a / name) in lib._byPath for old, name in mapping_a.items()
                        if Path(old).suffix in library.VIDEO_EXT),
                    "real Library rescan indexes exact renamed episodes under confirmed show and chosen season")
            if item("libraryRenameCancel") is not None:
                click(item("libraryRenameCancel"))
                yield 150
            yield from select(folder_b)
            require(str(item("libraryRenameSeason").property("text")) == "1",
                    "S01 prefix pre-fills known season 1")
            enter(item("libraryRenameTitle"), "Synthetic Two")
            click(item("libraryRenamePreview"))
            yield from wait(lambda: item("libraryRenameApply") is not None and item("libraryRenameApply").isEnabled(),
                            "valid explicit S01 preview")
            mapping_b = plan_mapping(rows())
            require(ep_numbers(mapping_b, folder_b, "Synthetic Two", 1) == {"S01 (1).mp4": 1} and
                    set(mapping_b) == {"S01 (1).mp4", "S01 (1).srt"} and
                    Path(mapping_b["S01 (1).mp4"]).suffix == ".mp4" and
                    mapping_b["S01 (1).srt"] == str(Path(mapping_b["S01 (1).mp4"]).with_suffix(".srt")),
                    "explicit S01 preview maps episode 1 and its exact subtitle preserving container extension")
            click(item("libraryRenameApply"))
            after_b = expected_snapshot(original_b, mapping_b)
            yield from wait(lambda: snapshot(folder_b) == after_b and not lib.scanning and
                            any(s["title"] == "Synthetic Two" and s["eps"][0]["episode"] == 1 for s in lib._items["tv"]),
                            "confirmed explicit S01 rename plus rescan")
            assert_unchanged(after_a, after_b)
            require(True, "only previewed videos and matching sidecars renamed; file contents preserved")
            # The Undo button first opens a separate explicit confirmation stage.
            yield from wait(lambda: item("libraryRenameUndo") is not None and not lib.scanning, "available Undo")
            click(item("libraryRenameUndo"))
            yield from wait(lambda: item("libraryRenameUndo") is not None and item("libraryRenameUndo").property("text") == "Confirm undo", "Undo confirmation stage")
            assert_unchanged(after_a, after_b)
            require(True, "Undo is not performed until separately confirmed")
            click(item("libraryRenameUndo"))
            yield from wait(lambda: snapshot(folder_b) == original_b and not lib.scanning and
                            not any(s["title"] == "Synthetic Two" for s in lib._items["tv"]), "confirmed Undo and targeted rescan")
            assert_unchanged(after_a, original_b)
            require(True, "Undo restores exactly the most recent folder, then rescans it")
            click(item("libraryRenameCancel"))
            yield 300
            root.setProperty("selftestCmd", "show:" + show["id"])
            yield from wait(lambda: hub.property("page") == "show" and len([r for r in items("libraryEpisodeRow") if r.isVisible()]) >= 3, "actual recognized show detail")
            season_rows = value(hub, "seasonsAll")
            require({(e["season"], e["episode"]) for s in season_rows for e in s["eps"]} == {(2,1),(2,2),(2,10)},
                    "recognized Library detail renders exactly the three chosen S02 episode rows")
            require(not network_calls, "all rename UI actions completed without real network or user profile access")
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
    with tempfile.TemporaryDirectory(prefix="GoodMPV-rescan-rename-ui-", ignore_cleanup_errors=True) as p:
        sys.exit(run(Path(p)))
