"""Exact planned premiere/My List regressions; no live API, account or media."""
import copy
import datetime as dt
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QCoreApplication, QObject
from goodmpv import premiere_shelf as p
from goodmpv.showinfo import ShowInfo

NOW = dt.datetime(2026, 12, 27, 16, tzinfo=dt.timezone(dt.timedelta(hours=3)))
SID = 81001
FIRST = "2026-12-25T20:00:00-05:00"
NEXT = "2027-01-03T20:00:00-05:00"


def item(sid=SID, **kw):
    value = dict(ids={"simkl":sid}, title="Synthetic Tracked Premiere", kind="shows",
                 status="plantowatch", year=2026, total=8, notAired=6, count=0,
                 next="S01E01", watched=[], added="2026-07-02T09:06:37Z", poster="")
    value.update(kw)
    return value


def doc(sid=SID, **kw):
    rows = [dict(type="episode", season=1, episode=i, date=FIRST if i <= 2 else
                 (dt.datetime(2027, 1, 3, 20, tzinfo=dt.timezone(dt.timedelta(hours=-5))) +
                  dt.timedelta(days=(i-3)*7)).isoformat(), aired=i<=2) for i in range(1,9)]
    value = dict(kind="tv", at=0, show=dict(ids={"simkl":sid}, title="Synthetic Tracked Premiere",
                type="show", year=2026), eps=rows)
    value.update(kw)
    return value


def cal(sid=SID, ep=3, when=NEXT, anime=False, season=1, **kw):
    row = dict(ids={"simkl_id":sid}, title="Synthetic Tracked Premiere", date=when,
               episode={"season":season,"episode":ep}, _anime=anime, poster="")
    row.update(kw)
    return row


class Fixture(ShowInfo):
    def __init__(self):
        QObject.__init__(self)
        self._tr=SimpleNamespace(localHoldEntries=lambda: [])
        self._sk=SimpleNamespace(property=lambda _: True)
        self._mal=SimpleNamespace(property=lambda _: False, entries={}, watchedOf=lambda _: [])
        self._lib=SimpleNamespace(_items={"tv":[],"anime":[],"movies":[]}, _byPath={},
                                  _find=lambda _: None, scanning=False)
        self._remote={SID:item()};self._movies={};self._meta={};self._lists={}
        self._mem={SID:doc()};self._calRaw=[cal()];self._ret=[];self._calMovies=[]
        self._rev=0;self._busy=set();self.fetched=[]
    def _fetch(self, sid, kind, **kw):
        self.fetched.append((sid,kind,kw))
    def _holdRows(self):return []


