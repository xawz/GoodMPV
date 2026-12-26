"""Read/write only synthetic fixtures for exact Simkl category and scoped rematch."""
from __future__ import annotations
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QCoreApplication, QObject, Signal
from goodmpv.library import Library, parse
from goodmpv import metatags
app = QCoreApplication.instance() or QCoreApplication([])

class Settings(QObject):
    valueChanged = Signal(str, "QVariant")
    def __init__(self, profile, root):
        super().__init__()
        self.folder, self.root = str(profile), str(root)
        self.picks = {}
    def get(self, key):
        return {"libPath":self.root, "firstRun":True, "posters":False,
                "skAuto":False, "simklPicks":self.picks}.get(key)

def wait(lib):
    end = time.monotonic()+10
    while lib.scanning and time.monotonic()<end:
        app.processEvents(); time.sleep(.01)
    assert not lib.scanning and lib.scanState=="ready"

with tempfile.TemporaryDirectory(prefix="goodmpv-rematch-identity-") as td:
    base = Path(td)
    profile, root = base/"profile", base/"library"
    profile.mkdir(); root.mkdir()
    s98 = root/"TV"/"Cowboy Bebop (1998)"
    s21 = root/"TV"/"Cowboy Bebop (2021)"
    for d in (s98/"Season 1",s98/"Season 2",s21): d.mkdir(parents=True)
    a = s98/"Season 1"/"Cowboy.Bebop.1998.S01E01.mkv"
    b = s98/"Season 1"/"Cowboy.Bebop.S01E02.mkv"
    c = s98/"Season 2"/"Cowboy.Bebop.S02E01.mkv"
    d = s21/"Cowboy.Bebop.2021.S01E01.mkv"
    e = s21/"Cowboy.Bebop.2021.S01E02.mkv"
    for p in (a,b,c,d,e): p.write_bytes(b"fictional video fixture")
    cfg = Settings(profile,root)
    lib = Library(cfg)
    with patch.object(metatags,"read",return_value={}):
        lib.scan(); wait(lib)
        lib.progress(str(a), 123.4, 500)
        lib.setWatched(str(a),True)
        before = dict(lib._h(str(a)))
        raw = dict(lib._allParsed[str(a)])
        # Old typed title-only picks cannot prove which same-name folder is
        # selected; keep both unclassified until exact local path choice.
        cfg.picks={"Cowboy Bebop":{"kind":"show","catalog_kind":"anime","ids":{"simkl":98},"title":"Cowboy Bebop"}}
        lib._build(list(lib._allParsed.values()))
        assert lib.providerIdentity(str(a)) is None and lib.providerIdentity(str(d)) is None
        cfg.picks={}
        picked = lib.setProviderIdentity(str(a),"anime",98,"Cowboy Bebop",1998)
        assert set(picked)=={str(a),str(b),str(c)},picked
        animeid=lib.groupIdFor(str(a)); tvid=lib.groupIdFor(str(d))
        assert animeid.startswith("anime:") and ":simkl:98" in animeid and tvid.startswith("tv:")
        info = lib.detailForPath(str(a))
        assert info["kindLabel"]=="Anime" and info["category"]=="anime" and info["year"]==1998
        assert info["providerIdentity"]=={"kind":"anime","id":98,"title":"Cowboy Bebop","year":1998}
        assert set(info["paths"])=={str(a),str(b),str(c)}
        assert lib.detailForPath(str(d))["kindLabel"]=="TV show"
        assert lib.providerIdentity(str(d)) is None
        assert lib._allParsed[str(a)]==raw and lib._allParsed[str(a)]["category"]=="tv"
        assert lib._h(str(a))==before
        assert lib.item(str(b))["category"]=="anime" and lib.describe(str(c))["category"]=="anime"
        assert set(lib.playlistFor(str(a)))=={str(a),str(b),str(c)}
        assert not lib.setProviderIdentity(str(a),"movies",42,"Wrong Movie",2021)
        # Same title but distinct provider type/ID: stale wrong-ID match must
        # not apply the live-action watch history to the anime, or vice versa.
        remote=[{"kind":"anime","title":"Cowboy Bebop","year":1998,"ids":{"simkl":98},
                 "status":"watching","watched":[[1,2]],"count":1},
                {"kind":"shows","title":"Cowboy Bebop","year":2021,"ids":{"simkl":21},
                 "status":"watching","watched":[[1,1]],"count":1}]
        stale={str(c):{"show":{"ids":{"simkl":21}},"episode":{"season":1,"episode":1}}}
        lib.applyRemote(remote,{},stale)
        assert lib.isWatched(str(b)) and lib.isWatched(str(d))
        assert not lib.isWatched(str(c)) and not lib.isWatched(str(e))
        assert lib._h(str(a))==before
        # Restart + new season file: the scoped pick is read from disk, no
        # unverified title-only matching or mutation of raw media records.
        again=Library(cfg)
        assert again.loadCache()
        assert again.detailForPath(str(a))["category"]=="anime"
        f=s98/"Season 2"/"Cowboy.Bebop.S02E02.mkv"
        f.write_bytes(b"fixture only")
        again.scan(); wait(again)
        assert again.providerIdentity(str(f))["id"]==98
        assert again.providerIdentity(str(d)) is None
        assert again._h(str(a))==before
        assert again._allParsed[str(f)]["category"]=="tv"
        # Explicit TV re-selection of a previously reclassified group must
        # remain separate from the existing 2021 namesake.
        assert again.setProviderIdentity(str(a),"tv",123,"Cowboy Bebop",1998)
        assert again.detailForPath(str(a))["kindLabel"]=="TV show"
        assert again.groupIdFor(str(a))!=again.groupIdFor(str(d))
        assert again._h(str(a))==before
        assert all(p.read_bytes()==b"fictional video fixture" for p in (a,b,c,d,e))
