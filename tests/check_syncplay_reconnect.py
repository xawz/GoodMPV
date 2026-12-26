"""Real Qt client and loopback relay only. No account, settings files or Internet."""
import json
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop
from PySide6.QtNetwork import QHostAddress, QTcpServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv import syncplay

APP = QCoreApplication.instance() or QCoreApplication([])


def until(predicate, timeout=2.0):
    end = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > end:
            raise AssertionError("Timed out waiting for loopback test event")
        APP.processEvents(QEventLoop.AllEvents, 5)
        time.sleep(.001)


def spin(seconds):
    end = time.monotonic() + seconds
    until(lambda: time.monotonic() >= end)


class Settings:
    def __init__(self):
        self.values = {"name": "test-nick", "spPass": "fixture-only"}
        self.saves = 0

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value):
        self.values[key] = value

    def save(self):
        self.saves += 1


class Player:
    def __init__(self):
        self.path = "synthetic-S01E01.mkv"
        self.actions = []

    def property(self, key):
        return {"idle": False, "paused": True, "path": self.path, "position": 6.,
                "duration": 3600.}.get(key)

    def setPaused(self, value):
        self.actions.append(("pause", value))

    def seekTo(self, value):
        self.actions.append(("seek", value))

    def setNudge(self, value):
        pass


