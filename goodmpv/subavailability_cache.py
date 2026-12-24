"""Small, persistent cache for exact-file Arabic subtitle availability.

The caller supplies an already collected file stat and parsed identity. We never
stat a library directory, perform network I/O, or keep a library-sized list in
memory. Check the current identity and request generation before applying a
background result to the UI. No provider credentials are written to this DB.
"""
from dataclasses import dataclass
import hashlib
import json
import math
import os
import sqlite3
import threading
import time


_VERSION = 1
ONLINE_NEGATIVE_TTL = 60 * 60  # check a verified online absence again after one hour
UNKNOWN_TTL = 10 * 60
ERROR_TTL = UNKNOWN_TTL
_ERROR_REASONS = {"auth", "rate-limit", "server", "network", "timeout", "schema",
                  "not-reachable", "provider", "local-probe"}
MAX_ROWS = 16000
_MAX_BYTES = 32 * 1024 * 1024


def _digest(value):
    return hashlib.sha256(value.encode("utf-8", errors="surrogatepass")).hexdigest()


def file_key(path, stat, info, release):
    """Return an opaque exact identity, without doing any filesystem I/O.

    stat can be os.stat_result or the pair (size, mtime_ns). info is the parsed
    title/year/season/episode/kind/IDs, not a search approximation. Include the
    full release name or ID separately: different versions of an episode may
    have different subtitles. An unavailable/invalid stat is not cacheable.
    """
    if not path or stat is None:
        return ""
    try:
        if hasattr(stat, "st_size"):
            size, mtime_ns = stat.st_size, stat.st_mtime_ns
        else:
            size, mtime_ns = stat
        size, mtime_ns = int(size), int(mtime_ns)
        if size < 0:
            return ""
        # Lexical canonicalization is deliberate: realpath resolves symlinks
        # through the filesystem, potentially blocking on network libraries.
        canonical = os.path.normcase(os.path.abspath(os.fsdecode(os.fspath(path))))
        ident = json.dumps([_VERSION, canonical, size, mtime_ns, info or {}, release or ""],
                           sort_keys=True, ensure_ascii=True, separators=(",", ":"), default=str)
        return _digest(ident)
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


@dataclass(frozen=True)
class CacheRecord:
    state: str
    checked_at: float
    valid: bool
    reason: str = ""


def _stored_state(state, reason=""):
    # The existing TEXT field can carry an allowlisted error category without
    # a schema migration or any raw exception text/credential/provider payload.
    return "error:" + reason if state == "error" and reason in _ERROR_REASONS else state


def _valid_state(state):
    return state in ("yes", "no", "unknown", "error") or (
        state.startswith("error:") and state[6:] in _ERROR_REASONS)


def _record(stage, state, checked_at, now):
    age = max(0, now - checked_at)
    reason = state[6:] if state.startswith("error:") and state[6:] in _ERROR_REASONS else ""
    if reason:
        state = "error"
    if state == "error":
        valid = age < ERROR_TTL
    elif state == "unknown":
        valid = age < UNKNOWN_TTL
    elif stage == "online" and state == "no":
        valid = age < ONLINE_NEGATIVE_TTL
    else:
        valid = True
    return CacheRecord(state, checked_at, valid, reason)


