"""Conservative, metadata-only SubSource verification for Library Arabic badges.

Unlike the playback downloader this never chooses fuzzy titles or scores releases.
A green status requires a uniquely matching provider title and an Arabic listing
for the exact episode (or movie). A different release may be available; this does
not verify its timing/file compatibility. Absence is only asserted after an
authoritative complete list. No subtitle is downloaded.
"""
from __future__ import annotations

from collections import OrderedDict
import hashlib
import json
import ntpath
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

AVAILABLE = "available"
MISSING = "missing"
UNKNOWN = "unknown"
_LIMIT = 100
_MAX_TITLE_PAGES = 5
_MAX_SUBTITLE_PAGES = 10
_MAX_BODY = 4 * 1024 * 1024
_TITLE_TTL = 15 * 60
_TITLE_LIMIT = 128
_title_lock = threading.Lock()
_title_ids = OrderedDict()
_WRAPPERS = ("data", "results", "items", "movies", "subtitles", "subs", "found")
_ARABIC = {"ar", "ara", "arabic", "العربية", "العربي", "عربي"}
_MEDIA_EXT = {"mkv", "mp4", "avi", "mov", "webm", "m4v", "ts", "m2ts", "wmv", "flv", "mpg", "mpeg", "ogv"}
_SUB_EXT = {"srt", "ass", "ssa", "vtt", "sub", "sup", "idx", "smi", "zip"}


class _Uncertain(Exception):
    def __init__(self, reason=None):
        self.reason = reason


def _request(path, key, params):
    # Reuse the configured provider, but not _ss(): it masks HTTP 404 as empty.
    from .subtitles import SS_API, UA
    if path not in ("/movies/search", "/subtitles"):
        raise _Uncertain("schema")
    url = SS_API + path + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"X-API-Key": key, "User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as response:
        if getattr(response, "status", 200) != 200:
            raise _Uncertain("schema")
        data = response.read(_MAX_BODY + 1)
    if len(data) > _MAX_BODY:
        raise _Uncertain("schema")
    return json.loads(data)


def _fetch(request, path, key, params):
    try:
        return request(path, key, params)
    except urllib.error.HTTPError as e:
        code = e.code
        e.close()
        # A 404 could be an unknown title, stale ID, or API route: never a verified miss.
        raise _Uncertain("auth" if code in (401, 403) else "rate-limit" if code == 429
                         else "server" if code >= 500 else "not-reachable") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise _Uncertain("network") from None
    except (ValueError, TypeError):
        raise _Uncertain("schema") from None


def _pick(obj, *names):
    if isinstance(obj, dict):
        for name in names:
            if obj.get(name) not in (None, ""):
                return obj[name]
    return None


def _int(value):
    if isinstance(value, int) and not isinstance(value, bool):
        return value if value >= 0 else None
    if isinstance(value, str) and re.fullmatch(r"\d{1,9}", value.strip()):
        return int(value)
    return None


def _id(row, *keys):
    value = _pick(row, *keys)
    return str(value).strip() if (isinstance(value, (int, str)) and not isinstance(value, bool)) else ""


def _words(value):
    if not isinstance(value, str):
        return ""
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", value).casefold()))


def _title_type(value):
    kind = _words(value)
    if kind in ("movie", "film"):
        return "movie"
    if kind in ("series", "tv", "tv show", "tv series", "tvshow", "tvseries", "television series"):
        return "episode"
    return None


def _explicit_error(obj):
    return isinstance(obj, dict) and (
        obj.get("success") is False or bool(obj.get("error")) or
        (isinstance(obj.get("status"), str) and obj["status"].lower() in ("error", "failed", "failure")) or
        (_int(obj.get("statusCode")) is not None and _int(obj["statusCode"]) >= 400))


def _rows(payload):
    """A real list (possibly empty), retaining pagination rather than coercing bad shapes to []."""
    if isinstance(payload, list):
        return payload, None
    if not isinstance(payload, dict) or _explicit_error(payload):
        raise _Uncertain("schema")
    rows, nested_pg = None, None
    for k in _WRAPPERS:
        v = payload.get(k)
        if isinstance(v, (list, dict)):
            rows, nested_pg = _rows(v)
            break
    if rows is None:
        raise _Uncertain("schema")
    pg = payload.get("pagination", nested_pg)
    if pg is not None and not isinstance(pg, dict):
        raise _Uncertain("schema")
    if pg is None:
        # Some services expose totals/cursors alongside the array rather than inside pagination.
        pg = {k: payload[k] for k in ("pages", "totalPages", "page", "currentPage", "total", "totalCount",
                                      "hasMore", "hasNext", "nextPage", "next") if k in payload} or None
    return rows, pg


