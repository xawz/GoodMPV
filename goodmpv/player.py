"""GoodMPV player: mpv draws the video itself, like mpv.net.

mpv renders with its own gpu-next renderer (Vulkan / Direct3D 11) into a native
window (the host, see host.py). The GoodMPV interface is a separate see-through
window on top, so the video never goes through Qt: full mpv quality, display-sync
smoothness, and Windows' normal fullscreen (no black flash). All mpv state the
UI needs is mirrored into Qt properties; mpv callbacks arrive on mpv's own
threads and are funnelled to the GUI thread through a queued signal.
"""
from __future__ import annotations

import ctypes
import math
import os
import re
import time

from PySide6.QtCore import Property, QObject, QTimer, QUrl, Qt, Signal, Slot

from . import console as _console
from .console import log as _log
import mpv

HOST = None          # the native window mpv draws into (set by main.py before the UI loads)


# ---------------------------------------------------------------- item
_PROBE = bool(os.environ.get("GOODMPV_SELFTEST"))
_GROUP = {"time-pos": "time", "demuxer-cache-time": "time",
          "track-list": "tracks", "aid": "tracks", "sid": "tracks",
          "chapter-list": "chapters",
          "audio-device": "devices", "audio-device-list": "devices"}
VIDEO_EXT = {".mkv", ".mp4", ".avi", ".mov", ".webm", ".m4v", ".ts", ".m2ts", ".wmv", ".flv", ".mpg", ".mpeg", ".ogv", ".vob"}
_OBSERVED = ["eof-reached", "sub-scale", "volume-max", "time-pos", "duration", "pause", "volume", "mute", "media-title", "filename",
             "track-list", "chapter-list", "aid", "sid", "audio-device", "audio-device-list",
             "demuxer-cache-time", "idle-active", "video-zoom", "playlist-pos", "playlist-count",
             "sub-delay", "audio-delay", "sub-scale", "path", "video-params", "seeking", "paused-for-cache", "osd-dimensions"]

# The subtitle Look settings own these options, including the old mpv aliases.
# Advanced options still control unrelated decoding, track choice and timing.
_SUB_LOOK_OPTIONS = frozenset({
    "sub-ass-override", "secondary-sub-ass-override", "sub-ass", "ass", "no-ass", "no-sub-ass",
    "sub-ass-styles", "sub-ass-style-overrides", "sub-ass-force-style",
    "embeddedfonts", "no-embeddedfonts", "sub-shaper", "sub-ass-shaper",
    "sub-vsfilter-bidi-compat", "no-sub-vsfilter-bidi-compat", "sub-font-provider",
    "sub-font", "sub-font-size", "sub-scale", "sub-color", "sub-outline-size",
    "sub-border-size", "sub-shadow-offset", "sub-pos", "sub-margin-y",
    "sub-margin-y-offset", "sub-align-y",
})


