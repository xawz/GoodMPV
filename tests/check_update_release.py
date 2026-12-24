"""Offline release/delta-updater checks, with synthetic files and no network."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv import updates


class UpdateReleaseTests(unittest.TestCase):
    def fixtures(self, folder):
        root = Path(folder) / "app"
        stage = Path(folder) / "stage"
        root.mkdir()
        stage.mkdir()
        (root / "_internal").mkdir()
        (root / "data").mkdir()
        (stage / "_internal").mkdir()
        (root / "GoodMPV.exe").write_bytes(b"old binary")
        (root / "_internal" / "old.dll").write_bytes(b"retired")
        (root / "_internal" / "shared.dll").write_bytes(b"unchanged")
        (root / "data" / "settings.json").write_bytes(b"synthetic profile stays intact")
        (stage / "GoodMPV.exe").write_bytes(b"new binary")
        (stage / "_internal" / "new.dll").write_bytes(b"new plugin")
        files = {"GoodMPV.exe": (10, ""), "_internal/new.dll": (10, ""), "_internal/shared.dll": (9, "")}
        return root, stage, files, ["GoodMPV.exe", "_internal/new.dll"]

    def test_manifest_relative_path_guard(self):
        for bad in ("data/settings.json", "DATA/a", "../outside", "C:/outside", "/absolute", "a//b", "a/../b", "a.old~"):
            self.assertEqual(updates.safe(bad), "", bad)
        self.assertEqual(updates.safe("_internal/qml/Hub.qml"), "_internal/qml/Hub.qml")
        self.assertEqual(updates.safe("GoodMPV.exe"), "GoodMPV.exe")

    def test_delta_install_preserves_profile_and_unchanged_files(self):
        with tempfile.TemporaryDirectory(prefix="goodmpv-update-test-") as folder:
            root, stage, files, need = self.fixtures(folder)
            updates.Updates._place(str(root), str(stage), files, need)
            self.assertEqual((root / "GoodMPV.exe").read_bytes(), b"new binary")
            self.assertEqual((root / "_internal" / "new.dll").read_bytes(), b"new plugin")
            self.assertEqual((root / "_internal" / "shared.dll").read_bytes(), b"unchanged")
            self.assertFalse((root / "_internal" / "old.dll").exists())
            self.assertEqual((root / "GoodMPV.exe.old~").read_bytes(), b"old binary")
            self.assertEqual((root / "data" / "settings.json").read_bytes(), b"synthetic profile stays intact")
            updates.sweep(str(root))
            self.assertFalse((root / "GoodMPV.exe.old~").exists())
            self.assertEqual((root / "data" / "settings.json").read_bytes(), b"synthetic profile stays intact")

    def test_failed_place_rolls_back_without_profile_changes(self):
        with tempfile.TemporaryDirectory(prefix="goodmpv-update-rollback-") as folder:
            root, stage, files, need = self.fixtures(folder)
            original = updates._move
            def fail(a, b):
                if str(b).endswith("new.dll"):
                    raise OSError("synthetic install failure")
                return original(a, b)
            with patch.object(updates, "_move", side_effect=fail):
                with self.assertRaises(OSError):
                    updates.Updates._place(str(root), str(stage), files, need)
            self.assertEqual((root / "GoodMPV.exe").read_bytes(), b"old binary")
            self.assertEqual((root / "_internal" / "old.dll").read_bytes(), b"retired")
            self.assertEqual((root / "_internal" / "shared.dll").read_bytes(), b"unchanged")
            self.assertFalse((root / "_internal" / "new.dll").exists())
            self.assertEqual((root / "data" / "settings.json").read_bytes(), b"synthetic profile stays intact")


if __name__ == "__main__":
    unittest.main(verbosity=2)
