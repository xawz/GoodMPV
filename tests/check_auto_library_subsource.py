"""Automatic Library/account refresh + exact interactive SubSource badges.

Actual GoodMPV source, isolated synthetic profile and silent playback. Real
Windows temporary-folder events, Qt timers advanced with a fake clock, exact
provider parsers with mocked response payloads and intercepted OS opener. No
real provider access, subtitle downloads, user data or external page opens.
"""
import argparse
from collections import Counter
import datetime as dt
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import wave
from types import SimpleNamespace

from check_ar_status_integration import walk, variant, ancestors


TITLE = "Synthetic Series"
SID = 101
SS_URL = "https://subsource.net/subtitles/synthetic-series/season-1"


class Clock:
    def __init__(self):
        self.wall = 1_780_000_000.
        self.mono = 10_000.

    def advance(self, secs):
        self.wall += secs
        self.mono += secs

    def module(self):
        return SimpleNamespace(monotonic=lambda:self.mono, time=lambda:self.wall,
                               strftime=time.strftime, localtime=time.localtime)


def fixture(path, seconds=1):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path),"wb") as audio:
        audio.setparams((1,2,8000,0,"NONE","not compressed"))
        audio.writeframes(b"\0\0"*8000*seconds)


def run(args, base):
    from PySide6.QtCore import QPointF, QTimer, Qt
    from PySide6.QtGui import QDesktopServices, QGuiApplication
    from PySide6.QtQml import QQmlExpression, qmlContext
    from PySide6.QtTest import QTest

    media=base/"media"
    paths_by_ep={ep:media/TITLE/f"Synthetic.Series.S01E{ep:02d}.mkv" for ep in range(1,5)}
    fixture(paths_by_ep[1])
    fixture(paths_by_ep[2])       # deliberately missing from cached library
    startup=base/"synthetic-startup.wav"
    fixture(startup,120)
    os.environ.update(GOODMPV_HOME=str(base),GOODMPV_SELFTEST=str(base),GOODMPV_NOFOCUS="1",
                      GOODMPV_ONEWINDOW="1" if args.one_window else "0",GOODMPV_TESTSCREEN=args.screen)
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from goodmpv import paths, library, simkl, mal, showinfo, autosync, subavailability, subtitle_status_online, console
    from goodmpv.subavailability_cache import AvailabilityCache
    from goodmpv.version import VERSION
    if args.lib_dir:
        paths.LIB=str(Path(args.lib_dir).resolve())
    (base/"settings.json").write_text(json.dumps(dict(
        libPath=str(media),autoScan=True,autoUpdate=False,firstRun=False,seenVersion=VERSION,
        posters=False, ssKey="synthetic-ss-key",ssAuto=False,ssSave=False,ssSync="Off",subLang="Off",
        skAuto=False,skLib=False,skClient="synthetic-client",simklToken="synthetic-sk",simklUser="Synthetic",
        malOn=True,malToken="synthetic-mal",malUser="Synthetic",malExpires=2_000_000_000,
        vol=0,remVol=False,libZoom="100%",hideDelay="Never"
    )),encoding="utf-8")
    parsed=[library.parse(str(paths_by_ep[1]),str(media))]
    (base/"library.json").write_text(json.dumps(dict(root=str(media),items=parsed,art={})),encoding="utf-8")
    library.Library._startThumbs=lambda self:None
    # Block ancillary account metadata/calendar network; cached synthetic full
    # show detail will be installed before the real account timer runs.
    showinfo.ShowInfo._bg=lambda *a,**kw:None

    clock=Clock()
    autosync.time=clock.module()
    subavailability.time=clock.module()
    subavailability.AvailabilityCache=lambda p:AvailabilityCache(p,clock=lambda:clock.wall)
    subavailability._PROVIDER_GAP=0

    lock=threading.Lock()
    account_calls=Counter()
    ss_calls=Counter()
    probes=Counter()
    scans=[]
    invalid=[]
    logs=[]
    opened=[]
    online_episodes={2,3}
    embedded={3}
    fail_subtitles=False
    long_manual=threading.Event()
    manual_entered=threading.Event()
    manual_release=threading.Event()

    def fake_scan(self,*a,**kw):
        scans.append(clock.mono)
        return real_scan(self,*a,**kw)
    real_scan=library.Library.scan
    library.Library.scan=fake_scan

    import urllib.request
    def no_network(*a,**kw):
        invalid.append("real network attempted")
        raise AssertionError("unexpected real network")
    urllib.request.urlopen=no_network
    console._real_urlopen=no_network
    QDesktopServices.openUrl=staticmethod(lambda url:opened.append(url.toString()) or True)
    subavailability._log=lambda channel,msg,*a,**kw:logs.append((channel,msg))

    def sk_request(method,path,cid,token="",body=None,params=None,**kw):
        # /search/file is a read-only metadata lookup for our synthetic startup
        # media (despite POST HTTP syntax), not an account-history mutation.
        if method=="POST" and path=="/search/file" and cid=="synthetic-client" and token=="synthetic-sk" and (body or {}).get("file") in {startup.name, *(p.name for p in paths_by_ep.values())}:
            account_calls["sk:synthetic-identify"]+=1
            return {}
        if method!="GET" or cid!="synthetic-client" or token!="synthetic-sk":
            invalid.append(("account mutation or wrong credentials",method,path))
            raise AssertionError("fake read-only account")
        with lock:account_calls["sk:"+path]+=1
        if path=="/sync/activities":
            return {"shows":{"last_watched":"fixture-unchanged"}}
        if path=="/sync/all-items/shows":
            return {"shows":[
                {"show":{"title":TITLE,"year":2020,"ids":{"simkl":SID},"poster":""},
                 "status":"watching","watched_episodes_count":2,"total_episodes_count":4,"not_aired_episodes_count":0,
                 "next_to_watch":"S01E02","last_watched":"S01E04",
                 "last_watched_at":dt.datetime.now(dt.timezone.utc).isoformat(),
                 "seasons":[{"number":1,"episodes":[{"number":1},{"number":4}]}]}
            ]}
        if path in ("/sync/all-items/anime","/sync/all-items/movies"):
            return {}
        if path in ("/search/movie","/search/tv","/search/anime") and "synthetic" in str((params or {}).get("q","")).lower():
            # Filename matcher may try an exact title fallback for our small
            # synthetic startup clip; the fixture has no account match for it.
            account_calls["sk:synthetic-title-identify"]+=1
            return []
        invalid.append(("unrequested Simkl",path))
        raise AssertionError(path)

    def mal_call(self,method,url,*a,**kw):
        if method!="GET" or not str(url).startswith("/users/@me/animelist?"):
            invalid.append(("unrequested MAL",method,url))
            raise AssertionError(url)
        with lock:account_calls["mal:list"]+=1
        return {"data":[]}

    simkl._request=sk_request
    mal.Mal._call=mal_call

    def probe(path,**kw):
        ep=next((i for i,p in paths_by_ep.items() if os.path.normcase(str(p))==os.path.normcase(path)),None)
        if not ep:
            invalid.append("bad local probe")
            return "unknown"
        with lock:
            probes[ep]+=1
            return "yes" if ep in embedded else "no"

    def ss_request(path,key,params):
        if key!="synthetic-ss-key":
            invalid.append("wrong SS key")
            raise AssertionError(key)
        if path=="/movies/search":
            assert params.get("q")==TITLE and params.get("season")==1,params
            return {"success":True,"data":[{"movieId":201,"title":TITLE,"type":"tvseries",
                      "releaseYear":2020,"season":1,"linkName":"synthetic-series"}]}
        if path=="/subtitles":
            assert str(params.get("movieId"))=="201" and params.get("language")=="arabic"
            if fail_subtitles:
                raise urllib.error.HTTPError("https://example.invalid/mock",503,"Mock outage",{},None)
            with lock:
                eps=sorted(online_episodes)
            return {"success":True,"data":[
                {"subtitleId":100+i,"movieId":201,"language":"arabic","foreignParts":False,
                 "releaseInfo":[f"Synthetic.Series.S01E{i:02d}.WEB-DL"]} for i in eps],
                "pagination":{"page":1,"limit":100,"total":len(eps),"pages":1},
                "filters":{"movieId":201,"language":"arabic"}}
        invalid.append(("unrequested SS",path))
        raise AssertionError(path)

    real_check=subavailability.check_arabic
    def checked(key,info,release,**kw):
        ep=int(info["episode"])
        with lock:ss_calls[ep]+=1
        if ep==2 and long_manual.is_set():
            manual_entered.set()
            if not manual_release.wait(10):
                raise AssertionError("mock manual job not released")
        return real_check(key,info,release,**kw)
    subavailability.check_arabic=checked
    subavailability.probe_embedded=probe
    subtitle_status_online._request=ss_request
    # Correct linkName makes exact public URL known without a second network lookup.
    subtitle_status_online._public_title_detail=lambda *a,**kw:(_ for _ in ()).throw(AssertionError("unexpected public lookup"))

    sys.argv=["main.py",str(startup)]
    import main
    passed,failures=[],[]

    def require(condition,label):
        assert condition,label
        passed.append(label)
        print("PASS:",label,flush=True)

    def selftest(engine,_):
        root=engine.rootObjects()[0]
        host=main.player.HOST
        ctx=engine.rootContext()
        hub=next(i for i in walk(root.contentItem()) if i.objectName()=="libraryHub")
        svc=ctx.contextProperty("library")
        ar=ctx.contextProperty("arStatus")
        sk=ctx.contextProperty("simkl")
        ma=ctx.contextProperty("mal")
        si=ctx.contextProperty("showInfo")
        player=root.findChild(main.MpvItem)
        settings=ctx.contextProperty("settings")
        sched=QGuiApplication.instance()._autoSync
        sched._wasOffline=False       # all requests are mock, test a connected network
        svc._stillsBusy=True
        si._mem[SID]=dict(at=time.time(),kind="tv",
            show=dict(title=TITLE,year=2020,ids={"simkl":SID},status="airing",runtime=24,poster=""),
            eps=[dict(type="episode",season=1,episode=n,title=f"Episode {n}",aired=True,date="2026-01-01T00:00:00Z") for n in range(1,5)])

        def named(parent,name):
            return [i for i in walk(parent) if i.objectName()==name] if parent is not None else []

        def find(name,parent=None):
            return next(iter(named(hub if parent is None else parent,name)),None)

        def expr(item,text):
            e=QQmlExpression(qmlContext(item),item,text)
            v=e.evaluate()
            assert not e.hasError(),e.error().toString()
            return variant(v[0] if isinstance(v,tuple) else v)

        def wait(predicate,label,limit=100):
            for _ in range(limit):
                if predicate():return
                yield 100
            raise AssertionError(f"timeout: {label}: accounts={account_calls}, scans={scans}, SS={ss_calls}, probes={probes}, invalid={invalid}")

        def click(item,button=Qt.LeftButton):
            assert item is not None and item.isVisible()
            point=item.mapToScene(QPointF(item.width()/2,item.height()/2)).toPoint()
            QTest.mouseClick(root,button,Qt.NoModifier,point)

        def badge(ep,parent=None):
            for b in named(hub if parent is None else parent,"libraryArBadge"):
                q=variant(b.property("query"))
                if b.isVisible() and isinstance(q,dict) and int(q.get("episode",0))==ep:
                    return b
            return None

        def state(ep,parent=None):
            b=badge(ep,parent)
            return b.property("badgeState") if b else None

        def home_card():
            shelf=find("libraryMyListShelf")
            return next((c for c in named(shelf,"libraryShelfCard") if variant(c.property("card")).get("title")==TITLE),None)

        def local_paths():
            return {os.path.normcase(str(p)) for p in svc._byPath}

        def has(ep):
            return os.path.normcase(str(paths_by_ep[ep])) in local_paths()

        def account_tick():
            sched._accountTick()

        def open_detail():
            c=home_card()
            assert c is not None
            pt=c.mapToScene(QPointF(c.width()/2,c.height()/3)).toPoint()
            QTest.mouseClick(root,Qt.LeftButton,Qt.NoModifier,pt)
            if hub.property("page")=="home":
                area=next(i for i in c.childItems() if "MouseArea" in i.metaObject().className())
                expr(area,"clicked(null)")
            assert hub.property("page")=="show" and hub.property("myListDetail")

        def checks():
            yield from wait(lambda:player and not player.property("idle") and not hub.isVisible()
                            and account_calls["sk:/sync/activities"]==1 and account_calls["mal:list"]==1
                            and not sk._pulling and not ma._pulling,"launch account reads while Library hidden")
            require(host.oneWindow==args.one_window and not hub.isVisible(),
                    "actual app starts in playback, Library hidden; both connected mock providers refresh on launch")
            yield from wait(lambda:has(1) and has(2) and not svc.scanning,"launch local scan refreshes stale cache")
            require(account_calls["sk:/sync/all-items/shows"]==1 and len(scans)>=1,
                    "launch scan refreshes cached local paths, full Simkl read only once")

            if args.search_badge_only:
                # Combined-search passive outside-click handler must neither
                # consume a badge action nor route it to the containing card.
                root.setProperty("selftestCmd","library")
                yield from wait(lambda:hub.isVisible() and player.property("idle"),"open synthetic Library")
                shelf=find("libraryMyListShelf")
                yield from wait(lambda:shelf is not None and state(2,shelf)=="available","Home exact next E02")
                field=find("librarySearchField")
                toggle=find("librarySearchToggle")
                click(toggle)
                yield from wait(lambda:hub.property("searchOpen") and field.property("activeFocus"),"open/focus blank search")
                yield 220
                b=badge(2,shelf)
                initial=Counter(ss_calls)
                before_probe=probes[2]
                clock.advance(1)
                with lock:online_episodes.discard(2)
                long_manual.set()
                click(b)
                yield from wait(manual_entered.is_set,"actual focused search clicks through to LMB badge")
                yield 180  # passive focus handoff is deliberately deferred until click finishes
                require(not field.property("activeFocus") and hub.property("searchOpen") and hub.property("page")=="home",
                        f"empty search loses focus without swallowing exact badge LMB or opening parent card; focus={field.property('activeFocus')} open={hub.property('searchOpen')} page={hub.property('page')}")
                manual_release.set();long_manual.clear()
                yield from wait(lambda:not ar._pending and state(2,shelf)=="missing","exact refreshed E02")
                require(ss_calls[2]==initial[2]+1 and probes[2]==before_probe+1 and not ss_calls[1] and not ss_calls[4],
                        "actual clicked badge still checks only exact E02")
                click(field)
                yield from wait(lambda:field.property("activeFocus"),"focus blank field again")
                b=badge(2,shelf)
                click(b,Qt.MiddleButton)
                yield from wait(lambda:opened==[SS_URL],"actual focused search clicks through to MMB badge")
                yield 150
                require(hub.property("page")=="home" and hub.property("searchOpen") and not field.property("activeFocus") and not invalid,
                        "middle click releases search focus and opens exact SubSource page only, no parent route/real network")
                return

            # Nearby schedule nudges and ticks cannot cause a second HTTP request.
            for _ in range(6):
                sched._nudge(delay=0)
                account_tick()
            yield 100
            require(account_calls["sk:/sync/activities"]==1 and account_calls["mal:list"]==1,
                    "repeated account nudge/tick coalesced below the provider read budget")
            clock.advance(15*60)
            for _ in range(4):account_tick()
            yield from wait(lambda:account_calls["sk:/sync/activities"]==2 and account_calls["mal:list"]==2
                            and not sk._pulling and not ma._pulling,"periodic account reads")
            for _ in range(4):account_tick()
            yield 100
            require(not hub.isVisible() and account_calls["sk:/sync/activities"]==2 and account_calls["mal:list"]==2
                    and account_calls["sk:/sync/all-items/shows"]==1,
                    "periodic hidden-Library reads once per provider; unchanged Simkl avoids whole-list download")

            yield from wait(lambda:sched._w is not None and sched._w.is_alive(),"real temporary folder watcher")
            count=len(scans)
            fixture(paths_by_ep[3]);fixture(paths_by_ep[4])
            yield from wait(lambda:sched._due is not None,"real create events arrive")
            require(not has(3) and not has(4),"folder changes queued while playback active")
            clock.advance(sched.SOON+1)
            sched._tick()
            require(len(scans)==count,"automatic local scans defer while active video plays")
            root.setProperty("selftestCmd","library")
            yield from wait(lambda:hub.isVisible() and player.property("idle"),"open Library")
            sched._tick()
            yield from wait(lambda:has(3) and has(4) and not svc.scanning,"debounced real local scan")
            require(len(scans)==count+1,"two create events coalesce into one automatic local scan")
            for _ in range(3):sched._tick()
            yield 150
            require(len(scans)==count+1,"no redundant follow-up scan for completed folder change")

            status=find("librarySyncStatus")
            icon=find("librarySyncStatusIcon",status)
            require(status is not None and status.isVisible() and status.property("statusState")=="ready"
                    and status.property("statusText") and icon is not None
                    and "refresh.svg" not in str(icon.property("source"))
                    and not any("MouseArea" in i.metaObject().className() and i.isEnabled() for i in walk(status)),
                    "Library status is passive: real ready state, no refresh glyph or click target")
            click(status)
            yield 200
            require(len(scans)==count+1,"clicking Library status doesn't trigger a manual scan")

            shelf=find("libraryMyListShelf")
            yield from wait(lambda:shelf is not None and state(2,shelf)=="available","exact Home next E02")
            initial=Counter(ss_calls)
            assert initial[2]>=1 and not initial[1] and not initial[4],initial
            b=badge(2,shelf)
            require(b is not None and find("librarySubSourceActionArea",b) is not None,
                    "exact home badge exposes dedicated action hit area")
            with lock:online_episodes.discard(2)
            before_probe=probes[2]
            # A later human action must be strictly later than the last
            # automatic request; otherwise identical fake monotonic timestamps
            # correctly coalesce it as a still-running earlier request.
            clock.advance(1)
            long_manual.set()
            click(b)
            yield from wait(manual_entered.is_set,"Home badge LMB manually checks prior confirmed positive")
            # The job remains pending, so rapid badge clicks must not queue more.
            for _ in range(4):click(b)
            require(hub.property("page")=="home", "badge LMB is consumed instead of navigating parent card")
            manual_release.set();long_manual.clear()
            yield from wait(lambda:not ar._pending and state(2,shelf)=="missing","manual refreshed negative result")
            require(ss_calls[2]==initial[2]+1 and probes[2]==before_probe+1
                    and ss_calls[1]==initial[1] and ss_calls[3]==initial[3] and ss_calls[4]==initial[4],
                    "LMB bypasses prior confirmed cache for exact E02 only, one probe and one Arabic listing")
            for _ in range(3):click(b)
            yield 250
            require(ss_calls[2]==initial[2]+1 and hub.property("page")=="home",
                    "manual cooldown prevents repeated same-episode provider requests")
            paused=player.property("paused")
            click(b,Qt.MiddleButton)
            yield from wait(lambda:opened==[SS_URL],"badge MMB opens canonical exact season page")
            require(hub.property("page")=="home" and player.property("paused")==paused,
                    "MMB opens only exact result, neither parent detail nor global playback action")
            open_detail()
            yield from wait(lambda:state(2)=="missing" and state(3)=="available","individual exact episode badges")
            require(badge(1) is None and badge(4) is None and not probes[1] and not probes[4]
                    and not ss_calls[1] and not ss_calls[4],
                    "watched local/remote rows retain no icons and no subtitle checks")

            # The local E03's embedded confirmation had skipped its online check.
            e3_before, p3_before=ss_calls[3],probes[3]
            with lock:embedded.discard(3)
            b3=badge(3)
            click(b3)
            yield from wait(lambda:ss_calls[3]==e3_before+1 and not ar._pending and state(3)=="available",
                            "detail manual E03 prior embedded positive")
            require(probes[3]==p3_before+1 and ss_calls[2]==initial[2]+1 and hub.property("page")=="show",
                    "detail LMB forces embedded and online stages for clicked prior positive only")
            clock.advance(3)
            b3=badge(3)
            click(b3,Qt.MiddleButton)
            yield from wait(lambda:opened==[SS_URL,SS_URL],"detail row middle opens exact verified page")
            require(hub.property("page")=="show" and player.property("idle"),
                    "actual detail badge MMB opens canonical exact show without row playback/navigation")
            clock.advance(61)
            nonlocal fail_subtitles
            fail_subtitles=True
            click(b3)
            yield from wait(lambda:ss_calls[3]==e3_before+2 and not ar._pending,"manual provider failure")
            require(state(3)=="available","transient manual provider error preserves prior verified availability")
            before=Counter(ss_calls)
            click(b3)
            yield 150
            clock.advance(61)
            click(b3)
            yield 250
            require(ss_calls==before,"manual repeat and provider-wide outage backoff prevent additional HTTP lookup")

            # Validate the global MMB guard does not steal a normal rebind
            # outside the actual badge hit rectangle. This is a synthetic
            # temporary binding only; real profile is never touched.
            b3=badge(3)
            row=next(p for p in ancestors(b3) if p.objectName()=="libraryEpisodeRow")
            p_badge=b3.mapToItem(hub,QPointF(b3.width()/2,b3.height()/2))
            outside_local=QPointF(row.width()/2, min(row.height()-3, row.height()/2))
            p_out=row.mapToItem(hub,outside_local)
            assert expr(hub,f"arBadgeAt(Qt.point({p_badge.x()},{p_badge.y()}))")
            assert not expr(hub,f"arBadgeAt(Qt.point({p_out.x()},{p_out.y()}))")
            play_keys=list(settings.get("kPlay"))
            back_keys=list(settings.get("kBack"))
            settings.set("kPlay",[k for k in play_keys if k!="MouseMiddle"])
            settings.set("kBack",[k for k in back_keys if k!="MouseMiddle"]+["MouseMiddle"])
            yield 100
            QTest.mouseClick(root,Qt.MiddleButton,Qt.NoModifier,row.mapToScene(outside_local).toPoint())
            yield from wait(lambda:hub.property("page")=="home","outside badge MMB invokes configured Back")
            settings.set("kPlay",play_keys);settings.set("kBack",back_keys)
            require(opened==[SS_URL,SS_URL],"MMB outside badge preserves configured global shortcut, no extra page open")
            messages=" ".join(msg for _,msg in logs)
            require("manual" in messages.lower() and ("error" in messages.lower() or "unavailable" in messages.lower())
                    and "synthetic-ss-key" not in messages and str(media) not in messages
                    and not invalid and not unexpected_network(),
                    ("safe console manual/verification events, no key/path leakage or unrequested real network; "
                     f"unexpected={invalid!r}, manual={'manual' in messages.lower()}, error={'error' in messages.lower()}, "
                     f"key_leaked={'synthetic-ss-key' in messages}, path_leaked={str(media) in messages}"))

        def unexpected_network():
            return bool(invalid)

        seq=checks()
        def step():
            try:QTimer.singleShot(max(0,next(seq)),step)
            except StopIteration:host.close()
            except Exception:
                manual_release.set()
                failures.append(traceback.format_exc())
                print(failures[-1],flush=True)
                host.close()
        QTimer.singleShot(1400,step)

    main._selftest=selftest
    rc=main.main()
    print(f"{len(passed)} automatic Library/SubSource GUI assertions passed",flush=True)
    return int(bool(rc or failures or not passed))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--screen",required=True)
    p.add_argument("--one-window",action="store_true")
    p.add_argument("--lib-dir")
    p.add_argument("--search-badge-only",action="store_true",help="run only search focus / exact badge click interaction")
    with tempfile.TemporaryDirectory(prefix="goodmpv-auto-library-ss-",ignore_cleanup_errors=True) as folder:
        sys.exit(run(p.parse_args(),Path(folder)))

