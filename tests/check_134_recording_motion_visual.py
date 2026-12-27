# -*- coding: utf-8 -*-
"""Actual recording-sequence shared motion on an unswitched Win32 desktop.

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
    demo=read_demo(preview)
    # Recording's Futurama is an episodic TV title, not the preview's
    # illustrative Anime filter label.
    for item in demo['items']:
        if item['id']=='futurama':item['kind']='TV Shows'
    profile=root/'profile';profile.mkdir();media=root/'media';media.mkdir()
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
                if ident=='harry':total,count,notaired=8,0,6;watched=[];nextcode='S01E01'
                if ident in ('severance','futurama') and se>1:
                    watched=[[1,n] for n in range(1,4)]+watched;total+=3;count+=3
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
                    if ident in ('severance','futurama') and se>1:
                        eps=[dict(type='episode',season=1,episode=n,title='Earlier fixture %d'%n,aired=True,date=past) for n in range(1,4)]+eps[:max(0,len(eps)-3)]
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
            # Real recording: a show with a confirmed ordinary file match
            # instead of manually assigned providerIdentity. The clicked
            # remote poster and local folder art are different URIs.
            direct_ids={'severance','futurama'}
            for ident,local in f['local'].items():
                sid=ids[ident]
                if sid in remote_ids and ident not in direct_ids:
                    it=by_id[ident];k={'TV Shows':'tv','Anime':'anime','Movies':'movies'}[it['kind']]
                    lib.setProviderIdentity(local,k,sid,it['title'],it['year'])
            for ident in direct_ids:
                local=f['local'][ident];it=by_id[ident];sid=ids[ident]
                sk._matches[local]={'_goodmpv_match':'file','kind':'show','show':{'title':it['title'],'type':'show','year':it['year'],'ids':{'simkl':sid}}}
            # Dense visible lower Plan shelf and overlapping MyList/Airing
            # and Plan occurrences for the SAME remote title.
            art_ids=list(f['art'])
            for i in range(20):
                sid=240000+i;ident=art_ids[i%len(art_ids)];title='Fixture planned %02d'%i
                row=dict(ids={'simkl':sid},kind='shows',title=title,year=2030,status='plantowatch',total=8,count=0,notAired=8,watched=[],next='',lastAt='',last='',added=added,poster=ident,rating=0)
                rows.append(row)
                si._mem[sid]=dict(at=time.time(),kind='tv',show=dict(title=title,type='show',ids={'simkl':sid},year=2030,poster=ident,fanart=ident,status='upcoming',ratings={},overview='Synthetic description.'),eps=[dict(type='episode',season=1,episode=1,title='Episode 1',aired=False,date=future)])
            sk.remote=list(rows);sk.changed.emit()
            cal=[]
            for row in rows:
                if row.get('kind')=='movies' or row.get('status') not in ('watching','plantowatch'):continue
                sid=row['ids']['simkl']
                if sid>=240012:continue
                cal.append(dict(ids={'simkl_id':sid},title=row['title'],poster=row['poster'],date=future,episode={'season':1,'episode':3 if sid==ids['harry'] else 1}))
            si._calSk=cal;si._joinCal();si._bump()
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
            rows,ids=inject();host.resize(1440,900);yield 1700
            choose('simkl');settings.setKeep('libraryMotion','full');yield 300
            nav=find('libraryNavigationMotion');assert nav
            out=Path(a.shots) if a.shots else p/'visual';out.mkdir(parents=True,exist_ok=True)
            def shot(name):
                im=root.grabWindow();assert not im.isNull() and im.save(str(out/(name+'.png')))
            def box(item):
                a=item.mapToScene(QPointF(0,0));b=item.mapToScene(QPointF(item.width(),item.height()))
                return (float(a.x()),float(a.y()),float(b.x()-a.x()),float(b.y()-a.y()))
            def close_box(a,b,margin=8):return a and b and max(abs(x-y) for x,y in zip(a,b))<=margin
            def effective(item):
                q=1.;cur=item
                while cur:q*=cur.opacity();cur=cur.parentItem()
                return q
            def portion(item):
                x,y,w,h=box(item)
                if w<=0 or h<=0:return 0
                left=max(0,x);top=max(56,y);right=min(root.width(),x+w);bottom=min(root.height(),y+h)
                cur=item.parentItem()
                while cur:
                    if cur.property('clip') is True:
                        a,b,c,d=box(cur);left=max(left,a);top=max(top,b);right=min(right,a+c);bottom=min(bottom,b+d)
                    cur=cur.parentItem()
                return max(0,right-left)*max(0,bottom-top)/(w*h)
            def card_at(shelf,ident):
                holder=find(shelf)
                if not holder:return None
                for item in walk(holder):
                    if item.objectName()!='libraryShelfArt' or not item.isVisible():continue
                    card=variant(item.parentItem().property('card'))
                    if isinstance(card,dict) and int(card.get('sid') or 0)==ids[ident] and portion(item)>.72:return item
                return None
            def ghost_state():
                g=find('librarySharedPosterGhost',visible=False)
                return g, bool(g and g.isVisible()), (box(g) if g else None), (effective(g) if g else 0)
            def actual_nav_rect(key):
                r=nav.property(key)
                return (float(r.x()),float(r.y()),float(r.width()),float(r.height())) if r is not None else None
            def wait_bridge(label):
                yield from wait(lambda:bool(nav.property('moving')),label,n=100)
                g,vis,rect,alpha=ghost_state()
                require(vis and alpha>.95,label+' opaque visible source artwork')
            def first_safe(label,origin_rect):
                g,vis,rect,alpha=ghost_state()
                page=find('libraryShowPage',visible=False); dest=find('libraryShowArt',visible=False)
                # The recording's flash was one fully bright final poster
                # before the ghost rewound to the clicked source. If the
                # destination is shown now, it must already be bridged or
                # intentionally gated, not the settled poster.
                if page and page.isVisible() and dest and dest.isVisible():
                    bright=effective(dest)>.9
                    require(not bright,label+' earliest destination is not a settled-poster flash')
                else:require(True,label+' earliest outgoing page preserved during preparation')
            def all_visible_cards():
                home=find('libraryHomePage',visible=False)
                if not home or not home.isVisible():return []
                return [it for it in walk(home) if it.objectName() in ('libraryShelfCard','libraryPosterCard','libraryGlobalSearchCard','libraryOnHoldCard','libraryDroppedCard','libraryContinueCard') and it.isVisible() and portion(it)>.12]
            def reveal_checks(label,phase):
                controls=['libraryShowTitle','libraryRatingsFlow','libraryShowActions','libraryMotionEyebrow','libraryNextCard','librarySeasonTabs','libraryMotionSeasonTabs','libraryMotionEpisodeDivider','libraryMotionSeasonHeading']
                seen={}
                for n in controls:
                    item=find(n)
                    if item is not None and item.height()>1 and portion(item)>.12:seen[n]=round(effective(item),3)
                print('DETAIL LAYERS',label,phase,seen,flush=True)
                if phase=='first' and scenario!='dense':
                    for n,v in seen.items():require(v<.7,label+' no bright '+n+' before its reveal')
            def go(label,shelf,ident,dense=False):
                origin=card_at(shelf,ident)
                if origin is None:
                    # A dense My List can place the requested poster beyond
                    # the viewport. Use the real shelf arrow/animation to
                    # reveal it rather than inject the destination.
                    for right in (True,True,False,False):
                        holder=find(shelf)
                        arrows=named('libraryMotionShelfArrow',holder) if holder else []
                        arrow=next((it for it in arrows if (it.x()>1)==right),None)
                        if arrow is None:continue
                        at=arrow.mapToScene(QPointF(arrow.width()-22 if right else 22,arrow.height()/2)).toPoint()
                        QTest.mouseClick(root,Qt.LeftButton,Qt.NoModifier,at)
                        yield 460
                        origin=card_at(shelf,ident)
                        if origin is not None:break
                require(origin is not None,label+' exact visible origin in '+shelf)
                origin_rect=box(origin);print('ORIGIN',label,origin_rect,flush=True)
                click(origin);first_safe(label,origin_rect);shot(label+'-first-forward')
                yield from wait(lambda:hub.property('page')=='show',label+' detail route')
                yield from wait_bridge(label+' forward')
                fr=actual_nav_rect('fromRect');print('FORWARD SOURCE',label,fr,origin_rect,flush=True);require(close_box(fr,origin_rect,10),label+' geometry begins in exact clicked shelf')
                reveal_checks(label,'first')
                yield 170;shot(label+'-forward-mid');reveal_checks(label,'mid')
                yield from wait(lambda:not nav.property('active'),label+' forward settled',n=150)
                back=find('libraryBackTitle');assert back
                prior_info=bool(hub.property('siOk'))
                click(back);shot(label+'-first-back')
                if 'GoodMPV-133' not in str(source) and bool(ev(hub,'pendingHomeMotion!==null')):
                    outgoing=find('libraryShowPage',visible=False)
                    incoming=find('libraryHomePage',visible=False)
                    require(outgoing is not None and outgoing.isVisible() and incoming is not None and effective(incoming)<.05,
                            label+' pending Back paints outgoing detail only, not bright Home underneath')
                    if prior_info:require(bool(hub.property('siOk')),label+' pending Back retains outgoing detail data')
                yield from wait(lambda:hub.property('page')=='home',label+' back route')
                yield from wait(lambda:bool(nav.property('moving')),label+' reverse bridge',n=120)
                g,vis,rr,alpha=ghost_state();require(vis and alpha>.95,label+' reverse real opaque poster')
                target=card_at(shelf,ident);require(target is not None,label+' exact same shelf target exists')
                measured=actual_nav_rect('toRect');target_rect=box(target)
                print('REVERSE TARGET',label,'measured',measured,'live',target_rect,'original',origin_rect,flush=True)
                if dense:
                    cards=all_visible_cards();print('VISIBLE CLASSIC CARDS',len(cards),flush=True)
                    require(len(cards)>24,label+' dense visible viewport exercises lower rows')
                    bright=[(it.objectName(),round(effective(it),3),box(it)) for it in cards if it!=target.parentItem() and effective(it)>.75]
                    print('EARLY BRIGHT',len(bright),bright[:5],flush=True)
                    require(not bright,label+' no fully bright overflow shelf before other rows')
                require(close_box(measured,target_rect,8),label+' reverse aims at current live exact card')
                yield 180;shot(label+'-back-mid')
                yield from wait(lambda:not nav.property('active'),label+' reverse settled',n=150)
                final=card_at(shelf,ident);require(final is not None and close_box(measured,box(final),8),label+' reverse finishes at same actual card after polish')
                shot(label+'-settled')
            def cold_clone():
                origin=card_at('libraryMyListShelf','harry');assert origin
                g=find('librarySharedPosterGhost',visible=False);assert g
                image=next((i for i in walk(g) if i is not g and i.metaObject().indexOfProperty('cache')>=0 and i.metaObject().indexOfProperty('source')>=0),None)
                require(image is not None,'test can force a cold cloned poster decode')
                # Test-only variation: source remains the actual Ready card,
                # but the transient clone must decode without the QML cache.
                initial_cache=image.property('cache');image.setProperty('cache',False)
                origin_rect=box(origin);click(origin);first_safe('cold-clone',origin_rect);shot('cold-first')
                began=time.perf_counter();prepared=False;saw_bridge=False;bright_before_bridge=False;bad=False
                while time.perf_counter()-began<2:
                    g,vis,rr,alpha=ghost_state()
                    prepared=prepared or (bool(nav.property('prepared')) and not bool(nav.property('preparedReady')))
                    destination=find('libraryShowArt',visible=False);page=find('libraryShowPage',visible=False)
                    if destination and page and page.isVisible() and destination.isVisible() and effective(destination)>.9 and not vis:
                        bright_before_bridge=True
                    if vis:
                        if bright_before_bridge:bad=True
                        if not saw_bridge:require(close_box(actual_nav_rect('fromRect'),origin_rect,10),'cold clone bridge starts at actual source')
                        saw_bridge=True
                    if hub.property('page')=='show' and not nav.property('active') and time.perf_counter()-began>.85:break
                    yield 8
                image.setProperty('cache',initial_cache)
                require(not bad,'cold clone never starts a delayed rewind after bright destination')
                require(hub.property('page')=='show','bounded cold preparation reaches detail')
                print('COLD CLONE prepared-wait',prepared,'opaque-bridge',saw_bridge,flush=True)
                yield from wait(lambda:not nav.property('active'),'cold settled',n=120)
                click(find('libraryBackTitle'))
                yield from wait(lambda:hub.property('page')=='home','cold back')
                yield from wait(lambda:not nav.property('active') and ('GoodMPV-133' in str(source) or bool(ev(hub,'pendingHomeMotion===null && pendingDetailReveal===null'))),'cold back settled',n=150)
                yield 120
            # Repeating a title from distinct shelves is important: a duplicate
            # poster must not choose another shelf's earlier transient geometry.
            scenario=os.environ.get('GOODMPV_RECORDING_CASE','all')
            require(card_at('libraryMyListShelf','harry') is not None,'Harry exact My List poster')
            require(card_at('libraryAiringShelf','harry') is not None,'Harry duplicate Airing shelf poster')
            if scenario=='all':yield from cold_clone()
            if scenario in ('all','harry'):
                yield from go('harry-mylist','libraryMyListShelf','harry',False)
            if scenario in ('all','local'):
                actual=si.localFor(ids['severance'],'Severance');require(bool(actual),'automatic file match resolves local show')
                detail=lib.detail(actual);require(not detail.get('providerIdentity'),'no manual provider selection in auto-match fixture')
                yield from go('local-mylist','libraryMyListShelf','severance',False)
                yield from go('local-mylist-repeat','libraryMyListShelf','severance',False)
            if scenario=='dense':
                host.resize(1920,1080);yield 550
                yield from go('max-harry-dense','libraryMyListShelf','harry',True)
            if scenario in ('all','max'):
                host.resize(1920,1080);yield 550
                yield from go('max-local','libraryMyListShelf','severance',True)
                yield from go('max-futurama','libraryMyListShelf','futurama',True)
            if scenario in ('all','mini'):
                origin=find('libraryContinueArt');require(origin is not None,'synthetic Continue card')
                click(origin)
                yield from wait(lambda:not video.property('idle') and not root.property('stageAnimating'),'real synthetic Continue play',n=160)
                root.setProperty('selftestCmd','mini');yield from wait(lambda:root.property('miniMode') and not root.property('stageAnimating'),'mini settled')
                media=str(video.property('loadedPath') or video.property('path'))
                pos=float(video.property('position') or 0)
                yield from go('mini-active-harry','libraryMyListShelf','harry',False)
                require(root.property('miniMode') and str(video.property('loadedPath') or video.property('path'))==media and float(video.property('position') or 0)>=pos,'mini keeps exact playing media/progress through detail+back')
                root.setProperty('selftestCmd','close-mini');yield from wait(lambda:video.property('idle'),'close synthetic mini')
            require(not requests,'zero external requests throughout recording-sequence fixture')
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
