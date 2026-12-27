"""Simkl: connect with a device code (OAuth 2.0 device flow), mark episodes/movies watched, drop shows.

Uses the Simkl API (https://api.simkl.org). Network calls run on worker threads;
results come back to the GUI thread through queued signals. Anything that fails
(offline, Simkl down) is queued in simkl_queue.json and retried later.
"""
from __future__ import annotations

from collections import OrderedDict
import datetime as dt
import json
import math
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from .autosync import ReadBackoff, retry_after
from .console import log as _log, redact
from .simkl_budget import BudgetBlocked, budget
from .rename_guard import rename_pending, rename_unclassified

API = os.environ.get("GOODMPV_SIMKL_API", "https://api.simkl.com")
APP_NAME, APP_VERSION = "goodmpv", "1.0"
UA = f"GoodMPV/{APP_VERSION}"


class SimklError(Exception):
    def __init__(self, msg, code="", status=0, retry=0):
        super().__init__(msg)
        self.code, self.status, self.retry_after = code, status, retry


DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"



def _request(method, path, client_id, token="", body=None, params=None, timeout=15, form=None, cache=True):
    q = {"client_id": client_id, "app-name": APP_NAME, "app-version": APP_VERSION}
    q.update(params or {})
    url = API + path + "?" + urllib.parse.urlencode(q)
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
    else:
        data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("User-Agent", UA)
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/x-www-form-urlencoded" if form is not None else "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with budget.lease(method, path, client_id, token, q, API, cache=cache) as ticket:
            if ticket.cached is not None:
                return json.loads(ticket.cached)
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    raw = r.read()
                    ticket.response(getattr(r, "headers", {}), getattr(r, "status", 200) or 200)
            except urllib.error.HTTPError as e:
                try:
                    err = json.loads(e.read())
                except (ValueError, OSError):
                    err = {}
                if not isinstance(err, dict):
                    err = {}
                code = str(err.get("error") or "")[:100]
                wait = ticket.response(e.headers, e.code, code)
                if e.code == 429 or e.code == 412 or (e.code == 400 and code == "RATE_LIMIT"):
                    msg = {"user_limit_exceeded": "Simkl daily account quota reached; waiting for the reset.",
                           "app_limit_exceeded": "Simkl daily app quota reached; waiting for the reset.",
                           "rate_limit": "Simkl is temporarily rate limited.",
                           "RATE_LIMIT": "Simkl is finishing an earlier write; will retry shortly.",
                           "client_id_failed": "Simkl client temporarily unavailable."}.get(code, "Simkl is temporarily unavailable.")
                else:
                    msg = redact(str(err.get("error_description") or err.get("message") or code or f"HTTP {e.code}"))[:300]
                raise SimklError(msg, code, e.code, wait) from None
            except (urllib.error.URLError, OSError):
                raise SimklError("Can't reach Simkl") from None
            try:
                parsed = json.loads(raw) if raw.strip() else None
            except (ValueError, UnicodeError):
                raise SimklError("Invalid Simkl response", "schema") from None
            ticket.save(raw, parsed)
            return parsed
    except BudgetBlocked as e:
        raise SimklError(str(e), e.code, e.status, e.retry_after) from None


# Official mixed-catalog text search: one request, with the provider's own
# endpoint_type and canonical ID. This never writes user state or infers an ID
# from a title, slug, or rating. See api.simkl.org/api-reference/simkl/search-by-text.
CATALOG_SEARCH_LIMIT = 24
# Dynamic Simkl search is uncached server work. The new catalogue search and
# lazy local rating resolver share this worker-only lease (never block the UI).
_CATALOG_SEARCH_LOCK = threading.Lock()


def _catalog_int(value, maximum=2147483647):
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return 0
    if not re.fullmatch(r"[0-9]{1,10}", str(value)):
        return 0
    n = int(value)
    return n if 0 < n <= maximum else 0


def _changed_list_types(previous, activities, have_cache):
    """Only skip a whole type with a complete, comparable activity baseline.

    A full replacement of each changed type also handles removals and missing
    episode rows exactly; never merge an unverified partial delta or advance
    the snapshot over a failed pull. Old/incomplete activity shapes fall back
    to the existing complete three-type pull.
    """
    kinds = ("shows", "anime", "movies")
    if not have_cache:
        return kinds
    try:
        old = json.loads(previous)
    except (TypeError, ValueError):
        return kinds
    if not isinstance(old, dict) or not isinstance(activities, dict):
        return kinds
    a, b = old.get("all"), activities.get("all")
    if isinstance(a, str) and a and a == b:
        return ()
    names = {"shows": "tv_shows", "anime": "anime", "movies": "movies"}
    if not all(isinstance(doc.get(name), dict) and isinstance(doc[name].get("all"), str) and doc[name]["all"]
               for doc in (old, activities) for name in names.values()):
        return kinds
    return tuple(k for k in kinds if old[names[k]] != activities[names[k]])


def _availability_known(item):
    """Distinguish explicit aggregate counts from the legacy zero defaults."""
    for key in ("total_episodes_count", "not_aired_episodes_count", "watched_episodes_count"):
        value = item.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            return False
        if not re.fullmatch(r"[0-9]{1,10}", str(value)) or int(value) > 2147483647:
            return False
    return True


def _next_watch_fields(item, kind):
    """Keep exact optional next-to-watch airing evidence in the list cache.

    Simkl's aggregate counts may lag airing or include unknown placeholders.
    next_watch_info=yes enriches the existing pull, not a new request. An
    absent optional info field (older response/cache) is different from a
    returned undated or contradictory next-episode record. Never attach the
    date from a different episode/season, or guess an anime numbering scheme.
    """
    marker = item.get("next_to_watch")
    marker = marker.strip() if isinstance(marker, str) else ""
    fields = {"next": marker}
    if kind not in ("shows", "anime"):
        return fields
    if "next_to_watch" in item:
        fields["nextKnown"] = True
    if "next_to_watch_info" not in item:
        return fields
    raw = item.get("next_to_watch_info")
    # Some servers explicitly emit null when there is no next episode.
    # The marker is still authoritatively empty, not a fabricated row.
    if raw is None and not marker:
        return fields
    fields["nextInfo"] = {"invalid": True}
    m = re.fullmatch(r"(?:S([0-9]{1,4}))?E([0-9]{1,5})", marker.upper())
    if not isinstance(raw, dict) or not m or (m.group(1) is None and kind != "anime"):
        return fields
    se = _catalog_int(m.group(1) or "1", 9999)
    ep = _catalog_int(m.group(2), 99999)
    actual_se = 1 if kind == "anime" and raw.get("season") is None else _catalog_int(raw.get("season"), 9999)
    actual_ep = _catalog_int(raw.get("episode"), 99999)
    if not se or not ep or (se, ep) != (actual_se, actual_ep):
        return fields
    date = raw.get("date")
    precise = None
    if isinstance(date, str) and len(date) <= 80 and "T" in date:
        try:
            parsed = dt.datetime.fromisoformat(date.replace("Z", "+00:00"))
            if parsed.tzinfo is not None and parsed.utcoffset() is not None:
                precise = date
        except (ValueError, OverflowError):
            pass
    fields["nextInfo"] = {"season": se, "episode": ep, "date": precise}
    return fields


def _catalog_text(value, limit=300):
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit] if all(c.isprintable() or c.isspace() for c in value) else ""


def _catalog_poster(value):
    if not isinstance(value, str):
        return ""
    # The documented API value is an image path fragment, not a network URL.
    # Keep only known safe Simkl image paths, including old cached direct URLs.
    if re.fullmatch(r"[A-Za-z0-9_-]{1,80}(?:/[A-Za-z0-9_-]{1,80}){0,3}", value):
        return f"https://simkl.in/posters/{value}_m.webp"
    if re.fullmatch(r"https://simkl\.in/posters/[A-Za-z0-9_-]{1,80}(?:/[A-Za-z0-9_-]{1,80}){0,3}\.(?:jpg|png|webp)", value):
        return value
    return ""


