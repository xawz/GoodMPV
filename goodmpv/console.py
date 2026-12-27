"""The debug console (press ` in GoodMPV): one live log of everything the app does, plus
playback stats and an mpv command line.

Everything ends up here through `log(source, message, level)`, callable from any thread:
- print() and errors from every module (the source is the module that printed),
- Qt and QML warnings, mpv's own log, and every web request (address without its query,
  status, size, time).
Secrets (Simkl token and client ID, SubSource key, Watch Together password, your Simkl name)
are replaced with •••• before a line is stored, so a copied or saved log never holds them.
Only the last 5,000 lines are kept, in memory; nothing is written unless you press Save."""
from __future__ import annotations

import ctypes
import os
import re
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request
from ctypes import wintypes

from PySide6.QtCore import (Property, QAbstractListModel, QModelIndex, QObject, QSortFilterProxyModel, Qt, QTimer,
                            Signal, Slot, qInstallMessageHandler, QtMsgType)

from .pace import Pace
from .simkl_budget import budget as simkl_budget

MAX_LINES = 5000
SECRET_KEYS = ("simklToken", "simklRefresh", "skClient", "malToken", "malRefresh", "malClient", "ssKey", "spPass", "simklUser", "malUser")
_MASK = "••••"
# query/header style secrets, whatever their value
_PATTERNS = [
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-~+/=]{6,}"), r"\1" + _MASK),
    (re.compile(r"(?i)\b(token|access_token|refresh_token|client_id|client_secret|api[_-]?key|apikey|key|password|pass)"
                r"(\s*[=:]\s*[\"']?)[^\s&\"',;]{4,}"), r"\1\2" + _MASK),
]

_instance = None
_early = []                       # lines logged before the console exists
_secret_source = None             # returns the current secret values
_orig_out = sys.stdout
_orig_err = sys.stderr
_local = threading.local()        # stops a log line from logging itself


def _secrets():
    try:
        vals = _secret_source() if _secret_source else []
    except Exception:
        vals = []
    env = os.environ.get("GOODMPV_SIMKL_CLIENT")
    if env:
        vals.append(env)
    return [v for v in vals if isinstance(v, str) and len(v.strip()) >= 4]


def redact(text):
    text = str(text)
    for v in _secrets():
        text = text.replace(v.strip(), _MASK)
    for pat, rep in _PATTERNS:
        text = pat.sub(rep, text)
    return text


def log(source, message, level="info"):
    """Add a line from any thread. level: info, warn, error, cmd."""
    if getattr(_local, "busy", False):
        return
    _local.busy = True
    try:
        msg = redact(str(message).rstrip())
        if not msg:
            return
        if level == "error" and os.environ.get("GOODMPV_SELFTEST"):      # test runs: errors go to the real output too
            (_orig_err or _orig_out).write(f"ERROR {source}: {msg}\n")
        entry = (time.time(), str(source), str(level), msg)
        if _instance is not None:
            _instance._incoming.emit(*entry)
        else:
            _early.append(entry)
            del _early[:-MAX_LINES]
    finally:
        _local.busy = False


# ------------------------------------------------------------------ where a line comes from
_MODULE_SOURCE = {"player": "player", "library": "library", "posters": "library", "showinfo": "library",
                  "metatags": "library", "netcache": "library", "simkl": "simkl", "mal": "simkl", "malpages": "simkl", "anilist": "simkl", "tracker": "simkl", "subtitles": "subtitles", "subtext": "subtitles",
                  "syncplay": "together", "host": "window", "idle": "app", "settings": "app", "paths": "app"}


def _caller_source(skip=2):
    try:
        f = sys._getframe(skip)
    except ValueError:
        return "app"
    while f is not None:
        name = f.f_globals.get("__name__", "")
        if name.startswith("goodmpv.") and name != "goodmpv.console":
            return _MODULE_SOURCE.get(name.split(".", 1)[1], "app")
        if name == "__main__":
            return "app"
        f = f.f_back
    return "app"


