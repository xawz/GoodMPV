"""Pure display-only media descriptions for the Watch Together member list.

Never opens files, queries providers, or changes Syncplay's wire file identity.
A comparable title is only an estimate for displaying position differences;
the coordinated start and playback controls retain their separate strict rules.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import ntpath
import re
import unicodedata

from . import library

_MAX_NAME = 512
_MAX_RAW = 4096
_KNOWN_YEAR = (1930, 2030)
_URL = re.compile(r"^(?:[a-z][a-z0-9+.-]*://|(?:https?|ftp|rtsp|smb|file|data|magnet):)", re.I)
_VIDEO_FRAGMENT = re.compile("(?:" + "|".join(re.escape(ext) for ext in sorted(library.VIDEO_EXT)) + ")#", re.I)
_OPAQUE = re.compile(r"^[a-f0-9]{20,128}$", re.I)
_PRIVATE = {"private", "private file", "hidden", "hidden file", "hashed", "hashed file",
            "unknown", "unknown file", "unknown media", "filename hidden"}
_GENERIC = {"video", "movie", "episode", "file", "unknown", "untitled", "download",
            "private", "hidden", "none", "the", "a", "an"}
_BOUND = r"(?:^|[ ._\-\[(+])"
_END = r"(?=$|[ ._\-\])(+])"
# Explicit season markers are distinct from absolute anime/episode numbers.
# Extend the Library's usual S/E and x patterns to four-digit episodes and
# descriptive "Season 4 Episode 1" without inventing a season from a basename.
_EXPLICIT = (
    re.compile(_BOUND + r"s(\d{1,2})[ ._-]?e(\d{1,4})(?:[-e]+(\d{1,4}))?" + _END, re.I),
    re.compile(_BOUND + r"(\d{1,2})x(\d{2,4})" + _END, re.I),
    re.compile(_BOUND + r"s(\d{1,2})[ ._-]*\((\d{1,4})\)" + _END, re.I),
    re.compile(_BOUND + r"season[ ._-]*(\d{1,2})[ ._-]+(?:episode|ep|e)[ ._-]*(\d{1,4})" + _END, re.I),
)
_BARE = re.compile(_BOUND + r"(?:episode|ep|e|#)[ ._]?(\d{1,4})(?:v\d+)?" + _END, re.I)
# For anime-style "... - 05", require a release group, revision, or technical
# suffix before treating it as an absolute episode rather than a film number.
_ANIME = re.compile(r"\s[-\u2013\u2014]\s(?:e|ep|episode)?[ ._]?(\d{1,4})(?:v\d+)?(?=$|[\s.\[(])", re.I)
_SEASON_ONLY = re.compile(_BOUND + r"(?:season[ ._-]*|s)(\d{1,2})" + _END, re.I)
_EXTRA_RANGE = re.compile(r"^\s*[-\u2013\u2014+&]\s*(?:e(?:p(?:isode)?)?[ ._-]*)?(\d{1,4})(?:v\d+)?"
                          r"(?=$|[ ._\-\[(\])])", re.I)
_TRAILING_YEAR = re.compile(r"[ ._(\[]((?:19|20)\d{2})[)\]]?\s*$")
_RELEASE = re.compile(r"\b(?:2160p|1080p|720p|576p|480p|4k|uhd|blu[ ._-]?ray|bd(?:rip|remux)?|"
                      r"brrip|web[ ._-]?(?:dl|rip)?|hdtv|remux|hdr10\+?|hdr|dv|dovi|"
                      r"[xh][ ._-]?26[45]|hevc|avc|aac|flac|ac3|eac3|ddp|dts|"
                      r"truehd|atmos|10[ ._-]?bit|8[ ._-]?bit|proper|repack|"
                      r"nf|amzn|dsnp|atvp|multi[ ._-]?subs?|dual[ ._-]?audio)\b", re.I)
# Explicit timeline/cut tags are deliberately more conservative than the
# Library's general "edition" display list; do not let episode title "Ultimate"
# mean a different cut. Presence/absence also matters for comparisons.
_CUTS = (
    ("director", r"\bdirector['\u2019]?s[ ._-]+cut\b"),
    ("extended", r"\bextended(?:[ ._-]+(?:cut|edition|version))?\b"),
    ("theatrical", r"\btheatrical(?:[ ._-]+(?:cut|edition|version))?\b"),
    ("unrated", r"\bunrated\b"),
    ("final", r"\bfinal[ ._-]+cut\b"),
    ("uncut", r"\buncut\b"),
    ("uncensored", r"\buncensored\b"),
    ("censored", r"\bcensored\b"),
    ("imax", r"\bimax\b"),
    ("remastered", r"\bremaster(?:ed)?\b"),
    ("criterion", r"\bcriterion\b"),
    ("special", r"\bspecial[ ._-]+edition\b"),
    ("international", r"\binternational[ ._-]+cut\b"),
    ("alternate", r"\balternate[ ._-]+(?:cut|version)\b"),
)
_CUT_REGEX = tuple((kind, re.compile(rx, re.I)) for kind, rx in _CUTS)


@dataclass(frozen=True)
class DisplayMedia:
    basename: str = ""
    label: str = ""
    kind: str = "unknown"
    title: str = ""
    title_key: str = ""
    year: int = 0
    season: int | None = None
    episode: int | None = None
    numbering: str = ""
    editions: tuple[str, ...] = ()
    reliable: bool = False


def _year(value):
    try:
        n = int(value)
    except (TypeError, ValueError, OverflowError):
        return 0
    return n if _KNOWN_YEAR[0] <= n <= _KNOWN_YEAR[1] else 0


def _safe_leaf(value):
    if not isinstance(value, str) or not value.strip():
        return "", False, ""
    value = value.strip()
    # A remote URL can contain userinfo, signed query strings or credentials.
    # Never render any part of it or try to resolve it as a local file.
    if (_URL.match(value) or "?" in value or re.search(r"#[^\s#]*=", value)
            or _VIDEO_FRAGMENT.search(value)):
        return "", False, "Online media"
    if len(value) > _MAX_RAW:
        return "", False, "Unknown media"
    try:
        leaf = ntpath.basename(value)
    except (ValueError, TypeError):
        return "", False, "Unknown media"
    if not leaf:
        return "", False, "Unknown media"
    # Remove nonprinting controls (including bidi override characters) from
    # display and refuse comparison if there was hidden or truncated material.
    clean = " ".join("".join(c if c.isprintable() else " " for c in leaf).split())
    trusted = bool(clean and all(c.isprintable() for c in leaf) and len(clean) <= _MAX_NAME)
    clean = clean[:_MAX_NAME]
    if not clean:
        return "", False, "Unknown media"
    return clean, trusted, ""


def _stem(leaf):
    base, ext = ntpath.splitext(leaf)
    return base if ext.casefold() in library.VIDEO_EXT else leaf


def _key(title):
    # Unicode-preserving normalized words, NOT Library's lossy ASCII key.
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", title).casefold()))


def _clean_title(raw):
    # A title prefix preceding an explicit code/year is stronger than a
    # generic release-stripper. Remove bracketed technical tags only, not
    # meaningful words like "Web" inside an actual title.
    def bracket(m):
        inner = m.group(1)
        return " " if _RELEASE.search(inner) or _OPAQUE.fullmatch(inner.strip()) else m.group(0)
    cooked = re.sub(r"\[([^\]]+)\]", bracket, raw)
    cooked = re.sub(r"[._]+", " ", cooked)
    cooked = re.sub(r"\s+", " ", cooked).strip(" -_[]()")
    return library._title_case(cooked)


def _extract_title_year(prefix):
    prefix = prefix.strip(" ._-")
    m = _TRAILING_YEAR.search(prefix)
    if m and _year(m.group(1)) and _key(_clean_title(prefix[:m.start()])):
        return _clean_title(prefix[:m.start()]), _year(m.group(1))
    return _clean_title(prefix), 0


def _editions(tail):
    return tuple(sorted(kind for kind, rx in _CUT_REGEX if rx.search(tail)))


def _format_code(season, ep):
    return f"S{season:02d}E{ep:02d}"


def _episode_label(title, code):
    return " ".join(t for t in (title, code) if t)


def _reliable_title(title):
    key = _key(title)
    return bool(key and key not in _GENERIC)


def _absolute_matches(base, grouped):
    # Deduplicate overlapping " - E05" and "E05" patterns by numeric span.
    cases = {m.span(1): m for m in _BARE.finditer(base)}
    for m in _ANIME.finditer(base):
        suffix = base[m.end():]
        # A release year following a dash number is usually a film title/part.
        if re.search(r"(?:^|[ (])(?:19|20)\d{2}(?=$|[ )])", suffix):
            continue
        if grouped or _RELEASE.search(suffix) or re.search(r"\d+v\d+$", m.group(0), re.I):
            cases.setdefault(m.span(1), m)
    return sorted(cases.values(), key=lambda m: m.start(1))


def _movie_year(stem):
    # A year-like title word isn't alone proof of a release year. Require
    # actual title text before it, and a trailing release suffix or end.
    hits = [m for m in library.YEAR.finditer(stem)
            if _year(m.group(1)) and m.start() > 0 and _key(_clean_title(stem[:m.start()]))]
    for m in reversed(hits):
        tail = stem[m.end():]
        visible_tail = tail.strip(" ._-)[]")
        if (not visible_tail or _RELEASE.search(tail) or _editions(tail)
                or re.fullmatch(r"[)\]]?[ ._]*-[\w.-]{1,40}", tail)):
            return m, _year(m.group(1))
    return None, 0


def _private_or_hash(normalized):
    stem = _stem(normalized).strip(" [](){}<>*_-").casefold()
    # Stock Syncplay uses "**Hidden filename**" or a bare 12-hex digest.
    return (stem in _PRIVATE or stem == "hidden filename" or bool(_OPAQUE.fullmatch(stem))
            or bool(re.fullmatch(r"[0-9a-f]{12}", normalized.strip(), re.I)))


@lru_cache(maxsize=256)
def _describe_leaf(leaf, trusted):
    normalized = unicodedata.normalize("NFKC", leaf)
    if len(normalized) > _MAX_NAME:
        return DisplayMedia(leaf, "Unknown media")
    stem = _stem(normalized)
    if _private_or_hash(normalized):
        return DisplayMedia("", "Private/unknown media")

    group = library.GROUP.match(stem)
    base = stem[group.end():] if group else stem
    if not base.strip():
        base = stem
    explicit = sorted((m for rx in _EXPLICIT for m in rx.finditer(base)), key=lambda m: m.start())
    if explicit:
        first = explicit[0]
        title, year = _extract_title_year(base[:first.start()])
        season, episode = int(first.group(1)), int(first.group(2))
        code = _format_code(season, episode)
        tail = base[first.end():]
        end = first.group(3) if first.re.groups >= 3 else None
        extra = _EXTRA_RANGE.match(tail)
        if end or extra:
            last = int(end or extra.group(1))
            code += f"\u2013E{last:02d}"
        for m in explicit[1:]:
            other = _format_code(int(m.group(1)), int(m.group(2)))
            if other not in code:
                code += " + " + other
        repeated = any(m.start(1) >= first.end() for m in _BARE.finditer(base))
        reliable = (trusted and _reliable_title(title) and 0 <= season <= 99 and episode > 0
                    and len(explicit) == 1 and not end and extra is None and not repeated)
        return DisplayMedia(leaf, _episode_label(title, code), "episode", title, _key(title),
                            year, season, episode, "season", _editions(tail), reliable)

    absolute = _absolute_matches(base, bool(group))
    if absolute:
        first = absolute[0]
        title, year = _extract_title_year(base[:first.start()])
        ep = int(first.group(1))
        tail = base[first.end():]
        code = f"Episode {ep:02d}"
        extra = _EXTRA_RANGE.match(tail)
        if extra is not None:
            code += f"\u2013{int(extra.group(1)):02d}"
        for m in absolute[1:]:
            other = f"Episode {int(m.group(1)):02d}"
            if other not in code:
                code += " + " + other
        reliable = (trusted and _reliable_title(title) and ep > 0 and len(absolute) == 1
                    and extra is None and not _SEASON_ONLY.search(base))
        return DisplayMedia(leaf, _episode_label(title, code), "episode", title, _key(title),
                            year, None, ep, "absolute", _editions(tail), reliable)

    season_only = _SEASON_ONLY.search(base)
    if season_only:
        title, year = _extract_title_year(base[:season_only.start()])
        label = _episode_label(title, f"Season {int(season_only.group(1)):02d}")
        return DisplayMedia(leaf, label or leaf, title=title, title_key=_key(title), year=year)

    m, year = _movie_year(base)
    if m:
        title = _clean_title(base[:m.start()])
        # Do not merge two different film cuts just because the parsed base
        # name/year coincides. Identity includes explicit variant tags.
        tail = base[m.end():]
        label = f"{title} ({year})" if title else leaf
        return DisplayMedia(leaf, label, "movie", title, _key(title), year,
                            editions=_editions(tail), reliable=bool(trusted and _reliable_title(title)))

    # Existing Library parser is string-only with a basename and empty root.
    # Give it a known extension for raw extensionless protocol values, so a
    # trailing dotted title token is not accidentally removed. This is only
    # a clean display fallback, never evidence of a comparable unknown film.
    info = library.parse(leaf if ntpath.splitext(leaf)[1].casefold() in library.VIDEO_EXT else leaf + ".mkv")
    label = info.get("title") or _clean_title(base) or leaf
    maybe_year = _year(info.get("year"))
    if maybe_year and info.get("kind") == "movie" and str(maybe_year) not in label:
        label = f"{label} ({maybe_year})"
    return DisplayMedia(leaf, label, title=label, title_key=_key(label), year=maybe_year)


def filename_for_info(value, *, advertised: bool) -> str:
    """Exact displayable basename for the info popup, or empty when unavailable.

    Kept separate from the human-readable title: never collapse whitespace,
    strip release tags, truncate a name, or show part of a network address.
    A peer's privacy placeholder/hash is not its original filename.
    """
    if not isinstance(value, str) or not value or len(value) > _MAX_RAW:
        return ""
    # Support ordinary and extended Windows filesystem paths. Other schemes
    # (including mpv pseudo-protocols) can carry tokens, not actual filenames.
    if value.startswith("\\\\?\\"):
        value = value[4:]
    if re.match(r"^[a-z][a-z0-9+.-]+:", value.lstrip(), re.I):
        return ""
    _, trusted, _ = _safe_leaf(value)
    leaf = ntpath.basename(value)
    if (not trusted or not leaf.isprintable() or len(leaf) > _MAX_NAME
            or leaf.strip() in {"", ".", ".."}):
        return ""
    if advertised and _private_or_hash(unicodedata.normalize("NFKC", leaf)):
        return ""
    return leaf


def describe_media(filename) -> DisplayMedia:
    leaf, trusted, fallback = _safe_leaf(filename)
    if fallback:
        return DisplayMedia("", fallback)
    if not leaf:
        return DisplayMedia()
    return _describe_leaf(leaf, trusted)


def same_media(left: DisplayMedia, right: DisplayMedia) -> bool:
    """Probable same title/episode for display comparisons only.

    The caller additionally verifies both advertised durations; this cannot
    certify that two releases have identical frame timing. No core playback
    operation may rely on this estimate.
    """
    if not (isinstance(left, DisplayMedia) and isinstance(right, DisplayMedia)
            and left.reliable and right.reliable and left.kind == right.kind
            and left.title_key and left.title_key == right.title_key
            and left.editions == right.editions):
        return False
    if left.year and right.year and left.year != right.year:
        return False
    if left.kind == "movie":
        return bool(left.year and right.year and left.year == right.year)
    return (left.kind == "episode" and left.numbering == right.numbering
            and left.season == right.season and left.episode == right.episode
            and left.episode is not None and left.episode > 0)