"""Explicit Library-only watched catch-up plans. No playback hooks.

Plan from the current authenticated Library group and exact cached provider
episode evidence, not from UI-supplied rows or title searches. An option
contains only currently unwatched, known available regular episodes.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import datetime as dt
import secrets
import time

from .rename_guard import rename_pending
from .console import log as _log


@dataclass(frozen=True)
class Episode:
    season: int
    episode: int
    provider: str = ""
    sid: int = 0
    provider_season: int = 0
    provider_episode: int = 0
    paths: tuple = ()
    watched: bool = False

    @property
    def code(self):
        return f"S{self.season:02d}E{self.episode:02d}"


OPTIONS = (
    ("only", "Mark only this episode"),
    ("previous", "Mark all previous episodes through this one"),
    ("season", "Mark previous episodes in this season through this one"),
    ("all", "Mark all known aired episodes watched"),
)


def number(value):
    if isinstance(value, bool):
        return 0
    try:
        n = int(value)
        return n if n > 0 and n <= 100000 and str(value).strip() == str(n) else 0
    except (TypeError, ValueError, OverflowError):
        return 0


def plan_options(episodes, current):
    """Only exact, unique regular episode rows; no synthesized missing numbers."""
    if not current or current.watched:
        return {}
    rows = sorted((e for e in episodes if not e.watched and e.season > 0 and e.episode > 0),
                  key=lambda e: (e.season, e.episode))
    here = (current.season, current.episode)
    earlier = [e for e in rows if (e.season, e.episode) < here]
    return {
        "only": (current,),
        "previous": tuple(earlier + [current]),
        "season": tuple([e for e in earlier if e.season == current.season] + [current]),
        "all": tuple(rows),
    } if earlier else {"only": (current,)}


def known_aired(raw, *, mal=False, entry=None, now=None):
    """A contradictory future date wins over a flag. MAL's old synthesized
    rows without reliable airing evidence must not authorize a bulk write."""
    from .showinfo import _when
    from .premiere_shelf import placeholder_title
    now = now or dt.datetime.now().astimezone()
    date = raw.get("date")
    if date and not isinstance(date, str):
        return False
    when = _when(date)
    if date and when is None:
        return False
    if when is not None:
        return when <= now and (mal or raw.get("aired") is not False)
    if raw.get("aired") is not True:
        return False
    if not mal:
        # The provider can flag a future, undated TBA episode as aired.
        # Keep legitimate historical no-date rows, but never send this
        # known placeholder in an explicit/bulk watch-history request.
        return not placeholder_title(raw)
    if raw.get("airKnown") is True:
        return True
    if not entry or entry.get("air") != "finished_airing":
        return False
    n, total = number(raw.get("malEp")), number(entry.get("total"))
    return bool(n and total and n <= total)


def _match_identity(match, sid, kind):
    from .showinfo import _ids_match, _provider_ids, _catalog_kind
    if not isinstance(match, dict):
        return None
    show = match.get("show")
    if not isinstance(show, dict) or not _ids_match(_provider_ids(show), str(sid), require=True):
        return None
    actual = _catalog_kind(match.get("catalog_kind") or show.get("type") or show.get("catalog_kind"))
    if actual and actual != kind:
        return None
    if match.get("_goodmpv_match") not in ("manual", "file"):
        return None
    ep = match.get("episode") or {}
    s, n = number(ep.get("season")), number(ep.get("episode"))
    return (s, n) if s and n else None


def history_body(rows):
    shows = defaultdict(lambda: defaultdict(set))
    for row in rows:
        if row.provider == "simkl":
            shows[row.sid][row.provider_season].add(row.provider_episode)
    return {"shows": [{"ids": {"simkl": sid}, "seasons": [
        {"number": s, "episodes": [{"number": n} for n in sorted(nums)]}
        for s, nums in sorted(seasons.items())]}
        for sid, seasons in sorted(shows.items())]}


def confirmed_simkl(result, count):
    """A count-only partial response cannot identify which episodes succeeded."""
    if not isinstance(result, dict) or count <= 0:
        return False
    missing = result.get("not_found")
    if isinstance(missing, dict) and any(missing.values()) or missing and not isinstance(missing, dict):
        return False
    total = 0
    for key in ("added", "existing", "already_exists", "already_exist"):
        v = result.get(key)
        if v is None:
            continue
        if not isinstance(v, dict):
            return False
        n = v.get("episodes", 0)
        if isinstance(n, bool) or not isinstance(n, int) or n < 0:
            return False
        total += n
    return total == count


class ManualWatch:
    def __init__(self, owner):
        self.o = owner
        self.pending = None
        self.busy = False

    @property
    def lib(self):
        return self.o._lib

    def _identity(self):
        sk, mal = self.o._sk, self.o._mal
        return (sk._readIdentity() if self.o._skOn() else None,
                (mal._acct, mal._cid(), mal._user()) if self.o._malOn() else None)

    def _local(self, group):
        item = self.lib._find(group) if group else None
        if not item or "eps" not in item or item.get("category") not in ("tv", "anime"):
            return None, []
        files = []
        for f in item.get("eps") or []:
            p = f.get("path")
            if (f.get("kind") == "episode" and p and not rename_pending(self.lib, p)
                    and self.lib.groupIdFor(p) == group and number(f.get("season")) and number(f.get("episode"))):
                files.append(f)
        return item, files

    def _mal_doc(self, item, anchor, sid):
        if sid >= 0 or not self.o._malOn():
            return None
        main = -sid
        if item:
            try:
                base = self.o._mal.baseFor(item["title"], anchor)
            except Exception:
                return None
            if not base or number(base.get("mal")) != main:
                return None
            doc = self.o._load(f"all-{main}")
        else:
            doc = self.o._load(str(sid))
        if not isinstance(doc, dict) or number(((doc.get("show") or {}).get("ids") or {}).get("mal")) != main:
            return None
        valid = set()
        for group in doc.get("groups") or []:
            if group.get("sure") is not True:
                return None
            s = number(group.get("n"))
            for part in group.get("parts") or []:
                mid = number(part.get("mal"))
                if s and mid:
                    valid.add((s, mid))
        if not valid and not item:
            # Exact older single-entry cache, no sequel/cour inference.
            raw_rows = doc.get("eps") or []
            seasons = {number(e.get("season")) for e in raw_rows if isinstance(e, dict)}
            if (raw_rows and len(seasons) == 1 and 0 not in seasons and
                    all(number(e.get("mal")) == main for e in raw_rows)):
                valid = {(next(iter(seasons)), main)}
        if not valid or not any(mid == main for _, mid in valid):
            return None
        return doc, valid

    def _simkl_doc(self, item, anchor, sid, kind):
        from .showinfo import _verified_selected_doc
        if sid <= 0 or kind not in ("tv", "anime") or not self.o._skOn():
            return None
        if kind == "anime" and (self.o._malOn() or not self.o._st.get("skAnime")):
            return None
        if item:
            actual, exact = self.o._idFor(item["title"], anchor, with_evidence=True)
            if not exact or actual != sid or self.o._tr.ownsMal(anchor):
                return None
        year = (item or {}).get("year") or 0
        doc = _verified_selected_doc(self.o._load(sid), sid, kind, year)
        return doc or _verified_selected_doc(self.o._catalog_cached(sid,kind),sid,kind,year)

    def _collect(self, ctx):
        group, sid, kind, path, season, episode = ctx
        item, files = self._local(group)
        if group and not item:
            raise ValueError("This library detail is no longer available.")
        anchor = ((item or {}).get("eps") or [{}])[0].get("path", "")
        actual_file = next((f for f in files if f.get("path") == path), None)
        if path and (not actual_file or (number(actual_file.get("season")), number(actual_file.get("episode"))) != (season, episode)):
            raise ValueError("This episode is no longer in the selected library group.")
        if not season or not episode:
            raise ValueError("Only regular episodes can be marked here.")
        rows, future, duplicates, placeholders = {}, set(), set(), set()
        if sid < 0:
            md = self._mal_doc(item, anchor, sid)
            if md:
                doc, valid = md
                for raw in doc.get("eps") or []:
                    if not isinstance(raw,dict) or raw.get("type") not in (None, "episode"):
                        continue
                    sn, en, mid, mep = (number(raw.get(k)) for k in ("season","episode","mal","malEp"))
                    if not sn or not en or not mep or (sn, mid) not in valid:
                        continue
                    k = (sn, en)
                    if k in rows or k in future:
                        duplicates.add(k)
                        continue
                    if not known_aired(raw, mal=True, entry=self.o._mal.entries.get(mid)):
                        future.add(k)
                        continue
                    rows[k] = Episode(sn, en, "mal", mid, 1, mep, (),
                                      mep in self.o._mal.watchedOf(mid))
        elif sid > 0:
            doc = self._simkl_doc(item, anchor, sid, kind)
            if doc:
                remap = self.o._remap(anchor, doc) if item else {}
                seen = {tuple(x) for x in (self.o._remote.get(sid) or {}).get("watched") or []
                        if isinstance(x, (tuple, list)) and len(x) == 2}
                raw_eps = doc.get("eps") or []
                implicit_one = kind == "anime" and not any(number(e.get("season")) > 1 for e in raw_eps if isinstance(e,dict))
                for raw in raw_eps:
                    if not isinstance(raw, dict) or raw.get("type") not in (None, "episode"):
                        continue
                    sk = number(raw.get("season")) or (1 if implicit_one and raw.get("season") is None else 0)
                    en = number(raw.get("episode"))
                    sn = number(remap.get(sk, sk))
                    if not sn or not sk or not en:
                        continue
                    k = (sn, en)
                    if k in rows or k in future:
                        duplicates.add(k)
                        continue
                    if not known_aired(raw):
                        from .premiere_shelf import placeholder_title
                        if not raw.get("date") and placeholder_title(raw):
                            placeholders.add(k)
                        future.add(k)
                        continue
                    rows[k] = Episode(sn, en, "simkl", sid, sk, en, (), (sk, en) in seen)
        for k in duplicates:
            rows.pop(k, None)
        # Distinct page rows must never address the same provider episode.
        by_target = defaultdict(list)
        for k, r in rows.items():
            by_target[(r.provider,r.sid,r.provider_season,r.provider_episode)].append(k)
        for keys in by_target.values():
            if len(keys) != 1:
                duplicates.update(keys)
                for k in keys:
                    rows.pop(k, None)
        if not group and not rows:
            raise ValueError("Exact released episode details aren't available.")
        local_counts = defaultdict(int)
        for f in files: local_counts[(number(f["season"]),number(f["episode"]))] += 1
        for f in files:
            p = f["path"]
            k = number(f["season"]), number(f["episode"])
            if k in duplicates:
                continue
            if k in future:
                # The remote placeholder is not an aired episode. An actual
                # indexed local file is still an explicit local-watch target,
                # never a reason to write the unverified remote history.
                if k in placeholders and local_counts[k] == 1:
                    rows[k] = Episode(k[0],k[1],paths=(p,),watched=self.lib.isWatched(p))
                elif k in placeholders and p == path and not self.lib.isWatched(p):
                    only = Episode(k[0],k[1],paths=(p,))
                    return [only],only
                continue
            row = rows.get(k)
            matched = False
            owns = self.o._tr.ownsMal(p)
            if row and row.provider == "mal" and owns:
                at = self.o._mal.look(p, ask=False)
                matched = at == (row.sid, row.provider_episode)
            elif row and row.provider == "simkl" and not owns:
                m = self.o._sk._picked(p) or self.o._sk._matches.get(p)
                matched = (_match_identity(m,row.sid,kind) == (row.provider_season,row.provider_episode)
                           and self.o._sk._tracks(p))
            elif row and not row.provider:
                matched = True
            if local_counts[k] > 1 and (row is None or not row.provider):
                if p == path and not self.lib.isWatched(p):
                    only = Episode(k[0],k[1],paths=(p,))
                    return [only],only
                continue
            if row and matched:
                # A local watch must not falsely mark remote history. Local
                # history is included, but no duplicate remote write if the
                # exact provider episode already has a tick.
                rows[k] = Episode(row.season,row.episode,row.provider,row.sid,row.provider_season,
                                  row.provider_episode,tuple(sorted(set(row.paths+(p,)))),
                                  row.watched or self.lib.isWatched(p))
            elif row is None:
                # Local file is a known playable episode when catalog data
                # isn't available. Preserve a verified MAL file mapping even
                # if a selected Simkl metadata page belongs to MAL tracking.
                at = self.o._mal.look(p, ask=False) if owns else None
                if isinstance(at, (tuple,list)) and len(at)==2 and number(at[0]) and number(at[1]):
                    mid,mep = int(at[0]),int(at[1])
                    rows[k] = Episode(k[0],k[1],"mal",mid,1,mep,(p,),
                                      self.lib.isWatched(p) or mep in self.o._mal.watchedOf(mid))
                else:
                    rows[k] = Episode(k[0],k[1],paths=(p,),watched=self.lib.isWatched(p))
            elif p == path:
                # An ambiguous local/provider mapping is never used for a
                # batch; explicit local history still works for this file.
                if self.lib.isWatched(p):
                    raise ValueError("This episode is already watched.")
                local_only = Episode(k[0],k[1],paths=(p,))
                return [local_only],local_only
        exact_targets = defaultdict(list)
        for k,r in rows.items():
            if r.provider:
                exact_targets[(r.provider,r.sid,r.provider_season,r.provider_episode)].append(k)
        for keys in exact_targets.values():
            if len(keys)>1:
                if (season,episode) in keys and path and not self.lib.isWatched(path):
                    current=Episode(season,episode,paths=(path,))
                    return [current],current
                for k in keys:
                    rows.pop(k,None)
        current = rows.get((season,episode))
        if not current or (path and path not in current.paths):
            raise ValueError("The selected episode is unreleased, ambiguous, or unavailable.")
        if current.watched:
            if path and not self.lib.isWatched(path):
                # Remote history (or another local version) already confirms
                # this logical episode. Only update the selected local copy.
                local_only = Episode(season,episode,paths=(path,))
                return [local_only],local_only
            raise ValueError("This episode is already watched.")
        return list(rows.values()),current

    def request(self, group, sid, kind, path, season, episode):
        if self.busy:
            return {"error":"A watched update is already in progress."}
        self.pending = None
        try:
            ctx = (str(group or ""),int(sid),str(kind or ""),str(path or ""),number(season),number(episode))
            rows,current = self._collect(ctx)
            opts = plan_options(rows,current)
            if not opts:
                raise ValueError("This episode is already watched.")
            token = secrets.token_urlsafe(16)
            self.pending = (token,ctx,self._identity(),opts)
            if len(opts)==1:
                return {"submitted":self.apply(token,"only")}
            return {"token":token,"code":current.code,"options":[
                {"id":key,"label":label,"count":len(opts[key])} for key,label in OPTIONS],
                "mal":any(e.provider=="mal" for e in rows),
                "localOnly":not any(e.provider for e in rows),
                "hasLocalOnly":any(not e.provider for e in rows)}
        except (ValueError,TypeError,KeyError,OverflowError) as e:
            self.pending=None
            return {"error":str(e) or "Couldn't verify these episodes."}

    def cancel(self, token):
        if self.pending and self.pending[0] == token:
            self.pending = None

    def _local_mark(self, paths):
        n = 0
        for p in dict.fromkeys(paths):
            if (not rename_pending(self.lib,p) and self.lib.groupIdFor(p) and
                    self.lib.item(p).get("kind")=="episode" and not self.lib.isWatched(p)):
                self.lib.setWatched(p,True)
                n += 1
        return n

    def apply(self, token, option):
        if self.busy or not self.pending or self.pending[0] != token:
            return False
        _,ctx,identity,previous = self.pending
        self.pending=None
        if option not in previous or identity != self._identity():
            self.o.manualWatchResult.emit("Episode selection or account changed. Click again.")
            return False
        try:
            rows,current = self._collect(ctx)
            current_plan = plan_options(rows,current)
            chosen = previous[option]
            if tuple(current_plan.get(option) or ()) != chosen:
                raise ValueError("Episode progress changed. Click again to refresh the choices.")
        except (ValueError,TypeError,KeyError,OverflowError) as e:
            self.o.manualWatchResult.emit(str(e))
            return False
        local = [p for r in chosen if not r.provider for p in r.paths]
        sk_rows = [r for r in chosen if r.provider == "simkl"]
        mal_rows = [r for r in chosen if r.provider == "mal"]
        sk = self.o._sk
        if sk_rows and (sk._flushing or sk._holdActionBusy or sk._queue or identity[0] != sk._readIdentity()
                        or not self.o._skOn()):
            self.o.manualWatchResult.emit("Simkl is updating. Wait for sync, then try again.")
            return False
        # MAL's count advances through skipped episodes too. Never advance
        # over an episode whose release isn't known, even for Current only.
        known = defaultdict(set)
        for r in rows:
            if r.provider == "mal":
                known[r.sid].add(r.provider_episode)
        for r in mal_rows:
            entry = self.o._mal.entries.get(r.sid) or {}
            count = number(entry.get("count"))
            if any(n not in known[r.sid] for n in range(count+1,r.provider_episode+1)):
                self.o.manualWatchResult.emit("MyAnimeList cannot safely advance through unverified episodes. Wait for exact airing information.")
                return False
        if mal_rows:
            # Exact provider entry + relative episode only. Existing MAL
            # queue maintains local holes for the service's numeric counter.
            accepted = self.o._mal.sendManualEpisodes([(r.sid,r.provider_episode) for r in mal_rows])
            if accepted != len(mal_rows):
                self.o.manualWatchResult.emit("Could not queue the exact MyAnimeList updates. Retry after refreshing.")
                return False
            self._local_mark([p for r in mal_rows for p in r.paths])
        if local:
            self._local_mark(local)
        if not sk_rows:
            self.o._bump()
            self.o.manualWatchResult.emit(f"{len(chosen)} episode(s) " +
                ("queued on MyAnimeList. It stores a watched count; GoodMPV remembers unselected gaps." if mal_rows else "marked watched in your library."))
            _log("library", f"Manual watched selection: {len(chosen)} known episodes ({'MAL queued' if mal_rows else 'local'}).")
            return True

        body = history_body(sk_rows)
        cid, _, tok = identity[0]
        self.busy=True
        sk._holdActionBusy=True
        self.o._bump()
        _log("simkl", f"Manual watched selection: sending {len(sk_rows)} exact episodes.")
        def done(result):
            self.busy=False
            sk._holdActionBusy=False
            same = self._identity()[0] == identity[0]
            verified = confirmed_simkl(result,len(sk_rows)) if not isinstance(result,Exception) else False
            if same:
                if verified:
                    for r in sk_rows:
                        self.o._addSeen(r.sid,r.provider_season,r.provider_episode)
                    self._local_mark([p for r in sk_rows for p in r.paths
                                      if self.lib.groupIdFor(p)==ctx[0]])
                    self.o._makeLists()
                    extra = f" {len(chosen)-len(sk_rows)} other episode(s) saved/queued." if len(chosen)>len(sk_rows) else ""
                    self.o.manualWatchResult.emit(f"{len(sk_rows)} episode(s) confirmed watched on Simkl."+extra)
                else:
                    extra = f" {len(chosen)-len(sk_rows)} other episode(s) were saved/queued." if len(chosen)>len(sk_rows) else ""
                    self.o.manualWatchResult.emit("Simkl did not confirm all episodes. Refreshing history; unconfirmed ticks were not applied."+extra)
                sk.pullWatched()
                sk.flush()
            else:
                self.o.manualWatchResult.emit("The Simkl account changed; its previous update was not applied to this library.")
            _log("simkl", f"Manual watched selection: {'confirmed' if verified and same else 'not fully confirmed'} ({len(sk_rows)} episodes).")
            self.o._bump()
        from .showinfo import _request
        self.o._bg(lambda: _request("POST","/sync/history",cid,tok,body),done)
        return True
