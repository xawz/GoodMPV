"""Lazy, exact rating lookups for an opened detail, never a catalog crawl.

Simkl catalog metadata is fetched using the configured client ID, not the user's
account token. IMDb's optional personal/non-commercial dataset is downloaded
only after explicit opt-in; the private local index is never bundled or synced.
Sources: https://api.simkl.org/api-reference/simkl/redirect
https://data.imdb.com/non-commercial-datasets/
https://help.imdb.com/article/imdb/general-information/can-i-use-imdb-data-in-my-software/G5JTRESSHJBBHTGX
"""
from __future__ import annotations

from collections import OrderedDict
import gzip
import math
import os
from pathlib import Path
from queue import Queue, Empty, Full
import re
import sqlite3
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

from PySide6.QtCore import QObject, Signal, Slot, QCoreApplication
from . import simkl as _simkl
from .console import log as _log

IMDB_ATTRIBUTION = "Information courtesy of IMDb (https://www.imdb.com). Used with permission."
IMDB_DATASET = "https://datasets.imdbws.com/title.ratings.tsv.gz"
IMDB_SETTING = "imdbRatingsPersonal"
IMDB_REFRESH = 7 * 24 * 3600
_CACHE_LIMIT = 256
_QUEUE_LIMIT = 8
_METADATA_TTL = 6 * 3600
_RATING_TTL = 3600
_NEGATIVE_TTL = 15 * 60
_MAX_COMPRESSED = 40 * 1024 * 1024
_MAX_EXPANDED = 192 * 1024 * 1024
_MAX_ROWS = 5_000_000
_DOWNLOAD_DEADLINE = 120
_KINDS = {"tv", "anime", "movies"}


def _ids(node):
    ids = node.get("ids") if isinstance(node, dict) else None
    return ids if isinstance(ids, dict) else {}


def positive_id(value):
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return ""
    value = str(value)
    return value if re.fullmatch(r"[1-9][0-9]{0,18}", value) else ""


def imdb_id(value):
    return value if isinstance(value, str) and re.fullmatch(r"tt[0-9]{7,12}", value) and int(value[2:]) else ""


def _sid(ids):
    present = [positive_id(ids.get(k)) for k in ("simkl", "simkl_id") if ids.get(k) not in (None, "")]
    return present[0] if present and present[0] and all(x == present[0] for x in present) else ""


def _score(row):
    if not isinstance(row, dict) or isinstance(row.get("rating"), bool):
        return {}
    try:
        n = float(row.get("rating"))
    except (TypeError, ValueError, OverflowError):
        return {}
    if not math.isfinite(n) or not 0 < n <= 10:
        return {}
    out = {"rating": n}
    votes = row.get("votes")
    if positive_id(votes):
        out["votes"] = int(votes)
    return out


def _title(title):
    if not isinstance(title, str):
        return ""
    text = unicodedata.normalize("NFKC", title).casefold().replace("&", " and ")
    return " ".join("".join(c if c.isalnum() else " " for c in text).split())


def _year(value):
    value = positive_id(value)
    return int(value) if value and 1888 <= int(value) <= 2200 else 0


def _titles(node):
    return {_title(node.get(k)) for k in ("title", "en_title", "title_en", "title_romaji") if node.get(k)}


def _typed(node, kind):
    actual = node.get("type")
    if not actual:
        return True  # exact typed endpoint already names its catalog
    return actual in {"tv": ("show", "tv"), "movies": ("movie", "movies"), "anime": ("anime",)}[kind]


def _verified_detail(kind, sid, detail, *, mal="", title="", year=0):
    if kind not in _KINDS or not isinstance(detail, dict) or not detail.get("title") or not _typed(detail, kind):
        return {}
    ids = _ids(detail)
    if _sid(ids) != sid or (mal and positive_id(ids.get("mal")) != mal):
        return {}
    if title and (title not in _titles(detail) or _year(detail.get("year")) != year):
        return {}
    ratings = detail.get("ratings") if isinstance(detail.get("ratings"), dict) else {}
    clean_ids = {"simkl": int(sid)}
    for key, validator in (("mal", positive_id), ("imdb", imdb_id)):
        v = validator(ids.get(key))
        if v:
            clean_ids[key] = v
    return {"kind": kind, "ids": clean_ids, "ratings": {k: v for k in ("simkl", "imdb", "mal") if (v := _score(ratings.get(k)))}}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _redirect_location(location):
    try:
        u = urllib.parse.urlsplit(location)
    except (TypeError, ValueError):
        return None
    if u.scheme != "https" or u.netloc != "simkl.com" or u.query or u.fragment:
        return None
    m = re.fullmatch(r"/(anime|tv|movies)/([1-9][0-9]{0,18})(?:/[a-zA-Z0-9_-]+)?/?", u.path)
    return (m.group(1), m.group(2)) if m else None


