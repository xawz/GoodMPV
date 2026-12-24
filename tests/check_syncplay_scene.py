"""Offline same-scene synchronization regression, no real room or media.

Real GoodMPV Syncplay clients, arbitrary monotonic clock origins, deliberately
asymmetric/jittered Set relay, slower ordinary authority State relay, fake
native player pause/seek settle, and exact synthetic file metadata only.
"""
import copy
from pathlib import Path
import unittest

from check_syncplay_start import Room, FILE, syncplay

NAME="Fargo.S04E01.1080p.x265-GRP.mkv"
RENAMED="Fargo.S04E01.720p.x264-OTHER.mkv"
BASELINE_PAUSE_SPREAD=2.640


def descriptor(name=NAME,size=32,duration=3600.):return dict(name=name,size=size,duration=duration)


class SceneRoom(Room):
    def __init__(self, *, descriptors=None, asym=None, **kw):
        super().__init__(**kw)
        self.asym=asym or {}
        self.files={n:dict((descriptors or {}).get(n,descriptor())) for n in self.names}
        for n,f in self.files.items():
            path=Path(self.tmp.name)/n/f["name"]
            path.parent.mkdir(parents=True)
            path.write_bytes(b"\0"*max(1,int(f.get("size") or 1)))
            p=self.players[n];p.media_path=str(path)
            old=p.property
            p.property=lambda key,old=old,f=f:f["duration"] if key=="duration" else old(key)
            c=self.clients[n];c._lastFile=p.media_path;c._fileMsg=dict(f)
            c._users={peer:dict(file=dict(self.files[peer]),features={"goodmpv":self.features[peer]},isReady=True)
                      for peer in self.names}

    def delay(self,sender,receiver,op=""):
        if (sender,receiver) not in self.asym:return super().delay(sender,receiver,op)
        jitter=(len(self.wire)%5-2)*.009
        late=self.late_start.get(receiver,0.) if op=="start" else 0.
        return max(.01,self.asym[(sender,receiver)]+jitter+late)

    def force(self,receiver,source,pos,paused,*,seek=False,nonce=42):
        state=dict(setBy=source,position=pos,paused=paused)
        if seek:state["doSeek"]=True
        self.action(receiver,self.clients[receiver]._msgState,{"playstate":state,"ignoringOnTheFly":{"server":nonce}})

    def heartbeat(self,receiver,source,pos,paused):
        self.action(receiver,self.clients[receiver]._msgState,{"playstate":dict(setBy=source,position=pos,paused=paused)})

    def local_states(self,sender=None,start=0):
        return [(t,n,m["State"]["playstate"]) for t,n,m in self.wire[start:] if (sender is None or sender==n)
                and "playstate" in m.get("State",{}) and "client" in m["State"].get("ignoringOnTheFly",{})]

    def playing(self):
        for n in self.names:
            p=self.players[n];p.setPaused(False)
            self.action(n,self.clients[n]._setBaseline,False,p.pos)

    def offset(self,name,seconds):
        p=self.players[name];p._sync();p.pos+=seconds
        self.action(name,self.clients[name]._setBaseline,p.paused,p.pos)

    def delayed_decoder(self,name,latency=1.1,landing=0.):
        """Native seek stays on old position until decoder actually settles."""
        p=self.players[name];oldsync=p._sync;pending=[]
        def update():
            oldsync()
            if pending and self.now>=pending[0][1]:
                pos,stamp=pending.pop(0);p.pos=pos;p.last=self.now
        def seek(pos):
            p._sync();p.seeks.append((self.now,float(pos)))
            p.seek_until=self.now+latency
            pending[:]=[(float(pos)+landing,p.seek_until)]
        p._sync=update;p.seekTo=seek
        return pending


