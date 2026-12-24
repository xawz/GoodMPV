"""Offline Arabic online-status verification; no HTTP calls or downloads.
Run: python -B tests/check_subtitle_status_online.py
"""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
import urllib.error
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv import subtitle_status_online as online
from goodmpv.subtitle_status_online import check_arabic, AVAILABLE, MISSING, UNKNOWN

MOVIE = {"kind": "movie", "title": "The Film", "year": 2024}
EP = {"kind": "episode", "title": "The Show", "year": 0, "season": 1, "episode": 2}
RELEASE = "The.Show.S01E02.1080p.WEB-DL-GRP.mkv"
MATCH = "the_show_s01e02_1080p_web-dl-grp.ar.srt"
MOV_RELEASE = "The.Film.2024.1080p.BluRay-GRP.mkv"


def show(**updates):
    return dict(movieId=42, title="The Show", type="series", season=1, **updates)


def film(**updates):
    return dict(movieId=91, title="The Film", type="movie", releaseYear=2024, **updates)


def sub(release=MATCH, language="arabic", sid=123, **updates):
    return dict(subtitleId=sid, releaseInfo=[release], language=language, **updates)


def page(rows, number=1, pages=1, **extra):
    return {"success": True, "data": rows, "pagination": {"page": number, "pages": pages, **extra}}


class Fake:
    """The verifier may only call metadata endpoints; anything else fails this test."""
    def __init__(self, titles=None, listing=None):
        self.titles = {1: page([show()])} if titles is None else titles
        self.listing = {1: page([sub()])} if listing is None else listing
        self.calls = []

    def __call__(self, path, key, params):
        if path not in ("/movies/search", "/subtitles"):
            raise AssertionError("Unexpected endpoint " + path)
        self.calls.append((path, key, dict(params)))
        mapping = self.titles if path == "/movies/search" else self.listing
        if path == "/subtitles":
            assert params["language"] == "arabic"
        resp = mapping[params.get("page", 1)]
        if isinstance(resp, Exception):
            raise resp
        return resp


