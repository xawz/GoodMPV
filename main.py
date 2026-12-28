"""GoodMPV — a compact mpv-based player."""
import locale
import os
import sys

from goodmpv.paths import HERE, setup_data, use_lib, worker_stdout  # noqa: E402

use_lib()

# GoodMPV.exe also runs its own background helpers (thumbnails, subtitle sync): see paths.helper
if len(sys.argv) > 2 and sys.argv[1] == "--worker":
    worker_stdout()
    import importlib
    importlib.import_module(sys.argv[2]).worker(sys.argv[3:])
    sys.stdout and sys.stdout.flush()
    sys.exit(0)

if len(sys.argv) > 2 and sys.argv[1] == "--after-update":      # the version before this one is still closing
    from goodmpv.updates import wait_for
    wait_for(sys.argv[2])
    del sys.argv[1:3]

from PySide6.QtCore import QPoint, QSize  # noqa: E402
from PySide6.QtGui import QGuiApplication, QIcon, QSurfaceFormat  # noqa: E402
from PySide6.QtQml import QQmlApplicationEngine, qmlRegisterType  # noqa: E402
from PySide6.QtQuick import QQuickWindow, QSGRendererInterface  # noqa: E402

from goodmpv import player  # noqa: E402
from goodmpv.host import Host  # noqa: E402
from goodmpv.player import MpvItem  # noqa: E402
from goodmpv.settings import Settings  # noqa: E402
from goodmpv.library import Library  # noqa: E402
from goodmpv.simkl import Simkl  # noqa: E402
from goodmpv.syncplay import Syncplay  # noqa: E402
from goodmpv.subtitles import Subtitles  # noqa: E402