class MpvItem(QObject):
    _propChanged = Signal(str, object)
    _fileLoaded = Signal(object)
    _fileEnded = Signal(object, int)
    fileStateChanged = Signal()
    loadFailed = Signal(str)    # exact local request, not logged
    _transitionDecoded = Signal(str, object, object, int, int)
    transitionFrameReady = Signal(str, bool, int, int)
    outputPixelsChanged = Signal()

    # Separate notify signals, so the clock ticking (every frame) only refreshes the clock,
    # not the track lists, chapter marks and menus.
    changed = Signal()          # general state: pause, volume, title, ...
    timeChanged = Signal()      # time-pos, cache
    tracksChanged = Signal()
    chaptersChanged = Signal()
    devicesChanged = Signal()
    videoSizeChanged = Signal()  # effective display dimensions, not pause/volume/other state
    videoFitRequested = Signal(int, int)  # new media, even if its dimensions match the last file
    finished = Signal()         # last file ended (for "Close the player")
    message = Signal(str)       # on-screen message from Python (subtitles found, room events...)
    settingsChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._v = {k: None for k in _OBSERVED}
        self._cache = {}
        # Watch together installs these optional callbacks; ordinary playback stays unchanged.
        self.syncToggle = None
        self.syncDisrupt = None
        self.syncSeek = None
        self.mpv = mpv.MPV(
            **({"wid": str(int(HOST.videoTargetHwnd() if hasattr(HOST, "videoTargetHwnd") else HOST.winId()))} if HOST is not None else {}),
            vo="gpu-next",
            hwdec="auto-safe",
            force_window="no",                    # mpv's video renderer exists only while something plays (see _keepRenderer)
            cursor_autohide="no",                 # the interface window handles the cursor
            input_cursor="no",
            keep_open="yes",
            osc="no",
            input_default_bindings="no",
            input_vo_keyboard="no",
            osd_level=0,
            idle="yes",
            screenshot_directory="~~desktop/",
            ytdl="no",
            log_handler=_console.mpv_log_handler, loglevel="info",   # mpv's own messages go to the ` console
            **({"log_file": os.environ["GOODMPV_LOG"]} if os.environ.get("GOODMPV_LOG") else {}),
        )
        self._propChanged.connect(self._applyProp, Qt.QueuedConnection)
        self._ready = True
        self._pending = []
        self._alive = True
        self._settings = None
        self._extra = {}
        self._loadedPath = ""
        self._pendingSelection = None
        # Fresh idle notifications have no previous media generation to
        # validate. Avoid any native command/getter until an actual request.
        self._hadMediaRequest = False
        self._eventEntryId = 0
        self._loadedEntryId = 0
        self._transitionWanted = None
        self._transitionInFlight = None
        self._transitionDecoded.connect(self._finishTransitionCapture, Qt.QueuedConnection)
        self._fileLoaded.connect(self._fitLoadedVideo, Qt.QueuedConnection)
        self._fileEnded.connect(self._selectionEnded, Qt.QueuedConnection)
        self.mpv.event_callback("start-file")(self._onStartFile)
        self.mpv.event_callback("file-loaded")(self._onFileLoaded)
        self.mpv.event_callback("end-file")(self._onEndFile)
        self._volSave = QTimer(self)
        self._volSave.setSingleShot(True)
        self._volSave.setInterval(800)
        self._volSave.timeout.connect(self._saveVolume)
        for name in _OBSERVED:
            self.mpv.observe_property(name, self._observer)
        self.mpv.command("change-list", "watch-later-options", "remove", "speed")   # a video never reopens fast or slow

    # ---------------------------------------------------------- settings
    def _getSettings(self):
        return self._settings

    def _setSettings(self, st):
        if st is self._settings:
            return
        self._settings = st
        from .settings import extra_options, mpv_options
        self.mpv["watch-later-directory"] = os.path.join(st.folder, "resume")
        try:                                       # filters (Anime4K) are prepared once, then reused: no stutter next time
            os.makedirs(os.path.join(st.folder, "cache", "shaders"), exist_ok=True)
            self.mpv["gpu-shader-cache-dir"] = os.path.join(st.folder, "cache", "shaders")
        except Exception:
            pass
        _dropSavedSpeeds(os.path.join(st.folder, "resume"))
        self._lastOpts = mpv_options(st._v)
        for k, v in self._lastOpts.items():
            self._setOpt(k, v)
        self._applyExtra(st.get("extra"))
        self._applyLog(st.get("log"))
        start = st.get("lastVolume") if st.get("remVol") else st.get("vol")
        self.mpv.volume = float(start)
        st.valueChanged.connect(self._onSetting)
        self.settingsChanged.emit()

    settings = Property(QObject, _getSettings, _setSettings, notify=settingsChanged)

    # -------- subtitles move up while the control bar is showing
    _subBase = 100
    _subLift = 0.0
    subLiftChanged = Signal()

    def _getSubLift(self): return self._subLift

    def _setSubLift(self, v):
        v = max(0.0, min(0.5, float(v)))
        if abs(v - self._subLift) < 1e-4:
            return
        self._subLift = v
        self._applySubPos()
        self.subLiftChanged.emit()

    subLift = Property(float, _getSubLift, _setSubLift, notify=subLiftChanged)

    def _applySubPos(self):
        try:
            self.mpv["sub-pos"] = max(0, int(round(self._subBase - self._subLift * 100)))
        except Exception as e:
            print("GoodMPV: sub-pos", e)

    def _setOpt(self, name, value):
        if name == "sub-pos":
            self._subBase = int(value)
            self._applySubPos()
            return
        try:
            self.mpv[name] = value
        except Exception as e:  # a bad value must never take the player down
            print(f"GoodMPV: could not set {name}={value!r}: {e}")

    @Slot(str, "QVariant")
    def _onSetting(self, key, value):
        from .settings import mpv_options
        st = self._settings
        if key in ("extra",):
            self._applyExtra(value)
        elif key == "log":
            self._applyLog(value)
        elif key == "vol" and not st.get("remVol"):
            self.mpv.volume = float(value)
        elif key in ("audAnime", "audOther", "subLang", "audRemember", "subRemember", "perShow"):
            if key != "perShow":
                self._applyLangsNow()
            if key == "subLang":
                self._cache.pop("sub", None)
                self.tracksChanged.emit()
        else:
            new = mpv_options(st._v)
            old = getattr(self, "_lastOpts", {})
            for k, v in new.items():
                if old.get(k) != v:
                    self._setOpt(k, v)
            self._lastOpts = new
            if key == "forceSubStyle":
                _log("player", "Subtitle style: " + ("GoodMPV Look (forced)." if value else "original when provided; GoodMPV Look for plain text."))
            return
        self._lastOpts = mpv_options(st._v)

    def _applyExtra(self, text):
        from .settings import extra_options
        parsed = extra_options(text)
        # libmpv also accepts these property prefixes as aliases for options.
        blocked = {k for k in parsed if (k.split("/", 1)[1] if k.startswith(("options/", "file-local-options/")) else k)
                   in _SUB_LOOK_OPTIONS}
        if blocked and not getattr(self, "_subLookExtraBlocked", False):
            _log("player", "Subtitle appearance follows the selected style mode; conflicting advanced style options ignored.", "warn")
        self._subLookExtraBlocked = bool(blocked)
        new = {k: v for k, v in parsed.items() if k not in blocked}
        for k, v in new.items():
            if self._extra.get(k) != v:
                self._setOpt(k, v)
        self._extra = new

    def _applyLog(self, on):
        self._setOpt("log-file", os.path.join(self._settings.folder, "goodmpv.log") if on else "")

    def _applyLangsNow(self):
        """Language setting changed while playing: pick tracks again for the current file."""
        if self._idle() or self._settings is None:
            return
        from .settings import track_langs
        opts = track_langs(self._settings._v, self._g("path", "") or "", self.showKey())
        self._pickTracks(opts)

    def _fixAudioLang(self):
        """Once per file: mpv picks audio by language tag only. When it didn't land on the wanted
        language but a track is that language by its name or title ('Japanese', 'JPN', 'ja-JP',
        or no tag at all), switch to it."""
        if self._settings is None:
            return
        try:
            from .settings import track_langs
            opts = track_langs(self._settings._v, self._g("path", "") or "", self.showKey())
            want = [_lang_name(c) for c in opts.get("alang", "").split(",") if c]
            if not want:
                return
            tracks = self._g("track-list", []) or []
            cur = next((t for t in tracks if t.get("type") == "audio" and t.get("selected")), None)
            if cur is not None and track_lang(cur) in want:
                return
            for n in want:
                for t in tracks:
                    if t.get("type") == "audio" and track_lang(t) == n:
                        self.mpv.aid = t["id"]
                        return
        except Exception:
            pass

    def _pickTracks(self, opts):
        tracks = self._g("track-list", []) or []
        def first(kind, langs):
            want = []
            for c in langs.split(","):
                n = _lang_name(c) if c else ""
                if n and n not in want:
                    want.append(n)
            for n in want:                       # by language name, so ja / jpn / ja-JP / "Japanese" title all count
                for t in tracks:
                    if t.get("type") == kind and track_lang(t) == n:
                        return t["id"]
            return None
        a = first("audio", opts.get("alang", ""))
        if a:
            self.mpv.aid = a
        if opts.get("sid") == "no":
            self.mpv.sid = "no"
        else:
            sid = first("sub", opts.get("slang", ""))
            if sid:
                self.mpv.sid = sid

    @Slot()
    def _saveVolume(self):
        if self._settings is not None:
            self._settings.set("lastVolume", round(self._volume()))

    def showKey(self):
        return show_key(self._g("path", "") or "")

    def _observer(self, name, value):
        if self._alive:
            try:
                self._propChanged.emit(name, value)
            except RuntimeError:  # item already destroyed during shutdown
                self._alive = False

    @staticmethod
    def _mediaKey(path):
        value = str(path or "")
        if not value or "://" in value:
            return value
        return os.path.normcase(os.path.abspath(value))

    def _onStartFile(self, event):
        # Event callbacks share mpv's ordered event thread. Carry the entry
        # identity with file-loaded; a delayed callback cannot certify a
        # different explicit load which happens to be playing by then.
        try:
            self._eventEntryId = int(event.data.playlist_entry_id)
        except Exception:
            self._eventEntryId = 0

    def _onFileLoaded(self, _event):
        if self._alive:
            try:
                self._fileLoaded.emit(self._eventEntryId)
            except RuntimeError:
                self._alive = False

    def _onEndFile(self, event):
        if self._alive:
            try:
                self._fileEnded.emit(int(event.data.playlist_entry_id), int(event.data.reason))
            except (AttributeError, RuntimeError, TypeError, ValueError):
                pass

    def _entryId(self):
        try:
            playlist = self.mpv._get_property("playlist") or []
            index = int(self.mpv._get_property("playlist-pos"))
            return int(playlist[index]["id"]) if 0 <= index < len(playlist) else 0
        except Exception:
            return 0

    def _finishSelection(self, selected):
        # The selected file was loaded in isolation. Only now add its queue,
        # and move earlier items before the currently playing entry without
        # seeking/restarting it. A broken selected file cannot auto-play a
        # different episode while waiting for the real file-loaded event.
        files, start = selected["files"], selected["start"]
        for i, f in enumerate(files):
            if i == start:
                continue
            try:
                self.mpv.command("loadfile", f, "append", "-1", self._fileOpts(f))
                if i < start:
                    self.mpv.command("playlist-move", str(i + 1), str(i))
            except Exception:
                _log("player", "Selected media opened, but its playlist could not be completed")
                break

    @Slot(object)
    def _fitLoadedVideo(self, entry):
        # The queued callback must still be about the native current entry,
        # including rapid A -> B -> A with different playlist entry ids.
        if not self._alive or not entry or self._entryId() != entry:
            return
        try:
            path = str(self.mpv._get_property("path") or "")
            if not path or self.mpv._get_property("idle-active"):
                return
        except Exception:
            return
        try:
            w, h = self._displaySize(self.mpv._get_property("video-params"))
        except Exception:
            w, h = 0, 0
        selected = self._pendingSelection
        if selected is not None:
            if selected["entry"] != entry or self._mediaKey(path) != self._mediaKey(selected["path"]):
                return
            self._finishSelection(selected)
            self._pendingSelection = None
            if self._entryId() != entry:
                self.fileStateChanged.emit()
                return
        self._hadMediaRequest = True
        self._loadedEntryId = entry
        self._loadedPath = path
        self.fileStateChanged.emit()
        if w > 0 and h > 0:
            self.videoFitRequested.emit(w, h)

    @Slot(object, int)
    def _selectionEnded(self, entry, reason):
        pending = self._pendingSelection
        if pending is None or pending["entry"] != entry:
            return
        # ERROR (or an unexpected end before file-loaded) for this exact
        # selected entry. Replacement/stop from a newer request is fenced.
        if reason in (0, 4):
            self._pendingSelection = None
            self._loadedPath = ""
            self.fileStateChanged.emit()
            self.loadFailed.emit(pending["path"])
            self.message.emit("Couldn't open the selected video")
            self._releaseRendererIfIdle()

    loadingPath = Property(str, lambda self: self._pendingSelection["path"] if self._pendingSelection else "",
                           notify=fileStateChanged)
    loadedPath = Property(str, lambda self: self._loadedPath, notify=fileStateChanged)

    def _outputPixels(self):
        d = self._g("osd-dimensions", {}) or {}
        try:
            return [max(0,int(d.get("w",0))), max(0,int(d.get("h",0)))]
        except (AttributeError, TypeError, ValueError):
            return [0,0]

    outputPixels = Property("QVariantList", _outputPixels, notify=outputPixelsChanged)

    def _captureIdentity(self, entry, path):
        return (self._alive and bool(entry) and self._loadedEntryId == entry
                and self._eventEntryId == entry and self._pendingSelection is None
                and bool(self._loadedPath) and self._mediaKey(self._loadedPath) == self._mediaKey(path))

    @Slot(str, str, bool)
    def requestTransitionFrame(self, token, path, endpoint):
        """One nonblocking own-decoder screenshot; never a desktop capture."""
        entry = self._loadedEntryId
        if not self._captureIdentity(entry, path):
            self.transitionFrameReady.emit(token, False, 0, 0)
            return
        mode = "window" if endpoint or abs(self._zoom()) > .001 else "subtitles"
        self._transitionWanted = (token, entry, path, mode)
        self._startTransitionCapture()

    def _startTransitionCapture(self):
        if self._transitionInFlight is not None or self._transitionWanted is None:
            return
        req = self._transitionWanted
        token, entry, path, mode = req
        if not self._captureIdentity(entry, path):
            self._transitionWanted = None
            self.transitionFrameReady.emit(token, False, 0, 0)
            return
        self._transitionInFlight = req

        def completed(error, result):
            # python-mpv's callback is in its event thread. Copy/decode the
            # bounded frame there, then post the actual image to Qt. Never
            # perform a blocking mpv property getter from that callback.
            image = None; w = h = 0
            if not error and self._eventEntryId == entry and self._alive:
                try:
                    from .transition_frame import decode_window_frame
                    image, w, h = decode_window_frame(result)
                except Exception:
                    pass
            try:
                self._transitionDecoded.emit(token, entry, image, w, h)
            except RuntimeError:
                pass
        try:
            self.mpv.command_async("screenshot-raw", mode, callback=completed)
        except Exception:
            self._finishTransitionCapture(token, entry, None, 0, 0)

    @Slot(str, object, object, int, int)
    def _finishTransitionCapture(self, token, entry, image, w, h):
        from .transition_frame import store_frame
        active = self._transitionInFlight
        if active is None or active[0] != token or active[1] != entry:
            return
        self._transitionInFlight = None
        if self._transitionWanted == active:
            self._transitionWanted = None
            ok = self._captureIdentity(entry, active[2]) and image is not None and store_frame(token, image)
            self.transitionFrameReady.emit(token, bool(ok), w if ok else 0, h if ok else 0)
        # A rapid reversal queues only the latest request. One native capture
        # can be in flight, never a second simultaneous GPU readback.
        self._startTransitionCapture()

    @Slot(str)
    def releaseTransitionFrame(self, token):
        from .transition_frame import clear_frame
        if self._transitionWanted is not None and self._transitionWanted[0] == token:
            self._transitionWanted = None
        clear_frame(token)

    @Slot(str, result=bool)
    def localPathAvailable(self, path):
        # Library selections are local files. Do not replace an active
        # player with a known missing file.
        return bool(path and os.path.isfile(path))

    @staticmethod
    def _inputPath(value):
        # QML drag/drop and FileDialog may supply QUrl objects instead of
        # already serialized strings. Normalize both the selection and load.
        if isinstance(value, QUrl):
            return value.toLocalFile() if value.isLocalFile() else value.toString()
        path = str(value)
        return QUrl(path).toLocalFile() if path.startswith("file:") else path

    @Slot(list, result=str)
    def externalFirstPath(self, paths):
        return self._inputPath(paths[0]) if paths else ""

    @Slot(result="QVariantMap")
    def progressSnapshot(self):
        """One authoritative path/entry/clock snapshot at explicit boundaries."""
        if self._pendingSelection is not None or not self._loadedPath:
            return {}
        try:
            entry = self._entryId()
            path = str(self.mpv._get_property("path") or "")
            if not entry or self.mpv._get_property("idle-active") or self._mediaKey(path) != self._mediaKey(self._loadedPath):
                return {}
            pos, dur = float(self.mpv._get_property("time-pos")), float(self.mpv._get_property("duration"))
            if (not math.isfinite(pos) or not math.isfinite(dur) or pos < 0 or dur <= 0
                    or self._entryId() != entry or self._mediaKey(self.mpv._get_property("path")) != self._mediaKey(path)):
                return {}
            return {"path": path, "position": pos, "duration": dur}
        except Exception:
            return {}

    def _load(self, files, start=0):
        if not self._ready:
            self._pending = list(files)
            self._pendingStart = start
            return True
        files = [f for f in files if f]
        if not files:
            return False
        start = max(0, min(start, len(files) - 1))
        if len(files) == 1 and os.path.isfile(files[0]):
            # one file: queue the whole folder so next/previous and auto-next work
            folder, name = os.path.split(os.path.abspath(files[0]))
            try:
                sib = [n for n in os.listdir(folder) if os.path.splitext(n)[1].lower() in VIDEO_EXT]
            except OSError:
                sib = []
            sib.sort(key=_natural)
            if name in sib:
                files = [os.path.join(folder, n) for n in sib]
                start = sib.index(name)
        target = files[start]
        self._syncDisruption()
        if self._settings is not None and self._settings.get("resume") and self.progressSnapshot():
            self.mpv.command("write-watch-later-config")
        self._hadMediaRequest = True
        self._keepRenderer(True)
        pending = {"path": target, "files": files, "start": start, "entry": 0}
        self._pendingSelection = pending
        self.fileStateChanged.emit()
        try:
            # Replacing with the exact selected item prevents mpv's idle
            # append behavior from playing the first, unselected episode.
            self.mpv.command("loadfile", target, "replace", "-1", self._fileOpts(target))
            playlist = self.mpv._get_property("playlist") or []
            pending["entry"] = int(playlist[0]["id"])
            self.mpv.pause = False
            return True
        except Exception:
            if self._pendingSelection is pending:
                self._pendingSelection = None
                self.fileStateChanged.emit()
                self.loadFailed.emit(target)
                self.message.emit("Couldn't open the selected video")
            self._releaseRendererIfIdle()
            return False

    def _releaseRendererIfIdle(self):
        # No extra idle notification is guaranteed when a pending first
        # load is canceled before mpv ever left idle.
        try:
            if self._pendingSelection is None and self.mpv._get_property("idle-active"):
                self._keepRenderer(False)
        except Exception:
            pass

    def _keepRenderer(self, on):
        """Keep mpv's video renderer only while playing. Back in the library it closes, which hands
        back the graphics memory it built for the last video (1.5 GB+ after a 4K film)."""
        try:
            self.mpv["force-window"] = "yes" if on else "no"
        except Exception:
            pass

    def _fileOpts(self, path):
        if self._settings is None:
            return ""
        from .settings import track_langs
        opts = track_langs(self._settings._v, path, show_key(path))
        # Arabic subtitles saved in the old Windows Arabic encoding show as "ÃÊáÇ" gibberish unless
        # mpv is told; UTF-8 files are still read as UTF-8 with this set.
        try:
            from . import subtext
            found = [subtext.check(f) for f in subtext.beside(path)]   # every file: also repairs damaged ones
            if "cp1256" in found:
                opts["sub-codepage"] = "cp1256"
        except Exception as e:
            print("GoodMPV: subtitle encoding check failed:", e)
        # %n% quoting lets a value contain commas (alang=jpn,ja)
        return ",".join(f"{k}=%{len(str(v).encode())}%{v}" for k, v in opts.items())

    # -------- mpv -> Qt
    @Slot(str, object)
    def _applyProp(self, name, value):
        prev = self._v.get(name)
        if prev == value and name != "eof-reached":
            return
        # On a newly created idle core force-window is already "no".
        # There cannot be a stale earlier media generation, and a needless
        # synchronous native property query/renderer command can stall the
        # GUI during Windows renderer/window initialization. Publish only
        # the observed initial idle state. Once ANY real request begins,
        # preserve all existing authoritative stale-idle/EOF safeguards,
        # including after a failed or canceled first load.
        fresh_idle = (not self._hadMediaRequest and self._pendingSelection is None
                      and not self._loadedPath)
        if fresh_idle and value:
            if name == "idle-active":
                self._v[name] = value
                self.changed.emit()
                return
            if name == "eof-reached":
                return
        # A delayed old idle notification must not turn off the renderer
        # under a new explicit load.
        if name == "idle-active" and value:
            try:
                if not self.mpv._get_property("idle-active"):
                    return
            except Exception:
                pass
        if name == "eof-reached" and value:
            if self._pendingSelection is not None:
                return
            try:
                if not self.mpv._get_property("eof-reached"):
                    return
            except Exception:
                pass
        self._v[name] = value
        if name == "osd-dimensions":
            self.outputPixelsChanged.emit()
            return
        if name == "video-params" and self._displaySize(prev) != self._displaySize(value):
            self.videoSizeChanged.emit()
        if name in ("seeking", "paused-for-cache"):
            return                       # the room samples these; no need to redraw the interface
        if name in _LOGGED:
            try:
                self._logProp(name, value, prev)
            except Exception:
                pass
        group = _GROUP.get(name)
        if group == "time":
            self.timeChanged.emit()
            return
        if group == "tracks":
            self._cache.pop("audio", None); self._cache.pop("sub", None)
            if name == "track-list" and value and self._v.get("path") != getattr(self, "_langChecked", None):
                self._langChecked = self._v.get("path")
                self._fixAudioLang()
            self.tracksChanged.emit()
            return
        if group == "chapters" or name == "duration":
            self._cache.pop("chapters", None)
            self.chaptersChanged.emit()
            if name != "duration":
                return
        if group == "devices":
            self._cache.pop("devices", None)
            self.devicesChanged.emit()
            return
        if name == "volume" and value is not None and prev is not None and self._settings is not None:
            self._volSave.start()
        if name == "idle-active" and value and self._pendingSelection is None:
            self._keepRenderer(False)
            if self._loadedPath:
                self._loadedPath = ""
                self.fileStateChanged.emit()
        if name == "eof-reached" and value and not prev and self._pendingSelection is None:
            last = int(self._g("playlist-pos", 0)) >= int(self._g("playlist-count", 1)) - 1
            if last and self._settings is not None and self._settings.get("endAction") == "Close the player" \
                    and self._settings.get("loop") == "Off":
                self.finished.emit()
        self.changed.emit()

    def _g(self, k, default=None):
        v = self._v.get(k)
        return default if v is None else v

    # -------- properties for QML
    def _position(self): return float(self._g("time-pos", 0.0))
    def _duration(self): return float(self._g("duration", 0.0))
    def _cacheTime(self): return float(self._g("demuxer-cache-time", 0.0))
    def _paused(self): return bool(self._g("pause", False))
    def _volume(self): return float(self._g("volume", 100.0))
    def _volumeMax(self): return float(self._g("volume-max", 130.0))
    def _fileName(self): return os.path.basename(str(self._g("path", "") or ""))
    @staticmethod
    def _displaySize(vp):
        if not isinstance(vp, dict):
            return [0, 0]
        try:
            return [max(0, int(vp.get("dw") or vp.get("w") or 0)),
                    max(0, int(vp.get("dh") or vp.get("h") or 0))]
        except (TypeError, ValueError, OverflowError):
            return [0, 0]

    def _videoSize(self):
        return self._displaySize(self._g("video-params", {}))
    def _muted(self): return bool(self._g("mute", False))
    def _title(self): return pretty_title(str(self._g("filename", "") or self._g("media-title", "") or ""))
    def _idle(self): return bool(self._g("idle-active", True))
    def _zoom(self): return float(self._g("video-zoom", 0.0))
    def _subDelay(self): return float(self._g("sub-delay", 0.0))
    def _audioDelay(self): return float(self._g("audio-delay", 0.0))
    def _hasPrev(self): return int(self._g("playlist-pos", 0)) > 0
    def _hasNext(self): return int(self._g("playlist-pos", 0)) < int(self._g("playlist-count", 0)) - 1

    def _tracks(self, kind):
        out = []
        st = self._settings
        mine = {str(st.get("subLang") or ""), "English"} if st is not None else {"English"}
        for t in self._g("track-list", []) or []:
            if t.get("type") != kind:
                continue
            name = _track_name(t)
            extra = []
            if t.get("codec"): extra.append(_CODECS.get(str(t["codec"]).lower(), str(t["codec"]).upper()))
            if t.get("demux-channel-count"): extra.append(_channels(t["demux-channel-count"]))
            if t.get("external"): extra.append("External")
            # subtitles in your language and English come first; the rest wait behind "Other languages"
            own = kind != "sub" or bool(t.get("selected")) or bool(t.get("external")) or track_lang(t) in mine
            out.append({"id": t.get("id"), "name": name, "detail": " · ".join(extra), "selected": bool(t.get("selected")), "mine": own})
        return out

    def _audioTracks(self):
        if "audio" not in self._cache:
            self._cache["audio"] = self._tracks("audio")
        return self._cache["audio"]

    def _subTracks(self):
        if "sub" not in self._cache:
            self._cache["sub"] = self._tracks("sub")
        return self._cache["sub"]

    def _chapters(self):
        if "chapters" not in self._cache:
            d = self._duration() or 1.0
            self._cache["chapters"] = [c.get("time", 0.0) / d for c in (self._g("chapter-list", []) or [])]
        return self._cache["chapters"]

    def _devices(self):
        if "devices" not in self._cache:
            self._cache["devices"] = self._buildDevices()
        return self._cache["devices"]

    @Slot()
    def refreshDevices(self):
        self._cache.pop("devices", None)
        self.devicesChanged.emit()

    def _buildDevices(self):
        cur = self._g("audio-device", "auto")
        out = []
        for dev in self._g("audio-device-list", []) or []:
            name = dev.get("description") or dev.get("name")
            if dev.get("name") == "auto":
                name = "Autoselect device"
            out.append({"name": name, "id": dev.get("name"), "selected": dev.get("name") == cur})
        return out

    position = Property(float, _position, notify=timeChanged)
    duration = Property(float, _duration, notify=changed)
    cacheTime = Property(float, _cacheTime, notify=timeChanged)
    paused = Property(bool, _paused, notify=changed)
    volume = Property(float, _volume, notify=changed)
    volumeMax = Property(float, _volumeMax, notify=changed)
    fileName = Property(str, _fileName, notify=changed)
    videoSize = Property("QVariantList", _videoSize, notify=videoSizeChanged)
    muted = Property(bool, _muted, notify=changed)
    title = Property(str, _title, notify=changed)
    idle = Property(bool, _idle, notify=changed)
    zoom = Property(float, _zoom, notify=changed)
    subDelay = Property(float, _subDelay, notify=changed)
    audioDelay = Property(float, _audioDelay, notify=changed)
    hasPrev = Property(bool, _hasPrev, notify=changed)
    hasNext = Property(bool, _hasNext, notify=changed)
    audioTracks = Property("QVariantList", _audioTracks, notify=tracksChanged)
    subTracks = Property("QVariantList", _subTracks, notify=tracksChanged)
    chapters = Property("QVariantList", _chapters, notify=chaptersChanged)
    audioDevices = Property("QVariantList", _devices, notify=devicesChanged)

    # -------- commands for QML
    @Slot(str)
    def open(self, path):
        if path.startswith("file:"):
            path = QUrl(path).toLocalFile()
        self._load([path])

    @Slot(list)
    def openMany(self, paths):
        files = [self._inputPath(p) for p in paths]
        if files:
            self._load(files)

    @Slot(list, int, result=bool)
    def playList(self, paths, start):
        """Play the exact selected entry, then restore the ordered queue."""
        files = [str(p) for p in paths]
        return self._load(files, max(0, min(start, len(files) - 1))) if files else False

    @Slot(result="QVariantList")
    def playlistPaths(self):
        """The files in the current playlist, in order (for the Forward button)."""
        try:
            return [str(e.get("filename", "")) for e in (self.mpv.playlist or [])]
        except Exception:
            return [self._path()] if self._path() else []

    @Slot()
    def stop(self):
        """Back to the library: remember the position, then unload."""
        self._syncDisruption()
        pending = self._pendingSelection is not None
        if self._settings is not None and self._settings.get("resume") and self.progressSnapshot():
            self.mpv.command("write-watch-later-config")
        self._pendingSelection = None
        if self._loadedPath or pending:
            self._loadedPath = ""
            self.fileStateChanged.emit()
        try:
            native_idle = bool(self.mpv._get_property("idle-active"))
        except Exception:
            native_idle = self._idle()
        if pending or not native_idle:
            self.mpv.command("stop")
        self._releaseRendererIfIdle()

    @Slot()
    def removeCurrent(self):
        """Drop the playing file from the playlist: mpv moves to the next one (or stops), closing the file."""
        if not self._idle():
            self._syncDisruption()
            self.mpv.command("playlist-remove", "current")

    @Slot(bool)
    def setPaused(self, on):
        if not self._idle():
            self.mpv.pause = bool(on)

    def _logProp(self, name, value, prev):
        """Player events for the ` console."""
        if name == "path" and value:
            _log("player", f"Opened {os.path.basename(str(value))}")
        elif name == "media-title" and value:
            _log("player", f"Title: {value}")
        elif name == "pause" and prev is not None and not self._idle():
            _log("player", "Paused" if value else "Playing")
        elif name in ("aid", "sid") and prev is not None:
            kind = "audio" if name == "aid" else "sub"
            t = next((t for t in (self._v.get("track-list") or []) if t.get("type") == kind and t.get("id") == value), None)
            what = _track_name(t) if t else ("off" if value in (False, "no", None) else value)
            _log("player", f"{'Audio' if kind == 'audio' else 'Subtitles'} → {what}")
        elif name == "video-params" and isinstance(value, dict) and value.get("w") and value.get("pixelformat"):
            p = prev if isinstance(prev, dict) else {}
            if (p.get("w"), p.get("h"), p.get("pixelformat")) != (value.get("w"), value.get("h"), value.get("pixelformat")):
                _log("player", f"Video {value.get('w')}×{value.get('h')} · {value.get('pixelformat')} · {value.get('gamma') or ''} {value.get('colormatrix') or ''}".rstrip(" ·"))
        elif name == "eof-reached" and value:
            _log("player", "Reached the end of the file")
        elif name == "idle-active" and value and prev is False:
            _log("player", "Stopped: nothing playing")

    @Slot(float)
    def seekTo(self, seconds):
        if not self._idle():
            _log("player", f"Seek to {_clock(seconds)}")
            self.mpv.command("seek", str(max(0.0, seconds)), "absolute+exact")

    @Slot(str)
    def addSubFile(self, path):
        if not self._idle():
            try:
                from . import subtext
                if subtext.check(path) == "cp1256":
                    self.mpv["sub-codepage"] = "cp1256"
            except Exception:
                pass
            self.mpv.command("sub-add", path, "select")

    @Slot(str)
    def flash(self, msg):
        self.message.emit(msg)

    def _path(self): return str(self._g("path", "") or "")
    path = Property(str, _path, notify=changed)

    # Room start preparation must inspect the current core state, not an older Qt mirror.
    # A paused core is idle by definition; "core-idle" is not a buffering/readiness check.
    def _syncValue(self, name):
        try:
            value = self.mpv._get_property(name)
            if value is not None:
                return value
        except Exception:
            pass
        return self._g(name)

    def syncPaused(self):
        value = self._syncValue("pause")
        return self._paused() if value is None else bool(value)

    def syncPosition(self):
        value = self._syncValue("time-pos")
        try:
            value = float(value)
            if math.isfinite(value):
                return max(0.0, value)
        except (TypeError, ValueError):
            pass
        return self._position()

    def syncPath(self):
        # No fallback to the previous file's queued Qt mirror during a native
        # file switch. Pending synchronization must not seek another item.
        try:
            path = self.mpv._get_property("path")
            return path if isinstance(path, str) and path else None
        except Exception:
            return None

    def syncDuration(self):
        try:
            value = self.mpv._get_property("duration")
            duration = float(value)
            return duration if not isinstance(value, bool) and math.isfinite(duration) and duration > 0 else None
        except Exception:
            return None

    def syncReady(self):
        # Require a current native file identity: a stale mirror must never
        # authorize a countdown for a closed or replaced video.
        if self._idle():
            return False
        try:
            idle = self.mpv._get_property("idle-active")
            path = self.mpv._get_property("path")
            duration = float(self.mpv._get_property("duration"))
            seeking = self.mpv._get_property("seeking")
            buffering = self.mpv._get_property("paused-for-cache")
            # A path change in mpv can precede the queued Qt notification.
            # All readiness properties must be native and valid; an older
            # Qt mirror cannot certify that a decoder seek has completed.
            return (idle is False and bool(path) and str(path) == self._path()
                    and self.mpv._get_property("path") == path
                    and math.isfinite(duration) and duration > 0
                    and seeking is False and buffering is False)
        except Exception:
            return False

    def _syncDisruption(self):
        if self.syncDisrupt is not None:
            self.syncDisrupt()

    def _beforeUserSeek(self):
        # Only user-facing navigation calls this. The raw seekTo() used by
        # Watch Together to apply remote changes must never echo a user seek.
        callback = getattr(self, "syncSeek", None)
        if callback is None:
            return None
        try:
            before = float(self.syncPosition())
        except Exception:
            before = float("nan")
        return callback, before

    @staticmethod
    def _afterUserSeek(watch, committed=True):
        if watch is not None:
            callback, before = watch
            callback(bool(committed), before)

    @Slot()
    def cancelSeekPreview(self):
        # A canceled mouse grab is neither a committed seek nor another
        # preview. Watch Together can restore its own pre-preview reference.
        callback = getattr(self, "syncSeek", None)
        if callback is not None:
            try:
                pos = float(self.syncPosition())
                if not math.isfinite(pos):
                    pos = 0.0
            except Exception:
                pos = 0.0
            callback(None, pos)

    @Slot()
    def togglePause(self):
        if not self._idle():
            if self.syncToggle is not None and self.syncToggle():
                return
            self.mpv.cycle("pause")

    @Slot(float, bool)
    def seekFraction(self, f, exact):
        if self._duration() > 0:
            self._syncDisruption()
            _log("player", f"Seek to {_clock(max(0.0, min(1.0, f)) * self._duration())}")
            watch = self._beforeUserSeek()
            self.mpv.seek(max(0.0, min(1.0, f)) * 100, "absolute-percent", "exact" if exact else "keyframes")
            self._afterUserSeek(watch, committed=exact)

    @Slot(float)
    def seekBy(self, s):
        if not self._idle():
            self._syncDisruption()
            _log("player", f"Seek {'+' if s >= 0 else '−'}{abs(s):g} s")
            watch = self._beforeUserSeek()
            self.mpv.seek(s, "relative")   # precision follows hr-seek (Precise seeking)
            self._afterUserSeek(watch)

    @Slot(int)
    def frameStep(self, d):
        if self._idle():
            return
        self._syncDisruption()
        watch = self._beforeUserSeek()
        self.mpv.command("frame-step" if d > 0 else "frame-back-step")
        self._afterUserSeek(watch)

    @Slot(int)
    def chapterStep(self, d):
        if self._chapters():
            self._syncDisruption()
            watch = self._beforeUserSeek()
            self.mpv.command("add", "chapter", d)
            self._afterUserSeek(watch)
        else:
            self.seekBy(60 * d)

    @Slot(int, result=bool)
    def chapterScroll(self, d):
        """chapterStep for the mouse wheel. One notch too many must not end the video, so this stops
        at the last chapter (or a little before the end without chapters). False = nothing further."""
        if self._idle():
            return False
        n = len(self._chapters())
        if d > 0 and n and (self.mpv.chapter if self.mpv.chapter is not None else -1) >= n - 1:
            return False
        if d > 0 and not n and (self.mpv.time_remaining or 0) <= 60:
            return False
        self.chapterStep(d)
        return True

    @Slot(int)
    def fileStep(self, d):
        self._syncDisruption()
        if self._settings is not None and self._settings.get("resume"):
            self.mpv.command("write-watch-later-config")
        self.mpv.command("playlist-next" if d > 0 else "playlist-prev")

    @Slot(float, result=int)
    def volumeBy(self, d):
        """Louder or quieter by d, from what mpv has right now: quick scrolling doesn't lose steps."""
        cur = self.mpv.volume
        new = max(0.0, min(self._volumeMax(), (self._volume() if cur is None else cur) + d))
        self.setVolume(new)
        return round(new)

    # -------- playback speed: what the user chose x a small nudge while Watch together gets back in step
    _nudge = 1.0

    def _userSpeed(self):
        return round(float(self.mpv.speed or 1.0) / self._nudge, 3)

    def speedNow(self):
        return float(self.mpv.speed or 1.0)

    def syncUserSpeed(self):
        return self._userSpeed()

    def setNudge(self, n):
        user = self._userSpeed()
        self.mpv.speed = user * n
        self._nudge = n

    @Slot(float, result=float)
    def speedBy(self, d):
        """Faster or slower by d, between 0.25 and 4. 0 = back to normal. Returns the new speed."""
        self._syncDisruption()
        new = round(max(0.25, min(4.0, self._userSpeed() + d)), 2) if d else 1.0
        self.mpv.speed = new * self._nudge
        _log("player", f"Speed {new:g}x")
        return new

    @Slot(float)
    def setVolume(self, v):
        self.mpv.volume = max(0.0, min(self._volumeMax(), v))
        if self._muted() and v > 0:
            self.mpv.mute = False

    @Slot()
    def toggleMute(self):
        self.mpv.cycle("mute")

    def _trackLang(self, kind, i):
        for t in self._g("track-list", []) or []:
            if t.get("type") == kind and t.get("id") == i:
                return str(t.get("lang") or "")
        return ""

    @Slot(int)
    def setAudioTrack(self, i):
        self.mpv.aid = i
        lang = self._trackLang("audio", i)
        if self._settings is not None and lang:
            self._settings.rememberShow(self.showKey(), "audio", lang)

    @Slot(int)
    def setSubTrack(self, i):
        self.mpv.sid = i if i > 0 else "no"
        if self._settings is not None:
            lang = self._trackLang("sub", i) if i > 0 else "off"
            if lang:
                self._settings.rememberShow(self.showKey(), "sub", lang)

    @Slot(str)
    def setAudioDevice(self, name): self.mpv.audio_device = name

    @Slot(float)
    def addSubDelay(self, s): self.mpv.command("add", "sub-delay", s)

    @Slot(float)
    def addAudioDelay(self, s): self.mpv.command("add", "audio-delay", s)

    @Slot(float)
    def addSubScale(self, s):
        if self._settings is not None:
            cur = float(self._settings.get("subSize"))
            self._settings.set("subSize", int(max(50, min(200, cur + s * 100))))
        else:
            self.mpv.command("add", "sub-scale", s)

    @Slot(result="QVariantMap")
    def info(self):
        def g(name):
            try:
                return self.mpv._get_property(name)
            except Exception:
                return None
        vp = g("video-params") or {}
        rows = [
            ("File", g("filename") or ""),
            ("Folder", os.path.dirname(g("path") or "")),
            ("Size", _size(g("file-size"))),
            ("Video", " · ".join(x for x in [str(g("video-codec") or "").split(" ")[0].upper(),
                                              f"{vp.get('w')}×{vp.get('h')}" if vp.get("w") else "",
                                              f"{g('container-fps'):.3f} fps".replace(".000", "") if g("container-fps") else ""] if x)),
            ("Colour", " · ".join(x for x in [str(vp.get("primaries") or ""), str(vp.get("gamma") or ""),
                                               "Dolby Vision" if g("current-tracks/video/dolby-vision-profile") else ""] if x)),
            ("Hardware decoding", str(g("hwdec-current") or "off")),
            ("Audio", " · ".join(x for x in [str(g("audio-codec-name") or "").upper(),
                                              _channels(g("audio-params/channel-count")) if g("audio-params/channel-count") else "",
                                              f"{g('audio-params/samplerate')} Hz" if g("audio-params/samplerate") else ""] if x)),
        ]
        return {"rows": [{"k": k, "v": v} for k, v in rows if v]}

    @Slot()
    def screenshot(self):
        subs = self._settings is None or self._settings.get("shotSubs")
        folder = self._settings.get("shotDir") if self._settings is not None else ""
        if folder:
            os.makedirs(folder, exist_ok=True)
        self.mpv.command("screenshot", "subtitles" if subs else "video")

    def drawSize(self):
        """(w, h) mpv is drawing at right now, None while nothing plays."""
        if self._g("idle-active", True):
            return None
        try:
            d = self.mpv._get_property("osd-dimensions")
            return int(d["w"]), int(d["h"])
        except Exception:
            return None

    def grabFrame(self):
        """The current frame with subtitles as a QImage (None when nothing is showing or zoomed)."""
        if self._g("idle-active", True) or abs(self._zoom()) > 0.001:
            return None
        try:
            r = self.mpv.command("screenshot-raw", "subtitles")
            w, h, stride, data = int(r["w"]), int(r["h"]), int(r["stride"]), r["data"]
        except Exception:
            return None
        from PySide6.QtGui import QImage
        # mpv's bgr0 leaves the 4th byte at 0, which Windows would draw as see-through
        return QImage(bytes(data), w, h, stride, QImage.Format_RGB32).convertToFormat(QImage.Format_RGB888)

    # zoom / pan of the picture (hold Z). zoom is log2: 0 = 100%, 1 = 200%.
    @Slot(float)
    def zoomBy(self, steps):
        z = max(-1.0, min(2.0, self._zoom() + steps))
        self.mpv.video_zoom = round(z, 3)

    @Slot(float, float)
    def panBy(self, dx_px, dy_px):
        w, h = (max(1.0, HOST.width()), max(1.0, HOST.height())) if HOST is not None else (1280.0, 720.0)
        scale = math.pow(2.0, self._zoom())
        self.mpv.video_pan_x = float(self.mpv.video_pan_x or 0.0) + dx_px / (w * scale)
        self.mpv.video_pan_y = float(self.mpv.video_pan_y or 0.0) + dy_px / (h * scale)

    @Slot()
    def resetView(self):
        self.mpv.video_zoom = 0.0
        self.mpv.video_pan_x = 0.0
        self.mpv.video_pan_y = 0.0

    @Slot()
    def shutdown(self):
        self._alive = False
        self._transitionWanted = None
        from .transition_frame import clear_frames
        clear_frames()
        try:
            if self._settings is not None:
                self._saveVolume()
                if self._settings.get("resume") and self.progressSnapshot():
                    self.mpv.command("write-watch-later-config")
        except Exception:
            pass
        try:
            self.mpv.terminate()
        except Exception:
            pass


