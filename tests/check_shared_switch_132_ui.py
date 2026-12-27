# -*- coding: utf-8 -*-
"""Actual native Shared motion and different-title mini switch, isolated Win32.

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
        if ident=='severance':make_video(path);target=path
        if ident=='frieren':make_video(path);second=path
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
             libraryLayout='simkl',libraryMotion='off')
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
            require(host.oneWindow==a.one_window and host.property('videoRegionAvailable'),'actual requested native mode and persistent target')
            choose('sidebar');settings.setKeep('libraryMotion','full')
            yield from wait(lambda:find(roots['sidebar']) is not None,'sidebar')
            nav=find('libraryNavigationMotion',visible=False)
            ghost=find('librarySharedPosterGhost',visible=False)
            require(nav is not None and ghost is not None,'real native motion item/ghost')
            target=host._videoTarget;hwnd=target.handle;decoder=id(video.mpv)
            old_path=f['target'];new_path=f['second']
            def card_in(shelf,title):
                rows=rows_layout('sidebar').get(shelf,[])
                return next((c for c in rows if title.casefold() in str(c.get('title','')).casefold()),None)
            def control_for(card):
                assert card is not None, 'missing exact selected card'
                key=str(card.get('key') or card.get('id'))
                outer=find('librarySidebarPoster-'+key)
                assert outer is not None,key
                art=next((q for q in walk(outer) if q.property('artUrl') is not None and q.isVisible()),None)
                assert art is not None,key+' artwork'
                return outer,art
            def sample_navigation(action,label):
                points=[];start=time.perf_counter();timer=QTimer(root);timer.setInterval(16)
                def gather():
                    points.append(dict(t=time.perf_counter()-start,active=bool(nav.property('active')),
                        moving=bool(nav.property('moving')),revealing=bool(nav.property('revealing')),
                        ghost=art_rect(ghost,nav) if ghost.isVisible() else None,
                        source=str(nav.property('sourceArt') or ''),pageOpacity=float(nav.property('pageOpacity'))))
                timer.timeout.connect(gather);timer.start()
                action()
                yield 180
                if a.shots and nav.property('active'):shot(label+'-mid')
                yield from wait(lambda:not nav.property('active'),'settles '+label,180)
                timer.stop();return points
            def report_nav(points,label,expect_geom=False):
                moving=[x for x in points if x['moving'] and x['ghost']]
                active=[x for x in points if x['active']]
                span=moving[-1]['t']-moving[0]['t'] if len(moving)>1 else 0
                aspan=active[-1]['t']-active[0]['t'] if len(active)>1 else 0
                print('NAV',label,'active',len(active),'geometry',len(moving),'span',round(span,3),'activeSpan',round(aspan,3),
                      'first/last',moving[0]['ghost'] if moving else None,moving[-1]['ghost'] if moving else None,flush=True)
                if expect_geom:
                    require(len(moving)>10 and span>.58 and max(max(q['ghost'][i] for q in moving)-min(q['ghost'][i] for q in moving) for i in range(4))>15,label+' genuine long moving shared artwork')
                return moving
            if not a.switch_only:
                # Actual route and poster click: Midnight Dispatch exact art.
                route_points=yield from sample_navigation(lambda:click(find('librarySidebarNav-dropped')),'shared-route')
                require(hub.property('layoutRoute')=='dropped','actual route button updates destination')
                require(sum(q['active'] for q in route_points)>4,'route has visible motion frames')
                dropped=card_in('dropped','Midnight Dispatch');outer,art=control_for(dropped)
                source_rect=art_rect(art,nav);source_art=urlstr(art.property('artUrl'))
                detail_points=yield from sample_navigation(lambda:click(outer),'shared-detail')
                moving=report_nav(detail_points,'detail',True)
                require(hub.property('page')=='show' and variant(hub.property('cur')).get('sid')==ids['midnightdispatch'],'clicked exact title enters detail')
                require(close_enough(moving[0]['ghost'],source_rect,18) and all(q['source']==source_art for q in moving),'shared poster starts from exact clicked artwork/rect')
                print('MOTION CONTRACT',nav.property('fullArrivalMs'),nav.property('sharedGeometryMs'),flush=True)
                require(int(nav.property('sharedGeometryMs'))==725,'selected Shared0.8 poster geometry duration 725ms')
                back_points=yield from sample_navigation(lambda:click(find('libraryBackTitle')),'shared-back')
                reverse=report_nav(back_points,'back',True)
                require(hub.property('page')=='home' and hub.property('layoutRoute')=='dropped','actual Back restores original route')
                require(close_enough(reverse[-1]['ghost'],source_rect,18),'reverse returns toward exact source artwork')
                # Reduced/Off detail routes are real clicks with no moving shared ghost.
                for mode in ('reduced','off'):
                    settings.setKeep('libraryMotion',mode);yield 120
                    outer,art=control_for(card_in('dropped','Midnight Dispatch'))
                    pts=yield from sample_navigation(lambda:click(outer),mode+'-detail')
                    require(hub.property('page')=='show' and not any(q['moving'] for q in pts),mode+' actual detail no shared geometry')
                    require(mode!='off' or not any(q['active'] for q in pts),'Off library navigation immediate' if mode=='off' else 'Reduced no travelling poster')
                    yield from sample_navigation(lambda:click(find('libraryBackTitle')),mode+'-back')
                    require(hub.property('page')=='home',mode+' back works')
            settings.setKeep('libraryMotion','full');yield 150
            if a.layout_only:
                # Actual Settings chooser and close, not a property-only
                # motion trigger. New Library destination must animate only
                # after settings is dismissed.
                click(find('librarySettingsButton'))
                yield from wait(lambda:root.property('settingsOpen'),'Settings open')
                root.setProperty('selftestCmd','tab:library')
                yield from wait(lambda:find('libraryLayoutOption-gallery') is not None,'Gallery picker')
                click(find('libraryLayoutOption-gallery'))
                yield from wait(lambda:settings.get('libraryLayout')=='gallery','actual Gallery choice')
                layout_frames=yield from sample_navigation(lambda:QTest.keyClick(root,Qt.Key_Escape),'shared-layout')
                require(not root.property('settingsOpen') and find(roots['gallery']) is not None,'actual settings motion changes Library to Gallery')
                require(sum(q['active'] for q in layout_frames)>4,'layout reveal has visible native frames')
                require(not requests,'zero external network throughout navigation fixture')
                return
            click(find('librarySidebarNav-home'));yield from wait(lambda:hub.property('layoutRoute')=='home' and not nav.property('active'),'home')
            def play_target(title):
                c=card_in('continue',title)
                assert c and c.get('canPlay') is True,(title,c)
                return control_for(c)
            def play_measure(control,expected_path,label,from_rect,first):
                frames=[];start=time.perf_counter();timer=QTimer(root);timer.setInterval(16)
                def capture():
                    if root.property('stageAnimating'):
                        frames.append((time.perf_counter()-start,stage(),bool(root.property('stageFirstOpen')),bool(video.property('idle')),str(video.property('path'))))
                timer.timeout.connect(capture);timer.start()
                click(control)
                actual_from=rect_value(root.property('stageFrom'))
                is_first=bool(root.property('stageFirstOpen'))
                require(close_enough(actual_from,from_rect,3),label+' begins at exact requested source rectangle')
                require(is_first==first,label+' chooses first poster vs live mini motion correctly')
                yield 180
                if a.shots and root.property('stageAnimating'):shot(label+'-mid')
                yield from wait(lambda:not root.property('stageAnimating') and not video.property('idle') and samepath(video.property('path'),expected_path) and video.property('position')>.1,label+' ready',230)
                timer.stop()
                widths=[x[1][2] for x in frames]
                span=frames[-1][0]-frames[0][0] if len(frames)>1 else 0
                print('PLAY',label,'frames',len(frames),'span',round(span,3),'width',min(widths) if widths else None,max(widths) if widths else None,
                      'from',actual_from,'pathCorrect',samepath(video.property('path'),expected_path),'time',video.property('position'),flush=True)
                require(len(widths)>7 and max(widths)-min(widths)>100 and span>(.57 if first else .28),label+' genuine intermediate native rectangles')
                require(id(video.mpv)==decoder and target.handle==hwnd and len(native_children(hwnd))==1,label+' only original decoder/native video target')
                return span
            def actual_mini():
                btn=find('playbackMiniplayerButton')
                if btn is None:
                    root.setProperty('uiShown',True);yield 150;btn=find('playbackMiniplayerButton')
                assert btn is not None,'real minimize button'
                click(btn)
                yield from wait(lambda:root.property('miniMode') and not root.property('stageAnimating'),'actual mini')
            # Generate the real native mpv watch-later resume for the
            # second clip using actual selected playback, seek and stop.
            # Library history alone does not seed mpv's native resume data.
            seed_control,_=play_target('Frieren');click(seed_control)
            yield from wait(lambda:not root.property('stageAnimating') and samepath(video.property('path'),new_path) and not video.property('idle') and video.property('position')>.05,'seed second native resume',220)
            video.seekTo(4.)
            yield from wait(lambda:3.7<float(video.property('position'))<5.,'actual second seek')
            yield from actual_mini()
            root.setProperty('selftestCmd','close-mini')
            yield from wait(lambda:video.property('idle') and not root.property('miniMode'),'seed native resume saved')
            yield 220
            # Fresh direct Play originates at the real poster, not a stale stage.
            old_control,old_art=play_target('Severance')
            old_origin=art_rect(old_art)
            first_span=yield from play_measure(old_control,old_path,'first-old',old_origin,True)
            video.seekTo(9.)
            yield from wait(lambda:8.7<float(video.property('position'))<10.,'old exact seek')
            require(8.7<float(video.property('position'))<10.,'old exact clip positioned at distinct 9 seconds')
            yield from actual_mini()
            mini_before=stage();old_before=float(video.property('position'))
            old_control,_=play_target('Severance')
            same_span=yield from play_measure(old_control,old_path,'same-mini-expand',mini_before,False)
            require(float(video.property('position'))>=old_before-.15,'same title expands and keeps existing clock')
            yield from actual_mini()
            # Pause the old clip using the real mini control before choosing a
            # different title, so progress comparison is exact.
            pause=find('miniPlayPause')
            pos=pause.mapToScene(QPointF(pause.width()/2,pause.height()/2)).toPoint()
            QTest.mouseMove(root,pos);yield 180;click(pause)
            yield from wait(lambda:video.property('paused'),'old mini paused')
            old_pos=float(video.property('position'))
            require(old_pos>8,'old clip has distinct paused position before switching')
            mini_before=stage()
            new_control,_=play_target('Frieren')
            new_span=yield from play_measure(new_control,new_path,'different-mini-expand',mini_before,False)
            newpos=float(video.property('position'))
            require(2.5<newpos<8 and newpos<old_pos-2,'different exact clip starts its own 4s resume, not old clock')
            require(not video.property('paused') and not root.property('miniMode') and target.full,'different title expands to full player and starts playing')
            oldh=lib._h(old_path);newh=lib._h(new_path)
            print('HISTORY','old',oldh.get('pos'),oldh.get('watched'),'new',newh.get('pos'),newh.get('watched'),flush=True)
            require(abs(float(oldh.get('pos') or 0)-old_pos)<1.5 and not oldh.get('watched'),'old paused mini progress retained exact file')
            require(not newh.get('watched') and float(newh.get('pos') or 0)<old_pos,'new file history not contaminated by old clock')
            require(same_span<first_span+.25 and new_span<first_span+.25,'mini handoffs remain shorter than selected first geometry')
            # Explicit close and another fresh poster start.
            yield from actual_mini()
            close=find('miniClose');pos=close.mapToScene(QPointF(close.width()/2,close.height()/2)).toPoint()
            QTest.mouseMove(root,pos);yield 150;click(close)
            yield from wait(lambda:video.property('idle') and not root.property('miniMode'),'actual mini Close stops playback')
            yield 200
            new_control,new_art=play_target('Frieren')
            yield from play_measure(new_control,new_path,'after-close-fresh',art_rect(new_art),True)
            require(id(video.mpv)==decoder and target.handle==hwnd,'fresh Play after Close retains persistent renderer')
            yield from actual_mini()
            # A stale Library card points at a now-missing synthetic file.
            # Only the private temporary fixture is removed, with scope check.
            missing_control,_=play_target('Dune')
            missing=Path(f['local']['dune']).resolve()
            assert missing.is_relative_to(Path(f['media']).resolve()) and missing.is_file()
            missing.unlink()
            before_missing=float(video.property('position'));missing_rect=stage()
            click(missing_control);yield 300
            require(root.property('miniMode') and not root.property('stageAnimating') and samepath(video.property('path'),new_path) and close_enough(stage(),missing_rect,2) and video.property('position')>=before_missing-.15,'missing exact selected file retains old mini/session')
            # Rapid B->A through the real Play entrypoint: first an actual
            # Library pointer click, then the production playFrom action
            # before the old mirrored path can settle to the first request.
            rapid_control,_=play_target('Severance')
            click(rapid_control)
            encoded=json.dumps(new_path)
            ev(root,'playFrom('+encoded+',['+encoded+'])')
            yield from wait(lambda:not root.property('stageAnimating') and not video.property('idle') and samepath(video.property('loadedPath'),new_path) and not video.property('loadingPath'),'latest rapid requested file',230)
            require(samepath(video.property('path'),new_path) and id(video.mpv)==decoder and len(native_children(hwnd))==1,'rapid latest Play wins on original renderer')
            yield from actual_mini()
            # The third existing synthetic placeholder is intentionally not
            # a video. An actual clicked failure must not auto-play another.
            bad_control,_=play_target('Futurama');bad_path=f['local']['futurama'];bad_before=dict(lib._h(bad_path))
            click(bad_control)
            yield from wait(lambda:video.property('idle') and not root.property('miniMode') and not root.property('stageAnimating') and not root.property('stageOpening'),'selected decoder-invalid clip returns to Library',230)
            require(root.property('hubShown') and not video.property('loadingPath') and id(video.mpv)==decoder and target.handle==hwnd and len(native_children(hwnd))<=1,'invalid different title fails safely without neighboring queue or second renderer')
            bad_after=lib._h(bad_path)
            require(bad_after.get('pos')==bad_before.get('pos') and bad_after.get('watched')==bad_before.get('watched'),'failed exact clip does not write unrelated watch progress')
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
    ap.add_argument('--worker',action='store_true');ap.add_argument('--profile');ap.add_argument('--layout-only',action='store_true');ap.add_argument('--alt-play-only',action='store_true');ap.add_argument('--switch-only',action='store_true')
    a=ap.parse_args();return worker(a) if a.worker else supervise(a)
if __name__=='__main__':sys.exit(main())
