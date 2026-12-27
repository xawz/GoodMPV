"""Shared Simkl request budget. All network callers enter the same gate.

Only live AUTH V2 rate-limit headers describe the account allowance. Local
counters are diagnostics, not estimates of the provider's daily quota.
https://api.simkl.org/resources/rate-limits
"""
from __future__ import annotations

from collections import Counter, OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
import datetime as dt
import email.utils
import hashlib
import json
import math
import re
import threading
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


_PUBLIC = re.compile(r"^/(?:movies|tv|anime)/[1-9][0-9]*$|^/(?:tv|anime)/episodes/[1-9][0-9]*$")
_DAILY = {"user_limit_exceeded", "app_limit_exceeded"}
_SAFE_CODES = _DAILY | {"rate_limit", "RATE_LIMIT", "client_id_failed"}
_REASONS = ("activity", "lists", "search", "writes", "catalog", "auth", "other", "unchanged")
_CACHE_MAX, _CACHE_BYTES, _ENTRY_BYTES = 128, 24 * 1024 * 1024, 2 * 1024 * 1024


def next_reset(now=None):
    """Epoch seconds of the next America/New_York midnight, through DST.

    Python's Windows distribution need not contain IANA zoneinfo data. Qt
    ships a system-backed named-zone implementation (including DST); use it
    rather than guessing a fixed EST offset or adding an internet dependency.
    """
    now = time.time() if now is None else float(now)
    try:
        ny = ZoneInfo("America/New_York")
        tomorrow = dt.datetime.fromtimestamp(now, ny).date() + dt.timedelta(days=1)
        return dt.datetime.combine(tomorrow, dt.time(), ny).timestamp()
    except (ZoneInfoNotFoundError, ValueError, OSError, OverflowError):
        try:
            from PySide6.QtCore import QDateTime, QTime, QTimeZone
            ny = QTimeZone(b"America/New_York")
            if ny.isValid():
                day = QDateTime.fromSecsSinceEpoch(int(now), ny).date().addDays(1)
                reset = QDateTime(day, QTime(0, 0), ny)
                if reset.isValid():
                    return float(reset.toSecsSinceEpoch())
        except (ImportError, AttributeError, ValueError, TypeError, RuntimeError, OverflowError):
            pass
    return None


def header_retry(headers, now=None):
    now = time.time() if now is None else float(now)
    try:
        raw = str(headers.get("Retry-After", "")).strip()
        value = float(raw) if re.fullmatch(r"[0-9]{1,8}", raw) else email.utils.parsedate_to_datetime(raw).timestamp() - now
        return max(0.0, min(value, 26 * 3600.0)) if math.isfinite(value) else 0.0
    except (AttributeError, TypeError, ValueError, OverflowError):
        return 0.0


def _integer_header(headers, name):
    try:
        v = str(headers.get(name, "")).strip()
        return int(v) if re.fullmatch(r"[0-9]{1,10}", v) else None
    except (AttributeError, ValueError, OverflowError):
        return None


def exempt(method, path):
    return method == "GET" and bool(_PUBLIC.fullmatch(path) or path == "/redirect")


def reason_for(method, path):
    if path == "/sync/activities":
        return "activity"
    if path.startswith("/sync/") and method == "GET":
        return "lists"
    if path.startswith("/search/"):
        return "search"
    if path.startswith("/oauth/") or path.startswith("/oauth2/") or path == "/users/settings":
        return "auth"
    if method != "GET":
        return "writes"
    return "catalog" if exempt(method, path) else "other"


def _digest(value):
    return hashlib.sha256(str(value or "").encode("utf-8", "surrogatepass")).digest()


class BudgetBlocked(Exception):
    status = 429

    def __init__(self, code, retry):
        self.code, self.retry_after = code, max(0.0, float(retry))
        super().__init__({"user_limit_exceeded": "Simkl daily account quota reached; waiting for the reset.",
                          "app_limit_exceeded": "Simkl daily app quota reached; waiting for the reset.",
                          "client_id_failed": "Simkl client temporarily unavailable; waiting before retrying."}.get(
            code, "Simkl requests are temporarily rate limited; waiting before retrying."))


