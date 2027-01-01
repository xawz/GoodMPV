"""On Hold shelf presentation with fake account snapshots and exact local routes."""
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QObject, QCoreApplication
from goodmpv.showinfo import ShowInfo

app=QCoreApplication.instance() or QCoreApplication([])


def entry(sid, kind, status, title, year):
    return {"ids":{"simkl":sid}, "kind":kind, "status":status, "title":title,
            "year":year,"total":10,"notAired":0,"count":1,"next":"S01E02","watched":[[1,1]]}


class Fixture(ShowInfo):
    def __init__(self):
        QObject.__init__(self)
        self.online=True
        self.overlays=[]
        self._tr=SimpleNamespace(localHoldEntries=lambda: list(self.overlays))
        self._sk=SimpleNamespace(property=lambda _: self.online,_matches={})
        self._mal=SimpleNamespace(property=lambda _: self.online,_known={"anime.mkv":(30,1)})
        self._remote={10:entry(10,"shows","hold","Namesake",1998),
                      11:entry(11,"shows","plantowatch","Namesake",2021),
                      12:entry(12,"shows","watching","Currently Watching",2022),
                      13:entry(13,"shows","plantowatch","Planned Show",2020),
                      -30:entry(-30,"anime","hold","Held Anime",2002),
                      -31:dict(entry(-31,"anime","hold","Anime Film",2024),animeType="movie")}
        self._movies={20:entry(20,"movies","plantowatch","Planned Film",2025)}
        self._meta={};self._lists={};self._mem={};self._calRaw=[];self._calMovies=[];self._ret=[]
        self._rev=0
        a={"id":"tv:namesake:simkl:10","title":"Namesake","category":"tv","year":1998,
           "providerIdentity":{"kind":"tv","id":10,"title":"Namesake","year":1998},"eps":[{"path":"old.mkv"}]}
        b={"id":"tv:namesake:simkl:11","title":"Namesake","category":"tv","year":2021,
           "providerIdentity":{"kind":"tv","id":11,"title":"Namesake","year":2021},"eps":[{"path":"new.mkv"}]}
        c={"id":"tv:local","title":"Offline local","category":"tv","year":2015,
           "eps":[{"path":"local.mkv"}]}
        d={"id":"anime:held","title":"Held Anime","category":"anime","year":2002,"eps":[{"path":"anime.mkv"}]}
        items={"tv":[a,b,c],"movies":[],"anime":[d]}
        self._lib=SimpleNamespace(_items=items,_find=lambda gid:next((g for rows in items.values() for g in rows if g["id"]==gid), None),
                                  _art=lambda _:"file:///test-poster.png",scanning=False)
    def _myListCard(self,sid,it,groups):
        return self._card(sid,it,self._kind(it))


