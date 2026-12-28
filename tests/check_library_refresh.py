"""Local refresh regressions with real temporary folders and no media decoding/network."""
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QCoreApplication, QObject, Signal
from goodmpv import library


APP = QCoreApplication.instance() or QCoreApplication([])


class Settings(QObject):
    valueChanged = Signal(str, object)

    def __init__(self, folder, root):
        super().__init__()
        self.folder = str(folder)
        self.values = {"libPath": str(root), "skAuto": False, "posters": False}

    def get(self, key):
        return self.values.get(key)


class LibraryRefreshTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="goodmpv-library-refresh-")
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.root = base / "Movies"
        self.root.mkdir()
        self.profile = base / "profile"
        self.profile.mkdir()
        self.old = self.root / "Synthetic Movie (2020).mkv"
        self.old.write_bytes(b"synthetic filename only")
        self.settings = Settings(self.profile, self.root)
        self.lib = self.make_library()

    def make_library(self):
        lib = library.Library(self.settings)
        lib.prunes = 0
        def prune():
            lib.prunes += 1
        lib._prunePictures = prune
        lib._startThumbs = lambda: None
        lib.startPosters = lambda: None
        lib._readTags = lambda files, root, scope=None: ({}, {f: 1 for f in files})
        return lib

    def scan(self, lib=None):
        lib = lib or self.lib
        lib.scan()
        end = time.monotonic() + 8
        while lib.scanning and time.monotonic() < end:
            APP.processEvents()
            time.sleep(.01)
        APP.processEvents()
        self.assertFalse(lib.scanning, "scan did not finish")

    def snapshot(self):
        return (self.profile / "library.json").read_bytes()

    def test_offline_cached_startup_and_reconnect(self):
        self.scan()
        self.assertEqual(self.lib.scanState, "ready")
        self.assertIn(str(self.old), self.lib._byPath)
        previous = self.snapshot()
        offline = self.root.with_name("Disconnected")
        self.root.rename(offline)
        try:
            self.lib.folderUnavailable(str(self.root))
            self.assertEqual(self.lib.scanState, "offline")
            self.assertIn(str(self.old), self.lib._byPath)
            self.scan()
            self.assertEqual(self.lib.scanState, "offline")
            self.assertEqual(self.lib.prunes, 1)
            self.assertEqual(self.snapshot(), previous)
            self.assertIn("unavailable", self.lib.scanText.lower())

            reopened = self.make_library()
            self.assertTrue(reopened.loadCache())
            self.assertEqual(reopened.scanState, "cached")
            self.scan(reopened)
            self.assertEqual(reopened.scanState, "offline")
            self.assertIn(str(self.old), reopened._byPath)
            self.assertEqual(reopened.prunes, 0)
            self.assertEqual(self.snapshot(), previous)
        finally:
            offline.rename(self.root)
        added = self.root / "Another Movie (2024).mkv"
        added.write_bytes(b"synthetic")
        self.scan()
        self.assertEqual(self.lib.scanState, "ready")
        self.assertEqual(set(self.lib._byPath), {str(self.old), str(added)})
        self.assertIn("1 new", self.lib.scanText)

    def test_root_disappears_during_scan(self):
        self.scan()
        previous = self.snapshot()
        walk = self.lib._walk
        offline = self.root.with_name("Disconnected")
        def disconnect(root, art, recurse=True):
            files = walk(root, art, recurse=recurse)
            self.root.rename(offline)
            return files
        try:
            with patch.object(self.lib, "_walk", side_effect=disconnect):
                self.scan()
            self.assertEqual(self.lib.scanState, "offline")
            self.assertEqual(self.snapshot(), previous)
            self.assertEqual(self.lib.prunes, 1)
            self.assertIn(str(self.old), self.lib._byPath)
        finally:
            if offline.exists():
                offline.rename(self.root)

    def test_unreadable_subtree_keeps_previous_scan(self):
        nested = self.root / "Nested"
        nested.mkdir()
        child = nested / "Other Movie (2021).mkv"
        child.write_bytes(b"synthetic")
        self.scan()
        previous = self.snapshot()
        scandir = os.scandir
        def denied(path):
            if os.path.normcase(str(path)) == os.path.normcase(str(nested)):
                raise PermissionError("synthetic unreadable subtree")
            return scandir(path)
        with patch.object(library.os, "scandir", side_effect=denied):
            self.scan()
        self.assertEqual(self.lib.scanState, "error")
        self.assertEqual(self.snapshot(), previous)
        self.assertEqual(set(self.lib._byPath), {str(self.old), str(child)})
        self.assertEqual(self.lib.prunes, 1)

    def test_available_empty_folder_is_not_offline(self):
        self.scan()
        self.old.unlink()
        self.scan()
        self.assertEqual(self.lib.scanState, "ready")
        self.assertEqual(self.lib._byPath, {})
        self.assertEqual(self.lib.prunes, 2)
        self.assertNotIn("unavailable", self.lib.scanText.lower())

    def test_manual_watch_signal_only_on_changed_state(self):
        self.scan()
        events = []
        self.lib.historyChanged.connect(lambda: events.append("changed"))
        self.lib.setWatched(str(self.old), True)
        self.lib.setWatched(str(self.old), True)
        self.lib.setWatched(str(self.old), False)
        self.lib.tick([str(self.old)])
        self.assertEqual(events, ["changed", "changed"])

    def test_damaged_library_cache_falls_back_to_startup_scan(self):
        import json
        cache = self.profile / "library.json"
        for content in ([], {"root": str(self.root), "items": [{}]}):
            cache.write_text(json.dumps(content), encoding="utf-8")
            reopened = self.make_library()
            self.assertFalse(reopened.loadCache())
            self.assertEqual(reopened._byPath, {})
            self.scan(reopened)
            self.assertEqual(reopened.scanState, "ready")
            self.assertIn(str(self.old), reopened._byPath)


if __name__ == "__main__":
    unittest.main(verbosity=2)
