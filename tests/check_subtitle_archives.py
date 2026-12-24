"""Offline safe SubSource subtitle archive and completion-state regression."""
import io
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import threading
import time
import unittest
from unittest.mock import patch
import warnings
import zipfile
import zlib

from PySide6.QtCore import QCoreApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv import subtitles as s

APP = QCoreApplication.instance() or QCoreApplication([])
EP = dict(kind="episode", title="Synthetic", season=1, episode=2)
MOVIE = dict(kind="movie", title="Synthetic", year=2026)
RIGHT = b"1\n00:00:01,000 --> 00:00:02,000\nSynthetic\n"
WRONG = b"2\n00:00:01,000 --> 00:00:02,000\nDifferent\n"
TAR = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tar.exe"


def zipped(rows):
    out = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for name, value in rows:
                z.writestr(name, value)
    return out.getvalue()


def rar_fixture(rows):
    """A minimal stored RAR4 containing only synthetic subtitle bytes."""
    def head(raw):
        return struct.pack("<H", zlib.crc32(raw) & 0xffff) + raw
    out = b"Rar!\x1a\x07\x00" + head(struct.pack("<BHHHI", 0x73, 0, 13, 0, 0))
    for name, body in rows:
        name = name.encode("ascii")
        ft = ((2026 - 1980) << 25) | (12 << 21) | (24 << 16) | (14 << 11)
        h = struct.pack("<BHHIIBIIBBHI", 0x74, 0x8000, 32 + len(name),
                        len(body), len(body), 2, zlib.crc32(body) & 0xffffffff,
                        ft, 20, 0x30, len(name), 0x20) + name
        out += head(h) + body
    return out + head(struct.pack("<BHH", 0x7b, 0, 7))


def until(predicate, timeout=3):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        APP.processEvents()
        if predicate():
            return
        time.sleep(.005)
    raise AssertionError("timed out")


