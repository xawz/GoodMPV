"""Anime pages and lists from MyAnimeList + AniList, in the same shape as Simkl's, so showinfo.py
shows both the same way. A MyAnimeList entry gets the negative of its number as id (Simkl's are positive).

MyAnimeList gives the texts, scores and your list; AniList the episode names, pictures and air dates."""
from __future__ import annotations

import datetime as dt
import re
import time

from .anilist import query

STATUS = {"watching": "watching", "completed": "completed", "on_hold": "hold", "dropped": "dropped", "plan_to_watch": "plantowatch"}
RATED = {"g": "G", "pg": "PG", "pg_13": "PG-13", "r": "R - 17+", "r+": "R+", "rx": "Rx"}
PAGE = ("id idMal title{romaji english} episodes status duration bannerImage nextAiringEpisode{episode airingAt} "
        "airingSchedule(perPage:50){nodes{episode airingAt}} streamingEpisodes{title thumbnail}")


def iso(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def anilist_pages(ids):
    out = {}
    for i in range(0, len(ids), 25):
        d = query("query($i:[Int]){Page(perPage:25){media(idMal_in:$i,type:ANIME){" + PAGE + "}}}", {"i": ids[i:i + 25]})
        for m in (d.get("Page") or {}).get("media") or []:
            if m.get("idMal"):
                out[m["idMal"]] = m
    return out


def _named(m, total, before):
    """{episode: (name, picture)} from AniList's "Episode 5 - The Title" list."""
    got = {}
    for s in m.get("streamingEpisodes") or []:
        g = re.match(r"^\s*Episode (\d+)(?:\s*[-–—:]\s*(.*))?$", s.get("title") or "", re.I)
        if g:
            pic = s.get("thumbnail") or ""
            got.setdefault(int(g.group(1)), ((g.group(2) or "").strip(), pic if pic.startswith("https://") else ""))
    if got and total and min(got) > total and min(got) > before > 0:     # numbered on from the season before
        got = {n - before: v for n, v in got.items()}
    return {n: v for n, v in got.items() if n >= 1 and (not total or n <= total)}


def episodes(groups, ani, lengths):
    """Every episode of these seasons, as Simkl would list them."""
    eps, whole = [], 0
    for g in groups:
        offset = 0
        for p in g["parts"]:
            i = p["mal"]
            m = ani.get(i) or {}
            nxt = m.get("nextAiringEpisode") or {}
            total = lengths.get(i) or m.get("episodes") or p.get("eps") or 0
            dates = {x["episode"]: x["airingAt"] for x in ((m.get("airingSchedule") or {}).get("nodes") or []) if x and x.get("episode") and x.get("airingAt")}
            if nxt.get("episode"):
                dates[nxt["episode"]] = nxt.get("airingAt")
            n = max([total] + ([] if total else list(dates)))
            names = _named(m, total or n, whole + offset)
            st = m.get("status") or ""
            for e in range(1, n + 1):
                if nxt.get("episode"):
                    out = e < nxt["episode"]
                elif st == "NOT_YET_RELEASED":
                    out = False
                elif st == "RELEASING":
                    out = e in dates and dates[e] <= time.time() if dates else True
                else:
                    out = True
                name, pic = names.get(e, ("", ""))
                eps.append({"type": "episode", "season": g["n"], "episode": offset + e, "title": name, "img": pic,
                            "aired": out, "airKnown": bool(out and (nxt.get("episode") or st == "FINISHED" or (dates.get(e) and dates[e] <= time.time()))),
                            "date": iso(dates[e]) if dates.get(e) else "", "mal": i, "malEp": e})
            offset += n
        whole += offset
    return eps


def show(node, ani, ids, title="", english=""):
    """The texts of one page, as Simkl would give them. node: MyAnimeList's details of the main entry."""
    m = ani.get(node["id"]) or {}
    alt = node.get("alternative_titles") or {}
    states = [(ani.get(i) or {}).get("status") for i in ids]
    now = node.get("status") or ""
    if "RELEASING" in states or now == "currently_airing":
        status = "airing"
    elif now == "not_yet_aired":
        status = "upcoming"
    else:
        status = "ended"
    pic = node.get("main_picture") or {}
    mins = round((node.get("average_episode_duration") or 0) / 60) or m.get("duration") or 0
    air = node.get("broadcast") or {}
    return {"title": title or node.get("title") or "", "en_title": english or alt.get("en") or "", "year": (node.get("start_season") or {}).get("year") or (node.get("start_date") or "")[:4],
            "genres": [g.get("name") for g in node.get("genres") or [] if g.get("name")], "studios": [s.get("name") for s in node.get("studios") or [] if s.get("name")],
            "runtime": mins, "ratings": {"mal": {"rating": node.get("mean")}} if node.get("mean") else {}, "rank": node.get("rank") or 0,
            "certification": RATED.get(node.get("rating") or "", ""), "status": status,
            "overview": re.sub(r"\s*\[Written by MAL Rewrite\]\s*$|\s*\(Source: [^)]*\)\s*$", "", node.get("synopsis") or "").strip(),
            "poster": pic.get("large") or pic.get("medium") or "", "fanart": m.get("bannerImage") or "",
            "airs": {"day": (air.get("day_of_the_week") or "").title(), "time": air.get("start_time") or ""} if status == "airing" else {},
            "ids": {"mal": node["id"]}}


def airing(ids):
    """For entries that are still coming out: {mal id: {"next": episode, "dates": {episode: when}}}, a few weeks
    back and two months ahead."""
    out, back = {}, {}
    ids = list(ids)
    for i in range(0, len(ids), 50):
        d = query("query($i:[Int]){Page(perPage:50){media(idMal_in:$i,type:ANIME){id idMal nextAiringEpisode{episode airingAt}}}}", {"i": ids[i:i + 50]})
        for m in (d.get("Page") or {}).get("media") or []:
            nxt = m.get("nextAiringEpisode") or {}
            out[m["idMal"]] = {"next": nxt.get("episode") or 0, "dates": {nxt["episode"]: nxt["airingAt"]} if nxt.get("episode") else {}}
            back[m["id"]] = m["idMal"]
    now = int(time.time())
    for page in range(1, 9):
        if not back:
            break
        d = query("query($i:[Int],$p:Int,$a:Int,$b:Int){Page(perPage:50,page:$p){pageInfo{hasNextPage} airingSchedules(mediaId_in:$i,airingAt_greater:$a,airingAt_lesser:$b,sort:TIME)"
                  "{mediaId episode airingAt}}}", {"i": list(back), "p": page, "a": now - 14 * 86400, "b": now + 60 * 86400})
        pg = d.get("Page") or {}
        for x in pg.get("airingSchedules") or []:
            if x.get("mediaId") in back:
                out[back[x["mediaId"]]]["dates"][x["episode"]] = x["airingAt"]
        if not (pg.get("pageInfo") or {}).get("hasNextPage"):
            break
    return out


def aired(e, air):
    """How many episodes of a list entry are out. Unknown counts as "what you've seen", never more."""
    if e["air"] == "finished_airing":
        return e["total"] or e["count"]
    if e["air"] == "not_yet_aired":
        return 0
    a = air.get(e["mal"])
    if a:
        past = [int(n) for n, t in a["dates"].items() if t <= time.time()]
        n = max([a["next"] - 1 if a["next"] else 0] + past)
        if n:
            return n
    return e["count"]


def list_entry(e, seen, air):
    """One entry of your list, as Simkl would give it."""
    out = aired(e, air)
    todo = next((n for n in range(1, out + 1) if n not in seen), 0)
    total = max(e["total"], out)
    began = e["count"] > 0 or e["status"] == "completed"
    last = max(seen) if seen else 0
    return {"kind": "anime", "title": e["title"], "year": e["year"] or None, "ids": {"simkl": -e["mal"], "mal": e["mal"]},
            "status": STATUS.get(e["status"], ""), "last": f"E{last}" if last and e["total"] != 1 else "", "count": len([n for n in seen if n <= total]),
            "next": f"E{todo}" if todo and e["total"] != 1 else "", "watched": [], "rating": e["score"] or None, "added": e["since"],
            "notAired": total - out, "poster": e["poster"], "lastAt": e["at"] if began else "", "total": total,
            "animeType": "movie" if e["type"] == "movie" else "", "runtime": e["mins"]}


def calendar(entries, air):
    """Simkl-calendar rows for what's on your list."""
    rows = []
    for i, a in air.items():
        e = entries.get(int(i))
        if not e:
            continue
        for n, t in a["dates"].items():
            rows.append({"ids": {"simkl_id": -e["mal"]}, "title": e["title"], "date": iso(t), "poster": e["poster"], "_anime": True,
                         "episode": {"episode": int(n)}, "url": f"https://myanimelist.net/anime/{e['mal']}"})
    return rows
