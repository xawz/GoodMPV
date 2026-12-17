"""Check for updates, What's new, and updating GoodMPV in place.

A release is three things: update.json (version, what's new, and the size and SHA-256 of every file) and the
same zip people download by hand. Only files that differ from yours are fetched, straight out of that zip
(a few MB instead of 118), checked against update.json, and put in place while the old ones are only renamed:
Windows allows that for a running program, and if anything goes wrong they get their names back.
The "data" folder is never touched. Nothing about you is sent: it's a plain download."""
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import zipfile

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from .console import log as _log
from .paths import FROZEN, HERE
from .version import REPO, VERSION

BASE = os.environ.get("GOODMPV_UPDATE_URL") or (f"https://github.com/{REPO}/releases" if REPO else "")
OLD = ".old~"
UA = {"User-Agent": f"GoodMPV/{VERSION}"}


def app_folder():
    return os.environ.get("GOODMPV_UPDATE_APP") or (os.path.dirname(os.path.abspath(sys.executable)) if FROZEN else "")


def ver(s):
    m = re.fullmatch(r"v?(\d+)\.(\d+)(?:\.(\d+))?", str(s or "").strip())
    return tuple(int(x or 0) for x in m.groups()) if m else None


def safe(rel):
    """A path inside the app folder that an update may write, else ''."""
    r = str(rel).replace("\\", "/")
    parts = r.split("/")
    if not r or r.startswith("/") or ":" in r or any(p in ("", ".", "..") for p in parts) or parts[0].lower() == "data" or r.endswith(OLD):
        return ""
    return r


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def wait_for(pid, seconds=20):
    """The GoodMPV that was just updated is still closing: wait, so the two never share the data folder."""
    import ctypes
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = ctypes.c_void_p
    h = k.OpenProcess(0x00100000, False, int(pid))
    if h:
        k.WaitForSingleObject(ctypes.c_void_p(h), int(seconds * 1000))
        k.CloseHandle(ctypes.c_void_p(h))


def sweep(root):
    """The renamed files of the version before this one."""
    for d, dirs, names in os.walk(root):
        if d == root and "data" in dirs:
            dirs.remove("data")
        for n in names:
            if n.endswith(OLD):
                try:
                    os.remove(os.path.join(d, n))
                except OSError:
                    pass


class Cancelled(Exception):
    pass


class _Web(io.RawIOBase):
    """A file on the web read in pieces (HTTP ranges), so zipfile can open it without downloading it all."""
    AHEAD = 256 * 1024

    def __init__(self, url, tell=None):
        self.url, self.at, self.tell_ = url, 0, tell
        with urllib.request.urlopen(urllib.request.Request(url, headers=dict(UA, Range="bytes=0-0")), timeout=30) as r:
            m = re.search(r"/(\d+)$", r.headers.get("Content-Range") or "")
            if r.status != 206 or not m:
                raise OSError("the server can't send parts of the file")
            self.size = int(m.group(1))
            self.url = r.geturl()                      # after the redirect: one trip per piece instead of two
        self._from, self._buf = 0, b""

    def readable(self): return True
    def seekable(self): return True
    def tell(self): return self.at

    def seek(self, n, how=0):
        self.at = max(0, n if how == 0 else (self.at + n if how == 1 else self.size + n))
        return self.at

    def readinto(self, b):
        want = min(len(b), self.size - self.at)
        if want <= 0:
            return 0
        if not (self._from <= self.at < self._from + len(self._buf)):
            end = min(self.size, self.at + max(want, self.AHEAD)) - 1
            for go in range(4):
                try:
                    with urllib.request.urlopen(urllib.request.Request(self.url, headers=dict(UA, Range=f"bytes={self.at}-{end}")), timeout=30) as r:
                        if r.status != 206:
                            raise OSError("the server can't send parts of the file")
                        self._buf = r.read()
                    if len(self._buf) != end - self.at + 1:
                        raise OSError("the download was cut off")
                    break
                except OSError:
                    if go == 3:
                        raise
                    time.sleep(1 + go * 2)
            self._from = self.at
        k = self.at - self._from
        got = self._buf[k:k + want]
        b[:len(got)] = got
        self.at += len(got)
        return len(got)


