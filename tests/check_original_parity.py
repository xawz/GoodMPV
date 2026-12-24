"""Actual GoodMPV restoration regression: Anime4K routes/settings and subtitle folding.

A tiny silent Matroska fixture is generated from solid-colour MJPEG frames and
plain synthetic subtitle cues. No downloads, user media, profiles or network.
Only the expensive GPU shader assignment is intercepted; the actual player,
Qt shortcut handlers, settings persistence and subtitle tracks are exercised.
"""
import argparse
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import traceback
from types import SimpleNamespace

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QEvent, QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QKeyEvent, QGuiApplication
from PySide6.QtQml import QQmlExpression, qmlContext
from PySide6.QtTest import QTest

from check_ar_status_integration import walk, variant


def size_vint(n):
    for width in range(1, 9):
        if n < (1 << (7 * width)) - 1:
            return ((1 << (7 * width)) | n).to_bytes(width, "big")
    raise ValueError(n)


def ebml(key, payload):
    return bytes.fromhex(key) + size_vint(len(payload)) + payload


def number(key, n):
    return ebml(key, n.to_bytes(max(1, (n.bit_length()+7)//8), "big"))


def string(key, value):
    return ebml(key, value.encode("ascii"))


def silent_video(path):
    """Small playable MKV, generated locally without ffmpeg or music."""
    header = ebml("1a45dfa3", number("4286",1) + number("42f7",1) + number("42f2",4) +
                  number("42f3",8) + string("4282","matroska") + number("4287",4) + number("4285",2))
    width,height = 320,180
    image = QImage(width,height,QImage.Format_RGB888)
    image.fill(QColor(85,110,135))
    block = QByteArray()
    buf = QBuffer(block)
    assert buf.open(QIODevice.WriteOnly) and image.save(buf,"JPEG",75)
    buf.close()
    frame = bytes(block)
    assert frame[:2] == b"\xff\xd8"

    # Matroska V_MS/VFW/FOURCC MJPG, with standard BITMAPINFOHEADER codec
    # private data. Subtitle track numbers are separate from mpv track IDs.
    private = struct.pack("<IiiHH4sIiiII",40,width,height,1,24,b"MJPG",0,0,0,0,0)
    video = ebml("ae",number("d7",1)+number("73c5",1)+number("83",1)+number("9c",0)+
                 number("23e383",500_000_000) + string("86","V_MS/VFW/FOURCC") +
                 ebml("63a2",private)+ebml("e0",number("b0",width)+number("ba",height)))
    labels = ("Arabic","English","Japanese","French","German","Unknown")
    langs = ("ara","eng","jpn","fre","ger","und")
    subtitles = b""
    for no,(label,lang) in enumerate(zip(labels,langs),2):
        subtitles += ebml("ae",number("d7",no)+number("73c5",no)+number("83",17)+number("9c",0)+
                          number("88",0)+string("86","S_TEXT/UTF8")+string("22b59c",lang)+
                          string("536e",label+" fixture"))
    tracks = ebml("1654ae6b",video+subtitles)
    duration_ms = 60000
    info = ebml("1549a966",number("2ad7b1",1_000_000)+ebml("4489",struct.pack(">d",float(duration_ms)))+
                string("4d80","GoodMPV synthetic regression")+string("5741","GoodMPV synthetic regression"))

    def record(track, delta, payload, keyframe=False):
        return bytes((0x80|track,))+struct.pack(">hB",delta,0x80 if keyframe else 0)+payload

    chunks = []
    for at in range(0,duration_ms,10000):
        elems = [number("e7",at)]
        if at == 0:
            for no,label in enumerate(labels,2):
                elems.append(ebml("a0",ebml("a1",record(no,0,(label+" fixture").encode())) + number("9b",8000)))
        for delta in range(0,10000,500):
            elems.append(ebml("a3",record(1,delta,frame,True)))
        chunks.append(ebml("1f43b675",b"".join(elems)))
    path.write_bytes(header+ebml("18538067",info+tracks+b"".join(chunks)))


def run(args, base):
    anime_dir = base / "Anime"
    anime_dir.mkdir()
    sample = anime_dir / "Synthetic Anime.S01E01.mkv"
    silent_video(sample)
    external = base / "external-fixture.srt"
    external.write_text("1\n00:00:00,000 --> 00:00:06,000\nExternal synthetic fixture\n",encoding="utf-8")
    os.environ.update(GOODMPV_HOME=str(base),GOODMPV_SELFTEST=str(base),GOODMPV_NOFOCUS="1",
                      GOODMPV_ONEWINDOW="1" if args.one_window else "0",GOODMPV_TESTSCREEN=args.screen)
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from goodmpv import paths, console, anime4k
    from goodmpv.version import VERSION
    (base/"settings.json").write_text(json.dumps(dict(
        firstRun=False,seenVersion=VERSION,autoUpdate=False,autoScan=False,posters=False,
        ssAuto=False,ssSync="Off",ssSave=False,subLang="Arabic",vol=0,remVol=False,
        hideDelay="Never",leftClickKeys=True,scrollKeys=True,kPlay=["Space","MouseRight"],
        kVolUp=["Up","MouseRight+WheelUp"],kVolDown=["Down","MouseRight+WheelDown"],
        kChapPrev=["PgUp"],kChapNext=["PgDown"]
    )),encoding="utf-8")
    if args.lib_dir:
        paths.LIB=str(Path(args.lib_dir).resolve())
    import urllib.request
    unexpected = []
    def no_network(*a,**kw):
        unexpected.append(True)
        raise AssertionError("real network forbidden")
    urllib.request.urlopen = no_network
    console._real_urlopen=no_network
    sys.argv=["main.py",str(sample)]
    import main
    failures,passed=[],[]

    def require(condition,label):
        assert condition,label
        passed.append(label)
        print("PASS:",label,flush=True)

    def selftest(engine,_):
        root=engine.rootObjects()[0]
        p=root.findChild(main.MpvItem)
        h=main.player.HOST
        ctx=engine.rootContext()
        st=ctx.contextProperty("settings")
        a4=ctx.contextProperty("anime4k")
        writes=[]

        class ShaderProxy:
            def _get_property(self,name):
                return p.mpv._get_property(name)
            def __setitem__(self,name,value):
                assert name=="glsl-shaders",name
                writes.append(tuple(value))

        def named(name):
            return next((i for i in walk(root.contentItem()) if i.objectName()==name),None)

        def expr(item,code):
            e=QQmlExpression(qmlContext(item),item,code)
            v=e.evaluate()
            assert not e.hasError(),e.error().toString()
            return variant(v[0] if isinstance(v,tuple) else v)

        def wait(predicate,label,n=80):
            for _ in range(n):
                if predicate(): return
                yield 100
            raise AssertionError("timeout "+label)

        def cmd(command):
            root.setProperty("selftestCmd",command)

        def setting_row(key):
            for item in walk(root.contentItem()):
                if item.metaObject().indexOfProperty("row")<0:continue
                row=variant(item.property("row"))
                if isinstance(row,dict) and row.get("key")==key:
                    return item
            return None

        def key(key,mod=Qt.NoModifier):
            QTest.keyClick(root,key,mod)

        def primary(tid):
            item=named("subtitleTrackPrimary-"+str(tid))
            return item is not None and item.isVisible()

        def other(tid):
            item=named("subtitleTrackOther-"+str(tid))
            return item is not None and item.isVisible()

        def sub_model():
            return {int(t["id"]):t for t in variant(p.property("subTracks"))}

        def raw_subs():
            return [t for t in p.mpv._get_property("track-list") or [] if t.get("type")=="sub"]

        def toggle_other():
            it=named("subtitleOtherLanguagesToggle")
            assert it is not None and it.isVisible()
            before=it.property("expanded")
            QTest.mouseClick(root,Qt.LeftButton,Qt.NoModifier,it.mapToScene(QPointF(it.width()/2,it.height()/2)).toPoint())
            if it.property("expanded")==before:
                area=next(i for i in it.childItems() if "MouseArea" in i.metaObject().className())
                expr(area,"clicked(null)")
            assert it.property("expanded") != before

        def verify_shader(mode,quality):
            expected=tuple(anime4k.shaders(mode,quality))
            assert tuple(getattr(a4,"_on",()) or ())==(mode,quality), (getattr(a4,"_on",None),mode,quality)
            assert writes and writes[-1]==expected and all(Path(x).is_file() for x in expected), (writes[-1] if writes else None,expected)
            assert a4.property("active")

        def checks():
            require(h.oneWindow==args.one_window and p is not None and a4 is not None,
                    "actual app and restored Anime4K context in requested overlay mode")
            yield from wait(lambda:not p.property("idle") and bool(p.mpv._get_property("video-params") or {}),"synthetic video opens")
            require(getattr(a4,"_p",None) is p,"actual Anime4K controller attached to original player")
            assert p.mpv._get_property("video-params").get("h")==180
            p.setPaused(True)
            a4._p=SimpleNamespace(mpv=ShaderProxy())
            require(st.get("a4k")=="Off" and st.get("a4kMode")=="Automatic" and st.get("a4kQ")=="High",
                    "original Anime4K defaults restored")
            expected_keys={"Ctrl+A":"kAnime4K","Ctrl+Shift+A":"kAnime4KMode",
                           **{f"Ctrl+{i}":f"kA4k_{s}" for i,s in enumerate(("A","B","C","AA","BB","CA"),1)}}
            km=variant(root.property("keymap"))
            require(all(km.get(k)==v for k,v in expected_keys.items()),"all eight original Anime4K key mappings restored")
            require(km.get("Space")==km.get("MouseRight")=="kPlay" and km.get("MouseRight+WheelUp")=="kVolUp"
                    and km.get("MouseRight+WheelDown")=="kVolDown" and km.get("MouseBack")=="kBack",
                    "modern RMB, held-wheel and navigation bindings remain unchanged")

            # Real generated SettingsPanel rows and their setv() callback use
            # the normal transaction: cancel rolls back, Done commits.
            cmd("settings");cmd("tab:video")
            yield from wait(lambda:all(setting_row(k) is not None for k in ("a4k","a4kMode","a4kQ")),"Video settings rows")
            settings_row_q=setting_row("a4kQ")
            require(settings_row_q is not None and setting_row("a4kMode") is not None,
                    "actual Anime4K Video settings rows render")
            expr(settings_row_q,'setv("Fast")')
            expr(setting_row("a4k"),'setv("Always")')
            cmd("cancel")
            yield from wait(lambda:not root.property("settingsOpen"),"cancel closes settings")
            require(st.get("a4k")=="Off" and st.get("a4kQ")=="High","Settings Cancel restores Anime4K settings")
            cmd("settings");cmd("tab:video")
            yield from wait(lambda:setting_row("a4kQ") is not None,"reopen Video")
            expr(setting_row("a4kQ"),'setv("Fast")')
            cmd("done")
            yield from wait(lambda:not root.property("settingsOpen"),"Done closes")
            require(st.get("a4kQ")=="Fast" and json.loads((base/"settings.json").read_text(encoding="utf-8"))["a4kQ"]=="Fast",
                    "Anime4K quality change applies and persists in isolated settings")
            cmd("settings");cmd("tab:keys")
            yield from wait(lambda:named("shortcutAdd-kAnime4K") is not None and named("shortcutAdd-kA4k_CA") is not None,"restored shortcut rows")
            require(True,"actual Settings Shortcuts has Anime4K toggle and six preset rows")
            cmd("done")
            yield 150

            # Actual QML key route, real controller decisions, expensive
            # GPU shader property intercepted only; every named file must exist.
            for i,mode in enumerate(("A","B","C","A+A","B+B","C+A"),1):
                key(getattr(Qt,"Key_"+str(i)),Qt.ControlModifier)
                yield 90
                verify_shader(mode,"Fast")
            require(True,"all six Ctrl+number app shortcuts apply original ordered valid shader presets")
            last=len(writes)
            event=QKeyEvent(QEvent.KeyPress,Qt.Key_6,Qt.ControlModifier,"6",True,2)
            QGuiApplication.sendEvent(root,event)
            yield 100
            require(a4.property("active") and len(writes)==last,"held Anime4K key auto-repeat does not toggle or reapply")
            key(Qt.Key_6,Qt.ControlModifier)
            yield 100
            require(not a4.property("active") and writes[-1]==(),"pressing active preset again turns Anime4K off")

            st.set("kAnime4K",["Ctrl+Shift+J"])
            yield 100
            key(Qt.Key_A,Qt.ControlModifier)
            yield 100
            require(not a4.property("active"),"removed original toggle key no longer triggers")
            key(Qt.Key_J,Qt.ControlModifier|Qt.ShiftModifier)
            yield 100
            verify_shader("C+A","Fast")
            key(Qt.Key_A,Qt.ControlModifier|Qt.ShiftModifier)
            yield 100
            verify_shader("C","Fast") # Automatic, real 180p fixture
            profile=json.loads((base/"settings.json").read_text(encoding="utf-8"))
            require(profile.get("kAnime4K")==["Ctrl+Shift+J"] and profile.get("a4kShows"),
                    "rebinding and remembered per-show Anime4K choice persist through real shortcut route")
            before=p.property("paused")
            key(Qt.Key_Space)
            yield from wait(lambda:p.property("paused")!=before,"modern Space playback")
            require(True,"modern Space playback still dispatches beside restored shortcuts")
            p.setPaused(True)

            # Real six embedded Matroska subtitle tracks, plus one actual
            # externally loaded SRT; no fake track classifications.
            yield from wait(lambda:len(raw_subs())==6,"embedded subtitle tracks")
            ids={t.get("title","").split(" fixture")[0]:int(t["id"]) for t in raw_subs()}
            assert set(ids)=={"Arabic","English","Japanese","French","German","Unknown"},ids
            p.mpv.command("sub-add",str(external),"auto")
            yield from wait(lambda:len(raw_subs())==7,"external subtitle track")
            ext=next(int(t["id"]) for t in raw_subs() if t.get("external"))
            p.setSubTrack(ids["Japanese"])
            yield from wait(lambda:sub_model().get(ids["Japanese"],{}).get("selected"),"selected other-language track")
            primary_ids={ids["Arabic"],ids["English"],ids["Japanese"],ext}
            all_ids=set(ids.values())|{ext}
            require({i for i,t in sub_model().items() if t.get("mine")}==primary_ids,
                    "actual track model keeps preferred, English, selected and external tracks primary")
            cmd("subs")
            yield from wait(lambda:named("subtitleTrackMenu") is not None and named("subtitleTrackMenu").isVisible(),"subtitle menu")
            fold=named("subtitleOtherLanguagesToggle")
            require(fold is not None and fold.property("otherCount")==3 and not fold.property("expanded")
                    and all(primary(i) for i in primary_ids) and all(not other(i) and not primary(i) for i in all_ids-primary_ids),
                    "subtitle menu folds the three nonpreferred unselected embedded languages")
            toggle_other()
            yield 120
            require(all(other(i) for i in all_ids-primary_ids) and fold.property("expanded"),
                    "actual Other languages expansion reveals every folded subtitle track")
            french=named("subtitleTrackOther-"+str(ids["French"]))
            assert french is not None and french.isVisible()
            QTest.mouseClick(root,Qt.LeftButton,Qt.NoModifier,
                             french.mapToScene(QPointF(french.width()/2,french.height()/2)).toPoint())
            if not sub_model().get(ids["French"],{}).get("selected"):
                expr(french,"picked()")
            yield from wait(lambda:sub_model().get(ids["French"],{}).get("selected"),"select expanded French track")
            primary_ids={ids["Arabic"],ids["English"],ids["French"],ext}
            require(all(primary(i) for i in primary_ids) and other(ids["Japanese"]),
                    "choosing a folded language promotes selected track and folds previously selected track")
            cmd("close");yield 100;cmd("subs")
            yield from wait(lambda:named("subtitleTrackMenu").isVisible(),"reopen subtitles")
            require(not named("subtitleOtherLanguagesToggle").property("expanded") and all(not other(i) for i in all_ids-primary_ids),
                    "closing/reopening subtitle menu resets to folded view")
            st.set("subLang","German")
            yield from wait(lambda:sub_model().get(ids["German"],{}).get("mine"),"preference invalidates track cache")
            expected={ids["English"],ids["German"],ext}|{i for i,t in sub_model().items() if t.get("selected")}
            require({i for i,t in sub_model().items() if t.get("mine")}==expected
                    and all(primary(i) for i in expected) and not named("subtitleOtherLanguagesToggle").property("expanded"),
                    "preferred-language change updates actual track model and collapsed UI without reopening file")
            require(not unexpected,"no external network or real provider data")

        seq=checks()
        def step():
            try:
                QTimer.singleShot(max(0,next(seq)),step)
            except StopIteration:h.close()
            except Exception:
                failures.append(traceback.format_exc())
                print(failures[-1],flush=True)
                h.close()
        QTimer.singleShot(1300,step)

    main._selftest=selftest
    rc=main.main()
    print(f"{len(passed)} restored-original feature assertions passed",flush=True)
    return int(bool(rc or failures or not passed))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screen",required=True)
    parser.add_argument("--one-window",action="store_true")
    parser.add_argument("--lib-dir")
    parser.add_argument("--fixture-only",action="store_true")
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="goodmpv-original-parity-",ignore_cleanup_errors=True) as folder:
        base=Path(folder)
        if args.fixture_only:
            sample=base/"synthetic.mkv"
            silent_video(sample)
            print("Synthetic MKV fixture written, bytes:",sample.stat().st_size)
        else:
            sys.exit(run(args,base))

