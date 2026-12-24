"""Actual GoodMPV native mpv same-scene pause/seek/prepare regression.

Real main.py, real silent *visual-only* synthetic video and actual play button.
Fake local protocol peer messages and intercepted outbound JSON only; never
join a room, network, account, browser, or use user media/settings.
"""
import argparse
import copy
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import traceback

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtNetwork import QAbstractSocket
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest

from check_pause_geometry import fixture

ROOM="synthetic-scene-room"
ME="Alpha"
B="Beta"
LOCAL="Fargo.S04E01.1080p.WEB-DL.x265-GRP.mkv"
RENAMED="Fargo.S04E01.720p.WEBRip.x264-OTHER.mkv"


def run(args,base):
    sample=base/LOCAL;fixture(sample,640,360)
    os.environ.update(GOODMPV_HOME=str(base),GOODMPV_SELFTEST=str(base),GOODMPV_NOFOCUS="1",
                      GOODMPV_ONEWINDOW="1" if args.one_window else "0",GOODMPV_TESTSCREEN=args.screen)
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from goodmpv import paths,console
    from goodmpv.version import VERSION
    assert paths._data is None or Path(paths._data)==base
    (base/"settings.json").write_text(json.dumps(dict(firstRun=False,seenVersion=VERSION,autoScan=False,autoUpdate=False,
        posters=False,ssAuto=False,ssSync="Off",ssSave=False,subLang="Off",vol=0,remVol=False,hideDelay="Never",
        startFull=False,onTop="Never",spReady=True,spCatch=True,spRewind=True,spLeave=False,
        winSize="Remember last size")),encoding="utf-8")
    if args.lib_dir:paths.LIB=str(Path(args.lib_dir).resolve())
    bad=[]
    import urllib.request
    def no_network(*a,**kw):bad.append(True);raise AssertionError("real network forbidden")
    urllib.request.urlopen=console._real_urlopen=no_network
    sys.argv=["main.py",str(sample)]
    import main
    passed,failed=[],[]
    def require(cond,label):
        assert cond,label
        passed.append(label);print("PASS:",label,flush=True)

    def selftest(engine,_):
        root=engine.rootObjects()[0];host=main.player.HOST;p=root.findChild(main.MpvItem)
        sync=engine.rootContext().contextProperty("together")
        wires=[];peer={};held=[];hold=[False];seq=[100]
        def local_states(index=0):
            return [m["State"]["playstate"] for m in wires[index:] if "playstate" in m.get("State",{})
                    and "client" in m["State"].get("ignoringOnTheFly",{})]
        def op(m):return (((m.get("Set") or {}).get("file") or {}).get("goodmpv") or {}).get("sync") or {}
        def control_receive(msg):
            f=dict(peer,goodmpv={"p":p.syncPosition(),"s":p.speedNow(),"x":p.syncPaused(),"sync":msg})
            sync._msgSet({"user":{B:{"room":{"name":ROOM},"file":f}}})
        def sender(message):
            m=copy.deepcopy(message);wires.append(m)
            c=m.get("State",{}).get("ignoringOnTheFly",{}).get("client")
            if c is not None:
                QTimer.singleShot(25,lambda c=c:sync._msgState({"ignoringOnTheFly":{"client":c}}))
            ctl=op(m)
            if ctl.get("op")=="prepare":
                t0=ctl["t0"]
                ack=dict(v=ctl["v"],op="ready",owner=ctl["owner"],id=ctl["id"],t0=t0,
                         t1=t0+500+.08,t2=t0+500+.22)
                if hold[0]:held.append(ack)
                else:QTimer.singleShot(350,lambda ack=ack:control_receive(ack))
        sync._send=sender
        def force(pos,paused=True,seek=True):
            seq[0]+=1
            state=dict(setBy=B,position=pos,paused=paused,doSeek=True if seek else None)
            sync._msgState({"playstate":state,"ignoringOnTheFly":{"server":seq[0]}})
        def plain(pos,paused=True):sync._msgState({"playstate":dict(setBy=B,position=pos,paused=paused)})
        def peers(f,version=4):
            peer.clear();peer.update(f)
            sync._msgList({ROOM:{ME:{"file":dict(sync._fileMsg),"features":{"goodmpv":4},"isReady":True},
                                 B:{"file":dict(peer),"features":{"goodmpv":version},"isReady":True}}})
        def wait(pred,label,n=90):
            for _ in range(n):
                if pred():return
                yield 60
            raise AssertionError(f"timeout {label}: paused={p.syncPaused()} pos={p.syncPosition()} ready={p.syncReady()} pending={sync.startPending} local_states={local_states()} ")
        def button():
            b=root.findChild(QQuickItem,"playbackPlayPause");assert b is not None and b.isVisible();return b
        def press():
            root.setProperty("selftestCmd","poke")
            b=button();pt=b.mapToScene(QPointF(b.width()/2,b.height()/2)).toPoint()
            QTest.mouseMove(root,pt);QTest.qWait(50);QTest.mouseClick(root,Qt.LeftButton,Qt.NoModifier,pt)
        def actual_position():return float(p.syncPosition())
        def setup_seek(pos):
            sync._watch.stop();p.seekTo(pos)
            yield from wait(lambda:p.syncReady() and abs(actual_position()-pos)<.14,"test-only native scene arrangement")
            sync._setBaseline(p.syncPaused(),actual_position());sync._watch.start()

        def checks():
            assert host.oneWindow==args.one_window
            yield from wait(lambda:p.syncReady() and not p.syncPaused() and p.syncDuration()>58,"native player begins synthetic visual playback")
            sync._room,sync._me,sync._server,sync._state=ROOM,ME,"fixture.invalid","in"
            sync._sendFile();own=dict(sync._fileMsg);peers(own);sync._watch.start()
            ix=len(wires);press()
            yield from wait(lambda:p.syncPaused() and bool(local_states(ix)) and local_states(ix)[-1]["paused"],"actual local pause reports frozen scene")
            frozen=actual_position();state=local_states(ix)[-1]
            require(state.get("doSeek") is True and abs(float(state["position"])-frozen)<.09,
                    f"actual native pause captured after freeze: mpv={frozen:.3f}s, authority={state['position']:.3f}s")
            yield 200
            yield from setup_seek(12.5)
            original_seek=p.seekTo;real_seeks=[]
            def tracked_seek(pos):real_seeks.append(float(pos));return original_seek(pos)
            p.seekTo=tracked_seek
            ix=len(wires);force(10.0);force(10.0);plain(10.0)
            yield from wait(lambda:p.syncPaused() and p.syncReady() and abs(actual_position()-10.0)<.14,"already-paused actual receiver aligns to exact authority scene")
            yield 500
            require(len(real_seeks)==1 and not local_states(ix),
                    f"actual already-paused native receiver 12.5 -> {actual_position():.3f}s; duplicate forced/ordinary State no extra seek or echo")

            # A displayed logical match with different bytes is not proof of a
            # shared timeline, and cannot trigger an automatic scene seek.
            mismatch=dict(own,name=RENAMED,size=int(own["size"])+1)
            peers(mismatch);before=actual_position();n=len(real_seeks);force(6.0)
            yield 450
            require(not sync._sameTimeline(B) and p.syncPaused() and len(real_seeks)==n and abs(actual_position()-before)<.05,
                    "different bytes under same episode name cannot automatically move actual paused mpv")

            # New negotiated v4 timeline only for same nonzero bytes, strong
            # identity, near duration. Actual QML uses existing synchronized
            # start and cancelled/clock glyph on the real libmpv instance.
            renamed=dict(own,name=RENAMED);peers(renamed,4)
            assert sync._sameTimeline(B) and not sync._sameFile(own,renamed)
            ix=len(wires);press();yield 100
            require(sync.startPending and p.syncPaused() and button().property("glyph")=="clock",
                    "actual v4 verified rename starts coordinated wait while real player remains paused")
            yield from wait(lambda:not sync.startPending and not p.syncPaused() and sync._recentStart is not None,"actual verified-rename start releases decoder")
            require(any(op(m).get("op")=="prepare" for m in wires[ix:]) and any(op(m).get("op")=="start" for m in wires[ix:]),
                    "actual v4 barrier negotiated and starts real player with unchanged control envelope")

            # A peer's fast cancel is retirement of scheduling, not permission
            # to freeze at receiver arrival. Authority later supplies the real
            # paused scene; verify native actual frame position on receiver.
            recent=dict(sync._recentStart);target=7.5
            before=actual_position();assert before-target>2.0,before
            n=len(real_seeks);ix=len(wires)
            control_receive(dict(v=1,op="cancel",owner=recent["owner"],id=recent["id"],pause=True))
            yield 220
            require(not p.syncPaused() and not sync.startPending,"fast peer cancel retires timer/grace but does not freeze wrong arrival scene")
            force(target,seek=False)
            yield from wait(lambda:p.syncPaused() and p.syncReady() and abs(actual_position()-target)<.14,"native receiver settles on authoritative scene after delayed pause State")
            yield 400
            require(len(real_seeks)==n+1 and not local_states(ix),
                    f"actual receiver {before:.3f}s  ->  authority scene {target:.3f}s; native residual {abs(actual_position()-target):.3f}s, no echo")

            # Real app's user-facing short relative seek and scrub preview /
            # final commit must report the actual decoder landing exactly once.
            ix=len(wires);before=actual_position();p.seekBy(.5)
            yield from wait(lambda:p.syncReady() and bool(local_states(ix)),"actual short user seek emits State")
            final=actual_position();sent=local_states(ix)
            yield 550
            require(len(sent)==1 and sent[0].get("doSeek") is True and abs(sent[0]["position"]-final)<.14
                    and abs(final-before)>.1 and len(local_states(ix))==1,
                    "actual short native seek below old two-second detector announces the landed scene once")
            ix=len(wires)
            for fraction in (.25,.30):p.seekFraction(fraction,False);yield 260
            yield 300
            require(not local_states(ix),"actual scrub preview never emits intermediate room seeks")
            p.seekFraction(.35,True)
            yield from wait(lambda:p.syncReady() and bool(local_states(ix)),"actual scrub commit settled")
            actual=actual_position();yield 500
            require(len(local_states(ix))==1 and local_states(ix)[0].get("doSeek") is True
                    and abs(local_states(ix)[0]["position"]-actual)<.14,
                    "actual scrub commit emits exactly one authoritative native landing")

            # A stationary scrub remains private beyond the old three-second
            # watchdog. Invoke the real cancel slot used by QML onCanceled;
            # it must locally restore the pre-preview paused scene.
            ix=len(wires);old=actual_position();p.seekFraction(.65,False)
            yield 3600
            require(not local_states(ix) and sync._seekIntent is not None and
                    abs(actual_position()-old)>5.0,
                    "actual stationary drag stays private beyond three seconds")
            p.cancelSeekPreview()
            yield from wait(lambda:p.syncReady() and abs(actual_position()-old)<.14,
                            "actual cancel restores original paused scene")
            yield 450
            require(not local_states(ix) and sync._seekIntent is None,
                    "actual cancelled preview restores locally without tearing room scene")

            # Cancel a genuinely pending v4 resume from the actual QML button;
            # a late acknowledgement must not restart the native playback.
            hold[0]=True;ix=len(wires);press();yield 130
            require(sync.startPending and p.syncPaused() and bool(held),"actual resume button waiting for remote ready")
            press();yield 150
            for ack in held:control_receive(ack)
            yield 650
            require(not sync.startPending and p.syncPaused() and not any(op(m).get("op")=="start" for m in wires[ix:]),
                    "actual click cancellation keeps player paused against stale ready generation")
            hold[0]=False
            # Mixed version renamed descriptor must use ordinary fallback,
            # never negotiate start with the old client or time out.
            peers(renamed,3);ix=len(wires);press()
            yield from wait(lambda:not p.syncPaused() and bool(local_states(ix)),"legacy renamed standard resume")
            require(not sync.startPending and not any(op(m).get("op")=="prepare" for m in wires[ix:]),
                    "actual mixed renamed room immediately uses stock server fallback")
            require(not bad and sync._sock.state()==QAbstractSocket.UnconnectedState,"actual player test never joined a real room or network")
            sync.leave(quiet=True)
        gen=checks()
        def step():
            try:QTimer.singleShot(max(0,next(gen)),step)
            except StopIteration:host.close()
            except Exception:
                failed.append(traceback.format_exc());print(failed[-1],flush=True);sync.leave(quiet=True);host.close()
        QTimer.singleShot(1000,step)
    main._selftest=selftest
    code=main.main();print(f"{len(passed)} actual native same-scene SyncPlay checks passed",flush=True)
    return int(bool(code or failed or not passed))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument("--screen",required=True)
    parser.add_argument("--one-window",action="store_true");parser.add_argument("--lib-dir")
    with tempfile.TemporaryDirectory(prefix="goodmpv-scene-ui-",ignore_cleanup_errors=True) as folder:
        sys.exit(run(parser.parse_args(),Path(folder)))