def _redirect_mal(cid, mal):
    # Only inspect Location; never visit the public HTML or echo credentials
    # to the destination. Official /redirect is for occasional opened details.
    q = urllib.parse.urlencode({"to": "simkl", "mal": mal, "client_id": cid,
                                "app-name": _simkl.APP_NAME, "app-version": _simkl.APP_VERSION})
    req = urllib.request.Request(_simkl.API + "/redirect?" + q,
                                 headers={"User-Agent": _simkl.UA})
    try:
        with urllib.request.build_opener(_NoRedirect()).open(req, timeout=12) as r:
            return None
    except urllib.error.HTTPError as e:
        try:
            return _redirect_location(e.headers.get("Location", "")) if e.code in (301, 302, 307, 308) else None
        finally:
            e.close()


def _mal_detail(cid, mal):
    route = _redirect_mal(cid, mal)
    if not route or route[0] != "anime":
        return {}
    kind, sid = route
    detail = _simkl._request("GET", f"/{kind}/{sid}", cid, "", timeout=12)
    return _verified_detail(kind, sid, detail, mal=mal)


def _local_detail(cid, title, year, kind):
    canonical = _title(title)
    # Do not guess on a yearless title, or accept a similar sequel/remake.
    if not canonical or not year or kind not in _KINDS:
        return {}
    cards = _simkl.search_catalog(cid, "", f"{title} {year}")
    matches = {}
    for card in cards if isinstance(cards, list) else ():
        if not isinstance(card, dict) or card.get("kind") != kind or _year(card.get("year")) != year or canonical not in _titles(card):
            continue
        sid = _sid(_ids(card))
        if sid and sid == positive_id(card.get("sid")):
            matches[sid] = card
    if len(matches) != 1 or len(cards) >= _simkl.CATALOG_SEARCH_LIMIT:
        return {}
    sid, card = next(iter(matches.items()))
    detail = _simkl._request("GET", f"/{kind}/{sid}", cid, "", timeout=12)
    result = _verified_detail(kind, sid, detail, title=canonical, year=year)
    # Reject contradictory exact IMDb IDs instead of choosing silently.
    first = imdb_id(_ids(card).get("imdb"))
    last = imdb_id(_ids(result).get("imdb"))
    if first and last and first != last:
        return {}
    if result:
        if first and not last:
            result["ids"]["imdb"] = first
        # Both responses identify exactly the same catalog entry. Preserve a
        # real score supplied by search if the detail response omits it; never
        # use another source's rating or overwrite a present detail rating.
        searched = card.get("ratings") or {}
        if isinstance(searched, dict):
            for provider in ("simkl", "imdb", "mal"):
                score = _score(searched.get(provider))
                if score:
                    result["ratings"].setdefault(provider, score)
    return result


class _BoundedReader:
    def __init__(self, source, permitted, deadline):
        self.source, self.permitted, self.deadline = source, permitted, deadline
        self.amount = 0

    def read(self, size=-1):
        if not self.permitted() or time.monotonic() > self.deadline:
            raise OSError("IMDb download cancelled or timed out")
        room = _MAX_COMPRESSED - self.amount + 1
        raw = self.source.read(room if size < 0 else min(size, room))
        self.amount += len(raw)
        if self.amount > _MAX_COMPRESSED:
            raise OSError("IMDb download exceeded its size limit")
        return raw


