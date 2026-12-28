# -*- coding: utf-8 -*-
"""Actual static nonselected Back geometry and native rendered pixel QA, isolated Win32.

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
    w,h,fps,seconds=1280,720,24,45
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
    clusters=[]
    for second in range(seconds):
        items=[number('e7',second*1000)]
        for j in range(fps):
            n=second*fps+j
            items.append(ebml('a3',b'\x81'+struct.pack('>hB',round(j*1000/fps),0x80)+frames[n%len(frames)]))
        clusters.append(ebml('1f43b675',b''.join(items)))
    path.write_bytes(header+ebml('18538067',info+ebml('1654ae6b',video)+b''.join(clusters)))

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
             libraryLayout='simkl',libraryMotion='off',gpuApi='Vulkan',extra='ao=null')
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
    from PySide6.QtCore import Qt,QEvent,QPointF,QTimer,QUrl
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
    sys.argv=['main.py']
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
            import numpy as np
            from PySide6.QtGui import QPainter
            from PySide6.QtCore import QRect
            rows,ids=inject();host.resize(1440,900);yield 1200
            require(host.oneWindow==a.one_window and host.property('videoRegionAvailable'),'requested actual native mode')
            settings.setKeep('libraryMotion','full');yield 180
            nav=find('libraryNavigationMotion',visible=False);ghost=find('librarySharedPosterGhost',visible=False)
            require(nav is not None and ghost is not None,'actual transition item')
            target=host._videoTarget;native_id=target.handle;decoder=id(video.mpv)
            def save(im,label):
                if a.shots:
                    dst=Path(a.shots)/f'{1 if a.one_window else 2}w-{label}.png';dst.parent.mkdir(parents=True,exist_ok=True);assert im.save(str(dst))
            def native():
                ok,img=window_picture(int(host.winId()));assert ok and not img.isNull()
                if not a.one_window:
                    # Separate top-level Qt layer; preserve the actual native
                    # underlay and actual rendered Quick RGBA, not simulated.
                    ui=root.grabWindow();q=QPainter(img);q.drawImage(QRect(0,0,img.width(),img.height()),ui);q.end()
                return img
            def mapped(item):
                # Include actual scale/translation, not authored geometry.
                points=[item.mapToScene(QPointF(x,y)) for x,y in ((0,0),(item.width(),0),(0,item.height()),(item.width(),item.height()))]
                x=[q.x() for q in points];y=[q.y() for q in points]
                return (min(x),min(y),max(x)-min(x),max(y)-min(y))
            def opacity(item):
                result=1.;n=item
                while n is not None:
                    result*=float(n.opacity())
                    n=n.parentItem()
                return result
            def visible(rr):
                x,y,w,h=rr
                return w>12 and h>12 and x+w>5 and x<root.width()-5 and y+h>65 and y<root.height()-5
            def scope(item):
                node=item
                while node is not None:
                    n=node.objectName()
                    if n.startswith('library') and (n.endswith('Shelf') or n=='libraryRecentlyWatched' or n.startswith('librarySidebarLayout')):return n
                    node=node.parentItem()
                return 'page'
            def screenshot_gray(im):
                q=im.convertToFormat(QImage.Format_RGB32)
                v=np.frombuffer(q.bits(),dtype=np.uint8).reshape(q.height(),q.bytesPerLine())[:,:q.width()*4].reshape(q.height(),q.width(),4)
                return (v[:,:,:3].astype(np.float32).mean(axis=2)).copy()
            def key_for(item,ordinals):
                name=item.objectName();sc=scope(item);value=''
                if name=='libraryShelfArt':
                    card=variant(item.parentItem().property('card')) or {}
                    if isinstance(card,dict):value=str(card.get('sid') or card.get('key') or card.get('id') or card.get('title') or '')
                elif name in ('libraryPosterArt','libraryContinueCard'):
                    card=variant(item.property('card') or item.parentItem().property('card') or item.property('c')) or {}
                    if isinstance(card,dict):value=str(card.get('id') or card.get('key') or card.get('title') or '')
                base=(name,sc,value);n=ordinals.get(base,0);ordinals[base]=n+1
                return (*base,n)
            def home_items():
                watch_names={'libraryShelfArt','libraryPosterArt','libraryContinueCard','libraryPlanFilters','libraryHoldFilters','libraryDroppedFilters','libraryLocalFilters','librarySearchTypeFilters','libraryMotionHeading','libraryMotionShelfArrow','libraryAltFilters'}
                out={};ords={}
                for item in walk(root.contentItem()):
                    n=item.objectName()
                    if n not in watch_names and not n.startswith(('librarySidebarPoster-','librarySidebarQueue-','libraryAltMotionHeading')):continue
                    if not item.isVisible():continue
                    key=key_for(item,ords);rr=mapped(item)
                    out[key]=(item,rr,opacity(item))
                return out
            def snapshot():
                return {k:(r,op) for k,(_,r,op) in home_items().items()}
            def shelf(name,sid):
                parent=find(name);assert parent is not None,name
                for art in named('libraryShelfArt',parent):
                    c=variant(art.parentItem().property('card'))
                    if isinstance(c,dict) and int(c.get('sid') or 0)==sid:return art
                raise AssertionError(f'missing exact card {name} {sid}')
            def fit(item,mid=280):
                rr=mapped(item)
                if not (rr[1]>=65 and rr[1]+rr[3]<root.height()-10):
                    y=float(hub.property('viewY' if hub.property('page')=='home' else 'sViewY') or 0)
                    ev(hub,'scrollHome('+str(max(0,y+rr[1]-mid))+')');yield 350
                require(visible(mapped(item)),'selected source is actually on-screen')
            def row(path):
                for item in named('libraryEpisodeRow'):
                    if samepath(item.property('arPath'),path):return find('libraryEpisodeStill',item)
                raise AssertionError('missing exact local episode row')
            def wait_idle():
                yield from wait(lambda:not nav.property('active') and not variant(hub.property('pendingHomeMotion')),'settled navigation',220)
                yield 80
            def selected_art(item):
                if item.objectName().startswith('librarySidebarPoster-'):
                    art=next((q for q in walk(item) if q.isVisible() and q.property('artUrl') is not None),None)
                    if art is not None:return art
                return item
            def forward(item,label,full=True):
                src=mapped(selected_art(item));records=[];timer=QTimer(root);timer.setInterval(20)
                def sample():
                    title=find('libraryShowTitle')
                    records.append((bool(nav.property('moving')),mapped(ghost) if ghost.isVisible() else None,mapped(title) if title is not None else None))
                timer.timeout.connect(sample);timer.start();click(item);sample()
                yield from wait_idle();timer.stop()
                moving=[x[1] for x in records if x[0] and x[1]]
                require(hub.property('page')=='show',label+' actual detail')
                if full:
                    require(len(moving)>=4 and close_enough(moving[0],src,28),label+' forward exact moving selected artwork unchanged')
                    titlepoints=[x[2] for x in records if x[2]]
                    final=mapped(find('libraryShowTitle'))
                    require(any(not close_enough(x,final,3) for x in titlepoints),label+' prior forward stagger still moves detail title')
                else:require(not moving,label+' reduced/off no poster travel')
                save(native(),label+'-detail')
            def pixel_templates(baseline,selected,ref_img,selected_rect):
                gray=screenshot_gray(ref_img);sx=gray.shape[1]/root.width();sy=gray.shape[0]/root.height()
                output=[]
                for key,(rr,op) in baseline.items():
                    if key==selected or not key[0].startswith(('libraryShelfArt','librarySidebarPoster-','libraryPosterArt')):continue
                    x,y,w,h=rr
                    cx,cy=x+w*.5,y+h*.48
                    # Away from the moving ghost, clip margin and mini.
                    if cx<240 or cx>root.width()*.72 or not 115<cy<root.height()-60:continue
                    if selected_rect[0]-30<cx<selected_rect[0]+selected_rect[2]+30 and abs(cy-selected_rect[1]-selected_rect[3]*.5)<160:continue
                    px,py=round(cx*sx),round(cy*sy);rw,rh=round(min(w*.32,38)*sx),round(min(h*.31,54)*sy)
                    if px-rw-26<0 or py-rh-26<0 or px+rw+26>=gray.shape[1] or py+rh+26>=gray.shape[0]:continue
                    a0=gray[py-rh:py+rh,px-rw:px+rw]
                    if float(a0.std())<9:continue
                    output.append((float(a0.std()),key,px,py,rw,rh,a0.copy()))
                output.sort(reverse=True,key=lambda v:v[0]);return output[:4]
            def track(gray,templates):
                results=[]
                for _,key,px,py,rw,rh,ref in templates:
                    r=(ref-ref.mean()).ravel();rnorm=np.linalg.norm(r)
                    def score(dx,dy):
                        v=gray[py-rh+dy:py+rh+dy:2,px-rw+dx:px+rw+dx:2]
                        q=ref[::2,::2];qn=(q-q.mean()).ravel();vv=(v-v.mean()).ravel()
                        if np.linalg.norm(vv)<5:return -1.
                        return float(vv@qn / max(.001,np.linalg.norm(vv)*np.linalg.norm(qn)))
                    zero=score(0,0);best=(zero,0,0)
                    for dy in range(-22,23,2):
                        for dx in range(-22,23,2):
                            val=score(dx,dy)
                            if val>best[0]+.006:best=(val,dx,dy)
                    results.append((key,round(zero,3),round(best[0],3),best[1],best[2]))
                return results
            def go_back(source,label,baseline,ref_img,full=True,expect_static=True,pixel_required=True):
                same=[k for k,(obj,rr,op) in home_items().items() if obj is source]
                # The Home subtree can already be hidden; source identity was
                # captured before opening detail and is provided separately.
                selected=baseline.pop('__selected__');origin=baseline.pop('__origin__')
                reference={k:v for k,v in baseline.items() if k!=selected and visible(v[0])}
                templates=pixel_templates(baseline,selected,ref_img,origin)
                samples=[];frames=[];timer=QTimer(root);timer.setInterval(20)
                def sample():
                    if hub.property('page')!='home':return
                    moving=bool(nav.property('moving'));active=bool(nav.property('active'))
                    if not active and full:return
                    now=snapshot()
                    entries={k:v for k,v in now.items() if k in reference}
                    data=dict(active=active,moving=moving,t=time.perf_counter(),values=entries,ghost=mapped(ghost) if ghost.isVisible() else None,offset=(nav.property('offsetX'),nav.property('offsetY')),pageOpacity=float(nav.property('pageOpacity')))
                    samples.append(data)
                    if len(samples)%3==1:
                        # Actual composed pixels; no simulated template or geometry rendering.
                        img=root.grabWindow()
                        if not img.isNull():frames.append((len(samples),img,data))
                timer.timeout.connect(sample);timer.start();click(find('libraryBackTitle'));sample()
                yield 100;native_early=native()
                yield 180;native_mid=native()
                yield from wait_idle();timer.stop()
                require(hub.property('page')=='home',label+' returns Home')
                final=snapshot();all_errors=[];all_phases=[]
                for sample0 in samples:
                    diffs=[]
                    for k,(rect,op) in sample0['values'].items():
                        rr,ref_op=reference[k]
                        if ref_op<=.01:continue
                        diffs.append((max(abs(x-y) for x,y in zip(rect,rr)),k))
                    if diffs:all_errors.append(max(diffs,key=lambda x:x[0]))
                    # All artwork within the page must share the same ancestor
                    # fade (not independently animated, except selected ghost).
                    ratios=[op/reference[k][1] for k,(rr,op) in sample0['values'].items() if reference[k][1]>.01 and k[0].startswith(('libraryShelfArt','librarySidebarPoster-','libraryPosterArt'))]
                    if len(ratios)>=2:all_phases.append((min(ratios),max(ratios)))
                moving=[s0['ghost'] for s0 in samples if s0['moving'] and s0['ghost']]
                max_shift=max((x[0] for x in all_errors),default=0.)
                max_spread=max((b-a for a,b in all_phases),default=0.)
                print('BACK',label,'samples',len(samples),'objects',len(reference),'max_shift',round(max_shift,3),'phase_spread',round(max_spread,4),'moving',len(moving),'worst',max(all_errors,default=(0,None),key=lambda x:x[0]),flush=True)
                if full:
                    require(len(moving)>=4 and close_enough(moving[-1],origin,32),label+' exactly selected ghost still travels back to clicked occurrence')
                    require(max(abs(x-y) for x,y in zip(moving[0],moving[-1]))>80,label+' selected ghost really moves, not static')
                else:require(not moving,label+' reduced/off no ghost')
                if expect_static:
                    require((not full and settings.get('libraryMotion')=='off') or len(all_errors)>=2,label+' measured nonselected scene geometry')
                    require(max_shift<=2.0,label+' nonselected actual scene corner positions/sizes stationary')
                    require(all(close_enough(final[k][0],v[0],2) for k,v in reference.items() if k in final),label+' restores exact scroll and authored geometry')
                    if full:
                        require(len(all_phases)>=3 and max_spread<=.045,label+' nonselected artwork same coherent opacity multiplier')
                        require(min(a0 for a0,b0 in all_phases)<.65 and max(b0 for a0,b0 in all_phases)>.97,label+' actual fade reaches opacity one')
                        require(int(nav.property('sharedGeometryMs'))==725,label+' Full selected ghost duration 725ms')
                else:
                    require(max_shift>7,label+' regression reproduces old nonselected translation/scale')
                # Template matching uses actual rendered pixels and permits alpha
                # changes. Require enough visible, unoccluded textured samples.
                evidence=[]
                for idx,img,data in frames:
                    for result in track(screenshot_gray(img),templates):
                        if result[2]>.82 and data['moving']:evidence.append((idx,*result))
                good=[r for r in evidence if abs(r[-2])<=2 and abs(r[-1])<=2 and r[-4]>=.75]
                shifted=[r for r in evidence if (abs(r[-2])+abs(r[-1])>=7) and r[-3]>r[-4]+.05]
                print('PIXEL',label,'templates',len(templates),'valid',len(evidence),'stationary',len(good),'shifted',len(shifted),flush=True)
                if expect_static and full and pixel_required:
                    require(len(good)>=2,label+' actual rendered nonselected artwork remains at exact screen location')
                    require(not shifted,label+' no superior displaced/template match on visible nonselected artwork')
                if not expect_static and evidence:
                    require(bool(shifted),label+' actual pixels reproduce old slide')
                save(native_early,label+'-native-early');save(native_mid,label+'-native-mid');save(native(),label+'-native-settled')
                if frames:
                    save(frames[0][1],label+'-quick-first');save(frames[len(frames)//2][1],label+'-quick-mid')
                if full:
                    require(all(abs(float(v))<.01 for s0 in samples for v in s0['offset'] if v is not None),label+' no whole-page displacement')
            def baseline_for(item):
                items=home_items();matches=[k for k,v in items.items() if v[0] is item]
                assert matches,'selected source missing in actual snapshot'
                baseline={k:(r,op) for k,(_,r,op) in items.items()};baseline['__selected__']=matches[0];baseline['__origin__']=mapped(selected_art(item))
                return baseline,root.grabWindow()
            my=shelf('libraryMyListShelf',ids['severance']);recent=shelf('libraryRecentlyWatched',ids['severance'])
            require(abs(mapped(my)[0]-mapped(recent)[0])>100,'same ID in two distinct real shelf locations')
            yield from fit(my);base,ref=baseline_for(my)
            yield from forward(my,'classic-duplicate')
            yield from go_back(my,'classic-duplicate-back',base,ref,expect_static=not a.layout_only)
            require(close_enough(mapped(shelf('libraryMyListShelf',ids['severance'])),base[next(k for k in base if k[0]=='libraryShelfArt' and k[1]=='libraryMyListShelf' and k[2]==str(ids['severance']))][0],3),'exact duplicate My List occurrence still selected')
            if a.layout_only:return
            # Actual native video mini while navigating lower shelves.
            my=shelf('libraryMyListShelf',ids['severance']);yield from fit(my);yield from forward(my,'play-detail')
            r=row(f['target']);yield from fit(r);click(r)
            yield from wait(lambda:not root.property('stagePreparing') and not root.property('stageAnimating') and not root.property('stageBridgeActive') and not video.property('idle') and samepath(video.property('loadedPath'),f['target']),'real clip ready',240)
            root.setProperty('uiShown',True);yield 160;btn=find('playbackMiniplayerButton')
            QTest.mouseMove(root,btn.mapToScene(QPointF(btn.width()/2,btn.height()/2)).toPoint());yield 100;click(btn)
            yield from wait(lambda:root.property('miniMode') and not root.property('stagePreparing') and not root.property('stageAnimating') and not root.property('stageBridgeActive'),'actual mini ready',240)
            prior=stage()
            require(root.property('miniMode') and target.handle==native_id and id(video.mpv)==decoder,'real playback/mini persistent one decoder')
            if hub.property('page')=='show':click(find('libraryBackTitle'));yield from wait_idle()
            # Same scrolled lower Airing/Plan viewport as the user's scenario.
            art=shelf('libraryAiringShelf',ids['landman']);yield from fit(art)
            rr=mapped(art);ev(hub,'scrollHome('+str(max(0,float(hub.property('viewY') or 0)+rr[1]-320))+')');yield 380
            art=shelf('libraryAiringShelf',ids['landman']);base,ref=baseline_for(art);before=float(video.property('position'))
            yield from forward(art,'mini-airing')
            yield from go_back(art,'mini-airing-back',base,ref)
            require(root.property('miniMode') and close_enough(stage(),prior,3) and samepath(video.property('loadedPath'),f['target']) and float(video.property('position'))>before,'mini active same native frame/clock and geometry throughout Back')
            # Alternate route using a real sidebar card and Back button.
            settings.setKeep('libraryLayout','sidebar');yield 1200
            click(find('librarySidebarNav-plan'));yield from wait_idle()
            alt=find('librarySidebarLayout');assert alt
            items=[q for q in walk(alt) if q.isVisible() and q.objectName().startswith('librarySidebarPoster-')]
            assert items,'actual sidebar plan cards'
            item=items[0];yield from fit(item);base,ref=baseline_for(item)
            yield from forward(item,'sidebar-plan')
            yield from go_back(item,'sidebar-plan-back',base,ref,pixel_required=False)
            require(hub.property('layoutRoute')=='plan' and root.property('miniMode') and close_enough(stage(),prior,3),'alternate exact route/mini retained')
            # Test Reduced and Off in classic; actual navigation remains usable.
            settings.setKeep('libraryLayout','simkl');yield 1000
            for mode in ('reduced','off'):
                settings.setKeep('libraryMotion',mode);yield 150
                art=shelf('libraryMyListShelf',ids['severance']);yield from fit(art);base,ref=baseline_for(art)
                yield from forward(art,mode,False)
                yield from go_back(art,mode+'-back',base,ref,full=False,pixel_required=False)
            require(not requests and not fallbacks,'zero external network or fallback clicks')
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
            si=STARTUP();si.cb=C.sizeof(si);si.lpDesktop=name;pi=PROCINFO();cmd=C.create_unicode_buffer(subprocess.list2cmdline(args))
            if not k.CreateProcessW(sys.executable,cmd,None,None,False,0x08000400,None,a.source,C.byref(si),C.byref(pi)):raise C.WinError(C.get_last_error())
            handle=pi.hProcess;k.CloseHandle(pi.hThread)
            print('ISOLATED NATIVE UI PID',int(pi.dwProcessId),flush=True)
            deadline=time.perf_counter()+240;seen=0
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
    ap.add_argument('--worker',action='store_true');ap.add_argument('--profile');ap.add_argument('--layout-only',action='store_true');ap.add_argument('--alt-play-only',action='store_true');ap.add_argument('--switch-only',action='store_true')
    a=ap.parse_args();return worker(a) if a.worker else supervise(a)
if __name__=='__main__':sys.exit(main())
