"""Rating source regression tests; all network paths mocked, no live profile."""
from pathlib import Path
import gzip
import io
import os
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QCoreApplication, QObject, Signal
from goodmpv import rating_sources as r


def sample(rows):
    return io.BytesIO(gzip.compress(("tconst\taverageRating\tnumVotes\n" + rows).encode("ascii")))


def card(sid=3, title="A Title", year=2014, kind="tv", imdb="tt0000001"):
    return {"sid": sid, "kind": kind, "title": title, "year": year,
            "ids": {"simkl_id": sid, "imdb": imdb}, "ratings": {"imdb": {"rating": 7.0}}}


def detail(sid=3, title="A Title", year=2014, kind="show", mal="123", imdb="tt0000001"):
    return {"title": title, "year": year, "type": kind,
            "ids": {"simkl": sid, "mal": mal, "imdb": imdb},
            "ratings": {"simkl": {"rating": 7.8, "votes": 25}, "mal": {"rating": 8.1, "votes": 100}}}


class FakeSettings(QObject):
    valueChanged = Signal(str, "QVariant")
    def __init__(self, folder):
        super().__init__()
        self.folder, self.value = folder, False
    def get(self, key):
        return self.value if key == r.IMDB_SETTING else None
    def enable(self, on):
        self.value = on
        self.valueChanged.emit(r.IMDB_SETTING, on)


class FakeSimkl:
    def _cid(self):
        return "synthetic-client"


class RatingsTests(unittest.TestCase):
    def test_verified_mal_identity_and_ratings(self):
        with patch.object(r, "_redirect_mal", return_value=("anime", "3")), patch.object(r._simkl, "_request", return_value=detail(kind="anime")) as request:
            out = r._mal_detail("client", "123")
            self.assertEqual(out["ids"], {"simkl": 3, "mal": "123", "imdb": "tt0000001"})
            self.assertNotIn("imdb", out["ratings"])  # MAL score never relabelled
            self.assertEqual(request.call_args.args, ("GET", "/anime/3", "client", ""))
        with patch.object(r, "_redirect_mal", return_value=("anime", "3")), patch.object(r._simkl, "_request", return_value=detail(kind="anime", mal="456")):
            self.assertEqual(r._mal_detail("client", "123"), {})

    def test_redirect_only_exact_official_title_route(self):
        self.assertEqual(r._redirect_location("https://simkl.com/anime/3/title"), ("anime", "3"))
        for url in ("https://evil.test/anime/3/title", "https://simkl.com.evil.test/anime/3/title", "http://simkl.com/anime/3/title", "https://simkl.com/anime/3/title/episode/1", "https://simkl.com/anime/3/title?x=1", "https://simkl.com@evil.test/anime/3/title", "https://simkl.com/anime/0/title"):
            self.assertIsNone(r._redirect_location(url))

    def test_unique_known_title_year_kind_then_exact_detail(self):
        with patch.object(r._simkl, "search_catalog", return_value=[card(),card(4,year=2020),card(5,kind="anime")]) as search, patch.object(r._simkl, "_request", return_value=detail()) as request:
            out = r._local_detail("client", "a title", 2014, "tv")
            self.assertEqual(out["ids"]["simkl"], 3)
            self.assertEqual(out["ratings"]["simkl"]["rating"], 7.8)
            self.assertEqual(out["ratings"]["imdb"]["rating"], 7.0)
            search.assert_called_once_with("client", "", "a title 2014")
            self.assertEqual(request.call_args.args, ("GET", "/tv/3", "client", ""))
        with patch.object(r._simkl, "search_catalog", return_value=[card(),card(4)]) as search, patch.object(r._simkl, "_request") as request:
            self.assertEqual(r._local_detail("client", "A Title", 2014, "tv"), {})
            request.assert_not_called()
            self.assertEqual(r._local_detail("client", "A Title", 0, "tv"), {})
            self.assertEqual(search.call_count, 1)
        with patch.object(r._simkl, "search_catalog", return_value=[card()]), patch.object(r._simkl, "_request", return_value=detail(sid=4)):
            self.assertEqual(r._local_detail("client", "A Title", 2014, "tv"), {})
        with patch.object(r._simkl, "search_catalog", return_value=[card()]), patch.object(r._simkl, "_request", return_value=detail(imdb="tt0000002")):
            self.assertEqual(r._local_detail("client", "A Title", 2014, "tv"), {})

    def test_only_real_numeric_ratings(self):
        for bad in (True, "NaN", "inf", 0, 10.1, -1, None):
            self.assertFalse(r._score({"rating": bad}))
        self.assertEqual(r._score({"rating": "9.1", "votes": 5}), {"rating": 9.1, "votes": 5})

    def test_local_index_exact_matches_and_atomic_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder) / "private.sqlite3"
            r._build_index(sample("tt0000001\t7.5\t100\ntt0000002\t8.2\t27\n"), dest)
            before = dest.read_bytes()
            self.assertEqual(r._read_rating(dest, "tt0000001"), {"rating": 7.5, "votes": 100})
            self.assertEqual(r._read_rating(dest, "tt0000003"), {})
            with self.assertRaises(ValueError):
                r._build_index(sample("tt0000001\tbogus\t100\n"), dest)
            self.assertEqual(dest.read_bytes(), before)
            with self.assertRaises(OSError):
                r._build_index(sample("tt0000001\t7.5\t100\n"), dest, lambda: False)
            self.assertEqual(dest.read_bytes(), before)
            with patch.object(r, "_MAX_COMPRESSED", 10), self.assertRaises(OSError):
                r._build_index(sample("tt0000001\t7.5\t100\n"), dest)
            self.assertEqual(dest.read_bytes(), before)
            self.assertEqual(list(Path(folder).iterdir()), [dest])

    def test_opt_in_and_one_download_for_many_exact_title_queries(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        with tempfile.TemporaryDirectory() as folder:
            s = FakeSettings(folder)
            obj = r.RatingSources(s, FakeSimkl())
            def fake_download(dest, permitted):
                r._build_index(sample("tt0000001\t7.5\t100\ntt0000002\t8.2\t27\n"), dest, permitted)
            def wait_for(ident, state):
                until = time.monotonic() + 4
                while time.monotonic() < until:
                    app.processEvents()
                    value = obj.imdb_rating(ident)
                    if value["state"] == state:
                        return value
                    time.sleep(0.02)
                self.fail(f"expected {state}, got {value}")
            try:
                with patch.object(r, "_download_index", side_effect=fake_download) as download:
                    self.assertEqual(obj.imdb_rating("tt0000001"), {"state": "disabled"})
                    self.assertEqual(obj.imdb_rating("https://imdb.invalid/"), {"state": "unavailable"})
                    download.assert_not_called()
                    s.enable(True)
                    self.assertEqual(obj.imdb_rating("tt0000001"), {"state": "checking"})
                    obj.imdb_rating("tt0000001")
                    obj.imdb_rating("tt0000002")
                    self.assertEqual(wait_for("tt0000001", "available")["rating"], 7.5)
                    self.assertEqual(wait_for("tt0000002", "available")["rating"], 8.2)
                    wait_for("tt0000003", "unavailable")
                    self.assertEqual(download.call_count, 1)
                    s.enable(False)
                    self.assertEqual(obj.imdb_rating("tt0000001"), {"state": "disabled"})
                    self.assertEqual(download.call_count, 1)
            finally:
                obj.close()
                if obj._thread:
                    obj._thread.join(2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
