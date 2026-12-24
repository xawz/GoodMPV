"""Real GoodMPV/libmpv subtitle appearance regression on generated silent clips.

Conflicting ASS/SSA style + inline tags, embedded ASS and clean SRT and
logical Unicode Arabic only. Uses isolated profile and native screenshots of
our own rendered synthetic frames, not desktop captures or real media.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import traceback

from PySide6.QtCore import QByteArray,QBuffer,QIODevice,QTimer
from PySide6.QtGui import QColor,QImage
from check_original_parity import ebml,number,string

ARABIC="\u0628\u0628\u0628\u0628 123"
JOINED="\u0628\u0628\u0628\u0628"
UNJOINED="\u0628\u200c\u0628\u200c\u0628\u200c\u0628"
LATIN="Synthetic Latin ABC"
TAGS=r"{\fnCourier New\fs84\1c&H0000FF&\bord8\shad5\an7\pos(30,45)\frz15\fscx180\fscy140\fsp8}"
ASS_HEADER="""[Script Info]
Title: Synthetic adversarial styled subtitles
ScriptType: v4.00+
PlayResX: 960
PlayResY: 540
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Fancy,Courier New,90,&H000000FF,&H000000FF,&H0000FF00,&H00FF0000,-1,-1,0,0,160,120,9,0,1,9,6,7,40,40,30,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

