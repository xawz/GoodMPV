"""Show info from Simkl for people who are signed in: what's next, air dates, ratings,
your progress, which episodes are out but not in your folder, and what's coming up this week.

Everything is fetched in the background and cached on disk, so pages open instantly and
Simkl is asked at most every few hours per show."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from . import malpages
from .anilist import NotAsked, Offline, key as _akey, season_in
from .simkl import SimklError, _request

STALE = 6 * 3600                 # refetch a show's details/episodes after this long
CAL_URL = os.environ.get("GOODMPV_SIMKL_CAL", "https://data.simkl.in/calendar/{}.json")
IMG_HOST = os.environ.get("GOODMPV_SIMKL_IMG", "https://simkl.in")        # tests point this at a local server
UA = "GoodMPV/1.0 (desktop media player)"


def _key(t):
    return re.sub(r"[^a-z0-9]+", "", (t or "").lower().replace("&", "and"))


def _when(s):
    """Simkl date string -> aware local datetime (None if missing)."""
    if not s:
        return None
    try:
        d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        try:
            d = dt.datetime.fromisoformat(s[:10] + "T00:00:00+00:00")
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    try:
        return d.astimezone()
    except (OSError, OverflowError, ValueError):   # Windows can't do local time before 1970
        return d


def _time(d):
    return d.strftime("%I:%M %p").lstrip("0")


def _days(d):
    return (d.date() - dt.datetime.now().astimezone().date()).days


def _rel(d):
    n = _days(d)
    if n < 0:
        return "Out now"
    if n == 0:
        return "Today"
    if n == 1:
        return "Tomorrow"
    return f"in {n} days"


def _date(d, weekday=True):
    return (d.strftime("%a, %b ") if weekday else d.strftime("%b ")) + str(d.day)


def _code(s, e):
    return f"S{int(s):02d}E{int(e):02d}"


def poster_url(p, size="m"):
    if str(p or "").startswith("https://"):          # MyAnimeList gives whole addresses
        return p
    return f"https://simkl.in/posters/{p}_{size}.jpg" if p else ""


def movie_ext_url(title, year):
    q = f"{title} {year}" if year else title
    return "https://ext.to/browse/?q=" + urllib.parse.quote(q) + "&cat=1"


def _short(code, anime):
    """'S04E08' -> 'S04 E08' (anime: 'Ep. 8')."""
    m = re.match(r"S(\d+)E(\d+)", code or "")
    if m:
        return f"Ep. {int(m.group(2))}" if anime else f"S{m.group(1)} E{m.group(2)}"
    m = re.match(r"E(\d+)", code or "")
    return f"Ep. {int(m.group(1))}" if m else (code or "")


def _ts(s):
    d = _when(s)
    return d.timestamp() if d else 0


def ext_url(title, season, episode, anime):
    q = f"{title} {int(episode):02d}" if anime and not season else f"{title} {_code(season or 1, episode)}"
    return "https://ext.to/browse/?q=" + urllib.parse.quote(q) + "&cat=2&sub_cat=71"


def _uindex(q, cat, by_size=False):
    return "https://uindex.org/search.php?search=" + urllib.parse.quote(q) + f"&c={cat}" + ("&sort=size&order=DESC" if by_size else "")


def _nyaa_names(title, alt, season):
    """(search text for the title, season number) for nyaa.si. Both titles when Simkl knows two, as
    releases use either; "2nd Season" / "Season 2" in a title becomes the season number."""
    names = []
    for t in (title, alt):
        t = re.sub(r"\s+", " ", re.sub(r'["()|:]|(?<!\S)-+|-+(?!\S)', " ", t or "")).strip()     # nyaa: "-word" means without it
        m = re.search(r"\s+(?:(\d+)(?:st|nd|rd|th) Season|Season (\d+))$", t, re.I)
        if m:
            t = t[:m.start()]
            if (season or 1) == 1:
                season = int(m.group(1) or m.group(2))
        if t and t.lower() not in [n.lower() for n in names]:
            names.append(t)
    return (names[0] if len(names) == 1 else "(" + "|".join(f'"{n}"' for n in names) + ")") if names else "", season or 1


def _nyaa(q, by_size=False):
    return "https://nyaa.si/?f=0&c=1_0&q=" + urllib.parse.quote(q) + ("&s=size&o=desc" if by_size else "")


def alt_episode(title, alt, season, episode, anime):
    """The second site next to ext.to on an episode: nyaa.si for anime, uindex.org for TV."""
    code = _code(season or 1, episode)
    if anime:
        q, s = _nyaa_names(title, alt, season)
        n = f"{int(episode):02d}"
        # season 1 is usually just numbered ("Title - 05"), later seasons use S02E05
        return {"url": _nyaa(f"{q} ({_code(s, episode)}|{n})" if s == 1 else f"{q} {_code(s, episode)}"),
                "icon": "nyaa_logo.png", "tip": f"Find {code} on nyaa.si"}
    return {"url": _uindex(f"{title} {code}", 2), "icon": "uindex_logo.png", "tip": f"Find {code} on uindex.org"}


_STATUS = {"watching": "Watching", "completed": "Completed", "hold": "On hold", "dropped": "Dropped",
           "plantowatch": "Plan to watch"}


def _hm(m):
    m = int(m or 0)
    return (f"{m // 60} h {m % 60} min" if m % 60 else f"{m // 60} h") if m >= 60 else (f"{m} min" if m else "")


def _release(mv):
    """(theaters, digital) dates for a movie, US first, else the earliest anywhere."""
    th, dg = {}, {}
    for c in mv.get("release_dates") or []:
        for r in c.get("results") or []:
            d = _when(r.get("release_date"))
            if not d:
                continue
            box = th if r.get("type") in (2, 3) else dg if r.get("type") in (4, 5) else None
            if box is None:
                continue
            k = c.get("iso_3166_1")
            if k not in box or d < box[k]:
                box[k] = d
    pick = lambda b: b.get("US") or (min(b.values()) if b else None)
    t = pick(th) or _when(mv.get("released"))
    return t, pick(dg)


class ShowInfo(QObject):
    changed = Signal()
    _done = Signal(object, object)

    def __init__(self, settings, library, simkl, mal, tracker, parent=None):
        super().__init__(parent)
        self._st, self._lib, self._sk, self._mal, self._tr = settings, library, simkl, mal, tracker
        self._air, self._airAt, self._airBusy = {}, 0, False      # MyAnimeList entries still coming out -> dates
        self._where = {}                                          # (page id, season, episode) -> (MyAnimeList id, episode there)
        self._malAsked = {}
        self._dir = os.path.join(settings.folder, "simkl_info")
        self._mem = {}            # simkl id -> {"at", "kind", "show", "eps"}
        self._busy = set()
        self._remote = {}         # simkl id -> your list entry (status, watched episodes, …)
        self._byTitle = {}        # title key -> simkl id
        self._cal = []            # upcoming episodes of shows you're watching
        self._movies = {}         # simkl id -> your list entry for movies
        self._lists = {}          # rows for the library home
        self._meta = self._loadMeta()   # simkl id -> {rank, rating, status, released, at} for list badges/sorting
        self._metaBusy = False
        self._calAt = 0
        self._rev = 0
        self._done.connect(lambda cb, res: cb(res))
        simkl.changed.connect(self._onSimkl)
        mal.changed.connect(self._onSimkl)
        mal.matched.connect(self._bump)
        self._calTimer = QTimer(self, interval=3 * 3600 * 1000)
        self._calTimer.timeout.connect(self.refreshCalendar)
        self._calTimer.start()

    # ------------------------------------------------------------ plumbing
    def _bump(self):
        self._rev += 1
        self.changed.emit()

    def _revP(self): return self._rev
    rev = Property(int, _revP, notify=changed)

    def _skOn(self):
        return bool(self._sk.property("connected"))

    def _malOn(self):
        return bool(self._mal.property("active"))

    def _on(self):
        return self._skOn() or self._malOn()

    def _bg(self, fn, cb):
        def run():
            try:
                res = fn()
            except Exception as e:
                res = e
            self._done.emit(cb, res)
        threading.Thread(target=run, daemon=True).start()

    def _onSimkl(self):
        raw = (getattr(self._sk, "remote", None) if self._skOn() else None)
        mal = self._mal.entries if self._malOn() else None
        now = (id(raw), id(mal), self._skOn(), self._malOn())
        if now == self.__dict__.get("_rawSeen") or (raw is None and mal is None and not self._remote and not self._movies):
            return
        self._rawSeen, self._rawKeep = now, (raw, mal)           # (kept, so an id can't be reused)
        self._remote, self._byTitle, self._movies = {}, {}, {}
        self._fillMal()
        for it in raw or []:
            if it.get("kind") == "anime" and mal is not None:
                continue                                         # anime is MyAnimeList's
            sid = (it.get("ids") or {}).get("simkl")
            if not sid:
                continue
            if it.get("kind") == "movies":
                self._movies[sid] = it
                continue
            self._remote[sid] = it
            self._byTitle.setdefault(_key(it.get("title")), sid)
        if not self._skOn():
            self._calSk = self._calMovies = []
        self._joinCal()
        self._wantAir()
        self.refreshCalendar()
        self._makeLists()
        self._wantMeta()
        self._bump()

    # ------------------------------------------------------------ MyAnimeList
    def _fillMal(self):
        """Your MyAnimeList entries, put among the Simkl ones (with negative ids)."""
        self._malTitles = {}
        if not self._malOn():
            return
        for i, e in self._mal.entries.items():
            if not e["status"]:
                continue
            self._remote[-i] = malpages.list_entry(e, self._mal.watchedOf(i), self._air)
            for t in [e["title"], e["english"]] + e["other"]:
                if t:
                    self._malTitles.setdefault(_akey(t), -i)
            self._meta[-i] = {"rank": e["rank"], "rating": e["mean"], "status": "ended" if e["air"] == "finished_airing" else "airing",
                              "released": e["start"] if len(e["start"]) == 10 else "", "at": time.time()}

    def _joinCal(self):
        mal = malpages.calendar(self._mal.entries, self._air) if self._malOn() else []
        self._calRaw = list(getattr(self, "_calSk", [])) + mal
        self._makeUpcoming()
        self._makeLists()

    def _wantAir(self):
        """Air dates (AniList) of everything on your list that's still coming out, every 3 hours."""
        if not self._malOn() or self._airBusy:
            return
        ids = {i for i, e in self._mal.entries.items() if e["status"] in ("watching", "plan_to_watch", "on_hold") and e["air"] != "finished_airing"}
        if not ids or (time.time() - self._airAt < 3 * 3600 and ids <= set(self._air)):
            return
        self._airBusy = True

        def done(res):
            self._airBusy = False
            if isinstance(res, Exception):
                print("GoodMPV: air dates failed:", res)
                QTimer.singleShot(10 * 60 * 1000, self._wantAir)
                return
            for i in ids:                                        # AniList doesn't have it: don't ask again and again
                res.setdefault(i, {"next": 0, "dates": {}})
            self._air, self._airAt = res, time.time()
            self._fillMal()
            self._joinCal()
            self._bump()
        self._bg(lambda: malpages.airing(ids), done)

    def _malSeasons(self, title, base):
        """(seasons, what they depend on): a title picked by hand for one season takes that season's place."""
        groups = [dict(g, parts=list(g["parts"])) for g in self._mal.matcher.seasons(base, net=True) if g["sure"]]
        if title and groups and groups[0]["n"] != 1 and not any(g["n"] == 1 for g in groups):
            groups[0]["n"] = 1 if len(groups) == 1 else groups[0]["n"]
        for k, p in self._malPicks(title).items():
            part = {"mal": p["mal"], "eps": 0, "title": p.get("title") or "", "english": ""}
            groups = [g for g in groups if g["n"] != k] + [{"n": k, "sure": True, "parts": [part]}]
        return sorted(groups, key=lambda g: g["n"])

    def _malPicks(self, title):
        out = {}
        for k, p in (self._st.get("malPicks") or {}).items():
            t, _, s = k.rpartition("|")
            if t == title and s.isdigit() and int(s) > 1 and p.get("mal"):
                out[int(s)] = p
        return out

    def _malFetch(self, name, main, title, whole):
        """Get one page's data in the background. whole: every season (a show in your folder), else just this entry."""
        if name in self._busy or not self._mal.property("connected"):
            return
        if time.time() - self._malAsked.get(name, 0) < 60:       # it just failed: not again right away
            return
        self._busy.add(name)
        self._malAsked[name] = time.time()

        def work():
            node = self._mal.details(main)
            if not isinstance(node, dict) or not node.get("id"):
                raise SimklError("MyAnimeList has no details for this anime")
            t, en = "", ""
            if whole:
                groups = self._malSeasons(title, main)
            else:
                allOf = self._mal.matcher.seasons(main, net=True, root=True)
                groups = [g for g in allOf if any(p["mal"] == main for p in g["parts"])]
                if not groups or not groups[0]["sure"]:
                    groups = [{"n": season_in(node.get("title")) or 1, "sure": True, "parts": [{"mal": main, "eps": 0, "title": "", "english": ""}]}]
                elif groups[0]["n"] > 1:                         # releases are named after the show: "Title S02"
                    t, en = allOf[0]["parts"][0]["title"], allOf[0]["parts"][0]["english"]
            ids = list(dict.fromkeys(p["mal"] for g in groups for p in g["parts"]))[:50]
            ani = {}
            part = False
            try:
                ani = malpages.anilist_pages(ids)
            except Offline as e:                                 # still a page, only without names and dates
                print("GoodMPV: episode names failed:", e)
                part = True
            lengths = {i: self._mal.entries[i]["total"] for i in ids if i in self._mal.entries}
            lengths[main] = int(node.get("num_episodes") or 0)
            return {"at": time.time() - (STALE - 600 if part else 0), "kind": "anime", "show": malpages.show(node, ani, ids, t, en),
                    "eps": malpages.episodes(groups, ani, lengths), "groups": groups, "picks": {str(k): p["mal"] for k, p in self._malPicks(title).items()}}

        def done(res):
            self._busy.discard(name)
            if isinstance(res, Exception):
                print("GoodMPV: anime info failed:", name, res)
                if getattr(res, "status", 0) == 401:
                    self._mal._ranOut()
                return
            self._malAsked.pop(name, None)
            self._store(name, res)
            self._makeLists()
            self._bump()
        self._bg(work, done)

    def _malDoc(self, name, main, title, whole):
        d = self._load(name)
        if d is not None and whole and d.get("picks") != {str(k): p["mal"] for k, p in self._malPicks(title).items()}:
            d = None
        if d is None or time.time() - d.get("at", 0) > STALE:
            self._malFetch(name, main, title, whole)
        return d

    def _malShow(self, title, path):
        """The page of an anime in your folder: all its seasons, each from its own MyAnimeList entry."""
        try:
            base = self._mal.baseFor(title, path)
        except NotAsked:
            k = "base|" + title
            if k not in self._busy and time.time() - self._malAsked.get(k, 0) > 60:
                self._busy.add(k)
                self._malAsked[k] = time.time()

                def done(res):
                    self._busy.discard(k)
                    if isinstance(res, Exception):
                        print("GoodMPV: matching failed:", res)
                    else:
                        self._bump()
                self._bg(lambda: self._mal.baseFor(title, path, net=True), done)
            return {"loading": True}
        if not base:
            return {}
        main = int(base["mal"])
        d = self._malDoc(f"all-{main}", main, title, True)
        return self._malBuild(main, d) if d else {"loading": True}

    def _malEntryPage(self, sid):
        d = self._malDoc(str(sid), -sid, "", False)
        return self._malBuild(-sid, d) if d else {"loading": True}

    def _malBuild(self, main, d):
        sid = -main
        ids = list(dict.fromkeys(e["mal"] for e in d["eps"])) or [main]
        on = [self._mal.entries[i] for i in ids if i in self._mal.entries and self._mal.entries[i]["status"]]
        # several seasons, each with its own state: the one you're watching speaks for the show
        focus = next((e for e in on if e["status"] == "watching"), None) or next((e for e in on if e["status"] in ("on_hold", "plan_to_watch")), None) \
            or (on[-1] if on else None)
        mine = {}
        if focus:
            mine = dict(malpages.list_entry(focus, self._mal.watchedOf(focus["mal"]), self._air), next="")
            since = sorted(e["since"] for e in on if e["since"])
            mine["added"] = since[0] if since else ""
        seen = {i: self._mal.watchedOf(i) for i in ids}
        mine["watched"] = [[e["season"], e["episode"]] for e in d["eps"] if e["malEp"] in seen[e["mal"]]]
        if not focus and not mine["watched"]:
            mine = {}
        for e in d["eps"]:
            self._where[(sid, int(e["season"]), int(e["episode"]))] = (e["mal"], e["malEp"])
        out = self._build(sid, d, True, None, mine)
        out["progress"]["have"] = bool(on)
        url = lambda i: f"https://myanimelist.net/anime/{i}"
        first = {}
        for e in d["eps"]:
            first.setdefault(str(e["season"]), url(e["mal"]))
        out.update(service="MyAnimeList", simklUrl="", malUrl=url(main), malUrls=first)
        out["info"]["network"] = ", ".join(d["show"].get("studios") or []) or "—"
        out["info"]["networkLabel"] = "Studio"
        return out

    # ------------------------------------------------------------ which Simkl show is this?
    def _idFor(self, title, path):
        picks = self._st.get("simklPicks") or {}
        p = picks.get(title)
        if p:
            ids = p.get("ids") or {}
            sid = ids.get("simkl") or ids.get("simkl_id")
            if sid:
                return int(sid)
        m = self._sk._matches.get(path) if path else None
        if m and m.get("show"):
            sid = (m["show"].get("ids") or {}).get("simkl") or (m["show"].get("ids") or {}).get("simkl_id")
            if sid:
                return int(sid)
        return self._byTitle.get(_key(title))

    # ------------------------------------------------------------ fetching
    def _cachePath(self, sid):
        return os.path.join(self._dir, f"{sid}.json")

    def _load(self, sid):
        if sid in self._mem:
            return self._mem[sid]
        try:
            with open(self._cachePath(sid), encoding="utf-8") as f:
                self._mem[sid] = json.load(f)
        except (OSError, ValueError):
            return None
        return self._mem[sid]

    def _fetch(self, sid, kind):
        if sid in self._busy or not self._skOn() or sid <= 0:
            return
        self._busy.add(sid)
        cid, tok = self._sk._cid(), self._sk._token()

        def work():
            if kind == "movies":
                mv = _request("GET", f"/movies/{sid}", cid, tok, params={"extended": "full"}, timeout=20)
                if not isinstance(mv, dict) or not mv.get("title"):
                    raise SimklError("Simkl has no details for this movie")
                return {"at": time.time(), "kind": "movies", "show": mv, "eps": []}
            kinds = (kind, "tv" if kind == "anime" else "anime")
            last = None
            for k in kinds:
                try:
                    show = _request("GET", f"/{k}/{sid}", cid, tok, params={"extended": "full"}, timeout=20)
                    eps = _request("GET", f"/{k}/episodes/{sid}", cid, tok, params={"extended": "full"}, timeout=20)
                except SimklError as e:
                    last = e
                    continue
                if isinstance(show, dict) and show.get("title"):
                    return {"at": time.time(), "kind": k, "show": show, "eps": eps if isinstance(eps, list) else []}
            raise last or SimklError("Simkl has no details for this show")

        def done(res):
            self._busy.discard(sid)
            if isinstance(res, Exception):
                print("GoodMPV: show info failed:", sid, res)
                return
            self._store(sid, res)
            self._noteMeta(sid, res["show"])
            self.refreshCalendar(local_only=True)
            self._makeLists()
            self._bump()
        self._bg(work, done)

    def _store(self, sid, res):
        self._mem[sid] = res
        try:
            os.makedirs(self._dir, exist_ok=True)
            tmp = self._cachePath(sid) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(res, f)
            os.replace(tmp, self._cachePath(sid))
        except OSError:
            pass

    def _get(self, sid, kind):
        """Cached data for a show (maybe old); fetches fresh data in the background if needed."""
        d = self._load(sid)
        if d is None or time.time() - d.get("at", 0) > STALE:
            self._fetch(sid, kind)
        return d

    # ------------------------------------------------------------ the show page
    @Slot(str, str, str, result="QVariantMap")
    def forShow(self, title, category, path):
        if not self._on() or category == "movie":
            return {}
        if self._tr.ownsMal(path):
            return self._malShow(title, path)
        if not self._skOn():
            return {}
        sid = self._idFor(title, path)
        if not sid:
            return {}
        d = self._get(sid, "anime" if category == "anime" else "tv")
        if not d:
            return {"loading": True}
        return self._build(sid, d, category == "anime", self._remap(path, d))

    def _remap(self, path, d):
        """Simkl season -> your folder's season, when they differ. Sequels often have their own
        Simkl entry starting again at season 1 (Cyberpunk: Edgerunners II), while your files call
        them season 2. Simkl's own reading of the file says which; else a one-season entry is
        lined up with the season your files use."""
        try:
            local = int((self._lib.item(path) or {}).get("season") or 0)
        except (TypeError, ValueError):
            local = 0
        if local <= 0:
            return {}
        m = self._sk._matches.get(path) if path else None
        ep = (m or {}).get("episode") or {}
        if m and ep:
            try:
                sk = int(ep.get("season") or 1)
            except (TypeError, ValueError):
                sk = 1
            return {sk: local} if sk != local else {}
        seasons = {int(e.get("season") or 1) for e in d.get("eps") or [] if e.get("type") in (None, "episode") and int(e.get("season") or 1) > 0}
        if len(seasons) == 1 and local not in seasons:
            return {seasons.pop(): local}
        return {}

    @Slot(int, str, result="QVariantMap")
    def forId(self, sid, kind):
        """Info for a show or movie straight from Simkl (it isn't in your folder)."""
        if not self._on() or not sid:
            return {}
        if sid < 0:
            return self._malEntryPage(sid) if self._malOn() else {}
        d = self._get(sid, kind)
        if not d:
            return {"loading": True}
        if kind == "movies" or d.get("kind") == "movies":
            return self._buildMovie(sid, d)
        return self._build(sid, d, kind == "anime" or d.get("kind") == "anime")

    def _build(self, sid, d, anime, remap=None, mine=None):
        remap = remap or {}
        show, eps = d["show"], d["eps"]
        mine = (self._remote.get(sid) or {}) if mine is None else mine
        seen = {tuple(x) for x in mine.get("watched") or []}
        now = dt.datetime.now().astimezone()
        name = show.get("title") or mine.get("title") or ""

        rows = []
        for e in eps:
            if e.get("type") not in (None, "episode") or not e.get("episode"):
                continue
            sk = int(e.get("season") or 1)        # Simkl's season number
            s = remap.get(sk, sk)                 # the one your folder uses
            n = int(e["episode"])
            when = _when(e.get("date"))
            aired = bool(e.get("aired")) or (when is not None and when <= now)
            rows.append({"season": s, "sk": sk, "episode": n, "code": _code(s, n), "title": e.get("title") or "",
                         "aired": aired, "watched": (sk, n) in seen, "when": when,
                         "img": (e["img"] if e["img"].startswith("https://") else f"{IMG_HOST}/episodes/{e['img']}_w.jpg") if e.get("img") else ""})
        rows.sort(key=lambda r: (r["season"], r["episode"]))

        status = (show.get("status") or "").lower()
        label = {"airing": "AIRING", "ended": "ENDED", "canceled": "CANCELED", "cancelled": "CANCELED",
                 "upcoming": "UPCOMING", "tba": "UPCOMING"}.get(status, status.upper())
        bits = [str(show["year"])] if show.get("year") else []
        if show.get("genres"):
            bits.append(", ".join(show["genres"][:3]))
        if show.get("network"):
            bits.append(show["network"])
        if show.get("runtime"):
            bits.append(f"{show['runtime']} min")
        chips = []
        rt = show.get("ratings") or {}
        if (rt.get("simkl") or {}).get("rating"):
            chips.append({"text": f"{rt['simkl']['rating']:.1f} Simkl", "star": True})
        if (rt.get("imdb") or {}).get("rating"):
            chips.append({"text": f"{rt['imdb']['rating']:.1f} IMDb", "star": False})
        if (rt.get("mal") or {}).get("rating"):
            chips.append({"text": f"{rt['mal']['rating']:.2f} MAL", "star": sid < 0})
        if sid < 0 and show.get("rank"):
            chips.append({"text": f"#{show['rank']} on MyAnimeList", "star": False})
        if show.get("certification"):
            chips.append({"text": show["certification"], "star": False})
        if mine.get("rating"):
            chips.append({"text": f"Your rating · {mine['rating']}/10", "star": False})
        elif mine.get("status") and mine["status"] != "watching":
            chips.append({"text": "On your list · " + _STATUS.get(mine["status"], mine["status"]), "star": False})

        nxt = next((r for r in rows if not r["aired"] and r["when"]), None)
        next_ = {}
        if nxt:
            w = nxt["when"]
            days = _days(w)
            next_ = {"code": nxt["code"] + (" · " + nxt["title"] if nxt["title"] and not nxt["title"].lower().startswith("episode") else ""),
                     "when": w.strftime("%A, %b ") + str(w.day) + " · " + _time(w) + (" on " + show["network"] if show.get("network") else ""),
                     "big": "Today" if days <= 0 else ("Tomorrow" if days == 1 else f"{days} days"),
                     "small": ""}

        aired = [r for r in rows if r["aired"]]
        done_ = [r for r in aired if r["watched"]]
        left = len(aired) - len(done_)
        rtm = int(show.get("runtime") or 0)
        mins = left * rtm
        upnext = mine.get("next") or ""
        mm = re.fullmatch(r"(?:S(\d+))?E(\d+)", upnext.strip().upper()) if upnext else None
        if mm:                               # Simkl's "E10" / "S01E10", in your folder's numbering
            sk = int(mm.group(1) or 1)
            upnext = _code(remap.get(sk, sk), int(mm.group(2)))
        upnext = upnext or next((r["code"] for r in aired if not r["watched"]), "")
        since = _when(mine.get("added"))
        prog = {"have": bool(mine), "watched": len(done_), "aired": len(aired),
                "frac": (len(done_) / len(aired)) if aired else 0,
                "left": (f"{left} episode" + ("s" if left != 1 else "") + (f" · {mins // 60} h {mins % 60} min" if mins >= 60 else (f" · {mins} min" if mins else ""))) if left else "All caught up",
                "upNext": upnext or "—", "since": since.strftime("%b %Y") if since else "—",
                "sinceLabel": "Watching since" if mine.get("status") in ("watching", "completed", "hold") else "Added",
                "status": {"watching": "Watching", "completed": "Completed", "hold": "On hold", "dropped": "Dropped",
                           "plantowatch": "Plan to watch"}.get(mine.get("status") or "", "Not on your list")}
        airs = show.get("airs") or {}
        airs_txt = "—"
        if airs.get("day") and airs.get("time"):
            # Simkl gives the network's local time; show it in yours using the next episode when we have one
            airs_txt = (nxt["when"].strftime("%A") + "s · " + _time(nxt["when"])) if nxt else (airs["day"] + "s · " + airs["time"].lstrip("0"))
        info = {"status": f"{label.title()}" + (f" · Season {nxt['season']}" if nxt else ""), "airs": airs_txt,
                "network": show.get("network") or "—", "episodes": f"{len(rows)} total · {len(aired)} out"}

        by_season = {}
        for r in rows:
            ext = r["aired"] and not r["watched"]
            by_season.setdefault(r["season"], []).append({
                "season": r["season"], "skSeason": r["sk"], "episode": r["episode"], "code": r["code"], "title": r["title"],
                "aired": r["aired"], "watched": r["watched"], "ext": ext, "img": r["img"],
                "extUrl": ext_url(name, r["season"], r["episode"], anime) if ext else "",
                "alt": alt_episode(name, show.get("en_title"), r["season"], r["episode"], anime) if ext else {},
                "when": ("aired " + _date(r["when"], False)) if r["aired"] and r["when"] else (_date(r["when"]) + " · " + _rel(r["when"]) if r["when"] else ("" if r["aired"] else "Date not announced")),
                "soon": bool(r["when"]) and not r["aired"] and _days(r["when"]) <= 7})
        mal = str((show.get("ids") or {}).get("mal") or "")
        return {"ok": True, "title": name, "altTitle": show.get("en_title") or "", "anime": anime,
                "watching": mine.get("status") == "watching",
                "wide": (show["fanart"] if show["fanart"].startswith("https://") else f"{IMG_HOST}/fanart/{show['fanart']}_w.jpg") if show.get("fanart") else poster_url(show.get("poster")),
                "service": "Simkl",
                "malUrl": ("https://myanimelist.net/anime/" + mal if mal.isdigit() else
                           "https://myanimelist.net/anime.php?cat=anime&q=" + urllib.parse.quote(name)) if anime else "",
                "badge": label, "badgeGreen": status == "airing", "line": " · ".join(bits),
                "simklUrl": f"https://simkl.com/{'anime' if anime else 'tv'}/{sid}", "sid": sid,
                "poster": poster_url(show.get("poster")),
                "chips": chips, "overview": (show.get("overview") or "").strip(), "next": next_,
                "progress": prog, "info": info, "seasons": {str(k): v for k, v in by_season.items()},
                "updated": "updated " + ("today" if _days(dt.datetime.fromtimestamp(d["at"]).astimezone()) == 0 else
                                         dt.datetime.fromtimestamp(d["at"]).strftime("%b ") + str(dt.datetime.fromtimestamp(d["at"]).day))}

    @Slot("QVariantList", "QVariantMap", result="QVariantList")
    def seasons(self, local, info):
        """Your folder's seasons with Simkl's episodes merged in: ones that are out but not in
        your folder, and ones still to come. Every aired episode you haven't watched gets ext.to."""
        local = list(local or [])
        sim = (info or {}).get("seasons") or {}
        if not sim:
            return local
        out = {}
        for s in local:
            nums = {e.get("season") for e in s.get("eps") or []}
            n = next(iter(nums)) if len(nums) == 1 else None
            out[n if n is not None else ("x", s.get("label"))] = {"label": s.get("label"), "eps": list(s.get("eps") or [])}
        for sk, eps in sim.items():
            n = int(sk)
            box = out.setdefault(n, {"label": f"Season {n}" if n > 0 else "Specials", "eps": []})
            have = {e.get("episode"): e for e in box["eps"] if e.get("season") == n}
            for e in eps:
                mine = have.get(e["episode"])
                if mine is not None:
                    mine = dict(mine)
                    if e.get("img"):
                        mine["still"] = e["img"]            # the official still instead of a frame from the file
                    if e["aired"] and not e["watched"] and not mine.get("watched"):
                        mine.update(ext=True, extUrl=e["extUrl"], alt=e["alt"])
                    if e["watched"] and not mine.get("watched") and not mine.get("partial"):
                        mine["watched"] = True
                    have[e["episode"]] = mine
                    continue
                if not e["aired"] and not e["soon"] and any(not x["aired"] and x["episode"] < e["episode"] for x in eps):
                    continue                                    # only the next one or two still to come
                have[e["episode"]] = {"simkl": True, "season": n, "skSeason": e.get("skSeason", n), "episode": e["episode"], "code": e["code"],
                                      "label": f"Episode {e['episode']}" + (" · " + e["title"] if e["title"] and not e["title"].lower().startswith("episode") else ""),
                                      "info": e["code"] + (" · " + e["when"] if e["aired"] and e["when"] else ""), "missing": e["aired"], "future": not e["aired"],
                                      "watched": e["watched"], "ext": e["ext"], "extUrl": e["extUrl"], "alt": e["alt"],
                                      "whenText": e["when"] if not e["aired"] else "", "soon": e["soon"],
                                      # not in your folder: its own picture only for shows you're watching,
                                      # else the show's one picture for every episode (a single small download)
                                      "still": (e.get("img") if (info or {}).get("watching") else "") or (info or {}).get("wide") or ""}
            box["eps"] = [x for x in box["eps"] if x.get("season") != n] + list(have.values())
            box["eps"].sort(key=lambda x: (x.get("season") or 0, x.get("episode") or 0))
        keys = sorted(out, key=lambda k: (1, 0) if isinstance(k, tuple) else ((k == 0), k))
        return [out[k] for k in keys]

    @Slot("QVariantList", str, result=str)
    def watchingSeason(self, seasons, resume):
        """The season you're in the middle of, for its green tab: the one with an episode you stopped
        halfway, else the one with the next episode after the last you watched. "" if you haven't
        started the show or have seen everything that's out."""
        eps = [(s.get("label") or "", e) for s in seasons or [] if s.get("label") != "Specials" for e in s.get("eps") or []]
        for label, e in eps:
            if e.get("partial") and e.get("path") and e.get("path") == resume:
                return label
        seen = [i for i, (_, e) in enumerate(eps) if e.get("watched") or e.get("partial")]
        if not seen:
            return ""
        todo = [i for i, (_, e) in enumerate(eps) if not e.get("watched") and not e.get("future")]
        after = [i for i in todo if i >= seen[-1]] or todo
        if after:
            return eps[after[0]][0]
        last = eps[seen[-1]][0]                       # caught up, but this season is still coming out
        return last if any(label == last and e.get("future") for label, e in eps) else ""

    @Slot(str, str, int, bool, result="QVariantList")
    def seasonLinks(self, title, alt, season, anime):
        """Search buttons for a whole season, biggest files first: ext.to, plus nyaa.si (anime) or uindex.org."""
        if not title or season < 1:
            return []
        code = f"S{season:02d}"
        q = f"{title} {code}"
        if anime:
            nq, ns = _nyaa_names(title, alt, season)
            code = f"S{ns:02d}"
            q = f"{_nyaa_names(title, '', season)[0]} {code}"
            second = {"url": _nyaa(f"{nq} {code}", True), "icon": "nyaa_logo.png", "tip": f"Find {code} on nyaa.si, biggest first"}
        else:
            second = {"url": _uindex(q, 2, True), "icon": "uindex_logo.png", "tip": f"Find {code} on uindex.org, biggest first"}
        return [{"url": "https://ext.to/browse/?q=" + urllib.parse.quote(q) + "&cat=2&sub_cat=71&sort=size&order=desc",
                 "icon": "ext_logo.png", "tip": f"Find {code} on ext.to, biggest first", "code": code}, dict(second, code=code)]

    @Slot(str)
    def openUrl(self, url):
        from PySide6.QtGui import QDesktopServices
        from PySide6.QtCore import QUrl
        if url.startswith("https://"):
            QDesktopServices.openUrl(QUrl(url))

    # ------------------------------------------------------------ coming up (library home)
    @Slot()
    def refreshCalendar(self, local_only=False):
        if not self._on() or not self._remote:
            self._cal = []
            return
        if not self._skOn():
            self._joinCal()
            return
        if local_only or time.time() - self._calAt < 2 * 3600:
            self._makeUpcoming()
            self._makeLists()
            return
        self._calAt = time.time()

        calPath = os.path.join(self._st.folder, "simkl_calendar.json")

        def work():
            # Simkl's release calendar changes about once a day: kept on disk for 6 hours
            try:
                if time.time() - os.path.getmtime(calPath) < 6 * 3600:
                    with open(calPath, encoding="utf-8") as f:
                        c = json.load(f)
                    return c["shows"], c["movies"]
            except (OSError, ValueError, KeyError):
                pass
            out, mv = [], []
            for k in ("tv", "anime"):
                req = urllib.request.Request(CAL_URL.format(k), headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=30) as r:
                    for x in json.loads(r.read()):
                        x["_anime"] = k == "anime"
                        out.append(x)
            try:
                req = urllib.request.Request(CAL_URL.format("movie_release"), headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=30) as r:
                    mv = json.loads(r.read())
            except (OSError, ValueError):
                pass
            try:
                with open(calPath + ".tmp", "w", encoding="utf-8") as f:
                    json.dump({"shows": out, "movies": mv}, f)
                os.replace(calPath + ".tmp", calPath)
            except OSError:
                pass
            return out, mv

        def done(res):
            if isinstance(res, Exception):
                print("GoodMPV: Simkl calendar failed:", res)
                self._calAt = 0
                return
            self._calSk, self._calMovies = res
            self._joinCal()
            self._bump()
        self._bg(work, done)

    def _makeUpcoming(self):
        raw = getattr(self, "_calRaw", [])
        watching = {sid: it for sid, it in self._remote.items() if it.get("status") == "watching"}
        now = dt.datetime.now().astimezone()
        best = {}
        for x in raw:
            sid = (x.get("ids") or {}).get("simkl_id")
            if sid not in watching:
                continue
            w = _when(x.get("date"))
            if not w or (now - w).total_seconds() > 36 * 3600:
                continue
            if sid not in best or w < best[sid][0]:
                best[sid] = (w, x)
        cards = []
        for sid, (w, x) in best.items():
            ep = x.get("episode") or {}
            code = _code(ep["season"], ep["episode"]) if ep.get("season") else (f"Episode {ep.get('episode')}" if ep.get("episode") else "")
            out = w <= now
            cards.append({"sid": sid, "title": x.get("title") or watching[sid].get("title", ""), "code": code, "at": w.timestamp(),
                          "when": "Out now" if out else (_date(w) + " · " + _rel(w)), "hot": out or _days(w) == 0,
                          "poster": poster_url(x.get("poster")),
                          "url": x.get("url") or "", "days": _days(w)})
        cards.sort(key=lambda c: c["at"])
        self._cal = cards
        # shows between seasons: next episode is further out than the calendar reaches
        ret = []
        for sid, it in watching.items():
            if sid in best or not it.get("notAired") or sid < 0:
                continue
            d = self._load(sid)
            if d is None:
                if len(self._busy) < 3:
                    self._fetch(sid, "anime" if it.get("kind") == "anime" else "tv")
                continue
            fut = [(_when(e.get("date")), e) for e in d["eps"] if not e.get("aired") and e.get("date")]
            fut = [(w, e) for w, e in fut if w and w > now]
            if fut:
                w, e = min(fut, key=lambda t: t[0])
                what = f"Season {e['season']}" if e.get("season") and e.get("episode") == 1 else (_code(e.get("season") or 1, e["episode"]) if e.get("episode") else "")
                ret.append({"sid": sid, "title": it.get("title", ""), "what": what, "w": w})
        ret.sort(key=lambda r: r["w"])
        self._ret = ret

    def _upP(self): return self._cal[:8]
    upcoming = Property("QVariantList", _upP, notify=changed)

    def _retP(self):
        ret = getattr(self, "_ret", [])[:4]
        return " · ".join(f"{r['title']}" + (f" {r['what']}" if r["what"] else "") + " · " + r["w"].strftime("%b %Y") for r in ret)
    returning = Property(str, _retP, notify=changed)

    @Slot(str, result=str)
    def badgeFor(self, title):
        """Poster badge for a show in your library: when its next episode comes out."""
        if not self._on():
            return ""
        sid = self._byTitle.get(_key(title))
        own = self._malIdsOf(title)
        if own:
            c = next((c for c in self._cal if c["sid"] in own), None)
            if c and c["days"] <= 7:
                return "OUT NOW" if c["days"] <= 0 else "NEXT · " + dt.datetime.fromtimestamp(c["at"]).strftime("%a").upper()
            known = [self._mal.entries[-i] for i in own if -i in self._mal.entries]
            return "ENDED" if known and all(e["air"] == "finished_airing" for e in known) and len(known) == len(own) else ""
        if not sid:
            return ""
        c = next((c for c in self._cal if c["sid"] == sid), None)
        if c:
            if c["days"] <= 0:
                return "OUT NOW"
            if c["days"] <= 7:
                return "NEXT · " + dt.datetime.fromtimestamp(c["at"]).strftime("%a").upper()
        r = next((r for r in getattr(self, "_ret", []) if r["sid"] == sid), None)
        if r:
            return "RETURNS " + r["w"].strftime("%b").upper()
        d = self._mem.get(sid)
        if d and (d["show"].get("status") or "").lower() == "ended":
            return "ENDED"
        return ""

    def _malIdsOf(self, title, entry=None):
        """The page ids of every season of an anime in your folder, from what's already known ([] for anything else)."""
        if not self._malOn():
            return []
        x = entry or next((x for x in self._lib._items.get("anime") or [] if x["title"] == title), None)
        if not x or not x["eps"]:
            return []
        try:
            base = self._mal.baseFor(x["title"], x["eps"][0]["path"])
            if not base:
                return []
            ids = [-int(p["mal"]) for p in self._malPicks(x["title"]).values()]
            try:
                return [-p["mal"] for g in self._mal.matcher.seasons(base["mal"], net=False) if g["sure"] for p in g["parts"]] + ids
            except NotAsked:
                return [-int(base["mal"])] + ids
        except NotAsked:
            return []

    def _localAnime(self, sid, title):
        """The anime in your folder that a MyAnimeList entry belongs to."""
        for x in self._lib._items.get("anime") or []:
            if sid in self._malIdsOf(x["title"], x) or _akey(x["title"]) == _akey(title):
                return x["id"]
        for x in self._lib._items.get("movies") or []:
            at = self._mal.look(x["versions"][0]["path"], ask=False)
            if at and at != "?" and -at[0] == sid:
                return x["id"]
        return ""

    @Slot(str, result=str)
    def libraryId(self, title):
        """The library item for a Coming-up card, if the show is in your folder."""
        k = _key(title)
        if self._malOn() and _akey(title) in getattr(self, "_malTitles", {}):
            own = self._localAnime(self._malTitles[_akey(title)], title)
            if own:
                return own
        for sec in self._lib.property("sections") or []:
            for it in sec.get("items") or []:
                if _key(it.get("title")) == k:
                    return it.get("id") or ""
        sid = self._byTitle.get(k)
        if sid:
            for sec in self._lib.property("sections") or []:
                for it in sec.get("items") or []:
                    if self._byTitle.get(_key(it.get("title"))) == sid:
                        return it.get("id") or ""
        return ""

    # ------------------------------------------------------------ a movie that isn't in your folder
    def _buildMovie(self, sid, d):
        mv = d["show"]
        mine = self._movies.get(sid) or {}
        name = mv.get("title") or mine.get("title") or ""
        year = mv.get("year") or mine.get("year")
        th, dg = _release(mv)
        now = dt.datetime.now().astimezone()
        if dg and dg <= now:
            badge, green = "ON DIGITAL", True
            nxt = {"label": "RELEASE", "code": "Out on digital",
                   "when": "Since " + dg.strftime("%b ") + str(dg.day) + dg.strftime(", %Y") + (" · in theaters " + th.strftime("%b ") + str(th.day) + th.strftime(", %Y") if th else ""),
                   "big": "Available", "small": "to download"}
        elif th and th <= now:
            badge, green = "IN THEATERS", False
            nxt = {"label": "RELEASE", "code": "In theaters",
                   "when": "Since " + th.strftime("%b ") + str(th.day) + (" · on digital " + _date(dg, False) if dg else " · not on digital yet"),
                   "big": (f"{_days(dg)} days" if dg else "Not yet"), "small": ("until digital" if dg else "on digital")}
        elif th:
            n = _days(th)
            badge, green = "COMING SOON", False
            nxt = {"label": "RELEASE", "code": "In theaters " + th.strftime("%A, %b ") + str(th.day),
                   "when": th.strftime("%Y") + (" · on digital " + _date(dg, False) if dg else ""),
                   "big": "Today" if n <= 0 else ("Tomorrow" if n == 1 else f"{n} days"), "small": ""}
        else:
            badge, green, nxt = "", False, {}
        bits = [str(year)] if year else []
        if mv.get("genres"):
            bits.append(", ".join(mv["genres"][:3]))
        if mv.get("runtime"):
            bits.append(_hm(mv["runtime"]))
        chips = []
        rt = mv.get("ratings") or {}
        if (rt.get("simkl") or {}).get("rating"):
            chips.append({"text": f"{rt['simkl']['rating']:.1f} Simkl", "star": True})
        if (rt.get("imdb") or {}).get("rating"):
            chips.append({"text": f"{rt['imdb']['rating']:.1f} IMDb", "star": False})
        if mv.get("certification"):
            chips.append({"text": mv["certification"], "star": False})
        if mine.get("rating"):
            chips.append({"text": f"Your rating · {mine['rating']}/10", "star": False})
        elif mine.get("status"):
            chips.append({"text": "On your list · " + _STATUS.get(mine["status"], mine["status"]), "star": False})
        rel = _when(mv.get("released"))
        added = _when(mine.get("added"))
        return {"ok": True, "movie": True, "title": name, "badge": badge, "badgeGreen": green, "line": " · ".join(bits),
                "chips": chips, "overview": (mv.get("overview") or "").strip(), "next": nxt,
                "ext": {"label": "Find on ext.to", "url": movie_ext_url(name, year)},
                "alt": {"url": _uindex(f"{name} {year}" if year else name, 1), "icon": "uindex_logo.png", "tip": "Find on uindex.org"},
                "simklUrl": f"https://simkl.com/movies/{sid}", "poster": poster_url(mv.get("poster")),
                "watched": mine.get("status") == "completed",
                "released": bool(th and th <= now) or bool(dg and dg <= now),
                "details": [{"k": "Released", "v": (rel.strftime("%b ") + str(rel.day) + rel.strftime(", %Y")) if rel else "—"},
                            {"k": "Runtime", "v": _hm(mv.get("runtime")) or "—"},
                            {"k": "Rated", "v": mv.get("certification") or "—"},
                            {"k": "Director", "v": mv.get("director") or "—"},
                            {"k": "Country", "v": mv.get("country") or "—"}],
                "mine": [{"k": "Your list", "v": _STATUS.get(mine.get("status") or "", "Not on your list")},
                         {"k": "Added", "v": (added.strftime("%b ") + str(added.day) + added.strftime(", %Y")) if added else "—"},
                         {"k": "Simkl rank", "v": f"#{mv['rank']}" if mv.get("rank") else "—"},
                         {"k": "Your rating", "v": f"{mine['rating']}/10" if mine.get("rating") else "Not rated"}],
                "updated": "updated " + ("today" if _days(dt.datetime.fromtimestamp(d["at"]).astimezone()) == 0 else
                                         dt.datetime.fromtimestamp(d["at"]).strftime("%b ") + str(dt.datetime.fromtimestamp(d["at"]).day))}

    @Slot(int)
    def markMovieWatched(self, sid):
        if not self._skOn() or sid <= 0:
            return
        cid, tok = self._sk._cid(), self._sk._token()
        body = {"movies": [{"ids": {"simkl": int(sid)}, "watched_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}]}

        def done(res):
            if isinstance(res, Exception):
                print("GoodMPV: mark movie watched failed:", res)
                return
            it = self._movies.get(sid)
            if it is not None:
                it["status"] = "completed"
            self._makeLists()
            self._bump()
            self._sk.pullWatched()
        self._bg(lambda: _request("POST", "/sync/history", cid, tok, body), done)

    # ------------------------------------------------------------ rank / rating / status for list rows
    def _loadMeta(self):
        try:
            with open(os.path.join(self._dir, "meta.json"), encoding="utf-8") as f:
                return {int(k): v for k, v in json.load(f).items()}
        except (OSError, ValueError):
            return {}

    def _saveMeta(self):
        try:
            os.makedirs(self._dir, exist_ok=True)
            tmp = os.path.join(self._dir, "meta.json.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._meta, f)
            os.replace(tmp, os.path.join(self._dir, "meta.json"))
        except OSError:
            pass

    def _noteMeta(self, sid, x):
        rt = ((x.get("ratings") or {}).get("simkl") or {}).get("rating")
        self._meta[sid] = {"rank": x.get("rank") or 0, "rating": rt or 0, "status": (x.get("status") or "").lower(),
                           "released": x.get("released") or x.get("first_aired") or "", "at": time.time()}

    def _wantMeta(self):
        """Fetch details (rank, rating, ended or airing) for titles on your plan-to-watch list, a few at a time."""
        if self._metaBusy or not self._skOn():
            return
        todo = []
        for sid, it in list(self._remote.items()) + list(self._movies.items()):
            if it.get("status") != "plantowatch" or sid < 0:
                continue
            m = self._meta.get(sid)
            if m and time.time() - m.get("at", 0) < 3 * 86400:
                continue
            todo.append((sid, "movies" if it.get("kind") == "movies" else ("anime" if it.get("kind") == "anime" else "tv")))
        if not todo:
            return
        self._metaBusy = True
        cid, tok = self._sk._cid(), self._sk._token()

        def work():
            got = []
            for i, (sid, k) in enumerate(todo[:80]):
                try:
                    x = _request("GET", f"/{k}/{sid}", cid, tok, params={"extended": "full"}, timeout=20)
                except SimklError as e:
                    if e.status == 401:
                        break
                    continue
                if isinstance(x, dict) and x.get("title"):
                    got.append((sid, k, x))
                if i % 10 == 9:
                    self._done.emit(self._metaGot, list(got))
                    got = []
                time.sleep(0.15)
            return got

        def done(res):
            self._metaBusy = False
            if not isinstance(res, Exception):
                self._metaGot(res)
            self._saveMeta()

        self._bg(work, done)

    def _metaGot(self, got):
        for sid, k, x in got:
            self._noteMeta(sid, x)
            if k == "movies" and sid not in self._mem:
                self._store(sid, {"at": time.time(), "kind": "movies", "show": x, "eps": []})
        if got:
            self._makeLists()
            self._bump()

    # ------------------------------------------------------------ rows on the library home
    def _card(self, sid, it, kind, **kw):
        c = {"sid": sid, "kind": kind, "title": it.get("title") or "", "poster": poster_url(it.get("poster")),
             "cap": "", "hot": False, "cnt": 0, "tag": "", "tagBg": "", "tagFg": "", "year": it.get("year") or 0}
        c.update(kw)
        return c

    @staticmethod
    def _kind(it):
        return "movies" if it.get("kind") == "movies" else ("anime" if it.get("kind") == "anime" else "tv")

    @staticmethod
    def _unwatched(it):
        return max(0, int(it.get("total") or 0) - int(it.get("notAired") or 0) - int(it.get("count") or 0))

    def _nextUp(self, sid, it):
        """'S03 E01': what to watch next. Simkl names none once you've seen the newest episode, also when
        you skipped earlier ones: then it's the first aired episode you haven't seen."""
        anime = it.get("kind") == "anime"
        if it.get("next"):
            return _short(it["next"], anime)
        seen = {tuple(w) for w in it.get("watched") or []}
        if seen:
            d = self._get(sid, self._kind(it)) or {}
            todo = sorted((int(e.get("season") or 1), int(e["episode"])) for e in d.get("eps") or []
                          if e.get("type") == "episode" and e.get("aired") and e.get("episode"))
            todo = [k for k in todo if k not in seen]
            if todo:
                return _short("S%02dE%02d" % todo[0], anime)
        return f"{self._unwatched(it)} left"

    def _makeLists(self):
        if not self._on():
            self._lists = {}
            return
        now = dt.datetime.now().astimezone()
        everyone = list(self._remote.items()) + list(self._movies.items())

        # recently watched
        rec = sorted((x for x in everyone if x[1].get("lastAt")), key=lambda x: -_ts(x[1]["lastAt"]))[:2]
        recent = []
        for sid, it in rec:
            k = self._kind(it)
            cap = str(it.get("year") or "") if k == "movies" else _short(it.get("last") or "", k == "anime")
            recent.append(self._card(sid, it, k, cap=cap, cnt=self._unwatched(it) if k != "movies" else 0))

        # my list: shows you're watching, newest episodes first
        latest = {}
        for x in getattr(self, "_calRaw", []):
            sid = (x.get("ids") or {}).get("simkl_id")
            w = _when(x.get("date"))
            if sid in self._remote and w and w <= now and (now - w).days < 14:
                latest[sid] = max(latest.get(sid, 0), w.timestamp())
        watching = [(sid, it) for sid, it in self._remote.items() if it.get("status") == "watching" and self._unwatched(it) > 0]
        watching.sort(key=lambda x: (self._unwatched(x[1]) == 0, -latest.get(x[0], 0), -_ts(x[1].get("lastAt"))))
        mylist = [self._card(sid, it, self._kind(it), cap=self._nextUp(sid, it), cnt=self._unwatched(it)) for sid, it in watching]

        # airing next: shows you watch or plan to, and movies you plan to see
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        follow = {sid: it for sid, it in self._remote.items() if it.get("status") in ("watching", "plantowatch")}
        best = {}
        for x in getattr(self, "_calRaw", []):
            sid = (x.get("ids") or {}).get("simkl_id")
            w = _when(x.get("date"))
            if sid in follow and w and w >= today and (sid not in best or w < best[sid][0]):
                best[sid] = (w, x)
        air = []
        for sid, (w, x) in best.items():
            ep = x.get("episode") or {}
            air.append((w, sid, follow[sid], ep.get("season"), ep.get("episode"), x.get("poster")))
        for r in getattr(self, "_ret", []):
            if r["sid"] not in best and r["sid"] in follow:
                d = self._mem.get(r["sid"]) or {}
                e = next((e for e in d.get("eps") or [] if not e.get("aired") and _when(e.get("date")) == r["w"]), {})
                air.append((r["w"], r["sid"], follow[r["sid"]], e.get("season"), e.get("episode"), None))
        plan_mv = {sid: it for sid, it in self._movies.items() if it.get("status") == "plantowatch"}
        for x in getattr(self, "_calMovies", []):
            sid = (x.get("ids") or {}).get("simkl_id")
            if sid in plan_mv:
                w = _when((x.get("release_date") or "") + "T12:00:00") or _when(x.get("date"))
                if w and w >= today:
                    air.append((w, sid, plan_mv[sid], None, None, x.get("poster")))
        air.sort(key=lambda a: a[0])
        airing = []
        for w, sid, it, se, ep, poster in air[:30]:
            k = self._kind(it)
            n = _days(w)
            movie = k == "movies"
            if n <= 0:
                cap = "Today" + ("" if movie else ", " + _time(w))
            elif n < 7:
                cap = w.strftime("%A") + ("" if movie else ", " + _time(w))
            else:
                cap = _date(w)
            tag, bg, fg = "", "", ""
            if movie:
                pass
            elif ep == 1 and (se or 1) == 1:
                tag, bg, fg = "PREMIERE", "#E5484D", "#FFFFFF"
            elif ep == 1:
                tag, bg, fg = "SEASON PREMIERE", "#3DD68C", "#0B1A12"
            elif ep:
                d = self._mem.get(sid) or {}
                last = max((int(e.get("episode") or 0) for e in d.get("eps") or []
                            if e.get("type") in (None, "episode") and int(e.get("season") or 1) == int(se or 1)), default=0)
                if sid < 0:
                    last = (self._mal.entries.get(-sid) or {}).get("total") or 0
                if last and int(ep) == last:
                    tag, bg, fg = "SEASON FINALE", "#F5C451", "#1A1206"
            c = self._card(sid, it, k, cap=cap, hot=n <= 0, tag=tag, tagBg=bg, tagFg=fg)
            if poster:
                c["poster"] = poster_url(poster)
            c["code"] = (_code(se, ep) if se else (f"Episode {ep}" if ep else ""))
            airing.append(c)

        # plan to watch
        plan = {"TV": [], "Anime": [], "Movies": []}
        for sid, it in everyone:
            if it.get("status") != "plantowatch":
                continue
            k = self._kind(it)
            m = self._meta.get(sid) or {}
            cap = f"#{m['rank']}" if m.get("rank") else ""
            if k == "movies":
                tag = ""
            elif it.get("animeType") == "movie":
                tag = "Movie"
            else:
                aired = max(0, int(it.get("total") or 0) - int(it.get("notAired") or 0))
                ended = m.get("status") in ("ended", "canceled", "cancelled")
                tag = (f"Ended · {it.get('total')} eps" if ended else (f"{aired} aired" if m else f"{aired} eps")) if aired else ""
            c = self._card(sid, it, k, cap=cap, tag=tag, tagBg="#BF000000" if tag else "", tagFg="#E8E8EC",
                           rank=m.get("rank") or 10 ** 9, rating=m.get("rating") or 0, added=_ts(it.get("added")),
                           released=_ts(m.get("released")) or ((int(it["year"]) - 1970) * 31557600 if it.get("year") else -10 ** 12))
            plan["Movies" if k == "movies" else ("Anime" if k == "anime" else "TV")].append(c)
        self._lists = {"recent": recent, "mylist": mylist, "airing": airing, "plan": plan,
                       "today": now.strftime("Today is %A, %B ") + str(now.day)}

    def _listsP(self):
        return self._lists
    lists = Property("QVariantMap", _listsP, notify=changed)

    @Slot(str, str, result="QVariantList")
    def planList(self, tab, sort):
        rows = list(((self._lists.get("plan") or {}).get(tab)) or [])
        key = {"Rank": lambda c: c["rank"], "Rating": lambda c: -c["rating"], "Date added": lambda c: -c["added"],
               "Release date": lambda c: -c["released"]}.get(sort, lambda c: c["rank"])
        rows.sort(key=key)
        return rows

    @Slot(int, str, result=str)
    def localFor(self, sid, title):
        """The library item for a title on your lists, if it's in your folder."""
        if sid < 0:
            return self._localAnime(sid, title)
        k = _key(title)
        for sec in self._lib.property("sections") or []:
            for it in sec.get("items") or []:
                if self._malOn() and str(it.get("id") or "").startswith("anime:"):
                    continue                                     # same name, but that one is the anime
                if _key(it.get("title")) == k or (sid and self._byTitle.get(_key(it.get("title"))) == sid):
                    return it.get("id") or ""
        picks = self._st.get("simklPicks") or {}
        for t, p in picks.items():
            ids = (p or {}).get("ids") or {}
            if sid and int(ids.get("simkl") or ids.get("simkl_id") or 0) == sid:
                for sec in self._lib.property("sections") or []:
                    for it in sec.get("items") or []:
                        if it.get("title") == t:
                            return it.get("id") or ""
        return ""

    # ------------------------------------------------------------ mark an episode as not watched
    def _dropSeen(self, sid, season, episode):
        it = self._remote.get(sid)
        if it is None:
            return
        before = len(it.get("watched") or [])
        it["watched"] = [w for w in it.get("watched") or [] if tuple(w) != (season, episode)]
        if len(it["watched"]) != before:
            it["count"] = max(0, int(it.get("count") or 0) - 1)

    def _addSeen(self, sid, season, episode):
        it = self._remote.get(sid)
        if it is None:
            return
        w = it.setdefault("watched", [])
        if [season, episode] not in [list(x) for x in w]:
            w.append([season, episode])
            it["count"] = int(it.get("count") or 0) + 1
        if str(it.get("next") or "").upper() == f"S{int(season):02d}E{int(episode):02d}":
            it["next"] = ""            # "up next" moves on to the first unwatched episode

    @Slot(int, int, int)
    def watchEpisode(self, sid, season, episode):
        """'Mark as watched' for an episode that isn't on your drive: adds it to your Simkl history."""
        if self._malMark("watched", sid, season, episode) or not self._skOn() or sid <= 0:
            return
        cid, tok = self._sk._cid(), self._sk._token()
        body = {"shows": [{"ids": {"simkl": int(sid)}, "seasons": [{"number": int(season), "episodes": [{"number": int(episode)}]}]}]}

        def done(res):
            if isinstance(res, Exception):
                print("GoodMPV: mark watched failed:", res)
                self._dropSeen(sid, season, episode)        # undo what we showed
                self._makeLists()
                self._bump()
                return
            self._sk.pullWatched()
        self._addSeen(sid, season, episode)
        self._makeLists()
        self._bump()
        self._bg(lambda: _request("POST", "/sync/history", cid, tok, body), done)

    @Slot(int, int, int)
    def forgetSeen(self, sid, season, episode):
        """Your copy of Simkl's list, right away (the file's own 'unwatch' goes to Simkl separately)."""
        if sid < 0:
            return                                               # (mal.py already knows)
        self._dropSeen(sid, season, episode)
        self._makeLists()
        self._bump()

    def _malMark(self, op, sid, season, episode):
        """An episode on an anime page -> its own MyAnimeList entry. True when it was one."""
        if sid >= 0:
            return False
        at = self._where.get((sid, season, episode))
        if at and self._malOn():
            self._mal.send(op, mal=at[0], ep=at[1], title=self._mal.nameOf(at[0]))
        return True

    @Slot(int, int, int)
    def unwatchEpisode(self, sid, season, episode):
        """'Mark as not watched' for an episode that isn't in your folder: removes it from your Simkl history."""
        if self._malMark("unwatch", sid, season, episode) or not self._skOn() or sid <= 0:
            return
        cid, tok = self._sk._cid(), self._sk._token()
        body = {"shows": [{"ids": {"simkl": int(sid)}, "seasons": [{"number": int(season), "episodes": [{"number": int(episode)}]}]}]}

        def done(res):
            if isinstance(res, Exception):
                print("GoodMPV: unwatch failed:", res)
                return
            self._sk.pullWatched()
        self._dropSeen(sid, season, episode)
        self._makeLists()
        self._bump()
        self._bg(lambda: _request("POST", "/sync/history/remove", cid, tok, body), done)
