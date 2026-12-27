"""Actual GoodMPV Console QML quota rows, through main.main without live HTTP."""
import json
import os
from pathlib import Path
import sys
import tempfile
import traceback
import urllib.request
from unittest.mock import patch

os.environ.update(QT_QPA_PLATFORM="offscreen", GOODMPV_QUICKAPI="software", GOODMPV_NOFOCUS="1",
                  QT_QUICK_CONTROLS_STYLE="Basic", GOODMPV_ONEWINDOW="1")
os.environ.pop("GOODMPV_TESTSCREEN",None)
os.environ.setdefault("QT_QPA_FONTDIR",str(Path(os.environ["WINDIR"])/"Fonts"))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import Qt,QTimer,QUrl
from PySide6.QtGui import QGuiApplication,QWindow
from PySide6.QtTest import QTest
from PySide6.QtNetwork import QNetworkRequest
from check_ar_status_integration import walk,variant
from goodmpv.version import VERSION

CID,TOKEN="synthetic-quota-cid","synthetic-quota-token"


def run(base,lib_dir):
    os.environ.update(GOODMPV_HOME=str(base),GOODMPV_SELFTEST=str(base))
    from goodmpv import console,library,netcache,paths,simkl
    paths.LIB=str(Path(lib_dir).resolve())
    media=base/"media";media.mkdir()
    cfg=dict(firstRun=False,seenVersion=VERSION,libPath=str(media),autoScan=False,autoUpdate=False,
             posters=False,ssAuto=False,ssKey="",ssSync="Off",ssSave=False,subLang="Off",skAuto=False,skLib=False,
             vol=0,startFull=False,onTop="Never",winW=1440,winH=850,oneWindow=True)
    (base/"settings.json").write_text(json.dumps(cfg),encoding="utf-8")
    unexpected=[];failures=[];checks=[]
    def no_network(*a,**kw):
        unexpected.append("urllib");raise AssertionError("External network not allowed in quota QA")
    original=netcache._Manager.createRequest
    def qreq(obj,op,request,data=None):
        if request.url().scheme() in ("http","https"):
            unexpected.append("Qt");request=QNetworkRequest(request);request.setUrl(QUrl.fromLocalFile(str(base/"blocked")))
        return original(obj,op,request,data)
    sys.argv=["main.py"]
    import main
    activate=QWindow.requestActivate
    class NullOutputs(main.player.mpv.MPV):
        def __init__(self,*a,**kw):
            kw.pop("wid",None);kw.update(vo="null",ao="null",hwdec="no");super().__init__(*a,**kw)
    class OffscreenHost(main.Host):
        def showEvent(self,ev):pass
        def _taskbar(self):return None
        def _updateFullscreenZOrder(self,*a,**kw):pass
        def attach(self,overlay):assert QGuiApplication.platformName()=="offscreen";self._overlay=overlay;overlay.resize(1440,850);activate(overlay)
    def require(ok,label):
        if not ok:raise AssertionError(label)
        checks.append(label);print("PASS:",label,flush=True)
    class Response:
        status=200
        def __init__(self,remaining):self.headers={"X-RateLimit-Limit":"1000","X-RateLimit-Remaining":str(remaining)}
        def read(self):return b'{"all":"synthetic"}'
        def __enter__(self):return self
        def __exit__(self,*a):pass
    def selftest(engine,_):
        root=engine.rootObjects()[0];ctx=engine.rootContext();logs=ctx.contextProperty("logs");st=ctx.contextProperty("settings");sk=ctx.contextProperty("simkl")
        sk._bg=lambda *_:None
        def rows():return {(g,k):v for g,k,v in variant(logs.property("stats"))}
        def qml_values():return {str(i.property("text")) for i in walk(root.contentItem()) if i.objectName()=="consoleStatValue"}
        def cases():
            QTest.keyClick(root,Qt.Key_QuoteLeft);yield 300
            require(root.property("consoleOpen"),"actual console shortcut opened")
            require(any(i.objectName()=="consoleStatsPane" for i in walk(root.contentItem())),"actual QML stats pane")
            initial=rows()
            require(all(initial["Simkl allowance",k]=="Unknown" for k in ("Remaining","Daily limit","Reset in")),"missing provider headers displayed as Unknown")
            require("Unknown" in qml_values(),"actual QML values include Unknown")
            st.set("skClient",CID);st.set("simklToken",TOKEN)
            with patch.object(urllib.request,"urlopen",return_value=Response(317)) as req:
                simkl._request("GET","/sync/activities",CID,TOKEN)
                require(req.call_count==1,"one mocked normal response, no quota probe")
            yield 1200
            r=rows();require(r["Simkl allowance","Remaining"]=="317" and r["Simkl allowance","Daily limit"]=="1000" and r["Simkl allowance","Reset in"]!="Unknown","actual reported allowance and named-zone countdown")
            require({"317","1000"}<=qml_values(),"actual QML renders reported values")
            require(r["Simkl local session","Sent"]=="1","local requests separate from provider allowance")
            with patch.object(urllib.request,"urlopen",return_value=Response(0)) as req:
                simkl._request("GET","/sync/activities",CID,TOKEN)
                try:simkl._request("POST","/sync/history",CID,TOKEN,{})
                except simkl.SimklError as e:require(e.code=="user_limit_exceeded","last allowed successful response gates following write")
                else:raise AssertionError("blocked write sent")
                require(req.call_count==1,"blocked write made no HTTP request")
            yield 1200
            r=rows();require(r["Simkl allowance","Remaining"]=="0" and r["Simkl allowance","Retry in"]!="Unknown","actual zero and reset-retry displayed")
            require(r["Simkl local session","Sent"]=="2" and int(r["Simkl local session","Deferred"])>=1,"local deferred count does not inflate sent")
            require(CID not in repr(r) and TOKEN not in repr(r),"no credentials in displayed metrics")
            require(not unexpected,"no outside API or Qt traffic")
            QTest.keyClick(root,Qt.Key_Escape);yield 100
        g=cases()
        def step():
            try:QTimer.singleShot(next(g),step)
            except StopIteration:QGuiApplication.instance().quit()
            except Exception:failures.append(traceback.format_exc());print(failures[-1],flush=True);QGuiApplication.instance().quit()
        QTimer.singleShot(250,step)
    with patch.object(main,"_selftest",selftest),patch.object(main,"Host",OffscreenHost),patch.object(main.player.mpv,"MPV",NullOutputs),\
         patch.object(library.Library,"_startThumbs",lambda self:None),patch.object(library.Library,"wantStills",lambda *a:None),\
         patch.object(console,"_real_urlopen",no_network),patch.object(urllib.request,"urlopen",no_network),patch.object(netcache._Manager,"createRequest",qreq):
        rc=main.main()
    print(len(checks),"actual quota console checks passed",len(failures),"failures",flush=True)
    return int(bool(rc or failures or unexpected or not checks))

if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="GoodMPV-quota-console-qa-",ignore_cleanup_errors=True) as d:
        sys.exit(run(Path(d),sys.argv[1]))