def write_files(base):
    external=base/"styled.ass";ssa=base/"styled.ssa";plain=base/"plain.srt"
    joined=base/"joined.srt";unjoined=base/"unjoined.srt"
    external.write_text(ASS_HEADER+
        f"Dialogue: 0,0:00:00.00,0:00:14.00,Fancy,,0,0,0,,{TAGS}{ARABIC}\n"+
        f"Dialogue: 0,0:00:15.00,0:00:29.00,Fancy,,0,0,0,,{TAGS}{LATIN}\n",encoding="utf-8")
    # Legacy SSA v4.00; distinct inline styles intentionally still conflict.
    ssa.write_text("""[Script Info]
ScriptType: v4.00
PlayResX: 960
PlayResY: 540

[V4 Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, TertiaryColour, BackColour, Bold, Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, AlphaLevel, Encoding
Style: Fancy,Courier New,90,255,255,65280,16711680,-1,-1,1,9,6,5,40,40,30,0,1

[Events]
Format: Marked, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""+f"Dialogue: Marked=0,0:00:00.00,0:00:14.00,Fancy,,0,0,0,,{TAGS}{ARABIC}\n",
        encoding="utf-8")
    def srt(path,text,second=""):
        path.write_text(f"1\n00:00:00,000 --> 00:00:14,000\n{text}\n\n"+
                        (f"2\n00:00:15,000 --> 00:00:29,000\n{second}\n\n" if second else ""),
                        encoding="utf-8")
    srt(plain,ARABIC,LATIN);srt(joined,JOINED);srt(unjoined,UNJOINED)
    return external,ssa,plain,joined,unjoined


def embedded_fixture(path):
    """30-second visual-only MJPEG Matroska with an embedded styled text track."""
    w,h=960,540
    im=QImage(w,h,QImage.Format_RGB888);im.fill(QColor(45,75,110))
    data=QByteArray();buf=QBuffer(data)
    assert buf.open(QIODevice.WriteOnly) and im.save(buf,"JPEG",80);buf.close()
    frame=bytes(data)
    header=ebml("1a45dfa3",number("4286",1)+number("42f7",1)+number("42f2",4)+number("42f3",8)
                +string("4282","matroska")+number("4287",4)+number("4285",2))
    private=struct.pack("<IiiHH4sIiiII",40,w,h,1,24,b"MJPG",0,0,0,0,0)
    vid=ebml("ae",number("d7",1)+number("73c5",1)+number("83",1)+number("9c",0)
            +number("23e383",500_000_000)+string("86","V_MS/VFW/FOURCC")
            +ebml("63a2",private)+ebml("e0",number("b0",w)+number("ba",h)))
    sub=ebml("ae",number("d7",2)+number("73c5",2)+number("83",17)+number("9c",0)+number("88",0)
            +string("86","S_TEXT/ASS")+string("22b59c","ara")+string("536e","Styled Arabic fixture")
            +ebml("63a2",ASS_HEADER.encode("utf-8")))
    info=ebml("1549a966",number("2ad7b1",1_000_000)+ebml("4489",struct.pack(">d",30000.0))
              +string("4d80","Synthetic test")+string("5741","Synthetic test"))
    def block(n,d,p,video=False):
        return bytes((0x80|n,))+struct.pack(">hB",d,0x80 if video else 0)+p
    clusters=[]
    for at in range(0,30000,5000):
        items=[number("e7",at)]
        if at in (0,15000):
            text=ARABIC if at==0 else LATIN
            packet=(f"{0 if at==0 else 1},0,Fancy,,0,0,0,,{TAGS}{text}").encode("utf-8")
            items.append(ebml("a0",ebml("a1",block(2,0,packet))+number("9b",14000)))
        for delta in range(0,5000,500):items.append(ebml("a3",block(1,delta,frame,True)))
        clusters.append(ebml("1f43b675",b"".join(items)))
    path.write_bytes(header+ebml("18538067",info+ebml("1654ae6b",vid+sub)+b"".join(clusters)))


def metrics(im,kind="yellow"):
    """Find actual native glyph fill, outline, and authored red pixels."""
    im=im.convertToFormat(QImage.Format_RGB888);w,h=im.width(),im.height()
    data=im.constBits();stride=im.bytesPerLine();pixels=set();red=dark=0
    for y in range(h):
        row=data[y*stride:y*stride+3*w]
        for x in range(w):
            r,g,b=row[3*x],row[3*x+1],row[3*x+2]
            if r>155 and g<100 and b<100:red+=1
            if r<28 and g<28 and b<28:dark+=1
            vivid=(r>180 and g>140 and b<145) if kind=="yellow" else (r>160 and g>190 and b>205 and b>=r+18)
            if vivid:pixels.add((x,y))
    if not pixels:return dict(w=w,h=h,red=red,dark=dark,area=0,box=None,spans=[],points=pixels)
    xs=[x for x,y in pixels];ys=[y for x,y in pixels]
    pending=pixels.copy();components=[]
    while pending:
        start=pending.pop();q=[start];xx=[start[0]];area=0
        while q:
            x,y=q.pop();area+=1;xx.append(x)
            for a in (-1,0,1):
                for b in (-1,0,1):
                    p=(x+a,y+b)
                    if p in pending:pending.remove(p);q.append(p)
        components.append((max(xx)-min(xx)+1,min(xx),max(xx),area))
    components.sort(reverse=True)
    return dict(w=w,h=h,red=red,dark=dark,area=len(pixels),
                box=(min(xs),min(ys),max(xs)+1,max(ys)+1),spans=components,points=pixels)


def width(m):return m["box"][2]-m["box"][0]
def height(m):return m["box"][3]-m["box"][1]
def summary(m):return {k:m[k] for k in ("w","h","box","area","red","dark")} | {"components":m["spans"][:5]}


def run(args,base):
    video=base/"sample.mkv";embedded_fixture(video)
    external,ssa,plain,joined,unjoined=write_files(base)
    hashes={p:hashlib.sha256(p.read_bytes()).hexdigest() for p in (video,external,ssa,plain,joined,unjoined)}
    os.environ.update(GOODMPV_HOME=str(base),GOODMPV_SELFTEST=str(base),GOODMPV_NOFOCUS="1",
                      GOODMPV_ONEWINDOW="1" if args.one_window else "0",GOODMPV_TESTSCREEN=args.screen)
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from goodmpv import paths,console
    from goodmpv.version import VERSION
    (base/"settings.json").write_text(json.dumps(dict(firstRun=False,seenVersion=VERSION,
        autoScan=False,autoUpdate=False,posters=False,ssAuto=False,ssSync="Off",ssSave=False,
        subLang="Arabic",vol=0,remVol=False,hideDelay="Never",startFull=False,onTop="Never",
        extLoad="Off",resume=False,winSize="Remember last size",font="Arial",
        subSize=100,subColor="#FFE45C",outline=1,shadow=False,subPos=4,
        assStyle="Keep original")),encoding="utf-8")
    if args.lib_dir:paths.LIB=str(Path(args.lib_dir).resolve())
    bad=[]
    import urllib.request
    def no_network(*a,**kw):bad.append(True);raise AssertionError("real network forbidden")
    urllib.request.urlopen=console._real_urlopen=no_network
    sys.argv=["main.py",str(video)]
    import main
    passed,failed=[],[]
    def require(ok,label):
        assert ok,label
        passed.append(label);print("PASS:",label,flush=True)
    def selftest(engine,_):
        root=engine.rootObjects()[0];host=main.player.HOST;p=root.findChild(main.MpvItem)
        st=engine.rootContext().contextProperty("settings")
        def prop(k):return p.mpv._get_property(k)
        def wait(pred,label,n=90):
            for _ in range(n):
                if pred():return
                yield 60
            raise AssertionError(f"timeout {label}: track={prop('sid')} text={prop('sub-text')!r}")
        def cue(text):
            return str(prop("sub-text") or "").strip()==text
        def seek_to(seconds,text):
            p.seekTo(seconds)
            yield from wait(lambda:p.syncReady() and cue(text),"cue at "+str(seconds))
            yield 160
        def add(path,text):
            p.addSubFile(str(path))
            yield from wait(lambda:any(t.get("selected") and t.get("external")
                                      and Path(str(t.get("external-filename",""))).name==path.name
                                      for t in prop("track-list") or []) and cue(text),"actual external "+path.name)
            yield 170
        def snap(name,kind="yellow"):
            im=p.grabFrame()
            assert im is not None and not im.isNull(),"mpv rendered screenshot missing"
            if args.evidence_dir:
                Path(args.evidence_dir).mkdir(parents=True,exist_ok=True)
                assert im.save(str(Path(args.evidence_dir)/(("one-" if args.one_window else "two-")+name+".png")))
            m=metrics(im,kind);print(name,summary(m),flush=True)
            return m
        def looks_like(a,b):
            assert a["box"] and b["box"],(summary(a),summary(b))
            return a["red"]<10 and b["red"]<10 and abs(width(a)-width(b))<=max(8,.12*width(b)) and abs(height(a)-height(b))<=max(5,.12*height(b)) and abs(a["box"][1]-b["box"][1])<12 and abs((a["box"][0]+a["box"][2])-(b["box"][0]+b["box"][2]))<18
        def checks():
            assert host.oneWindow==args.one_window
            yield from wait(lambda:p.syncReady(),"actual silent libmpv playback")
            p.setPaused(True);p.seekTo(1.)
            yield from wait(lambda:p.syncPaused(),"native paused")
            tracks=prop("track-list") or []
            sid=next(int(t["id"]) for t in tracks if t.get("type")=="sub" and not t.get("external"))
            p.setSubTrack(sid)
            yield from seek_to(1.,ARABIC)
            require(prop("sub-ass-override")=="strip" and prop("sub-shaper")=="complex"
                    and prop("embeddedfonts") in (False,"no"),
                    "legacy saved original styling cannot override universal strip/complex/embedded fonts disabled")
            actual_srtfont=prop("sub-font")
            require(actual_srtfont=="Arial" and abs(float(prop("sub-scale"))-1)<.001,
                    "user font and scale are native options before track selection")
            e=snap("embedded-arabic")
            require(e["area"]>70 and e["red"]<10 and e["box"][1]>.63*e["h"],
                    "embedded ASS renders selected yellow Arabic at bottom, not authored red tilted top")
            yield from add(external,ARABIC);ext=snap("external-ass-arabic")
            yield from add(plain,ARABIC);srt=snap("srt-arabic")
            require(looks_like(e,srt) and looks_like(ext,srt),
                    "embedded and external adversarial ASS use same visual geometry and yellow fill as clean SRT")
            require(srt["spans"][0][1]>srt["box"][0]+.28*width(srt),
                    "mixed Arabic-digits actual RTL: connected Arabic glyph run to right of western digits")
            yield from add(ssa,ARABIC);legacy=snap("external-ssa-arabic")
            require(looks_like(legacy,srt),"legacy external SSA also uses selected style and geometry")

            # Compare Latin cue independently; no assumption about Arabic font fallback.
            yield from add(external,ARABIC);yield from seek_to(18.,LATIN);la=snap("ass-latin")
            p.addSubFile(str(plain));yield from wait(lambda:cue(LATIN) and prop("sid") is not None,"Latin SRT");yield 170
            ls=snap("srt-latin")
            require(looks_like(la,ls),"ordinary Latin ASS and SRT glyph geometry matches despite hostile inline tags")

            # Actual live edits of all appearance options, with the existing
            # selected ASS track; no subtitle file or timing manipulation.
            p.addSubFile(str(external));yield 200
            start=snap("before-live-ass")
            active=prop("sid");st.set("subColor","#9EE7FF");st.set("subSize",150);st.set("subPos",18)
            yield 400
            larger=snap("live-color-size-position","cyan")
            require(larger["area"]>start["area"]*1.30 and height(larger)>height(start)*1.20
                    and larger["box"][3]<start["box"][3]-20 and larger["red"]<10,
                    "live selected ASS changes to cyan, larger glyphs and elevated bottom position")
            st.set("font","Courier New");yield 360
            newfont=snap("live-font","cyan")
            require(prop("sub-font")=="Courier New" and newfont["points"]!=larger["points"]
                    and abs(width(newfont)-width(larger))>3,
                    "live selected ASS renders a genuinely different user-selected font")
            st.set("outline",5);st.set("shadow",True);yield 360
            outlined=snap("live-outline-shadow","cyan")
            require(float(prop("sub-outline-size"))==5 and float(prop("sub-shadow-offset"))>0
                    and outlined["dark"]>newfont["dark"]+30,
                    "live selected ASS applies thicker dark outline and shadow in actual native frame")
            require(prop("sid")==active and cue(LATIN),"live style changes preserve selected track and timing")
            # Restore and verify logical character shaping relative to a control
            # with deliberate ZWNJ; never introduce presentation forms or reverse text.
            for key,val in dict(font="Arial",subSize=100,subColor="#FFE45C",outline=1,shadow=False,subPos=4).items():st.set(key,val)
            yield from seek_to(1.,ARABIC)
            yield from add(joined,JOINED);j=snap("arabic-joined")
            yield from add(unjoined,UNJOINED);u=snap("arabic-deliberately-unjoined")
            require(j["spans"] and u["spans"] and j["spans"][0][0]>1.8*u["spans"][0][0]
                    and width(j)<width(u),"actual joined Arabic run has continuous baseline, distinct from explicit ZWNJ-separated control")
            # Real reload, embedded track plus native options remains enforced.
            p.open(str(video));yield from wait(lambda:p.syncReady() and any(t.get("type")=="sub" and not t.get("external") for t in prop("track-list") or []),"actual file reload")
            p.setPaused(True)
            sid=next(int(t["id"]) for t in prop("track-list") or [] if t.get("type")=="sub" and not t.get("external"))
            p.setSubTrack(sid);yield from seek_to(1.,ARABIC)
            again=snap("embedded-reload")
            require(prop("sub-ass-override")=="strip" and looks_like(again,srt),
                    "real reload retains forced user styling and complex logical Arabic rendering")
            require(all(hashlib.sha256(x.read_bytes()).hexdigest()==digest for x,digest in hashes.items())
                    and not bad,"source media and every subtitle byte unchanged, no real provider or network")
        gen=checks()
        def step():
            try:QTimer.singleShot(max(0,next(gen)),step)
            except StopIteration:host.close()
            except Exception:failed.append(traceback.format_exc());print(failed[-1],flush=True);host.close()
        QTimer.singleShot(1000,step)
    main._selftest=selftest
    rc=main.main();print(f"{len(passed)} actual native subtitle style checks passed",flush=True)
    return int(bool(rc or failed or not passed))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screen",required=True);parser.add_argument("--one-window",action="store_true")
    parser.add_argument("--lib-dir");parser.add_argument("--evidence-dir")
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="goodmpv-subtitle-style-",ignore_cleanup_errors=True) as folder:
        sys.exit(run(args,Path(folder)))
