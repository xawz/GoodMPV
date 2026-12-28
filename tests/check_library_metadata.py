"""Offline regressions for filename identification and poster lookup/caching.
Run: python -B tests/check_library_metadata.py
All providers are mocked; only a temporary synthetic profile is used.
"""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock, patch
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv import console, library, posters

ROOT = r"D:\Synthetic"
WIKI = "https://en.wikipedia.org/api/rest_v1/page/summary/"


def http_error(url, code):
    return urllib.error.HTTPError(url, code, "mock", {}, None)


class ParserTests(unittest.TestCase):
    def test_parenthesized_episode(self):
        for stem in ("S1 (23)", "Show S1 (23)", "S1 (23) [1080p]", "S1 (23"):
            with self.subTest(stem=stem):
                item = library.parse(ROOT + r"\Show\Season 1\\" + stem + ".mkv", ROOT)
                self.assertEqual((item["kind"], item["show"], item["season"], item["episode"]),
                                 ("episode", "Show", 1, 23))

    def test_season_folder_alone_is_not_a_show(self):
        for folder in ("Season-1", "Season_1", "S 1"):
            item = library.parse(ROOT + "\\" + folder + r"\S1 (23).mkv", ROOT)
            self.assertEqual(item["kind"], "movie")
            self.assertFalse(posters.can_lookup("movie", item["title"], 0))
        movie_root = ROOT + r"\Movies"
        item = library.parse(movie_root + r"\Example Film S1 (23).mkv", movie_root)
        self.assertEqual(item["kind"], "movie")

    def test_stale_placeholder_does_not_query(self):
        item = library.parse(ROOT + r"\S1 (23).mkv", ROOT)
        self.assertEqual(item["kind"], "movie")
        with patch.object(posters, "_get", side_effect=AssertionError("unexpected network")) as get:
            for title in (item["title"], "S1 (23)", "s1_(23", " "):
                self.assertIsNone(posters.poster_url("movie", title, 0))
                self.assertIsNone(posters.wikipedia(title, 0))
            self.assertIsNone(posters.poster_url("movie", "S1 (23", 2023))
            get.assert_not_called()

    def test_existing_movie_and_episode_parsing(self):
        movie = library.parse(ROOT + r"\Movies\The Movie (2020) 1080p.mkv", ROOT)
        self.assertEqual((movie["kind"], movie["title"], movie["year"]), ("movie", "The Movie", 2020))
        self.assertTrue(posters.can_lookup("movie", movie["title"], movie["year"]))
        episode = library.parse(ROOT + r"\Show\Show.S02E14.mkv", ROOT)
        self.assertEqual((episode["kind"], episode["season"], episode["episode"]), ("episode", 2, 14))


class WikipediaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        posters.configure_wiki_cache(self.tmp.name)

    def tearDown(self):
        with posters._wiki_cond:
            posters._wiki_cache_path = None
            posters._wiki_misses.clear()
        self.tmp.cleanup()

    def test_404_cache_normalization_restart_expiry(self):
        def missing(url, *args, **kwargs):
            self.assertTrue(url.startswith(WIKI))
            self.assertTrue(kwargs["expected_404"])
            raise http_error(url, 404)

        with patch.object(posters, "_get", side_effect=missing) as get:
            self.assertIsNone(posters.wikipedia("Not Listed", 2020))
            self.assertEqual(get.call_count, 3)
            cached = json.loads((Path(self.tmp.name) / "wiki-summary-misses.json").read_text())
            self.assertEqual(set(cached), {"Not_Listed_(2020_film)", "Not_Listed_(film)", "Not_Listed"})
            self.assertIsNone(posters.wikipedia("  Not__Listed  ", 2020))
            self.assertEqual(get.call_count, 3)
            posters.configure_wiki_cache(self.tmp.name)  # simulate reopening the profile
            self.assertIsNone(posters.wikipedia("Not Listed", 2020))
            self.assertEqual(get.call_count, 3)
            self.assertIsNone(posters.wikipedia("Not Listed", 2021))
            self.assertEqual(get.call_count, 4)           # only the new year-specific page
            with patch.object(posters.time, "time", return_value=time.time() + posters._WIKI_MISS_TTL + 10):
                self.assertIsNone(posters.wikipedia("Not Listed", 2020))
            self.assertEqual(get.call_count, 7)

    def test_404_falls_back_to_valid_wiki_then_itunes(self):
        image = "https://example.invalid/poster.jpg"

        def provider(url, *args, **kwargs):
            if urllib.parse.unquote(url).endswith("_(2020_film)"):
                raise http_error(url, 404)
            if urllib.parse.unquote(url).endswith("_(film)"):
                return {"type": "standard", "description": "2020 film", "originalimage": {"source": image}}
            raise AssertionError(url)

        with patch.object(posters, "_get", side_effect=provider) as get:
            self.assertEqual(posters.wikipedia("A Film", 2020), image)
            self.assertEqual(get.call_count, 2)
            self.assertEqual(posters.wikipedia("A Film", 2020), image)
            self.assertEqual(get.call_count, 3)  # only cached 404 skipped

        def other_provider(url, *args, **kwargs):
            if url.startswith(WIKI):
                raise http_error(url, 404)
            self.assertTrue(url.startswith("https://itunes.apple.com/search?"))
            return {"results": [{"trackName": "Another Film", "releaseDate": "2022-01-01",
                                 "artworkUrl100": "https://example.invalid/100x100bb.jpg"}]}
        with patch.object(posters, "_get", side_effect=other_provider) as get:
            self.assertEqual(posters.poster_url("movie", "Another Film", 2022),
                             "https://example.invalid/600x900bb.jpg")
            self.assertEqual(get.call_count, 4)

    def test_safe_url_segment_and_nonstandard_page(self):
        expected = WIKI + urllib.parse.quote("A/B_&_C?_(2020_film)", safe="")
        with patch.object(posters, "_get", return_value={"type": "disambiguation", "description": "film",
                                                           "thumbnail": {"source": "bad"}}) as get:
            self.assertIsNone(posters.wikipedia("A/B & C?", 2020))
            self.assertEqual(get.call_args_list[0].args[0], expected)
            self.assertEqual(get.call_count, 3)

    def test_transient_errors_are_not_misses(self):
        for code in (429, 503):
            with self.subTest(code=code):
                with patch.object(posters, "_get", side_effect=lambda url, **kw: (_ for _ in ()).throw(http_error(url, code))) as get:
                    for _ in range(2):
                        with self.assertRaises(urllib.error.HTTPError) as cm:
                            posters.wikipedia("Try Later", 0)
                        self.assertEqual(cm.exception.code, code)
                    self.assertEqual(get.call_count, 2)
        self.assertFalse((Path(self.tmp.name) / "wiki-summary-misses.json").exists())

    def test_parallel_missing_candidate(self):
        def missing(url, *args, **kwargs):
            time.sleep(0.015)
            raise http_error(url, 404)
        with patch.object(posters, "_get", side_effect=missing) as get:
            with ThreadPoolExecutor(max_workers=3) as pool:
                self.assertEqual(list(pool.map(lambda _: posters.wikipedia("Parallel", 0), range(3))), [None] * 3)
            self.assertEqual(get.call_count, 2)


