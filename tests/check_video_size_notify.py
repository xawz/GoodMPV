"""Actual MpvItem Qt property notification checks with a fake mpv core.

No renderer, GUI window, user settings, real media, or network.
"""
from pathlib import Path
import sys
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv.paths import use_lib
use_lib()  # Import the mpv bindings, but never create a real core.
from goodmpv import player

APP = QCoreApplication.instance() or QCoreApplication([])


class FakeMPV:
    def __init__(self):
        self.observers = {}
        self.events = {}
        self.options = {}
        self.values = {"path": "", "idle-active": True, "video-params": None}
        self.commands = []
        self.terminated = False

    def observe_property(self, name, callback):
        self.observers[name] = callback

    def event_callback(self, name):
        def register(callback):
            self.events[name] = callback
            return callback
        return register

    def __getitem__(self, name):
        return self.values.get(name)

    def _get_property(self, name):
        return self.values.get(name)

    def command(self, *args):
        self.commands.append(args)

    def __setitem__(self, name, value):
        self.options[name] = value

    def terminate(self):
        self.terminated = True


class SizeNotifyTests(unittest.TestCase):
    def setUp(self):
        self.core = FakeMPV()
        with patch.object(player.mpv, "MPV", return_value=self.core):
            self.item = player.MpvItem()
        self.dimensions, self.general, self.clock, self.tracks = [], [], [], []
        self.item.videoSizeChanged.connect(lambda: self.dimensions.append(list(self.item.property("videoSize"))))
        self.item.changed.connect(lambda: self.general.append("changed"))
        self.item.timeChanged.connect(lambda: self.clock.append("time"))
        self.item.tracksChanged.connect(lambda: self.tracks.append("track"))
        self.fits = []
        self.item.videoFitRequested.connect(lambda w, h: self.fits.append((threading.get_ident(), w, h)))

    def tearDown(self):
        self.item.shutdown()
        APP.processEvents()
        self.assertTrue(self.core.terminated)

    def apply(self, name, value):
        # Real production slot; no substituted computation/notification.
        self.item._applyProp(name, value)

    def test_qt_property_dedicated_notify_and_unrelated_observers(self):
        mo = self.item.metaObject()
        prop = mo.property(mo.indexOfProperty("videoSize"))
        self.assertEqual(b"videoSizeChanged", bytes(prop.notifySignal().name()))
        self.apply("video-params", {"w": 1280, "h": 720})
        self.assertEqual([[1280, 720]], self.dimensions)
        for name, value in [
                ("pause", True), ("pause", False), ("volume", 60),
                ("mute", True), ("duration", 3600.0), ("media-title", "Synthetic title"),
                ("filename", "synthetic.mkv"), ("path", "synthetic.mkv"),
                ("video-zoom", 0.5), ("idle-active", False), ("playlist-pos", 1),
                ("seeking", True), ("paused-for-cache", True), ("time-pos", 8.0),
                ("demuxer-cache-time", 3.0), ("aid", 1), ("sid", 2)]:
            self.apply(name, value)
        self.assertEqual([[1280, 720]], self.dimensions)
        self.assertEqual([1280, 720], list(self.item.property("videoSize")))
        self.assertGreater(len(self.general), 0)  # ordinary UI properties still notify
        self.assertEqual(2, len(self.clock))
        self.assertEqual(2, len(self.tracks))
        self.assertEqual([], self.fits)

    def test_only_effective_dimensions_change(self):
        self.assertEqual([0, 0], list(self.item.property("videoSize")))
        # Invalid/zero initial metadata does not trigger a spurious fit.
        self.apply("video-params", {})
        self.apply("video-params", {"w": 0, "h": 0})
        self.apply("video-params", "invalid")
        self.apply("video-params", {"w": float("nan"), "h": 720})
        self.apply("video-params", {"w": "invalid", "h": 480})
        self.assertEqual([], self.dimensions)
        self.apply("video-params", {"w": 720, "h": 480, "dw": 854, "dh": 480, "pixelformat": "yuv420p"})
        self.assertEqual([[854, 480]], self.dimensions)
        # Same effective display size, different coded size or color format.
        self.apply("video-params", {"w": 704, "h": 480, "dw": 854, "dh": 480, "pixelformat": "nv12"})
        self.apply("video-params", {"w": 854, "h": 480, "gamma": "bt.709"})
        self.assertEqual([[854, 480]], self.dimensions)
        self.apply("video-params", {"w": 960, "h": 480})
        self.apply("video-params", {"w": 960, "h": 540})
        self.apply("video-params", None)
        self.apply("video-params", {"w": 0, "h": 0})
        self.apply("video-params", {"w": 960, "h": 540})
        self.assertEqual([[854, 480], [960, 480], [960, 540], [0, 0], [960, 540]], self.dimensions)
        self.assertEqual([960, 540], list(self.item.property("videoSize")))

    def test_actual_loaded_event_requests_fit_for_same_size_media(self):
        gui = threading.get_ident()
        self.apply("video-params", {"w": 1920, "h": 1080})
        self.assertEqual([[1920, 1080]], self.dimensions)

        serial = 0

        def loaded(stale=False):
            # The real mpv event stream provides an exact start-file playlist
            # ID before file-loaded. The current native playlist may already
            # have advanced by the time a queued worker callback arrives.
            nonlocal serial
            serial += 1
            self.core.values.update({"playlist": [{"id": serial}], "playlist-pos": 0})
            entry = serial - 1 if stale else serial

            def worker():
                self.core.events["start-file"](
                    SimpleNamespace(data=SimpleNamespace(playlist_entry_id=entry)))
                self.core.events["file-loaded"](None)

            # Real registration through the mpv decorator on MpvItem; event
            # callback executes on a worker, fit must be emitted on Qt thread.
            th = threading.Thread(target=worker)
            th.start()
            th.join(2)
            self.assertFalse(th.is_alive())
            APP.processEvents()

        for path in ("fixture-one.mkv", "fixture-two.mkv"):
            self.core.values.update(path=path, **{"idle-active": False,
                                    "video-params": {"w": 1920, "h": 1080}})
            self.apply("path", path)
            self.apply("video-params", {"w": 1920, "h": 1080})
            loaded()
        self.assertEqual([(gui, 1920, 1080), (gui, 1920, 1080)], self.fits)
        self.assertEqual([[1920, 1080]], self.dimensions)

        # Fit samples native current media, not the old mirrored dimensions.
        self.core.values.update(path="fixture-three.mkv", **{"video-params": {"w": 1280, "h": 720}})
        loaded()
        self.assertEqual((gui, 1280, 720), self.fits[-1])
        self.assertEqual(3, len(self.fits))
        # Same filename can now be a different playlist entry. A stale
        # file-loaded callback must not certify/fit the new entry.
        loaded(stale=True)
        self.assertEqual(3, len(self.fits))
        # No valid active video: no fit despite a file-loaded callback.
        self.core.values["idle-active"] = True
        loaded()
        self.core.values.update(path="", **{"idle-active": False})
        loaded()
        self.core.values.update(path="fixture-four.mkv", **{"video-params": {"w": 0, "h": 720}})
        loaded()
        self.core.values["video-params"] = None
        loaded()
        self.assertEqual(3, len(self.fits))
        self.assertEqual([[1920, 1080]], self.dimensions)

    def test_real_queued_observer_uses_gui_thread(self):
        seen = []
        self.item.videoSizeChanged.connect(lambda: seen.append(threading.get_ident()))
        gui = threading.get_ident()
        def worker():
            self.core.observers["video-params"]("video-params", {"w": 1920, "h": 1080})
            self.core.observers["pause"]("pause", True)
            self.core.observers["video-params"]("video-params", {"w": 1920, "h": 1080, "gamma": "pq"})
        th = threading.Thread(target=worker)
        th.start()
        th.join(2)
        self.assertFalse(th.is_alive())
        end = time.monotonic() + 2
        while time.monotonic() < end and not self.item.property("paused"):
            APP.processEvents()
            time.sleep(.005)
        APP.processEvents()
        self.assertTrue(self.item.property("paused"))
        self.assertEqual([[1920, 1080]], self.dimensions)
        self.assertEqual([gui], seen)


if __name__ == "__main__":
    unittest.main(verbosity=2)