class HoldShelfTests(unittest.TestCase):
    def test_native_and_local_hold_do_not_mutate_account_or_active_shelves(self):
        s=Fixture()
        s.overlays=[{"sid":13,"kind":"tv","title":"Planned Show","year":2020,"local":True},
                    {"sid":20,"kind":"movies","title":"Planned Film","year":2025,"local":True}]
        s._makeLists()
        held={c["sid"]:c for c in s.lists["hold"]}
        self.assertEqual(set(held),{10,-30,13})
        self.assertEqual(held[10]["localId"],"tv:namesake:simkl:10")
        self.assertEqual(held[-30]["localId"],"anime:held")
        self.assertTrue(held[13]["localOnly"])
        self.assertFalse(held[10]["localOnly"])
        self.assertEqual([c["sid"] for c in s.lists["plan"]["TV"]],[11])
        self.assertEqual([c["sid"] for c in s.lists["plan"]["Movies"]],[20])
        self.assertEqual([c["sid"] for c in s.lists["mylist"]],[12])
        self.assertEqual(s._movies[20]["status"],"plantowatch")
        self.assertEqual(s._remote[10]["watched"],[[1,1]])
        s.overlays=[]
        s._makeLists()
        self.assertEqual([c["sid"] for c in s.lists["plan"]["Movies"]],[20])
        self.assertEqual({c["sid"] for c in s.lists["plan"]["TV"]},{11,13})

    def test_dropped_completed_added_are_exact_cached_projections(self):
        s=Fixture()
        s._remote[10]["status"]="notinteresting"
        s._remote[-30]["status"]="dropped"
        s._remote[-31]["status"]="dropped"  # anime film excluded
        s._movies[20]["status"]="dropped"  # movie excluded
        s._remote[11]["status"]="completed"
        s._remote[11]["lastAt"]="2026-01-03T12:00:00Z"
        s._remote[10]["added"]="2026-01-02T12:00:00Z"
        s._remote[11]["added"]="2026-01-01T12:00:00Z"
        s.overlays=[{"sid":10,"kind":"tv","title":"Namesake","year":1998,"local":True}]
        s._makeLists()
        dropped={c["sid"]:c for c in s.lists["dropped"]}
        self.assertEqual(set(dropped),{10,-30})
        self.assertEqual(dropped[10]["localId"],"tv:namesake:simkl:10")
        self.assertEqual(dropped[-30]["localId"],"anime:held")
        self.assertEqual(dropped[10]["tag"],"DROPPED")
        self.assertTrue(all(c["dropped"] and not c["localOnly"] for c in dropped.values()))
        self.assertFalse(s.lists["hold"])
        self.assertEqual([c["sid"] for c in s.lists["mylist"]],[12])
        self.assertEqual([c["sid"] for c in s.lists["completed"]],[11])
        self.assertEqual([c["sid"] for c in s.lists["added"]],[10,11])
        self.assertEqual(s._remote[10]["status"],"notinteresting")
        self.assertEqual(s._remote[10]["watched"],[[1,1]])

    def test_multi_part_anime_uses_exact_remote_route(self):
        s=Fixture()
        s._lib._items["anime"][0]["eps"].append({"path":"anime-season2.mkv"})
        s._mal._known["anime-season2.mkv"]=(32,1)
        s._remote[-32]=entry(-32,"anime","hold","Held Anime Second Season",2004)
        s._makeLists()
        held={c["sid"]:c for c in s.lists["hold"]}
        self.assertEqual(held[-30]["localId"],"")
        self.assertEqual(held[-32]["localId"],"")

    def test_extra_shelves_resolve_local_groups_without_per_card_lookup(self):
        show = Fixture()
        exact_group = show._lib._items["tv"][0]
        group_id = exact_group["id"]
        first_group = {"id": group_id, "title": "First group"}
        show._lib._items["movies"].append(first_group)
        show._lib._art = lambda group: group["title"]
        original_find = show._lib._find

        def reject_scan(group_id):
            self.fail(f"Extra shelf performed a per-card lookup for {group_id}")

        show._lib._find = reject_scan
        # Keep the existing category traversal order for duplicate IDs.
        self.assertIs(original_find(group_id), exact_group)
        show._remote[10].update(status="completed", added="2026-01-02T12:00:00Z")
        rows = show._extraListRows()
        for shelf in ("completed", "added"):
            card, = rows[shelf]
            self.assertEqual(card["localId"], group_id)
            self.assertEqual(card["poster"], exact_group["title"])

        # A library rebuild after a failed refresh can retain the account
        # snapshot while replacing or removing the current local groups.
        show._lib._items = {
            "movies": [first_group],
            "tv": [dict(exact_group, title="Updated group")],
        }
        self.assertEqual(show._extraListRows()["added"][0]["poster"], "First group")
        show._lib._items = {"movies": [], "tv": []}
        card, = show._extraListRows()["added"]
        self.assertEqual(card["localId"], "")
        self.assertEqual(card["poster"], "")

    def test_offline_local_and_unlisted_catalogue_shelf_without_sign_in(self):
        s=Fixture()
        s.online=False
        s._remote={};s._movies={}
        s.overlays=[{"sid":0,"kind":"tv","title":"Offline local","year":2015,
                     "localId":"tv:local", "local":True},
                    {"sid":99,"kind":"tv","title":"Unlisted Show","year":2024,"local":True},
                    {"sid":0,"kind":"tv","title":"Removed Local","localId":"removed","local":True},
                    {"sid":98,"kind":"movies","title":"No Movie Hold","local":True}]
        s._makeLists()
        held={c["sid"]:c for c in s.lists["hold"]}
        self.assertEqual(set(held),{0,99})
        self.assertEqual(held[0]["localId"],"tv:local")
        self.assertEqual(held[0]["poster"],"file:///test-poster.png")
        self.assertTrue(held[99]["catalog"])
        self.assertEqual(held[99]["localId"],"")


if __name__=="__main__":
    unittest.main(verbosity=2)
