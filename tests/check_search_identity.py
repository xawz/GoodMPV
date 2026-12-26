"""Combined search identity regression: no network, files played, or profile."""
from collections import OrderedDict
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv.search_identity import filter_catalog_duplicates
from goodmpv.showinfo import ShowInfo
from goodmpv.simkl import Simkl
from goodmpv import rating_sources


def remote(sid, kind="tv", title="Synthetic Show", year=2022, **extra):
    return {"source": "simkl", "sid": sid, "kind": kind, "title": title,
            "ids": {"simkl": sid, "simkl_id": sid}, "year": year, **extra}


def series(ident="tv:synthetic", title="Synthetic Show", kind="tv", **kw):
    f = {"path": "fixture-" + ident, "kind": "episode", "show": title, "year": 2022, **kw}
    return {"id": ident, "title": title, "category": kind, "eps": [f]}


def film(ident, title="Synthetic Film", year=2022):
    return {"id": ident, "title": title, "category": "movie", "year": year,
            "versions": [{"path": "fixture-" + ident, "kind": "movie", "title": title, "year": year}]}


def pick(sid, kind="show", **kw):
    return {"kind": kind, "title": "Provider Alias", "ids": {"simkl_id": sid}, **kw}


def direct(sid, kind="episode", provenance="file", **kw):
    field = "show" if kind == "episode" else "movie"
    return {"type": kind, field: {"title": "Provider Alias", "ids": {"simkl": sid}, **kw},
            "_goodmpv_match": provenance}


