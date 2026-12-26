"""Display-only Watch Together filename detail tests; no server/media/user settings."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QCoreApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv.sync_display import describe_media, filename_for_info
from goodmpv.syncplay import Syncplay


APP = QCoreApplication.instance() or QCoreApplication([])


class FilenameTests(unittest.TestCase):
    def test_exact_without_dir_even_if_cross_platform(self):
        leaf = "Fargo  S04E01 - \u062d\u0644\u0642\u0629 [720p]  v2.MKV"
        for path in (leaf, "C:\\secret\\" + leaf, "/private/dir/" + leaf,
                     "\\\\host\\share\\folder\\" + leaf, "\\\\?\\E:\\foo\\" + leaf):
            with self.subTest(path=path):
                self.assertEqual(filename_for_info(path, advertised=False), leaf)
                self.assertEqual(filename_for_info(path, advertised=True), leaf)
        self.assertEqual(filename_for_info("literal <tag>.mp4", advertised=True), "literal <tag>.mp4")

    def test_network_or_unsafe_values_are_not_filenames(self):
        for path in (None, {}, "", ".", "..", "  ", "C:\\folder\\", "a\nb.mkv", "evil\u202e.mkv",
                     "https://host/secret/index.mp4", "rtsp://user:pass@host/private",
                     "ytdl:private-source", "file://host/share/private.mkv",
                     "movie.mkv?token=secret", "movie.mkv#secret", "a" * 513 + ".mkv",
                     "b" * 4100, "data:text/plain,secret"):
            for advertised in (True, False):
                with self.subTest(path=path, advertised=advertised):
                    self.assertEqual(filename_for_info(path, advertised=advertised), "")

    def test_stock_hidden_and_hashed_values_are_not_filenames_or_titles(self):
        for name in ("**Hidden filename**", "PRIVATE FILE", "[Hidden]", "deadbeefCAFE", "fe" * 32):
            with self.subTest(name=name):
                self.assertEqual(filename_for_info(name, advertised=True), "")
                self.assertEqual(describe_media(name).label, "Private/unknown media")
        self.assertEqual(filename_for_info(r"C:\own\deadbeefCAFE", advertised=False), "deadbeefCAFE")
        self.assertEqual(filename_for_info("deadbeefcafe.mp4", advertised=True), "deadbeefcafe.mp4")

    def test_roster_uses_current_local_file_and_each_peers_own_name(self):
        p = {"path": r"C:\private\Fargo.S04E01.First.Release.mkv", "idle": False}
        sync = Syncplay({})
        self.addCleanup(sync.deleteLater)
        sync.attach(SimpleNamespace(property=p.get))
        sync._me, sync._room = "Me", "demo"
        sync._send = lambda msg: self.fail("Reading a filename must not send data")
        sync._msgList({"demo": {"Me": {"file": {"name": "stale.mkv"}},
                                "One": {"file": {"name": "Fargo.S04E01.Other.Release.mp4"}},
                                "Two": {"file": {"name": "**Hidden filename**"}},
                                "None": {"file": {}}}})
        rows = {row["name"]: row for row in sync.users}
        self.assertEqual(rows["Me"]["realFilename"], "Fargo.S04E01.First.Release.mkv")
        self.assertEqual(rows["One"]["realFilename"], "Fargo.S04E01.Other.Release.mp4")
        self.assertEqual(rows["Me"]["displayTitle"], rows["One"]["displayTitle"])
        self.assertEqual(rows["One"]["displayTitle"], "Fargo S04E01")
        self.assertEqual(rows["Two"]["realFilename"], "")
        self.assertEqual(rows["None"]["realFilename"], "")
        p["path"] = r"D:\different\new.release.mkv"
        self.assertEqual(sync.users[0]["realFilename"], "new.release.mkv")
        p["idle"] = True
        self.assertEqual(sync.users[0]["realFilename"], "")
        sync._msgList({"demo": {"One": {"file": {"name": "Fargo.S04E02.mp4"}}}})
        self.assertEqual(sync.users[0]["realFilename"], "Fargo.S04E02.mp4")


if __name__ == "__main__":
    unittest.main(verbosity=2)
