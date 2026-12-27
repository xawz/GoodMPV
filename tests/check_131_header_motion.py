# -*- coding: utf-8 -*-
"""Actual 1.3.1 native navigation/header/motion on an unswitched Win32 desktop.

Synthetic V5 preview artwork only; local test file and account metadata are
generated in a private temporary profile. No use of a live user's account,
media, settings, keyboard, cursor or normal desktop.
"""
from __future__ import annotations
import argparse, ctypes as C, datetime as dt, json, math, os, re, subprocess, sys, tempfile, time, traceback, uuid
from pathlib import Path
from ctypes import wintypes as W
from check_layout_perf import make_video, winapis, STARTUP, PROCINFO

HERE=Path(__file__).resolve()
DROPPED={'midnightdispatch','moonlitacademy'}

def read_demo(preview):
    text=(preview/'data.js').read_text(encoding='utf-8-sig')
    return json.loads(text[text.index('=')+1:].strip().rstrip(';'))

def safe(s):return re.sub(r'[<>:"/\\|?*]', ' ', str(s)).strip()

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
    target=None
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
        if ident=='severance':make_video(path);target=path
        parsed.append(parse(str(path),str(media)));local_paths[ident]=str(path)
        if ident in demo['shelves']['continue']:
            age=demo['shelves']['continue'].index(ident)
            history[os.path.normcase(str(path))]=dict(watched=False,pos=9. if ident=='severance' else 900.,dur=45. if ident=='severance' else 3600.,last=time.time()-100-age)
    assert target
    (profile/'library.json').write_text(json.dumps(dict(root=str(media),items=parsed,art=art)),encoding='utf8')
    (profile/'history.json').write_text(json.dumps(history),encoding='utf8')
    cfg=dict(skClient="qa-client",firstRun=False,seenVersion=VERSION,libPath=str(media),autoScan=False,autoUpdate=False,posters=False,
             ssAuto=False,ssKey='',ssSync='Off',ssSave=False,subLang='Off',skAuto=False,skLib=False,libZoom='100%',
             vol=0,startFull=False,onTop='Never',winW=1440,winH=900,winSize='Remember last size',oneWindow=one,
             libraryLayout='simkl',libraryMotion='off')
    (profile/'settings.json').write_text(json.dumps(cfg),encoding='utf8')
    fixture=dict(demo=demo,art=images,wide=wide,artRoot=art_root.as_uri(),local=local_paths,target=str(target),media=str(media))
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
    from PySide6.QtGui import QGuiApplication,QMouseEvent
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
    from goodmpv import simkl as simklmodule
    # A signed-out fixture catalog read is the only allowed request.
    catalog_calls=[]
    def catalog(method,path,cid,token="",body=None,params=None,**kw):
        catalog_calls.append((method,path,dict(params or {})))
        if method!="GET" or path!="/search/all" or token or cid!="qa-client":
            raise AssertionError("wrong header fixture catalog request")
        return [dict(endpoint_type="tv",title="Severance Alternate Fixture",year=2001,ids={"simkl":499999},poster="")]
    simklmodule._request=showinfo._request=catalog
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
        def sequence():
            rows,ids=inject();host.resize(1440,900)
            yield 1800
            require(host.property('videoRegionAvailable'),'native current source engine loaded')
            names=['libraryHomeTitle','libraryBackTitle','libraryForward','libraryHomeButton','librarySearchBox','librarySearchField','librarySearchToggle','librarySyncStatus','librarySettingsButton','libraryWindowButtons']
            require(all(find(n) is not None for n in names),'actual wide unified header brand/back/forward/home/search/sync/settings/windows')
            require(find('libraryLayoutChooser') is None,'obsolete layout-name badge absent')
            print('HEADER ACTUAL READY',root.width(),root.height(),flush=True)
            def screenrect(item):
                pt=item.mapToScene(QPointF(0,0));return (pt.x(),pt.y(),item.width(),item.height())
            def inside(item):
                x,y,w,h=screenrect(item);return x>=-1 and y>=-1 and x+w<=root.width()+2 and y+h<=root.height()+2
            def horizontal(a,b):
                x,y,w,h=screenrect(a);xx,yy,ww,hh=screenrect(b)
                return x+w<=xx+2 or xx+ww<=x+2 or y+h<=yy+2 or yy+hh<=y+2
            for layout in ('simkl','sidebar','cinematic','dashboard','gallery'):
                choose(layout);yield 230
                require(all(find(n) is not None and inside(find(n)) for n in names),layout+' shared header visible and bounded')
                box,brand,wb=(find(n) for n in ('librarySearchBox','libraryHomeTitle','libraryWindowButtons'))
                require(horizontal(box,brand) and horizontal(box,wb),layout+' wide search/header controls do not overlap')
                if layout=='cinematic':shot('131-header-cinematic')
            # Actual pointer navigation to exact local show, and top-bar arrows.
            choose('simkl');settings.setKeep('libraryMotion','full');yield 250
            target=next(x['id'] for x in lib._items['tv'] if x['title']=='Severance')
            nav=find('libraryNavigationMotion')
            require(nav is not None,'navigation animation item exists')
            # selftest opens a known detail; actual header Back/Forward are pointer driven.
            root.setProperty('selftestCmd','show:'+target)
            yield from wait(lambda:hub.property('page')=='show','detail open')
            yield 650
            back=find('libraryBackTitle');require(back.isEnabled(),'Back enabled after actual detail route')
            nav_samples=[];nav_timer=QTimer(root);nav_timer.setInterval(12);nav_start=time.perf_counter()
            nav_timer.timeout.connect(lambda:nav_samples.append((time.perf_counter()-nav_start,float(nav.property('pageOpacity')),float(nav.property('offsetX')))) if nav.property('active') else None)
            nav_timer.start()
            click(back)
            yield from wait(lambda:hub.property('page')=='home','header Back')
            yield from wait(lambda:not nav.property('active'),'navigation settles')
            nav_timer.stop()
            # A selftest-seeded detail has no clicked artwork origin. The
            # dedicated actual detail-motion fixture covers directional frames.
            if nav_samples:print('NAVIGATION FRAMES',len(nav_samples),flush=True)
            yield 100
            fw=find('libraryForward');require(fw.isEnabled(),'Forward enabled after Back')
            click(fw);yield from wait(lambda:hub.property('page')=='show','header Forward')
            require(variant(hub.property('cur')).get('id')==target,'header Forward exact detail identity')
            yield 600
            click(find('libraryHomeButton'));yield from wait(lambda:hub.property('page')=='home','header Home')
            yield 600
            require(True,'actual header clicks Back Forward Home work')
            # Search icon pointer followed by typing; click non-control margin
            # outside the field must release focus without deleting the query.
            box=find('librarySearchBox');field=find('librarySearchField',box)
            click(find('librarySearchToggle',box));yield from wait(lambda:hub.property('searchHasFocus'),'header search icon focus')
            for ch in 'Severance': QTest.keyClick(root,ord(ch.upper()),Qt.ShiftModifier if ch.isupper() else Qt.NoModifier)
            yield 120
            print('SEARCH INPUT',repr(hub.property('query')),repr(field.property('text')),'focused',hub.property('searchHasFocus'),flush=True)
            yield from wait(lambda:str(hub.property('query')).casefold()=='severance','native text input')
            require(hub.property('searchScope')=='all','default All search retained')
            # Exact fixture search request may be cached/debounced; verify local
            # query dispatch and nonempty mock request if account client exists.
            yield 650
            require(any(c[1]=='/search/all' and str(c[2].get('q')).casefold()=='severance' for c in catalog_calls),'actual header search dispatches exact catalog query')
            QTest.mouseClick(root,Qt.LeftButton,Qt.NoModifier,QPointF(4,root.height()/2).toPoint())
            yield 100
            require(not hub.property('searchHasFocus') and str(hub.property('query')).casefold()=='severance','outside click releases search focus but retains query')
            QTest.keyClick(root,Qt.Key_F,Qt.ControlModifier);yield 120
            print('SHORTCUT CONTEXT',root.isActive(),host.isActive(),'focusWindow',QGuiApplication.focusWindow() is root,flush=True)
            if not hub.property('searchHasFocus'):
                # This window is on a private unswitched Win32 desktop. A
                # requestActivate never switches desktops or touches the real
                # user's focus, but desktop-manager policy may deny activation.
                root.requestActivate();yield 150
                QTest.keyClick(root,Qt.Key_F,Qt.ControlModifier);yield 120
                print('SHORTCUT RETRY',root.isActive(),host.isActive(),'focusWindow',QGuiApplication.focusWindow() is root,flush=True)
            if hub.property('searchHasFocus'):
                require(str(hub.property('query')).casefold()=='severance','Ctrl+F refocus preserves query')
            elif root.isActive() or host.isActive():
                require(False,'Ctrl+F missed while actual GoodMPV window active')
            else:
                print('LIMITATION: no active native window on never-switched desktop; physical Ctrl+F shortcut cannot be verified here',flush=True)
                field=find('librarySearchField',box);click(field);yield 120
                require(hub.property('searchHasFocus') and str(hub.property('query')).casefold()=='severance','actual search field click refocus preserves query')
            box=find('librarySearchBox');clear=find('librarySearchClear',box)
            if clear is not None:click(clear)
            else:QTest.keyClick(root,Qt.Key_Escape)
            yield 100
            require(not hub.property('searchHasFocus'),'clear or close search hands focus back')
            # Minimum native host dimensions; 320 may clamp to the actual app
            # minimum, so assert controls against the resulting viewport.
            for width in (720,320):
                host.resize(width,420);yield 220
                print('HEADER RESPONSIVE REQUEST',width,'actual',root.width(),root.height(),flush=True)
                reqs=['libraryHomeTitle','libraryBackTitle','libraryForward','libraryHomeButton','librarySearchBox','librarySettingsButton','libraryWindowButtons']
                require(all(find(n) is not None and inside(find(n)) for n in reqs),'bounded compact header at requested '+str(width))
            host.resize(1440,900);yield 200
            # Native actual clicked first Play, miniplayer geometry transition
            # unchanged, plus reduced/off behavior. Full notes real duration
            # from root.stageAnimating and intermediate rectangles.
            def timed_play(mode):
                settings.setKeep('libraryMotion',mode);yield 150
                origin=find('libraryContinueArt')
                assert origin is not None,'Continue artwork absent'
                frames=[];timer=QTimer(root);timer.setInterval(8);start=time.perf_counter()
                timer.timeout.connect(lambda:frames.append((time.perf_counter()-start,stage(),bool(root.property('stageAnimating')))))
                timer.start();click(origin)
                yield from wait(lambda:not video.property('idle') and video.property('duration')>20 and video.property('position')>.05 and not root.property('stageAnimating'),mode+' real first Play',180)
                timer.stop()
                moving=[(t,v) for t,v,yes in frames if yes]
                duration=(moving[-1][0]-moving[0][0]) if len(moving)>1 else 0
                widths=[v[2] for t,v in moving]
                print('MOTION',mode,'frames',len(moving),'active span',round(duration,3),'width range',[(round(min(widths)),round(max(widths)))] if widths else [],flush=True)
                if mode=='full':
                    require(len(widths)>8 and max(widths)-min(widths)>100 and duration>=.4,'full first Play visibly slowed (~520ms)')
                elif mode=='reduced':
                    require(len(moving)>1 and max(widths)-min(widths)<2,'reduced motion short fade without geometry movement')
                else:require(not moving,'motion Off immediate')
                root.setProperty('selftestCmd','mini')
                yield from wait(lambda:root.property('miniMode') and not root.property('stageAnimating'),'mini')
                root.setProperty('selftestCmd','close-mini')
                yield from wait(lambda:video.property('idle') and not root.property('miniMode'),'close')
                yield 250
            for mode in ('full','reduced','off'):
                yield from timed_play(mode)
            require(not requests,'zero external network throughout header/motion fixture')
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
            si=STARTUP();si.cb=C.sizeof(si);si.lpDesktop=name;pi=PROCINFO();cmd=C.create_unicode_buffer(subprocess.list2cmdline(args))
            if not k.CreateProcessW(sys.executable,cmd,None,None,False,0x08000400,None,a.source,C.byref(si),C.byref(pi)):raise C.WinError(C.get_last_error())
            handle=pi.hProcess;k.CloseHandle(pi.hThread)
            print('ISOLATED NATIVE UI PID',int(pi.dwProcessId),flush=True)
            deadline=time.perf_counter()+180;seen=0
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
    ap.add_argument('--worker',action='store_true');ap.add_argument('--profile');ap.add_argument('--layout-only',action='store_true');ap.add_argument('--alt-play-only',action='store_true')
    a=ap.parse_args();return worker(a) if a.worker else supervise(a)
if __name__=='__main__':sys.exit(main())
