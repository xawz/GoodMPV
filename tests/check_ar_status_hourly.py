"""Focused hourly Arabic absence refresh checks (fake clock, no network/GUI)."""
from collections import Counter
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from check_ar_status_queue import Settings, Library, await_until, close_service
from goodmpv import subavailability as ar
from goodmpv.subavailability_cache import AvailabilityCache


class Clock:
    def __init__(self):
        self.now = 1_780_000_000.0
        self.mono = 10000.0

    def advance(self, seconds):
        self.now += seconds
        self.mono += seconds

    def wall(self):
        return self.now

    def monotonic(self):
        return self.mono

    def module(self):
        # Replace only the controller module's time object. QCore and test
        # harness continue using real monotonic deadlines for asynchronous work.
        return SimpleNamespace(time=self.wall, monotonic=self.monotonic,
                               strftime=time.strftime, localtime=time.localtime)

    def cache(self, path):
        return AvailabilityCache(path, clock=self.wall)


def query(episode):
    return dict(kind="episode", title="Synthetic", year=2020, season=1,
                episode=episode, service_id=9876)


def fixture(folder, n=3):
    paths = []
    for ep in range(1, n + 1):
        path = Path(folder) / f"Synthetic.S01E{ep:02d}.mkv"
        path.write_bytes(b"synthetic stat fixture")
        paths.append(str(path))
    return Library(paths), paths


