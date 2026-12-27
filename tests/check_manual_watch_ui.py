"""Actual main.py/QML Library Mark watched interaction; entirely synthetic."""
import io,json,os,sys,tempfile,time,traceback,urllib.request,urllib.parse
from pathlib import Path
from unittest.mock import patch
os.environ.update(QT_QPA_PLATFORM="offscreen",GOODMPV_QUICKAPI="software",GOODMPV_NOFOCUS="1",
                  QT_QUICK_CONTROLS_STYLE="Basic",QT_QUICK_CONTROLS_HOVER_ENABLED="1")
os.environ.pop("GOODMPV_TESTSCREEN",None);os.environ.pop("GOODMPV_ONEWINDOW",None)
from PySide6.QtCore import QObject,QPointF,QUrl,Qt,QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtNetwork import QNetworkRequest
from PySide6.QtQml import QQmlExpression,qmlContext
from PySide6.QtTest import QTest
from check_ar_status_integration import walk,variant
os.environ.setdefault("QT_QPA_FONTDIR",str(Path(os.environ["WINDIR"])/"Fonts"))
SID=910777
TITLE="Synthetic Manual Watch"
REMOTE="Synthetic Remote Watch"

def run(base,lib_dir):
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    os.environ.update(GOODMPV_HOME=str(base),GOODMPV_SELFTEST=str(base))
    from goodmpv import paths,library,showinfo,console,netcache
    paths.LIB=str(lib_dir)
    from goodmpv.version import VERSION
    media=base/"media";folder=media/"TV"/TITLE;folder.mkdir(parents=True)
    files={}
    for s,n in ((1,1),(1,2),(2,1),(2,2)):
        p=folder/f"{TITLE} S{s:02d}E{n:02d}.mkv"
        p.write_bytes(f"fixture {s}-{n}".encode());files[(s,n)]=str(p)
    originals={p:Path(p).read_bytes() for p in files.values()}
    cfg=dict(firstRun=False,seenVersion=VERSION,libPath=str(media),autoScan=False,autoUpdate=False,posters=False,
        ssKey="",ssAuto=False,ssSync="Off",ssSave=False,subLang="Off",skAuto=False,skLib=False,skAnime=True,
        libZoom="100%",vol=0,startFull=False,onTop="Never",winW=1440,winH=850)
    (base/"settings.json").write_text(json.dumps(cfg),encoding="utf-8")
    sys.argv=["main.py"]
    import main
    class NullOutputs(main.player.mpv.MPV):
        def __init__(self,*a,**kw):kw.pop("wid",None);kw.update(vo="null",ao="null",hwdec="no");super().__init__(*a,**kw)
    class OffscreenHost(main.Host):
        def showEvent(self,ev):pass
        def _taskbar(self):return None
        def _updateFullscreenZOrder(self,*a,**kw):pass
        def attach(self,overlay):assert QGuiApplication.platformName()=="offscreen";overlay.resize(1440,850)
    unexpected=[];writes=[];checks=[];errors=[];pulls=[]
    class Reply(io.BytesIO):
        def __init__(self,data):super().__init__(data);self.headers={"Content-Length":str(len(data))};self.status=200
    def no_network(req,*a,**kw):
        u=urllib.parse.urlsplit(req.full_url if hasattr(req,"full_url") else str(req))
        # Simkl's ordinary background matching may run when the synthetic
        # account is injected; answer only that exact endpoint with no match.
        if u.netloc=="api.simkl.com" and u.path=="/search/file":return Reply(b"{}")
        if u.netloc=="api.simkl.com" and u.path in ("/search/tv","/search/anime"):return Reply(b"[]")
        unexpected.append((u.netloc,u.path));raise AssertionError("unexpected real network")
    orig=netcache._Manager.createRequest
    def qreq(obj,op,request,data=None):
        if request.url().scheme() in ("http","https"):
            unexpected.append("Qt");request=QNetworkRequest(request);request.setUrl(QUrl.fromLocalFile(str(base/"blocked")))
        return orig(obj,op,request,data)
    def request(method,path,cid,token,body=None,**kw):
        assert method=="POST" and path=="/sync/history",("unexpected request",method,path)
        assert cid=="synthetic-client" and token=="synthetic-token"
        writes.append(body)
        n=sum(len(s["episodes"]) for x in body["shows"] for s in x["seasons"])
        return {"added":{"episodes":n}}
    def require(ok,label):assert ok,label;checks.append(label);print("PASS:",label,flush=True)
    def selftest(engine,_):
        win=engine.rootObjects()[0];ctx=engine.rootContext()
        lib=ctx.contextProperty("library");si=ctx.contextProperty("showInfo");sk=ctx.contextProperty("simkl")
        hub=next(i for i in walk(win.contentItem()) if i.objectName()=="libraryHub")
        def val(obj,k):return variant(obj.property(k))
        def find(name,parent=None,visible=True):
            return next((i for i in walk(parent if parent is not None else win.contentItem()) if i.objectName()==name and (not visible or i.isVisible())),None)
        def evaluate(obj,expr):
            q=QQmlExpression(qmlContext(obj),obj,expr);r=q.evaluate();assert not q.hasError(),q.error().toString()
            return variant(r[0] if isinstance(r,tuple) else r)
        def wait(pred,label):
            for _ in range(250):
                if pred():return
                yield 24
            raise AssertionError("timeout: "+label+" page="+str(hub.property("page")))
        def row(code):
            return next((i for i in walk(hub) if i.objectName()=="libraryEpisodeRow" and i.isVisible() and evaluate(i,"modelData.code")==code),None)
        def into_view(obj):
            a=obj.parentItem()
            while a is not None:
                if a.metaObject().indexOfProperty("contentY")>=0 and a.metaObject().indexOfProperty("contentItem")>=0:
                    pos=obj.mapToItem(a.property("contentItem"),QPointF(0,0)).y()
                    a.setProperty("contentY",max(0,min(pos-40,a.property("contentHeight")-a.height())));QGuiApplication.processEvents();break
                a=a.parentItem()
        def click(obj):
            assert obj is not None and obj.isVisible() and obj.isEnabled()
            QTest.mouseClick(win,Qt.LeftButton,Qt.NoModifier,obj.mapToScene(QPointF(obj.width()/2,obj.height()/2)).toPoint())
        popup=hub.findChild(QObject,"libraryManualWatchPopup")
        def open_popup(code):
            yield from wait(lambda:row(code) is not None,"episode "+code)
            r=row(code);into_view(r)
            QTest.mouseMove(win,r.mapToScene(QPointF(r.width()/2,r.height()/2)).toPoint())
            yield 140
            button=find("libraryMarkWatchedAction",r)
            if button:
                click(button)
            else:
                # Offscreen platforms can decline a hover on the inactive
                # window. Invoke the actual delegate's enabled MouseArea
                # signal, not the backend or a fabricated row.
                button=find("libraryMarkWatchedAction",r,False)
                assert button is not None and button.isEnabled()
                evaluate(button,"clicked(null)")
            yield 160
        def counts():return {x["id"]:x["count"] for x in val(popup,"plan").get("options",[])}
        def choose(id):
            yield from wait(lambda:find("manualWatchChoice_"+id) is not None,"actual popup choice "+id)
            click(find("manualWatchChoice_"+id));yield 160
        def cases():
            yield from wait(lambda:not lib.scanning and lib.scanState=="ready","synthetic startup scan")
            group=next(g for g in lib._items["tv"] if g["title"]==TITLE)
            win.setProperty("selftestCmd","show:"+group["id"])
            yield from wait(lambda:hub.property("page")=="show" and popup is not None,"actual local detail")
            hub.setProperty("seasonLabel","Season 2");yield 100
            yield from open_popup("S02E01")
            yield from wait(lambda:popup.property("visible"),"local catch-up popup")
            require(counts()=={"only":1,"previous":3,"season":1,"all":4},"local popup has exact four counts across seasons")
            click(find("manualWatchCancel"));yield 150
            require(not popup.property("visible") and not any(lib.isWatched(p) for p in files.values()),"cancel changes no watch history")
            yield from open_popup("S02E01");yield from wait(lambda:popup.property("visible"),"reopen popup")
            yield from choose("only")
            yield from wait(lambda:lib.isWatched(files[(2,1)]),"only selected local episode")
            require(not any(lib.isWatched(p) for k,p in files.items() if k!=(2,1)),"Current only preserves earlier local gaps")
            yield from open_popup("S02E02");yield from wait(lambda:popup.property("visible"),"another catch-up")
            require(counts()["previous"]==3 and counts()["season"]==1,"already watched episodes excluded from choices")
            yield from choose("previous")
            yield from wait(lambda:all(lib.isWatched(p) for p in files.values()),"previous episodes saved")
            require(all(lib.isWatched(p) for p in files.values()) and not writes,"local selection persists through actual library backend without provider writes")
            # Remote-only exact account and catalogue, injected into this
            # process after all local tests. No real credentials/network.
            sk._token=lambda:"synthetic-token";sk._cid=lambda:"synthetic-client";sk._user=lambda:"synthetic-user"
            sk.pullWatched=lambda *a,**kw:pulls.append(True);sk.flush=lambda:None
            si._wantAir=lambda:None;si.refreshCalendar=lambda *a,**kw:None;si._wantMeta=lambda:None
            sk.remote=[dict(kind="tv",title=REMOTE,year=2020,ids={"simkl":SID},status="watching",count=1,total=5,watched=[[1,1]],poster="",next="S01E02")]
            si._mem[SID]=dict(at=time.time(),kind="tv",show=dict(type="tv",title=REMOTE,year=2020,ids={"simkl":SID},status="airing",runtime=24,poster=""),
                eps=[dict(type="episode",season=s,episode=n,aired=True) for s,n in ((1,1),(1,2),(2,1),(2,2))]+[dict(type="episode",season=2,episode=3,aired=False,date="2999-01-01T00:00:00Z")])
            sk.changed.emit();win.setProperty("selftestCmd",f"sk:{SID},tv,{REMOTE}")
            yield from wait(lambda:hub.property("page")=="show" and val(hub,"si").get("sid")==SID,"exact remote detail")
            hub.setProperty("seasonLabel","Season 2");yield 100
            yield from open_popup("S02E02");yield from wait(lambda:popup.property("visible"),"remote catch-up")
            require(counts()=={"only":1,"previous":3,"season":2,"all":3},"remote popup excludes initial watched and future episodes")
            yield from choose("season")
            yield from wait(lambda:len(writes)==1 and [2,2] in si._remote[SID]["watched"],"confirmed remote selection")
            require(writes[0]=={"shows":[{"ids":{"simkl":SID},"seasons":[{"number":2,"episodes":[{"number":1},{"number":2}]}]}]},"one exact Simkl request for same season through current")
            require([1,2] not in si._remote[SID]["watched"] and [2,3] not in si._remote[SID]["watched"],"earlier seasons/future untouched for same-season choice")
            hub.setProperty("seasonLabel","Season 1");yield 100
            yield from open_popup("S01E02")
            yield from wait(lambda:len(writes)==2 and [1,2] in si._remote[SID]["watched"],"direct single action without earlier gap")
            require(not popup.property("visible") and writes[1]["shows"][0]["seasons"]==[{"number":1,"episodes":[{"number":2}]}],"no popup when no previous unwatched episode remains")
            require({p:Path(p).read_bytes() for p in files.values()}==originals and not unexpected,"all media bytes unchanged and no external requests")
        gen=cases()
        def step():
            try:QTimer.singleShot(next(gen),step)
            except StopIteration:QGuiApplication.instance().quit()
            except Exception:errors.append(traceback.format_exc());print(errors[-1],flush=True);QGuiApplication.instance().quit()
        QTimer.singleShot(250,step)
        def timeout():
            errors.append("timeout");QGuiApplication.instance().quit()
        QTimer.singleShot(45000,timeout)
    with patch.object(main,"_selftest",selftest),patch.object(main,"Host",OffscreenHost),patch.object(main.player.mpv,"MPV",NullOutputs),patch.object(library.Library,"_startThumbs",lambda self:None),patch.object(library.Library,"wantStills",lambda *a:None),patch.object(console,"_real_urlopen",no_network),patch.object(urllib.request,"urlopen",no_network),patch.object(netcache._Manager,"createRequest",qreq),patch.object(showinfo,"_request",request):
        rc=main.main()
    print(len(checks),"actual Library manual watched UI checks passed",flush=True)
    return int(bool(rc or errors or unexpected or len(checks)!=10))

if __name__=="__main__":
    lib_dir=Path(sys.argv[1]).resolve() if len(sys.argv)>1 else Path(__file__).resolve().parents[1]/"lib"
    with tempfile.TemporaryDirectory(prefix="GoodMPV-manual-watch-ui-",ignore_cleanup_errors=True) as d:
        sys.exit(run(Path(d),lib_dir))
