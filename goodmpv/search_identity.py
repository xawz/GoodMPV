"""Conservative, entirely cached identity filter for combined Library search.

A local card is never deleted. Only a visible local card with an existing
explicit user pick or a direct provider file-match can hide the same public
catalogue ID. A title match (even an exact-looking title) is not that evidence.
"""
from __future__ import annotations

import unicodedata
from collections import Counter

_KINDS = ("tv", "anime", "movies")


def _dict(value):
    return value if isinstance(value, dict) else {}


def _list(value):
    return value if isinstance(value, (list, tuple)) else ()


def _sid(value):
    if type(value) is int:
        return value if 0 < value <= 2147483647 else 0
    if isinstance(value, str) and value.isascii() and value.isdigit() and 1 <= len(value) <= 10:
        n = int(value)
        return n if 0 < n <= 2147483647 else 0
    return 0


def _stable_id(node):
    ids = _dict(_dict(node).get("ids"))
    present = [ids[k] for k in ("simkl", "simkl_id") if k in ids and ids[k] not in (None, "")]
    validated = [_sid(v) for v in present]
    return validated[0] if validated and validated[0] and all(v == validated[0] for v in validated) else 0


def _title(value):
    if not isinstance(value, str):
        return ""
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _year(value):
    year = _sid(value)
    return year if 1800 <= year <= 9999 else 0


def _typed(value):
    if not isinstance(value, str):
        return ""
    return {"tv": "tv", "shows": "tv", "anime": "anime",
            "movie": "movies", "movies": "movies"}.get(value, "")


def _node_kinds(*nodes):
    """An explicit provider kind only; generic 'show'/'episode' is not TV evidence."""
    return {kind for node in nodes for key in ("catalog_kind", "endpoint_type", "kind", "type")
            if (kind := _typed(_dict(node).get(key)))}


def _compatible(kind, local_kind):
    return kind in _KINDS and (kind == "movies") == (local_kind == "movies")


def _group_rows(local_items):
    out = []
    for bucket, groups in _dict(local_items).items():
        kind = _typed(bucket)
        if not kind:
            continue
        for row in _list(groups):
            row = _dict(row)
            item_id, title = row.get("id"), _title(row.get("title"))
            files = _list(row.get("versions" if kind == "movies" else "eps"))
            if isinstance(item_id, str) and item_id and title and files:
                out.append((item_id, kind, title, row, files))
    return out


def _account_kinds(account_rows):
    """Use canonical kind only from account rows that repeat a valid stable ID."""
    result = {}
    for account in _list(account_rows):
        sid = _stable_id(account)
        if sid:
            result.setdefault(sid, set()).update(_node_kinds(account))
    return result


def _identity(node, local_kind, account_rows, *other):
    sid = _stable_id(node)
    if not sid:
        return None
    kinds = _node_kinds(node, *other) | account_rows.get(sid, set())
    if len(kinds) > 1:
        return None
    # Legacy picks and file replies may omit the endpoint kind. Same global
    # Simkl ID is required regardless; use the local category conservatively
    # in that case, so a different endpoint remains visible.
    kind = next(iter(kinds), local_kind)
    return (sid, kind) if _compatible(kind, local_kind) else None


def _file_title(file, local_kind):
    return _title(_dict(file).get("title" if local_kind == "movies" else "show"))


def _group_identity(entry, title_counts, id_counts, picks, matches, account_rows, cached):
    item_id, kind, title, row, files = entry
    # The Library's historical grouping key is lossy for Unicode. Do not let
    # a file from another title inside such a bucket hide an online result.
    if any((name := _file_title(f, kind)) and name != title for f in files):
        return None
    if id_counts[item_id] != 1:
        return None

    # Explicit local group choices are authoritative, not title-keyed
    # legacy picks. Never let another remake hide this group's exact result.
    selected = _dict(row.get("providerIdentity"))
    if selected:
        sid, actual = _sid(selected.get("id")), _typed(selected.get("kind"))
        if not sid or actual != kind:
            return None
        return (sid, actual), _year(selected.get("year"))

    candidates = set()
    # Old manual picks are keyed by title only, not by local movie year. A
    # same-title remake or category conflict makes that pick ambiguous.
    pick = _dict(picks.get(row.get("title")))
    same_scope = title_counts[(title, kind == "movies")]
    pick_kind = pick.get("kind")
    accepted = ("movie", "movies") if kind == "movies" else ("show", "shows", "tv", "anime")
    if pick and same_scope == 1 and pick_kind in accepted:
        candidate = _identity(pick, kind, account_rows)
        if candidate:
            candidates.add(candidate)
        else:
            return None

    for file in files:
        file = _dict(file)
        path = file.get("path")
        if not isinstance(path, str) or not path:
            continue
        match = _dict(matches.get(path))
        # The old _matches cache can contain a heuristic /search/title result.
        # Unknown provenance, title-only matches, and synthetic pick answers
        # do not independently prove a local file's identity.
        if match.get("_goodmpv_match") != "file":
            continue
        expected_type, field = ("movie", "movie") if kind == "movies" else ("episode", "show")
        if match.get("type") != expected_type:
            return None
        node = _dict(match.get(field))
        candidate = _identity(node, kind, account_rows, match)
        if not candidate:
            return None
        if kind == "movies":
            local_year, file_year = _year(row.get("year")), _year(node.get("year"))
            if local_year and file_year and local_year != file_year:
                return None
        candidates.add(candidate)

    # RatingSources has an existing exact title+known year+kind resolver
    # which validates a unique catalogue ID and exact detail response. Only a
    # previously verified, fresh cache hit reaches this helper; no new lookup.
    cached_node = _dict(cached.get(item_id))
    if cached_node:
        candidate = _identity(cached_node, kind, account_rows)
        if not candidate or _typed(cached_node.get("kind")) != kind:
            return None
        candidates.add(candidate)

    # A local grouped show can contain separate Simkl entries for seasons /
    # sequels. Keep the independent online cards if the group is ambiguous.
    if len(candidates) != 1:
        return None
    identity = next(iter(candidates))
    return identity, _year(row.get("year")) if kind == "movies" else 0


def filter_catalog_duplicates(remote_rows, visible_local_ids, local_items, picks=None,
                              matches=None, account_rows=(), cached_local=None):
    """Remove only verified duplicate online cards; preserve order and contents."""
    rows = _list(remote_rows)
    visible = {v for v in _list(visible_local_ids) if isinstance(v, str) and v}
    if not rows or not visible:
        return list(rows)
    groups = _group_rows(local_items)
    title_counts = Counter((g[2], g[1] == "movies") for g in groups)
    id_counts = Counter(g[0] for g in groups)
    picks, matches, cached = _dict(picks), _dict(matches), _dict(cached_local)
    account_kinds = _account_kinds(account_rows)
    claimed = {}
    for entry in groups:
        if entry[0] in visible:
            claim = _group_identity(entry, title_counts, id_counts, picks, matches, account_kinds, cached)
            if claim:
                identity, year = claim
                claimed.setdefault(identity, set()).add(year)
    if not claimed:
        return list(rows)
    out = []
    for row in rows:
        card = _dict(row)
        sid, kind = _sid(card.get("sid")), card.get("kind")
        # Only the GlobalSearch controller's own validated public cards qualify.
        if card.get("source") == "simkl" and sid and kind in _KINDS and _stable_id(card) == sid:
            years = claimed.get((sid, kind))
            year = _year(card.get("year"))
            if years and (not year or not all(years) or year in years):
                continue
        out.append(row)
    return out