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


def placeholder_title(row):
    """An explicit provider placeholder, not merely an empty episode title."""
    value = row.get("title") if isinstance(row, dict) else None
    if not isinstance(value, str):
        return False
    clean = " ".join(re.sub(r"[^a-z0-9]+", " ", value.casefold()).split())
    return clean in {"tba", "tbd", "tbc", "t b a", "t b d", "t b c",
                     "to be announced", "to be determined", "to be confirmed",
                     "coming soon", "unknown", "not announced", "date not announced"}


def episode_released(row, now, scheduled=()):
    """New remote availability needs a passed exact release timestamp and
    the provider explicitly affirming it aired. An undated aired:TBA row
    (or an old generated MAL guess) is not positive release evidence.
    """
    if not isinstance(row, dict) or row.get("aired") is not True or row.get("airKnown") is False:
        return False
    dates = [d for d in scheduled if isinstance(d, dt.datetime) and d.tzinfo is not None]
    own = timestamp(row.get("date"))
    if own is not None:
        dates.append(own)
    return bool(dates) and all(d <= now for d in dates)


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


def explicit_available(item):
    """None for absent/invalid account availability fields. Do not infer all
    episodes aired from a total or a missing notAired field."""
    if item.get("availabilityKnown") is False:
        return None
    total, not_aired, count = (integer(item.get(k), -1) for k in ("total", "notAired", "count"))
    if min(total, not_aired, count) < 0 or not_aired > total or count > total:
        return None
    return max(0, total-not_aired-count)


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