# ---------------------------------------------------------------- helpers
def _dropSavedSpeeds(folder):
    """Older versions saved the speed with the place in a video. Closed while Watch together was
    slowing down, it then reopened stuck at 95 %. Take those lines out; the place itself stays."""
    try:
        files = [e for e in os.scandir(folder) if e.is_file()]
    except OSError:
        return
    for e in files:
        try:
            with open(e.path, "rb") as f:
                old = f.read()
            new = b"".join(x for x in old.splitlines(True) if not x.startswith(b"speed="))
            if new != old:
                st = e.stat()
                with open(e.path + ".tmp", "wb") as f:
                    f.write(new)
                os.replace(e.path + ".tmp", e.path)
                os.utime(e.path, (st.st_atime, st.st_mtime))
        except OSError:
            pass


_LANGS = {"eng": "English", "en": "English", "jpn": "Japanese", "ja": "Japanese", "ara": "Arabic", "ar": "Arabic",
          "spa": "Spanish", "es": "Spanish", "fre": "French", "fra": "French", "fr": "French", "ger": "German",
          "deu": "German", "de": "German", "ita": "Italian", "it": "Italian", "por": "Portuguese", "pt": "Portuguese",
          "rus": "Russian", "ru": "Russian", "kor": "Korean", "ko": "Korean", "chi": "Chinese", "zho": "Chinese",
          "zh": "Chinese", "hin": "Hindi", "tur": "Turkish", "pol": "Polish", "dut": "Dutch", "nld": "Dutch",
          "swe": "Swedish", "nor": "Norwegian", "dan": "Danish", "fin": "Finnish", "heb": "Hebrew", "tha": "Thai",
          "ind": "Indonesian", "vie": "Vietnamese", "und": "Unknown", "nl": "Dutch", "da": "Danish", "fi": "Finnish",
          "no": "Norwegian", "nob": "Norwegian", "sv": "Swedish", "he": "Hebrew", "th": "Thai", "id": "Indonesian",
          "vi": "Vietnamese", "tr": "Turkish", "pl": "Polish", "cs": "Czech", "cze": "Czech", "ces": "Czech",
          "hu": "Hungarian", "hun": "Hungarian", "el": "Greek", "gre": "Greek", "ell": "Greek", "ro": "Romanian",
          "rum": "Romanian", "ron": "Romanian", "uk": "Ukrainian", "ukr": "Ukrainian", "bg": "Bulgarian", "bul": "Bulgarian",
          "hr": "Croatian", "hrv": "Croatian", "ms": "Malay", "may": "Malay", "msa": "Malay", "fil": "Filipino",
          "per": "Persian", "fas": "Persian", "fa": "Persian", "ice": "Icelandic", "isl": "Icelandic", "is": "Icelandic"}