class ArchiveTests(unittest.TestCase):
    def test_raw_and_zip_existing_valid_and_episode_selection(self):
        self.assertEqual(("subtitle.srt", RIGHT), s._unpack(RIGHT, EP))
        self.assertEqual(("Sample.S01E02.ass", RIGHT), s._unpack(
            RIGHT, EP, 'attachment; filename="Sample.S01E02.ass"'))
        self.assertEqual(("Sample.S01E02.srt", RIGHT), s._unpack(zipped([
            ("folder/", b""), ("folder/Other.S01E01.srt", WRONG),
            ("folder/Sample.S01E02.srt", RIGHT), ("readme.txt", b"ignore"),
        ]), EP))
        self.assertEqual(("single.srt", RIGHT), s._unpack(zipped([("single.srt", RIGHT)]), EP))
        self.assertEqual(("first.srt", RIGHT), s._unpack(zipped([
            ("first.srt", RIGHT), ("second.srt", WRONG)]), MOVIE))

    def test_explicit_wrong_episode_and_ambiguous_season_rejected(self):
        for names in (["S01E01.srt"], ["S02E02.srt"], ["S01E02E03.srt"],
                      ["S01E02-03.srt"], ["S01E01.srt", "S01E03.srt"],
                      ["first.srt", "second.srt"], ["A.S01E02.srt", "B.S01E02.srt"]):
            with self.subTest(names=names), self.assertRaises(s.SubSourceError):
                s._unpack(zipped([(name, RIGHT) for name in names]), EP)
        with self.assertRaises(s.SubSourceError):
            s._unpack(RIGHT, EP, 'filename="S01E03.srt"')
        self.assertEqual(("S01E02.srt", RIGHT), s._unpack(zipped([
            ("S01E01.srt", WRONG), ("S01E02.srt", RIGHT), ("S01E03.srt", WRONG)
        ]), EP))

    def test_zip_unsafe_paths_links_duplicates_and_reparse_rejected(self):
        for unsafe in ("../escape.srt", "/absolute.srt", "C:/drive.srt",
                       "folder/../escape.srt", "CON.srt",
                       "file.srt:alternate", "bad//entry.srt", "folder./file.srt"):
            with self.subTest(unsafe=unsafe), self.assertRaises(s.SubSourceError):
                s._unpack(zipped([(unsafe, RIGHT)]), EP)
        # ZipInfo on Windows normalizes backslashes during creation, so
        # craft the original on-wire member using a same-length name edit.
        escaped = zipped([("folder/escape.srt", RIGHT)]).replace(
            b"folder/escape.srt", b"folder\\escape.srt")
        with self.assertRaises(s.SubSourceError):
            s._unpack(escaped, EP)
        for attr in (((stat.S_IFLNK | 0o777) << 16), 0x400):
            link = zipfile.ZipInfo("unsafe.srt")
            link.external_attr = attr
            with self.assertRaises(s.SubSourceError):
                s._unpack(zipped([(link, RIGHT)]), EP)
        for rows in ([("a.srt", RIGHT), ("A.srt", WRONG)],
                     [("a.srt", RIGHT), ("a.srt", WRONG)],
                     [("a.srt", RIGHT), ("a.srt/b.srt", WRONG)]):
            with self.assertRaises(s.SubSourceError):
                s._unpack(zipped(rows), EP)

    def test_limits_bad_archives_and_download_size(self):
        for data in (b"", b"PK broken", b"Rar!broken", b"MZ arbitrary", b"7z\xbc bad"):
            with self.subTest(data=data), self.assertRaises(s.SubSourceError):
                s._unpack(data, EP)
        with self.assertRaises(s.SubSourceError):
            s._unpack(RIGHT, MOVIE, 'filename="payload.exe"')
        with patch.object(s, "_MAX_ARCHIVE_ENTRIES", 1), self.assertRaises(s.SubSourceError):
            s._unpack(zipped([("a.srt", RIGHT), ("b.srt", WRONG)]), MOVIE)
        with patch.object(s, "_MAX_ARCHIVE_BYTES", 8), self.assertRaises(s.SubSourceError):
            s._unpack(zipped([("single.srt", RIGHT)]), MOVIE)
        with patch.object(s, "_MAX_MEMBER_BYTES", 8), self.assertRaises(s.SubSourceError):
            s._unpack(zipped([("single.srt", RIGHT)]), MOVIE)
        class Response(io.BytesIO):
            headers = {}
            def read(self, size=-1):
                self.assert_read = size
                return super().read(size)
        response = Response(b"12345")
        with patch.object(s, "_MAX_DOWNLOAD_BYTES", 4), patch.object(
                s.urllib.request, "urlopen", return_value=response), self.assertRaises(s.SubSourceError):
            s._ss("/fixture", "synthetic", raw=True)
        self.assertEqual(5, response.assert_read)

    def test_listing_link_and_size_rules(self):
        for line in (
            b"lrwxrwxrwx 0 0 0 7 Dec 24 12:00 link.srt -> target\r\n",
            b"-rw-r--r-- 2 0 0 7 Dec 24 12:00 hard.srt\r\n",
            b"?unknown\r\n",
            b"-rw-r--r-- 0 0 0 99999999999999999 Dec 24 12:00 huge.srt\r\n",
        ):
            with self.assertRaises(s.SubSourceError):
                s._tar_rows(line)
        rows = s._tar_rows(b"-rw-r--r-- 0 0 0 99 Dec 24 12:00 ../escape.srt\r\n")
        with self.assertRaises(s.SubSourceError):
            s._validate_members(rows)

    @unittest.skipUnless(os.name == "nt" and TAR.is_file(), "Windows bsdtar unavailable")
    def test_real_rar_stream_and_unsafe_archive(self):
        data = rar_fixture([("Show.S01E01.srt", WRONG),
                            ("[A] Show.S01E02.srt", RIGHT)])
        self.assertEqual(("[A] Show.S01E02.srt", RIGHT), s._unpack(data, EP))
        for rows in ([("../escape.srt", RIGHT)], [("Show.S01E03.srt", WRONG)],
                     [("x.srt", RIGHT), ("X.srt", WRONG)]):
            with self.assertRaises(s.SubSourceError):
                s._unpack(rar_fixture(rows), EP)

    @unittest.skipUnless(os.name == "nt" and TAR.is_file(), "Windows bsdtar unavailable")
    def test_real_7z_stream(self):
        with tempfile.TemporaryDirectory(prefix="goodmpv-7z-fixture-") as folder:
            root = Path(folder)
            (root / "sub").mkdir()
            (root / "sub" / "[A] Show.S01E02.srt").write_bytes(RIGHT)
            (root / "sub" / "Show.S01E01.srt").write_bytes(WRONG)
            archive = root / "fixture.7z"
            result = subprocess.run([str(TAR), "-cf", str(archive), "--format", "7zip",
                                     "-C", folder, "sub"], capture_output=True, timeout=10)
            self.assertEqual(0, result.returncode)
            self.assertEqual(("[A] Show.S01E02.srt", RIGHT), s._unpack(archive.read_bytes(), EP))

    def test_external_process_output_and_timeout_are_bounded(self):
        for code, cap in (("print('X'*20000)", 16),
                          ("import sys;sys.stderr.write('X'*100000)", 1024)):
            with self.assertRaises(s.SubSourceError):
                s._tar_output(sys.executable, ["-c", code], cap, time.monotonic() + 3)
        before = time.monotonic()
        with self.assertRaises(s.SubSourceError):
            s._tar_output(sys.executable, ["-c", "import time;time.sleep(10)"], 10, before + .15)
        self.assertLess(time.monotonic() - before, 2)