def _build_index(source, destination, permitted=lambda: True):
    """Bounded gzip stream -> atomic, private index. Failed refresh keeps old data."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="imdb-ratings-", suffix=".tmp", dir=destination.parent)
    os.close(fd)
    db = None
    try:
        db = sqlite3.connect(tmp)
        db.execute("PRAGMA journal_mode=OFF")
        db.execute("PRAGMA synchronous=OFF")
        db.execute("PRAGMA user_version=1")
        db.execute("CREATE TABLE ratings (id TEXT PRIMARY KEY, score REAL NOT NULL, votes INTEGER NOT NULL) WITHOUT ROWID")
        deadline = time.monotonic() + _DOWNLOAD_DEADLINE
        bounded = _BoundedReader(source, permitted, deadline)
        with gzip.GzipFile(fileobj=bounded, mode="rb") as gz:
            if gz.readline(128).rstrip(b"\r\n") != b"tconst\taverageRating\tnumVotes":
                raise ValueError("IMDb ratings header not recognized")
            count, size, batch = 0, 0, []
            while True:
                row = gz.readline(128)
                if not row:
                    break
                size += len(row)
                count += 1
                if size > _MAX_EXPANDED or count > _MAX_ROWS or len(row) >= 128:
                    raise ValueError("IMDb ratings row or dataset exceeded its limit")
                ident, score, votes = row.rstrip(b"\r\n").decode("ascii").split("\t")
                if not imdb_id(ident) or not positive_id(votes):
                    raise ValueError("IMDb ratings record not recognized")
                value = _score({"rating": score, "votes": votes})
                if not value:
                    raise ValueError("IMDb ratings score not recognized")
                batch.append((ident, value["rating"], value["votes"]))
                if len(batch) >= 10_000:
                    if not permitted() or time.monotonic() > deadline:
                        raise OSError("IMDb indexing cancelled or timed out")
                    db.executemany("INSERT INTO ratings VALUES (?, ?, ?)", batch)
                    batch.clear()
            if batch:
                db.executemany("INSERT INTO ratings VALUES (?, ?, ?)", batch)
            if not count:
                raise ValueError("IMDb ratings file contained no records")
        if not permitted() or time.monotonic() > deadline:
            raise OSError("IMDb indexing cancelled or timed out")
        db.commit()
        db.close()
        db = None
        os.replace(tmp, destination)
    finally:
        if db is not None:
            db.close()
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


def _download_index(destination, permitted):
    if not permitted():
        raise OSError("IMDb personal-use opt-in required")
    req = urllib.request.Request(IMDB_DATASET, headers={"User-Agent": "GoodMPV/1.0 (personal ratings)"})
    with urllib.request.build_opener(_NoRedirect()).open(req, timeout=20) as source:
        size = source.headers.get("Content-Length")
        if size and int(size) > _MAX_COMPRESSED:
            raise ValueError("IMDb ratings download too large")
        _build_index(source, destination, permitted)


def _read_rating(destination, ident):
    # Mode=ro never creates or mutates a user's existing cache during lookup.
    path = Path(destination).absolute().as_uri() + "?mode=ro"
    db = sqlite3.connect(path, uri=True, timeout=0.5)
    try:
        if db.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise ValueError("Unsupported IMDb ratings index")
        row = db.execute("SELECT score, votes FROM ratings WHERE id=?", (ident,)).fetchone()
    finally:
        db.close()
    return _score({"rating": row[0], "votes": row[1]}) if row else {}


class RatingSources(QObject):
    """One lazy worker, small LRU caches, no GUI blocking or eager requests."""
    changed = Signal()
    _done = Signal(object)

    def __init__(self, settings, simkl, parent=None):
        super().__init__(parent)
        self._settings, self._sk = settings, simkl
        self._enabled = settings.get(IMDB_SETTING) is True
        self._db = Path(settings.folder) / "imdb-personal-ratings.sqlite3"
        self._cache = OrderedDict()
        self._pending = set()
        self._jobs = Queue(maxsize=_QUEUE_LIMIT)
        self._stop = threading.Event()
        self._thread = None
        self._retry_download = 0.0
        self._done.connect(self._complete)
        settings.valueChanged.connect(self._settingChanged)
        if QCoreApplication.instance():
            QCoreApplication.instance().aboutToQuit.connect(self.close)

    @Slot(str, "QVariant")
    def _settingChanged(self, key, value):
        if key == IMDB_SETTING:
            self._enabled = self._settings.get(IMDB_SETTING) is True
            for k in list(self._cache):
                if k[0] == "imdb":
                    del self._cache[k]
            if self._enabled:
                self._retry_download = 0.0
            self.changed.emit()
        elif key == "skClient":
            # Request keys include the current client identity; old results are
            # not reused if the user has changed it. Nothing logs this key.
            self.changed.emit()

    def _allowed(self):
        return self._enabled and not self._stop.is_set()

    def _get(self, key, args, default):
        if self._stop.is_set():
            return default
        cached = self._cache.get(key)
        if cached:
            self._cache.move_to_end(key)
            if time.monotonic() < cached[0]:
                return cached[1]
        if key not in self._pending:
            try:
                self._jobs.put_nowait((key, args))
            except Full:
                return cached[1] if cached else default
            self._pending.add(key)
            if self._thread is None:
                self._thread = threading.Thread(target=self._worker, name="Title ratings", daemon=True)
                self._thread.start()
        return cached[1] if cached else default

    def for_mal(self, mal_id):
        mal, cid = positive_id(mal_id), self._sk._cid()
        return self._get(("mal", cid, mal), (cid, mal), {"state": "checking"}) if mal and cid else {}

    def for_local(self, title, year, kind):
        canon, year, cid = _title(title), _year(year), self._sk._cid()
        if not canon or not year or kind not in _KINDS or not cid:
            return {}
        return self._get(("local", cid, canon, year, kind), (cid, title, year, kind), {"state": "checking"})

    def peek_local(self, title, year, kind):
        """Return only an existing fresh, verified local identity; never enqueue."""
        canon, year, cid = _title(title), _year(year), self._sk._cid()
        if self._stop.is_set() or not canon or not year or kind not in _KINDS or not cid:
            return {}
        cached = self._cache.get(("local", cid, canon, year, kind))
        if not cached or time.monotonic() >= cached[0]:
            return {}
        doc = cached[1]
        sid = _sid(_ids(doc))
        if not sid or not isinstance(doc, dict) or doc.get("kind") != kind:
            return {}
        # Only the identity matters here, not scores. A copy prevents search
        # consumers from mutating the existing rating result/cache.
        return {"kind": kind, "ids": dict(_ids(doc))}

    def imdb_rating(self, value):
        ident = imdb_id(value)
        if not ident:
            return {"state": "unavailable"}
        if not self._allowed():
            return {"state": "disabled"}
        return self._get(("imdb", ident), (ident,), {"state": "checking"})

    def _imdb(self, ident):
        if not self._allowed():
            return {"state": "disabled"}
        now = time.time()
        try:
            fresh = 0 <= now - self._db.stat().st_mtime < IMDB_REFRESH
        except OSError:
            fresh = False
        failed = False
        if not fresh and time.monotonic() >= self._retry_download:
            try:
                _log("library", "IMDb personal ratings: refreshing local dataset")
                _download_index(self._db, self._allowed)
                _log("library", "IMDb personal ratings: local dataset ready")
            except Exception:
                failed = True
                self._retry_download = time.monotonic() + _NEGATIVE_TTL
                if self._allowed():
                    _log("library", "IMDb personal ratings: dataset unavailable; retry deferred", "warn")
        elif not fresh:
            failed = True
        if not self._allowed():
            return {"state": "disabled"}
        try:
            result = _read_rating(self._db, ident)
        except (OSError, sqlite3.Error, ValueError):
            return {"state": "error"}
        if result:
            return dict(result, state="available", source="IMDb official dataset", stale=failed)
        return {"state": "error" if failed else "unavailable"}

    def _worker(self):
        while not self._stop.is_set():
            try:
                key, args = self._jobs.get(timeout=1)
            except Empty:
                continue
            if self._stop.is_set():
                return
            kind = key[0]
            try:
                value = (_mal_detail(*args) if kind == "mal" else _local_detail(*args) if kind == "local" else self._imdb(*args))
            except Exception:
                value = {"state": "error"} if kind == "imdb" else {}
            ttl = ((_RATING_TTL if value.get("state") == "available" and not value.get("stale") else _NEGATIVE_TTL)
                   if kind == "imdb" else _METADATA_TTL if value else _NEGATIVE_TTL)
            if not self._stop.is_set():
                try:
                    self._done.emit((key, value, time.monotonic() + ttl))
                except RuntimeError:
                    return
            # Catalog search is sequential and paced; never parallelize it.
            if kind != "imdb" and self._stop.wait(1.0):
                return

    @Slot(object)
    def _complete(self, row):
        key, value, expires = row
        self._pending.discard(key)
        if self._stop.is_set():
            return
        if key[0] == "imdb" and not self._allowed():
            return
        if key[0] == "imdb" and value.get("state") == "disabled":
            self.changed.emit()
            return
        self._cache[key] = (expires, value)
        self._cache.move_to_end(key)
        while len(self._cache) > _CACHE_LIMIT:
            self._cache.popitem(last=False)
        self.changed.emit()

    @Slot()
    def close(self):
        self._stop.set()
        self._enabled = False
        self._pending.clear()
        self._cache.clear()
