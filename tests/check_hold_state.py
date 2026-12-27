"""Offline status transition, account and exact-identity tests."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv.hold_state import HoldState
from goodmpv.simkl import Simkl
from goodmpv.mal import Mal


class Settings:
    def __init__(self, folder):
        self.folder = folder
        self.values = {"simklUser": "fixture", "malUser": "fixture-mal"}
    def get(self, key): return self.values.get(key)


class Event:
    def emit(self): pass


class Library:
    def __init__(self):
        self._byPath = {}
        self._providerScopes = {}
        self.identities = {}
    def _renameKey(self, path): return path
    def groupIdFor(self, path): return "group-" + self._providerScopes.get(path, "")
    def providerIdentity(self, p): return self.identities.get(p)
    def isRenamePending(self, p): return False
    def identityPaths(self, p):
        return tuple(q for q in self._byPath if self._providerScopes[p] == self._providerScopes[q])
    def add(self, path, scope, category="tv", kind="episode", sid=0):
        self._byPath[path] = {"path": path, "kind": kind, "category": category, "show": "Same name",
                              "title": "Same name", "year": 2000}
        self._providerScopes[path] = scope
        if sid:
            self.identities[path] = {"kind": category, "id": sid, "title": "Same name", "year": 2000}


class Provider:
    def __init__(self):
        self.rows, self.calls, self._matches, self._known = {}, [], {}, {}
        self.active = False
        self.online = True
        self.fail = False
    def property(self, name):
        return self.active if name == "active" else self.online
    def holdEntry(self, sid, kind=None):
        r = self.rows.get(sid)
        return r if r and (kind is None or r["kind"] == kind) else None
    def look(self, path, ask=False): return self._known.get(path)
    def setHoldListStatus(self, sid, *args):
        before, after, callback = args[-3:]
        self.calls.append((sid, before, after))
        if not self.fail:
            self.rows[sid] = dict(self.rows[sid], status=after)
        callback(not self.fail, "" if not self.fail else "Unconfirmed test response.")
        return True


class Tracker:
    def __init__(self, folder):
        self._st, self._lib, self._sk, self._mal = Settings(folder), Library(), Provider(), Provider()
        self.holdChanged = Event()
    def _bump(self): pass
    def _isSimklAnime(self, sid): return False


class HoldTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tr = Tracker(self.tmp.name)
        self.state = HoldState(self.tr)
        self.sk, self.mal, self.lib = self.tr._sk, self.tr._mal, self.tr._lib
        self.sk.rows[42] = {"kind": "tv", "title": "Same name", "status": "plantowatch", "count": 3}
        self.sk.rows[99] = {"kind": "anime", "title": "Same name", "status": "watching", "count": 6}
    def tearDown(self): self.tmp.cleanup()

    def test_exact_tv_and_prior_restart(self):
        self.assertTrue(self.state.toggle("", 42, "tv"))
        self.assertEqual(self.sk.rows[42]["status"], "hold")
        self.assertEqual(self.sk.rows[42]["count"], 3)
        self.assertEqual(self.sk.rows[99]["status"], "watching")
        self.state = HoldState(self.tr)
        self.assertEqual(self.state.info("", 42, "tv")["resumeStatus"], "plantowatch")
        self.assertTrue(self.state.toggle("", 42, "tv"))
        self.assertEqual(self.sk.rows[42]["status"], "plantowatch")

    def test_external_hold_and_failure(self):
        self.sk.rows[42]["status"] = "hold"
        self.assertEqual(self.state.info("", 42, "tv")["resumeStatus"], "watching")
        self.sk.fail = True
        self.assertTrue(self.state.toggle("", 42, "tv"))
        self.assertTrue(self.state.info("", 42, "tv")["held"])
        self.assertTrue(self.state.info("", 42, "tv")["error"])
        self.sk.fail = False
        self.state.toggle("", 42, "tv")
        self.assertEqual(self.sk.rows[42]["status"], "watching")

    def test_movies_never_hold(self):
        self.lib.add("film", "movie-scope", "movies", "movie")
        self.sk.rows[5] = {"kind": "movies", "status": "plantowatch", "count": 0}
        self.mal.rows[6] = {"kind": "anime", "type": "movie", "status": "watching"}
        for path, sid, kind in (("film", 0, "movies"), ("", 5, "movies"), ("", -6, "anime")):
            self.assertFalse(self.state.info(path, sid, kind)["available"])
            self.assertFalse(self.state.toggle(path, sid, kind))
        self.assertEqual(self.sk.calls + self.mal.calls, [])

    def test_completed_and_unlisted_are_local_only(self):
        self.sk.rows[42]["status"] = "completed"
        self.state.toggle("", 42, "tv")
        self.state.toggle("", 7, "anime", "Unlisted fixture", 2020)
        self.state = HoldState(self.tr)
        self.assertEqual({r["sid"] for r in self.state.localEntries()}, {42, 7})
        self.assertTrue(self.state.info("", 42, "tv")["local"])
        self.assertEqual(self.sk.calls, [])
        self.state.toggle("", 42, "tv")
        self.assertEqual(self.sk.rows[42]["status"], "completed")
        self.assertFalse(self.state.info("", 42, "tv")["held"])

    def test_unmatched_scope_and_persistence(self):
        self.lib.add("A", "folder A")
        self.lib.add("B", "folder A")
        self.lib.add("C", "folder C")
        self.state.toggle("A", 0, "tv")
        self.state = HoldState(self.tr)
        self.assertTrue(self.state.info("B", 0, "tv")["held"])
        self.assertFalse(self.state.info("C", 0, "tv")["held"])
        self.assertEqual(len(self.state.localEntries()), 1)
        self.state.toggle("B", 0, "tv")
        self.assertEqual(self.state.localEntries(), [])

    def test_path_identity_overrides_supplied_wrong_id(self):
        self.lib.add("A", "folder A", sid=42)
        self.state.toggle("A", 99, "anime")
        self.assertEqual(self.sk.calls, [(42, "plantowatch", "hold")])
        self.assertEqual(self.sk.rows[99]["status"], "watching")

    def test_mal_exact_cohort_and_prior(self):
        self.mal.active = True
        for p, scope, mid, status in (("A", "folder A", 12, "watching"),
                                     ("B", "folder A", 13, "plan_to_watch"),
                                     ("D", "folder A", 14, "completed"),
                                     ("C", "folder C", 15, "watching")):
            self.lib.add(p, scope, "anime")
            self.mal._known[p] = (mid, 1)
            self.mal.rows[mid] = {"kind": "anime", "status": status, "count": 2}
        self.assertTrue(self.state.toggle("A", 42, "tv"))
        self.assertEqual(self.mal.calls, [(12, "watching", "on_hold"), (13, "plan_to_watch", "on_hold")])
        self.assertEqual(self.mal.rows[14]["status"], "completed")
        self.assertEqual(self.mal.rows[15]["status"], "watching")
        self.state.toggle("B", 0, "anime")
        self.assertEqual(self.mal.rows[12]["status"], "watching")
        self.assertEqual(self.mal.rows[13]["status"], "plan_to_watch")
        self.assertEqual(self.sk.calls, [])

    def test_profile_overlay_survives_enrollment(self):
        self.tr._st.values["simklUser"] = ""
        self.state.toggle("", 42, "tv", "Fixture title", 2000)
        self.tr._st.values["simklUser"] = "fixture"
        self.sk.rows[42]["status"] = "watching"
        self.assertTrue(self.state.info("", 42, "tv")["held"])
        self.assertTrue(self.state.info("", 42, "tv")["local"])
        self.state.toggle("", 42, "tv")
        self.assertEqual(self.sk.calls, [])
        self.assertFalse(self.state.info("", 42, "tv")["held"])

    def test_replaced_unmatched_anchor_does_not_inherit(self):
        p = str(Path(self.tmp.name) / "episode.mkv")
        Path(p).write_bytes(b"first")
        self.lib.add(p, "physical-scope")
        self.state.toggle(p, 0, "tv")
        self.assertTrue(self.state.info(p, 0, "tv")["held"])
        Path(p).write_bytes(b"replacement fixture differs")
        self.assertFalse(self.state.info(p, 0, "tv")["held"])
        self.assertEqual(self.state.localEntries(), [])

    def test_account_isolation_and_offline_native(self):
        self.sk.rows[42]["status"] = "completed"
        self.state.toggle("", 42, "tv")
        self.tr._st.values["simklUser"] = "different"
        self.assertFalse(self.state.info("", 42, "tv")["held"])
        self.assertEqual(self.state.localEntries(), [])
        self.sk.rows[42]["status"] = "watching"
        self.sk.online = False
        self.assertFalse(self.state.info("", 42, "tv")["available"])
        self.assertFalse(self.state.toggle("", 42, "tv"))
        self.assertEqual(self.sk.calls, [])


class NativeFake:
    def __init__(self, folder, mal=False):
        self._holdActionBusy = False
        self._holdEpoch = self._gen = self._acct = self._syncAt = 0
        self._flushing, self._queue = False, []
        self.remote = [{"ids": {"simkl": 42}, "kind": "shows", "status": "watching", "count": 9}]
        self._entries = {42: {"mal": 42, "status": "watching", "count": 9, "type": "tv"}}
        self._cred = ("fixture-token", "", 0)
        self._seen = "old"
        self.listPath = os.path.join(folder, "fixture-list.json")
        self.changed = Event()
        self.mal = mal
    def _connected(self): return True
    def _active(self): return True
    def _signedIn(self): return True
    def _cid(self): return "fixture-client"
    def _user(self): return "fixture-user"
    def _readIdentity(self): return self._cid(), self._user(), "fixture-token"
    def _bg(self, work, done):
        try: res = work()
        except Exception as e: res = e
        done(res)
    def _saveList(self): pass
    def _overlay(self): pass
    def holdKind(self, kind): return Simkl.holdKind(kind)
    def holdEntry(self, sid, kind=None):
        return Mal.holdEntry(self, sid) if self.mal else Simkl.holdEntry(self, sid, kind)


class WireTests(unittest.TestCase):
    def test_simkl_confirmation_and_reject_mismatch(self):
        with tempfile.TemporaryDirectory() as folder:
            obj, results = NativeFake(folder), []
            cb = lambda *a: results.append(a)
            with patch("goodmpv.simkl._request", return_value={"added": {"shows": [{"ids": {"simkl": 99}, "to": "hold"}]}}) as req:
                self.assertTrue(Simkl.setHoldListStatus(obj, 42, "tv", "watching", "hold", cb))
                self.assertFalse(results[-1][0])
                self.assertEqual(obj.remote[0]["status"], "watching")
            with patch("goodmpv.simkl._request", return_value={"added": {"shows": [{"ids": {"simkl": 42}, "to": "hold"}]}}) as req:
                self.assertTrue(Simkl.setHoldListStatus(obj, 42, "tv", "watching", "hold", cb))
                self.assertTrue(results[-1][0])
                self.assertEqual(req.call_args.args[0:2], ("POST", "/sync/add-to-list"))
                self.assertEqual(req.call_args.args[4], {"shows": [{"ids": {"simkl": 42}, "to": "hold"}]})
                self.assertEqual(obj.remote[0]["count"], 9)

    def test_mal_only_status_and_progress_check(self):
        with tempfile.TemporaryDirectory() as folder:
            obj, results = NativeFake(folder, mal=True), []
            cb = lambda *a: results.append(a)
            with patch("goodmpv.mal._http", return_value={"status": "on_hold", "num_episodes_watched": 8}):
                self.assertTrue(Mal.setHoldListStatus(obj, 42, "watching", "on_hold", cb))
                self.assertFalse(results[-1][0])
            with patch("goodmpv.mal._http", return_value={"status": "on_hold", "num_episodes_watched": 9}) as req:
                self.assertTrue(Mal.setHoldListStatus(obj, 42, "watching", "on_hold", cb))
                self.assertTrue(results[-1][0])
                self.assertEqual(req.call_args.args[3], {"status": "on_hold"})
                self.assertEqual(obj._entries[42]["count"], 9)


if __name__ == "__main__":
    unittest.main(verbosity=2)
