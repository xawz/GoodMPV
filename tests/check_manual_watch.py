"""Focused Library-only watched planning and exact mock provider writes."""
import datetime as dt
import sys
from pathlib import Path
from unittest.mock import patch
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from goodmpv.manual_watch import ManualWatch,Episode,plan_options,known_aired,confirmed_simkl,history_body

SID=910001
def ep(s,n,**extra):
    return dict(type="episode",season=s,episode=n,aired=True,**extra)
class Signal:
    def __init__(self):self.messages=[]
    def emit(self,msg):self.messages.append(msg)
class Lib:
    def __init__(self):
        self.files=[];self.seen=set();self.writes=[]
    def _find(self,g):return {"id":g,"title":"Fixture","category":"tv","year":2020,"eps":self.files} if g=="g" else None
    def groupIdFor(self,p):return "g" if any(f["path"]==p for f in self.files) else ""
    def item(self,p):return next((f for f in self.files if f["path"]==p),{})
    def isWatched(self,p):return p in self.seen
    def setWatched(self,p,on):assert on;self.writes.append(p);self.seen.add(p)
class SK:
    def __init__(self):
        self._flushing=False;self._holdActionBusy=False;self._queue=[];self._matches={};self.identity=("fixture","acct","synthetic");self.pulls=0
    def _readIdentity(self):return self.identity
    def _tracks(self,p):return True
    def _picked(self,p):return self._matches.get(p)
    def pullWatched(self):self.pulls+=1
    def flush(self):pass
class MAL:
    def __init__(self):self._acct=1;self.entries={};self.seen={};self.jobs=[];self.matches={}
    def _cid(self):return "sentinel-client"
    def _user(self):return "fixture"
    def look(self,p,ask=False):return self.matches.get(p)
    def watchedOf(self,i):return self.seen.get(i,set())
    def sendManualEpisodes(self,targets):self.jobs.extend(targets);return len(targets)
    def baseFor(self,*args):return {"mal":41}
class Owner:
    def __init__(self):
        self._lib=Lib();self._sk=SK();self._mal=MAL();self._tr=self;self._st={"skAnime":True};self.sk=True;self.mal=False
        self._remote={SID:{"watched":[[1,1]]}};self.docs={};self.manualWatchResult=Signal();self.pending=[]
        self.docs[SID]=dict(kind="tv",show=dict(title="Fixture",type="tv",year=2020,ids={"simkl":SID}),eps=[
            ep(1,1),ep(1,2),ep(2,1),ep(2,2),ep(2,3,date="2999-01-01T00:00:00Z"),ep(3,1),
            dict(type="special",season=0,episode=1,aired=True),dict(type="episode",season=3,episode=2,aired=False)])
    def _skOn(self):return self.sk
    def _malOn(self):return self.mal
    def ownsMal(self,p):return self.mal
    def _load(self,k):return self.docs.get(k)
    def _catalog_cached(self,s,k):return None
    def _idFor(self,*a,**kw):return SID,True
    def _remap(self,*a):return {}
    def _makeLists(self):pass
    def _bump(self):pass
    def _addSeen(self,sid,s,n):self._remote[sid]["watched"].append([s,n])
    def _bg(self,fn,cb):
        try:r=fn()
        except Exception as e:r=e
        cb(r)