class OnlineTests(unittest.TestCase):
    def setUp(self):
        self.net = patch.object(urllib.request, "urlopen", side_effect=AssertionError("live network forbidden"))
        self.net.start()
        self.addCleanup(self.net.stop)

    def check(self, fake, info=EP, release=RELEASE, **kw):
        result = check_arabic("synthetic-key", info, release, request=fake, **kw)
        self.assertNotIn("/download", " ".join(c[0] for c in fake.calls))
        return result

    def test_exact_tv_and_query(self):
        f = Fake()
        self.assertEqual(self.check(f), AVAILABLE)
        self.assertEqual(len(f.calls), 2)
        self.assertEqual(f.calls[0][2], {"q": "The Show", "searchType": "text", "type": "series", "season": 1})
        self.assertEqual(f.calls[1][2]["movieId"], "42")

    def test_exact_movie_with_year_and_release(self):
        f = Fake({1: page([film()])}, {1: page([sub("The Film 2024 1080p BluRay-GRP.srt", "ara")])})
        self.assertEqual(self.check(f, MOVIE, MOV_RELEASE), AVAILABLE)
        self.assertEqual(f.calls[0][2]["year"], 2024)
        wrong_year = dict(film(), releaseYear=2023)
        f = Fake({1: page([wrong_year])})
        self.assertEqual(self.check(f, MOVIE, MOV_RELEASE), UNKNOWN)
        self.assertEqual(len(f.calls), 1)
        f = Fake({1: page([film()])}, {1: page([sub("The Film 2024 720p OTHER")])})
        self.assertEqual(self.check(f, MOVIE, MOV_RELEASE), AVAILABLE)
        self.assertEqual(self.check(Fake({1: page([film()])}), dict(MOVIE, year=0), ""), UNKNOWN)

    def test_missing_only_explicit_empty_or_other_episodes(self):
        for response in (page([]), {"data": []}, page([sub("The.Show.S01E01.1080p.WEB-DL-GRP")])):
            with self.subTest(response=response):
                self.assertEqual(self.check(Fake(listing={1: response})), MISSING)
        self.assertEqual(self.check(Fake(listing={1: page([sub("The.Show.S01E02.720p.Other")])})), AVAILABLE)

    def test_real_subsource_response_shape_remote_and_alternate_release(self):
        # Synthesized fixtures with observed public API field names only; no actual IDs,
        # credentials, file paths, or release names from the user's profile.
        titles = {1: {"success": True, "data": [
            {"movieId": 42, "title": "The Show", "type": "tvseries", "alternateTitle": None,
             "releaseYear": 2020, "season": 1, "subtitleCount": 9}
        ]}}
        listings = {1: {
            "success": True, "data": [
                sub("Different.S01E01.WEBRip", sid=101, movieId=42, foreignParts=False),
                sub("Different.S01E02.WEBRip", sid=102, movieId=42, foreignParts=False),
            ],
            "pagination": {"page": 1, "limit": 100, "total": 2, "pages": 1},
            "filters": {"movieId": 42, "language": "arabic"},
        }}
        self.assertEqual(self.check(Fake(titles, listings), EP, ""), AVAILABLE)
        self.assertEqual(self.check(Fake(titles, listings), EP, None), AVAILABLE)
        self.assertEqual(self.check(Fake(titles, listings), EP, RELEASE), AVAILABLE)
        # Remote-only target with no Arabic listing for its exact episode stays missing.
        self.assertEqual(self.check(Fake(titles, listings), dict(EP, episode=3), ""), MISSING)
        # A mismatched filter or listing identity cannot prove availability.
        for invalid_filter in ({"movieId": 99, "language": "arabic"}, {"movieId": 42, "language": "english"}):
            row = dict(listings[1], filters=invalid_filter)
            cb = Mock()
            self.assertEqual(self.check(Fake(titles, {1: row}), EP, "", on_unavailable=cb), UNKNOWN)
            cb.assert_called_once_with("schema")
        row = dict(listings[1], data=[sub("Different.S01E02.WEBRip", movieId=99)])
        self.assertEqual(self.check(Fake(titles, {1: row}), EP, ""), UNKNOWN)
        # Explicit alternate title metadata (not fuzzy matching) may identify the same entity.
        alt = {1: {"success": True, "data": [dict(titles[1]["data"][0], title="Alternate Name", alternateTitle="The Show")]}}
        self.assertEqual(self.check(Fake(alt, listings), EP, ""), AVAILABLE)

    def test_wrong_episode_season_never_green(self):
        for n in ("The.Show.S01E01.1080p.WEB-DL-GRP", "The.Show.S01E20.1080p.WEB-DL-GRP",
                  "The.Show.S11E02.1080p.WEB-DL-GRP", "The.Show.1x03.1080p.WEB-DL-GRP"):
            with self.subTest(release=n):
                self.assertEqual(self.check(Fake(listing={1: page([sub(n)])})), MISSING)
        f = Fake()
        self.assertEqual(self.check(f, EP, "The.Show.S01E01.1080p.WEB-DL-GRP.mkv"), UNKNOWN)
        self.assertEqual(f.calls, [])

    def test_ambiguous_packs_and_ranges(self):
        for n in ("The.Show.S01.Complete", "The.Show.S01E01-E02", "The.Show.S01E01E02",
                  "The.Show.S01E02-03", "The.Show.S01E02 to 03", "The.Show.S01E02.S01E03",
                  "The.Show.S01E02_Batch", "The.Show.Season 1"):
            with self.subTest(release=n):
                self.assertEqual(self.check(Fake(listing={1: page([sub(n)])})), UNKNOWN)
                self.assertEqual(self.check(Fake(listing={1: page([sub(n)])}), EP, n + ".mkv"), UNKNOWN)

    def test_titles_type_season_ambiguity(self):
        possibilities = (
            [], [dict(show(), title="The Show Sequel")], [dict(show(), type="movie")],
            [dict(show(), season=2)], [dict(show(), season=None)], [dict(show(), type=None)],
            [show(), dict(show(), movieId=51)], [show(), dict(show(), movieId=51, season=None)],
        )
        for rows in possibilities:
            with self.subTest(rows=rows):
                f = Fake({1: page(rows)})
                self.assertEqual(self.check(f), UNKNOWN)
                self.assertEqual(len(f.calls), 1)
        for title in ("The Show - Season 1", "The Show - First Season"):
            f = Fake({1: page([dict(show(), title=title)])})
            self.assertEqual(self.check(f), AVAILABLE)

    def test_language_and_metadata_must_be_explicit(self):
        for row in (sub(language="English"), sub(language=""), sub(language=None),
                    {"subtitleId": 1, "language": "Arabic"}, sub(sid=None),
                    sub(foreignPartsOnly=True), sub(foreignParts=True), sub(movieId=999)):
            self.assertEqual(self.check(Fake(listing={1: page([row])})), UNKNOWN)

    def test_second_page_can_match_complete_missing_can_be_proven(self):
        other = sub("The.Show.S01E01.1080p.GRP", sid=111)
        other2 = sub("The.Show.S01E03.1080p.GRP", sid=333)
        f = Fake(listing={1: page([other], 1, 2, total=2), 2: page([sub()], 2, 2, total=2)})
        self.assertEqual(self.check(f), AVAILABLE)
        self.assertEqual([c[2].get("page") for c in f.calls[1:]], [1, 2])
        f = Fake(listing={1: page([other], 1, 2, total=2), 2: page([other2], 2, 2, total=2)})
        self.assertEqual(self.check(f), MISSING)

    def test_incomplete_or_bad_paging_never_missing(self):
        other = sub("The.Show.S01E01.1080p.GRP")
        scenarios = (
            {1: {"data": [other]}},
            {1: page([other], 1, 1, total=55)},
            {1: page([other], 1, 2), 2: page([other], 2, 2)},
            {1: page([other], 1, 2), 2: page([], 1, 2)},
            {1: page([], 1, 2)},
            {1: {"success": False, "data": []}},
            {1: {}},
        )
        for listing in scenarios:
            with self.subTest(listing=listing):
                self.assertEqual(self.check(Fake(listing=listing)), UNKNOWN)

    def test_title_pagination_ambiguous_second_page(self):
        f = Fake(titles={1: page([show()], 1, 2), 2: page([dict(show(), movieId=55)], 2, 2)})
        self.assertEqual(self.check(f), UNKNOWN)
        self.assertEqual(len(f.calls), 2)
        self.assertNotIn("limit", f.calls[1][2])  # don't change page size after first search

    def test_missing_key_and_provider_failures(self):
        f = Fake()
        self.assertEqual(check_arabic("", EP, RELEASE, request=f), UNKNOWN)
        self.assertEqual(f.calls, [])
        for code, category in ((401, "auth"), (403, "auth"), (400, "not-reachable"),
                               (404, "not-reachable"), (429, "rate-limit"), (503, "server")):
            cb = Mock()
            err = urllib.error.HTTPError("https://example.invalid", code, "synthetic", {}, None)
            result = self.check(Fake(listing={1: err}), on_unavailable=cb)
            self.assertEqual(result, UNKNOWN)
            if category:
                cb.assert_called_once_with(category)
            else:
                cb.assert_not_called()
        cb = Mock()
        self.assertEqual(self.check(Fake(listing={1: TimeoutError("synthetic")}), on_unavailable=cb), UNKNOWN)
        cb.assert_called_once_with("network")

    def test_production_id_memo_never_reuses_episode_evidence(self):
        with online._title_lock:
            online._title_ids.clear()
        try:
            f = Fake()
            with patch.object(online, "_request", side_effect=f):
                self.assertEqual(check_arabic("test-key-one", EP, RELEASE), AVAILABLE)
                episode3 = dict(EP, episode=3)
                release3 = "The.Show.S01E03.1080p.WEB-DL-GRP.mkv"
                self.assertEqual(check_arabic("test-key-one", episode3, release3), MISSING)
                f.listing[1] = page([sub("The.Show.S01E03.1080p.WEB-DL-GRP")])
                self.assertEqual(check_arabic("test-key-one", episode3, release3), AVAILABLE)
                self.assertEqual([c[0] for c in f.calls], ["/movies/search", "/subtitles", "/subtitles", "/subtitles"])
                self.assertEqual(check_arabic("test-key-two", episode3, release3), AVAILABLE)
                self.assertEqual([c[0] for c in f.calls[-2:]], ["/movies/search", "/subtitles"])
                with patch.object(online.time, "monotonic", return_value=online.time.monotonic() + online._TITLE_TTL + 10):
                    self.assertEqual(check_arabic("test-key-one", episode3, release3), AVAILABLE)
                    self.assertEqual([c[0] for c in f.calls[-2:]], ["/movies/search", "/subtitles"])
        finally:
            with online._title_lock:
                online._title_ids.clear()

    def test_actual_errors_distinguished_from_missing_and_ambiguity(self):
        cb = Mock()
        self.assertEqual(self.check(Fake(listing={1: page([])}), on_unavailable=cb), MISSING)
        self.assertEqual(self.check(Fake(listing={1: page([sub("The.Show.S01.Complete")])}),
                                    on_unavailable=cb), UNKNOWN)
        cb.assert_not_called()
        self.assertEqual(self.check(Fake(listing={1: {"success":False,"data":[]}}),
                                    on_unavailable=cb), UNKNOWN)
        cb.assert_called_once_with("schema")

    def test_nonlatin_title_word_boundaries(self):
        info = dict(EP, title="東京 ドラマ")
        match = "東京.ドラマ.S01E02.1080p.mkv"
        f = Fake({1: page([dict(show(), title="東京 ドラマ")])},
                 {1: page([sub("東京.ドラマ.S01E02.1080p", language={"code": "ar"})])})
        self.assertEqual(self.check(f, info, match), AVAILABLE)
        f = Fake({1: page([dict(show(), title="東京ドラマ")])})
        self.assertEqual(self.check(f, info, match), UNKNOWN)


if __name__ == "__main__":
    unittest.main(verbosity=2)
