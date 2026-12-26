"""Targeted actual-entrypoint tests of the Rescan & Rename review workflow.

The fresh-install, restart, and existing-install cases run in separate
processes. Media and account/profile are synthetic and temporary; all provider
GET/POST and Qt network requests are intercepted. No actual desktop file-picker
or user profile access. The actual QML controls and backend transaction run.
"""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.parse
import urllib.request
import urllib.error
from unittest.mock import patch

os.environ.update(QT_QPA_PLATFORM="offscreen", GOODMPV_QUICKAPI="software",
                  GOODMPV_NOFOCUS="1", QT_QUICK_CONTROLS_STYLE="Basic",
                  QT_QUICK_CONTROLS_HOVER_ENABLED="1")
os.environ.pop("GOODMPV_TESTSCREEN", None)
os.environ.pop("GOODMPV_ONEWINDOW", None)
from PySide6.QtCore import QEvent, QObject, QPointF, QUrl, Qt, QTimer
os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"]) / "Fonts"))
from PySide6.QtGui import QGuiApplication, QKeyEvent
from PySide6.QtNetwork import QNetworkRequest
from PySide6.QtQml import QQmlExpression, qmlContext
from PySide6.QtTest import QTest
from check_ar_status_integration import walk, variant

TITLE="Fixture Saga" # same name used for three different exact fake provider IDs
IDS={"tv":2121001,"anime":1998002,"movies":2020003}
YEAR={"tv":2021,"anime":1998,"movies":2020}
EXISTING_ID=2018004;EXISTING_TITLE="Existing Series"
PARTIAL={"watched":False,"pos":15.,"dur":60.,"last":2000.}


def fixture_folders(base):
    media=base/"media"
    return dict(media=media,batch=media/"TV"/"Batch",single=media/"TV"/"Unidentified",movie=media/"Movies"/"Unknown Film",known=media/"TV"/EXISTING_TITLE)


def snapshots(folders):
    return {key:{p.name:p.read_bytes() for p in folder.iterdir() if p.is_file()} for key,folder in folders.items() if key!="media"}


def setup(base,fresh):
    f=fixture_folders(base)
    contents={"batch":{"01.mkv","02.mkv","03.mkv","01.ar.srt","02.en.ass","notes.txt","99.srt"},
              "single":{"A.mkv","A.ar.srt","unrelated.srt"},
              "movie":{"Untitled clip.mkv","Untitled clip.en.srt"},
              "known":{"Existing Series S01E01.mkv","Existing Series S01E01.srt"}}
    for key,names in contents.items():
        f[key].mkdir(parents=True)
        for n in names:(f[key]/n).write_bytes((key+": synthetic "+n).encode())
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from goodmpv.version import VERSION
    cfg=dict(firstRun=bool(fresh),seenVersion=VERSION,libPath=str(f["media"]),autoScan=False,autoUpdate=False,
        posters=False,ssAuto=False,ssKey="",ssSync="Off",ssSave=False,subLang="Off",skAuto=False,skLib=False,
        simklToken="synthetic-token",skClient="synthetic-client",simklUser="SyntheticAccount",
        libZoom="100%",vol=0,startFull=False,onTop="Never",winW=1280,winH=800,
        simklPicks={EXISTING_TITLE:dict(kind="show",title=EXISTING_TITLE,year=2018,catalog_kind="tv",ids={"simkl":EXISTING_ID})})
    (base/"settings.json").write_text(json.dumps(cfg),encoding="utf-8")
    (base/"simkl_list.json").write_text(json.dumps(dict(user="SyntheticAccount",items=[],activity="",at=time.time())),encoding="utf-8")
    hist={os.path.normcase(str(f["known"]/"Existing Series S01E01.mkv")):PARTIAL,
          os.path.normcase(str(f["batch"]/"01.mkv")):PARTIAL}
    (base/"history.json").write_text(json.dumps(hist),encoding="utf-8")


