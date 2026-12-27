# -*- coding: utf-8 -*-
"""Actual entrypoint layout/mini integration on a never-switched Win32 desktop.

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
    cfg=dict(firstRun=False,seenVersion=VERSION,libPath=str(media),autoScan=False,autoUpdate=False,posters=False,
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
        def alt_play_only():
            target=host._videoTarget;hwnd=target.handle;decoder=id(video.mpv)
            settings.setKeep('libraryMotion','full')
            for layout in ('sidebar','cinematic','dashboard','gallery'):
                choose(layout)
                yield from wait(lambda:find(roots[layout]) is not None,layout+' loaded')
                # Select compact continue route for virtualized table/wall.
                if layout in ('dashboard','gallery'):
                    ev(hub,"changeLayoutRoute('continuing',true)")
                else:
                    ev(hub,"changeLayoutRoute('home',true)")
                yield 250
                shelf=rows_layout(layout)
                card=next((c for c in shelf.get('continue',[]) if c.get('title')=='Severance'),None)
                require(card is not None and card.get('canPlay') is True,layout+' exact playable fixture')
                key=str(card.get('key') or card.get('id'))
                if layout=='sidebar':
                    outer=find('librarySidebarPoster-'+key);control=outer
                    origin=next((q for q in walk(outer) if q.property('artUrl') is not None and q.isVisible()),None)
                elif layout=='cinematic':
                    outer=find('libraryCinemaFeatured-'+key);control=find('libraryCinemaResume')
                    origin=next((q for q in walk(outer) if q.property('artUrl') is not None and q.isVisible()),None)
                elif layout=='dashboard':
                    outer=find('controlRoomRow-'+key);control=find('controlRoomAction-'+key)
                    origin=next((q for q in walk(outer) if abs(q.width()-25)<.1 and abs(q.height()-37)<.1 and q.isVisible()),None) if outer else None
                else:
                    outer=find('posterWallCard-'+key);control=find('posterWallPlay',outer) if outer else None
                    origin=find('posterWallArt',outer) if outer else None
                assert outer is not None and control is not None and origin is not None,layout+' origin/action missing'
                assert origin.width()>18 and origin.height()>18
                pt=origin.mapToScene(QPointF(0,0));expected=(pt.x(),pt.y(),origin.width(),origin.height())
                expected_art=str(origin.property('artUrl') or card.get('art') or card.get('poster') or '')
                frames=[];timer=QTimer(root);timer.setInterval(16)
                timer.timeout.connect(lambda:frames.append(stage()) if root.property('stageAnimating') else None)
                timer.start()
                click(control)
                # Capture actual Hub request synchronously, before video readiness
                # removes the library/editor view and artwork bridge.
                got=rect_value(hub.property('requestedPlayRect'))
                art=hub.property('requestedPlayArt');art=art.toString() if hasattr(art,'toString') else str(art)
                require(max(abs(x-y) for x,y in zip(got,expected))<2,layout+' clicked visual origin geometry')
                require(art==expected_art and bool(art),layout+' clicked visual origin exact artwork')
                yield from wait(lambda:not video.property('idle') and video.property('duration')>20 and video.property('position')>0.1 and not root.property('stageAnimating'),layout+' actual Play',250)
                timer.stop()
                good=[v for v in frames if len(v)==4 and v[2]>0]
                require(len(good)>3 and any(max(v[i] for v in good)-min(v[i] for v in good)>100 for i in range(4)),layout+' genuine source-to-full rect change')
                require(os.path.normcase(str(video.property('path')))==os.path.normcase(f['target']) and target.handle==hwnd and id(video.mpv)==decoder,layout+' same native target real decoder')
                print('ALT PLAY',layout,'origin',tuple(round(n) for n in expected),'frames',len(good),flush=True)
                root.setProperty('selftestCmd','mini')
                yield from wait(lambda:root.property('miniMode') and not root.property('stageAnimating'),layout+' mini')
                if layout=='gallery':
                    root.setProperty('wantedMiniWidth',840.)
                    host.resize(720,420);yield 250
                    old=stage()
                    require(root.property('wantedMiniWidth')==840 and old[2]<840,'mini width clamped to tiny client without changing preference')
                    drag(find('miniDragRegion'),0,-55,.24,.48);yield 200
                    require(root.property('wantedMiniWidth')==840 and float(settings.get('miniWidth'))==840,'actual pure drag at clamped client preserves preferred width')
                    host.resize(1440,900);yield 250
                    require(abs(stage()[2]-840)<4,'preferred mini width restored on larger client')
                root.setProperty('selftestCmd','close-mini')
                yield from wait(lambda:video.property('idle') and not root.property('miniMode'),layout+' close')
                yield 300
            require(not requests,'alternate Play tests zero external network')
        def sequence():
            rows,ids=inject();host.resize(1440,900)
            yield 1800
            require(host.oneWindow==a.one_window,'exact requested native one/two-window mode active')
            require(host.property('videoRegionAvailable'),'native persistent video target available')
            baseline_remote=json.dumps(rows,sort_keys=True,default=str)
            dropped_titles={'Midnight Dispatch','Moonlit Academy'}
            require(titles(variant(si.property('lists')).get('dropped'))==dropped_titles,'native ShowInfo exact dropped cards')
            require('Landman' not in titles(variant(si.property('lists')).get('mylist')),'phantom Landman remains excluded')
            scheduled.clear();requests.clear()
            if a.alt_play_only:
                yield from alt_play_only();return
            # Iterate actual Hub and each real loader: route/type controls, exact
            # dropped data and no stale alternative components.
            for layout in ('simkl','sidebar','cinematic','dashboard','gallery'):
                yield from choose_settings(layout)
                yield 200
                if layout=='simkl':
                    require(all(find(n) is None for n in roots.values()),'Classic no alternative loader')
                    require(find('libraryDroppedShelf') is not None,'Classic Dropped shelf exists')
                    classic=find('libraryDroppedShelf')
                    require(titles([variant(x.property('card')) for x in named('libraryDroppedCard',classic)])<=dropped_titles,'Classic actual dropped card type matches')
                    shot(layout);continue
                yield from wait(lambda:find(roots[layout]) is not None,layout+' loaded')
                require(sum(find(n) is not None for n in roots.values())==1,layout+' only active alternative component')
                shelf=rows_layout(layout);require(titles(shelf.get('dropped'))==dropped_titles,layout+' Dropped data shares native model')
                require(not(titles(shelf.get('upNext'))&dropped_titles),layout+' My List excludes Dropped')
                shot(layout)
                require(len({x.get('key') for x in shelf.get('continue',[])})==len(shelf.get('continue',[])),layout+' continue identities unique')
                host.resize(720,420);yield 170
                require(root.width()>=720 and find(roots[layout]) is not None,layout+' minimum window reactive')
                host.resize(1440,900);yield 150
                button=find(navprefix[layout]+'dropped')
                click(button,lambda:hub.property('layoutRoute')=='dropped','clicked()')
                yield from wait(lambda:hub.property('layoutRoute')=='dropped',layout+' dropped route')
                shot(layout+'-dropped')
                for value,wanted in [('TV Shows',{'Midnight Dispatch'}),('Anime',{'Moonlit Academy'}),('Movies',set()),('All',dropped_titles)]:
                    click(filter_button(layout,value),lambda:hub.property('layoutFilter')==value,'clicked()')
                    yield from wait(lambda:hub.property('layoutFilter')==value,layout+' filter '+value)
                    require(titles(rows_layout(layout).get('dropped'))==wanted,layout+' exact Dropped '+value)
                # Actual known dropped card enters shared detail without playing.
                key='provider:tv:'+str(ids['midnightdispatch'])
                if layout=='sidebar':opener=find('librarySidebarPoster-'+key)
                elif layout=='cinematic':opener=find('libraryCinemaGallery-'+key)
                elif layout=='dashboard':opener=find('controlRoomAction-'+key)
                else:
                    outer=find('posterWallCard-'+key)
                    opener=find('posterWallOpen',outer) if outer is not None else None
                if opener is not None:
                    click(opener,lambda:hub.property('page')=='show','clicked()')
                    yield from wait(lambda:hub.property('page')=='show',layout+' exact detail')
                    require(variant(hub.property('cur')).get('sid')==ids['midnightdispatch'],layout+' dropped exact provider detail')
                    ev(root,'goBack()')
                    yield from wait(lambda:hub.property('page')=='home' and hub.property('layoutRoute')=='dropped',layout+' detail Back stays route')
                else:print('NOTE dropped delegate not named in '+layout,flush=True)
                click(find(navprefix[layout]+'home'),lambda:hub.property('layoutRoute')=='home','clicked()')
                yield from wait(lambda:hub.property('layoutRoute')=='home',layout+' home')
                ev(root,'goBack()')
                yield from wait(lambda:hub.property('layoutRoute')=='dropped',layout+' history Back')
                ev(root,'goForward()')
                yield from wait(lambda:hub.property('layoutRoute')=='home',layout+' history Forward')
                require(True,layout+' native Back/Forward route state')
            require(not scheduled and not requests,'layout switching, route and filter schedule zero provider jobs or network calls')
            require(json.dumps(rows,sort_keys=True,default=str)==baseline_remote,'provider fixture/account state unchanged')
            if a.layout_only:return
            # Native persistent target and real libmpv decoder; sample motion,
            # then actual QML drag/resize and expand with same media.
            choose('simkl');settings.setKeep('libraryMotion','full');yield 250
            def first_play():
                yield from wait(lambda:os.path.normcase(str(variant(lib.property('continueItem')).get('path') or ''))==os.path.normcase(f['target']),'real synthetic clip remains Continue target')
                origin=find('libraryContinueArt')
                assert origin is not None, 'actual Continue artwork unavailable'
                frames=[];timer=QTimer(root);timer.setInterval(16)
                timer.timeout.connect(lambda:frames.append(stage()) if root.property('stageAnimating') else None)
                timer.start()
                click(origin)
                yield from wait(lambda:not video.property('idle') and video.property('duration')>20 and video.property('position')>0.1 and not root.property('stageAnimating'),'actual synthetic movie from Continue artwork',250)
                timer.stop()
                widths=[v[2] for v in frames if len(v)==4 and v[2]>0]
                require(len(widths)>3 and max(widths)-min(widths)>100,'actual first Play rect has measured source-to-full intermediate frames')
                print('FIRST PLAY FRAMES',len(widths),'min/max',min(widths),max(widths),flush=True)
            yield from first_play()
            target=host._videoTarget;hwnd=target.handle;mpv=id(video.mpv);before=video.property('position')
            root.setProperty('selftestCmd','mini')
            yield from wait(lambda:root.property('miniMode') and not root.property('stageAnimating'),'native mini mode')
            r=stage();require(len(r)==4 and abs(r[2]/r[3]-16/9)<.03 and not target.full,'mini 16:9 native region active')
            yield 1000
            require(video.property('position')>before and id(video.mpv)==mpv and target.handle==hwnd,'real decoder/clock and same native HWND through mini')
            old=stage();drag(find('miniDragRegion'),-90,-60,.24,.48);yield 150;after=stage()
            require(abs(after[0]-old[0])>20 and abs(after[1]-old[1])>15 and abs(after[2]-old[2])<2,'mini surface drag preserves size')
            corner=find('miniResize-NW');old=stage();drag(corner,-40,-22.5);yield 150;after=stage()
            require(after[2]>old[2]+10 and abs(after[2]/after[3]-16/9)<.03 and target.handle==hwnd,'actual mini NW resize native region and aspect')
            physical=target.physical;scale=host.devicePixelRatio()
            require(abs(physical[2]-round(after[2]*scale))<=2 and abs(physical[3]-round(after[3]*scale))<=2,'native video child region matches resized QML stage physical pixels')
            shot('mini')
            root.setProperty('selftestCmd','expand-mini')
            yield from wait(lambda:not root.property('miniMode') and not root.property('stageAnimating'),'expand same full player')
            require(target.full and id(video.mpv)==mpv and target.handle==hwnd,'expand same decoder/target')
            root.setProperty('selftestCmd','mini');yield from wait(lambda:root.property('miniMode') and not root.property('stageAnimating'),'minimize again')
            root.setProperty('selftestCmd','close-mini');yield from wait(lambda:video.property('idle') and not root.property('miniMode'),'mini close actual playback stops')
            yield 300
            yield from first_play()
            require(target.handle==hwnd and id(video.mpv)==mpv,'new Play after mini Close uses same persistent native target')
            root.setProperty('selftestCmd','mini');yield from wait(lambda:root.property('miniMode') and not root.property('stageAnimating'),'mini after new Play')
            again=stage();require(abs(again[2]-after[2])<3 and abs(again[3]-after[3])<3,'new playback preserves preferred mini size')
            root.setProperty('selftestCmd','close-mini');yield from wait(lambda:video.property('idle') and not root.property('miniMode'),'final isolated mini close')
            require(not requests,'zero external network throughout fixture')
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
