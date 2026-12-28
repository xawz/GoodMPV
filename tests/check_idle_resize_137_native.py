# -*- coding: utf-8 -*-
"""GoodMPV native idle Library startup and resize responsiveness regression.

Uses the same Python, libmpv, generated silent 720p24 MJPEG clip and fixture
for either source tree. Native mode runs in a private Win32 desktop that
is never activated. Offscreen fallback measures the real decoder and QML
with null audio/video outputs. No owner profile, media, account, or input.
"""
from __future__ import annotations
import threading
import argparse, ctypes as C, datetime as dt, json, os, pathlib, statistics, struct
import subprocess, sys, tempfile, time, traceback, uuid
from ctypes import wintypes as W
from pathlib import Path

HERE=Path(__file__).resolve()

def ebml(id_, payload):
    ident=bytes.fromhex(id_)
    n=len(payload)
    for k in range(1,9):
        if n < (1<<(7*k))-1:
            return ident+((1<<(7*k))|n).to_bytes(k,'big')+payload
    raise ValueError("too big")
def number(id_, n):
    return ebml(id_,int(n).to_bytes(max(1,(int(n).bit_length()+7)//8),'big'))
def string(id_, s): return ebml(id_,s.encode('utf8'))

def make_video(path):
    from PySide6.QtCore import QByteArray,QBuffer,QIODevice
    from PySide6.QtGui import QImage,QColor,QPainter
    w,h,fps,seconds=1280,720,24,45
    frames=[]
    for k in range(8):
        im=QImage(w,h,QImage.Format_RGB888);im.fill(QColor(18+k*8,45+k*5,76))
        p=QPainter(im)
        for i in range(16):
            p.fillRect((i*93+k*23)%w, (i*47+k*19)%h,180,96,QColor(50+i*9%180,95+(i*13)%120,110+(i*7)%130))
        p.end()
        ba=QByteArray();buf=QBuffer(ba);assert buf.open(QIODevice.WriteOnly) and im.save(buf,'JPEG',78);buf.close()
        frames.append(bytes(ba))
    header=ebml('1a45dfa3',number('4286',1)+number('42f7',1)+number('42f2',4)+number('42f3',8)+string('4282','matroska')+number('4287',4)+number('4285',2))
    private=struct.pack('<IiiHH4sIiiII',40,w,h,1,24,b'MJPG',0,0,0,0,0)
    video=ebml('ae',number('d7',1)+number('73c5',1)+number('83',1)+number('9c',0)+number('23e383',round(1_000_000_000/fps))+string('86','V_MS/VFW/FOURCC')+ebml('63a2',private)+ebml('e0',number('b0',w)+number('ba',h)))
    info=ebml('1549a966',number('2ad7b1',1_000_000)+ebml('4489',struct.pack('>d',seconds*1000.))+string('4d80','Synthetic test')+string('5741','Synthetic test'))
    clusters=[]
    for second in range(seconds):
        items=[number('e7',second*1000)]
        for j in range(fps):
            n=second*fps+j
            items.append(ebml('a3',b'\x81'+struct.pack('>hB',round(j*1000/fps),0x80)+frames[n%len(frames)]))
        clusters.append(ebml('1f43b675',b''.join(items)))
    path.write_bytes(header+ebml('18538067',info+ebml('1654ae6b',video)+b''.join(clusters)))

def fixture(root,source,layout,one):
    from PySide6.QtGui import QImage,QColor,QPainter
    profile=root/'profile';media=root/'media';profile.mkdir();media.mkdir()
    os.environ['GOODMPV_HOME']=str(profile)
    sys.path.insert(0,str(source))
    from goodmpv.library import parse
    from goodmpv.version import VERSION
    art={};paths=[];poster_frames=[]
    for j in range(12):
        im=QImage(300,450,QImage.Format_RGB888);im.fill(QColor(30+j*10,48+j*8,86+j*5))
        p=QPainter(im)
        for k in range(6):p.fillRect(12+k*24,65+k*44,220-k*12,34,QColor(80+k*20,70+j*9,100+k*16))
        p.end();poster_frames.append(im)
    ix=0;video=None;manifest=[]
    for i in range(10):
        cat='TV' if i<8 else 'Anime';title=f"Fixture Show {i+1:02}";folder=media/cat/title;folder.mkdir(parents=True)
        poster=folder/'poster.jpg';assert poster_frames[ix%12].save(str(poster),'JPEG',82);ix+=1;art[str(folder)]=poster.as_uri()
        for ep in range(1,(23 if i<3 else 22)+1):
            path=folder/f"{title} S01E{ep:02}.mkv";path.write_bytes(b'fixture metadata only');paths.append(path)
            if video is None:video=path
    for i in range(3):
        title=f"Fixture Film {i+1:02}";folder=media/'Movies'/title;folder.mkdir(parents=True)
        poster=folder/'poster.jpg';assert poster_frames[ix%12].save(str(poster),'JPEG',82);ix+=1;art[str(folder)]=poster.as_uri()
        path=folder/f"{title} (2020).mkv";path.write_bytes(b'fixture metadata only');paths.append(path)
    misc=media/'Other';misc.mkdir()
    for i in range(3):
        path=misc/f"Fixture Unknown {i+1}.mkv";path.write_bytes(b'fixture metadata only');paths.append(path)
    assert len(paths)==229
    parsed=[parse(str(path),str(media)) for path in paths]
    (profile/'library.json').write_text(json.dumps(dict(root=str(media),items=parsed,art=art)),encoding='utf8')
    history={os.path.normcase(str(p)):dict(watched=i%3!=0,pos=9.,dur=45.,last=time.time()-i*3600) for i,p in enumerate(paths[:109])}
    (profile/'history.json').write_text(json.dumps(history),encoding='utf8')
    cfg=dict(firstRun=False,seenVersion='1.3.4',libPath=str(media),autoScan=True,autoUpdate=False,posters=True,
        ssAuto=True,ssKey="fixture-ss-not-real",ssSync="Off",ssSave=False,subLang="Off",skAuto=True,skLib=True,
        simklUser="Fixture Account",simklToken="fixture-token-not-real",skClient="fixture-client-not-real",
        libZoom="100%",vol=0,startFull=False,onTop="Never",winW=1920,winH=1080,winSize="Remember last size",oneWindow=one,
        gpuApi="Vulkan",hwdec="Auto (recommended)",scale="High quality",deband=True,interp=False,resume=True,log=False,extra="",
        libraryLayout=layout,libraryMotion='full')
    (profile/'settings.json').write_text(json.dumps(cfg),encoding='utf8')
    now=dt.datetime.now(dt.timezone.utc);past=(now-dt.timedelta(days=40)).isoformat();added=(now-dt.timedelta(days=90)).isoformat()
    rows=[];sid=501000
    status_counts={'movies':{'completed':223,'plantowatch':40,'dropped':3},
      'shows':{'completed':50,'dropped':36,'watching':36,'plantowatch':23,'hold':4},
      'anime':{'completed':45,'plantowatch':8,'dropped':7,'hold':2,'watching':1}}
    for kind,counts in status_counts.items():
        for status,count in counts.items():
            for j in range(count):
                sid+=1
                title=f"Fixture {kind} {sid}";total=0 if kind=="movies" else 23
                watched_count=total if status=="completed" else 2 if status=="watching" else 0
                rows.append(dict(ids={'simkl':sid},title=title,kind=kind,year=2020,status=status,
                            total=total,count=watched_count,notAired=0,watched=[[1,k] for k in range(1,watched_count+1)],
                            next='S01E03' if status=="watching" and kind!="movies" else 'S01E01' if status=="plantowatch" and kind!="movies" else "",
                            lastAt=past if watched_count else '',last='S01E02' if watched_count else '',added=added,poster="",rating=0))
    # Link a few local fixture groups by exact title, no real user identity.
    shows=[r for r in rows if r["kind"]=="shows" and r["status"]=="watching"]
    for i in range(8):shows[i]["title"]=f"Fixture Show {i+1:02}"
    anime=[r for r in rows if r["kind"]=="anime"]
    for i in range(2):anime[i]["title"]=f"Fixture Show {i+9:02}"
    movies=[r for r in rows if r["kind"]=="movies"]
    for i in range(3):movies[i]["title"]=f"Fixture Film {i+1:02}"
    assert len(rows)==478
    (profile/'simkl_list.json').write_text(json.dumps(dict(user="Fixture Account",items=rows,activity="fixture",at=time.time())),encoding="utf8")
    cal_shows=[];cal_movies=[]
    showrows=[r for r in rows if r["kind"]!="movies"];movrows=[r for r in rows if r["kind"]=="movies"]
    for i in range(4196):
        r=showrows[i%len(showrows)] if i<len(showrows)*5 else None
        k=r["ids"]["simkl"] if r else 900000+i
        cal_shows.append(dict(ids={"simkl_id":k},title=r["title"] if r else f"Fixture Upcoming {i}",date=(now+dt.timedelta(days=i%45-1,hours=i%24)).isoformat(),episode={"season":1,"episode":i%23+1},_anime=bool(r and r["kind"]=="anime"),poster=""))
    for i in range(1173):
        r=movrows[i] if i<len(movrows) else None;k=r["ids"]["simkl"] if r else 950000+i
        cal_movies.append(dict(ids={"simkl_id":k},title=r["title"] if r else f"Fixture Movie Upcoming {i}",release_date=(now+dt.timedelta(days=i%45)).date().isoformat(),poster=""))
    (profile/"simkl_calendar.json").write_text(json.dumps(dict(shows=cal_shows,movies=cal_movies)),encoding="utf8")
    cache=profile/"simkl_info";cache.mkdir()
    # 76 exact synthetic detail documents, prioritized active shows.
    cached=shows+anime[:15]+movrows[:25]
    assert len(cached)==76
    for r in cached:
        k='movies' if r["kind"]=="movies" else 'anime' if r["kind"]=="anime" else 'tv';sid=r["ids"]["simkl"]
        eps=[] if k=="movies" else [dict(type="episode",season=1,episode=n,title=f"Episode {n}",aired=True,date=past) for n in range(1,24)]
        (cache/f"{sid}.json").write_text(json.dumps(dict(at=time.time(),kind=k,show=dict(ids={"simkl":sid},title=r["title"],year=2020,type="movie" if k=="movies" else "anime" if k=="anime" else "show",poster="",status="ended"),eps=eps)),encoding="utf8")
    info=dict(media=str(media),video=str(video),files=len(paths),groups=ix,version=VERSION,video_bytes=video.stat().st_size,remote=len(rows),calendar=[len(cal_shows),len(cal_movies)],history=len(history),details=len(cached))
    (profile/'fixture.json').write_text(json.dumps(info),encoding='utf8')
    return profile,info

def worker(args):
    profile=Path(args.profile);source=Path(args.source);info=json.loads((profile/'fixture.json').read_text(encoding='utf8'))
    log=open(profile/'worker.log','w',encoding='utf8',buffering=1);sys.stdout=sys.stderr=log
    os.environ.update(GOODMPV_HOME=str(profile),GOODMPV_SELFTEST=str(profile),GOODMPV_NOFOCUS='1',
        GOODMPV_ONEWINDOW='1' if args.one_window else '0',GOODMPV_NOSHOT='1',
        QT_QUICK_CONTROLS_STYLE='Basic',QT_QPA_FONTDIR=str(Path(os.environ['WINDIR'])/'Fonts'))
    os.environ.pop('GOODMPV_TESTSCREEN',None)
    if args.offscreen:os.environ.update(QT_QPA_PLATFORM='offscreen',GOODMPV_QUICKAPI='software')
    else:os.environ.update(QT_QPA_PLATFORM='windows');os.environ.pop('GOODMPV_QUICKAPI',None)
    sys.path.insert(0,str(source));os.chdir(source)
    from PySide6.QtCore import QTimer,QUrl,QPointF,QRect
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlExpression,qmlContext
    from PySide6.QtNetwork import QNetworkRequest
    import urllib.request
    from goodmpv import paths,console,netcache
    paths.LIB=str(Path(args.lib_dir).resolve())
    import faulthandler,io
    faulthandler.enable(file=log)
    faulthandler.dump_traceback_later(8,repeat=True,file=log)
    calls=[];rows=json.loads((profile/'simkl_list.json').read_text(encoding='utf8'))['items']
    def block(*a,**kw):
        calls.append('blocked-urllib')
        raise OSError('fixture network unavailable')
    urllib.request.urlopen=console._real_urlopen=block
    from goodmpv import simkl as skmodule,showinfo as simodule
    def provider(method,path,cid,token="",body=None,params=None,**kw):
        calls.append("mock:"+str(method)+":"+str(path).split("?")[0])
        if method!="GET":raise AssertionError("fixture must not mutate provider")
        if path=="/sync/activities":return {"all":"fixture"}
        if path.startswith("/sync/all-items/"):
            kind=path.rsplit("/",1)[-1];out=[]
            for r in rows:
                if r["kind"]!=kind:continue
                doc=dict(title=r["title"],year=r["year"],ids=r["ids"],type="movie" if kind=="movies" else "anime" if kind=="anime" else "show",poster="")
                out.append(dict(**({"movie":doc} if kind=="movies" else {"show":doc}),status=r["status"],
                    total_episodes_count=r["total"],not_aired_episodes_count=r["notAired"],watched_episodes_count=r["count"],last_watched=r["last"],next_to_watch=r["next"],last_watched_at=r["lastAt"],
                    seasons=[{"number":1,"episodes":[{"number":k} for _,k in r["watched"]]}] if r["watched"] else []))
            return {kind:out}
        if path.startswith("/search/"):return []
        if "/episodes/" in path:return []
        if path.startswith(("/tv/","/anime/","/movies/")):
            sid=int(path.rsplit("/",1)[-1]);r=next((x for x in rows if x["ids"]["simkl"]==sid),None)
            return {"ids":{"simkl":sid},"title":r["title"] if r else "Fixture Unknown","year":2020,"type":"movie" if path.startswith("/movies") else "anime" if path.startswith("/anime") else "show","poster":"","status":"ended"}
        return {}
    skmodule._request=simodule._request=provider
    orig=netcache._Manager.createRequest
    def qreq(obj,op,req,data=None):
        if req.url().scheme() in ('http','https'):
            calls.append('mock-qt-network');req=QNetworkRequest(req)
            poster=next(Path(info['media']).rglob('poster.jpg'))
            req.setUrl(QUrl.fromLocalFile(str(poster)))
        return orig(obj,op,req,data)
    netcache._Manager.createRequest=qreq
    sys.argv=['main.py']
    import main
    if args.offscreen:
        class NullOutputs(main.player.mpv.MPV):
            def __init__(self,*a,**kw):kw.pop('wid',None);kw.update(vo='null',ao='null',hwdec='no');super().__init__(*a,**kw)
        class OffscreenHost(main.Host):
            def showEvent(self,ev):pass
            def _taskbar(self):return None
            def _updateFullscreenZOrder(self,*a,**kw):pass
            def attach(self,overlay):assert QGuiApplication.platformName()=='offscreen';overlay.resize(1280,720)
        main.player.mpv.MPV=NullOutputs;main.Host=OffscreenHost
    marker=profile/'phases.jsonl';errors=[]
    def mark(phase,**extra):
        d=dict(phase=phase,at=time.perf_counter(),**extra)
        with marker.open('a',encoding='utf8') as f:f.write(json.dumps(d,default=str)+'\n')
        print('PHASE',d,flush=True)

    def selftest(engine,_):
        root=engine.rootObjects()[0];host=main.player.HOST;ctx=engine.rootContext()
        lib=ctx.contextProperty("library");sk=ctx.contextProperty("simkl");video=root.findChild(main.MpvItem)
        U=C.WinDLL('user32',use_last_error=True)
        U.WindowFromPoint.argtypes=[W.POINT];U.WindowFromPoint.restype=W.HWND
        U.GetWindowThreadProcessId.argtypes=[W.HWND,C.POINTER(W.DWORD)]
        U.ClientToScreen.argtypes=[W.HWND,C.POINTER(W.POINT)];U.ScreenToClient.argtypes=[W.HWND,C.POINTER(W.POINT)]
        U.PostMessageW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM];U.PostMessageW.restype=W.BOOL
        U.GetCapture.restype=W.HWND
        def own(h):
            p=W.DWORD();return bool(h and U.GetWindowThreadProcessId(h,C.byref(p)) and p.value==os.getpid())
        def post(h,msg,mask,pt):
            assert own(h),'only own isolated native HWND can receive synthetic pointer messages'
            q=W.POINT(pt.x,pt.y);assert U.ScreenToClient(h,C.byref(q))
            assert U.PostMessageW(h,msg,mask,(int(q.x)&0xffff)|((int(q.y)&0xffff)<<16))
        def walk(item):
            yield item
            for c in item.childItems():yield from walk(c)
        def maxbutton():
            return next((q for q in walk(root.contentItem()) if q.isVisible() and q.objectName()=='windowMaximize'),None)
        def mouse(item):
            assert item is not None and item.isVisible()
            pos=item.mapToScene(QPointF(item.width()/2,item.height()/2));dpr=root.devicePixelRatio()
            pt=W.POINT(round(pos.x()*dpr),round(pos.y()*dpr))
            assert own(host._ovHwnd) and U.ClientToScreen(host._ovHwnd,C.byref(pt))
            h=U.WindowFromPoint(pt);assert own(h),'private actual hit HWND'
            post(h,0x0200,0,pt);yield 15
            h=U.WindowFromPoint(pt)
            if not own(h):return
            post(h,0x0201,1,pt);yield 20
            new=U.GetCapture()
            if not own(new):new=U.WindowFromPoint(pt)
            if own(new):post(new,0x0202,0,pt)
            yield 30
        def busy():
            curtain=getattr(host,'_curtain',None)
            return bool(host.property('windowTransitionBusy') or (curtain is not None and curtain.opacity()>.01) or getattr(host,'_fsTransition',False))
        def wait(pred,label,seconds=10):
            deadline=time.perf_counter()+seconds
            while time.perf_counter()<deadline:
                if pred():return
                yield 50
            raise TimeoutError(label)
        def snap():
            return dict(root=[root.width(),root.height()],host=[host.width(),host.height()],one=bool(host.oneWindow),hwnd=int(host.winId()),overlay=int(host._ovHwnd),max=bool(host.property('maximized')),fs=bool(host.property('fullscreen')),busy=busy(),idle=bool(video.property('idle')))
        mark("engine-loaded",pid=os.getpid(),**snap())
        start=time.perf_counter();heart=QTimer(root);heart.setInterval(100);ticks=[0];last=[start];maxgap=[0.];done=[False];checks=[];close_flag=[False]
        def heartbeat():
            now=time.perf_counter();maxgap[0]=max(maxgap[0],now-last[0]);last[0]=now;ticks[0]+=1
            if ticks[0]%25==1:mark('heartbeat',elapsed=round(now-start,2),ticks=ticks[0],largestGap=round(maxgap[0],3),rows=len(lib._byPath),remote=len(sk.remote or []),calls=len(calls),**snap())
            if done[0] and now-start>=args.seconds and not close_flag[0]:
                close_flag[0]=True;heart.stop()
                if ticks[0]<args.seconds*4 or maxgap[0]>2.5:errors.append('GUI heartbeat stalled')
                mark('done',ticks=ticks[0],largestGap=round(maxgap[0],3),rows=len(lib._byPath),remote=len(sk.remote or []),checks=checks)
                host.close()
        heart.timeout.connect(heartbeat);heart.start()
        def require(ok,label):
            if not ok:raise AssertionError(label)
            checks.append(label);mark('check',label=label)
        def actions():
            # Normal launch, welcome and upgrade display (no selftest bypass).
            yield 4400
            close=next((q for q in walk(root.contentItem()) if q.isVisible() and q.property('text')=='Close' and q.property('down') is not None and q.width()>20 and q.height()>20),None)
            if close:
                yield from mouse(close);yield 300
            require(root.property('hubShown') and video.property('idle'),'actual idle Library normal startup')
            require(len(lib._byPath)>=223 and len(sk.remote or [])>=478,'same synthetic count-matched cache')
            for i in range(6):
                for wanted in (True,False):
                    before=host._ovHwnd
                    mark('native-title-click-begin',cycle=i,wanted=wanted,**snap())
                    yield from mouse(maxbutton())
                    yield from wait(lambda:bool(host.property('maximized'))==wanted and not busy() and own(host._ovHwnd),f'native title maximize {i} {wanted}')
                    after=host._ovHwnd
                    mark('native-title-click-end',cycle=i,wanted=wanted,oldChild=int(before),newChild=int(after),**snap())
                    require(bool(host.property('maximized'))==wanted and own(after) and root.property('hubShown') and video.property('idle'),f'cycle{i+1} actual native title {"max" if wanted else "restore"}, live UI child')
                    yield 200
            # Focus/monitor/resize changes on the isolated windows only; no
            # physical mouse, active desktop, actual taskbar or other window.
            app=QGuiApplication.instance()
            screens=app.screens()
            for i,scr in enumerate(screens[:3]):
                a=scr.availableGeometry()
                host.setGeometry(a.x()+max(0,(a.width()-1120)//2),a.y()+max(0,(a.height()-760)//2),1120,760)
                root.requestActivate()
                mark('monitor-local-move',index=i,**snap());yield 550
                require(own(host._ovHwnd) and root.property('hubShown') and root.width()>=500,f'own fixture moved to monitor {i+1} with alive Qt child')
                yield from mouse(maxbutton());yield from wait(lambda:bool(host.property('maximized')) and not busy() and own(host._ovHwnd),f'monitor {i+1} max')
                yield from mouse(maxbutton());yield from wait(lambda:not bool(host.property('maximized')) and not busy() and own(host._ovHwnd),f'monitor {i+1} restore')
                require(not host.property('maximized'),f'monitor {i+1} restore after actual title input')
            # Same host repeated direct resize while QML animating/reacting.
            for i,(w,h) in enumerate(((1450,900),(1320,780),(1650,990),(1400,820),(1550,920),(1280,800))):
                host.resize(w,h);yield 110
            yield from wait(lambda:not busy() and own(host._ovHwnd),'direct resize settles')
            require(root.width()>500 and own(host._ovHwnd),'direct rapid resize retains Qt child')
            done[0]=True;mark('sequence-complete',checks=len(checks),elapsed=round(time.perf_counter()-start,2),**snap())
        seq=actions()
        def step():
            try:QTimer.singleShot(max(0,next(seq)),step)
            except StopIteration:pass
            except Exception:
                errors.append(traceback.format_exc());print(errors[-1],flush=True)
                mark('fixture-error',errors=errors);heart.stop();host.close()
        QTimer.singleShot(0,step)
    # Observe real startup without setting selftest=True: upgrade and
    # welcome run exactly as a normal app launch. Only the isolated engine
    # load is wrapped to attach non-mutating heartbeat instrumentation.
    os.environ.pop("GOODMPV_SELFTEST",None)
    from PySide6.QtGui import QDesktopServices
    QDesktopServices.openUrl=staticmethod(lambda url:False)
    BaseEngine=main.QQmlApplicationEngine
    class ProbeEngine(BaseEngine):
        def load(self,path):
            super().load(path)
            if self.rootObjects():
                host=main.player.HOST;root=self.rootObjects()[0]
                mark("native-qml-created",hwnd=int(host.winId()),overlay=int(root.winId()),pid=os.getpid())
                QTimer.singleShot(0,lambda:selftest(self,None))
    main.QQmlApplicationEngine=ProbeEngine
    rc=main.main();faulthandler.cancel_dump_traceback_later();log.flush()
    return int(bool(rc or errors))

# Read process-tree metrics without psutil or unrelated desktop interaction.
class PROCENTRY(C.Structure):
    _fields_=[('dwSize',W.DWORD),('cntUsage',W.DWORD),('th32ProcessID',W.DWORD),('th32DefaultHeapID',C.c_size_t),
      ('th32ModuleID',W.DWORD),('cntThreads',W.DWORD),('th32ParentProcessID',W.DWORD),('pcPriClassBase',W.LONG),('dwFlags',W.DWORD),('szExeFile',W.WCHAR*260)]
class MEMORY(C.Structure):
    _fields_=[('cb',W.DWORD),('PageFaultCount',W.DWORD),('PeakWorkingSetSize',C.c_size_t),('WorkingSetSize',C.c_size_t),('QuotaPeakPagedPoolUsage',C.c_size_t),('QuotaPagedPoolUsage',C.c_size_t),('QuotaPeakNonPagedPoolUsage',C.c_size_t),('QuotaNonPagedPoolUsage',C.c_size_t),('PagefileUsage',C.c_size_t),('PeakPagefileUsage',C.c_size_t),('PrivateUsage',C.c_size_t)]
class STARTUP(C.Structure):
    _fields_=[('cb',W.DWORD),('lpReserved',W.LPWSTR),('lpDesktop',W.LPWSTR),('lpTitle',W.LPWSTR),
       ('dwX',W.DWORD),('dwY',W.DWORD),('dwXSize',W.DWORD),('dwYSize',W.DWORD),('dwXCountChars',W.DWORD),('dwYCountChars',W.DWORD),
       ('dwFillAttribute',W.DWORD),('dwFlags',W.DWORD),('wShowWindow',W.WORD),('cbReserved2',W.WORD),('lpReserved2',C.POINTER(C.c_ubyte)),
       ('hStdInput',W.HANDLE),('hStdOutput',W.HANDLE),('hStdError',W.HANDLE)]
class PROCINFO(C.Structure):
    _fields_=[('hProcess',W.HANDLE),('hThread',W.HANDLE),('dwProcessId',W.DWORD),('dwThreadId',W.DWORD)]

def winapis():
    k=C.WinDLL('kernel32',use_last_error=True);u=C.WinDLL('user32',use_last_error=True);p=C.WinDLL('psapi',use_last_error=True)
    k.CreateToolhelp32Snapshot.restype=W.HANDLE;k.CreateToolhelp32Snapshot.argtypes=[W.DWORD,W.DWORD]
    k.Process32FirstW.argtypes=[W.HANDLE,C.POINTER(PROCENTRY)];k.Process32NextW.argtypes=[W.HANDLE,C.POINTER(PROCENTRY)]
    k.OpenProcess.restype=W.HANDLE;k.OpenProcess.argtypes=[W.DWORD,W.BOOL,W.DWORD]
    k.CloseHandle.argtypes=[W.HANDLE];k.GetProcessTimes.argtypes=[W.HANDLE,C.POINTER(W.FILETIME),C.POINTER(W.FILETIME),C.POINTER(W.FILETIME),C.POINTER(W.FILETIME)]
    p.GetProcessMemoryInfo.argtypes=[W.HANDLE,C.POINTER(MEMORY),W.DWORD]
    k.WaitForSingleObject.argtypes=[W.HANDLE,W.DWORD];k.GetExitCodeProcess.argtypes=[W.HANDLE,C.POINTER(W.DWORD)]
    k.TerminateProcess.argtypes=[W.HANDLE,W.UINT]
    u.CreateDesktopW.restype=W.HANDLE;u.CreateDesktopW.argtypes=[W.LPCWSTR,W.LPCWSTR,C.c_void_p,W.DWORD,W.DWORD,C.c_void_p];u.CloseDesktop.argtypes=[W.HANDLE]
    k.CreateProcessW.argtypes=[W.LPCWSTR,W.LPWSTR,C.c_void_p,C.c_void_p,W.BOOL,W.DWORD,C.c_void_p,W.LPCWSTR,C.POINTER(STARTUP),C.POINTER(PROCINFO)]
    return k,u,p

def proc_tree(k,p,pid):
    h=k.CreateToolhelp32Snapshot(2,0);rows={}
    if h in (None,C.c_void_p(-1).value):raise C.WinError(C.get_last_error())
    try:
        e=PROCENTRY();e.dwSize=C.sizeof(e);ok=k.Process32FirstW(h,C.byref(e))
        while ok:
            rows[int(e.th32ProcessID)]=(int(e.th32ParentProcessID),str(e.szExeFile));ok=k.Process32NextW(h,C.byref(e))
    finally:k.CloseHandle(h)
    keep={pid}
    while True:
        new=keep|{i for i,(parent,_) in rows.items() if parent in keep}
        if new==keep:break
        keep=new
    cpu=0.;private=ws=0;names=[]
    for i in sorted(keep):
        if i not in rows:continue
        h=k.OpenProcess(0x1410,False,i)
        if not h:continue
        try:
            a,b,c,d=W.FILETIME(),W.FILETIME(),W.FILETIME(),W.FILETIME()
            if k.GetProcessTimes(h,C.byref(a),C.byref(b),C.byref(c),C.byref(d)):
                conv=lambda f:((f.dwHighDateTime<<32)|f.dwLowDateTime)/10_000_000
                cpu+=conv(c)+conv(d)
            m=MEMORY();m.cb=C.sizeof(m)
            if p.GetProcessMemoryInfo(h,C.byref(m),C.sizeof(m)):private+=m.PrivateUsage;ws+=m.WorkingSetSize
            names.append(rows[i][1])
        finally:k.CloseHandle(h)
    return cpu,private,ws,names

def supervisor(args):
    source=Path(args.source).resolve()
    with tempfile.TemporaryDirectory(prefix='goodmpv-layout-perf-',ignore_cleanup_errors=True) as d:
        root=Path(d);profile,info=fixture(root,source,args.layout,args.one_window)
        k,u,p=winapis();desk=None;handle=None;proc=None
        argv=[sys.executable,'-B',str(HERE),'--worker','--source',str(source),'--profile',str(profile),'--lib-dir',args.lib_dir,
              '--layout',args.layout,'--seconds',str(args.seconds)]
        if args.one_window:argv.append('--one-window')
        if args.offscreen:argv.append('--offscreen')
        if args.mini_phase:argv.append('--mini-phase')
        if args.sweep:argv.append('--sweep')
        try:
            if args.offscreen:
                proc=subprocess.Popen(argv,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
                pid=proc.pid
                handle=k.OpenProcess(0x100000|0x1000|0x0001,False,pid)
            else:
                name='GoodMPVFixture-'+uuid.uuid4().hex
                desk=u.CreateDesktopW(name,None,None,0,0x000F01FF,None)
                if not desk:raise C.WinError(C.get_last_error())
                si=STARTUP();si.cb=C.sizeof(si);si.lpDesktop=name;pi=PROCINFO();cmd=C.create_unicode_buffer(subprocess.list2cmdline(argv))
                if not k.CreateProcessW(sys.executable,cmd,None,None,False,0x08000400,None,str(source),C.byref(si),C.byref(pi)):raise C.WinError(C.get_last_error())
                handle=pi.hProcess;pid=int(pi.dwProcessId);k.CloseHandle(pi.hThread)
            print('BENCHMARK',json.dumps(dict(source=source.name,pid=pid,fixture=info,platform='offscreen-null' if args.offscreen else 'native-unswitched-desktop',layout=args.layout,one=args.one_window)),flush=True)
            samples=[];seen_names=set();t0=time.perf_counter();native=[];nextcheck=t0
            u.SendMessageTimeoutW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM,W.UINT,W.UINT,C.POINTER(C.c_size_t)]
            u.SendMessageTimeoutW.restype=C.c_void_p
            u.GetWindowThreadProcessId.argtypes=[W.HWND,C.POINTER(W.DWORD)]
            u.GetWindowThreadProcessId.restype=W.DWORD
            u.IsWindowVisible.argtypes=[W.HWND];u.IsWindowVisible.restype=W.BOOL
            cb=C.WINFUNCTYPE(W.BOOL,W.HWND,W.LPARAM)
            u.EnumWindows.argtypes=[cb,W.LPARAM];u.EnumChildWindows.argtypes=[W.HWND,cb,W.LPARAM]
            u.GetClassNameW.argtypes=[W.HWND,W.LPWSTR,C.c_int]
            u.GetWindowRect.argtypes=[W.HWND,C.POINTER(W.RECT)]
            u.IsHungAppWindow.argtypes=[W.HWND];u.IsHungAppWindow.restype=W.BOOL
            u.IsWindow.argtypes=[W.HWND];u.IsWindow.restype=W.BOOL
            def pulse():
                try:
                    phases=[json.loads(line) for line in (profile/'phases.jsonl').read_text(encoding='utf8').splitlines()]
                    first=next(q for q in phases if q.get('phase')=='engine-loaded')
                    if any(q.get('phase')=='done' for q in phases):return
                except (OSError,ValueError,StopIteration):return
                own_pid=int(first['pid']);windows={}
                def add(h,top=False):
                    p=W.DWORD()
                    if not u.GetWindowThreadProcessId(h,C.byref(p)) or p.value!=own_pid:return
                    name=C.create_unicode_buffer(100);u.GetClassNameW(h,name,len(name))
                    rr=W.RECT();u.GetWindowRect(h,C.byref(rr))
                    w,hg=rr.right-rr.left,rr.bottom-rr.top
                    if name.value.startswith('Qt') and w>=100 and hg>=80 and u.IsWindowVisible(h):
                        if top and 'ToolSaveBits' in name.value and (args.one_window or int(h)!=int(first['overlay'])):return
                        windows[int(h)]=dict(cls=name.value,top=top,w=w,h=hg)
                @cb
                def child(h,l): add(h);return True
                @cb
                def top(h,l):
                    p=W.DWORD();u.GetWindowThreadProcessId(h,C.byref(p))
                    if p.value==own_pid:add(h,True);u.EnumChildWindows(h,child,0)
                    return True
                u.EnumWindows(top,0)
                result=[]
                for wh,row in windows.items():
                    p=W.DWORD()
                    if not u.GetWindowThreadProcessId(wh,C.byref(p)) or p.value!=own_pid:continue
                    val=C.c_size_t();before=time.perf_counter();C.set_last_error(0)
                    ok=bool(u.SendMessageTimeoutW(wh,0,0,0,3,1200,C.byref(val)))
                    if not u.IsWindow(wh):continue
                    hung=bool(u.IsHungAppWindow(wh))
                    result.append(dict(hwnd=wh,ok=ok and not hung,hung=hung,ms=round((time.perf_counter()-before)*1000,2),**row))
                if result:native.append(result)
                if len(native)%5==1 or any(not x['ok'] for x in result):print('NATIVE_WM_NULL',native[-1] if native else [],flush=True)
                if result and any(not x['ok'] for x in result):monitor_errors.append('own current native window unresponsive')
            # WCT/SendMessage HWNDs are desktop-scoped. This new watchdog
            # thread joins ONLY the created unswitched fixture desktop,
            # never switches the input desktop or another thread.
            stop_monitor=threading.Event();monitor_errors=[]
            def run_monitor():
                u.SetThreadDesktop.argtypes=[W.HANDLE];u.SetThreadDesktop.restype=W.BOOL
                if not desk or not u.SetThreadDesktop(desk):
                    monitor_errors.append("cannot attach independent monitor to private test desktop")
                    return
                while not stop_monitor.is_set():
                    pulse()
                    stop_monitor.wait(1)
            monitor=threading.Thread(target=run_monitor,daemon=True);monitor.start()
            while k.WaitForSingleObject(handle,0)==258:
                if (len(monitor_errors)>=3 and time.perf_counter()-t0>15) or time.perf_counter()-t0>args.seconds+45:
                    print((profile/'worker.log').read_text(encoding='utf8',errors='replace')[-12000:],flush=True)
                    raise TimeoutError('isolated startup heartbeat exceeded budget')
                cpu,priv,ws,names=proc_tree(k,p,pid);seen_names.update(names)
                samples.append(dict(at=time.perf_counter(),cpu=cpu,private=priv,ws=ws,children=names));time.sleep(.5)
            stop_monitor.set();monitor.join(3)
            code=W.DWORD();k.GetExitCodeProcess(handle,C.byref(code))
            phases=[json.loads(line) for line in (profile/'phases.jsonl').read_text(encoding='utf8').splitlines()] if (profile/'phases.jsonl').is_file() else []
            metrics={}
            for phase in ('idle','browse','playback','mini','layout_simkl','layout_sidebar','layout_cinematic','layout_dashboard','layout_gallery'):
                pos=next((i for i,x in enumerate(phases) if x['phase']==phase),None)
                if pos is None or pos+1>=len(phases):continue
                a,b=phases[pos]['at'],phases[pos+1]['at']
                selected=[s for s in samples if a<=s['at']<b and s['private']>0]
                if len(selected)<2:continue
                elapsed=selected[-1]['at']-selected[0]['at'];cpu=(selected[-1]['cpu']-selected[0]['cpu'])/elapsed*100
                metrics[phase]=dict(samples=len(selected),seconds=round(elapsed,2),cpu_one_core_pct=round(cpu,2),cpu_system_pct=round(cpu/(os.cpu_count() or 1),2),
                  private_mib=round(statistics.median(s['private'] for s in selected)/1048576,2),working_set_mib=round(statistics.median(s['ws'] for s in selected)/1048576,2),
                  peak_private_mib=round(max(s['private'] for s in selected)/1048576,2),peak_working_set_mib=round(max(s['ws'] for s in selected)/1048576,2))
            report=dict(exit=int(code.value),layout=args.layout,version=info['version'],one_window=args.one_window,platform='offscreen-null' if args.offscreen else 'native-unswitched-desktop',metrics=metrics,process_names=sorted(seen_names),phases=phases,nativeWMNull=native,monitorErrors=monitor_errors)
            print('BENCHMARK_RESULT',json.dumps(report,default=str),flush=True)
            if args.output:Path(args.output).write_text(json.dumps(report,indent=2,default=str),encoding='utf8')
            if code.value or not any(x.get('phase')=='done' for x in phases) or monitor_errors or len(native)<max(2,int(args.seconds/5)) or any(not all(w['ok'] for w in pair) for pair in native):
                print((profile/'worker.log').read_text(encoding='utf8',errors='replace')[-5000:] if (profile/'worker.log').is_file() else 'worker never started',flush=True)
                return 1
            return 0
        finally:
            if 'stop_monitor' in locals():stop_monitor.set();monitor.join(3)
            if handle:
                if k.WaitForSingleObject(handle,0)==258:
                    k.TerminateProcess(handle,1);k.WaitForSingleObject(handle,5000)
                k.CloseHandle(handle)
            if desk:u.CloseDesktop(desk)

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--source',required=True);ap.add_argument('--lib-dir',required=True)
    ap.add_argument('--layout',default='simkl');ap.add_argument('--seconds',type=int,default=8)
    ap.add_argument('--offscreen',action='store_true');ap.add_argument('--one-window',action='store_true')
    ap.add_argument('--mini-phase',action='store_true');ap.add_argument('--sweep',action='store_true')
    ap.add_argument('--output');ap.add_argument('--worker',action='store_true');ap.add_argument('--profile')
    args=ap.parse_args()
    return worker(args) if args.worker else supervisor(args)

if __name__=='__main__':sys.exit(main())