class CallbackTests(unittest.TestCase):
    def test_failed_callback_clears_busy_on_gui_thread_and_redacts_details(self):
        service = s.Subtitles(None, None)
        service._syncing = True
        service._resState = "searching"
        service._set("syncing", "Syncing")
        gui_thread = threading.get_ident()
        seen = []
        def fail(_):
            seen.append(threading.get_ident())
            raise RuntimeError("synthetic-secret-path")
        with patch("goodmpv.console.log") as log:
            service._bg(lambda: None, fail)
            until(lambda: service._phase == "error")
            self.assertEqual([gui_thread], seen)
            self.assertFalse(service._syncing)
            self.assertEqual("error", service._resState)
            self.assertNotIn("synthetic-secret-path", str(log.call_args_list) + service._text)

    def test_stale_auto_sync_releases_flag_without_overwriting_new_video(self):
        with tempfile.TemporaryDirectory(prefix="goodmpv-auto-sync-fixture-") as folder:
            sub = Path(folder) / "fixture.srt"
            sub.write_bytes(RIGHT)
            settings = SimpleNamespace(folder=folder, get=lambda key: None)
            service = s.Subtitles(settings, None)
            command = []
            track = {"type": "sub", "external": True, "id": 1, "external-filename": str(sub)}
            player = SimpleNamespace(path="old-video", mpv=SimpleNamespace(
                _get_property=lambda _: [track], command=lambda *args: command.append(args)))
            player.property = lambda _: player.path
            service._player = player
            entered, release = threading.Event(), threading.Event()
            def sync(*args):
                entered.set()
                release.wait(2)
                return str(sub), 2.0, 1.0, .9
            with patch.object(s, "sync_file_isolated", side_effect=sync), patch.object(service, "_remember"):
                try:
                    service._autoSyncFiles(player.path)
                    self.assertTrue(entered.wait(2))
                    self.assertTrue(service._syncing)
                    player.path = "new-video"
                    service._set("searching", "New video's status")
                    release.set()
                    until(lambda: not service._syncing)
                    self.assertEqual("searching", service._phase)
                    self.assertEqual("New video's status", service._head)
                    self.assertEqual([], command)
                    self.assertTrue(service._check.isActive())
                finally:
                    release.set()
                    service._check.stop()

    def test_stale_callback_not_invoked(self):
        service = s.Subtitles(None, None)
        entered, release, completed = (threading.Event() for _ in range(3))
        called = []
        def work():
            entered.set()
            release.wait(2)
            completed.set()
            return 1
        try:
            service._bg(work, called.append)
            self.assertTrue(entered.wait(2))
            service._job += 1
            release.set()
            self.assertTrue(completed.wait(2))
            end = time.monotonic() + .15
            while time.monotonic() < end:
                APP.processEvents()
                time.sleep(.01)
            self.assertEqual([], called)
            self.assertEqual("", service._phase)
        finally:
            release.set()


if __name__ == "__main__":
    unittest.main(verbosity=2)
