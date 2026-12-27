"""Keeps the library current by itself: new, renamed and deleted videos show up a few seconds after they
land in the library folder, and what you watch elsewhere comes in from Simkl / MyAnimeList.

Windows reports folder changes (ReadDirectoryChangesW); heavy scans wait for playback to finish, up to
five minutes. Account list reads use one independent background schedule."""
import ctypes
import email.utils
import json
import math
import os
import threading
import time
from ctypes import wintypes

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal, Slot

from .library import VIDEO_EXT
from .console import log as _log

ADDED, REMOVED, MODIFIED, RENAMED_FROM, RENAMED_TO = 1, 2, 3, 4, 5


class _Watch(threading.Thread):
    """One folder and everything below it. Calls tell(names changed?) from its own thread."""

    def __init__(self, root, tell, lost):
        super().__init__(daemon=True)
        self.root, self._tell, self._lost = root, tell, lost
        self._stop = False
        self._h = None

    def run(self):
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateFileW.restype = wintypes.HANDLE
        k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        k.ReadDirectoryChangesW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD,
                                            ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p, ctypes.c_void_p]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        bad = wintypes.HANDLE(-1).value
        # share everything: the folder can still be renamed, deleted or written to by anyone
        h = k.CreateFileW(self.root, 0x0001, 0x7, None, 3, 0x02000000, None)
        if h in (None, bad):
            self._lost(self)
            return
        self._h, self._k = h, k
        buf = ctypes.create_string_buffer(64 * 1024)
        got = wintypes.DWORD()
        try:
            while not self._stop:
                # file names, folder names, sizes, last write
                if not k.ReadDirectoryChangesW(h, buf, len(buf), True, 0x1 | 0x2 | 0x8 | 0x10, ctypes.byref(got), None, None):
                    break
                if self._stop:
                    return
                if got.value == 0:                       # too many at once to list: just look at everything
                    self._tell(self, True)
                    continue
                names = writes = False
                at, raw = 0, buf.raw[:got.value]
                while True:
                    step, action, n = (int.from_bytes(raw[at + i:at + i + 4], "little") for i in (0, 4, 8))
                    name = raw[at + 12:at + 12 + n].decode("utf-16-le", "replace")
                    ext = os.path.splitext(name)[1].lower()
                    if action == MODIFIED:
                        writes |= ext in VIDEO_EXT
                    elif ext in VIDEO_EXT or not ext or (action != ADDED and len(ext) > 5) \
                            or os.path.isdir(os.path.join(self.root, name)):
                        names = True                     # a video or a folder came, went or got another name
                    if not step:
                        break
                    at += step
                if names or writes:
                    self._tell(self, names)
        finally:
            self._h = None
            k.CloseHandle(h)
        if not self._stop:
            self._lost(self)                             # the drive went away

    def stop(self):
        self._stop = True
        h = self._h
        if h:
            try:
                self._k.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
                self._k.CancelIoEx(h, None)
            except Exception:
                pass


def retry_after(headers):
    """Retry-After is either delay-seconds or an HTTP date; never log headers."""
    try:
        v = headers.get("Retry-After", "")
        seconds = float(v) if str(v).strip().isdigit() else email.utils.parsedate_to_datetime(v).timestamp() - time.time()
        return max(0.0, min(seconds, 24 * 3600.0)) if math.isfinite(seconds) else 0.0
    except (AttributeError, TypeError, ValueError, OverflowError):
        return 0.0


