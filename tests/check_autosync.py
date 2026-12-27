"""Automatic Library refresh: deterministic deadlines; all account reads mocked."""
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QCoreApplication, QObject, Qt, Signal
from PySide6.QtNetwork import QNetworkInformation
from goodmpv import autosync, simkl, mal

APP = QCoreApplication.instance() or QCoreApplication([])
ACTIVITY = {"shows": {"last_watched_at": "2026-01-01T00:00:00Z"}}


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class Settings(QObject):
    valueChanged = Signal(str, object)

    def __init__(self, folder, **values):
        super().__init__()
        self.folder = folder
        self.values = values

    def get(self, k):
        return self.values.get(k)

    def set(self, k, v):
        self.values[k] = v
        self.valueChanged.emit(k, v)

    def save(self):
        pass


class Library(QObject):
    changed = Signal()
    historyChanged = Signal()
    scanningChanged = Signal()
    watchedNow = Signal(str)

    def __init__(self, st):
        super().__init__()
        self.st = st
        self.scanning = False
        self.scanState = "ready"
        self.scans = 0
        self.offline = 0
        self.reconciled = 0
        self._items = {"movies": [], "tv": [], "anime": []}
        self._byPath = {}

    def root(self):
        return self.st.get("libPath") or ""

    def scan(self):
        self.scans += 1
        self.scanState = "ready"
        self.scanningChanged.emit()

    def folderUnavailable(self, root):
        self.offline += 1
        self.scanState = "offline"
        self.scanningChanged.emit()

    def startPosters(self):
        pass

    def applyRemote(self, *args, **kwargs):
        self.reconciled += 1


class App(QObject):
    applicationStateChanged = Signal(object)


class Service(QObject):
    readFinished = Signal()

    def __init__(self, period):
        super().__init__()
        self.period = period
        self.calls = 0
        self.reconnects = 0
        self.reconciles = 0

    def automaticPull(self):
        self.calls += 1
        return self.period

    def nextAutomaticDelay(self):
        return self.period

    def readReconnected(self):
        self.reconnects += 1

    def reconcileLocal(self):
        self.reconciles += 1


class Watch:
    def __init__(self, root, tell, lost):
        self.root, self.tell, self.lost = root, tell, lost
        self.alive = False

    def start(self):
        self.alive = True

    def stop(self):
        self.alive = False

    def is_alive(self):
        return self.alive


class ProviderChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.clock = Clock()
        self.patch_clock = patch.object(autosync.time, "monotonic", self.clock)
        self.patch_clock.start()
        self.addCleanup(self.patch_clock.stop)
        # Empty write queues and an isolated fake account; no credentials read
        # from the app, no actual HTTP, no application window.
        self.st = Settings(self.temp.name, skClient="mock-client", simklToken="mock-token",
                           simklUser="mock-account", skLib=True, malOn=True,
                           malClient="mock-mal-client", malToken="mock-mal-token",
                           malUser="mock-mal-account", malExpires=time.time() + 7200)
        self.lib = Library(self.st)
        self.sk = simkl.Simkl(self.st, self.lib)
        self.ma = mal.Mal(self.st, self.lib)
        self.jobs = []
        self.sk._bg = self.ma._bg = lambda work, done: self.jobs.append((work, done))
        self.addCleanup(self.sk._retry.stop)
        self.addCleanup(self.ma._retry.stop)
        self.addCleanup(self.ma._tickT.stop)

    def finish(self):
        work, done = self.jobs.pop(0)
        try:
            result = work()
        except Exception as ex:
            result = ex
        done(result)

    def test_simkl_activities_and_duplicate_budget(self):
        calls = []
        def request(method, path, *args, **kw):
            self.assertEqual(method, "GET")
            calls.append(path)
            if path == "/sync/activities":
                return ACTIVITY
            kind = path.split("/")[-1]
            self.assertIn(kind, ("shows", "anime", "movies"))
            return {kind: []}
        with patch.object(simkl, "_request", side_effect=request):
            self.assertEqual(self.sk.automaticPull(), 1800)
            self.assertEqual(self.sk.automaticPull(), 30)
            self.assertEqual(len(self.jobs), 1)
            self.assertFalse(self.sk._pullAgain)
            self.finish()
            self.assertEqual(len(calls), 4)
            self.assertEqual(self.sk.remote, [])
            self.assertIn("Last synced", self.sk.syncLine)
            self.clock.advance(10)
            self.assertEqual(self.sk.automaticPull(), 290)
            self.clock.advance(290)
            self.sk.automaticPull()
            self.finish()
            self.assertEqual(calls.count("/sync/activities"), 2)
            self.assertEqual(len(calls), 5)
            self.assertEqual(self.sk.nextAutomaticDelay(), 1800)
            self.sk.reconcileLocal()
            self.assertEqual(len(calls), 5)
            self.assertGreaterEqual(self.lib.reconciled, 2)

    def test_simkl_exact_changed_type_replaces_deletions_only(self):
        import json
        snapshot={"all":"before","tv_shows":{"all":"before"},"anime":{"all":"before"},"movies":{"all":"before"}}
        self.sk._seen=json.dumps(snapshot,sort_keys=True)
        old=[{"kind":"shows","title":"Removed TV","ids":{"simkl":1},"count":1,"status":"watching"},
             {"kind":"anime","title":"Unaffected Anime","ids":{"simkl":2},"count":4,"status":"watching"},
             {"kind":"movies","title":"Unaffected Movie","ids":{"simkl":3},"count":0,"status":"completed"}]
        self.sk.remote=old
        changed=json.loads(self.sk._seen);changed["all"]="after";changed["tv_shows"]["all"]="after"
        changed["tv_shows"]["removed_from_list"]="after"
        calls=[]
        def request(method,path,*a,**kw):
            calls.append(path)
            if path=="/sync/activities":return changed
            self.assertEqual(path,"/sync/all-items/shows")
            return {"shows":[{"show":{"title":"New TV","ids":{"simkl":4}},"status":"notinteresting"}]}
        with patch.object(simkl,"_request",side_effect=request):
            self.sk.pullWatched();self.finish()
        self.assertEqual(calls,["/sync/activities","/sync/all-items/shows"])
        self.assertEqual({x["ids"]["simkl"] for x in self.sk.remote},{2,3,4})
        self.assertEqual(next(x for x in self.sk.remote if x["ids"]["simkl"]==4)["status"],"dropped")
        marker=self.sk._seen;rows=self.sk.remote
        changed["all"]="later";changed["anime"]["all"]="later"
        with patch.object(simkl,"_request",side_effect=[changed,simkl.SimklError("fixture error")]):
            self.sk.pullWatched();self.finish()
        self.assertEqual(self.sk._seen,marker);self.assertIs(self.sk.remote,rows)

    def test_simkl_failure_keeps_cache_and_cooldown(self):
        self.sk.remote = []
        self.sk._seen = "saved-marker"
        self.sk._syncLine = "Last synced 08:00"
        self.sk._syncAt = 1234
        err = simkl.SimklError("untrusted text", status=429, retry=1800)
        with patch.object(simkl, "_request", side_effect=err) as req:
            self.sk.automaticPull()
            self.finish()
            self.assertEqual(self.sk._seen, "saved-marker")
            self.assertEqual(self.sk._syncAt, 1234)
            self.assertIn("Rate limited", self.sk.syncLine)
            self.assertNotIn("untrusted text", self.sk.syncLine)
            self.sk.readReconnected()
            self.assertEqual(self.sk.automaticPull(), 1800)
            self.sk.pullWatched()   # post-mutation caller can't bypass cooldown
            self.assertFalse(self.jobs)
            self.assertEqual(req.call_count, 1)
        self.clock.advance(1800)
        self.sk.automaticPull()
        self.assertEqual(len(self.jobs), 1)
        with patch.object(simkl, "_request", return_value={"unexpected": []}):
            self.finish()
        self.assertEqual(self.sk._seen, "saved-marker")
        self.assertIn("Invalid provider response", self.sk.syncLine)

    def test_quota_failure_in_title_fallback_keeps_pending_write(self):
        self.lib.item=lambda path:{"kind":"episode","show":"Synthetic Show","category":"tv","season":1,"episode":1}
        job={"op":"watched","path":"synthetic-file.mkv","at":1}
        self.sk._queue=[job];self.sk._saveQueue()
        calls=[]
        def req(method,path,*a,**kw):
            calls.append(path)
            if path=="/search/file":return {}
            self.assertEqual(path,"/search/tv")
            raise simkl.SimklError("quota blocked", "user_limit_exceeded", 429, 900)
        with patch.object(simkl,"_request",side_effect=req):
            self.sk.flush();self.finish()
        self.assertEqual(self.sk._queue,[job])
        self.assertEqual(calls,["/search/file","/search/tv"])
        import json
        self.assertEqual(json.loads(Path(self.sk.queuePath).read_text(encoding="utf-8")),[job])

    def test_simkl_stale_result_and_pending_write_separate(self):
        self.sk._flushing = True
        self.assertEqual(self.sk.automaticPull(), 30)
        self.assertTrue(self.sk._pullAfterFlush)
        self.assertFalse(self.jobs)
        self.sk._flushing = False
        self.sk.automaticPull()
        work, done = self.jobs.pop(0)
        self.st.values["simklToken"] = "different-mock-token"
        done(([{"kind": "movies", "status": "completed", "count": 1}], "old-account"))
        self.assertIsNone(self.sk.remote)
        self.assertNotEqual(self.sk._seen, "old-account")
        self.st.values["simklToken"] = ""
        self.assertIsNone(self.sk.automaticPull())

    def test_mal_pagination_gap_and_failed_partial_list(self):
        calls = []
        nxt = mal.API + "/users/@me/animelist?offset=1000"
        def page(method, path, *args, **kw):
            self.assertEqual(method, "GET")
            calls.append(path)
            if len(calls) == 1:
                return {"data": [{"node": {"id": 42, "title": "Synthetic Anime"},
                                  "list_status": {"status": "watching", "num_episodes_watched": 2}}],
                        "paging": {"next": nxt}}
            self.assertEqual(path, nxt)
            return {"data": [], "paging": {}}
        with patch.object(self.ma, "_call", side_effect=page):
            self.assertEqual(self.ma.automaticPull(), 900)
            self.assertEqual(self.ma.automaticPull(), 30)
            self.assertFalse(self.ma._pullAgain)
            self.finish()
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.ma.entries[42]["count"], 2)
        checked = self.ma._at
        self.assertEqual(self.ma.nextAutomaticDelay(), 900)
        self.clock.advance(120)
        self.assertEqual(self.ma.automaticPull(), 180)
        self.clock.advance(180)
        self.ma.automaticPull()
        with patch.object(self.ma, "_call", side_effect=[
            {"data": [], "paging": {"next": nxt}},
            {"error": "broken page"},
        ]):
            self.finish()
        self.assertIn(42, self.ma.entries)
        self.assertEqual(self.ma._at, checked)
        self.assertIn("Invalid provider response", self.ma.syncLine)
        self.assertEqual(self.ma.automaticPull(), 900)

    def test_provider_required_retry_survives_restart(self):
        path = str(Path(self.temp.name) / "retry-only.json")
        with patch.object(autosync.time, "time", return_value=1000000.0):
            gate = autosync.ReadBackoff(path)
            gate.failed(simkl.SimklError("secret mock text", status=429, retry=1800))
            restored = autosync.ReadBackoff(path)
            self.assertEqual(restored.delay(), 1800)
            restored.reset()
            self.assertEqual(restored.delay(), 1800)
            restored.reconnected()
            self.assertEqual(restored.delay(), 1800)
            raw = Path(path).read_text(encoding="utf-8")
            self.assertNotIn("secret mock text", raw)
            self.assertNotIn("mock-token", raw)
        with patch.object(autosync.time, "time", return_value=1001801.0):
            restored = autosync.ReadBackoff(path)
            self.assertEqual(restored.delay(), 0)
            restored.success()
            self.assertFalse(Path(path).exists())
        Path(path).write_text("{bad", encoding="utf-8")
        self.assertEqual(autosync.ReadBackoff(path).delay(), 0)

    def test_read_backoff_reconnect_and_retry_after(self):
        gate = autosync.ReadBackoff()
        gate.begin()
        gate.failed(simkl.SimklError("offline"))
        self.assertEqual(gate.delay(), 300)
        gate.reconnected()
        self.assertEqual(gate.delay(60), 0)
        gate.failed(simkl.SimklError("server", status=503, retry=1200))
        gate.reconnected()
        self.assertEqual(gate.delay(), 1200)
        gate.failed(mal.MalError("auth", 401))
        gate.reconnected()
        self.assertEqual(gate.delay(), 3600)
        gate.success()
        self.assertEqual(gate.next_delay(900), 900)
        self.assertEqual(autosync.retry_after({"Retry-After": "123"}), 123)
        self.assertEqual(autosync.retry_after({"Retry-After": "nonsense"}), 0)