# The old picker stored an exact ID but no catalog type. The exact cached
# provider document can say anime even when originally fetched via /tv.
with tempfile.TemporaryDirectory(prefix="goodmpv-legacy-rematch-") as td:
    base = Path(td); profile, root = base/"profile",base/"library"; profile.mkdir(); root.mkdir()
    source=root/"Cowboy.Bebop.S01E01.mkv"; source.write_bytes(b"fixture")
    cfg=Settings(profile,root)
    cfg.picks={"Cowboy Bebop":{"kind":"show","ids":{"simkl_id":37089},"title":"Cowboy Bebop"}}
    cache=profile/"simkl_info"; cache.mkdir()
    record={"kind":"tv","show":{"type":"anime","ids":{"simkl":37089},"title":"Cowboy Bebop","year":1998}}
    file=cache/"37089.json"
    file.write_text(json.dumps(record))
    lib=Library(cfg)
    raw=parse(str(source),str(root))
    (profile/"library.json").write_text(json.dumps({"root":str(root),"items":[raw],"art":{}}))
    assert lib.loadCache()
    assert lib.detailForPath(str(source))["kindLabel"]=="Anime"
    assert lib.providerIdentity(str(source))["id"]==37089
    # Local document's explicit inner type and ID are required.
    bad=dict(record,show=dict(record["show"],ids={"simkl":999}))
    file.write_text(json.dumps(bad))
    reject=Library(cfg)
    assert reject.loadCache() and reject.providerIdentity(str(source)) is None
    assert reject.detailForPath(str(source))["kindLabel"]=="TV show"
    file.write_text(json.dumps(record))
    with patch.object(metatags,"read",return_value={}):
        lib.scan(); wait(lib)
    assert (profile/"provider-identities.json").is_file()
    file.unlink()   # persist verified selection independently of old cached metadata
    again=Library(cfg); assert again.loadCache()
    assert again.providerIdentity(str(source))["kind"]=="anime"
