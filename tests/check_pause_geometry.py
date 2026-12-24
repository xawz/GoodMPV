"""Isolated actual GoodMPV playback geometry regression for pause/resume.

Real libmpv, visual-only synthetic Matroska, real Qt keyboard/button input,
Win32 physical outer/client/overlay rectangles and native topmost status.
No user profile, actual media/audio, real pointer movement or network.
"""
import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import traceback

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QEvent, QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QKeyEvent, QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtQuick import QQuickItem

from check_original_parity import ebml, number, string
from check_playback_resize import native_resize

U = ctypes.WinDLL("user32", use_last_error=True)
HWND = wintypes.HWND
for name in ("GetWindowRect", "GetClientRect"):
    fn = getattr(U, name)
    fn.argtypes = (HWND, ctypes.POINTER(wintypes.RECT))
    fn.restype = wintypes.BOOL
U.ClientToScreen.argtypes = (HWND, ctypes.POINTER(wintypes.POINT))
U.ClientToScreen.restype = wintypes.BOOL
U.GetWindowLongPtrW.argtypes = (HWND, ctypes.c_int)
U.GetWindowLongPtrW.restype = ctypes.c_ssize_t
U.GetForegroundWindow.restype = HWND
U.GetDpiForWindow.argtypes = (HWND,)
U.GetDpiForWindow.restype = wintypes.UINT


def fixture(path, width, height):
    """60s solid-colour MJPEG MKV, explicitly no audio tracks."""
    im = QImage(width, height, QImage.Format_RGB888)
    im.fill(QColor(45, 75, 110))
    data = QByteArray()
    buf = QBuffer(data)
    assert buf.open(QIODevice.WriteOnly) and im.save(buf, "JPEG", 70)
    buf.close()
    frame = bytes(data)
    header = ebml("1a45dfa3", number("4286",1)+number("42f7",1)+number("42f2",4)+number("42f3",8)
                  +string("4282","matroska")+number("4287",4)+number("4285",2))
    # Matroska V_MS/VFW/FOURCC MJPG BITMAPINFOHEADER.
    codec = struct.pack("<IiiHH4sIiiII",40,width,height,1,24,b"MJPG",0,0,0,0,0)
    track = ebml("ae",number("d7",1)+number("73c5",1)+number("83",1)+string("86","V_MS/VFW/FOURCC")
                  +ebml("63a2",codec)+ebml("e0",number("b0",width)+number("ba",height)))
    info = ebml("1549a966",number("2ad7b1",1_000_000)+ebml("4489",struct.pack(">d",60000.0))
                +string("4d80","Synthetic regression")+string("5741","Synthetic regression"))
    clusters=[]
    for at in range(0,60000,10000):
        blocks=[number("e7",at)]
        for delta in range(0,10000,500):
            blocks.append(ebml("a3",b"\x81"+struct.pack(">hB",delta,0x80)+frame))
        clusters.append(ebml("1f43b675",b"".join(blocks)))
    path.write_bytes(header+ebml("18538067",info+ebml("1654ae6b",track)+b"".join(clusters)))


def rect(h, client=False):
    rc=wintypes.RECT()
    assert (U.GetClientRect if client else U.GetWindowRect)(h,ctypes.byref(rc))
    if client:
        p=wintypes.POINT(0,0)
        assert U.ClientToScreen(h,ctypes.byref(p))
        return (p.x,p.y,p.x+rc.right-rc.left,p.y+rc.bottom-rc.top)
    return rc.left,rc.top,rc.right,rc.bottom


def shot(host,root):
    h,o=int(host.winId()),int(root.winId())
    return dict(host=rect(h),client=rect(h,True),overlay=rect(o),qt=host.geometry().getRect(),
                view=(root.width(),root.height()),hwnd=(h,o),dpi=U.GetDpiForWindow(h),
                top=bool(U.GetWindowLongPtrW(h,-20)&8),overlayTop=bool(U.GetWindowLongPtrW(o,-20)&8))


def geometry(s):
    return tuple(s[k] for k in ("host","client","overlay","qt","view","hwnd","dpi"))


