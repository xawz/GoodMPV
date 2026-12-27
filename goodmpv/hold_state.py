"""Explicit On Hold status. Remote status only when the provider supports a
safe, status-only update of an exact enrolled identity; otherwise a durable
local overlay. No history endpoints or title-based provider matches."""
from __future__ import annotations

import hashlib
import json
import os

from .rename_guard import rename_pending
from .console import log as _log

KINDS = {"tv", "anime"}
NATIVE = {"simkl": {"watching", "plantowatch", "hold", "dropped"},
          "mal": {"watching", "plan_to_watch", "on_hold", "dropped"}}
HELD = {"simkl": "hold", "mal": "on_hold"}
LABELS = {"watching": "Watching", "plantowatch": "Plan to watch",
          "plan_to_watch": "Plan to watch", "completed": "Completed",
          "dropped": "Dropped", "": "Previous list"}


def _id(v):
    if isinstance(v, bool) or not isinstance(v, (int, str)):
        return 0
    try:
        n = int(v)
        return n if -2147483647 <= n <= 2147483647 else 0
    except (ValueError, OverflowError):
        return 0


def _hash(v):
    return hashlib.sha256(v.encode("utf-8")).hexdigest()


def _text(value):
    return str(value or "").strip()[:300]


class HoldState:
    def __init__(self, tracker):
        self.tr = tracker
        self.st, self.lib, self.sk, self.mal = tracker._st, tracker._lib, tracker._sk, tracker._mal
        self.file = os.path.join(self.st.folder, "on-hold.json")
        self.records = {}
        try:
            with open(self.file, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                self.records = {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, dict)
                                and v.get("mode") in ("local", "native_prior")}
        except (OSError, ValueError):
            pass
        self.busy = set()
        self.errors = {}

    def _changed(self):
        self.tr._bump()
        self.tr.holdChanged.emit()

    def _save(self, records):
        try:
            with open(self.file + ".tmp", "w", encoding="utf-8") as f:
                json.dump(records, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(self.file + ".tmp", self.file)
        except (OSError, ValueError):
            return False
        self.records = records
        return True

    def _put(self, key, value=None):
        records = dict(self.records)
        if value is None:
            records.pop(key, None)
        else:
            records[key] = value
        return self._save(records)

    def _account(self, provider):
        name = self.st.get("simklUser" if provider == "simkl" else "malUser")
        return _hash(str(name).strip().casefold()) if name else ""

    def _scope(self, path):
        if not path or path not in self.lib._byPath or rename_pending(self.lib, path):
            return ""
        key = self.lib._renameKey(path)
        return self.lib._providerScopes.get(key) or ""

    @staticmethod
    def _stamp(path):
        try:
            st = os.lstat(path)
            return [str(st.st_dev), str(st.st_ino), str(st.st_size), str(st.st_mtime_ns)]
        except OSError:
            return []

    def _validLocal(self, rec):
        # An unmatched saved group must still have its original exact
        # physical scope and group. A replaced anchor cannot silently
        # inherit the hold; known provider IDs have their own keys.
        p = rec.get("path", "")
        return bool(p and self._scope(p) == rec.get("scope") and
                    self.lib.groupIdFor(p) == rec.get("localId") and
                    (not rec.get("stamp") or self._stamp(p) == rec["stamp"]))

    def _local(self, path, item, scope):
        if not scope or item.get("kind") == "movie":
            return None
        kind = "movies" if item.get("kind") == "movie" else item.get("category", "tv")
        if kind not in KINDS:
            kind = "tv"
        return dict(key="local:" + _hash(json.dumps([scope, self.lib.groupIdFor(path)])), provider="", account="", sid=0, kind=kind,
                    path=path, localId=self.lib.groupIdFor(path),
                    title=_text(item.get("title") if kind == "movies" else item.get("show") or item.get("title")),
                    year=_id(item.get("year")), status="", native=False, scope=scope)

    def _provider(self, sid, kind, path="", title="", year=0):
        if not sid or kind not in KINDS or sid < 0 and kind != "anime":
            return None
        provider = "simkl" if sid > 0 else "mal"
        account = self._account(provider)
        row = (self.sk.holdEntry(sid, kind) if sid > 0 else self.mal.holdEntry(-sid)) if account else None
        if any((row or {}).get(k) == "movie" for k in ("type", "animeType", "anime_type")):
            return None
        status = (row or {}).get("status") or ""
        if provider == "simkl" and status == "notinteresting":
            status = "dropped"
        native = bool(row and status in NATIVE[provider] and kind != "movies")
        key = f"{provider}:{account or 'profile'}:{kind}:{sid}"
        # A local-only mark made before signing in is still local to this
        # profile and must remain resumable after a subsequent connection.
        profile_key = f"{provider}:profile:{kind}:{sid}"
        # A verified provider drop is authoritative for active shelves and
        # the detail status. A dormant local hold is not erased, but cannot
        # silently turn a dropped title into another active status.
        if status != "dropped":
            if self.records.get(profile_key, {}).get("mode") == "local":
                key, account = profile_key, ""
                native = False
            elif self.records.get(key, {}).get("mode") == "local":
                native = False
        item = self.lib._byPath.get(path, {})
        label = _text((row or {}).get("title") or (row or {}).get("name") or title
                      or item.get("show") or item.get("title"))
        return dict(key=key, provider=provider, account=account, sid=sid, kind=kind,
                    path=path, localId=self.lib.groupIdFor(path) if path else "",
                    title=label, year=_id((row or {}).get("year") or year or item.get("year")),
                    status=status, native=native)

    def _targets(self, path, sid, kind, title="", year=0):
        # A remote detail's signed ID is exact. When a local path is supplied,
        # derive all identities from the index, not caller title/ID hints.
        if not path:
            t = self._provider(_id(sid), kind, title=title, year=year)
            return [t] if t and (t["status"] or t["sid"] > 0 or title or t["key"] in self.records) else []
        item = self.lib._byPath.get(path)
        scope = self._scope(path)
        if not item or not scope or item.get("kind") == "movie":
            return []
        local = self._local(path, item, scope)
        if (local and self.records.get(local["key"], {}).get("mode") == "local"
                and self._validLocal(self.records[local["key"]])):
            return [local]
        # Only already verified MAL matches; this action does not initiate
        # fuzzy lookups, create list entries, or broaden the local cohort.
        mal_active = self.mal.property("active")
        own_mal = bool(mal_active and (item.get("category") == "anime" or
                       isinstance(getattr(self.mal, "_known", {}).get(path), (list, tuple))))
        if mal_active and not own_mal and item.get("kind") != "movie":
            m = self.sk._matches.get(path) or {}
            ids = ((m.get("show") or {}).get("ids") or {})
            own_mal = bool(self.tr._isSimklAnime(_id(ids.get("simkl") or ids.get("simkl_id"))))
        if own_mal:
            known = {}
            for p in self.lib.identityPaths(path):
                at = self.mal.look(p, ask=False)
                if isinstance(at, (tuple, list)) and at and _id(at[0]) > 0:
                    t = self._provider(-_id(at[0]), "anime", p)
                    if t and t["status"] in ("watching", "on_hold", "plan_to_watch"):
                        known[t["key"]] = t
            if known:
                return list(known.values())
            at = self.mal.look(path, ask=False)
            if isinstance(at, (tuple, list)) and at and _id(at[0]) > 0:
                t = self._provider(-_id(at[0]), "anime", path, title, year)
                if t:
                    return [t]
            return [local] if local else []
        # The exact scoped manual identity is strongest. A file/manual
        # provider match may supply an ID; title-only fallback cannot.
        exact = self.lib.providerIdentity(path) or {}
        eid, ekind = _id(exact.get("id")), exact.get("kind")
        if eid > 0 and ekind in KINDS:
            t = self._provider(eid, ekind, path, exact.get("title"), exact.get("year"))
            return [t] if t else []
        m = self.sk._matches.get(path) or {}
        k = "movies" if item.get("kind") == "movie" else item.get("category", "tv")
        k = m.get("catalog_kind") or k
        if k in KINDS and m.get("_goodmpv_match") in ("manual", "file"):
            node = m.get("movie" if k == "movies" else "show") or {}
            ids = node.get("ids") or {}
            values = [_id(ids[n]) for n in ("simkl", "simkl_id") if ids.get(n)]
            if values and values[0] > 0 and all(v == values[0] for v in values):
                t = self._provider(values[0], k, path, node.get("title"), node.get("year"))
                if t:
                    return [t]
        return [local] if local else []

    def _held(self, t):
        if t["native"] and t["status"] == "dropped":
            return False
        return (bool(t["native"] and t["status"] == HELD[t["provider"]]) or
                (self.records.get(t["key"], {}).get("mode") == "local" and
                 (bool(t["sid"]) or self._validLocal(self.records[t["key"]]))))

    def _ready(self, t):
        if not t["native"]:
            return True
        if t["provider"] == "simkl":
            return self.sk.property("connected") and bool(t["account"])
        return self.mal.property("active") and self.mal.property("connected") and bool(t["account"])

    def _record(self, t, mode, prior):
        # Raw path is necessary only for a local scope. Provider overlays can
        # resolve their exact ID; the selected local group helps local cards.
        return {**{k: t[k] for k in ("provider", "account", "sid", "kind", "title", "year", "path", "localId")},
                "mode": mode, "priorStatus": prior, "scope": t.get("scope", ""),
                "stamp": self._stamp(t["path"]) if not t["sid"] else []}

    def _resume(self, t):
        rec = self.records.get(t["key"], {})
        if rec.get("mode") == "local":
            return rec.get("priorStatus", "")
        p = rec.get("priorStatus")
        return p if p in NATIVE.get(t["provider"], set()) and p != HELD.get(t["provider"]) else "watching"

    def info(self, path, sid, kind):
        ts = self._targets(path, sid, kind)
        if not ts:
            return dict(held=False, available=False, busy=False, local=False, error="", label="On hold")
        flags = [self._held(t) for t in ts]
        held = all(flags)
        local = all(not t["native"] or self.records.get(t["key"], {}).get("mode") == "local" for t in ts)
        resumes = {self._resume(t) for t in ts if self._held(t)}
        resume = next(iter(resumes)) if len(resumes) == 1 else ""
        resume_label = LABELS.get(resume, "Previous list") if len(resumes) <= 1 else "Previous lists"
        return dict(held=held, mixed=any(flags) and not held, count=len(ts),
                    available=all(self._ready(t) for t in ts), local=local,
                    busy=any(t["key"] in self.busy for t in ts),
                    error=next((self.errors[t["key"]] for t in ts if t["key"] in self.errors), ""),
                    resumeStatus=resume, resumeLabel=resume_label, label="Resume" if held else "On hold")

    def toggle(self, path, sid, kind, title="", year=0):
        ts = self._targets(path, sid, kind, title, year)
        if not ts or not all(self._ready(t) for t in ts) or self.busy:
            return False
        resume = all(self._held(t) for t in ts)
        todo = [t for t in ts if self._held(t) == resume]
        for t in todo:
            self.busy.add(t["key"])
            self.errors.pop(t["key"], None)
        self._changed()

        def advance():
            if not todo:
                self._changed()
                return
            t = todo.pop(0)
            key, provider = t["key"], t["provider"]

            def finish(ok, error=""):
                self.busy.discard(key)
                if not ok:
                    self.errors[key] = error or "Could not confirm the On Hold change."
                    # A multi-entry selection may have already succeeded in
                    # earlier entries. Stop rather than compound a failure.
                    for other in todo:
                        self.busy.discard(other["key"])
                    todo.clear()
                self._changed()
                advance()

            rec = self.records.get(key, {})
            if rec.get("mode") == "local" and resume:
                ok = self._put(key)
                if ok:
                    _log("simkl", "Removed local On Hold flag.")
                finish(ok, "" if ok else "Could not save the local On Hold list.")
                return
            if not t["native"]:
                ok = self._put(key, None if resume else self._record(t, "local", t["status"]))
                if ok:
                    _log("simkl", "Removed local On Hold flag." if resume else "Saved local On Hold flag.")
                finish(ok, "" if ok else "Could not save the local On Hold list.")
                return
            # A new account must not receive a status update intended for
            # an earlier account when a multi-season operation continues.
            if self._account(provider) != t["account"]:
                finish(False, "Account changed. Refresh and try again.")
                return
            after = self._resume(t) if resume else HELD[provider]
            if not resume and not self._put(key, self._record(t, "native_prior", t["status"])):
                finish(False, "Could not save the previous list status.")
                return

            def done(ok, error):
                if ok and resume and not self._put(key):
                    # The provider confirmed success; the dormant prior
                    # remains harmless and will be replaced on the next hold.
                    finish(True)
                else:
                    finish(ok, error)

            accepted = (self.sk.setHoldListStatus(t["sid"], t["kind"], t["status"], after, done)
                        if provider == "simkl" else
                        self.mal.setHoldListStatus(-t["sid"], t["status"], after, done))
            if not accepted:
                if not resume:
                    self._put(key, rec or None)
                finish(False, "The account list is busy or changed. Refresh and try again.")

        advance()
        return True

    def localEntries(self):
        out = []
        for key, rec in self.records.items():
            if rec.get("mode") != "local" or rec.get("kind") not in KINDS:
                continue
            row = dict(rec, local=True)
            provider = row.get("provider")
            account = row.get("account")
            if provider and account and account != self._account(provider):
                continue
            if not row.get("sid"):
                # Re-resolve the exact physical scope; never return a stale
                # group id after deletion/reclassification or guess by title.
                if not self._validLocal(row):
                    continue
            else:
                p = row.get("path", "")
                if p not in self.lib._byPath:
                    row["path"], row["localId"] = "", ""
                else:
                    # Revalidate the association after a rematch. Provider
                    # entry itself remains exact and may be shown remotely.
                    ts = self._targets(p, row["sid"], row["kind"])
                    if any(t["key"] == key for t in ts):
                        row["localId"] = self.lib.groupIdFor(p)
                    else:
                        row["path"], row["localId"] = "", ""
            row["gid"] = row.get("localId", "")
            row.pop("scope", None)
            row.pop("stamp", None)
            row.pop("account", None)
            out.append(row)
        return out