class HourlyRefreshTests(unittest.TestCase):
    def test_hourly_missing_retry_and_durable_positives(self):
        with tempfile.TemporaryDirectory(prefix="goodmpv-ar-hourly-") as folder:
            clock = Clock()
            settings = Settings(folder, "synthetic-key")
            library, paths = fixture(folder)
            probes, calls = Counter(), Counter()

            def probe(path, **kwargs):
                probes[path] += 1
                return "yes" if path == paths[1] else "no"

            def online(key, info, release, **kwargs):
                ep = info["episode"]
                calls[ep] += 1
                # E01 remains absent at its first hourly recheck; it becomes
                # available at its second hourly check. E03 is already found.
                return "available" if ep == 3 or (ep == 1 and calls[ep] >= 3) else "missing"

            with patch.object(ar, "time", clock.module()), \
                    patch.object(ar, "AvailabilityCache", side_effect=clock.cache), \
                    patch.object(ar, "probe_embedded", side_effect=probe), \
                    patch.object(ar, "check_arabic", side_effect=online), \
                    patch.object(ar, "_PROVIDER_GAP", 0), \
                    patch.object(ar, "_log"):
                service = ar.ArabicSubtitleStatus(settings, library)
                try:
                    def status(ep):
                        return service.badgeTarget(paths[ep - 1], query(ep))

                    # E01 no/no, E02 embedded yes (no online check), E03 online yes.
                    for ep in range(1, 4):
                        service.requestTarget(paths[ep - 1], query(ep))
                    await_until(lambda: not service._pending)
                    self.assertEqual([status(ep)["state"] for ep in range(1, 4)],
                                     ["missing", "available", "available"])
                    self.assertEqual(calls, Counter({1: 1, 3: 1}))
                    self.assertEqual(probes, Counter(paths))
                    original = [status(ep) for ep in range(1, 4)]

                    # Explicit revalidation at 59:59 must not reach the provider
                    # before the negative TTL expires. It also keeps the original
                    # actual check time, rather than renewing it on a cache hit.
                    clock.advance(3599)
                    for ep in range(1, 4):
                        service.refreshTarget(paths[ep - 1], query(ep))
                    await_until(lambda: not service._pending)
                    self.assertEqual([status(ep) for ep in range(1, 4)], original)
                    self.assertEqual(calls, Counter({1: 1, 3: 1}))

                    # At 60:00 exactly the absence is due; a burst of duplicate
                    # revalidations still produces only one provider check.
                    clock.advance(1)
                    for _ in range(10):
                        service.refreshTarget(paths[0], query(1))
                    await_until(lambda: not service._pending)
                    self.assertEqual(calls, Counter({1: 2, 3: 1}))
                    self.assertEqual(status(1)["state"], "missing")
                    self.assertEqual(status(1)["checked"], clock.now)
                    self.assertEqual(status(2), original[1])
                    self.assertEqual(status(3), original[2])
                    for _ in range(4):
                        service.refreshTarget(paths[0], query(1))
                        await_until(lambda: not service._pending)
                    self.assertEqual(calls, Counter({1: 2, 3: 1}))

                    # Ordinary eligible minute-pulse-style request (not force)
                    # next hour retries only the still absent exact episode.
                    clock.advance(3600)
                    for ep in range(1, 4):
                        service.requestTarget(paths[ep - 1], query(ep))
                    await_until(lambda: not service._pending)
                    self.assertEqual(calls, Counter({1: 3, 3: 1}))
                    self.assertEqual(status(1)["state"], "available")
                    self.assertEqual(status(1)["checked"], clock.now)
                    new_positive = status(1)

                    clock.advance(7200)
                    for _ in range(10):
                        for ep in range(1, 4):
                            service.requestTarget(paths[ep - 1], query(ep))
                    await_until(lambda: not service._pending)
                    self.assertEqual(calls, Counter({1: 3, 3: 1}))
                    self.assertEqual(probes, Counter(paths))  # local definitive cache survives
                    self.assertEqual(status(1), new_positive)
                    self.assertEqual(status(2), original[1])
                    self.assertEqual(status(3), original[2])

                    # Another remote episode did not inherit any result; a
                    # count-only unknown target is ineligible for a search.
                    self.assertEqual(service.badgeTarget("", query(4))["state"], "unknown")
                    service.requestTarget("", dict(query(4), episode=0))
                    await_until(lambda: not service._pending)
                    self.assertNotIn(4, calls)
                finally:
                    close_service(service)

    def test_background_only_current_known_missing_and_shared_exact_request(self):
        from PySide6.QtCore import QObject, Signal
        import threading

        class ShowInfo(QObject):
            changed = Signal()

            def __init__(self, current, recent):
                super().__init__()
                self.lists = {"mylist": current, "recent": recent}

            def change(self, current):
                self.lists = dict(self.lists, mylist=current)
                self.changed.emit()

        with tempfile.TemporaryDirectory(prefix="goodmpv-ar-hourly-background-") as folder:
            clock = Clock()
            settings = Settings(folder, "synthetic-key")
            library, paths = fixture(folder, 1)
            calls = Counter()
            entered = threading.Event()
            release = threading.Event()

            def card(ep, path=""):
                return {"arPath": path, "arQuery": query(ep),
                        "arTarget": f"S01E{ep:02d}"}

            def online(key, info, release_name, **kwargs):
                ep = info["episode"]
                calls[ep] += 1
                if ep == 1 and calls[ep] == 2:
                    entered.set()
                    if not release.wait(4):
                        raise AssertionError("fake refresh was not released")
                    return "available"
                return "available" if ep == 2 else "missing"

            mylist = [card(1, paths[0]), card(2), card(3), card(6)]
            info = ShowInfo(mylist, [card(4)])
            with patch.object(ar, "time", clock.module()), \
                    patch.object(ar, "AvailabilityCache", side_effect=clock.cache), \
                    patch.object(ar, "probe_embedded", return_value="no") as probe, \
                    patch.object(ar, "check_arabic", side_effect=online), \
                    patch.object(ar, "_PROVIDER_GAP", 0), \
                    patch.object(ar, "_log"):
                service = ar.ArabicSubtitleStatus(settings, library)
                try:
                    # This scheduler lives in Python and works even with no
                    # Library window. Attaching it does NOT sweep unknown cards.
                    service.startMyListRefresh(info)
                    self.assertTrue(service._mylist_timer.isActive())
                    self.assertEqual(service._mylist_timer.interval(), 60000)
                    service._refreshMyList()
                    await_until(lambda: not service._pending)
                    self.assertEqual(calls, Counter())

                    for ep in (1, 2, 4, 6):
                        service.requestTarget(paths[0] if ep == 1 else "", query(ep))
                    await_until(lambda: not service._pending)
                    self.assertEqual(calls, Counter({1: 1, 2: 1, 4: 1, 6: 1}))
                    self.assertEqual(service.badgeTarget(paths[0], query(1))["state"], "missing")
                    self.assertEqual(service.badgeTarget("", query(2))["state"], "available")

                    # Next episode changes while hidden, leaving old E06
                    # already checked but no longer a current My List target.
                    info.change(mylist[:3] + [card(7)])
                    clock.advance(3599)
                    service._refreshMyList()
                    await_until(lambda: not service._pending)
                    self.assertEqual(calls, Counter({1: 1, 2: 1, 4: 1, 6: 1}))

                    clock.advance(1)
                    service._refreshMyList()
                    await_until(entered.is_set)
                    # A detail request for the same exact remote episode has
                    # a different local slot: it shares the online result.
                    service.requestTarget("", query(1))
                    for _ in range(10):
                        service._refreshMyList()
                    release.set()
                    await_until(lambda: not service._pending)
                    self.assertEqual(calls, Counter({1: 2, 2: 1, 4: 1, 6: 1}))
                    self.assertEqual(service.badgeTarget(paths[0], query(1))["state"], "available")
                    self.assertEqual(service.badgeTarget("", query(1))["state"], "available")
                    self.assertEqual(service.badgeTarget("", query(3))["state"], "unknown")
                    self.assertEqual(service.badgeTarget("", query(7))["state"], "unknown")

                    clock.advance(3600)
                    service._refreshMyList()
                    await_until(lambda: not service._pending)
                    self.assertEqual(calls, Counter({1: 2, 2: 1, 4: 1, 6: 1}))
                    probe.assert_called_once_with(paths[0], report_errors=True)
                finally:
                    release.set()
                    close_service(service)
                    self.assertFalse(service._mylist_timer.isActive())


    def test_due_missing_survives_queued_provider_cooldown_and_stale_removal(self):
        from PySide6.QtCore import QObject, Signal
        import threading

        class ShowInfo(QObject):
            changed = Signal()

        with tempfile.TemporaryDirectory(prefix="goodmpv-ar-hourly-cooldown-") as folder:
            clock = Clock()
            info = ShowInfo()
            card = lambda ep: {"arPath": "", "arQuery": query(ep)}
            info.lists = {"mylist": [card(1), card(3)]}
            entered = threading.Event()
            release = threading.Event()
            calls = Counter()

            def online(key, target, release_name, *, on_unavailable=None, **kwargs):
                ep = target["episode"]
                calls[ep] += 1
                if ep == 2:
                    entered.set()
                    if not release.wait(4):
                        raise AssertionError("fake provider failure was not released")
                    on_unavailable("server")
                    return "unknown"
                return "available" if calls[ep] > 1 else "missing"

            with patch.object(ar, "time", clock.module()), \
                    patch.object(ar, "AvailabilityCache", side_effect=clock.cache), \
                    patch.object(ar, "check_arabic", side_effect=online), \
                    patch.object(ar, "_PROVIDER_GAP", 0), \
                    patch.object(ar, "_log"):
                service = ar.ArabicSubtitleStatus(Settings(folder, "synthetic-key"), Library([]))
                try:
                    service.startMyListRefresh(info)
                    for ep in (1, 3):
                        service.requestTarget("", query(ep))
                    await_until(lambda: not service._pending)
                    original = service.badgeTarget("", query(1))
                    self.assertEqual(original["state"], "missing")
                    clock.advance(3600)

                    # A visible lookup is already inside the provider call.
                    # The hourly refresh is queued before its failure/cooldown
                    # becomes known, and must not forget the pending negative.
                    service.requestTarget("", query(2))
                    await_until(entered.is_set)
                    service._refreshMyList()
                    self.assertEqual(len(service._pending), 3)
                    info.lists = {"mylist": [card(1)]}
                    info.changed.emit()
                    release.set()
                    await_until(lambda: not service._pending)
                    self.assertEqual(calls, Counter({1: 1, 2: 1, 3: 1}))
                    self.assertEqual(service.badgeTarget("", query(1)), original)
                    self.assertEqual(service.badgeTarget("", query(2))["state"], "error")

                    clock.advance(ar._FAILURE_COOLDOWN - 1)
                    service._refreshMyList()
                    self.assertFalse(service._pending)
                    self.assertEqual(calls, Counter({1: 1, 2: 1, 3: 1}))

                    clock.advance(1)
                    service._refreshMyList()
                    await_until(lambda: not service._pending)
                    self.assertEqual(calls, Counter({1: 2, 2: 1, 3: 1}))
                    self.assertEqual(service.badgeTarget("", query(1))["state"], "available")
                    self.assertEqual(service.badgeTarget("", query(3))["state"], "missing")
                finally:
                    release.set()
                    close_service(service)


    def test_previous_day_policy_persisted_negative_is_due_without_migration(self):
        with tempfile.TemporaryDirectory(prefix="goodmpv-ar-hourly-old-") as folder:
            clock = Clock()
            # Seed ordinary on-disk records representing old 24h-policy data.
            # Both would previously be fresh; the new policy must retry only
            # the requested exact expired negative, not unrelated episodes.
            cache = clock.cache(str(Path(folder) / "arabic-subtitles.sqlite3"))
            old = clock.now - 2 * 3600
            for ep in (4, 5):
                cache.put(ar.remote_key(query(ep)), "online", "no", ar._PROVIDER,
                          checked_at=old)
            cache.put(ar.remote_key(query(6)), "online", "yes", ar._PROVIDER,
                      checked_at=old)
            cache.close()
            settings = Settings(folder, "synthetic-key")
            with patch.object(ar, "time", clock.module()), \
                    patch.object(ar, "AvailabilityCache", side_effect=clock.cache), \
                    patch.object(ar, "probe_embedded", side_effect=AssertionError("no local file")) as probe, \
                    patch.object(ar, "check_arabic", return_value="available") as api, \
                    patch.object(ar, "_PROVIDER_GAP", 0), \
                    patch.object(ar, "_log"):
                service = ar.ArabicSubtitleStatus(settings, Library([]))
                try:
                    service.requestTarget("", query(4))
                    service.requestTarget("", query(6))
                    await_until(lambda: not service._pending)
                    api.assert_called_once()
                    self.assertEqual(api.call_args.args[1]["episode"], 4)
                    self.assertEqual(service.badgeTarget("", query(4))["checked"], clock.now)
                    self.assertEqual(service.badgeTarget("", query(6))["checked"], old)
                    self.assertEqual(service.badgeTarget("", query(5))["state"], "unknown")
                    self.assertEqual(service._cache.lookup(ar.remote_key(query(5)), "online",
                                                           ar._PROVIDER).checked_at, old)
                    probe.assert_not_called()
                finally:
                    close_service(service)


if __name__ == "__main__":
    unittest.main(verbosity=2)



