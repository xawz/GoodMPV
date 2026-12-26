"""Watch together: a Syncplay client (protocol compatible with Syncplay 1.7 servers and clients).

Messages are JSON objects, one per line, over TCP. Flow:
  -> Hello {username, room, version, realversion, features}
  <- Hello (welcome, motd)
  <-> State {playstate {position, paused, doSeek, setBy}, ping {...}, ignoringOnTheFly {...}}
  <-> Set {file | user | ready}, List, Chat, Error
Pause / seek in GoodMPV is sent to the room, and the room's pause / seek is applied here.
"""
from __future__ import annotations

from collections import OrderedDict
import hashlib
import json
import math
import secrets
import os
import time

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot, Qt
from PySide6.QtNetwork import QAbstractSocket, QTcpSocket

from .pace import Pace
from .console import log as _log
from .sync_timing import measure, lead_time, project_position
from .sync_display import describe_media, filename_for_info, same_media
from .sync_drift import same_timeline, timeline_match, DriftPolicy

VERSION, REAL_VERSION = "1.2.255", "1.7.3"
SERVERS = ["syncplay.pl:8999", "syncplay.pl:8998", "syncplay.pl:8997", "syncplay.pl:8996", "syncplay.pl:8995"]
SEEK_JUMP = 2.0        # a jump bigger than this (seconds) counts as a seek
DEBUG = bool(os.environ.get("GOODMPV_SPDEBUG"))
STEADY, SLOW = 0.98, 0.965   # the others must really play this fast for a small slowdown to help / below this it can't
QUIET = 5.0           # no word from the server for this long: back to normal speed
BEHIND, TOGETHER = 3.0, 1.5  # "falling behind" is said at this many seconds, and again only after being this close
BEACON = 3.0           # how often GoodMPV copies tell each other exactly where they are
DRIFT = 5.0            # out of step by more than this -> jump back in line
PREPARE_TIMEOUT = 12.0
PAUSE_ALIGN = 0.04       # about a video frame; never chase position-report rounding
START_ALIGN = 0.08
START_TOLERANCE = 0.12
EXPLICIT_ALIGN = 0.01
SETTLE_TIMEOUT = 8.0
READY_STABLE = 0.18
START_MAX_LATE = 5.0
# The relay normally sends regular State packets, including when playback is paused.
CONNECT_TIMEOUT_MS = 15000   # includes DNS, TCP connect and the protocol Hello
RELAY_IDLE_MS = 35000        # tolerate brief stalls without letting a dead TCP link hang forever
RETRY_DELAYS_MS = (1000, 2000, 4000, 8000, 16000, 30000)
RETRY_STABLE_SEC = 30.0      # a flapping relay must not reset backoff on every Hello
DISPLAY_FRESH = 25.0  # independent participant clock, not a playback-control timeout


def _exact(t):
    """52:47.3 or 1:02:47.3"""
    t = round(max(0.0, t) * 10)
    h, m, s = t // 36000, t // 600 % 60, t % 600 / 10
    return f"{h}:{m:02d}:{s:04.1f}" if h else f"{m}:{s:04.1f}"


def _fmt(t):
    t = int(max(0, t))
    return f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


