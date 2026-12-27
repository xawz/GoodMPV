"""Offline exact-picker tests: synthetic provider IDs only, no account files."""
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv import simkl as service
from goodmpv.simkl import Simkl, SimklError
from goodmpv.tracker import Tracker

TV, ANIME = 2021001, 1998001
TITLE = "Cowboy Bebop"
P1 = r"X:\Fixture\Bebop\E01.mkv"
P2 = r"X:\Fixture\Bebop\E02.mkv"
OTHER = r"X:\Fixture\Other\E01.mkv"


def catalog(kind, sid, year):
    return {"title": TITLE, "endpoint_type": kind, "year": year,
            "ids": {"simkl": sid, "simkl_id": str(sid)}}


class Library:
    def __init__(self):
        self.picks = {}
        self._byPath = {p: {"kind": "episode", "show": TITLE, "category": "tv",
                            "season": 1, "episode": n}
                        for p, n in ((P1, 1), (P2, 2), (OTHER, 1))}
        self.sets = []
        self.applyRemote = Mock(side_effect=AssertionError("must not apply stale history"))
        self.isWatched = lambda p: True

    def isRenamePending(self, path):
        return False

    def item(self, path):
        return self._byPath[path]

    def describe(self, path):
        return {"category": self._byPath[path]["category"], "title": TITLE}

    def providerIdentity(self, path):
        return self.picks.get(path)

    def legacyProviderPick(self, path, picks):
        return picks.get(TITLE) if path in (P1, P2) else None

    def setProviderIdentity(self, path, kind, sid, title, year):
        self.sets.append((path, kind, sid, title, year))
        paths = (P1, P2) if path in (P1, P2) else (OTHER,)
        for p in paths:
            self.picks[p] = dict(kind=kind, id=sid, title=title, year=year)
            self._byPath[p]["category"] = kind
        return paths


class SimklFixture:
    find = Simkl.find
    matchFor = Simkl.matchFor
    _canIdentify = Simkl._canIdentify
    _matchFailed = Simkl._matchFailed
    choose = Simkl.choose
    _picked = Simkl._picked
    _restoreLegacyIdentities = Simkl._restoreLegacyIdentities

    def __init__(self):
        self._lib = Library()
        self.settings = {}
        self._st = SimpleNamespace(get=self.settings.get)
        self._matches = {}
        self._asked = set()
        from collections import OrderedDict
        self._matchRetry = OrderedDict()
        self.remote = None
        self._refreshCur = Mock()
        self._bg = Mock()
        self._connected = lambda: True
        self._cid = lambda: "synthetic-client"
        self._token = lambda: "synthetic-token"
        self.markWatched = Mock(side_effect=AssertionError("selection must not write history"))


class ManualMatchTests(unittest.TestCase):
    def test_catalog_same_title_keeps_both_exact_kinds_years(self):
        sk = SimklFixture()
        with patch.object(service, "_request", return_value=[
                catalog("tv", TV, 2021), catalog("anime", ANIME, 1998),
                catalog("movies", 201001, 2010)]) as request:
            rows = sk.find(TITLE, "tv")
            self.assertEqual([(x["catalog_kind"], x["sid"], x["release_year"]) for x in rows],
                             [("tv", TV, 2021), ("anime", ANIME, 1998)])
            request.assert_called_once()
            self.assertEqual(request.call_args.args[1], "/search/all")
            self.assertEqual(request.call_args.args[3], "")
            self.assertIn("Anime", rows[1]["year"])

    def test_only_selected_local_cohort_changes_and_no_history_write(self):
        sk = SimklFixture()
        old = {"type": "episode", "show": {"title": TITLE, "ids": {"simkl": TV}}}
        sk._matches = dict.fromkeys((P1, P2, OTHER), old)
        sk._asked = {P1, P2, OTHER}
        row = dict(title=TITLE, catalog_kind="anime", release_year=1998,
                   sid=ANIME, ids={"simkl": str(ANIME), "simkl_id": ANIME})
        self.assertTrue(sk.choose(P1, row))
        self.assertEqual(sk._lib.sets, [(P1, "anime", ANIME, TITLE, 1998)])
        self.assertEqual(sk._matches[P1]["show"]["ids"]["simkl"], ANIME)
        self.assertEqual(sk._matches[P2]["show"]["ids"]["simkl"], ANIME)
        self.assertIs(sk._matches[OTHER], old)
        self.assertEqual(sk._asked, {OTHER})
        self.assertEqual(sk.matchFor(P1), TITLE + " (1998)")
        self.assertFalse(sk.choose(P1, dict(row, ids={"simkl": ANIME, "simkl_id": TV})))
        self.assertEqual(len(sk._lib.sets), 1)
        sk.markWatched.assert_not_called()

    def test_stale_auto_result_cannot_replace_manual_match(self):
        sk = SimklFixture()
        self.assertEqual(sk.matchFor(P1), "")
        _, callback = sk._bg.call_args.args
        self.assertTrue(sk.choose(P1, dict(title=TITLE, catalog_kind="anime", release_year=1998,
                                          sid=ANIME, ids={"simkl": ANIME})))
        callback({"type": "episode", "show": {"title": TITLE, "year": 2021,
                                                    "ids": {"simkl": TV}}})
        self.assertEqual(sk._matches[P1]["show"]["ids"]["simkl"], ANIME)
        sk._lib.applyRemote.assert_not_called()

    def test_untyped_legacy_promotes_only_exact_verified_remote_id(self):
        sk = SimklFixture()
        sk.settings["simklPicks"] = {TITLE: {"kind": "show", "title": TITLE, "ids": {"simkl": ANIME}}}
        sk.remote = [dict(kind="tv", title=TITLE, year=2021, ids={"simkl": TV})]
        sk._restoreLegacyIdentities()
        self.assertFalse(sk._lib.sets)
        sk.remote.append(dict(kind="anime", title=TITLE, year=1998, ids={"simkl": ANIME}))
        sk._restoreLegacyIdentities()
        self.assertEqual(sk._lib.sets, [(P1, "anime", ANIME, TITLE, 1998)])

    def test_tracker_searches_simkl_even_when_mal_owns_and_stale_context_ignored(self):
        sk_result = {"title": TITLE, "catalog_kind": "anime", "release_year": 1998, "sid": ANIME}
        sk = SimpleNamespace(property=lambda k: True, find=Mock(return_value=[sk_result]), choose=Mock(return_value=True))
        mal = SimpleNamespace(property=lambda k: True, pick=Mock())
        tr = SimpleNamespace(_lib=Library(), _sk=sk, _mal=mal, _ctx=P1, _cur=OTHER,
                             _ask=0, _bump=Mock(), _bg=Mock(), ownsMal=lambda p: True,
                             _route=Mock())
        with patch("goodmpv.tracker.Matcher.search", return_value=[]):
            Tracker.search(tr, TITLE)
            work1, cb1 = tr._bg.call_args.args
            answer1 = work1()
            self.assertEqual(answer1[0]["sid"], ANIME)
            Tracker.search(tr, "Second query")
            work2, cb2 = tr._bg.call_args.args
            cb1(answer1)
            self.assertTrue(tr._searching)
            cb2(work2())
            self.assertEqual(tr._results[0]["sid"], ANIME)
            self.assertTrue(Tracker.pick(tr, 0))
            sk.choose.assert_called_once_with(P1, dict(sk_result, mal=0))
            mal.pick.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
