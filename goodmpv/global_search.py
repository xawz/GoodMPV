"""Debounced public Simkl catalogue search, separate from account/watch matching.

A QML search scope explicitly opts in. Only the latest query/credential generation
can change its displayed results. A bounded in-memory catalogue cache and one
daemon worker prevent typing rapidly from creating unbounded HTTP jobs.
"""
from __future__ import annotations

from collections import OrderedDict
import copy
from datetime import datetime, timedelta, timezone
import hashlib
import threading
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from PySide6.QtCore import QObject, Property, QTimer, Signal, Slot

from .console import log as _log

_DEBOUNCE_MS = 400
_MIN_QUERY = 2
_MAX_QUERY = 200
_MAX_WORKERS = 1
_MAX_CACHE = 32
_MAX_RESULTS = 60
_CACHE_TTL = 10 * 60
_EMPTY_TTL = 2 * 60
_ERROR_TTL = 8
_RATE_LIMIT_BACKOFF = 60
_AUTH_BACKOFF = 30
_KINDS = ("all", "tv", "movies", "anime")


def _normal_query(query):
    return " ".join(str(query or "").split())


def _kind(value):
    value = str(value or "all").lower()
    value = {"movie": "movies", "shows": "tv", "show": "tv"}.get(value, value)
    return value if value in _KINDS else "all"


def _credential_scope(client_id, token):
    # Scope public catalogue results by client without using account tokens
    # or exposing configured client IDs in cache keys.
    return hashlib.sha256((client_id + "\0" + token).encode("utf-8")).hexdigest()


def _cards(rows):
    """Defensive exact identity check on the provider's already-normalized cards."""
    if not isinstance(rows, list):
        raise ValueError("invalid catalogue results")
    seen, out = set(), []
    for row in rows[:_MAX_RESULTS]:
        if not isinstance(row, dict):
            continue
        sid, kind, title = row.get("sid"), row.get("kind"), row.get("title")
        if isinstance(sid, str) and sid.isascii() and sid.isdigit() and len(sid) <= 10:
            sid = int(sid)
        if (type(sid) is not int or not 0 < sid <= 2147483647 or
                kind not in _KINDS[1:] or not isinstance(title, str) or not title.strip()):
            continue
        identity = (sid, kind)
        if identity in seen:
            continue
        seen.add(identity)
        # Only the provider's public card fields, never arbitrary payload keys.
        keep = ("poster", "year", "source", "url", "ids", "ratings", "imdbId",
                "simklRating", "imdbRating", "simklVotes", "imdbVotes",
                "malRating", "malVotes")
        card = {k: copy.deepcopy(row[k]) for k in keep if k in row}
        card.update(sid=sid, kind=kind, title=title.strip(), source="simkl")
        card.setdefault("poster", "")
        card.setdefault("year", 0)
        out.append(card)
    if rows and not out:
        raise ValueError("no valid catalogue result identities")
    return out