def _pages(request, path, key, base, cap):
    """Yield each validated page, and whether its end proves a complete result."""
    seen_signatures = set()
    total_count, expected_pages, expected_total = 0, None, None
    for page in range(1, cap + 1):
        # The existing title endpoint is queried without paging parameters initially.
        # If it reports additional pages, follow them explicitly within the cap.
        params = dict(base)
        if path == "/subtitles":
            params.update(page=page, limit=_LIMIT)
        elif page > 1:
            # Do not change the title endpoint's page size halfway through paging.
            params.update(page=page)
        payload = _fetch(request, path, key, params)
        # The real SubSource subtitle endpoint echoes the movieId and language filter.
        # Reject contradictory filters if present; never mark a different title green/red.
        if path == "/subtitles" and isinstance(payload, dict) and "filters" in payload:
            applied = payload["filters"]
            if not isinstance(applied, dict):
                raise _Uncertain("schema")
            if ("movieId" in applied and str(applied["movieId"]) != str(base["movieId"])) or (
                    "language" in applied and _words(applied["language"]) not in _ARABIC):
                raise _Uncertain("schema")
        rows, pg = _rows(payload)
        if any(not isinstance(x, dict) for x in rows):
            raise _Uncertain("schema")
        if len(rows) > 2000:
            raise _Uncertain("schema")
        total_count += len(rows)
        signature = json.dumps(rows, sort_keys=True, ensure_ascii=False)
        if signature in seen_signatures:
            raise _Uncertain()  # ignored page parameter, unstable pagination, or duplicate response
        seen_signatures.add(signature)
        if pg is None:
            # A successful first-page empty list is unambiguous. The historical title
            # search returns a single list; without pagination, identity must still be
            # unique and exact. Nonempty subtitle results without page information
            # can prove a positive match, but not absence.
            complete = page == 1 and (not rows or path == "/movies/search")
            yield rows, complete
            return
        declared_page = _pick(pg, "page", "currentPage")
        if declared_page is not None and _int(declared_page) != page:
            raise _Uncertain()
        pages_value = _pick(pg, "pages", "totalPages")
        total_value = _pick(pg, "total", "totalCount", "totalItems")
        pages = _int(pages_value)
        total = _int(total_value)
        if (pages_value is not None and pages is None) or (total_value is not None and total is None):
            raise _Uncertain("schema")
        if pages == 0:
            if rows or page != 1:
                raise _Uncertain()
            pages = 1
        if pages is not None:
            if pages < page or (expected_pages is not None and pages != expected_pages):
                raise _Uncertain()
            expected_pages = pages
        elif expected_pages is not None:
            raise _Uncertain()
        if total is not None:
            if total < total_count or (expected_total is not None and total != expected_total):
                raise _Uncertain()
            expected_total = total
        elif expected_total is not None:
            raise _Uncertain()
        more = bool(pg.get("hasMore") or pg.get("hasNext") or pg.get("nextPage") or pg.get("next"))
        if pages is not None:
            complete = page == pages and not more and (total is None or total == total_count)
            if page < pages and not rows:
                raise _Uncertain()
        else:
            has_end = total is not None and total == total_count
            explicit_end = any(pg.get(k) is False for k in ("hasMore", "hasNext"))
            complete = not more and (has_end or explicit_end or (not rows and page == 1))
        yield rows, complete
        if complete:
            return
        if (pages is not None and page >= pages) or (pages is None and not more and total is None):
            return


_ORDINALS = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth")


def _show_title(value, season):
    title = _words(value)
    if season is None:
        return title
    suffixes = [f" season {season}", f" season {season:02d}", f" s{season:02d}", f" s{season}"]
    if 1 <= season <= len(_ORDINALS):
        suffixes.append(f" {_ORDINALS[season - 1]} season")
    return next((title[:-len(suffix)] for suffix in suffixes if title.endswith(suffix)), title)