class ReadBackoff:
    """One provider's GUI-thread list-read budget, independent of write queues."""
    def __init__(self, retry_path=None):
        self._retry_path = retry_path
        self.reset()

    def reset(self):
        self.last = None
        self.until = 0.0
        self.failures = 0
        self.reason = ""
        self.reconnectable = False
        # Only explicit server cooldowns survive restarts/account changes.
        # No title, account identifier, token or client ID is written.
        if self._retry_path:
            try:
                with open(self._retry_path, encoding="utf-8") as f:
                    data = json.load(f)
                wait = float(data["until"]) - time.time()
                reason = data["reason"]
                if math.isfinite(wait) and 0 < wait <= 26 * 3600 and reason in (
                        "Rate limited", "Provider unavailable", "Sign-in needs attention", "Invalid provider response"):
                    self.until = time.monotonic() + wait
                    self.reason, self.failures = reason, 1
            except (OSError, TypeError, ValueError, KeyError):
                pass

    def _persist(self, wait):
        if not self._retry_path:
            return
        try:
            with open(self._retry_path + ".tmp", "w", encoding="utf-8") as f:
                json.dump({"until": time.time() + wait, "reason": self.reason}, f)
            os.replace(self._retry_path + ".tmp", self._retry_path)
        except OSError:
            pass

    def _clearPersisted(self):
        if self._retry_path:
            try:
                os.remove(self._retry_path)
            except OSError:
                pass

    def delay(self, gap=0):
        now = time.monotonic()
        due = max(self.until, now if self.last is None else self.last + gap)
        return max(0.0, due - now)

    def next_delay(self, period):
        return self.delay(0 if self.failures else period)

    def begin(self):
        self.last = time.monotonic()

    def success(self):
        self.last = time.monotonic()
        self.until = 0.0
        self.failures = 0
        self.reason = ""
        self.reconnectable = False
        self._clearPersisted()

    def failed(self, error):
        self.last = now = time.monotonic()
        self.failures = min(self.failures + 1, 5)
        status = getattr(error, "status", 0)
        code = getattr(error, "code", "")
        if status in (401, 403):
            self.reason, wait = "Sign-in needs attention", 3600
        elif status == 429:
            self.reason = "Rate limited"
            if code in ("user_limit_exceeded", "app_limit_exceeded"):
                # _request distinguishes the explicit daily response and passes
                # its real reset delay, which may be 25 hours across DST.
                wait = 1 if getattr(error, "retry_after", 0) else 15 * 60
            elif code == "rate_limit":
                wait = min(60, 2 ** self.failures)
            else:
                wait = 15 * 60
        elif code == "schema":
            self.reason, wait = "Invalid provider response", 15 * 60
        else:
            self.reason, wait = "Provider unavailable", min(3600, 5 * 60 * 2 ** (self.failures - 1))
        server_wait = getattr(error, "retry_after", 0) or 0
        self.reconnectable = status == 0 and not code and not server_wait
        wait = max(wait, server_wait)
        self.until = now + wait
        if (status == 429 or server_wait) and code != "user_limit_exceeded":
            # Per-user V2 daily blocks are retained by the shared account
            # budget, not a single generic file that could block another user.
            self._persist(wait)
        return self.reason

    def reconnected(self):
        # A genuine OS offline-to-online event can retry transient connectivity,
        # never authentication, invalid data or the provider's rate-limit wait.
        if self.reconnectable:
            self.until = 0.0
            self.last = None


