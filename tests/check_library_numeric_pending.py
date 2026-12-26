"""Exact numeric-cohort classification/reconciliation, isolated fixture only."""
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
from goodmpv.library import Library, parse
from goodmpv import metatags


class Settings(QObject):
    valueChanged = Signal(str, "QVariant")

    def __init__(self, root, profile):
        super().__init__()
        self.root, self.folder = str(root), str(profile)
        self.picks = {}

    def get(self, key):
        return {"libPath": self.root, "firstRun": True, "posters": True, **self.picks}.get(key)


def wait(lib):
    end = time.monotonic() + 8
    while lib.scanning and time.monotonic() < end:
        app.processEvents()
        time.sleep(.01)
    assert not lib.scanning and lib.scanState == "ready", lib.scanState


app = QCoreApplication.instance() or QCoreApplication([])
with tempfile.TemporaryDirectory(prefix="goodmpv-pending-num-") as td:
    base = Path(td)
    profile, root = base / "profile", base / "library"
    profile.mkdir(); root.mkdir()
    (profile/"posters").mkdir(); (profile/"thumbs").mkdir()
    folder = root / "TV" / "New folder"
    second = root / "Other pending"
    season = root / "Known Show" / "Season 1"
    standalone = root / "Movies"
    for p in (folder, second, season, standalone): p.mkdir(parents=True)
    paths = [folder / f"{i:02d}.mkv" for i in range(1,27)]
    more = [second / f"{i:02d}.mkv" for i in range(1,4)]
    known = [season / f"{i:02d}.mkv" for i in range(1,4)]
    films = [standalone / f"{title}.mkv" for title in ("1917","300","21","9")]
    all_paths = paths + more + known + films
    for path in all_paths: path.write_bytes(b"synthetic file")
    parsed = [parse(str(p), str(root)) for p in all_paths]
    # Seed the previous buggy cache (26 false movie records).
    assert all(x["kind"]=="movie" for x in parsed[:26])
    (profile/"library.json").write_text(json.dumps({"root":str(root),"items":parsed,"art":{}}))
    cfg = Settings(root, profile)
    lib = Library(cfg)
    history = {os.path.normcase(str(paths[0])): {"watched":True, "pos":123, "dur":500, "last":1}}
    (profile/"history.json").write_text(json.dumps(history))
    lib = Library(cfg)
    assert lib.loadCache()
    assert len(lib._allParsed) == len(all_paths)
    assert len(lib._byPath) == len(known)+len(films)
    assert len(lib.renameCandidates) == 2
    assert {r["count"] for r in lib.renameCandidates} == {26,3}
    assert lib.isRenamePending(str(paths[0])) and not lib.isRenamePending(str(films[0]))
    assert {x["title"] for x in lib._items["movies"]} == {"1917","300","21","9"}
    assert len(lib._items["tv"]) == 1 and len(lib._items["tv"][0]["eps"]) == 3
    # Generate bogus cached art for the unresolved cohorts plus a real film
    # with the shared name 21. Cleanup must retain the shared artwork.
    bogus = Path(lib.posterFor(parsed[0]))
    shared = Path(lib.posterFor(parsed[20]))
    unrelated = Path(lib.posterFor(parse(str(films[0]),str(root))))
    for p in (bogus,shared,unrelated): p.write_bytes(b"poster")
    thumb = Path(lib.thumbFor(str(paths[0]))); thumb.write_bytes(b"still")
    (profile/"thumbs"/"meta.json").write_text(json.dumps({"posterMiss:"+str(bogus): {"miss":10},
                                                          "posterMiss:"+str(shared): {"miss":10}}))
    pending_calls = []
    with patch.object(metatags,"read",return_value={}):
        lib.scan(); wait(lib)
        assert not bogus.exists() and shared.exists() and unrelated.exists() and thumb.exists()
        assert lib._h(str(paths[0])) == history[os.path.normcase(str(paths[0]))]
        assert "posterMiss:"+str(shared) in lib._meta and "posterMiss:"+str(bogus) not in lib._meta
        token = lib.previewRename(str(folder),"Actual Show","1")["token"]
        assert token
        result = lib.applyRename(token)
        assert result["ok"], result
        wait(lib)
        assert len(lib._allParsed) == len(all_paths)
        assert [r["count"] for r in lib.renameCandidates] == [3]
        assert len(lib._items["tv"])==2 and len(lib._find("tv:actualshow")["eps"]) == 26
        assert lib.isWatched(str(folder/"Actual Show S01E01.mkv"))
        assert lib.isRenamePending(str(more[0]))
        assert {x["title"] for x in lib._items["movies"]} == {"1917","300","21","9"}
        assert lib.undoRename()["ok"]; wait(lib)
        assert len(lib._byPath) == len(known)+len(films) and lib.isWatched(str(paths[0]))
        assert len(lib.renameCandidates)==2 and len(lib._allParsed)==len(all_paths)
    # Context does not override a real supplied title in a numbered file.
    with patch.object(metatags,"read",return_value={}):
        identified = parse(str(paths[0]),str(root),{"title":"Actual Movie (2000)"})
        tagged = [identified if x["path"]==str(paths[0]) else x for x in parsed]
        lib._build(tagged)
        assert not lib.isRenamePending(str(paths[0]))
        assert lib._find("movie:actualmovie2000") is not None
        assert len(lib._byPath)==len(known)+len(films)+1
    # Explicit unique movie picks prove its identity; a duplicate title pick
    # associated with a legitimate standalone movie cannot bless a placeholder.
    cfg.picks = {"simklPicks": {"01":{"kind":"movie", "ids":{"simkl":999}},
                                "21":{"kind":"movie", "ids":{"simkl":888}}},
                 "malPicks": {"film|02|0":{"mal":99}}}
    # 01 and 02 occur in both cohorts, so their title-only picks are ambiguous.
    lib._build(parsed)
    assert lib.isRenamePending(str(paths[0])) and lib.isRenamePending(str(paths[1]))
    assert lib.isRenamePending(str(paths[20])) and not lib.isRenamePending(str(films[2]))
    cfg.picks["simklPicks"]["04"] = {"kind":"movie","ids":{"simkl":777}}
    cfg.picks["malPicks"]["film|05|0"] = {"mal":123}
    lib._build(parsed)
    assert not lib.isRenamePending(str(paths[3])) and not lib.isRenamePending(str(paths[4]))
    cfg.picks = {}
    # A lone real numeric title is not an automatic rename suggestion.
    mixed = root/"Mixed"; mixed.mkdir()
    a,b = mixed/"S1 (2).mkv",mixed/"300.mkv"
    for p in (a,b): p.write_bytes(b"synthetic")
    with patch.object(metatags,"read",return_value={}):
        lib.scan(); wait(lib)
        auto = lib.previewRename(str(mixed),"Specific Show","1")
        assert auto["videos"]==1 and auto["rows"][0]["oldName"]==a.name, auto
        lib.discardRename(auto["token"])
        manual = lib.inspectRenameFolder(str(mixed))
        assert manual["count"]==2 and manual["manual"] is True
print("Numeric pending: seeded legacy cache, 26+3 placeholders, known seasonal episodes, real numeric films/shared artwork, history, scoped rename/undo, tags and manual scope passed.")
