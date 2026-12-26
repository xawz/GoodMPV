"""Focused Windows filesystem tests; no GoodMPV profile or real media."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest import mock
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv import rename_transaction as rt


@unittest.skipUnless(os.name == "nt", "native Windows handle tests")
class RenameTransactionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.folder = self.base / "selected"
        self.folder.mkdir()
        self.journal = self.base / "journal"
        self.a = self.folder / "Show.01.mkv"
        self.b = self.folder / "Show.01.ar.srt"
        self.x = self.folder / "Show S01E01.mkv"
        self.y = self.folder / "Show S01E01.ar.srt"
        self.a.write_bytes(b"private-test-video")
        self.b.write_bytes(b"private-test-subtitle")

    def plan(self, pairs=None):
        return rt.prepare_rename(pairs or [(self.a, self.x), (self.b, self.y)],
                                 allowed_dirs=[self.folder])

    def execute(self, plan, **kw):
        return rt.execute_rename(plan, journal_dir=self.journal, **kw)

    def assert_originals(self):
        self.assertEqual(self.a.read_bytes(), b"private-test-video")
        self.assertEqual(self.b.read_bytes(), b"private-test-subtitle")
        self.assertFalse(self.x.exists())
        self.assertFalse(self.y.exists())
        self.assertEqual(list(self.folder.glob(".goodmpv-rename-*")), [])

    def test_commit_and_durable_undo(self):
        plan = self.plan()
        result = self.execute(plan)
        self.assertEqual(result.pairs, plan.pairs)
        self.assertEqual(self.x.read_bytes(), b"private-test-video")
        self.assertEqual(self.y.read_bytes(), b"private-test-subtitle")
        self.assertFalse(self.a.exists())
        self.assertFalse(self.b.exists())
        self.assertEqual(list(self.folder.glob(".goodmpv-rename-*")), [])
        rt.undo_rename(self.journal, result.transaction_id)
        self.assert_originals()

    def test_preview_collision_case_insensitive_and_broken_symlink(self):
        conflict = self.folder / self.x.name.lower()
        conflict.write_bytes(b"do not overwrite")
        with self.assertRaises(rt.RenameError):
            self.plan()
        self.assertEqual(conflict.read_bytes(), b"do not overwrite")
        conflict.rename(self.folder / "unrelated.txt")
        try:
            self.x.symlink_to(self.folder / "missing-file")
        except OSError:
            self.skipTest("symlink creation unavailable on this Windows host")
        with self.assertRaises(rt.RenameError):
            self.plan()
        self.assertTrue(self.x.is_symlink())

    def test_stale_preview_new_destination(self):
        plan = self.plan()
        self.y.write_bytes(b"new unrelated occupant")
        with self.assertRaises(rt.RenameError):
            self.execute(plan)
        self.assertEqual(self.y.read_bytes(), b"new unrelated occupant")
        self.assertEqual(self.a.read_bytes(), b"private-test-video")
        self.assertEqual(self.b.read_bytes(), b"private-test-subtitle")

    def test_changed_source_and_selected_folder_identity(self):
        plan = self.plan()
        self.a.write_bytes(b"edited content after preview")
        with self.assertRaises(rt.RenameError):
            self.execute(plan)
        self.assertFalse(self.x.exists())
        self.assertEqual(self.a.read_bytes(), b"edited content after preview")
        plan = self.plan()
        self.folder.rename(self.base / "old-selected")
        self.folder.mkdir()
        self.a.write_bytes(b"another file")
        self.b.write_bytes(b"another sidecar")
        with self.assertRaises(rt.RenameError):
            self.execute(plan)
        self.assertEqual(self.a.read_bytes(), b"another file")

    def test_active_and_open_file(self):
        plan = self.plan()
        with self.assertRaises(rt.RenameError):
            self.execute(plan, active_paths=[str(self.a).upper()])
        with self.b.open("rb"):
            with self.assertRaises(rt.RenameError):
                self.execute(plan)
        self.assert_originals()

    def test_unsafe_scope_path_and_hardlink(self):
        invalid = [self.base / "elsewhere.mkv", self.folder / "NUL.mkv",
                   str(self.folder / "bad.mkv") + ":stream", r"\\server\share\file.mkv",
                   str(self.folder) + r"\..\outside.mkv"]
        for target in invalid:
            with self.subTest(target=repr(target).split("selected")[-1]):
                with self.assertRaises(rt.RenameError):
                    self.plan([(self.a, target)])
        with self.assertRaises(rt.RenameError):
            rt.prepare_rename([(self.a, self.x)], allowed_dirs=[self.base])
        os.link(self.a, self.folder / "alias.mkv")
        with self.assertRaises(rt.RenameError):
            self.plan()
        self.assert_originals()

    def test_symlink_source_or_ancestor_rejected(self):
        alias = self.base / "alias"
        try:
            alias.symlink_to(self.folder, target_is_directory=True)
        except OSError:
            self.skipTest("symlink creation unavailable on this Windows host")
        with self.assertRaises(rt.RenameError):
            rt.prepare_rename([(alias / self.a.name, alias / self.x.name)],
                              allowed_dirs=[alias])
        link = self.folder / "linked.mkv"
        link.symlink_to(self.a)
        with self.assertRaises(rt.RenameError):
            self.plan([(link, self.x)])
        self.assert_originals()

    def test_case_only_rename_keeps_exact_name_and_undo(self):
        dest = self.folder / self.a.name.upper()
        result = self.execute(self.plan([(self.a, dest)]))
        self.assertIn(dest.name, os.listdir(self.folder))
        self.assertNotIn(self.a.name, os.listdir(self.folder))
        rt.undo_rename(self.journal, result.transaction_id)
        self.assertIn(self.a.name, os.listdir(self.folder))
        self.assert_originals()

    def test_expanded_placeholder_names_are_opaque_exact_mappings(self):
        """The filesystem layer never infers episode numbers or source groups."""
        families = (("(1)", "(02)", "(3)"), ("A (1)", "A (2)", "A (3)"),
                    ("A01", "A02", "A03"), ("E01", "Ep 02", "Episode 3"),
                    ("A", "B", "C"))
        pairs, directories, content = [], [], {}
        for group, names in enumerate(families):
            folder = self.base / f"group-{group}"
            folder.mkdir()
            directories.append(folder)
            for ep, stem in enumerate(names, 1):
                for suffix in (".mkv", ".ar.srt"):
                    source, target = folder / (stem + suffix), folder / (f"Example S01E{ep:02d}" + suffix)
                    data = f"group={group}, episode={ep}, file={suffix}".encode()
                    source.write_bytes(data)
                    pairs.append((source, target))
                    content[source] = data
        plan = rt.prepare_rename(pairs, allowed_dirs=directories)
        result = self.execute(plan)
        self.assertEqual(len(result.pairs), 30)
        for source, target in pairs:
            self.assertFalse(source.exists())
            self.assertEqual(target.read_bytes(), content[source])
        rt.undo_rename(self.journal, result.transaction_id)
        for source, target in pairs:
            self.assertFalse(target.exists())
            self.assertEqual(source.read_bytes(), content[source])

    def test_race_destination_appears_during_finalize(self):
        plan = self.plan()
        native = rt._move
        def race(handle, destination):
            if destination == str(self.y):
                self.y.write_bytes(b"racer")
            return native(handle, destination)
        with mock.patch.object(rt, "_move", side_effect=race):
            with self.assertRaises(rt.RenameError) as cm:
                self.execute(plan)
        self.assertIsNone(cm.exception.recovery_id)
        self.assertEqual(self.y.read_bytes(), b"racer")
        self.y.rename(self.folder / "racer.txt")
        self.assert_originals()

    def test_failure_on_second_stage_rolls_back_all(self):
        plan = self.plan()
        native = rt._move
        count = 0
        def fail(handle, destination):
            nonlocal count
            count += 1
            if count == 2:
                raise OSError("injected disk failure")
            return native(handle, destination)
        with mock.patch.object(rt, "_move", side_effect=fail):
            with self.assertRaises(rt.RenameError):
                self.execute(plan)
        self.assert_originals()

    def test_failed_commit_record_rolls_back(self):
        plan = self.plan()
        record = rt._record
        def fail(stream, data):
            if data.get("state") == "committed":
                raise OSError("injected fsync failure")
            return record(stream, data)
        with mock.patch.object(rt, "_record", side_effect=fail):
            with self.assertRaises(rt.RenameError):
                self.execute(plan)
        self.assert_originals()

    def test_rollback_collision_recovery_no_clobber(self):
        plan = self.plan()
        native = rt._move
        def race(handle, destination):
            if destination == str(self.y):
                self.a.write_bytes(b"racing original name occupant")
                raise OSError("injected final move failure")
            return native(handle, destination)
        with mock.patch.object(rt, "_move", side_effect=race):
            with self.assertRaises(rt.RenameError) as cm:
                self.execute(plan)
        txid = cm.exception.recovery_id
        self.assertTrue(txid)
        self.assertEqual(self.a.read_bytes(), b"racing original name occupant")
        self.assertEqual(self.x.read_bytes(), b"private-test-video")
        self.assertEqual(self.b.read_bytes(), b"private-test-subtitle")
        with self.assertRaises(rt.RenameError):
            rt.recover_rename(self.journal, txid)
        self.a.rename(self.folder / "racing-content-preserved.txt")
        rt.recover_rename(self.journal, txid)
        self.assert_originals()

    def test_interrupted_between_stage_and_finalize_recover(self):
        plan = self.plan()
        txid = uuid.uuid4().hex
        stages = rt._stage_names(plan, txid)
        self.journal.mkdir()
        # Simulate a process death after its durable header and first stage.
        with open(rt._journal_path(self.journal, txid), "x", encoding="utf-8") as stream:
            rt._record(stream, rt._journal_header(plan, stages, txid))
        with rt._handle(str(self.a), rt._DELETE | rt._READ_ATTRIBUTES, 0) as handle:
            rt._move(handle, stages[0])
        self.assertFalse(self.a.exists())
        self.assertEqual(Path(stages[0]).read_bytes(), b"private-test-video")
        rt.recover_rename(self.journal, txid)
        self.assert_originals()

    def test_undo_stale_and_occupied_refuse(self):
        plan = self.plan()
        result = self.execute(plan)
        self.a.write_bytes(b"occupied original")
        with self.assertRaises(rt.RenameError):
            rt.undo_rename(self.journal, result.transaction_id)
        self.assertEqual(self.a.read_bytes(), b"occupied original")
        self.assertEqual(self.x.read_bytes(), b"private-test-video")
        self.a.rename(self.folder / "preserved.txt")
        self.y.write_bytes(b"edited subtitle")
        with self.assertRaises(rt.RenameError):
            rt.undo_rename(self.journal, result.transaction_id)
        self.assertEqual(self.y.read_bytes(), b"edited subtitle")


if __name__ == "__main__":
    unittest.main(verbosity=2)
