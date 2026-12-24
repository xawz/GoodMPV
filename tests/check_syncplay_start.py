"""Deterministic, isolated tests of Syncplay coordinated playback start.

Run: python -B tests/check_syncplay_start.py
No server, real media, credentials, GUI windows or user profile. It exercises real
Syncplay client methods with fake monotonic/wall clocks, media players and wire
messages matching the app's standard Set/State relay.
"""
import copy
from contextlib import contextmanager
import heapq
import itertools
import math
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv import syncplay

APP = QCoreApplication.instance() or QCoreApplication([])
FILENAME = "Synthetic-S01E01.mkv"
FILE = dict(name=FILENAME, duration=3600.0, size=32)
BASELINE_DRIFT = 2.550  # pre-fix real Syncplay: 250ms poll + 2.3s relay; no remote seek


class Settings:
    def __init__(self, **values):
        self.values = dict(spReady=True, spCatch=True, spRewind=True, spLeave=False, **values)

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value):
        self.values[key] = value

    def save(self):
        pass


class Clock:
    """One simulation timeline; clocks on individual machines have arbitrary origins."""
    def __init__(self, room):
        self.room = room

    def monotonic(self):
        return self.room.now + self.room.mono.get(self.room.active, 0.0)

    def time(self):
        return 1700000000.0 + self.room.now + self.room.wall.get(self.room.active, 0.0)


class Player:
    def __init__(self, room, name, pos=100.0, ready_at=0.0):
        self.room, self.name, self.pos = room, name, pos
        self.paused = True
        self.media_path = room.file_path
        self.idle = False
        self.ready_at = ready_at
        self.seek_until = 0.0
        self.seek_latency = .05
        self.speed = 1.0
        self.nudge = 1.0
        self.last = room.now
        self.play_times = []
        self.pause_times = []
        self.seeks = []
        self.media_started = None
        self.syncToggle = None
        self.syncDisrupt = None
        self.syncSeek = None

    def _sync(self):
        now = self.room.now
        if not self.paused and not self.idle:
            began = max(self.last, self.ready_at, self.seek_until)
            if now > began:
                if self.media_started is None:
                    self.media_started = began
                self.pos += (now - began) * self.speed * self.nudge
        self.last = now

    def property(self, key):
        self._sync()
        return {
            "position": self.pos, "paused": self.paused, "idle": self.idle,
            "path": self.media_path, "duration": FILE["duration"],
            "seeking": self.room.now < self.seek_until,
            "buffering": self.room.now < self.ready_at,
            "pausedForCache": self.room.now < self.ready_at,
            "cacheTime": 20.0,
        }.get(key)

    def syncPaused(self):
        return self.property("paused")

    def syncPosition(self):
        return self.property("position")

    def syncPath(self):
        return self.media_path if not self.idle else None

    def syncDuration(self):
        return self.property("duration") if not self.idle else None

    def syncReady(self, *args):
        return not self.idle and self.room.now >= max(self.ready_at, self.seek_until)

    def setPaused(self, paused):
        self._sync()
        paused = bool(paused)
        if paused != self.paused:
            (self.pause_times if paused else self.play_times).append(self.room.now)
            self.paused = paused

    def seekTo(self, pos):
        self._sync()
        self.pos = float(pos)
        self.seek_until = self.room.now + self.seek_latency
        self.seeks.append((self.room.now, self.pos))

    def speedNow(self):
        return self.speed * self.nudge

    def syncUserSpeed(self):
        return self.speed

    def setNudge(self, n):
        self._sync()
        self.nudge = n

    def user_seek(self, pos, committed=True):
        if self.syncDisrupt:
            self.syncDisrupt()
        before = self.syncPosition()
        self.seekTo(pos)
        if self.syncSeek:
            self.syncSeek(committed, before)

    def press(self):
        if not self.syncToggle or not self.syncToggle():
            self.setPaused(not self.syncPaused())


