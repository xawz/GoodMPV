"""Anime upscaling with Anime4K (github.com/bloc97/Anime4K, MIT): mpv shaders that sharpen anime
and clean its lines when the picture is shown bigger than the video.

Every second it decides whether they should be on: the setting (Off / Anime only / Always), whether
the file is anime, whether the video is smaller than the window (else there is nothing to gain),
and whether this PC keeps up. Anime4K's own presets are used: High = its "higher-end GPU" set,
Fast = its "lower-end GPU" set, and its mode by resolution (A for 1080p, B for 720p, C for 480p).
If frames start dropping, High steps down to Fast, then off, for the rest of the session.
What you pick with the shortcuts (on, off, a mode) is remembered for the whole show, in every episode."""
import os
import time

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from .console import log as _log
from .paths import HERE

DIR = os.path.join(HERE, "shaders", "anime4k")
_PRESETS = {     # Anime4K's GLSL_Windows_High-end / Low-end input.conf, Ctrl+1/2/3
    ("A", "High"): "Clamp_Highlights Restore_CNN_VL Upscale_CNN_x2_VL AutoDownscalePre_x2 AutoDownscalePre_x4 Upscale_CNN_x2_M",
    ("B", "High"): "Clamp_Highlights Restore_CNN_Soft_VL Upscale_CNN_x2_VL AutoDownscalePre_x2 AutoDownscalePre_x4 Upscale_CNN_x2_M",
    ("C", "High"): "Clamp_Highlights Upscale_Denoise_CNN_x2_VL AutoDownscalePre_x2 AutoDownscalePre_x4 Upscale_CNN_x2_M",
    ("A", "Fast"): "Clamp_Highlights Restore_CNN_M Upscale_CNN_x2_M AutoDownscalePre_x2 AutoDownscalePre_x4 Upscale_CNN_x2_S",
    ("B", "Fast"): "Clamp_Highlights Restore_CNN_Soft_M Upscale_CNN_x2_M AutoDownscalePre_x2 AutoDownscalePre_x4 Upscale_CNN_x2_S",
    ("C", "Fast"): "Clamp_Highlights Upscale_Denoise_CNN_x2_M AutoDownscalePre_x2 AutoDownscalePre_x4 Upscale_CNN_x2_S",
    # Ctrl+4/5/6: a second restore pass, for blurrier or noisier sources
    ("A+A", "High"): "Clamp_Highlights Restore_CNN_VL Upscale_CNN_x2_VL Restore_CNN_M AutoDownscalePre_x2 AutoDownscalePre_x4 Upscale_CNN_x2_M",
    ("B+B", "High"): "Clamp_Highlights Restore_CNN_Soft_VL Upscale_CNN_x2_VL AutoDownscalePre_x2 AutoDownscalePre_x4 Restore_CNN_Soft_M Upscale_CNN_x2_M",
    ("C+A", "High"): "Clamp_Highlights Upscale_Denoise_CNN_x2_VL AutoDownscalePre_x2 AutoDownscalePre_x4 Restore_CNN_M Upscale_CNN_x2_M",
    ("A+A", "Fast"): "Clamp_Highlights Restore_CNN_M Upscale_CNN_x2_M Restore_CNN_S AutoDownscalePre_x2 AutoDownscalePre_x4 Upscale_CNN_x2_S",
    ("B+B", "Fast"): "Clamp_Highlights Restore_CNN_Soft_M Upscale_CNN_x2_M AutoDownscalePre_x2 AutoDownscalePre_x4 Restore_CNN_Soft_S Upscale_CNN_x2_S",
    ("C+A", "Fast"): "Clamp_Highlights Upscale_Denoise_CNN_x2_M AutoDownscalePre_x2 AutoDownscalePre_x4 Restore_CNN_S Upscale_CNN_x2_S",
}
MODES = ("A", "B", "C", "A+A", "B+B", "C+A")
CYCLE = ("Automatic",) + MODES
QUALITY = ("High", "Fast")
DROPS = 12           # dropped frames within WINDOW seconds = too slow
WINDOW = 10.0
SETTLE = 5.0         # seconds ignored after the shaders change, a seek, a pause or a new file


