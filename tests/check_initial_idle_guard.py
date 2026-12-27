"""Fresh-idle callback proof without a native GUI or user profile.

The native fake records attempts at the exact synchronous operations which
must be absent during empty startup. It raises instead of actually hanging.
Real post-request behavior is separately covered by check_switch_lifecycle.
"""
import pathlib
import sys

ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from goodmpv import paths
paths.use_lib()
from goodmpv.player import MpvItem

class Count:
    def __init__(self):self.n=0
    def emit(self,*args):self.n+=1

class Native:
    def __init__(self):
        self.reads=[]
        self.blocked=True
        self.live={"idle-active":True,"eof-reached":False}
    def _get_property(self,name):
        self.reads.append(name)
        if self.blocked:raise AssertionError("native property would block")
        return self.live[name]

class Item:
    _applyProp=MpvItem._applyProp
    _g=MpvItem._g
    def __init__(self):
        self._v={"idle-active":None,"eof-reached":False,"playlist-pos":0,"playlist-count":1}
        self._pendingSelection=None
        self._loadedPath=""
        self._hadMediaRequest=False
        self._settings={"endAction":"Close the player","loop":"Off"}
        self.mpv=Native()
        self.changed=Count();self.fileStateChanged=Count();self.finished=Count()
        self.renderer=[]
    def _keepRenderer(self,on):
        self.renderer.append(on)
        if self.mpv.blocked:raise AssertionError("native renderer command would block")
    def _logProp(self,*a):pass

def check(ok,name):
    assert ok,name
    print("PASS",name)

x=Item()
x._applyProp("idle-active",True)
check(x._v["idle-active"] is True and x.changed.n==1,"initial idle is published once")
for _ in range(2000):
    x._applyProp("idle-active",True)
    x._applyProp("eof-reached",True)
check(not x.mpv.reads and not x.renderer,"2000 startup callbacks never query native or alter renderer")
check(x.changed.n==1 and x.finished.n==0 and x._v["eof-reached"] is False,"startup duplicates and false EOF do not emit extra state or close")
x._applyProp("idle-active",False)
x._applyProp("idle-active",True)
check(x.changed.n==3 and not x.mpv.reads and not x.renderer,"never-requested transient idle remains mirror-only")

x._hadMediaRequest=True
x.mpv.blocked=False
x._v["idle-active"]=False
x._loadedPath="fixture-old"
x.mpv.live["idle-active"]=False
x._applyProp("idle-active",True)
check(x._v["idle-active"] is False and x._loadedPath=="fixture-old" and not x.renderer and x.mpv.reads==["idle-active"],"stale post-load idle still rejected by authoritative read")

x._pendingSelection={"path":"fixture-next"}
x.mpv.live["idle-active"]=True
x._applyProp("idle-active",True)
check(x._v["idle-active"] is True and x._loadedPath=="fixture-old" and not x.renderer,"real transient idle during exact pending load does not remove renderer")
x._applyProp("idle-active",False)
x._pendingSelection=None
x._applyProp("idle-active",True)
check(x.renderer==[False] and not x._loadedPath and x.fileStateChanged.n==1,"real settled idle after media releases renderer and loaded identity")

y=Item();y._hadMediaRequest=True;y.mpv.blocked=False
y._v["idle-active"]=False
y._applyProp("idle-active",True)
check(y.mpv.reads==["idle-active"] and y.renderer==[False],"failed/canceled first request still uses ordinary idle cleanup")

z=Item();z._hadMediaRequest=True;z.mpv.blocked=False;z._loadedPath="fixture"
z._pendingSelection={"path":"fixture-next"}
z._applyProp("eof-reached",True)
check(not z.mpv.reads and z.finished.n==0,"pending replacement rejects old EOF without read")
z._pendingSelection=None
z._applyProp("eof-reached",True)
check(z.mpv.reads==["eof-reached"] and z.finished.n==0 and not z._v["eof-reached"],"stale post-load EOF still rejected")
z.mpv.live["eof-reached"]=True
z._applyProp("eof-reached",True)
check(z.finished.n==1 and z._v["eof-reached"],"actual last-file EOF still closes exactly once")
z._applyProp("eof-reached",True)
check(z.finished.n==1,"duplicate actual EOF cannot close twice")
print("TOTAL 12 startup callback checks")
