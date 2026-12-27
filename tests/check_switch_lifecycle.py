"""Exact selected-file lifecycle through real libmpv null outputs.

Only disposable generated silent videos and temporary watch-later files are
used. No physical window, user profile/media, speakers or provider requests.
"""
import os
import pathlib
import struct
import sys
import tempfile
import urllib.request

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GOODMPV_NOFOCUS"] = "1"
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QByteArray, QBuffer, QIODevice
from PySide6.QtGui import QColor, QGuiApplication, QImage
from PySide6.QtTest import QTest
from goodmpv import paths
paths.use_lib()
import mpv

_real_mpv = mpv.MPV


class NullMpv(_real_mpv):
    def __init__(self, **kw):
        self._audit_commands = []
        kw.update(vo="null", ao="null", hwdec="no", force_window="no", config="no",
                  resume_playback="yes", save_position_on_quit="no")
        super().__init__(**kw)

    def command(self, *args, **kw):
        self._audit_commands.append(args)
        return super().command(*args, **kw)


mpv.MPV = NullMpv
from goodmpv.player import MpvItem
from goodmpv import console


def forbid_network(*args, **kw):
    raise AssertionError("network forbidden in lifecycle test")


urllib.request.urlopen = console._real_urlopen = forbid_network


def ebml(hexid, data):
    for n in range(1, 9):
        if len(data) < (1 << (7*n))-1:
            return bytes.fromhex(hexid) + (len(data) | (1 << (7*n))).to_bytes(n, "big") + data