class SchedulerChecks(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.app = App()
        self.playing = True
        self.present = True
        self.st = Settings("", libPath="SyntheticRoot", autoScan=True)
        self.lib = Library(self.st)
        self.sk, self.ma = Service(300), Service(900)
        def presence(a):
            if a._stopped or not a._root or a._probe is not None:
                return
            a._lookAt = self.clock.now
            token = a._probe = (object(), a._rootGeneration)
            a._presenceResult(token, a._root, self.present)
        self.patches = [
            patch.object(autosync.AutoSync, "_requestPresence", presence),
            patch.object(autosync.time, "monotonic", self.clock),
            patch.object(autosync, "_Watch", Watch),
            patch.object(autosync.os.path, "isdir", side_effect=lambda p: self.present),
            patch.object(QNetworkInformation, "loadDefaultBackend", return_value=False),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.auto = autosync.AutoSync(self.app, self.st, self.lib, self.sk, self.ma,
                                      lambda: self.playing, lambda: False)
        self.addCleanup(self.auto.stop)

    def test_background_start_periodic_and_reconnect(self):
        a = self.auto
        a._accountTick()  # startup while playing, Hub not shown
        self.assertEqual((self.sk.calls, self.ma.calls), (1, 1))
        self.clock.advance(299)
        a._tick()
        a._accountTick()
        self.assertEqual((self.sk.calls, self.ma.calls), (1, 1))
        self.clock.advance(1)
        a._accountTick()
        self.assertEqual((self.sk.calls, self.ma.calls), (2, 1))
        self.clock.advance(600)
        a._accountTick()
        self.assertEqual((self.sk.calls, self.ma.calls), (3, 2))
        self.lib.historyChanged.emit()
        self.clock.advance(4)
        a._accountTick()
        self.assertEqual((self.sk.calls, self.ma.calls), (3, 2))
        self.clock.advance(1)
        a._accountTick()
        self.assertEqual((self.sk.calls, self.ma.calls), (3, 3))  # local history only nudges MAL
        a._offlineState, a._onlineState = "offline", "online"
        a._reachabilityChanged("offline")
        a._nudge()
        a._accountTick()
        self.assertEqual((self.sk.calls, self.ma.calls), (3, 3))
        a._reachabilityChanged("online")
        a._accountTick()
        self.assertEqual((self.sk.calls, self.ma.calls), (4, 4))
        self.assertEqual((self.sk.reconnects, self.ma.reconnects), (1, 1))

    def test_simkl_idle_stops_and_user_activity_resumes_due_check(self):
        a = self.auto
        self.playing = False
        a._accountTick()  # startup is always one attempt
        self.assertEqual(self.sk.calls, 1)
        self.clock.advance(a.SIMKL_ACTIVE_WINDOW + 1)
        a._accountTick()
        self.assertEqual(self.sk.calls, 1)
        self.assertIsNone(a._accountDue["simkl"])
        for _ in range(10):
            self.lib.historyChanged.emit()
            a._accountTick()
        self.assertEqual(self.sk.calls, 1)
        self.sk.period = 0  # the real accounted next deadline is already due
        a._simklWake()
        self.clock.advance(1)
        a._accountTick()
        self.assertEqual(self.sk.calls, 2)

    def test_folder_debounce_playback_and_reconnection(self):
        a = self.auto
        w = a._w
        a._onSeen(Watch("stale", None, None), True)
        self.assertIsNone(a._due)
        a._onSeen(w, True)
        self.clock.advance(1)
        a._onSeen(w, True)
        self.clock.advance(1)
        a._onSeen(w, False)
        self.clock.advance(2)
        a._tick()
        self.assertEqual(self.lib.scans, 0)  # active playback
        self.playing = False
        a._tick()
        self.assertEqual(self.lib.scans, 1)
        self.assertEqual(self.sk.reconciles, 1)
        a._tick()
        self.assertEqual(self.lib.scans, 1)
        a._onSeen(w, True)
        self.present = False
        self.clock.advance(30)
        a._tick()
        self.assertEqual(self.lib.scans, 1)
        self.assertEqual(self.lib.offline, 1)
        self.clock.advance(1)
        a._tick()
        self.assertEqual(self.lib.offline, 1)
        self.present = True
        self.clock.advance(30)
        a._tick()
        self.assertEqual(self.lib.scans, 2)
        self.assertEqual(self.sk.reconciles, 2)
        self.assertIsNot(a._w, w)

    def test_quick_watcher_loss_recovers_missed_files_without_scan_storm(self):
        self.playing = False
        a = self.auto
        w = a._w
        a._onGone(w)
        self.clock.advance(30)
        a._tick()                       # root never appeared absent to the poll
        self.assertEqual(self.lib.scans, 1)
        self.assertIsNot(a._w, w)
        for _ in range(9):
            a._onGone(a._w)
            self.clock.advance(30)
            a._tick()
            self.assertEqual(self.lib.scans, 1)
        self.clock.advance(30)
        a._tick()                       # another recovery only after 5 min
        self.assertEqual(self.lib.scans, 2)

    def test_long_playback_cannot_defer_scan_forever(self):
        a = self.auto
        w = a._w
        a._onSeen(w, False)
        for _ in range(4):
            self.clock.advance(60)
            a._onSeen(w, False)
            a._tick()
            self.assertEqual(self.lib.scans, 0)
        self.clock.advance(60)
        a._onSeen(w, False)
        a._tick()
        self.assertEqual(self.lib.scans, 1)   # max five minutes even still playing
        a._tick()
        self.assertEqual(self.lib.scans, 1)

    def test_disable_watcher_keeps_account_schedule(self):
        self.st.set("autoScan", False)
        self.assertIsNone(self.auto._w)
        self.assertIsNone(self.auto._due)
        self.auto._accountTick()
        self.assertEqual((self.sk.calls, self.ma.calls), (1, 1))


if __name__ == "__main__":
    unittest.main(verbosity=2)