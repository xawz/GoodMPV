# -*- coding: utf-8 -*-
"""Reproducible GoodMPV synthetic Library / playback benchmark.

Uses the same Python, libmpv, generated silent 720p24 MJPEG clip and fixture
for either source tree. Native mode runs in a private Win32 desktop that
is never activated. Offscreen fallback measures the real decoder and QML
with null audio/video outputs. No owner profile, media, account, or input.
"""
from __future__ import annotations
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
    ix=0;video=None
    for cat,count,prefix,episode in [('TV',30,'Benchmark Series',True),('Anime',20,'Benchmark Anime',True),('Movies',20,'Benchmark Film',False)]:
        for i in range(1,count+1):
            title=f'{prefix} {i:03}'
            folder=media/cat/title;folder.mkdir(parents=True)
            poster=folder/'poster.jpg';assert poster_frames[ix%12].save(str(poster),'JPEG',82);ix+=1
            art[str(folder)]=poster.as_uri()
            for ep in range(1,3 if episode else 2):
                path=folder/(f'{title} S01E{ep:02}.mkv' if episode else f'{title} (2020).mkv')
                path.write_bytes(b'fixture metadata only, not played')
                if cat=='TV' and i==1 and ep==1:video=path
                paths.append(path)
    assert video
    make_video(video)
    parsed=[parse(str(path),str(media)) for path in paths]
    (profile/'library.json').write_text(json.dumps(dict(root=str(media),items=parsed,art=art)),encoding='utf8')
    history={os.path.normcase(str(p)):dict(watched=False,pos=9.,dur=45.,last=2000000000.-i) for i,p in enumerate(paths[:8])}
    (profile/'history.json').write_text(json.dumps(history),encoding='utf8')
    cfg=dict(firstRun=False,seenVersion=VERSION,libPath=str(media),autoScan=False,autoUpdate=False,posters=False,
        ssAuto=False,ssKey="",ssSync="Off",ssSave=False,subLang="Off",skAuto=False,skLib=False,
        libZoom="100%",vol=0,startFull=False,onTop="Never",winW=1280,winH=720,winSize="Remember last size",oneWindow=one,
        libraryLayout=layout,libraryMotion='off')
    (profile/'settings.json').write_text(json.dumps(cfg),encoding='utf8')
    info=dict(media=str(media),video=str(video),files=len(paths),groups=ix,version=VERSION,video_bytes=video.stat().st_size)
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
    from PySide6.QtCore import QTimer,QUrl
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlExpression,qmlContext
    from PySide6.QtNetwork import QNetworkRequest
    import urllib.request
    from goodmpv import paths,console,netcache
    paths.LIB=str(Path(args.lib_dir).resolve())
    calls=[]
    def block(*a,**kw):
        calls.append('urllib');raise AssertionError('unexpected real network in isolated fixture')
    urllib.request.urlopen=console._real_urlopen=block
    orig=netcache._Manager.createRequest
    def qreq(obj,op,req,data=None):
        if req.url().scheme() in ('http','https'):
            calls.append('qt-network');req=QNetworkRequest(req);req.setUrl(QUrl.fromLocalFile(str(profile/'blocked')))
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
        lib=ctx.contextProperty('library');si=ctx.contextProperty('showInfo');sk=ctx.contextProperty('simkl')
        video=root.findChild(main.MpvItem)
        def eval_(expression):
            ex=QQmlExpression(qmlContext(root),root,expression);val=ex.evaluate()
            if ex.hasError():raise RuntimeError(ex.error().toString())
            return val
        def meta():
            out=dict(pos=video.property('position'),dur=video.property('duration'),paused=video.property('paused'),idle=video.property('idle'),
                     root=[root.width(),root.height()],host=[host.width(),host.height()])
            for name in ('video-codec','video-format','width','height','estimated-vf-fps','vo-configured','hwdec-current','frame-drop-count'):
                try:out[name]=video.mpv._get_property(name)
                except Exception:out[name]=None
            return out
        def work():
            # Inject exact synthetic account cache after startup, without any provider request.
            si._bg=sk._bg=lambda *a,**kw:None
            sk._token=lambda:'fixture-token'
            now=dt.datetime.now(dt.timezone.utc);past=(now-dt.timedelta(days=40)).isoformat();added=(now-dt.timedelta(days=90)).isoformat()
            rows=[]
            for kind,prefix,n in [('shows','Benchmark Series',25),('anime','Benchmark Anime',17)]:
                for i in range(1,n+1):
                    sid=(110000 if kind=='shows' else 120000)+i
                    title=f'{prefix} {i:03}'
                    status='watching' if i<=10 else 'plantowatch' if i<=14 else 'hold' if i<=16 else 'dropped'
                    watched=[[1,1]] if status=='watching' else []
                    row=dict(ids={'simkl':sid},title=title,kind=kind,year=2020,status=status,
                             total=3,count=len(watched),notAired=0,watched=watched,next='S01E02' if watched else 'S01E01',
                             lastAt=past if watched else '',last='S01E01' if watched else '',added=added,poster='')
                    rows.append(row)
                    si._mem[sid]=dict(at=time.time(),kind='tv' if kind=='shows' else 'anime',
                      show=dict(ids={'simkl':sid},title=title,type='show' if kind=='shows' else 'anime',year=2020,poster='',status='ended'),
                      eps=[dict(type='episode',season=1,episode=n,title=f'Episode {n}',aired=True,date=past) for n in (1,2,3)])
            sk.remote=rows;sk.changed.emit()
            if not args.offscreen:host.resize(1280,720)
            mark('warmup',fixture=info,layout=args.layout,platform=QGuiApplication.platformName(),one=bool(host.oneWindow))
            for _ in range(100):
                if len(lib._byPath)>=info['files']:break
                yield 100
            assert len(lib._byPath)>=info['files'],(len(lib._byPath),info['files'])
            yield 4000
            mark('idle',rows=len(lib._byPath),network=len(calls))
            yield args.seconds*1000
            mark('browse')
            groups=list(lib._items['tv'])[:12]
            assert len(groups)>=6
            # Actual production QML detail/home route, identical workload in both trees.
            for j in range(max(12,args.seconds*2)):
                root.setProperty('selftestCmd',f"show:{groups[(j//2)%len(groups)]['id']}" if j%2==0 else 'home')
                yield int(args.seconds*1000/max(12,args.seconds*2))
            root.setProperty('selftestCmd','home')
            mark('play-warm')
            eval_('playFrom('+json.dumps(info['video'])+','+json.dumps([info['video']])+')')
            for _ in range(150):
                m=meta()
                if not m['idle'] and (m['pos'] or 0)>0.2 and (m['dur'] or 0)>20:break
                yield 100
            start=meta();assert not start['idle'] and start['pos']>.2 and start['dur']>20,start
            yield 2500
            start=meta();mark('playback',**start)
            yield args.seconds*1000
            end=meta();assert end['pos']-start['pos']>args.seconds*.6,(start,end)
            mark('playback-end',start=start,end=end)
            if args.mini_phase:
                old_mpv=id(video.mpv);target=getattr(host,'_videoTarget',None);handle=getattr(target,'handle',None)
                root.setProperty('selftestCmd','mini')
                for _ in range(100):
                    if root.property('miniMode') and not root.property('stageAnimating'):break
                    yield 100
                assert root.property('miniMode') and not root.property('stageAnimating'),'native mini did not enter'
                m0=meta();mark('mini',**m0,same_mpv=id(video.mpv)==old_mpv,target_handle=bool(handle),target_full=getattr(target,'full',None))
                yield args.seconds*1000
                m1=meta()
                assert not m1['idle'] and m1['pos']-m0['pos']>args.seconds*.6,(m0,m1)
                assert id(video.mpv)==old_mpv and getattr(target,'handle',None)==handle,'decoder/target replaced in mini'
                mark('mini-end',start=m0,end=m1,same_mpv=True)
                root.setProperty('selftestCmd','close-mini');yield 1000
            if args.sweep:
                if not video.property('idle'):video.stop();yield 1000
                root.setProperty('selftestCmd','home')
                settings=ctx.contextProperty('settings')
                for layout in ('simkl','sidebar','cinematic','dashboard','gallery'):
                    settings.setKeep('libraryLayout',layout)
                    yield 1200
                    mark('layout_'+layout,network=len(calls));yield args.seconds*1000
                    mark('layout-end-'+layout)
            mark('done',network=len(calls),checks='actual decoder clock advanced')
            assert not calls,calls
        seq=work()
        def step():
            try:QTimer.singleShot(max(0,next(seq)),step)
            except StopIteration:host.close()
            except Exception:
                text=traceback.format_exc();errors.append(text);print(text,flush=True);mark('error',trace=text);host.close()
        QTimer.singleShot(1200,step)
    main._selftest=selftest
    rc=main.main();log.flush()
    return int(bool(rc or errors or calls))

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
            samples=[];seen_names=set();t0=time.perf_counter()
            while k.WaitForSingleObject(handle,0)==258:
                if time.perf_counter()-t0>args.seconds*(11 if args.sweep else 5)+70:raise TimeoutError('isolated worker exceeded budget')
                cpu,priv,ws,names=proc_tree(k,p,pid);seen_names.update(names)
                samples.append(dict(at=time.perf_counter(),cpu=cpu,private=priv,ws=ws,children=names));time.sleep(.5)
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
            report=dict(exit=int(code.value),layout=args.layout,version=info['version'],one_window=args.one_window,platform='offscreen-null' if args.offscreen else 'native-unswitched-desktop',metrics=metrics,process_names=sorted(seen_names),phases=phases)
            print('BENCHMARK_RESULT',json.dumps(report,default=str),flush=True)
            if args.output:Path(args.output).write_text(json.dumps(report,indent=2,default=str),encoding='utf8')
            if code.value or len(metrics)<3:
                print((profile/'worker.log').read_text(encoding='utf8',errors='replace')[-5000:] if (profile/'worker.log').is_file() else 'worker never started',flush=True)
                return 1
            return 0
        finally:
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
