"""Adversarial capture queue tests using fake native mpv replies, not playback."""
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QSize
from PySide6.QtGui import QGuiApplication
from goodmpv import paths
paths.use_lib()
from goodmpv.player import MpvItem
from goodmpv.transition_frame import TransitionImageProvider, clear_frames

APP = QGuiApplication.instance() or QGuiApplication([])
A = r"C:\Fixture\Show A.mkv"
B = r"C:\Fixture\Show B.mkv"
RED = {"w": 2, "h": 2, "stride": 8, "format": "bgr0", "data": bytes((0,0,255,0)) * 4}
BLUE = {"w": 2, "h": 2, "stride": 8, "format": "bgr0", "data": bytes((255,0,0,0)) * 4}


class Native:
    def __init__(self):
        self.calls = []
        self.raise_next = False

    def command_async(self, name, mode, callback):
        assert name == "screenshot-raw"
        if self.raise_next:
            self.raise_next = False
            raise RuntimeError("synthetic native submit failure")
        self.calls.append((mode, callback))


class Signal:
    def __init__(self):
        self.events = []
        self.hook = None

    def emit(self, *args):
        self.events.append(args)
        if self.hook:
            self.hook(*args)


class Fake:
    requestTransitionFrame = MpvItem.requestTransitionFrame
    releaseTransitionFrame = MpvItem.releaseTransitionFrame
    _startTransitionCapture = MpvItem._startTransitionCapture
    _finishTransitionCapture = MpvItem._finishTransitionCapture
    _captureIdentity = MpvItem._captureIdentity
    _mediaKey = staticmethod(MpvItem._mediaKey)

    def __init__(self):
        self._alive = True
        self._loadedEntryId = self._eventEntryId = 1
        self._loadedPath = A
        self._pendingSelection = None
        self._transitionWanted = self._transitionInFlight = None
        self._transitionDecoded = Signal()
        self.transitionFrameReady = Signal()
        self.mpv = Native()
        self.zoom = 0.0

    def _zoom(self):
        return self.zoom

    def reply(self, index, node=RED, error=None):
        self.mpv.calls[index][1](error, node)

    def drain(self):
        while self._transitionDecoded.events:
            self._finishTransitionCapture(*self._transitionDecoded.events.pop(0))


class CaptureQueueTests(unittest.TestCase):
    def setUp(self):
        clear_frames()
        self.item = Fake()
        self.provider = TransitionImageProvider()

    def tearDown(self):
        clear_frames()

    def stored(self, token):
        return self.provider.requestImage(token, QSize(), QSize())

    def request(self, token, path=A, endpoint=False):
        self.item.requestTransitionFrame(token, path, endpoint)

    def test_invalid_path_or_pending_never_submits(self):
        self.request("bad", B)
        self.item._pendingSelection = {"entry": 2}
        self.request("pending")
        self.assertEqual(self.item.mpv.calls, [])
        self.assertEqual(self.item.transitionFrameReady.events,
                         [("bad", False, 0, 0), ("pending", False, 0, 0)])

    def test_latest_only_one_native_async_inflight(self):
        self.request("first")
        self.request("second")
        self.request("third", endpoint=True)
        self.assertEqual(len(self.item.mpv.calls), 1)
        self.item.reply(0)
        self.item.drain()
        self.assertEqual(len(self.item.mpv.calls), 2)
        self.assertEqual([c[0] for c in self.item.mpv.calls], ["subtitles", "window"])
        self.assertEqual(self.item.transitionFrameReady.events, [])
        self.assertTrue(self.stored("first").isNull())
        self.assertTrue(self.stored("second").isNull())
        self.item.reply(1, BLUE)
        self.item.drain()
        self.assertEqual(self.item.transitionFrameReady.events, [("third", True, 2, 2)])
        self.assertEqual(self.stored("third").pixelColor(0, 0).getRgb(), (0,0,255,255))

    def test_explicit_release_during_inflight_no_late_store(self):
        self.request("closed")
        self.item.releaseTransitionFrame("closed")
        self.item.reply(0)
        self.item.drain()
        self.assertTrue(self.stored("closed").isNull())
        self.assertEqual(self.item.transitionFrameReady.events, [])
        self.assertIsNone(self.item._transitionInFlight)
        self.request("next")
        self.item.reply(1)
        self.item.drain()
        self.assertFalse(self.stored("next").isNull())

    def test_same_path_different_entry_after_reply_before_gui(self):
        self.request("old")
        self.item.reply(0)
        self.item._eventEntryId = self.item._loadedEntryId = 2
        self.item.drain()
        self.assertTrue(self.stored("old").isNull())
        self.assertEqual(self.item.transitionFrameReady.events, [("old", False, 0, 0)])
        self.request("new")
        self.item.reply(1, BLUE)
        self.item.drain()
        self.assertEqual(self.stored("new").pixelColor(0,0).getRgb(), (0,0,255,255))

    def test_old_event_reply_latest_new_media(self):
        self.request("old")
        self.item._eventEntryId = self.item._loadedEntryId = 3
        self.item._loadedPath = B
        self.request("new", B, True)
        self.item.reply(0)
        self.item.drain()
        self.assertEqual(len(self.item.mpv.calls), 2)
        self.assertTrue(self.stored("old").isNull())
        self.item.reply(1, BLUE)
        self.item.drain()
        self.assertEqual(self.item.transitionFrameReady.events, [("new", True, 2, 2)])

    def test_capture_failure_and_queue_recovery(self):
        self.request("bad")
        self.item.reply(0, error=RuntimeError("synthetic error"))
        self.item.drain()
        self.item.mpv.raise_next = True
        self.request("submit-failed")
        self.assertEqual(self.item.transitionFrameReady.events,
                         [("bad", False, 0, 0), ("submit-failed", False, 0, 0)])
        self.request("okay")
        self.item.reply(1)
        self.item.drain()
        self.assertEqual(self.item.transitionFrameReady.events[-1], ("okay", True, 2, 2))

    def test_ready_signal_reentrancy_does_not_double_submit(self):
        self.request("first")
        def ready(token, okay, w, h):
            if token == "first":
                self.item.releaseTransitionFrame(token)
                self.request("second", endpoint=True)
        self.item.transitionFrameReady.hook = ready
        self.item.reply(0)
        self.item.drain()
        self.assertEqual(len(self.item.mpv.calls), 2)
        self.assertTrue(self.stored("first").isNull())
        self.item.reply(1)
        self.item.drain()
        self.assertEqual(len(self.item.mpv.calls), 2)
        self.assertFalse(self.stored("second").isNull())

    def test_shutdown_or_pending_selection_reject_old_result(self):
        self.request("pending")
        self.item._pendingSelection = {"entry": 2}
        self.item.reply(0)
        self.item.drain()
        self.assertTrue(self.stored("pending").isNull())
        self.item._pendingSelection = None
        self.request("shutdown")
        self.item._alive = False
        self.item.reply(1)
        self.item.drain()
        self.assertTrue(self.stored("shutdown").isNull())

    def test_zoomed_capture_uses_composed_window(self):
        self.item.zoom = 0.5
        self.request("zoom")
        self.assertEqual(self.item.mpv.calls[0][0], "window")


if __name__ == "__main__":
    unittest.main(verbosity=2)
