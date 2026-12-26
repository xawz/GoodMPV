"""Focused scanner/bridge tests for contextual parenthesized, prefixed,
and explicit episode labels; no real library/metadata or network requests."""
from __future__ import annotations
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QCoreApplication, QObject, Signal
from goodmpv.library import Library, parse

app = QCoreApplication.instance() or QCoreApplication([])

class Settings(QObject):
    valueChanged = Signal(str, "QVariant")
    def __init__(self, profile, root):
        super().__init__(); self.folder = str(profile); self.root = str(root)
    def get(self, key):
        return {"libPath": self.root, "firstRun": True}.get(key)

with tempfile.TemporaryDirectory(prefix="goodmpv-expanded-scan-") as td:
    base = Path(td)
    profile, root = base / "data", base / "library"
    profile.mkdir(); root.mkdir()
    groups = {}
    for group, names in {
        "Parenthesized":["(01)", "(02)", "(03)"],
        "Letter prefix":["A01","A02","A03"],
        "Letter parenthesized":["B (1)","B (2)","B (3)"],
        "Explicit E":["E01","E02","E03"],
        "Explicit Ep":["Ep 01","Ep 02","Ep 03"],
        "Explicit Episode":["Episode 1","Episode 2","Episode 3"],
        "Letters only":["A","B","C"],
        "Singleton":["F1"],
        "New folder":["S01E01"],
        "Known Exact Codes":["S01E01"],
        "Mixed prefix":["A01","B02","C03"],
        "Known Show/Season 1":["E01","E02","E03"]
    }.items():
        d = root / group
        d.mkdir(parents=True)
        paths = [d / (name+".mkv") for name in names]
        for path in paths:
            path.write_bytes(b"synth media fixture")
        groups[group] = paths
    all_paths = [p for paths in groups.values() for p in paths]
    bogus = [parse(str(p),str(root)) for p in all_paths]
    (profile/"library.json").write_text(json.dumps({"root":str(root),"items":bogus,"art":{}}))
    lib = Library(Settings(profile,root))
    assert lib.loadCache()
    automatic = {"Parenthesized", "Letter prefix", "Letter parenthesized", "Explicit E", "Explicit Ep", "Explicit Episode"}
    assert {r["label"] for r in lib.renameCandidates} == automatic | {"New folder","Known Exact Codes"}, lib.renameCandidates
    assert all(r["count"]==3 for r in lib.renameCandidates if r["label"] in automatic)
    for group, paths in groups.items():
        assert all(lib.isRenamePending(str(p)) == (group in automatic | {"New folder"}) for p in paths), group
    assert len(lib._allParsed)==len(all_paths)
    assert lib._find("tv:knownshow") is not None and len(lib._find("tv:knownshow")["eps"])==3
    assert lib._find("tv:knownexactcodes") is not None
    assert lib._find("tv:unknown") is None
    # A tag echoing a generic name with an equivalent spelling does not
    # justify an automated remote identity. Different titled films are safe.
    tags = {
        groups["Letter prefix"][0]: {"title":"A (1)"},
        groups["Letter prefix"][1]: {"title":"A02"},
        groups["Letter prefix"][2]: {"title":"F3"},
        groups["Letter parenthesized"][0]: {"title":"B01"},
        groups["Parenthesized"][0]: {"title":"1"},
        groups["Parenthesized"][1]: {"title":"Actual Movie (2000)"},
        groups["Explicit E"][0]: {"title":"Episode 1"},
        groups["Explicit E"][1]: {"title":"Ep 02"},
    }
    lib._build([parse(str(p),str(root),tags.get(p)) for p in all_paths])
    for p in (groups["Letter prefix"][0], groups["Letter prefix"][1], groups["Letter parenthesized"][0],
              groups["Parenthesized"][0], groups["Explicit E"][0], groups["Explicit E"][1]):
        assert lib.isRenamePending(str(p)), p
    for p in (groups["Letter prefix"][2],groups["Parenthesized"][1]):
        assert not lib.isRenamePending(str(p)), p
    assert lib.inspectRenameFolder(str(root/"Letters only"))["count"]==0
    assert lib.inspectRenameFolder(str(root/"Singleton"))["count"]==1
    lib._scanned=True; lib._lastRoot=str(root); lib._scanState="ready"
    mixed = lib.previewRename(str(root/"Mixed prefix"),"Intended Show","1",True)
    assert not mixed["token"] and mixed["errors"], mixed
    auto = lib.previewRename(str(root/"Singleton"),"Intended Show","1")
    assert not auto["token"]
    manual = lib.previewRename(str(root/"Singleton"),"Intended Show","1",True)
    assert manual["token"] and manual["videos"]==1, manual
    lib.discardRename(manual["token"])
    # Credible unrelated titles in an auto-detected cohort are omitted from
    # the frozen rename even if their leaf also has a number.
    preview = lib.previewRename(str(root/"Letter prefix"),"Intended Show","1")
    assert preview["videos"]==2 and all(r["oldName"]!="A03.mkv" for r in preview["rows"]), preview
    lib.discardRename(preview["token"])
    assert all(p.is_file() for p in all_paths)
print("Expanded scanner: cached cohort suppression, equivalent tags, actual film tags, recognized season folder, mixed prefix rejection, manual vs automatic preview, and no letter-only guessing passed.")
