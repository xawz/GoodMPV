"""Keeps the library current by itself: new, renamed and deleted videos show up a few seconds after they
land in the library folder, and what you watch elsewhere comes in from Simkl / MyAnimeList.

The folder isn't scanned over and over: Windows reports changes in it (ReadDirectoryChangesW). Nothing is
done while a video plays; it all runs when you're back in the library."""
import ctypes
import os
import threading
import time
from ctypes import wintypes

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

from .library import VIDEO_EXT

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
                    self._tell(True)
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
                    self._tell(names)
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


class AutoSync(QObject):
    _seen = Signal(bool)
    _gone = Signal(object)
    SOON, QUIET, LATEST = 3.0, 15.0, 300.0      # after a name changed / after the last write / never later than this
    SIMKL, MAL, FRONT = 5 * 60, 15 * 60, 60     # seconds between checks; FRONT: when you come back to the window

    def __init__(self, app, settings, library, simkl, mal, playing, shown):
        super().__init__(app)
        self._st, self._lib, self._sk, self._mal = settings, library, simkl, mal
        self._playing, self._shown = playing, shown      # callables
        self._w = None
        self._due = None                                 # when to scan (monotonic)
        self._soon = None
        self._first = None                               # the first change not looked at yet
        now = time.monotonic()
        self._lookAt, self._skAt, self._malAt = now, now, now
        self._seen.connect(self._onSeen, Qt.QueuedConnection)
        self._gone.connect(self._onGone, Qt.QueuedConnection)
        settings.valueChanged.connect(lambda k, v: self._follow() if k in ("libPath", "autoScan") else None)
        app.applicationStateChanged.connect(self._onFront)
        self._t = QTimer(self, interval=1000)
        self._t.timeout.connect(self._tick)
        self._t.start()
        self._follow()

    # ------------------------------------------------------------ the folder
    def _follow(self):
        root = self._lib.root() if self._st.get("autoScan") else ""
        if self._w is not None and self._w.root == root and self._w.is_alive():
            return
        if self._w is not None:
            self._w.stop()
            self._w = None
        if root and os.path.isdir(root):
            self._w = _Watch(root, self._seen.emit, self._gone.emit)
            self._w.start()

    @Slot(bool)
    def _onSeen(self, names):
        now = time.monotonic()
        self._first = self._first or now
        want = now + (self.SOON if names else self.QUIET)
        if names:                                        # keep it soon, whatever is being written meanwhile
            self._soon = want
        self._due = min(self._soon or want, self._first + self.LATEST)

    @Slot(object)
    def _onGone(self, w):
        if w is self._w:
            self._w = None                               # _tick picks it up again when the folder is back

    def _tick(self):
        if self._playing():
            return
        now = time.monotonic()
        if self._st.get("autoScan"):
            if now - self._lookAt > 30 and self._lib.root():
                self._lookAt = now
                there = os.path.isdir(self._lib.root())
                if self._w is not None and not there:    # moved away or unplugged
                    self._w.stop()
                    self._w = None
                elif self._w is None and there:          # back again (or it never reported): watch and look
                    self._follow()
                    self._due = self._due or now
            if self._due is not None and now >= self._due and not self._lib.scanning:
                self._due = self._first = self._soon = None
                if os.path.isdir(self._lib.root()):      # a drive that's unplugged must not look like an empty library
                    self._lib.scan()
        if not self._shown():
            return
        if now - self._skAt >= self.SIMKL:
            self._skAt = now
            self._sk.pullWatched()                       # asks "anything new?" first: a few hundred bytes
        if now - self._malAt >= self.MAL:
            self._malAt = now
            self._mal.refresh()

    def _onFront(self, state):
        if state != Qt.ApplicationActive or self._playing():
            return
        now = time.monotonic()
        if now - self._skAt >= self.FRONT:
            self._skAt = now - self.SIMKL                # on the next tick
        if now - self._malAt >= self.SIMKL:
            self._malAt = now - self.MAL

    def stop(self):
        self._t.stop()
        if self._w is not None:
            self._w.stop()