def _daily_retry():
    """Simkl daily quotas reset at midnight Eastern; conservative fallback."""
    try:
        now = datetime.now(timezone.utc)
        eastern = now.astimezone(ZoneInfo("America/New_York"))
        reset = (eastern + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return max(60, reset.timestamp() - now.timestamp() + 10)
    except (ZoneInfoNotFoundError, OSError, ValueError):
        return 12 * 60 * 60


def _failure(exc):
    """Only categories/safe messages, never raw URL, server response or token."""
    try:
        status = int(getattr(exc, "status", 0))
    except (ValueError, TypeError, OverflowError):
        status = 0
    if status == 429:
        if getattr(exc, "code", "") in ("user_limit_exceeded", "app_limit_exceeded"):
            return ("rate-limit", "Simkl's daily search limit is reached. Try again after it resets.", _daily_retry())
        return ("rate-limit", "Simkl search is temporarily rate limited. Try again shortly.", _RATE_LIMIT_BACKOFF)
    if status in (401, 403):
        if getattr(exc, "code", "") == "user_token_required":
            return ("token-required", "This Simkl client requires a connected account for catalogue search.", _AUTH_BACKOFF)
        return ("auth", "This Simkl client denied catalogue search; public search is unavailable.", _AUTH_BACKOFF)
    return ("unavailable", "Could not search Simkl. Try again.", _ERROR_TTL)


class GlobalSearch(QObject):
    changed = Signal()
    _done = Signal(object)

    def __init__(self, settings, simkl, parent=None):
        super().__init__(parent)
        self._settings, self._simkl = settings, simkl
        self._closed = False
        self._generation = 0
        self._serial = 0
        self._query, self._kind = "", "all"
        self._results, self._all_rows = [], None
        self._state, self._message = "idle", ""
        self._key = None
        self._waiting = False
        self._active = {}          # at most one exact-query HTTP worker
        self._cache = OrderedDict()    # public results; no raw credentials
        self._errors = OrderedDict()
        self._scope_backoff = OrderedDict()
        self._available = bool(self._credentials()[0])
        self._debounce = QTimer(self, singleShot=True, interval=_DEBOUNCE_MS)
        self._debounce.timeout.connect(self._kick)
        self._done.connect(self._complete)
        settings.valueChanged.connect(self._on_setting)

    def _credentials(self):
        # First attempt is always public. Only an explicit token-required
        # response to the current query may authorize the fallback below.
        # Read configured client ID only on the GUI thread, not in workers.
        return str(self._simkl._cid() or "").strip(), ""

    @Property(str, notify=changed)
    def query(self):
        return self._query

    @Property(str, notify=changed)
    def kind(self):
        return self._kind

    @Property(str, notify=changed)
    def state(self):
        return self._state

    @Property(str, notify=changed)
    def message(self):
        return self._message

    @Property(bool, notify=changed)
    def available(self):
        return self._available

    @Property("QVariantList", notify=changed)
    def results(self):
        # Never hand QML a reference to the cached rows themselves.
        return copy.deepcopy(self._results)

    def _remember(self, bank, key, value):
        bank[key] = value
        bank.move_to_end(key)
        while len(bank) > _MAX_CACHE:
            bank.popitem(last=False)

    def _fresh(self, bank, key, now):
        entry = bank.get(key)
        if entry is not None and now < entry[0]:
            bank.move_to_end(key)
            return entry[1:]
        bank.pop(key, None)
        return None

    def _display(self, rows):
        self._all_rows = rows
        self._results = [r for r in rows if self._kind == "all" or r["kind"] == self._kind]
        self._state = "ready"
        self._message = ("" if self._results else
                         "No matching titles in these results." if rows and self._kind != "all" else
                         "No matching titles.")
        self.changed.emit()

    def _forget_current(self):
        self._generation += 1
        self._debounce.stop()
        self._waiting = False
        self._key = None
        self._all_rows, self._results = None, []

    @Slot(str, str)
    def search(self, query, kind):
        if self._closed:
            return
        query, kind = _normal_query(query), _kind(kind)
        cid, token = self._credentials()
        self._available = bool(cid)
        key = (_credential_scope(cid, token), query.casefold()) if cid and _MIN_QUERY <= len(query) <= _MAX_QUERY else None
        same = key is not None and self._key == key
        old_query, old_kind = self._query, self._kind
        self._query, self._kind = query, kind
        if same:
            # One /search/all response serves the type filters without
            # multiplying HTTP requests. Equivalent typing is not a new job.
            if self._state == "ready" and self._all_rows is not None:
                self._display(self._all_rows)
            elif old_query != query or old_kind != kind:
                # QML binds the exact normalized query as well as the type.
                # Case-only equivalent edits must publish even during an
                # error/loading state, without issuing another request.
                self.changed.emit()
            return
        self._forget_current()
        self._key = key
        if not self._available:
            self._state, self._message = "unavailable", "Simkl search needs an app client ID."
        elif len(query) < _MIN_QUERY:
            self._state, self._message = "idle", "Enter at least two characters to search." if query else ""
        elif len(query) > _MAX_QUERY:
            self._state, self._message = "idle", "Enter a shorter search phrase."
        else:
            now = time.monotonic()
            cached = self._fresh(self._cache, key, now)
            if cached is not None:
                self._display(cached[0])
                return
            self._state, self._message = "loading", ""
            self._debounce.start()
        self.changed.emit()

    @Slot(str, str)
    def request(self, query, kind):
        self.search(query, kind)

    @Slot()
    def cancel(self):
        if self._closed:
            return
        self._forget_current()
        self._query, self._kind = "", "all"
        self._state, self._message = "idle", ""
        self.changed.emit()

    @Slot()
    def clear(self):
        self.cancel()

    @Slot()
    def retry(self):
        if self._closed or not self._key:
            return
        # Explicit retry still respects temporary provider cooldowns.
        self._generation += 1
        self._results, self._all_rows = [], None
        self._state, self._message = "loading", ""
        self._debounce.start()
        self.changed.emit()

    @Slot(str, "QVariant")
    def _on_setting(self, key, value):
        if self._closed or key != "skClient":
            return
        if self._query:
            self.search(self._query, self._kind)
        else:
            available = bool(self._credentials()[0])
            if available != self._available:
                self._available = available
                self.changed.emit()

    @Slot()
    def _kick(self):
        if self._closed or not self._key or self._debounce.isActive():
            return
        cid, token = self._credentials()
        key = self._key
        if not cid or key[0] != _credential_scope(cid, token):
            self.search(self._query, self._kind)
            return
        now = time.monotonic()
        cached = self._fresh(self._cache, key, now)
        if cached is not None:
            self._waiting = False
            self._display(cached[0])
            return
        blocked = self._fresh(self._scope_backoff, key[0], now) or self._fresh(self._errors, key, now)
        if blocked is not None:
            self._waiting = False
            self._state, self._message = "error", blocked[0]
            self.changed.emit()
            return
        if len(self._active) >= _MAX_WORKERS or any(k == key for k, _ in self._active.values()):
            # At most one waiting intent: the newest one. Old HTTP calls cannot
            # be unsent, but neither their results nor their queue can take over.
            self._waiting = True
            return
        self._launch(cid, token, key, self._generation, self._query)

    def _launch(self, cid, token, key, generation, query):
        self._waiting = False
        self._serial += 1
        serial = self._serial
        self._active[serial] = (key, generation)
        _log("library", "Global Simkl search: required account fallback" if token else
             "Global Simkl search requested")

        def run():
            rows, failure = None, None
            try:
                from .simkl import search_catalog
                rows = _cards(search_catalog(cid, token, query))
            except Exception as exc:
                failure = _failure(exc)
            if not self._closed:
                try:
                    self._done.emit((serial, key, generation, bool(token), rows, failure))
                except RuntimeError:
                    pass

        threading.Thread(target=run, name="Global Simkl search", daemon=True).start()

    @Slot(object)
    def _complete(self, result):
        serial, key, generation, authenticated, rows, failure = result
        if self._closed or self._active.pop(serial, None) != (key, generation):
            return
        now = time.monotonic()
        current = key == self._key and generation == self._generation
        if failure is not None and failure[0] == "token-required":
            # Never read the account token for a successful/ordinary failed
            # public attempt, stale query, or a second retry. Only this exact
            # documented API response permits a single current-query retry.
            if not authenticated and current:
                cid, _ = self._credentials()
                if cid and key[0] == _credential_scope(cid, ""):
                    token = str(self._simkl._token() or "").strip()
                    if token:
                        self._launch(cid, token, key, generation, self._query)
                        return
            if authenticated:
                failure = ("auth", "Simkl denied authenticated catalogue search. Check your account connection.", _AUTH_BACKOFF)
            elif not current:
                # An obsolete auth-required response should not block the
                # next public-first query or cause private credentials access.
                if self._waiting and not self._debounce.isActive():
                    self._kick()
                return
        if failure is None:
            self._remember(self._cache, key, (now + (_CACHE_TTL if rows else _EMPTY_TTL), rows))
            self._errors.pop(key, None)
            if current:
                _log("library", f"Global Simkl search: {len(rows)} results")
                self._display(rows)
        else:
            category, message, ttl = failure
            self._remember(self._errors, key, (now + ttl, message))
            if category in ("auth", "rate-limit"):
                self._remember(self._scope_backoff, key[0], (now + ttl, message))
            if current:
                _log("library", f"Global Simkl search: {category}", "warn")
                self._results, self._all_rows = [], None
                self._state, self._message = "error", message
                self.changed.emit()
        if self._waiting and not self._debounce.isActive():
            self._kick()

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._forget_current()
        self._settings.valueChanged.disconnect(self._on_setting)
        self._active.clear()
        self._cache.clear()
        self._errors.clear()
        self._scope_backoff.clear()

