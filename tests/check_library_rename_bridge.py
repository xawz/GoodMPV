"""Focused native rename/Qt Library bridge test; isolated profile and fake media only."""
from __future__ import annotations
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock
import threading

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QCoreApplication, QObject, Signal
from goodmpv.library import Library
from goodmpv import metatags
from goodmpv.subtitles import Subtitles


class Settings(QObject):
    valueChanged = Signal(str, "QVariant")

    def __init__(self, profile, root):
        super().__init__()
        self.folder = str(profile)
        self.root = str(root)

    def get(self, key):
        return {"libPath": self.root, "firstRun": True, "posters": False, "skAuto": False}.get(key)


def wait(lib):
    end = time.monotonic() + 15
    while lib.scanning and time.monotonic() < end:
        app.processEvents()
        time.sleep(.01)
    assert not lib.scanning and lib.scanState == "ready", lib.scanState


app = QCoreApplication.instance() or QCoreApplication([])
with tempfile.TemporaryDirectory(prefix="goodmpv-rename-bridge-") as directory:
    base = Path(directory)
    profile, root = base / "profile", base / "library"
    profile.mkdir()
    root.mkdir()
    folder, untouched = root / "Placeholder show", root / "Other show"
    folder.mkdir()
    untouched.mkdir()
    old = folder / "S2 (1).mkv"
    old.write_bytes(b"fictional video bytes 1")
    other = folder / "S2 (2).mkv"
    other.write_bytes(b"fictional video bytes 2")
    sidecar = folder / "S2 (1).ar.srt"
    sidecar.write_text("fake subtitle", encoding="utf-8")
    unrelated = untouched / "Something Else S01E04.mkv"
    unrelated.write_bytes(b"fixture only")
    cfg = Settings(profile, root)
    lib = Library(cfg)
    # Misleading embedded titles must not override the explicitly chosen name,
    # including on a subsequent ordinary scan.
    def read_tags(p):
        if Path(p).parent == folder:
            return {"title": "Wrong title S09E12"}
        return {}
    with mock.patch.object(metatags, "read", side_effect=read_tags):
        lib.scan()
        wait(lib)
        assert len(lib._byPath) == 3
        lib.setWatched(str(old), True)
        lib.progress(str(other), 123.4, 600)
        lib.saveHistory()
        resume = profile / "resume"
        resume.mkdir()
        old_resume = Path(lib._resumeName(str(other)))
        old_resume.write_text("start=123.400000\n")
        (profile / "synced.json").write_text(json.dumps({os.path.normcase(str(sidecar)): [1, 2]}))
        (profile / "subs_picked.json").write_text(json.dumps({os.path.normcase(str(old)):
            {"sid": "example", "file": os.path.normcase(str(sidecar)), "got": ["example"]}}))
        before_other = dict(lib._byPath[str(unrelated)])
        before_history = dict(lib._h(str(other)))
        # Direct existing folder detection is read-only.
        candidate = lib.inspectRenameFolder(str(folder))
        assert candidate["count"] == 2 and candidate["season"] == "2", candidate
        assert lib.inspectRenameFolder(str(base))["error"]
        preview = lib.previewRename(str(folder), "Intended Show", "2")
        assert preview["token"] and preview["videos"] == 2 and preview["sidecars"] == 1, preview
        assert old.exists() and other.exists() and sidecar.exists()
        lib.discardRename(preview["token"])
        assert not lib.applyRename(preview["token"])["ok"]
        # Rename must refuse while a video is open or folder contents changed.
        lib.playing = lambda: True
        assert lib.previewRename(str(folder), "Intended Show", "2")["errors"]
        lib.playing = lambda: False
        # A job can outlive the video that launched it. Even an obsolete
        # callback must retain the rename block until delivered on the UI thread.
        subs = Subtitles(cfg, lib)
        lib.renameMediaBusy = subs.renameBusy
        ready = threading.Event()
        subs._bg(lambda: ready.wait(3), lambda result: None)
        subs._job += 1
        assert lib.previewRename(str(folder), "Intended Show", "2")["errors"]
        ready.set()
        end = time.monotonic() + 3
        while subs.renameBusy() and time.monotonic() < end:
            app.processEvents()
            time.sleep(.01)
        assert not subs.renameBusy()
        preview = lib.previewRename(str(folder), "Intended Show", "2")
        added = folder / "new.txt"
        added.write_text("new")
        assert not lib.applyRename(preview["token"])["ok"]
        assert old.exists()
        added.unlink()
        preview = lib.previewRename(str(folder), "Intended Show", "2")
        result = lib.applyRename(preview["token"])
        assert result["ok"], result
        wait(lib)
        new, second = folder / "Intended Show S02E01.mkv", folder / "Intended Show S02E02.mkv"
        renamed_sub = folder / "Intended Show S02E01.ar.srt"
        assert not old.exists() and not other.exists() and not sidecar.exists()
        assert new.read_bytes() == b"fictional video bytes 1" and second.read_bytes() == b"fictional video bytes 2"
        assert renamed_sub.read_text() == "fake subtitle"
        assert lib.isWatched(str(new)) and lib._h(str(second)) == before_history
        assert not old_resume.exists() and Path(lib._resumeName(str(second))).read_text() == "start=123.400000\n"
        assert os.path.normcase(str(renamed_sub)) in json.loads((profile/"synced.json").read_text())
        assert json.loads((profile/"subs_picked.json").read_text())[os.path.normcase(str(new))]["file"] == os.path.normcase(str(renamed_sub))
        assert len(lib._byPath) == 3 and lib._byPath[str(unrelated)] == before_other
        assert lib._byPath[str(new)]["show"] == "Intended Show" and lib._byPath[str(new)]["season"] == 2
        assert not lib.renameCandidates and lib.renameUndoAvailable
        cache = json.loads((profile / "tags.json").read_text())
        assert os.path.normcase(str(unrelated)) in cache
        assert not lib.applyRename(preview["token"])["ok"]
        lib.scan(); wait(lib)
        assert lib._byPath[str(new)]["show"] == "Intended Show"
        result = lib.undoRename()
        assert result["ok"], result
        wait(lib)
        assert old.exists() and other.exists() and sidecar.exists()
        assert not new.exists() and not second.exists() and not renamed_sub.exists()
        assert lib.isWatched(str(old)) and lib._h(str(other)) == before_history
        assert old_resume.read_text() == "start=123.400000\n"
        assert os.path.normcase(str(sidecar)) in json.loads((profile/"synced.json").read_text())
        assert not lib.renameUndoAvailable
        assert lib._byPath[str(old)]["show"] == "Wrong title"
        # Reload stored profile to verify persistence.
        again = Library(cfg)
        assert again.isWatched(str(old)) and again._h(str(other)) == before_history
        assert again.loadCache() and len(again._byPath) == 3
print("Library rename bridge: preview, guard, stale token, scoped scan, conflicting tags, history, undo and cache passed.")
