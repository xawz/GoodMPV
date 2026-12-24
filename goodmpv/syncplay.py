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
from .sync_display import describe_media, same_media

VERSION, REAL_VERSION = "1.2.255", "1.7.3"
SERVERS = ["syncplay.pl:8999", "syncplay.pl:8998", "syncplay.pl:8997", "syncplay.pl:8996", "syncplay.pl:8995"]
SEEK_JUMP = 2.0        # a jump bigger than this (seconds) counts as a seek
DEBUG = bool(os.environ.get("GOODMPV_SPDEBUG"))
STEADY, SLOW = 0.98, 0.965   # the others must really play this fast for a small slowdown to help / below this it can't
QUIET = 10.0           # no word from the server for this long: back to normal speed
BEHIND, TOGETHER = 3.0, 1.5  # "falling behind" is said at this many seconds, and again only after being this close
BEACON = 3.0           # how often GoodMPV copies tell each other exactly where they are
DRIFT = 5.0            # out of step by more than this -> jump back in line
PREPARE_TIMEOUT = 12.0
START_ALIGN = 0.20
START_TOLERANCE = 0.30
READY_STABLE = 0.18
START_MAX_LATE = 5.0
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
        self._sock.connected.connect(self._onConnected)
        self._sock.readyRead.connect(self._onRead)
        self._sock.disconnected.connect(self._onDisconnected)
        self._sock.errorOccurred.connect(self._onSockError)
        self._buf = b""
        self._state = "off"          # off | connecting | in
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
        self._heard = 0.0            # when the server last told us where the room is
        self._gap = None             # seconds ahead of the person furthest back (None = not known)
        self._by = ""                # who that is
        self._pace = Pace()          # how fast they really play
        self._slowAt = None          # since when they play slower than normal
        self._slowNote = False       # already written in the room's log
        self._behind = {}            # who is falling behind -> since when (True once it was said)
        self._where = {}             # name -> (position, speed, paused, when): what other GoodMPVs tell us
        self._displayWhere = {}      # name -> (advertised file descriptor, pos, speed, paused, when)
        self._displayGap = None      # descriptor-bound legacy server fallback (display only)
        self._sentAt, self._sentAs = 0.0, None
        self._remoteUntil = 0.0      # ignore local changes we caused ourselves until this time
        self._remoteSettle = None
        self._lastPaused = None
        self._lastPos = None
        self._lastTick = time.monotonic()
        self._lastFile = ""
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
                        "displayTitle": title, "comparable": comparable,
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
        self._setStatus("ok" if self._state == "in" else ("busy" if self._state == "connecting" else "error"), text)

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
        except ValueError:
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
        self._set("connecting", f"Connecting to {host}…")
        self._sock.connectToHost(host, port)

    @Slot()
    def leave(self, quiet=False):
        was = self._state != "off"
        self._cancelStart(broadcast=was)
        self._clearStartSession()
        self._catch(0)
        self._watch.stop(); self._listTimer.stop()
        if self._sock.state() != QAbstractSocket.UnconnectedState:
            self._sock.abort()
        self._users = {}
        self._buf = b""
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
    def _send(self, msg):
        if self._sock.state() == QAbstractSocket.ConnectedState:
            if DEBUG:
                print(f"[{self._me}] >>", json.dumps(msg), flush=True)
            self._sock.write(json.dumps(msg).encode() + b"\r\n")

    def _onConnected(self):
        hello = {"username": self._me, "room": {"name": self._room}, "version": VERSION, "realversion": REAL_VERSION,
                 "features": {"sharedPlaylists": False, "chat": True, "featureList": True, "readiness": True, "managedRooms": False, "goodmpv": 3}}
        pw = str(self._st.get("spPass") or "")
        if pw:
            hello["password"] = hashlib.md5(pw.encode()).hexdigest()
        self._send({"Hello": hello})

    def _onRead(self):
        self._buf += bytes(self._sock.readAll())
        while b"\n" in self._buf:
            line, self._buf = self._buf.split(b"\n", 1)
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if DEBUG:
                print(f"[{self._me}] <<", line.decode(errors="replace"), flush=True)
            for kind, body in msg.items():
                fn = getattr(self, "_msg" + kind, None)
                if fn:
                    try:
                        fn(body)
                    except Exception as e:      # a strange message must not break the room
                        print("GoodMPV syncplay:", kind, e)

    def _onDisconnected(self):
        self._cancelStart()
        self._clearStartSession()
        self._catch(0)               # nobody to catch up with any more
        if self._state != "off":
            self._watch.stop(); self._listTimer.stop()
            self._users = {}
            self._set("off", "Disconnected from the server.")
            self.notice.emit("Disconnected from Watch together")
            self._event("Watch together disconnected")

    def _onSockError(self, err):
        if self._state == "connecting":
            self._set("off", "Couldn't connect: " + self._sock.errorString())

    # ------------------------------------------------------------ protocol messages
    def _msgHello(self, body):
        self._me = body.get("username", self._me)
        self._room = (body.get("room") or {}).get("name", self._room)
        self._set("in", "")
        self._lastPaused = self._player.property("paused") if self._player else None
        self._lastPos = self._player.property("position") if self._player else None
        self._lastTick = time.monotonic()
        self._lastFile = ""
        self._watch.start(); self._listTimer.start()
        self._send({"Set": {"ready": {"isReady": True, "manuallyInitiated": False}}})
        self._send({"List": None})
        self._sendFile()
        self._event(f"Joined room {self._room}")

    def _msgError(self, body):
        m = (body or {}).get("message", "Server error") if isinstance(body, dict) else str(body)
        self.leave(quiet=True)
        self._set("off", m)
        self._event("Watch together: " + m)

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
                if (self._startPlan or self._recentStart) and not self._sameFile(self._fileMsg, f):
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
        if p is None or p.property("idle"):
            self._catch(0)
            self._gap = None
            return
        by = ps.get("setBy") or ""
        pos = float(ps.get("position") or 0.0)
        paused = bool(ps.get("paused"))
        if not math.isfinite(pos) or pos < 0:
            return
        if not paused:
            pos += self._rtt / 2 * p.speedNow()
        mine = float(p.property("position"))
        now = time.monotonic()
        do_seek = bool(ps.get("doSeek"))
        if do_seek:
            self._cancelStart()
        elif self._startPlan is not None:
            # Ordinary snapshots (including delayed pre-pause snapshots) cannot
            # start a prepared peer early. A forced resume received without a
            # commit means an external/legacy action has superseded our intent.
            if self._startPlan["phase"] == "prepare" and forced and not paused:
                self._cancelStart()
            else:
                return
        elif self._startGrace is not None:
            if now >= self._startGrace["until"]:
                self._startGrace = None
            elif paused:
                return  # a server snapshot sent before the coordinated resume
            else:
                projected = project_position(self._startGrace["pos"], self._startGrace["deadline"], now, self._startGrace["speed"])
                # The server is now playing our scheduled timeline; later pauses
                # are authoritative rather than stale pre-start heartbeats.
                if abs(pos - projected) < 1.2:
                    self._startGrace = None
        self._heard, self._by, self._gap = now, by, mine - pos
        if paused or ps.get("doSeek"):
            self._pace.clear()
        else:
            self._pace.add(now, pos, (by, self._lastFile))
        self._fellBehind(by, mine - pos, paused or bool(ps.get("doSeek")))
        if by and by != self._me:
            transition = paused != self._pausedNow()
            same_name = (self._users.get(by, {}).get("file") or {}).get("name") == os.path.basename(self._lastFile)
            align = do_seek or (transition and same_name and abs(mine - pos) > START_ALIGN)
            if align or transition:
                self._startupCorrection = None
                self._remote(paused=paused, pos=pos if align else None)
                if transition and paused:
                    p.setPaused(True)
                if align:
                    if transition and not paused:
                        _log("together", f"Sync start: standard remote resume aligned by {(pos-mine)*1000:+.0f} ms")
                    p.seekTo(pos)
                    if do_seek:
                        self._event(f"{by} jumped to {_fmt(pos)}")
                if transition and not paused:
                    p.setPaused(False)
                    if same_name:
                        self._startupCorrection = {"pos": pos, "deadline": now, "speed": p.speedNow(), "path": self._lastFile,
                                                   "after": now + 0.8, "until": now + 6}
                self._setBaseline(paused, pos if align else mine)
                self._catch(0)
                if transition:
                    self._event(f"{by} {'paused' if paused else 'resumed'}")
                return
        if ps.get("doSeek") or not by or by == self._me:
            self._catch(0)
            return
        diff = mine - pos                     # > 0: I'm ahead of the room
        if diff > DRIFT and self._st.get("spRewind"):
            self._remote(pos=pos)
            p.seekTo(pos)
            self._note(f"{by} fell behind · jumped back to {_fmt(pos)}.")
            self.notice.emit(f"{by} fell behind · back {diff:.0f} s to {_fmt(pos)}")
            self._catch(0)
        elif diff < -DRIFT:
            self._remote(pos=pos)
            p.seekTo(pos)
            self._event(f"Back in step with {by}")
            self._catch(0)
        elif paused or not self._st.get("spCatch") or abs(diff) < 0.3:
            self._catch(0)
        else:
            # Slowing down only closes the gap when they play at normal speed. Someone whose video runs
            # slow would keep us slow for the whole episode: then play normally.
            real = self._pace.speed()
            if real is not None and real < SLOW:
                self._catch(0)
                self._slowAt = self._slowAt or now
                if now - self._slowAt > 20 and not self._slowNote:
                    self._slowNote = True
                    self._note(f"{by}'s video is playing slower than normal ({real:.2f}×), so you can drift apart.")
            else:
                self._slowAt = None
                if self._catching:
                    if diff * self._catching > 0:        # went past each other
                        self._catch(0)
                elif abs(diff) > 0.5 and real is not None and real >= STEADY:
                    self._catch(-1 if diff > 0 else 1)

    _catching = 0

    def _catch(self, direction):
        """Nudge the speed a little (±5 %) to drift back in step instead of jumping."""
        p = self._player
        if p is None or direction == self._catching:
            return
        try:
            p.setNudge(1 + 0.05 * direction)
        except Exception:
            return
        self._catching = direction

    def debug(self):
        """For the debug console: None outside a room, else how it stands with the others."""
        if self._state != "in":
            return None
        return {"gap": self._gap, "mine": not self._by or self._by == self._me, "pace": self._pace.speed(),
                "nudge": self._catching}

    def _remote(self, paused=None, pos=None):
        """We're applying the room's change: report the target state until mpv has caught up."""
        now = time.monotonic()
        self._remoteUntil = now + 0.8
        self._forcedPaused = paused
        self._forcedPos = (pos, now) if pos is not None else None
        # Exact decoder seeks can take longer than the ordinary echo window.
        self._remoteSettle = (pos, now, bool(paused) if paused is not None else self._pausedNow(),
                              self._player.speedNow(), now + 8.0) if pos is not None else None

    def _reported(self):
        p = self._player
        now = time.monotonic()
        paused, pos = bool(p.property("paused")), float(p.property("position"))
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
        if not idle:
            paused, pos = self._reported()
            state["playstate"] = {"position": pos, "paused": paused}
            if doSeek:
                state["playstate"]["doSeek"] = True
        if local:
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

    def _roomPeers(self):
        return tuple(sorted(n for n in self._users if n != self._me))

    def _startPeers(self):
        peers = self._roomPeers()
        # A stock managed room has server-side controller authorization. Never
        # circumvent it by coordinating through the advisory file extension.
        if self._room.startswith("+") or not peers or len(peers) > 15 or not self._fileMsg:
            return ()
        if any(not self._supportsStart(self._users[n]) or
               not self._sameFile(self._fileMsg, self._users[n].get("file")) for n in peers):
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
            self._sendControl("cancel", active, pause=bool(pause))
        if plan:
            _log("together", "Sync start: " + (text or "canceled before playback (room, file or playback intent changed)"))
        elif recent and pause:
            _log("together", "Sync start: explicit pause canceled the recent synchronized playback")
        if text and active:
            self.notice.emit(text)
        self._startupCorrection = None

    def _disruptRequested(self):
        """A user seek, speed/file change or stop invalidates a prepared start."""
        self._cancelStart(broadcast=True, text="Synchronized start canceled")
        self._remoteUntil = 0.0
        self._remoteSettle = None
        self._forcedPaused = self._forcedPos = None

    def _setBaseline(self, paused, pos):
        self._lastPaused, self._lastPos, self._lastTick = paused, pos, time.monotonic()

    def _normalToggle(self, paused):
        pos = self._positionNow()
        p = self._player
        self._catch(0)
        self._remote(paused=paused, pos=pos)
        p.setPaused(paused)
        self._setBaseline(paused, pos)
        # Legacy clients otherwise merely unpause wherever they happen to be.
        self._sendState(doSeek=not paused, local=True)
        self._sentAt = 0.0

    def _toggleRequested(self):
        p = self._player
        if self._state != "in" or p is None or p.property("idle"):
            return False
        if self._startPlan:
            self._cancelStart(broadcast=True, text="Synchronized start canceled")
            return True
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
        if p.property("path") != self._lastFile:
            self._sendFile()
        peers = self._startPeers()
        if not peers or time.monotonic() < self._startFallbackUntil:
            why = ("managed room" if self._room.startswith("+") else
                   "previous coordinated prepare timed out" if time.monotonic() < self._startFallbackUntil else
                   "no other participants" if not self._roomPeers() else "mixed client versions or different/unconfirmed media")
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
        pos, speed = self._positionNow(), float(p.speedNow())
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
            f = float(value)
            return f if math.isfinite(f) and lo <= f <= hi else None
        except (ValueError, TypeError, OverflowError):
            return None

    def _receiveSync(self, name, f):
        if self._player is None or self._player.property("idle") or name == self._me or self._state != "in" or name not in self._users or not self._supportsStart(self._users[name]):
            return
        b = (f or {}).get("goodmpv")
        msg = b.get("sync") if isinstance(b, dict) else None
        if not isinstance(msg, dict) or msg.get("v") != 1 or not self._sameFile(self._fileMsg, f):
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
                if msg.get("pause") is True and not self._pausedNow():
                    self._remote(paused=True)
                    self._player.setPaused(True)
                    self._setBaseline(True, self._positionNow())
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
            pos = self._safeNumber(msg.get("pos"), 0, float(p.property("duration") or 0))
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
                p.property("path") != plan["path"] or self._startPeers() != plan["peers"]):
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
            self._remote(paused=True, pos=self._positionNow())
            p.setPaused(True)
            self._sendState(doSeek=True, local=True)
            return
        target = project_position(plan["pos"], plan["deadline"], now, plan["speed"])
        duration = float(p.property("duration") or 0)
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
                p.property("path") != c["path"]):
            self._startupCorrection = None
            return
        if now < c["after"] or not self._isPlayerReady() or self._pausedNow():
            return
        self._startupCorrection = None
        target = project_position(c["pos"], c["deadline"], now, c["speed"])
        duration = float(p.property("duration") or 0)
        if duration and target >= duration - 0.05:
            return
        if target - self._positionNow() > 0.4:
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
        self._serverIgnore, self._clientIgnore = None, 0
        self._remoteUntil = 0.0
        self._remoteSettle = None
        self._forcedPaused = self._forcedPos = None
        self._gap, self._by = None, ""
        self._where, self._behind = {}, {}
        self._displayWhere, self._displayGap = {}, None
        self._pace.clear()
        self._lastPaused, self._lastPos, self._lastFile = None, None, ""
        self._lastTick = time.monotonic()
        self._fileMsg = None
        self._sentAt, self._sentAs = 0.0, None

    # ------------------------------------------------------------ exactly where everyone is
    # The server only says where the person furthest back is. GoodMPV copies also tell each other their own
    # position: an extra field with the file they're playing, which the server passes on untouched. Only when
    # everyone in the room is on GoodMPV (regular Syncplay would announce the file again each time).
    def _beacon(self, force=False):
        p, now = self._player, time.monotonic()
        if self._state != "in" or p is None or p.property("idle") or not self._fileMsg or self._startPlan:
            return
        others = [u for n, u in self._users.items() if n != self._me]
        if not others or not all((u.get("features") or {}).get("goodmpv") for u in others):
            return
        paused = bool(p.property("paused"))
        speed = p.speedNow()
        state = (paused, round(speed, 3))
        if not force and state == self._sentAs and now - self._sentAt < (BEACON if not paused else 10):
            return
        self._sentAt, self._sentAs = now, state
        # as it will be when it reaches the server
        at = float(p.property("position")) + (0 if paused else speed * self._rtt / 2)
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
        p = self._player
        if p is None or p.property("idle") or not self._lastFile or p.property("path") != self._lastFile:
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
            name, local, peer, stamp = self._displayGap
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
        self._displayGap = ((name, local, peer, self._heard) if name != self._me
                            and exact and self._gap is not None and math.isfinite(self._gap) else None)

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
        if (gap and gap[:3] == (name, local, key) and self._gap is not None and math.isfinite(self._gap)
                and mine is not None and 0 <= now - gap[3] < 5):
            pos = max(0., mine - self._gap)
            return min(pos, key[2]), True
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
            if ((self._users.get(by) or {}).get("file") or {}).get("name") != os.path.basename(self._lastFile):
                return
        else:                                            # it's you: how far ahead is the person furthest ahead?
            mine = float(self._player.property("position"))
            others = [self._posOf(n) for n in self._users if n != self._me and n in self._where
                      and (self._users[n].get("file") or {}).get("name") == os.path.basename(self._lastFile)]
            who, gap = self._me, max([o - mine for o in others if o is not None], default=0.0)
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
        path = p.property("path")
        if path != self._lastFile:
            self._cancelStart(broadcast=True)
            self._pace.clear()
            self._where.clear()
            self._gap = None
            self._setBaseline(bool(p.property("paused")), float(p.property("position")))
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        self._lastFile = path
        self._fileMsg = {"name": os.path.basename(path), "duration": float(p.property("duration") or 0), "size": size}
        self._send({"Set": {"file": self._fileMsg}})
        self.changed.emit()

    # ------------------------------------------------------------ watching the local player
    def _tick(self):
        p = self._player
        now = time.monotonic()
        if self._catching and now - self._heard > QUIET:
            self._catch(0)
        if p is None or p.property("idle"):
            self._cancelStart(broadcast=True)
            self._lastPaused = self._lastPos = None
            self._lastTick = now
            return
        if p.property("duration") and (p.property("path") != self._lastFile or not (self._fileMsg or {}).get("duration")):
            self._sendFile()
        had_plan = self._startPlan is not None
        self._advanceStart()
        if had_plan:
            return
        if self._startGrace and now >= self._startGrace["until"]:
            self._startGrace = None
        if self._recentStart and now >= self._recentStart["until"]:
            self._recentStart = None
        self._correctStartup(now)
        paused, pos = bool(p.property("paused")), float(p.property("position"))
        elapsed = max(0.0, now - self._lastTick)
        delta = pos - (self._lastPos if self._lastPos is not None else pos)
        expected = 0 if paused or self._lastPaused else elapsed * p.speedNow()
        settling = self._remoteSettle
        if settling:
            target, stamp, was_paused, speed, expiry = settling
            wanted = target if was_paused else project_position(target, stamp, now, speed)
            if now >= expiry or (self._isPlayerReady() and abs(pos - wanted) < 0.6):
                self._remoteSettle = None
        ours = (now > self._remoteUntil and settling is None and self._startGrace is None
                and self._startupCorrection is None and self._isPlayerReady())
        if ours and self._lastPaused is not None and paused != self._lastPaused:
            waiting = [n for n, u in self._users.items() if not u.get("isReady", True) and n != self._me]
            if not paused and self._st.get("spReady") and waiting:
                p.setPaused(True)                      # only start when everyone is ready
                self._remoteUntil = now + 0.5
                self._note("Waiting for " + ", ".join(waiting) + " to be ready.")
                self._lastPaused, self._lastPos, self._lastTick = True, pos, now
                return
            self._cancelStart(broadcast=True, pause=paused)
            self._sendState(doSeek=not paused, local=True)
        elif (ours and self._lastPos is not None and elapsed < 2.0 and
              (delta < -SEEK_JUMP or delta > expected + SEEK_JUMP)):
            self._cancelStart(broadcast=True)
            self._sendState(doSeek=True, local=True)
            self._sentAt = 0.0                             # tell the others at once
        self._lastPaused, self._lastPos, self._lastTick = paused, pos, now
        self._beacon()
