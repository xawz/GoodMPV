"""Offline regression for exact size-descending UIndex links.

Fully synthetic titles and metadata. Exercise the production URL builder,
movie and TV detail models, merged episode rows and season-link model; the
OS opener is mocked. No external searches, downloads or user-profile access.
"""
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv.showinfo import ShowInfo, _uindex, alt_episode

# Include characters that could otherwise inject query parameters or fragments.
TITLE = "Fixture & +? # / \u7269\u8a9e &sort=size_asc&order=ASC"


def stub(*, movies=None, remote=None):
    return SimpleNamespace(_movies=movies or {}, _remote=remote or {},
                           _imdb_enrich=lambda metadata, *a, **kw: (metadata, {}),
                           _rememberRatingLinks=lambda *a: None,
                           _arQuery=lambda *a: {})


def doc(kind, title=TITLE, year=2024):
    return {"kind": kind, "at": time.time(), "show": {"title": title, "year": year,
             "ids": {"simkl": 42}}, "eps": []}


class UindexLinks(unittest.TestCase):
    def params(self, url, domain, path):
        parsed = urlsplit(url)
        self.assertEqual((parsed.scheme, parsed.netloc, parsed.path, parsed.fragment),
                         ("https", domain, path, ""))
        return parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)

    def uindex(self, url, q, category):
        self.assertEqual(self.params(url, "uindex.org", "/search.php"),
                         {"search": [q], "c": [str(category)], "sort": ["size"]})
        self.assertEqual(urlsplit(url).query.count("&sort="), 1)
        self.assertNotIn("&order=", urlsplit(url).query)

    def test_shared_builder_preserves_escaped_title_and_category(self):
        for category in (1, 2):
            with self.subTest(category=category):
                self.uindex(_uindex(TITLE, category), TITLE, category)

    def test_movie_detail_known_unknown_and_account_year(self):
        for year, account_year in ((2024, None), (None, None), (None, 2021)):
            with self.subTest(year=year, account_year=account_year):
                model = stub(movies={42: {"year": account_year}} if account_year else {})
                movie = ShowInfo._buildMovie(model, 42, doc("movies", year=year))
                expected = f"{TITLE} {year or account_year}" if year or account_year else TITLE
                self.assertTrue(movie["ok"] and movie["movie"])
                self.assertEqual(movie["alt"]["icon"], "uindex_logo.png")
                self.uindex(movie["alt"]["url"], expected, 1)
                self.assertEqual(self.params(movie["ext"]["url"], "ext.to", "/browse/"),
                                 {"q": [expected], "cat": ["1"]})

    def test_tv_season_links_always_biggest_first(self):
        for season in (1, 12):
            with self.subTest(season=season):
                links = ShowInfo.seasonLinks(None, TITLE, "", season, False)
                code = f"S{season:02d}"
                q = f"{TITLE} {code}"
                self.assertEqual([x["icon"] for x in links], ["ext_logo.png", "uindex_logo.png"])
                self.assertEqual([x["code"] for x in links], [code, code])
                self.uindex(links[1]["url"], q, 2)
                self.assertEqual(self.params(links[0]["url"], "ext.to", "/browse/"),
                                 {"q": [q], "cat": ["2"], "sub_cat": ["71"],
                                  "sort": ["size"], "order": ["desc"]})
        self.assertEqual(ShowInfo.seasonLinks(None, "", "", 1, False), [])
        self.assertEqual(ShowInfo.seasonLinks(None, TITLE, "", 0, False), [])

    def test_episode_builder_and_actual_merged_rows(self):
        for season, ep, code in ((0, 3, "S01E03"), (12, 102, "S12E102")):
            with self.subTest(season=season, episode=ep):
                link = alt_episode(TITLE, "", season, ep, False)
                self.assertEqual(link["icon"], "uindex_logo.png")
                self.uindex(link["url"], f"{TITLE} {code}", 2)
        # Real show detail and merger: preserve the exact episode and category,
        # give no download links to watched or unaired remote rows.
        show = doc("tv")
        show["eps"] = [{"season": 2, "episode": n, "aired": aired} for n, aired in
                       ((7, True), (8, True), (9, False))]
        model = stub(remote={42: {"watched": [[2, 8]]}})
        info = ShowInfo._build(model, 42, show, False)
        remote = {r["episode"]: r for r in info["seasons"]["2"]}
        self.uindex(remote[7]["alt"]["url"], f"{TITLE} S02E07", 2)
        self.assertEqual(self.params(remote[7]["extUrl"], "ext.to", "/browse/"),
                         {"q": [f"{TITLE} S02E07"], "cat": ["2"], "sub_cat": ["71"]})
        for n in (8, 9):
            self.assertEqual(remote[n]["alt"], {})
        local = [{"label": "Season 2", "eps": [{"season": 2, "episode": 7,
                  "path": "synthetic-fixture.mkv", "watched": False}]}]
        merged = ShowInfo.seasons(model, local, info)
        row = next(r for r in merged[0]["eps"] if r["episode"] == 7)
        self.assertEqual(row["path"], "synthetic-fixture.mkv")
        self.uindex(row["alt"]["url"], f"{TITLE} S02E07", 2)

    def test_anime_nyaa_and_ext_existing_sorting_unchanged(self):
        title = "Synthetic Fixture 2nd Season"
        alt = "Alternate Fixture"
        links = ShowInfo.seasonLinks(None, title, alt, 1, True)
        self.assertEqual([x["icon"] for x in links], ["ext_logo.png", "nyaa_logo.png"])
        self.assertEqual([x["code"] for x in links], ["S02", "S02"])
        self.assertEqual(self.params(links[1]["url"], "nyaa.si", "/"),
                         {"f": ["0"], "c": ["1_0"],
                          "q": ['("Synthetic Fixture"|"Alternate Fixture") S02'],
                          "s": ["size"], "o": ["desc"]})
        self.assertEqual(self.params(links[0]["url"], "ext.to", "/browse/"),
                         {"q": ["Synthetic Fixture S02"], "cat": ["2"], "sub_cat": ["71"],
                          "sort": ["size"], "order": ["desc"]})
        episode = alt_episode(title, alt, 1, 7, True)
        self.assertEqual(episode["icon"], "nyaa_logo.png")
        self.assertEqual(self.params(episode["url"], "nyaa.si", "/"),
                         {"f": ["0"], "c": ["1_0"],
                          "q": ['("Synthetic Fixture"|"Alternate Fixture") S02E07']})

    def test_open_url_forwards_exact_parameters_without_opening_browser(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        movie = ShowInfo._buildMovie(stub(), 42, doc("movies"))["alt"]["url"]
        season = ShowInfo.seasonLinks(None, TITLE, "", 2, False)[1]["url"]
        episode = alt_episode(TITLE, "", 2, 7, False)["url"]
        generated = (movie, season, episode)
        with patch.object(QDesktopServices, "openUrl", return_value=True) as opened:
            for url in generated:
                # Call the exact model slot used by the QML SiteButton, but
                # intercept the system opener so no external website is loaded.
                ShowInfo.openUrl(None, url)
            self.assertEqual(opened.call_count, len(generated))
            for call, original in zip(opened.call_args_list, generated):
                forwarded = call.args[0].toString(QUrl.FullyEncoded)
                self.assertEqual(self.params(forwarded, "uindex.org", "/search.php"),
                                 self.params(original, "uindex.org", "/search.php"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