class Reconnect(unittest.TestCase):
    def setUp(self):
        self.constants = patch.multiple(syncplay, RETRY_DELAYS_MS=(40, 70, 120),
                                       CONNECT_TIMEOUT_MS=1000, RELAY_IDLE_MS=1000)
        self.constants.start()
        self.server = QTcpServer()
        self.assertTrue(self.server.listen(QHostAddress.LocalHost, 0), self.server.errorString())
        self.addr = f"127.0.0.1:{self.server.serverPort()}"
        self.settings = Settings()
        self.c = syncplay.Syncplay(self.settings)
        self.player = Player()
        self.c.attach(self.player)
        self.sockets = []
        self.logs = []
        self.wire_credentials = []
        self.logger = patch.object(syncplay, "_log",
                                   lambda src, message, *a: self.logs.append(message))
        self.logger.start()

    def tearDown(self):
        self.c.leave(quiet=True)
        self.server.close()
        for sock in self.sockets:
            sock.abort()
        self.c.deleteLater()
        self.server.deleteLater()
        APP.sendPostedEvents(None, QEvent.DeferredDelete)
        self.logger.stop()
        self.constants.stop()

    def accept(self, fresh=False, room="room-fixture"):
        if fresh:
            self.c.join(room, self.addr)
        until(self.server.hasPendingConnections)
        peer = self.server.nextPendingConnection()
        self.sockets.append(peer)
        hello = self.message(peer)["Hello"]
        self.assertEqual(hello["room"]["name"], room)
        self.assertEqual(hello["username"], "test-nick")
        self.assertTrue(hello.get("password"))
        self.wire_credentials.append(hello["password"])
        return peer

    def message(self, sock):
        until(sock.canReadLine)
        return json.loads(bytes(sock.readLine()))

    def send(self, sock, msg):
        sock.write(json.dumps(msg).encode() + b"\r\n")
        sock.flush()

    def welcome(self, peer, room="room-fixture", ready=True):
        self.send(peer, {"Hello":{"username":"test-nick", "room":{"name":room}}})
        until(lambda: self.c.state == "in")
        self.assertEqual(self.message(peer), {"Set":{"ready":{"isReady":ready, "manuallyInitiated":False}}})
        self.assertEqual(self.message(peer), {"List":None})
        self.assertEqual(self.message(peer)["Set"]["file"]["name"], self.player.path)

    def test_drop_rejoins_same_target_keeps_readiness_and_current_file(self):
        peer = self.accept(fresh=True)
        self.welcome(peer)
        self.c.toggleReady()
        self.assertFalse(self.message(peer)["Set"]["ready"]["isReady"])
        self.player.path = "different-S01E02.mkv"
        old = self.c._liveSocket
        self.c._users["prior-peer"] = {}
        self.c._clientIgnore = 17
        self.c._pauseAnchor = ("old", 13)
        peer.abort()  # real RemoteHostClosedError followed by disconnected
        until(lambda: self.c.state == "reconnecting")
        self.assertEqual(self.c._retryCount, 1)
        self.assertEqual(self.c.users, [])
        self.assertEqual(self.c._clientIgnore, 0)
        self.assertIsNone(self.c._pauseAnchor)
        self.settings.set("spPass", "different-server-fixture")
        peer2 = self.accept()
        self.welcome(peer2, ready=False)
        self.assertEqual(self.wire_credentials[0], self.wire_credentials[1])
        self.c._transportLost(old, "stale signal")
        self.assertEqual(self.c.state,"in")
        self.assertEqual(self.player.actions, [])
        self.assertEqual(self.settings.saves, 1)
        self.assertTrue(any("rejoined" in v for v in self.logs))
        self.assertFalse(any(private in text for private in ("test-nick","room-fixture","fixture-only",self.player.path) for text in self.logs))

    def test_silent_authenticated_connection_times_out_even_while_paused(self):
        with patch.object(syncplay, "RELAY_IDLE_MS", 100):
            peer = self.accept(fresh=True)
            self.welcome(peer)
            # Valid traffic resets the liveness watchdog independently from playback.
            for _ in range(3):
                spin(.045)
                self.send(peer, {"List":{"room-fixture":{}}})
                spin(.005)
                self.assertEqual(self.c.state, "in")
            until(lambda: self.c.state == "reconnecting")
            self.welcome(self.accept())
        self.assertFalse(self.player.actions)

    def test_silent_greeting_times_out_and_non_hello_does_not_start_playback(self):
        with patch.object(syncplay, "CONNECT_TIMEOUT_MS", 95):
            peer = self.accept(fresh=True)
            self.send(peer, {"State":{"playstate":{"paused":False,"position":12,"doSeek":True}}})
            until(lambda: self.c.state == "reconnecting")
            self.welcome(self.accept())
        self.assertFalse(self.player.actions)

    def test_documented_timeout_retries_but_do_not_retry_protocol_rejection(self):
        peer = self.accept(fresh=True)
        self.welcome(peer)
        self.send(peer, {"Error":{"message":"Connection with server timed out"}})
        until(lambda: self.c.state == "reconnecting")
        second = self.accept()
        self.send(second, {"Error":{"message":"Wrong password"}})
        until(lambda: self.c.state == "off")
        spin(.15)
        self.assertFalse(self.server.hasPendingConnections())
        self.assertIsNone(self.c._retryTimer)
        self.assertIsNone(self.c._wanted)
        self.assertEqual(self.c.status,"Wrong password")

    def test_manual_leave_cancels_backoff_and_leave_during_new_handshake(self):
        peer = self.accept(fresh=True)
        self.welcome(peer)
        peer.abort()
        until(lambda: self.c._retryTimer is not None)
        oldtimer = self.c._retryTimer
        self.c.leave()
        self.c._retry(oldtimer)
        spin(.13)
        self.assertFalse(self.server.hasPendingConnections())
        self.assertEqual(self.c.state, "off")
        peer2 = self.accept(fresh=True)
        self.c.leave()
        spin(.13)
        self.assertFalse(self.server.hasPendingConnections())
        self.assertEqual(self.c.state, "off")

    def test_superseding_join_invalidates_old_room_and_timer(self):
        peer = self.accept(fresh=True)
        self.welcome(peer)
        old = self.c._liveSocket
        peer.abort()
        until(lambda: self.c._retryTimer is not None)
        oldtimer = self.c._retryTimer
        peer2 = self.accept(fresh=True, room="new-room")
        self.welcome(peer2, room="new-room")
        self.c._retry(oldtimer)
        self.c._transportLost(old,"stale signal")
        spin(.14)
        self.assertFalse(self.server.hasPendingConnections())
        self.assertEqual(self.c.room, "new-room")
        self.assertEqual(self.c.state, "in")

    def test_cancel_during_connection_state_notification_never_opens_socket(self):
        def cancel():
            if self.c.state == "connecting":
                self.c.leave()
        self.c.changed.connect(cancel)
        self.c.join("room-fixture", self.addr)
        spin(.12)
        self.assertEqual(self.c.state, "off")
        self.assertFalse(self.server.hasPendingConnections())

    def test_cancel_during_welcome_does_not_restart_timers_or_sync_player(self):
        peer = self.accept(fresh=True)
        def cancel():
            if self.c.state == "in":
                self.c.leave()
        self.c.changed.connect(cancel)
        self.send(peer, {"Hello":{"username":"test-nick","room":{"name":"room-fixture"}}})
        until(lambda: self.c.state == "off")
        self.assertFalse(self.c._watch.isActive())
        self.assertFalse(self.c._listTimer.isActive())
        self.assertFalse(self.player.actions)

    def test_flapping_and_refused_connections_use_one_capped_retry_chain(self):
        peer = self.accept(fresh=True)
        self.welcome(peer)
        port = self.server.serverPort()
        self.server.close()
        peer.abort()
        until(lambda: self.c._retryCount >= 4 and self.c._retryTimer is not None, timeout=8.)
        self.assertEqual(self.c._retryTimer.interval(), 120)
        self.assertTrue(self.server.listen(QHostAddress.LocalHost, port))
        peer2 = self.accept()
        self.welcome(peer2)
        peer2.abort()
        until(lambda: self.c._retryTimer is not None)
        self.assertEqual(self.c._retryTimer.interval(), 120)
        peer3 = self.accept()
        self.welcome(peer3)
        self.c._joinedAt -= syncplay.RETRY_STABLE_SEC + 1
        peer3.abort()
        until(lambda: self.c._retryTimer is not None)
        self.assertEqual(self.c._retryTimer.interval(),40)
        self.assertFalse(self.player.actions)


if __name__ == "__main__":
    unittest.main(verbosity=2)