class _Tee:
    """Stands in for stdout / stderr: still writes to the real stream (if any), and logs each line."""

    def __init__(self, orig, level):
        self.orig, self.level, self.buf = orig, level, ""

    def write(self, s):
        if self.orig is not None:
            try:
                self.orig.write(s)
            except Exception:
                pass
        self.buf += s
        if "\n" in self.buf:
            *lines, self.buf = self.buf.split("\n")
            src = _caller_source(2)
            for ln in lines:
                if ln.strip():
                    lvl = self.level
                    if lvl == "warn" and re.search(r"Traceback|Error|Exception", ln):
                        lvl = "error"
                    log(src, ln, lvl)
        return len(s)

    def flush(self):
        if self.orig is not None:
            try:
                self.orig.flush()
            except Exception:
                pass

    def isatty(self):
        return False

    def __getattr__(self, name):            # encoding, fileno, ... from the real stream
        if self.orig is None:
            raise AttributeError(name)
        return getattr(self.orig, name)


# ------------------------------------------------------------------ web requests
_real_urlopen = urllib.request.urlopen


def _urlopen(url, *a, **kw):
    req = url if isinstance(url, urllib.request.Request) else None
    full = req.full_url if req else str(url)
    method = req.get_method() if req else ("POST" if (a and a[0] is not None) or kw.get("data") is not None else "GET")
    p = urllib.parse.urlsplit(full)
    where = p.netloc + p.path                 # never the query: that's where keys live
    src = _caller_source(2)
    t0 = time.perf_counter()
    try:
        r = _real_urlopen(url, *a, **kw)
    except urllib.error.HTTPError as e:
        # Only explicitly marked Wikipedia summary probes treat 404 as an expected miss.
        if (e.code == 404 and req is not None and getattr(req, "goodmpv_expected_404", False)
                and method == "GET" and p.netloc == "en.wikipedia.org"
                and p.path.startswith("/api/rest_v1/page/summary/")):
            raise
        log(src, f"{method} {where} → {e.code} in {round((time.perf_counter() - t0) * 1000)} ms", "warn")
        raise
    except Exception as e:
        # Provider/transport exceptions may themselves contain an entire URL.
        # Simkl request diagnostics never include a query or raw error body.
        why = "network unavailable" if p.hostname in ("api.simkl.com", "api.simkl.org") else getattr(e, "reason", e)
        log(src, f"{method} {where} failed: {why}", "error")
        raise
    size = r.headers.get("Content-Length")
    size = f" · {round(int(size) / 1024)} KB" if size and size.isdigit() else ""
    log(src, f"{method} {where} → {getattr(r, 'status', '?')}{size} in {round((time.perf_counter() - t0) * 1000)} ms")
    return r


# ------------------------------------------------------------------ Qt and QML messages
_QT_LEVEL = {QtMsgType.QtDebugMsg: "info", QtMsgType.QtInfoMsg: "info", QtMsgType.QtWarningMsg: "warn",
             QtMsgType.QtCriticalMsg: "error", QtMsgType.QtFatalMsg: "error"}


def _qt_handler(mode, context, message):
    src = "app"
    f = getattr(context, "file", None) or ""
    if f.endswith(".qml") or ".qml:" in message:
        src = "interface"
    where = f"{os.path.basename(f)}:{context.line}: " if f and ".qml:" not in message else ""
    log(src, where + message, _QT_LEVEL.get(mode, "info"))
    if _orig_err is not None:
        try:
            _orig_err.write(message + "\n")
        except Exception:
            pass


def install(secret_source=None):
    """Start collecting (call first thing in main)."""
    global _secret_source
    _secret_source = secret_source
    sys.stdout = _Tee(_orig_out, "info")
    sys.stderr = _Tee(_orig_err, "warn")
    urllib.request.urlopen = _urlopen

    def hook(t, v, tb):
        log(_caller_source_from_tb(tb), "".join(traceback.format_exception(t, v, tb)).rstrip(), "error")
    sys.excepthook = hook
    threading.excepthook = lambda a: log("app", "".join(traceback.format_exception(a.exc_type, a.exc_value, a.exc_traceback)).rstrip(), "error")
    qInstallMessageHandler(_qt_handler)


def set_secret_source(fn):
    global _secret_source
    _secret_source = fn


def _caller_source_from_tb(tb):
    src = "app"
    while tb is not None:
        name = tb.tb_frame.f_globals.get("__name__", "")
        if name.startswith("goodmpv.") and name != "goodmpv.console":
            src = _MODULE_SOURCE.get(name.split(".", 1)[1], "app")
        tb = tb.tb_next
    return src


