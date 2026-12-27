"""Actual GoodMPV main.py/QML My List: undated phantom episodes vs verified releases.

All provider traffic is disabled; the exact synthetic account and public
episode detail cache are injected in-process. Uses an isolated temp profile,
null audio/video and Qt offscreen. No live account, media or settings.
"""
import copy
import datetime as dt
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import traceback
import urllib.request
from unittest.mock import patch

os.environ.update(QT_QPA_PLATFORM="offscreen", GOODMPV_QUICKAPI="software",
                  GOODMPV_NOFOCUS="1", QT_QUICK_CONTROLS_STYLE="Basic")
os.environ.pop("GOODMPV_TESTSCREEN", None)
os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"]) / "Fonts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QTimer, QPointF, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlExpression, qmlContext
from PySide6.QtTest import QTest
from PySide6.QtNetwork import QNetworkRequest
from goodmpv.version import VERSION
from check_premiere_my_list import item, doc, cal, SID
from check_ar_status_integration import walk, variant

def run(profile, lib_dir):
    base=Path(profile);media=base/"media";media.mkdir()
    local_path = media / "Local Episode Proof (2024)" / "Local Episode Proof (2024) S03E01.mkv"
    local_path.parent.mkdir()
    local_path.write_bytes(b"synthetic fixture only")
    settings=dict(firstRun=False,seenVersion=VERSION,libPath=str(media),
                  autoScan=False,autoUpdate=False,posters=False,ssAuto=False,ssKey="",
                  ssSync="Off",ssSave=False,subLang="Off",skAuto=False,skLib=False,
                  libZoom="100%",vol=0,startFull=False,onTop="Never",winW=1440,winH=850)
    (base/"settings.json").write_text(json.dumps(settings),encoding="utf-8")
    os.environ.update(GOODMPV_HOME=str(base), GOODMPV_SELFTEST=str(base))
    from goodmpv import paths, library, console, netcache
    paths.LIB=str(Path(lib_dir).resolve())
    library.Library._startThumbs=lambda self: None
    (base/"library.json").write_text(json.dumps(dict(root=str(media),items=[library.parse(str(local_path),str(media))],art={})),encoding="utf-8")
    failures=[];checks=[];network=[]
    def no_network(*a, **kw):
        network.append("unexpected provider")
        raise AssertionError("No live provider access in test.")
    orig=netcache._Manager.createRequest
    def qreq(obj,op,request,data=None):
        if request.url().scheme() in ("http","https"):
            network.append("unexpected Qt network")
            request=QNetworkRequest(request);request.setUrl(QUrl.fromLocalFile(str(base/"blocked")))
        return orig(obj,op,request,data)
    sys.argv=["main.py"]
    import main
    class NullOutputs(main.player.mpv.MPV):
        def __init__(self,*a,**kw):
            kw.pop("wid",None);kw.update(vo="null",ao="null",hwdec="no")
            super().__init__(*a,**kw)
    class OffscreenHost(main.Host):
        def showEvent(self,ev):pass
        def _taskbar(self):return None
        def _updateFullscreenZOrder(self,*a,**kw):pass
        def attach(self,overlay):
            assert QGuiApplication.platformName()=="offscreen";overlay.resize(1440,850)

    def require(condition,label):
        if not condition:raise AssertionError(label)
        checks.append(label);print("PASS:",label,flush=True)

    def selftest(engine,_):
        win=engine.rootObjects()[0];ctx=engine.rootContext()
        si=ctx.contextProperty("showInfo");sk=ctx.contextProperty("simkl")
        lib=ctx.contextProperty("library")
        hub=next(i for i in walk(win.contentItem()) if i.objectName()=="libraryHub")
        host=main.player.HOST
        si._bg=lambda *a,**kw:None
        sk._bg=lambda *a,**kw:None
        sk._token=lambda:"fake-airing-token"
        now=dt.datetime.now().astimezone()
        past=(now-dt.timedelta(hours=1)).isoformat()
        future=(now+dt.timedelta(days=7)).isoformat()
        old=(now-dt.timedelta(days=90)).isoformat()
        added=(now-dt.timedelta(days=300)).isoformat()
        LAND,ANIME,ANIME_TBA,HARRY,RELEASE,LOCAL,AGGREGATE,NO_DETAIL,HISTORICAL=(SID+i for i in range(9))
        tvseen=[[s,e] for s in (1,2) for e in range(1,11)]
        animeseen=[[1,e] for e in range(1,13)]
        def caught(sid,title,**kwargs):
            row=item(sid,title=title,year=2024,status="watching",total=21,notAired=1,count=20,
                     watched=tvseen,next="",added=added)
            row.update(kwargs);return row
        land=caught(LAND,"Landman Shape Fixture")
        anime=caught(ANIME,"Future Anime Fixture",kind="anime",year=2026,total=13,notAired=0,count=12,
                     watched=animeseen,next="E13")
        anime_tba=caught(ANIME_TBA,"Undated Anime Fixture",kind="anime",year=2026,total=13,notAired=1,count=12,
                     watched=animeseen,next="E13")
        harry=item(HARRY,title="Harry Potter Premiere Fixture",year=now.year,total=8,notAired=6,count=0,
                   next="S01E01",added=added)
        released=caught(RELEASE,"Proven New Season Fixture")
        local=caught(LOCAL,"Local Episode Proof",notAired=0,next="S03E01")
        aggregate=caught(AGGREGATE,"Unidentified Aggregate Fixture",notAired=0)
        no_detail=caught(NO_DETAIL,"Provider Backlog Fixture",notAired=0,next="S03E01")
        historical=caught(HISTORICAL,"Historical Backlog Fixture",notAired=0,next="S03E01")
        items=[land,anime,anime_tba,harry,released,local,aggregate,no_detail,historical]
        original=copy.deepcopy(items)
        def typed(row,eps):
            k="anime" if row["kind"]=="anime" else "tv"
            return dict(at=time.time(),kind=k,show=dict(title=row["title"],year=row["year"],ids=row["ids"],
                        type="anime" if k=="anime" else "show",status="airing",runtime=60,poster=""),eps=eps)
        def ep(s,e,d,air,title=None):
            return dict(type="episode",season=s,episode=e,date=d,aired=air,title=title or f"Episode {e}",img="")
        tvpast=[ep(s,e,old,True) for s,e in tvseen]
        animepast=[ep(1,e,old,True) for _,e in animeseen]
        land_ep=ep(3,1,None,True,"TBA")
        si._mem[LAND]=typed(land,tvpast+[land_ep])
        si._mem[ANIME]=typed(anime,animepast+[ep(1,13,future,True,"Future Episode")])
        si._mem[ANIME_TBA]=typed(anime_tba,animepast+[ep(1,13,None,True,"TBA")])
        si._mem[HARRY]=typed(harry,[ep(1,n,past if n<=2 else future,n<=2) for n in range(1,9)])
        si._mem[RELEASE]=typed(released,tvpast+[ep(3,1,past,True)])
        si._mem[LOCAL]=typed(local,tvpast+[ep(3,1,None,True,"TBA")])
        si._mem[HISTORICAL]=typed(historical,tvpast+[ep(3,1,None,True,"A Named Historical Episode")])
        si._calSk=[cal(HARRY,ep=1,when=past),cal(HARRY,ep=2,when=past),cal(HARRY,ep=3,when=future),
                   cal(ANIME,ep=13,when=future,anime=True)]
        # Exact local group selected with existing production Library API.
        lib.setProviderIdentity(str(local_path),"tv",LOCAL,local["title"],2024)
        sk.remote=items;sk.changed.emit()
        def find(name):return next((i for i in walk(hub) if i.objectName()==name),None)
        def cards(shelf):
            parent=find(shelf)
            return [i for i in walk(parent) if i.objectName()=="libraryShelfCard"] if parent else []
        def card(sid,shelf="libraryMyListShelf"):
            return next((i for i in cards(shelf) if (variant(i.property("card")) or {}).get("sid")==sid),None)
        def model(sid,shelf="libraryMyListShelf"):
            c=card(sid,shelf)
            return variant(c.property("card")) if c is not None else None
        def shown(sid):
            return next((r for r in si.lists.get("mylist",[]) if r.get("sid")==sid),None)
        def badge(sid,cnt,target,expected_path=None):
            c=card(sid);assert c is not None, ("missing actual QML card",sid,si.lists.get("mylist"))
            row=variant(c.property("card"))
            count=next((i for i in walk(c) if i.objectName()=="libraryShelfEpisodeCount"),None)
            assert count is not None and count.isVisible(),("count not visible",row)
            assert row["cnt"]==cnt and row.get("arTarget")==target,row
            text=next((str(i.property("text") or "") for i in walk(count)
                       if i.metaObject().indexOfProperty("text")>=0),None)
            assert text==str(cnt),(text,cnt,row)
            if expected_path is not None:
                assert os.path.normcase(row.get("arPath") or "")==os.path.normcase(expected_path),row
            return row
        def wait(predicate,label):
            for _ in range(120):
                if predicate():return
                yield 50
            raise AssertionError("Timeout: "+label+"; mylist="+str(si.lists.get("mylist")))
        def sequence():
            yield from wait(lambda:card(HARRY) is not None and card(RELEASE) is not None,"positive release delegates")
            # The exact bug is already a failing baseline, not a tautology.
            require(shown(LAND) is None and card(LAND) is None,
                    "Landman exact shape 21 total/1 not aired/20 watched/TBA S03E01 aired=True never creates My List or Arabic target")
            require(shown(ANIME) is None and card(ANIME) is None,
                    "caught-up anime future dated stale aired=True and stale positive aggregate excluded")
            require(shown(ANIME_TBA) is None and card(ANIME_TBA) is None,
                    "caught-up anime TBA undated episode excluded")
            require(shown(AGGREGATE) is None and card(AGGREGATE) is None,
                    "aggregate-only positive backlog without exact next/detail not a fake episode card")
            require(badge(HARRY,2,"S01E01")["cnt"]==2,"planned genuine premiere keeps red 2 exact first episode without file")
            require(badge(RELEASE,1,"S03E01")["cnt"]==1,"exact dated S03E01 aired overcomes stale caught-up account count")
            require(badge(NO_DETAIL,1,"S03E01")["cnt"]==1,"existing positive provider next preserved without fetched episode detail")
            require(badge(HISTORICAL,1,"S03E01")["cnt"]==1,
                    "named undated historical episode keeps explicit positive available count and next")
            si._remote[HISTORICAL]=dict(si._remote[HISTORICAL],notAired=1,next="")
            si._makeLists();si._bump()
            yield from wait(lambda:shown(HISTORICAL) is None and card(HISTORICAL) is None,
                            "historical undated episode cannot independently promote")
            require(True,"same named undated row cannot invent release after caught-up account")
            require(badge(LOCAL,1,"S03E01",str(local_path))["cnt"]==1,"positive account next and available count plus exact local video retain correct episode path")
            si._remote[LOCAL]=dict(si._remote[LOCAL],notAired=1,next="")
            si._makeLists();si._bump()
            yield from wait(lambda:shown(LOCAL) is None and card(LOCAL) is None,"local-only does not manufacture remote availability")
            require(bool(lib.item(str(local_path))) and local_path.is_file(),
                    "account-zero undated local file stays indexed, never fabricates remote release")
            future_card=model(ANIME,"libraryAiringShelf")
            require(future_card is not None and future_card.get("code") in ("E13","S01E13"),"future anime remains in Airing Next")
            require(any(r.get("sid")==HARRY for r in si.lists["plan"]["TV"]),"display-only release preserves original Plan-to-watch")
            # Future scheduling change alone is not a release; actual
            # provider detail subsequently allows the exact new season.
            si._mem[LAND]["eps"][-1]=ep(3,1,future,True,"Episode 1")
            si._calSk.append(cal(LAND,ep=1,when=future,season=3));si._joinCal();si._bump()
            yield from wait(lambda:model(LAND,"libraryAiringShelf") is not None,"Landman future air date")
            require(shown(LAND) is None and card(LAND) is None,"new future schedule not a My List unwatched badge")
            si._mem[LAND]["eps"][-1]=ep(3,1,past,True,"Episode 1")
            si._calSk=[x for x in si._calSk if x["ids"]["simkl_id"]!=LAND]
            si._calSk.append(cal(LAND,ep=1,when=past,season=3));si._joinCal();si._bump()
            yield from wait(lambda:card(LAND) is not None,"confirmed release")
            require(badge(LAND,1,"S03E01")["cnt"]==1,"same actual Landman card enters My List only when dated aired release exists")
            require(sk.remote==original and not network and local_path.read_bytes()==b"synthetic fixture only",
                    "provider counts/watch history unchanged; zero real network/account/media mutation")
        seq=sequence()
        def step():
            try:QTimer.singleShot(max(0,next(seq)),step)
            except StopIteration:host.close()
            except Exception:
                failures.append(traceback.format_exc());print(failures[-1],flush=True);host.close()
        QTimer.singleShot(1200,step)
    with patch.object(main,"_selftest",selftest),patch.object(main,"Host",OffscreenHost),patch.object(main.player.mpv,"MPV",NullOutputs),patch.object(console,"_real_urlopen",no_network),patch.object(urllib.request,"urlopen",no_network),patch.object(netcache._Manager,"createRequest",qreq):
        rc=main.main()
    print(f"{len(checks)} actual airing/unwatched UI checks passed",flush=True)
    return int(bool(rc or failures or len(checks)<13))


if __name__=="__main__":
    if len(sys.argv)!=2:raise SystemExit("Usage: check_airing_unwatched_ui.py LIBMPV_DIR")
    with tempfile.TemporaryDirectory(prefix="goodmpv-airing-ui-",ignore_cleanup_errors=True) as folder:
        sys.exit(run(folder,sys.argv[1]))