class TestManualWatch(unittest.TestCase):
    def setUp(self):
        self.o=Owner();self.m=ManualWatch(self.o)
    def request(self,s=2,n=2):return self.m.request("",SID,"tv","",s,n)
    def test_counts_and_exact_simkl_bulk(self):
        r=self.request();self.assertEqual({e["id"]:e["count"] for e in r["options"]},{"only":1,"previous":3,"season":2,"all":4})
        with patch("goodmpv.showinfo._request",return_value={"added":{"episodes":3}}) as req:
            self.assertTrue(self.m.apply(r["token"],"previous"))
        self.assertEqual(req.call_count,1)
        self.assertEqual(req.call_args.args[-1],{"shows":[{"ids":{"simkl":SID},"seasons":[
            {"number":1,"episodes":[{"number":2}]},{"number":2,"episodes":[{"number":1},{"number":2}]}]}]})
        self.assertEqual(set(map(tuple,self.o._remote[SID]["watched"])),{(1,1),(1,2),(2,1),(2,2)})
        self.assertEqual(self.o._sk.pulls,1)
    def test_all_excludes_future_unknown_special_and_duplicate(self):
        self.o.docs[SID]["eps"].append(ep(3,1))
        r=self.request()
        self.assertEqual(r["options"][-1]["count"],3)
        self.m.cancel(r["token"]);self.assertFalse(self.m.apply(r["token"],"all"))
        self.assertIn("error",self.request(2,3))
    def test_current_only_direct_when_no_earlier_and_never_unwatch(self):
        with patch("goodmpv.showinfo._request",return_value={"added":{"episodes":1}}) as req:
            r=self.request(1,2)
            self.assertTrue(r["submitted"]);self.assertEqual(req.call_count,1)
            self.assertIn("error",self.request(1,2));self.assertEqual(req.call_count,1)
    def test_stale_and_account_changed(self):
        r=self.request()
        self.o._remote[SID]["watched"].append([1,2])
        with patch("goodmpv.showinfo._request") as req:
            self.assertFalse(self.m.apply(r["token"],"previous"));req.assert_not_called()
        r=self.request()
        self.o._sk.identity=("fixture","other","new")
        with patch("goodmpv.showinfo._request") as req:
            self.assertFalse(self.m.apply(r["token"],"all"));req.assert_not_called()
    def test_partial_provider_response_never_guesses_ticks(self):
        r=self.request()
        with patch("goodmpv.showinfo._request",return_value={"added":{"episodes":1}}) as req:
            self.assertTrue(self.m.apply(r["token"],"previous"));self.assertEqual(req.call_count,1)
        self.assertEqual(self.o._remote[SID]["watched"],[[1,1]])
        self.assertIn("did not confirm",self.o.manualWatchResult.messages[-1]);self.assertEqual(self.o._sk.pulls,1)
    def test_local_only_and_ambiguous_duplicate(self):
        self.o.sk=False
        self.o._lib.files=[dict(kind="episode",path=p,season=s,episode=n) for p,s,n in [("a",1,1),("b",1,2),("c",2,1),("d",2,2),("dup",2,2)]]
        r=self.m.request("g",0,"tv","c",2,1);self.assertEqual(r["options"][-1]["count"],3)
        with patch("goodmpv.showinfo._request") as req:
            self.assertTrue(self.m.apply(r["token"],"previous"));req.assert_not_called()
        self.assertEqual(self.o._lib.writes,["a","b","c"])
        self.assertTrue(self.m.request("g",0,"tv","d",2,2)["submitted"])
        self.assertNotIn("dup",self.o._lib.seen)
    def test_local_provider_mapping_preserves_duplicate_history(self):
        self.o._lib.files=[dict(kind="episode",path="f",season=2,episode=2)]
        self.o._sk._matches["f"]={"_goodmpv_match":"file","catalog_kind":"tv","show":{"ids":{"simkl":SID}},"episode":{"season":2,"episode":2}}
        r=self.m.request("g",SID,"tv","f",2,2)
        with patch("goodmpv.showinfo._request",return_value={"added":{"episodes":1}}):
            self.assertTrue(self.m.apply(r["token"],"only"))
        self.assertIn("f",self.o._lib.seen)
    def test_MAL_exact_cours_and_unknown_release(self):
        self.o.sk=False;self.o.mal=True
        self.o._mal.entries={41:{"air":"finished_airing","total":2,"count":0},42:{"air":"currently_airing","total":4,"count":0}}
        self.o.docs["-41"]={"show":{"ids":{"mal":41}},"groups":[{"n":1,"sure":True,"parts":[{"mal":41}]},{"n":2,"sure":True,"parts":[{"mal":42}]}],
            "eps":[dict(ep(1,1),mal=41,malEp=1),dict(ep(1,2),mal=41,malEp=2),
                   dict(ep(2,1),mal=42,malEp=1,airKnown=True),dict(ep(2,2),mal=42,malEp=2,airKnown=True),
                   dict(ep(2,3),mal=42,malEp=3),dict(ep(2,4),mal=42,malEp=4,date="2999-01-01T00:00:00Z")]}
        r=self.m.request("",-41,"anime","",2,2);self.assertEqual(r["options"][-1]["count"],4)
        self.assertTrue(self.m.apply(r["token"],"all"));self.assertEqual(self.o._mal.jobs,[(41,1),(41,2),(42,1),(42,2)])
        self.o._mal.jobs.clear();self.o.docs["-41"]["eps"][2]["airKnown"]=False
        r=self.m.request("",-41,"anime","",2,2)
        self.assertFalse(self.m.apply(r["token"],"only"));self.assertEqual(self.o._mal.jobs,[])
    def test_real_mal_batch_advances_each_entry_once_and_preserves_holes(self):
        from goodmpv.mal import Mal,step
        from types import SimpleNamespace
        entries={41:{"count":1,"total":10,"status":"watching","again":False},
                 42:{"count":0,"total":3,"status":"watching","again":False}}
        holes={41:set(),42:set()};puts=[];saves=[];flushed=[]
        fake=SimpleNamespace(entries=entries,_queue=[],_holdActionBusy=False,
            _active=lambda:True,_signedIn=lambda:True,
            watchedOf=lambda i:set(range(1,entries[i]["count"]+1))-holes[i],
            nameOf=lambda i:"Fixture",_write=lambda k,v:saves.append((k,list(v))),
            _overlay=lambda:None,changed=SimpleNamespace(emit=lambda:None))
        def flush():
            flushed.append(True)
            for job in fake._queue:
                i,n=job["mal"],job["ep"]
                entries[i],holes[i],send=step(entries[i],holes[i],"watched",n)
                if send:puts.append((i,send["num_watched_episodes"]))
        fake.flush=flush
        self.assertEqual(Mal.sendManualEpisodes(fake,[(41,3),(41,5),(42,1),(42,2),(42,3)]),5)
        self.assertEqual(puts,[(41,5),(42,3)])
        self.assertEqual(holes,{41:{2,4},42:set()})
        self.assertEqual(fake.watchedOf(41),{1,3,5})
        self.assertEqual(len(saves),1);self.assertEqual(len(flushed),1)
        self.assertEqual(Mal.sendManualEpisodes(fake,[(41,3),(41,6)]),0)
        self.assertEqual(len(saves),1)

    def test_undated_false_aired_placeholder_is_not_a_remote_watch_target(self):
        # Provider regression: future season's placeholder can incorrectly
        # claim aired=True; legitimate undated historical title stays usable.
        self.o.docs[SID]["eps"]=[e for e in self.o.docs[SID]["eps"] if not (e.get("season")==3 and e.get("episode")==1)]
        self.o.docs[SID]["eps"].extend([ep(3,1,title="TBA"),ep(1,3,title="A real historical episode")])
        r=self.request()
        self.assertEqual({x["id"]:x["count"] for x in r["options"]},
            {"only":1,"previous":4,"season":2,"all":4})
        with patch("goodmpv.showinfo._request",return_value={"added":{"episodes":4}}) as req:
            self.assertTrue(self.m.apply(r["token"],"all"))
            self.assertNotIn(3,[s["number"] for show in req.call_args.args[-1]["shows"] for s in show["seasons"]])
            self.assertIn("error",self.request(3,1))
        self.assertFalse(known_aired({"aired":True,"title":"To Be Announced"}))
        self.assertTrue(known_aired({"aired":True,"title":"A real historical episode"}))
        self.assertTrue(known_aired({"aired":True,"title":"TBA","date":"2020-01-01T10:00:00Z"}))
        self.assertFalse(known_aired({"aired":False,"title":"TBA","date":"2020-01-01T10:00:00Z"}))
        self.assertTrue(known_aired({"aired":True,"title":"TBA","airKnown":True},mal=True))

    def test_actual_local_file_for_unverified_remote_placeholder_is_local_only(self):
        self.o.docs[SID]["eps"]=[e for e in self.o.docs[SID]["eps"] if not (e.get("season")==3 and e.get("episode")==1)]
        self.o.docs[SID]["eps"].append(ep(3,1,title="TBA"))
        self.o._lib.files=[dict(kind="episode",path="local-file",season=3,episode=1)]
        r=self.m.request("g",SID,"tv","local-file",3,1)
        self.assertTrue(r["hasLocalOnly"])
        with patch("goodmpv.showinfo._request") as req:
            self.assertTrue(self.m.apply(r["token"],"only"))
            req.assert_not_called()
        self.assertIn("local-file",self.o._lib.seen)
        self.assertNotIn([3,1],self.o._remote[SID]["watched"])

    def test_response_and_release_flags_strict(self):
        self.assertFalse(confirmed_simkl({"added":{"episodes":2},"not_found":{"shows":[{}]}},2))
        self.assertFalse(confirmed_simkl({"added":{"episodes":True}},1))
        self.assertTrue(confirmed_simkl({"added":{"episodes":1},"existing":{"episodes":1}},2))
        self.assertFalse(known_aired({"aired":True,"date":"bad"}))
        self.assertFalse(known_aired({"aired":True},mal=True))
        self.assertTrue(known_aired({"aired":True,"airKnown":True},mal=True))
if __name__=="__main__":unittest.main(verbosity=2)
