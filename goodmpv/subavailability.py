"""Exact episode/file Arabic subtitle availability for My List, never a downloader.

Initial checks are on-demand for visible Library targets; known missing current
My List targets may refresh hourly while the app runs. Expensive header inspection and
provider access are done off the Qt GUI thread. Two daemon workers and a bounded
queue keep large libraries from creating a thread or request per card.
"""
from collections import OrderedDict
import hashlib
import json
import os
import stat
from queue import Queue, Full, Empty
import threading
import time

from PySide6.QtCore import QObject, Property, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices

from .arprobe import probe_embedded
from .console import log as _log
from .subtitle_status_online import check_arabic, cached_title_url, resolve_title_url, valid_title_url
from .subavailability_cache import AvailabilityCache, ONLINE_NEGATIVE_TTL, file_key
from .rename_guard import rename_pending

_PROVIDER = "SubSource exact Arabic v2"
_MAX_VISIBLE = 512
_QUEUE_SIZE = 24
_WORKERS = 2
_RESTAT_SECONDS = 30
_FAILURE_COOLDOWN = 15 * 60
_PROVIDER_GAP = 1.0
_MANUAL_COOLDOWN = 60.0
_LOG_LIMIT = 2048
_PROVIDER_ERRORS = {"auth": "authentication refused", "rate-limit": "rate limited",
                    "server": "server unavailable", "network": "network unavailable",
                    "timeout": "request timed out", "schema": "unexpected response schema",
                    "not-reachable": "HTTP request failed", "provider": "check unavailable"}


def _status(state="unknown", subsource="Not checked", embedded="Not checked", checked=0):
    # The badge's exact episode header is supplied by QML. Keep the three
    # independent source/time lines truthful and compact; no implied second check.
    last = time.strftime("%Y-%m-%d %H:%M", time.localtime(checked)) if checked else "Never"
    tip = f"SubSource: {subsource}\nEmbedded: {embedded}\nLast checked: {last}"
    return {"state": state, "tip": tip, "checked": float(checked or 0)}


def _stage(record, default="Not checked"):
    if record is None:
        return default
    if not record.valid:
        return "Unverified"
    return {"yes": "Confirmed", "no": "Not found", "unknown": "Unverified", "error": "Error"}.get(
        record.state, "Unverified")


def _latest_stage(known, attempt):
    # A transient recheck does not erase an earlier confirmed positive. An
    # active transient over a prior negative remains honestly inconclusive.
    if (attempt and attempt.valid and (known is None or
            (known.state != "yes" and attempt.checked_at > known.checked_at))):
        return attempt
    return known


def _confirmed_label(known, attempt):
    if known and known.valid and known.state == "yes" and attempt and attempt.checked_at > known.checked_at:
        return "Confirmed (recheck failed)" if attempt.state == "error" else "Confirmed (recheck unverified)"
    return _stage(known)


def _remote_record(durable, tried):
    if durable and durable.valid and durable.state == "yes":
        return durable
    if tried and tried.valid and (not durable or not durable.valid or tried.checked_at > durable.checked_at):
        return tried
    if durable and durable.valid:
        return durable
    return max((r for r in (durable, tried) if r is not None),
               key=lambda r: r.checked_at, default=None)


def _newest(*records):
    return max((r.checked_at for r in records if r is not None), default=0)


def _number(n):
    try:
        return max(0, int(n))
    except (TypeError, ValueError):
        return 0


def _identity(item):
    kind = item.get("kind") or ""
    return {"kind": kind, "title": str(item.get("show") if kind in ("episode", "special") else item.get("title") or ""),
            "year": _number(item.get("year")), "season": _number(item.get("season")),
            "episode": _number(item.get("episode"))}


def _query(value):
    """Canonical remote identity from the exact episode represented by a card."""
    if not isinstance(value, dict):
        return {}
    kind = value.get("kind")
    title = str(value.get("title") or "").strip()
    if kind not in ("movie", "episode") or not title:
        return {}
    info = {"kind": kind, "title": title, "year": _number(value.get("year")),
            "season": _number(value.get("season")), "episode": _number(value.get("episode"))}
    if kind == "episode" and (not info["season"] or not info["episode"]):
        return {}
    if value.get("service_id") not in (None, ""):
        info["service_id"] = str(value["service_id"])
    return info


