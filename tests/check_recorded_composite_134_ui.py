# -*- coding: utf-8 -*-
"""Actual recorded-sequence native composite motion QA, isolated Win32.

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
            rows,ids=inject();host.resize(1440,900);yield 1800
            require(host.oneWindow==a.one_window and host.property('videoRegionAvailable'),'actual native mode and persistent target')
            settings.setKeep('libraryMotion','full');yield 160
            nav=find('libraryNavigationMotion',visible=False);ghost=find('librarySharedPosterGhost',visible=False)
            require(nav is not None and ghost is not None,'actual native Library motion')
            target=host._videoTarget;hwnd=target.handle;decoder=id(video.mpv)
            old_path=f['target'];new_path=f['second']
            def save(img,label):
                if a.shots:
                    dst=Path(a.shots)/f'{1 if a.one_window else 2}w-{label}.png'
                    dst.parent.mkdir(parents=True,exist_ok=True);assert img.save(str(dst))
            def scene_pixels(img,rect,fx=.5,fy=.5):
                x=round((rect[0]+rect[2]*fx)*img.width()/root.width())
                y=round((rect[1]+rect[3]*fy)*img.height()/root.height())
                if not (0<=x<img.width() and 0<=y<img.height()):return None
                return img.pixelColor(x,y).getRgb()
            def own_native(label=None):
                ok,img=window_picture(int(host.winId()));assert ok and not img.isNull(),'native own Host capture'
                if not a.one_window:
                    # The two-window architecture has a separate Qt layered
                    # HWND: PrintWindow(Host) alone captures native underlay.
                    # Compose actual QQuick rendered RGBA onto actual Host pixels.
                    from PySide6.QtGui import QPainter
                    from PySide6.QtCore import QRect
                    ui=root.grabWindow();assert not ui.isNull()
                    paint=QPainter(img);paint.drawImage(QRect(0,0,img.width(),img.height()),ui);paint.end()
                if label:save(img,label)
                return img
            def marker(image,box):
                # Aspect-fit 16:9 marker in current live or bridge stage rectangle.
                x,y,w,h=box;vw=min(w,h*16/9);vh=vw*9/16
                rr=(x+(w-vw)/2,y+(h-vh)/2,vw,vh)
                vals=[scene_pixels(image,rr,fx,fy) for fx,fy in ((.24,.24),(.76,.24),(.24,.76),(.76,.76))]
                if any(v is None for v in vals):return 'outside',vals
                def match(colors):return sum(max(abs(v[i]-color[i]) for i in range(3))<64 for v,color in zip(vals,colors))
                ca,cb=match(A_COLORS),match(B_COLORS)
                return ('A' if ca>=3 else 'B' if cb>=3 else 'none'),vals
            def grab(label):
                im=root.grabWindow();assert not im.isNull(),'actual Quick framebuffer';save(im,label);return im
            def fit_art(item,margin=35):
                # Production scrollHome helper changes only our isolated library scroll.
                r=art_rect(item);y=float(hub.property('viewY' if hub.property('page')=='home' else 'sViewY') or 0)
                if r[1]<90 or r[1]+r[3]>root.height()-38:
                    ev(hub,'scrollHome('+str(max(0,y+r[1]-margin-65))+')')
                yield 480
                r=art_rect(item)
                require(r[1]>=50 and r[1]+r[3]<=root.height()+4,'selected source actually visible')
            def shelf(name,sid):
                parent=find(name);assert parent is not None,name
                for art in named('libraryShelfArt',parent):
                    card=variant(art.parentItem().property('card'))
                    if isinstance(card,dict) and int(card.get('sid') or 0)==sid:return art
                raise AssertionError(f'missing exact fixture card {name} {sid}')
            def row(path):
                for item in named('libraryEpisodeRow'):
                    if samepath(item.property('arPath'),path):
                        return find('libraryEpisodeStill',item)
                raise AssertionError('missing exact local episode row')
            def navframes(action,label,source=None,baseline=None):
                points=[];images=[];start=time.perf_counter();timer=QTimer(root);timer.setInterval(22)
                def capture():
                    try:
                        elapsed=time.perf_counter()-start
                        mg=bool(nav.property('moving'));waitart=bool(nav.property('waitingForArt'))
                        q={'t':elapsed,'moving':mg,'waiting':waitart,'active':bool(nav.property('active')),
                           'ghost':art_rect(ghost) if ghost.isVisible() else None}
                        art=find('libraryShowArt') if hub.property('page')=='show' else None
                        q['destOpacity']=float(art.opacity()) if art is not None else None
                        if len(points)<5 or len(points)%5==0:
                            im=root.grabWindow()
                            if not im.isNull():
                                if art is not None:q['destPixel']=scene_pixels(im,art_rect(art))
                                if baseline and hub.property('page')=='home':
                                    q['shelfRatio']=[]
                                    for rect,ref in baseline:
                                        pix=scene_pixels(im,rect)
                                        q['shelfRatio'].append(sum(pix[:3])/max(1,sum(ref[:3])) if pix else None)
                                if len(points)<3 or len(points)%10==0:images.append((im,label+'-quick-'+str(len(points))))
                        points.append(q)
                    except Exception as e:print('NAV SAMPLE ERROR',repr(e),flush=True)
                timer.timeout.connect(capture);timer.start()
                action();capture()
                yield 85
                native=own_native(label+'-native-early')
                yield 170
                own_native(label+'-native-mid')
                yield from wait(lambda:not nav.property('active') and not variant(hub.property('pendingHomeMotion')),'navigation '+label,180)
                timer.stop()
                own_native(label+'-native-settled')
                for im,key in images:save(im,key)
                moving=[q for q in points if q['moving'] and q['ghost']]
                print('NAV',label,'samples',len(points),'moving',len(moving),'first',points[:3],flush=True)
                if not moving:print('REVERSE_DIAG',variant(hub.property('lastDetailAnchor')),variant(hub.property('pendingHomeMotion')),nav.property('preparedReady'),nav.property('sourceKey'),flush=True)
                if not a.switch_only or source is not None:require(len(moving)>=4,label+' actual motion frames')
                if source is not None:
                    require(close_enough(moving[0]['ghost'],source,44),label+' exact clicked poster (frame sampled within tolerance)')
                # Pixel-level complementary test: at no early sample may
                # the fully visible detail poster precede the moving ghost.
                require(not [q for q in points if q['waiting'] and q['destOpacity'] is not None and q['destOpacity']>.10],label+' no destination artwork visible while waiting for bridge')
                if baseline:
                    measured=[q['shelfRatio'] for q in points if q.get('shelfRatio') and q['moving']]
                    print('SHELF_RATIO',label,measured[:18],flush=True)
                    require(len(measured)>=1 and not any(r[0] is not None and r[1] is not None and r[0]<.25 and r[1]>.90 for r in measured),label+' lower shelf does not flash fully lit over dark upper shelf')
                if source is not None:
                    early=[q for q in points if q['destOpacity'] is not None and q['ghost'] and not close_enough(q['ghost'],art_rect(find('libraryShowArt')),35)]
                    require(not [q for q in early if q['destOpacity']>.90],label+' no fully lit destination before ghost arrives')
                return points
            def playframes(action,label,oldmark,newmark,expected_from=None,first=False):
                points=[];images=[];traces=[];start=time.perf_counter();timer=QTimer(root);timer.setInterval(20)
                def capture():
                    try:
                        state=tuple(root.property(k) for k in ('stagePreparing','stageBridgePrepaint','stageBridgeActive','stageAnimating','miniMode','stageFrameToken','stagePrepareToken','uiShown'))
                        if not traces or traces[-1]!=state:traces.append(state);print('STAGE TRACE',label,state,flush=True)
                        if not root.property('stageAnimating'):return
                        br=find('transitionVideoFrame')
                        box=stage()
                        q=dict(t=time.perf_counter()-start,box=box,bridge=bool(root.property('stageBridgeActive') and br is not None))
                        if len(points)%3==0:
                            im=root.grabWindow()
                            if not im.isNull():
                                q['marker'],q['pixels']=marker(im,box)
                                q['alphas']=[scene_pixels(im,box,x,y)[3] for x,y in ((.13,.13),(.87,.13),(.13,.87),(.87,.87))]
                                images.append((im,label+'-quick-'+str(len(points))))
                        points.append(q)
                    except Exception as e:print('STAGE SAMPLE ERROR',repr(e),flush=True)
                timer.timeout.connect(capture);timer.start()
                action();capture()
                yield from wait(lambda:root.property('stageAnimating') or (not root.property('stagePreparing') and len(points)>0),label+' starts',140)
                if expected_from:
                    actual=rect_value(root.property('stageFrom'))
                    require(close_enough(actual,expected_from,3),label+' exact source rectangle')
                require(bool(root.property('stageFirstOpen'))==first,label+' expected transition kind')
                yield 90;native_box=stage();early_box=native_box;native_img=own_native();images.append((native_img,label+'-native-early'));early_key,early_vals=marker(native_img,native_box)
                print('NATIVE MID',label,'early',native_box,early_key,early_vals,flush=True)
                yield 95;native_box=stage();mid_box=native_box;native_img=own_native();images.append((native_img,label+'-native-mid'));mid_key,mid_vals=marker(native_img,native_box)
                print('NATIVE MID',label,'middle',native_box,mid_key,mid_vals,flush=True)
                yield from wait(lambda:not root.property('stagePreparing') and not root.property('stageAnimating') and not root.property('stageOpening') and not root.property('stageBridgeActive'),label+' settles',240)
                timer.stop();yield 150
                dim=stage();img=own_native(label+'-native-settled')
                for frame,key in images:save(frame,key)
                key,vals=marker(img,dim)
                print('PLAY',label,'samples',len(points),'end',dim,key,vals,'sampled',[q for q in points if 'marker' in q],flush=True)
                widths=[q['box'][2] for q in points]+[early_box[2],mid_box[2],dim[2]]
                require(len(set(round(v) for v in widths))>=3 and max(widths)-min(widths)>80,label+' measured changing stage geometry')
                # The native video can never bleed through an actual bridge.
                active=[q for q in points if q.get('bridge') and 'alphas' in q]
                if oldmark:
                    require(len(active)>=1 and all(min(q['alphas'])>=254 for q in active),label+' actual opaque bridge eliminates native bleed')
                    require(any(q.get('marker')==oldmark for q in active),label+' actual decoded frame bridge has four expected quadrants')
                    require(oldmark in (early_key,mid_key),label+' actual native composed interim frame shows old marker rather than clipped video')
                require(key==newmark,label+' actual composed Host endpoint correct video quadrants')
                require(id(video.mpv)==decoder and target.handle==hwnd and len(native_children(hwnd))==1,label+' one persistent native decoder and target')
                return points
            def reset_pointer():
                QTest.mouseMove(root,QPointF(root.width()/2,60).toPoint())
            # Classic duplicate title: recent and My List same ID, exact occurrence.
            my=shelf('libraryMyListShelf',ids['severance'])
            rec=shelf('libraryRecentlyWatched',ids['severance'])
            require(abs(art_rect(my)[0]-art_rect(rec)[0])>100,'duplicate same title occurs in distinct visible shelf locations')
            yield from fit_art(my);source=art_rect(my)
            pts=yield from navframes(lambda:click(my),'mylist-detail',source)
            require(hub.property('page')=='show' and variant(hub.property('cur')).get('title')=='Severance','actual exact My List opens correct local title')
            yield from navframes(lambda:click(find('libraryBackTitle')),'mylist-back')
            back=shelf('libraryMyListShelf',ids['severance']);require(close_enough(art_rect(back),source,4),'Back retains exact clicked shelf occurrence and scroll')
            # Real detail source, then explicit local episode row.
            yield from navframes(lambda:click(back),'mylist-detail-repeat',art_rect(back))
            e=row(old_path);yield from fit_art(e);origin=art_rect(e)
            yield from playframes(lambda:click(e),'first-play',None,'A',origin,True)
            require(samepath(video.property('loadedPath'),old_path),'actual exact S02E05 loaded')
            if a.tracks_only:
                # This focused replay uses the actual rendered native bridge,
                # not the earlier passive-window mini fixture that cannot paint.
                import wave
                silence=p/'qa-silent-track.wav';subtitle=p/'qa-track.srt'
                with wave.open(str(silence),'wb') as wav:
                    wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(8000)
                    wav.writeframes(bytes(8000*60*2))
                subtitle.write_text('1\n00:00:00,000 --> 00:00:55,000\nSynthetic track continuity\n',encoding='utf-8')
                video.mpv.command('audio-add',str(silence),'select')
                video.mpv.command('sub-add',str(subtitle),'select')
                def selected():
                    return (video.mpv._get_property('aid'),video.mpv._get_property('sid'))
                yield from wait(lambda:all(isinstance(v,int) and v>0 for v in selected()),'selected external test tracks')
                track_ids=selected()
                tracks=video.mpv._get_property('track-list')
                require(all(any(t.get('type')==kind and t.get('id')==ident and t.get('selected') and t.get('external') for t in tracks) for kind,ident in zip(('audio','sub'),track_ids)),'exact externally supplied silent audio and subtitle tracks selected')
                require(str(video.mpv._get_property('current-ao'))=='null','actual selected audio routes to null output')

            video.seekTo(9.);yield from wait(lambda:8.5<float(video.property('position'))<11,'old seek exact')
            def minimize():
                root.setProperty('uiShown',True);yield 180
                btn=find('playbackMiniplayerButton')
                if btn is None:
                    yield 150;btn=find('playbackMiniplayerButton')
                assert btn is not None
                QTest.mouseMove(root,btn.mapToScene(QPointF(btn.width()/2,btn.height()/2)).toPoint());yield 80
                print('MIN CLICK',art_rect(btn),'visible',btn.isVisible(),'enabled',btn.isEnabled(),'opacity',btn.opacity(),flush=True)
                yield from playframes(lambda:click(btn),'minimize-'+str(round(float(video.property('position'))*10)), 'A' if samepath(video.property('loadedPath'),old_path) else 'B','A' if samepath(video.property('loadedPath'),old_path) else 'B',None,False)
                require(root.property('miniMode'),'real mini visible')
            yield from minimize()
            mini0=stage();drag(find('miniDragRegion'),-95,-50,.24,.48);yield 180;mini1=stage()
            require(abs(mini0[0]-mini1[0])+abs(mini0[1]-mini1[1])>35,'actual mini drag changes position')
            drag(find('miniResize-NW'),-76,-43);yield 200;mini2=stage()
            require(abs(mini2[2]-mini1[2])>30,'actual mini corner resize changes width')
            im=own_native('mini-drag-resize');require(marker(im,mini2)[0]=='A','actual resized mini shows accurate native quadrants')
            if a.tracks_only:
                require(selected()==track_ids,'same exact selected audio/subtitle IDs through minimize/drag/resize')
                before=float(video.property('position'));expand=find('miniExpand')
                QTest.mouseMove(root,expand.mapToScene(QPointF(expand.width()/2,expand.height()/2)).toPoint());yield 150
                yield from playframes(lambda:click(expand),'selected-track-expand','A','A',mini2,False)
                require(selected()==track_ids,'same exact selected audio/subtitle IDs through full expansion')
                require(samepath(video.property('loadedPath'),old_path) and float(video.property('position'))>=before-.2,'same playback file and unreset clock after actual native expansion')
                require(str(video.mpv._get_property('current-ao'))=='null','audio stays on null output after expansion')
                require(not requests,'no external network or account mutation')
                return

            # Navigate while old mini remains live; exact lower airing title.
            if hub.property('page')=='show':
                yield from navframes(lambda:click(find('libraryBackTitle')),'mini-home')
            air=shelf('libraryAiringShelf',ids['landman']);yield from fit_art(air)
            a0=art_rect(air);ev(hub,'scrollHome('+str(max(0,float(hub.property('viewY') or 0)+a0[1]-320))+')');yield 420
            air_origin=art_rect(air)
            # Use distinct non-ghost artwork from upper My List and lower Plan,
            # both actually visible and away from the bottom-right miniplayer.
            ref_img=root.grabWindow();reference=[]
            for shelf_name in ('libraryMyListShelf','libraryPlanShelf'):
                parent=find(shelf_name)
                for art in named('libraryShelfArt',parent) if parent else []:
                    rr=art_rect(art)
                    pix=scene_pixels(ref_img,rr)
                    if 100<rr[0]+rr[2]/2<root.width()*.67 and 66<rr[1]+rr[3]/2<root.height()-20 and pix and sum(pix[:3])>135:
                        reference.append((rr,pix));break
            print('VISIBLE SHELF REFERENCES',reference,flush=True)
            before=float(video.property('position'))
            yield from navframes(lambda:click(air),'live-mini-airing-detail',air_origin)
            require(root.property('miniMode') and samepath(video.property('loadedPath'),old_path) and float(video.property('position'))>before and close_enough(stage(),mini2,4),'live mini session persists through lower shelf detail')
            require(marker(own_native('live-mini-airing-detail-settled'),mini2)[0]=='A','live mini actual native marker preserved alongside remote detail')
            yield from navframes(lambda:click(find('libraryBackTitle')),'live-mini-airing-back',baseline=reference if len(reference)==2 and not a.switch_only else None)
            require(close_enough(art_rect(shelf('libraryAiringShelf',ids['landman'])),air_origin,4),'reverse returns exact lower shelf anchor')
            # Select exact different local episode from detail while mini plays.
            my=shelf('libraryMyListShelf',ids['severance']);yield from fit_art(my)
            yield from navframes(lambda:click(my),'live-mini-show-detail',art_rect(my))
            e=row(new_path);yield from fit_art(e)
            oldpos=float(video.property('position'));mini_before=stage()
            yield from playframes(lambda:click(e),'different-episode-handoff','A','B',mini_before,False)
            require(samepath(video.property('loadedPath'),new_path) and float(video.property('position'))<oldpos-1,'different exact episode new clock not inherited')
            require(abs(float(lib._h(old_path).get('pos') or 0)-oldpos)<2 and not lib._h(old_path).get('watched'),'old exact episode resume preserved')
            yield from minimize()
            # The detail page remains reachable; select same loaded episode.
            if hub.property('page')!='show':
                my=shelf('libraryMyListShelf',ids['severance']);yield from fit_art(my);yield from navframes(lambda:click(my),'same-episode-detail',art_rect(my))
            e=row(new_path);yield from fit_art(e);oldpos=float(video.property('position'));mini_before=stage()
            yield from playframes(lambda:click(e),'same-episode-handoff','B','B',mini_before,False)
            require(samepath(video.property('loadedPath'),new_path) and float(video.property('position'))>=oldpos-.2,'same episode expands and keeps clock')
            yield from minimize()
            close=find('miniClose');QTest.mouseMove(root,close.mapToScene(QPointF(close.width()/2,close.height()/2)).toPoint());yield 150;click(close)
            yield from wait(lambda:video.property('idle') and not root.property('miniMode'),'actual close')
            require(not video.property('loadingPath'),'close stops pending native work')
            # Maximize is scoped to synthetic private desktop. Repeat actual
            # lower shelf→detail→Back and fresh playback after explicit Close.
            host.toggleMaximized();yield 550
            print('MAXIMIZED',root.width(),root.height(),flush=True)
            if hub.property('page')=='show':yield from navframes(lambda:click(find('libraryBackTitle')),'max-home')
            air=shelf('libraryAiringShelf',ids['landman']);yield from fit_art(air)
            yield from navframes(lambda:click(air),'max-airing-detail',art_rect(air))
            yield from navframes(lambda:click(find('libraryBackTitle')),'max-airing-back')
            my=shelf('libraryMyListShelf',ids['severance']);yield from fit_art(my)
            yield from navframes(lambda:click(my),'max-mylist-detail',art_rect(my))
            e=row(new_path);yield from fit_art(e)
            yield from playframes(lambda:click(e),'max-fresh-after-close',None,'B',art_rect(e),True)
            require(samepath(video.property('loadedPath'),new_path),'after close fresh exact episode loaded')
            require(not requests,'zero external provider/network calls')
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
            if a.tracks_only:args.append('--tracks-only')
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
    ap.add_argument('--worker',action='store_true');ap.add_argument('--profile');ap.add_argument('--layout-only',action='store_true');ap.add_argument('--alt-play-only',action='store_true');ap.add_argument('--switch-only',action='store_true');ap.add_argument('--tracks-only',action='store_true',help='Exercise selected external silent audio/SRT through the actual painted native mini bridge')
    a=ap.parse_args();return worker(a) if a.worker else supervise(a)
if __name__=='__main__':sys.exit(main())