class Updates(QObject):
    changed = Signal()
    quitNow = Signal()                  # the new version is in place: close, it starts by itself
    showPanel = Signal(bool)            # open the window (True: and look for a new version)
    _main = Signal(object)

    EVERY = 6 * 3600

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self._st = settings
        self._state = "idle"            # idle | checking | latest | available | working | restarting | error
        self._msg, self._frac = "", 0.0
        self._info = None
        self._manual = False
        self._stop = False
        self._bytes = 0
        self._main.connect(lambda f: f())
        root = app_folder()
        if root and FROZEN:
            threading.Thread(target=sweep, args=(root,), daemon=True).start()
        self._t = QTimer(self, interval=self.EVERY * 1000)
        self._t.timeout.connect(self._auto)
        self._t.start()
        QTimer.singleShot(int(os.environ.get("GOODMPV_UPDATE_SOON") or 15000), self._auto)

    # ------------------------------------------------------------ for the interface
    version = Property(str, lambda self: VERSION, constant=True)
    state = Property(str, lambda self: self._state, notify=changed)
    message = Property(str, lambda self: self._msg, notify=changed)
    fraction = Property(float, lambda self: self._frac, notify=changed)
    newVersion = Property(str, lambda self: (self._info or {}).get("version", ""), notify=changed)
    available = Property(bool, lambda self: self._info is not None, notify=changed)

    def _set(self, state, msg="", frac=0.0):
        self._state, self._msg, self._frac = state, msg, frac
        self.changed.emit()

    @staticmethod
    def _notes(entries, after=None):
        out = []
        for e in entries if isinstance(entries, list) else []:
            v = ver((e or {}).get("version"))
            if v and (after is None or v > after):
                out.append({"version": str(e["version"]), "date": str(e.get("date") or ""), "items": [str(x) for x in e.get("items") or []][:40]})
        return sorted(out, key=lambda e: ver(e["version"]), reverse=True)

    @Slot(result="QVariantList")
    def notes(self):
        """What's new: in the versions you don't have yet, else in this one and the ones before."""
        if self._info is not None:
            return self._notes(self._info.get("notes"), ver(VERSION))
        return self._own()

    @Slot(result="QVariantList")
    def ownNotes(self):
        return self._own()

    def _own(self):
        try:
            with open(os.path.join(HERE, "goodmpv", "whatsnew.json"), encoding="utf-8") as f:
                return self._notes(json.load(f))[:8]
        except (OSError, ValueError):
            return []

    @Slot(result=bool)
    def justUpdated(self):
        """True once after an update (not on the very first start): time for the What's new window."""
        seen = self._st.get("seenVersion") or ""
        if seen == VERSION:
            return False
        fresh = bool(self._st.get("firstRun"))
        self._st.setKeep("seenVersion", VERSION)
        return not fresh and (ver(seen) or (0,)) < ver(VERSION)

    @Slot(bool)
    def show(self, check):
        self.showPanel.emit(check)

    # ------------------------------------------------------------ is there a new one?
    def _auto(self):
        if self._st.get("autoUpdate") and self._state not in ("working", "restarting", "checking"):
            self._check(False)

    @Slot()
    def check(self):
        if self._state not in ("working", "restarting", "checking"):
            self._check(True)

    def _check(self, manual):
        if not BASE:
            if manual:
                self._set("error", "Updates aren't set up in this copy yet.")
            return
        before = self._state
        if manual:
            self._set("checking", "Looking for a new version…")

        def work():
            info, err = None, ""
            try:
                with urllib.request.urlopen(urllib.request.Request(BASE + "/latest/download/update.json", headers=UA), timeout=20) as r:
                    info = json.loads(r.read(8 << 20))
                if not ver(info.get("version")) or not isinstance(info.get("files"), dict):
                    raise ValueError("not an update")
            except Exception as e:
                info, err = None, str(e)
            self._main.emit(lambda: done(info, err))

        def done(info, err):
            if err:
                _log("update", "Couldn't check: " + err, "warn")
                if manual:
                    self._set("error", "Couldn't check for updates. Are you online?")
            elif ver(info["version"]) > ver(VERSION):
                self._info = info
                _log("update", f"Version {info['version']} is available (this is {VERSION})")
                self._set("available", f"GoodMPV {info['version']} is available.")
            else:
                self._info = None
                _log("update", f"{VERSION} is the latest version")
                if manual or before == "available":
                    self._set("latest" if manual else "idle", f"You have the latest version ({VERSION}).")
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ get it and put it in place
    @Slot()
    def cancel(self):
        self._stop = True

    @Slot()
    def install(self):
        if self._info is None or self._state in ("working", "restarting"):
            return
        root = app_folder()
        if not root:
            self._set("error", "This copy runs from source, so it doesn't update itself.")
            return
        info, self._stop = self._info, False
        self._set("working", "Comparing files…")

        def tell(msg, frac):
            self._main.emit(lambda: self._set("working", msg, frac) if self._state == "working" else None)

        def work():
            err = ""
            try:
                self._fetch(root, info, tell)
            except Cancelled:
                err = "cancelled"
            except PermissionError:
                err = "GoodMPV can't write to its own folder. Move it somewhere like Documents, then try again."
            except Exception as e:
                _log("update", f"Update failed: {type(e).__name__}: {e}", "error")
                err = "The update didn't work, so nothing was changed. Try again later."
            self._main.emit(lambda: done(err))

        def done(err):
            if err == "cancelled":
                self._set("available", f"GoodMPV {info['version']} is available.")
            elif err:
                self._set("error", err)
            else:
                self._set("restarting", "Restarting…", 1.0)
                QTimer.singleShot(300, self._restart)
        threading.Thread(target=work, daemon=True).start()

    def _fetch(self, root, info, tell):
        files = {}
        for rel, meta in info["files"].items():
            r = safe(rel)
            if not r:
                raise ValueError("a path that doesn't belong in the app folder")
            files[r] = (int(meta[0]), str(meta[1]).lower())
        if "GoodMPV.exe" not in files:
            raise ValueError("incomplete update")
        need = []
        for i, (r, (size, want)) in enumerate(files.items()):
            p = os.path.join(root, r)
            if not (os.path.isfile(p) and os.path.getsize(p) == size and sha(p) == want):
                need.append(r)
            if self._stop:
                raise Cancelled
            if i % 50 == 0:
                tell("Comparing files…", 0.0)
        stage = os.path.join(self._st.folder, "update")
        import shutil
        shutil.rmtree(stage, ignore_errors=True)
        os.makedirs(stage)
        try:
            if need:
                name = os.path.basename(str(info.get("zip") or "GoodMPV-windows.zip"))
                web = _Web(f"{BASE}/download/v{info['version']}/{urllib.parse.quote(name)}")
                z = zipfile.ZipFile(io.BufferedReader(web, 1 << 18))
                total = sum(z.getinfo("GoodMPV/" + r).compress_size for r in need) or 1
                done = 0
                _log("update", f"{len(need)} of {len(files)} files changed, {total / 1048576:.1f} MB to download")
                for r in need:
                    dst = os.path.join(stage, r)
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    zi = z.getinfo("GoodMPV/" + r)
                    with z.open(zi) as src, open(dst, "wb") as out:
                        n = 0
                        while True:
                            if self._stop:
                                raise Cancelled
                            b = src.read(1 << 18)
                            if not b:
                                break
                            out.write(b)
                            n += len(b)
                            part = done + zi.compress_size * n / max(1, zi.file_size)
                            tell(f"Downloading… {part / 1048576:.1f} of {total / 1048576:.1f} MB", part / total * 0.95)
                    done += zi.compress_size
                    if os.path.getsize(dst) != files[r][0] or sha(dst) != files[r][1]:
                        raise ValueError(f"{r} arrived damaged")
            if self._stop:
                raise Cancelled
            tell("Installing…", 0.97)
            self._place(root, stage, files, need)
            _log("update", f"Version {info['version']} is in place")
        finally:
            shutil.rmtree(stage, ignore_errors=True)

    @staticmethod
    def _place(root, stage, files, need):
        """All or nothing: rename the old ones, move the new ones in; on any error, everything goes back."""
        have = {r.lower() for r in files}
        gone = []                           # files of the old version that the new one doesn't have
        inner = os.path.join(root, "_internal")
        for d, _, names in os.walk(inner):
            for n in names:
                rel = os.path.relpath(os.path.join(d, n), root).replace("\\", "/")
                if rel.lower() not in have and not rel.endswith(OLD):
                    gone.append(rel)
        undo = []
        try:
            for r in need + gone:
                p = os.path.join(root, r)
                if os.path.exists(p):
                    if os.path.exists(p + OLD):
                        os.remove(p + OLD)
                    os.rename(p, p + OLD)
                    undo.append((p + OLD, p))
            for r in need:
                p = os.path.join(root, r)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                undo.append((None, p))
                _move(os.path.join(stage, r), p)
        except BaseException:
            for old, p in reversed(undo):
                try:
                    if old is None:
                        if os.path.exists(p):
                            os.remove(p)
                    else:
                        os.rename(old, p)
                except OSError:
                    pass
            raise

    def _restart(self):
        exe = os.path.join(app_folder(), "GoodMPV.exe")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("_PYI", "_MEI", "QML", "QT_"))}
        if HERE.lower() in env.get("PATH", "").lower():      # our own lib folder isn't the new version's
            env["PATH"] = os.pathsep.join(x for x in env["PATH"].split(os.pathsep) if HERE.lower() not in x.lower())
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        try:
            subprocess.Popen([exe, "--after-update", str(os.getpid())], cwd=app_folder(), env=env, close_fds=True)
        except OSError as e:
            self._set("error", "The update is in place. Close GoodMPV and open it again.")
            _log("update", f"Couldn't restart: {e}", "error")
            return
        self.quitNow.emit()


def _move(a, b):
    import shutil
    try:
        os.rename(a, b)
    except OSError:
        shutil.copyfile(a, b)
