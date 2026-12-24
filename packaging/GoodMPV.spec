# Build:  .venv\Scripts\python -m PyInstaller packaging\GoodMPV.spec --distpath dist --workpath build
# Makes dist\GoodMPV\GoodMPV.exe: a self-contained folder (no Python needed on the other PC).
import os, re
ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
# the version Windows shows comes from goodmpv/version.py
VER = re.search(r'VERSION = "([\d.]+)"', open(os.path.join(ROOT, "goodmpv", "version.py"), encoding="utf-8").read()).group(1)
_vt = os.path.join(SPECPATH, "version.txt")
_t = open(_vt, encoding="utf-8").read()
_t = re.sub(r"(filevers|prodvers)=\([^)]*\)", lambda m: "%s=(%s, 0)" % (m.group(1), ", ".join(VER.split("."))), _t)
_t = re.sub(r"('(?:File|Product)Version', )'[^']*'", r"\1'%s'" % VER, _t)
open(_vt, "w", encoding="utf-8").write(_t)

a = Analysis(
    [os.path.join(ROOT, "main.py")],
    pathex=[ROOT],
    datas=[(os.path.join(ROOT, "qml"), "qml"), (os.path.join(ROOT, "lib"), "lib"),
           (os.path.join(ROOT, "goodmpv", "whatsnew.json"), "goodmpv"),
           (os.path.join(ROOT, "shaders"), "shaders")],
    hiddenimports=["goodmpv.library", "goodmpv.subtitles", "goodmpv.posters", "goodmpv.showinfo", "goodmpv.anime4k", "webrtcvad", "numpy",
                   "PySide6.QtSvg", "PySide6.QtQuickControls2"],
    excludes=["PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
              "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.Qt3DCore", "PySide6.QtCharts",
              "PySide6.QtDataVisualization", "PySide6.QtMultimedia", "OpenGL", "tkinter", "py_spy"],
)

# Qt modules GoodMPV never uses (the web engine alone is ~200 MB)
UNUSED = ("WebEngine", "WebView", "WebChannel", "Qt3D", "Quick3D", "QtCharts", "Qt6Charts", "QtGraphs", "Qt6Graphs",
          "QtLocation", "Qt6Location", "QtMultimedia", "Qt6Multimedia", "DataVisualization", "QtSensors", "Qt6Sensors",
          "TextToSpeech", "RemoteObjects", "Scxml", "QtTest", "Qt6Test", "Qt5Compat", "QtPositioning", "Qt6Positioning",
          "opengl32sw.dll", "Qt6Pdf", "QtPdf", "VirtualKeyboard", "Qt6Spatial", "QtSpatial")
keep = lambda toc: [e for e in toc if not any(u in e[0] for u in UNUSED)]
a.binaries = keep(a.binaries)
a.datas = keep(a.datas)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="GoodMPV", console=False,
          icon=os.path.join(SPECPATH, "GoodMPV.ico"), version=os.path.join(SPECPATH, "version.txt"), upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="GoodMPV", upx=False)
