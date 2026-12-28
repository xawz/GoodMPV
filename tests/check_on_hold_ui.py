"""Actual GoodMPV detail/On Hold shelf regression with exact provider fixtures.

Connected and local-only scenarios run from isolated temporary profiles. All
account reads/writes and Qt network traffic are mocked. No profile or real
media is used; no native desktop input. Provider IDs are synthetic.
"""
import io,json,os,sys,tempfile,subprocess,time,traceback
from pathlib import Path
import urllib.parse,urllib.request,urllib.error
from unittest.mock import patch
os.environ.update(QT_QPA_PLATFORM="offscreen",GOODMPV_QUICKAPI="software",GOODMPV_NOFOCUS="1",QT_QUICK_CONTROLS_STYLE="Basic",QT_QUICK_CONTROLS_HOVER_ENABLED="1")
os.environ.pop("GOODMPV_TESTSCREEN",None);os.environ.pop("GOODMPV_ONEWINDOW",None)
from PySide6.QtCore import QObject,QPointF,QUrl,Qt,QTimer
os.environ.setdefault("QT_QPA_FONTDIR",str(Path(os.environ["WINDIR"])/"Fonts"))
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtNetwork import QNetworkRequest
from check_ar_status_integration import walk,variant

LOCAL=11001;OTHER=11002;PLAN=11003;HELD=11004;MOVIE=22001;MAL=33001
TITLE="Fixture Collision";OFFLINE_TITLE="Offline Fixture";ANIME="Cowboy Fixture";FILM="Fixture Movie"
PARTIAL={"watched":False,"pos":15.,"dur":60.,"last":2000.}
SK_META={LOCAL:(TITLE,2021,"shows"),OTHER:(TITLE,1998,"shows"),PLAN:("Plan Control",2020,"shows"),HELD:("Already Held TV",2019,"shows"),MOVIE:(FILM,2020,"movies")}
INITIAL={str(LOCAL):"watching",str(OTHER):"plantowatch",str(PLAN):"plantowatch",str(HELD):"hold",str(MOVIE):"plantowatch",str(-MAL):"on_hold"}

def mal_node():return dict(id=MAL,title=ANIME,alternative_titles={"en":ANIME,"synonyms":[]},media_type="tv",num_episodes=26,status="finished_airing",start_season={"year":1998},start_date="1998-01-01",mean=8.9,rank=321,main_picture={},average_episode_duration=1440)
def skdoc(sid):
    title,yr,kind=SK_META[sid]
    return dict(title=title,year=yr,ids={"simkl":sid,"simkl_id":sid},type="movie" if kind=="movies" else "tv",status="ended",runtime=95 if kind=="movies" else 24,poster="",ratings={"simkl":{"rating":8.2}})
def skremote(statuses):
    return [dict(kind=kind,title=title,year=year,ids={"simkl":sid},poster="",status=statuses[str(sid)],
        total=0 if kind=="movies" else 3,count=1 if sid==LOCAL else 0,watched=[[1,1]] if sid==LOCAL else [],last="S01E01" if sid==LOCAL else "",
        lastAt="2026-12-20T12:00:00Z" if sid==LOCAL else "",next="S01E02" if sid==LOCAL else "S01E01",notAired=0,rating=0,added="2026-12-01T00:00:00Z") for sid,(title,year,kind) in SK_META.items()]
