"""Scoped Simkl poster identity and stale poster-worker regressions (offline)."""
from pathlib import Path
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv import library, posters, simkl


ANIME = {"kind": "anime", "id": 19980, "title": "Cowboy Bebop", "year": 1998}
LIVE = {"kind": "tv", "id": 20210, "title": "Cowboy Bebop", "year": 2021}


def card(identity=None, category="tv"):
    value = {"title": "Cowboy Bebop", "year": 0, "category": category,
             "folder": "synthetic", "eps": [{"path": "synthetic.mkv"}]}
    if identity is not None:
        value["providerIdentity"] = identity
    return value


def fake_library(folder, cards):
    f = SimpleNamespace(
        _settings=SimpleNamespace(folder=folder, get=lambda k: k == "posters"),
        _items={"tv": cards}, _meta={}, _metaDirty=False, _memo={}, _dirFiles={},
        _postersBusy=False, _posterDone=SimpleNamespace(connect=lambda _: None, emit=lambda: None),
        _metaGet=lambda _: {}, _metaSave=lambda: None, _prunePendingPosters=lambda: None,
        _soon=lambda: None, _startThumbs=Mock(), _folderArt=lambda _: "",
        _has=os.path.isfile, thumbFor=lambda _: os.path.join(folder, "missing-thumb.jpg"),
    )
    f.posterFor = lambda x: library.Library.posterFor(f, x)
    f.startPosters = lambda: library.Library.startPosters(f)
    f._onPoster = lambda: library.Library._onPoster(f)
    f.refresh = lambda: library.Library.refreshPosterIdentities(f)
    f._posterAllowed = frozenset(f.posterFor(x) for x in cards)
    return f