def phase(base,mode):
    os.environ.update(GOODMPV_HOME=str(base),GOODMPV_SELFTEST=str(base))
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from goodmpv import paths, console, library, netcache
    f=fixture_folders(base);original=snapshots(f)
    calls=[];unexpected=[];writes=[];checks=[];errors=[]
    class Reply(io.BytesIO):
        def __init__(self,data):super().__init__(data);self.headers={"Content-Length":str(len(data))};self.status=200
    def doc(kind):
        return dict(title=TITLE,year=YEAR[kind],ids={"simkl":IDS[kind],"simkl_id":IDS[kind]},
            type="movie" if kind=="movies" else kind,kind=kind,endpoint_type=kind,
            poster="",status="ended",runtime=24 if kind=="anime" else 55,
            ratings={"simkl":{"rating":8.8}},total_episodes=10)
    def known_doc():return dict(title=EXISTING_TITLE,year=2018,ids={"simkl":EXISTING_ID},type="tv",poster="",status="ended",runtime=24)
    def reply(data):return Reply(json.dumps(data).encode())
    def urlopen(req,*a,**kw):
        url=req.full_url if hasattr(req,"full_url") else str(req)
        method=req.get_method() if hasattr(req,"get_method") else "GET"
        u=urllib.parse.urlsplit(url);query=urllib.parse.parse_qs(u.query);data=json.loads(req.data.decode()) if getattr(req,"data",None) else None
        calls.append((method,u.path,query,data))
        if u.netloc=="api.simkl.com":
            if u.path.startswith("/search/"):
                if u.path=="/search/file":
                    if data and EXISTING_TITLE in data.get("file",""):
                        return reply(dict(type="episode",show=known_doc(),episode={"season":1,"episode":1}))
                    return reply({})
                q=query.get("q",[""])[0]
                if q=="Provider Error":raise urllib.error.HTTPError(url,503,"synthetic service unavailable",{},io.BytesIO(b'{"error":"offline"}'))
                if q in ("No Fixture Match", "A", "Untitled clip", "01", "02", "03"):return reply([])
                if q==EXISTING_TITLE:return reply([known_doc()])
                if u.path=="/search/all":return reply([doc(k) for k in IDS])
                if u.path in ("/search/tv","/search/anime","/search/movie"):
                    return reply([doc({"movie":"movies"}.get(u.path.rsplit("/",1)[-1],u.path.rsplit("/",1)[-1]))])
                return reply([])
            for kind,sid in IDS.items():
                if u.path==f"/{kind}/{sid}":return reply(doc(kind))
                if u.path==f"/{kind}/episodes/{sid}":
                    return reply([dict(type="episode",season=1,episode=n,title=f"Episode {n}",aired=True) for n in range(1,11)])
            if u.path==f"/tv/{EXISTING_ID}":return reply(known_doc())
            if u.path==f"/tv/episodes/{EXISTING_ID}":return reply([dict(type="episode",season=1,episode=1,title="Existing episode",aired=True)])
            if u.path=="/sync/activities":return reply({"all":"synthetic"})
            if u.path.startswith("/sync/all-items/"):return reply({u.path.rsplit("/",1)[-1]:[]})
            if u.path.startswith("/calendar/"):return reply([])
            if u.path.startswith("/sync/"):writes.append((u.path,data));return reply({})
            # Wrong identity routes are mocked provider failures.
            if any(str(i) in u.path for i in IDS.values()):
                raise urllib.error.HTTPError(url,404,"synthetic wrong endpoint",{},io.BytesIO(b"{}"))
        unexpected.append((method,u.netloc,u.path));raise AssertionError("unexpected request in isolated fixture")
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
        def attach(self,overlay):assert QGuiApplication.platformName()=="offscreen";overlay.resize(1280,800)
    def require(ok,label):
        assert ok,label
        print("PASS:",label,flush=True);checks.append(label)
    def selftest(engine,_):
        root=engine.rootObjects()[0];ctx=engine.rootContext()
        lib=ctx.contextProperty("library");settings=ctx.contextProperty("settings");catalog=ctx.contextProperty("renameCatalog")
        hub=next(i for i in walk(root.contentItem()) if i.objectName()=="libraryHub")
        def named(name):return [i for i in walk(root.contentItem()) if i.objectName()==name]
        def item(name):return next((i for i in named(name) if i.isVisible()),None)
        def by_text(text):return next((i for i in walk(root.contentItem()) if i.isVisible() and i.metaObject().indexOfProperty("text")>=0 and i.property("text")==text and hasattr(i,"isEnabled") and i.isEnabled() and hasattr(i,"clicked")),None)
        def dialog():return root.findChild(QObject,"libraryRenameDialog")
        def value(obj,k):return variant(obj.property(k))
        def evaluate(obj,expr):
            q=QQmlExpression(qmlContext(obj),obj,expr);v=q.evaluate();assert not q.hasError(),q.error().toString();return variant(v[0] if isinstance(v,tuple) else v)
        def wait(pred,label,limit=300):
            for _ in range(limit):
                if pred():return
                yield 25
            d=dialog();print("WAIT",label,"scan",lib.scanState,"firstRun",settings.get("firstRun"),"reviewPending",lib.property("renameReviewPending"),"dialog",d.property("stage") if d else None,"notice",d.property("notice") if d else None,"net",[(m,p) for m,p,_,_ in calls[-12:]],flush=True)
            raise AssertionError("timeout: "+label)
        def pt(obj):return obj.mapToScene(QPointF(obj.width()/2,obj.height()/2)).toPoint()
        def click(obj):
            assert obj is not None and obj.isVisible() and obj.isEnabled(),obj
            # Scroll an actual Flickable viewport to its target row; no OS mouse.
            a=obj.parentItem()
            while a is not None:
                if a.metaObject().indexOfProperty("contentY")>=0 and a.metaObject().indexOfProperty("contentItem")>=0:
                    content=a.property("contentItem");pos=obj.mapToItem(content,QPointF(0,0)).y()
                    if pos < a.property("contentY") or pos+obj.height()>a.property("contentY")+a.height():
                        a.setProperty("contentY",max(0,min(pos-10,a.property("contentHeight")-a.height())))
                        QGuiApplication.processEvents()
                    break
                a=a.parentItem()
            QTest.mouseClick(root,Qt.LeftButton,Qt.NoModifier,pt(obj))
        def enter(obj,text):
            click(obj);obj.forceActiveFocus();QTest.keyClick(root,Qt.Key_A,Qt.ControlModifier);QTest.keyClick(root,Qt.Key_Backspace)
            for c in text:
                k=Qt.Key_Space if c==" " else Qt.Key(ord(c.upper()));mods=Qt.ShiftModifier if c.isupper() else Qt.NoModifier
                QGuiApplication.sendEvent(root,QKeyEvent(QEvent.KeyPress,k,mods,c));QGuiApplication.sendEvent(root,QKeyEvent(QEvent.KeyRelease,k,mods,c))
            assert str(obj.property("text"))==text,(obj.objectName(),obj.property("text"),text)
        def assert_known():
            p=str(f["known"]/"Existing Series S01E01.mkv")
            exact=lib.providerIdentity(p)
            assert exact and exact.get("id")==EXISTING_ID and lib._h(p)==PARTIAL and snapshots(f)["known"]==original["known"]
        def open_settings():
            root.setProperty("selftestCmd","settings")
            yield from wait(lambda:root.property("settingsOpen") and item("shortcutSettingsPanel") is not None,"Settings opened")
            root.setProperty("selftestCmd","tab:library")
            yield from wait(lambda:item("libraryRenameSettingsAction") is not None,"Settings / Library Rescan & Rename action")
            click(item("libraryRenameSettingsAction"))
            yield from wait(lambda:dialog() is not None and dialog().property("opened"),"review from Settings")
            yield 150
        def close_dialog():
            click(item("libraryRenameCancel"))
            yield from wait(lambda:not dialog().property("opened"),"review closed")
            yield 180
        def no_old_header():
            assert all(item(n) is None for n in ("libraryRenameButton","libraryRenameShow","libraryRenameSuggested"))
            banner=item("libraryRenameBanner")
            if banner is not None:
                assert not any(hasattr(x,"clicked") for x in walk(banner)),"informational count cannot be another review launcher"
        def select_candidate():
            rows=variant(lib.property("renameCandidates")) or []
            ix=next(i for i,r in enumerate(rows) if Path(r["folder"])==f["batch"])
            yield from wait(lambda:item(f"libraryRenameCandidate-{ix}") is not None,"numeric batch candidate")
            click(item(f"libraryRenameCandidate-{ix}"));yield 120
        def select_file(path):
            # Execute actual accepted-folder helper with our synthetic local
            # folder URL (OS dialog itself left closed). Use actual file filter
            # and row click, never bypass the catalog or preview/confirmation.
            evaluate(dialog(),"browseFolder("+json.dumps(str(path.parent))+")")
            yield 200
            field=item("libraryRenameFileFilter")
            if field is not None:
                # QML filter receives basename as normal typed user input.
                # Use exact text insertion for punctuation (safe scoped event).
                click(field);field.forceActiveFocus();QTest.keyClick(root,Qt.Key_A,Qt.ControlModifier)
                for c in path.stem:
                    k=Qt.Key_Space if c==" " else Qt.Key(ord(c.upper()))
                    mods=Qt.ShiftModifier if c.isupper() else Qt.NoModifier
                    QGuiApplication.sendEvent(root,QKeyEvent(QEvent.KeyPress,k,mods,c));QGuiApplication.sendEvent(root,QKeyEvent(QEvent.KeyRelease,k,mods,c))
                assert field.property("text")==path.stem
                yield 200
            rows=value(dialog(),"displayedFiles") or []
            ix=next(i for i,r in enumerate(rows) if Path(r["path"])==path)
            row=item(f"libraryRenameFile-{ix}")
            assert row is not None,(path, value(dialog(),"stage"))
            click(row);yield 150
        def search(txt,wanted=None):
            yield from wait(lambda:item("libraryRenameCatalogQuery") is not None,"actual catalog query field")
            enter(item("libraryRenameCatalogQuery"),txt)
            click(item("libraryRenameCatalogSearch"))
            if wanted is None:
                yield from wait(lambda:catalog.property("query")==txt and catalog.property("state") in ("ready","error","rate_limited","unavailable") and not (value(catalog,"results") or []) and any(q.get("q",[""])[0]==txt for _,_,q,_ in calls),"empty or failed catalog response")
                assert item("libraryRenameCatalogResult-0") is None
                return
            yield from wait(lambda:catalog.property("state")=="ready" and any(r.get("sid")==IDS[wanted] for r in value(catalog,"results") or []),"exact catalog results")
            rows=value(dialog(),"resultRows")
            require(all(r.get("title")==TITLE and r.get("sid")==IDS.get(r.get("kind")) and r.get("year")==YEAR.get(r.get("kind")) for r in rows),"catalog distinguishes matching title by exact provider type, year and ID")
            ix=next(i for i,r in enumerate(rows) if r["sid"]==IDS[wanted] and r["kind"]==wanted)
            assert rows[ix]["year"]==YEAR[wanted]
            yield 150
            row=item(f"libraryRenameCatalogResult-{ix}")
            labels=[str(i.property("text")) for i in walk(row) if i.isVisible() and i.metaObject().indexOfProperty("text")>=0]
            require(any(str(YEAR[wanted]) in t for t in labels) and any(str(IDS[wanted]) in t for t in labels),"actual result row displays exact chosen release year and ID")
            click(row);yield 120
        def choose_mapping(kind,episode=None):
            if kind!="movies":
                yield from wait(lambda:item("libraryRenameFileSeason") is not None or item("libraryRenameSeason") is not None,"series season mapping")
                season=item("libraryRenameFileSeason") or item("libraryRenameSeason")
                enter(season,"1")
                if episode is not None:
                    field=item("libraryRenameFileEpisode");assert field is not None
                    assert str(field.property("text")) in ("", "0"),"numberless file must not guess an episode"
                    enter(field,str(episode))
            else:
                assert item("libraryRenameFileSeason") is None and item("libraryRenameFileEpisode") is None,"movie requires no guessed episode code"
            yield from wait(lambda:item("libraryRenameAddFile") is not None and item("libraryRenameAddFile").isEnabled(),"add exact chosen file mapping")
            click(item("libraryRenameAddFile"));yield 180
            yield from wait(lambda:item("libraryRenamePreview") is not None and item("libraryRenamePreview").isEnabled(),"draft ready for explicit preview")
            click(item("libraryRenamePreview"));yield 180
            yield from wait(lambda:item("libraryRenameApply") is not None and item("libraryRenameApply").isEnabled(),"exact rename preview")
            data=value(dialog(),"preview") or {}
            mapping={r["oldName"]:r["newName"] for r in data["rows"]}
            for ix,r in enumerate(data["rows"]):
                row=item(f"libraryRenameRow-{ix}");assert row is not None
                labels=[str(i.property("text")) for i in walk(row) if i.isVisible() and i.metaObject().indexOfProperty("text")>=0]
                assert r["oldName"] in labels and any(t.endswith(r["newName"]) for t in labels)
            assert mapping
            return mapping
        def expected(before,mapping):return {mapping.get(n,n):v for n,v in before.items()}
        def confirm(key,mapping):
            before=snapshots(f)
            click(item("libraryRenameApply"))
            wanted=expected(before[key],mapping)
            yield from wait(lambda:snapshots(f)[key]==wanted and not lib.scanning and lib.scanState=="ready","explicit native rename plus rescan")
            require(all(snapshots(f)[k]==before[k] for k in before if k!=key),"confirmed rename is scoped to exact selected folder")
        def check_identified(path,kind,episode=None):
            p=str(path);meta=lib.providerIdentity(p);it=lib.item(p)
            assert meta and meta.get("id")==IDS[kind] and meta.get("kind")==kind and meta.get("year")==YEAR[kind],(meta,it)
            if kind=="movies":assert it["kind"]=="movie"
            else:assert it["kind"]=="episode" and it["category"]==kind and it["season"]==1 and it["episode"]==episode
        def cases():
            yield from wait(lambda:not lib.scanning and lib.scanState=="ready","completed real scan")
            assert_known()
            require(True,"existing exact Library identity and progress retained")
            if mode=="fresh":
                require(settings.get("firstRun") is True and not (dialog() and dialog().property("opened")),"rename review waits until first-time setup is complete")
                root.setProperty("selftestCmd","wizard");yield 120
                root.setProperty("selftestCmd","wiz:5")
                yield from wait(lambda:by_text("Open my library") is not None,"actual wizard finish button")
                yield 2650 # initial wizard Hello overlay is intentionally animated
                click(by_text("Open my library"))
                yield from wait(lambda:settings.get("firstRun") is False and dialog() and dialog().property("opened"),"first completed scan presents one review prompt")
                require(snapshots(f)==original,"initial review offers identification without touching any files")
                yield from close_dialog()
                before=snapshots(f);lib.scan();yield from wait(lambda:not lib.scanning and lib.scanState=="ready","second scan")
                yield 300
                require(not dialog().property("opened") and snapshots(f)==before,"dismissed first-run review never repeats on subsequent scan")
            else:
                yield 350
                require(not (dialog() and dialog().property("opened")),"restart or existing install does not auto-open first-time review")
            no_old_header();require(True,"old Library header/show launchers removed; any unresolved notice is informational only")
            if mode=="restart":
                for n in range(1,4):check_identified(f["batch"]/f"{TITLE} (2021) S01E{n:02d}.mkv","tv",n)
                check_identified(f["single"]/f"{TITLE} (1998) S01E07.mkv","anime",7)
                check_identified(f["movie"]/f"{TITLE} (2020).mkv","movies")
                require(True,"fresh process startup/rescan retains exact TV, Anime and Movie IDs and classification")
                require(lib._h(str(f["batch"]/f"{TITLE} (2021) S01E01.mkv"))==PARTIAL,"renamed episode resume progress survives restart")
                return
            yield from open_settings();require(True,"Rescan & Rename available from Settings / Library")
            if mode=="existing":
                yield from close_dialog();require(snapshots(f)==original,"existing installation Settings review remains manual and non-destructive")
                return
            # One numeric batch, choosing exact TV type among same-title results.
            yield from select_candidate();yield from search(TITLE,"tv")
            batchmap=yield from choose_mapping("tv")
            want={f"{n:02d}.mkv":f"{TITLE} (2021) S01E{n:02d}.mkv" for n in range(1,4)}
            want.update({"01.ar.srt":f"{TITLE} (2021) S01E01.ar.srt","02.en.ass":f"{TITLE} (2021) S01E02.en.ass"})
            require(batchmap==want and snapshots(f)==original,"exact numbered preview retains numeric episodes and matching subtitle suffixes, no writes")
            # A late target collision rejects the entire preview token, even if
            # only a companion subtitle destination collides.
            collision=f["batch"]/batchmap["02.en.ass"]
            collision.write_bytes(b"independent target")
            before=snapshots(f);click(item("libraryRenameApply"));yield from wait(lambda:dialog().property("stage")=="result","collision result")
            require(not (value(dialog(),"outcome") or {}).get("ok") and snapshots(f)==before,"late subtitle collision blocks every move without overwrite")
            collision.unlink();yield from close_dialog()
            yield from open_settings();yield from select_candidate();yield from search(TITLE,"tv");batchmap=yield from choose_mapping("tv")
            yield from confirm("batch",batchmap)
            for n in range(1,4):check_identified(f["batch"]/want[f"{n:02d}.mkv"],"tv",n)
            require(lib._h(str(f["batch"]/want["01.mkv"]))==PARTIAL,"exact TV identity and previous resume history follow renamed numeric batch")
            yield from close_dialog()
            # Numberless filename: first show no result and provider error states,
            # then explicitly choose Anime + episode number without guessing.
            before=snapshots(f);yield from open_settings();yield from select_file(f["single"]/"A.mkv")
            yield from search("No Fixture Match");require(snapshots(f)==before and item("libraryRenameApply") is None,"no catalog match cannot rename a file")
            yield from search("Provider Error");require(snapshots(f)==before and item("libraryRenameApply") is None,"provider error cannot rename a file")
            yield from search(TITLE,"anime");singlemap=yield from choose_mapping("anime",7)
            require(singlemap=={"A.mkv":f"{TITLE} (1998) S01E07.mkv","A.ar.srt":f"{TITLE} (1998) S01E07.ar.srt"},"numberless file uses explicitly selected exact Anime episode with matching subtitle")
            yield from confirm("single",singlemap);check_identified(f["single"]/singlemap["A.mkv"],"anime",7)
            yield from close_dialog()
            # Movie result with same title has no episode code; undo must
            # restore the precise source pair and previous identity state.
            def prepare_movie():
                yield from open_settings();yield from select_file(f["movie"]/"Untitled clip.mkv");yield from search(TITLE,"movies")
                return (yield from choose_mapping("movies"))
            movie_before=snapshots(f)
            movie_map=yield from prepare_movie()
            require(movie_map=={"Untitled clip.mkv":f"{TITLE} (2020).mkv","Untitled clip.en.srt":f"{TITLE} (2020).en.srt"},"exact chosen Movie title and year appear without TV/anime episode code")
            yield from confirm("movie",movie_map);check_identified(f["movie"]/movie_map["Untitled clip.mkv"],"movies")
            click(item("libraryRenameUndo"));yield 180
            require(snapshots(f)["movie"]!=movie_before["movie"],"Undo requires a separate explicit confirmation")
            click(item("libraryRenameUndo"));yield from wait(lambda:snapshots(f)==movie_before and not lib.scanning,"undo restores source files")
            require(not lib.providerIdentity(str(f["movie"]/"Untitled clip.mkv")),"Undo restores exact video/subtitle bytes and removes the new selected identity")
            yield from close_dialog()
            movie_map=yield from prepare_movie();yield from confirm("movie",movie_map)
            yield from close_dialog();assert_known()
            require(not writes and not unexpected,"review and identification remain local; no account mutations or real network requests")
        g=cases()
        def step():
            try:QTimer.singleShot(next(g),step)
            except StopIteration:QGuiApplication.instance().quit()
            except Exception:errors.append(traceback.format_exc());print(errors[-1],flush=True);QGuiApplication.instance().quit()
        QTimer.singleShot(250,step)
    with patch.object(main,"_selftest",selftest),patch.object(main,"Host",OffscreenHost),patch.object(main.player.mpv,"MPV",NullOutputs),\
         patch.object(library.Library,"_startThumbs",lambda self:None),patch.object(library.Library,"wantStills",lambda *a:None),\
         patch.object(console,"_real_urlopen",urlopen),patch.object(urllib.request,"urlopen",urlopen),patch.object(netcache._Manager,"createRequest",qreq):
        rc=main.main()
    print(len(checks),"focused redesign UI checks passed",mode,flush=True)
    return int(bool(rc or errors or unexpected or writes or not checks))

if __name__=="__main__":
    if len(sys.argv)>1:sys.exit(phase(Path(sys.argv[1]),sys.argv[2]))
    with tempfile.TemporaryDirectory(prefix="GoodMPV-redesign-qa-",ignore_cleanup_errors=True) as d:
        base=Path(d);fresh=base/"fresh";existing=base/"existing";fresh.mkdir();existing.mkdir();setup(fresh,True);setup(existing,False)
        for profile,mode in ((fresh,"fresh"),(fresh,"restart"),(existing,"existing")):
            r=subprocess.run([sys.executable,"-B",str(Path(__file__).resolve()),str(profile),mode])
            if r.returncode:sys.exit(r.returncode)
