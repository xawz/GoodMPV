"""Focused compact Arabic subtitle tooltip checks, entirely headless and offline."""
import tempfile
from pathlib import Path
import time
import unittest
from unittest.mock import patch

from check_ar_status_queue import Settings, Library, await_until, close_service
from goodmpv import subavailability as ar


def episode_query(ep):
    return dict(kind="episode", title="Synthetic", year=2020, season=3,
                episode=ep, service_id=771)


def files(folder, n):
    out = []
    for ep in range(1, n + 1):
        path = Path(folder) / f"Synthetic.S03E{ep:02d}.mkv"
        path.write_bytes(b"synthetic stat fixture")
        out.append(str(path))
    lib = Library(out)
    for item in lib._byPath.values():
        item["season"] = 3
    return lib, out


class CompactTooltipTests(unittest.TestCase):
    def assert_tip(self, status, episode, subsource, embedded, stamp=None):
        checked = status["checked"]
        if stamp is not None:
            self.assertEqual(stamp, checked)
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(checked)) if checked else "Never"
        # Hub prepends the exact episode code; the controller owns only the
        # remaining three lines, with no long/redundant descriptions.
        actual = f"S03E{episode:02d}\n" + status["tip"]
        self.assertEqual(actual.splitlines(), [f"S03E{episode:02d}",
                                              f"SubSource: {subsource}",
                                              f"Embedded: {embedded}",
                                              f"Last checked: {when}"])

    def test_positive_partial_both_cached_and_timestamp_stability(self):
        with tempfile.TemporaryDirectory(prefix="goodmpv-ar-tip-") as folder:
            settings = Settings(folder, "fake-key")
            library, paths = files(folder, 4)
            with patch.object(ar, "probe_embedded", return_value="yes") as probe, \
                    patch.object(ar, "check_arabic", side_effect=AssertionError("unexpected API")) as api, \
                    patch.object(ar, "_log"):
                service = ar.ArabicSubtitleStatus(settings, library)
                try:
                    # Embedded positive short-circuits SubSource; don't falsely
                    # claim the online stage was confirmed or missing.
                    service.requestTarget(paths[0], episode_query(1))
                    await_until(lambda: not service._pending)
                    s = service.badgeTarget(paths[0], episode_query(1))
                    self.assertEqual("available", s["state"])
                    self.assert_tip(s, 1, "Not checked", "Confirmed")
                    self.assertGreater(s["checked"], 0)
                    probe.assert_called_once_with(paths[0], report_errors=True)
                    api.assert_not_called()

                    # Real cache records from different stages. The newest
                    # verified check is the timestamp, not the refresh time.
                    start = time.time() - 120
                    for i, local_state in ((1, "yes"), (2, "no"), (3, None)):
                        path, query = paths[i], episode_query(i + 1)
                        target = service._target(path, query)
                        if local_state is not None:
                            ident = ar.file_key(path, Path(path).stat(), target["local_info"], target["release"])
                            service._cache.put(ident, "local", local_state, checked_at=start)
                        service._cache.put(target["online_id"], "online", "yes",
                                           ar._PROVIDER, checked_at=start + 60)
                        service.requestTarget(path, query)
                        await_until(lambda: not service._pending)
                        badge = service.badgeTarget(path, query)
                        self.assertEqual("available", badge["state"])
                        self.assert_tip(badge, i + 1, "Confirmed",
                                        {"yes": "Confirmed", "no": "Not found", None: "Not checked"}[local_state],
                                        start + 60)
                        service.refreshTarget(path, query)
                        await_until(lambda: not service._pending)
                        self.assertEqual(badge, service.badgeTarget(path, query))
                    self.assertEqual(1, probe.call_count)
                    api.assert_not_called()
                finally:
                    close_service(service)

    def test_definitive_absence_unknown_error_and_unchecked_timestamp(self):
        with tempfile.TemporaryDirectory(prefix="goodmpv-ar-tip-error-") as folder:
            settings = Settings(folder, "fake-key")
            library, paths = files(folder, 1)
            def provider(key, info, release_name, *, on_unavailable=None):
                if info["episode"] == 1:
                    return "missing"
                if info["episode"] == 2:
                    return "unknown"
                on_unavailable("server")
                return "unknown"

            with patch.object(ar, "probe_embedded", return_value="no"), \
                    patch.object(ar, "check_arabic", side_effect=provider) as api, \
                    patch.object(ar, "_PROVIDER_GAP", 0), patch.object(ar, "_log"):
                service = ar.ArabicSubtitleStatus(settings, library)
                try:
                    unseen = service.badgeTarget("", episode_query(4))
                    self.assertEqual("unknown", unseen["state"])
                    self.assert_tip(unseen, 4, "Not checked", "Not available", 0)
                    service.requestTarget(paths[0], episode_query(1))
                    await_until(lambda: not service._pending)
                    absent = service.badgeTarget(paths[0], episode_query(1))
                    self.assertEqual("missing", absent["state"])
                    self.assert_tip(absent, 1, "Not found", "Not found")
                    self.assertGreater(absent["checked"], 0)

                    service.requestTarget("", episode_query(2))
                    await_until(lambda: not service._pending)
                    unknown = service.badgeTarget("", episode_query(2))
                    self.assertEqual("unknown", unknown["state"])
                    self.assert_tip(unknown, 2, "Unverified", "Not available")
                    self.assertGreater(unknown["checked"], 0)

                    service.requestTarget("", episode_query(3))
                    await_until(lambda: not service._pending)
                    failed = service.badgeTarget("", episode_query(3))
                    self.assertEqual("error", failed["state"])
                    self.assert_tip(failed, 3, "Error", "Not available")
                    self.assertGreater(failed["checked"], 0)
                    self.assertEqual(3, api.call_count)
                finally:
                    close_service(service)


if __name__ == "__main__":
    unittest.main(verbosity=2)