def setup(base,offline):
    media=base/"media";folder=media/"TV"/(OFFLINE_TITLE if offline else TITLE);folder.mkdir(parents=True)
    p=folder/(f"{OFFLINE_TITLE} S01E01.mkv" if offline else f"{TITLE} (2021) S01E01.mkv")
    p.write_bytes(b"synthetic TV episode");p.with_suffix(".ar.srt").write_bytes(b"synthetic companion")
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from goodmpv.version import VERSION
    from goodmpv.mal import entry
    cfg=dict(firstRun=False,seenVersion=VERSION,libPath=str(media),autoScan=False,autoUpdate=False,posters=False,ssAuto=False,
        ssKey="",ssSync="Off",ssSave=False,subLang="Off",skAuto=False,skLib=False,libZoom="100%",vol=0,startFull=False,onTop="Never",winW=1440,winH=850)
    if not offline:
        cfg.update(simklToken="synthetic-sk",skClient="synthetic-skclient",simklUser="SyntheticSimkl",
            malOn=True,malToken="synthetic-mal",malClient="synthetic-malclient",malUser="SyntheticMAL",malExpires=time.time()+86400,
            simklPicks={TITLE:{"kind":"show","title":TITLE,"year":2021,"catalog_kind":"tv","ids":{"simkl":LOCAL}}})
        (base/"fixture-provider.json").write_text(json.dumps(INITIAL),encoding="utf-8")
        (base/"simkl_list.json").write_text(json.dumps(dict(user="SyntheticSimkl",items=skremote(INITIAL),activity="",at=time.time())),encoding="utf-8")
        malt=entry(mal_node(),{"status":"on_hold","num_episodes_watched":4,"score":9,"updated_at":"2026-12-18T00:00:00Z","start_date":"2026-10-01"})
        (base/"mal_list.json").write_text(json.dumps(dict(user="SyntheticMAL",items=[malt],at=time.time())),encoding="utf-8")
        cache=base/"simkl_info";cache.mkdir()
        for sid in SK_META:
            d=skdoc(sid);k="movies" if sid==MOVIE else "tv";eps=[] if sid==MOVIE else [dict(type="episode",season=1,episode=n,title=f"Episode {n}",aired=True,date="2026-01-01T00:00:00Z") for n in range(1,4)]
            (cache/f"{sid}.json").write_text(json.dumps(dict(at=time.time(),kind=k,show=d,eps=eps)),encoding="utf-8")
        (cache/f"{-MAL}.json").write_text(json.dumps(dict(at=time.time(),kind="anime",show=dict(title=ANIME,year=1998,status="ended",ids={"mal":MAL},poster="",runtime=24),eps=[dict(type="episode",season=1,episode=n,title=f"Episode {n}",aired=True,mal=MAL,malEp=n) for n in range(1,27)])),encoding="utf-8")
    (base/"settings.json").write_text(json.dumps(cfg),encoding="utf-8")
    (base/"history.json").write_text(json.dumps({os.path.normcase(str(p)):PARTIAL}),encoding="utf-8")