@dataclass
class _Quota:
    limit: int | None = None
    remaining: int | None = None
    observed: float = 0.0
    reset: float | None = None
    until: float = 0.0


class _Ticket:
    def __init__(self, budget, method, path, app_scope, user_scope, cache_key):
        self._budget = budget
        self.method, self.path = method, path
        self.app, self.user, self.key = app_scope, user_scope, cache_key
        self.exempt, self.reason = exempt(method, path), reason_for(method, path)
        self.cached = None

    def response(self, headers, status, code=""):
        return self._budget._observe(self, headers, status, code)

    def save(self, raw, parsed):
        if self.key is None:
            return
        # Do not memoize protocol error-shaped objects or incomplete details.
        valid = isinstance(parsed, list) if self.reason == "search" or "/episodes/" in self.path else (
            isinstance(parsed, dict) and bool(parsed.get("title")) and not parsed.get("error"))
        if valid:
            self._budget._store(self.key, raw, self.reason, bool(parsed))


class SimklBudget:
    def __init__(self, wall=time.time, mono=time.monotonic, sleep=time.sleep):
        self._wall, self._mono, self._sleep = wall, mono, sleep
        self._guard = threading.RLock()
        self._serial = threading.Lock()  # one in-flight uncached request, across all backend callers
        self._users, self._apps, self._tokens = OrderedDict(), OrderedDict(), OrderedDict()
        self._cache, self._cache_locks = OrderedDict(), {}
        self._bytes = 0
        self._sent = self._cached = self._blocked = self._edge = self._calendar = 0
        self._reasons, self._cache_reasons = Counter(), Counter()
        self._last_get, self._last_post = -math.inf, -math.inf
        self._burst_until, self._write_until = 0.0, 0.0

    @staticmethod
    def _bound(rows, limit=64):
        while len(rows) > limit:
            rows.popitem(last=False)

    def _get(self, rows, key):
        q = rows.setdefault(key, _Quota())
        rows.move_to_end(key)
        self._bound(rows)
        return q

    def _scope(self, cid, token):
        app = _digest("client\0" + str(cid or ""))
        hashed = _digest("token\0" + str(token)) if token else None
        with self._guard:
            user = self._tokens.get(hashed, hashed) if hashed else None
        return app, user

    def _merge(self, dst, src):
        if src is None:
            return
        if src.observed >= dst.observed and src.limit is not None:
            dst.limit, dst.remaining, dst.observed, dst.reset = src.limit, src.remaining, src.observed, src.reset
        dst.until = max(dst.until, src.until)

    def bind(self, token, user):
        """Link a verified existing account name and token only in memory."""
        if not token or not user:
            return
        hashed, scope = _digest("token\0" + str(token)), _digest("account\0" + str(user).casefold())
        with self._guard:
            old = self._tokens.get(hashed, hashed)
            # Only migrate a token's own observations, not a different account.
            if old == hashed and old != scope:
                self._merge(self._get(self._users, scope), self._users.get(old))
            self._tokens[hashed] = scope
            self._tokens.move_to_end(hashed)
            self._bound(self._tokens)

    def link(self, old_token, new_token):
        """A verified refresh of the same grant must not clear a quota block."""
        if not old_token or not new_token or old_token == new_token:
            return
        old, new = _digest("token\0" + str(old_token)), _digest("token\0" + str(new_token))
        with self._guard:
            scope = self._tokens.get(old, old)
            self._tokens[new] = scope
            self._tokens.move_to_end(new)
            self._bound(self._tokens)

    def _expire(self, q, now):
        if q is not None and q.reset is not None and now >= q.reset:
            # The new day's *actual* remaining number is unknown until a normal
            # counted response arrives. Never refill the display ourselves.
            q.limit = q.remaining = None
            q.observed, q.reset = 0.0, None

    def _wait(self, app, user, now):
        user = self._tokens.get(user, user)
        u, a = self._users.get(user), self._apps.get(app)
        self._expire(u, now)
        self._expire(a, now)
        opts = [(max(0.0, u.until - now), "user_limit_exceeded") if u else (0.0, ""),
                (max(0.0, a.until - now), "app_limit_exceeded") if a else (0.0, "")]
        return max(opts, key=lambda x: x[0])

    def blocked(self, cid, token):
        app, user = self._scope(cid, token)
        with self._guard:
            wait, code = self._wait(app, user, self._wall())
            if wait > 0:
                return wait, code
            wait = max(0.0, self._burst_until - self._mono())
            return (wait, "rate_limit") if wait else (0.0, "")

    def _cache_key(self, method, path, cid, token, query, api):
        if method != "GET" or not (_PUBLIC.fullmatch(path) or path.startswith("/search/")):
            return None
        # Exact URL/credential scope; only hashed identifiers in memory. No
        # user-list state is ever memoized here, and mutations never are.
        try:
            material = json.dumps([api, method, path, sorted((str(k), str(v)) for k, v in (query or {}).items()),
                                   str(cid or ""), str(token or "")], ensure_ascii=False, separators=(",", ":"))
            return _digest(material)
        except (TypeError, ValueError, UnicodeError):
            return None

    def _lookup(self, key, reason):
        if key is None:
            return None
        with self._guard:
            e = self._cache.get(key)
            if not e:
                return None
            if self._mono() >= e[0]:
                self._cache.pop(key)
                self._bytes -= len(e[1])
                return None
            self._cache.move_to_end(key)
            self._cached += 1
            self._cache_reasons[reason] += 1
            return e[1]

    def _store(self, key, raw, reason, found):
        if not isinstance(raw, bytes) or len(raw) > _ENTRY_BYTES:
            return
        # Short coalescing window only for exact catalog details. The existing
        # higher-level disk TTL and exact premiere refresh remain authoritative.
        ttl = (300 if found else 60) if reason == "search" else 60
        with self._guard:
            prior = self._cache.pop(key, None)
            if prior:
                self._bytes -= len(prior[1])
            self._cache[key] = (self._mono() + ttl, raw)
            self._bytes += len(raw)
            while len(self._cache) > _CACHE_MAX or self._bytes > _CACHE_BYTES:
                _, old = self._cache.popitem(last=False)
                self._bytes -= len(old[1])

    def cache_hit(self, reason="catalog"):
        if reason in _REASONS:
            with self._guard:
                self._cached += 1
                self._cache_reasons[reason] += 1

    def calendar_fetch(self):
        with self._guard:
            self._calendar += 1

    @contextmanager
    def lease(self, method, path, cid, token="", query=None, api="", cache=True):
        method = str(method).upper()
        app, user = self._scope(cid, token)
        key = self._cache_key(method, path, cid, token, query, api) if cache else None
        ticket = _Ticket(self, method, path, app, user, key)
        # Same exact GET collapses concurrent misses. Distinct exempt catalog
        # calls may still run in parallel; every uncached call is serialized.
        entry = None
        if key is not None:
            with self._guard:
                entry = self._cache_locks.setdefault(key, [threading.Lock(), 0])
                entry[1] += 1
            entry[0].acquire()
        serial = False
        try:
            ticket.cached = self._lookup(key, ticket.reason)
            if ticket.cached is not None:
                yield ticket
                return
            if not ticket.exempt:
                with self._guard:
                    wait, code = self._wait(app, user, self._wall())
                    if wait > 0:
                        self._blocked += 1
                        raise BudgetBlocked(code, wait)
                self._serial.acquire()
                serial = True
                # Wait only for short pacing, never hold a worker for a day.
                while True:
                    with self._guard:
                        wait, code = self._wait(app, user, self._wall())
                        if wait > 0:
                            self._blocked += 1
                            raise BudgetBlocked(code, wait)
                        now = self._mono()
                        due = max(self._burst_until, self._last_get + .105) if method == "GET" else max(
                            self._burst_until, self._write_until, self._last_post + 1.05)
                        delay = due - now
                        if delay > 3.0:
                            self._blocked += 1
                            raise BudgetBlocked("rate_limit", delay)
                        if delay <= 0:
                            if method == "GET":
                                self._last_get = now
                            else:
                                self._last_post = now
                            break
                    self._sleep(min(delay, 2.0))
            with self._guard:
                self._sent += 1
                self._edge += int(ticket.exempt)
                self._reasons[ticket.reason] += 1
            yield ticket
        finally:
            if serial:
                self._serial.release()
            if entry is not None:
                entry[0].release()
                with self._guard:
                    entry[1] -= 1
                    if entry[1] == 0 and self._cache_locks.get(key) is entry:
                        self._cache_locks.pop(key, None)

    def _observe(self, ticket, headers, status, code):
        now, mono = self._wall(), self._mono()
        limit = _integer_header(headers, "X-RateLimit-Limit")
        remaining = _integer_header(headers, "X-RateLimit-Remaining")
        retry = header_retry(headers, now)
        valid = ticket.user is not None and limit is not None and remaining is not None and 0 <= remaining <= limit <= 10**9 and limit > 0
        reset = next_reset(now) if valid or status == 429 and code in _DAILY else None
        with self._guard:
            user = self._tokens.get(ticket.user, ticket.user)
            if valid:
                q = self._get(self._users, user)
                q.limit, q.remaining, q.observed, q.reset = limit, remaining, now, reset
                if remaining == 0:
                    q.until = max(q.until, reset or now + 26 * 3600)
            if status == 429 and code in _DAILY:
                # The daily reset header is a duration, not an epoch timestamp.
                until = now + retry if retry > 0 else reset or now + 26 * 3600
                if code == "user_limit_exceeded" and user is not None:
                    q = self._get(self._users, user)
                else:
                    q = self._get(self._apps, ticket.app)
                q.until = max(q.until, until)
                if q.limit is not None and code == "user_limit_exceeded":
                    q.remaining, q.observed, q.reset = 0, now, q.until
                return max(0.0, q.until - now)
            if status == 429 and code == "rate_limit":
                # Some burst errors also carry daily Retry-After; ignore that
                # header unless the code actually says daily allowance spent.
                self._burst_until = max(self._burst_until, mono + 1.25)
                return 1.25
            if status == 429:
                delay = max(30.0, min(retry, 3600.0))
                self._burst_until = max(self._burst_until, mono + delay)
                return delay
            if status == 400 and code == "RATE_LIMIT":
                self._write_until = max(self._write_until, mono + 2.0)
                return 2.0
            if status == 412 and code == "client_id_failed":
                self._burst_until = max(self._burst_until, mono + 15 * 60)
                return max(retry, 15 * 60)
        return retry

    def snapshot(self, cid="", token=""):
        app, user = self._scope(cid, token)
        now = self._wall()
        with self._guard:
            q = self._users.get(user)
            self._expire(q, now)
            wait, code = self._wait(app, user, now)
            return {"limit": q.limit if q else None, "remaining": q.remaining if q else None,
                    "reset": q.reset if q else None, "observed": q.observed if q else 0.0,
                    "blockedFor": wait, "blockCode": code if wait > 0 else "",
                    "sent": self._sent, "edge": self._edge, "calendar": self._calendar, "cached": self._cached, "blocked": self._blocked,
                    "reasons": {k: self._reasons[k] for k in _REASONS},
                    "cacheReasons": {k: self._cache_reasons[k] for k in _REASONS}}


budget = SimklBudget()
