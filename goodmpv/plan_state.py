"""Explicit status-only Plan to Watch changes. Never record a watch event or
invent progress for a newly enrolled title.
"""
from .hold_state import _id
from .rename_guard import rename_pending
from .simkl_budget import budget

KINDS = {"tv", "anime", "movies"}
PLAN = {"simkl": "plantowatch", "mal": "plan_to_watch"}
ALLOWED = {"simkl": {"", "watching", "hold", "dropped", "plantowatch"},
           "mal": {"", "watching", "on_hold", "dropped", "plan_to_watch"}}


class PlanState:
    def __init__(self, tracker):
        self.tr = tracker
        self.hold = tracker._hold
        self.lib, self.sk, self.mal = tracker._lib, tracker._sk, tracker._mal
        self.catalog = lambda sid, kind: None
        self.active = None
        self.errors = {}
        self.waiting = {}

    @staticmethod
    def _simkl_id(node):
        ids = (node or {}).get("ids") or {}
        vals = [_id(ids[k]) for k in ("simkl", "simkl_id") if ids.get(k)]
        return vals[0] if vals and vals[0] > 0 and all(v == vals[0] for v in vals) else 0

    def _resolve(self, path, sid, kind):
        # Return signed provider ID, exact typed kind, verified new-add proof.
        if path:
            item = self.lib._byPath.get(path)
            if not item or rename_pending(self.lib, path) or not self.hold._scope(path):
                return None
            exact = self.lib.providerIdentity(path) or {}
            m = self.sk._matches.get(path) or {}
            local_kind = "movies" if item.get("kind") == "movie" else item.get("category", "tv")
            node = m.get("movie") or m.get("show") or {}
            typed = {"show": "tv", "tv": "tv", "anime": "anime",
                     "movie": "movies", "movies": "movies"}.get(node.get("type"))
            if node.get("anime_type"):
                typed = "anime"
            candidate_kind = exact.get("kind") or m.get("catalog_kind") or typed or local_kind
            at = self.mal._known.get(path)
            own_mal = self.mal.property("active") and (candidate_kind == "anime" or
                      isinstance(at, (tuple, list)) or
                      self.tr._isSimklAnime(self._simkl_id(m.get("show"))))
            if own_mal:
                # Already established file identity only. Never initiate a
                # title lookup or broaden this write to unrelated seasons.
                mid = _id(at[0]) if isinstance(at, (tuple, list)) and at else 0
                return (-mid, "anime", True) if mid > 0 else None
            if (local_kind == "movies" and self.mal.property("active") and
                    self.tr._st.get("skAnime") and path not in self.mal._known):
                return None
            if _id(exact.get("id")) > 0 and exact.get("kind") in KINDS:
                return (_id(exact["id"]), exact["kind"], True)
            if m.get("_goodmpv_match") not in ("file", "manual") or candidate_kind not in KINDS:
                return None
            sid = self._simkl_id(m.get("movie" if candidate_kind == "movies" else "show"))
            return (sid, candidate_kind, True) if sid else None

        sid = _id(sid)
        if not sid or kind not in KINDS or sid < 0 and kind != "anime":
            return None
        if sid < 0:
            return (sid, "anime", False) if self.mal.holdEntry(-sid) else None
        doc = self.catalog(sid, kind)
        if kind == "anime" and self.mal.property("active"):
            # MAL is the single tracking owner; only a verified catalogue's
            # exact MAL ID may be used, never a name-based cross-provider guess.
            ids = ((doc or {}).get("show") or {}).get("ids") or {}
            mids = [_id(ids[k]) for k in ("mal", "mal_id") if ids.get(k)]
            return (-mids[0], "anime", True) if mids and mids[0] > 0 and all(v == mids[0] for v in mids) else None
        return (sid, kind, bool(doc)) if doc or self.sk.holdEntry(sid, kind) else None

    def _target(self, path, sid, kind):
        selected = self._resolve(path, sid, kind)
        if not selected:
            return None
        sid, kind, proof = selected
        provider = "simkl" if sid > 0 else "mal"
        account = self.hold._account(provider)
        row = self.sk.holdEntry(sid, kind) if sid > 0 else self.mal.holdEntry(-sid)
        return dict(key=(provider, account, sid, kind), sid=sid, kind=kind,
                    account=account, provider=provider, status=str((row or {}).get("status") or ""),
                    row=row, proof=proof, path=path)

    def _holdKeys(self, t):
        provider, account, sid, kind = t["key"]
        possible = {f"{provider}:{account or 'profile'}:{kind}:{sid}",
                    f"{provider}:profile:{kind}:{sid}"}
        p = t["path"]
        if p:
            local = self.hold._local(p, self.lib._byPath.get(p, {}), self.hold._scope(p))
            if local:
                rec = self.hold.records.get(local["key"])
                if rec and self.hold._validLocal(rec):
                    possible.add(local["key"])
        return possible & self.hold.records.keys()

    def _clearHold(self, t):
        keys = self._holdKeys(t)
        return not keys or self.hold._save({k: v for k, v in self.hold.records.items() if k not in keys})

    def _why(self, t):
        if not t:
            return "Waiting for an exact provider match."
        provider, account, sid, kind = t["key"]
        svc = self.sk if sid > 0 else self.mal
        if not account or not svc.property("connected"):
            return "Connect the tracking account to change its list status."
        if t["status"] == "completed":
            return "Already completed; this action will not change completed watch history."
        # Single-session films already watched must not be implicitly
        # un-watched by placing them on a different list.
        row = t["row"] or {}
        film = kind == "movies" or any(row.get(k) == "movie" for k in ("type", "animeType", "anime_type"))
        if film and (row.get("lastAt") or row.get("count", 0) or row.get("watched")):
            return "Already watched; this action will not change movie watch history."
        if t["status"] not in ALLOWED[provider]:
            return "The current account status cannot safely be changed."
        if sid > 0 and kind == "movies" and t["status"] not in ("", "dropped", "plantowatch"):
            return "The movie's current list status cannot safely be changed."
        if self.hold.busy or self.active or getattr(svc, "_holdActionBusy", False):
            return "A list change is already being saved."
        if getattr(svc, "_flushing", False) or getattr(svc, "_queue", ()):
            return "Waiting for pending watch-progress changes to finish."
        if sid > 0 and budget.blocked(self.sk._cid(), self.sk._token())[0] > 0:
            return "Simkl request limit reached. Try again after its cooldown."
        if not t["row"]:
            if not t["proof"]:
                return "Waiting for an exact catalogue match."
            if sid > 0:
                if self.sk.remote is None:
                    return "Waiting for the account list to sync."
                if any(sid == self._simkl_id(r) for r in self.sk.remote):
                    return "Conflicting account identity; refresh before changing the list."
            elif not getattr(self.mal, "_at", 0):
                return "Waiting for the account list to sync."
        return ""

    def info(self, path, sid, kind):
        t = self._target(path, sid, kind)
        if not t:
            return dict(available=False, planned=False, busy=False, status="", error="", reason=self._why(t))
        key = t["key"]
        planned = t["status"] == PLAN[t["provider"]]
        if planned:
            self.waiting.pop(key, None)
        elif key in self.waiting:
            # New authoritative snapshot disagrees: never auto-resend.
            if t["row"] or self._snapshotTime(t) > self.waiting[key]:
                self.waiting.pop(key, None)
                self.errors[key] = "Provider confirmed the request, but the refreshed list did not show Plan to Watch. Refresh and try again."
        waiting = key in self.waiting
        busy = self.active == key or waiting
        reason = self._why(t)
        # If durable local-only hold cleanup fails, allow explicit cleanup
        # without repeating a provider write after it confirmed Plan.
        conflict = planned and bool(self._holdKeys(t))
        return dict(available=not reason and not busy and (not planned or conflict),
                    planned=planned and not conflict, busy=busy, waiting=waiting,
                    status=t["status"], error=self.errors.get(key, ""), reason=reason,
                    provider="Simkl" if t["sid"] > 0 else "MyAnimeList")

    def _snapshotTime(self, t):
        return float((getattr(self.sk, "_syncAt", 0) if t["sid"] > 0 else getattr(self.mal, "_at", 0)) or 0)

    def set(self, path, sid, kind):
        t = self._target(path, sid, kind)
        if not t or not self.info(path, sid, kind)["available"]:
            return False
        key = t["key"]
        self.errors.pop(key, None)
        self.active = key
        self.hold._changed()

        def done(ok, error=""):
            if self.active != key:
                return
            if ok and self.hold._account(t["provider"]) != t["account"]:
                ok, error = False, "Account changed before the list change could be confirmed."
            if ok:
                if not self._clearHold(t):
                    self.errors[key] = "Plan status was confirmed, but the local On Hold flag could not be saved. Try again."
                if not t["row"]:
                    self.waiting[key] = self._snapshotTime(t)
            else:
                self.errors[key] = error or "The provider did not confirm Plan to Watch."
            self.active = None
            self.hold._changed()

        if self.hold._account(t["provider"]) != t["account"]:
            done(False, "Account changed before the list change started.")
            return False
        if t["status"] == PLAN[t["provider"]]:
            done(True)
            return True
        if t["sid"] > 0:
            accepted = self.sk.setPlanListStatus(t["sid"], t["kind"], t["status"], done,
                                                verified_add=t["proof"])
        else:
            accepted = self.mal.setPlanListStatus(-t["sid"], t["status"], done,
                                                 verified_add=t["proof"])
        if not accepted:
            done(False, "The account list is busy or changed. Refresh and try again.")
        return bool(accepted)
