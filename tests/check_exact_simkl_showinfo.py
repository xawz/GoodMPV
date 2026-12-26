"""Exact Simkl selected show detail and same-title navigation tests (mock only)."""
from pathlib import Path
import sys
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv import showinfo
from goodmpv.search_identity import filter_catalog_duplicates
from goodmpv.showinfo import ShowInfo


ANIME = {"kind": "anime", "id": 37089, "title": "Cowboy Bebop", "year": 1998}
LIVE = {"kind": "tv", "id": 20210, "title": "Cowboy Bebop", "year": 2021}


def doc(*, sid=37089, kind="tv", inner="anime", year=1998):
    # Legacy persisted endpoint marker was tv; the exact provider returned anime.
    return {"at": time.time(), "kind": kind, "show": {
        "title": "Cowboy Bebop", "type": inner, "ids": {"simkl": sid}, "year": year,
        "status": "ended", "poster": "mock-pic"
    }, "eps": [{"season": 1, "episode": 1}]}


def group(identity, ident):
    return {"id": ident, "title": identity["title"], "category": identity["kind"],
            "year": identity["year"], "providerIdentity": identity,
            "eps": [{"path": ident + ".mkv", "show": identity["title"], "kind": "episode", "year": identity["year"]}]}


def remote(identity):
    return {"source": "simkl", "sid": identity["id"], "title": identity["title"],
            "kind": identity["kind"], "year": identity["year"], "ids": {"simkl": identity["id"]}}


class ExactShowInfoTests(unittest.TestCase):
    def test_verified_inner_type_normalizes_old_outer_marker(self):
        d = doc()
        accepted = showinfo._verified_selected_doc(d, 37089, "anime", 1998)
        self.assertEqual(accepted["kind"], "anime")
        self.assertEqual(d["kind"], "tv")     # no cache mutation
        for bad in (doc(sid=20210), doc(inner="show"), doc(year=2021), doc(inner=None)):
            self.assertIsNone(showinfo._verified_selected_doc(bad, 37089, "anime", 1998))
        m = SimpleNamespace(_load=Mock(return_value=d), _skOn=lambda: True, _fetch=Mock())
        self.assertEqual(ShowInfo._selected_doc(m, ANIME)["kind"], "anime")
        m._fetch.assert_not_called()
        m._load.return_value = doc(sid=20210)
        self.assertIsNone(ShowInfo._selected_doc(m, ANIME))
        m._fetch.assert_called_once_with(37089, "anime", strict=True, year=1998)

    def test_exact_metadata_even_when_mal_owns_local_playback(self):
        d = doc(kind="anime")
        model = SimpleNamespace(
            clearRatingLinks=Mock(), _lib=SimpleNamespace(providerIdentity=lambda _: ANIME),
            _tr=SimpleNamespace(ownsMal=lambda _: True), _selected_doc=Mock(return_value=d),
            _local_rating=Mock(), _malShow=Mock(), _idFor=Mock(), _remap=Mock(return_value={}),
            _build=Mock(return_value={"ok": True, "sid": ANIME["id"]}))
        result = ShowInfo.forShow(model, "Cowboy Bebop", "tv", "fixture.mkv")
        self.assertEqual(result["sid"], ANIME["id"])
        self.assertFalse(result["remoteWatchEnabled"])
        model._selected_doc.assert_called_once_with(ANIME)
        model._build.assert_called_once_with(37089, d, True, {}, mine={})
        model._local_rating.assert_not_called()
        model._malShow.assert_not_called()
        model._idFor.assert_not_called()
        model._selected_doc.return_value = None
        self.assertEqual(ShowInfo.forShow(model, "Cowboy Bebop", "tv", "fixture.mkv"), {"loading": True})
        model._local_rating.assert_not_called()

    def test_exact_show_route_and_localfor_do_not_alias_other_remake(self):
        a, b = group(ANIME, "anime:bebop:simkl:37089"), group(LIVE, "tv:bebop:simkl:20210")
        data = SimpleNamespace(_items={"anime": [a], "tv": [b], "movies": []})
        m = SimpleNamespace(_lib=data, _remote={37089: remote(ANIME), 20210: remote(LIVE)}, _movies={},
                            _malOn=lambda: False, _sk=SimpleNamespace(_matches={}))
        self.assertEqual(ShowInfo.localFor(m, 37089, "Cowboy Bebop"), a["id"])
        self.assertEqual(ShowInfo.localFor(m, 20210, "Cowboy Bebop"), b["id"])
        data._items["tv"] = []
        self.assertEqual(ShowInfo.localFor(m, 20210, "Cowboy Bebop"), "")
        self.assertEqual(ShowInfo.libraryId(m, "Cowboy Bebop"), "")
        cards = [remote(ANIME), remote(LIVE)]
        legacy = {"Cowboy Bebop": {"kind": "show", "catalog_kind": "tv", "ids": {"simkl": 20210}}}
        self.assertEqual(filter_catalog_duplicates(cards, [a["id"]], data._items, picks=legacy), [cards[1]])

    def test_stale_remap_uses_only_selected_id(self):
        lib = SimpleNamespace(providerIdentity=lambda _: ANIME, item=lambda _: {"season": 3})
        fake = SimpleNamespace(_lib=lib, _sk=SimpleNamespace(_matches={
            "fixture.mkv": {"show": {"ids": {"simkl": 20210}}, "episode": {"season": 2}}
        }))
        self.assertEqual(ShowInfo._remap(fake, "fixture.mkv", doc()), {1: 3})
        fake._sk._matches["fixture.mkv"]["show"]["ids"]["simkl"] = 37089
        self.assertEqual(ShowInfo._remap(fake, "fixture.mkv", doc()), {2: 3})


if __name__ == "__main__":
    unittest.main(verbosity=2)