def phase(base,mode):
    offline=mode.startswith("offline");restart=mode.endswith("restart")
    os.environ.update(GOODMPV_HOME=str(base),GOODMPV_SELFTEST=str(base))
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from goodmpv import paths,console,library,netcache
    paths.LIB=os.environ.get("GOODMPV_TEST_LIB",paths.LIB)
    media=base/"media";title=OFFLINE_TITLE if offline else TITLE
    p=next(media.rglob("*.mkv"));original={str(v):v.read_bytes() for v in media.rglob("*") if v.is_file()}
    provider_path=base/"fixture-provider.json";statuses=json.loads(provider_path.read_text(encoding="utf-8")) if not offline else {};initial=dict(statuses)
    calls=[];writes=[];failed_attempts=[];fail_next=[False];unexpected=[];checks=[];errors=[]
    class Reply(io.BytesIO):
        def __init__(self,data):super().__init__(data);self.headers={"Content-Length":str(len(data))};self.status=200
    def reply(data):return Reply(json.dumps(data).encode())
    def changed(sid,to):statuses[str(sid)]=to;provider_path.write_text(json.dumps(statuses),encoding="utf-8")
    def urlopen(req,*a,**kw):
        u=urllib.parse.urlsplit(req.full_url if hasattr(req,"full_url") else str(req));method=req.get_method() if hasattr(req,"get_method") else "GET";q=urllib.parse.parse_qs(u.query);raw=getattr(req,"data",None)
        calls.append((method,u.netloc,u.path))
        if offline:unexpected.append((method,u.netloc,u.path));raise AssertionError("offline profile must not contact provider")
        if u.netloc=="data.simkl.in" and "calendar" in u.path:return reply([])
        if u.netloc=="api.simkl.com":
            data=json.loads(raw.decode()) if raw else None
            if u.path=="/sync/add-to-list" and method=="POST":
                if fail_next[0]:
                    fail_next[0]=False;failed_attempts.append(data)
                    raise urllib.error.HTTPError(req.full_url,503,"synthetic offline provider",{},io.BytesIO(b"{}"))
                writes.append(("simkl",data))
                assert isinstance(data,dict) and set(data)=={"shows"} and len(data["shows"])==1
                row=data["shows"][0];sid=int(row["ids"].get("simkl") or row["ids"].get("simkl_id"));assert sid in SK_META and sid!=MOVIE
                changed(sid,row["to"])
                return reply({"added":{"shows":[{"ids":{"simkl":sid},"to":row["to"]}]},"not_found":{"shows":[]}})
            if u.path=="/sync/activities":return reply({"all":json.dumps(statuses,sort_keys=True)})
            if u.path.startswith("/sync/all-items/"):
                kind=u.path.rsplit("/",1)[-1];out=[]
                for r in skremote(statuses):
                    if r["kind"]!=kind:continue
                    out.append(dict(**({"movie":skdoc(r["ids"]["simkl"])} if kind=="movies" else {"show":skdoc(r["ids"]["simkl"])}),status=r["status"],total_episodes_count=r["total"],watched_episodes_count=r["count"],not_aired_episodes_count=r["notAired"],last_watched=r["last"],next_to_watch=r["next"],last_watched_at=r["lastAt"],seasons=[{"number":1,"episodes":[{"number":1}]}] if r["count"] else []))
                return reply({kind:out})
            if "calendar" in u.path:return reply([])
            if u.path=="/search/file":return reply({"type":"episode","show":skdoc(LOCAL),"episode":{"season":1,"episode":1}})
            if u.path.startswith("/search/"):
                name=q.get("q",[""])[0];return reply([dict(skdoc(i),endpoint_type="movies" if i==MOVIE else "tv") for i in SK_META if SK_META[i][0]==name])
            for sid in SK_META:
                kind="movies" if sid==MOVIE else "tv"
                if u.path==f"/{kind}/{sid}":return reply(skdoc(sid))
                if u.path==f"/{kind}/episodes/{sid}":return reply([dict(type="episode",season=1,episode=n,title=f"Episode {n}",aired=True,date="2026-01-01T00:00:00Z") for n in range(1,4)])
        if u.netloc=="api.myanimelist.net":
            if u.path==f"/v2/anime/{MAL}/my_list_status" and method in ("PUT","PATCH"):
                data=urllib.parse.parse_qs(raw.decode());writes.append(("mal",data));to=data["status"][0];changed(-MAL,to)
                return reply({"status":to,"num_episodes_watched":4,"score":9})
            if u.path=="/v2/users/@me/animelist":return reply({"data":[{"node":mal_node(),"list_status":{"status":statuses[str(-MAL)],"num_episodes_watched":4,"score":9,"updated_at":"2026-12-18T00:00:00Z"}}]})
            if u.path==f"/v2/anime/{MAL}":return reply(mal_node())
        if u.netloc=="graphql.anilist.co":return reply({"data":{"Page":{"media":[]},"Media":None}})
        unexpected.append((method,u.netloc,u.path));raise AssertionError("unexpected request in hold fixture")
    orig_qreq=netcache._Manager.createRequest
    def qreq(obj,op,request,data=None):
        u=request.url()
        if u.scheme() in ("http","https"):
            unexpected.append(("Qt",u.host(),u.path()));request=QNetworkRequest(request);request.setUrl(QUrl.fromLocalFile(str(base/"blocked")))
        return orig_qreq(obj,op,request,data)
    sys.argv=["main.py"]
    import main
    class NullOutputs(main.player.mpv.MPV):
        def __init__(self,*a,**kw):kw.pop("wid",None);kw.update(vo="null",ao="null",hwdec="no");super().__init__(*a,**kw)
    class OffscreenHost(main.Host):
        def showEvent(self,ev):pass
        def _taskbar(self):return None
        def _updateFullscreenZOrder(self,*a,**kw):pass
        def attach(self,overlay):assert QGuiApplication.platformName()=="offscreen";overlay.resize(1440,850)
    def require(ok,label):assert ok,label;print("PASS:",label,flush=True);checks.append(label)
    def selftest(engine,_):
        win=engine.rootObjects()[0];ctx=engine.rootContext();lib=ctx.contextProperty("library");sk=ctx.contextProperty("simkl");mal=ctx.contextProperty("mal");si=ctx.contextProperty("showInfo");tr=ctx.contextProperty("tracker")
        hub=next(i for i in walk(win.contentItem()) if i.objectName()=="libraryHub")
        def item(name,parent=None):return next((i for i in walk(parent if parent is not None else win.contentItem()) if i.objectName()==name and i.isVisible()),None)
        def val(obj,k):return variant(obj.property(k))
        def lists():return val(si,"lists") or {}
        def ids_hold():return {int(r.get("sid") or 0) for r in lists().get("hold",[])}
        def ids_plan():return {int(r.get("sid") or 0) for rows in (lists().get("plan") or {}).values() for r in rows}
        def ids_my():return {int(r.get("sid") or 0) for r in lists().get("mylist",[])}
        def wait(pred,label):
            for _ in range(300):
                if pred():return
                yield 25
            print("WAIT",label,"hold",lists().get("hold"),"my",ids_my(),"plan",ids_plan(),"page",hub.property("page"),"writes",writes,"unexpected",unexpected,flush=True)
            raise AssertionError("timeout: "+label)
        def click(obj):
            assert obj is not None and obj.isVisible() and obj.isEnabled(),obj
            a=obj.parentItem()
            while a is not None:
                if a.metaObject().indexOfProperty("contentY")>=0 and a.metaObject().indexOfProperty("contentItem")>=0:
                    pos=obj.mapToItem(a.property("contentItem"),QPointF(0,0)).y()
                    if pos<a.property("contentY") or pos+obj.height()>a.property("contentY")+a.height():
                        a.setProperty("contentY",max(0,min(pos-10,a.property("contentHeight")-a.height())));QGuiApplication.processEvents()
                    break
                a=a.parentItem()
            QTest.mouseClick(win,Qt.LeftButton,Qt.NoModifier,obj.mapToScene(QPointF(obj.width()/2,obj.height()/2)).toPoint())
        def go_home():win.setProperty("selftestCmd","home");yield from wait(lambda:hub.property("page")=="home","home page");yield 150
        def open_local():
            g=next(g for g in lib._items["tv"] if g["title"]==title)
            win.setProperty("selftestCmd","show:"+g["id"])
            yield from wait(lambda:hub.property("page")=="show" and item("libraryHoldButton") is not None and item("libraryHoldButton").isEnabled(),"local detail Hold action")
            return g["id"]
        def open_remote(sid,kind,name,expect_hold=True):
            win.setProperty("selftestCmd",f"sk:{sid},{kind},{name}")
            yield from wait(lambda:hub.property("page")=="show" and (not expect_hold or item("libraryHoldButton") is not None and item("libraryHoldButton").isEnabled()),"remote detail Hold action")
            yield 180
            c=val(hub,"cur") or {}
            assert c.get("remote") and int(c.get("sid") or 0)==sid,(sid,c)
        def hold_button(held):
            yield from wait(lambda:item("libraryHoldButton") is not None and item("libraryHoldButton").isEnabled() and ("resume" in str(item("libraryHoldButton").property("text")).lower())==held,"correct detail Hold/Resume label")
            yield 220 # wait for responsive detail action layout to settle
            click(item("libraryHoldButton"))
        def shelf_tab(tab,sid=None,localid=None):
            yield from wait(lambda:item("libraryHoldTab-"+tab) is not None and item("libraryOnHoldShelf") is not None,"On Hold shelf "+tab)
            click(item("libraryHoldTab-"+tab));yield 200
            shelf=item("libraryOnHoldShelf");cards=[x for x in walk(shelf) if x.objectName()=="libraryOnHoldCard" and x.isVisible()]
            matches=[x for x in cards if (sid is not None and val(x,"card").get("sid")==sid) or (localid and val(x,"card").get("localId")==localid)]
            assert len(matches)==1,(tab,sid,[val(x,"card") for x in cards]);return matches[0]
        def check_order():
            plan=item("libraryPlanFilters");hold=item("libraryHoldFilters");local=item("libraryLocalFilters")
            require(plan is not None and hold is not None and local is not None and plan.mapToScene(QPointF()).y()<hold.mapToScene(QPointF()).y()<local.mapToScene(QPointF()).y(),"On Hold shelf is directly below Plan to watch and above Found Local")
        def no_media_changes():require({str(v):v.read_bytes() for v in media.rglob("*") if v.is_file()}==original and lib._h(str(p))==PARTIAL,"all hold/resume actions preserve media/subtitle bytes and watch progress")
        def cases():
            yield from wait(lambda:not lib.scanning and lib.scanState=="ready","actual startup scan")
            if offline:
                localid=yield from open_local()
                if not restart:
                    yield from hold_button(False)
                    yield from wait(lambda:any(r.get("localId")==localid for r in lists().get("hold",[])),"offline local hold appears")
                    require(not writes,"offline local Hold needs no account write")
                else:
                    require(any(r.get("localId")==localid for r in lists().get("hold",[])),"offline local-only Hold survives fresh process restart")
                yield from go_home();card=yield from shelf_tab("TV",localid=localid)
                require(len([r for r in lists().get("hold",[]) if r.get("localId")==localid])==1 and not ids_my() and not ids_plan(),"offline hold appears once, without an invented provider watchlist")
                click(card);yield from wait(lambda:hub.property("page")=="show" and (val(hub,"cur") or {}).get("id")==localid,"exact local held card opens")
                if restart:
                    yield from hold_button(True);yield from wait(lambda:not lists().get("hold"),"offline Resume removes hold")
                    require(True,"offline Resume clears local hold without losing physical Library item")
                no_media_changes();require(not unexpected and not calls,"offline hold never contacted a provider");return
            yield from wait(lambda:(OTHER in ids_hold() if restart else OTHER in ids_plan()) and PLAN in ids_plan() and LOCAL in ids_my(),"connected mock account lists")
            if not restart:
                require(-MAL in ids_hold() and HELD in ids_hold(),"already-on-hold MAL and Simkl titles appear automatically")
                check_order()
                localid=yield from open_local()
                fail_next[0]=True;yield from hold_button(False)
                yield from wait(lambda:failed_attempts and item("libraryHoldButton").isEnabled() and item("libraryHoldStatus") is not None,"native hold failure reported")
                require(LOCAL in ids_my() and LOCAL not in ids_hold() and statuses[str(LOCAL)]=="watching" and not writes,"provider rejection keeps prior watching state and creates no phantom Hold card")
                yield from hold_button(False);yield from wait(lambda:LOCAL in ids_hold() and LOCAL not in ids_my() and statuses[str(LOCAL)]=="hold","matched local TV moved to exact provider hold")
                require(sum(r.get("sid")==LOCAL for r in lists().get("hold",[]))==1 and OTHER in ids_plan() and statuses[str(OTHER)]=="plantowatch","same-title remote-only different TV identity stays in Plan")
                yield from go_home();card=yield from shelf_tab("TV",sid=LOCAL)
                click(card);yield from wait(lambda:hub.property("page")=="show" and (val(hub,"cur") or {}).get("id")==localid,"held exact local card route")
                require(True,"held exact local TV card reopens its original local detail rather than a same-title remake")
                yield from hold_button(True);yield from wait(lambda:LOCAL not in ids_hold() and LOCAL in ids_my() and statuses[str(LOCAL)]=="watching","resume returns local TV to prior watching list")
                yield from open_remote(OTHER,"tv",TITLE);yield from hold_button(False)
                yield from wait(lambda:OTHER in ids_hold() and OTHER not in ids_plan() and statuses[str(OTHER)]=="hold","remote-only planned TV hold")
                require(LOCAL in ids_my(),"remote-only same-title hold leaves exact local TV watching unaffected")
                # User explicitly excluded movies from On Hold: no UI control,
                # no backend toggle even by direct call, native Plan remains.
                yield from open_remote(MOVIE,"movies",FILM,expect_hold=False)
                before=len(writes)
                require(item("libraryHoldButton") is None and not tr.holdInfo("",MOVIE,"movies").get("available") and not tr.toggleHold("",MOVIE,"movies",FILM,2020),"movie detail and direct backend do not offer or permit On Hold")
                require(MOVIE in ids_plan() and MOVIE not in ids_hold() and statuses[str(MOVIE)]=="plantowatch" and len(writes)==before,"movie's provider Plan is unchanged and no movie hold is created")
                yield from go_home();require(item("libraryHoldTab-Movies") is None and not any(r.get("kind")=="movies" for r in lists().get("hold",[])),"On Hold shelf includes TV and Anime only, never a Movies tab/card")
                anime_card=yield from shelf_tab("Anime",sid=-MAL)
                click(anime_card);yield from wait(lambda:hub.property("page")=="show" and (val(hub,"cur") or {}).get("sid")==-MAL,"exact MAL held title detail")
                yield from hold_button(True);yield from wait(lambda:-MAL not in ids_hold() and statuses[str(-MAL)]=="watching","resume existing MAL on_hold entry")
                require(True,"already-held provider anime resumes exact MAL ID, with native status only")
                expected=[("simkl",LOCAL,"hold"),("simkl",LOCAL,"watching"),("simkl",OTHER,"hold"),("mal",MAL,"watching")]
                actual=[]
                for owner,data in writes:
                    if owner=="simkl":r=data["shows"][0];actual.append((owner,int(r["ids"].get("simkl") or r["ids"].get("simkl_id")),r["to"]))
                    else:actual.append((owner,MAL,data["status"][0]));assert set(data)=={"status"}
                require(actual==expected,"only exact requested provider status changes occur, no duplicate scrobble, watch count or movie plan mutation")
            else:
                require(OTHER in ids_hold() and OTHER not in ids_plan() and statuses[str(OTHER)]=="hold","held remote-only TV remains held after app restart")
                yield from go_home();card=yield from shelf_tab("TV",sid=OTHER);click(card)
                yield from wait(lambda:hub.property("page")=="show" and (val(hub,"cur") or {}).get("sid")==OTHER,"remote held card exact route after restart")
                require((val(hub,"cur") or {}).get("remote") is True,"remote held remake never routes to the differently matched local TV title")
                yield from hold_button(True);yield from wait(lambda:OTHER not in ids_hold() and OTHER in ids_plan() and statuses[str(OTHER)]=="plantowatch","Resume restores exact pre-hold Plan status across restart")
                require(len(writes)==1 and writes[0][0]=="simkl" and writes[0][1]["shows"][0]["to"]=="plantowatch","resume after restart sends one exact prior Plan status mutation")
                require(MOVIE in ids_plan() and MOVIE not in ids_hold() and statuses[str(MOVIE)]=="plantowatch","movies remain in original Plan without On Hold after restart")
            no_media_changes();require(not unexpected,"all provider requests intercepted by mock fixtures")
        g=cases()
        def step():
            try:QTimer.singleShot(next(g),step)
            except StopIteration:QGuiApplication.instance().quit()
            except Exception:errors.append(traceback.format_exc());print(errors[-1],flush=True);QGuiApplication.instance().quit()
        QTimer.singleShot(250,step)
    with patch.object(main,"_selftest",selftest),patch.object(main,"Host",OffscreenHost),patch.object(main.player.mpv,"MPV",NullOutputs),\
         patch.object(library.Library,"_startThumbs",lambda self:None),patch.object(library.Library,"wantStills",lambda *a:None),\
         patch.object(console,"_real_urlopen",urlopen),patch.object(urllib.request,"urlopen",urlopen),patch.object(netcache._Manager,"createRequest",qreq):rc=main.main()
    print(len(checks),"focused On Hold UI checks passed",mode,flush=True)
    return int(bool(rc or errors or unexpected or not checks))

if __name__=="__main__":
    if len(sys.argv)>1:sys.exit(phase(Path(sys.argv[1]),sys.argv[2]))
    with tempfile.TemporaryDirectory(prefix="GoodMPV-hold-qa-",ignore_cleanup_errors=True) as d:
        base=Path(d);connected=base/"connected";offline=base/"offline";connected.mkdir();offline.mkdir();setup(connected,False);setup(offline,True)
        for folder,mode in ((connected,"connected"),(connected,"connected-restart"),(offline,"offline"),(offline,"offline-restart")):
            r=subprocess.run([sys.executable,"-B",str(Path(__file__).resolve()),str(folder),mode])
            if r.returncode:sys.exit(r.returncode)
