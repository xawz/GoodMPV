"""Offline provider-entry checks. No profile, files, credentials or network."""
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv.rename_guard import rename_pending, rename_unclassified
from goodmpv.simkl import Simkl, SimklError
from goodmpv.mal import Mal
from goodmpv.tracker import Tracker
from goodmpv.showinfo import ShowInfo
from goodmpv.subtitles import Subtitles
from goodmpv.subavailability import ArabicSubtitleStatus


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.pending = r"X:\Library\Episodes\01.mkv"
        self.standalone = r"X:\Library\Movies\1917.mkv"
        self.paths = {self.pending}
        self.lib = SimpleNamespace(isRenamePending=lambda p: p in self.paths,
                                   _scanned=True, root=lambda: r"X:\Library")
        self.network = Mock(side_effect=AssertionError("unresolved identity reached provider"))

    def test_exact_path_not_global_title_rejection(self):
        self.assertTrue(rename_pending(self.lib, self.pending))
        self.assertFalse(rename_pending(self.lib, self.standalone))
        self.lib._scanned = False
        self.assertTrue(rename_unclassified(self.lib, self.pending))
        self.assertFalse(rename_unclassified(self.lib, r"X:\Elsewhere\01.mkv"))
        self.assertFalse(rename_unclassified(self.lib, self.standalone))
        self.assertFalse(rename_unclassified(self.lib, r"X:\Library\Movies\A.mkv"))
        self.lib._scanned = True
        self.assertFalse(rename_unclassified(self.lib, self.pending))
        self.assertFalse(rename_pending(self.lib, r"X:\Library\Movies\21.mkv"))

    def test_expanded_placeholders_defer_only_before_classification(self):
        """Startup queue planning uses the same pure recognition as preview."""
        shapes = ("(1).mkv", "(01).mkv", "A (1).mkv", "A01.mkv",
                  "E01.mkv", "Ep 01.mkv", "Episode 1.mkv", "S1 (23).mkv")
        for name in shapes:
            with self.subTest(filename=name):
                path = str(Path(r"X:\Library\Episodes") / name)
                self.lib._scanned = False
                self.assertTrue(rename_unclassified(self.lib, path))
                self.assertFalse(rename_unclassified(self.lib, str(Path(r"X:\Elsewhere") / name)))
                self.lib._scanned = True
                self.assertFalse(rename_unclassified(self.lib, path))
                self.assertFalse(rename_pending(self.lib, path))

    def test_expanded_pending_paths_are_guarded_by_identity_not_pattern(self):
        """All provider guards trust the Library's decision including retired paths."""
        for name in ("(1).mkv", "(01).mkv", "A (1).mkv", "A01.mkv",
                     "E01.mkv", "Ep 01.mkv", "Episode 1.mkv", "A.mkv"):
            with self.subTest(filename=name):
                path = str(Path(r"X:\Library\Episodes") / name)
                self.paths.add(path)
                sim = SimpleNamespace(_lib=self.lib, _connected=lambda: True,
                                      _matches={path: {"movie": {"title": "bogus"}}})
                self.assertEqual(Simkl.matchFor(sim, path), "")
                with self.assertRaises(SimklError):
                    Simkl._identify(sim, path, self.network)
                mal = SimpleNamespace(_lib=self.lib, _active=lambda: True, _known={path: (8, 1)})
                self.assertIsNone(Mal.look(mal, path))
                tr = SimpleNamespace(_lib=self.lib, _sk=self.network, _mal=self.network)
                self.assertFalse(Tracker.tracks(tr, path))
                self.assertEqual(Tracker.matchFor(tr, path), "")
                sub = SimpleNamespace(_lib=self.lib, _key=self.network, _set=Mock())
                Subtitles.fetch(sub, path)
                sub._set.assert_called_once()
                info = SimpleNamespace(_lib=self.lib, clearRatingLinks=Mock())
                self.assertEqual(ShowInfo.forShow(info, name, "movie", path)["chips"], [])
                ar = SimpleNamespace(_library=self.lib)
                self.assertIsNone(ArabicSubtitleStatus._target(ar, path, {}))
                self.paths.remove(path)
                self.assertFalse(rename_pending(self.lib, path))
        self.network.assert_not_called()

    def test_simkl_direct_match_ignores_stale_and_preserves_other(self):
        sim = SimpleNamespace(_lib=self.lib, _connected=lambda: True,
                              _matches={self.pending: {"movie": {"title": "bogus"}},
                                        self.standalone: {"movie": {"title": "1917"}}},
                              _asked={self.pending}, _refreshCur=Mock())
        self.assertEqual(Simkl.matchFor(sim, self.pending), "")
        self.assertEqual(Simkl.matchFor(sim, self.standalone), "1917")
        with self.assertRaises(SimklError):
            Simkl._identify(sim, self.pending, self.network)
        self.assertIsNone(Simkl._byTitle(sim, self.pending))
        Simkl._libraryChanged(sim)
        self.assertNotIn(self.pending, sim._matches)
        self.assertNotIn(self.pending, sim._asked)
        self.assertIn(self.standalone, sim._matches)
        self.network.assert_not_called()

    def test_simkl_late_lookup_discarded(self):
        path = self.pending
        self.paths.clear()
        sim = SimpleNamespace(_lib=self.lib, _connected=lambda: True,
                              _matches={}, _asked=set(), _picked=lambda p: None,
                              _bg=Mock(), _refreshCur=Mock(), _cid=lambda: "fixture-client",
                              _token=lambda: "fixture-token", _matchRetry={})
        sim._canIdentify = lambda p: Simkl._canIdentify(sim, p)
        self.assertEqual(Simkl.matchFor(sim, path), "")
        self.paths.add(path)
        _, callback = sim._bg.call_args.args
        callback({"movie": {"title": "Bogus"}})
        self.assertNotIn(path, sim._matches)

    def test_mal_direct_match_ignores_stale_and_keeps_standalone(self):
        mal = SimpleNamespace(_lib=self.lib, _active=lambda: True,
                              _known={self.pending: (7, 1), self.standalone: (8, 1)})
        self.assertIsNone(Mal.look(mal, self.pending))
        self.assertEqual(Mal.look(mal, self.standalone), (8, 1))
        self.assertIsNone(Mal.baseFor(mal, "01", self.pending, True))
        Mal.send(mal, "watched", self.pending)
        Mal.pick(mal, self.pending, "Bogus", 7)

    def test_tracker_pending_pauses_remote_not_local_history(self):
        tr = SimpleNamespace(_lib=self.lib, _sk=self.network, _mal=self.network,
                             _cur=self.pending, _owned=None, _bump=Mock())
        self.assertFalse(Tracker.ownsMal(tr, self.pending))
        self.assertFalse(Tracker.tracks(tr, self.pending))
        self.assertEqual(Tracker.matchFor(tr, self.pending), "")
        self.assertEqual(Tracker._curStateP(tr), "off")
        Tracker.markWatched(tr, self.pending)
        Tracker._route(tr)
        tr._sk.watch.assert_called_once_with("")

    def test_subsource_and_rating_entries_no_fallback(self):
        player = SimpleNamespace(property=lambda name: self.pending)
        sub = SimpleNamespace(_lib=self.lib, _player=player, _emit=Mock(), _set=Mock(),
                              _key=self.network)
        Subtitles.fetch(sub, self.pending)
        Subtitles.searchNow(sub)
        self.assertEqual(sub._resState, "error")
        self.assertEqual(sub._results, [])
        Subtitles.pick(sub, 0)
        self.network.assert_not_called()
        info = SimpleNamespace(_lib=self.lib, clearRatingLinks=Mock())
        self.assertEqual(ShowInfo.forShow(info, "01", "movie", self.pending)["chips"], [])
        self.assertEqual(ShowInfo._idFor(info, "01", self.pending), None)
        ar = SimpleNamespace(_library=self.lib)
        self.assertIsNone(ArabicSubtitleStatus._target(ar, self.pending, {}))


if __name__ == "__main__":
    unittest.main(verbosity=2)