# Other ways files name a language: the English name itself, the country, common slang
_WORDS = {n.lower(): n for n in set(_LANGS.values()) if n != "Unknown"}
_WORDS.update({"japan": "Japanese", "jap": "Japanese", "jp": "Japanese", "jpn": "Japanese", "nihongo": "Japanese",
               "日本語": "Japanese", "england": "English", "korea": "Korean", "china": "Chinese", "mandarin": "Chinese",
               "cantonese": "Chinese", "castilian": "Spanish", "castellano": "Spanish", "latino": "Spanish",
               "español": "Spanish", "espanol": "Spanish", "brazilian": "Portuguese", "français": "French",
               "francais": "French", "deutsch": "German", "italiano": "Italian", "русский": "Russian",
               "한국어": "Korean", "中文": "Chinese", "العربية": "Arabic", "farsi": "Persian", "tagalog": "Filipino"})


def _lang_name(code):
    """'jpn', 'ja', 'ja-JP', 'JP', 'Japan', 'Japanese' -> 'Japanese'; anything unknown comes back as given."""
    c = str(code or "").strip()
    low = c.lower()
    if low in _LANGS:
        return _LANGS[low]
    if low in _WORDS:
        return _WORDS[low]
    base = low.replace("_", "-").split("-")[0]               # ja-JP, pt-BR, zh-Hans
    if base != low and base in _LANGS:
        return _LANGS[base]
    return c


