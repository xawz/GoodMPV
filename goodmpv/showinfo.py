"""Show info from Simkl for people who are signed in: what's next, air dates, ratings,
your progress, which episodes are out but not in your folder, and what's coming up this week.

Everything is fetched in the background and cached on disk, so pages open instantly and
Simkl is asked at most every few hours per show."""
from __future__ import annotations

from collections import OrderedDict
import datetime as dt
import json
import math
import os
import re
import threading
import time
import urllib.parse
import urllib.request
import unicodedata

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from . import malpages, premiere_shelf
from .console import log as _log
from .anilist import NotAsked, Offline, key as _akey, season_in
from .simkl import SimklError, _request
from .simkl_budget import budget as simkl_budget
from .search_identity import filter_catalog_duplicates
from .rename_guard import rename_pending

STALE = 6 * 3600                 # refetch a show's details/episodes after this long
CAL_URL = os.environ.get("GOODMPV_SIMKL_CAL", "https://data.simkl.in/calendar/{}.json")
IMG_HOST = os.environ.get("GOODMPV_SIMKL_IMG", "https://simkl.in")        # tests point this at a local server
UA = "GoodMPV/1.0 (desktop media player)"


def _key(t):
    return re.sub(r"[^a-z0-9]+", "", (t or "").lower().replace("&", "and"))


def _ar_title_key(title):
    # Match the subtitle controller's exact Unicode normalization. The older
    # library group key drops non-Latin text and is only a coarse lookup bucket.
    return "".join(c for c in str(title or "").casefold() if c.isalnum())


# Rating links are exact provider title routes, never a title-search URL.
_SIMKL_TITLE_URL = re.compile(r"https://simkl\.com/(?:tv|anime|movies)/[1-9][0-9]{0,18}")
_IMDB_TITLE_ID = re.compile(r"tt[0-9]{7,12}")
_IMDB_TITLE_URL = re.compile(r"https://www\.imdb\.com/title/tt[0-9]{7,12}/")
_MAL_TITLE_URL = re.compile(r"https://myanimelist\.net/anime/[1-9][0-9]{0,18}")