class Room:
    """Direct deterministic relay of the JSON objects the stock server forwards."""
    def __init__(self, *, versions=(3, 3, 3), ready_at=None, initial_positions=None,
                 state_delay=2.3, late_start=None):
        self.tmp = tempfile.TemporaryDirectory(prefix="goodmpv-sync-simulation-")
        self.file_path = str(Path(self.tmp.name) / FILENAME)
        Path(self.file_path).write_bytes(b"\0" * FILE["size"])
        self.now = 100.0
        self.active = None
        self.mono = dict(A=800.0, B=-36.2, C=451.0)
        # Deliberately dissimilar system clocks; clock-wall synchronization must
        # not be needed for the scheduled-start extension.
        self.wall = dict(A=5400.0, B=-1800.0, C=23.7)
        self.clock = Clock(self)
        self.counter = itertools.count()
        self.jobs = []
        self.wire = []
        self.clients, self.players = {}, {}
        self.names = tuple("ABC"[:len(versions)])
        self.features = dict(zip(self.names, versions))
        self.state_delay = state_delay
        self.late_start = late_start or {}
        self.online = set(self.names)
        self._advance_tick = self.now
        self.ptime = patch.object(syncplay, "time", self.clock)
        self.ptime.start()
        self.ready_at = ready_at or {}
        self.initial_positions = initial_positions or {}
        try:
            for name in self.names:
                with self.at(name):
                    player = Player(self, name, self.initial_positions.get(name, 100.0),
                                    self.ready_at.get(name, 0.0))
                    client = syncplay.Syncplay(Settings())
                    client.attach(player)
                    client._state = "in"; client._room = "synthetic-local"
                    client._me = name
                    client._lastTick = self.clock.monotonic()
                    client._lastPos = player.pos
                    client._lastPaused = True
                    client._lastFile = player.media_path
                    client._fileMsg = dict(FILE)
                    # RTT is per client; direct Set relay has actual one-way timings below.
                    client._rtt = {"A": .12, "B": .19, "C": .33}[name]
                    client._users = {
                        n: dict(file=dict(FILE), features={"goodmpv": self.features[n]},
                                isReady=True) for n in self.names
                    }
                    client._send = lambda message, source=name: self.send(source, message)
                    self.clients[name] = client
                    self.players[name] = player
        except BaseException:
            self.ptime.stop()
            self.tmp.cleanup()
            raise

    @contextmanager
    def at(self, name):
        old, self.active = self.active, name
        try:
            yield
        finally:
            self.active = old

    def close(self):
        try:
            for name in self.names:
                with self.at(name):
                    self.clients[name].leave(quiet=True)
        finally:
            self.ptime.stop()
            self.tmp.cleanup()

    def action(self, name, fn, *args, **kw):
        with self.at(name):
            return fn(*args, **kw)

    def delay(self, sender, receiver, op=""):
        # Independent asymmetric legs with bounded deterministic jitter.
        base = {
            ("A", "B"): .14, ("B", "A"): .17,
            ("A", "C"): .24, ("C", "A"): .22,
            ("B", "C"): .11, ("C", "B"): .13,
        }[(sender, receiver)]
        jitter = (len(self.wire) % 5 - 2) * .007
        late = self.late_start.get(receiver, 0.0) if op == "start" else 0.0
        return max(.01, base + jitter + late)

    def event(self, t, receiver, kind, body):
        heapq.heappush(self.jobs, (t, next(self.counter), receiver, kind, copy.deepcopy(body)))

    @staticmethod
    def op(message):
        return (((message.get("Set") or {}).get("file") or {}).get("goodmpv") or {}).get("sync") or {}

    def send(self, sender, message):
        message = copy.deepcopy(message)
        self.wire.append((self.now, sender, message))
        if sender not in self.online:
            return
        if "Set" in message:
            body = message["Set"]
            if "file" in body:
                f = body["file"]
                sync = self.op(message)
                for target in self.names:
                    if target != sender and target in self.online:
                        self.event(self.now + self.delay(sender, target, sync.get("op", "")),
                                   target, "Set", {"user": {sender: {"file": f, "room": {"name": "synthetic-local"}}}})
            if "ready" in body:
                ready = dict(body["ready"], username=sender)
                for target in self.names:
                    if target != sender and target in self.online:
                        self.event(self.now + self.delay(sender, target), target, "Set", {"ready": ready})
        if "State" in message:
            body = message["State"]
            # Local state changes only. Normal State replies/heartbeats are not
            # blindly rebroadcast as events, which would create an echo loop.
            ign = body.get("ignoringOnTheFly") or {}
            if "client" not in ign:
                return
            self.event(self.now + .03, sender, "State", {"ignoringOnTheFly": {"client": ign["client"]}})
            ps = body.get("playstate")
            if ps:
                for target in self.names:
                    if target == sender or target not in self.online:
                        continue
                    # Room State is delivered through the server's state cycle,
                    # not the immediate custom Set relay. It projects a playing
                    # room's position to its own send time, then recipient adds
                    # measured half RTT (ordinary Syncplay semantics).
                    delay = self.state_delay + self.delay(sender, target)
                    projected = dict(ps, setBy=sender)
                    if not projected.get("paused"):
                        projected["position"] += max(0.0, delay - self.clients[target]._rtt / 2)
                    self.event(self.now + delay, target, "State", {"playstate": projected,
                                 "ignoringOnTheFly": {"server": ign["client"]}})

    def advance(self, amount, step=.02):
        end = self.now + amount
        while self.now < end - 1e-9:
            self.now = min(end, self.now + step)
            for p in self.players.values():
                p._sync()
            while self.jobs and self.jobs[0][0] <= self.now + 1e-9:
                _, _, target, kind, body = heapq.heappop(self.jobs)
                if target in self.online:
                    self.action(target, getattr(self.clients[target], "_msg" + kind), body)
            for name in tuple(self.online):
                s = self.clients[name]
                if s.state == "in":
                    self.action(name, s._advanceStart)
            if self.now + 1e-9 >= self._advance_tick:
                for name in tuple(self.online):
                    s = self.clients[name]
                    if s.state == "in":
                        self.action(name, s._tick)
                self._advance_tick += .25

    def until(self, predicate, timeout=15):
        deadline = self.now + timeout
        while self.now < deadline:
            if predicate():
                return
            self.advance(.02)
        raise AssertionError("simulated timeout; time %.2f, ops=%r, state=%r" % (
            self.now, [(round(t, 2), n, self.op(m).get("op")) for t, n, m in self.wire if self.op(m)],
            {n: (p.paused, p.pos, getattr(self.clients[n], "startPending", None)) for n, p in self.players.items()}))

    def press(self, name):
        self.action(name, self.players[name].press)

    def spread(self):
        positions = [p.property("position") for p in self.players.values() if not p.idle]
        return max(positions) - min(positions)

    def playback_started(self, name=None):
        ps = self.players.values() if name is None else (self.players[name],)
        return all(p.media_started is not None for p in ps)

    def ops(self, kind):
        return [(t, n, m) for t, n, m in self.wire if self.op(m).get("op") == kind]