def project(sid, item, rows, doc, precise_meta, now, mal_seen=(), local_pairs=()):
    """Display-only account projection with explicit release proof.

    Simkl's next_to_watch null means caught up; total/notAired arithmetic
    alone may be stale. Exact aired dated rows can establish real missing
    episodes, while a positive account count plus an uncontradicted exact
    next marker preserves backlog when detail has not been fetched.
    """
    if not eligible_status(item) or not exact_entry(sid, item):
        return None, 0, False
    kind = entry_kind(item)
    planned = item.get("status") == "plantowatch"
    now = now.astimezone()
    watched = watched_pairs(item, mal_seen)
    count = max(integer(item.get("count")), len(watched))
    # Plan to Watch only promotes a verified premiere before its first
    # watch. Moving a partially watched show back to Plan must not
    # immediately restore it to the active backlog based on old dates.
    if planned and count > 0:
        return None, 0, False
    total = integer(item.get("total"))
    provider_unwatched = provider_count(item)
    explicit = explicit_available(item)
    account_aired = max(0, total - integer(item.get("notAired"))) if explicit is not None else 0
    account_unwatched = max(0, account_aired-count)
    picked = next_key(item.get("next"), kind)
    # MAL intentionally omits next for one-episode non-film entries even
    # when its finished/known-aired accounting proves that sole episode.
    if sid < 0 and picked is None and total == 1 and explicit == 1 and not watched:
        picked = (1, 1)

    dates, detail = {}, {}
    for when, ep, _ in rows or ():
        dates.setdefault(ep, set()).add(when)
    for e in (doc or {}).get("eps") or ():
        ep = episode_key(e, kind)
        if ep is None:
            continue
        detail.setdefault(ep, []).append(e)
        when = timestamp(e.get("date"))
        if when is not None:
            dates.setdefault(ep, set()).add(when)
    if precise_meta is not None:
        dates.setdefault((1, 1), set()).add(precise_meta)

    # New optional exact next_watch_info comes from the same account
    # endpoint. A present null/invalid date is explicitly unannounced,
    # not permission to infer an aired episode from counts.
    next_info_blocked = False
    next_info_undated = False
    if sid > 0 and "nextInfo" in item:
        info = item.get("nextInfo")
        key = episode_key(info, kind)
        when = timestamp(info.get("date")) if isinstance(info, dict) else None
        if picked is None or key != picked or when is None:
            next_info_blocked = True
            next_info_undated = (picked is not None and key == picked and isinstance(info, dict)
                                 and "date" in info and info["date"] is None)
        else:
            dates.setdefault(picked, set()).add(when)

    future = {ep for ep, times in dates.items() if any(t > now for t in times)}
    confirmed = {ep for ep, candidates in detail.items()
                 if ep not in future and all(episode_released(e, now, dates.get(ep, ())) for e in candidates)}
    # A normal old episode can have missing/legacy air dates despite a valid
    # account next-to-watch. That uncertainty must never raise the account's
    # available count, but is not the same as a known TBA, negative flag, or
    # date that is explicitly still in the future.
    hard = set(future)
    for ep, candidates in detail.items():
        passed = bool(dates.get(ep)) and ep not in future
        if any(e.get("aired") is False or e.get("airKnown") is False or
               placeholder_title(e) and not passed for e in candidates):
            hard.add(ep)
    confirmed.difference_update(hard)
    # An independently existing, exactly assigned local file can keep the
    # account's already-claimed next episode playable despite a missing
    # date. It may never create extra remote availability, bypass a known
    # future schedule, or override a provider next_info contradiction.
    if (picked is not None and account_unwatched > 0 and not next_info_blocked and
            picked in local_pairs and picked not in future):
        # Local proof may preserve an unannounced account-claimed episode,
        # but not one explicitly marked unaired/unknown or still in future.
        if not any(e.get("aired") is False or e.get("airKnown") is False
                   for e in detail.get(picked, ())):
            confirmed.add(picked)
            hard.discard(picked)
    blocked = set(hard)
    if next_info_blocked and picked is not None:
        blocked.add(picked)
        # Explicit next info cannot make a separately confirmed dated row
        # unavailable merely because that optional account field is stale.
        # For that row, choose actual dated evidence instead of its bad marker.
    usable_next = picked is not None and picked not in watched and picked not in blocked
    detailed_pairs = set(detail)
    unknown_seen = max(0, count - len(watched))
    missing = confirmed - watched
    lower = max(0, len(missing) - unknown_seen)

    # Only an actual exact next marker plus explicit provider availability
    # may contribute unknown backlog. Legacy fixtures/caches with genuinely
    # absent next field keep a count-only card, never an invented episode.
    legacy_no_marker = ("next" not in item and item.get("nextKnown") is not True and
                        "nextInfo" not in item and not detailed_pairs and not dates)
    # A newly requested optional next-info field may say date=null for
    # genuine old catalog episodes with missing historical dates. A
    # positively named legacy aired row plus the same exact account next
    # and explicit count can preserve count-only backlog, not an episode
    # target. Never apply this to a new premiere, TBA, mismatched/invalid
    # next info, or an explicitly future/unaired episode.
    added = _added(item.get("added"))
    history_known = integer(item.get("year")) in range(1,now.year) or (
        count > 0 and added is not None and now-added > RECENT)
    historical_null = (not planned and history_known and next_info_undated and
                       picked in detail and picked not in hard and
                       all(e.get("aired") is True and e.get("airKnown") is not False and
                           isinstance(e.get("title"), str) and e["title"].strip() and
                           not placeholder_title(e) for e in detail[picked]))
    account_bound = account_unwatched if usable_next or legacy_no_marker or historical_null else 0
    if detailed_pairs and account_bound:
        # Known future/placeholder/explicitly unaired rows limit what
        # aggregate count can contribute. Omitted and normal legacy
        # undated rows retain capacity only behind the authoritative next;
        # neither can independently create a new available count.
        unknown_capacity = max(0,total-len(detailed_pairs))
        legacy_unknown = detailed_pairs-confirmed-hard
        proven_known = (confirmed | watched | legacy_unknown) & detailed_pairs
        cap = max(0, len(proven_known)+unknown_capacity-count)
        account_bound = min(account_bound, cap)
    available = max(account_bound, lower)

    first_dates = dates.get((1,1), ())
    first = max(first_dates) if first_dates else None
    added = _added(item.get("added"))
    tracked = first is not None and first <= now and (now-first <= RECENT or added is not None and added <= first)
    latest = max((max(times).timestamp() for ep,times in dates.items()
                  if ep not in future and now-max(times) <= RECENT), default=0)
    due_unconfirmed = any(ep not in watched and ep not in future and ep not in confirmed and
                          0 <= (now-max(times)).total_seconds() <= DUE.total_seconds()
                          for ep,times in dates.items())
    needs = bool(due_unconfirmed and available == 0) or (
        planned and account_unwatched > 0 and plausible(item, now) and first is None)

    if planned:
        first_confirmed = first is not None and first <= now and (
            (1,1) in confirmed or (1,1) not in blocked and account_bound > 0)
        if not (tracked and first_confirmed and available > 0):
            return None, 0, needs
    elif available <= 0:
        return None, 0, needs

    # Never let _nextCode fall back to an undated or future cached episode,
    # even when genuine backlog elsewhere still warrants a count-only card.
    selected = picked if usable_next and (account_bound > 0 or picked in missing) else None
    if selected is None and missing and unknown_seen == 0:
        selected = min(missing)
    if selected is None and planned and count == 0 and first is not None and (1,1) not in blocked and (1,1) not in watched and account_bound > 0:
        selected = (1,1)
    projected = dict(item)
    if available != provider_unwatched or count != integer(item.get("count")):
        new_total = max(total,count+available)
        projected.update(total=new_total,count=count,notAired=max(0,new_total-count-available))
    projected["next"] = code(selected,kind) if selected else ""
    projected["_premiere_next"] = projected["next"]
    return projected, latest, False
