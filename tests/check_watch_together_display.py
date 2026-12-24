"""Focused actual Watch Together participant clock/title QML regression.

Actual main.py, libmpv and visual-only synthetic files, real menu/button and
its refresh timer. Inject only local synthetic Syncplay List/Set messages and
a deterministic monotonic clock; no actual server, user profile, browser,
protected media, or external requests.
"""
import argparse
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import time
import traceback
from types import SimpleNamespace

from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QWheelEvent
from PySide6.QtNetwork import QAbstractSocket
from PySide6.QtQml import QQmlExpression, qmlContext
from PySide6.QtTest import QTest

from check_pause_geometry import fixture
from check_playback_resize import native_resize
from check_ar_status_integration import walk, variant

ROOM="synthetic-display-room"
ME="Alpha"
BETA="Beta"
GAMMA="Gamma"
LOCAL="Fargo.S04E01.1080p.WEB-DL.x265-GRP.mkv"
PEER="Fargo.S04E01.720p.WEBRip.x264-OTHER.mkv"
MOVIE="Synthetic.Movie.2024.1080p.WEB-DL-GRP.mkv"


class Clock:
    def __init__(self):self.now=1000.0
    def advance(self,seconds):self.now+=seconds
    def module(self):return SimpleNamespace(monotonic=lambda:self.now,time=lambda:1_780_000_000+self.now)


def file(name,duration=60.0,size=12345,beacon=None):
    f={"name":name,"duration":float(duration),"size":size}
    if beacon is not None:f["goodmpv"]=beacon
    return f


def live(pos,speed=1.0,paused=True):return {"p":pos,"s":speed,"x":paused}


