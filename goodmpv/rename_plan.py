"""Pure episode-placeholder rename planner; performs no filesystem access.

The caller owns group selection and passes an immediate directory snapshot.
The transaction layer must independently revalidate source identity, allowed
directory and destination absence before making any change.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import os
import re
import unicodedata


# Match Library's video and subtitle extension sets without importing its Qt/UI.
_VIDEO = frozenset(".mkv .mp4 .avi .mov .webm .m4v .ts .m2ts .wmv .flv .mpg .mpeg .ogv".split())
_SUB = frozenset(".srt .ass .ssa .vtt .sub .idx .sup".split())
_PLACEHOLDER = re.compile(r"(?:[sS]([0-9]{1,2})|[0-9]{1,3}) *\( *([0-9]+) *\)")
_SEASON_EPISODE = re.compile(r"s([0-9]{1,2})[ _-]?e([0-9]{1,3})", re.I | re.ASCII)
_BARE_NUMBER = re.compile(r"[0-9]+")
_PAREN_NUMBER = re.compile(r"\( *([0-9]+) *\)")
_PREFIX_NUMBER = re.compile(
    r"(episode|ep|[a-z]) *(?:[-_] *)?(?:\( *([0-9]+) *\)|([0-9]+))", re.I | re.ASCII)
# If the chosen title already contains an explicit episode marker, Library's
# filename parser may read that earlier marker instead of the appended code.
_TITLE_EPISODE = re.compile(
    r"(?:^|[ ._\-\[(])(?:s[0-9]{1,2}[ ._-]?e[0-9]{1,3}|[0-9]{1,2}x[0-9]{2,3})(?=$|[ ._\-\])])",
    re.I)
_EXISTING_EPISODE = (
    re.compile(r"(?:^|[ ._\-\[(])s([0-9]{1,2})[ ._-]?e([0-9]{1,3})(?:[-e]+([0-9]{1,3}))?(?=$|[ ._\-\])])", re.I),
    re.compile(r"(?:^|[ ._\-\[(])([0-9]{1,2})x([0-9]{2,3})(?=$|[ ._\-\])])", re.I),
)
_DEVICES = re.compile(r"(?i)^(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[1-9\u00b9\u00b2\u00b3])$")
_INVALID = frozenset('<>:"/\\|?*')
_LANGUAGES = frozenset("""
aa ab ae af ak am an ar as av ay az ba be bg bh bi bm bn bo br bs ca ce ch co cr cs cu cv cy
da de dv dz ee el en eo es et eu fa ff fi fj fo fr fy ga gd gl gn gu gv ha he hi ho hr ht hu hy
hz ia id ie ig ii ik io is it iu ja jv ka kg ki kj kk kl km kn ko kr ks ku kv kw ky la lb lg
li ln lo lt lu lv mg mh mi mk ml mn mr ms mt my na nb nd ne ng nl nn no nr nv ny oc oj om or
os pa pi pl ps pt qu rm rn ro ru rw sa sc sd se sg si sk sl sm sn so sq sr ss st su sv sw ta
te tg th ti tk tl tn to tr ts tt tw ty ug uk ur uz ve vi vo wa wo xh yi yo za zh zu
ara eng jpn spa fre fra ger deu ita por rus kor chi zho hin tur pol dut nld swe nor nob nno dan
fin heb tha ind vie und cze ces hun gre ell rum ron ukr bul hrv may msa fil per fas ice isl
amh ben bos cat est lav lit mkd mon nep pan pus slk slo slv sqi alb srp tam tel urd aze eus baq
bel hye arm kat geo kaz kir kur lat mkh mal mlt mri mao nya orm sin som swa tgk tuk uzb cym wel
yid afr ast bel gle glg guj hau hrv ibo kan khm lao mar msa mri mya bur ori prs que roh san
sna snd sot tgl tat tha tib bod bod tso uig vol zha
arabic english japanese spanish french german italian portuguese russian korean chinese
hindi turkish polish dutch swedish norwegian danish finnish hebrew thai indonesian vietnamese
czech hungarian greek romanian ukrainian bulgarian croatian malay filipino persian icelandic
mandarin cantonese farsi tagalog latin
""".split())
_SUB_TAGS = frozenset("forced default sdh cc hi signs songs commentary full".split())


@dataclass(frozen=True)
class Placeholder:
    path: str
    season: int | None
    episode: int
    bare: bool = False
    family: str = "legacy"


@dataclass(frozen=True)
class PreviewRow:
    source: str
    target: str
    sidecar_count: int
    episode: int
    season: int


@dataclass(frozen=True)
class RenamePlan:
    pairs: tuple[tuple[str, str], ...] = ()
    rows: tuple[PreviewRow, ...] = ()
    errors: tuple[str, ...] = ()
    skipped: tuple[str, ...] = ()
    season: int | None = None
    needs_season: bool = False


def _key(value):
    # Windows case-insensitive collisions even in synthetic tests on a host
    # with a case-sensitive filesystem; NFC/casefold is deliberately conservative.
    return unicodedata.normalize("NFC", value).casefold()


def _path_key(path):
    # Ordinary Win32 filenames can alias when trailing dots/spaces are
    # ignored. Treat these entries as collisions too, never overwrite.
    if os.name == "nt":
        drive, tail = os.path.splitdrive(path)
        path = drive + "\\".join(part.rstrip(" .") for part in re.split(r"[/\\]", tail))
    return _key(path)


def _path(value):
    try:
        value = os.fspath(value)
    except TypeError:
        return None
    if (not isinstance(value, str) or not value or "\0" in value
            or not os.path.isabs(value)
            or (os.name == "nt" and not os.path.splitdrive(value)[0])):
        return None
    if any(x in {".", ".."} for x in re.split(r"[/\\]", value)):
        return None
    return os.path.normpath(value)


def _legacy_shape(stem):
    return _PLACEHOLDER.fullmatch(stem) or _SEASON_EPISODE.fullmatch(stem)


def _context_shape(stem):
    """Exact context-gated syntax: (family, digits, has explicit marker)."""
    if _BARE_NUMBER.fullmatch(stem):
        return "number", stem, False
    m = _PAREN_NUMBER.fullmatch(stem)
    if m:
        return "number", m.group(1), True
    m = _PREFIX_NUMBER.fullmatch(stem)
    if m:
        prefix = m.group(1).casefold()
        family = "episode" if prefix in {"e", "ep", "episode"} else "letter:" + prefix
        return family, m.group(2) or m.group(3), True
    return None


def _episode_number(digits, *, plain=False):
    # Existing Library parser supports at most three episode digits. A bare
    # four-digit movie title (including a year) is never an episode; explicit
    # markers may be zero-padded beyond three characters without changing the
    # actual positive integer.
    value = digits.lstrip("0") or "0"
    if (plain and len(digits) > 3) or len(value) > 3 or int(value) < 1:
        return None
    return int(value)


def placeholder_identity(stem):
    """(family, episode) for exact placeholder syntax, without folder evidence.

    Useful when deciding whether metadata merely repeats a placeholder.
    An isolated numeric-looking title is not automatically an episode.
    """
    if not isinstance(stem, str):
        return None
    m = _legacy_shape(stem)
    if m:
        number = _episode_number(m.group(2))
        return ("legacy", number) if number is not None else None
    shape = _context_shape(stem)
    if shape:
        number = _episode_number(shape[1], plain=not shape[2])
        return (shape[0], number) if number is not None else None
    return None


def placeholder_number(stem):
    identity = placeholder_identity(stem)
    return identity[1] if identity else None


def _parse(path, *, allow_bare=False):
    stem, ext = os.path.splitext(os.path.basename(path))
    if ext.casefold() not in _VIDEO:
        return None
    m = _legacy_shape(stem)
    if m:
        number = _episode_number(m.group(2))
        if number is not None:
            return Placeholder(path, int(m.group(1)) if m.group(1) is not None else None, number)
        return None
    shape = _context_shape(stem) if allow_bare else None
    if shape:
        family, digits, marked = shape
        number = _episode_number(digits, plain=not marked)
        if number is not None:
            return Placeholder(path, None, number, True, family)
    return None


def _proven_bare_paths(paths):
    """Conservative same-folder evidence for context-gated numbered names.

    Exactly one compatible family (number, E/Ep/Episode, or one generic
    letter) must supply at least three unique, uninterrupted positive episode
    indices. A bare-only numeric family also needs padding or a start at one.
    Contrary numeric/letter evidence, gaps, mixed legacy stems or prefixes,
    duplicates and zero/year-style numbers invalidate automatic inference.
    """
    groups, legacy = {}, set()
    for path in paths:
        stem, ext = os.path.splitext(os.path.basename(path))
        if ext.casefold() not in _VIDEO:
            continue
        parent = os.path.dirname(path)
        if _legacy_shape(stem):
            legacy.add(parent)
        else:
            shape = _context_shape(stem)
            if shape:
                # Exact normalized spelling avoids coalescing case-sensitive
                # NTFS directories; the transaction checks collisions too.
                groups.setdefault(parent, []).append((path, shape))
    proven = set()
    for parent, group in groups.items():
        if parent in legacy or len(group) < 3 or len({s[0] for _, s in group}) != 1:
            continue
        values = [_episode_number(s[1], plain=not s[2]) for _, s in group]
        if any(n is None for n in values):
            continue
        numbers = sorted(values)
        if len(set(numbers)) != len(numbers) or numbers[-1] - numbers[0] + 1 != len(numbers):
            continue
        if (numbers[0] != 1 and not any(s[2] or s[1].startswith("0") for _, s in group)):
            continue
        # S01/S02 without an episode number may label season packs. A manual
        # selection is necessary if those names really denote episodes.
        if any(s[0] == "letter:s" and "(" not in os.path.basename(p) for p, s in group):
            continue
        proven.update(path for path, _ in group)
    return proven


def detect_placeholders(media_paths, *, allow_bare=False):
    """Return exact video-placeholder records, not a plan.

    Default auto-detection requires strong same-folder sequence evidence for
    bare numbers, parenthesized-only numbers, and short letter/episode
    prefixes. Manual folder selection may opt into incomplete/single
    number-bearing names; the rename plan will still enforce one compatible
    family and explicit season. Letter-only names never yield episode numbers.
    """
    paths = tuple(p for value in media_paths if (p := _path(value)) is not None)
    proven = set() if allow_bare else _proven_bare_paths(paths)
    items = []
    for path in paths:
        item = _parse(path, allow_bare=allow_bare or path in proven)
        if item is not None:
            items.append(item)
    return tuple(sorted(items, key=lambda p: (_path_key(os.path.dirname(p.path)), p.episode, _path_key(p.path))))


def _name_error(name):
    if (not name or name != name.strip() or name.endswith(".")
            or any(c in _INVALID or not c.isprintable() for c in name)):
        return "The title or generated filename contains invalid Windows characters, spaces or dots."
    if _DEVICES.fullmatch(name.split(".", 1)[0].rstrip(" ")):
        return "The title or generated filename is a reserved Windows device name."
    if len(name.encode("utf-16-le")) // 2 > 255:
        return "The title or generated filename exceeds the 255-character Windows filename limit."
    return ""


def _language(tag):
    if tag in _LANGUAGES or tag in _SUB_TAGS:
        return True
    # Language-region/script tags, e.g. en-US, pt-BR, zh-Hans, zh-Hant-TW.
    m = re.fullmatch(r"([a-z]{2,3})(?:-[a-z]{4})?(?:-(?:[a-z]{2}|[0-9]{3}))?", tag)
    return bool(m and m.group(1) in _LANGUAGES)


def _canonical_show(title):
    # Remove formatting separators commonly used by release names, but never
    # apply fuzzy/substring title matching. Distinct titles stay distinct.
    title = re.sub(r"^\[[^\]]+\]\s*", "", title)
    title = " ".join(re.sub(r"[._]+", " ", title).split()).strip(" -_")
    return _key(title)


def _existing_episode(stem):
    for pattern in _EXISTING_EPISODE:
        m = pattern.search(stem)
        if m:
            first = int(m.group(2))
            end = int(m.group(3)) if m.re.groups == 3 and m.group(3) else first
            return _canonical_show(stem[:m.start()]), int(m.group(1)), min(first, end), max(first, end)
    return None


def _companion_suffix(media, sibling):
    """Return original dot-separated subtitle suffix only for an exact stem."""
    old = os.path.splitext(os.path.basename(media))[0]
    leaf = os.path.basename(sibling)
    bare, ext = os.path.splitext(leaf)
    if ext.casefold() not in _SUB:
        return None
    # Placeholder stems consist of ASCII digits, S, spaces, parentheses,
    # so we can preserve suffix offsets while comparing stem case-insensitively.
    if _key(bare) == _key(old):
        return ext
    if not _key(bare).startswith(_key(old) + "."):
        return None
    tail = bare[len(old)+1:]
    if tail and all(_language(part.casefold()) for part in tail.split(".")):
        return leaf[len(old):]
    return None


def plan_rename(media_paths, sibling_paths, title, season=None, *, regular_siblings=None, allow_bare=False):
    """Build an immutable, previewable plan from a single selected group.

    media_paths: exact selected video paths, not a recursive search
    sibling_paths: complete immediate-parent directory snapshot (incl. dirs)
    regular_siblings: optional known regular non-reparse file paths from that
        snapshot; when supplied, only these are eligible as source companions
    title: desired show name (literal, no replacement or sanitizing)
    season: optional 0..99; required explicitly for purely numeric placeholders
    allow_bare: True accepts supported numbered stems after explicit manual
        folder selection; False (default) requires proven contextual batches

    A failed plan never returns actionable pairs. Rows are safe preview
    information; an execution layer must still revalidate before commit.
    """
    errors, skipped = [], []
    selected = [_path(p) for p in media_paths]
    siblings = [_path(p) for p in sibling_paths]
    if not selected or any(p is None for p in (*selected, *siblings)):
        return RenamePlan(errors=("Select videos in one absolute folder.",))
    parent = os.path.dirname(selected[0])
    if not parent or any(_path_key(os.path.dirname(p)) != _path_key(parent) for p in (*selected, *siblings)):
        return RenamePlan(errors=("Rename only one selected folder at a time.",))
    chosen_keys = [_path_key(p) for p in selected]
    snapshot = {_path_key(p): p for p in siblings}
    if len(set(chosen_keys)) != len(selected) or len(snapshot) != len(siblings):
        return RenamePlan(errors=("Duplicate or ambiguous case-insensitive paths in the folder.",))
    if any(k not in snapshot for k in chosen_keys):
        return RenamePlan(errors=("The selected folder changed. Rescan and preview again.",))
    regular = set(snapshot)
    if regular_siblings is not None:
        paths = [_path(p) for p in regular_siblings]
        if any(p is None or _path_key(p) not in snapshot for p in paths):
            return RenamePlan(errors=("The selected folder changed. Rescan and preview again.",))
        regular = {_path_key(p) for p in paths}

    # Use the complete snapshot to avoid hiding contrary numeric evidence
    # simply because the caller's indexed video list was incomplete.
    proven = set() if allow_bare else _proven_bare_paths(p for p in siblings if _path_key(p) in regular)
    items = []
    for chosen in selected:
        # Actual spelling from complete snapshot is authoritative.
        p = snapshot[_path_key(chosen)]
        stem, ext = os.path.splitext(os.path.basename(p))
        item = _parse(p, allow_bare=allow_bare or p in proven)
        if item is None:
            if ext.casefold() in _VIDEO and _legacy_shape(stem):
                errors.append(f"{os.path.basename(p)}: episode must be 1-999.")
            elif ext.casefold() in _VIDEO and _context_shape(stem):
                skipped.append(f"{os.path.basename(p)}: no reliable numbered group or valid episode index.")
            else:
                skipped.append(f"{os.path.basename(p)}: not an exact episode placeholder.")
            continue
        if _path_key(p) not in regular:
            errors.append(f"{os.path.basename(p)}: not a regular file.")
            continue
        items.append(item)
    if not items:
        return RenamePlan(errors=tuple(errors or ["No exact episode placeholders in this selection."]),
                          skipped=tuple(skipped))

    if not isinstance(title, str):
        errors.append("Enter the show title.")
    else:
        problem = _name_error(title)
        if problem:
            errors.append(problem)
        elif _TITLE_EPISODE.search(title):
            errors.append("Enter the show title without a season or episode code.")

    families = {p.family for p in items}
    if len(families) > 1:
        errors.append("Mixed numbered filename groups or prefixes. Select a folder with one compatible numbering style.")
    # A numeric or letter placeholder base is never a season. Require user choice,
    # even if some other filenames in the same group have explicit seasons.
    inferred = {p.season for p in items if p.season is not None}
    if len(inferred) > 1:
        errors.append("Multiple explicit seasons in the folder; select one season group.")
    inferred_season = next(iter(inferred)) if len(inferred) == 1 else None
    needs_season = season is None and any(p.season is None for p in items)
    if needs_season:
        errors.append("Choose the season for the numeric episode placeholders.")
    if season is None:
        chosen_season = inferred_season
    else:
        chosen_season = season if type(season) is int else (
            int(season) if isinstance(season, str) and re.fullmatch(r"[0-9]{1,2}", season) else None)
        if chosen_season is None or not 0 <= chosen_season <= 99:
            errors.append("Season must be a whole number from 0 to 99.")
            chosen_season = None
        elif inferred and inferred != {chosen_season}:
            errors.append("The selected season conflicts with the season in the filenames.")

    duplicates = sorted(ep for ep, count in Counter(p.episode for p in items).items() if count > 1)
    if duplicates:
        errors.append("Duplicate episode numbers: " + ", ".join(str(ep) for ep in duplicates) + ".")
    if errors:
        return RenamePlan(errors=tuple(errors), skipped=tuple(skipped), season=chosen_season,
                          needs_season=needs_season)

    assert chosen_season is not None
    rows, proposed = [], []
    selected_items = {_path_key(p.path) for p in items}
    by_stem, subtitle_groups, existing_episodes = {}, {}, set()
    canonical_title = _canonical_show(title)
    requested_episodes = {item.episode for item in items}
    for p in sorted(siblings, key=_path_key):
        stem, ext = os.path.splitext(os.path.basename(p))
        if ext.casefold() in _VIDEO:
            by_stem.setdefault(_key(stem), []).append(p)
            if _path_key(p) not in selected_items:
                code = _existing_episode(stem)
                if code and code[0] == canonical_title and code[1] == chosen_season:
                    existing_episodes.update(ep for ep in requested_episodes if code[2] <= ep <= code[3])
        elif ext.casefold() in _SUB:
            # Exact placeholder stems contain no dots. Index once instead of
            # repeatedly walking every sibling for each selected video.
            subtitle_groups.setdefault(_key(stem.split(".", 1)[0]), []).append(p)
    companion_seen = set()
    for item in sorted(items, key=lambda p: p.episode):
        p = item.path
        old, ext = os.path.splitext(os.path.basename(p))
        new = f"{title} S{chosen_season:02d}E{item.episode:02d}"
        target = os.path.join(os.path.dirname(p), new + ext)
        proposed.append((p, target))
        sidecars = []
        for sibling in subtitle_groups.get(_key(old), ()):
            suffix = _companion_suffix(p, sibling)
            stem, sub_ext = os.path.splitext(os.path.basename(sibling))
            if suffix is None:
                if sub_ext.casefold() in _SUB and _key(stem).startswith(_key(old) + "."):
                    skipped.append(f"{os.path.basename(sibling)}: unrecognized subtitle suffix.")
                continue
            if _path_key(sibling) not in regular:
                errors.append(f"{os.path.basename(sibling)}: not a regular subtitle file.")
                continue
            if len(by_stem.get(_key(old), ())) != 1 or _path_key(sibling) in companion_seen:
                errors.append(f"{os.path.basename(sibling)}: ambiguous video/subtitle match.")
                continue
            companion_seen.add(_path_key(sibling))
            sidecars.append((sibling, os.path.join(os.path.dirname(sibling), new + suffix)))
        proposed.extend(sidecars)
        rows.append(PreviewRow(p, target, len(sidecars), item.episode, chosen_season))
        # A different video extension at exactly this target stem is also a
        # duplicate logical episode, even when the full destination doesn't exist.
        if item.episode in existing_episodes or any(_path_key(v) not in selected_items for v in by_stem.get(_key(new), ())):
            errors.append(f"{new}: an episode of this show and number already exists.")

    destinations = set()
    for source, target in proposed:
        leaf = os.path.basename(target)
        problem = _name_error(leaf)
        if problem:
            errors.append(f"{os.path.basename(source)}: {problem}")
        k = _path_key(target)
        if k in snapshot or k in destinations:
            errors.append(f"{leaf}: destination already exists or is duplicated.")
        destinations.add(k)

    return RenamePlan(tuple(proposed) if not errors else (), tuple(rows),
                      tuple(dict.fromkeys(errors)), tuple(dict.fromkeys(skipped)), chosen_season)