def number(i, n):
    return ebml(i, n.to_bytes(max(1, (n.bit_length()+7)//8), "big"))


def string(i, s):
    return ebml(i, s.encode())


def fixture(p, seconds):
    w,h=160,90
    im=QImage(w,h,QImage.Format_RGB888);im.fill(QColor(45,75,110))
    arr=QByteArray();buf=QBuffer(arr)
    assert buf.open(QIODevice.WriteOnly) and im.save(buf, "JPEG", 70);buf.close()
    header=ebml("1a45dfa3",number("4286",1)+number("42f7",1)+number("42f2",4)+number("42f3",8)
                +string("4282","matroska")+number("4287",4)+number("4285",2))
    codec=struct.pack("<IiiHH4sIiiII",40,w,h,1,24,b"MJPG",0,0,0,0,0)
    track=ebml("ae",number("d7",1)+number("73c5",1)+number("83",1)+string("86","V_MS/VFW/FOURCC")
               +ebml("63a2",codec)+ebml("e0",number("b0",w)+number("ba",h)))
    info=ebml("1549a966",number("2ad7b1",1_000_000)+ebml("4489",struct.pack(">d",seconds*1000.0))
              +string("4d80","Fixture")+string("5741","Fixture"))
    clusters=[]
    for at in range(0,seconds*1000,10000):
        blocks=[number("e7",at)]
        for d in range(0,min(10000,seconds*1000-at),500):
            blocks.append(ebml("a3",bytes([0x81])+struct.pack(">hB",d,0x80)+bytes(arr)))
        clusters.append(ebml("1f43b675",b"".join(blocks)))
    p.write_bytes(header+ebml("18538067",info+ebml("1654ae6b",track)+b"".join(clusters)))


class ResumeSettings:
    def get(self, name):
        return {"resume":True,"endAction":"Close the player","loop":"Off"}.get(name)
    def set(self, *args):
        pass


def run(folder, app):
    a,b,c,d,bad=[folder/n for n in ("A-long.mkv","B-short.mkv","C-mid.mkv","D-mid.mkv","Broken.mkv")]
    durations={str(a):60,str(b):14,str(c):25,str(d):34}
    for p in (a,b,c,d):
        fixture(p,durations[str(p)])
    bad.write_bytes(b"synthetic invalid video")
    v=MpvItem()
    v._settings=ResumeSettings()
    v._fileOpts=lambda _: ""
    v._fixAudioLang=lambda:None
    (folder/"resume").mkdir()
    v.mpv["watch-later-directory"]=str(folder/"resume")
    events=[];failures=[];finished=[];checks=[]
    def require(ok,label):
        assert ok,label
        checks.append(label);print("PASS:",label,flush=True)
    def wait(pred,label,ms=6000):
        for _ in range(ms//20):
            app.processEvents();QTest.qWait(20)
            if pred():return
        raise AssertionError("Timeout "+label)
    def val(name):return v.property(name)
    def snap():
        events.append((val("loadingPath"),val("loadedPath"),dict(v.progressSnapshot() or {})))
    v.fileStateChanged.connect(snap)
    v.changed.connect(snap)
    v.timeChanged.connect(snap)
    v.loadFailed.connect(lambda p:failures.append(p))
    v.finished.connect(lambda:finished.append(True))
    def exact(p):return str(val("loadedPath") or "")==str(p) and not val("loadingPath") and not val("idle") and abs(val("duration")-durations[str(p)])<1
    def commands(name):return [x for x in v.mpv._audit_commands if x and x[0]==name]
    def no_contamination():
        # Publicly committed media never associates another file's stale
        # duration or position. Empty snapshots during a load are safe.
        for pending,loaded,s in events:
            if not s:continue
            path=str(s.get("path") or "")
            dur=s.get("duration",s.get("dur",0))
            pos=s.get("position",s.get("pos",0))
            if path not in durations or not dur:continue
            assert abs(float(dur)-durations[path])<1,(pending,loaded,path,dur)
            assert 0<=float(pos)<=float(dur)+.25,(path,pos,dur)
    try:
        require(bool(v.playList([str(a),str(b),str(c)],0)),"first explicit load accepted")
        wait(lambda:exact(a),"initial selected A")
        v.mpv.seek(43,"absolute","exact");v.mpv.pause=True
        wait(lambda:val("position")>42,"old resume point")
        old=dict(v.progressSnapshot() or {})
        require(str(old.get("path"))==str(a),"old authoritative snapshot identifies A")
        write_count=len(commands("write-watch-later-config"));events.clear()
        require(bool(v.playList([str(c),str(d),str(b),str(a)],2)),"new nonzero playlist index accepted")
        wait(lambda:exact(b),"exact selected B")
        QTest.qWait(150)
        require([x["filename"] for x in v.mpv.playlist]==[str(c),str(d),str(b),str(a)] and v.mpv.playlist_pos==2,
                "requested order and nonzero index preserved without loading predecessors")
        require(not any(loaded in (str(c),str(d)) for _,loaded,_ in events),"no transient wrong committed file")
        require(len(commands("write-watch-later-config"))==write_count+1,"old watch-later position saved once")
        require(not finished,"switch never fires close-on-EOF from old video")
        no_contamination();require(True,"different durations remain bound to correct media snapshots")
        # Explicitly replay delayed stale notifications from the replaced
        # media while the new native entry is authoritatively active.
        v._applyProp("idle-active",True)
        v._applyProp("eof-reached",True)
        require(exact(b) and not finished,"stale idle/EOF cannot unload the new native renderer or close player")

        # Two selections in the same GUI turn, before any queued native events.
        events.clear();write_count=len(commands("write-watch-later-config"))
        require(bool(v.playList([str(c),str(a)],0)),"intermediate rapid selection accepted")
        require(bool(v.playList([str(a),str(d)],0)),"newest rapid selection accepted")
        wait(lambda:exact(a),"newest A")
        QTest.qWait(150)
        require(not any(loaded==str(c) for _,loaded,_ in events),"superseded C never committed")
        require(len(commands("write-watch-later-config"))<=write_count+1,"no watch-later write for superseded transient file")
        no_contamination();require(True,"rapid switch snapshot fence")
        events.clear();old_entry=v._entryId()
        require(bool(v.playList([str(c),str(d)],0)) and bool(v.playList([str(a),str(d)],0)),
                "rapid A to C to A same-path newest request accepted")
        wait(lambda:exact(a) and v._entryId()!=old_entry,"new entry id for A")
        QTest.qWait(120)
        require(not any(loaded==str(c) for _,loaded,_ in events),"same filename cannot certify a stale earlier entry id")
        no_contamination()

        events.clear();require(bool(v.playList([str(bad),str(d)],0)),"corrupt exact target requested")
        wait(lambda:bool(failures),"corrupt target failure")
        QTest.qWait(150)
        require(str(failures[-1])==str(bad) and not any(loaded==str(d) for _,loaded,_ in events),
                "corrupt file reports exact failure and never auto-starts sibling")

        events.clear();require(bool(v.playList([str(b),str(c)],0)),"valid target after failure accepted")
        wait(lambda:exact(b),"recovery B")
        require(bool(v.playList([str(c),str(a)],0)),"pending target before close accepted")
        v.stop()
        wait(lambda:val("idle") and not val("loadingPath"),"explicit stop during load")
        QTest.qWait(150)
        require(not val("loadedPath") and not val("loadingPath"),"stop cancels pending exact selection without stale reopen")
        require(not any(loaded==str(c) for _,loaded,_ in events),"closed pending C never committed")
        require(not finished,"explicit switch/failure/stop not mistaken for EOF")
        from PySide6.QtCore import QUrl
        require(v.localPathAvailable(str(a)) and not v.localPathAvailable(str(folder/"missing.mkv")),"known missing local target rejected at preflight")
        events.clear()
        v.openMany([QUrl.fromLocalFile(str(b)).toString()])
        wait(lambda:exact(b),"external file URL normalized")
        require(not any(loaded and loaded!=str(b) for _,loaded,_ in events),"external file URL commits only normalized selected file")
        print("TOTAL lifecycle assertions:",len(checks),flush=True)
    finally:
        v.shutdown()


if __name__=="__main__":
    app=QGuiApplication([])
    with tempfile.TemporaryDirectory(prefix="GoodMPV-switch-lifecycle-") as f:
        run(pathlib.Path(f),app)
