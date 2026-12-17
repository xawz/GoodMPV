"""Official posters with no account or key needed.

TV shows come from TVmaze, anime from AniList, movies from the film's Wikipedia
article (then Apple's iTunes catalogue).
Each lookup only accepts an exact title match (with the year within one, when both are
known), so a wrong show's poster is never used. Returns an image URL or None.
A network failure raises, so the caller can try again later instead of giving up.
"""
import json
import re
import urllib.error
import urllib.parse
import urllib.request

UA = "GoodMPV/1.0 (desktop media player; posters)"


def _norm(t):
    return re.sub(r"[^a-z0-9]+", "", (t or "").lower().replace("&", "and"))


def _year_ok(want, got):
    try:
        return not want or not got or abs(int(want) - int(str(got)[:4])) <= 1
    except ValueError:
        return True


def _get(url, data=None, headers=None):
    h = {"User-Agent": UA, "Accept": "application/json"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method="POST" if data else "GET")
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())


def tvmaze(title, year):
    rs = _get("https://api.tvmaze.com/search/shows?" + urllib.parse.urlencode({"q": title}))
    for r in rs or []:
        s = r.get("show") or {}
        img = (s.get("image") or {}).get("original") or (s.get("image") or {}).get("medium")
        if img and _norm(s.get("name")) == _norm(title) and _year_ok(year, s.get("premiered")):
            return img
    return None


_ANILIST = """query ($s: String, $f: [MediaFormat]) { Page(perPage: 15) {
  media(search: $s, type: ANIME, format_in: $f) {
    title { romaji english native } synonyms startDate { year } coverImage { extraLarge large } } } }"""


def anilist(title, year, movie=False):
    formats = ["MOVIE"] if movie else ["TV", "TV_SHORT", "ONA", "OVA", "SPECIAL"]
    body = json.dumps({"query": _ANILIST, "variables": {"s": title, "f": formats}}).encode()
    res = _get("https://graphql.anilist.co", body, {"Content-Type": "application/json"})
    want = _norm(title)
    for m in ((res or {}).get("data") or {}).get("Page", {}).get("media") or []:
        names = list((m.get("title") or {}).values()) + (m.get("synonyms") or [])
        img = (m.get("coverImage") or {}).get("extraLarge") or (m.get("coverImage") or {}).get("large")
        if img and want in {_norm(n) for n in names if n} and _year_ok(year, (m.get("startDate") or {}).get("year")):
            return img
    return None


def itunes(title, year):
    q = urllib.parse.urlencode({"term": title, "media": "movie", "entity": "movie", "limit": 25})
    res = _get("https://itunes.apple.com/search?" + q)
    for r in (res or {}).get("results") or []:
        art = r.get("artworkUrl100") or ""
        if art and _norm(r.get("trackName")) == _norm(title) and _year_ok(year, r.get("releaseDate")):
            return re.sub(r"/\d+x\d+bb\.(jpg|png)$", "/600x900bb.jpg", art)
    return None


def wikipedia(title, year):
    """A film's Wikipedia article shows its official poster. Tries "Title (2021 film)",
    "Title (film)", then "Title", and only accepts a page described as a film."""
    tries = ([f"{title} ({year} film)"] if year else []) + [f"{title} (film)", title]
    for t in tries:
        try:
            r = _get("https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(t.replace(" ", "_")))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                continue
            raise
        desc = (r.get("description") or "").lower()
        img = (r.get("originalimage") or r.get("thumbnail") or {}).get("source")
        if img and r.get("type") == "standard" and "film" in desc and (not year or str(year) in desc or str(year) in t):
            return img
    return None


def poster_url(kind, title, year):
    """kind: 'tv', 'anime' or 'movie'."""
    if kind == "movie":
        return wikipedia(title, year) or itunes(title, year) or anilist(title, year, movie=True)
    if kind == "anime":
        return anilist(title, year) or tvmaze(title, year)
    return tvmaze(title, year) or anilist(title, year)