print("Scoped Simkl identity: anime/TV collision, explicit type, poster identity, exact paths, remote progress, restart/new files, legacy exact-cache recovery and reverse rematch passed.")

# Generic exact movie selection is also scoped by physical folder and year,
# including alternate versions, rather than a special case for anime/TV.
with tempfile.TemporaryDirectory(prefix="goodmpv-movie-rematch-") as td:
    base=Path(td); profile,root=base/"profile",base/"library"; profile.mkdir(); root.mkdir()
    old_dir,new_dir=root/"The Visitor (1982)",root/"The Visitor (2011)"
    old_dir.mkdir(); new_dir.mkdir()
    a=old_dir/"The.Visitor.1982.1080p.mkv"
    a_alt=old_dir/"The.Visitor.1982.720p.mkv"
    b=new_dir/"The.Visitor.2011.1080p.mkv"
    for p in (a,a_alt,b): p.write_bytes(b"fictional movie fixture")
    cfg=Settings(profile,root)
    lib=Library(cfg)
    with patch.object(metatags,"read",return_value={}):
        lib.scan(); wait(lib)
        assert len(lib._items["movies"])==2
        lib.progress(str(a),99,1000); lib.progress(str(b),172,1000)
        lib.saveHistory()
        a_history,b_history=dict(lib._h(str(a))),dict(lib._h(str(b)))
        b_id=lib.groupIdFor(str(b))
        old_poster_a=lib.posterFor(lib._find(lib.groupIdFor(str(a))))
        old_poster_b=lib.posterFor(lib._find(b_id))
        assert old_poster_a!=old_poster_b
        affected=lib.setProviderIdentity(str(a),"movies",82001,"The Visitor",1982)
        assert set(affected)=={str(a),str(a_alt)},affected
        a_info=lib.detailForPath(str(a))
        assert a_info["kindLabel"]=="Movie" and a_info["category"]=="movie"
        assert a_info["year"]==1982 and a_info["title"]=="The Visitor"
        assert a_info["providerIdentity"]=={"kind":"movies","id":82001,"title":"The Visitor","year":1982}
        assert lib.providerIdentity(str(a_alt))==a_info["providerIdentity"]
        assert lib.groupIdFor(str(b))==b_id and lib.providerIdentity(str(b)) is None
        assert lib.detailForPath(str(b))["year"]==2011
        assert lib._h(str(a))==a_history and lib._h(str(b))==b_history
        poster_a=lib.posterFor(lib._find(lib.groupIdFor(str(a))))
        assert poster_a!=old_poster_a
        assert lib.posterFor(lib._find(b_id))==old_poster_b
        again=Library(cfg); assert again.loadCache()
        again.scan(); wait(again)
        assert again.detailForPath(str(a))["providerIdentity"]==a_info["providerIdentity"]
        assert again.detailForPath(str(a))["category"]=="movie"
        assert again.groupIdFor(str(b))==b_id and again.providerIdentity(str(b)) is None
        assert again._h(str(a))==a_history and again._h(str(b))==b_history
        assert again.posterFor(again._find(again.groupIdFor(str(a))))==poster_a
        assert again.setProviderIdentity(str(b),"movies",11002,"The Visitor",2011)==(str(b),)
        b_info=again.detailForPath(str(b))
        assert b_info["kindLabel"]=="Movie" and b_info["year"]==2011
        assert b_info["providerIdentity"]["id"]==11002
        assert again.providerIdentity(str(a))["id"]==82001
        poster_b=again.posterFor(again._find(again.groupIdFor(str(b))))
        assert poster_b!=poster_a and poster_b!=old_poster_b
        assert again._h(str(a))==a_history and again._h(str(b))==b_history
        assert all(p.read_bytes()==b"fictional movie fixture" for p in (a,a_alt,b))
print("Generic movie remakes: exact movie IDs/year and versions, different poster keys, unrelated namesake/history, restart and rescan passed.")
