"""Exact SubSource browser page linking, no API keys, browser or downloads."""
from pathlib import Path
import io
import json
import sys
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv import subtitle_status_online as o

EP = {"kind":"episode", "title":"Synthetic Show", "year":2024, "season":2, "episode":3}
FILM = {"kind":"movie", "title":"Synthetic Movie", "year":2024}
SERIES_URL = "https://subsource.net/subtitles/verified-provider-name-2024/season-2"
MOVIE_URL = "https://subsource.net/subtitles/verified-film-2024"


def row(**kw):
    return {"movieId":42,"title":"Synthetic Show - Season 2", "type":"tvseries", "releaseYear":2024,"season":2, **kw}


def film(**kw):
    return {"movieId":71,"title":"Synthetic Movie","type":"movie","releaseYear":2024,"season":None, **kw}


def public(**kw):
    # Actual official public GET /v1/movie/{numeric id} omits ID in its body;
    # it supplies these exact metadata fields plus canonical relative `link`.
    return {"title":"Synthetic Show","type":"tvseries","releaseYear":2024,"season":2,
            "link":"/subtitles/verified-provider-name-2024/season-2", **kw}


def search(*rows):
    return Mock(return_value={"success":True,"data":list(rows)})


class TitleLinks(unittest.TestCase):
    def setUp(self):
        with o._title_lock:
            o._title_ids.clear();o._title_link_misses.clear()
        self.block = patch.object(o.urllib.request,"urlopen",side_effect=AssertionError("live network forbidden"))
        self.opener = patch.object(o.urllib.request,"build_opener",side_effect=AssertionError("live public metadata forbidden"))
        self.block.start();self.opener.start()
        self.addCleanup(self.block.stop);self.addCleanup(self.opener.stop)

    def test_allowlist_exact_site_and_page_only(self):
        for u in [SERIES_URL,MOVIE_URL, "https://subsource.net/subtitles/a/season-0"]:
            self.assertTrue(o.valid_title_url(u),u)
        for u in ["http://subsource.net/subtitles/a", "https://www.subsource.net/subtitles/a",
                  "https://subsource.net.evil.test/subtitles/a", "https://subsource.net:443/subtitles/a",
                  "https://user@subsource.net/subtitles/a", "https://subsource.net/subtitles/a?x=1",
                  "https://subsource.net/subtitles/a#x", "https://subsource.net/subtitle/a/arabic/1",
                  "https://subsource.net/subtitles/a/download", "https://subsource.net/subtitles/../season-1",
                  "https://subsource.net/subtitles/a/%2fseason-2", "https://subsource.net/subtitles/a/season-02",
                  "https://subsource.net/subtitles/a/season--2", "https://subsource.net/subtitles/a\\b",
                  "https://subsource.net/subtitles/a/season-2\n", "//subsource.net/subtitles/a"]:
            self.assertFalse(o.valid_title_url(u),u)

    def test_provider_link_name_and_canonical_url(self):
        pub=Mock(side_effect=AssertionError("provider link already present"))
        req=search(row(linkName="verified-provider-name-2024"))
        self.assertEqual(o.resolve_title_url("synthetic",EP,request=req,public_request=pub), SERIES_URL)
        self.assertEqual(req.call_args.args[0],"/movies/search");pub.assert_not_called()
        req=search(film(link=MOVIE_URL))
        self.assertEqual(o.resolve_title_url("synthetic",FILM,request=req,public_request=pub), MOVIE_URL)
        pub.assert_not_called()

    def test_numeric_exact_detail_no_slug_guess(self):
        req=search(row());pub=Mock(return_value=public())
        self.assertEqual(o.resolve_title_url("synthetic",EP,request=req,public_request=pub),SERIES_URL)
        pub.assert_called_once_with("42");req.assert_called_once()
        self.assertEqual(req.call_args.args[0],"/movies/search")
        req=search(film());pub=Mock(return_value={"title":"Synthetic Movie","type":"movie","releaseYear":2024,
                                                 "season":None,"link":"/subtitles/verified-film-2024"})
        self.assertEqual(o.resolve_title_url("synthetic",FILM,request=req,public_request=pub),MOVIE_URL)
        pub.assert_called_once_with("71")

    def test_public_mismatch_or_ambiguity_never_link(self):
        for changes in [dict(title="Other Show"),dict(season=1),dict(releaseYear=2023),dict(type="movie"),
                        dict(movieId=99),dict(link="/subtitles/the-show/season-1"),
                        dict(link="https://evil.test/subtitles/a/season-2"),dict(link="/subtitles/a/season-2?x=1"),
                        dict(link="/series/synthetic-show"),dict(link="/subtitle/a/arabic/1")]:
            with self.subTest(changes=changes):
                self.assertEqual(o.resolve_title_url("synthetic",EP,request=search(row()),public_request=Mock(return_value=public(**changes))),"")
        pub=Mock(side_effect=AssertionError("ambiguous lookup must never open/fetch a detail"))
        self.assertEqual(o.resolve_title_url("synthetic",EP,request=search(row(),row(movieId=43)),public_request=pub),"")
        self.assertEqual(o.resolve_title_url("synthetic",EP,request=search(row(season=1)),public_request=pub),"")
        pub.assert_not_called()

    def test_conflicting_link_metadata_uses_verified_detail_only(self):
        req=search(row(link="/subtitles/synthetic-show/season-2",linkName="other"), row(linkName="third"))
        pub=Mock(return_value=public())
        self.assertEqual(o.resolve_title_url("synthetic",EP,request=req,public_request=pub),SERIES_URL)
        pub.assert_called_once_with("42")
        req=search(row(linkName="../../evil")); pub=Mock(return_value=public(link="/subtitles/a/season-1"))
        self.assertEqual(o.resolve_title_url("synthetic",EP,request=req,public_request=pub),"")

    def test_existing_memo_reused_and_credential_season_identity(self):
        calls=[]
        def fake(path,key,params):
            calls.append((path,dict(params)))
            if path=="/movies/search":return {"data":[row()]}
            if path=="/subtitles":return {"data":[], "pagination":{"page":1,"pages":1,"total":0}}
            raise AssertionError(path)
        pub=Mock(return_value=public())
        with patch.object(o,"_request",side_effect=fake),patch.object(o,"_public_title_detail",pub):
            self.assertEqual(o.check_arabic("key-one",EP,""),o.MISSING)
            self.assertEqual(o.cached_title_url("key-one",EP),"")
            self.assertEqual(o.resolve_title_url("key-one",EP),SERIES_URL)
            self.assertEqual(o.cached_title_url("key-one",dict(EP,episode=9)),SERIES_URL)
            self.assertEqual(o.resolve_title_url("key-one",dict(EP,episode=9)),SERIES_URL)
            self.assertEqual(o.cached_title_url("key-two",EP),"")
            self.assertEqual(o.cached_title_url("key-one",dict(EP,season=3)),"")
            self.assertEqual(o.cached_title_url("key-one",dict(EP,year=2025)),"")
        self.assertEqual([x[0] for x in calls],["/movies/search","/subtitles"])
        pub.assert_called_once_with("42")

    def test_direct_link_remembered_during_normal_availability(self):
        req=Mock(side_effect=[{"data":[row(linkName="verified-provider-name-2024")]},{"data":[]}])
        with patch.object(o,"_request",req),patch.object(o,"_public_title_detail") as pub:
            # Positive/missing subtitle evidence is separate from title URL evidence.
            self.assertEqual(o.check_arabic("synthetic",EP,""),o.MISSING)
            self.assertEqual(o.cached_title_url("synthetic",EP),SERIES_URL)
            self.assertEqual(o.resolve_title_url("synthetic",EP),SERIES_URL)
        self.assertEqual(req.call_count,2);pub.assert_not_called()

    def test_negative_link_memo_avoids_repeat_lookup(self):
        req=search(row());pub=Mock(side_effect=o._Uncertain("network"));cb=Mock()
        with patch.object(o,"_request",req),patch.object(o,"_public_title_detail",pub):
            self.assertEqual(o.resolve_title_url("synthetic",EP,on_unavailable=cb),"")
            self.assertEqual(o.resolve_title_url("synthetic",EP,on_unavailable=cb),"")
            cb.assert_called_once_with("network");pub.assert_called_once_with("42");req.assert_called_once()
            with patch.object(o.time,"monotonic",return_value=time.monotonic()+o._LINK_MISS_TTL+2):
                self.assertEqual(o.resolve_title_url("synthetic",EP,on_unavailable=cb),"")
            self.assertEqual(pub.call_count,2)

    def test_public_lookup_is_readonly_exact_id_without_key(self):
        class Response(io.BytesIO):status=200
        response=Response(json.dumps(public()).encode())
        opener=Mock();opener.open.return_value=response
        with patch.object(o.urllib.request,"build_opener",return_value=opener):
            self.assertEqual(o._public_title_detail("42"),public())
        req=opener.open.call_args.args[0]
        self.assertEqual(req.full_url,"https://api.subsource.net/v1/movie/42")
        self.assertEqual(req.get_method(),"GET")
        self.assertFalse(any(k.lower() in ("x-api-key","cookie","authorization") for k,v in req.header_items()))
        with self.assertRaises(o._Uncertain):o._public_title_detail("42/../download")

if __name__=="__main__":unittest.main(verbosity=2)