class PremiereProjectionTests(unittest.TestCase):
    def test_released_remote_plan_exact_two_unwatched_and_no_mutation(self):
        it=item();original=copy.deepcopy(it)
        linked=p.calendar_index([cal()],{SID:it})
        out,at,need=p.project(SID,it,linked[SID],doc(),None,NOW)
        self.assertEqual(p.provider_count(out),2)
        self.assertEqual(out["next"],"S01E01")
        self.assertEqual(out["status"],"plantowatch")
        self.assertEqual(it,original)
        self.assertFalse(need)
        self.assertEqual(at,p.timestamp(FIRST).timestamp())

    def test_stale_account_counts_are_display_only(self):
        it=item(notAired=8,next="")
        out,_,_=p.project(SID,it,[],doc(),None,NOW)
        self.assertEqual((p.provider_count(out),out["next"]),(2,"S01E01"))
        self.assertEqual(it["notAired"],8)

    def test_future_release_overrides_stale_aired_and_bad_account_count(self):
        e=doc();e["eps"][0]["date"]=NEXT;e["eps"][1]["date"]=NEXT
        self.assertIsNone(p.project(SID,item(notAired=0),[],e,None,NOW)[0])
        self.assertIsNone(p.timestamp("2026-12-27"))
        self.assertIsNone(p.timestamp("2026-12-27T10:00:00"))

    def test_complete_exact_document_caps_future_count(self):
        out,_,_=p.project(SID,item(notAired=0),[],doc(),None,NOW)
        self.assertEqual(p.provider_count(out),2)

    def test_historical_plan_backlog_not_promoted(self):
        old=item(year=2012,added="2026-12-10T10:00:00Z")
        d=doc(eps=[dict(type="episode",season=1,episode=1,date="2012-01-01T10:00:00Z",aired=True)])
        self.assertIsNone(p.project(SID,old,[],d,None,NOW)[0])

    def test_pre_release_tracked_title_keeps_unwatched_premiere(self):
        old=item(added="2025-12-01T00:00:00Z")
        d=doc(eps=[dict(type="episode",season=1,episode=1,date="2026-02-01T10:00:00Z",aired=True)])
        self.assertIsNotNone(p.project(SID,old,[],d,None,NOW)[0])

    def test_calendar_past_schedule_alone_not_confirmation(self):
        it=item(total=8,notAired=8,next="")
        rows=p.calendar_index([cal(ep=1,when=FIRST)],{SID:it})[SID]
        out,_,need=p.project(SID,it,rows,None,None,NOW)
        self.assertIsNone(out);self.assertTrue(need)
        out,_,need=p.project(SID,item(),rows,None,None,NOW)
        self.assertEqual(out["next"],"S01E01");self.assertEqual(p.provider_count(out),2)

    def test_calendar_exact_id_type_and_conflict(self):
        it=item()
        rows=[cal(),cal(anime=True),cal(sid=SID+1),cal(ids={"simkl_id":SID,"simkl":SID+2}),
              cal(ep=1,when="2026-12-25"),cal(ep=1,season=0)]
        self.assertEqual(len(p.calendar_index(rows,{SID:it})[SID]),1)
        self.assertIsNone(p.project(SID+1,it,[],doc(),None,NOW)[0])

    def test_exact_meta_only_with_identity(self):
        meta={"premiereIdentity":[SID,"tv",2026],"premiereAt":FIRST}
        self.assertIsNotNone(p.verified_meta_date(meta,SID,"tv",2026))
        self.assertIsNone(p.verified_meta_date(meta,SID+1,"tv",2026))
        self.assertIsNone(p.verified_meta_date(meta,SID,"anime",2026))
        self.assertIsNone(p.verified_meta_date(meta,SID,"tv",2025))
        self.assertIsNone(p.verified_meta_date({"released":FIRST},SID,"tv",2026))
        out,_,_=p.project(SID,item(),[],None,p.verified_meta_date(meta,SID,"tv",2026),NOW)
        self.assertEqual(p.provider_count(out),2)

    def test_watched_and_held_dropped_completed_excluded(self):
        for state in ("hold","on_hold","dropped","completed"):
            self.assertIsNone(p.project(SID,item(status=state),[],doc(),None,NOW)[0])
        self.assertIsNone(p.project(SID,item(count=2,watched=[[1,1],[1,2]]),[],doc(),None,NOW)[0])
        self.assertIsNone(p.project(SID,item(count=0,watched=[[1,1],[1,2]]),[],doc(),None,NOW)[0])
        one,_,_=p.project(SID,item(count=1,watched=[[1,1]]),[],doc(),None,NOW)
        self.assertEqual((p.provider_count(one),one["next"]),(1,"S01E02"))
        self.assertIsNone(p.project(SID,item(kind="anime",animeType="movie"),[],doc(),None,NOW)[0])

    def test_negative_mal_exact_entry(self):
        sid=-45001
        it=item(sid,kind="anime",ids={"simkl":sid,"mal":-sid},next="E01")
        rows=p.calendar_index([cal(sid,ep=1,when=FIRST,anime=True,season=None)],{sid:it})[sid]
        out,_,_=p.project(sid,it,rows,None,None,NOW)
        self.assertEqual((p.provider_count(out),out["next"]),(2,"E01"))
        self.assertIsNone(p.project(sid,it,rows,None,None,NOW,[1,2])[0])
        self.assertEqual(p.calendar_index([cal(sid,ep=1,when=FIRST,anime=False,season=None)],{sid:it}),{})

    def test_watching_unchanged_and_exact_new_episode(self):
        watching=item(status="watching",count=1,watched=[[1,1]],next="S01E02")
        self.assertEqual(p.project(SID,watching,[],None,None,NOW)[0],watching)
        stale=item(status="watching",count=1,notAired=7,watched=[[1,1]],next="S01E03")
        got,_,_=p.project(SID,stale,[],doc(),None,NOW)
        self.assertEqual((p.provider_count(got),got["next"]),(1,"S01E02"))

    def test_showinfo_home_exact_mylist_airing_and_account_plan(self):
        f=Fixture();now=dt.datetime.now().astimezone()
        # Relative dates so actual entrypoint fixture works in any test year.
        past=(now-dt.timedelta(hours=2)).isoformat()
        future=(now+dt.timedelta(days=2)).isoformat()
        f._remote[SID].update(year=now.year,added=(now-dt.timedelta(days=40)).isoformat())
        f._mem[SID]=doc(show=dict(ids={"simkl":SID},title=f._remote[SID]["title"],type="show",year=now.year),
                        eps=[dict(type="episode",season=1,episode=i,date=past if i<=2 else future,aired=i<=2) for i in range(1,9)])
        f._remote[SID+1]=item(SID+1,title="Old Fixture",year=2010,added=(now-dt.timedelta(days=1)).isoformat())
        f._remote[SID+2]=item(SID+2,status="hold")
        f._remote[SID+3]=item(SID+3,status="dropped")
        f._calRaw=[cal(ep=2,when=past),cal(ep=3,when=future)]
        original=copy.deepcopy(f._remote)
        f._makeLists()
        lists=f.lists
        self.assertEqual([(c["sid"],c["cnt"],c["arTarget"]) for c in lists["mylist"]],[(SID,2,"S01E01")])
        self.assertEqual([(c["sid"],c["code"]) for c in lists["airing"]],[(SID,"S01E03")])
        self.assertEqual({c["sid"] for c in lists["plan"]["TV"]},{SID,SID+1})
        self.assertEqual(f._remote,original)

    def test_timer_only_nearest_tracked_future_instant(self):
        f=Fixture()
        class Timer:
            def __init__(self):self.calls=[]
            def start(self,n):self.calls.append(("start",n))
            def stop(self):self.calls.append(("stop",0))
        timer=Timer();f._premiereTimer=timer
        near=(NOW+dt.timedelta(minutes=15)).astimezone(dt.timezone(dt.timedelta(hours=-5)))
        old=NOW-dt.timedelta(hours=1)
        farther=NOW+dt.timedelta(hours=4)
        rows={SID:[(old,(1,1),{}),(farther,(1,3),{}),(near,(1,2),{})],
              SID+1:[(NOW+dt.timedelta(seconds=5),(1,1),{})]}
        f._schedulePremiere(NOW,{SID:item()},rows)
        self.assertEqual(timer.calls[-1],("start",901000))
        f._schedulePremiere(NOW,{SID:item()},{SID:[(farther,(1,3),{})]})
        self.assertEqual(timer.calls[-1],("stop",0))
        f._schedulePremiere(NOW,{SID:item()},{SID:[(old,(1,1),{})]})
        self.assertEqual(timer.calls[-1],("stop",0))

    def test_fetch_budget_and_no_local_rebuild_network(self):
        f=Fixture();f._premiere_needs=[(i,"tv",2026) for i in range(100,110)]
        f._requestPremiereDetails()
        self.assertEqual(len(f.fetched),3)
        f._requestPremiereDetails()
        self.assertEqual(len(f.fetched),3)
        self.assertTrue(all(k["strict"] for _,_,k in f.fetched))


if __name__=="__main__":
    app = QCoreApplication.instance() or QCoreApplication([])
    unittest.main(verbosity=2)