class SameScene(unittest.TestCase):
    def room(self,**kw):
        r=SceneRoom(**kw);self.addCleanup(r.close);return r

    def test_frozen_initiator_pause_cancel_before_authoritative_state(self):
        r=self.room(versions=(3,3,3),state_delay=2.3,ready_at={"C":102.5},
                    initial_positions={"B":102.4,"C":97.3},
                    asym={("A","B"):.10,("B","A"):.32,("A","C"):.43,("C","A"):.14})
        r.press("A");r.until(r.playback_started)
        onset=[p.media_started for p in r.players.values()]
        self.assertLess(max(onset)-min(onset),.45,onset)
        r.advance(3.4)
        # Inject a realistic pre-pause skew after all prior resume State
        # traffic has settled. Before fix this survived fast cancel+State.
        r.offset("B",2.5);r.offset("C",-2.0)
        a=r.players["A"];oldpause=a.setPaused
        def freeze(paused):
            if paused and not a.paused:a._sync();a.pos+=.27
            oldpause(paused)
        a.setPaused=freeze
        index=len(r.wire);before=r.spread();r.press("A")
        # Native frozen position, not the sampled pre-pause scene, is sent.
        r.until(lambda:bool(r.local_states("A",index)),timeout=2)
        frozen=a.syncPosition();state=r.local_states("A",index)[-1][2]
        self.assertTrue(a.syncPaused() and state["paused"] and state.get("doSeek"),state)
        self.assertAlmostEqual(state["position"],frozen,delta=.04)
        r.advance(.55)
        self.assertTrue(r.ops("cancel"))
        self.assertTrue(all(not r.players[n].paused for n in ("B","C")),"cancel must not freeze remote arrival scene before authority")
        r.until(lambda:all(p.paused and p.syncReady() for p in r.players.values()),timeout=5);r.advance(.2)
        final=r.spread()
        print(f"same-scene: 3-peer asymmetric onset spread={max(onset)-min(onset):.3f}s; pre-pause={before:.3f}s; frozen pause spread={final:.3f}s; baseline stuck {BASELINE_PAUSE_SPREAD:.3f}s",flush=True)
        self.assertLessEqual(final,.12)
        self.assertLess(final,BASELINE_PAUSE_SPREAD/10)
        self.assertTrue(all(not r.clients[n].startPending for n in r.names))

    def test_already_paused_authority_and_slow_decoder_no_duplicate_seek_echo(self):
        r=self.room(versions=(3,3),initial_positions={"B":102.8})
        b=r.players["B"];r.delayed_decoder("B",latency=1.20)
        index=len(r.wire)
        r.force("B","A",100.,True,seek=True)
        r.advance(.25)
        self.assertTrue(b.paused and not b.syncReady());self.assertEqual(len(b.seeks),1)
        for i in range(3):
            r.force("B","A",100.,True,seek=True,nonce=43+i)
            r.heartbeat("B","A",100.,True);r.advance(.15)
        self.assertEqual(len(b.seeks),1,"same authority while native decoder pending is coalesced")
        r.advance(2.)
        self.assertAlmostEqual(b.syncPosition(),100.,delta=.08)
        r.heartbeat("B","A",100.,True);r.advance(.6)
        self.assertEqual(len(b.seeks),1)
        self.assertFalse(r.local_states("B",index),"remote scene correction cannot echo as our local action")

    def test_recent_cancel_without_state_stays_playing_then_exact_pause(self):
        r=self.room(versions=(3,3),state_delay=2.3)
        r.press("A");r.until(r.playback_started);r.advance(3.1)
        r.offset("B",2.5);r.press("A");r.advance(.45)
        self.assertTrue(r.players["A"].paused)
        self.assertFalse(r.players["B"].paused,"fast cancel is not an authority clock")
        self.assertFalse(r.clients["B"].startPending)
        r.advance(3.2)
        self.assertTrue(all(p.paused for p in r.players.values()));self.assertLessEqual(r.spread(),.12)
        print(f"cancel-before-State exact paused spread={r.spread():.3f}s (old {BASELINE_PAUSE_SPREAD:.3f}s)",flush=True)

    def test_remote_forced_pause_cancels_prepare_and_stale_self_echo_not_new_intent(self):
        r=self.room(versions=(3,3),ready_at={"B":102.8})
        a=r.clients["A"];r.press("A");r.advance(.3)
        self.assertTrue(a.startPending)
        # Old own echo is not a different room authority replacing a newer
        # local prepare; ordinary stale previous snapshot cannot unpause.
        r.force("A","A",100.,True,seek=True)
        r.heartbeat("A","B",100.,True)
        self.assertTrue(a.startPending)
        self.assertTrue(r.players["A"].paused)
        # A genuine different participant's forced pause supersedes pending
        # resume. Late old prepare/ready callbacks must remain retired.
        prep=r.ops("prepare")[-1][2]["Set"]["file"]
        r.force("A","B",99.5,True,seek=True,nonce=81)
        self.assertFalse(a.startPending)
        r.advance(4.)
        r.action("B",r.clients["B"]._msgSet,{"user":{"A":{"room":{"name":"synthetic-local"},"file":prep}}})
        r.advance(.5)
        self.assertTrue(r.players["A"].paused and not a.startPending)
        self.assertAlmostEqual(r.players["A"].syncPosition(),99.5,delta=.12)
        self.assertFalse(r.players["A"].play_times)

    def test_verified_renamed_media_uses_stock_authority_if_any_v3_peer(self):
        r=self.room(versions=(4,3),descriptors={"A":descriptor(),"B":descriptor(RENAMED)},initial_positions={"B":102.2})
        self.assertFalse(r.clients["A"]._sameFile(r.files["A"],r.files["B"]))
        self.assertTrue(r.clients["A"]._sameTimeline("B"))
        r.press("A");r.until(r.playback_started);r.advance(.4)
        self.assertFalse(r.ops("prepare"),"unchanged v3 coordinated-start protocol retains strict original names")
        self.assertLess(r.spread(),.35)
        r.offset("B",2.3);r.press("A");r.advance(3.5)
        self.assertTrue(all(p.paused for p in r.players.values()));self.assertLessEqual(r.spread(),.12)

    def test_negotiated_v4_verified_rename_coordinates_start_and_pause(self):
        r=self.room(versions=(4,4,4),descriptors={"A":descriptor(),"B":descriptor(RENAMED),
                    "C":descriptor("Fargo.S04E01.2160p.WEB-DL-GRP2.mkv")},
                    initial_positions={"B":102.3,"C":97.8},ready_at={"C":102.3})
        a=r.clients["A"]
        self.assertTrue(a._sameTimeline("B") and a._sameTimeline("C"))
        self.assertFalse(a._sameFile(r.files["A"],r.files["B"]))
        r.press("A");r.advance(.8)
        self.assertTrue(all(p.paused for p in r.players.values()),"v4 renamed room waits for all decoders")
        self.assertTrue(r.ops("prepare"),"all-v4 verified rename negotiated barrier")
        r.until(r.playback_started)
        onset=[p.media_started for p in r.players.values()]
        r.advance(3.1)
        self.assertLess(max(onset)-min(onset),.35)
        self.assertLess(r.spread(),.30)
        r.offset("B",2.3);r.press("A");r.advance(3.7)
        self.assertTrue(all(p.paused for p in r.players.values()))
        self.assertLessEqual(r.spread(),.12)

    def test_incompatible_media_never_autoseeks_or_starts_barrier(self):
        for f in (descriptor(RENAMED,size=33),descriptor("Fargo.S04E02.1080p-GRP.mkv"),
                  descriptor("Fargo.S04E01.Directors.Cut.1080p-GRP.mkv"),descriptor(RENAMED,duration=3604.),
                  descriptor(RENAMED,size=0)):
            with self.subTest(file=f):
                r=self.room(versions=(4,4),descriptors={"A":descriptor(),"B":f},initial_positions={"B":102.8})
                self.assertFalse(r.clients["A"]._sameTimeline("B"))
                r.playing();b=r.players["B"];r.press("A")
                local=r.local_states("A")[-1][2]
                self.assertTrue(local["paused"]);self.assertFalse(local.get("doSeek",False))
                r.advance(3.2)
                self.assertTrue(b.paused);self.assertFalse(b.seeks)
                # Even a file descriptor mismatch with doSeek cannot be used
                # as trusted automatic scene alignment by this client.
                before=b.syncPosition();r.force("B","A",80.,True,seek=True,nonce=92);r.advance(.35)
                self.assertAlmostEqual(b.syncPosition(),before,delta=.05);self.assertFalse(b.seeks)
                r.press("A");r.advance(3.2)
                self.assertFalse(r.ops("prepare"));self.assertFalse(b.seeks)
                self.assertFalse(b.paused,"ordinary stock play/pause remains available")

    def test_short_slow_user_seek_and_scrub_commit_once_at_native_landing(self):
        r=self.room(versions=(3,3),state_delay=.12)
        a=r.players["A"];r.delayed_decoder("A",latency=1.05,landing=.05)
        index=len(r.wire)
        r.action("A",a.user_seek,100.5)
        r.advance(.55)
        self.assertFalse(r.local_states("A",index),"do not announce requested seek before actual native landing")
        r.until(lambda:len(r.local_states("A",index))==1,timeout=4)
        state=r.local_states("A",index)[0][2]
        self.assertTrue(state.get("doSeek"));self.assertAlmostEqual(state["position"],100.55,delta=.04)
        r.advance(1.4);self.assertEqual(len(r.local_states("A",index)),1)
        self.assertAlmostEqual(r.players["B"].syncPosition(),100.55,delta=.15)
        index=len(r.wire)
        for pos in (101.,103.,105.):
            r.action("A",a.user_seek,pos,False);r.advance(.13)
        r.advance(1.3)
        self.assertFalse(r.local_states("A",index),"scrub previews are not room seeks")
        r.action("A",a.user_seek,107.,True)
        r.until(lambda:len(r.local_states("A",index))==1,timeout=4)
        self.assertTrue(r.local_states("A",index)[0][2].get("doSeek"))
        self.assertAlmostEqual(r.local_states("A",index)[0][2]["position"],107.05,delta=.04)
        r.advance(1.4);self.assertEqual(len(r.local_states("A",index)),1)
        self.assertAlmostEqual(r.players["B"].syncPosition(),107.05,delta=.15)

    def test_long_verified_playback_drift_nominal_speed_and_no_oscillation(self):
        r=self.room(versions=(3,3));a,b=r.players["A"],r.players["B"]
        a.speed=b.speed=1.5;r.playing();r.offset("B",2.5)
        nudges=[];old=b.setNudge
        def nudge(n):nudges.append(n);old(n)
        b.setNudge=nudge
        for _ in range(30):
            # Server's playing position before receiver's half-RTT projection.
            current=a.syncPosition()-r.clients["B"]._rtt/2*a.syncUserSpeed()
            r.heartbeat("B","A",current,False);r.advance(1)
        drift=r.spread();print(f"same-file long drift at nominal 1.5x after 30s simulated={drift:.3f}s; seeks={len(b.seeks)} nudges={len(nudges)}",flush=True)
        self.assertLess(drift,.35)
        self.assertLessEqual(len(b.seeks),3,"should not oscillate around settled scene")
        self.assertTrue(all(.919<=n<=1.081 for n in nudges))
        self.assertAlmostEqual(b.syncUserSpeed(),1.5)
        self.assertFalse(r.local_states("B"),"autonomous drift correction is not a room-wide command")

    def test_moderate_drift_nudge_converges_at_nominal_speed_without_hard_seek(self):
        r=self.room(versions=(3,3));a,b=r.players["A"],r.players["B"]
        a.speed=b.speed=1.5;r.playing();r.offset("B",.65)
        history=[];old=b.setNudge
        def nudge(n):history.append(n);old(n)
        b.setNudge=nudge
        for _ in range(30):
            r.heartbeat("B","A",a.syncPosition()-r.clients["B"]._rtt/2*a.syncUserSpeed(),False);r.advance(1)
        print(f"moderate nudge initial=.650s final={r.spread():.3f}s factors={history}",flush=True)
        self.assertTrue(any(n<.99 for n in history),"moderate verified gap should use useful bounded measured-rate nudge")
        self.assertTrue(all(.919<=n<=1.081 for n in history));self.assertFalse(b.seeks)
        self.assertLess(r.spread(),.35);self.assertAlmostEqual(b.nudge,1.0,delta=.001)
        self.assertAlmostEqual(b.syncUserSpeed(),1.5)
        self.assertFalse(r.local_states("B"))

    def test_native_not_mirrored_scene_and_stale_file_guard(self):
        r=self.room(versions=(3,3),initial_positions={"B":102.6})
        b=r.players["B"];original=b.property
        mirror={"position":100.0,"path":b.media_path}
        b.property=lambda key:mirror[key] if key in mirror else original(key)
        def native_pos():b._sync();return b.pos
        b.syncPosition=native_pos
        b.syncPath=lambda:b.media_path
        r.force("B","A",100.,True,seek=True);r.advance(.5)
        self.assertAlmostEqual(b.syncPosition(),100.,delta=.08);self.assertEqual(len(b.seeks),1)
        mirror["position"]=102.6
        r.heartbeat("B","A",100.,True);r.advance(.4)
        self.assertEqual(len(b.seeks),1,"stale Qt mirror cannot cause duplicate native scene correction")
        # Native decoder file changed before the Qt path mirror and advertised
        # old file caught up. Never map old authoritative scene into new media.
        b.media_path=str(Path(r.tmp.name)/"B"/"Fargo.S04E02.1080p.mkv")
        Path(b.media_path).write_bytes(b"\0"*32)
        r.force("B","A",80.,True,seek=True);r.advance(.35)
        self.assertEqual(len(b.seeks),1);self.assertAlmostEqual(b.syncPosition(),100.,delta=.08)

    def test_stock_null_doSeek_and_native_duration_guard(self):
        r=self.room(versions=(3,3),initial_positions={"B":102.8})
        b=r.players["B"];c=r.clients["B"]
        # Official stock 1.7.3 always serializes doSeek, including JSON null.
        for nonce,paused in ((71,True),(72,False)):
            r.action("B",c._msgState,{"playstate":{"setBy":"A","position":100.,"paused":paused,"doSeek":None},
                                      "ignoringOnTheFly":{"server":nonce}})
            r.advance(.55)
            self.assertEqual(b.syncPaused(),paused)
            if paused:self.assertAlmostEqual(b.syncPosition(),100.,delta=.08)
        old_seek_count=len(b.seeks)
        # Current decoder duration differs even though the last published
        # descriptor and basename are still identical. Never seek this file.
        b.syncDuration=lambda:3605.0
        r.force("B","A",80.,True,seek=True,nonce=73)
        self.assertTrue(b.syncPaused());self.assertEqual(len(b.seeks),old_seek_count)
        b.syncDuration=lambda:None
        r.force("B","A",60.,True,seek=True,nonce=74)
        self.assertEqual(len(b.seeks),old_seek_count)

    def test_stale_authority_releases_nudge(self):
        for mismatched in (False,True):
            with self.subTest(mismatched=mismatched):
                r=self.room(versions=(3,3));a,b=r.players["A"],r.players["B"]
                c=r.clients["B"];r.playing();r.offset("B",.65)
                for _ in range(10):
                    r.heartbeat("B","A",a.syncPosition()-c._rtt/2,False);r.advance(1)
                    if b.nudge<.99:break
                self.assertLess(b.nudge,.99)
                if mismatched:
                    f=dict(r.files["A"],size=33)
                    r.action("B",c._msgSet,{"user":{"A":{"room":{"name":c._room},"file":f}}})
                    r.advance(.5)
                else:r.advance(5.3)
                self.assertAlmostEqual(b.nudge,1.,delta=.001)
                self.assertFalse(r.local_states("B"))

    def test_stationary_scrub_hold_and_cancel_stay_private(self):
        r=self.room(versions=(3,3))
        a=r.players["A"];c=r.clients["A"];index=len(r.wire)
        a.user_seek(130.,False)
        r.advance(4.4)
        self.assertTrue(c._seekIntent,"stationary drag remains a local preview")
        self.assertAlmostEqual(a.syncPosition(),130.,delta=.08)
        r.action("A",c._sendState)
        reports=[m["State"]["playstate"] for _,n,m in r.wire[index:]
                 if n=="A" and "playstate" in m.get("State",{})]
        self.assertTrue(reports)
        self.assertTrue(all(abs(s["position"]-100.)<.08 for s in reports),reports)
        self.assertFalse(r.local_states("A",index))
        r.action("A",a.syncSeek,None,a.syncPosition())
        r.advance(1.4)
        self.assertAlmostEqual(a.syncPosition(),100.,delta=.08)
        self.assertFalse(c._seekIntent)
        self.assertFalse(r.local_states("A",index),"cancel must restore locally, never room seek")
        self.assertAlmostEqual(r.players["B"].syncPosition(),100.,delta=.08)

    def test_rewind_and_catchup_preferences_do_not_auto_rewind_or_nudge(self):
        r=self.room(versions=(3,3));a,b=r.players["A"],r.players["B"]
        r.clients["B"]._st.set("spRewind",False);r.clients["B"]._st.set("spCatch",False)
        r.playing();r.offset("B",2.8)
        for _ in range(8):
            r.heartbeat("B","A",a.syncPosition()-r.clients["B"]._rtt/2,False);r.advance(1)
        self.assertFalse(b.seeks);self.assertEqual(b.nudge,1.)
        self.assertGreater(r.spread(),2.0,"disabled rewind/catchup preferences respected in playing drift")


if __name__=="__main__":unittest.main(verbosity=2)