def _catalog_ratings(value):
    out = {}
    if not isinstance(value, dict):
        return out
    for provider in ("simkl", "imdb", "mal"):
        row = value.get(provider)
        if not isinstance(row, dict) or isinstance(row.get("rating"), bool):
            continue
        try:
            rating = float(row.get("rating"))
        except (TypeError, ValueError, OverflowError):
            continue
        if not math.isfinite(rating) or not 0 < rating <= 10:
            continue
        # Zero/missing votes are not evidence for a new score; keep the actual
        # supplied score (some providers omit votes), never invent a vote count.
        score = {"rating": rating}
        if row.get("votes") == 0 and not isinstance(row.get("votes"), bool):
            score["votes"] = 0
        else:
            votes = _catalog_int(row.get("votes"))
            if votes:
                score["votes"] = votes
        rank = _catalog_int(row.get("rank")) if provider == "mal" else 0
        if rank:
            score["rank"] = rank
        out[provider] = score
    return out


def _catalog_row(row):
    if not isinstance(row, dict):
        return None
    kind = row.get("endpoint_type")
    ids = row.get("ids")
    title = _catalog_text(row.get("title"))
    if kind not in ("tv", "anime", "movies") or not title or not isinstance(ids, dict):
        return None
    present = [ids[k] for k in ("simkl_id", "simkl") if k in ids and ids[k] not in (None, "")]
    stable = [_catalog_int(v) for v in present]
    if not stable or not stable[0] or any(v != stable[0] for v in stable):
        return None
    sid = stable[0]
    exact_ids = {"simkl_id": sid, "simkl": sid}
    imdb = ids.get("imdb")
    imdb = imdb if isinstance(imdb, str) and re.fullmatch(r"tt[0-9]{7,12}", imdb) and int(imdb[2:]) else ""
    if imdb:
        exact_ids["imdb"] = imdb
    for provider in ("tmdb", "tvdb", "mal", "anidb", "anilist", "kitsu"):
        value = _catalog_int(ids.get(provider))
        if value:
            exact_ids[provider] = str(value)
    slug = ids.get("slug")
    slug = slug if isinstance(slug, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,180}", slug) else ""
    if slug:
        exact_ids["slug"] = slug
    ratings = _catalog_ratings(row.get("ratings"))
    simkl_rating, imdb_rating = ratings.get("simkl", {}), ratings.get("imdb", {})
    return {"sid": sid, "kind": kind, "source": "simkl", "title": title,
            "year": _catalog_int(row.get("year"), 9999), "poster": _catalog_poster(row.get("poster")),
            "ids": exact_ids, "ratings": ratings, "imdbId": imdb,
            "simklRating": simkl_rating.get("rating", 0), "imdbRating": imdb_rating.get("rating", 0),
            "simklVotes": simkl_rating.get("votes", 0), "imdbVotes": imdb_rating.get("votes", 0),
            "url": f"https://simkl.com/{kind}/{sid}" + (f"/{slug}" if slug else "")}


def search_catalog(client_id, token, query, *, request=None):
    """Search Simkl's catalog, independently of a user's library or watchlist.

    This is a synchronous worker helper: the UI controller owns debouncing,
    cancellation, bounded cache and rate-limit backoff. V1 supports client_id
    alone; V2 may require an existing user token for search. No auth retry here.
    """
    if not isinstance(client_id, str) or not client_id.strip():
        raise SimklError("Configure a Simkl client ID to search", "client_id", 412)
    if not isinstance(query, str):
        raise SimklError("Invalid search text", "query")
    query = " ".join(query.split())
    if not query:
        return []
    if len(query) > 200 or not all(c.isprintable() for c in query):
        raise SimklError("Invalid search text", "query")
    try:
        with _CATALOG_SEARCH_LOCK:
            raw = (request or _request)("GET", "/search/all", client_id.strip(), token or "",
                                        params={"q": query, "extended": "full", "limit": CATALOG_SEARCH_LIMIT}, timeout=12)
    except SimklError as exc:
        # Never echo a provider payload, URL, query or key in UI/console errors.
        status = exc.status if isinstance(exc.status, int) else 0
        if status == 429:
            code = exc.code if exc.code in ("rate_limit", "user_limit_exceeded", "app_limit_exceeded") else "rate_limit"
            raise SimklError("Simkl search is rate limited", code, status, exc.retry_after) from None
        if status in (401, 403):
            # The controller may explicitly authenticate only when the provider
            # says its AUTH V2 search requires a user token. Never echo other codes.
            code = "user_token_required" if exc.code == "user_token_required" else "auth"
            raise SimklError("Simkl search requires a valid sign-in", code, status) from None
        if status == 412:
            raise SimklError("Simkl client ID is unavailable or invalid", "client_id", status) from None
        if status >= 500:
            raise SimklError("Simkl search service is unavailable", "server", status) from None
        if not status:
            raise SimklError("Could not reach Simkl search", "network", status) from None
        raise SimklError("Simkl search request failed", "http", status) from None
    except (OSError, TimeoutError):
        raise SimklError("Could not reach Simkl search", "network") from None
    except Exception:
        raise SimklError("Invalid Simkl search response", "schema") from None
    if not isinstance(raw, list):
        raise SimklError("Invalid Simkl search response", "schema")
    # IDs are globally unique across Simkl's catalogs. Preserve server relevance
    # order, dedupe repeated results, and discard any contradictory type for an ID.
    found, conflicted = {}, set()
    for row in raw[:CATALOG_SEARCH_LIMIT]:
        card = _catalog_row(row)
        if card is None:
            continue
        sid = card["sid"]
        if sid in found and found[sid]["kind"] != card["kind"]:
            conflicted.add(sid)
        else:
            found.setdefault(sid, card)
    results = [card for sid, card in found.items() if sid not in conflicted]
    if raw and not results:
        raise SimklError("Invalid Simkl search results", "schema")
    return results


def _refresh(client_id, refresh_token):
    """Swap a refresh token for a new access token. Returns the token answer."""
    res = _request("POST", "/oauth2/token", client_id, form={
        "grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": client_id})
    if not isinstance(res, dict) or not res.get("access_token"):
        raise SimklError("Simkl didn't renew the sign-in", "refresh", 401)
    return res


