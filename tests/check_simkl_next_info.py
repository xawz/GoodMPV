"""Existing Simkl list pull's optional next-air evidence, mock only."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from check_autosync import Settings, Library, APP
from goodmpv import simkl

DATE = "2026-12-29T01:20:00+03:00"


class NextInfo(unittest.TestCase):
    def test_absent_and_explicit_empty_are_distinct(self):
        f=simkl._next_watch_fields
        self.assertEqual(f({},"shows"),{"next":""})
        self.assertEqual(f({"next_to_watch":None},"shows"),{"next":"","nextKnown":True})
        self.assertEqual(f({"next_to_watch":None,"next_to_watch_info":None},"anime"),{"next":"","nextKnown":True})
        self.assertEqual(f({"next_to_watch":"S02E08"},"shows"),{"next":"S02E08","nextKnown":True})
        self.assertEqual(f({"next_to_watch":"S01E01","next_to_watch_info":{}},"movies"),{"next":"S01E01"})

    def test_exact_pair_and_timezone(self):
        f=simkl._next_watch_fields
        data={"next_to_watch":"S03E01","next_to_watch_info":{"season":3,"episode":1,"date":DATE}}
        self.assertEqual(f(data,"shows")["nextInfo"],{"season":3,"episode":1,"date":DATE})
        for marker in ("E05","S01E05"):
            data={"next_to_watch":marker,"next_to_watch_info":{"episode":5,"date":DATE}}
            self.assertEqual(f(data,"anime")["nextInfo"],{"season":1,"episode":5,"date":DATE})

    def test_undated_or_imprecise_is_known_unknown(self):
        for d in (None,"","2026-12-29","2026-12-29T03:00:00",True,"invalid"):
            data={"next_to_watch":"S03E01","next_to_watch_info":{"season":3,"episode":1,"date":d}}
            self.assertEqual(simkl._next_watch_fields(data,"shows")["nextInfo"],{"season":3,"episode":1,"date":None})

    def test_mismatch_never_attaches_another_episodes_date(self):
        samples=[("S03E01","shows",{"season":2,"episode":1}),
                 ("S03E01","shows",{"season":3,"episode":2}),
                 ("S03E01","shows",{"season":3,"episode":True}),
                 ("S03E01","shows",{"episode":1}),
                 ("E01","shows",{"episode":1}),
                 ("S02E01","anime",{"episode":1}),
                 ("S00E01","shows",{"season":0,"episode":1}),
                 ("S03E01","shows",None),
                 ("S03E01","shows",[])]
        for code,kind,raw in samples:
            if isinstance(raw,dict):raw=dict(raw,date=DATE)
            self.assertEqual(simkl._next_watch_fields({"next_to_watch":code,"next_to_watch_info":raw},kind)["nextInfo"],{"invalid":True})

    def test_aggregate_provenance_rejects_missing_or_invalid_counts(self):
        sample={"total_episodes_count":10,"not_aired_episodes_count":0,"watched_episodes_count":9}
        self.assertTrue(simkl._availability_known(sample))
        self.assertTrue(simkl._availability_known({k:str(v) for k,v in sample.items()}))
        for key in sample:
            self.assertFalse(simkl._availability_known({k:v for k,v in sample.items() if k!=key}))
            for bad in (None,True,-1,1.5,"?",2147483648):
                self.assertFalse(simkl._availability_known(dict(sample,**{key:bad})))

    def test_existing_pull_enriches_only_episode_types_without_new_request(self):
        with tempfile.TemporaryDirectory() as folder:
            st=Settings(folder,skClient="fixture-client",simklToken="fixture-token",simklUser="fixture-account",skLib=True)
            lib=Library(st); sk=simkl.Simkl(st,lib); jobs=[]; calls=[]
            sk._bg=lambda work,done:jobs.append((work,done))
            try:
                def requested(method,path,*args,**kwargs):
                    self.assertEqual(method,"GET");calls.append((path,kwargs.get("params",{})))
                    if path=="/sync/activities":return {"tv_shows":{"watching":"2026-12-27T00:00:00Z"}}
                    kind=path.split("/")[-1]
                    if kind=="shows":return {kind:[{"show":{"title":"Fixture TV","ids":{"simkl":91}},"status":"watching","next_to_watch":"S03E01","next_to_watch_info":{"season":3,"episode":1,"date":None}}]}
                    if kind=="anime":return {kind:[{"show":{"title":"Fixture Anime","ids":{"simkl":92}},"status":"watching","total_episodes_count":10,"not_aired_episodes_count":3,"watched_episodes_count":1,"next_to_watch":"E02","next_to_watch_info":{"episode":2,"date":DATE}}]}
                    return {kind:[{"movie":{"title":"Fixture Film","ids":{"simkl":93}},"status":"plantowatch"}]}
                with patch.object(simkl,"_request",side_effect=requested):
                    sk.pullWatched();self.assertEqual(len(jobs),1)
                    work,done=jobs.pop();done(work())
                self.assertEqual(calls,[
                    ("/sync/activities",{}),
                    ("/sync/all-items/shows",{"extended":"full","next_watch_info":"yes"}),
                    ("/sync/all-items/anime",{"extended":"full","next_watch_info":"yes"}),
                    ("/sync/all-items/movies",{"extended":"full"})])
                rows={it["ids"]["simkl"]:it for it in sk.remote}
                self.assertEqual(rows[91]["nextInfo"],{"season":3,"episode":1,"date":None})
                self.assertEqual(rows[92]["nextInfo"],{"season":1,"episode":2,"date":DATE})
                self.assertFalse(rows[91]["availabilityKnown"])
                self.assertTrue(rows[92]["availabilityKnown"])
                self.assertEqual(rows[91]["notAired"],0);self.assertEqual(rows[91]["count"],0)
                self.assertNotIn("availabilityKnown",rows[93])
                self.assertNotIn("nextInfo",rows[93]);self.assertNotIn("nextKnown",rows[93])
            finally:
                sk._retry.stop()


if __name__=="__main__":unittest.main(verbosity=2)