class ConsoleTests(unittest.TestCase):
    def test_only_expected_wiki_probe_404_is_quiet(self):
        for url, marked, code, logged in (
            (WIKI + "Missing", True, 404, False),
            (WIKI + "Missing", False, 404, True),
            (WIKI + "Limited", True, 429, True),
            (WIKI + "Outage", True, 503, True),
            ("https://example.invalid/missing", True, 404, True),
        ):
            with self.subTest(url=url, marked=marked, code=code):
                req = urllib.request.Request(url)
                req.goodmpv_expected_404 = marked
                with patch.object(console, "_real_urlopen", side_effect=http_error(url, code)), patch.object(console, "log") as log:
                    with self.assertRaises(urllib.error.HTTPError):
                        console._urlopen(req)
                    self.assertEqual(log.called, logged)
                    if logged:
                        self.assertEqual(log.call_args.args[2], "warn")


class PosterJobsTests(unittest.TestCase):
    def test_dedup_and_retry_cooldown(self):
        with tempfile.TemporaryDirectory() as folder:
            out = os.path.join(folder, "posters", "same.jpg")
            x = {"title": "Unlisted", "folder": "", "category": "movie", "versions": []}
            provider = Mock(side_effect=urllib.error.URLError("offline mock"))
            signal = SimpleNamespace(connect=lambda _: None, emit=lambda: None)
            fake = SimpleNamespace(
                _settings=SimpleNamespace(folder=folder, get=lambda key: key == "posters"),
                _items={"movies": [x, dict(x)]}, _meta={}, _metaDirty=False,
                _folderArt=lambda _: "", _has=lambda _: False, posterFor=lambda _: out,
                _metaGet=lambda _: {}, _postersBusy=False, _posterDone=signal,
                _posterAllowed=frozenset((out,)),
                _onPoster=lambda: None, posterSource=provider,
            )

            class SyncWorker:
                def __init__(self, target, **kwargs):
                    self.target = target

                def start(self):
                    self.target()

            with patch.object(library.threading, "Thread", SyncWorker), patch.object(library.time, "sleep"):
                library.Library.startPosters(fake)
                self.assertEqual(provider.call_count, 1)   # duplicate output only once
                self.assertNotIn("posterMiss:" + out, fake._meta)
                self.assertIn("posterRetry:" + out, fake._meta)
                library.Library.startPosters(fake)
                self.assertEqual(provider.call_count, 1)   # not every refresh
                fake._meta["posterRetry:" + out]["retry"] -= 901
                provider.side_effect = None
                provider.return_value = None
                library.Library.startPosters(fake)
                self.assertEqual(provider.call_count, 2)
                self.assertIn("posterMiss:" + out, fake._meta)
                self.assertNotIn("posterRetry:" + out, fake._meta)
                library.Library.startPosters(fake)
                self.assertEqual(provider.call_count, 2)  # persistent 7-day no-result


if __name__ == "__main__":
    unittest.main(verbosity=2)