class SyncStartTests(unittest.TestCase):
    def room(self, **options):
        r = Room(**options)
        self.addCleanup(r.close)
        return r

    def test_three_peers_wait_for_slow_decoder_and_start_in_step(self):
        r = self.room(ready_at={"C": 102.5}, initial_positions={"B": 99.4, "C": 100.7})
        r.press("A")
        r.advance(.4)
        r.wall["B"] += 3600.0  # wall-clock step during preparation
        r.advance(1.1)
        self.assertTrue(all(p.paused for p in r.players.values()))
        self.assertTrue(r.clients["A"].startPending)
        self.assertTrue(r.ops("prepare"))
        self.assertFalse(r.ops("start"), "slow decoder has not acknowledged preparation")
        r.until(r.playback_started)
        onset = [p.media_started for p in r.players.values()]
        self.assertGreaterEqual(min(onset), 102.5)
        self.assertLess(max(onset) - min(onset), .30, onset)
        r.advance(2.8)  # even the old delayed State would have arrived by now
        drift = r.spread()
        print(f"simulated initial onset spread={max(onset)-min(onset):.3f}s; media drift={drift:.3f}s (old baseline {BASELINE_DRIFT:.3f}s)")
        self.assertLess(drift, .30)
        self.assertLess(drift, BASELINE_DRIFT / 4)
        self.assertTrue(all(len(p.play_times) == 1 for p in r.players.values()))

    def test_late_start_and_duplicate_packet_do_not_leave_persistent_drift(self):
        r = self.room(versions=(3, 3), late_start={"B": 3.8})
        r.press("A")
        r.until(r.playback_started)
        r.advance(.7)
        drift = r.spread()
        self.assertLess(drift, .4, f"late follower media drift {drift:.3f}s")
        start = r.ops("start")[-1]
        f = start[2]["Set"]["file"]
        before = len(r.players["B"].play_times), len(r.players["B"].seeks)
        r.action("B", r.clients["B"]._msgSet, {"user": {start[1]: {"file": f}}})
        r.advance(.5)
        self.assertEqual((len(r.players["B"].play_times), len(r.players["B"].seeks)), before)
        self.assertLess(r.spread(), .4)

    def test_second_toggle_cancels_pending_start_and_ready_guard(self):
        r = self.room(versions=(3, 3), ready_at={"B": 104.0})
        r.press("A")
        r.advance(.7)
        self.assertTrue(r.clients["A"].startPending)
        r.press("A")
        r.advance(6.0)
        self.assertTrue(all(p.paused for p in r.players.values()))
        self.assertFalse(r.clients["A"].startPending)
        self.assertFalse(r.playback_started("A"))
        self.assertFalse(r.playback_started("B"))
        self.assertTrue(r.ops("cancel"))
        for n in r.names:
            r.clients[n]._users["B"]["isReady"] = False
        prev = len(r.ops("prepare"))
        r.press("A")
        r.advance(.7)
        self.assertEqual(len(r.ops("prepare")), prev)
        self.assertTrue(all(p.paused for p in r.players.values()))

    def test_file_change_and_disconnect_cannot_resurrect_pending_playback(self):
        r = self.room(versions=(3, 3), ready_at={"B": 103.4})
        r.press("A")
        r.advance(.6)
        self.assertTrue(r.clients["A"].startPending)
        r.players["B"].media_path = "Synthetic-Different.mkv"
        r.advance(.4)
        r.action("A", r.clients["A"].leave, quiet=True)
        r.advance(6)
        self.assertTrue(r.players["B"].paused)
        self.assertTrue(r.players["A"].paused)
        self.assertFalse(r.clients["A"].startPending)
        self.assertFalse(any(p.play_times for p in r.players.values()))
        self.assertEqual(r.clients["A"].state, "off")

    def test_seek_cancels_pending_start_and_reconnect_ignores_old_start(self):
        r = self.room(versions=(3, 3), ready_at={"B": 103.2})
        r.press("A")
        r.advance(.7)
        self.assertTrue(r.clients["A"].startPending)
        r.action("A", r.players["A"].user_seek, 140.0)
        r.advance(5.0)
        self.assertTrue(all(p.paused for p in r.players.values()))
        self.assertFalse(r.clients["A"].startPending)
        self.assertFalse(any(p.play_times for p in r.players.values()))
        self.assertAlmostEqual(r.players["B"].property("position"), 140.0, delta=.5)

        # New coordinated play after seek; then pause/reconnect one peer and
        # replay a stale scheduled-start packet. No new unpause may result.
        r.press("A")
        r.until(r.playback_started)
        packet = r.ops("start")[-1]
        r.action("B", r.clients["B"].leave, quiet=True)
        r.players["B"].setPaused(True)
        r.action("B", r.clients["B"]._msgHello,
                 {"username": "B", "room": {"name": "synthetic-local"}})
        r.clients["B"]._users = {
            n: dict(file=dict(FILE), features={"goodmpv": 3}, isReady=True)
            for n in r.names
        }
        before = len(r.players["B"].play_times)
        r.action("B", r.clients["B"]._msgSet,
                 {"user": {packet[1]: {"file": packet[2]["Set"]["file"]}}})
        r.advance(.25)
        self.assertEqual(len(r.players["B"].play_times), before)
        self.assertTrue(r.players["B"].paused)

    def test_stock_ping_echo_processing_and_wall_jump(self):
        r = self.room(versions=(3, 2))
        a = r.clients["A"]
        before = a._rtt
        r.action("A", a._sendState)
        stamp = r.wire[-1][2]["State"]["ping"]["clientLatencyCalculation"]
        r.advance(.2)
        r.wall["A"] += 3600.0
        r.advance(.2)
        # Stock server echoes stamp plus its own time spent processing the State.
        # 400ms ground-truth elapsed - 100ms server dwell = 300ms network RTT.
        r.action("A", a._msgState, {"ping": {"clientLatencyCalculation": stamp + .10}})
        self.assertAlmostEqual(a._rtt, .75 * before + .25 * .30, delta=.001)
        prior = a._rtt
        r.action("A", a._msgState, {"ping": {"clientLatencyCalculation": stamp - 500}})
        self.assertEqual(a._rtt, prior)

    def test_foreign_room_events_do_not_cancel_but_new_local_member_does(self):
        r = self.room(versions=(3, 3), ready_at={"B": 103.0})
        a = r.clients["A"]
        foreign = {"Z": {"file": FILE, "features": {"goodmpv": 2}, "isReady": True}}
        r.action("A", a._msgList, {"synthetic-local": copy.deepcopy(a._users), "foreign": foreign})
        self.assertEqual(set(a._users), {"A", "B"})
        r.press("A")
        r.advance(.6)
        self.assertTrue(a.startPending)
        r.action("A", a._msgSet, {"user": {"Z": {"room": {"name": "foreign"},
                   "event": {"joined": True}, "file": FILE, "features": {"goodmpv": 2}}}})
        self.assertTrue(a.startPending)
        self.assertNotIn("Z", a._users)
        r.action("A", a._msgSet, {"user": {"C": {"room": {"name": "synthetic-local"},
                   "event": {"joined": True}, "file": FILE, "features": {"goodmpv": 2}}}})
        r.advance(4)
        self.assertFalse(a.startPending)
        self.assertIn("C", a._users)
        self.assertTrue(all(p.paused for p in r.players.values()))
        self.assertFalse(r.ops("start"))

    def test_grace_ignores_stale_paused_heartbeat_but_real_pause_waits_for_scene(self):
        r = self.room(versions=(3, 3))
        r.press("A")
        r.until(r.playback_started)
        # Stale ordinary paused State sent before prepare must not undo commit.
        r.action("A", r.clients["A"]._msgState,
                 {"playstate": {"setBy": "B", "position": 100, "paused": True}})
        r.action("B", r.clients["B"]._msgState,
                 {"playstate": {"setBy": "A", "position": 100, "paused": True}})
        self.assertTrue(all(not p.paused for p in r.players.values()))
        r.press("B")
        self.assertTrue(r.players["B"].paused)
        r.advance(.45)
        self.assertFalse(r.players["A"].paused, "cancel retires coordination, but cannot pause at receiver-arrival scene")
        self.assertFalse(any(s.startPending for s in r.clients.values()))
        r.until(lambda: all(p.paused for p in r.players.values()), timeout=4)
        r.advance(.3)
        self.assertLess(r.spread(), .15, "authoritative pause State aligns the frozen scene")

    def test_mixed_legacy_room_uses_standard_state_and_aligns_on_resume(self):
        r = self.room(versions=(3, 2))
        r.press("A")
        r.advance(.3)
        self.assertFalse(r.players["A"].paused, "legacy room must retain ordinary play")
        self.assertFalse(r.ops("prepare"))
        r.until(r.playback_started)
        r.advance(.5)
        self.assertLess(r.spread(), .4)
        self.assertTrue(r.players["B"].seeks, "legacy resume must align media instead of preserving the old >2s gap")
        r.press("A")
        self.assertTrue(r.players["A"].paused, "ordinary pause is immediate")
        r.advance(3.0)
        self.assertTrue(r.players["B"].paused)
        self.assertFalse(r.clients["A"].startPending)


if __name__ == "__main__":
    unittest.main(verbosity=2)





