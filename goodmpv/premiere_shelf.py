"""Pure, exact-ID premiere projection for the Library home.

Account status and counts are never mutated here. Scheduled dates alone are
not proof of release: a provider's available count or an exact regular episode
explicitly marked aired is required. All comparisons use aware timestamps.
"""
from __future__ import annotations

import datetime as dt
import re

RECENT = dt.timedelta(days=14)
DUE = dt.timedelta(days=2)


def integer(value, default=0):
    if type(value) is int:
        return value if value >= 0 else default
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,10}", value):
        return int(value)
    return default


def exact_sid(value):
    if type(value) is int and value and abs(value) <= 2 ** 63 - 1:
        return value
    if isinstance(value, str) and re.fullmatch(r"-?[1-9][0-9]{0,18}", value):
        n = int(value)
        return n if abs(n) <= 2 ** 63 - 1 else 0
    return 0


def timestamp(value):
    """Only exact datetimes; a date-only or naive timestamp cannot establish
    whether a premiere has already happened in the user's time zone."""
    if not isinstance(value, str) or "T" not in value:
        return None
    try:
        d = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        return d if d.tzinfo is not None and d.utcoffset() is not None else None
    except (ValueError, OverflowError):
        return None


def _added(value):
    # A date-only watch-list addition says only that it was added on that day.
    # Use the end of that UTC day to avoid deeming it pre-release too early.
    d = timestamp(value)
    if d is not None:
        return d
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return dt.datetime.combine(dt.date.fromisoformat(value), dt.time.max, dt.timezone.utc)
        except ValueError:
            pass
    return None


def entry_kind(item):
    value = item.get("kind")
    return {"shows":"tv", "show":"tv", "tv":"tv", "anime":"anime"}.get(value, "") if isinstance(value, str) else ""


def eligible_status(item):
    return (item.get("status") in ("watching", "plantowatch") and
            entry_kind(item) in ("tv", "anime") and
            not any(item.get(k) in ("movie", "movies") for k in ("type", "animeType", "anime_type")))


def exact_entry(sid, item):
    if type(sid) is not int or not sid or not isinstance(item, dict):
        return False
    ids = item.get("ids")
    if not isinstance(ids, dict):
        return False
    fields = [ids[k] for k in ("simkl", "simkl_id") if ids.get(k) not in (None, "")]
    if not fields or any(exact_sid(i) != sid for i in fields):
        return False
    return sid > 0 or entry_kind(item) == "anime" and exact_sid(ids.get("mal")) == -sid


def episode_key(row, kind):
    if not isinstance(row, dict) or row.get("type") not in (None, "", "episode"):
        return None
    se, ep = row.get("season"), integer(row.get("episode"))
    sea = 1 if se is None and kind == "anime" else integer(se)
    if not (1 <= sea <= 9999 and 1 <= ep <= 99999):
        return None
    return sea, ep


def next_key(code, kind):
    if not isinstance(code, str):
        return None
    m = re.fullmatch(r"(?:S([0-9]+))?E([0-9]+)", code.strip().upper())
    if not m or m.group(1) is None and kind != "anime":
        return None
    return episode_key({"season": m.group(1), "episode": m.group(2)}, kind)


def code(pair, kind):
    return f"E{pair[1]:02d}" if kind == "anime" and pair[0] == 1 else "S%02dE%02d" % pair


def calendar_index(rows, entries):
    """Account-typed exact provider IDs only; ignore conflicting/invalid dates.
    Positive IDs are unique in Simkl; old fixtures without a calendar kind
    still require the exact account ID. Negative MAL rows must be anime.
    """
    out = {}
    for row in rows or []:
        if not isinstance(row, dict) or not isinstance(row.get("ids"), dict):
            continue
        ids = row["ids"]
        fields = [ids[k] for k in ("simkl_id", "simkl") if ids.get(k) not in (None, "")]
        sid = exact_sid(fields[0]) if fields else 0
        item = entries.get(sid)
        if not item or any(exact_sid(i) != sid for i in fields) or not exact_entry(sid, item):
            continue
        kind = entry_kind(item)
        anime = row.get("_anime")
        if (type(anime) is bool and anime != (kind == "anime")) or (sid < 0 and anime is not True):
            continue
        when, ep = timestamp(row.get("date")), episode_key(row.get("episode"), kind)
        if when is None or ep is None:
            continue
        out.setdefault(sid, []).append((when, ep, row))
    return out


def watched_pairs(item, mal_seen=()):
    kind = entry_kind(item)
    out = set()
    for row in item.get("watched") or ():
        if isinstance(row, (list, tuple)) and len(row) == 2:
            ep = episode_key({"season": row[0], "episode": row[1]}, kind)
            if ep:
                out.add(ep)
    if mal_seen:
        for n in mal_seen:
            ep = episode_key({"season": 1, "episode": n}, "anime")
            if ep:
                out.add(ep)
    return out


def provider_count(item):
    return max(0, integer(item.get("total")) - integer(item.get("notAired")) - integer(item.get("count")))


def plausible(item, now):
    """Limit additional cache/detail work to plausible tracked premieres."""
    year = integer(item.get("year"))
    added = _added(item.get("added"))
    return not year or year >= now.year - 1 or (added is not None and year >= added.year)


