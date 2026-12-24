"""Headless checks for exact pathless My List episodes and safe console diagnostics."""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from check_ar_status_queue import Settings, Library, make_paths, await_until, close_service
from goodmpv import subavailability as ar


def query(ep):
    return {"kind": "episode", "title": "Synthetic", "year": 2020,
            "season": 1, "episode": ep, "service_id": 777}


class RemoteTargetTests(unittest.TestCase):
    def test_pathless_exact_episodes_cache_and_log(self):
        with tempfile.TemporaryDirectory(prefix="goodmpv-ar-remote-") as folder:
            token = "fake-secret-only-for-tests"
            settings = Settings(folder, token)
            library = Library([])
            entered, release = threading.Event(), threading.Event()

            def provider(key, info, release_name, **kw):
                self.assertEqual(token, key)
                self.assertEqual("", release_name)  # no invented release
                self.assertEqual("Synthetic", info["title"])
                if info["episode"] == 1:
                    entered.set()
                    self.assertTrue(release.wait(5))
                    return "available"
                return "missing"

            with patch.object(ar, "check_arabic", side_effect=provider) as api, \
                    patch.object(ar, "probe_embedded", side_effect=AssertionError("no local path")) as probe, \
                    patch.object(ar, "_PROVIDER_GAP", 0), patch.object(ar, "_log") as log:
                svc = ar.ArabicSubtitleStatus(settings, library)
                try:
                    svc.requestTarget("", query(1))
                    self.assertTrue(entered.wait(3))
                    for _ in range(10):
                        svc.requestTarget("", query(1))
                    svc.requestTarget("", query(2))
                    self.assertNotEqual("available", svc.badgeTarget("", query(2))["state"])
                    release.set()
                    await_until(lambda: not svc._pending)
                    self.assertEqual("available", svc.badgeTarget("", query(1))["state"])
                    self.assertEqual(["SubSource: Confirmed", "Embedded: Not available"], svc.badgeTarget("", query(1))["tip"].splitlines()[:2])
                    self.assertEqual("missing", svc.badgeTarget("", query(2))["state"])
                    self.assertEqual(2, api.call_count)
                    probe.assert_not_called()
                    svc.requestTarget("", {"kind": "episode", "title": "Synthetic"})
                    self.assertFalse(svc._pending)
                    self.assertEqual("unknown", svc.badgeTarget("", {"kind": "episode", "title": "Synthetic"})["state"])
                    lines = "\n".join(str(c.args) for c in log.call_args_list)
                    self.assertIn("Synthetic S01E01", lines)
                    self.assertIn("SubSource found", lines)
                    self.assertIn("SubSource not found", lines)
                    self.assertNotIn(token, lines)
                    self.assertNotIn(folder, lines)
                finally:
                    release.set()
                    close_service(svc)
                restored = ar.ArabicSubtitleStatus(settings, library)
                try:
                    restored.requestTarget("", query(1))
                    restored.requestTarget("", query(2))
                    await_until(lambda: not restored._pending)
                    self.assertEqual("available", restored.badgeTarget("", query(1))["state"])
                    self.assertEqual("missing", restored.badgeTarget("", query(2))["state"])
                    self.assertEqual(2, api.call_count)
                finally:
                    close_service(restored)

    def test_mismatched_local_episode_cannot_inherit_green(self):
        with tempfile.TemporaryDirectory(prefix="goodmpv-ar-remote-local-") as folder:
            path = make_paths(folder, 1)[0]
            settings = Settings(folder, "fake-token")
            library = Library([path])
            with patch.object(ar, "probe_embedded", return_value="yes") as probe, \
                    patch.object(ar, "check_arabic", return_value="missing") as api, \
                    patch.object(ar, "_PROVIDER_GAP", 0), patch.object(ar, "_log") as log:
                svc = ar.ArabicSubtitleStatus(settings, library)
                try:
                    svc.requestTarget(path, query(1))
                    await_until(lambda: not svc._pending)
                    self.assertEqual("available", svc.badgeTarget(path, query(1))["state"])
                    probe.assert_called_once_with(path, report_errors=True)
                    api.assert_not_called()
                    svc.requestTarget(path, query(2))  # same path is E01, not E02
                    await_until(lambda: not svc._pending)
                    self.assertEqual("missing", svc.badgeTarget(path, query(2))["state"])
                    self.assertEqual(1, probe.call_count)
                    self.assertEqual(1, api.call_count)
                    self.assertEqual(2, api.call_args.args[1]["episode"])
                    lines = "\n".join(str(c.args) for c in log.call_args_list)
                    self.assertIn("embedded yes", lines)
                    self.assertNotIn(path, lines)
                    self.assertNotIn("fake-token", lines)
                finally:
                    close_service(svc)

    def test_safe_provider_failure_category_and_backoff(self):
        with tempfile.TemporaryDirectory(prefix="goodmpv-ar-remote-error-") as folder:
            secret = "fake-provider-key"
            settings = Settings(folder, secret)
            library = Library([])
            def provider(key, info, release_name, *, on_unavailable=None):
                on_unavailable("auth")
                return "unknown"
            with patch.object(ar, "check_arabic", side_effect=provider) as api, \
                    patch.object(ar, "_PROVIDER_GAP", 0), patch.object(ar, "_log") as log:
                svc = ar.ArabicSubtitleStatus(settings, library)
                try:
                    svc.requestTarget("", query(1))
                    await_until(lambda: not svc._pending)
                    svc.requestTarget("", query(2))
                    await_until(lambda: not svc._pending)
                    self.assertEqual("error", svc.badgeTarget("", query(1))["state"])
                    self.assertEqual("SubSource: Error", svc.badgeTarget("", query(1))["tip"].splitlines()[0])
                    self.assertEqual("unknown", svc.badgeTarget("", query(2))["state"])
                    self.assertEqual(1, api.call_count)
                    lines = "\n".join(str(c.args) for c in log.call_args_list)
                    self.assertIn("authentication refused", lines)
                    self.assertIn("provider cooldown", lines)
                    self.assertNotIn(secret, lines)
                    self.assertNotIn(folder, lines)
                finally:
                    close_service(svc)


    def test_item_http_error_is_red_without_global_cooldown(self):
        with tempfile.TemporaryDirectory(prefix="goodmpv-ar-http-error-") as folder:
            settings = Settings(folder, "fake-token")
            library = Library([])
            def provider(key, info, release_name, *, on_unavailable=None):
                if info["episode"] == 1:
                    on_unavailable("not-reachable")
                    return "unknown"
                if info["episode"] == 2:
                    return "missing"
                return "unknown"
            with patch.object(ar, "check_arabic", side_effect=provider) as api, \
                    patch.object(ar, "_PROVIDER_GAP", 0):
                svc = ar.ArabicSubtitleStatus(settings, library)
                try:
                    for ep in (1, 2, 3):
                        svc.requestTarget("", query(ep))
                    await_until(lambda: not svc._pending)
                    self.assertEqual("error", svc.badgeTarget("", query(1))["state"])
                    self.assertEqual("SubSource: Error", svc.badgeTarget("", query(1))["tip"].splitlines()[0])
                    self.assertEqual("missing", svc.badgeTarget("", query(2))["state"])
                    self.assertEqual("unknown", svc.badgeTarget("", query(3))["state"])
                    self.assertEqual(3, api.call_count)
                finally:
                    close_service(svc)
                restored = ar.ArabicSubtitleStatus(settings, library)
                try:
                    restored.requestTarget("", query(1))
                    await_until(lambda: not restored._pending)
                    self.assertEqual("error", restored.badgeTarget("", query(1))["state"])
                    self.assertEqual("SubSource: Error", restored.badgeTarget("", query(1))["tip"].splitlines()[0])
                    self.assertEqual(3, api.call_count)
                finally:
                    close_service(restored)

    def test_local_probe_error_and_positive_precedence(self):
        with tempfile.TemporaryDirectory(prefix="goodmpv-ar-local-error-") as folder:
            paths = make_paths(folder, 2)
            settings = Settings(folder, "fake-token")
            library = Library(paths)
            def provider(key, info, release_name, **kw):
                return "available" if info["episode"] == 2 else "missing"
            with patch.object(ar, "probe_embedded", return_value="error"), \
                    patch.object(ar, "check_arabic", side_effect=provider), patch.object(ar, "_PROVIDER_GAP", 0):
                svc = ar.ArabicSubtitleStatus(settings, library)
                try:
                    for path in paths:
                        svc.request(path)
                    await_until(lambda: not svc._pending)
                    self.assertEqual("error", svc.badge(paths[0])["state"])
                    self.assertEqual("Embedded: Error", svc.badge(paths[0])["tip"].splitlines()[1])
                    self.assertEqual("available", svc.badge(paths[1])["state"])
                finally:
                    close_service(svc)

    def test_missing_key_and_ambiguous_local_neutral(self):
        with tempfile.TemporaryDirectory(prefix="goodmpv-ar-neutral-") as folder:
            path = make_paths(folder, 1)[0]
            settings = Settings(folder)
            library = Library([path])
            with patch.object(ar, "probe_embedded", return_value="unknown"), \
                    patch.object(ar, "check_arabic", side_effect=AssertionError("no key")) as api:
                svc = ar.ArabicSubtitleStatus(settings, library)
                try:
                    svc.request(path)
                    svc.requestTarget("", query(2))
                    await_until(lambda: not svc._pending)
                    self.assertEqual("unknown", svc.badge(path)["state"])
                    self.assertEqual("unknown", svc.badgeTarget("", query(2))["state"])
                    api.assert_not_called()
                finally:
                    close_service(svc)


if __name__ == "__main__":
    unittest.main(verbosity=2)