lang_name = _lang_name
_KNOWN = set(_LANGS.values()) - {"Unknown"}


def track_lang(t):
    """A track's language as a name ('Japanese'), or '' when it can't be told. Uses the language
    tag first; a track with no tag (or 'und') is judged by its title: 'Japanese 2.0', 'JPN', 'English dub'."""
    n = _lang_name(t.get("lang") or "")
    if n in _KNOWN:
        return n
    words = re.findall(r"[^\W\d_]+", str(t.get("title") or "").lower())
    for w in words:
        if w in _WORDS:                                      # full names, country names, jpn / jap / jp
            return _WORDS[w]
        if len(w) == 3 and w in _LANGS and w != "und":       # three-letter codes (two-letter ones are real words)
            return _LANGS[w]
    return ""


def lang_codes(name):
    """'Japanese' (or a code such as 'jpn') -> ['jpn', 'jap', 'ja', 'jp'] (every code mpv may see)."""
    name = _lang_name(name)
    codes = [c for c, n in _LANGS.items() if n == name]
    if name == "Japanese":
        codes += ["jap", "jp"]
    return sorted(codes, key=lambda c: -len(c))


def _natural(s):
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", s)]


_CODECS = {"subrip": "SRT", "hdmv_pgs_subtitle": "PGS", "ass": "ASS", "ssa": "SSA", "dvd_subtitle": "VobSub",
           "mov_text": "Text", "webvtt": "WebVTT", "eac3": "E-AC-3", "ac3": "AC-3", "truehd": "TrueHD",
           "dts": "DTS", "aac": "AAC", "flac": "FLAC", "opus": "Opus", "mp3": "MP3", "pcm_s16le": "PCM", "pcm_s24le": "PCM"}
