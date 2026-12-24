"""Manual exact Arabic rechecks and title-page clicks; offline/no GUI or browser."""
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
import tempfile
import threading
import unittest
from unittest.mock import patch

from PySide6.QtCore import Signal

from check_ar_status_queue import Settings, Library, make_paths, await_until, close_service
from check_ar_status_hourly import Clock, query
from goodmpv import subavailability as ar


class ManualTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="goodmpv-ar-manual-")
        self.addCleanup(self.tmp.cleanup)
        self.clock = Clock()
        self.paths = make_paths(self.tmp.name, 3)
        self.settings = Settings(self.tmp.name, "synthetic-key")
        self.library = Library(self.paths)
        self.clock_patch = patch.object(ar, "time", self.clock.module())
        self.clock_patch.start()
        self.addCleanup(self.clock_patch.stop)
        self.cache_patch = patch.object(ar, "AvailabilityCache", side_effect=self.clock.cache)
        self.cache_patch.start()
        self.addCleanup(self.cache_patch.stop)
        gap = patch.object(ar, "_PROVIDER_GAP", 0)
        gap.start()
        self.addCleanup(gap.stop)
        logs = patch.object(ar, "_log")
        self.log = logs.start()
        self.addCleanup(logs.stop)

    def service(self):
        obj = ar.ArabicSubtitleStatus(self.settings, self.library)
        self.addCleanup(close_service, obj)
        return obj

    def test_manual_force_both_stages_and_authoritative_change(self):
        path = self.paths[0]
        replies = ["available", "missing"]
        with patch.object(ar, "probe_embedded", side_effect=["yes", "no", "no"]) as probe, \
                patch.object(ar, "check_arabic", side_effect=lambda *a, **k: replies.pop(0)) as api:
            svc = self.service()
            svc.requestTarget(path, query(1))
            await_until(lambda: not svc._pending)
            self.assertEqual("available", svc.badgeTarget(path, query(1))["state"])
            api.assert_not_called()  # positive auto fast path unchanged
            self.clock.advance(5)
            self.assertTrue(svc.manualRefreshTarget(path, query(1)))
            await_until(lambda: not svc._pending)
            status = svc.badgeTarget(path, query(1))
            self.assertEqual("available", status["state"])
            self.assertEqual(self.clock.now, status["checked"])
            self.assertIn("SubSource: Confirmed\nEmbedded: Not found", status["tip"])
            self.assertEqual(2, probe.call_count)
            self.assertEqual([1], [c.args[1]["episode"] for c in api.call_args_list])
            self.assertFalse(svc.manualRefreshTarget(path, query(1)))
            self.clock.advance(59)
            self.assertFalse(svc.manualRefreshTarget(path, query(1)))
            self.clock.advance(1)
            self.assertTrue(svc.manualRefreshTarget(path, query(1)))
            await_until(lambda: not svc._pending)
            status = svc.badgeTarget(path, query(1))
            self.assertEqual("missing", status["state"])
            self.assertEqual(self.clock.now + 3600, status["retryAt"])
            self.assertEqual([1, 1], [c.args[1]["episode"] for c in api.call_args_list])
            self.assertEqual(3, probe.call_count)
            self.assertEqual("unknown", svc.badgeTarget("", query(2))["state"])

    def test_transient_manual_failure_preserves_positives_and_persistent_timestamp(self):
        path = self.paths[1]
        def online(key, info, release, *, on_unavailable=None):
            if self.clock.mono < 10060:
                return "available"
            on_unavailable("network")
            return "unknown"
        with patch.object(ar, "probe_embedded", side_effect=["yes", "error", "yes"]) as probe, \
                patch.object(ar, "check_arabic", side_effect=online) as api:
            svc = self.service()
            self.assertTrue(svc.manualRefreshTarget(path, query(2)))
            await_until(lambda: not svc._pending)
            self.assertIn("SubSource: Confirmed\nEmbedded: Confirmed", svc.badgeTarget(path, query(2))["tip"])
            self.clock.advance(60)
            self.assertTrue(svc.manualRefreshTarget(path, query(2)))
            await_until(lambda: not svc._pending)
            status = svc.badgeTarget(path, query(2))
            self.assertEqual("available", status["state"])
            self.assertEqual(self.clock.now, status["checked"])
            self.assertIn("SubSource: Confirmed (recheck failed)", status["tip"])
            self.assertIn("Embedded: Confirmed (recheck failed)", status["tip"])
            self.assertEqual(2, api.call_count)
            self.assertEqual(2, probe.call_count)
            close_service(svc)
            restored = self.service()
            restored.requestTarget(path, query(2))
            await_until(lambda: not restored._pending)
            self.assertEqual(status["tip"], restored.badgeTarget(path, query(2))["tip"])
            self.assertEqual(2, api.call_count)
            self.assertEqual(2, probe.call_count)
            # With an established provider cooldown, a manual local recheck
            # remains possible but cannot falsely claim a new online check.
            # Set cooldown for this recreated controller to emulate a recent outage.
            import hashlib
            fp = hashlib.sha256(b"synthetic-key").hexdigest()
            restored._provider_retry[fp] = self.clock.mono + 900
            self.clock.advance(60)
            self.assertTrue(restored.manualRefreshTarget(path, query(2)))
            await_until(lambda: not restored._pending)
            self.assertEqual(2, api.call_count)
            self.assertEqual(3, probe.call_count)
            self.assertIn("SubSource: Confirmed (recheck failed)", restored.badgeTarget(path, query(2))["tip"])
            self.assertIn("Embedded: Confirmed\n", restored.badgeTarget(path, query(2))["tip"])

    def test_coalesce_pending_auto_and_only_fill_skipped_online_stage(self):
        entered, release = threading.Event(), threading.Event()
        path = self.paths[0]
        def probe(*a, **kw):
            entered.set()
            if not release.wait(4):
                raise AssertionError("blocked probe")
            return "yes"
        with patch.object(ar, "probe_embedded", side_effect=probe) as p, \
                patch.object(ar, "check_arabic", return_value="available") as api:
            svc = self.service()
            try:
                svc.requestTarget(path, query(1))
                await_until(entered.is_set)
                self.assertTrue(svc.manualRefreshTarget(path, query(1)))
                self.assertFalse(svc.manualRefreshTarget(path, query(1)))
                release.set()
                await_until(lambda: not svc._pending)
                self.assertEqual(1, p.call_count)
                self.assertEqual(1, api.call_count)
                self.assertIn("SubSource: Confirmed\nEmbedded: Confirmed", svc.badgeTarget(path, query(1))["tip"])
            finally:
                release.set()

    def test_other_slot_inflight_online_check_coalesces_exact_identity(self):
        entered, release = threading.Event(), threading.Event()
        def online(*a, **kw):
            entered.set()
            if not release.wait(4):
                raise AssertionError("blocked online check")
            return "available"
        with patch.object(ar, "probe_embedded", return_value="no") as probe, \
                patch.object(ar, "check_arabic", side_effect=online) as api:
            svc = self.service()
            try:
                svc.requestTarget("", query(3))
                await_until(entered.is_set)
                self.assertTrue(svc.manualRefreshTarget(self.paths[2], query(3)))
                await_until(lambda: probe.call_count == 1)
                release.set()
                await_until(lambda: not svc._pending)
                self.assertEqual(1, api.call_count)
                self.assertEqual("available", svc.badgeTarget(self.paths[2], query(3))["state"])
            finally:
                release.set()

    def test_watched_manual_queue_cancels_without_provider(self):
        class WatchedLibrary(Library):
            changed = Signal()
            def __init__(self, paths):
                super().__init__(paths)
                self.seen = set()
            def isWatched(self, path):
                return path in self.seen
        self.library = WatchedLibrary(self.paths)
        path = self.paths[0]
        entered, release = threading.Event(), threading.Event()
        def probe(*a, **kw):
            entered.set()
            release.wait(4)
            return "no"
        with patch.object(ar, "probe_embedded", side_effect=probe), \
                patch.object(ar, "check_arabic", return_value="available") as api:
            svc = self.service()
            try:
                self.assertTrue(svc.manualRefreshTarget(path, query(1)))
                await_until(entered.is_set)
                self.library.seen.add(path)
                self.library.changed.emit()
                release.set()
                await_until(lambda: not svc._pending)
                self.assertFalse(svc.manualRefreshTarget(path, query(1)))
                api.assert_not_called()
            finally:
                release.set()

    def test_middle_click_exact_worker_latest_only_no_listing(self):
        entered, release = threading.Event(), threading.Event()
        browser = []
        gui_thread = threading.get_ident()
        def resolve(key, info, **kw):
            if info["episode"] == 1:
                entered.set()
                release.wait(4)
                return "https://subsource.net/subtitles/old-title/season-1"
            return "https://subsource.net/subtitles/exact-title/season-1"
        desktop = SimpleNamespace(openUrl=lambda url: browser.append((threading.get_ident(), url.toString())) or True)
        with patch.object(ar, "cached_title_url", return_value=""), \
                patch.object(ar, "resolve_title_url", side_effect=resolve) as resolver, \
                patch.object(ar, "QDesktopServices", desktop), \
                patch.object(ar, "probe_embedded") as probe, \
                patch.object(ar, "check_arabic") as api:
            svc = self.service()
            try:
                self.assertTrue(svc.openTitleTarget("", query(1)))
                await_until(entered.is_set)
                self.assertFalse(svc.openTitleTarget("", query(1)))
                # Different exact episode, latest explicit click wins.
                self.assertTrue(svc.openTitleTarget("", query(2)))
                release.set()
                await_until(lambda: svc._link_pending is None)
                self.assertEqual([(gui_thread, "https://subsource.net/subtitles/exact-title/season-1")], browser)
                self.assertEqual([1, 2], [c.args[1]["episode"] for c in resolver.call_args_list])
                api.assert_not_called()
                probe.assert_not_called()
                with patch.object(ar, "cached_title_url", return_value="https://subsource.net/subtitles/exact-title/season-1"):
                    self.assertFalse(svc.openTitleTarget("", query(2)))  # rapid duplicate
                with patch.object(ar, "cached_title_url", return_value="https://evil.example/"):
                    # Invalid result may resolve again, but never open unverified cache.
                    self.assertTrue(svc.openTitleTarget("", query(3)))
                    await_until(lambda: svc._link_pending is None)
                    self.assertEqual(1, len(browser))
            finally:
                release.set()


if __name__ == "__main__":
    unittest.main(verbosity=2)