def remote_key(info):
    """Remote evidence is title/episode-specific, not tied to a downloaded file."""
    info = _query(info)
    if not info:
        return ""
    key = json.dumps(["arabic-remote-v1", info], sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _title_key(title):
    return "".join(c for c in str(title or "").casefold() if c.isalnum())


def _label(info):
    # Safe canonical metadata only; never include the source path, release, key or payload.
    title = " ".join(str(info.get("title") or "Unknown title").split())[:160]
    if info.get("kind") == "episode":
        title += f" S{info['season']:02d}E{info['episode']:02d}"
    elif info.get("year"):
        title += f" ({info['year']})"
    return title


def _online_text(info):
    if info["kind"] == "episode":
        what = f"S{info['season']:02d}E{info['episode']:02d}"
    else:
        what = info["title"]
    return f"SubSource: Arabic subtitle listed for {what}. Release compatibility not verified."


class ArabicSubtitleStatus(QObject):
    changed = Signal()
    resultReady = Signal(object)
    actionMessage = Signal(str)

    def __init__(self, settings, library, parent=None):
        super().__init__(parent)
        self._settings, self._library = settings, library
        self._token = str(settings.get("ssKey") or "").strip()
        self._credential_rev = 0
        self._rev = 0
        self._entries = OrderedDict()
        self._pending = {}
        self._jobs = {}
        self._watch_known = OrderedDict()
        self._serial = 0
        self._queue = Queue(maxsize=_QUEUE_SIZE)
        self._stop = threading.Event()
        self._network_lock = threading.RLock()
        self._log_lock = threading.Lock()
        self._logged = OrderedDict()
        self._provider_retry = {}
        self._last_provider = 0.0
        self._manual_recent = OrderedDict()
        self._online_recent = OrderedDict()
        self._hints = OrderedDict()
        self._link_pending = None
        self._link_generation = 0
        self._link_recent = OrderedDict()
        self._cache = AvailabilityCache(os.path.join(settings.folder, "arabic-subtitles.sqlite3"))
        self._notify = QTimer(self, singleShot=True, interval=150)
        self._notify.timeout.connect(self._publish)
        self._mylist = None
        self._mylist_current = {}
        self._mylist_timer = QTimer(self, interval=60 * 1000)
        self._mylist_timer.timeout.connect(self._refreshMyList)
        self.resultReady.connect(self._complete)
        settings.valueChanged.connect(self._on_setting)
        library.scanningChanged.connect(self._scan_changed)
        # Manual and automatic watched changes both emit library.changed;
        # only inspect bounded current/pending targets, never a library sweep.
        if getattr(library, "changed", None) is not None:
            library.changed.connect(self._refresh_watch_state)
        self._workers = []
        for i in range(_WORKERS):
            t = threading.Thread(target=self._worker, name=f"Arabic subtitles {i + 1}", daemon=True)
            t.start()
            self._workers.append(t)

    def startMyListRefresh(self, show_info):
        # No startup crawl. Track only exact current next items already inspected
        # on demand. A Qt timer runs only while the app's event loop is alive.
        if self._mylist is not None:
            self._mylist.changed.disconnect(self._updateMyListTargets)
        self._mylist = show_info
        self._mylist.changed.connect(self._updateMyListTargets)
        self._updateMyListTargets()
        self._mylist_timer.start()

    @Slot()
    def _updateMyListTargets(self):
        self._refresh_watch_state()
        current, known = {}, set()
        if self._mylist is not None and not self._stop.is_set():
            for card in self._mylist.lists.get("mylist", ()):
                target = self._target(card.get("arPath"), card.get("arQuery"))
                if not target or not target["online_id"]:
                    continue
                slot, signature = target["slot"], target["signature"]
                key = (slot, signature)
                if key in self._watch_known:
                    known.add(key)
                # Only test watched eligibility for the bounded targets we've
                # already touched, never inspect an undiscovered off-screen row.
                if slot not in self._entries and slot not in self._pending:
                    continue
                if self._watched(target) or (getattr(self._mylist, "isArabicWatched", None) is None and card.get("arWatched") is True):
                    continue
                current[key] = target
        self._mylist_current = current
        self._watch_known = OrderedDict((k, v) for k, v in self._watch_known.items() if k in known)

    def _is_current(self, target):
        return (target["slot"], target["signature"]) in self._mylist_current

    def _watched(self, target):
        """GUI-thread authoritative watch state for this exact target only."""
        if not target:
            return False
        path = target["path"]
        local = getattr(self._library, "isWatched", None)
        if path and local is not None and local(path):
            return True
        lookup = getattr(self._mylist, "isArabicWatched", None)
        return bool(lookup(path, target["query"])) if lookup is not None and target["query"] else False

    @Slot(str, "QVariantMap", result=bool)
    def isWatchedTarget(self, path, query):
        target = self._target(path, query)
        if not target:
            return False
        watched = self._watched(target)
        key = (target["slot"], target["signature"])
        self._watch_known[key] = (target, watched)
        self._watch_known.move_to_end(key)
        while len(self._watch_known) > _MAX_VISIBLE:
            self._watch_known.popitem(last=False)
        return watched

    def _cancel_job(self, seq, target):
        flag = target["cancel"]
        if flag.is_set():
            return False
        flag.set()
        slot = target["slot"]
        entry = self._entries.get(slot)
        if self._pending.get(slot) == seq and entry and entry[0]["state"] == "checking":
            self._entries.pop(slot, None)
        return True

    @Slot(str, "QVariantMap")
    def cancelTarget(self, path, query):
        """A watched detail row may cancel only its exact request, not cached evidence."""
        target = self._target(path, query)
        if not target:
            return
        slot, signature = target["slot"], target["signature"]
        seq = self._pending.get(slot)
        job = self._jobs.get(seq)
        changed = bool(job and job["signature"] == signature and self._cancel_job(seq, job))
        current = dict(self._mylist_current)
        if current.pop((slot, signature), None) is not None:
            self._mylist_current = current
            changed = True
        if changed:
            self._soon()

    @Slot()
    def _refresh_watch_state(self):
        """Cancel now-watched queued jobs and publish changed card eligibility."""
        if self._stop.is_set():
            return
        changed = False
        for seq, job in list(self._jobs.items()):
            if not job["cancel"].is_set() and self._watched(job):
                changed = self._cancel_job(seq, job) or changed
        current = {k: t for k, t in self._mylist_current.items() if not self._watched(t)}
        if len(current) != len(self._mylist_current):
            self._mylist_current = current
            changed = True
        for key, (target, previous) in list(self._watch_known.items()):
            now = self._watched(target)
            if now != previous:
                self._watch_known[key] = (target, now)
                changed = True
        if changed:
            self._soon()

    def _job_active(self, target):
        # Worker threads see only their own event and the published immutable
        # My List membership snapshot; never call a Qt/model method off-thread.
        flag = target.get("cancel")
        return (not rename_pending(self._library, target.get("source")) and
                not self._stop.is_set() and (flag is None or not flag.is_set()) and
                (not target.get("hourly") or self._is_current(target)))

    @Slot()
    def _refreshMyList(self):
        if self._stop.is_set() or self._settings.get("firstRun") or not self._token:
            return
        self._updateMyListTargets()
        fingerprint = hashlib.sha256(self._token.encode("utf-8")).hexdigest()
        if time.monotonic() < self._provider_retry.get(fingerprint, 0):
            return
        now = time.time()
        for (slot, signature), target in self._mylist_current.items():
            entry = self._entries.get(slot)
            if self._watched(target) or not entry or entry[1] != signature or entry[0]["state"] == "available":
                continue
            due = entry[0].get("retryAt", 0)
            if due and due <= now:
                self._queue_target(dict(target, hourly=True))

    @Property(int, notify=changed)
    def rev(self):
        return self._rev

    def _publish(self):
        self._rev += 1
        self.changed.emit()

    def _soon(self):
        if not self._notify.isActive() and not self._stop.is_set():
            self._notify.start()

    def _remember(self, path, value, signature, due):
        self._entries[path] = (value, signature, due)
        self._entries.move_to_end(path)
        while len(self._entries) > _MAX_VISIBLE:
            self._entries.popitem(last=False)

    def _target(self, path, query):
        path = str(path or "")
        if rename_pending(self._library, path):
            return None
        info = _query(query)
        item = self._library._byPath.get(path) if path else None
        local_info = _identity(item) if item else None
        release = str(item.get("file") or os.path.basename(path)) if item else ""
        if info:
            # A remote episode must never inherit a nearby or previous local episode.
            # Detail metadata can explicitly map the displayed season to the provider season.
            local_season = _number(query.get("localSeason")) or info["season"]
            same = (local_info and local_info["kind"] == info["kind"] and
                    _title_key(local_info["title"]) == _title_key(info["title"]) and
                    (not local_info["year"] or not info["year"] or local_info["year"] == info["year"]) and
                    (info["kind"] != "episode" or (local_info["season"] == local_season and
                                                    local_info["episode"] == info["episode"])))
            if not same:
                local_info, release = None, ""
            online_id = remote_key(info)
            slot = (path, online_id)
            signature = (tuple(info.items()), tuple(local_info.items()) if local_info else (), release)
            return {"slot": slot, "source": path, "path": path if local_info else "", "query": dict(query),
                    "info": info, "local_info": local_info, "release": release,
                    "online_id": online_id, "signature": signature}
        if item:
            return {"slot": path, "source": path, "path": path, "query": {}, "info": local_info,
                    "local_info": local_info, "release": release, "online_id": "",
                    "signature": (tuple(local_info.items()), release)}
        return None

    @Slot(str, result="QVariantMap")
    def badge(self, path):
        return self.badgeTarget(path, {})

    @Slot(str, "QVariantMap", result="QVariantMap")
    def badgeTarget(self, path, query):
        target = self._target(path, query)
        if not target:
            return _status(embedded="Not available")
        entry = self._entries.get(target["slot"])
        value = dict(entry[0]) if entry and target["signature"] == entry[1] else _status(
            embedded="Not checked" if target["path"] else "Not available")
        job = self._jobs.get(self._pending.get(target["slot"]))
        value["refreshing"] = bool(job and job.get("manual") and not job["cancel"].is_set()
                                   and job["signature"] == target["signature"])
        hint = self._hints.get((target["slot"], target["signature"]))
        value["refreshHint"] = hint[1] if hint and time.monotonic() < hint[0] else ""
        value["canOpenTitle"] = bool(self._token and remote_key(target["info"]))
        return value

    @Slot(str)
    def request(self, path):
        self.requestTarget(path, {})

    @Slot(str, "QVariantMap")
    def requestTarget(self, path, query):
        if self._stop.is_set() or self._settings.get("firstRun"):
            return
        target = self._target(path, query)
        if target:
            self._queue_target(target)

    def _queue_target(self, target):
        if self._watched(target):
            return False
        slot, signature = target["slot"], target["signature"]
        if slot in self._pending:
            return False
        now = time.monotonic()
        entry = self._entries.get(slot)
        if not target.get("manual") and entry and entry[1] == signature and now < entry[2]:
            self._entries.move_to_end(slot)
            return False
        self._serial += 1
        seq = self._serial
        job = dict(target, cancel=threading.Event())
        self._pending[slot] = seq
        self._jobs[seq] = job
        try:
            self._queue.put_nowait((seq, job))
        except Full:
            self._pending.pop(slot, None)
            self._jobs.pop(seq, None)
            return False                 # completion pulse refills visible requests, never the whole library
        if target.get("hourly"):
            _log("subtitles", f"AR {_label(target['info'])}: hourly My List refresh queued")
        if not entry or entry[1] != signature:
            self._remember(slot, _status("checking", subsource="Not checked" if target["path"] else "Checking",
                                         embedded="Checking" if target["path"] else "Not available"),
                           signature, now + _RESTAT_SECONDS)
            self._soon()
        return True

    def _keep_recent(self, bank, key, value):
        bank[key] = value
        bank.move_to_end(key)
        while len(bank) > _MAX_VISIBLE:
            bank.popitem(last=False)

    def _hint(self, target, message, notify=False):
        if target:
            self._keep_recent(self._hints, (target["slot"], target["signature"]),
                              (time.monotonic() + _MANUAL_COOLDOWN, message))
            self._soon()
        if notify:
            self.actionMessage.emit(message)

    def _provider_available(self):
        token = self._token
        if not token:
            return False
        fingerprint = hashlib.sha256(token.encode("utf-8")).hexdigest()
        return time.monotonic() >= self._provider_retry.get(fingerprint, 0)

    @Slot(str, "QVariantMap", result=bool)
    def manualRefreshTarget(self, path, query):
        """Explicit selection: recheck only this exact local/remote episode."""
        target = self._target(path, query)
        if self._stop.is_set() or self._settings.get("firstRun") or not target or not remote_key(target["info"]):
            self._hint(target, "No exact subtitle target to recheck")
            return False
        if self._watched(target):
            self._hint(target, "Watched episodes are not checked")
            return False
        if not target["path"] and not self._provider_available():
            self._hint(target, "SubSource is unavailable or cooling down" if self._token else "SubSource API key is not configured")
            return False
        now = time.monotonic()
        manual_key = target["online_id"] or (target["slot"], target["signature"])
        pending = self._jobs.get(self._pending.get(target["slot"]))
        if pending and (pending["signature"] != target["signature"] or pending["cancel"].is_set() or pending.get("manual")):
            self._hint(target, "This subtitle check is already running")
            return False
        prior = self._manual_recent.get(manual_key)
        if prior is not None and now - prior < _MANUAL_COOLDOWN:
            self._hint(target, "Wait about a minute before checking this title again")
            return False
        if pending:
            # Upgrade an existing queued/active request; completion fills only
            # source stages which the old automatic request actually skipped.
            pending["manual_since"] = now
            pending["manual"] = True
        elif not self._queue_target(dict(target, manual=True, manual_since=now)):
            self._hint(target, "Subtitle checker is busy; try again shortly")
            return False
        self._keep_recent(self._manual_recent, manual_key, now)
        self._hint(target, "Rechecking this title")
        _log("subtitles", f"AR {_label(target['info'])}: manual recheck requested")
        return True

    def _open_verified_url(self, target, url):
        if not valid_title_url(url):
            return False
        now = time.monotonic()
        last = self._link_recent.get(url)
        if last is not None and now - last < 2:
            return False
        try:
            opened = bool(QDesktopServices.openUrl(QUrl(url)))
        except Exception:
            opened = False
        if opened:
            self._keep_recent(self._link_recent, url, now)
            _log("subtitles", f"AR {_label(target['info'])}: opened verified SubSource title page")
        return opened

    @Slot(str, "QVariantMap", result=bool)
    def openTitleTarget(self, path, query):
        """Explicit middle click, never a background browser action."""
        target = self._target(path, query)
        if (self._stop.is_set() or self._settings.get("firstRun") or not target or
                not self._token or not remote_key(target["info"]) or self._watched(target)):
            return False
        old = self._jobs.get(self._link_pending)
        if old and not old["cancel"].is_set() and old["signature"] == target["signature"]:
            return False
        if old:
            old["cancel"].set()
        self._link_generation += 1
        self._link_pending = None
        url = cached_title_url(self._token, target["info"])
        if valid_title_url(url):
            return self._open_verified_url(target, url)
        if not self._provider_available():
            return False
        self._serial += 1
        seq = self._serial
        job = dict(target, cancel=threading.Event(), link=True, link_generation=self._link_generation)
        self._jobs[seq] = job
        self._link_pending = seq
        try:
            self._queue.put_nowait((seq, job))
        except Full:
            self._jobs.pop(seq, None)
            self._link_pending = None
            return False
        _log("subtitles", f"AR {_label(target['info'])}: exact SubSource page requested")
        return True

    def _inspect_link(self, target, token):
        """Resolve only title/season identity, not a subtitle listing."""
        if not self._job_active(target) or not token or token != self._token:
            return ""
        info = target["info"]
        url = cached_title_url(token, info)
        if valid_title_url(url):
            return url
        fingerprint = hashlib.sha256(token.encode("utf-8")).hexdigest()
        with self._network_lock:
            if not self._job_active(target) or token != self._token:
                return ""
            url = cached_title_url(token, info)
            if valid_title_url(url):
                return url
            now = time.monotonic()
            if now < self._provider_retry.get(fingerprint, 0):
                return ""
            delay = max(0, _PROVIDER_GAP - (now - self._last_provider))
            if self._stop.wait(delay) or not self._job_active(target) or token != self._token:
                return ""
            failure = ""

            def unavailable(reason=None):
                nonlocal failure
                failure = reason if isinstance(reason, str) and reason in _PROVIDER_ERRORS else "provider"

            try:
                url = resolve_title_url(token, info, on_unavailable=unavailable)
            except Exception:
                url, failure = "", "provider"
            self._last_provider = time.monotonic()
            if failure and failure != "not-reachable":
                if len(self._provider_retry) >= 8:
                    self._provider_retry.clear()
                self._provider_retry[fingerprint] = self._last_provider + _FAILURE_COOLDOWN
            if failure:
                _log("subtitles", f"AR {_label(info)}: page lookup failed ({_PROVIDER_ERRORS.get(failure, 'check unavailable')})", "warn")
            return url if self._job_active(target) and valid_title_url(url) else ""

    @Slot(str)
    def refresh(self, path):
        self.refreshTarget(path, {})

    @Slot(str, "QVariantMap")
    def refreshTarget(self, path, query):
        """Revalidate identity; persistent verified results remain reusable."""
        target = self._target(path, query)
        if target:
            slot = target["slot"]
            entry = self._entries.get(slot)
            if entry:
                self._entries[slot] = (entry[0], entry[1], 0)
            self.requestTarget(path, query)

    @Slot()
    def _scan_changed(self):
        if not self._library.scanning:
            for slot, entry in list(self._entries.items()):
                if isinstance(slot, str) and slot not in self._library._byPath:
                    self._entries.pop(slot, None)
                else:
                    self._entries[slot] = (entry[0], entry[1], 0)
            self._soon()

    @Slot(str, "QVariant")
    def _on_setting(self, key, value):
        if key == "ssKey":
            value = str(self._settings.get("ssKey") or "").strip()
            if value == self._token:
                return
            self._token = value
            self._credential_rev += 1
            for path, entry in list(self._entries.items()):
                if entry[0]["state"] != "available":
                    self._entries[path] = (entry[0], entry[1], 0)
            self._soon()

    def _log_once(self, identity, event, text, level="info"):
        k = (identity, event)
        with self._log_lock:
            if self._logged.get(k) == text:
                self._logged.move_to_end(k)
                return
            self._logged[k] = text
            self._logged.move_to_end(k)
            while len(self._logged) > _LOG_LIMIT:
                self._logged.popitem(last=False)
        _log("subtitles", text, level)

    def _check_online(self, key, info, release, still_current=None):
        if still_current is not None and not still_current():
            return "unknown", False, ""
        label, identity = _label(info), remote_key(info)
        if not key:
            self._log_once("provider", "no-key", "AR availability: SubSource API key not configured", "warn")
            return "unknown", False, ""
        if info["kind"] not in ("movie", "episode"):
            self._log_once(identity, "unsupported", f"AR {label}: online check skipped (no exact episode or movie)")
            return "unknown", False, ""
        fingerprint = hashlib.sha256(key.encode("utf-8")).hexdigest()
        with self._network_lock:
            now = time.monotonic()
            if self._stop.is_set() or key != self._token or (still_current is not None and not still_current()):
                return "unknown", False, ""
            if now < self._provider_retry.get(fingerprint, 0):
                self._log_once("provider", "cooldown", "AR availability: SubSource retry deferred during provider cooldown")
                return "unknown", False, ""
            delay = max(0, _PROVIDER_GAP - (now - self._last_provider))
            if (self._stop.wait(delay) or key != self._token or
                    (still_current is not None and not still_current())):
                return "unknown", False, ""
            failure = ""

            def unavailable(reason=None):
                nonlocal failure
                failure = reason if isinstance(reason, str) and reason in _PROVIDER_ERRORS else "provider"

            _log("subtitles", f"AR {label}: checking exact title on SubSource")
            try:
                state = check_arabic(key, info, release, on_unavailable=unavailable)
            except Exception:
                state, failure = "unknown", "provider"
            # A verified positive wins even if a secondary check failed. A
            # failed request may never be promoted to definitive absence.
            outcome = ("yes" if state == "available" else "error" if failure else
                       "no" if state == "missing" else "unknown")
            result = {"yes": "found", "no": "not found", "error": "error", "unknown": "unknown"}[outcome]
            suffix = (" (" + _PROVIDER_ERRORS.get(failure, "check unavailable") + ")" if outcome == "error" else
                      " (ambiguous or incomplete evidence)" if outcome == "unknown" else "")
            _log("subtitles", f"AR {label}: SubSource {result}{suffix}", "warn" if outcome in ("error", "unknown") else "info")
            self._last_provider = time.monotonic()
            # HTTP 404/other item-specific failure is red for that target only:
            # do not stop unrelated title checks for the next fifteen minutes.
            if outcome == "error" and failure != "not-reachable":
                if len(self._provider_retry) >= 8:
                    self._provider_retry.clear()
                self._provider_retry[fingerprint] = self._last_provider + _FAILURE_COOLDOWN
            return outcome, True, failure if outcome == "error" else ""

    def _inspect(self, target, token):
        if not self._job_active(target):
            return None
        path, info, release = target["path"], target["info"], target["release"]
        explicit = bool(target["online_id"])
        manual = bool(target.get("manual"))
        target["_manual_started"] = manual
        force_local = manual and not target.get("reuse_local")
        force_online = manual and not target.get("reuse_online")
        before, ident = None, ""
        local_missing = not path
        local_failed = False
        if path:
            try:
                before = os.stat(path)
                if not stat.S_ISREG(before.st_mode):
                    before, local_failed = None, True
            except FileNotFoundError:
                local_missing = True
            except OSError:
                local_failed = True
            if before is None and not explicit:
                return _status("error", embedded="Error" if local_failed else "Not available")
            if before is not None:
                ident = file_key(path, before, target["local_info"], release)

        def unchanged():
            if not ident:
                return True
            try:
                return file_key(path, os.stat(path), target["local_info"], release) == ident
            except OSError:
                return False

        online_id = target["online_id"] or ident
        local = self._cache.lookup(ident, "local") if ident else None
        local_attempt = self._cache.lookup_attempt(ident, "local") if ident else None
        durable = self._cache.lookup(online_id, "online", _PROVIDER)
        online_attempt = self._cache.lookup_attempt(online_id, "online", _PROVIDER)
        auth = _PROVIDER + ":" + hashlib.sha256(token.encode("utf-8")).hexdigest() if token else ""
        tried = self._cache.lookup(online_id, "online", auth) if auth else None
        # Read both existing stages even on positive early exits, but never
        # probe/search just to fill an empty tooltip line. A valid definitive
        # record outranks credential-specific uncertainty; otherwise the most
        # recent expired record is historical Unverified evidence.
        remote = _remote_record(durable, tried)

        def summary(state):
            local_view = _latest_stage(local, local_attempt)
            embedded = ("Error" if local_failed else "Not available" if local_missing else
                        _confirmed_label(local_view, local_attempt))
            remote_label = _confirmed_label(remote, online_attempt)
            value = _status(state, remote_label, embedded,
                            _newest(local, remote, durable, tried, local_attempt, online_attempt))
            if (state != "available" and durable and durable.state == "no" and
                    (local_missing or (local and local.state == "no"))):
                # Retain an earlier verified hourly due time even if the
                # manual check was unable to reconfirm it. Actual definitive
                # results (not failed rechecks) set the one-hour policy.
                value["retryAt"] = durable.checked_at + ONLINE_NEGATIVE_TTL
            return value

        def verified(value):
            if unchanged():
                return value
            # Old file evidence cannot populate this file's new identity.
            # Existing episode-level online history remains relevant only for an explicit query.
            return _status("unknown", _stage(remote) if explicit else "Not checked",
                           "Unverified", _newest(remote, durable, tried) if explicit else 0)

        label = _label(info)
        if local and local.valid:
            self._log_once(ident, ("local", local.checked_at), f"AR {label}: embedded {local.state} (cache)")
        if durable and durable.valid:
            self._log_once(online_id, ("online", durable.checked_at), f"AR {label}: SubSource {durable.state} (cache)")
        if not manual and local and local.valid and local.state == "yes":
            return verified(summary("available"))
        # Online evidence remains exact episode evidence even before any release is downloaded.
        if not manual and remote and remote.valid and remote.state == "yes":
            return verified(summary("available"))
        if ident and (force_local or not local or not local.valid):
            if not self._job_active(target):
                return None
            try:
                state = probe_embedded(path, report_errors=True)
            except Exception:
                state = "error"
            if not self._job_active(target):
                return None
            if not unchanged():
                return _status("unknown", _stage(remote) if explicit else "Not checked",
                               "Unverified", _newest(remote, durable, tried) if explicit else 0)
            state = state if state in ("yes", "no", "error") else "unknown"
            target["_local_attempted"] = True
            if manual and local and local.state in ("yes", "no") and state in ("unknown", "error"):
                local_attempt = self._cache.put_attempt(ident, "local", state,
                                                        reason="local-probe" if state == "error" else "")
                self._log_once(ident, ("manual-local", local_attempt.checked_at),
                               f"AR {label}: embedded recheck {state}; previous verified evidence retained")
            else:
                local = self._cache.put(ident, "local", state, reason="local-probe" if state == "error" else "")
                self._log_once(ident, ("local", local.checked_at), f"AR {label}: embedded {local.state}")
        if not manual and local and local.state == "yes":
            return verified(summary("available"))

        if not force_online and tried and tried.valid and remote is tried:
            self._log_once(online_id, ("backoff", tried.checked_at), f"AR {label}: SubSource {tried.state} (cached retry backoff)")
        elif force_online or not remote or not remote.valid:
            # Visible rows and the hourly refresh may share one exact online
            # episode across different local paths. Recheck and publish under
            # the provider lock so a concurrent worker cannot repeat a request.
            with self._network_lock:
                if not self._job_active(target):
                    return None
                durable = self._cache.lookup(online_id, "online", _PROVIDER)
                tried = self._cache.lookup(online_id, "online", auth) if auth else None
                online_attempt = self._cache.lookup_attempt(online_id, "online", _PROVIDER)
                recent = self._online_recent.get((online_id, auth))
                coalesced = bool(force_online and recent is not None and recent >= target.get("manual_since", float("inf")))
                current_record = _remote_record(durable, tried)
                fresh = current_record if current_record and current_record.valid else None
                if fresh and (not force_online or coalesced):
                    remote = fresh
                    if coalesced:
                        target["_online_attempted"] = True
                else:
                    # Explicit remote identity cannot imply compatibility with a guessed release.
                    hourly = target.get("hourly")
                    state, attempted, failure = self._check_online(
                        token, info, "" if explicit else release,
                        still_current=lambda: self._job_active(target))
                    if not self._job_active(target):
                        return None
                    if hourly and not manual and not attempted:
                        # No new evidence: do not forget this due negative just
                        # because the provider/credential became unavailable
                        # while the background job was queued.
                        return None
                    if attempted and not self._stop.is_set():
                        target["_online_attempted"] = True
                        self._keep_recent(self._online_recent, (online_id, auth), time.monotonic())
                        if not unchanged():
                            return _status("unknown", "Unverified" if explicit else "Not checked",
                                           "Unverified", _newest(remote, durable, tried) if explicit else 0)
                        if state in ("unknown", "error"):
                            tried = self._cache.put(online_id, "online", state, auth, reason=failure)
                            if manual and durable and durable.state in ("yes", "no"):
                                online_attempt = self._cache.put_attempt(online_id, "online", state, _PROVIDER,
                                                                         reason=failure)
                            # An earlier confirmed positive survives transient trouble.
                            remote = durable if durable and durable.valid and durable.state == "yes" else tried
                        else:
                            durable = self._cache.put(online_id, "online", state, _PROVIDER)
                            remote = durable
                    elif manual:
                        target["_online_skipped"] = True
                        remote = current_record
        local_view = _latest_stage(local, local_attempt)
        local_no = local_view is not None and local_view.state == "no"
        local_failed = local_failed or (local_view is not None and local_view.state == "error")
        remote_failed = remote is not None and remote.valid and remote.state == "error"
        if ((local and local.valid and local.state == "yes") or
                (remote and remote.valid and remote.state == "yes")):
            state = "available"
        elif remote_failed:
            state = "error"
        elif remote and remote.valid and remote.state == "no" and (local_no or local_missing) and not local_failed:
            state = "missing"
        else:
            state = "error" if local_failed else "unknown"
        return verified(summary(state))

    def _worker(self):
        while not self._stop.is_set():
            try:
                job = self._queue.get(timeout=1.0)
            except Empty:
                continue
            if self._stop.is_set():
                break
            seq, target = job
            credential_rev = self._credential_rev
            token = self._token
            try:
                # Membership is an immutable snapshot published on the GUI
                # thread; do not access the ShowInfo QObject from a worker.
                result = (self._inspect_link(target, token) if target.get("link") else
                          self._inspect(target, token)) if self._job_active(target) else None
            except Exception:
                # No credential, file data or provider payload is logged in errors.
                result = "" if target.get("link") else _status(
                    "error", subsource="Unverified" if target["path"] else "Error",
                    embedded="Unverified" if target["path"] else "Not available")
            if not self._stop.is_set():
                try:
                    self.resultReady.emit((seq, target, credential_rev, result))
                except RuntimeError:
                    break

    @Slot(object)
    def _complete(self, result):
        seq, target, credential_rev, status = result
        slot = target["slot"]
        self._jobs.pop(seq, None)
        if target.get("link"):
            if self._link_pending != seq:
                return
            self._link_pending = None
            actual = self._target(target["source"], target["query"])
            if (self._stop.is_set() or not self._job_active(target) or self._watched(target) or
                    credential_rev != self._credential_rev or target["link_generation"] != self._link_generation or
                    not actual or actual["signature"] != target["signature"]):
                return
            if not status or not self._open_verified_url(actual, status):
                _log("subtitles", f"AR {_label(actual['info'])}: no verified SubSource page opened", "warn")
                self.actionMessage.emit("No verified SubSource title page could be opened for this item.")
            return
        if self._stop.is_set() or self._pending.get(slot) != seq:
            return
        del self._pending[slot]
        if status is None or not self._job_active(target) or self._watched(target):
            entry = self._entries.get(slot)
            if entry and entry[0]["state"] == "checking":
                self._entries.pop(slot, None)
            self._soon()
            return
        actual = self._target(target["source"], target["query"])
        if actual and actual["signature"] == target["signature"] and actual["slot"] == slot:
            due = 0 if credential_rev != self._credential_rev and status["state"] != "available" else time.monotonic() + _RESTAT_SECONDS
            self._remember(slot, status, target["signature"], due)
            identity = target["online_id"] or remote_key(target["info"])
            self._log_once(identity, "status", f"AR {_label(target['info'])}: {status['state']}")
            if target.get("manual"):
                # A click during an automatic operation shares stages that
                # actually ran; only queue any skipped stage, not another
                # complete duplicate request. Watch/current guards run again.
                local_done = bool(target.get("_local_attempted") or target.get("reuse_local"))
                online_done = bool(target.get("_online_attempted") or target.get("reuse_online"))
                needs_followup = (not target.get("_manual_started") and
                                  ((actual["path"] and not local_done) or
                                   (self._provider_available() and not online_done)))
                if needs_followup:
                    queued = self._queue_target(dict(actual, manual=True,
                        manual_since=target["manual_since"], reuse_local=local_done, reuse_online=online_done))
                    if queued:
                        self._hint(actual, "Rechecking this title")
                    else:
                        self._hint(actual, "Subtitle checker is busy; try again shortly")
                else:
                    note = ("Recheck complete" if online_done else
                            "Embedded rechecked; SubSource unavailable" if local_done else
                            "No new check; SubSource unavailable or cooling down")
                    self._hint(actual, note)
                    _log("subtitles", f"AR {_label(actual['info'])}: {note.lower()}")
        else:
            self._entries.pop(slot, None)
        # Refill the bounded queue as visible cards receive results, rather than wait a minute.
        self._soon()

    def close(self):
        self._stop.set()
        self._mylist_timer.stop()
        if self._mylist is not None:
            self._mylist.changed.disconnect(self._updateMyListTargets)
            self._mylist = None
        self._mylist_current = {}
        for job in self._jobs.values():
            job["cancel"].set()
        self._jobs.clear()
        self._link_pending = None
        self._watch_known.clear()
        self._manual_recent.clear()
        self._hints.clear()
        self._link_recent.clear()
        self._notify.stop()
        # Abandon queued work (no downloads or blocked application exit).
        while True:
            try:
                self._queue.get_nowait()
            except Empty:
                break
        self._cache.close()

