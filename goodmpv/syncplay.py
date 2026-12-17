"""Watch together: a Syncplay client (protocol compatible with Syncplay 1.7 servers and clients).

Messages are JSON objects, one per line, over TCP. Flow:
  -> Hello {username, room, version, realversion, features}
  <- Hello (welcome, motd)
  <-> State {playstate {position, paused, doSeek, setBy}, ping {...}, ignoringOnTheFly {...}}
  <-> Set {file | user | ready}, List, Chat, Error
Pause / seek in GoodMPV is sent to the room, and the room's pause / seek is applied here.
"""
from __future__ import annotations

import hashlib
import json
import os
import time

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot
from PySide6.QtNetwork import QAbstractSocket, QTcpSocket

from .pace import Pace

VERSION, REAL_VERSION = "1.2.255", "1.7.3"
SERVERS = ["syncplay.pl:8999", "syncplay.pl:8998", "syncplay.pl:8997", "syncplay.pl:8996", "syncplay.pl:8995"]
SEEK_JUMP = 2.0        # a jump bigger than this (seconds) counts as a seek
DEBUG = bool(os.environ.get("GOODMPV_SPDEBUG"))
STEADY, SLOW = 0.98, 0.965   # the others must really play this fast for a small slowdown to help / below this it can't
QUIET = 10.0           # no word from the server for this long: back to normal speed
BEHIND, TOGETHER = 3.0, 1.5  # "falling behind" is said at this many seconds, and again only after being this close
BEACON = 3.0           # how often GoodMPV copies tell each other exactly where they are
DRIFT = 5.0            # out of step by more than this -> jump back in line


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
        self._sentAt, self._sentAs = 0.0, None
        self._remoteUntil = 0.0      # ignore local changes we caused ourselves until this time
        self._lastPaused = None
        self._lastPos = None
        self._lastTick = time.monotonic()
        self._lastFile = ""
        self._watch = QTimer(self, interval=250)
        self._watch.timeout.connect(self._tick)
        self._listTimer = QTimer(self, interval=10000)
        self._listTimer.timeout.connect(lambda: self._send({"List": None}))

    # ------------------------------------------------------------ properties
    def _stateP(self): return self._state
    state = Property(str, _stateP, notify=changed)
    def _roomP(self): return self._room
    room = Property(str, _roomP, notify=changed)
    def _statusP(self): return self._status
    status = Property(str, _statusP, notify=changed)

    def _usersP(self):
        out = []
        for name, u in sorted(self._users.items(), key=lambda kv: (kv[0] != self._me, kv[0].lower())):
            f = u.get("file") or {}
            out.append({"name": name, "me": name == self._me, "file": f.get("name", ""),
                        "same": bool(f.get("name")) and f.get("name") == os.path.basename(self._lastFile),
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
                 "features": {"sharedPlaylists": False, "chat": True, "featureList": True, "readiness": True, "managedRooms": False, "goodmpv": 2}}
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
        users = {}
        for _room, members in (body or {}).items():
            for name, info in (members or {}).items():
                users[name] = info or {}
        self._users = users
        self.changed.emit()

    def _msgSet(self, body):
        ask, quiet = False, bool(body.get("user")) and len(body) == 1
        for name, info in (body.get("user") or {}).items():
            ev = (info or {}).get("event") or {}
            if ev.get("joined") and name != self._me:
                self._event(f"{name} joined the room")
                self.notice.emit(f"{name} joined")
                self._note(f"{name} joined.")
            if ev.get("left"):
                self._event(f"{name} left the room")
                self.notice.emit(f"{name} disconnected")
                self._where.pop(name, None); self._behind.pop(name, None)
                self._note(f"{name} left.")
                if self._st.get("spLeave") and self._player is not None and not self._player.property("idle") \
                        and not self._player.property("paused"):
                    self._player.setPaused(True)
                    self._note(f"Paused because {name} left.")
                self._users.pop(name, None)
                ask = True
            elif "file" in (info or {}) and name in self._users:
                f = info["file"] or {}
                self._heardFrom(name, f.get("goodmpv"))
                was = self._users[name].get("file") or {}
                self._users[name]["file"] = f
                if was.get("name") == f.get("name"):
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
        if ping.get("clientLatencyCalculation"):
            self._rtt = max(0.0, time.time() - float(ping["clientLatencyCalculation"]))
        ign = body.get("ignoringOnTheFly") or {}
        if "server" in ign:
            self._serverIgnore = ign["server"]
            self._clientIgnore = 0
        elif "client" in ign and ign["client"] == self._clientIgnore:
            self._clientIgnore = 0
        ps = body.get("playstate")
        if ps and self._clientIgnore == 0:
            self._applyRemote(ps)
        self._sendState()

    def _applyRemote(self, ps):
        p = self._player
        if p is None or p.property("idle"):
            self._catch(0)
            self._gap = None
            return
        by = ps.get("setBy") or ""
        pos = float(ps.get("position") or 0.0)
        paused = bool(ps.get("paused"))
        if not paused:
            pos += self._rtt / 2
        mine = p.property("position")
        now = time.monotonic()
        self._heard, self._by, self._gap = now, by, mine - pos
        if paused or ps.get("doSeek"):
            self._pace.clear()
        else:
            self._pace.add(now, pos, by == self._me)
        self._fellBehind(by, mine - pos, paused or bool(ps.get("doSeek")))
        if by and by != self._me:
            if ps.get("doSeek"):
                self._remote(pos=pos)
                p.seekTo(pos)
                self._event(f"{by} jumped to {_fmt(pos)}")
            if paused != p.property("paused"):
                self._remote(paused=paused)
                p.setPaused(paused)
                self._event(f"{by} {'paused' if paused else 'resumed'}")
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
            real = self._pace.speed() if self._pace.full() else None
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
                elif abs(diff) > 1.0 and real is not None and real >= STEADY:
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
        if paused is not None:
            self._forcedPaused = paused
        if pos is not None:
            self._forcedPos = (pos, now)

    def _reported(self):
        p = self._player
        now = time.monotonic()
        paused, pos = bool(p.property("paused")), float(p.property("position"))
        if now < self._remoteUntil:
            if getattr(self, "_forcedPaused", None) is not None:
                paused = self._forcedPaused
            fp = getattr(self, "_forcedPos", None)
            if fp is not None:
                pos = fp[0] + (0 if paused else now - fp[1])
        else:
            self._forcedPaused = self._forcedPos = None
        return paused, pos

    def _sendState(self, doSeek=False, local=False):
        if self._state != "in":
            return
        p = self._player
        idle = p is None or p.property("idle")
        state = {"ping": {"latencyCalculation": self._lastLatency, "clientLatencyCalculation": time.time(),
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

    # ------------------------------------------------------------ exactly where everyone is
    # The server only says where the person furthest back is. GoodMPV copies also tell each other their own
    # position: an extra field with the file they're playing, which the server passes on untouched. Only when
    # everyone in the room is on GoodMPV (regular Syncplay would announce the file again each time).
    def _beacon(self, force=False):
        p, now = self._player, time.monotonic()
        if self._state != "in" or p is None or p.property("idle") or not self._fileMsg:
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

    @Slot(result="QVariantMap")
    def clocks(self):
        """For the Watch together window: {name: {t: '52:47.3', d: '1.2 s behind you', s: seconds ahead of you}}."""
        p, out = self._player, {}
        if self._state != "in" or p is None or p.property("idle"):
            return out
        mine = float(p.property("position"))
        mineFile = os.path.basename(self._lastFile)
        for name, u in self._users.items():
            if name == self._me:
                out[name] = {"t": _exact(mine), "d": "", "s": 0.0}
                continue
            pos = self._posOf(name) if (u.get("file") or {}).get("name") == mineFile else None
            if pos is None:
                ahead = self._by == self._me and bool(u.get("file")) and (u["file"].get("name") == mineFile)
                out[name] = {"t": "–", "d": "level with you or ahead" if ahead else "", "s": 0.0}
                continue
            d = pos - mine
            out[name] = {"t": _exact(pos), "s": round(d, 2),
                         "d": "in step with you" if abs(d) < 0.15 else f"{abs(d):.1f} s {'ahead of' if d > 0 else 'behind'} you"}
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
            self._lastTick = now
            return
        if p.property("path") != self._lastFile and p.property("duration"):
            self._sendFile()
        paused, pos = bool(p.property("paused")), float(p.property("position"))
        expected = (self._lastPos or 0.0) + (0 if paused or self._lastPaused else now - self._lastTick)
        ours = now > self._remoteUntil
        if ours and self._lastPaused is not None and paused != self._lastPaused:
            waiting = [n for n, u in self._users.items() if not u.get("isReady", True) and n != self._me]
            if not paused and self._st.get("spReady") and waiting:
                p.setPaused(True)                      # only start when everyone is ready
                self._remoteUntil = now + 0.5
                self._note("Waiting for " + ", ".join(waiting) + " to be ready.")
                self._lastPaused, self._lastPos, self._lastTick = True, pos, now
                return
            self._sendState(local=True)
        elif ours and self._lastPos is not None and abs(pos - expected) > SEEK_JUMP:
            self._sendState(doSeek=True, local=True)
            self._sentAt = 0.0                             # tell the others at once
        self._lastPaused, self._lastPos, self._lastTick = paused, pos, now
        self._beacon()
