"""Plan to Watch status-only safety tests, using only private temp fixtures."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from check_hold_state import Tracker, Provider, NativeFake
from goodmpv.hold_state import HoldState
from goodmpv.plan_state import PlanState
from goodmpv.simkl import Simkl
from goodmpv.mal import Mal


class FakeProvider(Provider):
    def __init__(self):
        super().__init__()
        self._queue = []
        self._flushing = False
        self._holdActionBusy = False
        self._syncAt = self._at = 100
        self.defer = False
        self.finish = None
    def _cid(self): return "fixture-client"
    def _token(self): return "fixture-token"
    @property
    def remote(self):
        return [dict(r, ids={"simkl": i}) for i, r in self.rows.items()]
    def setPlanListStatus(self, sid, *args, verified_add=False):
        before, cb = args[-2:]
        self.calls.append((sid, before, verified_add))
        def done():
            if not self.fail and sid in self.rows:
                self.rows[sid] = dict(self.rows[sid], status="plan_to_watch" if len(args) == 2 else "plantowatch")
            cb(not self.fail, "" if not self.fail else "Rejected test status.")
        self.finish = done
        if not self.defer: done()
        return True


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tr = Tracker(self.tmp.name)
        self.sk, self.mal = self.tr._sk, self.tr._mal = FakeProvider(), FakeProvider()
        self.tr._hold = HoldState(self.tr)
        self.plan = PlanState(self.tr)
        self.lib = self.tr._lib
        self.sk.rows[42] = {"kind": "tv", "status": "watching", "title": "Same", "count": 3, "watched": [[1,1],[1,2],[1,3]]}
        self.sk.rows[99] = {"kind": "tv", "status": "watching", "title": "Same", "count": 2}
    def tearDown(self): self.tmp.cleanup()

    def test_exact_local_override_and_idempotent(self):
        self.lib.add("A", "scope", sid=42)
        self.assertTrue(self.plan.set("A", 99, "anime"))
        self.assertEqual(self.sk.rows[42]["status"], "plantowatch")
        self.assertEqual(self.sk.rows[42]["count"], 3)
        self.assertEqual(self.sk.rows[42]["watched"], [[1,1],[1,2],[1,3]])
        self.assertEqual(self.sk.rows[99]["status"], "watching")
        self.assertFalse(self.plan.set("A", 0, "tv"))
        self.assertEqual(len(self.sk.calls), 1)

    def test_drop_and_hold_then_plan_clear_prior(self):
        self.sk.rows[42]["status"] = "hold"
        account = self.tr._hold._account("simkl")
        key = f"simkl:{account}:tv:42"
        self.tr._hold.records[key] = {"mode":"native_prior","priorStatus":"watching"}
        self.assertTrue(self.plan.set("",42,"tv"))
        self.assertNotIn(key, self.tr._hold.records)
        self.sk.rows[42]["status"] = "dropped"
        self.assertTrue(self.plan.set("",42,"tv"))
        self.assertEqual(self.sk.rows[42]["status"], "plantowatch")

    def test_local_overlay_cleared_only_after_confirmation(self):
        account = self.tr._hold._account("simkl")
        key = f"simkl:{account}:tv:42"
        unrelated = f"simkl:{account}:tv:99"
        self.tr._hold.records = {key:{"mode":"local"}, unrelated:{"mode":"local"}}
        self.sk.fail = True
        self.assertTrue(self.plan.set("",42,"tv"))
        self.assertIn(key, self.tr._hold.records)
        self.assertEqual(self.sk.rows[42]["status"], "watching")
        self.assertTrue(self.plan.info("",42,"tv")["error"])
        self.sk.fail = False
        self.assertTrue(self.plan.set("",42,"tv"))
        self.assertNotIn(key, self.tr._hold.records)
        self.assertIn(unrelated, self.tr._hold.records)

    def test_waiting_does_not_invent_row_or_repeat(self):
        self.plan.catalog = lambda sid, kind: {"kind":kind, "show":{"title":"Exact","ids":{"simkl":sid}}} if sid==7 else None
        self.assertTrue(self.plan.set("",7,"anime"))
        self.assertTrue(self.plan.info("",7,"anime")["waiting"])
        self.assertNotIn(7,self.sk.rows)
        self.assertFalse(self.plan.set("",7,"anime"))
        self.sk.rows[7] = {"kind":"anime","status":"plantowatch","count":8}
        self.assertTrue(self.plan.info("",7,"anime")["planned"])
        self.assertEqual(self.sk.rows[7]["count"],8)

    def test_missing_after_newer_snapshot_is_honest(self):
        self.plan.catalog = lambda *a: {"kind":"tv","show":{"title":"Exact"}}
        self.assertTrue(self.plan.set("",7,"tv"))
        self.sk._syncAt += 1
        info = self.plan.info("",7,"tv")
        self.assertFalse(info["waiting"])
        self.assertTrue(info["error"])
        self.assertEqual(len(self.sk.calls),1)

    def test_completed_movie_and_uncertain_matching_blocked(self):
        self.sk.rows[42]["status"] = "completed"
        self.assertFalse(self.plan.set("",42,"tv"))
        self.sk.rows[6] = {"kind":"movies","status":"completed"}
        self.assertFalse(self.plan.set("",6,"movies"))
        self.sk.rows[6] = {"kind":"movies","status":"dropped","lastAt":"2019-01-01"}
        self.assertFalse(self.plan.set("",6,"movies"))
        self.lib.add("B", "scope B")
        self.sk._matches["B"] = {"_goodmpv_match":"title","show":{"ids":{"simkl":99}}}
        self.assertFalse(self.plan.set("B",99,"tv"))
        self.assertEqual(self.sk.calls,[])

    def test_supported_unwatched_movie(self):
        self.sk.rows[6] = {"kind":"movies","status":"dropped","count":0}
        self.assertTrue(self.plan.set("",6,"movies"))
        self.assertTrue(self.plan.info("",6,"movies")["planned"])

    def test_mal_ownership_and_selected_exact_season(self):
        self.mal.active = True
        for p,m in (("A",12),("B",13)):
            self.lib.add(p,"scope","anime")
            self.mal._known[p] = (m,2)
            self.mal.rows[m] = {"status":"watching","kind":"anime","count":2}
        self.assertTrue(self.plan.set("B",42,"tv"))
        self.assertEqual(self.mal.rows[13]["status"],"plan_to_watch")
        self.assertEqual(self.mal.rows[12]["status"],"watching")
        self.assertEqual(self.sk.calls,[])

    def test_mal_catalog_uses_exact_link_not_name(self):
        self.mal.active=True
        self.mal.rows[12]={"status":"watching","kind":"anime","count":2}
        self.plan.catalog=lambda sid, kind: {"show":{"ids":{"mal":12}}} if sid==50 else None
        self.assertTrue(self.plan.set("",50,"anime"))
        self.assertTrue(self.plan.info("",50,"anime")["planned"])
        self.assertFalse(self.plan.set("",51,"anime"))
        self.assertEqual(self.sk.calls,[])

    def test_offline_pending_queue_quota_and_duplicate(self):
        self.sk.online=False
        self.assertFalse(self.plan.set("",42,"tv"))
        self.sk.online=True
        self.sk._queue=[{"op":"watched"}]
        self.assertFalse(self.plan.set("",42,"tv"))
        self.sk._queue=[]
        with patch("goodmpv.plan_state.budget.blocked", return_value=(100,"user_limit_exceeded")):
            self.assertFalse(self.plan.set("",42,"tv"))
        self.sk.defer=True
        self.assertTrue(self.plan.set("",42,"tv"))
        self.assertTrue(self.plan.info("",42,"tv")["busy"])
        self.assertFalse(self.plan.set("",42,"tv"))
        self.sk.finish()
        self.assertTrue(self.plan.info("",42,"tv")["planned"])
        self.assertEqual(len(self.sk.calls),1)


class WireFake(NativeFake):
    def __init__(self, folder, mal=False):
        super().__init__(folder,mal)
        self._at = 100
    def _token(self): return "fixture-token"
    def pullWatched(self): pass
    def pull(self): pass


class WireTests(unittest.TestCase):
    def test_simkl_only_exact_status_payload_and_progress(self):
        with tempfile.TemporaryDirectory() as folder:
            obj, out = WireFake(folder), []
            obj.remote[0]["watched"]=[[1,1],[1,2]]
            with patch("goodmpv.simkl._request", return_value={"added":{"shows":[{"ids":{"simkl":42},"type":"show","to":"plantowatch"}]},"not_found":{"shows":[]}}) as req:
                self.assertTrue(Simkl.setPlanListStatus(obj,42,"tv","watching",lambda *a:out.append(a)))
                self.assertEqual(req.call_args.args[:2],("POST","/sync/add-to-list"))
                self.assertEqual(req.call_args.args[4],{"shows":[{"ids":{"simkl":42},"to":"plantowatch"}]})
                self.assertTrue(out[-1][0])
                self.assertEqual(obj.remote[0]["count"],9)
                self.assertEqual(obj.remote[0]["watched"],[[1,1],[1,2]])

    def test_simkl_partial_failure_wrong_id_status_and_type(self):
        with tempfile.TemporaryDirectory() as folder:
            for item in ({"ids":{"simkl":99},"to":"plantowatch"},
                         {"ids":{"simkl":42},"to":"watching"},
                         {"ids":{"simkl":42},"to":"plantowatch","anime_type":"tv"}):
                obj, out = WireFake(folder), []
                with patch("goodmpv.simkl._request",return_value={"added":{"shows":[item]}}):
                    self.assertTrue(Simkl.setPlanListStatus(obj,42,"tv","watching",lambda *a:out.append(a)))
                    self.assertFalse(out[-1][0])
                    self.assertEqual(obj.remote[0]["status"],"watching")
            obj,out=WireFake(folder),[]
            with patch("goodmpv.simkl._request",return_value={"added":{"shows":[{"ids":{"simkl":42},"to":"plantowatch"}]},"not_found":{"shows":[{"ids":{"simkl":42}}]}}):
                self.assertTrue(Simkl.setPlanListStatus(obj,42,"tv","watching",lambda *a:out.append(a)))
                self.assertFalse(out[-1][0])

    def test_simkl_movie_envelope_and_new_ack_no_fabricated_row(self):
        with tempfile.TemporaryDirectory() as folder:
            obj,out=WireFake(folder),[]
            obj.remote=[]
            with patch("goodmpv.simkl.QTimer.singleShot") as timer, patch("goodmpv.simkl._request",return_value={"added":{"movies":[{"ids":{"simkl":42},"to":"plantowatch","type":"movie"}]}}) as req:
                self.assertTrue(Simkl.setPlanListStatus(obj,42,"movies","",lambda *a:out.append(a),verified_add=True))
                self.assertTrue(out[-1][0])
                self.assertEqual(obj.remote,[])
                self.assertEqual(req.call_args.args[4],{"movies":[{"ids":{"simkl":42},"to":"plantowatch"}]})
                timer.assert_called_once()

    def test_mal_exact_status_and_progress(self):
        with tempfile.TemporaryDirectory() as folder:
            obj,out=WireFake(folder,True),[]
            for count in (8,9):
                with patch("goodmpv.mal._http",return_value={"status":"plan_to_watch","num_episodes_watched":count}) as req:
                    self.assertTrue(Mal.setPlanListStatus(obj,42,"watching",lambda *a:out.append(a)))
                    self.assertEqual(req.call_args.args[3],{"status":"plan_to_watch"})
                    self.assertEqual(out[-1][0],count==9)
                    self.assertEqual(obj._entries[42]["count"],9)
            self.assertEqual(obj._entries[42]["status"],"plan_to_watch")


if __name__ == "__main__":
    unittest.main(verbosity=2)
