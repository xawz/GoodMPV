"""Who keeps track of what. The interface asks here instead of asking Simkl or MyAnimeList itself.

    Simkl only          everything goes to Simkl
    MyAnimeList only    anime goes to MyAnimeList, the rest isn't tracked
    both                anime goes to MyAnimeList, movies and TV shows to Simkl

Never both for one file."""
from __future__ import annotations

import threading

from PySide6.QtCore import Property, QObject, Signal, Slot

from .anilist import Matcher
from .rename_guard import rename_pending
from .hold_state import HoldState
from .plan_state import PlanState


class Tracker(QObject):
    curChanged = Signal()
    holdChanged = Signal()
    _done = Signal(object, object)

    def __init__(self, settings, library, simkl, mal, parent=None):
        super().__init__(parent)
        self._st, self._lib, self._sk, self._mal = settings, library, simkl, mal
        self._cur = self._ctx = ""
        self._curTitle = self._curCode = ""
        self._results, self._searching, self._err, self._ask = [], False, "", 0
        self._owned = None           # did MyAnimeList have the playing file when we last looked?
        self._rev = 0
        self._hold = HoldState(self)
        self._plan = PlanState(self)
        self._done.connect(lambda cb, res: cb(res))
        simkl.elsewhere = self._notSimkl
        simkl.foundAnime = self._isSimklAnime
        simkl.handOver.connect(self._fromSimkl)
        mal.handBack.connect(self._fromMal)
        mal.matched.connect(self._route)
        mal.changed.connect(self._route)
        simkl.curChanged.connect(self._bump)
        simkl.changed.connect(self._route)
        library.watchedNow.connect(self.markWatched)
        library.changed.connect(self._bump)

    @Slot(str, int, str, result="QVariantMap")
    def holdInfo(self, path, sid, kind):
        return self._hold.info(path, sid, kind)

    @Slot(str, int, str, result=bool)
    @Slot(str, int, str, str, int, result=bool)
    def toggleHold(self, path, sid, kind, title="", year=0):
        return not self._plan.active and self._hold.toggle(path, sid, kind, title, year)

    @Slot(str, int, str, result="QVariantMap")
    def planInfo(self, path, sid, kind):
        return self._plan.info(path, sid, kind)

    @Slot(str, int, str, result=bool)
    def setPlan(self, path, sid, kind):
        return self._plan.set(path, sid, kind)

    def localHoldEntries(self):
        return self._hold.localEntries()

    # ------------------------------------------------------------ who has this file?
    def _isSimklAnime(self, sid):
        """An id on Simkl that Simkl itself calls anime (a show in a TV folder can be one)."""
        return self._mal.property("active") and sid in self._sk.animeIds()

    def ownsMal(self, path):
        """Does this file belong to MyAnimeList?"""
        if not path or rename_pending(self._lib, path) or not self._mal.property("active"):
            return False
        it = self._lib.item(path)
        if it.get("category") == "anime":
            return True
        if it["kind"] == "movie":
            at = self._mal.look(path)
            return bool(at) and at != "?"
        m = self._sk._matches.get(path) if self._sk.property("connected") else None
        ids = ((m or {}).get("show") or {}).get("ids") or {}
        return bool(m) and self._isSimklAnime(ids.get("simkl") or ids.get("simkl_id"))

    def _filmUnknown(self, path):
        return bool(self._mal.property("active") and self._st.get("skAnime") and self._lib.item(path)["kind"] == "movie" and self._mal.look(path) == "?")

    def _notSimkl(self, path):
        return rename_pending(self._lib, path) or self.ownsMal(path) or self._filmUnknown(path)

    @Slot(str, result=str)
    def serviceFor(self, path):
        if rename_pending(self._lib, path):
            return ""
        return "MyAnimeList" if self.ownsMal(path) else "Simkl"

    @Slot(str, result=bool)
    def tracks(self, path):
        """Is there an account connected that this file goes to?"""
        return not rename_pending(self._lib, path) and (self.ownsMal(path) or bool(self._sk.property("connected")))

    # ------------------------------------------------------------ matches (show page)
    @Slot(str, result=str)
    def matchFor(self, path):
        if rename_pending(self._lib, path):
            return ""
        exact = getattr(self._lib, "providerIdentity", lambda p: None)(path)
        if exact:
            # Local metadata choice is independent of the account which
            # normally tracks anime when both accounts are connected.
            return exact.get("title", "") + (f" ({exact['year']})" if exact.get("year") else "")
        return self._mal.titleOf(path) if self.ownsMal(path) else self._sk.matchFor(path)

    @Slot(str, result=bool)
    def noMatch(self, path):
        if rename_pending(self._lib, path):
            return False
        if getattr(self._lib, "providerIdentity", lambda p: None)(path):
            return False
        if self.ownsMal(path):
            return self._lib.item(path)["kind"] != "special" and self._mal.look(path) is None
        return bool(self._sk.property("connected")) and self._sk.noMatch(path)

    @Slot(str)
    def setContext(self, path):
        self._ctx = path or ""
        self._results, self._err = [], ""
        self._ask += 1
        self._searching = False
        self._bump()

    # ------------------------------------------------------------ the video playing now
    def _bump(self):
        self._rev += 1
        self.curChanged.emit()

    @Slot(str)
    def watch(self, path):
        path = path or ""
        if path != self._cur:
            self._cur = path
            d = self._lib.describe(path) if path else {}
            self._curTitle, self._curCode = d.get("title", ""), d.get("code", "")
            # A Library detail picker belongs to its explicitly selected
            # path, not to a background playback context change.
            if not self._ctx:
                self._ask += 1
                self._results, self._err, self._searching = [], "", False
            self._owned = None
        self._route()

    def _route(self):
        """Simkl only gets to see the playing file when it is Simkl's (it looks files up on its own)."""
        own = bool(self._cur) and (rename_pending(self._lib, self._cur) or self.ownsMal(self._cur))
        if own != self._owned:
            self._owned = own
            self._sk.watch("" if own else self._cur)
        self._bump()

    def _curStateP(self):
        p = self._cur
        if rename_pending(self._lib, p):
            return "off"
        if not p or not self.ownsMal(p):
            return self._sk._curState if p else "off"
        at = self._mal.look(p)
        if at == "?":
            return "checking"
        if at is None:
            return "off" if self._lib.item(p)["kind"] == "special" else "none"
        return "watched" if self._lib.isWatched(p) else "watching"

    def _curTitleP(self):
        if rename_pending(self._lib, self._cur):
            return self._curTitle
        if self._cur and self.ownsMal(self._cur):
            return self._mal.titleOf(self._cur) or self._curTitle
        return self._sk._curTitleP()

    rev = Property(int, lambda s: s._rev, notify=curChanged)
    curState = Property(str, _curStateP, notify=curChanged)          # off | checking | none | watching | watched
    curTitle = Property(str, _curTitleP, notify=curChanged)
    curCode = Property(str, lambda s: s._curCode, notify=curChanged)
    curService = Property(str, lambda s: s.serviceFor(s._cur), notify=curChanged)
    fileTitle = Property(str, lambda s: s._curTitle, notify=curChanged)

    # ------------------------------------------------------------ marking
    @Slot(str)
    def markWatched(self, path):
        """A file was watched to the end. (Simkl hears about it by itself and skips what isn't its.)"""
        if not rename_pending(self._lib, path) and self._notSimkl(path) and self._st.get("skAnime"):
            self._mal.send("watched", path)

    @Slot()
    def watchNow(self):
        p = self._cur
        if p:
            self._lib.setWatched(p, True)
            self.markWatched(p)
            self._sk.markWatched(p)
            self._sk._refreshCur()
            self._bump()

    @Slot()
    def unwatch(self):
        self.unwatchPath(self._cur)

    @Slot(str)
    def unwatchPath(self, path):
        if not path:
            return
        if rename_pending(self._lib, path):
            self._lib.holdAuto(path)
            self._lib.setWatched(path, False)
            self._bump()
            return
        if self.ownsMal(path):
            self._lib.holdAuto(path)
            self._mal.send("unwatch", path)                      # first: it knows at once not to tick it again
            self._lib.setWatched(path, False)
        else:
            self._sk.unwatchPath(path)
        self._bump()

    @Slot(str)
    def drop(self, path):
        """Mark the show that `path` belongs to as dropped: every season of it that's on your list."""
        if not path or rename_pending(self._lib, path):
            return
        if not self.ownsMal(path):
            self._sk.drop(path)
            return
        it = self._lib.item(path)
        show = self._lib._find(("anime" if it.get("category") == "anime" else "tv") + ":" + _libKey(it.get("show") or "")) or {}
        ids = []
        for e in show.get("eps") or []:
            at = self._mal.look(e["path"], ask=False)
            if at and at != "?" and at[0] not in ids:
                ids.append(at[0])
        on = [i for i in ids if (self._mal.entries.get(i) or {}).get("status") in ("watching", "on_hold", "plan_to_watch")]
        for i in on:
            self._mal.send("drop", mal=i, title=self._mal.nameOf(i))
        if not on:
            self._mal.send("drop", path)

    def _fromMal(self, job):
        """A watched film MyAnimeList doesn't have: it's an ordinary film."""
        if not rename_pending(self._lib, job["path"]) and job["op"] == "watched" and self._st.get("skMovies"):
            self._sk.queue("watched", job["path"], job["at"])

    def _fromSimkl(self, job):
        """Simkl recognised a file as anime while MyAnimeList is connected."""
        if not rename_pending(self._lib, job["path"]) and (self._st.get("skAnime") or job["op"] != "watched"):
            self._mal.send(job["op"], job["path"])

    @Slot()
    def refreshAfterWatching(self):
        """Back in the library after a video: fresh progress from every connected account."""
        self._sk.refreshAfterWatching()
        self._mal.automaticPull()

    # ------------------------------------------------------------ "Pick the right title"
    @Slot(str)
    def search(self, text):
        text = (text or "").strip()
        ctx = self._ctx or self._cur
        if not text or not ctx or rename_pending(self._lib, ctx):
            return
        film = self._lib.item(ctx)["kind"] == "movie"
        # The user is correcting a match, not merely following automatic
        # tracker ownership. Always offer the connected Simkl catalog.
        sk = bool(self._sk.property("connected"))
        mal = self._mal.property("active") and (film or self.ownsMal(ctx))
        own = self.ownsMal(ctx)
        self._ask += 1
        mine = self._ask
        self._searching, self._results, self._err = True, [], ""
        self._bump()
        cat = self._lib.describe(ctx).get("category", "tv")

        def work():
            out, err = [], None
            if mal:
                try:
                    found = [m for m in Matcher.search(text, 12) if not film or m.get("format") == "MOVIE"]
                    for m in found[:8]:
                        t = m["title"]
                        kind = {"TV": "TV", "TV_SHORT": "TV", "MOVIE": "Movie", "ONA": "Web", "OVA": "OVA", "SPECIAL": "Special"}.get(m.get("format"), "")
                        bits = [str((m.get("startDate") or {}).get("year") or ""), kind, f"{m['episodes']} eps" if m.get("episodes") and m["episodes"] > 1 else ""]
                        name = t.get("romaji") or t.get("english") or text
                        out.append({"title": t.get("english") or name, "name": name, "mal": m["idMal"],
                                    "source": "MyAnimeList", "catalog_kind": "anime",
                                    "release_year": (m.get("startDate") or {}).get("year") or 0,
                                    "year": " · ".join(b for b in bits if b)})
                except Exception as e:
                    err = e
            if sk:
                try:
                    rest = [dict(r, mal=0) for r in self._sk.find(text, cat)]
                    out = out + rest if own else rest + out
                except Exception as e:
                    err = e
            if not out and err is not None:
                raise err
            return out

        def done(res):
            if mine != self._ask or ctx != (self._ctx or self._cur):
                # An older search, a closed picker, or another context.
                return
            self._searching = False
            if rename_pending(self._lib, ctx):
                self._results = []
                self._bump()
                return
            if isinstance(res, Exception):
                self._err = str(res)
            else:
                self._results = res
            self._bump()
        self._bg(work, done)

    def _bg(self, fn, cb):
        def run():
            try:
                res = fn()
            except Exception as e:
                res = e
            self._done.emit(cb, res)
        threading.Thread(target=run, daemon=True).start()

    results = Property("QVariantList", lambda s: s._results, notify=curChanged)
    searching = Property(bool, lambda s: s._searching, notify=curChanged)
    searchError = Property(str, lambda s: s._err, notify=curChanged)

    @Slot(int, result=bool)
    def pick(self, index):
        """Use search result `index` for this file's show (for MyAnimeList: this season of it) from now on."""
        ctx = self._ctx or self._cur
        if not ctx or rename_pending(self._lib, ctx) or not 0 <= index < len(self._results):
            return False
        r = self._results[index]
        if r.get("mal"):
            self._results = []
            self._ask += 1
            self._mal.pick(ctx, r["name"], r["mal"])
            self._owned = None
            self._route()
            return True
        if not self._sk.choose(ctx, r):
            self._err = "Could not save this exact match. Search again."
            self._bump()
            return False
        self._results, self._err, self._searching = [], "", False
        self._ask += 1
        self._owned = None
        self._route()
        self._bump()
        return True


def _libKey(title):
    from .library import _key
    return _key(title)
