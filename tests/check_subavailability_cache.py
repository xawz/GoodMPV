"""Offline unit checks for the Arabic subtitle availability cache."""
import os
from pathlib import Path
import sqlite3
import tempfile
from concurrent.futures import ThreadPoolExecutor
import unittest

from goodmpv.subavailability_cache import (
    AvailabilityCache, file_key, ONLINE_NEGATIVE_TTL, UNKNOWN_TTL, ERROR_TTL,
)


class AvailabilityCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="goodmpv-ar-cache-test-")
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "availability.sqlite"
        self.now = 100_000.0
        self.cache = AvailabilityCache(self.db, clock=lambda: self.now)
        self.addCleanup(self.cache.close)
        self.path = os.path.join(self.temp.name, "Show S01E01.mkv")
        self.info = {"title": "Show", "kind": "episode", "year": 2021, "season": 1, "episode": 1}
        self.key = file_key(self.path, (1024, 123456789), self.info, "Show.S01E01.Release")

    def test_exact_identity_and_canonical_path(self):
        def key(path=self.path, stat=(1024, 123456789), info=self.info, rel="Show.S01E01.Release"):
            return file_key(path, stat, info, rel)

        self.assertEqual(self.key, key(os.path.join(self.temp.name, ".", "Show S01E01.mkv")))
        if os.name == "nt":
            self.assertEqual(self.key, key(self.path.upper()))
        for distinct in [
            key(os.path.join(self.temp.name, "Show S01E02.mkv")),
            key(stat=(1025, 123456789)),
            key(stat=(1024, 123456790)),
            key(info=dict(self.info, episode=2)),
            key(info=dict(self.info, season=2)),
            key(info=dict(self.info, year=2022)),
            key(info=dict(self.info, title="Another Show")),
            key(info=dict(self.info, releaseId="different-id")),
            key(rel="Show.S01E01.OtherRelease"),
        ]:
            self.assertNotEqual(self.key, distinct)
            self.cache.put(self.key, "online", "yes", "provider-a")
            self.assertIsNone(self.cache.lookup(distinct, "online", "provider-a"))
        self.assertEqual("", file_key(self.path, None, self.info, ""))
        self.assertEqual("", file_key(self.path, (-1, 123456789), self.info, ""))
        real_file = Path(self.temp.name) / "test-only.mkv"
        real_file.write_bytes(b"synthetic test")
        st = real_file.stat()
        self.assertEqual(file_key(real_file, st, self.info, "release"),
                         file_key(real_file, (st.st_size, st.st_mtime_ns), self.info, "release"))

    def test_persistent_yes_and_local_no(self):
        token = "test-provider-secret-not-for-storage"
        self.cache.put(self.key, "local", "no", token)
        self.cache.put(self.key, "online", "yes", token)
        self.cache.close()
        self.assertNotIn(token.encode(), self.db.read_bytes())
        restored = AvailabilityCache(self.db, clock=lambda: self.now)
        self.addCleanup(restored.close)
        self.now += 366 * 86400
        self.assertTrue(restored.lookup(self.key, "local", "other-provider").valid)
        self.assertEqual("no", restored.lookup(self.key, "local").state)
        r = restored.lookup(self.key, "online", token)
        self.assertEqual("yes", r.state)
        self.assertTrue(r.valid)
        self.assertEqual(100_000.0, r.checked_at)
        self.assertIsNone(restored.lookup(self.key, "online", "other-provider"))

    def test_online_negative_hourly_ttl(self):
        self.assertEqual(3600, ONLINE_NEGATIVE_TTL)
        self.cache.put(self.key, "local", "no")
        self.cache.put(self.key, "online", "no", "provider")
        other = file_key(self.path, (1024, 123456789), dict(self.info, episode=2), "Show.S01E02.Release")
        self.now += 59 * 60
        self.assertTrue(self.cache.lookup(self.key, "online", "provider").valid)
        self.cache.put(other, "online", "no", "provider")
        self.now += 60
        expired = self.cache.lookup(self.key, "online", "provider")
        self.assertEqual("no", expired.state)
        self.assertFalse(expired.valid)
        self.assertTrue(self.cache.lookup(self.key, "local").valid)
        self.assertTrue(self.cache.lookup(other, "online", "provider").valid)
        self.cache.put(self.key, "online", "yes", "provider")
        self.now += 30 * 86400
        self.assertTrue(self.cache.lookup(self.key, "online", "provider").valid)
        self.assertEqual("no", self.cache.lookup(other, "online", "provider").state)

    def test_existing_negative_uses_new_ttl_after_restart(self):
        # A row written under the former 24-hour policy already has its
        # actual checked_at. Read it with the new one-hour policy unchanged.
        self.cache.put(self.key, "local", "no")
        self.cache.put(self.key, "online", "no", "provider")
        yes_key = file_key(self.path, (1024, 123456789), dict(self.info, episode=2), "Show.S01E02.Release")
        self.cache.put(yes_key, "online", "yes", "provider")
        self.cache.close()
        self.now += 2 * 3600
        restored = AvailabilityCache(self.db, clock=lambda: self.now)
        self.addCleanup(restored.close)
        old = restored.lookup(self.key, "online", "provider")
        self.assertEqual(100_000.0, old.checked_at)
        self.assertEqual("no", old.state)
        self.assertFalse(old.valid)
        self.assertTrue(restored.lookup(self.key, "local").valid)
        self.assertTrue(restored.lookup(yes_key, "online", "provider").valid)

    def test_unknown_backoff_both_stages(self):
        for stage in ("local", "online"):
            self.cache.put(self.key, stage, "unknown", "provider")
        self.now += UNKNOWN_TTL - 1
        for stage in ("local", "online"):
            r = self.cache.lookup(self.key, stage, "provider")
            self.assertEqual("unknown", r.state)
            self.assertTrue(r.valid)
        self.now += 1
        for stage in ("local", "online"):
            self.assertFalse(self.cache.lookup(self.key, stage, "provider").valid)

    def test_error_retry_ttl_reason_and_restart(self):
        for stage in ("local", "online"):
            reason = "local-probe" if stage == "local" else "auth"
            self.cache.put(self.key, stage, "error", "provider", reason=reason)
        self.cache.close()
        restored = AvailabilityCache(self.db, clock=lambda: self.now)
        self.addCleanup(restored.close)
        self.now += ERROR_TTL - 1
        for stage in ("local", "online"):
            r = restored.lookup(self.key, stage, "provider")
            self.assertEqual("error", r.state)
            self.assertEqual("local-probe" if stage == "local" else "auth", r.reason)
            self.assertTrue(r.valid)
        self.assertIsNone(restored.lookup(self.key, "online", "different-credential"))
        self.now += 1
        self.assertFalse(restored.lookup(self.key, "online", "provider").valid)
        restored.put(self.key, "online", "error", "provider", reason="secret-raw-error-message")
        self.assertEqual("", restored.lookup(self.key, "online", "provider").reason)
        restored.close()
        self.assertNotIn(b"secret-raw-error-message", self.db.read_bytes())

    def test_stale_completion_does_not_override_newer_result(self):
        self.cache.put(self.key, "online", "yes", "provider", checked_at=100_001)
        r = self.cache.put(self.key, "online", "no", "provider", checked_at=100_000)
        self.assertEqual("yes", r.state)
        self.assertEqual(100_001, r.checked_at)

    def test_explicit_invalidation_and_provider_isolation(self):
        for provider in ("a", "b"):
            self.cache.put(self.key, "online", "yes", provider)
        self.cache.put(self.key, "local", "yes", "a")
        self.assertEqual(1, self.cache.invalidate(self.key, "online", "a"))
        self.assertIsNone(self.cache.lookup(self.key, "online", "a"))
        self.assertEqual("yes", self.cache.lookup(self.key, "online", "b").state)
        self.assertEqual("yes", self.cache.lookup(self.key, "local", "b").state)
        self.assertEqual(2, self.cache.invalidate(self.key))
        self.assertIsNone(self.cache.lookup(self.key, "local"))
        self.assertIsNone(self.cache.lookup(self.key, "online", "b"))

    def test_row_cap_and_restart(self):
        self.cache.close()
        c = AvailabilityCache(self.db, max_rows=3, clock=lambda: self.now)
        self.addCleanup(c.close)
        keys = []
        for ep in range(1, 7):
            k = file_key(self.path, (1024, 123456789), dict(self.info, episode=ep), str(ep))
            keys.append(k)
            self.now += 1
            c.put(k, "online", "yes", "provider")
        for k in keys[:3]:
            self.assertIsNone(c.lookup(k, "online", "provider"))
        for k in keys[3:]:
            self.assertIsNotNone(c.lookup(k, "online", "provider"))
        c.close()
        with sqlite3.connect(self.db) as db:
            self.assertEqual(3, db.execute("SELECT COUNT(*) FROM ar_availability_v1").fetchone()[0])

    def test_thread_safe_workers(self):
        def work(ep):
            k = file_key(self.path, (1024, 123456789), dict(self.info, episode=ep), str(ep))
            self.cache.put(k, "local", "yes")
            self.cache.put(k, "online", "no", "provider")
            return self.cache.lookup(k, "local"), self.cache.lookup(k, "online", "provider")
        with ThreadPoolExecutor(max_workers=4) as es:
            results = list(es.map(work, range(32)))
        self.assertTrue(all(a.state == "yes" and a.valid and b.state == "no" and b.valid for a, b in results))

    def test_disk_failure_falls_back_to_memory(self):
        # An existing directory cannot be opened as a SQLite file.
        c = AvailabilityCache(self.temp.name, clock=lambda: self.now)
        self.addCleanup(c.close)
        c.put(self.key, "online", "yes", "provider")
        self.assertEqual("yes", c.lookup(self.key, "online", "provider").state)

    def test_missing_stat_is_not_cached(self):
        self.cache.put("", "online", "yes", "provider")
        self.assertIsNone(self.cache.lookup("", "online", "provider"))
        with self.assertRaises(ValueError):
            self.cache.put(self.key, "online", "bad")
        with self.assertRaises(ValueError):
            self.cache.lookup(self.key, "bad")


if __name__ == "__main__":
    unittest.main()