def run(args,base):
    sample=base/LOCAL;movie=base/MOVIE
    fixture(sample,640,360);movie.write_bytes(sample.read_bytes())
    os.environ.update(GOODMPV_HOME=str(base),GOODMPV_SELFTEST=str(base),GOODMPV_NOFOCUS="1",
                      GOODMPV_ONEWINDOW="1" if args.one_window else "0",GOODMPV_TESTSCREEN=args.screen)
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from goodmpv import paths,console,syncplay
    from goodmpv.version import VERSION
    assert paths._data is None or Path(paths._data)==base
    (base/"settings.json").write_text(json.dumps(dict(firstRun=False,seenVersion=VERSION,autoScan=False,autoUpdate=False,
        posters=False,ssAuto=False,ssSync="Off",ssSave=False,subLang="Off",vol=0,remVol=False,hideDelay="Never",
        startFull=False,spLeave=False,spReady=False,onTop="Never",winSize="Remember last size")),encoding="utf-8")
    if args.lib_dir:paths.LIB=str(Path(args.lib_dir).resolve())
    import urllib.request
    bad_network=[]
    def no_network(*a,**kw):bad_network.append(True);raise AssertionError("real network forbidden")
    urllib.request.urlopen=console._real_urlopen=no_network
    clock=Clock();syncplay.time=clock.module()
    sys.argv=["main.py",str(sample)]
    import main
    passed,failed=[],[]
    def require(cond,label):
        assert cond,label
        passed.append(label);print("PASS:",label,flush=True)

    def selftest(engine,_):
        root=engine.rootObjects()[0];host=main.player.HOST;p=root.findChild(main.MpvItem)
        sync=engine.rootContext().contextProperty("together")
        wires=[];sync._send=lambda m:wires.append(m)
        sync._watch.stop();sync._listTimer.stop();sync._rtt=0

        def named(parent,name):return [i for i in walk(parent) if i.objectName()==name]
        def item(name,parent=None):
            hits=named(root.contentItem() if parent is None else parent,name)
            return hits[0] if hits else None
        def menu():return item("watchTogetherMenu")
        def row(name):
            txt=name+" (you)" if name==ME else name
            return next((r for r in named(menu(),"watchTogetherUserRow") if r.isVisible() and any(
                i.metaObject().indexOfProperty("text")>=0 and i.property("text")==txt for i in walk(r))),None)
        def rclock(name):
            r=row(name)
            return variant(r.property("clock")) if r else {}
        def text(name,field):
            r=row(name)
            return r.property(field) if r else None
        def spread():return str(menu().property("spread"))
        def backend():return variant(sync.property("users"))
        def user(name):return next((u for u in backend() if u.get("name")==name),{})
        def wait(pred,label,n=70):
            for _ in range(n):
                if pred():return
                yield 80
            raise AssertionError(f"timeout {label}: users={backend()!r}, clocks={sync.clocks()!r}, menu={spread()!r}")
        def set_file(name,f):
            sync._msgSet({"user":{name:{"room":{"name":ROOM},"file":f}}})
        def members(mapping):
            sync._msgList({ROOM:{name:{"file":f,"isReady":ready,"features":{"goodmpv":3}} for name,(f,ready) in mapping.items()}})
        def self_file():return dict(sync._fileMsg)
        def exact_pos():return float(p.property("position") or 0.0)
        def unknown(name):return rclock(name).get("t") in ("-","–") and not bool(rclock(name).get("comparable"))
        def noncompar(name,t):return rclock(name).get("t")==t and rclock(name).get("comparable") is False and text(name,"detailText")=="Not compared"
        def visible_clock(name,t):return rclock(name).get("t")==t and item("watchTogetherUserClock",row(name)).property("text")==t
        def check_layout(name):
            r=row(name);assert r is not None
            title=item("watchTogetherUserTitle",r);detail=item("watchTogetherUserDetail",r);clk=item("watchTogetherUserClock",r)
            name_text=next(i for i in walk(r) if i.metaObject().indexOfProperty("text")>=0 and i.property("text")==name+(" (you)" if name==ME else ""))
            ready=next(i for i in walk(r) if i.metaObject().indexOfProperty("text")>=0 and i.property("text") in ("Ready","Not ready"))
            for x in (name_text,title,detail,clk):
                # PySide cannot convert QQuickText::TextFormat directly;
                # evaluate the actual QML enum without changing any property.
                e=QQmlExpression(qmlContext(x),x,"Number(textFormat)")
                fmt=e.evaluate();assert not e.hasError(),e.error().toString()
                fmt=fmt[0] if isinstance(fmt,tuple) else fmt
                assert int(fmt)==int(Qt.PlainText.value),(name,x.objectName(),fmt)
            tr=title.mapToItem(r,QPointF(0,0));cr=clk.mapToItem(r,QPointF(0,0));rr=ready.mapToItem(r,QPointF(0,0))
            assert tr.x()+title.width()<=cr.x()+1 and cr.x()+clk.width()<=rr.x()+1,(name,tr,cr,rr)
            assert clk.width()>0 and r.width()<=menu().width() and r.height()>0
            return ready.property("text")

        def checks():
            assert host.oneWindow==args.one_window
            yield from wait(lambda:p.syncReady() and float(p.property("duration"))>58,"actual visual fixture ready")
            p.setPaused(True);p.seekTo(10.0)
            yield from wait(lambda:p.syncPaused() and abs(exact_pos()-10)<.6 and p.syncReady(),"actual local player stationary")
            yield 200
            local_d=float(p.property("duration"))
            local_pos=exact_pos()
            sync._room,sync._me,sync._server,sync._state=ROOM,ME,"fixture.invalid","in"
            sync._sendFile()
            own=self_file();peer=file(PEER,local_d+.25)
            members({ME:(own,True),BETA:(peer,True)})
            set_file(BETA,dict(peer,goodmpv=live(12.3)))
            root.setProperty("selftestCmd","poke")
            yield 200
            btn=item("watchTogetherButton")
            assert btn is not None and btn.isVisible()
            pt=btn.mapToScene(QPointF(btn.width()/2,btn.height()/2)).toPoint()
            QTest.mouseMove(root,pt);QTest.qWait(50);QTest.mouseClick(root,Qt.LeftButton,Qt.NoModifier,pt)
            yield from wait(lambda:menu().isVisible() and row(ME) is not None and row(BETA) is not None,"actual playback Watch Together button opens menu")
            yield from wait(lambda:visible_clock(BETA,"0:12.3") and rclock(BETA).get("comparable") is True,"real menu receives same-episode different release clock")
            require(text(ME,"titleText")=="Fargo S04E01" and text(BETA,"titleText")=="Fargo S04E01"
                    and rclock(ME).get("t")==syncplay._exact(local_pos),"both peers show clean exact show/episode and absolute timer")
            require(user(BETA).get("file")==PEER and not user(BETA).get("same") and not sync._sameFile(own,peer)
                    and own["name"]==LOCAL and set(own)=={"name","duration","size"}
                    and any(m.get("Set",{}).get("file")==own for m in wires),
                    "raw filename and original sync identity unchanged; logical match is display-only")
            c=rclock(BETA)
            require(c.get("estimated") is True and c.get("comparable") is True and str(text(BETA,"detailText")).startswith("≈")
                    and "ahead" in str(text(BETA,"detailText")) and abs(float(c["s"])-(12.3-local_pos))<.03
                    and spread()==f"≈ {abs(c['s']):.1f} s apart","same episode near duration has approximate relative clock and comparable-only spread")
            require(check_layout(ME)=="Ready" and check_layout(BETA)=="Ready","clean title/time/detail roles are PlainText and do not overlap ready pill")

            # Exact original raw file still yields an ordinary, non-estimated
            # comparison, alongside the logical estimate; user-visible raw
            # identity logic remains separate from the presentation logic.
            set_file(GAMMA,dict(own,goodmpv=live(local_pos)))
            yield from wait(lambda:row(GAMMA) and rclock(GAMMA).get("comparable") is True,"exact file peer clock")
            require(rclock(GAMMA).get("estimated") is False and rclock(GAMMA).get("d")=="in step with you",
                    "exact raw file comparison remains precise, no estimate label")
            # A peer playing at non-unit speed updates absolute clock from
            # their own monotonic beacon, not the local player's position.
            set_file(BETA,dict(peer,goodmpv=live(12.3,1.25,False)));clock.advance(2)
            yield from wait(lambda:visible_clock(BETA,"0:14.8"),"running peer actual UI timer advances from own beacon")
            require(abs(exact_pos()-local_pos)<.1 and p.syncPaused() and rclock(BETA).get("estimated"),
                    "running peer timer advances at its own speed while local paused; no playback command")

            other=file("Fargo.S04E02.1080p.WEB-DL-GRP.mkv",local_d)
            set_file(GAMMA,dict(other,goodmpv=live(45.1)))
            yield from wait(lambda:noncompar(GAMMA,"0:45.1"),"different episode absolute clock only")
            require(text(GAMMA,"titleText")=="Fargo S04E02" and rclock(GAMMA).get("s")==0 and spread()==f"≈ {abs(rclock(BETA)['s']):.1f} s apart",
                    "different episode keeps its true time but can't affect relative spread")
            longer=file(PEER,local_d+5.0)
            set_file(BETA,dict(longer,goodmpv=live(51.6)))
            sync._msgSet({"ready":{"username":GAMMA,"isReady":False}})
            yield from wait(lambda:noncompar(BETA,"0:51.6") and spread()=="" and not user(GAMMA).get("ready"),"mismatched duration and readiness")
            yield 150
            assert check_layout(GAMMA)=="Not ready"
            require(not bool(text(BETA,"comparableClock")) and bool(text(BETA,"knownClock")),
                    "same title/episode but materially different cut duration is absolute-only; no spread")

            # Keep independent peer clocks on the menu even for anime/movie or
            # very long files; malicious-looking username is plain text.
            anime="[Group] Synthetic Anime - 05 [1080p].mkv"
            unusual="<b>UnknownPeer</b>"
            set_file(GAMMA,dict(file(anime,local_d),goodmpv=live(22.0)))
            set_file(unusual,dict(file("Synthetic.Movie.2023.1080p.WEB-DL-GRP.mkv",4000),goodmpv=live(3723.4)))
            yield from wait(lambda:noncompar(GAMMA,"0:22.0") and noncompar(unusual,"1:02:03.4"),"anime and movie own absolute clocks")
            require(text(GAMMA,"titleText")=="Synthetic Anime Episode 05" and text(unusual,"titleText")=="Synthetic Movie (2023)"
                    and check_layout(unusual)=="Ready" and spread()=="",
                    "anime absolute episode label and movie year clean; markup-like peer name remains PlainText, long time fits")
            native_resize(host,720,420,"right")
            yield 450
            m=menu();mp=m.mapToScene(QPointF(0,0));bottom=m.mapToScene(QPointF(m.width(),m.height()))
            require(mp.x()>=-1 and mp.y()>=-1 and bottom.x()<=root.width()+1 and bottom.y()<=root.height()+1,
                    f"4-person Watch Together menu fits minimum 720x420 without clipping; bounds={mp},{bottom}")
            for name in (ME,BETA,GAMMA,unusual):check_layout(name)
            scroll=item("watchTogetherScroll",m)
            assert scroll is not None and scroll.property("contentHeight")>scroll.height(),"min-window room needs scrollable content"
            q=scroll.mapToScene(QPointF(scroll.width()/2,scroll.height()/2))
            def wheel(delta):
                QGuiApplication.sendEvent(root,QWheelEvent(q,root.mapToGlobal(q),QPoint(),QPoint(0,delta),Qt.NoButton,
                                                          Qt.NoModifier,Qt.ScrollUpdate,False))
            wheel(-120)
            yield from wait(lambda:float(scroll.property("contentY"))>0,"real Qt wheel scrolls min-window room")
            wheel(-960);yield 100
            last=max((r for r in named(m,"watchTogetherUserRow") if r.isVisible()),
                     key=lambda r:r.mapToItem(scroll,QPointF(0,0)).y())
            last_bottom=last.mapToItem(scroll,QPointF(0,last.height())).y()
            require(last_bottom<=scroll.height()+1,"last participant/control area can be reached by scrolling at minimum height")
            wheel(960)
            yield from wait(lambda:float(scroll.property("contentY"))<=1,"scroll back to room header")
            native_resize(host,1280,720,"right");yield 350

            # Descriptor-bound live samples must not survive file changes,
            # invalid telemetry, stale list snapshots or expiry.
            set_file(BETA,dict(peer,goodmpv=live(13.1)))
            yield from wait(lambda:visible_clock(BETA,"0:13.1"),"fresh beacon restored")
            set_file(BETA,other)
            yield from wait(lambda:unknown(BETA) and text(BETA,"detailText")=="Position unavailable","file change without independent sample")
            require(spread()=="","new descriptor without beacon cannot inherit previous clock or relative gap")
            stale_file=dict(peer,goodmpv=live(55.8))
            members({ME:(own,True),BETA:(stale_file,True)})
            yield from wait(lambda:row(GAMMA) is None and row(unusual) is None and unknown(BETA),"membership prune and stale List sample ignored")
            require(spread()=="","List cannot fabricate a fresh timer; removed members leave menu and spread")
            set_file(BETA,dict(peer,goodmpv=live(float("nan"))))
            yield from wait(lambda:unknown(BETA),"invalid beacon not shown")
            set_file(BETA,dict(peer,goodmpv=live(14.0)))
            yield from wait(lambda:visible_clock(BETA,"0:14.0") and rclock(BETA).get("comparable"),"valid sample after invalid")
            set_file(BETA,dict(peer,goodmpv=live(14.5,1.0,"false")))
            yield from wait(lambda:unknown(BETA),"malformed paused flag invalidates sample")
            require(spread()=="","invalid nonfinite/malformed beacon never shows a fabricated timer or spread")
            set_file(BETA,dict(peer,goodmpv=live(14.0)))
            yield from wait(lambda:visible_clock(BETA,"0:14.0"),"fresh peer timer")
            clock.advance(26)
            yield from wait(lambda:unknown(BETA),"actual menu refresh expires stale sample")
            require(text(BETA,"detailText")=="Position unavailable" and spread()=="","25-second expiry removes stale comparable clock and spread")

            # Change real local playback to a synthetic movie. Retain the
            # remote's fresh independent clock but compare only exact year/cut.
            set_file(BETA,dict(file("Synthetic.Movie.2023.720p.WEBRip-GRP.mkv",local_d),goodmpv=live(9.4)))
            p.open(str(movie))
            yield from wait(lambda:p.property("fileName")==MOVIE and p.syncReady(),"actual local synthetic movie loaded")
            p.setPaused(True);p.seekTo(6.0)
            yield from wait(lambda:p.syncPaused() and abs(exact_pos()-6)<.6 and p.syncReady(),"movie stationary")
            sync._sendFile();own_movie=self_file()
            # Update self member via real protocol list without replaying peer
            # samples; the independent live beacon for unchanged peer persists.
            old_peer=sync._users[BETA]["file"]
            members({ME:(own_movie,True),BETA:(old_peer,True)})
            # The existing new-file route closes open playback menus. Reopen
            # through its real QML action for the next display assertion.
            if not menu().isVisible():root.setProperty("selftestCmd","together")
            yield from wait(lambda:menu().isVisible() and text(ME,"titleText")=="Synthetic Movie (2024)" and noncompar(BETA,"0:09.4"),"same movie title different years")
            require(text(BETA,"titleText")=="Synthetic Movie (2023)" and spread()=="","movie known year mismatch has absolute clock but no comparison")
            cut=file("Synthetic.Movie.2024.Directors.Cut.720p.WEBRip-GRP.mkv",float(p.property("duration")))
            set_file(BETA,dict(cut,goodmpv=live(9.9)))
            yield from wait(lambda:noncompar(BETA,"0:09.9"),"different edition/cut absolute clock only")
            require("Synthetic Movie" in str(text(BETA,"titleText")) and spread()=="","different edition is not declared comparable")

            # The local player really unloads. Open the existing menu through
            # the developer QML hook if the idle player hides the playback bar.
            root.setProperty("wantHub",False);p.stop()
            yield from wait(lambda:p.property("idle"),"actual local player idle")
            root.setProperty("selftestCmd","together")
            set_file(BETA,dict(cut,goodmpv=live(10.1)))
            yield from wait(lambda:menu().isVisible() and noncompar(BETA,"0:10.1") and unknown(ME),"peers retain absolute clocks with local idle")
            require(text(ME,"titleText")=="In the library" and spread()=="","local idle no fake local position; peer timer remains visible and incomparable")
            sync._msgSet({"user":{BETA:{"room":{"name":"different-synthetic-room"},"file":dict(cut,goodmpv=live(30))}}})
            yield from wait(lambda:row(BETA) is None and BETA not in sync.clocks(),"foreign room member removed")
            require(spread()=="" and not bad_network and sync._sock.state()==QAbstractSocket.UnconnectedState,
                    "foreign-room event clears row/sample; test never joined actual socket/network")
            sync.leave(quiet=True)

        seq=checks()
        def step():
            try:QTimer.singleShot(max(0,next(seq)),step)
            except StopIteration:host.close()
            except Exception:
                failed.append(traceback.format_exc());print(failed[-1],flush=True)
                sync.leave(quiet=True);host.close()
        QTimer.singleShot(1000,step)
    main._selftest=selftest
    rc=main.main();print(f"{len(passed)} actual Watch Together participant display checks passed",flush=True)
    return int(bool(rc or failed or not passed))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--screen",required=True)
    p.add_argument("--one-window",action="store_true");p.add_argument("--lib-dir")
    with tempfile.TemporaryDirectory(prefix="goodmpv-wt-display-",ignore_cleanup_errors=True) as folder:
        sys.exit(run(p.parse_args(),Path(folder)))
