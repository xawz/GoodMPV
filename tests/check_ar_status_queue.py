"""Focused headless Qt checks for bounded Arabic status work and stale results.

Run: python -B tests/check_ar_status_queue.py
No GUI, real provider calls, media playback, or user's settings.
"""
from collections import Counter
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QObject, Signal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv import subavailability

APP = QCoreApplication.instance() or QCoreApplication([])


class Settings(QObject):
    valueChanged = Signal(str, "QVariant")

    def __init__(self, folder, token=""):
        super().__init__()
        self.folder = folder
        self.values = {"firstRun": False, "ssKey": token}

    def get(self, key):
        return self.values.get(key)

    def token(self, token):
        self.values["ssKey"] = token
        self.valueChanged.emit("ssKey", token)


class Library(QObject):
    scanningChanged = Signal()

    def __init__(self, paths):
        super().__init__()
        self.scanning = False
        self._byPath = {
            p: dict(kind="episode", show="Synthetic", season=1, episode=i + 1,
                    file=Path(p).name, path=p)
            for i, p in enumerate(paths)
        }


def make_paths(folder, n):
    out = []
    for i in range(n):
        p = Path(folder) / f"Synthetic.S01E{i+1:02d}.mkv"
        p.write_bytes(b"stat fixture only")
        out.append(str(p))
    return out


def await_until(predicate, seconds=5):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        APP.processEvents()
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("timeout waiting for requested work")


def close_service(service):
    service.close()
    for worker in service._workers:
        worker.join(timeout=2)
    APP.processEvents()


class QueueTests(unittest.TestCase):
    def test_queue_worker_limit_dedup_and_nonblocking_close(self):
        with tempfile.TemporaryDirectory(prefix="goodmpv-ar-queue-") as folder:
            paths = make_paths(folder, 48)
            settings = Settings(folder)
            library = Library(paths)
            gate = threading.Event()
            lock = threading.Lock()
            seen = Counter()
            running = peak = 0

            def blocked_probe(path, *, report_errors=False):
                nonlocal running, peak
                self.assertTrue(report_errors)
                with lock:
                    seen[path] += 1
                    running += 1
                    peak = max(peak, running)
                try:
                    if not gate.wait(5):
                        raise AssertionError("probe was not released")
                    return "yes"
                finally:
                    with lock:
                        running -= 1

            with patch.object(subavailability, "probe_embedded", side_effect=blocked_probe), \
                    patch.object(subavailability, "check_arabic", side_effect=AssertionError("unexpected API")) as provider:
                svc = subavailability.ArabicSubtitleStatus(settings, library)
                try:
                    svc.request(paths[0])
                    svc.request(paths[1])
                    await_until(lambda: running == 2)
                    for _ in range(20):
                        svc.request(paths[0])
                        svc.request(paths[1])
                    for p in paths[2:]:
                        svc.request(p)
                    self.assertEqual(len(svc._pending), 26)
                    self.assertEqual(svc._queue.qsize(), 24)
                    self.assertEqual(len(seen), 2)
                    self.assertEqual(max(seen.values()), 1)
                    gate.set()
                    await_until(lambda: not svc._pending)
                    self.assertEqual(len(seen), 26)
                    self.assertEqual(peak, 2)
                    self.assertTrue(all(n == 1 for n in seen.values()))
                    self.assertTrue(all(svc.badge(p)["state"] == "available" for p in seen))
                    provider.assert_not_called()

                    # An initially rejected request can be admitted after the
                    # queue drains. Closing while its worker is blocked must not wait.
                    rejected = next(p for p in paths if p not in seen)
                    gate.clear()
                    svc.request(rejected)
                    await_until(lambda: seen.get(rejected) == 1)
                    before = time.monotonic()
                    svc.close()
                    self.assertLess(time.monotonic() - before, 1.5)
                    self.assertEqual(svc._queue.qsize(), 0)
                    gate.set()
                finally:
                    gate.set()
                    close_service(svc)

    def test_provider_failure_backoff_and_credential_recovery(self):
        with tempfile.TemporaryDirectory(prefix="goodmpv-ar-backoff-") as folder:
            paths = make_paths(folder, 4)
            settings = Settings(folder, "fake-failing-key")
            library = Library(paths)
            def provider(key, info, release_name, *, on_unavailable=None, **kw):
                if key == "fake-failing-key":
                    on_unavailable("network")
                    return "unknown"
                return "missing"
            with patch.object(subavailability, "probe_embedded", return_value="no"), \
                    patch.object(subavailability, "check_arabic", side_effect=provider) as api, \
                    patch.object(subavailability, "_PROVIDER_GAP", 0):
                svc = subavailability.ArabicSubtitleStatus(settings, library)
                try:
                    for p in paths:
                        svc.request(p)
                    await_until(lambda: not svc._pending)
                    self.assertEqual(api.call_count, 1)
                    # Only the attempted failing request is red. Other
                    # queued targets skipped by the provider cooldown have
                    # no attempted online result and remain neutral.
                    failed_path = paths[api.call_args.args[1]["episode"] - 1]
                    self.assertEqual(svc.badge(failed_path)["state"], "error")
                    self.assertEqual(svc.badge(failed_path)["tip"].splitlines()[0], "SubSource: Error")
                    self.assertTrue(all(svc.badge(p)["state"] == "unknown"
                                        for p in paths if p != failed_path))
                    # A new credential may retry the actual error immediately
                    # rather than inherit the old credential's backoff.
                    settings.token("fake-working-key")
                    svc.request(failed_path)
                    await_until(lambda: not svc._pending)
                    self.assertEqual(api.call_count, 2)
                    self.assertEqual(svc.badge(failed_path)["state"], "missing")
                finally:
                    close_service(svc)

    def test_replacement_during_inflight_probe_cannot_inherit_positive(self):
        with tempfile.TemporaryDirectory(prefix="goodmpv-ar-stale-") as folder:
            path = make_paths(folder, 1)[0]
            settings = Settings(folder, "fake-key")
            library = Library([path])
            entered = threading.Event()
            finish = threading.Event()
            count = 0
            def probe(_, *, report_errors=False):
                nonlocal count
                self.assertTrue(report_errors)
                count += 1
                if count == 1:
                    entered.set()
                    if not finish.wait(5):
                        raise AssertionError("probe was not released")
                    return "yes"
                return "no"
            with patch.object(subavailability, "probe_embedded", side_effect=probe), \
                    patch.object(subavailability, "check_arabic", return_value="missing") as api:
                svc = subavailability.ArabicSubtitleStatus(settings, library)
                try:
                    svc.request(path)
                    self.assertTrue(entered.wait(3))
                    with open(path, "ab") as f:
                        f.write(b"replacement bytes")
                    finish.set()
                    await_until(lambda: not svc._pending)
                    self.assertEqual(svc.badge(path)["state"], "unknown")
                    api.assert_not_called()
                    svc.refresh(path)
                    await_until(lambda: not svc._pending)
                    self.assertEqual(svc.badge(path)["state"], "missing")
                    self.assertEqual(count, 2)
                    self.assertEqual(api.call_count, 1)
                finally:
                    finish.set()
                    close_service(svc)


if __name__ == "__main__":
    unittest.main(verbosity=2)