def shaders(mode, quality):
    return [os.path.join(DIR, f"Anime4K_{n}.glsl") for n in _PRESETS[(mode, quality)].split()]


def mode_for(height):
    return "A" if height >= 900 else "B" if height >= 600 else "C"


class Anime4K(QObject):
    changed = Signal()
    message = Signal(str)          # "switched to Fast…", shown like the volume message

    def __init__(self, settings, is_anime, parent=None):
        super().__init__(parent)
        self._st, self._isAnime = settings, is_anime
        self._p = None
        self._on = None                 # (mode, quality) in use, or None
        self._why = "off"
        self._paused = set()            # shows switched off this session because the PC was too slow
        self._slow = 0                  # 0: as set, 1: High was too slow (Fast), 2: off for this session
        self._drops, self._calm, self._last = [], 0.0, None
        self._animeOf = {}
        self._t = QTimer(self, interval=1000)
        self._t.timeout.connect(self.update)
        settings.valueChanged.connect(self._onSetting)

    def _onSetting(self, key, value):
        if key in ("a4k", "a4kQ", "a4kMode"):
            if key == "a4k":
                self._slow = min(self._slow, 1)
            self.update()

    def attach(self, player):
        self._p = player
        self._t.start()

    def close(self):
        # Stop property reads before main tears down the attached mpv item.
        self._t.stop()
        self._p = None
        self._on = None
        self._why = "off"

    def _g(self, name):
        try:
            return self._p.mpv._get_property(name)
        except Exception:
            return None

    # ------------------------------------------------------------ deciding
    def _anime(self, path):
        if path not in self._animeOf:
            try:
                self._animeOf[path] = bool(self._isAnime(path))
            except Exception:
                self._animeOf[path] = False
        return self._animeOf[path]

    # ------------------------------------------------------------ remembered per show
    @staticmethod
    def _who(path):
        """The show a file belongs to (every episode shares the choice), or the file itself for a film."""
        from .player import show_key
        try:
            return show_key(path) or path
        except Exception:
            return path

    def _mem(self, path):
        return dict((self._st.get("a4kShows") or {}).get(self._who(path)) or {})

    def _remember(self, path, **kw):
        shows = dict(self._st.get("a4kShows") or {})
        who = self._who(path)
        entry = {**(shows.get(who) or {}), **kw}
        entry = {k: v for k, v in entry.items() if v is not None}
        if entry:
            shows[who] = entry
        else:
            shows.pop(who, None)
        self._st.setKeep("a4kShows", shows)

    def _want(self):
        """(mode, quality) or None, and the reason shown in the debug console."""
        p = self._p
        if p is None or self._g("idle-active"):
            return None, "nothing playing"
        path, vp = self._g("path") or "", self._g("video-params") or {}
        w, h = vp.get("w") or 0, vp.get("h") or 0
        if not w or self._g("current-tracks/video/image"):
            return None, "no video"
        mem = self._mem(path)
        forced = mem.get("on")
        if forced and self._who(path) in self._paused:
            return None, "off · too slow for this PC (until GoodMPV restarts)"
        setting = str(self._st.get("a4k") or "Off")
        if forced is False:
            return None, "off for this show (turned off with the shortcut)"
        if forced is None:
            if setting == "Off":
                return None, "off in Settings"
            if setting == "Anime only" and not self._anime(path):
                return None, "off · not anime"
            osd = self._g("osd-dimensions") or {}
            ow = (osd.get("w") or 0) - (osd.get("ml") or 0) - (osd.get("mr") or 0)
            oh = (osd.get("h") or 0) - (osd.get("mt") or 0) - (osd.get("mb") or 0)
            if ow and oh and w >= ow * 0.97 and h >= oh * 0.97:
                return None, f"off · the video ({w}×{h}) already fills the window"
            if self._slow >= 2:
                return None, "off · too slow for this PC (until GoodMPV restarts)"
        q = str(self._st.get("a4kQ") or "High")
        if self._slow >= 1 and q == "High":
            q = "Fast"
        if forced and self._slow >= 2:
            q = "Fast"
        mode = mem.get("mode") or str(self._st.get("a4kMode") or "Automatic")
        return (mode if mode in MODES else mode_for(h), q), ""

    @Slot()
    def update(self):
        want, why = self._want()
        if want != self._on:
            try:
                self._p.mpv["glsl-shaders"] = shaders(*want) if want else []
            except Exception as e:
                _log("anime4k", f"Couldn't set the shaders: {e}", "error")
                return
            self._on = want
            self._drops, self._calm = [], time.monotonic() + SETTLE
            _log("anime4k", f"On: mode {want[0]} ({want[1]})" if want else f"Off: {why}")
        self._why = why
        if want:
            self._watch()
        self.changed.emit()

    def _watch(self):
        """Dropped frames while the shaders run: too slow for this PC → a lighter preset, then off."""
        now = time.monotonic()
        n, state = self._g("frame-drop-count") or 0, (self._g("path"), self._g("pause"), self._g("seeking"))
        if state != self._last or self._g("pause") or self._g("seeking") or self._g("paused-for-cache"):
            self._last, self._calm, self._drops = state, now + SETTLE, []
        self._base = n if now < self._calm or not hasattr(self, "_base") else self._base
        if now < self._calm:
            return
        self._drops = [(t, c) for t, c in self._drops if now - t <= WINDOW] + [(now, n)]
        if self._drops[-1][1] - self._drops[0][1] < DROPS:
            return
        if self._on[1] == "High":
            self._slow = 1
            self.message.emit("Anime upscaling: High was too slow here, using Fast")
        else:
            self._slow = 2
            self._paused.add(self._who(self._g("path") or ""))
            self.message.emit("Anime upscaling off: too slow for this PC")
        _log("anime4k", f"{self._drops[-1][1] - self._drops[0][1]} frames dropped in {WINDOW:.0f} s with {self._on[1]}", "warn")
        self.update()

    # ------------------------------------------------------------ for the interface
    @Slot(result=str)
    def toggle(self):
        """The shortcut: on/off for this file, whatever the setting says. Returns the message to show."""
        if self._p is None or self._g("idle-active"):
            return ""
        path = self._g("path") or ""
        on = self._on is None
        self._remember(path, on=on)
        if on:
            self._again(path)
        self.update()
        if self._on:
            return f"Anime upscaling on · mode {self._on[0]} · {self._on[1]}"
        return "Anime upscaling off" if not on else "Anime upscaling: " + self._why

    def _again(self, path):
        """Asked for by hand after it was too slow: try Fast again."""
        self._paused.discard(self._who(path))
        if self._slow >= 2:
            self._slow = 1

    @Slot(str, result=str)
    def setMode(self, mode):
        """A mode's own shortcut: that mode on this file; pressed again while it's showing, upscaling goes off."""
        if self._p is None or self._g("idle-active") or mode not in MODES:
            return ""
        path = self._g("path") or ""
        if self._on and self._on[0] == mode:
            self._remember(path, on=False)
            self.update()
            return "Anime upscaling off"
        self._remember(path, on=True, mode=mode)
        self._again(path)
        self.update()
        return f"Anime upscaling · mode {self._on[0]} · {self._on[1]}" if self._on else "Anime upscaling: " + self._why

    @Slot(result=str)
    def nextMode(self):
        """The mode shortcut: the next of Automatic, A, B, C, A+A, B+B, C+A for this file (and on, if it was off)."""
        if self._p is None or self._g("idle-active"):
            return ""
        path = self._g("path") or ""
        cur = self._mem(path).get("mode") or str(self._st.get("a4kMode") or "Automatic")
        nxt = CYCLE[(CYCLE.index(cur) + 1) % len(CYCLE)] if cur in CYCLE else "Automatic"
        self._remember(path, on=True, mode=None if nxt == "Automatic" else nxt)
        self._again(path)
        self.update()
        if not self._on:
            return "Anime upscaling: " + self._why
        return f"Anime upscaling · mode {self._on[0]}" + (" (automatic)" if nxt == "Automatic" else "") + f" · {self._on[1]}"

    def _status(self):
        if self._on:
            return f"on · mode {self._on[0]} · {self._on[1]}"
        return self._why

    status = Property(str, _status, notify=changed)
    active = Property(bool, lambda self: self._on is not None, notify=changed)
