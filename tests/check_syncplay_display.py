"""Display-only Watch Together regression: no server, disk media or player startup."""
import copy
import math
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from PySide6.QtCore import QCoreApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv import syncplay
APP = QCoreApplication.instance() or QCoreApplication([])


LOCAL = {"name": "Fargo.S04E01.1080p.WEB-DL.x264.mkv", "size": 200, "duration": 60.0}
ALT = {"name": "Fargo - S04E01 - Episode Title [720p].mp4", "size": 100, "duration": 60.2}


class Settings:
    def get(self, key):
        return None


class Player:
    def __init__(self):
        self.path = os.path.join("synthetic", LOCAL["name"])
        self.pos = 20.0
        self.idle = False
        self.paused = True
        self.control_calls = []

    def property(self, name):
        return {"path": self.path, "position": self.pos, "paused": self.paused,
                "idle": self.idle, "duration": LOCAL["duration"]}.get(name)

    def syncPaused(self):
        return self.paused

    def speedNow(self):
        return 1.

    def setPaused(self, paused):
        self.control_calls.append(("pause", paused))
        self.paused = paused

    def seekTo(self, pos):
        self.control_calls.append(("seek", pos))
        self.pos = pos

    def setNudge(self, nudge):
        self.control_calls.append(("nudge", nudge))


class DisplayTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.
        timer_patch = patch.object(syncplay.time, "monotonic", lambda: self.now)
        timer_patch.start()
        self.addCleanup(timer_patch.stop)
        self.logs = []
        log_patch = patch.object(syncplay, "_log", lambda *a, **k: self.logs.append(a))
        log_patch.start()
        self.addCleanup(log_patch.stop)
        self.sync = syncplay.Syncplay(Settings())
        self.p = Player()
        self.sync.attach(self.p)
        self.sync._me, self.sync._room, self.sync._state = "Self", "synthetic", "in"
        self.sync._lastFile = self.p.path
        self.sync._fileMsg = dict(LOCAL)
        self.sync._users = {"Self": self.user(LOCAL), "Peer": self.user(ALT)}
        self.wire = []
        self.sync._send = self.wire.append
        self.addCleanup(self.sync.deleteLater)

    @staticmethod
    def user(file):
        return {"file": copy.deepcopy(file), "features": {"goodmpv": 3}, "isReady": True}

    def receive(self, file, beacon=None, name="Peer", include=True):
        f = copy.deepcopy(file)
        if include:
            f["goodmpv"] = {"p": 18.8, "s": 1., "x": True} if beacon is None else beacon
        self.sync._msgSet({"user": {name: {"room": {"name": "synthetic"}, "file": f}}})

    def peer(self):
        return self.sync.clocks()["Peer"]

    def test_normalized_alternate_names_and_legacy_identity_untouched(self):
        self.receive(ALT)
        peer, rows = self.peer(), {r["name"]: r for r in self.sync.users}
        self.assertEqual(rows["Self"]["displayTitle"], "Fargo S04E01")
        self.assertEqual(rows["Peer"]["displayTitle"], "Fargo S04E01")
        self.assertEqual(rows["Peer"]["file"], ALT["name"])
        self.assertFalse(rows["Peer"]["same"])
        self.assertEqual(peer["t"], "0:18.8")
        self.assertTrue(peer["comparable"])
        self.assertTrue(peer["estimated"])
        self.assertEqual(peer["s"], -1.2)
        self.assertEqual(peer["d"], "≈1.2 s behind you")
        # A likely matched display may not enable coordinated control of another file.
        self.assertFalse(self.sync._sameFile(LOCAL, ALT))
        self.assertEqual(self.sync._startPeers(), ())
        self.assertEqual(self.p.control_calls, [])
        self.receive(LOCAL)
        self.assertTrue(self.peer()["comparable"])
        self.assertFalse(self.peer()["estimated"])
        self.assertEqual(self.peer()["d"], "1.2 s behind you")

    def test_independent_times_on_other_episode_or_cut_and_idle(self):
        for file in (
            dict(ALT, name="Fargo.S04E02.720p.mkv"),
            dict(ALT, name="An.Unrelated.Movie.2024.720p.mkv"),
            dict(ALT, duration=63.0),
            dict(ALT, name="Fargo.S04E01-E02.720p.mkv"),
        ):
            self.receive(file)
            self.assertEqual(self.peer(), {"t": "0:18.8", "d": "", "s": 0., "comparable": False, "estimated": False})
        self.receive(ALT)
        self.p.idle = True
        self.assertEqual(self.sync.clocks()["Self"]["t"], "-")
        self.assertEqual(self.peer()["t"], "0:18.8")
        self.assertFalse(self.peer()["comparable"])
        self.assertEqual(self.p.control_calls, [])

    def test_snapshot_descriptor_change_invalidates_even_same_filename(self):
        self.receive(ALT)
        self.sync._msgList({"synthetic": {"Self": self.user(LOCAL), "Peer": self.user(ALT)}})
        self.assertEqual(self.peer()["t"], "0:18.8")  # routine List keeps a live sample
        changed = dict(ALT, size=101)
        self.sync._msgList({"synthetic": {"Self": self.user(LOCAL), "Peer": self.user(changed)}})
        self.assertEqual(self.peer()["t"], "-")
        self.sync._msgList({"synthetic": {"Self": self.user(LOCAL), "Peer": self.user(ALT)}})
        self.assertEqual(self.peer()["t"], "-")  # never resurrect a former file's sample
        self.receive(ALT)
        self.receive(changed, include=False)
        self.assertEqual(self.peer()["t"], "-")
        self.receive(changed)
        self.assertEqual(self.peer()["t"], "0:18.8")
        self.receive(changed, include=False)  # identical raw Set.file is still a fresh open
        self.assertEqual(self.peer()["t"], "-")

    def test_malformed_control_only_expiration_projection_and_logging(self):
        self.receive(ALT, {"p": 59., "s": 2., "x": False})
        self.now += 1
        self.assertEqual(self.peer()["t"], "1:00.2")  # clamp to advertised duration
        self.receive(ALT, {"p": 12., "s": 1., "x": True})
        self.now += 8
        self.assertEqual(self.peer()["t"], "0:12.0")
        self.assertEqual(sum("Peer playback time received" in a[1] for a in self.logs), 1)
        self.now += 17  # exactly 25s old
        self.assertEqual(self.peer()["t"], "-")
        for bad in ({"p": math.nan, "s": 1., "x": True}, {"p": 10, "s": 0, "x": True},
                    {"p": 10, "s": 1., "x": "false"}, {"p": 10, "s": 1.},
                    {"p": ALT["duration"] + 1.01, "s": 1., "x": True}):
            self.receive(ALT)
            self.receive(ALT, bad)
            self.assertEqual(self.peer()["t"], "-")
        self.receive(ALT, {"p": 13., "s": 1., "x": False})
        self.assertEqual(self.peer()["t"], "0:13.0")
        self.receive(ALT, {"p": 13., "s": 1., "x": True, "sync": {}})
        self.assertEqual(self.peer()["t"], "-")  # old playing time cannot cross a control intent
        self.receive(ALT, {"p": 13., "s": 1., "x": True})
        self.assertEqual(self.peer()["t"], "0:13.0")
        self.assertEqual(self.p.control_calls, [])

    def test_stale_own_file_and_membership_changes(self):
        self.receive(ALT)
        self.p.path = os.path.join("synthetic", "Fargo.S04E02.1080p.mkv")
        self.assertEqual(self.sync.users[0]["displayTitle"], "Fargo S04E02")
        self.p.path = "https://synthetic.invalid/example.mp4?token=synthetic-private"
        self.assertEqual(self.sync.users[0]["displayTitle"], "Online media")
        self.assertEqual(self.peer()["t"], "0:18.8")
        self.assertFalse(self.peer()["comparable"])
        self.sync._msgSet({"user": {"Peer": {"event": {"left": True}}}})
        self.assertNotIn("Peer", self.sync.clocks())
        self.sync._msgList({"synthetic": {"Self": self.user(LOCAL), "Peer": self.user(ALT)}})
        self.assertEqual(self.peer()["t"], "-")
        self.receive(ALT)
        self.sync._msgSet({"user": {"Peer": {"event": {"joined": True}}}})
        self.assertEqual(self.peer()["t"], "-")
        self.receive(ALT)
        self.sync._clearStartSession()
        self.assertEqual(self.peer()["t"], "-")

    def test_legacy_reference_only_for_current_exact_file(self):
        self.sync._users["Peer"] = self.user(LOCAL)
        self.sync._msgState({"playstate": {"position": 19., "paused": True, "setBy": "Peer"}})
        self.assertEqual(self.peer()["t"], "0:19.0")
        self.assertTrue(self.peer()["comparable"])
        self.assertTrue(self.peer()["estimated"])  # room-reference estimate, not a peer beacon
        self.sync._msgList({"synthetic": {"Self": self.user(LOCAL), "Peer": self.user(ALT)}})
        self.assertEqual(self.peer()["t"], "-")
        self.now += 1
        self.sync._msgState({"playstate": {"position": 19., "paused": True, "setBy": "Peer"}})
        self.assertEqual(self.peer()["t"], "-")
        self.assertFalse(self.peer()["comparable"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
