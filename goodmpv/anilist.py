"""AniList (free, no sign-in): fills what MyAnimeList's API doesn't have, and works out which
MyAnimeList entry a file belongs to.

MyAnimeList has one entry per season, often two for a season shown in two halves, while files say
"Show S03E14". `Matcher.locate` turns that into (MyAnimeList id, episode there). It follows AniList's
"sequel" links and only answers when the numbering is clear; when it isn't, it says None and the
user picks the title by hand. A wrong answer would write to the wrong entry on someone's list."""
from __future__ import annotations

import json
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.request

API = os.environ.get("GOODMPV_ANILIST_API", "https://graphql.anilist.co")
UA = "GoodMPV/1.0 (desktop media player)"


class Offline(Exception):
    """AniList couldn't be asked right now: try again later (never means "no such title")."""


class NotAsked(Exception):
    """The answer isn't known here yet and asking the internet wasn't allowed (interface thread)."""


_gate = threading.Lock()
_next = [0.0]


def query(q, variables=None, timeout=20):
    """One AniList question. Spaced out, and waits when AniList says it's too many."""
    body = json.dumps({"query": q, "variables": variables or {}}).encode()
    for attempt in range(3):
        with _gate:
            wait = _next[0] - time.monotonic()
            if wait > 0:
                time.sleep(min(wait, 70))
            _next[0] = time.monotonic() + 0.7
        req = urllib.request.Request(API, data=body, headers={"Content-Type": "application/json", "Accept": "application/json", "User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                res = json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 2:
                try:
                    pause = float(e.headers.get("Retry-After") or 60)
                except ValueError:
                    pause = 60.0
                with _gate:
                    _next[0] = max(_next[0], time.monotonic() + min(pause, 65) + 0.5)
                continue
            raise Offline(f"AniList answered {e.code}") from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise Offline(f"Can't reach AniList ({getattr(e, 'reason', e)})") from None
        if not isinstance(res, dict) or not isinstance(res.get("data"), dict):
            raise Offline("AniList gave no data")
        return res["data"]
    raise Offline("AniList is busy")


# ------------------------------------------------------------------ titles
def key(t):
    """A title without case, accents, punctuation or a year in brackets, to compare two spellings."""
    t = re.sub(r"[(\[]\s*((19|20)\d{2}|TV)\s*[)\]]", " ", t or "").replace("×", "x").replace("&", " and ")
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return "".join(c for c in t if c.isalnum())


def names(m):
    t = m.get("title") or {}
    return [x for x in [t.get("romaji"), t.get("english"), t.get("native")] + list(m.get("synonyms") or []) if x]


_ROMAN = {"ii": 2, "iii": 3, "iv": 4}
_WORDS = {"second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6}


def season_in(title):
    """The season number a title says it is (2, 3, …), or 0."""
    t = (title or "").strip()
    m = (re.search(r"\b(\d{1,2})(?:st|nd|rd|th) (?:season|series)\b", t, re.I) or re.search(r"\bseason (\d{1,2})\b", t, re.I)
         or re.search(r"\bS(\d{1,2})\b", t))
    if m:
        return int(m.group(1))
    m = re.search(r"\b(second|third|fourth|fifth|sixth) season\b", t, re.I)
    if m:
        return _WORDS[m.group(1).lower()]
    m = re.search(r"\bSeason (II|III|IV)\b", t) or re.search(r"(?<=\w) (II|III|IV)(?=$|:| )", t)
    return _ROMAN[m.group(1).lower()] if m else 0


def part_in(title):
    """2 for "… Part 2" / "… Cour 2" (the second half of the same season), else 0."""
    m = re.search(r"\b(?:part|cour) (\d|II|III)$", (title or "").strip(), re.I)
    if not m:
        return 0
    g = m.group(1).lower()
    n = int(g) if g.isdigit() else _ROMAN[g]
    return n if n >= 2 else 0


def _says(m, fn, base=None):
    """What an entry's titles say (romaji and English; other names only when those say nothing)."""
    t = m.get("title") or {}
    for x in (t.get("english"), t.get("romaji")):
        n = fn(x)
        if n:
            return n
    # "Show 2": a number at the very end that the first season's title doesn't have
    if fn is season_in and base is not None:
        b = {key(x) for x in names(base)}
        for x in (t.get("english"), t.get("romaji")):
            g = re.match(r"^(.*\D)\s(\d{1,2})$", (x or "").strip())
            if g and key(g.group(1)) in b and 2 <= int(g.group(2)) <= 20:
                return int(g.group(2))
    return 0


FRAG = ("id idMal format status episodes popularity title{romaji english native} synonyms startDate{year month day} "
        "relations{edges{relationType(version:2) node{id type format}}}")
_TV = ("TV", "TV_SHORT", "ONA")


def _start(m):
    d = m.get("startDate") or {}
    return (d.get("year") or 9999, d.get("month") or 13, d.get("day") or 32)


class Matcher:
    """Remembers on disk what it learned, so AniList is asked once per title."""
    MISS, TITLE, CHAIN = 86400, 30 * 86400, 2 * 86400

    def __init__(self, folder):
        self.path = os.path.join(folder, "anime_match.json")
        self._net = threading.Lock()
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            self._titles, self._chains = dict(d["titles"]), dict(d["chains"])
        except (OSError, ValueError, KeyError, TypeError):
            self._titles, self._chains = {}, {}

    def _save(self):
        try:
            with open(self.path + ".tmp", "w", encoding="utf-8") as f:
                json.dump({"titles": dict(self._titles), "chains": dict(self._chains)}, f)
            os.replace(self.path + ".tmp", self.path)
        except (OSError, RuntimeError):
            pass

    # ---- title -> entry
    def find(self, title, year=0, film=False, net=True):
        """The entry with exactly this title: {"mal", "ani", "title"} or None when there is none."""
        k = f"{'film' if film else 'show'}|{key(title)}|{year or 0}"
        c = self._titles.get(k)
        if c and time.time() - c["at"] < (self.TITLE if c["hit"] else self.MISS):
            return c["hit"]
        if not net:
            if c:
                return c["hit"]
            raise NotAsked(title)
        if not key(title):
            return None
        with self._net:
            hit = self._pickBest(self.search(title), title, year, film)
            self._titles[k] = {"at": time.time(), "hit": hit}
            self._save()
        return hit

    @staticmethod
    def search(text, n=20):
        d = query("query($q:String,$n:Int){Page(perPage:$n){media(search:$q,type:ANIME){" + FRAG + " coverImage{medium}}}}", {"q": text, "n": n})
        return [m for m in ((d.get("Page") or {}).get("media") or []) if m and m.get("idMal")]

    @staticmethod
    def _pickBest(found, title, year, film):
        want = key(title)
        hits = [m for m in found if want in {key(x) for x in names(m)}]
        if not hits and not film and len(want) >= 6:
            # a shortened name: "Mushoku Tensei" for "Mushoku Tensei: Isekai Ittara Honki Dasu". The first of them.
            head = lambda m: {key(re.split(r":| - ", x)[0]) for x in ((m.get("title") or {}).get("romaji"), (m.get("title") or {}).get("english")) if x}
            hits = sorted((m for m in found if want in head(m) and m.get("format") in _TV and not _says(m, season_in) and not _says(m, part_in)), key=_start)[:1]
        hits = [m for m in hits if (m.get("format") == "MOVIE") == bool(film)] if film else \
               [m for m in hits if m.get("format") in _TV] or [m for m in hits if m.get("format") in ("OVA", "SPECIAL")]
        if year:
            hits = [m for m in hits if (m.get("startDate") or {}).get("year") and abs(m["startDate"]["year"] - year) <= (0 if film else 1)]
        if not hits:
            return None
        main = lambda m: want in {key((m.get("title") or {}).get("romaji")), key((m.get("title") or {}).get("english"))}
        m = max(hits, key=lambda m: (main(m), m.get("popularity") or 0))        # its real title beats a nickname, then the best known
        t = m["title"]
        return {"mal": m["idMal"], "ani": m["id"], "title": t.get("romaji") or t.get("english") or title,
                "english": t.get("english") or "", "eps": m.get("episodes") or 0, "year": (m.get("startDate") or {}).get("year") or 0}

    # ---- entry -> all its seasons
    @staticmethod
    def _media(ids, field="id_in"):
        out = {}
        ids = list(ids)
        for i in range(0, len(ids), 50):
            d = query("query($i:[Int]){Page(perPage:50){media(" + field + ":$i,type:ANIME){" + FRAG + "}}}", {"i": ids[i:i + 50]})
            for m in (d.get("Page") or {}).get("media") or []:
                out[m["id"]] = m
        return out

    def seasons(self, mal, net=True, root=False):
        """The seasons that follow an entry, itself first: [{"n", "sure", "parts": [{"mal","eps","title","english"}]}].
        root=True starts from the very first season instead (for one entry's page)."""
        k = f"{'root' if root else 'from'}|{mal}"
        c = self._chains.get(k)
        if c and (time.time() - c["at"] < self.CHAIN or not net):
            return c["seasons"]
        if not net:
            raise NotAsked(mal)
        with self._net:
            try:
                res = self._walk(mal, root)
            except Offline:
                if c:
                    return c["seasons"]
                raise
            self._chains[k] = {"at": time.time(), "seasons": res}
            self._save()
        return res

    def _walk(self, mal, root):
        got = self._media([mal], "idMal_in")
        base = next((m for m in got.values() if m.get("idMal") == mal), None)
        if base is None:
            return [{"n": 1, "sure": True, "parts": [{"mal": mal, "eps": 0, "title": "", "english": ""}]}]
        def follow(start, how):
            seen, edge = {start["id"]: start}, [start]
            for _ in range(14):
                ids = {e["node"]["id"] for m in edge for e in (m.get("relations") or {}).get("edges") or []
                       if e.get("relationType") == how and (e.get("node") or {}).get("type") == "ANIME" and e["node"].get("format") != "MUSIC"} - set(seen)
                if not ids:
                    break
                edge = list(self._media(ids).values())
                seen.update({m["id"]: m for m in edge})
            return seen
        asked = base
        if root:
            before = [m for m in follow(base, "PREQUEL").values() if m.get("format") in _TV and m.get("idMal")]
            if base.get("format") in _TV and before:
                base = min(before, key=_start)
        chain = [m for m in follow(base, "SEQUEL").values() if m["id"] != base["id"] and m.get("format") in _TV and m.get("idMal") and _start(m) > _start(base)]
        chain.sort(key=_start)
        groups = []
        def part(m):
            return {"mal": m["idMal"], "eps": m.get("episodes") or 0, "title": m["title"].get("romaji") or "", "english": m["title"].get("english") or ""}
        first = _says(base, season_in) or 1
        groups.append({"n": first, "sure": True, "parts": [part(base)]})
        total, sure = base.get("episodes") or 0, True
        # a first season of more than ~30 episodes is often cut into several "seasons" in file names
        # (Naruto is one entry but nine seasons on TV sites), so later ones count only if their title says which they are
        if not total or total > 30:
            sure = False
        for m in chain:
            says, prt = _says(m, season_in, base), _says(m, part_in)
            last = groups[-1]
            if (prt and (not says or says == last["n"])) or (says and says == last["n"] and says > 1):
                last["parts"].append(part(m))
                continue
            if says and says > last["n"]:
                groups.append({"n": says, "sure": True, "parts": [part(m)]})
                sure = sure or says == last["n"] + 1 and last["sure"]
            elif not says:
                # a named arc ("… Egypt Arc", "… Mugen Train"): the next season, unless it looks like the second
                # half of the one before. After a short arc, sites number the rest differently: stop guessing there.
                prev = {key(p[x]) for p in last["parts"] for x in ("title", "english") if p[x]}
                if len(groups) > 1 and any(key(x) != q and key(x).startswith(q) for x in (m["title"].get("romaji"), m["title"].get("english")) if x for q in prev):
                    sure = False
                groups.append({"n": last["n"] + 1, "sure": bool(sure and last["sure"]), "parts": [part(m)]})
                if not m.get("episodes") or not 10 <= m["episodes"] <= 30:
                    sure = False
            # a title that claims an earlier season than the one before it: not part of this counting
        if root and not any(p["mal"] == asked["idMal"] for g in groups for p in g["parts"]):
            return [{"n": _says(asked, season_in) or 1, "sure": True, "parts": [part(asked)]}]
        return groups

    # ---- file -> entry and episode
    def locate(self, base, season, episode, net=True):
        """(mal id, episode there) for a file's season and episode, starting from its show's entry; None if unclear."""
        season, episode = int(season or 1), int(episode or 0)
        if episode < 1:
            return None
        own = base.get("eps") or 0
        named = season_in(base.get("title")) or season_in(base.get("english")) or 1
        if season in (1, named) and own and episode <= own:
            return base["mal"], episode                          # no need to look any further
        groups = self.seasons(base["mal"], net)
        i = next((j for j, g in enumerate(groups) if g["n"] == season), None)
        if i is None and season == 1:
            i = 0                                                # "Show II - 05": season 1 of that title
        if i is None:
            # long shows keep one entry, and files count on ("One Piece S21E1001")
            g = groups[0]
            if len(groups) == 1 and len(g["parts"]) == 1 and episode > 50 and (not g["parts"][0]["eps"] or episode <= g["parts"][0]["eps"]):
                return g["parts"][0]["mal"], episode
            return None
        if not groups[i]["sure"]:
            return None
        inside = self._within(groups[i]["parts"], episode)
        if inside:
            return inside
        size = lambda g: sum(p["eps"] for p in g["parts"]) if all(p["eps"] for p in g["parts"]) else 0
        if i == 0:                                               # counted straight on: "Show - 25" is season 2 episode 1
            left = episode
            for g in groups:
                if not g["sure"]:
                    return None
                r = self._within(g["parts"], left)
                if r:
                    return r
                if not size(g):
                    return None
                left -= size(g)
            return None
        before = [size(g) for g in groups[:i]]                   # "Show S2 - 25" with 24 episodes before it
        if groups[0]["n"] == 1 and all(before) and episode > sum(before):
            return self._within(groups[i]["parts"], episode - sum(before))
        return None

    @staticmethod
    def _within(parts, episode):
        left = episode
        for p in parts:
            if not p["eps"]:                                     # still coming out, length not announced
                return (p["mal"], left)
            if left <= p["eps"]:
                return (p["mal"], left)
            left -= p["eps"]
        return None