def run(args,base):
    a,a2,b=base/"synthetic-a.mkv",base/"synthetic-a2.mkv",base/"synthetic-b.mkv"
    fixture(a,1280,720);a2.write_bytes(a.read_bytes());fixture(b,960,540)
    os.environ.update(GOODMPV_HOME=str(base),GOODMPV_SELFTEST=str(base),GOODMPV_NOFOCUS="1",
                      GOODMPV_ONEWINDOW="1" if args.one_window else "0",GOODMPV_TESTSCREEN=args.screen)
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from goodmpv import paths,console
    from goodmpv.version import VERSION
    (base/"settings.json").write_text(json.dumps(dict(
        firstRun=False,seenVersion=VERSION,winSize="Fit the video",winW=1280,winH=720,
        onTop="While playing",autoUpdate=False,autoScan=False,posters=False,
        ssAuto=False,ssSync="Off",ssSave=False,subLang="Off",vol=0,remVol=False,
        hideDelay="Never",startFull=False,kPlay=["Space","MouseLeft"]
    )),encoding="utf-8")
    if args.lib_dir:paths.LIB=str(Path(args.lib_dir).resolve())
    import urllib.request
    unexpected=[]
    def no_network(*a,**kw):
        unexpected.append(True)
        raise AssertionError("real network forbidden")
    urllib.request.urlopen=console._real_urlopen=no_network
    sys.argv=["main.py",str(a)]
    import main
    failed,passed,drifts=[],[],[]

    def require(cond,label):
        assert cond,label
        passed.append(label);print("PASS:",label,flush=True)

    def selftest(engine,_):
        root=engine.rootObjects()[0];host=main.player.HOST
        p=root.findChild(main.MpvItem);st=engine.rootContext().contextProperty("settings")
        print("BASELINE LOADED" if args.baseline else "FINAL LOADED",flush=True)
        def wait(pred,label,n=60):
            for _ in range(n):
                if pred():return
                yield 70
            raise AssertionError(f"timeout {label}; current={shot(host,root)} video={p.property('videoSize')}")
        def paused():return bool(p.property("paused"))
        def snapshot(label):
            s=shot(host,root)
            print(label,json.dumps(s),flush=True)
            return s
        def policy():
            return st.get("onTop")=="Always" or (st.get("onTop")=="While playing" and not paused())
        def stable(before,label):
            after=snapshot(label)
            if geometry(before)!=geometry(after):
                drifts.append((label,before,after))
                print("DRIFT:",label,tuple(after["host"][i]-before["host"][i] for i in range(4)),flush=True)
            if not args.baseline:
                require(geometry(before)==geometry(after) and after["client"]==after["overlay"]
                        and after["top"]==policy() and (args.one_window or after["overlayTop"]==policy()),label)
            return after
        def toggle(kind,label):
            root.setProperty("selftestCmd","poke")
            before=snapshot("BEFORE "+label);was=paused()
            if kind=="space":QTest.keyClick(root,Qt.Key_Space)
            elif kind=="hold":QTest.keyPress(root,Qt.Key_Space)
            elif kind=="repeat":
                QGuiApplication.sendEvent(root,QKeyEvent(QEvent.KeyPress,Qt.Key_Space,Qt.NoModifier," ",True,1))
            elif kind=="button":
                btn=root.findChild(QQuickItem,"playbackPlayPause")
                assert btn is not None and btn.isVisible()
                pt=btn.mapToScene(QPointF(btn.width()/2,btn.height()/2)).toPoint()
                QTest.mouseMove(root,pt);QTest.qWait(55)
                QTest.mouseClick(root,Qt.LeftButton,Qt.NoModifier,pt)
            elif kind=="surface":
                pt=QPointF(root.width()/2,root.height()/2).toPoint()
                QTest.mouseMove(root,pt);QTest.qWait(55)
                QTest.mouseClick(root,Qt.LeftButton,Qt.NoModifier,pt)
            yield from wait(lambda:paused()!=was,label+" actual pause state changed")
            yield 180
            stable(before,label)
        def checks():
            assert host.oneWindow==args.one_window
            yield from wait(lambda:not p.property("idle") and list(p.property("videoSize"))==[1280,720],"real visual fixture opens")
            yield 250
            require(root.size()==host.size() and not host.fullscreen,"actual silent visual playback in normal window")
            snapshot("INITIAL")
            for i in range(3):yield from toggle("space",f"Fit / While playing / Space {i+1}")
            yield from toggle("button","Fit / While playing / actual pause button")
            if args.baseline:
                require(bool(drifts),"prepatch repeated playback actions reproduce native rectangle drift")
                return
            yield from toggle("hold","held Space initial press")
            for i in range(3):yield from toggle("repeat",f"held Space auto-repeat {i+1}")
            QTest.keyRelease(root,Qt.Key_Space)
            yield from toggle("surface","Fit / While playing / video surface click")
            for top in ("Never","Always"):
                st.set("onTop",top);yield 180
                yield from toggle("space",f"Fit / {top} / Space")
                yield from toggle("button",f"Fit / {top} / pause button")
            st.set("onTop","While playing")
            native_resize(host,997,601,"left");yield 400
            require((host.width(),host.height())==(997,601),"intentional odd-sized manual resize applied")
            yield from toggle("space","Fit after manual resize / Space")
            yield from toggle("button","Fit after manual resize / pause button")
            # A genuinely new file of the very same resolution must still fit
            # once; unrelated notifications within the current file must not.
            before=shot(host,root)
            p.open(str(a2))
            yield from wait(lambda:p.property("fileName")==a2.name and list(p.property("videoSize"))==[1280,720]
                            and host.width()==1280 and host.height()==720,"new same-size file fits once")
            yield 300
            after=snapshot("Same-size new file fit")
            bc,ac=before["qt"],after["qt"]
            require(abs((bc[0]+bc[2]/2)-(ac[0]+ac[2]/2))<=.5 and abs((bc[1]+bc[3]/2)-(ac[1]+ac[3]/2))<=.5
                    and after["client"]==after["overlay"],"same-size new file refits about actual center with aligned overlay")
            yield from toggle("space","Same-size new file / Space")
            st.set("winSize","Remember last size")
            native_resize(host,900,500,"top");yield 400
            yield from toggle("space","Remember / While playing / Space")
            yield from toggle("button","Remember / While playing / pause button")
            st.set("winSize","50% of screen")
            yield from toggle("space","Screen-percentage / While playing / Space")
            st.set("winSize","Fit the video")
            before=shot(host,root)
            p.open(str(b))
            yield from wait(lambda:list(p.property("videoSize"))==[960,540] and host.width()==960 and host.height()==540,
                            "new genuine video dimensions fit once")
            yield 300
            after=snapshot("Different-size new file fit")
            bc,ac=before["qt"],after["qt"]
            require(after["client"]==after["overlay"] and abs((bc[0]+bc[2]/2)-(ac[0]+ac[2]/2))<=.5
                    and abs((bc[1]+bc[3]/2)-(ac[1]+ac[3]/2))<=.5,"new real video fits about actual center and interface aligns")
            yield from toggle("space","New dimensions / Space")
            yield from toggle("button","New dimensions / pause button")
            require(not unexpected and U.GetForegroundWindow() not in (int(host.winId()),int(root.winId())),
                    "test never activates windows or reaches real network")
        iterator=checks()
        def step():
            try:QTimer.singleShot(max(0,next(iterator)),step)
            except StopIteration:host.close()
            except Exception:
                failed.append(traceback.format_exc());print(failed[-1],flush=True);host.close()
        QTimer.singleShot(1000,step)
    main._selftest=selftest
    rc=main.main()
    print(f"{len(passed)} playback geometry assertions; {len(drifts)} drift events; baseline={args.baseline}",flush=True)
    return int(bool(rc or failed or not passed))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screen",required=True)
    parser.add_argument("--one-window",action="store_true")
    parser.add_argument("--baseline",action="store_true")
    parser.add_argument("--lib-dir")
    with tempfile.TemporaryDirectory(prefix="goodmpv-pause-geometry-",ignore_cleanup_errors=True) as folder:
        sys.exit(run(parser.parse_args(),Path(folder)))
