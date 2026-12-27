"""Actual Qt JS projection and validated settings; synthetic data only."""
import json
import os
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ['PATH']=str(ROOT/'lib')+os.pathsep+os.environ.get('PATH','')
from PySide6.QtCore import QCoreApplication
from PySide6.QtQml import QJSEngine
from goodmpv.settings import _library_ui_value
from goodmpv.library import Library

APP = QCoreApplication.instance() or QCoreApplication([])


def project(local, resume, account, filter="All"):
    engine = QJSEngine()
    source = (ROOT / "qml" / "LibraryModels.js").read_text(encoding="utf8").replace(".pragma library", "", 1)
    result = engine.evaluate(source)
    if result.isError(): raise AssertionError(result.toString())
    result = engine.evaluate("JSON.stringify(project(" + ",".join(json.dumps(x) for x in (local, resume, account, filter)) + "))")
    if result.isError(): raise AssertionError(result.toString())
    return json.loads(result.toString())


def local(id, key=0, category="tv", **kw):
    return dict(id=id, title=id, category=category, art="", providerIdentity={"id": key, "kind": "tv"} if key else {}, **kw)


def remote(sid, **kw):
    return dict(sid=sid, title="Remote " + str(sid), kind="tv", **kw)


class TestLayoutProjection(unittest.TestCase):
    def test_unique_exact_identity_deduplicates_remote_and_local(self):
        data = project([local("exact", 17)], [], {"mylist": [remote(17, cnt=2)]})
        self.assertEqual(len(data["all"]), 1)
        self.assertEqual(data["upNext"][0]["localId"], "exact")
        self.assertTrue(data["upNext"][0]["canPlay"])
        self.assertEqual(data["upNext"][0]["remaining"], 2)

    def test_multiple_exact_local_groups_never_hide_or_guess(self):
        data = project([local("a", 17), local("b", 17)], [], {"mylist": [remote(17)]})
        self.assertEqual(len(data["local"]), 2)
        self.assertEqual(len(data["all"]), 3)
        self.assertFalse(data["upNext"][0]["canPlay"])

    def test_dropped_excludes_active_and_malformed_movie(self):
        drop = remote(17, tag="DROPPED", cnt=12)
        local_cards = [local("a", 17), local("b", 17), local("unrelated", 18)]
        data = project(local_cards, [dict(local_cards[0], path="fake-a", progress=.4),dict(local_cards[2], path="fake-u", progress=.5)],
                       {"dropped":[drop,{"sid":33,"kind":"movies","title":"Movie"}],"mylist":[remote(17),remote(18)],"hold":[remote(17)],"plan":{"TV":[remote(17)]}})
        self.assertEqual([x["remaining"] for x in data["dropped"]], [0])
        self.assertEqual([x["id"] for x in data["continue"]], ["unrelated"])
        self.assertEqual(len(data["upNext"]),1)
        self.assertFalse(data["hold"]);self.assertFalse(data["plan"])
        self.assertEqual(len(data["local"]),3)
        self.assertEqual(data["local"][0]["tag"],"DROPPED")
        self.assertEqual(data["local"][1]["tag"],"DROPPED")

    def test_exact_AR_eligible_only_in_up_next(self):
        card = remote(7, arPath="synthetic", arTarget="S01E02", arQuery={"kind":"episode","episode":2})
        data = project([],[],{"mylist":[card],"recent":[card]})
        self.assertEqual(data["upNext"][0]["arCard"]["arTarget"],"S01E02")
        self.assertTrue(data["upNext"][0]["canPlay"])
        self.assertIsNone(data["recent"][0]["arCard"])
        data = project([],[],{"mylist":[dict(card,arWatched=True)]})
        self.assertIsNone(data["upNext"][0]["arCard"])

    def test_filter_and_actual_local_history(self):
        cards = [local("tv", added=10, last=7),local("anime", category="anime", added=20, last=9, watched=True)]
        data = project(cards,[],{},"Anime")
        self.assertEqual([x["id"] for x in data["all"]],["anime"])
        self.assertEqual(data["completed"][0]["tag"],"COMPLETED")
        data = project(cards,[],{})
        self.assertEqual([x["id"] for x in data["added"]],["anime","tv"])
        self.assertEqual([x["id"] for x in data["recent"]],["anime","tv"])

    def test_setting_values_bounded_and_type_safe(self):
        for key,bad,wanted in [("libraryLayout","bad","simkl"),("libraryMotion",False,"full"),("miniWidth",10**500,360),("miniWidth",float("nan"),360),("miniWidth",True,360),("miniX",-1,1.0),("miniY",2,1.0),("librarySidebarCollapsed",1,False)]:
            self.assertEqual(_library_ui_value(key,bad),wanted)
        self.assertEqual(_library_ui_value("libraryLayout","gallery"),"gallery")
        self.assertEqual(_library_ui_value("libraryMotion","off"),"off")
        self.assertEqual(_library_ui_value("miniWidth",514.999),514.999)

    def test_alternate_resume_selection_preserves_classic_first_and_one_per_group(self):
        groups=[{"id":"A","eps":[{"path":"a1","kind":"episode","season":1,"episode":1},{"path":"a2","kind":"episode","season":1,"episode":2}]},{"id":"B","versions":[{"path":"b"}]}]
        hist={"a1":{"last":6,"watched":True,"pos":10},"a2":{"last":1,"pos":2},"b":{"last":9,"pos":4}}
        obj=SimpleNamespace(_memo={},_items={"tv":groups},_hist={},_h=lambda p:hist[p],_dur=lambda p:10,_stopped=lambda *args:False,
                            _continueCard=lambda best: {"id":best[1]["id"],"path":best[2]["path"]} if best else {})
        rows=Library._continueItems(obj)
        self.assertEqual(rows,[{"id":"B","path":"b"},{"id":"A","path":"a2"}])
        self.assertEqual(Library._continueNow(obj),rows[0])
        self.assertIs(Library._continueItems(obj),rows)


if __name__ == "__main__":
    unittest.main(verbosity=2)