class AutoSync(QObject):
    _seen = Signal(object, bool)
    _gone = Signal(object)
    _checked = Signal(object, str, bool)
    SOON, QUIET, LATEST = 3.0, 15.0, 300.0
    SIMKL, MAL = 30 * 60, 15 * 60
    SIMKL_ACTIVE_WINDOW = 30 * 60
    FRONT = 60
    ROOT_CHECK = 30
    WATCH_FALLBACK = 5 * 60

    def __init__(self, app, settings, library, simkl, mal, playing, shown):
        super().__init__(app)
        self._st, self._lib, self._sk, self._mal = settings, library, simkl, mal
        self._app = app
        self._playing = playing
        self._simklInput = time.monotonic()
        self._simklExplicit = True  # startup refresh, even if initially minimized
        if hasattr(app, "installEventFilter"):
            app.installEventFilter(self)
        self._w = None
        self._root = ""
        self._present = None
        self._probe = None
        self._rootGeneration = 0
        self._watchGap = False
        self._lastGapScan = None
        self._due = self._soon = self._first = None
        now = time.monotonic()
        self._lookAt, self._lastFallback = now, now
        self._stopped = False
        self._seen.connect(self._onSeen, Qt.QueuedConnection)
        self._gone.connect(self._onGone, Qt.QueuedConnection)
        self._checked.connect(self._presenceResult, Qt.QueuedConnection)
        settings.valueChanged.connect(self._onSetting)
        library.scanningChanged.connect(self._scanFinished)
        library.historyChanged.connect(self._historyChanged)
        app.applicationStateChanged.connect(self._onFront)
        # The timer for local folder events only wakes Qt, never contacts
        # internet services. Directory presence is checked at most every 30 s.
        self._t = QTimer(self, interval=1000)
        self._t.timeout.connect(self._tick)
        self._t.start()
        self._follow()
        # A separate deadline timer is the sole periodic account-list scheduler.
        # Cached lists are already loaded; refresh at startup even minimized or
        # playing. Successful explicit account updates share the same budget.
        self._services = {"simkl": simkl, "mal": mal}
        self._accountDue = {"simkl": now, "mal": now}
        self._accountTimer = QTimer(self, singleShot=True)
        self._accountTimer.timeout.connect(self._accountTick)
        for name, service in self._services.items():
            service.readFinished.connect(lambda name=name: self._readFinished(name))
        self._armAccounts()
        self._network = None
        self._wasOffline = False
        # Use Windows/Qt's actual reachability signal when available, not a
        # probing URL. Periodic reads remain the fallback on older Qt backends.
        try:
            from PySide6.QtNetwork import QNetworkInformation
            if QNetworkInformation.loadDefaultBackend():
                self._network = QNetworkInformation.instance()
                if self._network is not None:
                    self._offlineState = QNetworkInformation.Reachability.Disconnected
                    self._onlineState = QNetworkInformation.Reachability.Online
                    self._wasOffline = self._network.reachability() == self._offlineState
                    self._network.reachabilityChanged.connect(self._reachabilityChanged)
        except (AttributeError, ImportError, RuntimeError):
            pass

    def _onSetting(self, k, v):
        if k in ("libPath", "autoScan"):
            self._follow()
            if k == "autoScan" and v:
                self._scheduleScan(time.monotonic())
        elif k in ("simklToken", "simklUser", "skClient"):
            self._simklExplicit = True
            self._nudge("simkl", delay=1)
        elif k in ("malToken", "malUser", "malClient", "malOn"):
            self._nudge("mal", delay=1)

    # ------------------------------------------------------------ local folder
    def _follow(self):
        root = self._lib.root() if self._st.get("autoScan") else ""
        if root != self._root:
            self._root = root
            self._rootGeneration += 1
            self._watchGap = False
            self._lastGapScan = None
            self._present = None
            self._due = self._first = self._soon = None
            if self._w is not None:
                self._w.stop()
                self._w = None
        if root:
            self._requestPresence()

    def _requestPresence(self):
        # os.path.isdir on an unplugged UNC/external drive can block. Keep
        # exactly one such probe off the GUI thread, even when roots change.
        if self._stopped or not self._root or self._probe is not None:
            return
        root = self._root
        token = self._probe = (object(), self._rootGeneration)
        self._lookAt = time.monotonic()

        def work():
            try:
                there = os.path.isdir(root)
            except OSError:
                there = False
            self._checked.emit(token, root, there)

        threading.Thread(target=work, daemon=True).start()

    @Slot(object, str, bool)
    def _presenceResult(self, token, root, there):
        if token != self._probe:
            return
        self._probe = None
        if self._stopped:
            return
        if root != self._root or token[1] != self._rootGeneration:
            self._requestPresence()
            return
        now = time.monotonic()
        was, self._present = self._present, there
        if not there:
            if self._w is not None:
                self._w.stop()
                self._w = None
            if was is not False:
                self._lib.folderUnavailable(root)
        else:
            if was is False:
                self._scheduleScan(now)
                self._lastFallback = now
            elif self._watchGap:
                # A brief disconnect can happen between presence probes. Files
                # may have changed while the watcher was absent. Recover once;
                # unsupported/repeatedly failing watchers don't cause a scan storm.
                due = now if self._lastGapScan is None else max(now, self._lastGapScan + self.WATCH_FALLBACK)
                self._scheduleScan(due)
            if self._w is not None and self._w.is_alive():
                return
            if now - self._lastFallback >= self.WATCH_FALLBACK:
                self._scheduleScan(now)
                self._lastFallback = now
            if self._w is not None:
                self._w.stop()
            self._w = _Watch(root, self._seen.emit, self._gone.emit)
            self._w.start()

    def _scheduleScan(self, due):
        if self._first is None:
            self._first = time.monotonic()
        self._due = due if self._due is None else min(self._due, due)

    @Slot(object, bool)
    def _onSeen(self, watcher, names):
        if watcher is not self._w or self._stopped or not self._root:
            return
        now = time.monotonic()
        if self._first is None:
            self._first = now
        want = now + (self.SOON if names else self.QUIET)
        if names:
            self._soon = want
        self._due = min(self._soon if self._soon is not None else want, self._first + self.LATEST)

    @Slot(object)
    def _onGone(self, w):
        if w is self._w:
            self._w = None              # retry the watcher at the next root check
            self._watchGap = True

    def _tick(self):
        if self._stopped or not self._root:
            return
        now = time.monotonic()
        if now - self._lookAt >= self.ROOT_CHECK:
            self._requestPresence()
        if self._lib.scanning:
            return
        if self._playing() and (self._first is None or now < self._first + self.LATEST):
            return
        if self._due is not None and now >= self._due and self._present is True:
            if self._watchGap:
                self._lastGapScan, self._watchGap = now, False
                self._lastFallback = now
            self._due = self._first = self._soon = None
            # Library's worker checks presence again before reading/publishing.
            self._lib.scan()

    def _scanFinished(self):
        if self._stopped or self._lib.scanning:
            return
        # Reconcile newly discovered files with already cached account progress;
        # Simkl's unchanged activity token must not prevent this local update.
        if self._lib.scanState == "ready":
            self._sk.reconcileLocal()
            self._nudge("mal", delay=1)
        elif self._root and self._lib.scanState == "offline":
            self._present = False
            self._scheduleScan(time.monotonic())
        elif self._root and self._lib.scanState == "error":
            # Retain last complete cache; a temporary scanning error can recover
            # without busy-looping even if the folder itself remained present.
            self._scheduleScan(time.monotonic() + self.WATCH_FALLBACK)

    def _historyChanged(self):
        # Simkl writes schedule a single gated read after their durable queue
        # drains. Local history/scan changes alone need no account request.
        self._nudge("mal", delay=5)

    # ------------------------------------------------------------ accounts
    def _armAccounts(self):
        if self._stopped:
            return
        targets = [at for at in self._accountDue.values() if at is not None]
        if not targets:
            self._accountTimer.stop()
            return
        ms = max(1, math.ceil((min(targets) - time.monotonic()) * 1000))
        self._accountTimer.start(ms)

    def _nudge(self, name=None, delay=0):
        if self._stopped or not hasattr(self, "_accountDue"):
            return
        now = time.monotonic() + delay
        for k in ((name,) if name else self._accountDue):
            old = self._accountDue[k]
            self._accountDue[k] = now if old is None else min(old, now)
        self._armAccounts()

    def _simklAwake(self, now=None):
        now = time.monotonic() if now is None else now
        try:
            active = self._app.applicationState() == Qt.ApplicationActive
        except (AttributeError, RuntimeError):
            active = True
        return bool(self._playing() or (active and now - self._simklInput < self.SIMKL_ACTIVE_WINDOW))

    def _simklWake(self):
        if getattr(self, "_stopped", False) or not hasattr(self, "_accountDue"):
            return
        self._simklInput = time.monotonic()
        if self._accountDue.get("simkl") is None:
            delay = self._sk.nextAutomaticDelay()
            if delay is not None:
                self._accountDue["simkl"] = time.monotonic() + max(1, delay)
                self._armAccounts()

    def eventFilter(self, obj, event):
        # Actual key/button/wheel/touch activity, not layout selection or view
        # construction, resumes a dormant polling deadline when due.
        if event.type() in (QEvent.MouseButtonPress, QEvent.KeyPress, QEvent.Wheel, QEvent.TouchBegin):
            self._simklWake()
        return False

    def _accountTick(self):
        if self._stopped:
            return
        now = time.monotonic()
        for k, due in tuple(self._accountDue.items()):
            if due is not None and now >= due:
                if k == "simkl" and not (self._simklExplicit or self._simklAwake(now)):
                    self._accountDue[k] = None
                    continue
                if self._wasOffline:
                    # Keep cached progress; a real reconnect nudges immediately.
                    self._accountDue[k] = now + (self.SIMKL if k == "simkl" else self.MAL)
                    continue
                if k == "simkl":
                    self._simklExplicit = False
                delay = self._services[k].automaticPull()
                self._accountDue[k] = None if delay is None else now + max(1, delay)
        self._armAccounts()

    def _readFinished(self, name):
        if self._stopped:
            return
        delay = self._services[name].nextAutomaticDelay()
        if name == "simkl" and not (self._simklExplicit or self._simklAwake()):
            delay = None
        self._accountDue[name] = None if delay is None else time.monotonic() + max(1, delay)
        self._armAccounts()

    def _onFront(self, state):
        if state == Qt.ApplicationActive:
            # Foreground flips may happen many times per minute. Respect the
            # regular Simkl deadline; do not spend one request per window flip.
            self._simklWake()
            self._nudge("mal", delay=1)

    def _reachabilityChanged(self, state):
        if state == self._offlineState:
            self._wasOffline = True
        elif self._wasOffline:
            self._wasOffline = False
            if state == self._onlineState:
                for service in self._services.values():
                    service.readReconnected()
                self._nudge("mal")
                if self._simklExplicit or self._simklAwake():
                    self._nudge("simkl")

    def stop(self):
        self._stopped = True
        if hasattr(self._app, "removeEventFilter"):
            self._app.removeEventFilter(self)
        self._t.stop()
        self._accountTimer.stop()
        if self._w is not None:
            self._w.stop()
            self._w = None