class DedupTests(unittest.TestCase):
    def setUp(self):
        self.group = series()
        self.ident = self.group["id"]
        self.path = self.group["eps"][0]["path"]
        self.items = {"tv": [self.group], "anime": [], "movies": []}
        self.cards = [remote(10, title="Provider Alias"), remote(11), remote(12, "movies")]

    def dedup(self, rows=None, ids=None, **kw):
        return filter_catalog_duplicates(self.cards if rows is None else rows,
                                         [self.ident] if ids is None else ids,
                                         self.items, **kw)

    def test_manual_exact_id_not_title_and_visible_only(self):
        picks = {"Synthetic Show": pick(10, catalog_kind="tv")}
        before = deepcopy(self.cards)
        self.assertEqual(self.dedup(picks=picks), self.cards[1:])
        self.assertEqual(self.cards, before)    # inputs never mutated
        self.assertEqual(self.dedup(ids=[], picks=picks), self.cards)
        self.assertEqual(self.dedup(ids=["tv:other"], picks=picks), self.cards)
        self.assertEqual(self.dedup(), self.cards)   # same display name isn't proof

    def test_legacy_manual_compatible_kind_and_remake(self):
        picks = {"Synthetic Show": pick(10)}
        rows = [remote(10, "anime"), remote(10, "tv"), remote(10, "movies")]
        # Same global ID, but legacy generic pick only proves compatible local
        # TV route absent a verified provider-kind record.
        self.assertEqual(self.dedup(rows, picks=picks), [rows[0], rows[2]])
        self.assertEqual(self.dedup(picks={"Synthetic Show": pick(999)}), self.cards)

    def test_direct_file_provenance_not_heuristic(self):
        self.assertEqual(self.dedup(matches={self.path: direct(10)}), self.cards[1:])
        self.assertEqual(self.dedup(matches={self.path: direct(10, provenance="title")}), self.cards)
        unknown = direct(10)
        del unknown["_goodmpv_match"]
        self.assertEqual(self.dedup(matches={self.path: unknown}), self.cards)
        self.assertEqual(self.dedup(matches={self.path: direct(10, provenance="manual")}), self.cards)

    def test_canonical_kind_from_exact_provider_record(self):
        rows = [remote(10, "anime"), remote(10, "tv")]
        account = {"kind": "anime", "ids": {"simkl": 10}}
        # Direct file match + same-ID verified account record resolves anime
        # even if a local folder was categorized as TV by the scanner.
        self.assertEqual(self.dedup(rows, matches={self.path: direct(10)}, account_rows=[account]), [rows[1]])
        conflicting = {"kind": "shows", "ids": {"simkl": 10}}
        self.assertEqual(self.dedup(rows, matches={self.path: direct(10)},
                                    account_rows=[account, conflicting]), rows)
        # Account title by itself, or unrelated same-name account ID, isn't evidence.
        self.assertEqual(self.dedup(rows, account_rows=[account]), rows)
        wrong_account = {"kind": "anime", "ids": {"simkl": 99}}
        self.assertEqual(self.dedup(rows, matches={self.path: direct(10)}, account_rows=[wrong_account]), [rows[0]])

    def test_two_local_movie_remakes_do_not_share_title_key_pick(self):
        first = film("movie:old", year=1997)
        later = film("movie:new", year=2022)
        self.items["movies"] = [first, later]
        rows = [remote(50, "movies", "Synthetic Film", 1997),
                remote(51, "movies", "Synthetic Film", 2022)]
        picks = {"Synthetic Film": pick(50, "movie")}
        self.assertEqual(self.dedup(rows, [first["id"], later["id"]], picks=picks), rows)
        # A direct verified file match can distinguish the exact remake.
        matches = {first["versions"][0]["path"]: direct(50, "movie", year=1997)}
        self.assertEqual(self.dedup(rows, [first["id"], later["id"]], picks=picks, matches=matches), rows[1:])
        # The row must not contradict a known movie release year.
        other_year = [remote(50, "movies", "Synthetic Film", 2022)]
        self.assertEqual(self.dedup(other_year, [first["id"]], matches=matches), other_year)

    def test_mixed_group_or_competing_provider_ids_keep_online(self):
        self.group["eps"].append({"path": "fixture-other", "show": "Synthetic Show"})
        matches = {self.path: direct(10), "fixture-other": direct(11)}
        self.assertEqual(self.dedup(matches=matches), self.cards)
        self.group["eps"][1]["show"] = "中国 Show"
        self.assertEqual(self.dedup(picks={"Synthetic Show": pick(10)}), self.cards)
        self.group["eps"].pop()
        self.assertEqual(self.dedup(matches={self.path: direct(10)},
                                    picks={"Synthetic Show": pick(11)}), self.cards)
        # Duplicate legacy lossy group identity is not authoritative either.
        self.items["tv"].append(series(self.ident, "Other Title"))
        self.assertEqual(self.dedup(matches={self.path: direct(10)}), self.cards)

    def test_malformed_conflicting_provider_id_never_hides(self):
        good = deepcopy(self.cards[0])
        bad_alias = dict(good, ids={"simkl": 10, "simkl_id": 11})
        bad_source = dict(good, source="mal")
        bool_id = dict(good, sid=True, ids={"simkl": True})
        no_ids = dict(good, ids={})
        rows = [bad_alias, no_ids, bad_source, bool_id, good]
        picks = {"Synthetic Show": pick(10)}
        self.assertEqual(self.dedup(rows, picks=picks), rows[:-1])
        wrong = {"Synthetic Show": dict(pick(10), ids={"simkl": 10, "simkl_id": 11})}
        self.assertEqual(self.dedup(picks=wrong), self.cards)
        self.assertEqual(self.dedup(picks={"Synthetic Show": pick(True)}), self.cards)

    def test_cached_rating_identity_without_new_match(self):
        verified = {self.ident: {"kind": "tv", "ids": {"simkl": 10}}}
        self.assertEqual(self.dedup(cached_local=verified), self.cards[1:])
        self.assertEqual(self.dedup(cached_local=verified, matches={self.path: direct(11)}), self.cards)
        self.assertEqual(self.dedup(cached_local={self.ident: {"kind": "anime", "ids": {"simkl": 10}}}), self.cards)

    def test_model_slot_lookup_only_visible_group_and_no_request(self):
        other = series("tv:other", "Other Local")
        self.items["tv"].append(other)
        peek = Mock(return_value={"kind": "tv", "ids": {"simkl": 10}})
        source = SimpleNamespace(peek_local=peek, for_local=Mock(side_effect=AssertionError("must not enqueue")))
        model = SimpleNamespace(_lib=SimpleNamespace(_items=self.items), _st=SimpleNamespace(get=lambda _: {}),
                                _sk=SimpleNamespace(_matches={}), _remote={}, _movies={}, _rating_sources=source)
        self.assertEqual(ShowInfo.filterCatalogDuplicates(model, self.cards, [self.ident]), self.cards[1:])
        peek.assert_called_once_with("Synthetic Show", 2022, "tv")
        source.for_local.assert_not_called()
        peek.reset_mock()
        self.assertEqual(ShowInfo.filterCatalogDuplicates(model, [], [self.ident]), [])
        peek.assert_not_called()

    def test_rating_peek_fresh_exact_scope_never_get(self):
        cid = "fixture-public-client"
        key = ("local", cid, rating_sources._title("Synthetic Show"), 2022, "tv")
        doc = {"kind": "tv", "ids": {"simkl": 10}, "ratings": {"imdb": {"rating": 8}}}
        obj = SimpleNamespace(_sk=SimpleNamespace(_cid=lambda: cid),
                              _stop=threading.Event(),
                              _cache=OrderedDict([(key, (time.monotonic()+60, doc))]),
                              _get=Mock(side_effect=AssertionError("must not enqueue")))
        peek = lambda *a: rating_sources.RatingSources.peek_local(obj, *a)
        got = peek("Synthetic Show", 2022, "tv")
        self.assertEqual(got, {"kind": "tv", "ids": {"simkl": 10}})
        got["ids"]["simkl"] = 77
        self.assertEqual(doc["ids"]["simkl"], 10)
        self.assertEqual(peek("Synthetic Show", 2021, "tv"), {})
        self.assertEqual(peek("Synthetic Show", 2022, "anime"), {})
        obj._cache[key] = (time.monotonic()-1, doc)
        self.assertEqual(peek("Synthetic Show", 2022, "tv"), {})
        obj._get.assert_not_called()

    def test_provider_match_provenance_preserves_watch_payload(self):
        raw = {"type": "episode", "show": {"title": "Synthetic Show", "ids": {"simkl": 10}},
               "episode": {"season": 1, "episode": 2}}
        obj = SimpleNamespace(_lib=SimpleNamespace(isRenamePending=lambda _: False),
                              _picked=lambda _: None, _byTitle=Mock(return_value=raw))
        matched = Simkl._identify(obj, "fixture.mkv", call=lambda *a: raw)
        self.assertEqual(matched["_goodmpv_match"], "file")
        self.assertNotIn("_goodmpv_match", raw)
        self.assertEqual(Simkl._historyBody(obj, matched), Simkl._historyBody(obj, raw))
        result = Simkl._identify(obj, "fixture.mkv", call=lambda *a: None)
        self.assertEqual(result["_goodmpv_match"], "title")
        obj._byTitle.assert_called_once_with("fixture.mkv")
        obj._picked = lambda _: dict(raw, _goodmpv_match="manual")
        result = Simkl._identify(obj, "fixture.mkv", call=Mock(side_effect=AssertionError("no provider request")))
        self.assertEqual(result["_goodmpv_match"], "manual")


if __name__ == "__main__":
    unittest.main(verbosity=2)