def mpv_log_handler(level, prefix, text):
    """python-mpv's log_handler: mpv's own messages."""
    lvl = "error" if level in ("fatal", "error") else "warn" if level == "warn" else "info"
    log("mpv", f"[{prefix}] {text}", lvl)


# ------------------------------------------------------------------ the list the console shows
class _Lines(QAbstractListModel):
    TIME, SRC, LEVEL, MSG = range(Qt.UserRole + 1, Qt.UserRole + 5)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def roleNames(self):
        return {self.TIME: b"time", self.SRC: b"src", self.LEVEL: b"level", self.MSG: b"msg"}

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        t, s, l, m = self.rows[index.row()]
        if role == self.TIME:
            return time.strftime("%H:%M:%S", time.localtime(t))
        return {self.SRC: s, self.LEVEL: l, self.MSG: m, Qt.DisplayRole: m}.get(role)

    def add(self, entries):
        n = len(self.rows)
        self.beginInsertRows(QModelIndex(), n, n + len(entries) - 1)
        self.rows.extend(entries)
        self.endInsertRows()
        extra = len(self.rows) - MAX_LINES
        if extra > 0:
            self.beginRemoveRows(QModelIndex(), 0, extra - 1)
            del self.rows[:extra]
            self.endRemoveRows()

    def clear(self):
        self.beginResetModel()
        self.rows = []
        self.endResetModel()


# which chip shows which sources
GROUPS = {"player": ("player",), "mpv": ("mpv",), "library": ("library",), "simkl": ("simkl",),
          "subtitles": ("subtitles",), "together": ("together",), "window": ("window",),
          "app": ("app", "interface", "settings")}


