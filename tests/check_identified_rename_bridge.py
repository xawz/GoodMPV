"""Exact selected rename bridge with synthetic files, no accounts or real profile."""
from __future__ import annotations
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QCoreApplication, QObject, Signal
from goodmpv.library import Library
from goodmpv.rename_catalog import RenameCatalog
from goodmpv import metatags

app = QCoreApplication.instance() or QCoreApplication([])


class Settings(QObject):
    valueChanged = Signal(str, "QVariant")

    def __init__(self, profile, root):
        super().__init__()
        self.folder, self.root = str(profile), str(root)

    def get(self, key):
        return {"libPath": self.root, "firstRun": False, "posters": False,
                "skAuto": False, "simklPicks": {}}.get(key)


class Simkl:
    def _cid(self):
        return "synthetic-test"

    def _token(self):
        raise AssertionError("Account access was not authorized")


def wait(lib):
    stop = time.monotonic() + 15
    while lib.scanning and time.monotonic() < stop:
        app.processEvents()
        time.sleep(.01)
    assert not lib.scanning and lib.scanState == "ready", lib.scanState


with tempfile.TemporaryDirectory(prefix="goodmpv-exact-rename-") as tmp:
    root = Path(tmp) / "library"
    profile = Path(tmp) / "profile"
    profile.mkdir()
    a, b = root / "TV" / "New folder", root / "Anime" / "New folder"
    a.mkdir(parents=True)
    b.mkdir(parents=True)
    video = a / "01.mkv"
    movie = b / "clip.MP4"
    side = a / "01.ar.srt"
    untouched = a / "Unrelated (2024).mkv"
    video.write_bytes(b"video")
    movie.write_bytes(b"movie")
    side.write_bytes(b"subtitle")
    untouched.write_bytes(b"unrelated")
    # Wrong embedded title should not revert a confirmed rename on rescan.
    def tags(path):
        return {"title": "Incorrect Embedded Title"} if Path(path).suffix.lower() == ".mkv" else {}
    with patch.object(metatags, "read", side_effect=tags):
        lib = Library(Settings(profile, root))
        lib.scan()
        wait(lib)
        catalog = RenameCatalog(lib._settings, Simkl())
        lib.renameCatalogChoice = catalog.resolve
        # Exact lookup only from current response (same name different type/id/year).
        catalog._display([{"kind": "anime", "sid": 100, "title": "Same: Name", "year": 1998},
                          {"kind": "tv", "sid": 200, "title": "Same: Name", "year": 2021},
                          {"kind": "movies", "sid": 300, "title": "Film", "year": 2015}])
        assert not catalog.choose("movies", 200)
        anime = catalog.choose("anime", 100)
        film = catalog.choose("movies", 300)
        assert anime["token"] and film["token"] and anime["id"] == 100
        assert not catalog.resolve("invented")
        old_names = {p: p.read_bytes() for p in (video, movie, side, untouched)}
        def selected(path, choice, season="", episode=""):
            return {"path": str(path), "choice": choice["token"],
                    "stamp": lib._renameSelectionStamp(str(path)), "season": season, "episode": episode}
        selection = [selected(video, anime, "1", "1"), selected(movie, film)]
        bad = [dict(selection[0], stamp="obsolete")]
        assert lib.previewIdentifiedRename(bad)["errors"]
        assert lib.previewIdentifiedRename([dict(selection[0], choice="forged")])["errors"]
        preview = lib.previewIdentifiedRename(selection)
        assert preview["token"] and preview["videos"] == 2 and preview["sidecars"] == 1, preview
        assert all(p.read_bytes() == data for p, data in old_names.items())
        lib.discardRename(preview["token"])
        assert not lib.applyRename(preview["token"])["ok"]
        preview = lib.previewIdentifiedRename(selection)
        extra = a / "01.en.srt"
        extra.write_bytes(b"late arrival")
        assert not lib.applyRename(preview["token"])["ok"]
        assert all(p.read_bytes() == data for p, data in old_names.items())
        extra.unlink()
        preview = lib.previewIdentifiedRename(selection)
        assert preview["token"], preview
        result = lib.applyRename(preview["token"])
        assert result["ok"] and not result.get("warning"), result
        header = next(json.loads(p.read_text(encoding="utf-8").splitlines()[0])
                      for p in (profile / "rename-journal").glob("*.jsonl")
                      if '"metadata"' in p.read_text(encoding="utf-8").splitlines()[0])
        assert {v["id"] for v in header["metadata"]["identified"].values()} == {100, 300}
        wait(lib)
        assert not video.exists() and not movie.exists() and not side.exists()
        av = a / next(row["newName"] for row in preview["rows"] if row["oldName"] == video.name)
        mv = b / next(row["newName"] for row in preview["rows"] if row["oldName"] == movie.name)
        sv = a / next(row["newName"] for row in preview["rows"] if row["oldName"] == side.name)
        assert av.read_bytes() == old_names[video] and mv.read_bytes() == old_names[movie] and sv.read_bytes() == old_names[side]
        assert lib.item(str(av))["category"] == "anime" and lib.item(str(av))["show"] == "Same: Name"
        assert lib.item(str(av))["season"] == lib.item(str(av))["episode"] == 1
        assert lib.providerIdentity(str(av))["id"] == 100
        # A stale provider response for another episode with the same ID
        # cannot mark the explicitly selected episode watched.
        lib.applyRemote([{"kind": "anime", "title": "Same: Name", "ids": {"simkl": 100},
                          "status": "watching", "watched": [[1, 2]]}], {},
                        {str(av): {"show": {"ids": {"simkl": 100}}, "episode": {"season": 1, "episode": 2}}})
        assert not lib.isWatched(str(av))
        assert lib.item(str(mv))["kind"] == "movie" and lib.providerIdentity(str(mv))["id"] == 300
        assert lib.providerIdentity(str(untouched)) is None and untouched.read_bytes() == old_names[untouched]
        # Reopening exact persisted path record must not depend on current query, account, or raw name parser.
        catalog.clearChoices()
        assert not catalog.resolve(anime["token"])
        restarted = Library(Settings(profile, root))
        assert restarted.loadCache()
        assert restarted.providerIdentity(str(av))["id"] == 100
        restarted.scan()
        wait(restarted)
        assert restarted.providerIdentity(str(mv))["id"] == 300
        assert restarted.item(str(av))["show"] == "Same: Name"
        # Undo from original controller restores names/content and prior (none) exact identity.
        undone = lib.undoRename()
        assert undone["ok"], undone
        wait(lib)
        assert all(p.read_bytes() == data for p, data in old_names.items())
        assert lib.providerIdentity(str(video)) is None and lib.providerIdentity(str(movie)) is None
        assert json.loads((profile / "rename-identities.json").read_text(encoding="utf-8")) == {}
        catalog._display([{"kind": "movies", "sid": 300, "title": "Film", "year": 2015}])
        film = catalog.choose("movies", 300)
        preview = lib.previewIdentifiedRename([selected(movie, film)])
        assert preview["token"] and lib.applyRename(preview["token"])["ok"]
        wait(lib)
        replacement = b / "fresh-download.tmp"
        replacement.write_bytes(b"replacement new native file bytes")
        os.replace(replacement, mv)
        assert lib.providerIdentity(str(mv)) is None
        assert not lib.item(str(mv)).get("providerIdentity")
        assert lib.isRenamePending(str(mv))
        assert not lib.undoRename()["ok"]
        assert mv.read_bytes() == b"replacement new native file bytes"
        catalog.close()
        print("Exact catalogue rename: tokens, stamps, multi-folder preview/cancel/late collision, durable typed metadata, persistence, byte-preserving Undo and replacement refusal passed.")
