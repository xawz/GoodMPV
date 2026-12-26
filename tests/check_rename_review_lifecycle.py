"""First completed scan and exact rename inventory tests.

Only isolated synthetic files/profile, mocked provider failures, no network
and no application/desktop interaction. The UI suite independently exercises
the real wizard and review dialog.
"""
from __future__ import annotations
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QCoreApplication, QObject, Signal
from goodmpv.library import Library, parse
from goodmpv.simkl import Simkl, SimklError

app = QCoreApplication.instance() or QCoreApplication([])


class FixtureSettings(QObject):
    valueChanged = Signal(str, "QVariant")
    def __init__(self, profile, root, first_run):
        super().__init__()
        self.folder = str(profile)
        self.values = {"libPath": str(root), "firstRun": first_run, "posters": False}

    def get(self, key):
        return self.values.get(key)

    def finish_setup(self):
        self.values["firstRun"] = False
        self.valueChanged.emit("firstRun", False)


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(prefix="goodmpv-review-fixture-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = self.base / "Library"
        self.profile = self.base / "Profile"
        self.root.mkdir()
        self.profile.mkdir()

    def file(self, relative, meta=None):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"synthetic filename only")
        return parse(str(path), str(self.root), meta)

    def library(self, first_run=True):
        cfg = FixtureSettings(self.profile, self.root, first_run)
        lib = Library(cfg)
        # The actual complete-scan handler and classifier are exercised;
        # thumbnails/providers are unnecessary and must never run.
        lib._prunePendingPosters = Mock()
        lib._prunePictures = Mock()
        lib._startThumbs = Mock()
        lib.startPosters = Mock()
        requests = []
        lib.renameReviewRequested.connect(lambda: requests.append(lib.unresolvedCount))
        return lib, cfg, requests

    def complete(self, lib, parsed, failure="", scope=None):
        lib._scanAgain = False
        lib._scanning = True
        lib._scanState = "scanning"
        lib._scanFailure = failure
        lib._scanRoot = str(self.root)
        lib._renameScope = scope
        lib._scanArt, lib._scanTimes = {}, {}
        lib._onScanDone(parsed, len(parsed) if parsed is not None else 0)

    def state(self):
        path = self.profile / "rename-review-state.json"
        return json.loads(path.read_text(encoding="utf-8"))["state"] if path.exists() else None

    def test_fresh_setup_prompts_once_after_wizard_and_live_scan(self):
        row = self.file("Downloads/video001.mkv")
        lib, cfg, requests = self.library()
        self.complete(lib, [row])
        self.assertEqual(lib.unresolvedCount, 1)
        self.assertFalse(lib.renameReviewPending)
        self.assertEqual(self.state(), "awaiting")
        cfg.finish_setup()
        self.assertEqual(requests, [1])
        self.assertTrue(lib.renameReviewPending)
        self.assertEqual(self.state(), "awaiting")
        lib.dismissRenameReview()
        self.assertEqual(self.state(), "done")
        new = self.file("Downloads/file002.mkv")
        self.complete(lib, [row, new])
        self.assertEqual(lib.unresolvedCount, 2)
        self.assertEqual(requests, [1])
        self.assertFalse(lib.renameReviewPending)
        again, _, later_requests = self.library(first_run=False)
        self.complete(again, [row, new])
        self.assertFalse(again.renameReviewPending)
        self.assertEqual(later_requests, [])

    def test_existing_and_cached_profiles_do_not_open_an_initial_modal(self):
        row = self.file("Downloads/video001.mkv")
        old, _, signals = self.library(first_run=False)
        self.complete(old, [row])
        self.assertEqual(old.unresolvedCount, 1)
        self.assertFalse(old.renameReviewPending)
        self.assertEqual(signals, [])
        self.assertIsNone(self.state())
        (self.profile / "library.json").write_text(json.dumps(
            {"root": str(self.root), "items": [row], "art": {}}), encoding="utf-8")
        old_setup, cfg, signals = self.library()
        self.assertTrue(old_setup.loadCache())
        self.assertFalse(old_setup.renameReviewPending)
        self.complete(old_setup, [row])
        cfg.finish_setup()
        self.assertFalse(old_setup.renameReviewPending)
        self.assertEqual(signals, [])

    def test_failed_offline_and_partial_scans_do_not_count_as_complete(self):
        row = self.file("Downloads/video001.mkv")
        lib, cfg, requests = self.library()
        self.complete(lib, None, "offline")
        self.complete(lib, None, "error")
        self.assertEqual(requests, [])
        self.assertFalse(lib.renameReviewPending)
        cfg.finish_setup()
        self.assertEqual(self.state(), "awaiting")
        self.complete(lib, [row], scope=os.path.dirname(row["path"]))
        self.assertFalse(lib.renameReviewPending)
        self.assertEqual(requests, [])
        self.complete(lib, [row])
        self.assertTrue(lib.renameReviewPending)
        self.assertEqual(requests, [1])

    def test_interrupted_new_setup_can_resume_its_first_successful_scan(self):
        row = self.file("Downloads/video001.mkv")
        lib, cfg, _ = self.library()
        cfg.finish_setup()
        self.assertEqual(self.state(), "awaiting")
        # Simulate restart after wizard completion but before scan success.
        again, _, requests = self.library(first_run=False)
        self.complete(again, [row])
        self.assertTrue(again.renameReviewPending)
        self.assertEqual(requests, [1])
        again.dismissRenameReview()
        self.assertEqual(self.state(), "done")

    def test_review_waiting_for_ui_survives_restart_until_display(self):
        row = self.file("Downloads/file001.mkv")
        lib, cfg, _ = self.library()
        cfg.finish_setup()
        self.complete(lib, [row])
        # Playback/welcome/settings can defer the QML display. No modal has
        # actually opened yet, so preserve this one initial pending request.
        self.assertTrue(lib.renameReviewPending)
        self.assertEqual(self.state(), "awaiting")
        again, _, requests = self.library(first_run=False)
        self.complete(again, [row])
        self.assertTrue(again.renameReviewPending)
        again.dismissRenameReview()
        self.assertEqual(requests, [1])
        self.assertEqual(self.state(), "done")

    def test_deferred_review_clears_when_later_scan_finds_no_candidates(self):
        row = self.file("Downloads/file001.mkv")
        lib, cfg, requests = self.library()
        self.complete(lib, [row])
        cfg.finish_setup()
        self.assertTrue(lib.renameReviewPending)
        self.assertEqual(requests, [1])
        self.complete(lib, [])
        self.assertFalse(lib.renameReviewPending)
        self.assertEqual(self.state(), "done")
        self.complete(lib, [row])
        self.assertFalse(lib.renameReviewPending)
        self.assertEqual(requests, [1])

    def test_first_completed_clean_scan_does_not_prompt_on_later_files(self):
        named = self.file("TV/Actual Show/Actual Show S01E01.mkv")
        lib, cfg, requests = self.library()
        self.complete(lib, [named])
        cfg.finish_setup()
        self.assertEqual(self.state(), "done")
        self.assertEqual(requests, [])
        unknown = self.file("Downloads/file001.mkv")
        self.complete(lib, [named, unknown])
        self.assertEqual(lib.unresolvedCount, 1)
        self.assertFalse(lib.renameReviewPending)
        self.assertEqual(requests, [])

    def test_scope_stamps_exact_and_structural_detection_conservative(self):
        numeric = [self.file(f"Numbered/{n:02d}.mkv") for n in (1, 2, 3)]
        unknown = [
            self.file("Downloads/video001.mkv"),
            self.file("Downloads/6bc820f1-4311-4d7e-9841-cbf9e0a89d34.mkv"),
            self.file("TV/New folder/S01E01.mkv"),
            self.file("TV/New folder/S01 (2).mkv"),
            self.file("TV/New folder/0 (3).mkv"),
        ]
        good = [self.file(f"Movies/{title}.mkv") for title in
                ("1917", "300", "9", "21", "F1", "A", "[REC]", "Unknown (2011)")]
        good.append(self.file("Meta/video001.mkv", {"title": "Actual Feature (2000)"}))
        good.append(self.file("TV/Actual Series/Actual Series S01E02.mkv"))
        good.append(self.file("Meta/0 (1).mkv", {"title": "Named Feature (2010)"}))
        lib, _, _ = self.library(first_run=False)
        self.complete(lib, numeric + unknown + good)
        expected = {x["path"] for x in numeric + unknown}
        self.assertEqual({x["path"] for x in lib.unresolvedVideos}, expected)
        self.assertEqual(lib.renamePendingFiles, lib.unresolvedVideos)
        for row in lib.unresolvedVideos:
            self.assertTrue(row["eligible"])
            self.assertEqual(row["fileName"], os.path.basename(row["path"]))
            self.assertEqual(row["stamp"], lib._renameSelectionStamp(row["path"]))
            self.assertTrue(lib.isRenamePending(row["path"]))
        self.assertTrue(all(not lib.isRenamePending(x["path"]) for x in good))
        group = next(r for r in lib.renameCandidates if r["label"] == "Numbered")
        self.assertEqual([x["episode"] for x in group["files"]], [1, 2, 3])
        self.assertTrue(all(x["season"] == -1 and x["stamp"] for x in group["files"]))
        files = lib.renameFiles(str(self.root / "Movies"))
        self.assertEqual({x["path"] for x in files}, {x["path"] for x in good[:8]})
        self.assertTrue(all(x["stamp"] and x["eligible"] for x in files))
        self.assertEqual(lib.renameFiles(str(self.base)), [])

    def test_provider_errors_never_create_rename_candidates(self):
        known = self.file("TV/Named Show/Named Show S01E01.mkv")
        film = self.file("Movies/300.mkv")
        lib, _, _ = self.library(first_run=False)
        self.complete(lib, [known, film])
        sk = SimpleNamespace(_lib=lib, _picked=lambda p: None,
                             _byTitle=Mock(side_effect=AssertionError("unexpected fallback")))
        for error in (SimklError("timeout"), SimklError("rate limit", status=429),
                      SimklError("service unavailable", status=503), SimklError("auth", status=401)):
            with self.assertRaises(SimklError):
                Simkl._identify(sk, known["path"], call=Mock(side_effect=error))
            self.assertFalse(lib.isRenamePending(known["path"]))
            self.assertFalse(lib.isRenamePending(film["path"]))
            self.assertEqual(lib.unresolvedCount, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