_TECH = ("kbps", "khz", "bit", "dts", "truehd", "atmos", "ac3", "aac", "flac", "/", "ch ", "5.1", "7.1", "2.0")


_LOGGED = {"path", "media-title", "pause", "aid", "sid", "video-params", "eof-reached", "idle-active"}


def _clock(sec):
    sec = int(max(0, sec or 0))
    return f"{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"


def _track_name(t):
    lang = track_lang(t) or (_lang_name(t["lang"]) if t.get("lang") else "")
    title = str(t.get("title") or "").strip()
    low = title.lower()
    if "comment" in low:
        extra = "Commentary"
    elif any(w in low for w in ("sdh", "hearing")):
        extra = "SDH"
    elif "forced" in low or t.get("forced"):
        extra = "Forced"
    elif title and not any(w in low for w in _TECH) and len(title) <= 32:
        rest = re.sub(r"\b(pgs|srt|sup|ass|ssa|subrip|vobsub|subs?|subtitles?|full|dialogue|track)\b", "", low)
        rest = rest.replace(lang.lower(), "").replace(str(t.get("lang") or "").lower(), "").strip(" -·()[]0123456789")
        extra = title if len(rest) > 2 else ""
    else:
        extra = ""
    name = " · ".join(x for x in (lang, extra) if x)
    return name or title or f"Track {t.get('id')}"