class Simkl(QObject):
    changed = Signal()
    readFinished = Signal()
    READ_PERIOD, READ_GAP = 30 * 60, 5 * 60
    toast = Signal(str)
    handOver = Signal(object)          # a job about an anime, while MyAnimeList has the anime (tracker.py)
    _done = Signal(object, object)     # (callback, result) back on the GUI thread

    # set by tracker.py: is this file MyAnimeList's? / is this Simkl id an anime that belongs there?
    elsewhere = staticmethod(lambda path: False)
    foundAnime = staticmethod(lambda sid: False)

    def animeIds(self):
        """Simkl ids on your list that Simkl calls anime."""
        raw = self.remote
        if raw is not self.__dict__.get("_animeOf"):
            self._animeOf = raw
            self._animeSet = {(x.get("ids") or {}).get("simkl") for x in raw or [] if x.get("kind") == "anime"} - {None}
        return self._animeSet
    _animeSet = frozenset()

    _holdActionBusy = False
    _holdEpoch = 0

    @staticmethod
    def holdKind(kind):
        return "tv" if kind in ("tv", "shows") else kind

    def holdEntry(self, sid, kind):
        """Exact current-account entry, never a title match."""
        sid = _catalog_int(sid)
        if not sid:
            return None
        matches = []
        for row in self.remote or []:
            ids = row.get("ids") or {}
            stable = [_catalog_int(ids[k]) for k in ("simkl", "simkl_id") if ids.get(k)]
            if stable and stable[0] == sid and all(v == sid for v in stable) and self.holdKind(row.get("kind")) == kind:
                matches.append(row)
        return matches[0] if len(matches) == 1 else None

    def setHoldListStatus(self, sid, kind, before, after, callback):
        return Simkl._setListStatus(self, sid, kind, before, after, callback)

    def setPlanListStatus(self, sid, kind, before, callback, verified_add=False):
        return Simkl._setListStatus(self, sid, kind, before, "plantowatch", callback, plan=True,
                                   verified_add=verified_add)

    def _setListStatus(self, sid, kind, before, after, callback, plan=False, verified_add=False):
        """Explicit status-only write for an existing exact TV/anime ID.

        See api.simkl.org/conventions/list-statuses: movies do not have hold
        or watching. No history/playback endpoint is called here.
        """
        sid = _catalog_int(sid)
        row = self.holdEntry(sid, kind)
        allowed = {"watching", "plantowatch", "hold", "dropped"}
        new = bool(plan and verified_add and before == "" and row is None)
        movie = kind == "movies"
        if not sid or kind not in (("tv", "anime", "movies") if plan else ("tv", "anime")):
            return False
        if movie and (not plan or before not in ("", "dropped", "plantowatch")):
            return False
        if not new and (not row or row.get("status") != before or before not in allowed):
            return False
        if (after not in allowed or not self._connected() or not self._cid() or not self._user()
                or self._holdActionBusy or self._flushing or self._queue):
            return False
        # An unlisted add needs a complete account snapshot and must not
        # bypass a duplicate or differently typed ID in that snapshot.
        if new and (self.remote is None or any(sid in [_catalog_int((r.get("ids") or {}).get(k))
                      for k in ("simkl", "simkl_id")] for r in self.remote)):
            return False
        if plan and budget.blocked(self._cid(), self._token())[0] > 0:
            return False
        envelope = "movies" if movie else "shows"
        action = "Plan to Watch" if plan else "On Hold"

        identity = self._readIdentity()
        cid, _, token = identity
        self._holdActionBusy = True

        def work():
            answer = _request("POST", "/sync/add-to-list", cid, token,
                              {envelope: [{"ids": {"simkl": sid}, "to": after}]})
            # Simkl returns 201 even when an item was not found or the
            # requested status was rewritten. Require exact ID + status.
            if not isinstance(answer, dict) or not isinstance(answer.get("added"), dict):
                raise SimklError("Simkl didn't confirm the list change")
            missing = answer.get("not_found")
            if (any(missing.values()) if isinstance(missing, dict) else bool(missing)):
                raise SimklError("Simkl did not find the selected title")
            added = answer["added"].get(envelope) or []
            if not isinstance(added, list):
                raise SimklError("Simkl didn't confirm the list change")
            matches = []
            for item in added:
                if not isinstance(item, dict) or not isinstance(item.get("ids"), dict):
                    continue
                ids = item["ids"]
                stable = [_catalog_int(ids[k]) for k in ("simkl", "simkl_id") if ids.get(k)]
                typ = item.get("type")
                valid_type = typ in (None, "", "movie") if movie else typ in (None, "", "show", "tv", "anime")
                # A typed anime response uses shows[] with anime_type.
                if plan and kind == "tv" and (typ == "anime" or item.get("anime_type")):
                    valid_type = False
                if stable and all(v == sid for v in stable) and item.get("to") == after and (valid_type or not plan):
                    matches.append(item)
            if len(matches) != 1:
                raise SimklError("Simkl didn't confirm the requested status")
            return True

        def done(result):
            self._holdActionBusy = False
            if identity != self._readIdentity():
                callback(False, "Account changed before the list update could be confirmed.")
                return
            if isinstance(result, Exception):
                _log("simkl", action + " status change was not confirmed.", "warn")
                callback(False, "Simkl request limit reached. Try again after its cooldown."
                         if plan and budget.blocked(cid, token)[0] > 0 else
                         "Simkl could not confirm the status change. Refresh and try again.")
            else:
                current = self.holdEntry(sid, kind)
                if new and current is None:
                    # Status is confirmed, but the response contains no watch
                    # counters. Never invent them or create a fake list row.
                    # A normal pull will supply the actual enrolled record.
                    self._holdEpoch += 1
                    self._seen = ""
                    callback(True, "")
                    QTimer.singleShot(0, self.pullWatched)
                elif current is None or (plan and current.get("status") != before and current.get("status") != after):
                    callback(False, "The account list changed. Refresh and try again.")
                else:
                    # Preserve every counter and watch-history field. Fence
                    # in-flight reads and refresh on the next normal activity check.
                    self._holdEpoch += 1
                    self.remote = [dict(r, status=after) if r is current else r for r in self.remote or []]
                    self._seen = ""
                    try:
                        with open(self.listPath + ".tmp", "w", encoding="utf-8") as f:
                            json.dump({"user": identity[1], "activity": "", "at": self._syncAt, "items": self.remote}, f)
                        os.replace(self.listPath + ".tmp", self.listPath)
                    except OSError:
                        pass
                    self.changed.emit()
                    _log("simkl", "Confirmed exact " + action + " list status change.")
                    callback(True, "")
            if self._queue:
                self.flush()

        self._bg(work, done)
        return True

    def queue(self, op, path, at=None):
        if not self._connected() or not path or rename_pending(self._lib, path):
            return
        self._queue.append({"op": op, "path": path, "at": at or time.time()})
        self._saveQueue()
        self.flush()

    def __init__(self, settings, library, parent=None):
        super().__init__(parent)
        self._st = settings
        self._lib = library
        self._matches, self._asked, self._matchRetry = {}, set(), OrderedDict()
        budget.bind(self._token(), self._user())
        self._readGate = ReadBackoff(os.path.join(settings.folder, "simkl_read_retry.json"))
        self._readError = ""
        self._syncAt = 0.0
        self._pulling = self._pullAgain = self._pullAfterFlush = False
        self.remote = None
        self._pin = ""
        self._pinUrl = ""
        self._pinLink = ""
        self._device = ""
        self._state = "idle"           # idle | waiting | error
        self._msg = ""
        self._pollTimer = QTimer(self, interval=5000)
        self._pollTimer.timeout.connect(self._poll)
        self._pinDeadline = 0
        self._done.connect(lambda cb, res: cb(res))
        self.queuePath = os.path.join(settings.folder, "simkl_queue.json")
        try:
            with open(self.queuePath, encoding="utf-8") as f:
                self._queue = json.load(f)
        except (OSError, ValueError):
            self._queue = []
        self._retry = QTimer(self, interval=5 * 60 * 1000)
        self._retry.timeout.connect(self.flush)
        self._retry.start()
        library.watchedNow.connect(self.markWatched)
        library.changed.connect(self._libraryChanged)
        settings.valueChanged.connect(self._onSetting)
        QTimer.singleShot(4000, self.flush)
        # your list from last time, shown at once; the network is only asked whether it changed
        self.listPath = os.path.join(settings.folder, "simkl_list.json")
        self._seen = ""
        if self._connected():
            try:
                with open(self.listPath, encoding="utf-8") as f:
                    c = json.load(f)
                if c.get("user") == self._user() and isinstance(c.get("items"), list):
                    self._seen = c.get("activity", "")
                    identity = self._readIdentity()
                    QTimer.singleShot(0, lambda c=c: self._useRemote(c["items"], c.get("at", 0))
                                      if identity == self._readIdentity() and self.remote is None else None)
            except (OSError, ValueError, AttributeError):
                pass

    # ------------------------------------------------------------ status icon (no pop-ups)
    statusChanged = Signal()
    _status = ""
    _statusText = ""

    def _setStatus(self, status, text):
        self._status, self._statusText = status, text
        self.statusChanged.emit()

    def _statusP(self): return self._status
    status = Property(str, _statusP, notify=statusChanged)
    def _statusTextP(self): return self._statusText
    statusText = Property(str, _statusTextP, notify=statusChanged)

    # ------------------------------------------------------------ helpers
    def _cid(self):
        return str(self._st.get("skClient") or os.environ.get("GOODMPV_SIMKL_CLIENT", "")).strip()

    def _token(self):
        return str(self._st.get("simklToken") or "")

    def _bg(self, fn, cb):
        def run():
            try:
                res = fn()
            except SimklError as e:
                res = e
            except Exception as e:  # never let a thread exception kill the player
                res = SimklError(str(e))
            self._done.emit(cb, res)
        threading.Thread(target=run, daemon=True).start()

    # ------------------------------------------------------------ properties
    def _connected(self): return bool(self._token())
    connected = Property(bool, _connected, notify=changed)
    def _user(self): return str(self._st.get("simklUser") or "")
    user = Property(str, _user, notify=changed)
    def _pinP(self): return self._pin
    pin = Property(str, _pinP, notify=changed)
    def _pinUrlP(self): return self._pinUrl
    pinUrl = Property(str, _pinUrlP, notify=changed)
    def _pinLinkP(self): return self._pinLink or self._pinUrl
    pinLink = Property(str, _pinLinkP, notify=changed)
    def _stateP(self): return self._state
    state = Property(str, _stateP, notify=changed)
    def _msgP(self): return self._msg
    message = Property(str, _msgP, notify=changed)
    def _hasClient(self): return bool(self._cid())
    hasClient = Property(bool, _hasClient, notify=changed)
    def _pending(self): return len(self._queue)
    pending = Property(int, _pending, notify=changed)

    @Slot(str, result=str)
    def matchLine(self, title):
        return f"Tracked on Simkl as {self._user()}" if self._connected() else ""

    # ------------------------------------------------------------ connect with a device code
    @Slot()
    def connectAccount(self):
        cid = self._cid()
        if not cid:
            self._state, self._msg = "error", "Paste your Simkl client ID in the box above first."
            self.changed.emit()
            return
        self._pollTimer.stop()
        self._state, self._msg, self._pin, self._device = "waiting", "Getting a code…", "", ""
        self.changed.emit()
        self._bg(lambda: _request("POST", "/oauth2/device", cid,
                                  form={"client_id": cid, "scope": "media:read media:write"}), self._gotPin)

    def _gotPin(self, res):
        if self._state != "waiting":
            return
        if isinstance(res, SimklError) or not isinstance(res, dict) or not res.get("user_code") or not res.get("device_code"):
            msg = str(res) if isinstance(res, SimklError) else "Simkl didn't return a code."
            if isinstance(res, SimklError) and res.code == "invalid_client":
                msg = "Simkl doesn't accept this client ID. Check you copied the Client ID (not the secret)."
            self._state, self._msg = "error", msg
            self.changed.emit()
            return
        self._device = res["device_code"]
        self._pin = res["user_code"]
        self._pinUrl = res.get("verification_uri") or "https://simkl.com/pin"
        self._pinLink = res.get("verification_uri_complete") or ""
        self._pinDeadline = time.time() + float(res.get("expires_in", 900))
        self._pollTimer.setInterval(int(float(res.get("interval", 5)) * 1000))
        self._msg = "Waiting for you to enter the code…"
        self._pollTimer.start()
        self.changed.emit()

    _polling = False

    def _poll(self):
        if self._polling:
            return
        if time.time() > self._pinDeadline:
            self.cancelConnect()
            self._state, self._msg = "error", "The code expired. Try again."
            self.changed.emit()
            return
        self._polling = True
        dev, cid = self._device, self._cid()
        self._bg(lambda: _request("POST", "/oauth2/token", cid, form={
            "grant_type": DEVICE_GRANT, "client_id": cid, "device_code": dev}), self._polled)

    def _polled(self, res):
        self._polling = False
        if self._state != "waiting":
            return
        if isinstance(res, SimklError):
            if res.code == "authorization_pending":
                return
            if res.code == "slow_down":
                self._pollTimer.setInterval(self._pollTimer.interval() + 5000)
                self._pollTimer.start()          # restart so we really wait
                return
            if res.code in ("expired_token", "invalid_grant", "access_denied", "invalid_client"):
                self.cancelConnect()
                self._state = "error"
                self._msg = {"expired_token": "The code expired. Try again.",
                             "invalid_client": "Simkl doesn't accept this client ID. If you made a \"Server\" app, "
                                               "make a new one of type \"TV, devices & command line\"."}.get(
                    res.code, "Simkl refused the sign-in: " + str(res))
                self.changed.emit()
            return                               # offline for a moment: keep polling
        if isinstance(res, dict) and res.get("access_token"):
            self._pollTimer.stop()
            # An explicit new sign-in must never reuse the preceding account marker.
            self._seen = ""
            self.remote = None
            self._syncAt = 0.0
            self._syncLine = self._syncCounts = ""
            self._saveTokens(res)
            self._state, self._pin, self._device, self._msg = "idle", "", "", ""
            self.changed.emit()
            self._bg(lambda: _request("GET", "/users/settings", self._cid(), self._token()), self._gotUser)
            self.flush()
            QTimer.singleShot(1500, self.pullWatched)

    def _saveTokens(self, res):
        if self._state != "waiting":
            budget.link(self._token(), res["access_token"])
        self._st.set("simklToken", res["access_token"])
        if res.get("refresh_token"):
            self._st.set("simklRefresh", res["refresh_token"])
        self._st.set("simklExpires", time.time() + float(res.get("expires_in", 604800)))
        self._st.save()

    def _gotUser(self, res):
        if isinstance(res, dict):
            self._st.set("simklUser", (res.get("user") or {}).get("name", ""))
            budget.bind(self._token(), self._user())
            self._st.save()
            self._setStatus("ok", "Connected to Simkl as " + self._user())

    @Slot()
    def cancelConnect(self):
        self._pollTimer.stop()
        self._state, self._pin, self._device, self._msg = "idle", "", "", ""
        self.changed.emit()

    @Slot()
    def disconnect(self):
        self._matches.clear()
        self._asked.clear()
        self._matchRetry.clear()
        self._st.set("simklToken", "")
        self._st.set("simklRefresh", "")
        self._st.set("simklExpires", 0)
        self._st.set("simklUser", "")
        self._st.save()
        self._seen = ""
        self.remote = None
        self._syncAt = 0.0
        self._syncLine = self._syncCounts = self._readError = ""
        self._readGate.reset()
        try:
            os.remove(self.listPath)
        except OSError:
            pass
        self.changed.emit()

    # ------------------------------------------------------------ tracking
    def _onSetting(self, k, v):
        if k == "malOn" and self.remote is not None and self._connected():      # anime moved to the other account, or back
            self._useRemote(self.remote, self._syncAt)
        if k in ("simklToken", "simklUser", "skClient"):
            if k in ("simklUser", "skClient"):
                budget.bind(self._token(), self._user())
            # A changed connection can recover from an auth wait, but ordinary
            # UI/folder events never bypass the provider's retry budget.
            if k != "simklToken" or not self._readGate.failures or self._readGate.reason == "Sign-in needs attention":
                self._readGate.reset()
                self._readError = ""
            if k in ("simklUser", "skClient") or not self._connected():
                self._seen = ""
                self.remote = None
                self._syncAt = 0.0
                self._syncLine = self._syncCounts = ""
            self.changed.emit()
            self._identifyCur()
            if self._connected():
                self._lib.startPosters()
        elif k == "posters" and v:
            self._lib.startPosters()

    def posterUrl(self, kind, title, year, identity=None):
        """Poster from exact selected ID when available; never guess on a rematch."""
        if identity is not None:
            from .posters import exact_identity
            selected = exact_identity(identity)
            if selected is None:
                raise SimklError("Invalid selected poster identity", "schema")
            k, sid, selected_year = selected
            cid = self._cid()
            if not cid:
                raise SimklError("Simkl poster access is unavailable")
            # The exact endpoint cannot fall through to a similarly named
            # show in another category. Verify the response before using art.
            r = _request("GET", f"/{k}/{sid}", cid, self._token(),
                         params={"extended": "full"}, timeout=20)
            supported = {"tv": ("show", "tv"), "anime": ("anime",), "movies": ("movie", "movies")}
            ids = r.get("ids") if isinstance(r, dict) else None
            found = [_catalog_int(ids[n]) for n in ("simkl", "simkl_id") if n in ids] if isinstance(ids, dict) else []
            got_type = r.get("type") if isinstance(r, dict) else None
            got_year = _catalog_int(r.get("year"), 9999) if isinstance(r, dict) else 0
            if (not found or any(n != sid for n in found) or
                    (got_type and got_type not in supported[k]) or
                    (selected_year and got_year and got_year != selected_year)):
                raise SimklError("Wrong or invalid selected Simkl poster response", "schema")
            return _catalog_poster(r.get("poster")) or None

        if not self._connected():
            return None
        norm = lambda t: re.sub(r"[^a-z0-9]+", "", (t or "").lower())
        # Old title-only manual picks cannot identify one of two works with
        # the same title; only the scoped identity above may choose artwork.
        kinds = (kind,) if kind == "movie" else (kind, "anime" if kind == "tv" else "tv")
        for k in kinds:
            rs = _request("GET", "/search/" + k, self._cid(), self._token(), params={"q": title, "limit": 10})
            for r in rs if isinstance(rs, list) else []:
                if norm(r.get("title")) != norm(title):
                    continue
                if year and r.get("year") and abs(int(r["year"]) - int(year)) > 1:
                    continue
                if r.get("poster"):
                    return f"https://simkl.in/posters/{r['poster']}_m.jpg"
        return None

    def _picked(self, path):
        """A title the user chose with 'Pick the right title…', as a /search/file style answer."""
        if rename_pending(self._lib, path):
            return None
        it = self._lib.item(path)
        exact = getattr(self._lib, "providerIdentity", lambda p: None)(path)
        if exact:
            kind, sid, title, year = exact.get("kind"), _catalog_int(exact.get("id")), exact.get("title"), exact.get("year")
        else:
            # Older title-only picks may be reused only for a unique local
            # cohort and an independently typed, stable provider ID.
            legacy = getattr(self._lib, "legacyProviderPick", lambda p, picks: None)(
                path, self._st.get("simklPicks") or {})
            if not isinstance(legacy, dict):
                return None
            ids = legacy.get("ids") or {}
            sid = _catalog_int(ids.get("simkl") or ids.get("simkl_id"))
            if any(_catalog_int(ids[k]) != sid for k in ("simkl", "simkl_id") if k in ids and ids[k]):
                return None
            kind, title, year = legacy.get("catalog_kind"), legacy.get("title"), legacy.get("release_year") or legacy.get("year")
            if kind not in ("tv", "anime", "movies"):
                matches = [r for r in getattr(self, "remote", None) or [] if
                           _catalog_int((r.get("ids") or {}).get("simkl") or (r.get("ids") or {}).get("simkl_id")) == sid]
                typed = {r.get("kind") for r in matches}
                if len(typed) == 1:
                    kind = typed.pop()
                    year = _catalog_int(matches[0].get("year"), 9999) or year
        if kind not in ("tv", "anime", "movies") or not sid or not title:
            return None
        chosen = {"title": title, "ids": {"simkl": sid, "simkl_id": sid},
                  "year": _catalog_int(year, 9999), "catalog_kind": kind}
        common = {"_goodmpv_match": "manual", "catalog_kind": kind}
        if kind == "movies":
            return dict(common, type="movie", movie=chosen) if it["kind"] == "movie" else None
        if it["kind"] != "episode":
            return None
        return dict(common, type="episode", show=chosen,
                    episode={"season": it["season"], "episode": it["episode"]})

    def _identify(self, path, call=None):
        """What is this file on Simkl? A picked title wins, else Simkl's /search/file."""
        if rename_pending(self._lib, path):
            raise SimklError("Rename unresolved episode filenames first", "rename_pending")
        found = self._picked(path)
        if found:
            return found
        body = {"file": os.path.basename(path)}
        res = call("POST", "/search/file", body) if call else _request("POST", "/search/file", self._cid(), self._token(), body)
        if not res or not isinstance(res, dict) or not res.get("type"):
            res = self._byTitle(path)
            if not res:
                raise SimklError("Simkl didn't recognise this video", "no_match")
            # Useful for the existing tracking fallback, not exact identity
            # evidence for hiding a separate catalogue result.
            return dict(res, _goodmpv_match="title")
        # Remember provenance in the local match cache only. Existing tracking
        # payloads select the show's/movie's IDs, not this private marker.
        return dict(res, _goodmpv_match="file")

    def _byTitle(self, path):
        """Fallback when Simkl's filename matcher doesn't know a title yet (new shows): search the
        parsed show/movie name and take only an exact title match (and year, when known)."""
        if rename_pending(self._lib, path):
            return None
        it = self._lib.item(path)
        norm = lambda t: re.sub(r"[^a-z0-9]+", "", (t or "").lower())
        if it.get("kind") == "episode":
            name, kinds = it.get("show"), (("anime", "tv") if it.get("category") == "anime" else ("tv", "anime"))
        elif it.get("kind") == "movie":
            name, kinds = it.get("title"), ("movie",)
        else:
            return None
        if not name:
            return None
        for kind in kinds:
            try:
                rs = _request("GET", "/search/" + kind, self._cid(), self._token(), params={"q": name, "limit": 10})
            except SimklError as e:
                # A quota/network/auth failure is not evidence of absence.
                # Keep durable writes queued rather than discarding them as
                # unrecognised when the fallback never got its answer.
                raise
            if not isinstance(rs, list):
                raise SimklError("Invalid Simkl title lookup", "schema")
            for r in rs:
                if not isinstance(r, dict) or norm(r.get("title")) != norm(name) or not r.get("ids"):
                    continue
                if it.get("year") and r.get("year") and abs(int(r["year"]) - int(it["year"])) > 1:
                    continue
                ids = dict(r["ids"])
                if "simkl_id" in ids:
                    ids.setdefault("simkl", ids["simkl_id"])
                if kind == "movie":
                    return {"type": "movie", "movie": {"title": r["title"], "year": r.get("year"), "ids": ids}}
                return {"type": "episode", "show": {"title": r["title"], "year": r.get("year"), "ids": ids},
                        "episode": {"season": it["season"], "episode": it["episode"]}}
        return None

    # ------------------------------------------------------------ the video playing now (bar button)
    curChanged = Signal()
    _cur = ""
    _curState = "off"          # off | checking | none | watching | watched
    _curTitle = ""
    _curCode = ""
    _matches = {}              # path -> found answer, or None when Simkl has no match
    _asked = set()
    _results = []
    _searching = False

    _rev = 0
    _ctx = ""                  # file the Simkl search/pick is about (show page), else the one playing

    def _bump(self):
        self._rev += 1
        self.curChanged.emit()

    def _revP(self): return self._rev
    rev = Property(int, _revP, notify=curChanged)

    def _canIdentify(self, path):
        retry = getattr(self, "_matchRetry", {})
        return (path not in self._asked and time.monotonic() >= retry.get(path, 0) and
                budget.blocked(self._cid(), self._token())[0] <= 0)

    def _matchFailed(self, path, res):
        if res.status == 0 and res.code in ("no_match", "no_episode"):
            self._matches[path] = None
            return
        # No busy retry from QML bindings or multiple views. Transient errors
        # can be retried by a later deliberate lookup after the cooldown.
        retry = self._matchRetry
        retry[path] = time.monotonic() + max(5 * 60, res.retry_after or 0)
        retry.move_to_end(path)
        while len(retry) > 512:
            retry.popitem(last=False)

    @Slot(str, result=str)
    def matchFor(self, path):
        """'Title (year)' Simkl matched for this file, '' while unknown or with no match. Looks it up once."""
        if not path or rename_pending(self._lib, path):
            return ""
        explicit = getattr(self._lib, "providerIdentity", lambda p: None)(path)
        if explicit:
            picked = self._picked(path)
            if picked:
                self._matches[path] = picked
            return explicit.get("title", "") + (f" ({explicit['year']})" if explicit.get("year") else "")
        if not self._connected():
            return ""
        if path not in self._matches:
            picked = self._picked(path)
            if picked:
                self._matches[path] = picked
            elif self._canIdentify(path):
                self._asked.add(path)

                def done(res, p=path):
                    self._asked.discard(p)
                    if rename_pending(self._lib, p):
                        self._asked.discard(p)
                        self._matches.pop(p, None)
                        return
                    chosen = self._picked(p)
                    if chosen:
                        self._matches[p] = chosen
                        self._refreshCur()
                        return
                    if isinstance(res, SimklError):
                        self._matchFailed(p, res)
                    else:
                        self._matchRetry.pop(p, None)
                        self._matches[p] = res
                        if self.remote and self._st.get("skLib") and not self.elsewhere(p):      # tick it if Simkl says you've seen it
                            self._lib.applyRemote(self.remote, dict(self._st.get("simklPicks") or {}), {p: res}, anime=not self._st.get("malOn"))
                    self._refreshCur()
                self._bg(lambda: self._identify(path), done)
                return ""
        m = self._matches.get(path)
        if not m:
            return ""
        o = m.get("show") or m.get("movie") or {}
        return o.get("title", "") + (f" ({o['year']})" if o.get("year") else "")

    @Slot(str, result=bool)
    def noMatch(self, path):
        return not rename_pending(self._lib, path) and path in self._matches and self._matches[path] is None

    @Slot(str)
    def setContext(self, path):
        self._ctx = path or ""
        self._searchGeneration = getattr(self, "_searchGeneration", 0) + 1
        self._searching = False
        self._results = []
        self._bump()

    @Slot(str)
    def watch(self, path):
        path = path or ""
        if rename_pending(self._lib, path):
            path = ""
        if path == self._cur:
            return
        self._cur = path
        if path:
            d = self._lib.describe(path)
            self._curTitle, self._curCode = d.get("title", ""), d.get("code", "")
        else:
            self._curTitle = self._curCode = ""
        if not self._ctx:
            self._searchGeneration = getattr(self, "_searchGeneration", 0) + 1
            self._searching = False
            self._results = []
        self._identifyCur()

    def _identifyCur(self):
        path = self._cur
        if path and getattr(self._lib, "providerIdentity", lambda p: None)(path):
            picked = self._picked(path)
            if picked:
                self._matches[path] = picked
        if path and not rename_pending(self._lib, path) and self._connected() and path not in self._matches:
            picked = self._picked(path)
            if picked:
                self._matches[path] = picked
            elif self._canIdentify(path):
                self._asked.add(path)
                self._curState = "checking"
                self._bump()

                def done(res, p=path):
                    self._asked.discard(p)
                    if rename_pending(self._lib, p):
                        self._matches.pop(p, None)
                        self._refreshCur()
                        return
                    chosen = self._picked(p)
                    if chosen:
                        self._matches[p] = chosen
                        self._refreshCur()
                        return
                    if isinstance(res, SimklError):
                        self._matchFailed(p, res)
                    else:
                        self._matchRetry.pop(p, None)
                        self._matches[p] = res
                        if self.remote and self._st.get("skLib") and not self.elsewhere(p):      # tick it if Simkl says you've seen it
                            self._lib.applyRemote(self.remote, dict(self._st.get("simklPicks") or {}), {p: res}, anime=not self._st.get("malOn"))
                    self._refreshCur()
                self._bg(lambda: self._identify(path), done)
                return
        self._refreshCur()

    def _refreshCur(self):
        p = self._cur
        if not p or rename_pending(self._lib, p) or not self._connected():
            st = "off"
        elif p not in self._matches:
            st = "checking" if self._curState == "checking" else "watching"
        elif self._matches[p] is None:
            st = "none"
        elif self._lib.isWatched(p):
            st = "watched"
        else:
            st = "watching"
        self._curState = st
        self._bump()

    def _libraryChanged(self):
        for p in list(self._matches):
            if rename_pending(self._lib, p):
                self._matches.pop(p, None)
                self._asked.discard(p)
        self._refreshCur()

    def _curStateP(self): return self._curState
    curState = Property(str, _curStateP, notify=curChanged)
    def _curTitleP(self):
        m = self._matches.get(self._cur) if not rename_pending(self._lib, self._cur) else None
        if m:
            t = (m.get("show") or m.get("movie") or {}).get("title")
            if t:
                return t
        return self._curTitle
    curTitle = Property(str, _curTitleP, notify=curChanged)
    def _curCodeP(self): return self._curCode
    curCode = Property(str, _curCodeP, notify=curChanged)
    def _fileTitleP(self): return self._curTitle
    fileTitle = Property(str, _fileTitleP, notify=curChanged)
    def _resultsP(self): return self._results
    results = Property("QVariantList", _resultsP, notify=curChanged)
    def _searchingP(self): return self._searching
    searching = Property(bool, _searchingP, notify=curChanged)
    _searchErr = ""
    def _searchErrP(self): return self._searchErr
    searchError = Property(str, _searchErrP, notify=curChanged)

    @Slot()
    def watchNow(self):
        """'Mark as watched' for the video playing now, without waiting for the end."""
        p = self._cur
        if not p:
            return
        self._lib.setWatched(p, True)
        self.markWatched(p)
        self._refreshCur()

    @Slot()
    def unwatch(self):
        """'Mark as not watched' for the video playing now."""
        p = self._cur
        if not p:
            return
        self._lib.holdAuto(p)
        self._lib.setWatched(p, False)
        if self._connected() and not rename_pending(self._lib, p):
            self._queue.append({"op": "unwatch", "path": p, "at": time.time()})
            self._saveQueue()
            self.flush()
        self._refreshCur()

    @Slot(str)
    def unwatchPath(self, path):
        """'Mark as not watched' for an episode file in the library."""
        if not path:
            return
        self._lib.holdAuto(path)
        self._lib.setWatched(path, False)
        if self._connected() and not rename_pending(self._lib, path):
            self._queue.append({"op": "unwatch", "path": path, "at": time.time()})
            self._saveQueue()
            self.flush()
        if path == self._cur:
            self._refreshCur()

    def find(self, text, cat):
        """Typed public catalog search: local TV classification must not hide anime."""
        cid, token = self._cid(), self._token()
        try:
            rows = search_catalog(cid, "", text)
        except SimklError as exc:
            if exc.code != "user_token_required" or not token:
                raise
            rows = search_catalog(cid, token, text)
        kinds = {"movies"} if cat == "movie" else {"tv", "anime"}
        labels = {"tv": "TV", "anime": "Anime", "movies": "Movie"}
        return [{"title": r["title"], "release_year": r["year"], "year": " · ".join(
                    x for x in (str(r["year"] or ""), labels[r["kind"]]) if x),
                 "source": "Simkl", "kind": "movie" if r["kind"] == "movies" else "show",
                 "catalog_kind": r["kind"], "sid": r["sid"], "ids": r["ids"]}
                for r in rows if r["kind"] in kinds][:16]

    def choose(self, path, result):
        """Persist an explicit, typed selection for this exact local cohort."""
        if not path or rename_pending(self._lib, path) or not isinstance(result, dict):
            return False
        kind, title = result.get("catalog_kind"), _catalog_text(result.get("title"))
        ids = result.get("ids")
        if kind not in ("tv", "anime", "movies") or not title or not isinstance(ids, dict):
            return False
        present = [ids[k] for k in ("simkl_id", "simkl") if k in ids and ids[k] not in (None, "")]
        stable = [_catalog_int(v) for v in present]
        if not stable or not stable[0] or any(v != stable[0] for v in stable):
            return False
        sid = stable[0]
        if result.get("sid") is not None and _catalog_int(result["sid"]) != sid:
            return False
        year = _catalog_int(result.get("release_year"), 9999)
        setter = getattr(self._lib, "setProviderIdentity", None)
        if not callable(setter):
            return False
        affected = setter(path, kind, sid, title, year)
        if not affected:
            return False
        selected = {os.path.normcase(os.path.abspath(p)) for p in (*affected, path)}
        for p in set(self._matches) | self._asked:
            if os.path.normcase(os.path.abspath(p)) in selected:
                self._matches.pop(p, None)
                self._asked.discard(p)
        for p in affected:
            chosen = self._picked(p)
            if chosen:
                self._matches[p] = chosen
        # A local metadata correction must not mark anything watched, change
        # either provider's remote list, or re-send old watch history.
        _log("simkl", f"Local manual match saved: {kind}; {len(affected)} files updated.")
        self._refreshCur()
        return True

    @Slot(str)
    def search(self, text):
        text = (text or "").strip()
        if not text or not self._cid():
            return
        ctx = self._ctx or self._cur
        if rename_pending(self._lib, ctx):
            return
        cat = self._lib.describe(ctx).get("category", "tv") if ctx else "tv"
        self._searchGeneration = getattr(self, "_searchGeneration", 0) + 1
        mine = self._searchGeneration
        self._searching, self._results, self._searchErr = True, [], ""
        self._bump()
        def done(res):
            if mine != self._searchGeneration or ctx != (self._ctx or self._cur):
                return
            self._searching = False
            if rename_pending(self._lib, ctx):
                self._results = []
                self._bump()
                return
            if isinstance(res, Exception):
                self._searchErr = str(res)
                self._results = []
            else:
                self._results = res
            self._bump()
        self._bg(lambda: self.find(text, cat), done)

    @Slot(int, result=bool)
    def pick(self, index):
        """Use search result `index` for this show/movie from now on."""
        ctx = self._ctx or self._cur
        if not (0 <= index < len(self._results)) or not ctx or rename_pending(self._lib, ctx):
            return False
        if not self.choose(ctx, self._results[index]):
            return False
        self._searchGeneration = getattr(self, "_searchGeneration", 0) + 1
        self._results = []
        self._bump()
        return True

    def _historyBody(self, found):
        if found["type"] == "movie":
            return {"movies": [{"ids": found["movie"]["ids"]}]}
        if found["type"] == "episode":
            ep = found["episode"]
            return {"shows": [{"ids": found["show"]["ids"],
                               "seasons": [{"number": ep.get("season", 1), "episodes": [{"number": ep["episode"]}]}]}]}
        raise SimklError("Simkl matched the show but not the episode", "no_episode")

    def _tracks(self, path):
        if rename_pending(self._lib, path) or self.elsewhere(path):
            return False
        cat = self._lib.describe(path).get("category", "tv")
        if cat == "anime" and not self._st.get("skAnime"):
            return False
        if cat == "movie" and not self._st.get("skMovies"):
            return False
        return True

    # ------------------------------------------------------------ library progress from Simkl
    _pulling = False
    remote = None
    _synced = ""
    _syncLine = ""
    _syncCounts = ""

    def _syncedP(self):
        return " · ".join(x for x in (self._readError, self._syncLine) if x)
    syncLine = Property(str, _syncedP, notify=changed)

    def _readIdentity(self):
        return self._cid(), self._user(), self._token()

    def nextAutomaticDelay(self):
        if not self._connected() or not self._cid():
            return None
        if self._pulling or self._flushing:
            return 30
        return max(self._readGate.next_delay(self.READ_PERIOD), budget.blocked(self._cid(), self._token())[0])

    def readReconnected(self):
        self._readGate.reconnected()

    def automaticPull(self):
        """Read-only background request; return seconds until next eligible try."""
        if not self._connected() or not self._cid():
            return None
        if self._flushing:
            self._pullAfterFlush = True
            return 30
        if self._pulling:
            return 30
        wait = max(self._readGate.delay(self.READ_GAP), budget.blocked(self._cid(), self._token())[0])
        if wait > 0:
            return wait
        self.pullWatched(automatic=True)
        return self.READ_PERIOD

    @Slot()
    def refreshAfterWatching(self):
        """Returning from playback needn't repeat an already current read."""
        if self._queue or self._flushing:
            self._pullAfterFlush = True
        elif self._readGate.delay(60) <= 0:
            self.pullWatched()

    _pullAfterFlush = False
    _pullAgain = False

    @Slot()
    def pullWatched(self, automatic=False):
        if not self._connected() or not self._cid():
            return
        if self._pulling:
            if not automatic:
                self._pullAgain = True    # an explicit completed mutation may need a newer read
            return
        if max(self._readGate.delay(self.READ_GAP if automatic else 0), budget.blocked(self._cid(), self._token())[0]) > 0:
            return
        self._pulling = True
        self._readGate.begin()
        identity = self._readIdentity()
        hold_epoch = self._holdEpoch
        cid, _, tok = identity

        last, have_cache = self._seen, self.remote is not None
        cached_rows = list(self.remote or [])

        def work():
            # a few hundred bytes: when your Simkl list last changed. Same as last time = nothing to download.
            act = _request("GET", "/sync/activities", cid, tok, timeout=15)
            if not isinstance(act, dict):
                raise SimklError("Invalid activity response", "schema")
            mark = json.dumps(act, sort_keys=True) if act else ""
            kinds = _changed_list_types(last, act, have_cache)
            if (mark and mark == last and have_cache) or (mark and not kinds and have_cache):
                budget.cache_hit("unchanged")
                return ("same", mark)
            # A changed type replaces only its own complete cached list.
            # This preserves exact removals and avoids a blind full-library pull.
            out = [it for it in cached_rows if it.get("kind") not in kinds] if have_cache else []
            for kind in kinds:
                params = {"extended": "full"}
                if kind != "movies":
                    params["next_watch_info"] = "yes"
                r = _request("GET", f"/sync/all-items/{kind}", cid, tok, params=params, timeout=30)
                if not isinstance(r, dict) or (kind in r and not isinstance(r[kind], list)):
                    raise SimklError("Invalid list response", "schema")
                rows = r.get(kind, [])
                if r and kind not in r:
                    raise SimklError("Invalid list response", "schema")
                for it in rows:
                    o = it.get("show") or it.get("movie") or {}
                    seen = [[se.get("number") or 1, ep.get("number")] for se in it.get("seasons") or []
                            for ep in se.get("episodes") or [] if ep.get("number")]
                    out.append({"kind": kind, "title": o.get("title", ""), "year": o.get("year"), "ids": o.get("ids") or {},
                                "status": "dropped" if it.get("status") == "notinteresting" else it.get("status") or "", "last": it.get("last_watched") or "",
                                "count": int(it.get("watched_episodes_count") or 0),
                                **_next_watch_fields(it, kind), "watched": seen, "rating": it.get("user_rating"),
                                **({"availabilityKnown": _availability_known(it)} if kind != "movies" else {}),
                                "added": it.get("added_to_watchlist_at") or "", "notAired": int(it.get("not_aired_episodes_count") or 0),
                                "poster": o.get("poster") or "", "lastAt": it.get("last_watched_at") or "",
                                "total": int(it.get("total_episodes_count") or 0), "animeType": it.get("anime_type") or "",
                                "runtime": o.get("runtime") or 0})
            return (out, mark)

        def done(res):
            self._pulling = False
            again, self._pullAgain = self._pullAgain, False
            try:
                if identity != self._readIdentity():
                    return             # never publish a previous account's response
                if hold_epoch != self._holdEpoch:
                    # This read started before a confirmed status-only write.
                    # Do not restore its old list state.
                    QTimer.singleShot(1500, self.pullWatched)
                    return
                if isinstance(res, Exception):
                    reason = self._readGate.failed(res)
                    self._readError = f"{reason} · will retry"
                    if not self._flushing and not self._queue:
                        self._setStatus("error", "Simkl refresh: " + self._readError)
                    _log("simkl", "Automatic list refresh: " + reason.lower() + "; cached list retained", "warn")
                    self.changed.emit()
                    return
                self._readGate.success()
                self._readError = ""
                if not self._flushing and not self._queue:
                    self._setStatus("ok", "Simkl is up to date")
                items, mark = res
                if items == "same":
                    # Global activity may advance only for an unrelated bucket
                    # (settings/custom lists). Our cached list remains complete.
                    if mark and mark != self._seen:
                        self._seen = mark
                        try:
                            with open(self.listPath + ".tmp", "w", encoding="utf-8") as f:
                                json.dump({"user": identity[1], "activity": mark, "at": time.time(), "items": self.remote or []}, f)
                            os.replace(self.listPath + ".tmp", self.listPath)
                        except OSError:
                            pass
                    self._syncAt = time.time()
                    self._syncLine = f"Last synced {time.strftime('%H:%M')}{self._syncCounts}"
                    self.changed.emit()
                else:
                    self._seen = mark
                    at = time.time()
                    try:
                        with open(self.listPath + ".tmp", "w", encoding="utf-8") as f:
                            json.dump({"user": identity[1], "activity": mark, "at": at, "items": items}, f)
                        os.replace(self.listPath + ".tmp", self.listPath)
                    except OSError:
                        pass
                    self._useRemote(items, at)
                if again:
                    QTimer.singleShot(1500, self.pullWatched)
            finally:
                self.readFinished.emit()
        self._bg(work, done)

    def _useRemote(self, res, at):
        everything, mal = res, bool(self._st.get("malOn"))
        if mal:
            res = [x for x in res if x["kind"] != "anime"]
        eps = sum(x["count"] for x in res if x["kind"] != "movies")
        movies = sum(1 for x in res if x["kind"] == "movies" and x["status"] == "completed")
        self._syncCounts = f" · {eps} episodes, {movies} movies"
        self._syncAt = at
        self._syncLine = f"Last synced {time.strftime('%H:%M', time.localtime(at))}{self._syncCounts}" if at else "Cached list"
        self.remote = everything       # for the show pages and "Coming up"
        self._restoreLegacyIdentities()
        self.reconcileLocal()
        self.changed.emit()

    def _restoreLegacyIdentities(self):
        """Upgrade only unique old title-keyed picks whose exact ID is typed
        by the already received account snapshot. Never guess using titles.
        """
        old = self._st.get("simklPicks") or {}
        if not isinstance(old, dict) or not old or getattr(self, "_promotingLegacy", False):
            return
        legacy = getattr(self._lib, "legacyProviderPick", None)
        identity = getattr(self._lib, "providerIdentity", None)
        setter = getattr(self._lib, "setProviderIdentity", None)
        if not all(callable(x) for x in (legacy, identity, setter)):
            return
        candidates = {str(k) for k, p in old.items() if isinstance(p, dict) and
                      p.get("catalog_kind") not in ("tv", "anime", "movies")}
        if not candidates:
            return
        self._promotingLegacy = True
        try:
            for path, item in list(getattr(self._lib, "_byPath", {}).items()):
                if (item.get("show") or item.get("title")) not in candidates or identity(path):
                    continue
                if not legacy(path, old):
                    continue
                chosen = self._picked(path)
                if not chosen:
                    continue
                detail = chosen.get("show") or chosen.get("movie") or {}
                sid = (detail.get("ids") or {}).get("simkl")
                kind = chosen.get("catalog_kind")
                # _picked only accepts the exact ID in the remote typed
                # snapshot for an untyped legacy record.
                if setter(path, kind, sid, detail.get("title"), detail.get("year") or 0):
                    _log("simkl", "Recovered an earlier exact manual match from a verified provider ID.")
        finally:
            self._promotingLegacy = False

    def reconcileLocal(self):
        """Use cached account history for newly found files, with no GET."""
        if self.remote is None or not self._connected() or not self._st.get("skLib"):
            return
        mal = bool(self._st.get("malOn"))
        res = [x for x in self.remote if x["kind"] != "anime"] if mal else self.remote
        self._lib.applyRemote(res, dict(self._st.get("simklPicks") or {}),
                              {p: m for p, m in self._matches.items() if not rename_pending(self._lib, p) and not self.elsewhere(p)}, anime=not mal)

    @Slot(str)
    def markWatched(self, path):
        if not self._connected() or not self._tracks(path):
            return
        self._queue.append({"op": "watched", "path": path, "at": time.time()})
        self._saveQueue()
        self.flush()

    @Slot(str)
    def drop(self, path):
        """Mark the show that `path` belongs to as Dropped."""
        if not self._connected() or not path or rename_pending(self._lib, path):
            return
        self._queue.append({"op": "drop", "path": path, "at": time.time()})
        self._saveQueue()
        self.flush()

    _flushing = False

    @Slot()
    def flush(self):
        if self._flushing or self._holdActionBusy or not self._queue or not self._connected() or not self._cid():
            return
        wait, reason = budget.blocked(self._cid(), self._token())
        if wait > 0:
            if reason in ("user_limit_exceeded", "app_limit_exceeded"):
                self._setStatus("error", "Simkl quota reached; updates remain queued until reset")
            else:
                self._setStatus("error", "Simkl temporarily rate limited; updates remain queued")
            self._retry.start(max(1000, math.ceil(wait * 1000) + 100))
            return
        if self._retry.interval() != 5 * 60 * 1000:
            self._retry.start(5 * 60 * 1000)
        jobs = [j for j in self._queue if not rename_unclassified(self._lib, j.get("path"))]
        if not jobs:
            return
        self._flushing = True
        self._setStatus("busy", "Updating Simkl…")
        cid, tok = self._cid(), self._token()
        ref = str(self._st.get("simklRefresh") or "")
        exp = float(self._st.get("simklExpires") or 0)
        renewed = {}

        def renew():
            nonlocal tok
            if not ref:
                raise SimklError("Simkl sign-in expired · connect again in Settings", "expired", 401)
            got = _refresh(cid, ref)
            renewed.update(got)
            budget.link(tok, got["access_token"])
            tok = got["access_token"]

        def call(method, path, body):
            try:
                return _request(method, path, cid, tok, body)
            except SimklError as e:
                if e.status != 401 or renewed:
                    raise
                renew()
                return _request(method, path, cid, tok, body)

        def work():
            done, msgs, moved = [], [], []
            ignored = 0
            if ref and exp and time.time() > exp - 86400:
                try:
                    renew()
                except SimklError as e:
                    if e.status == 401:
                        return e
            for job in jobs:
                try:
                    if rename_pending(self._lib, job["path"]):
                        done.append(job)
                        ignored += 1
                        continue                    # invalid old filename job; keep local history
                    found = self._identify(job["path"], call)
                    if rename_pending(self._lib, job["path"]):
                        done.append(job)
                        ignored += 1
                        continue
                    fi = (found.get("show") or {}).get("ids") or {}
                    if self.foundAnime(fi.get("simkl") or fi.get("simkl_id")):
                        moved.append(job)
                        done.append(job)
                        continue
                    if job["op"] == "watched":
                        body = self._historyBody(found)
                        when = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(job["at"]))
                        for group in body.values():
                            for it in group:
                                if "seasons" in it:
                                    for s in it["seasons"]:
                                        for e in s["episodes"]:
                                            e["watched_at"] = when
                                else:
                                    it["watched_at"] = when
                        call("POST", "/sync/history", body)
                    elif job["op"] == "unwatch":
                        call("POST", "/sync/history/remove", self._historyBody(found))
                        t = (found.get("show") or found.get("movie") or {}).get("title", "")
                        msgs.append(f"{t} marked as not watched on Simkl")
                    else:
                        show = found.get("show") or found.get("movie")
                        key = "shows" if found.get("show") else "movies"
                        call("POST", "/sync/add-to-list", {key: [{"to": "dropped", "ids": show["ids"]}]})
                        msgs.append(f"{show.get('title', 'Show')} marked as Dropped on Simkl")
                    if job["op"] == "watched":
                        t = (found.get("show") or found.get("movie") or {}).get("title", "")
                        ep = found.get("episode") or {}
                        msgs.append(f"{t}{' · S%02dE%02d' % (ep.get('season', 1), ep['episode']) if ep.get('episode') else ''} marked as watched on Simkl")
                    done.append(job)
                except SimklError as e:
                    if e.code == "rename_pending":
                        done.append(job)
                        ignored += 1
                    elif e.status == 0 and e.code in ("no_match", "no_episode"):
                        done.append(job)     # never going to work: don't retry forever
                        msgs.append(str(e))
                    elif e.status == 401:
                        return e             # sign-in no longer valid
                    else:
                        break                # offline: keep the rest for later
            if ignored:
                _log("simkl", f"Skipped {ignored} obsolete numbered-file tracking changes; local progress retained.", "warn")
                msgs.append("Unidentified episode changes were kept local")
            return done, msgs, moved

        def finished(res):
            self._flushing = False
            if renewed.get("access_token"):
                self._saveTokens(renewed)
            if isinstance(res, SimklError):
                if res.status == 401 and not renewed:
                    self.disconnect()
                self._setStatus("error", str(res))
                return
            done, msgs, moved = res
            self._queue = [j for j in self._queue if j not in done]
            self._saveQueue()
            for j in moved:
                self.handOver.emit(j)
            self.changed.emit()
            if self._queue:
                self._setStatus("error", "Couldn't reach Simkl · will try again")
            else:
                self._setStatus("ok", msgs[-1] if msgs else "Simkl is up to date")
            if done and self._queue:          # more arrived while we were busy
                self.flush()
            elif (self._pullAfterFlush or done) and not self._queue:
                self._pullAfterFlush = False
                QTimer.singleShot(1500, self.pullWatched)  # give Simkl a moment to count the mark

        self._bg(work, finished)

    def _saveQueue(self):
        tmp = self.queuePath + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._queue, f)
        os.replace(tmp, self.queuePath)
        self.changed.emit()
