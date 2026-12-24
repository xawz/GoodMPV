"""Headless global catalogue search debounce/cache/generation tests (no live API)."""
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QObject, Signal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv import global_search as gs, simkl

APP = QCoreApplication.instance() or QCoreApplication([])


class Settings(QObject):
    valueChanged = Signal(str, "QVariant")

    def __init__(self, client="fixture-client", token=""):
        super().__init__()
        self.values = {"skClient": client, "simklToken": token}

    def set(self, key, value):
        self.values[key] = value
        self.valueChanged.emit(key, value)


class FakeSimkl:
    def __init__(self, settings, allow_token=False):
        self.settings = settings
        self.allow_token = allow_token
        self.token_reads = 0

    def _cid(self):
        return self.settings.values["skClient"]

    def _token(self):
        self.token_reads += 1
        if not self.allow_token:
            raise AssertionError("Public search must not read the account token")
        return self.settings.values["simklToken"]


def wait(predicate, seconds=4):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        APP.processEvents()
        if predicate():
            return
        time.sleep(.005)
    raise AssertionError("timeout waiting for search")


def drain(seconds=.08):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        APP.processEvents()
        time.sleep(.005)


def card(title, sid=1, kind="tv"):
    return dict(title=title, sid=sid, kind=kind, year=2026, poster="", simklRating=8.2)