def _movie_id(request, key, info):
    want_title = _words(info.get("title"))
    want_kind = info.get("kind")
    year = _int(info.get("year")) or 0
    season = _int(info.get("season"))
    q = {"q": info["title"], "searchType": "text", "type": "series" if want_kind == "episode" else "movie"}
    if want_kind == "episode":
        q["season"] = season
    elif year:
        q["year"] = year
    matches = set()
    ambiguous, complete = False, False
    for rows, complete in _pages(request, "/movies/search", key, q, _MAX_TITLE_PAGES):
        for m in rows:
            raw_title = _pick(m, "title", "name", "fullName")
            provider_season = _int(_pick(m, "season", "seasonNumber"))
            titles = [raw_title, m.get("alternateTitle")]
            normalized = {_words(t) for t in titles if isinstance(t, str) and t.strip()}
            if want_kind == "episode" and provider_season == season:
                normalized.update(_show_title(t, season) for t in titles if isinstance(t, str) and t.strip())
            if not normalized or not any(normalized):
                ambiguous = True
                continue
            if want_title not in normalized:
                continue
            kind = _title_type(_pick(m, "type", "movieType", "kind"))
            if kind is not None and kind != want_kind:
                continue
            found_year = _int(_pick(m, "releaseYear", "year"))
            if year and found_year is not None and year != found_year:
                continue
            found_season = provider_season
            if want_kind == "episode" and found_season is not None and found_season != season:
                continue
            mid = _id(m, "movieId", "id", "_id", "linkName")
            if not mid or kind is None or (year and found_year is None) or (
                    want_kind == "episode" and found_season is None):
                ambiguous = True
                continue
            matches.add(mid)
    if ambiguous or not complete or len(matches) != 1:
        raise _Uncertain()
    return next(iter(matches))


def _memo_movie_id(request, key, info):
    """A brief exact-title/season ID memo only; never cache per-episode subtitle evidence here."""
    cache_key = (hashlib.sha256(key.encode("utf-8")).digest(), _words(info["title"]), info["kind"],
                 _int(info.get("year")) or 0,
                 _int(info.get("season")) if info["kind"] == "episode" else None)
    with _title_lock:
        cached = _title_ids.pop(cache_key, None)
        if cached is not None and cached[0] > time.monotonic():
            _title_ids[cache_key] = cached
            return cached[1]
    mid = _movie_id(request, key, info)   # exceptions / ambiguity never enter this memo
    with _title_lock:
        _title_ids[cache_key] = (time.monotonic() + _TITLE_TTL, mid)
        while len(_title_ids) > _TITLE_LIMIT:
            _title_ids.popitem(last=False)
    return mid


# Preserve word boundaries; don't equate e.g. part 1 with part 10.
_PAIR = re.compile(
    r"(?<!\w)(?:s(?:eason)?[ ._-]*(\d{1,2})[ ._-]*e(?:p(?:isode)?)?[ ._-]*(\d{1,3})(?!\d)"
    r"|(\d{1,2})x(\d{1,3})(?!\d)"
    r"|s(?:eason)?[ ._-]*(\d{1,2})[ ._-]*\([ ._-]*(\d{1,3})[ ._-]*\))", re.I)
_BARE = re.compile(r"(?<!\w)(?:e|ep|episode)[ ._-]*(\d{1,3})(?!\d)", re.I)
_SEASON = re.compile(r"(?<!\w)s(?:eason)?[ ._-]*(\d{1,2})(?!\d)", re.I)
_CONT = re.compile(r"^(?:[ ._-]*e(?:p(?:isode)?)?[ ._-]*\d{1,3}(?!\d)|"
                   r"\s*(?:[-–~+&/,]|\bto\b)\s*(?:e(?:p(?:isode)?)?[ ._-]*)?\d{1,3}(?![\dpP]))", re.I)
_PACK = re.compile(r"(?<!\w)(?:complete|season[ ._-]*pack|full[ ._-]*(?:season|series)|all[ ._-]*episodes|batch)(?!\w)", re.I)


def _episode_evidence(name, season):
    """Return an explicit (season, episode), or None for absent/ambiguous/pack evidence."""
    if not isinstance(name, str):
        return None
    # underscores are legitimate separators in filenames, not word characters here
    text = name.replace("_", " ")
    if _PACK.search(text):
        return None
    pairs = list(_PAIR.finditer(text))
    if len(pairs) > 1:
        return None
    if pairs:
        m = pairs[0]
        nums = [int(x) for x in m.groups() if x is not None]
        # A second bare marker outside the pair or a trailing range invalidates it.
        if _CONT.search(text[m.end():]) or _BARE.search(text[:m.start()] + " " + text[m.end():]):
            return None
        return tuple(nums)
    bare = list(_BARE.finditer(text))
    seasons = list(_SEASON.finditer(text))
    if len(bare) != 1 or len(seasons) > 1 or _CONT.search(text[bare[0].end():]):
        return None
    return (int(seasons[0].group(1)) if seasons else season, int(bare[0].group(1)))