class _Filter(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.group, self.text, self.errorsOnly = "", "", False

    def filterAcceptsRow(self, row, parent):
        t, s, l, m = self.sourceModel().rows[row]
        if self.errorsOnly and l != "error":
            return False
        if self.group and s not in GROUPS.get(self.group, (self.group,)):
            return False
        return not self.text or self.text in m.lower() or self.text in s

    def refilter(self):
        if hasattr(self, "endFilterChange"):            # Qt 6.10+
            self.beginFilterChange(); self.endFilterChange()
        else:
            self.invalidateFilter()


class Console(QObject):
    _incoming = Signal(float, str, str, str)
    countsChanged = Signal()
    statsChanged = Signal()
    filterChanged = Signal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        global _instance
        self._settings = settings
        self._lines = _Lines(self)
        self._view = _Filter(self)
        self._view.setSourceModel(self._lines)
        self._pending = []
        self._flushT = QTimer(self); self._flushT.setSingleShot(True); self._flushT.setInterval(50)
        self._flushT.timeout.connect(self._flush)
        self._incoming.connect(self._take, Qt.QueuedConnection)
        self._errors = 0
        self._stats = []
        self._statT = QTimer(self); self._statT.setInterval(1000); self._statT.timeout.connect(self._updateStats)
        self._item = None
        self._host = None
        self._together = None
        self._anime4k = None
        self._pace = Pace()
        self._history = []
        self._cpu = None
        _instance = self
        for e in _early:
            self._take(*e)
        _early.clear()
        settings.valueChanged.connect(self._settingChanged)

    def attach(self, item, host, together=None):
        self._item, self._host, self._together = item, host, together

    # ---- lines
    def _take(self, t, src, level, msg):
        self._pending.append((t, src, level, msg))
        if level == "error":
            self._errors += 1
        if not self._flushT.isActive():
            self._flushT.start()

    def _flush(self):
        if self._pending:
            batch, self._pending = self._pending, []
            self._lines.add(batch)
            self.countsChanged.emit()

    def _settingChanged(self, key, value):
        if key in ("lastVolume", "winW", "winH", "winX", "winY", "lastScreen", "perShow", "libZoom", "setZoom"):
            return
        shown = _MASK if key in SECRET_KEYS else value
        log("settings", f"Setting {key} = {shown!r}")

    @Property(QObject, constant=True)
    def view(self): return self._view

    def _count(self): return self._view.rowCount()
    count = Property(int, _count, notify=countsChanged)

    def _errs(self): return self._errors
    errors = Property(int, _errs, notify=countsChanged)

    def _group(self): return self._view.group
    group = Property(str, _group, notify=filterChanged)

    def _errOnly(self): return self._view.errorsOnly
    errorsOnly = Property(bool, _errOnly, notify=filterChanged)

    @Slot(str)
    def setGroup(self, g):
        self._view.errorsOnly = g == "errors"
        self._view.group = "" if g in ("", "errors") else g
        self._view.refilter()
        self.filterChanged.emit(); self.countsChanged.emit()

    @Slot(str)
    def setSearch(self, text):
        self._view.text = text.strip().lower()
        self._view.refilter()
        self.countsChanged.emit()

    @Slot()
    def clear(self):
        self._lines.clear()
        self._errors = 0
        self.countsChanged.emit()

    def _shownText(self):
        out = []
        for r in range(self._view.rowCount()):
            src_row = self._view.mapToSource(self._view.index(r, 0)).row()
            t, s, l, m = self._lines.rows[src_row]
            out.append(f"{time.strftime('%H:%M:%S', time.localtime(t))}  {s:<9} {'' if l == 'info' else l.upper() + ': '}{m}")
        return "\n".join(out)

    @Slot(result=int)
    def copyShown(self):
        from PySide6.QtGui import QGuiApplication
        QGuiApplication.clipboard().setText(self._shownText())
        return self._view.rowCount()

    @Slot(int)
    def copyRow(self, r):
        from PySide6.QtGui import QGuiApplication
        src_row = self._view.mapToSource(self._view.index(r, 0)).row()
        if 0 <= src_row < len(self._lines.rows):
            t, s, l, m = self._lines.rows[src_row]
            QGuiApplication.clipboard().setText(f"{time.strftime('%H:%M:%S', time.localtime(t))}  {s}  {m}")

    @Slot(result=str)
    def save(self):
        """Writes what's shown to the settings folder and shows it in Explorer. Returns the path."""
        folder = os.path.join(self._settings.folder, "logs")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, time.strftime("console-%Y%m%d-%H%M%S.txt"))
        with open(path, "w", encoding="utf-8") as f:
            f.write(self._shownText() + "\n")
        try:
            import subprocess
            subprocess.Popen(["explorer", "/select,", path])
        except Exception:
            pass
        return path

    # ---- mpv commands
    @Slot(str)
    def run(self, cmd):
        cmd = cmd.strip()
        if not cmd:
            return
        if not self._history or self._history[-1] != cmd:
            self._history.append(cmd)
        log("mpv", "› " + cmd, "cmd")
        m = getattr(self._item, "mpv", None)
        if m is None:
            log("mpv", "No player yet", "error")
            return
        try:
            import shlex
            parts = shlex.split(cmd, posix=True)
            res = m.command(*parts)
            log("mpv", "done" if res is None else f"→ {res}", "cmd")
        except ValueError as e:                     # unbalanced quotes
            log("mpv", f"Can't read that command: {e}", "error")
        except Exception as e:
            log("mpv", f"{parts[0]} failed: {e.args[0] if e.args else e}", "error")

    @Slot(int, result=str)
    def history(self, back):
        """back = 1 for the last command, 2 for the one before... ('' past the end)."""
        return self._history[-back] if 0 < back <= len(self._history) else ""

    # ---- stats (only while the console is open)
    @Slot(bool)
    def setOpen(self, on):
        if on:
            self._pace.clear(); self._updateStats(); self._statT.start()
        else:
            self._statT.stop()

    def _statsGet(self): return self._stats
    stats = Property("QVariantList", _statsGet, notify=statsChanged)

    def _simklRows(self):
        """No network work: last reported allowance and separate local counters."""
        st = self._settings
        cid = str((st.get("skClient") if st is not None else "") or os.environ.get("GOODMPV_SIMKL_CLIENT", ""))
        tok = str((st.get("simklToken") if st is not None else "") or "")
        b = simkl_budget.snapshot(cid, tok)
        def duration(seconds):
            seconds = max(0, int(seconds))
            h, m = divmod(seconds // 60, 60)
            return f"{h}h {m}m" if h else f"{m}m" if m else f"{seconds}s"
        def value(n):
            return str(n) if n is not None else "Unknown"
        group = "Simkl allowance"
        rows = [[group, "Remaining", value(b["remaining"])], [group, "Daily limit", value(b["limit"])],
                [group, "Reset in", duration(b["reset"] - time.time()) if b["reset"] is not None else "Unknown"]]
        if b["observed"]:
            rows.append([group, "Reported", duration(time.time() - b["observed"]) + " ago"])
        if b["blockedFor"] > 0:
            rows.append([group, "Retry in", duration(b["blockedFor"])])
        group = "Simkl local session"
        unchanged = b["cacheReasons"].get("unchanged", 0)
        rows += [[group, "Sent", str(b["sent"])], [group, "Edge API", str(b["edge"])], [group, "Calendar CDN", str(b["calendar"])],
                 [group, "Cache hits", str(max(0, b["cached"] - unchanged))],
                 [group, "Unchanged", str(unchanged)], [group, "Deferred", str(b["blocked"])],
                 [group, "Activity", str(b["reasons"]["activity"])], [group, "List reads", str(b["reasons"]["lists"])],
                 [group, "Search", str(b["reasons"]["search"])], [group, "Writes", str(b["reasons"]["writes"])],
                 [group, "Catalog", str(b["reasons"]["catalog"])], [group, "Auth/other", str(b["reasons"]["auth"] + b["reasons"]["other"])]]
        return rows

    def _updateStats(self):
        rows = self._simklRows()
        m = getattr(self._item, "mpv", None)

        def g(name):
            try:
                return m._get_property(name) if m is not None else None
            except Exception:
                return None
        idle = g("idle-active")
        if m is not None and not idle:
            rows += self._speedRows(g)
            vp = g("video-params") or {}
            codec = g("video-codec") or ""
            codec = codec.split(" (")[0] if codec else "—"
            depth = vp.get("pixelformat") or ""
            bit = "10-bit" if "10" in depth or "p010" in depth else ("8-bit" if depth else "")
            rows.append(["Video", "Codec", f"{codec} {bit}".strip()])
            if vp.get("w"):
                rows.append(["Video", "Size", f"{vp.get('w')}×{vp.get('h')}"])
            rows.append(["Video", "Decoder", g("hwdec-current") or "no (CPU)"])
            api = str(self._settings.get("gpuApi") or "") if self._settings is not None else ""
            vo = g("current-vo")
            rows.append(["Video", "Renderer", f"{vo if isinstance(vo, str) else '—'}{' · ' + api if api else ''}"])
            fps, dfps = g("estimated-vf-fps") or g("container-fps"), g("display-fps")
            rows.append(["Video", "FPS", f"{fps:.3f}" if isinstance(fps, (int, float)) else "—"])
            rows.append(["Video", "Display", f"{dfps:.0f} Hz" if isinstance(dfps, (int, float)) else "—"])
            rows.append(["Video", "Dropped", f"{g('frame-drop-count') or 0} · decoder {g('decoder-frame-drop-count') or 0}"])
            if self._anime4k is not None:
                rows.append(["Video", "Anime4K", self._anime4k.status])
            av = g("avsync")
            rows.append(["Video", "A/V sync", f"{av:+.3f} s" if isinstance(av, (int, float)) else "—"])
            ac = g("audio-codec-name") or "—"
            ch = g("audio-params/hr-channels") or ""
            rows.append(["Audio and cache", "Audio", f"{ac.upper()} {ch}".strip()])
            rows.append(["Audio and cache", "Output", str(g("current-ao") or "—")])
            cd = g("demuxer-cache-duration")
            cs = g("demuxer-cache-state") or {}
            fw = cs.get("fw-bytes") if isinstance(cs, dict) else None
            rows.append(["Audio and cache", "Cache", (f"{cd:.0f} s" if isinstance(cd, (int, float)) else "—")
                         + (f" · {fw / 1048576:.0f} MB" if isinstance(fw, (int, float)) else "")])
        else:
            rows.append(["Video", "Playing", "nothing"])
        cpu, ram = self._proc()
        rows.append(["App", "CPU (whole PC)", f"{cpu:.1f}%" if cpu is not None else "—"])
        rows.append(["App", "Memory", f"{ram:.0f} MB" if ram is not None else "—"])
        h = self._host
        if h is not None:
            mode = "one window" if getattr(h, "oneWindow", False) else "two windows"
            state = "fullscreen" if h._fs() else ("maximised" if h._max() else "normal")
            rows.append(["App", "Window", f"{state} · {mode}"])
            rows.append(["App", "Size", f"{h.width()}×{h.height()}"])
        self._stats = rows
        self.statsChanged.emit()

    def _speedRows(self, g):
        """What the video really does (measured), what was asked for, and how it stands with the room."""
        x = lambda v: f"{v:.2f}×"
        pos, speed = g("time-pos"), g("speed") or 1.0
        if g("pause") or pos is None:
            self._pace.clear()
            real = "paused"
        else:
            self._pace.add(time.monotonic(), pos, (g("path"), speed))
            r = self._pace.speed()
            real = x(r) if r is not None else "measuring…"
        rows = [["Speed", "Real speed", real], ["Speed", "Set to", x(self._item._userSpeed())]]
        d = self._together.debug() if self._together is not None else None
        if d is None:
            return rows
        # The nudge is adaptive, relative to the user's chosen playback speed.
        # Older controller builds exposed only a fixed +/-5% direction.
        factor = d.get("nudgeFactor")
        if not isinstance(factor, (int, float)) or isinstance(factor, bool) or not 0.5 <= factor <= 1.5:
            factor = {-1: 0.95, 1: 1.05}.get(d.get("nudge"), 1.0)
        pct = (factor - 1.0) * 100
        correction = "normal (selected speed)" if abs(pct) < 0.05 else f"{'slowing' if pct < 0 else 'speeding'} you {abs(pct):.1f}%"
        rows.append(["Speed", "Syncplay", correction])
        reason = d.get("correctionReason") or d.get("reason")
        if isinstance(reason, str) and reason:
            rows.append(["Speed", "Correction", reason])
        rtt = d.get("relayRtt")
        if isinstance(rtt, (int, float)) and not isinstance(rtt, bool) and 0 <= rtt <= 30:
            rows.append(["Speed", "Relay RTT", f"{rtt * 1000:.0f} ms" if rtt > 0 else "measuring"])
        verified = d.get("timelineVerified")
        if verified is False:
            rows.append(["Speed", "Est. gap", "timeline not verified"])
        elif d["gap"] is not None:
            label = "Est. gap" if verified is True else "Gap"
            if d["mine"]:
                rows.append(["Speed", label, "you’re furthest back"])
            else:
                rows.append(["Speed", label, f"{abs(d['gap']):.2f} s {'ahead' if d['gap'] >= 0 else 'behind'}"])
                rows.append(["Speed", "Friend's speed", x(d["pace"]) if d["pace"] is not None else "—"])
        return rows

    def _proc(self):
        try:
            k = ctypes.windll.kernel32
            k.GetCurrentProcess.restype = wintypes.HANDLE
            k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
            k.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
            hp = k.GetCurrentProcess()
            c, e, kt, ut = (wintypes.FILETIME() for _ in range(4))
            k.GetProcessTimes(hp, ctypes.byref(c), ctypes.byref(e), ctypes.byref(kt), ctypes.byref(ut))
            busy = ((kt.dwHighDateTime << 32) | kt.dwLowDateTime) + ((ut.dwHighDateTime << 32) | ut.dwLowDateTime)
            now = time.perf_counter()
            cpu = None
            if self._cpu is not None:
                b0, t0 = self._cpu
                cpu = (busy - b0) / 1e7 / max(1e-6, now - t0) * 100 / (os.cpu_count() or 1)
            self._cpu = (busy, now)

            class PMC(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + \
                           [(n, ctypes.c_size_t) for n in ("Peak", "WorkingSet", "QPPeak", "QP", "QNPPeak", "QNP", "Pagefile", "PeakPagefile")]
            pmc = PMC(); pmc.cb = ctypes.sizeof(PMC)
            k.K32GetProcessMemoryInfo(hp, ctypes.byref(pmc), pmc.cb)
            return cpu, pmc.WorkingSet / 1048576
        except Exception:
            return None, None
