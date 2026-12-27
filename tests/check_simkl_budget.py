"""Process-wide Simkl quota/pacing and list projection checks; no real HTTP."""
import datetime as dt
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from io import BytesIO
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv import simkl, console
from goodmpv.simkl_budget import SimklBudget, BudgetBlocked, next_reset
from check_autosync import Settings, Library, APP


class Clock:
    def __init__(self):
        self.wall = dt.datetime(2026, 7, 1, 14, tzinfo=dt.timezone.utc).timestamp()
        self.mono = 100.0
    def tick(self, sec):
        self.mono += sec
        self.wall += sec
    def budget(self):
        return SimklBudget(lambda: self.wall, lambda: self.mono, self.tick)


def hdr(limit, remaining):
    return {"X-RateLimit-Limit": str(limit), "X-RateLimit-Remaining": str(remaining)}


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.b = self.clock.budget()
    def send(self, method="GET", path="/sync/activities", cid="mock-cid", tok="mock-token", headers=None, status=200, code=""):
        with self.b.lease(method, path, cid, tok) as t:
            return t.response(headers or {}, status, code)
    def test_header_unknown_zero_and_reset(self):
        self.assertIsNone(self.b.snapshot("mock-cid","mock-token")["remaining"])
        self.send()
        self.assertIsNone(self.b.snapshot("mock-cid","mock-token")["remaining"])
        self.send(headers=hdr(500,375))
        self.send(path="/tv/42")  # headerless exempt response does not erase the last real report
        s=self.b.snapshot("mock-cid","mock-token")
        self.assertEqual((s["remaining"],s["limit"],s["edge"]),(375,500,1))
        self.send(headers=hdr(500,0))
        s=self.b.snapshot("mock-cid","mock-token")
        self.assertEqual(s["remaining"],0);self.assertGreater(s["blockedFor"],0)
        before=s["sent"]
        with self.assertRaises(BudgetBlocked):self.send()
        self.assertEqual(self.b.snapshot("mock-cid","mock-token")["sent"],before)
        self.send(path="/anime/episodes/42")  # edge lookup still allowed
        self.clock.tick(s["blockedFor"]+1)
        self.assertIsNone(self.b.snapshot("mock-cid","mock-token")["remaining"])
        self.send(headers=hdr(500,499))
        self.assertEqual(self.b.snapshot("mock-cid","mock-token")["remaining"],499)
    def test_daily_scopes_and_rotated_grant(self):
        self.b.bind("mock-token","mock-account")
        self.assertEqual(self.send(headers={"Retry-After":"100"},status=429,code="user_limit_exceeded"),100)
        self.b.link("mock-token","rotated")
        with self.assertRaises(BudgetBlocked):self.send(tok="rotated")
        self.assertIsNone(self.b.snapshot("mock-cid","rotated")["remaining"])
        self.send(tok="another-user")
        self.send(tok="another-user",headers={"Retry-After":"200"},status=429,code="app_limit_exceeded")
        with self.assertRaises(BudgetBlocked):self.send(tok="third-user")
        self.send(cid="different-cid",tok="third-user")
    def test_short_burst_ignores_daily_retry_header(self):
        self.assertEqual(self.send(headers={"Retry-After":"45000"},status=429,code="rate_limit"),1.25)
        self.assertEqual(self.b.snapshot("mock-cid","mock-token")["blockedFor"],0)
        prior=self.clock.mono
        self.send()
        self.assertGreaterEqual(self.clock.mono-prior,1.25)
        self.assertEqual(self.b.snapshot("mock-cid","mock-token")["sent"],2)
    def test_400_write_lock_separate_and_pace(self):
        self.assertEqual(self.send("POST","/sync/history",status=400,code="RATE_LIMIT"),2)
        prior=self.clock.mono
        self.send("POST","/sync/history")
        self.assertGreaterEqual(self.clock.mono-prior,2)
        self.send("POST","/sync/history")
        self.assertAlmostEqual(self.clock.mono-prior,3.05,places=5)
        self.assertEqual(self.b.snapshot("mock-cid","mock-token")["blockedFor"],0)
    def test_long_unknown_rate_does_not_sleep_worker(self):
        self.send(headers={"Retry-After":"120"},status=429,code="unrecognized")
        before=self.clock.mono
        with self.assertRaises(BudgetBlocked):self.send()
        self.assertEqual(self.clock.mono,before)
    def test_exact_cache_isolated_and_bounded(self):
        with self.b.lease("GET","/tv/42","c","t",{"extended":"full"}) as t:
            self.assertIsNone(t.cached);t.save(b'{"title":"Synthetic"}',{"title":"Synthetic"})
        with self.b.lease("GET","/tv/42","c","t",{"extended":"full"}) as t:
            self.assertEqual(json.loads(t.cached),{"title":"Synthetic"})
        for tok,params in (("other",{"extended":"full"}),("t",{"extended":"other"})):
            with self.b.lease("GET","/tv/42","c",tok,params) as t:self.assertIsNone(t.cached)
        self.assertEqual(self.b.snapshot()["cached"],1)
        self.clock.tick(61)
        with self.b.lease("GET","/tv/42","c","t",{"extended":"full"}) as t:self.assertIsNone(t.cached)
    def test_uncached_concurrency_serialized(self):
        b=SimklBudget();entered=threading.Event();release=threading.Event();second=threading.Event()
        def first():
            with b.lease("GET","/sync/activities","c","t"):
                entered.set();release.wait(2)
        def next_():
            with b.lease("GET","/search/all","c","t"):
                second.set()
        a=threading.Thread(target=first);c=threading.Thread(target=next_)
        a.start();self.assertTrue(entered.wait(1));c.start();self.assertFalse(second.wait(.05));release.set();self.assertTrue(second.wait(1));a.join();c.join()
    def test_exact_concurrent_cache_coalesces(self):
        b=SimklBudget();entered=threading.Event();release=threading.Event();results=[]
        def first():
            with b.lease("GET","/tv/42","c","t") as t:
                entered.set();release.wait(2);t.save(b'{"title":"Demo"}',{"title":"Demo"})
        def next_():
            with b.lease("GET","/tv/42","c","t") as t:results.append(t.cached)
        a=threading.Thread(target=first);c=threading.Thread(target=next_)
        a.start();self.assertTrue(entered.wait(1));c.start();release.set();a.join();c.join()
        self.assertEqual(results,[b'{"title":"Demo"}']);self.assertEqual(b.snapshot()["sent"],1)
    def test_dst_midnight_resets(self):
        cases=[((2026,3,7,18),(2026,3,8,5)),((2026,3,8,18),(2026,3,9,4)),
               ((2026,10,31,18),(2026,11,1,4)),((2026,11,1,18),(2026,11,2,5))]
        for value,expected in cases:
            self.assertEqual(next_reset(dt.datetime(*value,tzinfo=dt.timezone.utc).timestamp()),dt.datetime(*expected,tzinfo=dt.timezone.utc).timestamp())
    def test_actual_transport_does_not_probe_and_queues_on_block(self):
        class Response:
            status=200
            headers=hdr(500,0)
            def __enter__(self):return self
            def __exit__(self,*unused):pass
            def read(self):return b'{"all":"now"}'
        with patch.object(simkl,"budget",self.b),patch.object(simkl.urllib.request,"urlopen",return_value=Response()) as request:
            self.assertEqual(simkl._request("GET","/sync/activities","mock-cid","mock-token"),{"all":"now"})
            with self.assertRaises(simkl.SimklError) as e:simkl._request("POST","/sync/history","mock-cid","mock-token",{})
            self.assertEqual(e.exception.code,"user_limit_exceeded");self.assertEqual(request.call_count,1)
            with tempfile.TemporaryDirectory() as folder:
                st=Settings(folder,skClient="mock-cid",simklToken="mock-token",simklUser="mock-user")
                sk=simkl.Simkl(st,Library(st));sk._bg=lambda *_:self.fail("quota must not start a write worker")
                sk._queue=[{"op":"watched","path":"synthetic-placeholder","at":1}];sk.flush()
                self.assertEqual(len(sk._queue),1);self.assertIn("queued",sk.statusText);self.assertGreater(sk._retry.interval(),1000);sk._retry.stop()
        self.assertEqual(request.call_count,1)
    def test_http_burst_body_not_daily(self):
        with patch.object(simkl,"budget",self.b),patch.object(simkl.urllib.request,"urlopen",side_effect=HTTPError("https://api.simkl.com/fixture",429,"Mock",{"Retry-After":"45000"},BytesIO(b'{"error":"rate_limit","message":"private fixture"}'))):
            with self.assertRaises(simkl.SimklError) as e:simkl._request("GET","/sync/activities","mock-cid","mock-token")
            self.assertEqual(e.exception.retry_after,1.25);self.assertNotIn("private fixture",str(e.exception))
    def test_console_actual_headers_vs_unknown(self):
        with tempfile.TemporaryDirectory() as folder:
            st=Settings(folder,skClient="mock-cid",simklToken="mock-token")
            with patch.object(console,"simkl_budget",self.b):
                c=console.Console(st)
                before=self.b.snapshot()["sent"]
                rows={(g,k):v for g,k,v in c._simklRows()}
                self.assertEqual(rows["Simkl allowance","Remaining"],"Unknown")
                self.send(headers=hdr(1000,317));rows={(g,k):v for g,k,v in c._simklRows()}
                self.assertEqual(rows["Simkl allowance","Remaining"],"317")
                self.assertEqual(rows["Simkl allowance","Daily limit"],"1000")
                self.assertEqual(rows["Simkl local session","Sent"],"1")
                self.assertEqual(self.b.snapshot()["sent"],before+1)
    def test_activity_changed_type_safe_fallback(self):
        initial={"all":"a","tv_shows":{"all":"a","watching":"a"},"anime":{"all":"a"},"movies":{"all":"a"}}
        before=json.dumps(initial)
        self.assertEqual(simkl._changed_list_types(before,initial,True),())
        changed=json.loads(before);changed["all"]="b";changed["tv_shows"]["all"]="b";changed["tv_shows"]["removed_from_list"]="b"
        self.assertEqual(simkl._changed_list_types(before,changed,True),("shows",))
        del changed["movies"]
        self.assertEqual(simkl._changed_list_types(before,changed,True),("shows","anime","movies"))


if __name__ == "__main__":unittest.main(verbosity=2)
