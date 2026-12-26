"""Official posters with no account or key needed.

TV shows come from TVmaze, anime from AniList, movies from the film's Wikipedia
article (then Apple's iTunes catalogue).
Each lookup only accepts an exact title match (with the year within one, when both are
known), so a wrong show's poster is never used. Returns an image URL or None.
A network failure raises, so the caller can try again later instead of giving up.
"""
import json
import os
import re
import threading
import time
import unicodedata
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


def _get(url, data=None, headers=None, expected_404=False):
    h = {"User-Agent": UA, "Accept": "application/json"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method="POST" if data else "GET")
    # A missing guessed Wikipedia page is an ordinary lookup result, not a network error.
    req.goodmpv_expected_404 = expected_404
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


# Wikipedia's specific article guesses can miss even if another poster provider works.
# Cache only HTTP 404, per normalized article (not per film/provider), with a finite
# lifetime so an article added later can be found. The condition also coalesces
# simultaneous requests for the same missing article from poster worker threads.
_WIKI_MISS_TTL = 7 * 86400
_WIKI_MISS_LIMIT = 8192
_wiki_cond = threading.Condition()
_wiki_misses = {}
_wiki_pending = set()
_wiki_cache_path = None


def configure_wiki_cache(folder):
    """Load this profile's negative article cache before poster workers start."""
    global _wiki_cache_path, _wiki_misses
    with _wiki_cond:
        _wiki_cache_path = os.path.join(folder, "wiki-summary-misses.json")
        try:
            with open(_wiki_cache_path, encoding="utf-8") as f:
                saved = json.load(f)
        except (OSError, ValueError):
            saved = {}
        now = time.time()
        misses = {k: v for k, v in saved.items() if _fresh_wiki_miss(v, now)} if isinstance(saved, dict) else {}
        _wiki_misses = dict(sorted(misses.items(), key=lambda kv: kv[1])[-_WIKI_MISS_LIMIT:])


def _fresh_wiki_miss(stamp, now):
    return isinstance(stamp, (int, float)) and 0 <= now - stamp < _WIKI_MISS_TTL


def _remember_wiki_miss(key):
    # Called under the condition lock; memory cache remains useful if disk is unavailable.
    now = time.time()
    _wiki_misses[key] = now
    if len(_wiki_misses) > _WIKI_MISS_LIMIT:
        for old in sorted(_wiki_misses, key=_wiki_misses.get)[:-_WIKI_MISS_LIMIT]:
            del _wiki_misses[old]
    if _wiki_cache_path:
        try:
            with open(_wiki_cache_path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(_wiki_misses, f)
            os.replace(_wiki_cache_path + ".tmp", _wiki_cache_path)
        except OSError:
            pass


def _wiki_article(title):
    # Wikipedia treats spaces and underscores alike. Retain the spelling and
    # punctuation of the article: different case-sensitive titles can exist.
    return re.sub(r"[\s_]+", "_", unicodedata.normalize("NFC", title)).strip("_")


def _wiki_summary(key):
    with _wiki_cond:
        while key in _wiki_pending:
            _wiki_cond.wait()
        stamp = _wiki_misses.get(key)
        if _fresh_wiki_miss(stamp, time.time()):
            return None
        _wiki_misses.pop(key, None)
        _wiki_pending.add(key)
    try:
        return _get("https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(key, safe=""),
                    expected_404=True)
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        e.close()
        with _wiki_cond:
            _remember_wiki_miss(key)
        return None
    finally:
        with _wiki_cond:
            _wiki_pending.discard(key)
            _wiki_cond.notify_all()


def can_lookup(kind, title, year=0):
    """Do not send episode placeholders from a filename (or an old library cache) to providers."""
    t = " ".join((title or "").replace("_", " ").split())
    if not t:
        return False
    # S1 (23) is a season/episode shorthand, not enough information to identify a film.
    # Older releases stripped its final parenthesis; accept both spellings here.
    return not (kind == "movie" and re.fullmatch(r"s\s*\d{1,2}\s*\(\s*\d{1,3}\s*\)?", t, re.I))


def wikipedia(title, year):
    """A film's Wikipedia article shows its official poster. Tries "Title (2021 film)",
    "Title (film)", then "Title", and only accepts a page described as a film."""
    if not can_lookup("movie", title, year):
        return None
    title = " ".join(title.replace("_", " ").split())
    tries = ([f"{title} ({year} film)"] if year else []) + [f"{title} (film)", title]
    for t in dict.fromkeys(_wiki_article(t) for t in tries):
        r = _wiki_summary(t)
        if r is None:
            continue
        desc = (r.get("description") or "").lower()
        img = (r.get("originalimage") or r.get("thumbnail") or {}).get("source")
        if img and r.get("type") == "standard" and "film" in desc and (not year or str(year) in desc or str(year) in t):
            return img
    return None


def exact_identity(value):
    """Validated immutable Simkl poster identity for a selected catalog result.

    Keep identifier and media kind (and known release year) separate from
    display titles: unrelated works can have the same title.
    """
    if not isinstance(value, dict) or value.get("kind") not in ("tv", "anime", "movies"):
        return None
    sid = value.get("id")
    if isinstance(sid, bool) or not isinstance(sid, (str, int)) or not re.fullmatch(r"[0-9]{1,10}", str(sid)):
        return None
    sid = int(sid)
    if not 0 < sid <= 2147483647:
        return None
    year = value.get("year")
    if isinstance(year, bool) or not isinstance(year, (int, str)) or not re.fullmatch(r"[0-9]{1,4}", str(year)):
        year = 0
    else:
        year = int(year)
    return value["kind"], sid, year


def poster_url(kind, title, year):
    """kind: 'tv', 'anime' or 'movie'."""
    if not can_lookup(kind, title, year):
        return None
    if kind == "movie":
        return wikipedia(title, year) or itunes(title, year) or anilist(title, year, movie=True)
    if kind == "anime":
        return anilist(title, year) or tvmaze(title, year)
    return tvmaze(title, year) or anilist(title, year)