class AvailabilityCache:
    """Bounded SQLite cache with thread-safe short transactions.

    lookup returns None for a miss, or a record with its current TTL validity.
    Stage is 'local' (embedded) or 'online'; state is 'yes', 'no', 'unknown',
    or 'error'. A local definitive result and an online yes do not expire for
    that exact identity. Online no expires hourly; unknown and error back off
    for ten minutes, never masquerading as verified absence.
    Old records are pruned only at the row limit, or by explicit invalidate.
    Only a digest of the online provider identity is stored. A changed API
    credential or matching-policy/provider version should use a new provider
    argument but does not invalidate local evidence. An unavailable disk uses
    a bounded in-memory cache for the current session instead.
    """
    def __init__(self, db_path, max_rows=MAX_ROWS, clock=time.time):
        self._lock = threading.RLock()
        self._max_rows = max(1, min(int(max_rows), MAX_ROWS))
        self._clock = clock
        self._db = None
        self._persistent = False
        try:
            path = os.fspath(db_path)
            if path != ":memory:":
                parent = os.path.dirname(path)
                if parent:
                    os.makedirs(parent, exist_ok=True)
            self._db = self._open(path)
            self._persistent = path != ":memory:"
        except (OSError, sqlite3.Error):
            self._db = self._open(":memory:")

    def _open(self, path):
        db = sqlite3.connect(path, timeout=1.0, check_same_thread=False)
        try:
            db.execute("PRAGMA journal_mode=DELETE")
            # Bound the database itself as well as its number of fixed-size rows.
            page_size = db.execute("PRAGMA page_size").fetchone()[0]
            db.execute(f"PRAGMA max_page_count={max(64, _MAX_BYTES // page_size)}")
            # Separate versioned data from any future matching/cache schema.
            db.execute("""CREATE TABLE IF NOT EXISTS ar_availability_v1 (
                file_key TEXT NOT NULL, stage TEXT NOT NULL, provider TEXT NOT NULL,
                state TEXT NOT NULL, checked_at REAL NOT NULL,
                PRIMARY KEY (file_key, stage, provider)
            )""")
            db.execute("CREATE INDEX IF NOT EXISTS ar_availability_age_v1 ON ar_availability_v1(checked_at)")
            with db:
                self._prune(db)
            return db
        except Exception:
            db.close()
            raise

    @staticmethod
    def _stage(stage):
        if stage not in ("local", "online", "local-attempt", "online-attempt"):
            raise ValueError("invalid subtitle availability stage")
        return stage

    @staticmethod
    def _provider(stage, provider):
        return "" if stage in ("local", "local-attempt") else _digest(str(provider or ""))

    @staticmethod
    def _key(key):
        # The public file_key function always returns exactly a SHA256 hex digest.
        return isinstance(key, str) and len(key) == 64 and all(c in "0123456789abcdef" for c in key)

    def _prune(self, db):
        n = db.execute("SELECT COUNT(*) FROM ar_availability_v1").fetchone()[0] - self._max_rows
        if n > 0:
            db.execute("""DELETE FROM ar_availability_v1 WHERE rowid IN
                          (SELECT rowid FROM ar_availability_v1 ORDER BY checked_at, rowid LIMIT ?)""", (n,))

    def _run(self, fn, default):
        with self._lock:
            if self._db is None:
                return default
            try:
                return fn(self._db)
            except sqlite3.Error:
                if not self._persistent:
                    return default
                # Read-only, corrupt or busy storage must not block a library
                # page or cause the same network check on every redraw.
                try:
                    self._db.close()
                except sqlite3.Error:
                    pass
                self._db = None
                self._persistent = False
                try:
                    self._db = self._open(":memory:")
                    return fn(self._db)
                except sqlite3.Error:
                    return default

    def lookup(self, key, stage, provider=""):
        """Current state and TTL validity, or None if not in the cache."""
        stage = self._stage(stage)
        if not self._key(key):
            return None
        provider = self._provider(stage, provider)

        def read(db):
            row = db.execute("""SELECT state, checked_at FROM ar_availability_v1
                                WHERE file_key=? AND stage=? AND provider=?""", (key, stage, provider)).fetchone()
            if row and _valid_state(row[0]):
                return _record(stage, row[0], float(row[1]), self._clock())
            return None

        return self._run(read, None)

    def put(self, key, stage, state, provider="", checked_at=None, reason=""):
        """Remember a result; older completions may not overwrite newer ones.

        The caller still rejects stale generations after manual invalidation
        or when the file/episode/provider no longer matches the current UI row.
        """
        stage = self._stage(stage)
        if state not in ("yes", "no", "unknown", "error"):
            raise ValueError("subtitle availability state must be yes, no, unknown or error")
        state = _stored_state(state, reason if isinstance(reason, str) else "")
        now = self._clock()
        checked_at = now if checked_at is None else float(checked_at)
        if not math.isfinite(checked_at):
            raise ValueError("checked_at must be finite")
        record = _record(stage, state, checked_at, now)
        if not self._key(key):
            return record
        provider = self._provider(stage, provider)

        def write(db):
            with db:
                db.execute("""INSERT INTO ar_availability_v1 (file_key, stage, provider, state, checked_at)
                              VALUES (?, ?, ?, ?, ?)
                              ON CONFLICT(file_key, stage, provider) DO UPDATE SET
                              state=excluded.state, checked_at=excluded.checked_at
                              WHERE excluded.checked_at >= ar_availability_v1.checked_at""",
                           (key, stage, provider, state, checked_at))
                self._prune(db)
            row = db.execute("""SELECT state, checked_at FROM ar_availability_v1
                                WHERE file_key=? AND stage=? AND provider=?""", (key, stage, provider)).fetchone()
            return _record(stage, row[0], float(row[1]), self._clock()) if row else record

        return self._run(write, record)

    def lookup_attempt(self, key, stage, provider=""):
        """Historical failed/inconclusive manual attempt, separate from evidence."""
        if stage not in ("local", "online"):
            raise ValueError("attempt stage must be local or online")
        return self.lookup(key, stage + "-attempt", provider)

    def put_attempt(self, key, stage, state, provider="", checked_at=None, reason=""):
        """Retain the real attempt time without replacing a verified stage."""
        if stage not in ("local", "online") or state not in ("unknown", "error"):
            raise ValueError("manual attempt must be an inconclusive local/online check")
        return self.put(key, stage + "-attempt", state, provider, checked_at, reason)

    def invalidate(self, key, stage=None, provider=None):
        """Explicit refresh. Omit stage/provider to forget all evidence for a file."""
        if stage is not None:
            stage = self._stage(stage)
        if not self._key(key):
            return 0
        sql, args = "DELETE FROM ar_availability_v1 WHERE file_key=?", [key]
        if stage is not None:
            sql += " AND stage=?"
            args.append(stage)
        if provider is not None:
            if stage is None:
                sql += " AND stage='online'"
            sql += " AND provider=?"
            args.append(self._provider(stage, provider))

        def delete(db):
            with db:
                return db.execute(sql, args).rowcount

        return self._run(delete, 0)

    def close(self):
        """Idempotent; use after stopping/silencing background completions."""
        with self._lock:
            if self._db is not None:
                try:
                    self._db.close()
                finally:
                    self._db = None
                    self._persistent = False