def _release(value):
    if not isinstance(value, str):
        return ""
    stem = ntpath.basename(value.strip())
    base, dot, suffix = stem.rpartition(".")
    suffix = suffix.casefold()
    if dot and suffix in (_MEDIA_EXT | _SUB_EXT):
        stem = base
        if suffix in _SUB_EXT:
            stem = re.sub(r"\.(?:ar|ara|arabic)$", "", stem, flags=re.I)
    return _words(stem)


def _language(row):
    lang = _pick(row, "language", "lang", "languageCode", "languageName")
    if isinstance(lang, dict):
        lang = _pick(lang, "code", "name", "slug")
    t = _words(lang)
    if not t:
        return None
    return t in _ARABIC or bool(re.fullmatch(r"ar [a-z]{2}", t))


def _names(row):
    raw = _pick(row, "releaseInfo", "release_info", "releaseName", "fileName", "name")
    if isinstance(raw, str) and raw.strip():
        return [raw]
    if isinstance(raw, list) and raw and all(isinstance(x, str) and x.strip() for x in raw):
        return raw
    return None


def _subtitle_matches(row, info, movie_id):
    """Tri-state metadata evidence for this episode/title, independent of release compatibility."""
    lang = _language(row)
    if lang is not True:
        # Wrong language on an Arabic-filtered query is uncertain provider behavior.
        return UNKNOWN
    if not _id(row, "subtitleId", "id", "_id"):
        return UNKNOWN
    if "movieId" in row and str(row["movieId"]) != str(movie_id):
        return UNKNOWN
    if any(str(row.get(k, "")).casefold() in ("true", "1") for k in
           ("foreignParts", "foreignPartsOnly", "foreignOnly", "forced")):
        return UNKNOWN
    if info["kind"] == "movie":
        # The unique movie's year and identity have already matched.
        return AVAILABLE
    names = _names(row)
    if not names:
        return UNKNOWN
    want = (_int(info["season"]), _int(info["episode"]))
    ambiguous = False
    for n in names:
        ep = _episode_evidence(n, want[0])
        if ep is None:
            ambiguous = True
        elif ep == want:
            # This is availability, not a promise of sync with the viewer's release.
            return AVAILABLE
    return UNKNOWN if ambiguous else MISSING  # all Arabic listings on this row are explicit other episodes


def check_arabic(key, info, release_name, *, request=None, on_unavailable=None):
    """Check Arabic release availability using existing SubSource metadata endpoints.

    The supplied info is {kind: movie|episode, title, year, season?, episode?}.
    release_name may be empty for a remote-only My List target; when a local release
    explicitly identifies the wrong episode, the mismatch stays unknown.
    request(path, key, params) is injectable for strictly offline tests.
    on_unavailable(reason) optionally receives a safe provider failure category:
    auth, rate-limit, network, server, schema or not-reachable. An HTTP failure,
    including 404, is not a verified missing subtitle; item-level HTTP failures
    can be retried without globally pausing the provider. Benign ambiguity does not
    invoke this callback.
    """
    if not isinstance(key, str) or not key.strip() or not isinstance(info, dict):
        return UNKNOWN
    title, kind = _words(info.get("title")), info.get("kind")
    if kind not in ("movie", "episode") or not title:
        return UNKNOWN
    if kind == "movie" and not _int(info.get("year")):
        # A title alone cannot rule out a remake of the movie, especially for remote-only rows.
        return UNKNOWN
    if kind == "episode":
        season, ep = _int(info.get("season")), _int(info.get("episode"))
        if season is None or ep is None or ep == 0:
            return UNKNOWN
        # A remote My List row may have no local file/release. A local filename that
        # explicitly contradicts its parsed target must not silently confirm another episode.
        local_ep = _episode_evidence(release_name, season)
        if local_ep is not None and local_ep != (season, ep):
            return UNKNOWN
    production = request is None
    request = request or _request
    try:
        mid = _memo_movie_id(request, key, info) if production else _movie_id(request, key, info)
        ambiguous, complete = False, False
        for rows, complete in _pages(request, "/subtitles", key, {"movieId": mid, "language": "arabic"}, _MAX_SUBTITLE_PAGES):
            for row in rows:
                state = _subtitle_matches(row, info, mid)
                if state == AVAILABLE:
                    return AVAILABLE
                ambiguous |= state == UNKNOWN
        return MISSING if complete and not ambiguous else UNKNOWN
    except _Uncertain as e:
        if e.reason and on_unavailable:
            on_unavailable(e.reason)
        return UNKNOWN
    except Exception:
        # Unexpected response shape or injected request failure must never turn green/red.
        if on_unavailable:
            on_unavailable("schema")
        return UNKNOWN