class Syncplay(QObject):
    changed = Signal()
    toast = Signal(str)
    chat = Signal(str, str)
    startChanged = Signal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self._st = settings
        self._player = None
        self._sock = QTcpSocket(self)
        self._wanted = None          # explicit Join intent: host, port, requested room and username
        self._joinCredential = None  # protocol credential bound to this Join, never logged
        self._liveSocket = None      # callbacks from a retired attempt must do nothing
        self._deadline = None
        self._retryTimer = None
        self._retryCount = 0
        self._joinedAt = None
        self._buf = b""
        self._state = "off"          # off | connecting | reconnecting | in
        self._room = ""
        self._me = ""
        self._users = {}
        self._status = ""
        self._server = ""
        self._log = []               # chat + room events, oldest first
        self._ready = True
        self._serverIgnore = None    # echo back to the server once
        self._clientIgnore = 0       # >0 while our own change is in flight
        self._lastLatency = None
        self._rtt = 0.0
        self._rttJitter = 0.0
        self._heard = 0.0            # when the server last told us where the room is
        self._gap = None             # seconds ahead of the person furthest back (None = not known)
        self._by = ""                # who that is
        self._pace = Pace()          # how fast they really play
        self._drift = DriftPolicy()
        self._lastDriftSeek = -math.inf
        self._nudgeFactor = 1.0
        self._correctionReason = "Waiting for matching playback"
        self._slowAt = None          # since when they play slower than normal
        self._slowNote = False       # already written in the room's log
        self._behind = {}            # who is falling behind -> since when (True once it was said)
        self._where = {}             # name -> (position, speed, paused, when): what other GoodMPVs tell us
        self._displayWhere = {}      # name -> (advertised file descriptor, pos, speed, paused, when)
        self._displayGap = None      # descriptor-bound legacy server fallback (display only)
        self._sentAt, self._sentAs = 0.0, None
        self._remoteUntil = 0.0      # ignore local changes we caused ourselves until this time
        self._remoteSettle = None
        self._pauseAnchor = None     # (local path, exact authoritative frozen position)
        self._pauseAligned = None    # one exact native seek attempt per frozen scene
        self._localStateHold = None  # bounded protection from pre-command ordinary snapshots
        self._retiredResume = None  # old v3/v4 owner State must not undo a newer explicit pause
        self._lastReady = False
        self._reference = None
        self._seekIntent = None      # explicit local seek/drag, pending native decoder settle
        self._seekCarry = None       # one synchronous callback handoff of pre-preview room clock
        self._lastPaused = None
        self._lastPos = None
        self._lastTick = time.monotonic()
        self._lastFile = ""
        self._fileAnnouncedAt = -math.inf
        self._watch = QTimer(self, interval=250)
        self._watch.timeout.connect(self._tick)
        self._listTimer = QTimer(self, interval=10000)
        self._listTimer.timeout.connect(lambda: self._send({"List": None}))
        self._startPlan = None
        self._startGrace = None
        self._recentStart = None
        self._startupCorrection = None
        self._startText = ""
        self._startFallbackUntil = 0.0
        self._startSeen = OrderedDict()
        self._startTimer = QTimer(self, interval=30)
        self._startTimer.setTimerType(Qt.PreciseTimer)
        self._startTimer.timeout.connect(self._advanceStart)
        self._rttPings = OrderedDict()

    # ------------------------------------------------------------ properties
    def _stateP(self): return self._state
    state = Property(str, _stateP, notify=changed)
    def _roomP(self): return self._room
    room = Property(str, _roomP, notify=changed)
    def _statusP(self): return self._status
    status = Property(str, _statusP, notify=changed)

    def _usersP(self):
        out = []
        local = self._displayLocalFile()
        p = self._player
        own_name = (p.property("path") or "") if p is not None and not p.property("idle") else ""
        for name, u in sorted(self._users.items(), key=lambda kv: (kv[0] != self._me, kv[0].lower())):
            f = u.get("file") or {}
            me = name == self._me
            filename = own_name if me else f.get("name", "")
            title = describe_media(filename).label if isinstance(filename, str) and filename else ""
            comparable = bool(local) if me else self._displayComparable(local, self._displayDescriptor(f))[0]
            out.append({"name": name, "me": me, "file": f.get("name", ""),
                        "same": bool(f.get("name")) and f.get("name") == os.path.basename(self._lastFile or ""),
                        "displayTitle": title, "realFilename": filename_for_info(filename, advertised=not me),
                        "comparable": comparable,
                        "ready": bool(u.get("isReady", True))})
        return out
    users = Property("QVariantList", _usersP, notify=changed)

    def _allReady(self):
        return all(u.get("isReady", True) for u in self._users.values()) if self._users else True
    allReady = Property(bool, _allReady, notify=changed)
    def _summary(self):
        n = len(self._users)
        return f"{n} in {self._room}, " + ("everyone ready" if self._allReady() else "waiting for someone")
    summary = Property(str, _summary, notify=changed)
    def _serverP(self): return self._server
    server = Property(str, _serverP, notify=changed)
    def _servers(self): return SERVERS
    servers = Property("QVariantList", _servers, constant=True)
    def _saved(self): return list(self._st.get("wtSaved") or [])
    saved = Property("QVariantList", _saved, notify=changed)

    @Slot(str, str)
    def forget(self, room, server):
        """Remove a room from the saved list."""
        self._st.set("wtSaved", [r for r in (self._st.get("wtSaved") or []) if not (r.get("room") == room and r.get("server") == server)])
        if self._st.get("lastRoom") == room:
            self._st.set("lastRoom", "")
        self.changed.emit()
    def _logP(self): return list(reversed(self._log[-50:]))   # newest first (shown bottom-up)
    log = Property("QVariantList", _logP, notify=changed)
    def _readyP(self): return self._ready
    ready = Property(bool, _readyP, notify=changed)

    # what just happened in the room, shown like "Volume 80%"
    notice = Signal(str)

    def _note(self, text):
        self._log.append({"who": "", "text": text, "sys": True, "me": False})
        self.changed.emit()

    @Slot()
    def toggleReady(self):
        self._ready = not self._ready
        if not self._ready and self._startPlan:
            self._cancelStart(broadcast=True, text="Synchronized start canceled")
        if self._me in self._users:
            self._users[self._me]["isReady"] = self._ready
        self._send({"Set": {"ready": {"isReady": self._ready, "manuallyInitiated": True}}})
        self.notice.emit("You’re ready" if self._ready else "You’re not ready")
        self.changed.emit()

    # ------------------------------------------------------------ "Checking server…" (wizard)
    _check = "idle"

    def _checkP(self): return self._check
    checkState = Property(str, _checkP, notify=changed)

    @Slot()
    def checkServer(self):
        host, _, port = str(self._st.get("spServer") or "syncplay.pl:8999").rpartition(":")
        sock = QTcpSocket(self)
        self._check = "busy"; self.changed.emit()
        self._checkId = getattr(self, "_checkId", 0) + 1
        me = self._checkId
        done = []

        def fin(ok):
            if done:
                return
            done.append(1)
            if self._check == "busy" and me == self._checkId:
                self._check = "ok" if ok else "fail"
                self.changed.emit()
            sock.abort(); sock.deleteLater()
        sock.connected.connect(lambda: fin(True))
        sock.errorOccurred.connect(lambda *_: fin(False))
        QTimer.singleShot(6000, lambda: fin(False))
        sock.connectToHost(host or "syncplay.pl", int(port or 8999) if str(port).isdigit() else 8999)

    @Slot(result=str)
    def newRoomName(self):
        import random
        import string
        return "room-" + "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(5))

    def _event(self, text):
        self._setStatus("ok" if self._state == "in" else ("busy" if self._state in ("connecting", "reconnecting") else "error"), text)

    def _set(self, state=None, status=None):
        if state is not None:
            self._state = state
        if status is not None:
            self._status = status
        self.changed.emit()

    # ------------------------------------------------------------ status icon (no pop-ups)
    iconChanged = Signal()
    _icon = ""
    _iconText = ""

    def _setStatus(self, status, text):
        self._icon, self._iconText = status, text
        self.iconChanged.emit()

    def _iconP(self): return self._icon
    icon = Property(str, _iconP, notify=iconChanged)
    def _iconTextP(self): return self._iconText
    iconText = Property(str, _iconTextP, notify=iconChanged)

    # ------------------------------------------------------------ public
    def attach(self, player):
        self._player = player
        player.syncToggle = self._toggleRequested
        player.syncDisrupt = self._disruptRequested
        player.syncSeek = self._seekRequested

    @Slot(str)
    @Slot(str, str)
    def join(self, room, server=""):
        room = room.strip()
        if not room:
            return
        name = str(self._st.get("name") or "").strip() or "GoodMPV user"
        server = (server or str(self._st.get("spServer") or "syncplay.pl:8999")).strip()
        host, _, port = server.rpartition(":")
        if not host:
            host, port = server, "8999"
        try:
            port = int(port)
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            self.leave(quiet=True)
            self._set("off", f"“{server}” isn’t a valid server (use host:port).")
            return
        self.leave(quiet=True)
        self._room, self._me, self._server = room, name, server
        self._log, self._ready = [], True
        self._slowAt, self._slowNote, self._gap, self._by = None, False, None, ""
        self._where, self._behind, self._sentAs = {}, {}, None
        self._pace.clear()
        self._st.set("lastRoom", room)
        self._st.set("spServer", server)
        saved = [{"room": room, "server": server}] + [r for r in (self._st.get("wtSaved") or [])
                                                       if not (r.get("room") == room and r.get("server") == server)]
        self._st.set("wtSaved", saved[:5])
        self._st.save()
        self._wanted = (host, port, room, name)
        password = str(self._st.get("spPass") or "")
        self._joinCredential = hashlib.md5(password.encode()).hexdigest() if password else None
        self._connectAttempt()

    @Slot()
    def leave(self, quiet=False):
        was = self._state != "off"
        self._wanted = self._joinCredential = None   # Leave, shutdown or superseding Join wins
        timer, self._retryTimer = self._retryTimer, None
        if timer is not None:
            timer.stop()
            timer.deleteLater()
        self._retryCount = 0
        self._cancelStart(broadcast=self._state == "in")
        self._retireTransport()
        self._set("off", "")
        if was and not quiet:
            self._event("Left Watch together")

    @Slot(str)
    def say(self, text):
        if self._state == "in" and text.strip():
            self._send({"Chat": text.strip()[:150]})
            self._log.append({"who": self._me, "text": text.strip()[:150], "sys": False, "me": True})
            self.changed.emit()

    # ------------------------------------------------------------ socket
    def _connectAttempt(self):
        if self._wanted is None:
            return
        host, port, self._room, self._me = self._wanted
        self._sock.deleteLater()    # the idle/retired socket, never reused for another attempt
        sock = self._sock = self._liveSocket = QTcpSocket(self)
        deadline = self._deadline = QTimer(sock, singleShot=True)
        deadline.timeout.connect(lambda: self._transportLost(sock, "server timeout"))
        sock.connected.connect(lambda: self._onConnected() if sock is self._liveSocket else None)
        sock.readyRead.connect(lambda: self._onRead(sock) if sock is self._liveSocket else None)
        sock.disconnected.connect(lambda: self._transportLost(sock, "connection closed"))
        sock.errorOccurred.connect(lambda err: self._onSockError(sock, err))
        retrying = self._retryCount > 0
        self._set("reconnecting" if retrying else "connecting",
                  "Reconnecting to the room…" if retrying else f"Connecting to {host}…")
        if sock is self._liveSocket:  # observers of changed may cancel/replace this Join
            deadline.start(CONNECT_TIMEOUT_MS)
            sock.connectToHost(host, port)

    def _retireTransport(self):
        # Invalidate before abort: on some platforms abort delivers disconnected synchronously.
        self._liveSocket = None
        deadline, self._deadline = self._deadline, None
        if deadline is not None:
            deadline.stop()
        if self._sock.state() != QAbstractSocket.UnconnectedState:
            self._sock.abort()
        self._watch.stop()
        self._listTimer.stop()
        self._clearStartSession()
        self._joinedAt = None
        self._users = {}
        self._buf = b""

    def _transportLost(self, sock, reason):
        if self._wanted is None or sock is not self._liveSocket:
            return
        if self._joinedAt is not None and time.monotonic() - self._joinedAt >= RETRY_STABLE_SEC:
            self._retryCount = 0
        self._cancelStart()
        if sock is not self._liveSocket:
            return
        self._retireTransport()
        self._retryCount += 1
        attempt = self._retryCount
        delay = RETRY_DELAYS_MS[min(attempt - 1, len(RETRY_DELAYS_MS) - 1)]
        timer = self._retryTimer = QTimer(self, singleShot=True)
        timer.timeout.connect(lambda: self._retry(timer))
        # Start before notifying observers: an immediate Cancel/Join can retire this timer.
        timer.start(delay)
        text = f"Connection lost. Reconnecting in {max(1, round(delay / 1000))} s…"
        self._set("reconnecting", text)
        if timer is not self._retryTimer:   # canceled while announcing the change
            return
        self._setStatus("busy", text)
        if attempt == 1:
            self.notice.emit("Watch together disconnected; reconnecting")
        if attempt <= len(RETRY_DELAYS_MS) or attempt % 10 == 0:
            _log("together", f"Sync reconnect: {reason}; retry {attempt} in {delay / 1000:g}s")

    def _retry(self, timer):
        if timer is not self._retryTimer or self._wanted is None:
            return
        self._retryTimer = None
        timer.deleteLater()
        self._connectAttempt()

    def _send(self, msg):
        if self._sock.state() == QAbstractSocket.ConnectedState:
            if DEBUG:
                print("[sync] >> Hello (credential not logged)" if "Hello" in msg
                      else f"[{self._me}] >> {json.dumps(msg)}", flush=True)
            self._sock.write(json.dumps(msg).encode() + b"\r\n")

    def _onConnected(self):
        hello = {"username": self._me, "room": {"name": self._room}, "version": VERSION, "realversion": REAL_VERSION,
                 "features": {"sharedPlaylists": False, "chat": True, "featureList": True, "readiness": True, "managedRooms": False, "goodmpv": 4}}
        if self._joinCredential:
            hello["password"] = self._joinCredential
        self._send({"Hello": hello})

    def _onRead(self, sock):
        self._buf += bytes(sock.readAll())
        while sock is self._liveSocket and b"\n" in self._buf:
            line, self._buf = self._buf.split(b"\n", 1)
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            if DEBUG:
                print(f"[{self._me}] <<", line.decode(errors="replace"), flush=True)
            for kind, body in msg.items():
                if sock is not self._liveSocket:
                    return
                if self._state != "in" and kind not in ("Hello", "Error"):
                    continue
                if self._state == "in" and kind in ("State", "List", "Set", "Chat"):
                    self._deadline.start(RELAY_IDLE_MS)
                fn = getattr(self, "_msg" + kind, None)
                if fn:
                    try:
                        fn(body)
                    except Exception as e:      # a strange message must not break the room
                        print("GoodMPV syncplay:", kind, e)

    def _onSockError(self, sock, err):
        if sock is not self._liveSocket or self._wanted is None:
            return
        # Retrying cannot correct access/authorization or unsupported protocol settings.
        if err in (QAbstractSocket.SocketAccessError, QAbstractSocket.ProxyAuthenticationRequiredError,
                   QAbstractSocket.UnsupportedSocketOperationError, QAbstractSocket.ProxyProtocolError):
            message = sock.errorString()
            self.leave(quiet=True)
            self._set("off", "Couldn't connect: " + message)
            self._setStatus("error", self._status)
            _log("together", "Sync reconnect: stopped for a non-retryable connection error")
            return
        self._transportLost(sock, "network error")

    # ------------------------------------------------------------ protocol messages
    def _msgHello(self, body):
        if self._state == "in" or not isinstance(body, dict):
            return
        room = body.get("room")
        if not isinstance(body.get("username"), str) or not body["username"].strip() or not (
                isinstance(room, dict) and isinstance(room.get("name"), str) and room["name"].strip()):
            return  # only a valid welcome ends the connect/Hello deadline
        sock = self._liveSocket
        restoring = self._retryCount > 0
        self._joinedAt = time.monotonic()
        if self._deadline is not None:
            self._deadline.start(RELAY_IDLE_MS)
        self._me = body.get("username", self._me)
        self._room = (body.get("room") or {}).get("name", self._room)
        self._set("in", "")
        if self._state != "in" or self._liveSocket is not sock:
            return
        self._lastPaused = self._player.property("paused") if self._player else None
        self._lastPos = self._player.property("position") if self._player else None
        self._lastTick = time.monotonic()
        self._lastFile = ""
        self._watch.start(); self._listTimer.start()
        self._send({"Set": {"ready": {"isReady": self._ready, "manuallyInitiated": False}}})
        self._send({"List": None})
        self._sendFile()
        if self._state != "in" or self._liveSocket is not sock:
            return
        self._event(f"Joined room {self._room}")
        if restoring:
            _log("together", "Sync reconnect: rejoined; readiness and current file re-announced")
            self.notice.emit("Reconnected to Watch together")

    def _msgError(self, body):
        m = (body or {}).get("message", "Server error") if isinstance(body, dict) else str(body)
        m = str(m)
        # Treat an explicit transport timeout like a dropped socket, not a rejection.
        # All other protocol errors, especially passwords, kicks and version errors, remain terminal.
        if self._liveSocket is not None and m.strip().lower().rstrip(".!") in (
                "timeout", "timed out", "connection timed out", "connection timeout",
                "server timeout", "server timed out", "connection with server timed out"):
            self._transportLost(self._liveSocket, "server timeout")
            return
        self.leave(quiet=True)
        self._set("off", m)
        self._event("Watch together: " + m)
        _log("together", "Sync reconnect: stopped on server rejection")

    def _msgList(self, body):
        members = (body or {}).get(self._room) or {}
        self._users = {name: info or {} for name, info in members.items()}
        self._where = {name: v for name, v in self._where.items() if name in self._users}
        self._pruneDisplay()
        active = self._startPlan or self._recentStart
        if active and self._startPeers() != active["peers"]:
            self._cancelStart(broadcast=True)
        self.changed.emit()

    def _msgSet(self, body):
        ask, quiet = False, bool(body.get("user")) and len(body) == 1
        for name, info in (body.get("user") or {}).items():
            info = info or {}
            ev = info.get("event") or {}
            room = info.get("room")
            room = room.get("name") if isinstance(room, dict) else room
            if room and room != self._room:
                # Non-isolated stock servers broadcast user changes across rooms.
                if name in self._users and name != self._me:
                    self._cancelStart(broadcast=True)
                    self._users.pop(name, None)
                    self._where.pop(name, None)
                    self._forgetDisplay(name)
                    self._behind.pop(name, None)
                    ask = True
                continue
            if name != self._me and name not in self._users and not ev.get("left"):
                if room == self._room:
                    self._users[name] = {"file": info.get("file") or {}, "features": info.get("features") or {},
                                         "isReady": info.get("isReady", True)}
                else:
                    ask = True
                    if ev.get("joined"):
                        self._cancelStart(broadcast=True)
                    continue
                self._cancelStart(broadcast=True)
                ask = True
            if name != self._me and (ev.get("joined") or (ev.get("left") and name in self._users)):
                self._cancelStart(broadcast=True)
            if ev.get("joined") and name != self._me:
                self._forgetDisplay(name)
                self._event(f"{name} joined the room")
                self.notice.emit(f"{name} joined")
                self._note(f"{name} joined.")
            if ev.get("left"):
                self._event(f"{name} left the room")
                self.notice.emit(f"{name} disconnected")
                self._where.pop(name, None); self._behind.pop(name, None)
                self._forgetDisplay(name)
                self._note(f"{name} left.")
                if self._st.get("spLeave") and self._player is not None and not self._player.property("idle") \
                        and not self._player.property("paused"):
                    self._player.setPaused(True)
                    self._note(f"Paused because {name} left.")
                self._users.pop(name, None)
                ask = True
            elif "file" in (info or {}) and name in self._users:
                f = info["file"] or {}
                self._updateDisplay(name, f)
                self._heardFrom(name, f.get("goodmpv"))
                was = self._users[name].get("file") or {}
                self._users[name]["file"] = f
                if (self._startPlan or self._recentStart) and not self._startCompatible(self._fileMsg, f):
                    self._cancelStart(broadcast=True)
                self._receiveSync(name, f)
                if was.get("name") == f.get("name"):
                    if self._displayDescriptor(was) != self._displayDescriptor(f):
                        self.changed.emit()              # a new display identity, not another List request
                    continue                             # only their position: nothing to ask the server
                if not f.get("goodmpv"):
                    self._where.pop(name, None)          # another file: their old position means nothing
                ask = True
            else:
                ask = True
        if quiet and not ask:
            return                                       # positions only: the window reads those by itself
        if ask:
            self._send({"List": None})
        if "ready" in body:
            r = body["ready"]
            if r.get("username") in self._users:
                u, on = self._users[r["username"]], r.get("isReady", True)
                if r["username"] != self._me and on is not None and u.get("isReady") is not None and bool(on) != bool(u["isReady"]):
                    self.notice.emit(f"{r['username']} is {'ready' if on else 'not ready'}")
                u["isReady"] = on
                if on is False and self._startPlan and self._st.get("spReady"):
                    self._cancelStart(broadcast=True, text="Waiting for everyone to be ready")
                if r["username"] == self._me and on is not None:
                    self._ready = bool(on)
        self.changed.emit()

    def _msgChat(self, body):
        if isinstance(body, dict):
            self.chat.emit(body.get("username", ""), body.get("message", ""))
            if body.get("username") != self._me:
                self._log.append({"who": body.get("username", ""), "text": body.get("message", ""), "sys": False, "me": False})
                self.changed.emit()
                self._event(f"{body.get('username')}: {body.get('message')}")

    def _msgState(self, body):
        ping = body.get("ping") or {}
        if "latencyCalculation" in ping:
            self._lastLatency = ping["latencyCalculation"]
        echo = ping.get("clientLatencyCalculation")
        try:
            echo = float(echo)
            now = time.monotonic()
            # Stock Syncplay adds its processing time to the echoed wall timestamp.
            # Correlate with a recent sent nonce and subtract that adjustment from
            # monotonic elapsed time; no cross-machine or local wall-clock arithmetic.
            plausible = [(stamp, sent, now - sent - (echo - stamp))
                         for stamp, sent in self._rttPings.items()
                         if 0 <= echo - stamp <= 10 and 0 <= now - sent - (echo - stamp) <= 10]
            if plausible:
                stamp, sent, sample = max(plausible, key=lambda t: t[0])
                self._rttPings = OrderedDict((k, v) for k, v in self._rttPings.items() if v > sent)
                if self._rtt:
                    self._rttJitter = 0.75 * self._rttJitter + 0.25 * abs(sample - self._rtt)
                self._rtt = sample if not self._rtt else 0.75 * self._rtt + 0.25 * sample
        except (TypeError, ValueError, OverflowError):
            pass
        ign = body.get("ignoringOnTheFly") or {}
        if "server" in ign:
            self._serverIgnore = ign["server"]
            self._clientIgnore = 0
        elif "client" in ign and ign["client"] == self._clientIgnore:
            self._clientIgnore = 0
        ps = body.get("playstate")
        if ps and self._clientIgnore == 0:
            heard_before = self._heard
            self._applyRemote(ps, forced="server" in ign)
            if self._heard != heard_before:
                self._recordDisplayGap()
        self._sendState()

    def _applyRemote(self, ps, forced=False):
        p = self._player
        if p is None or p.property("idle") or not self._currentPath() or self._currentPath() != self._lastFile:
            self._resetDrift()
            self._gap = None
            return
        if not isinstance(ps, dict) or type(ps.get("paused")) is not bool:
            return
        by = ps.get("setBy") or ""
        if not isinstance(by, str):
            return
        pos = self._safeNumber(ps.get("position"), 0, 1e7)
        if pos is None:
            return
        # Stock Syncplay always includes doSeek, but serializes it as null
        # when the sender omitted a seek on a normal pause/play transition.
        if ps.get("doSeek") is not None and type(ps["doSeek"]) is not bool:
            return
        paused, do_seek = ps["paused"], ps.get("doSeek") is True
        raw_pos = pos
        now = time.monotonic()
        mine = self._positionNow()
        if not math.isfinite(mine) or mine < 0:
            return
        nominal = self._nominalSpeed()
        measured = self._pace.speed() if self._by == by else None
        ref_rate = measured if measured is not None and abs(measured-nominal) <= max(.04, .10*nominal) else nominal
        if not paused:
            pos += max(0.0, self._rtt) / 2 * ref_rate
        if not math.isfinite(pos):
            return
        hold = self._localStateHold
        if hold and (hold[0] != self._currentPath() or now >= hold[2]):
            self._localStateHold = hold = None
        if hold and paused != hold[1] and not forced and not do_seek:
            return
        retired = self._retiredResume
        if retired and now >= retired["until"]:
            self._retiredResume = retired = None
        if (retired and not paused and not do_seek and by == retired["owner"] and self._pausedNow()
                and retired["path"] == self._lastFile):
            old = project_position(retired["pos"], retired["deadline"], now, retired["speed"])
            if abs(pos-old) <= max(.6, min(1.5, self._rtt + .4)):
                # Prior owner's delayed State cannot restart us. Reassert the
                # newer authorized local pause once if the server sent a force;
                # never ping-pong indefinitely with an actual new command.
                anchor = self._pauseAnchor
                if (forced and not retired.get("reasserted") and not self._seekIntent and anchor
                        and anchor[0] == self._currentPath() and self._isPlayerReady()):
                    retired["reasserted"] = True
                    self._remote(paused=True, pos=anchor[1])
                    self._sendState(doSeek=self._sameRoomTimeline(), local=True)
                    _log("together", "Sync pause: retained newer frozen scene after delayed start")
                return
        # An echo of our earlier local command cannot retire our newer prepare
        # or a seek still awaiting the native decoder. Remote forced State is
        # authoritative in the stock server's ordered TCP stream.
        if by == self._me or not by:
            if hold and paused == hold[1] and by == self._me:
                self._localStateHold = None
            self._heard, self._by, self._gap = now, by, mine - pos
            self._fellBehind(by, mine-pos, paused or do_seek)
            self._resetDrift()
            return
        if forced or do_seek:
            self._localStateHold = None
        if self._seekIntent:
            if not (forced or do_seek):
                return
            self._seekIntent = None
        explicit_pause = paused and (forced or do_seek)
        if do_seek or explicit_pause:
            self._cancelStart()
        elif self._startPlan is not None:
            plan = self._startPlan
            if forced and not paused and (plan["phase"] == "prepare" or by != plan["owner"]):
                self._cancelStart()
            else:
                return  # v3's scheduled owner releases the same timeline, not an early heartbeat
        elif self._startGrace is not None:
            if now >= self._startGrace["until"]:
                self._startGrace = None
            elif paused:
                return  # ordinary pre-resume heartbeat, not a new forced pause
            else:
                projected = project_position(self._startGrace["pos"], self._startGrace["deadline"], now,
                                             self._startGrace["speed"])
                if abs(pos - projected) < 1.2:
                    self._startGrace = None
        compatible = self._sameTimeline(by)
        duration = self._durationNow()
        if duration and pos > duration + 1.0:
            compatible = False
        if duration:
            pos = min(pos, duration)
        self._heard, self._by, self._gap = now, by, mine - pos
        self._reference = (pos, paused, ref_rate, now)
        self._fellBehind(by, mine - pos, paused or do_seek)
        transition = paused != self._pausedNow()
        settling = self._activeSettle(now)
        if paused:
            # The room's forced pause position is authoritative even if we
            # were paused already (e.g. a previous prepare or local pause).
            self._startupCorrection = None
            self._resetDrift()
            if transition:
                p.setPaused(True)
                mine = self._positionNow()
            if explicit_pause or transition:
                # Any earlier play/seek settle belongs to a superseded intent.
                # Repeated delivery of the same exact pause reuses its seek.
                if not (settling and settling["paused"] and abs(settling["pos"] - pos) <= EXPLICIT_ALIGN):
                    self._clearRemoteTarget()
                    settling = None
                if not (compatible and self._pauseAnchor and self._pauseAnchor[0] == self._lastFile
                        and abs(self._pauseAnchor[1] - pos) <= EXPLICIT_ALIGN):
                    self._pauseAligned = None
                self._pauseAnchor = (self._lastFile, pos) if compatible else None
            elif self._pauseAnchor and self._pauseAnchor[0] == self._lastFile:
                # Ordinary stock snapshots select the slowest watcher; never
                # let a decoder's stale paused sample undo the commanded scene.
                pos = self._pauseAnchor[1]
            elif compatible:
                self._pauseAnchor = (self._lastFile, pos)
                self._pauseAligned = None
            align = compatible and math.isfinite(mine) and abs(mine - pos) > (EXPLICIT_ALIGN if do_seek else PAUSE_ALIGN)
            pending = bool(settling and settling["paused"] and abs(settling["pos"] - pos) <= PAUSE_ALIGN)
            attempted = bool(self._pauseAligned and self._pauseAligned[0] == self._lastFile
                             and abs(self._pauseAligned[1]-pos) <= EXPLICIT_ALIGN)
            if align and not pending and not attempted and (explicit_pause or transition or self._isPlayerReady()):
                self._pauseAligned = (self._lastFile, pos)
                self._remote(paused=True, pos=pos)
                p.seekTo(pos)
                _log("together", f"Sync pause: aligned frozen scene by {(pos-mine)*1000:+.0f} ms")
            elif transition and not pending:
                self._remote(paused=True)
            if explicit_pause and not compatible:
                _log("together", "Sync pause: media not verified; pause applied without a seek")
            self._setBaseline(True, pos if align else mine)
            if transition:
                self._event(f"{by} paused")
            return
        # Resume or explicit seek is a new server intent. Unrelated/unconfirmed
        # files still follow the authorized play state, but are not repositioned.
        if transition or do_seek:
            self._pauseAnchor = self._pauseAligned = None
            self._retiredResume = None
            self._startupCorrection = None
            self._resetDrift()
            align = compatible and abs(mine - pos) > (EXPLICIT_ALIGN if do_seek else START_ALIGN)
            pending = bool(settling and not settling["paused"] and
                           abs(self._settlePosition(settling, now) - pos) <= START_ALIGN)
            if align and not pending:
                self._remote(paused=False, pos=pos)
                p.seekTo(pos)
                _log("together", f"Sync {'seek' if do_seek else 'resume'}: aligned by {(pos-mine)*1000:+.0f} ms")
            elif not pending:
                self._clearRemoteTarget()
                self._remote(paused=False)
            if transition:
                p.setPaused(False)
                if compatible:
                    self._startupCorrection = {"pos": pos, "deadline": now, "speed": p.speedNow(),
                                               "path": self._lastFile, "authority": by,
                                               "after": now + 0.8, "until": now + 6}
                self._event(f"{by} resumed")
            elif do_seek and align and not pending:
                self._event(f"{by} jumped to {_fmt(pos)}")
            if do_seek and not compatible:
                _log("together", "Sync seek: different or unconfirmed scene; position not changed")
            self._setBaseline(False, pos if align else mine)
            return
        self._pauseAnchor = self._pauseAligned = None
        if (not compatible or settling or self._startGrace or self._startupCorrection or not self._isPlayerReady()):
            self._resetDrift()
            return
        self._correctDrift(by, mine, pos, raw_pos, now)

    _catching = 0

    def _setNudge(self, factor):
        factor = max(0.92, min(1.08, float(factor)))
        p = self._player
        old = self._nudgeFactor
        if p is None or (factor != 1.0 and abs(factor - old) < 0.005) or factor == old:
            return
        try:
            p.setNudge(factor)
        except Exception:
            return
        self._nudgeFactor = factor
        self._catching = -1 if factor < 1.0 else 1 if factor > 1.0 else 0
        if factor != 1.0 and (old == 1.0 or (old - 1.0) * (factor - 1.0) < 0):
            _log("together", f"Sync drift: gentle speed correction {(factor-1)*100:+.1f}%")

    def _catch(self, direction):
        """Existing callers use zero to restore the user's selected speed."""
        self._setNudge(1 + 0.08 * max(-1.0, min(1.0, float(direction))))

    def _resetDrift(self, reason="Waiting for matching playback"):
        self._pace.clear()
        self._drift.reset()
        self._correctionReason = reason
        self._catch(0)

    def _nominalSpeed(self):
        p = self._player
        fn = getattr(p, "syncUserSpeed", None)
        try:
            value = float(fn() if fn else p.speedNow() / self._nudgeFactor)
            return value if math.isfinite(value) and 0.25 <= value <= 4.0 else 1.0
        except (TypeError, ValueError, OverflowError):
            return 1.0

    def _correctDrift(self, by, mine, pos, raw_pos, now):
        p = self._player
        nominal = self._nominalSpeed()
        peer = self._displayDescriptor((self._users.get(by) or {}).get("file"))
        key = (by, self._lastFile, peer, round(nominal, 3))
        self._pace.add(now, raw_pos, key)
        rate = self._pace.speed()
        # The midpoint RTT estimate already compensates transport; residual
        # uncertainty is driven by latency variability, not wall-clock offset.
        uncertainty = max(0.05, (self._rtt * 0.15 + 2.0 * self._rttJitter) * nominal)
        correction = self._drift.observe(now, key, mine - pos, nominal, rate, uncertainty,
                                        rewind=bool(self._st.get("spRewind")),
                                        catch=bool(self._st.get("spCatch")), ready=True)
        self._correctionReason = correction.reason
        if correction.kind == "seek":
            self._setNudge(1.0)
            if now - self._lastDriftSeek < 4.0:
                self._correctionReason = "Waiting for previous correction"
                return
            self._lastDriftSeek = now
            self._remote(paused=False, pos=pos)
            p.seekTo(pos)
            self._setBaseline(False, pos)
            self._pace.clear()
            self._drift.reset()
            self._sentAt = 0.0
            _log("together", f"Sync drift: realigned persistent gap by {(pos-mine)*1000:+.0f} ms")
        else:
            self._setNudge(correction.factor if correction.kind == "nudge" else 1.0)

    def debug(self):
        """Server-reference estimate and bounded correction, not a direct peer clock."""
        if self._state != "in":
            return None
        return {"gap": self._gap, "mine": not self._by or self._by == self._me, "pace": self._pace.speed(),
                "nudge": self._catching, "nudgeFactor": self._nudgeFactor,
                "correctionReason": self._correctionReason, "relayRtt": self._rtt,
                "timelineVerified": self._sameTimeline(self._by) if self._by != self._me else self._sameRoomTimeline()}

    def _clearRemoteTarget(self):
        self._remoteUntil = 0.0
        self._remoteSettle = None
        self._forcedPaused = self._forcedPos = None

    def _remote(self, paused=None, pos=None):
        """Report the current authorized target during a bounded native seek."""
        now = time.monotonic()
        self._remoteUntil = now + 0.8
        self._forcedPaused = paused
        self._forcedPos = (pos, now) if pos is not None else None
        self._remoteSettle = ({"pos": pos, "stamp": now, "paused": bool(paused) if paused is not None else self._pausedNow(),
                               "speed": self._player.speedNow(), "expiry": now + SETTLE_TIMEOUT,
                               "path": self._currentPath(), "duration": self._durationNow()} if pos is not None else None)

    def _settlePosition(self, target, now):
        pos = target["pos"] if target["paused"] else project_position(target["pos"], target["stamp"], now, target["speed"])
        duration = self._durationNow()
        return min(pos, duration) if duration else pos

    def _activeSettle(self, now):
        target = self._remoteSettle
        if not target:
            return None
        p = self._player
        duration = self._durationNow()
        if (p is None or p.property("idle") or not target["path"] or self._currentPath() != target["path"]
                or not duration or not target["duration"] or abs(duration-target["duration"]) > .5):
            self._clearRemoteTarget()
            return None
        if now >= target["expiry"]:
            self._clearRemoteTarget()
            self._setBaseline(self._pausedNow(), self._positionNow())
            self._lastReady = self._isPlayerReady()
            self._remoteUntil = now + .3
            return None
        wanted = self._settlePosition(target, now)
        tolerance = PAUSE_ALIGN if target["paused"] else START_TOLERANCE
        if (now - target["stamp"] >= READY_STABLE and self._isPlayerReady()
                and self._pausedNow() == target["paused"] and abs(self._positionNow() - wanted) <= tolerance):
            self._remoteSettle = None
            self._setBaseline(self._pausedNow(), self._positionNow())
            self._lastReady = True
            self._remoteUntil = max(self._remoteUntil, now + .3)
            return None
        return target

    def _reported(self):
        p = self._player
        now = time.monotonic()
        paused, pos = self._pausedNow(), self._positionNow()
        target = self._activeSettle(now)
        if target:
            return target["paused"], self._settlePosition(target, now)
        if now < self._remoteUntil:
            if getattr(self, "_forcedPaused", None) is not None:
                paused = self._forcedPaused
            fp = getattr(self, "_forcedPos", None)
            if fp is not None:
                pos = fp[0] + (0 if paused else (now - fp[1]) * p.speedNow())
        else:
            self._forcedPaused = self._forcedPos = None
        return paused, pos

    def _sendState(self, doSeek=False, local=False):
        if self._state != "in":
            return
        p = self._player
        idle = p is None or p.property("idle")
        stamp = time.time()
        while stamp in self._rttPings:
            stamp += 0.000001
        self._rttPings[stamp] = time.monotonic()
        while len(self._rttPings) > 32:
            self._rttPings.popitem(last=False)
        state = {"ping": {"latencyCalculation": self._lastLatency, "clientLatencyCalculation": stamp,
                          "clientRtt": self._rtt}}
        if not idle and self._currentPath() == self._lastFile and self._lastFile:
            # Scrub previews are private local movements. Keep the pre-preview
            # reference progressing, if known, so the stock slowest-watcher
            # clock does not snap to each transient preview or a frozen position.
            if not local and self._seekIntent:
                report = self._seekIntent.get("report")
                if report and report["path"] == self._lastFile:
                    paused = report["paused"]
                    pos = report["pos"] if paused else project_position(report["pos"], report["stamp"],
                                                                          time.monotonic(), report["speed"])
                    duration = self._durationNow()
                    if duration:
                        pos = min(pos, duration)
                else:
                    paused, pos = False, math.nan
            else:
                paused, pos = self._reported()
            if math.isfinite(pos) and pos >= 0 and self._currentPath() == self._lastFile:
                state["playstate"] = {"position": pos, "paused": paused}
                if doSeek:
                    state["playstate"]["doSeek"] = True
        if local and "playstate" in state:
            self._clientIgnore += 1
            state["ignoringOnTheFly"] = {"client": self._clientIgnore}
        elif self._serverIgnore is not None:
            state["ignoringOnTheFly"] = {"server": self._serverIgnore}
            self._serverIgnore = None
        self._send({"State": state})

    # ------------------------------------------------------------ coordinated start (GoodMPV v3 peers)
    @Property(bool, notify=startChanged)
    def startPending(self):
        return self._startPlan is not None

    @Property(str, notify=startChanged)
    def startText(self):
        return self._startText

    def _startStatus(self, text=""):
        if text != self._startText:
            self._startText = text
            self.startChanged.emit()

    def _currentPath(self):
        p = self._player
        if p is None:
            return None
        fn = getattr(p, "syncPath", None)
        value = fn() if fn else p.property("path")
        return value if isinstance(value, str) and value else None

    def _durationNow(self):
        p = self._player
        if p is None:
            return None
        fn = getattr(p, "syncDuration", None)
        value = fn() if fn else p.property("duration")
        return self._safeNumber(value, 0.001, 1e7)

    def _pausedNow(self):
        p = self._player
        fn = getattr(p, "syncPaused", None)
        return bool(fn() if fn else p.property("paused"))

    def _positionNow(self):
        p = self._player
        fn = getattr(p, "syncPosition", None)
        return float(fn() if fn else p.property("position") or 0.0)

    def _isPlayerReady(self):
        p = self._player
        if p is None or p.property("idle"):
            return False
        fn = getattr(p, "syncReady", None)
        return bool(fn()) if fn else bool(p.property("duration"))

    @staticmethod
    def _supportsStart(user):
        try:
            return int((user.get("features") or {}).get("goodmpv", 0)) >= 3
        except (TypeError, ValueError):
            return False

    @staticmethod
    def _sameFile(a, b):
        try:
            if not a or not b or not a.get("name") or a["name"] != b.get("name"):
                return False
            da, db = float(a.get("duration") or 0), float(b.get("duration") or 0)
            sa, sb = int(a.get("size") or 0), int(b.get("size") or 0)
            return (math.isfinite(da) and math.isfinite(db) and da > 0 and db > 0
                    and abs(da - db) <= 0.5 and sa > 0 and sa == sb)
        except (TypeError, ValueError, OverflowError):
            return False

    def _localMediaCurrent(self):
        p = self._player
        if p is None or p.property("idle") or not self._lastFile or self._currentPath() != self._lastFile:
            return False
        duration = self._durationNow()
        advertised = self._safeNumber((self._fileMsg or {}).get("duration"), .001, 1e7)
        return bool(duration and advertised and abs(duration - advertised) <= .5)

    def _sameTimeline(self, name):
        return bool(self._localMediaCurrent()
                    and same_timeline(self._fileMsg, (self._users.get(name) or {}).get("file")))

    def _sameRoomTimeline(self):
        peers = self._roomPeers()
        return bool(peers and all(self._sameTimeline(n) for n in peers))

    def _roomPeers(self):
        return tuple(sorted(n for n in self._users if n != self._me))

    def _allV4(self):
        try:
            return all(int((self._users[n].get("features") or {}).get("goodmpv", 0)) >= 4 for n in self._roomPeers())
        except (TypeError, ValueError, OverflowError):
            return False

    def _startCompatible(self, a, b):
        match = timeline_match(a, b)
        return match == "exact" or (match == "descriptor" and self._allV4())

    def _startPeers(self):
        peers = self._roomPeers()
        # A stock managed room has server-side controller authorization. Never
        # circumvent it by coordinating through the advisory file extension.
        if self._room.startswith("+") or not peers or len(peers) > 15 or not self._localMediaCurrent():
            return ()
        if any(not self._supportsStart(self._users[n]) or
               not self._startCompatible(self._fileMsg, self._users[n].get("file")) for n in peers):
            return ()
        return tuple(sorted((*peers, self._me)))

    def _waiting(self):
        return [n for n, u in self._users.items() if n != self._me and u.get("isReady") is False]

    def _sendControl(self, op, plan, **fields):
        if self._state != "in" or not self._fileMsg or self._player is None:
            return
        control = dict(v=1, op=op, owner=plan["owner"], id=plan["id"], **fields)
        p = self._player
        self._send({"Set": {"file": dict(self._fileMsg, goodmpv={
            "p": round(self._positionNow(), 3), "s": round(p.speedNow(), 4),
            "x": self._pausedNow(), "sync": control})}})

    def _rememberStart(self, plan):
        key = (plan["owner"], plan["id"])
        self._startSeen[key] = None
        self._startSeen.move_to_end(key)
        while len(self._startSeen) > 128:
            self._startSeen.popitem(last=False)

    def _clearPlan(self):
        plan = self._startPlan
        if plan is not None:
            self._rememberStart(plan)
        self._startPlan = None
        self._startTimer.stop()
        self._startStatus("")
        return plan

    def _cancelStart(self, broadcast=False, text="", pause=False):
        plan = self._clearPlan()
        grace, self._startGrace = self._startGrace, None
        recent, self._recentStart = self._recentStart, None
        active = plan or grace or recent
        if broadcast and active:
            if pause and "deadline" in active:
                self._retiredResume = dict(active, until=time.monotonic() + max(4.0, min(8.0, self._rtt + 3.0)))
            self._sendControl("cancel", active, pause=False)
        if plan:
            _log("together", "Sync start: " + (text or "canceled before playback (room, file or playback intent changed)"))
        elif recent and pause:
            _log("together", "Sync start: explicit pause canceled the recent synchronized playback")
        if text and active:
            self.notice.emit(text)
        self._startupCorrection = None
        self._resetDrift()

    def _disruptRequested(self):
        """A user seek, speed/file change or stop invalidates a prepared start."""
        previous = self._seekIntent
        self._seekCarry = (dict(previous["report"], carryUntil=time.monotonic()+.5)
                           if previous and not previous["committed"] and previous.get("report")
                           and previous["path"] == self._currentPath() else None)
        self._cancelStart(broadcast=True, text="Synchronized start canceled")
        self._clearRemoteTarget()
        self._pauseAnchor = self._pauseAligned = self._seekIntent = None
        self._localStateHold = self._retiredResume = None

    def _seekRequested(self, committed, before_position):
        p = self._player
        if self._state != "in" or p is None or p.property("idle"):
            return
        now = time.monotonic()
        path = self._currentPath()
        if committed is None:
            # Mouse grab canceled (not committed). Restore only this player's
            # original running/paused scene, never broadcast an external seek.
            intent = self._seekIntent
            self._seekCarry = None
            if not intent or intent["committed"] or intent["path"] != path:
                return
            self._seekIntent = None
            report = intent.get("report")
            if report and path == self._lastFile and report["path"] == path and self._localMediaCurrent():
                paused = self._pausedNow()
                pos = report["pos"] if report["paused"] else project_position(
                    report["pos"], report["stamp"], now, report["speed"])
                duration = self._durationNow()
                if math.isfinite(pos) and duration:
                    pos = max(0., min(pos, max(0., duration - .05)))
                    self._remote(paused=paused, pos=pos)
                    if abs(self._positionNow() - pos) > EXPLICIT_ALIGN:
                        p.seekTo(pos)
                    self._setBaseline(paused, pos)
                    self._sentAt = 0.0
                    _log("together", "Sync seek: canceled preview restored locally")
                    return
            self._setBaseline(self._pausedNow(), self._positionNow())
            return
        carry, self._seekCarry = self._seekCarry, None
        report = carry if carry and carry["path"] == path and now <= carry["carryUntil"] else None
        before = self._safeNumber(before_position, 0, 1e7)
        if not report and path and before is not None:
            report = {"path": path, "pos": before, "paused": self._pausedNow(),
                      "speed": self._nominalSpeed(), "stamp": now}
        self._seekIntent = {"path": path, "committed": bool(committed),
                            "expiry": now + SETTLE_TIMEOUT if committed else math.inf,
                            "readySince": None, "report": report}

    def _advanceSeek(self, now):
        intent = self._seekIntent
        if not intent:
            return False
        p = self._player
        if p is None or p.property("idle") or not intent["path"] or self._currentPath() != intent["path"]:
            self._seekIntent = None
            return True
        if now >= intent["expiry"]:
            self._seekIntent = None
            paused, pos = self._pausedNow(), self._positionNow()
            self._setBaseline(paused, pos)
            if intent.get("pause") and paused and math.isfinite(pos) and pos >= 0:
                self._pauseAnchor = (self._lastFile, pos)
                self._remote(paused=True, pos=pos)
                self._sendState(local=True)
                _log("together", "Sync pause: decoder not settled; room paused at reported target")
            elif intent["committed"]:
                _log("together", "Sync seek: native decoder did not settle; no uncertain seek sent")
            return True
        if not intent["committed"] or not self._isPlayerReady():
            intent["readySince"] = None
            return True
        if intent["readySince"] is None:
            intent["readySince"] = now
            return True
        if now - intent["readySince"] < READY_STABLE:
            return True
        self._seekIntent = None
        paused, pos = self._pausedNow(), self._positionNow()
        self._setBaseline(paused, pos)
        verified = self._sameRoomTimeline()
        if math.isfinite(pos) and pos >= 0 and (verified or intent.get("pause")):
            if paused:
                self._pauseAnchor = (self._lastFile, pos)
            self._remote(paused=paused, pos=pos)
            self._sendState(doSeek=verified, local=True)
            self._sentAt = 0.0
            _log("together", f"Sync {'pause' if intent.get('pause') else 'seek'}: committed actual scene at {pos:.3f}s")
        else:
            _log("together", "Sync seek: room media unverified; local seek only")
        return True

    def _setBaseline(self, paused, pos):
        self._lastPaused, self._lastPos, self._lastTick = paused, pos, time.monotonic()

    def _normalToggle(self, paused):
        p = self._player
        interrupted_seek = bool(self._seekIntent or self._remoteSettle)
        prior_report = self._seekIntent.get("report") if self._seekIntent else None
        self._seekIntent = self._seekCarry = None
        self._clearRemoteTarget()
        self._resetDrift()
        self._pauseAligned = None
        now = time.monotonic()
        self._localStateHold = (self._currentPath(), paused, now + max(3., min(8., 2*self._rtt+.75)))
        if paused:
            # Freeze first, then read mpv's actual native frozen position.
            p.setPaused(True)
            pos = self._positionNow()
            self._pauseAnchor = (self._lastFile, pos)
            if interrupted_seek and not self._isPlayerReady():
                self._seekIntent = {"path": self._currentPath(), "committed": True, "pause": True,
                                    "expiry": now + SETTLE_TIMEOUT, "readySince": None, "report": prior_report}
                self._setBaseline(True, pos)
                _log("together", "Sync pause: waiting for already requested native seek to settle")
                return
        else:
            pos = self._positionNow()
            self._pauseAnchor = self._retiredResume = None
            p.setPaused(False)
        self._remote(paused=paused, pos=pos)
        self._setBaseline(paused, pos)
        # Standard Syncplay accepts and relays this exact position on pause;
        # doSeek additionally aligns older clients even if already paused.
        # Do not broadcast an unsolicited position jump to a different file.
        verified = self._sameRoomTimeline()
        self._sendState(doSeek=verified, local=True)
        if paused:
            _log("together", f"Sync pause: frozen scene at {pos:.3f}s" + ("" if verified else " (room media unverified)"))
        self._sentAt = 0.0

    def _toggleRequested(self):
        p = self._player
        if self._state != "in" or p is None or p.property("idle") or not self._currentPath():
            return False
        if self._currentPath() != self._lastFile:
            self._sendFile()
        if self._startPlan:
            self._cancelStart(broadcast=True, text="Synchronized start canceled", pause=True)
            self._normalToggle(True)
            return True
        if self._seekIntent and not self._seekIntent["committed"]:
            self._seekRequested(None, self._positionNow())
        if not self._pausedNow():
            self._cancelStart(broadcast=True, pause=True)
            self._normalToggle(True)
            return True
        waiting = self._waiting()
        if self._st.get("spReady") and waiting:
            self._note("Waiting for " + ", ".join(waiting) + " to be ready.")
            _log("together", f"Sync start: waiting for {len(waiting)} participant(s) to be ready")
            self.notice.emit("Waiting for everyone to be ready")
            return True
        if self._seekIntent:
            self.notice.emit("Finishing seek; press Play again when ready")
            return True
        peers = self._startPeers()
        if not peers or time.monotonic() < self._startFallbackUntil:
            why = ("managed room" if self._room.startswith("+") else
                   "previous coordinated prepare timed out" if time.monotonic() < self._startFallbackUntil else
                   "no other participants" if not self._roomPeers() else
                   "room too large" if len(self._roomPeers()) > 15 else
                   "mixed client versions" if not all(self._supportsStart(self._users[n]) for n in self._roomPeers()) else
                   "renamed matching media (standard protocol)" if self._sameRoomTimeline() else
                   "different/unconfirmed media")
            _log("together", "Sync start: standard resume fallback (" + why + ")")
            self._normalToggle(False)
            return True
        self._beginStart(peers)
        return True

    def _planBase(self, owner, ident, peers, pos, speed, now):
        return {"owner": owner, "id": ident, "peers": peers, "pos": pos, "speed": speed,
                "path": self._lastFile, "expires": now + PREPARE_TIMEOUT,
                "phase": "prepare", "readySince": None, "prepared": False, "acked": False,
                "samples": {}}

    def _beginStart(self, peers):
        now = time.monotonic()
        self._catch(0)
        self._startupCorrection = self._startGrace = self._recentStart = None
        p = self._player
        anchor = self._pauseAnchor
        pos = anchor[1] if anchor and anchor[0] == self._lastFile else self._positionNow()
        speed = float(p.speedNow())
        self._pauseAnchor = self._pauseAligned = None
        self._localStateHold = self._retiredResume = None
        self._clearRemoteTarget()
        self._resetDrift()
        if not math.isfinite(pos) or not math.isfinite(speed) or speed <= 0:
            return
        plan = self._planBase(self._me, secrets.token_hex(8), peers, pos, speed, now)
        plan["t0"] = now
        self._startPlan = plan
        self._startStatus("Waiting for players…")
        _log("together", f"Sync start: preparing {len(peers)} clients at {pos:.3f}s; initiator held paused")
        self._startTimer.start()
        self._sendControl("prepare", plan, peers=list(peers), pos=pos, speed=speed, t0=now)
        self._advanceStart()

    def _preparePlayer(self, plan, now):
        p = self._player
        if not plan["prepared"]:
            plan["prepared"] = True
            self._catch(0)
            if not self._pausedNow():
                self._remote(paused=True)
                p.setPaused(True)
            delta = plan["pos"] - self._positionNow()
            if abs(delta) > START_ALIGN:
                _log("together", f"Sync start: pre-aligning paused media by {delta*1000:+.0f} ms")
                self._remote(paused=True, pos=plan["pos"])
                p.seekTo(plan["pos"])
            plan["readySince"] = None
        ready = self._isPlayerReady() and self._pausedNow() and abs(self._positionNow() - plan["pos"]) <= START_TOLERANCE
        if not ready:
            plan["readySince"] = None
            return False
        if plan["readySince"] is None:
            plan["readySince"] = now
        # Don't ACK while mpv's asynchronous seek command is just beginning.
        return now - plan["readySince"] >= READY_STABLE

    @staticmethod
    def _safeNumber(value, lo, hi):
        try:
            if isinstance(value, bool):
                return None
            f = float(value)
            return f if math.isfinite(f) and lo <= f <= hi else None
        except (ValueError, TypeError, OverflowError):
            return None

    def _receiveSync(self, name, f):
        if self._player is None or self._player.property("idle") or name == self._me or self._state != "in" or name not in self._users or not self._supportsStart(self._users[name]):
            return
        b = (f or {}).get("goodmpv")
        msg = b.get("sync") if isinstance(b, dict) else None
        if (not isinstance(msg, dict) or msg.get("v") != 1 or not self._localMediaCurrent()
                or not self._startCompatible(self._fileMsg, f)):
            return
        op, owner, ident = msg.get("op"), msg.get("owner"), msg.get("id")
        if not isinstance(owner, str) or not isinstance(ident, str) or not (0 < len(ident) <= 64):
            return
        plan = self._startPlan
        grace = self._startGrace
        active = plan or grace or self._recentStart
        now = time.monotonic()
        if op == "cancel":
            if active and (owner, ident) == (active["owner"], active["id"]) and name in active["peers"]:
                self._cancelStart(text="Synchronized start canceled")
                # Cancellation retires only the advisory prepare/deadline.
                # The subsequent authorized server State owns the exact pause,
                # not the time this control packet happened to reach us.
            return
        if op == "prepare":
            if owner != name or (owner, ident) in self._startSeen or not self._pausedNow():
                return
            peers = self._startPeers()
            announced = msg.get("peers")
            if not peers or not isinstance(announced, list) or announced != list(peers):
                return
            if self._st.get("spReady") and (self._waiting() or not self._ready):
                return
            p = self._player
            if p is None or p.property("idle"):
                return
            pos = self._safeNumber(msg.get("pos"), 0, self._durationNow() or 0)
            speed = self._safeNumber(msg.get("speed"), 0.25, 4.0)
            t0 = self._safeNumber(msg.get("t0"), -1e12, 1e12)
            # Different user-selected playback speeds cannot remain in sync.
            if pos is None or speed is None or t0 is None or abs(float(p.speedNow()) - speed) > 0.05:
                return
            if plan:
                if (owner, ident) == (plan["owner"], plan["id"]):
                    return
                # Simultaneous resume attempts converge on one owner, not two timers.
                if plan["phase"] == "scheduled" or (plan["owner"], plan["id"]) < (owner, ident):
                    return
                self._cancelStart()
            self._startGrace = self._startupCorrection = self._recentStart = None
            self._pauseAnchor = self._pauseAligned = self._seekIntent = None
            self._localStateHold = self._retiredResume = None
            self._clearRemoteTarget()
            self._resetDrift()
            plan = self._planBase(owner, ident, peers, pos, speed, now)
            plan.update(t0=t0, t1=now)
            self._startPlan = plan
            self._startStatus("Waiting for players…")
            _log("together", "Sync start: prepare received; holding playback until decoder is ready")
            self._startTimer.start()
            self._advanceStart()
            return
        if not plan or (owner, ident) != (plan["owner"], plan["id"]) or name not in plan["peers"]:
            return
        if op == "ready" and owner == self._me and name != owner and plan["phase"] == "prepare":
            if msg.get("t0") != plan["t0"] or name in plan["samples"]:
                return
            t1, t2 = self._safeNumber(msg.get("t1"), -1e12, 1e12), self._safeNumber(msg.get("t2"), -1e12, 1e12)
            if t1 is not None and t2 is not None:
                m = measure(plan["t0"], t1, t2, now)
                if m:
                    plan["samples"][name] = m
                    _log("together", f"Sync start: ready ACK {len(plan['samples'])}/{len(plan['peers'])-1}; measured relay RTT {m[1]*1000:.0f} ms")
            self._advanceStart()
        elif op == "start" and owner == name and owner != self._me and plan["phase"] == "prepare" and plan["acked"]:
            deadlines = msg.get("deadlines")
            d = self._safeNumber(deadlines.get(self._me), now - START_MAX_LATE, now + 6.0) if isinstance(deadlines, dict) else None
            if d is None or set(deadlines) != set(plan["peers"]):
                return
            self._scheduleStart(plan, d)
            self._advanceStart()

    def _scheduleStart(self, plan, deadline):
        plan["phase"], plan["deadline"] = "scheduled", deadline
        self._startStatus("Starting together…")
        _log("together", f"Sync start: shared deadline armed in {max(0,deadline-time.monotonic())*1000:.0f} ms")

    def _advanceStart(self):
        plan = self._startPlan
        p = self._player
        if plan is None:
            return
        now = time.monotonic()
        if (self._state != "in" or p is None or p.property("idle") or
                self._currentPath() != plan["path"] or self._startPeers() != plan["peers"]):
            self._cancelStart(broadcast=True)
            return
        if self._st.get("spReady") and (self._waiting() or (plan["owner"] != self._me and not self._ready)):
            self._cancelStart(broadcast=True, text="Waiting for everyone to be ready")
            return
        if plan["phase"] == "prepare":
            if now > plan["expires"]:
                owner = plan["owner"] == self._me
                fallback = owner and not plan["samples"]
                if owner:
                    _log("together", f"Sync start: prepare timed out ({len(plan['samples'])}/{len(plan['peers'])-1} peer ACKs)")
                self._cancelStart(broadcast=owner, text=("Could not synchronize. Still paused; press Play again for standard start."
                                                        if fallback else "Could not synchronize. Still paused; try again when everyone is ready."))
                # A server which doesn't relay extensions must not trap Play forever.
                if fallback:
                    self._startFallbackUntil = now + 30
                return
            ready = self._preparePlayer(plan, now)
            if plan["owner"] != self._me:
                if ready and not plan["acked"]:
                    plan["acked"] = True
                    _log("together", "Sync start: local decoder ready; ACK sent")
                    self._sendControl("ready", plan, t0=plan["t0"], t1=plan["t1"], t2=now)
                return
            if not ready or any(n != self._me and n not in plan["samples"] for n in plan["peers"]):
                return
            deadline = now + lead_time([m[1] for m in plan["samples"].values()])
            deadlines = {n: deadline + plan["samples"][n][0] if n != self._me else deadline for n in plan["peers"]}
            self._scheduleStart(plan, deadline)
            self._sendControl("start", plan, deadlines=deadlines)
        else:
            if not self._pausedNow():
                self._remote(paused=True)
                p.setPaused(True)
                self._cancelStart(broadcast=True, text="Synchronized start canceled")
                return
            if self._isPlayerReady() and abs(self._positionNow() - plan["pos"]) > START_TOLERANCE + 0.1:
                self._cancelStart(broadcast=True, text="Playback position changed; synchronized start canceled")
                return
            if now >= plan["deadline"]:
                if not self._isPlayerReady() and now < plan["deadline"] + START_MAX_LATE:
                    return
                self._executeStart(plan, now)

    def _executeStart(self, plan, now):
        p = self._player
        if now > plan["deadline"] + START_MAX_LATE or not self._isPlayerReady():
            self._cancelStart(broadcast=True, pause=True, text="Player not ready for synchronized start")
            # Other players may already be running. Pause and realign through
            # ordinary Syncplay too, rather than leaving a stalled peer behind.
            p.setPaused(True)
            pos = self._positionNow()
            self._pauseAnchor = (self._lastFile, pos)
            self._remote(paused=True, pos=pos)
            self._sendState(doSeek=self._sameRoomTimeline(), local=True)
            return
        target = project_position(plan["pos"], plan["deadline"], now, plan["speed"])
        duration = self._durationNow()
        if duration and target >= duration - 0.05:
            self._cancelStart(broadcast=True, text="Video ended; synchronized start canceled")
            return
        own = plan["owner"] == self._me
        self._clearPlan()
        self._catch(0)
        self._remote(paused=False, pos=target)
        correction = target - self._positionNow()
        if abs(correction) > START_ALIGN:
            p.seekTo(target)
        p.setPaused(False)
        _log("together", f"Sync start: playback released {max(0,now-plan['deadline'])*1000:.0f} ms after local deadline"
             + (f"; aligned by {correction*1000:+.0f} ms" if abs(correction) > START_ALIGN else ""))
        self._setBaseline(False, target)
        self._startGrace = dict(plan, until=now + max(4.0, min(8.0, self._rtt + 3.0)))
        self._recentStart = dict(plan, until=now + 14)
        # Decoder startup/buffering can take longer than the timer; one bounded
        # correction once ready keeps a late player on the same media clock.
        self._startupCorrection = dict(plan, after=now + 0.8, until=now + 6)
        self._sentAt = 0
        if own:
            self._sendState(local=True)
        self.notice.emit("Playing together")

    def _correctStartup(self, now):
        c = self._startupCorrection
        if not c:
            return
        p = self._player
        if (now > c["until"] or p is None or p.property("idle") or
                self._currentPath() != c["path"] or (c.get("authority") and not self._sameTimeline(c["authority"]))
                or (c.get("peers") and self._startPeers() != c["peers"])):
            self._startupCorrection = None
            return
        if now < c["after"] or not self._isPlayerReady() or self._pausedNow():
            return
        self._startupCorrection = None
        target = project_position(c["pos"], c["deadline"], now, c["speed"])
        duration = self._durationNow()
        if duration and target >= duration - 0.05:
            return
        if target - self._positionNow() > 0.20:
            _log("together", f"Sync start: late decoder catch-up by {(target-self._positionNow())*1000:.0f} ms (one correction)")
            self._remote(paused=False, pos=target)
            p.seekTo(target)
            self._setBaseline(False, target)

    def _clearStartSession(self):
        # Keep a small set of retired tokens even across reconnects: replayed old
        # prepares cannot create a fresh timer in a room we just rejoined.
        self._startFallbackUntil = 0.0
        self._rttPings.clear()
        self._rtt, self._lastLatency, self._heard = 0.0, None, 0.0
        self._rttJitter = 0.0
        self._lastDriftSeek = -math.inf
        self._serverIgnore, self._clientIgnore = None, 0
        self._clearRemoteTarget()
        self._pauseAnchor = self._pauseAligned = self._seekIntent = self._seekCarry = None
        self._localStateHold = self._retiredResume = self._reference = None
        self._lastReady = False
        self._resetDrift()
        self._gap, self._by = None, ""
        self._where, self._behind = {}, {}
        self._displayWhere, self._displayGap = {}, None
        self._pace.clear()
        self._lastPaused, self._lastPos, self._lastFile = None, None, ""
        self._lastTick = time.monotonic()
        self._fileMsg = None
        self._fileAnnouncedAt = -math.inf
        self._sentAt, self._sentAs = 0.0, None

    # ------------------------------------------------------------ exactly where everyone is
    # The server only says where the person furthest back is. GoodMPV copies also tell each other their own
    # position: an extra field with the file they're playing, which the server passes on untouched. Only when
    # everyone in the room is on GoodMPV (regular Syncplay would announce the file again each time).
    def _beacon(self, force=False):
        p, now = self._player, time.monotonic()
        if (self._state != "in" or p is None or p.property("idle") or not self._fileMsg
                or self._startPlan or self._seekIntent or self._currentPath() != self._lastFile
                or not self._isPlayerReady()):
            return
        others = [u for n, u in self._users.items() if n != self._me]
        if not others or not all((u.get("features") or {}).get("goodmpv") for u in others):
            return
        paused = self._pausedNow()
        speed = p.speedNow()
        state = (paused, round(speed, 3))
        if not force and state == self._sentAs and now - self._sentAt < (BEACON if not paused else 10):
            return
        self._sentAt, self._sentAs = now, state
        # as it will be when it reaches the server
        at = self._positionNow() + (0 if paused else speed * self._rtt / 2)
        if not math.isfinite(at) or at < 0:
            return
        self._send({"Set": {"file": dict(self._fileMsg, goodmpv={"p": round(at, 3), "s": round(speed, 4), "x": paused})}})

    def _heardFrom(self, name, b):
        if name == self._me or not isinstance(b, dict):
            return
        try:
            pos, speed, paused = float(b["p"]), float(b["s"]), bool(b["x"])
        except (KeyError, TypeError, ValueError):
            return
        if 0 <= pos < 1e6 and 0 < speed <= 16:
            self._where[name] = (pos + (0 if paused else speed * self._rtt / 2), speed, paused, time.monotonic())

    def _posOf(self, name):
        """(position now, is it exact) or None."""
        now = time.monotonic()
        w = self._where.get(name)
        if w and now - w[3] < 25:
            return w[0] + (0 if w[2] else w[1] * (now - w[3]))
        if name == self._by and self._gap is not None and now - self._heard < 5:     # the one furthest back: from the server
            return self._player.property("position") - self._gap
        return None

    # ------------------------------------------------------------ participant display (never drives playback)
    @staticmethod
    def _displayDescriptor(file):
        """Fingerprint the advertised file, including the raw name (not its clean label)."""
        if not isinstance(file, dict):
            return None
        name = file.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 1024:
            return None
        try:
            d, size = file.get("duration", 0), file.get("size", 0)
            if isinstance(d, bool) or isinstance(size, bool):
                return None
            duration, size_int = float(d or 0), int(size or 0)
            if not 0 <= duration < 1e7 or not 0 <= size_int < 2**63:
                return None
            if isinstance(size, float) and size != size_int:
                return None
            return name, size_int, duration
        except (TypeError, ValueError, OverflowError):
            return None

    def _displayLocalFile(self):
        if not self._localMediaCurrent():
            return None
        key = self._displayDescriptor(self._fileMsg)
        return key if key and key[0] == os.path.basename(self._lastFile) else None

    def _displayComparable(self, local, remote):
        """Return (comparable, estimate). Logical matches are NOT exact file matches."""
        if not local or not remote:
            return False, False
        ln, ls, ld = local
        rn, rs, rd = remote
        if not ld or not rd or abs(ld - rd) > 0.5:
            return False, False
        if self._sameFile(dict(name=ln, size=ls, duration=ld), dict(name=rn, size=rs, duration=rd)):
            return True, False
        same = same_media(describe_media(ln), describe_media(rn))
        return bool(same), bool(same)

    def _forgetDisplay(self, name):
        self._displayWhere.pop(name, None)
        if self._displayGap and self._displayGap[0] == name:
            self._displayGap = None

    def _pruneDisplay(self):
        for name, sample in list(self._displayWhere.items()):
            f = (self._users.get(name) or {}).get("file")
            if self._displayDescriptor(f) != sample[0]:
                self._forgetDisplay(name)
            elif time.monotonic() - sample[4] >= DISPLAY_FRESH:
                self._displayWhere.pop(name, None)
        if self._displayGap:
            name, local, peer, stamp = self._displayGap[:4]
            if (self._displayDescriptor((self._users.get(name) or {}).get("file")) != peer
                    or self._displayLocalFile() != local or time.monotonic() - stamp >= 5):
                self._displayGap = None

    def _updateDisplay(self, name, file):
        """A live independent beacon certifies its own file only; List is not a clock sample."""
        if name == self._me:
            return
        key = self._displayDescriptor(file)
        previous = self._displayDescriptor((self._users.get(name) or {}).get("file"))
        if not key or previous != key:
            self._forgetDisplay(name)
        if not key:
            return
        if "goodmpv" not in file:
            # Explicit Set.file may reopen an identical-looking file. It does
            # not certify a position; unlike routine List, retire old samples.
            self._forgetDisplay(name)
            return
        b = file.get("goodmpv")
        if not isinstance(b, dict):
            self._forgetDisplay(name)
            return
        # Control messages may change pause/play state before the next live
        # independent beacon; do not project a pre-control playing sample.
        if "sync" in b:
            self._forgetDisplay(name)
            return
        try:
            if isinstance(b.get("p"), bool) or isinstance(b.get("s"), bool) or type(b.get("x")) is not bool:
                raise ValueError
            pos, speed, paused = float(b["p"]), float(b["s"]), b["x"]
            if not (0 <= pos < 1e6 and 0 < speed <= 16):
                raise ValueError
            if key[2] and pos > key[2] + 1.0:
                raise ValueError
        except (KeyError, TypeError, ValueError, OverflowError):
            self._forgetDisplay(name)
            return
        if not paused:
            pos += speed * self._rtt / 2
        if not math.isfinite(pos):
            self._forgetDisplay(name)
            return
        if name not in self._displayWhere:
            _log("together", "Peer playback time received (display only)")
        self._displayWhere[name] = (key, pos, speed, paused, time.monotonic())

    def _recordDisplayGap(self):
        # Standard Syncplay supplies only the room's reference player, not
        # independent clocks. Scope this fallback to the two current exact files.
        name, local = self._by, self._displayLocalFile()
        peer = self._displayDescriptor((self._users.get(name) or {}).get("file"))
        exact = local and peer and self._sameFile(
            dict(zip(("name", "size", "duration"), local)),
            dict(zip(("name", "size", "duration"), peer)))
        ref = self._reference
        self._displayGap = ((name, local, peer, ref[3], ref[0], ref[1], ref[2]) if name != self._me
                            and exact and ref and ref[3] == self._heard else None)

    def _displayPosition(self, name, key, local, mine, now):
        sample = self._displayWhere.get(name)
        if sample:
            if sample[0] == key and 0 <= now - sample[4] < DISPLAY_FRESH:
                _, pos, speed, paused, stamp = sample
                pos += 0 if paused else speed * (now - stamp)
                duration = key[2]
                return min(pos, duration) if duration else pos, False
            self._forgetDisplay(name)
        gap = self._displayGap
        if (gap and gap[:3] == (name, local, key) and 0 <= now - gap[3] < 5):
            pos = gap[4] + (0 if gap[5] else gap[6] * (now-gap[3]))
            if math.isfinite(pos):
                return min(max(0., pos), key[2]), True
        return None, False

    @Slot(result="QVariantMap")
    def clocks(self):
        """Absolute participant timers, with relative gaps only for comparable media."""
        out, p = {}, self._player
        if self._state != "in":
            return out
        self._pruneDisplay()
        now, local = time.monotonic(), self._displayLocalFile()
        mine = None
        if p is not None and not p.property("idle"):
            try:
                v = float(p.property("position"))
                if 0 <= v < 1e6:
                    mine = v
            except (ValueError, TypeError, OverflowError):
                pass
        for name, u in self._users.items():
            if name == self._me:
                out[name] = {"t": _exact(mine) if mine is not None else "-", "d": "", "s": 0.,
                             "comparable": mine is not None and bool(local), "estimated": False}
                continue
            key = self._displayDescriptor(u.get("file"))
            pos, gap_estimate = self._displayPosition(name, key, local, mine, now)
            comparable, estimated = self._displayComparable(local, key)
            comparable = comparable and mine is not None and pos is not None
            if not comparable:
                out[name] = {"t": _exact(pos) if pos is not None else "-", "d": "", "s": 0.,
                             "comparable": False, "estimated": False}
                continue
            d = pos - mine
            estimated = estimated or gap_estimate
            detail = "in step with you" if abs(d) < 0.15 else f"{abs(d):.1f} s {'ahead of' if d > 0 else 'behind'} you"
            prefix = ("≈ " if abs(d) < 0.15 else "≈") if estimated else ""
            out[name] = {"t": _exact(pos), "s": round(d, 2), "d": prefix + detail,
                         "comparable": True, "estimated": estimated}
        return out

    def _fellBehind(self, by, gap, still):
        """Say it once when someone drops well behind, not while paused or right after a jump."""
        if still:
            self._behind = {n: v for n, v in self._behind.items() if v is True}      # already said: not again for the same gap
            return
        now = time.monotonic()
        if by and by != self._me:
            who = by
            if not self._sameTimeline(by):
                return
        else:                                            # it's you: how far ahead is the person furthest ahead?
            mine = self._positionNow()
            others = []
            for n, u in self._users.items():
                if n == self._me or not self._sameTimeline(n):
                    continue
                # The independent display sample is descriptor-bound; unlike
                # legacy username-only beacons, a previous file can't warn.
                key = self._displayDescriptor(u.get("file"))
                value, _ = self._displayPosition(n, key, None, None, now)
                if value is not None:
                    others.append(value)
            who, gap = self._me, max([o - mine for o in others], default=0.0)
        for n in [n for n in self._behind if n != who]:
            del self._behind[n]
        if gap < TOGETHER:
            self._behind.pop(who, None)
        elif gap >= BEHIND and self._behind.get(who) is not True:
            since = self._behind.setdefault(who, now)
            if now - since >= 1.5:
                self._behind[who] = True
                self.notice.emit(("You’re falling behind" if who == self._me else f"{who} is falling behind") + f" · {gap:.0f} s")

    _fileMsg = None

    def _sendFile(self):
        p = self._player
        if p is None or p.property("idle"):
            return
        path = self._currentPath()
        if not path:
            return
        duration = self._durationNow()
        old_duration = self._safeNumber((self._fileMsg or {}).get("duration"), .001, 1e7)
        if path != self._lastFile or (duration and (not old_duration or abs(duration-old_duration) > .5)):
            self._cancelStart(broadcast=True)
            self._clearRemoteTarget()
            self._pauseAnchor = self._pauseAligned = self._seekIntent = self._seekCarry = None
            self._localStateHold = self._retiredResume = self._reference = None
            self._lastReady = False
            self._lastDriftSeek = -math.inf
            self._where.clear()
            self._gap = None
            self._setBaseline(self._pausedNow(), self._positionNow())
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        self._lastFile = path
        self._fileMsg = {"name": os.path.basename(path), "duration": float(duration or 0), "size": size}
        self._fileAnnouncedAt = time.monotonic()
        self._send({"Set": {"file": self._fileMsg}})
        self.changed.emit()

    # ------------------------------------------------------------ watching the local player
    def _tick(self):
        p = self._player
        now = time.monotonic()
        if now - self._heard > QUIET or (self._catching and not self._sameTimeline(self._by)):
            self._resetDrift()
        if p is None or p.property("idle"):
            self._cancelStart(broadcast=True)
            self._clearRemoteTarget()
            self._pauseAnchor = self._pauseAligned = self._seekIntent = self._seekCarry = None
            self._localStateHold = self._retiredResume = self._reference = None
            self._lastReady = False
            self._lastPaused = self._lastPos = None
            self._lastTick = now
            return
        current = self._currentPath()
        if not current:
            self._cancelStart(broadcast=True)
            self._clearRemoteTarget()
            self._pauseAnchor = self._pauseAligned = self._seekIntent = self._seekCarry = None
            self._localStateHold = self._retiredResume = self._reference = None
            self._lastReady = False
            return
        duration = self._durationNow()
        advertised = self._safeNumber((self._fileMsg or {}).get("duration"), .001, 1e7)
        if duration and (current != self._lastFile or not advertised):
            self._sendFile()
        elif (duration and advertised and abs(duration-advertised) > .5
              and (self._fileMsg or {}).get("size", 0) > 0 and self._isPlayerReady()
              and now-self._fileAnnouncedAt >= 3.0):
            self._sendFile()
        if current != self._lastFile:
            return
        if self._advanceSeek(now):
            return
        self._seekCarry = None   # no corresponding synchronous user-seek callback
        had_plan = self._startPlan is not None
        self._advanceStart()
        if had_plan:
            return
        if self._startGrace and now >= self._startGrace["until"]:
            self._startGrace = None
        if self._recentStart and now >= self._recentStart["until"]:
            self._recentStart = None
        self._correctStartup(now)
        paused, pos = self._pausedNow(), self._positionNow()
        if not math.isfinite(pos) or pos < 0:
            return
        elapsed = max(0.0, now - self._lastTick)
        delta = pos - (self._lastPos if self._lastPos is not None else pos)
        expected = 0 if paused or self._lastPaused else elapsed * p.speedNow()
        settling = self._activeSettle(now)
        ready = self._isPlayerReady()
        was_ready = self._lastReady
        self._lastReady = ready
        ours = (ready and was_ready and now > self._remoteUntil and settling is None
                and self._startGrace is None and self._startupCorrection is None)
        if not ready or paused:
            self._resetDrift()
        if ours and self._lastPaused is not None and paused != self._lastPaused:
            waiting = [n for n, u in self._users.items() if not u.get("isReady", True) and n != self._me]
            if not paused and self._st.get("spReady") and waiting:
                p.setPaused(True)
                self._remoteUntil = now + 0.5
                self._note("Waiting for " + ", ".join(waiting) + " to be ready.")
                self._setBaseline(True, self._positionNow())
                return
            self._cancelStart(broadcast=True, pause=paused)
            self._pauseAnchor = (self._lastFile, pos) if paused else None
            self._remote(paused=paused, pos=pos)
            self._sendState(doSeek=self._sameRoomTimeline(), local=True)
        elif (ours and self._lastPos is not None and elapsed < 2.0
              and (delta < -SEEK_JUMP or delta > expected + SEEK_JUMP)):
            # A player-originated jump that did not go through the user-seek hook.
            self._cancelStart(broadcast=True)
            self._pauseAnchor = (self._lastFile, pos) if paused else None
            if self._sameRoomTimeline():
                self._remote(paused=paused, pos=pos)
                self._sendState(doSeek=True, local=True)
            self._sentAt = 0.0
        self._lastPaused, self._lastPos, self._lastTick = paused, pos, now
        self._beacon()
