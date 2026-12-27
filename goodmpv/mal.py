"""MyAnimeList: everything about anime, for people who connect it. Movies and TV shows stay on Simkl.

Sign-in happens in the browser (OAuth 2.0 with PKCE): MyAnimeList sends the answer back to a page
this app serves on this PC for a moment. The list is read in one go; what you watch is sent through
a queue that survives being offline (mal_queue.json).

MyAnimeList only stores how many episodes you've watched, not which. The exact ones are kept here:
`holes` remembers episodes below that number that you haven't seen (mal_holes.json)."""
from __future__ import annotations

import http.server
import json
import os
import secrets as _rand
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from .anilist import Matcher, NotAsked, Offline, key
from .autosync import ReadBackoff, retry_after
from .console import log as _log
from .rename_guard import rename_pending, rename_unclassified

API = os.environ.get("GOODMPV_MAL_API", "https://api.myanimelist.net/v2")
AUTH = os.environ.get("GOODMPV_MAL_AUTH", "https://myanimelist.net/v1/oauth2")
PORT = int(os.environ.get("GOODMPV_MAL_PORT", "43217"))
REDIRECT = f"http://localhost:{PORT}/"
APP_ID = ""                      # GoodMPV's own ID on MyAnimeList (not a password, not an account). Empty: the user pastes one.
UA = "GoodMPV/1.0"
FIELDS = ("list_status{start_date,finish_date},num_episodes,status,media_type,start_season,start_date,mean,rank,"
          "alternative_titles,main_picture,average_episode_duration")
SIGN_IN_AGAIN = "Sign in to MyAnimeList again in Settings → Accounts"


class MalError(Exception):
    def __init__(self, msg, status=0, code="", retry=0):
        super().__init__(msg)
        self.status, self.code, self.retry_after = status, code, retry


def _http(method, url, token="", form=None, timeout=20):
    data = urllib.parse.urlencode(form).encode() if form is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"User-Agent": UA, "Accept": "application/json"})
    if data is not None:
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read())
        except (ValueError, OSError):
            err = {}
        err = err if isinstance(err, dict) else {}
        raise MalError(str(err.get("message") or err.get("error_description") or err.get("hint") or err.get("error") or f"MyAnimeList answered {e.code}"),
                       e.code, str(err.get("error") or ""), retry_after(e.headers)) from None
    except (urllib.error.URLError, OSError) as e:
        raise MalError(f"Can't reach MyAnimeList ({getattr(e, 'reason', e)})") from None
    try:
        return json.loads(raw) if raw.strip() else None
    except ValueError:
        raise MalError("MyAnimeList gave an answer that makes no sense") from None


# ------------------------------------------------------------------ one entry on the list
def entry(node, st):
    """MyAnimeList's answer for one anime, in the shape the rest of GoodMPV uses."""
    st = st or {}
    alt = node.get("alternative_titles") or {}
    pic = node.get("main_picture") or {}
    return {"mal": int(node["id"]), "title": node.get("title") or "", "english": alt.get("en") or "",
            "other": [x for x in alt.get("synonyms") or [] if x], "type": node.get("media_type") or "",
            "total": int(node.get("num_episodes") or 0), "air": node.get("status") or "",
            "year": (node.get("start_season") or {}).get("year") or int((node.get("start_date") or "0")[:4] or 0),
            "start": node.get("start_date") or "", "mean": node.get("mean") or 0, "rank": node.get("rank") or 0,
            "poster": pic.get("large") or pic.get("medium") or "", "mins": round((node.get("average_episode_duration") or 0) / 60),
            "status": st.get("status") or "", "count": int(st.get("num_episodes_watched") or 0), "score": int(st.get("score") or 0),
            "again": bool(st.get("is_rewatching")), "at": st.get("updated_at") or "", "since": st.get("start_date") or ""}


def step(e, holes, op, n=0):
    """What one action does to an entry. Returns (new entry, new holes, what to send); nothing to send
    ({}) when MyAnimeList already says the right thing. Watching never lowers a count."""
    e, holes, send = dict(e), set(holes), {}
    total = e["total"]
    if op == "watched":
        if n < 1 or (total and n > total):
            return e, holes, {}
        if n <= e["count"] or (e["status"] == "completed" and not e["again"] and total):
            holes.discard(n)                                     # already counted there: only remembered here
            return e, holes, {}
        holes |= set(range(e["count"] + 1, n))
        e["count"] = n
        send = {"num_watched_episodes": n}
        if not e["again"]:                                       # watching it a second time: only the count moves
            e["status"] = "completed" if (total and n >= total) or e["status"] == "completed" else "watching"
            send["status"] = e["status"]
    elif op == "unwatch":
        count = total if e["status"] == "completed" and total and not e["again"] else e["count"]
        if n < 1 or n > count:
            return e, holes, {}
        if n < count:
            holes.add(n)                                         # MyAnimeList can't say "all but this one": remembered here
            return e, holes, {}
        c = n - 1
        while c in holes:
            holes.discard(c)
            c -= 1
        e["count"] = c
        if not e["again"]:
            e["status"] = "watching" if e["status"] in ("completed", "") else e["status"]
        send = {"num_watched_episodes": c, "status": e["status"] or "watching"}
    elif op == "drop":
        if e["status"] != "dropped":
            e["status"] = "dropped"
            send = {"status": "dropped"}
    return e, holes, send