def _selftest(engine, out_dir):
    """Developer check: grab the window a few times and dump player state, then quit."""
    import json
    from PySide6.QtCore import QTimer
    root = engine.rootObjects()[0]
    if not os.environ.get("GOODMPV_NOFOCUS"):
        root.raise_(); root.requestActivate()
    item = root.findChild(MpvItem)
    steps = [s for s in os.environ.get("GOODMPV_STEPS", "").split(";") if s]
    import time as _t
    probe = {"last": _t.perf_counter(), "max": 0.0, "n50": 0}

    def tick():
        now = _t.perf_counter(); gap = (now - probe["last"]) * 1000; probe["last"] = now
        probe["max"] = max(probe["max"], gap)
        if gap > 50:
            probe["n50"] += 1
    pt = QTimer(root); pt.setInterval(10); pt.timeout.connect(tick); pt.start()
    _keep = [pt]

    def shot(i):
        # Screen capture, not QQuickWindow.grabWindow: that blocks on the render thread.
        if os.environ.get("GOODMPV_OWNSHOT"):        # the interface only, even when other windows cover it
            root.grabWindow().save(os.path.join(out_dir, f"shot{i}.png"))
        elif not os.environ.get("GOODMPV_NOSHOT"):
            g = root.geometry()
            root.screen().grabWindow(0, g.x(), g.y(), g.width(), g.height()).save(os.path.join(out_dir, f"shot{i}.png"))
        if os.environ.get("GOODMPV_THUMB"):           # the taskbar preview picture
            t0 = _t.perf_counter(); pic = player.HOST._picture()
            if pic is not None:
                pic.save(os.path.join(out_dir, f"thumb{i}.png"))
            print("thumb", i, None if pic is None else (pic.width(), pic.height()), round((_t.perf_counter() - t0) * 1000), "ms")
        state = {k: item.property(k) for k in ("position", "duration", "paused", "volume", "title", "idle", "zoom")}
        state["audio"] = item.property("audioTracks")
        state["subs"] = item.property("subTracks")
        state["chapters"] = len(item.property("chapters"))
        state["ui"] = {k: root.property(k) for k in ("uiShown", "openMenu", "settingsOpen", "pointerHidden", "consoleOpen")}
        state["devices"] = [d["name"] for d in item.property("audioDevices")]
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        def wr(h):
            r = wintypes.RECT(); u.GetWindowRect(wintypes.HWND(h), ctypes.byref(r)); return [r.left, r.top, r.right, r.bottom]
        oh, hh = int(root.winId()), int(player.HOST.winId())
        state["overlay"] = {"qtVisible": root.isVisible(), "win32Visible": bool(u.IsWindowVisible(wintypes.HWND(oh))), "rect": wr(oh),
                            "iconic": bool(u.IsIconic(wintypes.HWND(oh))), "owner": u.GetWindow(wintypes.HWND(oh), 4) == hh}
        state["host"] = {"rect": wr(hh), "state": int(player.HOST.windowState().value) if hasattr(player.HOST.windowState(), "value") else str(player.HOST.windowState())}
        if os.environ.get("GOODMPV_LIBRARY_TEST"):        # isolated selftest only
            lib = engine.rootContext().contextProperty("library")
            state["library"] = {"state": lib.scanState, "scanning": lib.scanning,
                                "count": len(lib._byPath)}
        if os.environ.get("GOODMPV_SEARCH_TEST"):
            from PySide6.QtCore import QObject
            hub = root.findChild(QObject, "libraryHub")
            search = engine.rootContext().contextProperty("globalSearch")
            state["search"] = {"scope": hub.property("searchScope"), "open": hub.property("searchOpen"),
                               "localHits": hub.property("localHitCount"), "online": search.state}
        if os.environ.get("GOODMPV_TASKBAR_TEST"):        # isolated selftest only
            from goodmpv.native_taskbar import taskbar_properties
            state["taskbar"] = {"host": taskbar_properties(hh), "overlay": taskbar_properties(oh)}
        a4k = engine.rootContext().contextProperty("anime4k")
        if a4k is not None:
            state["anime4k"] = {"active": a4k.property("active"), "status": a4k.property("status")}
            if os.environ.get("GOODMPV_ANIME4K_TEST"):
                try:
                    chain = item.mpv._get_property("glsl-shaders") or []
                    state["anime4k"]["shaders"] = [os.path.basename(p) for p in chain] if isinstance(chain, (tuple, list)) else []
                except Exception:
                    state["anime4k"]["shaders"] = []
        state["guiMaxGapMs"] = round(probe["max"], 1); state["guiGaps>50ms"] = probe["n50"]
        r = getattr(item, "_renderer", None)
        if r is not None:
            state["renderMaxGapMs"] = round(getattr(r, "_max", 0) * 1000, 1); state["renderGaps>50ms"] = getattr(r, "_n50", 0); r._max = 0; r._n50 = 0
        probe["max"] = 0.0; probe["n50"] = 0
        for name in ("frame-drop-count", "decoder-frame-drop-count", "vo-delayed-frame-count", "mistimed-frame-count", "estimated-display-fps", "display-fps", "estimated-vf-fps", "video-sync", "hwdec-current", "scale", "interpolation", "sub-scale", "sub-color", "audio-device", "volume-max", "keep-open", "deband", "alang", "slang"):
            try:
                state["mpv:" + name] = item.mpv._get_property(name)
            except Exception as e:
                state["mpv:" + name] = f"error {e}"
        with open(os.path.join(out_dir, f"state{i}.json"), "w", encoding="utf-8") as f:
            json.dump(state, f, indent=1, default=str)

    if os.environ.get("GOODMPV_PROFILE"):
        import cProfile, pstats, io
        prof = cProfile.Profile()
        def pstart(): prof.enable()
        def pstop():
            prof.disable(); out = io.StringIO()
            pstats.Stats(prof, stream=out).sort_stats("cumulative").print_stats(35)
            open(os.path.join(out_dir, "profile.txt"), "w", encoding="utf-8").write(out.getvalue())
        QTimer.singleShot(2400, pstart); QTimer.singleShot(6000, pstop)
    t = 0
    for i, step in enumerate(steps):
        t += 2500
        def run(i=i, step=step):
            if step.startswith("key:"):              # a real key press, sent to GoodMPV only: key:F11, key:Ctrl+F
                from PySide6.QtGui import QKeyEvent, QKeySequence
                from PySide6.QtCore import QEvent
                kc = QKeySequence(step[4:])[0]
                for t in (QEvent.KeyPress, QEvent.KeyRelease):
                    QGuiApplication.sendEvent(root, QKeyEvent(t, kc.key(), kc.keyboardModifiers()))
            elif step.startswith("hold:"):           # hold:W,1500 - hold a key for 1.5 s, with the keyboard's repeats
                from PySide6.QtGui import QKeyEvent, QKeySequence
                from PySide6.QtCore import QEvent
                name, ms = step[5:].split(","); kc = QKeySequence(name)[0]; left = [int(ms) // 33]
                send = lambda t, rep: QGuiApplication.sendEvent(root, QKeyEvent(t, kc.key(), kc.keyboardModifiers(), "", rep))
                send(QEvent.KeyPress, False)
                tm = QTimer(root, interval=33)
                def again():
                    left[0] -= 1
                    if left[0] <= 0:
                        tm.stop(); send(QEvent.KeyRelease, False); print(f"selftest: {step} -> speed {item.mpv.speed:.4f}", flush=True)
                    else: send(QEvent.KeyPress, True)
                tm.timeout.connect(again); tm.start()
            elif step.startswith("wmscroll:"):       # wmscroll:right,2,x,y - hold a button (left/right/none) and scroll 2 notches up
                import ctypes
                u = ctypes.windll.user32; b, n, x, y, *how = step[9:].split(","); n = int(n)      # how: twice, bar (scroll over the controls), drag (move while held), ctrl
                dpr = root.devicePixelRatio(); x, y = round(float(x) * dpr), round(float(y) * dpr)
                h = int(root.winId()); lp = (y << 16) | (x & 0xFFFF); o = root.mapToGlobal(root.contentItem().position())
                glp = ((int(o.y()) + y) & 0xFFFF) << 16 | ((int(o.x()) + x) & 0xFFFF)
                dn, upm, mk = {"left": (0x0201, 0x0202, 1), "right": (0x0204, 0x0205, 2), "none": (0, 0, 0)}[b]
                u.PostMessageW(h, 0x0200, 0, lp)
                if "bar" in how: glp += 380 << 16
                for rep in range(2 if "twice" in how else 1):
                    if dn: u.PostMessageW(h, dn + 2 * rep, mk, lp)      # the second press is Windows' double-click message
                    for _ in range(abs(n)): u.PostMessageW(h, 0x020A, ((120 if n > 0 else -120) & 0xFFFF) << 16 | mk, glp)
                    if "drag" in how:
                        for k in range(1, 6): u.PostMessageW(h, 0x0200, mk, lp + (k * 8 << 16 | k * 8))
                    if dn: u.PostMessageW(h, upm, 0, lp)
                def tell():
                    g = item.property
                    ch = item.mpv.chapter if g("position") else None
                    print(f"selftest: {step} -> at {g('position')} s, chapter {ch}, volume {g('volume')}, paused {g('paused')}, fullscreen {player.HOST.fullscreen}, window at {player.HOST.geometry().x()}", flush=True)
                QTimer.singleShot(900, root, tell)
            elif step.startswith("dbl:"):            # dbl:left,0 - a double-click on the video; dbl:left,2 scrolls 2 notches during each press
                from PySide6.QtGui import QMouseEvent, QWheelEvent
                from PySide6.QtCore import QEvent, QPoint, QPointF, Qt as _Qt
                b, n = step[4:].split(","); n = int(n); b = _Qt.LeftButton if b == "left" else _Qt.RightButton; none = _Qt.NoButton
                c = QPointF(640, 300); g = root.mapToGlobal(c); send = QGuiApplication.sendEvent
                for rep in (0, 1):
                    send(root, QMouseEvent(QEvent.MouseButtonPress, c, g, b, b, _Qt.NoModifier))
                    if rep: send(root, QMouseEvent(QEvent.MouseButtonDblClick, c, g, b, b, _Qt.NoModifier))
                    for _ in range(abs(n)):
                        send(root, QWheelEvent(c, g, QPoint(), QPoint(0, 120 if n > 0 else -120), b, _Qt.NoModifier, _Qt.NoScrollPhase, False))
                    send(root, QMouseEvent(QEvent.MouseButtonRelease, c, g, b, none, _Qt.NoModifier))
                QTimer.singleShot(900, root, lambda: print(f"selftest: {step} -> at {item.property('position'):.1f} s, paused {item.property('paused')}, fullscreen {player.HOST.fullscreen}", flush=True))
            elif step.startswith("wm"):              # wmmove:x,y / wmclick:x,y / wmclick:tip=Audio - Windows mouse messages to the interface window
                import ctypes
                from PySide6.QtCore import QPointF, Qt as _QtApp
                u = ctypes.windll.user32
                kind, _, where = step[2:].partition(":")
                if where.startswith("tip="):
                    from PySide6.QtQuick import QQuickItem
                    it = next((o for o in root.findChildren(QQuickItem) if str(o.property("tip") or "").startswith(where[4:]) and o.isVisible()), None)
                    if it is None:
                        print("selftest: no item with tip", where[4:], flush=True); return
                    pos = it.mapToScene(QPointF(it.width() / 2, it.height() / 2))
                else:
                    px, py = (float(n) for n in where.split(","))
                    pos = QPointF(px if px >= 0 else root.width() + px, py)      # a negative x counts from the right edge
                dpr = root.devicePixelRatio(); x, y = round(pos.x() * dpr), round(pos.y() * dpr)
                h = int(root.winId()); lp = (y << 16) | (x & 0xFFFF)
                if kind == "probe":                    # who is under this point? (front for a moment, no cursor, no click)
                    from ctypes import wintypes
                    hh = int(player.HOST.winId())
                    u.SetForegroundWindow(hh)
                    def look():
                        pt = wintypes.POINT(x, y); u.ClientToScreen(h, ctypes.byref(pt))
                        under = u.WindowFromPoint(pt); cls = ctypes.create_unicode_buffer(80); u.GetClassNameW(under, cls, 80)
                        rc = wintypes.RECT(); u.GetWindowRect(hh, ctypes.byref(rc)); rc2 = wintypes.RECT(); u.GetWindowRect(h, ctypes.byref(rc2))
                        top = u.GetWindow(hh, 5)
                        print(f"selftest: probe {pt.x},{pt.y}: {cls.value} ({'interface' if under == h else 'main' if under == hh else under}); "
                              f"main {(rc.left, rc.top, rc.right, rc.bottom)} ex {u.GetWindowLongW(hh, -20) & 0xFFFFFFFF:#x}; "
                              f"interface {(rc2.left, rc2.top, rc2.right, rc2.bottom)} visible {bool(u.IsWindowVisible(h))}; "
                              f"top child {'interface' if top == h else top}; foreground {'main' if u.GetForegroundWindow() == hh else 'other'}", flush=True)
                    QTimer.singleShot(150, look)
                    return
                if kind == "cursor":                   # which pointer would this window show? (the real one stays put)
                    from ctypes import wintypes
                    u.GetCursor.restype = wintypes.HANDLE; u.LoadCursorW.restype = wintypes.HANDLE
                    u.SendMessageW(h, 0x0020, h, (0x0200 << 16) | 1)
                    arrow = u.LoadCursorW(None, ctypes.c_void_p(32512))
                    print("selftest: pointer", "arrow" if u.GetCursor() == arrow else "not the arrow", "| hidden", player.HOST._cursorHidden,
                          "| app active", QGuiApplication.applicationState() == _QtApp.ApplicationActive, flush=True)
                    return
                if kind == "focusclick":               # what Windows sends when a click brings the window forward
                    u.SendMessageW(h, 0x0021, int(player.HOST.winId()), (0x0201 << 16) | 1); kind = "click"
                u.PostMessageW(h, 0x0200, 0, lp)
                if kind == "click":
                    u.PostMessageW(h, 0x0201, 1, lp); u.PostMessageW(h, 0x0202, 0, lp)
                print(f"selftest: {kind} at {x},{y} on window {h}", flush=True)
            elif step.startswith("move:"):           # move:x,y - the mouse moves over GoodMPV only (the real cursor stays)
                from PySide6.QtGui import QMouseEvent
                from PySide6.QtCore import QEvent, QPointF, Qt as _Qt
                x, y = (float(n) for n in step[5:].split(","))
                for k in range(6):
                    c = QPointF(x - 5 + k, y)
                    QGuiApplication.sendEvent(root, QMouseEvent(QEvent.MouseMove, c, root.mapToGlobal(c), _Qt.NoButton, _Qt.NoButton, _Qt.NoModifier))
            elif step.startswith("click:"):          # click:x,y - a left click on GoodMPV only
                from PySide6.QtGui import QMouseEvent
                from PySide6.QtCore import QEvent, QPointF, Qt as _Qt
                x, y = (float(n) for n in step[6:].split(","))
                c = QPointF(x, y)
                for t, b in ((QEvent.MouseMove, _Qt.NoButton), (QEvent.MouseButtonPress, _Qt.LeftButton), (QEvent.MouseButtonRelease, _Qt.LeftButton)):
                    QGuiApplication.sendEvent(root, QMouseEvent(t, c, root.mapToGlobal(c), b, _Qt.LeftButton if t == QEvent.MouseButtonPress else _Qt.NoButton, _Qt.NoModifier))
            elif step.startswith("wheel:"):          # wheel:-3 (3 notches down) or wheel:2:ctrl, at the window centre
                from PySide6.QtGui import QWheelEvent
                from PySide6.QtCore import QPoint, QPointF, Qt as _Qt
                bits = step.split(":"); n = int(bits[1])
                mods = _Qt.ControlModifier if "ctrl" in bits[2:] else _Qt.NoModifier
                c = QPointF(root.width() / 2, root.height() / 2)
                for _ in range(abs(n)):
                    QGuiApplication.sendEvent(root, QWheelEvent(c, root.mapToGlobal(c), QPoint(), QPoint(0, 120 if n > 0 else -120),
                                                                _Qt.NoButton, mods, _Qt.NoScrollPhase, False))
            elif os.environ.get("GOODMPV_SEARCH_TEST") and step.startswith("library-search:"):
                from PySide6.QtCore import QObject, QMetaObject
                hub = root.findChild(QObject, "libraryHub")
                if not hub.property("searchOpen"):
                    QMetaObject.invokeMethod(hub, "toggleSearch")
                root.findChild(QObject, "librarySearchField").setProperty("text", step.split(":", 1)[1])
            elif os.environ.get("GOODMPV_SEARCH_TEST") and step == "library-only":
                from PySide6.QtCore import QObject
                root.findChild(QObject, "libraryHub").setProperty("searchScope", "library")
            elif step != "-":
                root.setProperty("selftestCmd", step)
            QTimer.singleShot(1200, lambda: shot(i))
        QTimer.singleShot(t, run)
    QTimer.singleShot(t + 2500, lambda: player.HOST.close())


def main():
    from goodmpv import console as dbg
    dbg.install()                                   # the ` console: collect everything from the start
    setup_data()                                    # everything GoodMPV saves: one folder
    # The interface draws with Direct3D 11 (flip model, see-through): it floats over mpv's
    # own gpu-next window without the OpenGL fullscreen problems.
    _api = os.environ.get("GOODMPV_QUICKAPI", "")      # test copies only: software / opengl
    QQuickWindow.setGraphicsApi({"software": QSGRendererInterface.GraphicsApi.Software,
                                 "opengl": QSGRendererInterface.GraphicsApi.OpenGL}.get(
        _api, QSGRendererInterface.GraphicsApi.Direct3D11))
    fmt = QSurfaceFormat.defaultFormat()
    fmt.setAlphaBufferSize(8)
    QSurfaceFormat.setDefaultFormat(fmt)

    # GoodMPV's own identity on the taskbar (grouping, pinning, jump list), not Python's
    from goodmpv.native_taskbar import set_process_identity
    set_process_identity()
    app = QGuiApplication(sys.argv)
    app.setApplicationName("GoodMPV")
    app.setWindowIcon(QIcon(os.path.join(HERE, "qml", "icons", "logo.svg")))
    locale.setlocale(locale.LC_NUMERIC, "C")  # libmpv needs C number formatting

    qmlRegisterType(MpvItem, "GoodMPV", 1, 0, "MpvItem")
    settings = Settings()
    dbg.set_secret_source(lambda: [settings.get(k) for k in dbg.SECRET_KEYS])
    logs = dbg.Console(settings)
    dbg.log("app", f"GoodMPV starting · Python {sys.version.split()[0]} · Qt {__import__('PySide6').__version__}")
    host = Host()
    if os.environ.get("GOODMPV_NOFOCUS"):              # test copies only: never take the keyboard from the app in use
        from PySide6.QtCore import Qt as _Q
        from PySide6.QtGui import QWindow
        host.setFlag(_Q.WindowDoesNotAcceptFocus, True)
        QWindow.requestActivate = lambda self: None
        QQuickWindow.requestActivate = lambda self: None
    host.oneWindow = bool(settings.get("oneWindow")) or os.environ.get("GOODMPV_ONEWINDOW") == "1"
    if host.oneWindow:
        # The main window must not be see-through itself (a "layered" window): Windows would keep
        # its old size for clicks after it grows, and the controls there would click through.
        hf = QSurfaceFormat(fmt); hf.setAlphaBufferSize(0); host.setFormat(hf)
    host.setIcon(app.windowIcon())
    host.setMinimumSize(QSize(720, 420))
    host.resize(1280, 720)
    if os.environ.get("GOODMPV_TESTSCREEN"):           # test copies only: on that monitor from the first frame, or not at all
        scr = next((x for x in app.screens() if os.environ["GOODMPV_TESTSCREEN"] in x.name()), None)
        if scr is None or scr is app.primaryScreen():
            sys.exit("selftest: test monitor not found, not starting")
        host.setScreen(scr)
        host.setPosition(scr.geometry().center() - host.rect().center() if hasattr(host, "rect") else scr.geometry().topLeft() + QPoint(200, 150))
        print("selftest: window starts at", host.geometry(), flush=True)
    # Pinning must relaunch the installed executable, never Python, a media
    # file, or arguments from an updater/self-test invocation.
    if getattr(sys, "frozen", False):
        host.setTaskbarIdentity(sys.executable)
    host.show()
    player.HOST = host
    library = Library(settings)
    from goodmpv.subavailability import ArabicSubtitleStatus
    arStatus = ArabicSubtitleStatus(settings, library, app)
    simkl = Simkl(settings, library)
    from goodmpv.showinfo import ShowInfo
    from goodmpv.mal import Mal
    from goodmpv.tracker import Tracker
    mal = Mal(settings, library)
    tracker = Tracker(settings, library, simkl, mal)
    from goodmpv.global_search import GlobalSearch
    from goodmpv.rating_sources import RatingSources
    globalSearch = GlobalSearch(settings, simkl, app)
    from goodmpv.rename_catalog import RenameCatalog
    renameCatalog = RenameCatalog(settings, simkl, app)
    library.renameCatalogChoice = renameCatalog.resolve
    ratingSources = RatingSources(settings, simkl, app)
    showInfo = ShowInfo(settings, library, simkl, mal, tracker)
    showInfo.attachRatingSources(ratingSources)
    arStatus.startMyListRefresh(showInfo)

    def open_page(url):
        if os.environ.get("GOODMPV_SELFTEST"):
            print("selftest: would open", url.split("?")[0], flush=True)
            return
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl(url))
    mal.openPage.connect(open_page)
    from goodmpv import posters
    posters.configure_wiki_cache(settings.folder)

    def poster_source(kind, title, year, identity=None):
        if identity is not None:
            # Respect the exact manually selected catalog item even if MAL
            # or another title provider would return a similarly named work.
            # Network/schema errors remain temporary failures, not misses.
            return simkl.posterUrl(kind, title, year, identity=identity)
        if not posters.can_lookup(kind, title, year):
            return None
        # anime: MyAnimeList when it's connected, never Simkl then
        if mal.property("active") and (kind == "anime" or (kind == "movie" and year)):
            try:
                url = mal.posterUrl(title, year, film=kind == "movie")
            except Exception:
                url = ""
            if url or kind == "anime":
                return url or posters.poster_url(kind, title, year)
        # Simkl first when signed in (titles picked by hand win), else free sources: no account needed
        try:
            url = simkl.posterUrl(kind, title, year)
        except Exception:
            url = None
        return url or posters.poster_url(kind, title, year)
    library.posterSource = poster_source
    together = Syncplay(settings)
    subs = Subtitles(settings, library)
    library.renameMediaBusy = subs.renameBusy
    # Preserve the original local application's Anime4K presets and per-show
    # overrides; classification uses the same Library/MAL anime identity.
    from goodmpv.anime4k import Anime4K
    from goodmpv.library import parse as _parse

    def is_anime(path):
        it = library._byPath.get(path) or _parse(path, library.root())
        return it.get("category") == "anime" or mal.inAnimeFolder(path)

    anime4k = Anime4K(settings, is_anime, app)
    engine = QQmlApplicationEngine()
    from goodmpv.transition_frame import TransitionImageProvider
    engine.addImageProvider("motionframe", TransitionImageProvider())
    from goodmpv.netcache import install as cache_pictures
    cache_pictures(engine, os.path.join(settings.folder, "picture_cache"))
    ctx = engine.rootContext()
    ctx.setContextProperty("settings", settings)
    ctx.setContextProperty("host", host)
    ctx.setContextProperty("library", library)
    ctx.setContextProperty("arStatus", arStatus)
    ctx.setContextProperty("simkl", simkl)
    ctx.setContextProperty("mal", mal)
    ctx.setContextProperty("tracker", tracker)
    ctx.setContextProperty("showInfo", showInfo)
    ctx.setContextProperty("globalSearch", globalSearch)
    ctx.setContextProperty("renameCatalog", renameCatalog)
    ctx.setContextProperty("together", together)
    ctx.setContextProperty("subs", subs)
    ctx.setContextProperty("anime4k", anime4k)
    ctx.setContextProperty("logs", logs)
    from goodmpv.updates import Updates
    updates = Updates(settings, app)
    updates.quitNow.connect(host.close)
    ctx.setContextProperty("updates", updates)
    ctx.setContextProperty("selftest", bool(os.environ.get("GOODMPV_SELFTEST")))
    files = [os.path.abspath(a) for a in sys.argv[1:] if not a.startswith("-")]
    engine.rootContext().setContextProperty("startFiles", files)
    engine.load(os.path.join(HERE, "qml", "Main.qml"))
    if not engine.rootObjects():
        return 1
    host.attach(engine.rootObjects()[0])
    item0 = engine.rootObjects()[0].findChild(MpvItem)
    if item0 is not None:
        item0.devicesChanged.connect(lambda: settings.setDevices(item0.property("audioDevices")))
        together.attach(item0)
        host.grabFrame = item0.grabFrame
        host.videoSize = lambda: None if item0._idle() else tuple(item0._outputPixels())
        subs.attach(item0)
        anime4k.attach(item0)
        logs._anime4k = anime4k
        logs.attach(item0, host, together)
    # idle (nothing playing, untouched for 20 s, or minimised): give memory back to Windows
    from goodmpv.idle import IdleTrim
    app._idleTrim = IdleTrim(app, lambda: item0 is not None and not item0._idle())
    library.playing = lambda: item0 is not None and not item0._idle()
    library.loadCache()
    from goodmpv.autosync import AutoSync
    app._autoSync = AutoSync(app, settings, library, simkl, mal, library.playing, lambda: not host._min())
    # Startup always checks the configured folder, even if the ongoing
    # filesystem watcher is disabled. The cached library is visible meanwhile.
    library.scan()
    # Watch together never joins by itself: you join a room when you want to.
    if os.environ.get("GOODMPV_SELFTEST"):
        _selftest(engine, os.environ["GOODMPV_SELFTEST"])
    code = app.exec()
    anime4k.close()
    globalSearch.close()
    renameCatalog.close()
    ratingSources.close()
    showInfo.closeCatalog()
    arStatus.close()
    app._autoSync.stop()
    together.leave(quiet=True)
    library.saveHistory()
    root = engine.rootObjects()[0]
    item = root.findChild(MpvItem)
    del engine
    if item is not None:
        item.shutdown()
    return code


if __name__ == "__main__":
    sys.exit(main())
