"""Actual GoodMPV main.py/QML shelf: tracked premiere, no local episode file.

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

FUTURE, OLD, HELD, DROPPED, WATCHED, WATCHING = (SID+i for i in range(1,7))


def run(profile, lib_dir):
    base=Path(profile);media=base/"media";media.mkdir()
    settings=dict(firstRun=False,seenVersion=VERSION,libPath=str(media),
                  autoScan=False,autoUpdate=False,posters=False,ssAuto=False,ssKey="",
                  ssSync="Off",ssSave=False,subLang="Off",skAuto=False,skLib=False,
                  libZoom="100%",vol=0,startFull=False,onTop="Never",winW=1440,winH=850)
    (base/"settings.json").write_text(json.dumps(settings),encoding="utf-8")
    os.environ.update(GOODMPV_HOME=str(base), GOODMPV_SELFTEST=str(base))
    from goodmpv import paths, library, console, netcache
    paths.LIB=str(Path(lib_dir).resolve())
    library.Library._startThumbs=lambda self: None
    (base/"library.json").write_text(json.dumps(dict(root=str(media),items=[],art={})),encoding="utf-8")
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
        hub=next(i for i in walk(win.contentItem()) if i.objectName()=="libraryHub")
        host=main.player.HOST
        si._bg=lambda *a,**kw:None
        sk._bg=lambda *a,**kw:None
        sk._token=lambda:"fake-premiere-token"
        now=dt.datetime.now().astimezone()
        past=(now-dt.timedelta(hours=1)).isoformat()
        future=(now+dt.timedelta(days=7)).isoformat()
        near=(now+dt.timedelta(minutes=30)).isoformat()
        added=(now-dt.timedelta(days=90)).isoformat()
        first=item(title="Remote Premiere Fixture",year=now.year,added=added)
        pending=item(FUTURE,title="Future Premiere Fixture",year=now.year,added=added,total=3,notAired=3,next="")
        old=item(OLD,title="Old Plan Fixture",year=2012,added=(now-dt.timedelta(days=2)).isoformat())
        held=item(HELD,title="Held Fixture",status="hold",year=now.year,added=added)
        dropped=item(DROPPED,title="Dropped Fixture",status="dropped",year=now.year,added=added)
        watched=item(WATCHED,title="Watched Fixture",year=now.year,added=added,count=2,watched=[[1,1],[1,2]])
        watching=item(WATCHING,title="Current Watching Fixture",year=now.year,added=added,status="watching",count=1,watched=[[1,1]],next="S01E02")
        items=[first,pending,old,held,dropped,watched,watching]
        def typed(row, eps):
            return dict(at=time.time(),kind="tv",show=dict(title=row["title"],year=row["year"],ids=row["ids"],type="show",status="airing",runtime=60,poster=""),
                        eps=eps)
        def ep(n,d,aired):return dict(type="episode",season=1,episode=n,date=d,aired=aired,title=f"Episode {n}",img="")
        for row in items:
            sid=row["ids"]["simkl"]
            eps=([ep(1,near,False),ep(2,future,False),ep(3,future,False)] if sid==FUTURE else
                 [ep(1,"2012-01-01T00:00:00Z",True)] if sid==OLD else
                 [ep(n,past if n<=2 else future,n<=2) for n in range(1,9)])
            si._mem[sid]=typed(row,eps)
        cal_rows=[cal(ep=1,when=past),cal(ep=2,when=past),cal(ep=3,when=future),
                  cal(FUTURE,ep=1,when=near),cal(FUTURE,ep=2,when=future),
                  cal(HELD,when=future),cal(DROPPED,when=future)]
        si._calSk=cal_rows
        sk.remote=items;sk.changed.emit()
        original=copy.deepcopy(items)
        def find(name):return next((i for i in walk(hub) if i.objectName()==name),None)
        def rows(shelf):
            parent=find(shelf)
            return [variant(i.property("card")) for i in walk(parent) if i.objectName()=="libraryShelfCard"] if parent else []
        def cards(shelf):return [i for i in walk(find(shelf)) if i.objectName()=="libraryShelfCard"]
        def by_id(shelf,sid):return next((c for c in rows(shelf) if c and c.get("sid")==sid),None)
        def wait(predicate,label):
            for _ in range(150):
                if predicate():return
                yield 50
            raise AssertionError("Timeout: "+label)
        def go_home():
            win.setProperty("selftestCmd","home")
            yield from wait(lambda:hub.property("page")=="home","home")
            yield 150
        def sequence():
            yield from wait(lambda:by_id("libraryMyListShelf",SID) is not None,"remote premiere My List delegate")
            c=by_id("libraryMyListShelf",SID)
            require(c["cnt"]==2 and c["arTarget"]=="S01E01" and not c.get("arPath"),"actual My List remote card: S01E01, two unwatched, no local video")
            require(by_id("libraryAiringShelf",SID)["code"]=="S01E03","Airing Next renders next future episode, not already aired today")
            require(by_id("libraryMyListShelf",WATCHING) is not None,"existing watching card preserved")
            require(all(by_id("libraryMyListShelf",sid) is None for sid in (FUTURE,OLD,HELD,DROPPED,WATCHED)),"future, old backlog, held, dropped and fully watched excluded")
            require(any(x["sid"]==SID for x in si.lists["plan"]["TV"]) and items==original,"provider Plan status and account records unchanged")
            card=next(i for i in cards("libraryMyListShelf") if variant(i.property("card")).get("sid")==SID)
            point=card.mapToScene(QPointF(card.width()/2,card.height()/3)).toPoint()
            QTest.mouseClick(win,Qt.LeftButton,Qt.NoModifier,point)
            if hub.property("page")=="home":
                area=next(i for i in card.childItems() if "MouseArea" in i.metaObject().className())
                ex=QQmlExpression(qmlContext(area),area,"clicked(null)");ex.evaluate()
                assert not ex.hasError(),ex.error().toString()
            yield from wait(lambda:hub.property("page")=="show" and hub.property("myListDetail"),"exact remote detail opens from My List")
            detail=variant(hub.property("cur")) or {}
            require(detail.get("remote") and detail.get("sid")==SID,"actual delegate opens exact tracked catalog show")
            yield from go_home()
            # Simulate a release confirmation while app stays open. The account
            # still has zero available episodes; cached exact aired E01 is proof.
            si._mem[FUTURE]["eps"][0]=ep(1,past,True)
            si._calSk=[r for r in cal_rows if not (r["ids"]["simkl_id"]==FUTURE and r["episode"]["episode"]==1)]
            si._calSk.append(cal(FUTURE,ep=1,when=past))
            si._joinCal();si._bump()
            yield from wait(lambda:by_id("libraryMyListShelf",FUTURE) is not None,"confirmed premiere enters My List")
            c=by_id("libraryMyListShelf",FUTURE)
            require(c["cnt"]==1 and c["arTarget"]=="S01E01" and pending["notAired"]==3,"stale provider count updated only in display after exact release")
            require(by_id("libraryAiringShelf",FUTURE)["code"]=="S01E02","new future episode replaces released premiere in Airing Next")
            si._remote[SID]=dict(si._remote[SID],status="watching",count=2,watched=[[1,1],[1,2]],next="S01E03")
            si._makeLists();si._bump()
            yield from wait(lambda:by_id("libraryMyListShelf",SID) is None,"fully watched released episodes removed")
            require(by_id("libraryAiringShelf",SID)["code"]=="S01E03","remaining future episode stays in Airing Next after watching")
            require(items==original and not network and not list(media.rglob("*")),"no account mutations, real network, local media or downloaded episode")
        seq=sequence()
        def step():
            try:QTimer.singleShot(max(0,next(seq)),step)
            except StopIteration:host.close()
            except Exception:
                failures.append(traceback.format_exc());print(failures[-1],flush=True);host.close()
        QTimer.singleShot(1200,step)
    with patch.object(main,"_selftest",selftest),patch.object(main,"Host",OffscreenHost),patch.object(main.player.mpv,"MPV",NullOutputs),patch.object(console,"_real_urlopen",no_network),patch.object(urllib.request,"urlopen",no_network),patch.object(netcache._Manager,"createRequest",qreq):
        rc=main.main()
    print(f"{len(checks)} actual premiere UI checks passed",flush=True)
    return int(bool(rc or failures or len(checks)<10))


if __name__=="__main__":
    if len(sys.argv)!=2:raise SystemExit("Usage: check_premiere_my_list_ui.py LIBMPV_DIR")
    with tempfile.TemporaryDirectory(prefix="goodmpv-premiere-ui-",ignore_cleanup_errors=True) as folder:
        sys.exit(run(folder,sys.argv[1]))