class IdentityPosterTests(unittest.TestCase):
    def test_identity_scoped_cache_and_art_selection_persist(self):
        with tempfile.TemporaryDirectory(prefix="goodmpv-poster-id-") as folder:
            f = fake_library(folder, [card(), card(ANIME), card(LIVE)])
            old, anime, live = [Path(f.posterFor(x)) for x in f._items["tv"]]
            self.assertEqual(len({old, anime, live}), 3)
            os.makedirs(old.parent, exist_ok=True)
            old.write_bytes(b"legacy wrong title cache")
            live.write_bytes(b"live action exact cache")
            # A corrected card is immediately blank (or its own thumbnail)
            # rather than reuse the wrong original cache or generic folder art.
            f._folderArt = lambda _: "file:///custom-poster.jpg"
            self.assertFalse(library.Library._art(f, card(ANIME)))
            anime.write_bytes(b"anime exact cache")
            self.assertTrue(library.Library._art(f, card(ANIME)).endswith(anime.name))
            self.assertTrue(library.Library._art(f, card(LIVE)).endswith(live.name))
            self.assertEqual(library.Library._art(f, card()), "file:///custom-poster.jpg")
            self.assertEqual(live.read_bytes(), b"live action exact cache")
            self.assertEqual(old.read_bytes(), b"legacy wrong title cache")
            restarted = fake_library(folder, [card(dict(ANIME, id="19980", year="1998"))])
            self.assertEqual(restarted.posterFor(restarted._items["tv"][0]), str(anime))
            self.assertTrue(library.Library._art(restarted, card(ANIME)).endswith(anime.name))

    def test_provider_identity_validation_and_no_cross_kind_fallback(self):
        fake = SimpleNamespace(_cid=lambda: "mock-client", _token=lambda: "mock-token",
                               _connected=lambda: True)
        response = {"title": "Cowboy Bebop", "ids": {"simkl": "19980"}, "year": 1998,
                    "type": "anime", "poster": "verified-1998"}
        with patch.object(simkl, "_request", return_value=response) as req:
            result = simkl.Simkl.posterUrl(fake, "tv", "Cowboy Bebop", 0, identity=ANIME)
            self.assertEqual(result, "https://simkl.in/posters/verified-1998_m.webp")
            req.assert_called_once()
            self.assertEqual(req.call_args.args[:2], ("GET", "/anime/19980"))
        for wrong in (
            dict(response, ids={"simkl": 20210}), dict(response, ids={"simkl": 19980, "simkl_id": 20210}),
            dict(response, ids={}), dict(response, year=2021), dict(response, type="show"),
        ):
            with self.subTest(wrong=wrong), patch.object(simkl, "_request", return_value=wrong) as req:
                with self.assertRaises(simkl.SimklError):
                    simkl.Simkl.posterUrl(fake, "anime", "Cowboy Bebop", 0, identity=ANIME)
                self.assertEqual(req.call_count, 1)
        with patch.object(simkl, "_request", return_value=dict(response, poster="https://evil.invalid/wrong.jpg")) as req:
            self.assertIsNone(simkl.Simkl.posterUrl(fake, "anime", "Cowboy Bebop", 0, identity=ANIME))
            self.assertEqual(req.call_count, 1)
        with patch.object(simkl, "_request") as req:
            with self.assertRaises(simkl.SimklError):
                simkl.Simkl.posterUrl(fake, "anime", "Cowboy Bebop", 0, identity=dict(ANIME, id=True))
            req.assert_not_called()

    def test_rematch_during_old_inflight_poster_request(self):
        with tempfile.TemporaryDirectory(prefix="goodmpv-poster-race-") as folder:
            f = fake_library(folder, [card()])
            old = Path(f.posterFor(card()))
            new = Path(f.posterFor(card(ANIME)))
            seen, work = [], []
            def source(kind, title, year, selected=None):
                seen.append(selected)
                if selected is None:
                    # This happens while the old title-based request is running.
                    f._items = {"anime": [card(ANIME, category="anime")]}
                    f.refresh()
                    self.assertTrue(f._postersAgain)
                    return "https://synthetic.invalid/old.jpg"
                self.assertEqual(selected, {"kind": "anime", "id": 19980, "year": 1998})
                return "https://synthetic.invalid/new.jpg"
            f.posterSource = source

            class DeferredWorker:
                def __init__(self, target, **_):
                    self.target = target
                def start(self):
                    work.append(self.target)

            image = SimpleNamespace(read=lambda: b"n" * 2100)
            with patch.object(library.threading, "Thread", DeferredWorker), patch.object(library.time, "sleep"), \
                 patch("urllib.request.urlopen", return_value=image) as opener:
                f.startPosters()
                self.assertEqual(len(work), 3)
                def run_batch():
                    batch, work[:] = list(work), []
                    for fn in batch:
                        fn()
                    self.assertFalse(f._postersBusy)
                    f._onPoster()
                run_batch()
                self.assertTrue(f._postersBusy)
                self.assertEqual(len(work), 3)
                run_batch()
                self.assertFalse(f._postersBusy)
                self.assertEqual(opener.call_count, 1)
                self.assertEqual(opener.call_args.args[0].full_url, "https://synthetic.invalid/new.jpg")
            self.assertFalse(old.exists())
            self.assertEqual(new.read_bytes(), b"n" * 2100)
            self.assertNotIn("posterMiss:" + str(old), f._meta)
            self.assertNotIn("posterRetry:" + str(old), f._meta)
            self.assertEqual(len(seen), 2)
            self.assertTrue(library.Library._art(f, card(ANIME)).endswith(new.name))

    def test_normalized_provider_identity(self):
        self.assertEqual(posters.exact_identity(ANIME), ("anime", 19980, 1998))
        self.assertEqual(posters.exact_identity(dict(ANIME, id="19980", year=None)), ("anime", 19980, 0))
        for bad in (None, [], {}, dict(ANIME, id=-1), dict(ANIME, id=True), dict(ANIME, kind="bad")):
            self.assertIsNone(posters.exact_identity(bad))


if __name__ == "__main__":
    unittest.main(verbosity=2)
