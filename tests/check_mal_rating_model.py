"""Exact MAL community rating, typed catalog hints and authenticated read-only fallback."""
import sys
import unittest
from collections import OrderedDict
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv.showinfo import ShowInfo, rating_chips, _verified_mal_doc


def detail(sid=23, mal=45, score=8.76, kind="anime"):
    ids = {"simkl": sid}
    if mal is not None:
        ids["mal"] = mal
    return {"title": "Fixture", "type": kind, "ids": ids,
            "ratings": {"mal": {"rating": score}}}


def chip(sid, doc, account=None, kind="anime", **kw):
    return next((v for v in rating_chips(sid, kind, doc, account, **kw)[0]
                 if v["provider"] == "mal"), None)


class MalRatings(unittest.TestCase):
    def test_exact_link_score(self):
        self.assertEqual(chip(23, detail()), dict(provider="mal", text="8.76 MAL",
                         url="https://myanimelist.net/anime/45", star=False, unscored=False))

    def test_score_unavailable_does_not_disable_exact_page(self):
        for bad in (None, 0, -1, True, float("nan"), float("inf"), 11, "invalid"):
            with self.subTest(bad=bad):
                c = chip(23, detail(score=bad))
                self.assertEqual(c["text"], "MAL")
                self.assertTrue(c["unscored"])
                self.assertEqual(c["url"], "https://myanimelist.net/anime/45")

    def test_invalid_ids_missing_or_type(self):
        for v in (None, True, 0, -2, "https://myanimelist.net/anime/45", " 45",
                  "045", "45.0", "45/other", "999999999999999999999"):
            with self.subTest(v=v):
                self.assertIsNone(chip(23, detail(mal=v)))
        for kind in ("tv", "movies"):
            self.assertIsNone(chip(23, detail(kind=kind), kind=kind))
            self.assertIsNone(chip(23, detail(kind=kind)))
        self.assertIsNone(chip(24, detail()))
        self.assertIsNone(chip(23, detail(), allow_links=False))
        self.assertIsNone(chip(23, detail(), allow_mal=False))

    def test_account_mapping_exact_ids_and_type(self):
        account = {"kind":"anime", "ids":{"simkl":23, "mal":45}}
        noid = detail(mal=None)
        self.assertEqual(chip(23,noid,account)["text"], "MAL")
        self.assertEqual(chip(23,noid,account,mal_score=7.91)["text"], "7.91 MAL")
        self.assertIsNone(chip(23,detail(mal=46),account))
        self.assertIsNone(chip(23,noid,dict(account,kind="movies")))
        self.assertIsNone(chip(23,noid,dict(account,ids={"simkl":99,"mal":45})))
        self.assertIsNone(chip(23,detail(mal="garbage"),account))
        no_proof = detail()
        no_proof["ids"].pop("simkl")
        self.assertIsNone(chip(23,no_proof))

    def test_native_mal_negative_exact_id(self):
        d = {"title":"MAL", "ids":{"mal":45}, "ratings":{"mal":{"rating":9.99}}}
        self.assertEqual(chip(-45,d)["text"],"9.99 MAL")
        self.assertIsNone(chip(-46,d))
        self.assertIsNone(chip(-45,dict(d,ids={})))
        document = dict(kind="anime",show=d,eps=[])
        self.assertIs(_verified_mal_doc(document,45),document)
        self.assertIsNone(_verified_mal_doc(document,46))
        self.assertIsNone(_verified_mal_doc(dict(document,kind="tv"),45))

    def test_catalog_hint_requires_exact_paired_id(self):
        m=SimpleNamespace(_catalog_hints=OrderedDict(), _catalog_valid=ShowInfo._catalog_valid)
        hint=dict(source="simkl",sid=23,kind="anime",ids={"simkl":23,"mal":45},
                  ratings={"mal":{"rating":8.55}})
        ShowInfo.rememberCatalogResult(m,hint)
        d=dict(kind="anime",show=detail(mal=None,score=9.9),eps=[])
        out=ShowInfo._catalog_with_hint(m,d,23,"anime")
        self.assertEqual(chip(23,out["show"])["text"],"8.55 MAL")
        self.assertNotIn("mal", d["show"]["ids"])
        self.assertEqual(d["show"]["ratings"]["mal"]["rating"],9.9)
        conflict=dict(d,show=detail(mal=99))
        self.assertIsNone(chip(23,ShowInfo._catalog_with_hint(m,conflict,23,"anime")["show"]))
        self.assertIs(ShowInfo._catalog_with_hint(m,d,24,"anime"),d)
        ShowInfo.rememberCatalogResult(m,dict(hint,sid=999))
        self.assertNotIn((999,"anime"),m._catalog_hints)

    def test_authenticated_community_mean_not_personal(self):
        jobs, calls, bumps = [], [], []
        entries={45:{"mal":45,"score":10,"mean":8.2}}
        fake=SimpleNamespace(entries=entries,property=lambda key: key=="connected",
                             details=lambda n: calls.append(n) or {"id":n,"mean":7.35})
        m=SimpleNamespace(_mal=fake,_malOn=lambda: True,_catalog_closed=False,
                          _mal_rating_cache=OrderedDict(),_mal_rating_pending=set(),
                          _bg=lambda work,done: jobs.append((work,done)),_bump=lambda:bumps.append(True))
        d=detail(score=None)
        self.assertEqual(ShowInfo._malRating(m,23,"anime",d),8.2)
        self.assertEqual(jobs,[])
        entries[45]={"mal":45,"score":10}
        self.assertIsNone(ShowInfo._malRating(m,23,"anime",d))
        self.assertIsNone(ShowInfo._malRating(m,23,"anime",d))
        self.assertEqual(len(jobs),1)
        fn,done=jobs.pop()
        done(fn())
        self.assertEqual(calls,[45])
        self.assertEqual(ShowInfo._malRating(m,23,"anime",d),7.35)
        self.assertEqual(len(bumps),1)
        self.assertIsNone(ShowInfo._malRating(m,24,"anime",d))
        self.assertEqual(jobs,[])

    def test_wrong_authenticated_id_not_cached_as_score(self):
        jobs=[]
        fake=SimpleNamespace(entries={45:{"mal":999,"mean":9.99}},
                             property=lambda key: key=="connected",
                             details=lambda n: {"id":999,"mean":9.99})
        m=SimpleNamespace(_mal=fake,_malOn=lambda: True,_catalog_closed=False,
                          _mal_rating_cache=OrderedDict(),_mal_rating_pending=set(),
                          _bg=lambda work,done:jobs.append((work,done)),_bump=lambda:None)
        d=detail(score=None)
        self.assertIsNone(ShowInfo._malRating(m,23,"anime",d))
        fn,done=jobs.pop();done(fn())
        self.assertIsNone(ShowInfo._malRating(m,23,"anime",d))
        self.assertEqual(jobs,[])
        self.assertIsNone(m._mal_rating_cache["45"][1])

if __name__ == "__main__":
    unittest.main(verbosity=2)