def verified_meta_date(meta, sid, kind, year):
    if not isinstance(meta, dict):
        return None
    ident = meta.get("premiereIdentity")
    if (not isinstance(ident, list) or len(ident) != 3 or
            exact_sid(ident[0]) != sid or ident[1] != kind):
        return None
    actual_year = integer(ident[2])
    if year and actual_year and year != actual_year:
        return None
    return timestamp(meta.get("premiereAt"))


def project(sid, item, rows, doc, precise_meta, now, mal_seen=()):
    """Return (display-only account row or None, latest timestamp, needs exact
    confirmation). 'doc' must already be identity/type/year verified by caller.
    Existing watching rows retain their trusted provider count.
    """
    if not eligible_status(item):
        return None, 0, False
    kind = entry_kind(item)
    planned = item.get("status") == "plantowatch"
    # Do not invent a new path/source identity for malformed account records.
    if not exact_entry(sid, item):
        return (None if planned or provider_count(item) == 0 else item), 0, False
    now = now.astimezone()
    watched = watched_pairs(item, mal_seen)
    count = max(integer(item.get("count")), len(watched))
    total = integer(item.get("total"))
    account_aired = max(0, total - integer(item.get("notAired")))
    provider_unwatched = provider_count(item)
    account_unwatched = max(0, account_aired - count)
    # Exact provider-reported dates, newest actual release, and explicit aired
    # episode evidence. Never count a future date even if 'aired' is stale true.
    dates = {}
    confirmed = set()
    detailed_pairs = set()
    for when, ep, _ in rows or ():
        dates.setdefault(ep, set()).add(when)
    for e in (doc or {}).get("eps") or ():
        ep = episode_key(e, kind)
        if ep is None:
            continue
        detailed_pairs.add(ep)
        raw_date = e.get("date")
        when = timestamp(raw_date)
        if when is not None:
            dates.setdefault(ep, set()).add(when)
        if e.get("aired") is True and ((when is None and not raw_date) or (when is not None and when <= now)):
            confirmed.add(ep)
    if precise_meta is not None:
        dates.setdefault((1, 1), set()).add(precise_meta)
    # Conflicting future scheduling overrides any cached affirmative flag.
    future = {ep for ep, times in dates.items() if any(t > now for t in times)}
    confirmed.difference_update(future)
    # A complete exact episode document can disprove stale available counts.
    # Never subtract a partial calendar's future episodes from a different
    # total, which might omit older seasons.
    if total and len(detailed_pairs) == total:
        account_aired = min(account_aired, total - len(future & detailed_pairs))
        account_unwatched = max(0, account_aired - count)
    first_dates = dates.get((1, 1), ())
    first = max(first_dates) if first_dates else None
    added = _added(item.get("added"))
    tracked = first is not None and first <= now and (now-first <= RECENT or added is not None and added <= first)
    latest = max((max(times).timestamp() for ep,times in dates.items()
                  if ep not in future and now-max(times) <= RECENT), default=0)
    # Count only verified regular unwatched episode identities. Where an old
    # count has less precise watched identities, subtract that unknown watched
    # count rather than overstate the number of new episodes.
    unknown_seen = max(0, count - len(watched))
    missing = confirmed - watched
    lower = max(0, len(missing) - unknown_seen)
    available = max(account_unwatched, lower)
    due_unconfirmed = any(ep not in watched and ep not in future and ep not in confirmed and
                          0 <= (now-max(times)).total_seconds() <= DUE.total_seconds()
                          for ep,times in dates.items())
    needs = bool(due_unconfirmed and account_unwatched == 0) or (
        planned and account_unwatched > 0 and plausible(item, now) and first is None)
    if planned:
        # Exact first premiere time plus available-account evidence or the
        # explicitly aired first regular episode. Historical Plan backlog
        # added long after its premiere never leaks into My List.
        first_confirmed = first is not None and first <= now and (
            account_aired > 0 or (1, 1) in confirmed)
        if not (tracked and first_confirmed and available > 0):
            return None, 0, needs
    elif available <= 0:
        return None, 0, needs

    picked = next_key(item.get("next"), kind)
    need_next = picked is None or picked in watched or picked in future
    if available == provider_unwatched and count == integer(item.get("count")) and not planned and not need_next:
        return item, latest, False
    projected = dict(item)
    # If the provider's account count has not refreshed at the moment an
    # episode releases, only the lower bound from exact aired rows may add to
    # the display. No changes to the actual account snapshot or watch history.
    if available != provider_unwatched or count != integer(item.get("count")):
        new_total = max(total, count + available)
        projected.update(total=new_total, count=count, notAired=max(0, new_total-count-available))
    if need_next:
        if missing and unknown_seen == 0:
            projected["next"] = code(min(missing), kind)
        elif planned and count == 0 and first is not None and (1, 1) not in future and (1, 1) not in watched:
            projected["next"] = code((1, 1), kind)
        elif planned or picked in watched or picked in future:
            projected["next"] = ""
        # A deliberately cleared projected code must not be re-filled from
        # the old _nextCode fallback (which could select a stale future row).
        if planned or picked in watched or picked in future or missing and unknown_seen == 0:
            projected["_premiere_next"] = projected.get("next") or ""
    return projected, latest, False