class _Server(http.server.HTTPServer):
    allow_reuse_address = False          # on Windows "reuse" would let two programs share the port
    state, answer, stop = "", None, False


class _Catcher(http.server.BaseHTTPRequestHandler):
    timeout = 5

    def do_GET(self):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        if "code" not in q and "error" not in q:                 # favicon and the like
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        mine = q.get("state", [""])[0] == self.server.state
        ok = mine and "code" in q
        body = ("<!doctype html><meta charset=utf-8><title>GoodMPV</title><body style='background:#101013;color:#f2f2f4;font:18px Segoe UI,sans-serif;"
                "display:grid;place-items:center;height:95vh'><div style='text-align:center'><h2>" + ("Connected" if ok else "That didn’t work") + "</h2><p>" +
                ("You can close this page and go back to GoodMPV." if ok else "Go back to GoodMPV and try again.") + "</p></div>").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        if mine:                                                 # anything without our own secret is ignored
            self.server.answer = ("code", q["code"][0]) if ok else ("error", q["error"][0])

    def log_message(self, *a):
        pass


class Mal(QObject):
    changed = Signal()           # account and list
    readFinished = Signal()
    READ_PERIOD, READ_GAP = 15 * 60, 5 * 60
    matched = Signal()           # a file was matched
    statusChanged = Signal()
    handBack = Signal(object)    # a watched film that turned out not to be anime: Simkl's job
    openPage = Signal(str)
    _done = Signal(object, object)

    def __init__(self, settings, library, parent=None):
        super().__init__(parent)
        self._st, self._lib = settings, library
        self.matcher = Matcher(settings.folder)
        self._state, self._msg, self._server, self._try = "idle", "", None, 0
        self._status = self._statusText = ""
        self._readGate = ReadBackoff(os.path.join(settings.folder, "mal_read_retry.json"))
        self._readError = ""
        self._entries = {}           # id -> entry as MyAnimeList last said
        self.entries = {}            # the same with what's still waiting to be sent on top
        self._seen = {}
        self._known = {}             # path -> (id, episode) | None; only files that were looked up
        self._asking = set()
        self._flushing = self._pulling = self._pullAgain = self._pullAfter = False
        self._gen = 0                # goes up with every change sent, so a list read before it is thrown away
        self._at = 0
        self._paths = None
        self._tokLock = threading.Lock()
        self._cred = (str(settings.get("malToken") or ""), str(settings.get("malRefresh") or ""), float(settings.get("malExpires") or 0))
        self._acct = 0               # goes up when the account changes: answers for the old one are ignored
        self._done.connect(lambda cb, res: cb(res))
        self._queue = self._read("mal_queue.json", [])
        if not isinstance(self._queue, list):
            self._queue = []
        h = self._read("mal_holes.json", {})
        self._holes = {int(k): set(v) for k, v in h.items()} if isinstance(h, dict) else {}
        if self._active():
            c = self._read("mal_list.json", {})
            if isinstance(c, dict) and c.get("user") == self._user() and isinstance(c.get("items"), list):
                self._entries = {int(e["mal"]): e for e in c["items"]}
                self._at = c.get("at", 0)
        self._overlay()
        settings.valueChanged.connect(self._onSetting)
        library.changed.connect(self._onLibrary)
        self._retry = QTimer(self, interval=5 * 60 * 1000)
        self._retry.timeout.connect(self.flush)
        self._retry.start()
        self._tickT = QTimer(self, interval=400, singleShot=True)
        self._tickT.timeout.connect(self._tickAll)
        QTimer.singleShot(4500, self.flush)       # existing pending tracking writes only; AutoSync owns list reads

    # ------------------------------------------------------------ files in the data folder
    def _read(self, name, empty):
        try:
            with open(os.path.join(self._st.folder, name), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return empty

    def _write(self, name, data):
        p = os.path.join(self._st.folder, name)
        try:
            with open(p + ".tmp", "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(p + ".tmp", p)
        except OSError as e:
            print("GoodMPV: couldn't save", name, e)

    def _saveHoles(self):
        self._write("mal_holes.json", {str(k): sorted(v) for k, v in self._holes.items() if v})

    def _saveList(self):
        self._write("mal_list.json", {"user": self._user(), "at": self._at, "items": list(self._entries.values())})

    # ------------------------------------------------------------ plumbing
    def _bg(self, fn, cb):
        def run():
            try:
                res = fn()
            except Exception as e:      # never let a thread exception kill the player
                res = e
            self._done.emit(cb, res)
        threading.Thread(target=run, daemon=True).start()

    def _setStatus(self, status, text):
        self._status, self._statusText = status, text
        self.statusChanged.emit()

    status = Property(str, lambda s: s._status, notify=statusChanged)
    statusText = Property(str, lambda s: s._statusText, notify=statusChanged)

    def _cid(self):
        return str(os.environ.get("GOODMPV_MAL_CLIENT") or self._st.get("malClient") or APP_ID).strip()

    def _user(self): return str(self._st.get("malUser") or "")
    def _signedIn(self): return bool(self._st.get("malToken"))
    def _active(self): return bool(self._st.get("malOn"))
    def _expired(self): return self._active() and not self._signedIn()

    # active: anime belongs to MyAnimeList. Stays so when the sign-in runs out (what you watch waits
    # in the queue); only Disconnect gives anime back to Simkl.
    active = Property(bool, _active, notify=changed)
    connected = Property(bool, _signedIn, notify=changed)
    expired = Property(bool, _expired, notify=changed)
    user = Property(str, _user, notify=changed)
    hasClient = Property(bool, lambda s: bool(s._cid()), notify=changed)
    state = Property(str, lambda s: s._state, notify=changed)          # idle | waiting | error
    message = Property(str, lambda s: s._msg, notify=changed)
    pending = Property(int, lambda s: len(s._queue), notify=changed)
    redirect = Property(str, lambda s: REDIRECT, constant=True)

    def _syncLineP(self):
        if not self._at:
            return self._readError
        eps = sum(e["count"] for e in self.entries.values())
        line = f"Last synced {time.strftime('%H:%M', time.localtime(self._at))} · {len(self.entries)} anime, {eps} episodes"
        return " · ".join(x for x in (self._readError, line) if x)
    syncLine = Property(str, _syncLineP, notify=changed)

    # ------------------------------------------------------------ signing in
    @Slot()
    def connectAccount(self):
        self.cancelConnect()
        cid = self._cid()
        if not cid:
            self._fail("Paste your MyAnimeList client ID first.")
            return
        try:
            srv = _Server(("127.0.0.1", PORT), _Catcher)
        except OSError:
            self._fail(f"Another program is using port {PORT} on this PC. Close other copies of GoodMPV and try again.")
            return
        srv.timeout, srv.state = 0.5, _rand.token_urlsafe(24)
        verifier = _rand.token_urlsafe(72)[:96]
        self._server = srv
        self._try += 1
        mine = self._try
        self._state, self._msg = "waiting", ""
        self.changed.emit()

        def work():
            end = time.time() + 600
            try:
                while srv.answer is None and not srv.stop and time.time() < end:
                    srv.handle_request()
            finally:
                srv.server_close()
            if srv.stop:
                return None
            if srv.answer is None:
                raise MalError("Nothing came back from MyAnimeList. Try again.")
            kind, val = srv.answer
            if kind == "error":
                raise MalError("You didn’t allow it on MyAnimeList." if val == "access_denied" else f"MyAnimeList said: {val}")
            tok = _http("POST", AUTH + "/token", form={"client_id": cid, "grant_type": "authorization_code", "code": val,
                                                       "redirect_uri": REDIRECT, "code_verifier": verifier})
            if not isinstance(tok, dict) or not tok.get("access_token"):
                raise MalError("MyAnimeList didn’t finish the sign-in. Try again.")
            me = _http("GET", API + "/users/@me", tok["access_token"])
            return tok, str((me or {}).get("name") or "")

        def done(res):
            if mine != self._try or res is None:
                return
            self._server = None
            if isinstance(res, Exception):
                msg = str(res)
                if getattr(res, "code", "") == "invalid_client":
                    msg = "MyAnimeList doesn’t accept this client ID. Check that you copied the whole Client ID and that its App Type is “other”."
                self._fail(msg)
                return
            tok, name = res
            if name != self._user():                             # someone else's list: start clean
                self._forget()
            self._cred = self._credOf(tok)
            self._saveTokens()
            self._st.set("malUser", name)
            self._st.set("malOn", True)
            self._st.save()
            self._state, self._msg = "idle", ""
            self._setStatus("ok", "Connected to MyAnimeList as " + name)
            self.changed.emit()
            self.refresh()
        self._bg(work, done)
        self.openPage.emit(AUTH + "/authorize?" + urllib.parse.urlencode({
            "response_type": "code", "client_id": cid, "state": srv.state, "redirect_uri": REDIRECT,
            "code_challenge": verifier, "code_challenge_method": "plain"}))

    def _fail(self, msg):
        self._state, self._msg = "error", msg
        self.changed.emit()

    @Slot()
    def cancelConnect(self):
        if self._server is not None:
            self._server.stop = True
            for _ in range(40):                                  # it lets go of the port within half a second
                try:
                    if self._server.fileno() == -1:
                        break
                except (OSError, ValueError):
                    break
                time.sleep(0.02)
            self._server = None
            self._try += 1
        if self._state != "idle":
            self._state, self._msg = "idle", ""
            self.changed.emit()

    def _credOf(self, tok, refresh=""):
        return tok["access_token"], tok.get("refresh_token") or refresh, time.time() + float(tok.get("expires_in") or 3600)

    def _saveTokens(self):
        for k, v in zip(("malToken", "malRefresh", "malExpires"), self._cred):
            self._st.set(k, v)
        self._st.save()

    def _forget(self):
        self._entries, self._holes, self._queue, self._at = {}, {}, [], 0
        self._gen += 1
        self._acct += 1
        self._overlay()
        for n in ("mal_list.json", "mal_queue.json", "mal_holes.json"):
            try:
                os.remove(os.path.join(self._st.folder, n))
            except OSError:
                pass

    @Slot()
    def disconnect(self):
        self.cancelConnect()
        self._cred = ("", "", 0)
        for k, v in (("malOn", False), ("malToken", ""), ("malRefresh", ""), ("malExpires", 0), ("malUser", "")):
            self._st.set(k, v)
        self._st.save()
        self._forget()
        self._known.clear()
        self._setStatus("", "")
        self.changed.emit()

    def _onSetting(self, k, v):
        if k in ("malToken", "malUser", "malClient", "malOn"):
            # Token renewal for this same sign-in should not invalidate a
            # successful in-flight read; account generation still guards it.
            if k != "malToken" or (not self._pulling and (not self._readGate.failures or self._readGate.reason == "Sign-in needs attention")):
                self._readGate.reset()
                self._readError = ""
            self.changed.emit()

    def _call(self, method, path, form=None):
        """One question to MyAnimeList, renewing the sign-in when it has run out. For worker threads."""
        tok, _, exp = self._cred                                 # (always all three together: another thread may be renewing)
        if not tok:
            raise MalError(SIGN_IN_AGAIN, 401, "expired")
        url = path if path.startswith("http") else API + path
        if time.time() > exp - 600:
            tok = self._renew(tok)
        try:
            return _http(method, url, tok, form)
        except MalError as e:
            if e.status != 401:
                raise
        return _http(method, url, self._renew(tok), form)

    def _renew(self, old):
        with self._tokLock:                                      # two threads at once: the second uses the first one's
            cur = self._cred
            if cur[0] != old:
                if not cur[0]:
                    raise MalError(SIGN_IN_AGAIN, 401, "expired")
                return cur[0]
            try:
                tok = _http("POST", AUTH + "/token", form={"client_id": self._cid(), "grant_type": "refresh_token",
                                                           "refresh_token": cur[1]})
            except MalError as e:
                if e.status in (400, 401, 403):
                    raise MalError(SIGN_IN_AGAIN, 401, "expired") from None
                raise
            if not isinstance(tok, dict) or not tok.get("access_token"):
                raise MalError("MyAnimeList didn’t renew the sign-in")
            if self._cred is not cur:                            # disconnected, or signed in anew, while we asked
                raise MalError(SIGN_IN_AGAIN, 0, "changed")
            self._cred = new = self._credOf(tok, cur[1])
            self._done.emit(lambda c: self._saveTokens() if self._cred is c else None, new)
            return new[0]

    def _ranOut(self):
        """The sign-in can't be renewed: keep everything waiting, ask to sign in again."""
        if self._signedIn():
            self._cred = ("", "", 0)
            self._st.set("malToken", "")
            self._st.save()
        self._setStatus("error", SIGN_IN_AGAIN + (f" · {len(self._queue)} waiting" if self._queue else ""))
        self.changed.emit()

    # ------------------------------------------------------------ reading the list
    def nextAutomaticDelay(self):
        if not self._active() or not self._signedIn():
            return None
        if self._pulling or self._flushing:
            return 30
        return self._readGate.next_delay(self.READ_PERIOD)

    def readReconnected(self):
        self._readGate.reconnected()

    def automaticPull(self):
        """Read only; pending user-authorized writes keep their own retry timer."""
        if not self._active() or not self._signedIn():
            return None
        if self._flushing:
            self._pullAfter = True
            return 30
        if self._pulling:
            return 30
        wait = self._readGate.delay(self.READ_GAP)
        if wait > 0:
            return wait
        self.pull(automatic=True)
        return self.READ_PERIOD

    @Slot()
    def refresh(self):
        """Explicit account connection: send existing waiting operations, then read the list."""
        if self._expired():
            self._ranOut()
        elif not self._active():
            return
        elif self._queue or self._flushing:
            self._pullAfter = True
            self.flush()
        else:
            self.pull()

    @Slot()
    def pull(self, automatic=False):
        if not self._active() or not self._signedIn():
            return
        if self._pulling:
            if not automatic:
                self._pullAgain = True
            return
        if self._readGate.delay(self.READ_GAP if automatic else 0) > 0:
            return
        self._pulling = True
        self._readGate.begin()
        gen, acct = self._gen, self._acct
        identity = self._cid(), self._user()

        def work():
            out, url = [], "/users/@me/animelist?" + urllib.parse.urlencode({"fields": FIELDS, "limit": 1000, "nsfw": "true"})
            for _ in range(60):
                if acct != self._acct or identity != (self._cid(), self._user()) or not self._active():
                    raise MalError("Account changed", 0, "changed")
                r = self._call("GET", url)
                if not isinstance(r, dict) or not isinstance(r.get("data"), list):
                    raise MalError("Invalid list response", 0, "schema")
                for x in r["data"]:
                    if (x.get("node") or {}).get("id"):
                        out.append(entry(x["node"], x.get("list_status")))
                url = (r.get("paging") or {}).get("next") or ""
                if not url:
                    break
                if not url.startswith(API + "/"):                # only ever follow MyAnimeList's own pages
                    raise MalError("Invalid next page", 0, "schema")
            else:
                raise MalError("Incomplete list response", 0, "schema")
            return out

        def done(res):
            self._pulling = False
            again, self._pullAgain = self._pullAgain, False
            try:
                if acct != self._acct or identity != (self._cid(), self._user()) or not self._active():
                    return
                if isinstance(res, Exception):
                    reason = self._readGate.failed(res)
                    self._readError = f"{reason} · will retry"
                    if getattr(res, "status", 0) == 401:
                        self._ranOut()     # existing expired-token handling
                    elif not self._flushing and not self._queue:
                        self._setStatus("error", "MyAnimeList refresh: " + self._readError)
                    _log("simkl", "MyAnimeList list refresh: " + reason.lower() + "; cached list retained", "warn")
                    self.changed.emit()
                    return
                if gen != self._gen or again:
                    # A write completed during the pull. Never overwrite newer
                    # local overlays with an older answer; one explicit re-read.
                    self.pull()
                    return
                self._readGate.success()
                self._readError = ""
                old = self._entries
                self._entries = {e["mal"]: e for e in res}
                for i in list(self._holes):
                    e, o = self._entries.get(i), old.get(i)
                    if e is None or (e["status"] == "completed" and o and o["status"] != "completed"):
                        self._holes.pop(i)
                self._saveHoles()
                self._at = time.time()
                self._saveList()
                if not self._flushing and not self._queue:
                    self._setStatus("ok", "MyAnimeList is up to date")
                self._overlay()
                self.changed.emit()
                self._tickT.start()
            finally:
                self.readFinished.emit()
        self._bg(work, done)

    def _overlay(self):
        """The list as it will be once everything waiting has been sent."""
        out = dict(self._entries)
        seen = {i: set(h) for i, h in self._holes.items()}
        for j in self._queue:
            if rename_pending(self._lib, j.get("path")):
                continue
            at = (j["mal"], j.get("ep", 0)) if j.get("mal") else self._known.get(j.get("path"))
            if not at:
                continue
            e = out.get(at[0]) or entry({"id": at[0], "title": j.get("title") or ""}, {})
            out[at[0]], seen[at[0]], _ = step(e, seen.get(at[0], ()), j["op"], at[1])
        self.entries, self._seen = out, seen

    def watchedOf(self, i):
        """The episodes of one entry you've seen, as far as MyAnimeList and this PC know."""
        e = self.entries.get(i)
        if not e:
            return set()
        n = max(e["total"], e["count"]) if e["status"] == "completed" else e["count"]
        return set(range(1, n + 1)) - self._seen.get(i, set())

    _holdActionBusy = False

    def holdEntry(self, sid):
        """An exact enrolled MAL entry, never a same-title search result."""
        try:
            sid = int(sid)
        except (TypeError, ValueError, OverflowError):
            return None
        return self._entries.get(sid) if sid > 0 else None

    def setHoldListStatus(self, sid, before, after, callback):
        return Mal._setListStatus(self, sid, before, after, callback)

    def setPlanListStatus(self, sid, before, callback, verified_add=False):
        return Mal._setListStatus(self, sid, before, "plan_to_watch", callback, plan=True,
                                   verified_add=verified_add)

    def _setListStatus(self, sid, before, after, callback, plan=False, verified_add=False):
        """Explicit MAL status-only update; do not replace episode counts."""
        row = self.holdEntry(sid)
        allowed = {"watching", "plan_to_watch", "on_hold", "dropped"}
        new = bool(plan and verified_add and before == "" and row is None and self._at)
        if (not new and (not row or (row.get("type") == "movie" and not plan)
                or row.get("status") != before or before not in allowed)
                or after not in allowed or not self._active() or not self._signedIn() or not self._user()
                or self._holdActionBusy or self._flushing or self._queue):
            return False
        action = "Plan to Watch" if plan else "On Hold"
        sid = int(sid)
        identity = (self._acct, self._cid(), self._user())
        token = self._cred[0]
        self._holdActionBusy = True

        def work():
            # Capture the selected account token; a new login must never
            # receive an in-flight write intended for a previous account.
            got = _http("PUT", API + f"/anime/{sid}/my_list_status", token, {"status": after})
            if not isinstance(got, dict) or got.get("status") != after:
                raise MalError("MyAnimeList didn't confirm the requested status")
            if row and "num_episodes_watched" in got and got["num_episodes_watched"] != row.get("count"):
                raise MalError("MyAnimeList returned different watched progress")
            return got

        def done(result):
            self._holdActionBusy = False
            if identity != (self._acct, self._cid(), self._user()) or not self._active():
                callback(False, "Account changed before the list update could be confirmed.")
                return
            if isinstance(result, Exception):
                _log("simkl", "MyAnimeList " + action + " status change was not confirmed.", "warn")
                callback(False, "MyAnimeList could not confirm the status change. Refresh and try again.")
            elif new and sid not in self._entries:
                # Do not fabricate watch counts or a catalogue row from a
                # status-only acknowledgement. The normal list pull owns it.
                self._gen += 1
                callback(True, "")
                QTimer.singleShot(0, self.pull)
            elif sid not in self._entries or (plan and self._entries[sid].get("status") not in (before, after)):
                callback(False, "The account list changed. Refresh and try again.")
            else:
                self._gen += 1
                # Count, holes, rank, score and dates all stay unchanged.
                self._entries[sid] = dict(self._entries[sid], status=after)
                self._saveList()
                self._overlay()
                self.changed.emit()
                _log("simkl", "Confirmed exact MyAnimeList " + action + " list status change.")
                callback(True, "")
            if self._queue:
                self.flush()

        self._bg(work, done)
        return True

    # ------------------------------------------------------------ which entry is a file?
    def _pickFor(self, it):
        """(a title chosen by hand, the season counted from it): for this season, else the one for season 1."""
        picks = self._st.get("malPicks") or {}
        if it["kind"] == "movie":
            return picks.get(f"film|{it.get('title')}|{it.get('year') or 0}"), 1
        s = int(it.get("season") or 1)
        own = picks.get(f"{it.get('show')}|{s}")
        if own:
            return own, 1
        return picks.get(f"{it.get('show')}|1"), s

    def _look(self, it, net):
        """(mal id, episode) | None for a parsed file. Raises NotAsked / Offline."""
        pick, season = self._pickFor(it)
        if it["kind"] == "movie":
            if pick:
                return (pick["mal"], 1) if pick.get("mal") else None
            if not it.get("year") and not self.inAnimeFolder(it["path"]):
                return None                                      # a title alone isn't enough to call a film anime
            b = self.matcher.find(it["title"], it.get("year") or 0, film=True, net=net)
            return (b["mal"], 1) if b else None
        if it["kind"] != "episode":
            return None                                          # specials have their own entries: not guessed
        b = pick or self.matcher.find(it["show"], it.get("year") or 0, net=net)
        return self.matcher.locate(b, season, it["episode"], net) if b else None

    def inAnimeFolder(self, path):
        root = self._lib.root()
        try:
            rel = os.path.relpath(os.path.dirname(path), root) if root else os.path.dirname(path)
        except ValueError:                                       # another drive
            rel = os.path.dirname(path)
        return any("anime" in p.lower() for p in rel.replace("/", "\\").split("\\"))

    def look(self, path, ask=True):
        """(id, episode), None (no match), or "?" while it isn't known yet (then it's looked up, once)."""
        if not path or rename_pending(self._lib, path) or not self._active():
            return None
        if path in self._known:
            return self._known[path]
        it = self._lib.item(path)
        try:
            self._known[path] = self._look(it, False)
            return self._known[path]
        except NotAsked:
            pass
        if ask and path not in self._asking:
            self._asking.add(path)

            def done(res):
                self._asking.discard(path)
                if rename_pending(self._lib, path):
                    self._known.pop(path, None)
                    return
                if isinstance(res, Exception):                   # offline: asked again when something changes
                    if not isinstance(res, Offline):
                        print("GoodMPV: matching failed:", repr(res))
                    return
                self._known[path] = res
                if not self._signedIn():
                    self._returnFilms()
                self._overlay()
                self.matched.emit()
                self._tickT.start()
            self._bg(lambda: None if rename_pending(self._lib, path) else self._look(it, True), done)
        return "?"

    def titleOf(self, path):
        """What a file was matched to, for "Matched on MyAnimeList as …"."""
        at = self.look(path)
        if not at or at == "?":
            return ""
        return self.nameOf(at[0], self._pickFor(self._lib.item(path))[0])

    def nameOf(self, i, pick=None):
        e = self.entries.get(i)
        if e and e["title"]:
            return e["title"]
        if pick and pick.get("mal") == i:
            return pick["title"]
        for c in list(self.matcher._titles.values()):
            if c["hit"] and c["hit"]["mal"] == i:
                return c["hit"]["title"]
        for c in list(self.matcher._chains.values()):
            for p in (p for g in c["seasons"] for p in g["parts"]):
                if p["mal"] == i and p["title"]:
                    return p["title"]
        return f"MyAnimeList #{i}"

    def baseFor(self, show, path, net=False):
        """The entry a show in the folder starts from (its first season), or None. May raise NotAsked / Offline."""
        if rename_pending(self._lib, path):
            return None
        it = self._lib.item(path) or {}
        pick = (self._st.get("malPicks") or {}).get(f"{show}|1")
        return pick or self.matcher.find(show, it.get("year") or 0, net=net)

    def pick(self, path, title, mal):
        """The user says what this file's show (that season) or film is. mal 0: a film that isn't anime."""
        if rename_pending(self._lib, path):
            return
        it = self._lib.item(path)
        picks = dict(self._st.get("malPicks") or {})
        k = f"film|{it.get('title')}|{it.get('year') or 0}" if it["kind"] == "movie" else f"{it.get('show')}|{int(it.get('season') or 1)}"
        picks[k] = {"mal": int(mal), "title": title, "english": "", "eps": 0}
        self._st.set("malPicks", picks)
        self._st.save()
        self._known.clear()
        self._overlay()
        self.matched.emit()
        self._tickT.start()

    # ------------------------------------------------------------ ticks in the library
    def _onLibrary(self):
        paths = set(self._lib._byPath)
        if self._active() and paths != self._paths:
            self._paths = paths
            self._known = {p: v for p, v in self._known.items() if p in paths}
            self._tickT.start()

    def _tickAll(self):
        """Episodes MyAnimeList says you've seen get their tick here. Only ever adds ticks."""
        if not self._active() or not self._st.get("skLib"):
            return
        files = [e["path"] for x in self._lib._items.get("anime") or [] for e in x["eps"] if e["kind"] == "episode"]
        files += [v["path"] for x in self._lib._items.get("movies") or [] for v in x["versions"]]
        hits = []
        for p in files:
            at = self.look(p, ask=len(self._asking) < 2)         # a few at a time; each answer comes back here
            if at and at != "?" and at[1] in self.watchedOf(at[0]):
                hits.append(p)
        self._lib.tick(hits)

    # ------------------------------------------------------------ sending
    def send(self, op, path="", mal=0, ep=0, title=""):
        """Queue one change: for a file (path), or straight for an entry's episode."""
        if rename_pending(self._lib, path) or not self._active():
            return
        j = {"op": op, "at": time.time()}
        j.update({"path": path} if path else {"mal": int(mal), "ep": int(ep), "title": title})
        if path:
            it = self._lib.item(path)                            # kept with the job: the file may be gone before it's sent
            j["item"] = {k: it.get(k) for k in ("kind", "show", "title", "season", "episode", "year", "category", "path")}
        self._queue.append(j)
        self._write("mal_queue.json", self._queue)
        self._overlay()
        self.changed.emit()
        self.flush()

    def sendManualEpisodes(self, targets):
        """One user-approved batch of exact entry/relative-episode jobs.
        No title search or file matching; queue once, then the usual numeric
        MAL progress/holes and provider retry logic owns the outcome."""
        if not self._active() or not self._signedIn() or self._holdActionBusy:
            return 0
        targets = list(targets)
        if not targets or len(set(targets)) != len(targets):
            return 0
        for i, n in targets:
            if (isinstance(i, bool) or not isinstance(i, int) or i <= 0
                    or isinstance(n, bool) or not isinstance(n, int) or n <= 0
                    or n in self.watchedOf(i)):
                return 0
            row = self.entries.get(i) or {}
            if row.get("total") and n > row["total"]:
                return 0
        # MAL stores one count per entry. Advance once to the highest
        # chosen episode, then clear only the selected lower local holes.
        # The existing step() preserves unselected gaps without extra PUTs.
        targets.sort(key=lambda target: (target[0], -target[1]))
        stamp = time.time()
        jobs = [{"op": "watched", "at": stamp, "mal": i, "ep": n, "title": self.nameOf(i), "manual": True}
                for i, n in targets]
        self._queue.extend(jobs)
        try:
            self._write("mal_queue.json", self._queue)
        except Exception:
            self._queue = [j for j in self._queue if j not in jobs]
            return 0
        self._overlay()
        self.changed.emit()
        self.flush()
        return len(jobs)

    def _returnFilms(self):
        """Signed out for now: films that turn out not to be anime don't have to wait for the sign-in."""
        if self._flushing:
            return
        films = [j for j in self._queue if j.get("path") and not rename_pending(self._lib, j["path"]) and
                 not rename_unclassified(self._lib, j["path"]) and j["item"]["kind"] == "movie"]
        back = [j for j in films if self.look(j["path"]) is None]
        if back:
            self._queue = [j for j in self._queue if j not in back]
            self._write("mal_queue.json", self._queue)
            for j in back:
                self.handBack.emit(j)
            self.changed.emit()

    @Slot()
    def flush(self):
        if self._flushing or self._holdActionBusy or not self._queue or not self._active():
            return
        jobs = [j for j in self._queue if not rename_unclassified(self._lib, j.get("path"))]
        if not jobs:
            return
        if not self._signedIn():
            self._ranOut()
            self._returnFilms()
            return
        self._flushing = True
        self._setStatus("busy", "Updating MyAnimeList…")
        holes = {i: set(h) for i, h in self._holes.items()}
        acct = self._acct
        ask = "?" + urllib.parse.urlencode({"fields": FIELDS.replace("list_status", "my_list_status")})

        def one(j, fresh, msgs, back):
            if rename_pending(self._lib, j.get("path")):
                _log("simkl", "Skipped obsolete numbered-file MyAnimeList tracking change; local progress retained.", "warn")
                msgs.append("Unidentified episode changes were kept local")
                return                       # invalid old filename job; keep local history
            at = (j["mal"], j.get("ep", 0)) if j.get("mal") else self._look(j["item"], True)
            if rename_pending(self._lib, j.get("path")):
                msgs.append("Unidentified episode changes were kept local")
                return
            if at is None:
                it = j["item"]
                if it["kind"] == "movie":
                    back.append(j)
                elif it["kind"] == "episode":
                    msgs.append(f"No sure match on MyAnimeList for {it.get('show')} S{int(it.get('season') or 1):02d}")
                return
            i, n = at
            e = fresh.get(i)
            if e is None:                                        # what MyAnimeList says right now, not what we remember
                node = self._call("GET", f"/anime/{i}{ask}")
                e = entry(node, node.get("my_list_status"))
            new, h, send = step(e, holes.get(i, ()), j["op"], n)
            if send:
                got = self._call("PUT", f"/anime/{i}/my_list_status", send)
                if j.get("manual") and "num_watched_episodes" in send and (not isinstance(got, dict) or got.get("num_episodes_watched") != new["count"]):
                    raise MalError("MyAnimeList did not confirm the watched count")
                if isinstance(got, dict) and got.get("updated_at"):
                    new["at"] = got["updated_at"]
            fresh[i], holes[i] = new, h
            t = new["title"] or j.get("title") or "It"
            if j["op"] == "watched":
                msgs.append(f"{t}{f' · episode {n}' if new['total'] != 1 else ''} marked as watched on MyAnimeList")
            elif j["op"] == "drop":
                msgs.append(f"{t} marked as Dropped on MyAnimeList")
            elif send:
                msgs.append(f"{t} · episode {n} marked as not watched on MyAnimeList")
            elif h:
                msgs.append(f"{t} · episode {n} is unwatched here. MyAnimeList only stores a number, so it still counts it")

        def work():
            done, msgs, back, fresh = [], [], [], {}
            for j in jobs:
                if acct != self._acct:                           # another account now: these aren't its changes
                    break
                try:
                    one(j, fresh, msgs, back)
                    done.append(j)
                except (MalError, Offline) as x:
                    if getattr(x, "status", 0) not in (400, 404):
                        return done, msgs, back, fresh, x        # offline or signed out: keep the rest for later
                    done.append(j)                               # it will never work: don't keep trying
                    msgs.append(f"MyAnimeList refused: {x}")
                except Exception as x:                           # a broken job must not block the ones behind it
                    print("GoodMPV: a MyAnimeList change failed:", repr(x))
                    done.append(j)
            return done, msgs, back, fresh, None

        def finished(res):
            self._flushing = False
            if acct != self._acct:
                self.flush()
                return
            if isinstance(res, Exception):
                print("GoodMPV: updating MyAnimeList failed:", repr(res))
                self._setStatus("error", "Couldn’t update MyAnimeList · will try again")
                return
            done, msgs, back, fresh, stop = res
            if not self._active():
                return
            if done:
                self._gen += 1
            self._queue = [j for j in self._queue if j not in done]
            self._entries.update({i: e for i, e in fresh.items() if e["status"]})
            self._holes.update({i: holes.get(i, set()) for i in fresh})
            self._saveHoles()
            self._write("mal_queue.json", self._queue)
            self._saveList()
            self._overlay()
            for j in back:
                self.handBack.emit(j)
            if getattr(stop, "status", 0) == 401:
                self._ranOut()
            elif stop is not None:
                self._setStatus("error", f"{stop} · will try again")
            else:
                self._setStatus("ok", msgs[-1] if msgs else "MyAnimeList is up to date")
            self.changed.emit()
            self._tickT.start()
            if stop is None and self._queue:                     # more arrived while we were busy
                self.flush()
            elif self._pullAfter:
                self._pullAfter = False
                if stop is None:
                    self.pull()
        self._bg(work, finished)

    # ------------------------------------------------------------ for the pages (worker threads)
    def details(self, i):
        """Everything MyAnimeList says about one anime."""
        return self._call("GET", f"/anime/{int(i)}?" + urllib.parse.urlencode({
            "fields": "synopsis,genres,studios,rating,source,broadcast," + FIELDS.replace("list_status", "my_list_status")}))

    def posterUrl(self, title, year, film=False):
        """The official picture of an anime from its MyAnimeList entry ("" if it has none we're sure of)."""
        k = key(title)
        for e in list(self.entries.values()):
            if e["poster"] and (e["type"] == "movie") == film and k in {key(e["title"]), key(e["english"])} \
                    and (not year or not e["year"] or abs(e["year"] - year) <= 1):
                return e["poster"]
        b = self.matcher.find(title, year or 0, film=film)
        if not b:
            return ""
        pic = (self._call("GET", f"/anime/{b['mal']}?fields=main_picture") or {}).get("main_picture") or {}
        return pic.get("large") or pic.get("medium") or ""