_JUNK = re.compile(r"\b(2160p|1080p|720p|480p|4k|uhd|bluray|blu-ray|bdrip|brrip|web-?dl|webrip|web|remux|hdr10?\+?|hdr|dv|dovi|"
                   r"x26[45]|h\.?26[45]|hevc|avc|aac|ac3|e-?ac-?3|ddp?\d?\.?\d?|dts(-hd)?|ma|truehd|atmos|\d\.\d|10bit|"
                   r"proper|repack|extended|amzn|nf|hmax|dsnp|atvp)\b.*$", re.I)


def show_key(path):
    """The show or anime a file belongs to, for per-show choices ('' for a movie)."""
    try:
        from .library import parse
        it = parse(path, "")
        if it.get("kind") in ("episode", "special") and it.get("show") not in ("", "Unknown", None):
            return it["show"]
    except Exception:
        pass
    t = pretty_title(os.path.basename(path or ""))
    return t.split(" · ")[0] if " · S" in t else ""


def pretty_title(name):
    """'Boardwalk.Empire.S04E01.New.York.Sour.1080p...mkv' -> 'Boardwalk Empire · S04E01 · New York Sour'."""
    base = re.sub(r"\.[A-Za-z0-9]{2,4}$", "", name)
    base = re.sub(r"\[[^\]]*\]", "", base)
    m = re.search(r"[. _-]S(\d{1,2})E(\d{1,3})(?:[. _-]|$)", base, re.I)
    clean = lambda x: re.sub(r"\s+", " ", re.sub(r"[._]", " ", _JUNK.sub("", x))).strip(" -([")
    if m:
        show, ep = clean(base[:m.start()]), clean(base[m.end():])
        code = f"S{int(m.group(1)):02d}E{int(m.group(2)):02d}"
        return " · ".join(x for x in (show, code, ep) if x)
    y = re.search(r"[. _(]((?:19|20)\d{2})[. _)]", base)
    if y:
        return f"{clean(base[:y.start()])} ({y.group(1)})"
    return clean(base) or name


def _size(b):
    if not b:
        return ""
    b = float(b)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if b < 1024 or unit == "TB":
            return f"{b:.1f} {unit}" if unit not in ("B", "KB") else f"{b:.0f} {unit}"
        b /= 1024


def _channels(n):
    return {1: "Mono", 2: "Stereo", 6: "5.1", 8: "7.1"}.get(int(n), f"{n} ch")