class GlobalSearchChecks(unittest.TestCase):
    def make(self, client="fixture-client", token="", allow_token=False):
        settings = Settings(client, token)
        with patch.object(gs, "_DEBOUNCE_MS", 25):
            svc = gs.GlobalSearch(settings, FakeSimkl(settings, allow_token))
        self.addCleanup(svc.close)
        return svc, settings

    def test_minimum_debounce_filter_and_cache(self):
        results = [card("First", 1, "tv"), card("Second", 2, "movies"), card("Third", 3, "anime")]
        with patch.object(simkl, "search_catalog", return_value=results) as api:
            svc, _ = self.make()
            svc.search("x", "all")
            drain()
            api.assert_not_called()
            self.assertEqual("idle", svc.state)
            svc.search("First", "all")
            svc.search("  First   Series  ", "all")
            self.assertEqual("loading", svc.state)
            self.assertEqual([], svc.results)
            wait(lambda: svc.state == "ready")
            api.assert_called_once_with("fixture-client", "", "First Series")
            self.assertEqual([1, 2, 3], [r["sid"] for r in svc.results])
            svc.search("First Series", "movies")
            self.assertEqual([2], [r["sid"] for r in svc.results])
            svc.search("First Series", "anime")
            self.assertEqual([3], [r["sid"] for r in svc.results])
            svc.cancel()
            self.assertEqual("", svc.query)
            self.assertEqual([], svc.results)
            svc.request("FIRST SERIES", "tv")
            self.assertEqual("ready", svc.state)  # same exact normalized catalogue cache
            self.assertEqual([1], [r["sid"] for r in svc.results])
            self.assertEqual(1, api.call_count)

    def test_out_of_order_and_cancel_are_generation_safe(self):
        old_entered, old_release, cancel_entered, cancel_release = (threading.Event() for _ in range(4))

        def provider(cid, token, query):
            if query == "older":
                old_entered.set()
                if not old_release.wait(4):
                    raise AssertionError("old worker not released")
            if query == "cancelled":
                cancel_entered.set()
                if not cancel_release.wait(4):
                    raise AssertionError("cancel worker not released")
            return [card(query, {"older": 1, "newer": 2, "cancelled": 3}[query])]

        with patch.object(simkl, "search_catalog", side_effect=provider):
            svc, _ = self.make()
            try:
                svc.search("older", "all")
                wait(old_entered.is_set)
                svc.search("newer", "all")
                wait(lambda: svc._waiting)
                self.assertEqual([], svc.results)
                old_release.set()
                wait(lambda: svc.state == "ready" and svc.results[0]["title"] == "newer")
                wait(lambda: not svc._active)
                self.assertEqual("newer", svc.results[0]["title"])
                svc.search("cancelled", "all")
                wait(cancel_entered.is_set)
                svc.cancel()
                cancel_release.set()
                wait(lambda: not svc._active)
                self.assertEqual("idle", svc.state)
                self.assertEqual([], svc.results)
            finally:
                old_release.set()
                cancel_release.set()

    def test_worker_bound_and_latest_waiting_intent(self):
        gate = threading.Event()
        started = []
        lock = threading.Lock()
        counts = {"running": 0, "peak": 0}

        def provider(cid, token, query):
            with lock:
                started.append(query)
                counts["running"] += 1
                counts["peak"] = max(counts["peak"], counts["running"])
            try:
                if query in ("alpha", "beta") and not gate.wait(4):
                    raise AssertionError("workers not released")
                return [card(query, len(query))]
            finally:
                with lock:
                    counts["running"] -= 1

        with patch.object(simkl, "search_catalog", side_effect=provider):
            svc, _ = self.make()
            try:
                svc.search("alpha", "all")
                wait(lambda: "alpha" in started)
                svc.search("beta", "all")
                wait(lambda: svc._waiting)
                svc.search("gamma", "all")
                wait(lambda: svc._waiting)
                svc.search("newest", "all")
                wait(lambda: svc._waiting)
                self.assertEqual(["alpha"], started)
                gate.set()
                wait(lambda: svc.state == "ready" and svc.results[0]["title"] == "newest")
                self.assertNotIn("beta", started)
                self.assertNotIn("gamma", started)
                self.assertEqual(1, counts["peak"])
            finally:
                gate.set()

    def test_credentials_and_safe_error_backoff(self):
        with (
            patch.object(simkl, "search_catalog", side_effect=simkl.SimklError("unsafe-raw-token", status=429)) as api,
            patch.object(gs, "_log") as log,
        ):
            svc, settings = self.make(client="")
            svc.search("Catalogue", "all")
            self.assertEqual("unavailable", svc.state)
            api.assert_not_called()
            settings.set("skClient", "fixture-client")
            wait(lambda: svc.state == "error")
            self.assertEqual(1, api.call_count)
            self.assertIn("rate limited", svc.message)
            svc.search("Other query", "all")
            wait(lambda: svc.state == "error")
            self.assertEqual(1, api.call_count)  # provider-wide cooldown
            self.assertNotIn("unsafe-raw-token", str(log.call_args_list) + svc.message)
            # An account token change neither invalidates public results nor
            # bypasses cooldown. A different public client has a new scope.
            with patch.object(simkl, "search_catalog", return_value=[card("Public title")]) as recovered:
                settings.set("simklToken", "fixture-signed-in")
                drain()
                self.assertEqual("error", svc.state)
                recovered.assert_not_called()
                settings.set("skClient", "different-public-client")
                wait(lambda: svc.state == "ready")
                recovered.assert_called_once_with("different-public-client", "", "Other query")
                settings.set("simklToken", "")
                drain()
                self.assertEqual("ready", svc.state)
                self.assertEqual(1, recovered.call_count)
            # An authenticated-search-only API is an honest unavailable error,
            # even for users already signed in to account features.
            with patch.object(simkl, "search_catalog", side_effect=simkl.SimklError("unsafe", status=401)) as auth:
                settings.set("simklToken", "fixture-private-token")
                settings.set("skClient", "v2-only-client")
                wait(lambda: svc.state == "error")
                auth.assert_called_once_with("v2-only-client", "", "Other query")
                self.assertIn("public search is unavailable", svc.message)

    def test_explicit_v2_token_fallback_once(self):
        required = simkl.SimklError("unsafe raw response", code="user_token_required", status=401)
        with patch.object(simkl, "search_catalog", side_effect=[required, [card("Exact public title")]]) as api:
            svc, _ = self.make(token="fixture-connected", allow_token=True)
            svc.search("Catalogue", "all")
            wait(lambda: svc.state == "ready")
            self.assertEqual([("fixture-client", "", "Catalogue"),
                              ("fixture-client", "fixture-connected", "Catalogue")],
                             [c.args for c in api.call_args_list])
            self.assertEqual(1, svc._simkl.token_reads)
            svc.cancel()
            svc.search("Catalogue", "tv")
            self.assertEqual("ready", svc.state)
            self.assertEqual(2, api.call_count)
        with patch.object(simkl, "search_catalog", side_effect=required) as api:
            svc, _ = self.make(token="fixture-connected", allow_token=True)
            svc.search("Forbidden title", "all")
            wait(lambda: svc.state == "error")
            self.assertEqual(2, api.call_count)  # never a third attempt
            self.assertEqual(1, svc._simkl.token_reads)
        with patch.object(simkl, "search_catalog", side_effect=required) as api:
            svc, _ = self.make(allow_token=True)
            svc.search("No connected account", "all")
            wait(lambda: svc.state == "error")
            self.assertEqual(1, api.call_count)
            self.assertIn("connected account", svc.message)

    def test_stale_explicit_token_required_never_reads_token(self):
        entered, release = threading.Event(), threading.Event()
        def provider(cid, token, query):
            if query == "older protected":
                entered.set()
                release.wait(4)
                raise simkl.SimklError("unsafe", code="user_token_required", status=403)
            return [card(query, 23)]
        with patch.object(simkl, "search_catalog", side_effect=provider) as api:
            svc, _ = self.make(token="fixture-connected")
            try:
                svc.search("older protected", "all")
                wait(entered.is_set)
                svc.search("newer public", "all")
                wait(lambda: svc._waiting)
                release.set()
                wait(lambda: svc.state == "ready")
                self.assertEqual("newer public", svc.results[0]["title"])
                self.assertEqual(0, svc._simkl.token_reads)
                self.assertEqual(2, api.call_count)
            finally:
                release.set()

    def test_combined_scope_switches_reuse_one_mixed_search(self):
        # All and Simkl scopes use the same remote request API. Library-only
        # cancels remote work; the actual Library filter is separate QML/model.
        results = [card("Show", 1, "tv"), card("Movie", 2, "movies"), card("Anime", 3, "anime")]
        with patch.object(simkl, "search_catalog", return_value=results) as api:
            svc, _ = self.make()
            svc.request("pending query", "all")
            svc.cancel()  # switch to Library before debounce
            drain()
            api.assert_not_called()
            self.assertEqual("idle", svc.state)
            svc.request("combined query", "all")
            wait(lambda: svc.state == "ready")
            self.assertEqual([1, 2, 3], [r["sid"] for r in svc.results])
            svc.request("combined query", "tv")  # type filter, same mixed response
            self.assertEqual([1], [r["sid"] for r in svc.results])
            svc.request("combined query", "tv")  # All -> Simkl, same query/type
            self.assertEqual([1], [r["sid"] for r in svc.results])
            svc.cancel()  # Library only
            self.assertEqual([], svc.results)
            svc.request("combined query", "movies")  # back to All, cached data
            self.assertEqual("ready", svc.state)
            self.assertEqual([2], [r["sid"] for r in svc.results])
            self.assertEqual(1, api.call_count)

    def test_scope_return_uses_inflight_same_query_without_duplicate(self):
        entered, release = threading.Event(), threading.Event()
        def provider(cid, token, query):
            entered.set()
            if not release.wait(4):
                raise AssertionError("worker not released")
            return [card("Exact", 23)]
        with patch.object(simkl, "search_catalog", side_effect=provider) as api:
            svc, settings = self.make()
            try:
                svc.request("combined query", "all")
                wait(entered.is_set)
                svc.cancel()
                self.assertEqual("idle", svc.state)
                self.assertEqual([], svc.results)
                settings.set("simklToken", "irrelevant-private-token")
                svc.request("combined query", "tv")
                wait(lambda: svc._waiting)
                self.assertEqual([], svc.results)
                release.set()
                wait(lambda: svc.state == "ready")
                self.assertEqual([23], [r["sid"] for r in svc.results])
                self.assertEqual(1, api.call_count)
                self.assertEqual(0, svc._simkl.token_reads)
            finally:
                release.set()

    def test_library_only_cancels_explicit_auth_fallback(self):
        entered, release = threading.Event(), threading.Event()
        def provider(cid, token, query):
            entered.set()
            if not release.wait(4):
                raise AssertionError("worker not released")
            raise simkl.SimklError("unsafe", code="user_token_required", status=401)
        with patch.object(simkl, "search_catalog", side_effect=provider) as api:
            svc, _ = self.make(token="synthetic-account-token")
            try:
                svc.request("protected catalogue", "all")
                wait(entered.is_set)
                svc.cancel()  # Library only prior to auth-required response
                release.set()
                wait(lambda: not svc._active)
                self.assertEqual("idle", svc.state)
                self.assertEqual([], svc.results)
                self.assertEqual(0, svc._simkl.token_reads)
                self.assertEqual(1, api.call_count)
            finally:
                release.set()

    def test_equivalent_query_edit_notifies_without_repeating_error(self):
        with patch.object(simkl, "search_catalog", side_effect=simkl.SimklError("synthetic", status=503)) as api:
            svc, _ = self.make()
            svc.request("combined query", "all")
            wait(lambda: svc.state == "error")
            events = []
            svc.changed.connect(lambda: events.append(svc.query))
            svc.request("COMBINED QUERY", "all")
            self.assertEqual("COMBINED QUERY", svc.query)
            self.assertEqual(["COMBINED QUERY"], events)
            self.assertEqual("error", svc.state)
            self.assertEqual(1, api.call_count)

    def test_exact_card_validation(self):
        good = card("Exact", 7, "tv")
        self.assertEqual([7], [r["sid"] for r in gs._cards([
            good, good, card("Bad", -1), card("Bad", 1, "invalid"), card("Bad", True)
        ])])
        with self.assertRaises(ValueError):
            gs._cards([card("Bad", -1)])


if __name__ == "__main__":
    unittest.main(verbosity=2)