def _simkl_id(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return ""
    value = str(value)
    return value if re.fullmatch(r"[1-9][0-9]{0,18}", value) else ""


def _imdb_id(value):
    return value if isinstance(value, str) and _IMDB_TITLE_ID.fullmatch(value) and int(value[2:]) > 0 else ""


def _provider_ids(node):
    ids = node.get("ids") if isinstance(node, dict) else None
    return ids if isinstance(ids, dict) else {}


def _ids_match(ids, sid, *, require=False):
    # A present provider ID must agree with the matched resource. Only the
    # account fallback requires an explicit matching ID (not merely a map key).
    present = [ids[k] for k in ("simkl", "simkl_id") if k in ids and ids[k] not in (None, "")]
    return (not require or bool(present)) and all(_simkl_id(i) == sid for i in present)


def _catalog_kind(value):
    if not isinstance(value, str):
        return ""
    return {"tv": "tv", "show": "tv", "shows": "tv", "anime": "anime",
            "movie": "movies", "movies": "movies"}.get(value, "")


def _selected_for(lib, path):
    get = getattr(lib, "providerIdentity", None)
    value = get(path) if callable(get) and path else None
    from .posters import exact_identity
    exact = exact_identity(value)
    return dict(value, kind=exact[0], id=exact[1], year=exact[2]) if exact else None


def _verified_selected_doc(doc, sid, kind, year=0):
    """Accept only a detail for the exact selected catalog identity.

    Old Simkl caches sometimes labeled the outer endpoint 'tv' although
    the same-ID provider's inner record explicitly says 'anime'. Its own
    verified type is authoritative; normalize a copy without mutating disk.
    """
    if not isinstance(doc, dict) or not isinstance(doc.get("eps"), list):
        return None
    show = doc.get("show")
    if not isinstance(show, dict) or not show.get("title") or not _ids_match(_provider_ids(show), str(sid), require=True):
        return None
    actual = _catalog_kind(show.get("type")) if show.get("type") else _catalog_kind(doc.get("kind"))
    if actual != kind:
        return None
    if year and show.get("year") and str(year) != str(show["year"]):
        return None
    return dict(doc, kind=kind)


def _rating_kind(kind, account, sid, allowed):
    """Prefer the actual fetched endpoint; a legacy cache can use a same-ID account kind."""
    if kind in allowed:
        return kind
    if kind not in (None, ""):
        return ""                   # contradictory kind, never guess another route
    sk_id = _simkl_id(sid)
    if sk_id and _ids_match(_provider_ids(account), sk_id, require=True):
        raw = account.get("kind")
        raw = "tv" if raw == "shows" else raw
        if raw in allowed:
            return raw
    return ""


def _rating_title(value):
    # Match the exact local-rating resolver, retaining Unicode title identity.
    # The old account _key deliberately drops non-ASCII; never use it as proof.
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFKC", value).casefold().replace("&", " and ")
    return " ".join("".join(c if c.isalnum() else " " for c in text).split())


def _rating_titles(node):
    if not isinstance(node, dict):
        return set()
    values = [node.get(k) for k in ("title", "en_title", "title_en", "title_romaji")]
    aliases = node.get("all_titles")
    if isinstance(aliases, (list, tuple)):
        values.extend(aliases)
    alternatives = node.get("alt_titles")
    if isinstance(alternatives, (list, tuple)):
        values.extend(x.get("name") for x in alternatives if isinstance(x, dict))
    return {key for value in values if (key := _rating_title(value))}


def _rating_score(ratings, provider):
    row = ratings.get(provider) if isinstance(ratings, dict) else None
    value = row.get("rating") if isinstance(row, dict) else None
    if isinstance(value, bool):
        return None
    try:
        n = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return n if math.isfinite(n) and 0 < n <= 10 else None


def _mal_id(ids):
    """Canonical positive MAL ID from the provider's structured ID field."""
    return _simkl_id(ids.get("mal")) if isinstance(ids, dict) else ""


def _mal_present(ids):
    return isinstance(ids, dict) and ids.get("mal") not in (None, "")


def _mal_identity(sid, kind, metadata, account=None, *, allow_links=True):
    """Exact anime-to-MAL mapping; never search by name or mix catalog identities.

    A MAL page is keyed by its negative synthetic SID and must explicitly
    carry that same MAL ID. A Simkl anime may use the matched detail or a
    same-ID typed account record. Conflicts/malformed IDs are not links.
    """
    if (not allow_links or kind != "anime" or not isinstance(metadata, dict) or
            metadata.get("_malMappingConflict") or
            (metadata.get("type") and _catalog_kind(metadata["type"]) != "anime")):
        return ""
    ids = _provider_ids(metadata)
    direct = _mal_id(ids)
    if isinstance(sid, int) and not isinstance(sid, bool) and sid < 0:
        exact = _simkl_id(-sid)
        return exact if direct == exact else ""
    sk = _simkl_id(sid)
    if not sk or not _ids_match(ids, sk):
        return ""
    metadata_exact = _ids_match(ids, sk, require=True)
    if _mal_present(ids) and (not direct or not metadata_exact):
        return ""
    account_ids = _provider_ids(account)
    account_exact = (isinstance(account, dict) and _ids_match(account_ids, sk, require=True)
                     and _catalog_kind(account.get("kind") or account.get("type")) == "anime")
    fallback = _mal_id(account_ids) if account_exact else ""
    if account_exact and _mal_present(account_ids) and not fallback:
        return ""
    if direct and fallback and direct != fallback:
        return ""
    return direct or fallback


def _mal_direct_score(metadata, ident):
    """Use a supplied community score only if it is paired with that exact ID."""
    if not ident or _mal_id(_provider_ids(metadata)) != ident:
        return None
    return _rating_score(metadata.get("ratings"), "mal")


def _verified_mal_doc(doc, ident):
    """Reject a stale/mis-keyed MAL cache before associating ratings or links."""
    if not isinstance(doc, dict) or doc.get("kind") != "anime" or not isinstance(doc.get("eps"), list):
        return None
    show = doc.get("show")
    exact = _simkl_id(ident)
    return doc if exact and isinstance(show, dict) and _mal_id(_provider_ids(show)) == exact else None


def rating_chips(sid, kind, metadata, account=None, *, allow_links=True, mal_score=None, allow_mal=True):
    """Existing provider ratings with canonical links from the already matched record."""
    ids = _provider_ids(metadata)
    sk_id = _simkl_id(sid)
    simkl_url = imdb_url = ""
    if allow_links and ((sk_id and _ids_match(ids, sk_id)) or
                        (isinstance(sid, int) and sid < 0 and kind == "anime")):
        if sk_id and kind in ("tv", "anime", "movies"):
            simkl_url = f"https://simkl.com/{kind}/{sk_id}"
        direct = _imdb_id(ids.get("imdb"))
        account_ids = _provider_ids(account)
        fallback = _imdb_id(account_ids.get("imdb")) if sk_id and _ids_match(account_ids, sk_id, require=True) else ""
        # Do not choose between conflicting exact IDs for the same resource.
        imdb = "" if direct and fallback and direct != fallback else direct or fallback
        if imdb:
            imdb_url = f"https://www.imdb.com/title/{imdb}/"
    ratings = metadata.get("ratings") if isinstance(metadata, dict) else {}
    chips = []
    for provider, label, url in (("simkl", "Simkl", simkl_url), ("imdb", "IMDb", imdb_url)):
        score = _rating_score(ratings, provider)
        if score is not None:
            chips.append({"text": f"{score:.1f} {label}", "star": provider == "simkl",
                          "provider": provider, "url": url})
    mal = _mal_identity(sid, kind, metadata, account, allow_links=allow_links) if allow_mal else ""
    if mal:
        score = _mal_direct_score(metadata, mal)
        if score is None:
            score = _rating_score({"mal": {"rating": mal_score}}, "mal")
        chips.append({"text": f"{score:.2f} MAL" if score is not None else "MAL",
                      "star": False, "provider": "mal", "unscored": score is None,
                      "url": f"https://myanimelist.net/anime/{mal}"})
    return chips, simkl_url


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


def _uindex(q, cat):
    # UIndex's current Largest first option uses sort=size (size_asc is the reverse).
    return "https://uindex.org/search.php?search=" + urllib.parse.quote(q) + f"&c={cat}&sort=size"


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
    return {"url": _uindex(f"{title} {code}", 2), "icon": "uindex_logo.png", "tip": f"Find {code} on uindex.org, biggest first"}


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
    manualWatchResult = Signal(str)

    def __init__(self, settings, library, simkl, mal, tracker, parent=None):
        super().__init__(parent)
        self._st, self._lib, self._sk, self._mal, self._tr = settings, library, simkl, mal, tracker
        from .manual_watch import ManualWatch
        self._manual_watch = ManualWatch(self)
        self._air, self._airAt, self._airBusy = {}, 0, False      # MyAnimeList entries still coming out -> dates
        self._where = {}                                          # (page id, season, episode) -> (MyAnimeList id, episode there)
        self._malAsked = {}
        self._mal_rating_cache = OrderedDict()
        self._mal_rating_pending = set()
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
        self._premiere_cache_checked = set()
        self._premiere_needs = []
        self._premiere_fetch_at = {}
        # Re-evaluate at the next tracked airing instant, not on each frame.
        # The existing three-hour calendar refresh handles farther-out dates.
        self._premiereTimer = QTimer(self)
        self._premiereTimer.setSingleShot(True)
        self._premiereTimer.timeout.connect(self._premiereTick)
        self._rev = 0
        self._rating_links = frozenset()
        self._rating_sources = None
        self._catalog_mem = OrderedDict()
        self._catalog_hints = OrderedDict()
        self._catalog_retry = OrderedDict()
        self._catalog_busy = set()
        self._catalog_limit_until = 0.0
        self._catalog_closed = False
        self._catalog_dir = os.path.join(self._dir, "catalog")
        if hasattr(tracker, "_plan"):
            tracker._plan.catalog = self._planCatalog
        settings.valueChanged.connect(self._catalog_setting_changed)
        self._done.connect(lambda cb, res: cb(res))
        simkl.changed.connect(self._onSimkl)
        mal.changed.connect(self._onSimkl)
        mal.matched.connect(self._bump)
        library.scanningChanged.connect(self._arLocalChanged)
        # Offline/unmatched show holds are a separate app-owned overlay.
        # Rebuild when the exact status or local item changes.
        if hasattr(tracker, "holdChanged"):
            tracker.holdChanged.connect(self._onHoldChanged)
        library.changed.connect(self._holdLocalChanged)
        self._calTimer = QTimer(self, interval=3 * 3600 * 1000)
        self._calTimer.timeout.connect(self.refreshCalendar)
        self._calTimer.start()
        self._holdLocalChanged()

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
            if not _simkl_id(main) or not isinstance(node, dict) or _simkl_id(node.get("id")) != _simkl_id(main):
                raise SimklError("MyAnimeList did not return this exact anime")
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
        d = _verified_mal_doc(self._load(name), main)
        if d is not None and whole and d.get("picks") != {str(k): p["mal"] for k, p in self._malPicks(title).items()}:
            d = None
        if d is None or time.time() - d.get("at", 0) > STALE:
            self._malFetch(name, main, title, whole)
        return d

    def _malShow(self, title, path):
        """The page of an anime in your folder: all its seasons, each from its own MyAnimeList entry."""
        if rename_pending(self._lib, path):
            return {}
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
        first = {}
        for e in d["eps"]:
            ident = _simkl_id(e.get("mal"))
            if ident:
                first.setdefault(str(e["season"]), f"https://myanimelist.net/anime/{ident}")
        out.update(service="MyAnimeList", simklUrl="", malUrls=first)
        out["info"]["network"] = ", ".join(d["show"].get("studios") or []) or "—"
        out["info"]["networkLabel"] = "Studio"
        return out

    # ------------------------------------------------------------ which Simkl show is this?
    def _idFor(self, title, path, *, with_evidence=False):
        def result(sid, exact):
            return (sid, exact) if with_evidence else sid
        if rename_pending(self._lib, path):
            return result(None, False)
        selected = _selected_for(self._lib, path)
        if selected:
            return result(selected["id"], True)
        # Old title-only picks must not alias different remakes. The Library
        # resolves/migrates only uniquely scoped, typed, verified choices.
        m = self._sk._matches.get(path) if path else None
        if m and m.get("show"):
            sid = (m["show"].get("ids") or {}).get("simkl") or (m["show"].get("ids") or {}).get("simkl_id")
            if sid:
                return result(int(sid), True)
        return result(self._byTitle.get(_key(title)), False)

    def _ratingLocalMatch(self, title, path, sid, data, exact):
        if exact:
            return True                       # existing explicit pick or matched file ID
        show = data.get("show") if isinstance(data, dict) else None
        sid_text = _simkl_id(sid)
        if not isinstance(show, dict) or not sid_text or not _ids_match(_provider_ids(show), sid_text):
            return False
        key = _rating_title(title)
        if not key:
            return False
        account = self._remote.get(sid) or {}
        # A same-ID account record can provide a localized alias, but a title
        # collision or unrelated account record is not identity evidence.
        account_verified = _ids_match(_provider_ids(account), sid_text, require=True)
        titles = _rating_titles(show)
        if account_verified:
            titles.update(_rating_titles(account))
        if key not in titles:
            return False
        local = self._lib.item(path) if path else {}
        year = str((local or {}).get("year") or "")
        detail_year = str(show.get("year") or (account.get("year") if account_verified else "") or "")
        if year and detail_year and year != detail_year:
            return False
        # A title-only fallback is ambiguous if another matching account entry
        # cannot be excluded by the local year. Don't display another show's score.
        for other, item in self._remote.items():
            if other != sid and key in _rating_titles(item):
                other_year = str(item.get("year") or "")
                if not year or not other_year or year == other_year:
                    return False
        return True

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

    def _fetch(self, sid, kind, *, strict=False, year=0):
        if sid in self._busy or not self._skOn() or sid <= 0:
            return
        self._busy.add(sid)
        cid, tok = self._sk._cid(), self._sk._token()

        def work():
            if kind == "movies":
                mv = _request("GET", f"/movies/{sid}", cid, tok, params={"extended": "full"}, timeout=20, cache=not strict)
                if not isinstance(mv, dict) or not mv.get("title"):
                    raise SimklError("Simkl has no details for this movie")
                doc = {"at": time.time(), "kind": "movies", "show": mv, "eps": []}
                if strict:
                    verified = _verified_selected_doc(doc, sid, kind, year)
                    if not verified:
                        raise SimklError("Invalid selected Simkl detail", "schema")
                    doc = verified
                return doc
            kinds = (kind,) if strict else (kind, "tv" if kind == "anime" else "anime")
            last = None
            for k in kinds:
                try:
                    show = _request("GET", f"/{k}/{sid}", cid, tok, params={"extended": "full"}, timeout=20, cache=not strict)
                    eps = _request("GET", f"/{k}/episodes/{sid}", cid, tok, params={"extended": "full"}, timeout=20, cache=not strict)
                except SimklError as e:
                    last = e
                    continue
                if isinstance(show, dict) and show.get("title"):
                    doc = {"at": time.time(), "kind": k, "show": show, "eps": eps if isinstance(eps, list) else []}
                    if strict:
                        verified = _verified_selected_doc(doc, sid, kind, year)
                        if not verified:
                            raise SimklError("Invalid selected Simkl detail", "schema")
                        doc = verified
                    return doc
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

    def _selected_doc(self, selected):
        sid, kind, year = selected["id"], selected["kind"], selected["year"]
        d = _verified_selected_doc(self._load(sid), sid, kind, year)
        if self._skOn():
            if d is None or time.time() - d.get("at", 0) > STALE:
                self._fetch(sid, kind, strict=True, year=year)
        elif d is None:
            doc, status = self._catalog_doc(sid, kind)
            d = _verified_selected_doc(doc, sid, kind, year)
        return d

    # ------------------------------------------------------------ public exact catalog pages
    def attachRatingSources(self, sources):
        self._rating_sources = sources
        sources.changed.connect(self._bump)

    @Slot(str, "QVariant")
    def _catalog_setting_changed(self, key, value):
        if key == "skClient":
            self._catalog_retry.clear()
            self._catalog_limit_until = 0.0
            self._bump()

    def closeCatalog(self):
        self._catalog_closed = True
        self._catalog_mem.clear()
        self._catalog_hints.clear()
        self._catalog_retry.clear()
        self._mal_rating_cache.clear()
        self._mal_rating_pending.clear()

    @staticmethod
    def _catalog_valid(doc, sid, kind):
        if not isinstance(doc, dict) or doc.get("kind") != kind:
            return False
        show = doc.get("show")
        if not isinstance(show, dict) or not isinstance(show.get("title"), str) or not show["title"].strip():
            return False
        typed = {"tv": ("show", "tv"), "anime": ("anime",), "movies": ("movie", "movies")}
        return (kind in typed and (not show.get("type") or show["type"] in typed[kind]) and
                _ids_match(_provider_ids(show), _simkl_id(sid), require=True) and isinstance(doc.get("eps"), list))

    @Slot("QVariantMap")
    def rememberCatalogResult(self, card):
        # One validated public result, not an account association. Keep a
        # small snapshot so an exact detail response missing a rating doesn't
        # throw away the genuine score Simkl supplied just before the click.
        sid = _simkl_id(card.get("sid"))
        kind = card.get("kind")
        ids = _provider_ids(card)
        if not sid or kind not in ("tv", "anime", "movies") or card.get("source") != "simkl" or not _ids_match(ids, sid, require=True):
            return
        ratings = card.get("ratings") or {}
        mal = _mal_id(ids) if kind == "anime" else ""
        providers = ("simkl", "imdb", "mal") if mal else ("simkl", "imdb")
        actual = {provider: {"rating": score} for provider in providers
                  if (score := _rating_score(ratings, provider)) is not None}
        key = (int(sid), kind)
        self._catalog_hints[key] = (_imdb_id(ids.get("imdb")), mal, actual)
        self._catalog_hints.move_to_end(key)
        while len(self._catalog_hints) > 48:
            self._catalog_hints.popitem(last=False)

    def _catalog_with_hint(self, doc, sid, kind):
        hint = self._catalog_hints.get((int(sid), kind))
        if not hint or not self._catalog_valid(doc, sid, kind):
            return doc
        show = doc["show"]
        ids = dict(_provider_ids(show))
        known, known_mal, ratings = hint
        direct = _imdb_id(ids.get("imdb"))
        conflict = bool(known and direct and known != direct)
        if known and not direct:
            ids["imdb"] = known
        combined = dict(show.get("ratings")) if isinstance(show.get("ratings"), dict) else {}
        direct_mal = _mal_id(ids)
        mal_conflict = bool(known_mal and _mal_present(ids) and direct_mal != known_mal)
        if known_mal and not _mal_present(ids):
            ids["mal"] = known_mal
            # A detail score without an accompanying MAL ID is not proof
            # that it belongs to the exact MAL entry named by the hint.
            combined.pop("mal", None)
        for provider, row in ratings.items():
            if provider == "imdb" and conflict:
                continue
            if provider == "mal" and (mal_conflict or not known_mal):
                continue
            if _rating_score(combined, provider) is None:
                combined[provider] = row
        return dict(doc, show=dict(show, ids=ids, ratings=combined,
                                   _malMappingConflict=mal_conflict))

    def _catalog_file(self, sid, kind):
        return os.path.join(self._catalog_dir, f"{kind}-{sid}.json")

    def _catalog_remember(self, key, doc):
        self._catalog_mem[key] = doc
        self._catalog_mem.move_to_end(key)
        while len(self._catalog_mem) > 48:
            self._catalog_mem.popitem(last=False)

    def _catalog_cached(self, sid, kind):
        key = (sid, kind)
        if key in self._catalog_mem:
            self._catalog_mem.move_to_end(key)
            return self._catalog_mem[key]
        # Reuse validated account data, but do not grow the account-memory
        # cache with arbitrary catalog browsing.
        doc = self._mem.get(sid)
        if not self._catalog_valid(doc, sid, kind):
            doc = None
            for path in (self._catalog_file(sid, kind), self._cachePath(sid)):
                try:
                    if os.path.getsize(path) > 16 * 1024 * 1024:
                        continue
                    with open(path, encoding="utf-8") as f:
                        candidate = json.load(f)
                    if self._catalog_valid(candidate, sid, kind):
                        doc = candidate
                        break
                except (OSError, ValueError, TypeError):
                    continue
        self._catalog_remember(key, doc)
        return doc

    def _planCatalog(self, sid, kind):
        # No extra provider requests on display of the Plan button.
        doc = self._catalog_cached(sid, kind)
        return doc if self._catalog_valid(doc, sid, kind) else None

    def _catalog_store(self, sid, kind, doc):
        self._catalog_remember((sid, kind), doc)
        # Bound our separate disk cache without touching existing account data.
        try:
            os.makedirs(self._catalog_dir, exist_ok=True)
            path = self._catalog_file(sid, kind)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False)
            os.replace(tmp, path)
            rows = []
            for entry in os.scandir(self._catalog_dir):
                if re.fullmatch(r"(?:tv|anime|movies)-[1-9][0-9]*\.json", entry.name) and entry.is_file(follow_symlinks=False):
                    st = entry.stat(follow_symlinks=False)
                    rows.append((st.st_mtime, st.st_size, entry.path))
            rows.sort(reverse=True)
            total = 0
            for index, (_, size, file) in enumerate(rows):
                total += size
                if index >= 96 or total > 48 * 1024 * 1024:
                    os.unlink(file)
        except OSError:
            pass

    def _catalog_fetch(self, sid, kind, cid):
        key = (sid, kind)
        if self._catalog_closed or key in self._catalog_busy or len(self._catalog_busy) >= 2:
            return
        self._catalog_busy.add(key)
        _log("library", f"Simkl catalog: loading exact {kind} #{sid}")

        def work():
            show = _request("GET", f"/{kind}/{sid}", cid, "", params={"extended": "full"}, timeout=15)
            doc = {"at": time.time(), "kind": kind, "show": show, "eps": []}
            if not self._catalog_valid(doc, sid, kind):
                raise SimklError("Invalid exact Simkl detail", "schema")
            if kind != "movies":
                eps = _request("GET", f"/{kind}/episodes/{sid}", cid, "", params={"extended": "full"}, timeout=15)
                if not isinstance(eps, list) or any(not isinstance(e, dict) for e in eps):
                    raise SimklError("Invalid Simkl episode data", "schema")
                doc["eps"] = eps
            return doc

        def done(res):
            self._catalog_busy.discard(key)
            if self._catalog_closed:
                return
            if isinstance(res, Exception):
                status = getattr(res, "status", 0)
                message = ("Simkl detail is rate limited. Try again later." if status == 429 else
                           "Simkl client access is unavailable." if status in (401, 403, 412) else
                           "Simkl title unavailable." if status == 404 else
                           "Could not load exact Simkl details. Try again later.")
                due = time.monotonic() + (900 if status == 429 else 300)
                if status == 429:
                    self._catalog_limit_until = due
                self._catalog_retry[key] = (due, message)
                self._catalog_retry.move_to_end(key)
                while len(self._catalog_retry) > 96:
                    self._catalog_retry.popitem(last=False)
                _log("library", f"Simkl catalog: exact {kind} #{sid} unavailable", "warn")
            else:
                self._catalog_retry.pop(key, None)
                self._catalog_store(sid, kind, res)
                _log("library", f"Simkl catalog: loaded exact {kind} #{sid}")
            self._bump()

        self._bg(work, done)

    def _catalog_doc(self, sid, kind):
        if not _simkl_id(sid) or kind not in ("tv", "anime", "movies"):
            return None, {"error": "Invalid Simkl title identity."}
        sid = int(sid)
        doc = self._catalog_cached(sid, kind)
        try:
            age = time.time() - float(doc.get("at") or 0) if doc else STALE + 1
        except (ValueError, TypeError):
            age = STALE + 1
        if doc and 0 <= age <= STALE:
            return doc, {}
        cid = self._sk._cid()
        if not cid:
            return doc, {} if doc else {"error": "Configure a Simkl client ID to load catalog details."}
        retry = self._catalog_retry.get((sid, kind))
        if retry and time.monotonic() < retry[0]:
            return doc, {} if doc else {"error": retry[1]}
        if time.monotonic() < self._catalog_limit_until:
            return doc, {} if doc else {"error": "Simkl detail is rate limited. Try again later."}
        self._catalog_fetch(sid, kind, cid)
        return doc, {} if doc else {"loading": True}

    # ------------------------------------------------------------ on-demand ratings
    @Slot()
    def enableImdbRatings(self):
        self._st.setKeep("imdbRatingsPersonal", True)

    def _imdb_enrich(self, metadata, sid, kind, account=None, *, allow_links=True):
        """Supplement only a missing real IMDb score; do not mutate tracker data."""
        state = {"imdbRatingState": "unavailable", "imdbRatingOffer": False, "imdbAttribution": ""}
        value = metadata
        ratings = metadata.get("ratings") or {}
        if _rating_score(ratings, "imdb") is not None:
            state["imdbRatingState"] = "available"
            return value, state
        sources = self._rating_sources
        if not allow_links or sources is None:
            return value, state
        ids = _provider_ids(metadata)
        known = _imdb_id(ids.get("imdb"))
        if isinstance(sid, int) and sid < 0 and not known:
            # Exact MAL entry -> verified Simkl anime; never guess a title or
            # inherit a different MAL season's IMDb rating.
            matched = sources.for_mal(-sid)
            if matched.get("state") == "checking":
                state["imdbRatingState"] = "checking"
            known = _imdb_id(_provider_ids(matched).get("imdb"))
            if known:
                value = dict(metadata, ids=dict(ids, imdb=known))
            score = _rating_score(matched.get("ratings"), "imdb")
            if score is not None:
                value = dict(value, ratings=dict(ratings, imdb=dict(matched["ratings"]["imdb"])))
                state["imdbRatingState"] = "available"
                return value, state
        sk_id = _simkl_id(sid)
        if sk_id:
            if not _ids_match(ids, sk_id):
                return value, state
            account_ids = _provider_ids(account)
            fallback = _imdb_id(account_ids.get("imdb")) if _ids_match(account_ids, sk_id, require=True) else ""
            if known and fallback and known != fallback:
                return value, state
            known = known or fallback
        if not known:
            return value, state
        result = sources.imdb_rating(known)
        state["imdbRatingState"] = result.get("state", "unavailable")
        state["imdbRatingOffer"] = state["imdbRatingState"] == "disabled"
        score = _rating_score({"imdb": result}, "imdb")
        if state["imdbRatingState"] == "available" and score is not None:
            from .rating_sources import IMDB_ATTRIBUTION
            value = dict(value, ids=dict(_provider_ids(value), imdb=known),
                         ratings=dict(value.get("ratings") or {}, imdb={"rating": score, "votes": result.get("votes", 0)}))
            state["imdbAttribution"] = IMDB_ATTRIBUTION
        return value, state

    def _malRating(self, sid, kind, metadata, account=None, *, allow_links=True):
        """Community score for an exact MAL entry, without a new title match."""
        ident = _mal_identity(sid, kind, metadata, account, allow_links=allow_links)
        if not ident:
            return None
        direct = _mal_direct_score(metadata, ident)
        if direct is not None:
            return direct
        entry = self._mal.entries.get(int(ident)) if self._malOn() else None
        if isinstance(entry, dict) and _simkl_id(entry.get("mal")) == ident:
            # mean is the community rating; score is the user's personal one.
            score = _rating_score({"mal": {"rating": entry.get("mean")}}, "mal")
            if score is not None:
                return score
        cached = self._mal_rating_cache.get(ident)
        if cached:
            self._mal_rating_cache.move_to_end(ident)
            if time.monotonic() < cached[0]:
                return cached[1]
        if (self._catalog_closed or not self._mal.property("connected") or
                ident in self._mal_rating_pending or len(self._mal_rating_pending) >= 4):
            return None
        self._mal_rating_pending.add(ident)

        def work():
            # Read the exact ID using the user's existing MAL connection.
            # Retain no account fields, token, full metadata or guessed title.
            node = self._mal.details(int(ident))
            if not isinstance(node, dict) or _simkl_id(node.get("id")) != ident:
                return None
            return _rating_score({"mal": {"rating": node.get("mean")}}, "mal")

        def done(res):
            self._mal_rating_pending.discard(ident)
            if self._catalog_closed:
                return
            score = _rating_score({"mal": {"rating": res}}, "mal")
            self._mal_rating_cache[ident] = (time.monotonic() + (STALE if score is not None else 900), score)
            self._mal_rating_cache.move_to_end(ident)
            while len(self._mal_rating_cache) > 96:
                self._mal_rating_cache.popitem(last=False)
            self._bump()
        self._bg(work, done)
        return None

    def _local_rating(self, title, category, path):
        # Ratings-only results leave local playback, seasons and tracking UI intact.
        kind = {"movie": "movies", "anime": "anime", "tv": "tv"}.get(category)
        sources = self._rating_sources
        value = {"title": title, "chips": [], "imdbRatingState": "unavailable"}
        if rename_pending(self._lib, path) or not kind or not title:
            return value
        selected = _selected_for(self._lib, path)
        if selected:
            sid, actual_kind = selected["id"], selected["kind"]
            doc = self._selected_doc(selected)
            if doc is None:
                return dict(value, imdbRatingState="checking")
            metadata = doc["show"]
            account = (self._movies if actual_kind == "movies" else self._remote).get(sid) or {}
            enriched, state = self._imdb_enrich(metadata, sid, actual_kind, account)
            mal_score = self._malRating(sid, actual_kind, enriched, account)
            chips, _ = rating_chips(sid, actual_kind, enriched, account, mal_score=mal_score)
            self._rememberRatingLinks(title, chips)
            return dict(value, **state, chips=chips)
        if sources is None:
            return value
        local = self._lib.item(path) if path else {}
        year = (local or {}).get("year") or 0
        match = (self._sk._matches.get(path) or {}) if path else {}
        chosen = match.get("movie" if kind == "movies" else "show") or {}
        ids = _provider_ids(chosen)
        sid = _simkl_id(ids.get("simkl") or ids.get("simkl_id"))
        metadata = {}
        if sid and _ids_match(ids, sid, require=True):
            sid = int(sid)
            account = (self._movies if kind == "movies" else self._remote).get(sid) or {}
            actual_kind = _rating_kind(None, account, sid, ("movies",) if kind == "movies" else ("tv", "anime")) or kind
            doc, status = self._catalog_doc(sid, actual_kind)
            metadata = dict(doc["show"], kind=actual_kind) if doc else dict(chosen, kind=actual_kind)
            if status.get("loading"):
                value["imdbRatingState"] = "checking"
        else:
            metadata = sources.for_local(title, year, kind)
            if metadata.get("state") == "checking":
                value["imdbRatingState"] = "checking"
            sid = _simkl_id(_provider_ids(metadata).get("simkl") or _provider_ids(metadata).get("simkl_id"))
            account = {}
        if not sid:
            return value
        sid = int(sid)
        actual_kind = metadata.get("kind") or kind
        enriched, state = self._imdb_enrich(metadata, sid, actual_kind, account)
        if value["imdbRatingState"] == "checking" and state["imdbRatingState"] == "unavailable":
            state["imdbRatingState"] = "checking"
        mal_score = self._malRating(sid, actual_kind, enriched, account)
        chips, _ = rating_chips(sid, actual_kind, enriched, account, mal_score=mal_score)
        self._rememberRatingLinks(title, chips)
        value.update(state, chips=chips)
        return value

    # ------------------------------------------------------------ the show page
    @Slot(str, str, str, result="QVariantMap")
    def forShow(self, title, category, path):
        self.clearRatingLinks()
        if rename_pending(self._lib, path):
            return {"title": title, "chips": [], "imdbRatingState": "unavailable"}
        selected = _selected_for(self._lib, path)
        if selected:
            # Manual catalog choice is authoritative for metadata, even when
            # anime playback progress is still owned by MyAnimeList.
            sid, kind = selected["id"], selected["kind"]
            if kind == "movies":
                return self._local_rating(title, category, path)
            d = self._selected_doc(selected)
            if not d:
                return {"loading": True}
            owns_mal = self._tr.ownsMal(path)
            result = self._build(sid, d, kind == "anime", self._remap(path, d), mine={} if owns_mal else None)
            result["remoteWatchEnabled"] = not owns_mal
            return result
        if category == "movie" or not self._on():
            return self._local_rating(title, category, path)
        if self._tr.ownsMal(path):
            return self._malShow(title, path) or self._local_rating(title, category, path)
        if not self._skOn():
            return self._local_rating(title, category, path)
        sid, exact = self._idFor(title, path, with_evidence=True)
        if not sid:
            return self._local_rating(title, category, path)
        d = self._get(sid, "anime" if category == "anime" else "tv")
        if not d:
            return {"loading": True}
        if not self._ratingLocalMatch(title, path, sid, d, exact):
            # The account title fallback is not an exact match; preserve local
            # playback/seasons and resolve only the correct local ratings lazily.
            return self._local_rating(title, category, path)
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
        selected = _selected_for(self._lib, path)
        if selected and m and not _ids_match(_provider_ids(m.get("show")), str(selected["id"]), require=True):
            # An older match may still be in memory during the Library
            # rebuild; never remap selected episodes using another show's IDs.
            m = None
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
    @Slot(int, str, bool, result="QVariantMap")
    def forId(self, sid, kind, public=False):
        """Info for an exact Simkl or MAL title, including public catalog pages."""
        self.clearRatingLinks()
        if not sid:
            return {}
        if sid < 0:
            return self._malEntryPage(sid) if self._malOn() and not public else {}
        if public or not self._skOn():
            d, status = self._catalog_doc(sid, kind)
            if not d:
                return status
            d = self._catalog_with_hint(d, sid, kind)
        else:
            d = self._get(sid, kind)
            if not d:
                return {"loading": True}
        if kind == "movies" or d.get("kind") == "movies":
            return self._buildMovie(sid, d)
        return self._build(sid, d, kind == "anime" or d.get("kind") == "anime")

    def _build(self, sid, d, anime, remap=None, mine=None, *, allow_rating_links=True):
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
            # A scheduled future row or an undated provider TBA placeholder
            # is not an aired episode even if a cached flag incorrectly says
            # so. Local indexed playback is merged independently below.
            aired = bool(e.get("aired")) or (when is not None and when <= now)
            if (when is not None and when > now or
                    when is None and (sid > 0 and premiere_shelf.placeholder_title(e) or e.get("airKnown") is False)):
                aired = False
            rows.append({"season": s, "sk": sk, "episode": n, "code": _code(s, n), "title": e.get("title") or "",
                         "malWatch": (-int(e["mal"]), int(e["malEp"])) if sid < 0 else None,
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
        rating_kind = _rating_kind(d.get("kind"), mine, sid, ("tv", "anime"))
        allowed = allow_rating_links and d.get("kind") != "movies"
        rated_show, imdb_state = self._imdb_enrich(show, sid, rating_kind, mine, allow_links=allowed)
        mal_score = self._malRating(sid, rating_kind, rated_show, mine, allow_links=allowed) if anime and rating_kind == "anime" else None
        chips, simkl_url = rating_chips(sid, rating_kind, rated_show, mine, allow_links=allowed,
                                       mal_score=mal_score, allow_mal=anime)
        self._rememberRatingLinks(name, chips)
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
            ar_query = self._arQuery(sid, name, show.get("year") or mine.get("year"), r["sk"], r["episode"])
            if ar_query:
                ar_query["localSeason"] = r["season"]
                if r["malWatch"]:
                    # MAL pages can combine seasons/cours; watch eligibility follows
                    # the actual entry and its relative episode, not the page number.
                    ar_query["watch_service_id"], ar_query["watch_episode"] = r["malWatch"]
            by_season.setdefault(r["season"], []).append({
                "season": r["season"], "skSeason": r["sk"], "episode": r["episode"], "code": r["code"], "title": r["title"],
                "arQuery": ar_query,
                "aired": r["aired"], "watched": r["watched"], "ext": ext, "img": r["img"],
                "extUrl": ext_url(name, r["season"], r["episode"], anime) if ext else "",
                "alt": alt_episode(name, show.get("en_title"), r["season"], r["episode"], anime) if ext else {},
                "when": ("aired " + _date(r["when"], False)) if r["aired"] and r["when"] else (_date(r["when"]) + " · " + _rel(r["when"]) if r["when"] else ("" if r["aired"] else "Date not announced")),
                "soon": bool(r["when"]) and not r["aired"] and _days(r["when"]) <= 7})
        mal_url = next((chip["url"] for chip in chips if chip.get("provider") == "mal"), "")
        return {**imdb_state, "ok": True, "title": name, "altTitle": show.get("en_title") or "", "anime": anime,
                "animeType": "movie" if ShowInfo._holdFilm(show) or ShowInfo._holdFilm(mine) else "",
                "watching": mine.get("status") == "watching",
                "wide": (show["fanart"] if show["fanart"].startswith("https://") else f"{IMG_HOST}/fanart/{show['fanart']}_w.jpg") if show.get("fanart") else poster_url(show.get("poster")),
                "service": "Simkl",
                "malUrl": mal_url,
                "badge": label, "badgeGreen": status == "airing", "line": " · ".join(bits),
                "simklUrl": simkl_url, "sid": sid,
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
                    mine["arQuery"] = dict(e.get("arQuery") or {})
                    if mine["arQuery"] and e["watched"] and mine.get("partial") and not mine.get("watched"):
                        # Existing merged-row semantics allow a local rewatch in
                        # progress to be displayed as unwatched despite service history.
                        mine["arQuery"]["watch_local_rewatch"] = True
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
                                       "arQuery": e.get("arQuery") or {},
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
            second = {"url": _uindex(q, 2), "icon": "uindex_logo.png", "tip": f"Find {code} on uindex.org, biggest first"}
        return [{"url": "https://ext.to/browse/?q=" + urllib.parse.quote(q) + "&cat=2&sub_cat=71&sort=size&order=desc",
                 "icon": "ext_logo.png", "tip": f"Find {code} on ext.to, biggest first", "code": code}, dict(second, code=code)]

    def _rememberRatingLinks(self, title, chips):
        # Only provider URLs actually issued for the current detail model.
        self._rating_links = frozenset((c["provider"], c["url"], str(title)) for c in chips if c.get("url"))

    @Slot()
    def clearRatingLinks(self):
        self._rating_links = frozenset()

    @Slot(str, str, str, result=bool)
    def openRatingLink(self, provider, url, title):
        if not all(isinstance(v, str) for v in (provider, url, title)):
            return False
        pattern = {"simkl": _SIMKL_TITLE_URL, "imdb": _IMDB_TITLE_URL, "mal": _MAL_TITLE_URL}.get(provider)
        if (not pattern or not pattern.fullmatch(url) or
                (provider, url, title) not in self._rating_links):
            return False
        label = {"simkl": "Simkl", "imdb": "IMDb", "mal": "MyAnimeList"}[provider]
        safe_title = " ".join("".join(c for c in title if c.isprintable()).split())[:160]
        _log("library", f"Opening {label} rating for {safe_title}")
        self.openUrl(url)
        return True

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
            if not local_only:
                self._requestPremiereDetails()
            return
        self._calAt = time.time()

        calPath = os.path.join(self._st.folder, "simkl_calendar.json")

        def work():
            # Simkl's release calendar changes about once a day: kept on disk for 6 hours
            try:
                if time.time() - os.path.getmtime(calPath) < 6 * 3600:
                    with open(calPath, encoding="utf-8") as f:
                        c = json.load(f)
                    simkl_budget.cache_hit("catalog")
                    return c["shows"], c["movies"]
            except (OSError, ValueError, KeyError):
                pass
            out, mv = [], []
            for k in ("tv", "anime"):
                req = urllib.request.Request(CAL_URL.format(k), headers={"User-Agent": UA})
                simkl_budget.calendar_fetch()
                with urllib.request.urlopen(req, timeout=30) as r:
                    for x in json.loads(r.read()):
                        x["_anime"] = k == "anime"
                        out.append(x)
            try:
                req = urllib.request.Request(CAL_URL.format("movie_release"), headers={"User-Agent": UA})
                simkl_budget.calendar_fetch()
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
            self._requestPremiereDetails()
            self._bump()
        self._bg(work, done)

    def _premiereDoc(self, sid, item, rows, now):
        """One local cache read for plausible premieres; no API I/O here."""
        if sid <= 0:
            return None
        kind = premiere_shelf.entry_kind(item)
        doc = getattr(self, "_mem", {}).get(sid)
        checked = self.__dict__.setdefault("_premiere_cache_checked", set())
        # An already-known detail is useful even for an older tracking entry.
        # Only inspect a disk cache for genuinely plausible/due releases.
        due = any(when <= now and now - when <= premiere_shelf.DUE for when, _, _ in rows)
        planned = item.get("status") == "plantowatch" and premiere_shelf.plausible(item, now)
        # A watching account's aggregate can be stale even on startup.
        # Reconcile the existing exact local cache once, not merely after
        # opening its detail page or discovering a calendar entry.
        watching = item.get("status") == "watching" and (
            (premiere_shelf.explicit_available(item) or 0) > 0 or
            premiere_shelf.next_key(item.get("next"), kind) is not None)
        if doc is None and (planned or due or watching) and sid not in checked and hasattr(self, "_dir"):
            checked.add(sid)
            doc = self._load(sid)
        return _verified_selected_doc(doc, sid, kind, premiere_shelf.integer(item.get("year")))

    def _premiereLocalPairs(self, sid, item, doc):
        """Only an exact already-assigned and currently indexed video can
        support an existing account next episode with an unannounced date.
        No title matching, API calls, or new count solely from local files.
        """
        kind = premiere_shelf.entry_kind(item)
        picked = premiere_shelf.next_key(item.get("next"), kind)
        if sid <= 0 or picked is None or not doc or (premiere_shelf.explicit_available(item) or 0) <= 0:
            return ()
        if not any(premiere_shelf.episode_key(e, kind) == picked and
                   premiere_shelf.timestamp(e.get("date")) is None for e in doc.get("eps") or ()):
            return ()
        from .posters import exact_identity
        groups = getattr(self._lib, "_items", {}).get(kind, [])
        for group in groups:
            identity = exact_identity(group.get("providerIdentity"))
            group_exact = bool(identity and identity[0] == kind and identity[1] == sid and
                               (not item.get("year") or not identity[2] or
                                str(item["year"]) == str(identity[2])))
            for e in group.get("eps") or ():
                path = e.get("path", "")
                if not path or rename_pending(self._lib, path):
                    continue
                current = getattr(self._lib, "_byPath", {}).get(path)
                if (not current or current.get("kind") != "episode" or
                        premiere_shelf.episode_key(current, kind) != picked):
                    continue
                # A cached group choice can outlive a replaced file. Recheck
                # the per-file exact provider selection (including its native
                # rename stamp) rather than trusting the group wholesale.
                selected = _selected_for(self._lib, path)
                if selected:
                    if (selected["kind"] != kind or selected["id"] != sid or
                        item.get("year") and selected.get("year") and str(item["year"]) != str(selected["year"])):
                        continue
                    pair = premiere_shelf.episode_key(current, kind)
                elif group_exact:
                    # Exact group identity without a current selected file
                    # record is not sufficient to inherit stale proof.
                    continue
                else:
                    m = getattr(self._sk, "_matches", {}).get(path) or {}
                    if m.get("_goodmpv_match") not in ("file", "manual"):
                        continue
                    node = m.get("show") or {}
                    if not _ids_match(_provider_ids(node), str(sid), require=True) or (
                        node.get("type") and _catalog_kind(node["type"]) != kind):
                        continue
                    pair = premiere_shelf.episode_key(m.get("episode"), kind)
                if pair != picked:
                    continue
                watched = getattr(self._lib, "isWatched", None)
                if callable(watched) and not watched(path) and os.path.isfile(path):
                    return (picked,)
        return ()

    def _requestPremiereDetails(self):
        """Ordinary read-only exact detail fetch, bounded across list refreshes.
        It cannot chain from a fetch completion or pull/mutate account state.
        """
        if not self._skOn() or not hasattr(self, "_busy"):
            return
        t = time.time()
        budget = {sid: at for sid, at in self.__dict__.get("_premiere_fetch_at", {}).items()
                  if 0 <= t - at < STALE}
        self._premiere_fetch_at = budget
        # At most three additional exact detail fetches (six small API GETs)
        # across six hours, using the existing background fetch/cache pathway.
        for sid, kind, year in getattr(self, "_premiere_needs", ()):
            if len(budget) >= 3 or len(self._busy) >= 3:
                break
            if sid <= 0 or sid in budget or sid in self._busy:
                continue
            budget[sid] = t
            self._fetch(sid, kind, strict=True, year=year)
        # Generic counts only; do not log account titles or private IDs.
        # Normal list/detail failures keep the existing cache intact.

    def _schedulePremiere(self, now, follow, calendar):
        timer = getattr(self, "_premiereTimer", None)
        if timer is None:
            return
        dates = [when for sid, rows in calendar.items() if sid in follow
                 for when, _, _ in rows if when > now]
        if not dates:
            timer.stop()
            return
        secs = (min(dates) - now).total_seconds()
        if secs > 3 * 3600:
            timer.stop()
        else:
            timer.start(max(1000, int(secs * 1000) + 1000))

    def _premiereTick(self):
        if not self._on():
            return
        # MAL's projected episode counts also depend on the current time.
        if self._malOn():
            self._fillMal()
            self._wantAir()
        self._makeLists()
        self._requestPremiereDetails()
        self._bump()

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
        return self.badgeForId(sid)

    @Slot(int, result=str)
    def badgeForId(self, sid):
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
        if d and _ids_match(_provider_ids(d.get("show")), str(sid), require=True) and (d["show"].get("status") or "").lower() == "ended":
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
        exact, fallback = [], []
        for x in self._lib._items.get("anime") or []:
            if sid in self._malIdsOf(x["title"], x):
                exact.append(x["id"])
            elif not x.get("providerIdentity") and _rating_title(x["title"]) == _rating_title(title):
                fallback.append(x["id"])
        for x in self._lib._items.get("movies") or []:
            at = self._mal.look(x["versions"][0]["path"], ask=False)
            if at and at != "?" and -at[0] == sid:
                exact.append(x["id"])
        matches = exact or fallback
        return matches[0] if len(set(matches)) == 1 and matches else ""

    @Slot(str, result=str)
    def libraryId(self, title):
        """Legacy title-only lookup; never override an exact scoped identity."""
        token = _rating_title(title)
        if not token:
            return ""
        groups = [x for rows in self._lib._items.values() for x in rows
                  if _rating_title(x.get("title")) == token]
        if len(groups) != 1 or groups[0].get("providerIdentity"):
            return ""
        return groups[0].get("id") or ""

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
        rating_kind = _rating_kind(d.get("kind"), mine, sid, ("movies",))
        allowed = d.get("kind") not in ("tv", "anime")
        rated_movie, imdb_state = self._imdb_enrich(mv, sid, rating_kind, mine, allow_links=allowed)
        chips, simkl_url = rating_chips(sid, rating_kind, rated_movie, mine, allow_links=allowed)
        self._rememberRatingLinks(name, chips)
        if mv.get("certification"):
            chips.append({"text": mv["certification"], "star": False})
        if mine.get("rating"):
            chips.append({"text": f"Your rating · {mine['rating']}/10", "star": False})
        elif mine.get("status"):
            chips.append({"text": "On your list · " + _STATUS.get(mine["status"], mine["status"]), "star": False})
        rel = _when(mv.get("released"))
        added = _when(mine.get("added"))
        return {**imdb_state, "ok": True, "movie": True, "title": name, "badge": badge, "badgeGreen": green, "line": " · ".join(bits),
                "chips": chips, "overview": (mv.get("overview") or "").strip(), "next": nxt,
                "ext": {"label": "Find on ext.to", "url": movie_ext_url(name, year)},
                "alt": {"url": _uindex(f"{name} {year}" if year else name, 1), "icon": "uindex_logo.png", "tip": "Find on uindex.org, biggest first"},
                "simklUrl": simkl_url, "poster": poster_url(mv.get("poster")),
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
        # New metadata records carry the exact provider identity for the first
        # airing. Old rank/release caches without provenance are not evidence.
        account = self._remote.get(sid) or {}
        kind = premiere_shelf.entry_kind(account)
        year = premiere_shelf.integer(account.get("year"))
        d = _verified_selected_doc({"kind": kind, "show": x, "eps": []}, sid, kind, year) if kind else None
        released = x.get("first_aired") or x.get("released")
        if (sid > 0 and premiere_shelf.exact_entry(sid, account) and d and
                premiere_shelf.timestamp(released) is not None):
            self._meta[sid].update(premiereAt=released, premiereIdentity=[sid, kind, year])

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

    def _nextCode(self, sid, it):
        """Exact episode code behind My List's next-to-watch caption."""
        if "_premiere_next" in it:
            return str(it["_premiere_next"] or "")
        if it.get("next"):
            return str(it["next"])
        seen = {tuple(w) for w in it.get("watched") or []}
        if seen:
            d = self._get(sid, self._kind(it)) or {}
            now = dt.datetime.now().astimezone()
            todo = sorted((int(e.get("season") or 1), int(e["episode"])) for e in d.get("eps") or []
                          if e.get("type") == "episode" and e.get("episode") and
                          premiere_shelf.episode_released(e, now))
            todo = [k for k in todo if k not in seen]
            if todo:
                return "S%02dE%02d" % todo[0]
        return ""

    def _nextUp(self, sid, it):
        code = self._nextCode(sid, it)
        return _short(code, it.get("kind") == "anime") if code else f"{self._unwatched(it)} left"

    @staticmethod
    def _arQuery(sid, title, year, season, episode):
        """An identified episode, independent of whether it exists in your folder."""
        try:
            year, season, episode = int(year or 0), int(season), int(episode)
        except (TypeError, ValueError):
            return {}
        if not str(title or "").strip() or season < 1 or episode < 1:
            return {}
        return {"kind": "episode", "title": str(title).strip(), "year": year,
                "season": season, "episode": episode, "service_id": int(sid or 0)}

    def isArabicWatched(self, path, query):
        """Known watched evidence for this exact AR target; GUI thread only, no I/O."""
        query = query if isinstance(query, dict) else {}
        episode_query = query.get("kind") == "episode"
        sid = season = episode = 0
        remote_watched = False
        if episode_query:
            try:
                sid = int(query.get("service_id") or 0)
                season, episode = int(query["season"]), int(query["episode"])
                if sid > 0 and season > 0 and episode > 0:
                    item = self._remote.get(sid) or {}
                    remote_watched = any(pair == (season, episode) or pair == [season, episode]
                                         for pair in item.get("watched") or ())
                elif sid < 0 and self._malOn():
                    # On a My List card, MAL's id and next episode are already
                    # entry-relative. For a combined detail page, use its exact part.
                    watch_sid = int(query.get("watch_service_id", sid))
                    watch_ep = int(query.get("watch_episode", episode))
                    remote_watched = (watch_sid < 0 and watch_ep > 0 and
                                      watch_ep in self._mal.watchedOf(-watch_sid))
            except (KeyError, TypeError, ValueError):
                return False
        exact_title = _ar_title_key(query.get("title")) if episode_query else ""
        candidates = [path] if path else []
        if episode_query and isinstance(query.get("watch_local_paths"), (list, tuple)):
            candidates.extend(query["watch_local_paths"])
        for candidate in candidates:
            if not isinstance(candidate, str) or not candidate:
                continue
            item = self._lib._byPath.get(candidate)
            if not item:
                continue
            if episode_query:
                # Revalidate current parsed identity, including remapped local season,
                # rather than trusting an old path or another release of another episode.
                try:
                    local_season = int(query.get("localSeason", season))
                    year = int(query.get("year") or 0)
                    local_year = int(item.get("year") or 0)
                except (TypeError, ValueError):
                    continue
                if (item.get("kind") != "episode" or item.get("season") != local_season or
                        item.get("episode") != episode or not exact_title or
                        _ar_title_key(item.get("show")) != exact_title or
                        (year and local_year and year != local_year)):
                    continue
            if self._lib.isWatched(candidate):
                return True
            # This flag comes only from an exact merged detail row that the
            # established UI considers a local unwatched rewatch. It is never set on
            # an hourly/current-next card. Local watched always takes precedence.
            if candidate == path and query.get("watch_local_rewatch") is True:
                return False
        return remote_watched

    def _arLocalPaths(self, query, groups, kind):
        """Only local versions of this exact next-up episode, not any episode of its show."""
        if not query:
            return []
        title = _ar_title_key(query["title"])
        if not title:
            return []
        matches = []
        # Legacy Library groups can merge different non-Latin titles. Search
        # the existing bucket (including an empty ASCII key), then validate
        # the actual parsed episode's title before selecting any local path.
        for group in groups.get((kind, _key(query["title"])), []):
            for e in group.get("eps") or []:
                if (e.get("kind") != "episode" or e.get("season") != query["season"] or
                        e.get("episode") != query["episode"] or _ar_title_key(e.get("show")) != title):
                    continue
                year = e.get("year") or 0
                if year and query["year"] and str(year) != str(query["year"]):
                    continue
                if e.get("path"):
                    matches.append(e["path"])
        return matches

    def _arLocalPath(self, query, groups, kind):
        # Multiple different versions have no single selected release; still check the remote episode.
        matches = self._arLocalPaths(query, groups, kind)
        return matches[0] if len(matches) == 1 else ""

    def _myListCard(self, sid, it, groups):
        kind = self._kind(it)
        code = self._nextCode(sid, it)
        cap = _short(code, kind == "anime") if code else f"{self._unwatched(it)} left"
        match = re.fullmatch(r"(?:S(\d+))?E(\d+)", code.strip().upper())
        query = self._arQuery(sid, it.get("title"), it.get("year"),
                              int(match.group(1) or 1), int(match.group(2))) if match else {}
        paths = self._arLocalPaths(query, groups, kind)
        path = paths[0] if len(paths) == 1 else ""
        if query and paths:
            # Watch-only metadata; the selector still does not choose between releases.
            query["watch_local_paths"] = paths
        return self._card(sid, it, kind, cap=cap, cnt=self._unwatched(it), arQuery=query,
                          arPath=path, arWatched=self.isArabicWatched(path, query),
                          arTarget=_code(query["season"], query["episode"]) if query else "")

    @staticmethod
    def _holdFilm(it):
        return any(it.get(k) == "movie" for k in ("type", "animeType", "anime_type"))

    def _holdOverlays(self):
        value = getattr(self._tr, "localHoldEntries", None)
        rows = value() if callable(value) else value
        return [r for r in (rows or []) if isinstance(r, dict)
                and r.get("kind") in ("tv", "anime") and not self._holdFilm(r)]

    @staticmethod
    def _nativeDropped(it):
        # Older Simkl client IDs call the same provider state notinteresting.
        return (it or {}).get("status") in ("dropped", "notinteresting")

    def _holdOverlayKeys(self):
        def still_held(r):
            it = self._remote.get(r.get("sid"), {})
            return not it or self._kind(it) != r.get("kind") or not self._nativeDropped(it)
        return {(r.get("sid"), r.get("kind")) for r in self._holdOverlays() if r.get("sid") and still_held(r)}

    def _holdLocalIndex(self, targets):
        """Resolve only positively identified local groups; no title guesses."""
        if not targets:
            return {}
        candidates = {}
        want_mal = any(sid < 0 for sid, _ in targets)
        from .posters import exact_identity
        for category, groups in getattr(self._lib, "_items", {}).items():
            if category not in ("tv", "anime", "movies"):
                continue
            kind = category
            for group in groups:
                gid = group.get("id")
                if not gid:
                    continue
                ids = set()
                identity = exact_identity(group.get("providerIdentity"))
                if identity:
                    ids.add((identity[1], identity[0]))
                if not identity or want_mal and category == "anime":
                    for f in group.get("versions") or group.get("eps") or []:
                        path = f.get("path", "")
                        if not path or rename_pending(self._lib, path):
                            continue
                        if not identity:
                            m = getattr(self._sk, "_matches", {}).get(path) or {}
                            if m.get("_goodmpv_match") in ("file", "manual"):
                                node = m.get("movie" if kind == "movies" else "show") or {}
                                provider = _provider_ids(node)
                                sid = _simkl_id(provider.get("simkl") or provider.get("simkl_id"))
                                if sid and _ids_match(provider, sid, require=True):
                                    ids.add((int(sid), kind))
                        if want_mal and category == "anime":
                            # Route via already-established file matches only;
                            # don't perform title matching for each held card.
                            at = getattr(self._mal, "_known", {}).get(path)
                            if isinstance(at, (list, tuple)) and at and type(at[0]) is int and at[0] > 0:
                                ids.add((-at[0], "anime"))
                for key in ids & targets:
                    # One local series can span several different MAL/Simkl
                    # season IDs. A held remote part must not open the first
                    # local season and act on a different provider ID.
                    same_provider = {other for other in ids if (other[0] < 0) == (key[0] < 0)}
                    if same_provider != {key}:
                        continue
                    if key[0] > 0 and self._malOn() and category == "anime":
                        continue  # MAL owns anime when active
                    candidates.setdefault(key, set()).add(gid)
        return {key: next(iter(ids)) for key, ids in candidates.items() if len(ids) == 1}

    def _holdRows(self):
        overlays = self._holdOverlays()
        remote = {(sid, self._kind(it)): it for sid, it in self._remote.items()
                  if self._kind(it) in ("tv", "anime") and not self._holdFilm(it)}
        native = {key: it for key, it in remote.items() if it.get("status") in ("hold", "on_hold")}
        picked = {}
        for r in overlays:
            sid, kind = r.get("sid", 0), r.get("kind")
            if type(sid) is not int or kind not in ("tv", "anime"):
                continue
            if sid < 0 and (getattr(self._mal, "entries", {}).get(-sid) or {}).get("type") == "movie":
                continue
            if sid and not self._nativeDropped(remote.get((sid, kind), {})):
                picked[(sid, kind)] = r
        exact_local = self._holdLocalIndex(set(native) | set(picked))
        rows = []
        def card(key, it, local_only=False, overlay=None):
            sid, kind = key
            overlay = overlay or {}
            gid = overlay.get("localId") or exact_local.get(key, "")
            group = self._lib._find(gid) if gid else None
            if group and group.get("category") not in ("tv", "anime"):
                return None
            if not group:
                gid = ""
            title = it.get("title") or overlay.get("title") or (group or {}).get("title", "")
            if not title or (not sid and not gid):
                return None
            source = dict(it, title=title, year=it.get("year") or overlay.get("year") or (group or {}).get("year", 0))
            c = self._card(sid, source, kind, cap=title, localId=gid, localOnly=local_only,
                           tag="LOCAL ONLY" if local_only else "", hold=True)
            # A local-only show needn't be on the provider's list;
            # continue to open its exact public catalogue page.
            if sid > 0 and not it and not gid:
                c.update(catalog=True, source="simkl")
            if not c["poster"] and gid:
                c["poster"] = self._lib._art(group) or ""
            # Poster from a previously saved local overlay must still be an
            # exact catalogue-supplied address or empty; never interpret a path.
            if not c["poster"] and isinstance(overlay.get("poster"), str) and overlay["poster"].startswith("https://"):
                c["poster"] = overlay["poster"]
            return c
        for key, it in native.items():
            c = card(key, it)
            if c:
                rows.append(c)
        for key, overlay in picked.items():
            if key in native:
                continue
            c = card(key, remote.get(key) or {}, True, overlay)
            if c:
                rows.append(c)
        # An unmatched local media identity has no remote sid. It may be
        # displayed only while the exact local group is still indexed.
        for r in overlays:
            if r.get("sid") or r.get("kind") not in ("tv", "anime") or not r.get("localId"):
                continue
            c = card((0, r["kind"]), {}, True, r)
            if c:
                rows.append(c)
        rows.sort(key=lambda c: (str(c["title"]).casefold(), c["kind"], c["sid"], c["localId"]))
        return rows

    def _extraListRows(self):
        """Read-only projections of already-synced identities; no new API work.

        Dropped is the provider's native TV/anime series status, not a local
        play/rename command. Completed and Added use existing library state and
        timestamps. Uncertain local matches stay on their exact provider page.
        """
        everyone = [(sid, it, self._kind(it)) for sid, it in
                    list(self._remote.items()) + list(self._movies.items())
                    if type(sid) is int and sid and it.get("title")]
        dropped = [(sid, it, kind) for sid, it, kind in everyone
                   if kind in ("tv", "anime") and not self._holdFilm(it) and self._nativeDropped(it)]
        completed = [(sid, it, kind) for sid, it, kind in everyone if it.get("status") == "completed"]
        added = [(sid, it, kind) for sid, it, kind in everyone if _ts(it.get("added")) > 0]
        exact = self._holdLocalIndex({(sid, kind) for sid, it, kind in dropped + completed + added})
        groups_by_id = dict.fromkeys(exact.values())
        if groups_by_id:
            # Match Library._find's first result and read the current groups
            # once for all three shelves.
            for groups in getattr(self._lib, "_items", {}).values():
                for group in groups:
                    gid = group.get("id")
                    if gid in groups_by_id and groups_by_id[gid] is None:
                        groups_by_id[gid] = group

        def card(sid, it, kind, mode):
            gid = exact.get((sid, kind), "")
            group = groups_by_id.get(gid)
            if not group:
                gid = ""
            cap = it.get("title", "") if mode == "dropped" else (
                str(it.get("year") or "") if kind == "movies" else _short(it.get("last") or "", kind == "anime"))
            c = self._card(sid, it, kind, cap=cap, localId=gid, localOnly=False,
                           status="dropped" if self._nativeDropped(it) else it.get("status", ""),
                           added=_ts(it.get("added")), lastAt=_ts(it.get("lastAt")),
                           dropped=mode == "dropped", completed=mode == "completed",
                           tag="DROPPED" if mode == "dropped" else "")
            if not c["poster"] and gid:
                c["poster"] = self._lib._art(group) or ""
            return c
        dropped.sort(key=lambda x: (str(x[1].get("title", "")).casefold(), x[2], x[0]))
        completed.sort(key=lambda x: (-_ts(x[1].get("lastAt")), str(x[1].get("title", "")).casefold(), x[0]))
        added.sort(key=lambda x: (-_ts(x[1].get("added")), str(x[1].get("title", "")).casefold(), x[0]))
        return {"dropped": [card(*x, "dropped") for x in dropped],
                "completed": [card(*x, "completed") for x in completed],
                "added": [card(*x, "added") for x in added]}

    def _onHoldChanged(self):
        self._makeLists()
        self._bump()

    def _holdLocalChanged(self):
        if getattr(self._lib, "scanning", False):
            return
        extras = self._extraListRows() if self._on() else {"dropped": [], "completed": [], "added": []}
        extras["hold"] = self._holdRows()
        if any(rows != self._lists.get(key, []) for key, rows in extras.items()):
            self._lists = dict(self._lists, **extras)
            self._bump()

    def _makeLists(self):
        holds = self._holdRows()
        if not self._on():
            self._lists = {"hold": holds, "dropped": [], "completed": [], "added": []}
            self._premiere_needs = []
            timer = getattr(self, "_premiereTimer", None)
            if timer is not None:
                timer.stop()
            return
        now = dt.datetime.now().astimezone()
        held_keys = self._holdOverlayKeys()
        # The app-local overlay changes only TV/anime shelf membership.
        # Movies remain exactly as the account reports them.
        present = lambda sid, it: dict(it, status="hold") if (sid, self._kind(it)) in held_keys and not self._holdFilm(it) else it
        remote = {sid: present(sid, it) for sid, it in self._remote.items()}
        movies = self._movies
        everyone = list(remote.items()) + list(movies.items())

        # recently watched
        rec = sorted((x for x in everyone if x[1].get("lastAt")), key=lambda x: -_ts(x[1]["lastAt"]))[:2]
        recent = []
        for sid, it in rec:
            k = self._kind(it)
            cap = str(it.get("year") or "") if k == "movies" else _short(it.get("last") or "", k == "anime")
            recent.append(self._card(sid, it, k, cap=cap, cnt=self._unwatched(it) if k != "movies" else 0))

        # My List includes tracked, now-aired premieres before the first watch.
        # Keep this a display projection; never promote the account's status.
        calendar = premiere_shelf.calendar_index(getattr(self, "_calRaw", []), remote)
        latest, watching, needs = {}, [], []
        for sid, it in remote.items():
            if it.get("status") not in ("watching", "plantowatch"):
                continue
            if not premiere_shelf.eligible_status(it):
                # Preserve pre-existing watching anime-film behavior; films
                # are not a new episodic premiere candidate.
                if it.get("status") == "watching" and self._unwatched(it) > 0:
                    watching.append((sid, it))
                continue
            rows = calendar.get(sid, ())
            kind = premiere_shelf.entry_kind(it)
            year = premiere_shelf.integer(it.get("year"))
            doc = self._premiereDoc(sid, it, rows, now)
            meta = premiere_shelf.verified_meta_date(self._meta.get(sid), sid, kind, year)
            watched_of = getattr(self._mal, "watchedOf", None)
            mal_seen = watched_of(-sid) if sid < 0 and self._malOn() and callable(watched_of) else ()
            local_pairs = self._premiereLocalPairs(sid, it, doc)
            entry, at, need = premiere_shelf.project(sid, it, rows, doc, meta, now, mal_seen, local_pairs)
            if entry is not None:
                watching.append((sid, entry))
                latest[sid] = at
            if need and sid > 0:
                due = any(when <= now and now - when <= premiere_shelf.DUE for when, _, _ in rows)
                needs.append((not due, sid, kind, year))
        self._premiere_needs = [(sid, kind, year) for _, sid, kind, year in sorted(needs)]
        watching.sort(key=lambda x: (-latest.get(x[0], 0), -_ts(x[1].get("lastAt"))))
        # Index just the already parsed show groups (never touch video files here).
        groups = {}
        for kind in ("tv", "anime"):
            for group in getattr(self._lib, "_items", {}).get(kind, []):
                groups.setdefault((kind, _key(group.get("title"))), []).append(group)
        mylist = [self._myListCard(sid, it, groups) for sid, it in watching]

        # airing next: shows you watch or plan to, and movies you plan to see
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        follow = {sid: it for sid, it in remote.items() if it.get("status") in ("watching", "plantowatch")}
        best = {}
        for sid, rows in calendar.items():
            if sid not in follow:
                continue
            for w, pair, x in rows:
                # An earlier episode aired today must not block the next
                # actual future episode. Compare absolute time, not midnight.
                if w > now and (sid not in best or w < best[sid][0]):
                    best[sid] = (w.astimezone(), pair, x)
        self._schedulePremiere(now, follow, calendar)
        air = []
        for sid, (w, pair, x) in best.items():
            se, ep = pair
            # Preserve the existing entry-relative anime caption.
            se = se if (x.get("episode") or {}).get("season") is not None else None
            air.append((w, sid, follow[sid], se, ep, x.get("poster")))
        for r in getattr(self, "_ret", []):
            if r["sid"] not in best and r["sid"] in follow and r["w"] > now:
                d = self._mem.get(r["sid"]) or {}
                e = next((e for e in d.get("eps") or [] if not e.get("aired") and _when(e.get("date")) == r["w"]), {})
                air.append((r["w"], r["sid"], follow[r["sid"]], e.get("season"), e.get("episode"), None))
        plan_mv = {sid: it for sid, it in movies.items() if it.get("status") == "plantowatch"}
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
        self._lists = {"recent": recent, "mylist": mylist, "airing": airing, "plan": plan, "hold": holds,
                       **self._extraListRows(), "today": now.strftime("Today is %A, %B ") + str(now.day)}

    def _arLocalChanged(self):
        if self._lib.scanning or not self._lists.get("mylist"):
            return
        groups = {}
        for kind in ("tv", "anime"):
            for group in getattr(self._lib, "_items", {}).get(kind, []):
                groups.setdefault((kind, _key(group.get("title"))), []).append(group)
        rows, changed = [], False
        for card in self._lists["mylist"]:
            query = dict(card.get("arQuery") or {})
            query.pop("watch_local_paths", None)
            paths = self._arLocalPaths(query, groups, card.get("kind"))
            path = paths[0] if len(paths) == 1 else ""
            if query and paths:
                query["watch_local_paths"] = paths
            watched = self.isArabicWatched(path, query)
            if (path != card.get("arPath", "") or query != card.get("arQuery", {}) or
                    watched != card.get("arWatched", False)):
                card = dict(card, arPath=path, arQuery=query, arWatched=watched)
                changed = True
            rows.append(card)
        if changed:
            self._lists = dict(self._lists, mylist=rows)
            self._bump()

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

    @Slot("QVariantList", "QVariantList", result="QVariantList")
    def filterCatalogDuplicates(self, remoteRows, visibleLocalIds):
        """Keep local playback cards and hide only proven same-ID online duplicates.

        No matching, metadata fetch, account refresh or rating request here.
        """
        if not remoteRows or not visibleLocalIds:
            return list(remoteRows or [])
        items = getattr(self._lib, "_items", {})
        accounts = list(self._remote.values()) + list(self._movies.values())
        visible = {v for v in visibleLocalIds if isinstance(v, str)}
        cached = {}
        sources = getattr(self, "_rating_sources", None)
        peek = getattr(sources, "peek_local", None)
        if peek:
            for kind, groups in items.items():
                if kind not in ("tv", "anime", "movies"):
                    continue
                for row in groups:
                    ident = row.get("id")
                    if ident not in visible:
                        continue
                    if kind == "movies":
                        year = row.get("year")
                    else:
                        years = {ep.get("year") for ep in row.get("eps") or [] if ep.get("year")}
                        year = next(iter(years)) if len(years) == 1 else 0
                    if year:
                        value = peek(row.get("title"), year, kind)
                        if value:
                            cached[ident] = value
        return filter_catalog_duplicates(remoteRows, visibleLocalIds, items,
                                         self._st.get("simklPicks") or {},
                                         getattr(self._sk, "_matches", {}), accounts, cached)

    @Slot(int, str, result=str)
    def localFor(self, sid, title):
        """Resolve a remote card without linking it to a chosen different remake."""
        if sid < 0:
            return self._localAnime(sid, title)
        if not _simkl_id(sid):
            return ""
        from .posters import exact_identity
        remote = self._remote.get(sid) or self._movies.get(sid) or {}
        if remote and not _ids_match(_provider_ids(remote), str(sid)):
            return ""
        remote_kind = _catalog_kind(remote.get("kind"))
        remote_year = str(remote.get("year") or "")
        token = _rating_title(title)
        groups = [x for rows in self._lib._items.values() for x in rows if x.get("id")]
        exact, direct, fallback = [], [], []
        same_title = [x for x in groups if token and _rating_title(x.get("title")) == token]
        for x in groups:
            identity = exact_identity(x.get("providerIdentity"))
            if identity:
                kind, chosen_sid, year = identity
                if (chosen_sid == sid and (not remote_kind or kind == remote_kind)
                        and (not remote_year or not year or str(year) == remote_year)):
                    exact.append(x["id"])
                continue                     # never title-match any explicitly assigned group
            category = "movies" if "versions" in x else x.get("category")
            if remote_kind and category != remote_kind:
                continue
            if self._malOn() and category == "anime":
                continue
            year = str(x.get("year") or "")
            if year and remote_year and year != remote_year:
                continue
            files = x.get("versions") or x.get("eps") or []
            claimed = set()
            for f in files:
                m = self._sk._matches.get(f.get("path")) or {}
                if m.get("_goodmpv_match") != "file":
                    continue
                node = m.get("movie" if category == "movies" else "show") or {}
                ids = _provider_ids(node)
                value = _simkl_id(ids.get("simkl") or ids.get("simkl_id"))
                if value and _ids_match(ids, value, require=True):
                    claimed.add(int(value))
            if claimed:
                if claimed == {sid}:
                    direct.append(x["id"])
                continue
            if not token or _rating_title(x.get("title")) != token:
                continue
            # With several same-name local/online works, an unidentified
            # year/kind cannot establish which remake a title-only link means.
            if len(same_title) > 1 and (not remote_kind or not remote_year):
                continue
            if any(other != sid and token in _rating_titles(item)
                   and (not remote_kind or _catalog_kind(item.get("kind")) == remote_kind)
                   and (not year or not item.get("year") or str(item["year"]) == year)
                   for other, item in list(self._remote.items()) + list(self._movies.items()) if other > 0):
                continue
            fallback.append(x["id"])
        matches = exact or direct or fallback
        return matches[0] if matches and len(set(matches)) == 1 else ""

    # Explicit Library actions only; playback tracking remains unchanged.
    @Slot(str, int, str, str, int, int, result="QVariantMap")
    def manualWatchPlan(self, group, sid, kind, path, season, episode):
        return self._manual_watch.request(group, sid, kind, path, season, episode)

    @Slot(str, str, result=bool)
    def applyManualWatch(self, token, option):
        return self._manual_watch.apply(token, option)

    @Slot(str)
    def cancelManualWatch(self, token):
        self._manual_watch.cancel(token)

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
