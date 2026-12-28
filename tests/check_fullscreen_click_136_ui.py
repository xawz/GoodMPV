# -*- coding: utf-8 -*-
"""Actual Win32 native fullscreen click and composed-pixel regression QA.

Synthetic V5 preview artwork only; local test file and account metadata are
generated in a private temporary profile. No use of a live user's account,
media, settings, keyboard, cursor or normal desktop.
"""
from __future__ import annotations
import argparse, ctypes as C, datetime as dt, json, math, os, re, subprocess, sys, tempfile, time, traceback, uuid, struct
from pathlib import Path
from ctypes import wintypes as W
from check_layout_perf import ebml, number, string, winapis, STARTUP, PROCINFO

HERE=Path(__file__).resolve()
DROPPED={'midnightdispatch','moonlitacademy'}

def read_demo(preview):
    text=(preview/'data.js').read_text(encoding='utf-8-sig')
    return json.loads(text[text.index('=')+1:].strip().rstrip(';'))

def safe(s):return re.sub(r'[<>:"/\\|?*]', ' ', str(s)).strip()

def make_marker_video(path,colors):
    from PySide6.QtCore import QByteArray,QBuffer,QIODevice
    from PySide6.QtGui import QImage,QColor,QPainter
    w,h,fps,seconds=1280,720,24,90
    frames=[]
    for k in range(8):
        im=QImage(w,h,QImage.Format_RGB888);im.fill(QColor(0,0,0))
        p=QPainter(im)
        for i,color in enumerate(colors):
            p.fillRect((i%2)*w//2,(i//2)*h//2,w//2,h//2,QColor(*color))
        p.fillRect(10+k*12,h//2-10,40,20,QColor(255,255,255))
        p.end()
        ba=QByteArray();buf=QBuffer(ba);assert buf.open(QIODevice.WriteOnly) and im.save(buf,'JPEG',78);buf.close()
        frames.append(bytes(ba))
    header=ebml('1a45dfa3',number('4286',1)+number('42f7',1)+number('42f2',4)+number('42f3',8)+string('4282','matroska')+number('4287',4)+number('4285',2))
    private=struct.pack('<IiiHH4sIiiII',40,w,h,1,24,b'MJPG',0,0,0,0,0)
    video=ebml('ae',number('d7',1)+number('73c5',1)+number('83',1)+number('9c',0)+number('23e383',round(1_000_000_000/fps))+string('86','V_MS/VFW/FOURCC')+ebml('63a2',private)+ebml('e0',number('b0',w)+number('ba',h)))
    info=ebml('1549a966',number('2ad7b1',1_000_000)+ebml('4489',struct.pack('>d',seconds*1000.))+string('4d80','Synthetic test')+string('5741','Synthetic test'))
    audio_track=lambda n:ebml('ae',number('d7',n)+number('73c5',n)+number('83',2)+number('9c',0)+string('86','A_PCM/INT/LIT')+ebml('e1',ebml('b5',struct.pack('>d',8000.))+number('9f',1)+number('6264',16)))
    tracks=video+audio_track(2)+audio_track(3)
    silence=b'\x00'*(8000*2)
    clusters=[]
    for second in range(seconds):
        items=[number('e7',second*1000)]
        for j in range(fps):
            n=second*fps+j
            items.append(ebml('a3',b'\x81'+struct.pack('>hB',round(j*1000/fps),0x80)+frames[n%len(frames)]))
        items.append(ebml('a3',b'\x82'+struct.pack('>hB',0,0x80)+silence))
        items.append(ebml('a3',b'\x83'+struct.pack('>hB',0,0x80)+silence))
        clusters.append(ebml('1f43b675',b''.join(items)))
    path.write_bytes(header+ebml('18538067',info+ebml('1654ae6b',tracks)+b''.join(clusters)))

def window_picture(hwnd):
 from PySide6.QtGui import QImage
 u=C.WinDLL('user32',use_last_error=True);g=C.WinDLL('gdi32',use_last_error=True)
 u.GetWindowRect.argtypes=[W.HWND,C.POINTER(W.RECT)];u.PrintWindow.argtypes=[W.HWND,W.HDC,W.UINT];u.PrintWindow.restype=W.BOOL
 g.CreateCompatibleDC.argtypes=[W.HDC];g.CreateCompatibleDC.restype=W.HDC;g.DeleteDC.argtypes=[W.HDC];g.DeleteObject.argtypes=[W.HANDLE];g.SelectObject.argtypes=[W.HDC,W.HANDLE];g.SelectObject.restype=W.HANDLE
 class BIH(C.Structure):_fields_=[('size',W.DWORD),('width',W.LONG),('height',W.LONG),('planes',W.WORD),('bits',W.WORD),('compress',W.DWORD),('imgsize',W.DWORD),('xpm',W.LONG),('ypm',W.LONG),('used',W.DWORD),('important',W.DWORD)]
 g.CreateDIBSection.argtypes=[W.HDC,C.POINTER(BIH),W.UINT,C.POINTER(C.c_void_p),W.HANDLE,W.DWORD];g.CreateDIBSection.restype=W.HANDLE
 pid=W.DWORD();u.GetWindowThreadProcessId.argtypes=[W.HWND,C.POINTER(W.DWORD)];u.GetWindowThreadProcessId(hwnd,C.byref(pid));assert pid.value==os.getpid(),'capture restricted to own fixture HWND'
 r=W.RECT();assert u.GetWindowRect(hwnd,C.byref(r));w,h=r.right-r.left,r.bottom-r.top;assert 10<w<=4096 and 10<h<=4096
 dc=g.CreateCompatibleDC(None);bits=C.c_void_p();info=BIH(C.sizeof(BIH),w,-h,1,32,0,w*h*4,0,0,0,0);bm=g.CreateDIBSection(dc,C.byref(info),0,C.byref(bits),None,0);assert bm;old=g.SelectObject(dc,bm)
 try:
  C.memset(bits,0,w*h*4);ok=bool(u.PrintWindow(hwnd,dc,2));buf=C.string_at(bits,w*h*4);img=QImage(buf,w,h,w*4,QImage.Format_RGB32).copy();return ok,img
 finally:g.SelectObject(dc,old);g.DeleteObject(bm);g.DeleteDC(dc)

A_COLORS=[(245,20,32),(225,20,185),(195,80,15),(250,90,95)]
B_COLORS=[(20,225,55),(15,235,220),(60,185,20),(90,245,120)]

def setup(root,source,preview,one):
    os.environ['GOODMPV_HOME']=str(root/'profile')
    os.environ['QT_QPA_PLATFORM']='offscreen'
    os.environ.setdefault('QT_QPA_FONTDIR',str(Path(os.environ['WINDIR'])/'Fonts'))
    from PySide6.QtGui import QGuiApplication,QImage,QColor,QPainter
    from PySide6.QtSvg import QSvgRenderer
    from PySide6.QtCore import QRectF
    app=QGuiApplication.instance() or QGuiApplication([])
    sys.path.insert(0,str(source))
    from goodmpv.library import parse
    from goodmpv.version import VERSION
    demo=read_demo(preview);profile=root/'profile';profile.mkdir();media=root/'media';media.mkdir()
    art_root=root/'art';art_root.mkdir();(art_root/'fanart').mkdir()
    def render(src,dest,w,h):
        img=QImage(w,h,QImage.Format_RGB32);img.fill(QColor('#101216'))
        renderer=QSvgRenderer(str(src));assert renderer.isValid(),src
        p=QPainter(img);renderer.render(p,QRectF(0,0,w,h));p.end()
        assert img.save(str(dest),'JPEG',86),dest
    images={};wide={};local_paths={};parsed=[];art={};history={}
    by={x['id']:x for x in demo['items']}
    local=set(demo['shelves']['local'])|set(demo['shelves']['continue'])
    target=None;second=None
    for i,item in enumerate(demo['items']):
        ident=item['id'];post=art_root/f'{ident}.jpg';land=art_root/'fanart'/f'{ident}_w.jpg'
        render(preview/item['art'],post,360,540);render(preview/item['wide'],land,960,540)
        images[ident]=post.as_uri();wide[ident]=land.as_uri()
        if ident not in local:continue
        category={'TV Shows':'TV','Movies':'Movies','Anime':'Anime'}[item['kind']]
        title=safe(item['title']);folder=media/category/title;folder.mkdir(parents=True,exist_ok=True)
        pp=folder/'poster.jpg';pp.write_bytes(post.read_bytes());art[str(folder)]=pp.as_uri()
        if item['kind']=='Movies':
            name=f'{title} ({item["year"]}).mkv'
        else:
            m=re.match(r'S?(\d+)?E(\d+)',item.get('next') or '',re.I)
            season=int(m[1] or 1) if m else 1;episode=int(m[2]) if m else 1
            name=f'{title} S{season:02d}E{episode:02d}.mkv'
        path=folder/name;path.write_bytes(b'synthetic metadata only')
        if ident=='severance':make_marker_video(path,A_COLORS);target=path
        if ident=='severance':
            second=folder/f'{title} S{season:02d}E{episode+1:02d}.mkv';make_marker_video(second,B_COLORS)
            parsed.append(parse(str(second),str(media)))
        parsed.append(parse(str(path),str(media)));local_paths[ident]=str(path)
        if ident in demo['shelves']['continue']:
            age=demo['shelves']['continue'].index(ident)
            history[os.path.normcase(str(path))]=dict(watched=False,pos=9. if ident=='severance' else 4. if ident=='frieren' else 900.,dur=45. if ident in ('severance','frieren') else 3600.,last=time.time()-100-age)
    assert target and second
    (profile/'library.json').write_text(json.dumps(dict(root=str(media),items=parsed,art=art)),encoding='utf8')
    (profile/'history.json').write_text(json.dumps(history),encoding='utf8')
    cfg=dict(firstRun=False,seenVersion=VERSION,libPath=str(media),autoScan=False,autoUpdate=False,posters=False,
             ssAuto=False,ssKey='',ssSync='Off',ssSave=False,subLang='Off',skAuto=False,skLib=False,libZoom='100%',
             vol=0,startFull=False,onTop='Never',winW=1440,winH=900,winSize='Remember last size',oneWindow=one,
             libraryLayout='simkl',libraryMotion='full',gpuApi='Vulkan',extra='ao=null',hideDelay='Never')
    (profile/'settings.json').write_text(json.dumps(cfg),encoding='utf8')
    fixture=dict(demo=demo,art=images,wide=wide,artRoot=art_root.as_uri(),local=local_paths,target=str(target),second=str(second),media=str(media))
    (profile/'fixture-demo.json').write_text(json.dumps(fixture),encoding='utf8')
    return profile

def worker(a):
    p=Path(a.profile);source=Path(a.source);f=json.loads((p/'fixture-demo.json').read_text(encoding='utf8'))
    log=open(p/'ui.log','w',encoding='utf8',buffering=1);sys.stdout=sys.stderr=log
    os.environ.update(GOODMPV_HOME=str(p),GOODMPV_SELFTEST=str(p),GOODMPV_NOFOCUS='1',
       QT_QPA_PLATFORM='windows',GOODMPV_ONEWINDOW='1' if a.one_window else '0',GOODMPV_NOSHOT='1',
       QT_QUICK_CONTROLS_STYLE='Basic',QT_QPA_FONTDIR=str(Path(os.environ['WINDIR'])/'Fonts'))
    os.environ.pop('GOODMPV_TESTSCREEN',None);os.environ.pop('GOODMPV_QUICKAPI',None)
    sys.path.insert(0,str(source));os.chdir(source)
    import urllib.request
    from PySide6.QtCore import QObject,Qt,QEvent,QPointF,QTimer,QUrl
    from PySide6.QtGui import QGuiApplication,QMouseEvent,QImage
    from PySide6.QtQml import QQmlExpression,qmlContext
    from PySide6.QtTest import QTest
    from PySide6.QtNetwork import QNetworkRequest
    from goodmpv import paths,console,netcache,showinfo
    paths.LIB=str(Path(a.lib_dir).resolve())
    requests=[];scheduled=[]
    def deny(*args,**kw):requests.append('urllib');raise AssertionError('unexpected external request')
    urllib.request.urlopen=console._real_urlopen=deny
    original=netcache._Manager.createRequest
    def qreq(obj,op,req,data=None):
        if req.url().scheme() in ('http','https'):
            requests.append('Qt');req=QNetworkRequest(req);req.setUrl(QUrl.fromLocalFile(str(p/'blocked')))
        return original(obj,op,req,data)
    netcache._Manager.createRequest=qreq
    rawposter=showinfo.poster_url
    showinfo.poster_url=lambda value,size='m':f['art'].get(str(value),rawposter(value,size))
    showinfo.IMG_HOST=f['artRoot']
    sys.argv=['main.py',f['target']]
    import main
    from check_ar_status_integration import walk,variant
    labels=[];errors=[];fallbacks=[]
    def require(x,l):
        if not x:raise AssertionError(l)
        labels.append(l);print('PASS',l,flush=True)
    def selftest(engine,_):
        root=engine.rootObjects()[0];host=main.player.HOST;ctx=engine.rootContext()
        settings=ctx.contextProperty('settings');lib=ctx.contextProperty('library');si=ctx.contextProperty('showInfo');sk=ctx.contextProperty('simkl')
        video=root.findChild(main.MpvItem)
        hub=next(i for i in walk(root.contentItem()) if i.objectName()=='libraryHub')
        def find(name,parent=None,visible=True):
            return next((i for i in walk(parent or root.contentItem()) if i.objectName()==name and (not visible or i.isVisible())),None)
        def named(prefix,parent=None):
            return [i for i in walk(parent or root.contentItem()) if i.objectName().startswith(prefix) and i.isVisible()]
        def ev(item,expr):
            x=QQmlExpression(qmlContext(item),item,expr);v=x.evaluate()
            if x.hasError():raise AssertionError(x.error().toString())
            return variant(v[0] if isinstance(v,tuple) else v)
        def wait(pred,label,n=100):
            for _ in range(n):
                if pred():return
                yield 50
            raise AssertionError('timeout: '+label)
        def click(item,expected=None,delegate=None):
            assert item is not None and item.isVisible(), 'missing visible control'
            at=item.mapToScene(QPointF(item.width()/2,item.height()/2)).toPoint()
            QTest.mouseClick(root,Qt.LeftButton,Qt.NoModifier,at)
            if expected is not None and not expected() and delegate:
                ev(item,delegate);fallbacks.append(item.objectName())
        def mark(provider):
            return lambda *a,**kw:scheduled.append(provider)
        def inject():
            si._bg=mark('showInfo');sk._bg=mark('simkl');sk._token=lambda:'fixture-token'
            now=dt.datetime.now(dt.timezone.utc)
            past=(now-dt.timedelta(days=45)).isoformat();recent=(now-dt.timedelta(hours=1)).isoformat();future=(now+dt.timedelta(days=7)).isoformat()
            added=(now-dt.timedelta(days=90)).isoformat()
            shelves=f['demo']['shelves'];items=f['demo']['items'];rows=[];ids={}
            for index,item in enumerate(items):
                ident=item['id'];sid=220000+index;ids[ident]=sid
                kind={'TV Shows':'shows','Anime':'anime','Movies':'movies'}[item['kind']]
                status='dropped' if ident in shelves['dropped'] else ('hold' if ident in shelves['hold'] else (
                    'watching' if ident in shelves['continue'] or ident in shelves['upNext'] else
                    'plantowatch' if ident in shelves['coming'] or ident in shelves['plan'] else 'completed' if ident in shelves['completed'] else ''))
                if ident=='harry':status='plantowatch'
                if ident=='landman':status='watching'
                if not status:continue
                m=re.match(r'S?(\d+)?E(\d+)',item.get('next') or '',re.I);se=int(m[1] or 1) if m else 1;ep=int(m[2]) if m else 1
                remaining=int(item.get('remaining') or 0);count=max(0,ep-1) if status=='watching' else 0;total=max(1,count+remaining)
                watched=[[se,i] for i in range(1,count+1)]
                nextcode=f'S{se:02d}E{ep:02d}' if kind!='movies' and remaining>0 else ''
                notaired=0
                if ident in shelves['coming'] and ident!='landman':total=max(total,ep);notaired=total-count;nextcode=''
                if status=='dropped':count=0;watched=[];total=0;nextcode=''
                if status=='completed' and kind!='movies':count=total;watched=[[se,i] for i in range(1,total+1)];nextcode=''
                if ident=='landman':
                    total,count,notaired=21,20,1;watched=[[s,e] for s in (1,2) for e in range(1,11)];nextcode=''
                row=dict(ids={'simkl':sid},kind=kind,title=item['title'],year=item['year'],status=status,
                         total=total,count=count,notAired=notaired,watched=watched,next=nextcode,
                         lastAt=recent if ident in shelves['recent'] else '',last=nextcode,added=added,poster=ident,rating=0)
                rows.append(row)
                k='tv' if kind=='shows' else kind
                eps=[]
                if kind!='movies':
                    eps=[dict(type='episode',season=se,episode=n,title=f'Episode {n}',aired=n<=total-notaired,date=(recent if ident=='harry' else past) if n<=total-notaired else future) for n in range(1,total+1)]
                    if ident=='landman':
                        eps=[dict(type='episode',season=s,episode=e,title='Fixture',aired=True,date=past) for s,e in watched]+[dict(type='episode',season=3,episode=1,title='TBA',aired=True,date=None)]
                ratings={}
                try:
                    score=float(item.get('rating') or '')
                    if 0<score<=10:ratings={'simkl':{'rating':score}}
                except ValueError:pass
                si._mem[sid]=dict(at=time.time(),kind=k,show=dict(title=item['title'],type='show' if kind=='shows' else 'movie' if kind=='movies' else 'anime',
                    ids={'simkl':sid},year=item['year'],poster=ident,fanart=ident,status='airing',ratings=ratings,
                    overview=item.get('description','')),eps=eps)
            sk.remote=rows;sk.changed.emit()
            # The approved demo uses one exact media identity per title. Seed
            # that explicit same-ID association, not fuzzy name deduplication.
            by_id={x['id']:x for x in items}
            remote_ids={r['ids']['simkl'] for r in rows}
            for ident,local in f['local'].items():
                sid=ids[ident]
                if sid in remote_ids:
                    it=by_id[ident];k={'TV Shows':'tv','Anime':'anime','Movies':'movies'}[it['kind']]
                    lib.setProviderIdentity(local,k,sid,it['title'],it['year'])
                    if ident=='severance':lib.setProviderIdentity(f['second'],k,sid,it['title'],it['year'])
            si._calSk=[dict(ids={'simkl_id':ids['landman']},title='Landman',date=future,episode={'season':3,'episode':1},poster='landman')]
            si._joinCal();si._bump()
            return rows,ids
        def stage():
            v=root.property('stageRect')
            if hasattr(v,'x'):return tuple(float(fn()) for fn in (v.x,v.y,v.width,v.height))
            if isinstance(v,(list,tuple)):return tuple(map(float,v))
            if isinstance(v,dict):return tuple(float(v[k]) for k in ('x','y','width','height'))
            return ()
        def drag(item,dx,dy,fx=.5,fy=.5):
            assert item is not None
            start=item.mapToScene(QPointF(item.width()*fx,item.height()*fy))
            def send(t,pt,button,buttons):
                QGuiApplication.sendEvent(root,QMouseEvent(t,pt,root.mapToGlobal(pt),button,buttons,Qt.NoModifier))
            send(QEvent.MouseButtonPress,start,Qt.LeftButton,Qt.LeftButton)
            for i in range(1,9):
                pos=start+QPointF(dx*i/8,dy*i/8)
                send(QEvent.MouseMove,pos,Qt.NoButton,Qt.LeftButton)
            send(QEvent.MouseButtonRelease,start+QPointF(dx,dy),Qt.LeftButton,Qt.NoButton)
        def shot(layout):
            if not a.shots:return
            path=Path(a.shots)/f'native-{layout}-{1 if a.one_window else 2}window.png'
            path.parent.mkdir(parents=True,exist_ok=True)
            img=root.grabWindow();assert not img.isNull() and img.save(str(path)),layout
        roots={'sidebar':'librarySidebarLayout','cinematic':'libraryCinemaLayout','dashboard':'libraryDashboard','gallery':'libraryGallery'}
        navprefix={'sidebar':'librarySidebarNav-','cinematic':'libraryCinemaNav-','dashboard':'controlRoomNav-','gallery':'posterWallStatus-'}
        filters={'sidebar':'libraryAltFilter-','cinematic':'libraryAltFilter-','dashboard':'libraryAltFilter-','gallery':'posterWallType-'}
        def choose(layout):settings.setKeep('libraryLayout',layout)
        def choose_settings(layout):
            root.setProperty('selftestCmd','settings')
            yield from wait(lambda:root.property('settingsOpen'),'Settings open')
            root.setProperty('selftestCmd','tab:library')
            yield from wait(lambda:find('libraryLayoutOption-'+layout) is not None,'real Library layout Settings picker')
            button=find('libraryLayoutOption-'+layout)
            click(button,lambda:settings.get('libraryLayout')==layout,'clicked()')
            require(settings.get('libraryLayout')==layout,'actual Settings picker '+layout)
            QTest.keyClick(root,Qt.Key_Escape)
            if root.property('settingsOpen'):root.setProperty('settingsOpen',False)
            yield 100
        def filter_button(layout,value):
            item=find(filters[layout]+value)
            if item is not None:return item
            if layout=='dashboard':
                return next((q for q in walk(find(roots[layout])) if q.isVisible() and q.property('typeStyle') is True and q.property('label')==value),None)
            return None
        def rows_layout(layout):
            r=find(roots[layout]);return variant(r.property('shelves')) if r is not None else None
        def titles(rows):return {x.get('title') for x in rows or [] if isinstance(x,dict)}
        def rect_value(v):
            return tuple(float(fn()) for fn in (v.x,v.y,v.width,v.height))
        def samepath(a,b):return os.path.normcase(os.path.normpath(str(a)))==os.path.normcase(os.path.normpath(str(b)))
        def art_rect(item,space=None):
            pt=item.mapToItem(space,QPointF(0,0)) if space is not None else item.mapToScene(QPointF(0,0))
            return (float(pt.x()),float(pt.y()),float(item.width()),float(item.height()))
        def close_enough(a,b,tol=2):return len(a)==len(b) and max(abs(x-y) for x,y in zip(a,b))<=tol
        def urlstr(v):return v.toString() if hasattr(v,'toString') else str(v)
        def native_children(hwnd):
            u=C.WinDLL('user32');u.GetClassNameW.argtypes=[W.HWND,W.LPWSTR,C.c_int]
            rows=[];cb=C.WINFUNCTYPE(W.BOOL,W.HWND,W.LPARAM)
            @cb
            def collect(h,_):
                cls=C.create_unicode_buffer(128);u.GetClassNameW(h,cls,128)
                if cls.value.casefold()=='mpv':rows.append(int(h))
                return True
            u.EnumChildWindows(hwnd,collect,0);return rows
        def sequence():
            from PySide6.QtGui import QPainter
            from PySide6.QtCore import QRect
            U=C.WinDLL('user32',use_last_error=True)
            U.WindowFromPoint.argtypes=[W.POINT];U.WindowFromPoint.restype=W.HWND
            U.GetWindowThreadProcessId.argtypes=[W.HWND,C.POINTER(W.DWORD)]
            U.ClientToScreen.argtypes=[W.HWND,C.POINTER(W.POINT)];U.ScreenToClient.argtypes=[W.HWND,C.POINTER(W.POINT)]
            U.GetWindowRect.argtypes=[W.HWND,C.POINTER(W.RECT)];U.GetClassNameW.argtypes=[W.HWND,W.LPWSTR,C.c_int]
            U.PostMessageW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM];U.PostMessageW.restype=W.BOOL
            U.GetAncestor.argtypes=[W.HWND,W.UINT];U.GetAncestor.restype=W.HWND
            U.IsChild.argtypes=[W.HWND,W.HWND];U.IsChild.restype=W.BOOL
            U.GetCapture.restype=W.HWND
            def own(h):
                pid=W.DWORD();return bool(h and U.GetWindowThreadProcessId(h,C.byref(pid)) and pid.value==os.getpid())
            def cls(h):
                b=C.create_unicode_buffer(128);U.GetClassNameW(h,b,len(b));return b.value
            def rect(h):
                rc=W.RECT();assert own(h) and U.GetWindowRect(h,C.byref(rc));return (rc.left,rc.top,rc.right-rc.left,rc.bottom-rc.top)
            def pack(x,y):return (int(x)&0xffff)|((int(y)&0xffff)<<16)
            def at(x,y):
                ov=host._ovHwnd;scale=root.devicePixelRatio()
                pt=W.POINT(round(x*scale),round(y*scale));assert own(ov) and U.ClientToScreen(ov,C.byref(pt))
                h=U.WindowFromPoint(pt)
                assert own(h),'native hit not own isolated desktop; never send to foreign window'
                return h,pt
            def post(h,msg,flags,pt):
                assert own(h),'only own test HWND'
                c=W.POINT(pt.x,pt.y);assert U.ScreenToClient(h,C.byref(c))
                assert U.PostMessageW(h,msg,flags,pack(c.x,c.y)),C.WinError(C.get_last_error())
            def tap(x=None,y=None,double=False):
                if x is None:x,y=root.width()*.46,root.height()*.44
                h,pt=at(x,y);print('POINTER TARGET',cls(h),hex(int(h)), 'ownQtOverlay',int(h)==host._ovHwnd or bool(U.IsChild(host._ovHwnd,h)),flush=True)
                def receiver(capture=False):
                    c=U.GetCapture() if capture else 0
                    if own(c):return c
                    hnew=U.WindowFromPoint(pt)
                    return hnew if own(hnew) else None
                post(h,0x0200,0,pt);yield 20
                first=receiver()
                if not first:return
                post(first,0x0201,1,pt);yield 22
                h=receiver(True)
                if h:post(h,0x0202,0,pt)
                if double:
                    yield 30
                    # Resolve point again after HWND regeneration, just as
                    # native input does. A different window does not inherit
                    # the prior HWND's OS double-click identity.
                    h=receiver()
                    if not h:return
                    post(h,0x0203 if h==first else 0x0201,1,pt);yield 20
                    h=receiver(True)
                    if h:post(h,0x0202,0,pt)
                yield 30
                if not double:
                    surface=find('playbackVideoClickSurface',visible=False)
                    print('CLICK STATE',[(n,surface.property(n)) for n in ('pressed','presentationInputBlocked','used','focusing','closing','pendingClickAction')] if surface else None,'paused',video.property('paused'),flush=True)
            def tap_item(item):
                assert item is not None
                q=item.mapToScene(QPointF(item.width()/2,item.height()/2))
                yield from tap(q.x(),q.y(),False)
            def f11():
                ov=host._ovHwnd;assert own(ov)
                assert U.PostMessageW(ov,0x0100,0x7a,0x00570001)
                yield 35
                assert U.PostMessageW(ov,0x0101,0x7a,0xc0570001)
            events=[]
            class Probe(QObject):
                def eventFilter(self,obj,e):
                    if e.type() in (QEvent.MouseButtonPress,QEvent.MouseButtonRelease,QEvent.MouseButtonDblClick,QEvent.KeyPress,QEvent.KeyRelease):
                        events.append((int(e.type()),bool(e.spontaneous())))
                    return False
            probe=Probe(root);root.installEventFilter(probe)
            def save(img,label):
                if a.shots:
                    d=Path(a.shots);d.mkdir(parents=True,exist_ok=True)
                    assert img.save(str(d/(f'{1 if a.one_window else 2}w-'+label+'.png')))
            def sample_pic():
                # Native Host capture works directly in one-window mode.
                # Two-window architecture has separate Qt overlay; combine
                # real native Host pixels and real live Qt RGBA.
                h=int(host.winId());ok,img=window_picture(h);assert ok and not img.isNull()
                quick=root.grabWindow() if not a.one_window or root.property('stageBridgeActive') else QImage()
                if not a.one_window:
                    painter=QPainter(img);painter.drawImage(QRect(0,0,img.width(),img.height()),quick);painter.end()
                c=getattr(host,'_curtain',None)
                curtain_op=float(c.opacity()) if c is not None else 0
                if c is not None and curtain_op>.9 and c.width()>10 and c.height()>10:
                    ch=int(c.winId())
                    if own(ch):
                        ok,im=window_picture(ch)
                        if ok and not im.isNull():return im,quick,True
                return img,quick,False
            def marker(img,box=None):
                x,y,w,h=(0.,0.,img.width(),img.height()) if box is None else box
                if box is not None:
                    sx,sy=img.width()/max(1,root.width()),img.height()/max(1,root.height())
                    x,y,w,h=x*sx,y*sy,w*sx,h*sy
                vw=min(w,h*16/9);vh=vw*9/16
                x+=(w-vw)/2;y+=(h-vh)/2
                xy=[(round(x+vw*fx),round(y+vh*fy)) for fx,fy in ((.24,.24),(.76,.24),(.24,.76),(.76,.76))]
                if not all(0<=xx<img.width() and 0<=yy<img.height() for xx,yy in xy):return 'outside',[]
                pixels=[img.pixelColor(xx,yy).getRgb() for xx,yy in xy]
                good=sum(max(abs(v[i]-color[i]) for i in range(3))<67 for v,color in zip(pixels,A_COLORS))
                return ('A' if good>=3 else 'black' if max(max(v[:3]) for v in pixels)<30 else 'wrong'),pixels
            target=None;native_id=None;decoder=None
            def native_output_marker():
                raw=video.mpv.command('screenshot-raw','window')
                w,ht,stride=int(raw['w']),int(raw['h']),int(raw['stride'])
                q=QImage(bytes(raw['data']),w,ht,stride,QImage.Format_RGB32).copy()
                return marker(q),[w,ht]
            def busy():
                c=getattr(host,'_curtain',None)
                return bool(root.property('stagePreparing') or root.property('stageAnimating') or root.property('stageBridgeActive') or root.property('stageOpening') or getattr(host,'_fsTransition',False) or (c is not None and c.opacity()>.01) or host.property('windowTransitionBusy'))
            def still():
                return (bool(root.property('fullscreen')),bool(root.property('miniMode')),bool(root.property('stagePreparing')),bool(root.property('stageAnimating')),bool(root.property('stageBridgeActive')),bool(root.property('stageOpening')),stage(),tuple(target.physical or []),tuple(video.property('outputPixels') or []),host.width(),host.height(),bool(video.property('paused')),float(video.property('position')))
            def collect(action,label,expected_fs,expected_mini,baseline=False,timeout=250):
                seen=[];frames=[];event0=len(events);started=time.perf_counter()
                timer=QTimer(root);timer.setInterval(125)
                def gather():
                    try:
                        state=still()
                        im,quick,curtain=sample_pic()
                        key,pixels=marker(im,None if curtain else state[6])
                        alpha=[]
                        if state[4] and state[3] and not quick.isNull():
                            sx=quick.width()/max(1,root.width());sy=quick.height()/max(1,root.height());r=state[6]
                            for x,y in ((.2,.2),(.8,.2),(.2,.8),(.8,.8)):
                                xx,yy=round((r[0]+r[2]*x)*sx),round((r[1]+r[3]*y)*sy)
                                if 0<=xx<quick.width() and 0<=yy<quick.height():alpha.append(quick.pixelColor(xx,yy).alpha())
                        seen.append(dict(t=time.perf_counter()-started,state=state,key=key,pixels=pixels,curtain=curtain,alpha=alpha))
                        if len(seen)<=3 or len(seen)%4==0:frames.append((len(seen),im))
                    except (RuntimeError,AssertionError) as e:print('CAPTURE ERROR',label,repr(e),flush=True)
                timer.timeout.connect(gather);timer.start()
                yield from action()
                # Fullscreen's native curtain and show/resize are asynchronous.
                # Give event loop/render actual time before asserting state.
                yield 170
                for ix in range(timeout):
                    if not busy() and (baseline or (bool(root.property('fullscreen'))==expected_fs and bool(root.property('miniMode'))==expected_mini)):break
                    yield 30
                yield 170;gather();timer.stop()
                # Persistent-black bug appears after the bridge retires. Keep
                # actually sampling fitted native composite video at rest for
                # at least 2.5 measured seconds on every critical path.
                stable_start=time.perf_counter();steady=[]
                stable_min=2.5 if label in ('windowed-double-enter','fullscreen-double-direct-mini','F11-explicit-exit','max-double-enter','max-fullscreen-double-mini','rapid-fullscreen-double-mini') else .5
                while time.perf_counter()-stable_start<stable_min:
                    st=still();pic,_,c=sample_pic();k,pix=marker(pic,None if c else st[6]);steady.append((time.perf_counter()-stable_start,k,c,st[4],st[7],st[8],pix));yield 260
                print('STEADY',label,'seconds',round(time.perf_counter()-stable_start,2),'samples',len(steady),'observations',steady,flush=True)
                output_key,output_size=native_output_marker();print('RAW OUTPUT',label,output_key,output_size,flush=True)
                final=still();im,quick,c=sample_pic();final_key,final_pixels=marker(im,None if c else final[6])
                for i,pic in frames:save(pic,label+'-'+str(i))
                save(im,label+'-settled')
                counts={k:sum(v['key']==k for v in seen) for k in ('A','black','wrong','outside')}
                tiny=[v for v in seen if v['state'][7] and (v['state'][7][-2]<100 or v['state'][7][-1]<60) and not v['state'][4]]
                print('RESULT',label,'samples',len(seen),counts,'tiny',len(tiny),'final',final,final_key,final_pixels,'nativeEvents',events[event0:],'elapsed',round(time.perf_counter()-started,2),flush=True)
                for v in seen:
                    if v['key']!='A':print('BADFRAME',label,v,flush=True)
                if baseline:return counts,final,seen
                require(final[0]==expected_fs and final[1]==expected_mini and not busy(),label+' expected presentation settles')
                require(final_key=='A' and final[-1]>.1,label+' actual settled four fitted native video quadrants')
                require(output_key[0]=='A' and output_size==list(final[7][-2:]),label+' actual decoder render equals settled target dimensions and pixels')
                require(steady and all(v[1]=='A' and not v[2] and not v[3] for v in steady),label+' true settled compositor remains real video after all covers retire')
                require(len(seen)>=3 and counts['A']>=3,label+' sampled actual native/composite frame continuity')
                require(not tiny,label+' no exposed tiny native target')
                # At transition endpoints a capture must not expose black.
                # During every sampled opaque bridge, true native and Quick
                # both have the four quadrant colors and no black/cropping.
                require(not any(v['key']=='black' for v in seen),label+' no sampled black frame')
                require(not any(v['key'] in ('wrong','outside') for v in seen),label+' no sampled clipped/wrong fitted native frame')
                require(not any(v['alpha'] and min(v['alpha'])<250 for v in seen),label+' no transparent moving native bridge')
                require(target.handle==native_id and id(video.mpv)==decoder and len(native_children(native_id))==1,label+' same native decoder and target')
                return counts,final,seen
            rows,ids=inject();host.resize(1280,800);yield 900
            # Fullscreen test deliberately starts with real loaded path; no
            # synthetic QML play action stands in for pointer delivery.
            yield from wait(lambda:not video.property('idle') and video.property('position')>.1 and not busy(),'real native startup playback',220)
            target=host._videoTarget;native_id=target.handle;decoder=id(video.mpv)
            host._fullscreenTaskbars=lambda:() # own hidden test desktop, no actual shell taskbar effects
            require(root.property('nativeMiniAvailable') and not root.property('fullscreen'),'real native player starts normal')
            require(samepath(video.property('loadedPath'),f['target']),'exact silent synthetic clip')
            # Two silent PCM tracks: choose the second on same real decoder.
            video.mpv.command('set','aid',2)
            yield 100
            initial_aid=int(video.mpv._get_property('aid'))
            require(initial_aid==2,'second synthetic audio track selected')
            # Force no stale resume past EOF across multi-transition fixture.
            video.seekTo(2.);yield from wait(lambda:1.8<float(video.property('position'))<4.,'seek fixture')
            normal_rect=rect(host._myHwnd);before=float(video.property('position'));ev0=len(events)
            if a.rapid_only:
                host.toggleMaximized();yield 1000
                yield from wait(lambda:host.property('maximized') and not busy(),'rapid native max')
                yield from collect(lambda:tap(double=True),'rapid-precondition-fullscreen',True,False)
                def spam_critical():
                    for i in range(7):
                        if root.property('miniMode') and not busy():break
                        yield from tap(double=True);yield 12
                yield from collect(spam_critical,'rapid-fullscreen-double-mini',False,True)
                require(int(video.mpv._get_property('aid'))==initial_aid and samepath(video.property('loadedPath'),f['target']),'rapid input preserves exact file/audio')
                require(not requests and not fallbacks,'rapid no external requests or non-native fallback actions')
                return
            if a.switch_only:
                # Critical exact reported repro first, before broader controls.
                host.toggleMaximized();yield 1000
                yield from wait(lambda:host.property('maximized') and not busy(),'critical start maximized')
                mx=rect(host._myHwnd);old_child=host._ovHwnd;start_client=(root.width(),root.height())
                print('CRITICAL MAX',mx,'root',start_client,'old child',hex(old_child),flush=True)
                yield from collect(lambda:tap(double=True),'max-double-enter',True,False)
                print('CRITICAL FULL child',hex(host._ovHwnd),'same',old_child==host._ovHwnd,'root',(root.width(),root.height()),flush=True)
                if a.one_window:require(old_child!=host._ovHwnd,'same-size max-to-full native overlay regenerated')
                # Real native single paused before fullscreen double; paired
                # gesture must preserve pause/aid and not briefly resume.
                video.setPaused(True);yield from wait(lambda:video.property('paused'),'critical fixture paused playback',80)
                prior=float(video.property('position'));full_child=host._ovHwnd
                yield from collect(lambda:tap(double=True),'max-fullscreen-double-mini',False,True)
                require(host.property('maximized') and close_enough(rect(host._myHwnd),mx,3),'critical same-size max restore direct mini')
                require(video.property('paused') and abs(float(video.property('position'))-prior)<.2 and int(video.mpv._get_property('aid'))==initial_aid,'direct mini preserves paused state/time/audio')
                if a.one_window:require(full_child!=host._ovHwnd,'same-size fullscreen-to-max native overlay regenerated')
                require(not requests and not fallbacks,'critical no external requests or non-native action fallback')
                return
            if a.alt_play_only:
                # Taskbar-free private desktop gives identical max/full
                # physical monitor extent; exercise old child renewal skip.
                host.toggleMaximized();yield 1300
                yield from wait(lambda:host.property('maximized') and not busy(),'baseline native maximize',180)
                old_child=host._ovHwnd;old_host=rect(host._myHwnd)
                print('BASELINE MAX SAME SIZE',old_host,'child',hex(old_child),flush=True)
                _,st,_=yield from collect(lambda:tap(double=True),'baseline-max-enter',True,False,True)
                print('BASELINE MAX ENTER',rect(host._myHwnd),'child',hex(host._ovHwnd),'same',old_child==host._ovHwnd,flush=True)
                yield 2900
                im,quick,c=sample_pic();print('BASELINE MAX STEADY',marker(im,None if c else stage()),'child',hex(host._ovHwnd),flush=True);save(im,'baseline-max-steady')
                require(st[0],'baseline maximized double enters fullscreen')
                _,st,_=yield from collect(lambda:tap(double=True),'baseline-max-exit',False,False,True)
                print('BASELINE MAX EXIT',rect(host._myHwnd),'child',hex(host._ovHwnd),flush=True)
                yield 2900
                im,quick,c=sample_pic();print('BASELINE MAX EXIT STEADY',marker(im,None if c else stage()),'child',hex(host._ovHwnd),flush=True);save(im,'baseline-max-exit-steady')
                require(not st[0] and host.property('maximized'),'baseline restores max')
                return
            if a.layout_only:
                # Exact 1.3.4 baseline: old fullscreen double click toggles
                # windowed playback, and rapid repeated native events expose
                # any wrong/cropped/black frame. Report observation honestly.
                c1,st1,s1=yield from collect(lambda:tap(double=True),'baseline-enter-windowed',True,False,True)
                require(st1[0],'baseline double click enters fullscreen')
                c2,st2,s2=yield from collect(lambda:tap(double=True),'baseline-double-exit',False,False,True)
                require(not st2[0] and not st2[1],'baseline fullscreen double exits to normal player (not requested mini)')
                def spam():
                    for i in range(7):yield from tap(double=True);yield 14
                c3,st3,s3=yield from collect(spam,'baseline-rapid',False,False,True)
                print('BASELINE_SUMMARY',c1,c2,c3,'last',st3,flush=True)
                return
            _,state,_=yield from collect(lambda:tap(double=True),'windowed-double-enter',True,False)
            require(any(t==int(QEvent.MouseButtonDblClick) and spontaneous for t,spontaneous in events[ev0:]),'actual native double-click reaches Qt as spontaneous event')
            require(float(video.property('position'))>=before and not video.property('paused'),'double-click does not trigger pending single pause')
            before=float(video.property('position'))
            yield from collect(lambda:tap(double=True),'fullscreen-double-direct-mini',False,True)
            require(close_enough(rect(host._myHwnd),normal_rect,3),'fullscreen direct mini restores previous normal native window rectangle')
            require(float(video.property('position'))>=before-.15 and int(video.mpv._get_property('aid'))==initial_aid,'direct mini preserves exact clock and selected audio track')
            expand=find('miniExpand');assert expand
            q=expand.mapToScene(QPointF(expand.width()/2,expand.height()/2));h,pt=at(q.x(),q.y());post(h,0x0200,0,pt);yield 180
            yield from collect(lambda:tap_item(find('miniExpand')),'mini-expand-normal',False,False)
            # Explicit fullscreen controls intentionally exit to full-window
            # playback, rather than the direct mini double-click behavior.
            yield from collect(f11,'F11-enter',True,False)
            yield from collect(f11,'F11-explicit-exit',False,False)
            require(close_enough(rect(host._myHwnd),normal_rect,3),'explicit F11 restore exact normal geometry')
            root.setProperty('uiShown',True);yield 160
            btn=find('playbackFullscreen');assert btn
            q=btn.mapToScene(QPointF(btn.width()/2,btn.height()/2));h,pt=at(q.x(),q.y());post(h,0x0200,0,pt);yield 100
            yield from collect(lambda:tap_item(find('playbackFullscreen')),'button-enter',True,False)
            root.setProperty('uiShown',True);yield 160
            btn=find('playbackFullscreen');q=btn.mapToScene(QPointF(btn.width()/2,btn.height()/2));h,pt=at(q.x(),q.y());post(h,0x0200,0,pt);yield 100
            yield from collect(lambda:tap_item(find('playbackFullscreen')),'button-explicit-exit',False,False)
            # Actual default single click remains pause/play, and pending
            # single clicks cannot leak into a subsequent rapid double.
            paused=bool(video.property('paused'));yield from tap()
            yield from wait(lambda:bool(video.property('paused'))!=paused,'single default MouseLeft pause',70)
            require(bool(video.property('paused'))!=paused,'default single native LMB still pauses/plays')
            yield from tap();yield from wait(lambda:bool(video.property('paused'))==paused,'single default resumes',70)
            require(bool(video.property('paused'))==paused,'single native LMB does not accidentally toggle fullscreen')
            # User-configured single LMB action remains independent of the
            # accepted double gesture. Change only this temp profile.
            original_play=settings.get('kPlay');original_mute=settings.get('kMute')
            settings.setKeep('kPlay',[v for v in original_play if v!='MouseLeft']);settings.setKeep('kMute',list(original_mute)+['MouseLeft']);yield 120
            muted=bool(video.property('muted'));yield from tap();yield from wait(lambda:bool(video.property('muted'))!=muted,'remapped single native mute',70)
            require(bool(video.property('muted'))!=muted and bool(video.property('paused'))==paused,'remapped single native MouseLeft performs exact configured action')
            yield from tap();yield from wait(lambda:bool(video.property('muted'))==muted,'remapped single restores audio',70)
            settings.setKeep('kPlay',original_play);settings.setKeep('kMute',original_mute);yield 100
            # Maximize on own private desktop (not actual desktop) and repeat.
            host.toggleMaximized();yield 800
            yield from wait(lambda:host.property('maximized') and not busy(),'native maximized',180)
            mx=rect(host._myHwnd)
            require(host.property('maximized'),'actual max precondition')
            yield from collect(lambda:tap(double=True),'max-double-enter',True,False)
            before=float(video.property('position'))
            yield from collect(lambda:tap(double=True),'max-fullscreen-double-mini',False,True)
            require(host.property('maximized') and close_enough(rect(host._myHwnd),mx,3),'direct mini restores prior maximized geometry')
            require(float(video.property('position'))>=before-.15 and int(video.mpv._get_property('aid'))==initial_aid,'max direct mini same clock/audio/decoder')
            expand=find('miniExpand');q=expand.mapToScene(QPointF(expand.width()/2,expand.height()/2));h,pt=at(q.x(),q.y());post(h,0x0200,0,pt);yield 150
            yield from collect(lambda:tap_item(find('miniExpand')),'max-mini-expand',False,False)
            # Rapid repeated true pairs only while playback surface is still
            # in a transition; stop once mini settles, to avoid legitimate
            # unrelated Library click actions.
            def spam():
                for i in range(7):
                    if root.property('miniMode') and not busy():break
                    yield from tap(double=True);yield 12
            yield from collect(lambda:tap(double=True),'rapid-precondition-fullscreen',True,False)
            yield from collect(spam,'rapid-fullscreen-double-mini',False,True)
            require(int(video.mpv._get_property('aid'))==initial_aid and samepath(video.property('loadedPath'),f['target']),'rapid LMB keeps exact file/audio')
            require(not requests and not fallbacks,'zero network, no fallback synthetic QML input')
        seq=sequence()
        def step():
            try:QTimer.singleShot(max(0,next(seq)),step)
            except StopIteration:host.close()
            except Exception:
                e=traceback.format_exc();errors.append(e);print(e,flush=True);host.close()
        QTimer.singleShot(1200,step)
    main._selftest=selftest
    rc=main.main()
    report=dict(pass_count=len(labels),errors=errors,fallbacks=fallbacks,requests=requests,scheduled=scheduled,one_window=a.one_window)
    (p/'result.json').write_text(json.dumps(report,indent=2),encoding='utf8');print(report,flush=True)
    return int(bool(rc or errors or requests))

def supervise(a):
    with tempfile.TemporaryDirectory(prefix='goodmpv-native-ui-',ignore_cleanup_errors=True) as d:
        profile=setup(Path(d),Path(a.source),Path(a.preview),a.one_window)
        k,u,_=winapis();handle=desk=None
        try:
            name='GoodMPVFixture-'+uuid.uuid4().hex;desk=u.CreateDesktopW(name,None,None,0,0x000F01FF,None)
            if not desk:raise C.WinError(C.get_last_error())
            args=[sys.executable,'-B',str(HERE),'--worker','--source',a.source,'--preview',a.preview,'--profile',str(profile),'--lib-dir',a.lib_dir]
            if a.one_window:args.append('--one-window')
            if a.layout_only:args.append('--layout-only')
            if a.alt_play_only:args.append('--alt-play-only')
            if a.shots:args.extend(['--shots',a.shots])
            if a.switch_only:args.append('--switch-only')
            if a.rapid_only:args.append('--rapid-only')
            si=STARTUP();si.cb=C.sizeof(si);si.lpDesktop=name;pi=PROCINFO();cmd=C.create_unicode_buffer(subprocess.list2cmdline(args))
            if not k.CreateProcessW(sys.executable,cmd,None,None,False,0x08000400,None,a.source,C.byref(si),C.byref(pi)):raise C.WinError(C.get_last_error())
            handle=pi.hProcess;k.CloseHandle(pi.hThread)
            print('ISOLATED NATIVE UI PID',int(pi.dwProcessId),flush=True)
            deadline=time.perf_counter()+300;seen=0
            while k.WaitForSingleObject(handle,500)==258:
                if time.perf_counter()>deadline:raise TimeoutError('isolated UI test')
                file=profile/'ui.log'
                if file.is_file():
                    data=file.read_text(encoding='utf8',errors='replace');print(data[seen:],end='',flush=True);seen=len(data)
            code=W.DWORD();k.GetExitCodeProcess(handle,C.byref(code))
            file=profile/'ui.log'
            if file.is_file():print(file.read_text(encoding='utf8',errors='replace')[seen:],end='',flush=True)
            return int(bool(code.value))
        finally:
            if handle:
                if k.WaitForSingleObject(handle,0)==258:k.TerminateProcess(handle,1);k.WaitForSingleObject(handle,5000)
                k.CloseHandle(handle)
            if desk:u.CloseDesktop(desk)

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--source',required=True);ap.add_argument('--preview',required=True)
    ap.add_argument('--lib-dir',required=True);ap.add_argument('--one-window',action='store_true');ap.add_argument('--shots')
    ap.add_argument('--worker',action='store_true');ap.add_argument('--profile');ap.add_argument('--layout-only',action='store_true');ap.add_argument('--alt-play-only',action='store_true');ap.add_argument('--switch-only',action='store_true');ap.add_argument('--rapid-only',action='store_true')
    a=ap.parse_args();return worker(a) if a.worker else supervise(a)
if __name__=='__main__':sys.exit(main())
