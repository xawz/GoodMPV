import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Dialogs
import QtQuick.Window
import GoodMPV
import "MiniGeometry.js" as Mini

ApplicationWindow {
    id: win
    // This window is the see-through interface layer. The real window (title bar, size,
    // fullscreen) is `host`, and mpv draws the video in it underneath (see host.py).
    width: 1280
    height: 720
    visible: true
    color: "transparent"
    flags: Qt.Tool | Qt.FramelessWindowHint
    readonly property string hostTitle: video.idle || shownTitle === "" ? "GoodMPV" : shownTitle + " — GoodMPV"
    onHostTitleChanged: host.setWindowTitle(hostTitle)
    onOnTopNowChanged: host.setOnTop(onTopNow)
    font.family: "Segoe UI"

    // ---- settings (everything below follows them live)
    readonly property var st: settings
    readonly property var cfg: settings.values
    readonly property bool noWindowDrag: zHeld || keyCapture || playbackCloseDialog.opened   // pan or capture a shortcut, not a window drag
    readonly property color accent: cfg.accent || "#F59A23"
    readonly property color panel: "#1A1A20"
    readonly property color line: "#26262E"
    readonly property color text1: "#F2F2F4"
    readonly property color text2: "#8E8E98"
    readonly property real seekStep: parseFloat(cfg.seekStep) || 10
    readonly property real delayStep: parseFloat(cfg.delayStep) || 0.1
    readonly property real k: cfg.barSize === "Large" ? 1.35 : (cfg.barSize === "Normal" ? 1.15 : 1.0)
    readonly property bool onTopNow: cfg.onTop === "Always" || (cfg.onTop === "While playing" && !video.idle && !video.paused)
    readonly property string shownTitle: cfg.titleFmt === "File name" ? video.fileName : video.title
    property bool settingsOpen: false
    property bool consoleOpen: false                 // the ` debug console
    property bool pausedByMinimise: false
    property bool wantHub: true
    // Presentation is independent of the decoder: one native video region
    // is full-size, moving, or floating over the real Library.
    readonly property string chosenMotion: typeof settings.motionMode === "string" ? settings.motionMode : "full"
    readonly property bool nativeMiniAvailable: host.videoRegionAvailable === true && GraphicsInfo.api !== GraphicsInfo.Software
    property bool miniMode: false
    property bool stageAnimating: false
    property bool stageOpening: false
    // One transient, opaque, aspect-correct image over the same native
    // decoder. The HWND moves once underneath it, never every morph frame.
    property bool stagePreparing: false
    property bool stageBridgeActive: false
    property bool stageBridgePrepaint: false
    property bool stageBridgeReveal: false
    property bool stageBridgeFirst: false
    property bool stageBridgeSwitching: false
    property var stagePrepared: null
    property string stagePrepareToken: ""
    property string stageFrameToken: ""
    property string stageFramePath: ""
    property var stageAttemptPixels: []
    property string stageProofToken: ""
    property string stageProbeToken: ""
    property string stageBridgePath: ""
    property var stageProofPixels: []
    property int stageBridgeSerial: 0
    property int stageCaptureSerial: 0
    property int stageProbeCount: 0
    property double stageBridgeBegan: 0
    property real stageArtOpacity: 1
    property bool stageArtFadeBegun: false
    property bool stageFirstOpen: false
    property bool stageBatch: false
    property real stageProgress: 1
    property real stageTime: 1
    property bool openingHasArtwork: false
    property rect stageFrom: Qt.rect(0,0,1,1)
    property real stageFromRadius: 0
    property real stageChrome: 1
    property string openingPath: ""
    property url openingArt: ""
    property bool pendingStartFullscreen: false
    property var pendingVideoFit: null
    property real wantedMiniWidth: Number(cfg.miniWidth)||360
    property real wantedMiniX: isFinite(Number(cfg.miniX)) ? Number(cfg.miniX) : 1
    property real wantedMiniY: isFinite(Number(cfg.miniY)) ? Number(cfg.miniY) : 1
    readonly property rect miniBounds: Mini.bounds(width,height)
    readonly property rect miniRect: Mini.placed(wantedMiniWidth,wantedMiniX,wantedMiniY,miniBounds)
    readonly property rect fullVideoRect: Qt.rect(0,0,Math.max(1,width),Math.max(1,height))
    readonly property rect stageDestination: miniMode ? miniRect : fullVideoRect
    readonly property rect stageRect: stageAnimating && chosenMotion === "full"
                                      ? Mini.tween(stageFrom,stageDestination,stageProgress,width,height) : stageDestination
    readonly property real stageCorner: stageAnimating && chosenMotion === "full"
                                       ? Math.max(0,stageFromRadius+((miniMode?12:0)-stageFromRadius)*stageProgress)
                                       : (miniMode?12:0)
    readonly property bool hubShown: wantHub && (video.idle || (!video.loadedPath && !video.loadingPath) ||
                                              miniMode || stageAnimating || stageOpening || stageBridgeActive)
    readonly property bool stageMaskActive: nativeMiniAvailable && hubShown &&
                                      (miniMode || stageAnimating || stageOpening) &&
                                      (!stageBridgeActive || stageBridgeReveal)
    readonly property bool openingReady: stageOpening && !video.idle && !video.loadingPath &&
                                        !!video.loadedPath && sameMedia(video.path,video.loadedPath) &&
                                        (openingPath === "" || sameMedia(video.loadedPath,openingPath))
    onStageRectChanged: if (!stageBatch) applyVideoRegion()
    onNativeMiniAvailableChanged: {
        if (!nativeMiniAvailable && (miniMode || stageAnimating || stageOpening)) resetPresentation()
        applyVideoRegion()
    }
    onChosenMotionChanged: {
        // A setting change during motion completes at the exact current
        // destination, rather than leaving an interrupted native rectangle.
        if (chosenMotion !== "full") {
            if (stagePreparing) preparedFallback()
            if (stageAnimating) finishPresentation()
            if (stageBridgeActive) finishBridge(false)
        }
    }
    onOpeningReadyChanged: if (openingReady && !stageAnimating && !stageBridgeActive) completeOpening()
    onStageTimeChanged: if (stageBridgeFirst) maybeFadeBridgeArt()
    // back in the library after watching something: fresh progress from your accounts
    property bool playedSinceLibrary: false
    readonly property bool nowPlaying: !video.idle
    function refreshIdleLibrary() {
        if (video.idle && hubShown && !stageOpening && playedSinceLibrary) {
            playedSinceLibrary = false; tracker.refreshAfterWatching()
        }
    }
    onNowPlayingChanged: {
        if (nowPlaying) {
            playedSinceLibrary = true
            if (!stageOpening) revealFullChrome()
        } else if (!stageOpening) {
            if(stagePreparing && stagePrepared && stagePrepared.action)preparedFallback()
            else if (miniMode || stageAnimating || stageBridgeActive || stagePreparing) resetPresentation()
            refreshIdleLibrary(); Qt.callLater(maybeReviewUnresolved)
        }
    }
    onHubShownChanged: {
        if (hubShown) {
            openMenu = ""
            refreshIdleLibrary()
            Qt.callLater(maybeReviewUnresolved)
        }
    }
    onSettingsOpenChanged: if (!settingsOpen) Qt.callLater(maybeReviewUnresolved)
    onConsoleOpenChanged: if (!consoleOpen) Qt.callLater(maybeReviewUnresolved)

    function openRenameReview(folders, firstReview) {
        if (renameDialog.opened) return
        if (hub.visible) hub.releaseSearchFocus()
        renameDialog.showChoices(folders || library.renameCandidates || [], firstReview === true)
        if (typeof library.dismissRenameReview === "function") library.dismissRenameReview()
    }
    function maybeReviewUnresolved() {
        if (typeof library.renameReviewPending === "undefined" || !library.renameReviewPending) return
        // Never interrupt setup, the welcome splash, an update notice, a video
        // or an open settings/console/menu; the backend retains the pending flag.
        if (!hubShown || !video.idle || stageOpening || wizardLoader.active || welcome.shown || settingsOpen || consoleOpen ||
                updatePanel.visible || openMenu !== "" || renameDialog.opened || library.scanning) return
        openRenameReview(library.renameCandidates, true)
    }
    readonly property string roomText: together.state === "reconnecting" ? "Watch together · Reconnecting…" : together.state === "in" ? "Watch together · " + together.room + " · " + together.users.length + (together.users.length === 1 ? " person" : " people") : ""

    property bool uiShown: true
    // pointer hides with the controls while a video plays (not over the library, menus or while zooming)
    readonly property bool pointerHidden: !uiShown && !video.idle && !hubShown && !zHeld && openMenu === "" && !settingsOpen && !wizardLoader.active && !consoleOpen && !playbackCloseDialog.opened
    onPointerHiddenChanged: host.setCursorHidden(pointerHidden)
    // developer self-test hook (main.py, GOODMPV_SELFTEST)
    property string selftestCmd: ""
    onSelftestCmdChanged: {
        var c = selftestCmd
        if (c === "") return
        if (c === "poke") poke()
        else if (c === "pause") video.togglePause()
        else if (c === "fwd") video.seekBy(seekStep)
        else if (c === "chap") video.chapterStep(1)
        else if (c === "zoom") { zHeld = true; video.zoomBy(0.5); video.panBy(120, 40) }
        else if (c === "unzoom") { zHeld = false; video.resetView() }
        else if (c === "audio" || c === "subs" || c === "info") { if (c === "info") infoPanel.rows = video.info().rows; poke(); openMenu = c }
        else if (c === "close") openMenu = ""
        else if (c === "hide") { openMenu = ""; uiShown = false }
        else if (c === "settings") openSettings()
        else if (c.indexOf("tab:") === 0) settingsLoader.item.tab = c.slice(4)
        else if (c.indexOf("set:") === 0) { var kv = c.slice(4).split("="); st.set(kv[0], isNaN(kv[1]) ? (kv[1] === "true" ? true : kv[1] === "false" ? false : kv[1]) : Number(kv[1])) }
        else if (c === "cancel") settingsLoader.item.cancel()
        else if (c === "done") settingsLoader.item.finish()
        else if (c === "library" || c === "mini") backToLibrary()
        else if (c === "expand-mini") expandMini()
        else if (c === "close-mini") closeMini()
        else if (c.indexOf("show:") === 0) hub.openShow(c.slice(5))
        else if (c === "home") hub.page = "home"
        else if (c.indexOf("peer:") === 0) { var pp = c.slice(5).split(","); together.notice(pp[0] + (pp[1] === "1" ? " joined" : " disconnected")) }
        else if (c.indexOf("sk:") === 0) { var sk = c.slice(3).split(","); hub.openSimkl({ sid: Number(sk[0]), kind: sk[1], title: sk[2] || "", poster: "" }) }
        else if (c.indexOf("scroll:") === 0) hub.scrollHome(Number(c.slice(7)))
        else if (c.indexOf("play:") === 0) { var pl = library.playlistFor(c.slice(5)); playFrom(c.slice(5), pl) }
        else if (c.indexOf("delete") === 0) deleteCurrent(c.indexOf(":") > 0 ? c.slice(7) : "next")
        else if (c === "bin" || c === "together" || c === "simkl") { poke(); openMenu = c }
        else if (c === "skpick") { poke(); openMenu = "simkl"; simklMenu.picking = true; tracker.setContext(""); pickField.text = tracker.fileTitle; tracker.search(tracker.fileTitle) }
        else if (c === "skpick0") tracker.pick(0)
        else if (c === "unwatch") tracker.unwatch()
        else if (c === "watch") tracker.watchNow()
        else if (c === "subsearch") { poke(); openMenu = "subs"; subsMenu.view = "search"; subs.searchNow() }
        else if (c.startsWith("subpick:")) subs.pick(parseInt(c.slice(8)))
        else if (c.indexOf("join:") === 0) together.join(c.slice(5))
        else if (c.indexOf("toast:") === 0) toast(c.slice(6))
        else if (c === "fs") toggleFullscreen()
        else if (c === "max") toggleMaximized()
        else if (c.indexOf("capture:") === 0) settingsLoader.item.startCapture(c.slice(8))
        else if (c.indexOf("takekey:") === 0) settingsLoader.item.takeKey(c.slice(8))
        else if (c.indexOf("sscroll:") === 0) settingsLoader.item.scrollTo(Number(c.slice(8)))
        else if (c === "wizard") wizardLoader.active = true
        else if (c === "update") updates.show(true)
        else if (c === "whatsnew") updates.show(false)
        else if (c === "install") updates.install()
        else if (c.indexOf("notice:") === 0) notice(c.slice(7))
        else if (c === "welcome") { welcome.shown = true; welcome.opacity = 1; welcome.start() }
        else if (c.indexOf("wiz:") === 0) wizardLoader.item.step = parseInt(c.slice(4))
        selftestCmd = ""
    }
    property bool overBar: false
    property string openMenu: ""        // "", "audio", "subs", "info"
    property bool zHeld: false
    property double lastZ: 0
    property double speedAt: 0
    readonly property bool fullscreen: host.fullscreen

    function fmt(t) {
        t = Math.max(0, Math.floor(t || 0))
        var h = Math.floor(t / 3600), m = Math.floor(t % 3600 / 60), s = t % 60
        var ss = (s < 10 ? "0" : "") + s
        return h > 0 ? h + ":" + (m < 10 ? "0" : "") + m + ":" + ss : m + ":" + ss
    }
    function poke() { uiShown = true; hideTimer.restart() }
    function flash(msg, ms) { if (cfg.osd === false) return; flashText.text = msg; flashBox.opacity = 1; flashTimer.interval = ms || 1100; flashTimer.restart() }
    function openSettings() { openMenu = ""; settingsOpen = true }
    function toast(msg) { toastText.text = msg; toastBox.opacity = 1; toastTimer.restart() }
    // ------------------------------------------------------------ Back / Forward (mouse side buttons)
    // Pages are: the library, a show/movie page, and the player. Back steps out one page (and
    // remembers it); Forward goes back in, the video resuming where it stopped.
    property var fwdStack: []
    property bool navigating: false
    // ------------------------------------------------------------ shortcuts (all editable in Settings)
    readonly property var keymap: {
        var m = {}, c = settings.values
        var acts = settings.keyActions
        for (var i = 0; i < acts.length; i++) {
            var l = c[acts[i]] || []
            for (var j = 0; j < l.length; j++) if (!(String(l[j]) in m)) m[String(l[j])] = acts[i]   // on two rows (red in Settings): the first one
        }
        return m
    }
    // Only the console needs an app-local fallback: normal Keys handling is
    // on a sibling of Library controls, and the separate native Host can also
    // briefly own keyboard focus. Limit it to our two windows, never move
    // focus or register a system-wide shortcut, and keep binding precedence.
    readonly property var consoleKeySequences: {
        var out = [], names = cfg.kConsole || []
        for (var i = 0; i < names.length; ++i) {
            var n = String(names[i])
            if (keymap[n] === "kConsole" && n.indexOf("Mouse") < 0 && n.indexOf("Wheel") < 0 && out.indexOf(n) < 0) out.push(n)
        }
        return out
    }
    function textHasKeyboardFocus() {
        var item = win.activeFocusItem
        while (item) {
            if ((item instanceof TextInput || item instanceof TextEdit) && item.visible && item.enabled) return true
            item = item.parent
        }
        return false
    }
    readonly property bool consoleKeyboardContext: !settingsOpen && !keyCapture &&
        !wizardLoader.active && !updatePanel.visible && !renameDialog.visible && !playbackCloseDialog.opened &&
        !fileDialog.visible && openMenu === "" && (!hub.visible || !hub.keyboardPopupOpen)
    readonly property bool consoleShortcutAllowed: (win.active || host.active) && !consoleOpen &&
        consoleKeyboardContext && !textHasKeyboardFocus()
    // While the native Host owns the keyboard, the interface's command field
    // may have logical focus but cannot receive the second toggle press.
    readonly property bool consoleHostCloseAllowed: consoleOpen && host.active && !win.active && consoleKeyboardContext
    function consoleKeyMatches(key, modifiers) {
        return win.keymap[settings.keyName(key, modifiers)] === "kConsole"
    }
    property int zKey: 0
    readonly property bool keyCapture: settingsLoader.item ? settingsLoader.item.capturing !== "" : false
    function keyTip(a) { var l = win.cfg[a] || []; return l.length ? " (" + settings.keyLabel(l[0]) + ")" : "" }
    function isAnime4KAction(a) { return a === "kAnime4K" || a === "kAnime4KMode" || a.indexOf("kA4k_") === 0 }
    function doAction(a) {
        if (a === "kConsole") { win.consoleOpen = !win.consoleOpen; return }
        if (a === "kPlay") { video.togglePause(); win.poke() }
        else if (a === "kSeekBack") { video.seekBy(-win.seekStep); win.poke() }
        else if (a === "kSeekFwd") { video.seekBy(win.seekStep); win.poke() }
        else if (a === "kVolUp") win.flash("Volume " + video.volumeBy(5) + "%")
        else if (a === "kVolDown") win.flash("Volume " + video.volumeBy(-5) + "%")
        else if (a === "kFrameBack") video.frameStep(-1)
        else if (a === "kFrameFwd") video.frameStep(1)
        else if (a === "kChapPrev") { video.chapterStep(-1); win.poke() }
        else if (a === "kChapNext") { video.chapterStep(1); win.poke() }
        else if (a === "kSpeedUp" || a === "kSpeedDown" || a === "kSpeedReset") {
            if (!video.idle) win.flash("Speed " + Number(video.speedBy(a === "kSpeedUp" ? 0.15 : a === "kSpeedDown" ? -0.15 : 0).toFixed(2)) + "×")
        }
        else if (a === "kFull") win.toggleFullscreen()
        else if (a === "kEsc") { if (win.openMenu !== "") win.openMenu = ""; else if (win.fullscreen) win.toggleFullscreen() }
        else if (a === "kMute") { video.toggleMute(); win.flash(video.muted ? "Sound on" : "Muted") }
        else if (a === "kShot") { video.screenshot(); win.flash("Screenshot saved") }
        else if (a === "kAnime4K") { var am = anime4k.toggle(); if (am !== "") win.flash(am, 1800) }
        else if (a === "kAnime4KMode") { var an = anime4k.nextMode(); if (an !== "") win.flash(an, 1800) }
        else if (a.indexOf("kA4k_") === 0) {
            var mode = { A: "A", B: "B", C: "C", AA: "A+A", BB: "B+B", CA: "C+A" }[a.slice(5)]
            if (mode !== undefined) { var ao = anime4k.setMode(mode); if (ao !== "") win.flash(ao, 1800) }
        }
        else if (a === "kBack") win.goBack()
        else if (a === "kFwd") win.goForward()
        else if (a === "kLibIn" && win.hubShown) win.zoomLibrary(1)
        else if (a === "kLibOut" && win.hubShown) win.zoomLibrary(-1)
        else if (a === "kLibReset" && win.hubShown) win.zoomLibrary(0)
    }

    // Scrolling over the video: whatever it's a shortcut for (also with a button or Ctrl held), else the volume.
    property string wheelOn: ""
    property real wheelAcc: 0
    property double wheelAt: 0
    function scrollVideo(w, held) {
        var d = w.angleDelta.y || w.angleDelta.x          // Alt turns the wheel sideways
        if (held && (d || w.pixelDelta.y || w.pixelDelta.x)) { surface.used = true; surface.usedAt = Date.now() }
        if (d === 0) return
        if (win.zHeld) { video.zoomBy(d > 0 ? 0.1 : -0.1); return }
        var name = settings.wheelName(held, w.modifiers, d > 0), a = win.keymap[name]
        if (!a) {
            win.flash("Volume " + video.volumeBy(d > 0 ? 5 : -5) + "%")
            return
        }
        var now = Date.now(), fresh = name !== wheelOn || now - wheelAt > 400
        if (fresh) wheelAcc = 0
        wheelOn = name; wheelAt = now
        wheelAcc += Math.abs(d)
        var n = Math.floor(wheelAcc / 120)                // smooth wheels and touchpads send small parts of a notch
        wheelAcc -= n * 120
        if (["kSeekBack", "kSeekFwd", "kFrameBack", "kFrameFwd", "kVolUp", "kVolDown", "kChapPrev", "kChapNext", "kSpeedUp", "kSpeedDown"].indexOf(a) < 0) {
            if (fresh) win.doAction(a)                    // pause, mute, fullscreen...: once per scroll, not per notch
            return
        }
        for (; n > 0; n--) {
            if (a === "kChapNext" || a === "kChapPrev") {
                if (!video.chapterScroll(a === "kChapNext" ? 1 : -1) && !video.idle) win.flash(video.chapters.length ? "Last chapter" : "Almost at the end")
                win.poke()
            } else win.doAction(a)
        }
    }

    function goBack() {
        if (settingsOpen) { settingsOpen = false; keys.forceActiveFocus(); return }
        if (openMenu !== "") { openMenu = ""; return }
        var s = fwdStack.slice()
        if ((!video.idle || !!video.loadingPath) && (!hubShown || ((stageAnimating || stageOpening) && !miniMode))) {
            if (host.windowTransitionBusy) return
            s.push({ kind: "player", path: video.loadingPath || video.loadedPath || video.path, list: video.playlistPaths() })
            backToLibrary(false)
        } else if (!wantHub) {                    // the "open a file" screen
            wantHub = true; return
        } else if (hub.page === "show") {
            var route = hub.detailRoute()
            if (route) s.push({ kind: "show", route: route })
            if (typeof hub.goHome === "function") hub.goHome(); else hub.page = "home"
        } else {
            if (hubShown && hub.searchOpen) { hub.closeSearch(); return }
            if (hubShown && typeof hub.layoutBack === "function") hub.layoutBack()
            return
        }
        fwdStack = s
    }
    function goForward() {
        if (settingsOpen) return
        if (fwdStack.length === 0) {
            if (hubShown && typeof hub.layoutForward === "function") hub.layoutForward()
            return
        }
        var s = fwdStack.slice(), e = s.pop()
        fwdStack = s
        navigating = true
        if (e.kind === "show") {
            // A remote show has no local library ID. Restore the exact route
            // (including its origin), and never open an empty detail page.
            if (!hub.restoreDetail(e.route)) fwdStack = []
        } else if (e.kind === "player") playFrom(e.path, e.list && e.list.length ? e.list : [e.path])
        navigating = false
    }
    function goLibraryHome() {
        if (!hubShown) return
        if (hub.page === "show") hub.goHome()
        if (hub.searchOpen) hub.closeSearch()
        if (hub.alternateHome && hub.layoutRoute !== "home") hub.changeLayoutRoute("home",true)
        else hub.scrollHome(0)
        fwdStack=[]
        keys.forceActiveFocus()
    }
    // opening something new forgets the Forward history, like a web browser
    Connections {
        target: hub
        function onDetailOpened() { if (!win.navigating) win.fwdStack = [] }
        function onLayoutNavigated() { if (!win.navigating) win.fwdStack = [] }
        function onBackRequested() { win.goBack() }
        function onForwardRequested() { win.goForward() }
        function onHomeRequested() { win.goLibraryHome() }
    }
    readonly property bool videoOn: !video.idle
    onVideoOnChanged: {
        if (videoOn && !navigating) fwdStack = []
        if (!videoOn && playbackCloseDialog.opened) playbackCloseDialog.close()
    }

    function sameMedia(a,b) {
        var x=String(a||"").replace(/\\/g,"/"), y=String(b||"").replace(/\\/g,"/")
        // Precise Windows file identity is insensitive to path case; stream
        // URLs are not. No title or basename comparisons.
        if (Qt.platform.os === "windows" && x.indexOf("://")<0 && y.indexOf("://")<0) {
            x=x.toLowerCase(); y=y.toLowerCase()
        }
        return x===y
    }
    function applyVideoRegion() {
        if (!host.videoRegionAvailable) return
        // The video swapchain cannot scale synchronously on every Win32
        // SetWindowPos. While an opaque bridge is displayed, place it once
        // at the exact destination and wait for a correctly sized output.
        var r=stageBridgeActive && !stageBridgePrepaint ? stageDestination : stageRect
        host.setVideoRegion(r.x,r.y,r.width,r.height,!miniMode&&(!stageAnimating||stageBridgeActive))
    }
    function persistMini(r, save) {
        var state=Mini.fractions(r,miniBounds)
        // Dragging a viewport-clamped mini must not erase the preferred
        // width (or a normalized axis with no available travel).
        if (Math.abs(state.width-miniRect.width)>.01) wantedMiniWidth=state.width
        if (miniBounds.width-state.width>.01) wantedMiniX=state.x
        if (miniBounds.height-state.width/(16/9)>.01) wantedMiniY=state.y
        if (save) {
            st.setKeep("miniWidth",Math.round(wantedMiniWidth))
            st.setKeep("miniX",wantedMiniX); st.setKeep("miniY",wantedMiniY)
        }
    }
    function frameToken(role) { return "motion-"+stageBridgeSerial+"-"+role+"-"+(++stageCaptureSerial) }
    function releaseFrame(token) { if(token) video.releaseTransitionFrame(token) }
    function samePixels(a,b) { return a && b && a.length===2 && b.length===2 && a[0]>0 && a[1]>0 && a[0]===b[0] && a[1]===b[1] }
    function cancelPrepared() {
        if (!stagePreparing && !stageBridgePrepaint) return
        var wasPrepaint=stageBridgePrepaint, wasFirst=stagePrepared&&stagePrepared.first
        prepareDeadline.stop(); bridgePrepaintTimer.stop();host.cancelBridgePaint()
        releaseFrame(stagePrepareToken)
        if (stageFrameToken && stageFrameToken===stagePrepareToken) { releaseFrame(stageFrameToken);stageFrameToken="";stageFramePath="" }
        stagePrepareToken="";stagePreparing=false;stageBridgePrepaint=false;stagePrepared=null
        if(wasFirst&&!stageOpening)openingArt=""
        if(wasPrepaint){stageBridgeActive=false;stageBridgeReveal=false;applyVideoRegion()}
    }
    function clearBridgeProof() {
        bridgeRevealTimer.stop(); stageBridgeReveal=false
        releaseFrame(stageProbeToken);stageProbeToken=""
        if(stageProofToken && stageProofToken!==stageFrameToken)releaseFrame(stageProofToken)
        stageProofToken="";stageProofPixels=[]
    }
    function cancelBridge() {
        cancelPrepared();++stageBridgeSerial
        endpointProbe.stop();bridgeRevealTimer.stop();bridgePrepaintTimer.stop();firstArtFade.stop()
        clearBridgeProof();releaseFrame(stageFrameToken);stageFrameToken="";stageFramePath="";stageAttemptPixels=[]
        stageBridgeActive=false;stageBridgePrepaint=false;stageBridgeFirst=false;stageBridgeSwitching=false
        stageBridgePath="";stageArtOpacity=1;stageArtFadeBegun=false
    }
    function openCovered(spec) {
        var first=spec.first
        clearBridgeProof();firstArtFade.stop()
        stageBridgeActive=true;stageBridgePrepaint=false;stageBridgeFirst=first
        stageBridgePath=String(spec.path||video.loadingPath||video.loadedPath||"")
        stageBridgeSwitching=!first && !!stageFramePath && !sameMedia(stageBridgePath,stageFramePath)
        stageAttemptPixels=[];stageProbeCount=0;stageBridgeBegan=Date.now();stageArtOpacity=1;stageArtFadeBegun=false
        if(spec.beforeStart)spec.beforeStart()
        beginPresentation(spec.toMini,spec.origin,spec.art,first,spec.path,spec.waitForFile,false)
        if(spec.action)spec.action()
        endpointProbe.restart()
    }
    function runUncovered(spec, snap) {
        cancelBridge()
        if(spec.beforeStart)spec.beforeStart()
        beginPresentation(spec.toMini,spec.origin,spec.art,spec.first,spec.path,spec.waitForFile,snap)
        if(spec.action)spec.action()
    }
    function preparedFallback() {
        if(!stagePrepared)return
        var spec=stagePrepared
        cancelPrepared()
        // A failed snapshot cannot justify a moving, visibly cropped native
        // rectangle. Fall back to a single endpoint placement. A first
        // artwork decode timeout still has an opaque covered stage.
        if(spec.first && chosenMotion==="full")openCovered(spec)
        else runUncovered(spec,true)
    }
    function finishPrepaint() {
        if(!stageBridgePrepaint || !stagePrepared)return
        var spec=stagePrepared
        bridgePrepaintTimer.stop();prepareDeadline.stop();host.cancelBridgePaint()
        stageBridgePrepaint=false;stagePreparing=false;stagePrepareToken="";stagePrepared=null
        openCovered(spec)
    }
    function maybePrepaint() {
        if(!stagePreparing || stageBridgePrepaint || !stagePrepareToken ||
                stageFrameToken!==stagePrepareToken || transitionFrameImage.status!==Image.Ready)return
        stageBridgeActive=true;stageBridgePrepaint=true
        // Keep the original native rect until a real QML presentation of
        // the opaque source frame. A bounded fallback handles unexposed
        // private/minimized test windows without leaving a pending action.
        bridgePrepaintTimer.restart()
        host.armBridgePaint(stageBridgeSerial)
    }
    function readyFirstArtwork() {
        if(!stagePreparing || !stagePrepared || !stagePrepared.first ||
                openingArtImage.status!==Image.Ready)return
        var spec=stagePrepared
        prepareDeadline.stop();stagePreparing=false;stagePrepared=null
        openCovered(spec)
    }
    function requestStage(toMini,origin,art,first,path,waitForFile,action,beforeStart) {
        cancelPrepared()
        var spec={toMini:toMini,origin:origin,art:art,first:first,path:path,waitForFile:waitForFile,
                  action:action,beforeStart:beforeStart}
        if(!nativeMiniAvailable || chosenMotion!=="full") { runUncovered(spec,false);return }
        if(first) {
            cancelBridge()
            if(art && origin && origin.width>=18 && origin.height>=18) {
                // Decode the local artwork while the actual outgoing card is
                // still visible. Do not paint a black substitute over it.
                stagePrepared=spec;stagePreparing=true;openingArt=art
                prepareDeadline.restart();Qt.callLater(readyFirstArtwork)
            } else openCovered(spec)
            return
        }
        if(stageBridgeActive && stageFrameToken && transitionFrameImage.status===Image.Ready) {
            // Reverse from the currently visible geometry and same immutable
            // old frame; a newer exact path supersedes any endpoint request.
            ++stageBridgeSerial;openCovered(spec);return
        }
        cancelBridge()
        var size=video.videoSize||[]
        if(!video.loadedPath || video.loadingPath || video.idle || !(size[0]>0&&size[1]>0)) {
            runUncovered(spec,true);return
        }
        stagePrepared=spec;stagePreparing=true;stagePrepareToken=frameToken("source")
        prepareDeadline.restart()
        video.requestTransitionFrame(stagePrepareToken,video.loadedPath,false)
    }
    function bridgeMediaReady() {
        return !video.idle && !video.loadingPath && !!video.loadedPath &&
               (!stageBridgePath || sameMedia(stageBridgePath,video.loadedPath))
    }
    function maybeFadeBridgeArt() {
        if(!stageBridgeActive || !stageBridgeFirst || stageArtFadeBegun ||
                !stageProofToken || stageFrameToken!==stageProofToken || transitionFrameImage.status!==Image.Ready ||
                (stageAnimating && stageTime<.30))return
        stageArtFadeBegun=true
        firstArtFade.duration=Math.max(120,Math.round(Math.max(0,.88-stageTime)*725))
        firstArtFade.restart()
    }
    function proofMatches() {
        return !!stageProofToken && bridgeMediaReady() && samePixels(stageProofPixels,host.videoRegionPixels) &&
               samePixels(video.outputPixels,host.videoRegionPixels)
    }
    function maybeRevealBridge() {
        if (!stageBridgeActive || stageBridgePrepaint || stageAnimating || !proofMatches() || stageBridgeReveal)return
        if(stageBridgeFirst) {
            maybeFadeBridgeArt()
            if(stageArtOpacity>.005 || transitionFrameImage.status!==Image.Ready)return
        } else if(stageBridgeSwitching && stageFrameToken!==stageProofToken) {
            var old=stageFrameToken
            stageFrameToken=stageProofToken;stageFramePath=video.loadedPath
            if(old!==stageFrameToken)releaseFrame(old)
            return
        } else if(stageBridgeSwitching && transitionFrameImage.status!==Image.Ready)return
        // Open the exact mini alpha hole below the still-opaque bridge for
        // two render turns; full mode likewise keeps the covered stage
        // until the matching native swapchain frame is already available.
        stageBridgeReveal=true;bridgeRevealTimer.restart()
    }
    function finishBridge(proved) {
        if(!stageBridgeActive)return
        var hadOpening=stageOpening
        cancelBridge();applyVideoRegion()
        if(hadOpening && openingReady)completeOpening()
        else if(hadOpening && !proved && !video.loadingPath)clearOpening()
        if(!miniMode&&!video.idle){uiShown=true;poke();revealFullChrome()}
        afterPresentation()
    }
    function probeEndpoint() {
        if(!stageBridgeActive || stageBridgePrepaint){endpointProbe.stop();return}
        var age=Date.now()-stageBridgeBegan
        if(!stageAnimating && age>(video.loadingPath?5200:3000)){finishBridge(false);return}
        if(!video.loadingPath && video.loadedPath && stageBridgePath &&
                !sameMedia(video.loadedPath,stageBridgePath) && !stageBridgeSwitching) {
            // A naturally advancing playlist invalidates an old still. Do
            // not wait for a proof that can no longer belong to that file.
            if(!stageAnimating){finishBridge(false);return}
        }
        var destination=host.videoRegionPixels
        if(!samePixels(stageAttemptPixels,destination)){
            clearBridgeProof();stageAttemptPixels=[destination[0],destination[1]];stageProbeCount=0
        }
        if(stageProofToken && !proofMatches())clearBridgeProof()
        if(proofMatches()){maybeFadeBridgeArt();maybeRevealBridge();return}
        if(bridgeMediaReady() && samePixels(video.outputPixels,host.videoRegionPixels) &&
                !stageProbeToken && stageProbeCount<4) {
            ++stageProbeCount;stageProbeToken=frameToken("endpoint")
            video.requestTransitionFrame(stageProbeToken,video.loadedPath,true)
        }
        // On an unusual driver/capture failure, never expose a moving
        // window or leave a frozen bridge forever. Release only at the
        // stationary endpoint; a late exact load retains its old deadline.
        if(!stageAnimating && age>(video.loadingPath?5200:3000))finishBridge(false)
    }
    function capturedStageFrame(token,ok,w,h) {
        if(stagePreparing && token===stagePrepareToken) {
            if(!ok){preparedFallback();return}
            stageFrameToken=token;stageFramePath=video.loadedPath
            Qt.callLater(maybePrepaint)
            return
        }
        if(!stageBridgeActive || token!==stageProbeToken){releaseFrame(token);return}
        stageProbeToken=""
        if(!ok || !bridgeMediaReady() || !samePixels([w,h],host.videoRegionPixels) ||
                !samePixels(video.outputPixels,host.videoRegionPixels)){releaseFrame(token);return}
        clearBridgeProof();stageProofToken=token;stageProofPixels=[w,h]
        if(stageBridgeFirst){
            var old=stageFrameToken;stageFrameToken=token;stageFramePath=video.loadedPath
            if(old&&old!==token)releaseFrame(old)
        }
        maybeFadeBridgeArt();maybeRevealBridge()
    }
    function clearOpening() {
        stageOpening=false; openingHasArtwork=false; openingPath=""; openingArt=""; openingDeadline.stop()
    }
    function resetPresentation() {
        cancelBridge()
        stageBatch=true; stageMotion.stop(); firstStageMotion.stop(); reducedStageMotion.stop(); chromeArrival.stop()
        miniMode=false; stageAnimating=false; stageFirstOpen=false; stageProgress=1; stageTime=1; stageChrome=1
        clearOpening(); pendingStartFullscreen=false; pendingVideoFit=null
        stageBatch=false; applyVideoRegion()
    }
    function afterPresentation() {
        if (stageAnimating || stageOpening || stageBridgeActive || miniMode || video.idle) return
        if (pendingStartFullscreen) {
            pendingStartFullscreen=false; pendingVideoFit=null
            if (!fullscreen) host.toggleFullscreen()
            return
        }
        if (pendingVideoFit) {
            var f=pendingVideoFit, expected=video.path; pendingVideoFit=null
            Qt.callLater(function(){ if(!miniMode && !stageAnimating && !video.idle && sameMedia(video.path,expected) &&
                 cfg.winSize === "Fit the video" && !fullscreen && !host.maximized) win.fitVideo(f[0],f[1]) })
        }
    }
    function revealFullChrome() {
        if (stageAnimating || miniMode || video.idle || stageChrome>=.999 || chromeArrival.running) return
        uiShown=true; poke()
        if (chosenMotion==="full") chromeArrival.restart(); else stageChrome=1
    }
    function completeOpening() {
        clearOpening()
        // A slow decoder can settle after geometry. Reveal controls then,
        // rather than leaving stageChrome at zero after a late ready frame.
        revealFullChrome()
        afterPresentation()
    }
    function finishPresentation() {
        if (!stageAnimating) return
        stageBatch=true; stageMotion.stop(); firstStageMotion.stop(); reducedStageMotion.stop()
        stageProgress=1; stageTime=1; stageAnimating=false; stageFirstOpen=false
        stageBatch=false; applyVideoRegion()
        if(stageBridgeActive){maybeRevealBridge();return}
        if (!miniMode && !video.idle) {
            uiShown=true; poke()
            if (chosenMotion === "full") chromeArrival.restart(); else stageChrome=1
        }
        if (openingReady) completeOpening()
        else afterPresentation()
    }
    function beginPresentation(toMini, origin, art, first, path, waitForFile, forceSnap) {
        if (!nativeMiniAvailable) return false
        var from, radius=stageCorner
        if (first) {
            if(origin && isFinite(origin.width) && isFinite(origin.height) && origin.width>=18 && origin.height>=18)
                { from=Mini.stageClamp(origin,width,height); radius=9 }
            else { from=Qt.rect(width*.14,height*.14,width*.72,height*.72); radius=20 }
        } else from=stageRect
        stageBatch=true
        stageMotion.stop(); firstStageMotion.stop(); reducedStageMotion.stop(); chromeArrival.stop()
        openMenu=""; hideTimer.stop(); overBar=false; uiShown=true; zHeld=false
        stageFrom=from; stageFromRadius=radius; miniMode=toMini; stageFirstOpen=first
        stageAnimating=chosenMotion!=="off" && !forceSnap; stageProgress=stageAnimating?0:1; stageTime=stageAnimating?0:1
        stageChrome=toMini||chosenMotion!=="full"?1:0
        if ((first && stageAnimating) || waitForFile) {
            openingPath=String(path||""); openingArt=first&&stageAnimating?(art||""):""
            openingHasArtwork=first&&stageAnimating; stageOpening=true; openingDeadline.restart()
        } else { clearOpening() }
        if (toMini) { pendingStartFullscreen=false; pendingVideoFit=null }
        stageBatch=false; applyVideoRegion()
        if (stageAnimating) {
            if (chosenMotion==="full") {
                if (first) firstStageMotion.start(); else stageMotion.start()
            } else reducedStageMotion.start()
        } else { stageChrome=1; if (!toMini) { poke(); afterPresentation() } }
        return true
    }
    function miniHandoffActive() {
        return nativeMiniAvailable && (miniMode || (stageAnimating && !stageFirstOpen)) &&
               (!video.idle || !!video.loadingPath || stageOpening)
    }
    function playFrom(path, list, origin, art) {
        if (!path) return
        // An old deferred mini selection must not launch after a newer
        // same-file expand or explicit click.
        cancelPrepared()
        // Pending exact load wins over any old mirrored path. Selecting that
        // same request again doesn't restart; selecting another replaces it.
        if (video.loadingPath && sameMedia(video.loadingPath,path)) {
            if (miniMode) expandMini()
            keys.forceActiveFocus(); return
        }
        if (!video.loadingPath && video.loadedPath && sameMedia(video.loadedPath,path)) {
            if (miniMode || stageAnimating) expandMini()
            keys.forceActiveFocus(); return
        }
        if (!video.localPathAvailable(path)) { toast("Couldn't open the selected video"); return }
        if (!navigating) fwdStack=[]
        var i = list.indexOf(path)
        if (i < 0) { list = [path]; i = 0 }
        var handoff=miniHandoffActive(), files=list.slice(), start=i
        var load=function(){saveProgress(true);library.saveHistory();video.playList(files,start)}
        pendingVideoFit=null
        if (handoff || (hubShown && nativeMiniAvailable)) {
            wantHub=true
            requestStage(false,origin,art,!handoff,path,true,load,null)
        } else {resetPresentation();load()}
        keys.forceActiveFocus()
    }
    function openExternal(files) {
        if (!files || files.length===0) return
        cancelPrepared()
        var path=video.externalFirstPath(files)
        if (files.length===1 && path &&
            (video.loadingPath ? sameMedia(video.loadingPath,path) :
                                 (!!video.loadedPath && sameMedia(video.loadedPath,path)))) {
            if (miniMode || stageAnimating) expandMini()
            keys.forceActiveFocus(); return
        }
        var handoff=miniHandoffActive(), selected=[]
        for(var n=0;n<files.length;n++)selected.push(files[n])
        var load=function(){saveProgress(true);library.saveHistory();video.openMany(selected)}
        pendingVideoFit=null
        if (handoff || (hubShown && nativeMiniAvailable))
            requestStage(false,null,"",!handoff,path,true,load,null)
        else {resetPresentation();load()}
        keys.forceActiveFocus()
    }
    function saveProgress(finalBoundary) {
        var snapshot=video.progressSnapshot()
        if (!snapshot.path || !(snapshot.duration > 0)) return
        library.progress(snapshot.path,snapshot.position,snapshot.duration)
        // The boundary snapshot is the final save for the old file; don't
        // overwrite it again with a later stale mirrored path or clock.
        if (sameMedia(snapshot.path,video.lastPath)) {
            video.lastPos=snapshot.position; video.lastDur=snapshot.duration
            video.savedAtBoundary=finalBoundary===true
        }
    }
    function stopPlaybackAndLibrary() {
        saveProgress(true); library.saveHistory(); openMenu=""; wantHub=true
        fwdStack=fwdStack.filter(function(e){return e.kind!=="player"})
        resetPresentation(); video.stop()
    }
    function backToLibrary(remember) {
        if (host.windowTransitionBusy) return
        // Do not restart a source capture if this exact mini handoff is
        // already pending. A fullscreen dblclick is consumed once.
        if (stagePreparing && stagePrepared && stagePrepared.toMini && !stagePrepared.action) return
        cancelPrepared()
        saveProgress(); library.saveHistory(); openMenu=""; wantHub=true
        if (video.idle && !video.loadingPath) return
        if (!nativeMiniAvailable) { stopPlaybackAndLibrary(); return }
        if (miniMode) return
        if (remember!==false) {
            var s=fwdStack.slice()
            var current=video.loadingPath||video.loadedPath||video.path
            if (!s.length || s[s.length-1].kind!=="player" || !sameMedia(s[s.length-1].path,current))
                s.push({kind:"player",path:current,list:video.playlistPaths()})
            fwdStack=s
        }
        requestStage(true,null,"",false,video.loadingPath,!!video.loadingPath,null,
                     function(){if(fullscreen)host.leaveFullscreenForLibrary()})
        keys.forceActiveFocus()
    }
    function expandMini() {
        cancelPrepared()
        if ((video.idle && !video.loadingPath) || (!miniMode && !stageAnimating)) return
        if (!miniMode && stageAnimating) return
        requestStage(false,null,"",false,video.loadingPath,!!video.loadingPath,null,null)
        keys.forceActiveFocus()
    }
    function closeMini() { stopPlaybackAndLibrary(); keys.forceActiveFocus() }

    // Present the source image before moving the HWND, then keep only
    // transition-scoped timers/requests. No idle or per-frame readback.
    Connections {
        target: host
        function onVideoBridgePainted(serial){
            if(win.stageBridgePrepaint && serial===win.stageBridgeSerial)win.finishPrepaint()
        }
    }
    Timer { id: prepareDeadline; interval: 850; onTriggered: win.preparedFallback() }
    Timer { id: bridgePrepaintTimer; interval: 300; onTriggered: win.preparedFallback() }
    Timer { id: endpointProbe; interval: 65; repeat: true; onTriggered: win.probeEndpoint() }
    Timer {
        id: bridgeRevealTimer; interval: 50
        onTriggered: {
            if(win.proofMatches())win.finishBridge(true)
            else {win.clearBridgeProof();win.probeEndpoint()}
        }
    }
    NumberAnimation {
        id: firstArtFade; target: win; property: "stageArtOpacity"; from: 1; to: 0
        duration: 160; easing.type: Easing.InOutQuad
        onFinished: win.maybeRevealBridge()
    }
    SequentialAnimation {
        id: stageMotion
        NumberAnimation { target: win; property: "stageProgress"; to: 1.01; duration: 365; easing.type: Easing.InOutCubic }
        NumberAnimation { target: win; property: "stageProgress"; to: 1; duration: 75; easing.type: Easing.OutCubic }
        onFinished: win.finishPresentation()
    }
    // Shared Element at 0.8x: V6's 580ms entrance / .8 = 725ms.
    // The separate clock is linear so artwork fades at the chosen time,
    // independently of the spring/eased native geometry. Mini stays 440ms.
    ParallelAnimation {
        id: firstStageMotion
        SequentialAnimation {
            NumberAnimation { target: win; property: "stageProgress"; to: 1.01; duration: 602
                easing.type: Easing.BezierSpline; easing.bezierCurve: [0.28,0.13,0.2,1,1,1] }
            NumberAnimation { target: win; property: "stageProgress"; to: 1; duration: 123
                easing.type: Easing.BezierSpline; easing.bezierCurve: [0.25,0.75,0.36,1,1,1] }
        }
        NumberAnimation { target: win; property: "stageTime"; from: 0; to: 1; duration: 725; easing.type: Easing.Linear }
        onFinished: win.finishPresentation()
    }
    NumberAnimation {
        id: reducedStageMotion; target: win; property: "stageProgress"; to: 1
        duration: 130; easing.type: Easing.OutQuad
        onFinished: win.finishPresentation()
    }
    NumberAnimation {
        id: chromeArrival; target: win; property: "stageChrome"; from: 0; to: 1; duration: 150
    }
    Timer {
        id: openingDeadline; interval: 5500
        onTriggered: {
            if (!win.stageOpening) return
            if(win.stageBridgeActive)win.finishBridge(false)
            win.clearOpening(); win.revealFullChrome(); win.afterPresentation(); win.refreshIdleLibrary()
        }
    }
    // Only the playback title-bar X asks. Library exit, the OS close event,
    // updater shutdown, end-of-playlist and deliberate delete/close stay direct.
    function requestPlaybackClose() {
        if (video.idle) { host.closeWindow(); return }
        if (playbackCloseDialog.opened) return
        var action = cfg.playbackCloseAction
        if (action === "Close GoodMPV") { host.closeWindow(); return }
        if (action === "Back to Library") { backToLibrary(); return }
        clickAction.stop(); surface.pendingClickAction = ""
        openMenu = ""; poke()
        playbackCloseDialog.ask()
    }
    function choosePlaybackClose(action, remember) {
        if (video.idle || (action !== "Close GoodMPV" && action !== "Back to Library")) return
        if (remember) st.setKeep("playbackCloseAction", action)
        if (action === "Back to Library") backToLibrary()
        else host.closeWindow()
    }
    // mode: "next" = play the next file, "library" = back to the library, "close" = close GoodMPV
    function deleteCurrent(mode) {
        var p = video.path, t = video.title
        openMenu = ""
        saveProgress(true); library.saveHistory()
        if (mode === "next") video.removeCurrent()      // mpv moves on (or stops) and lets go of the file
        else { if (mode === "library") wantHub = true; video.stop() }
        pendingDelete.paths = [p]; pendingDelete.label = t; pendingDelete.tries = 0; pendingDelete.closeAfter = mode === "close"
        pendingDelete.start()
    }
    Timer {
        id: pendingDelete
        property var paths: []
        property string label: ""
        property int tries: 0
        property bool closeAfter: false
        interval: 700
        onTriggered: {
            if (library.recycleFiles(paths)) { win.toast(label + " moved to the Recycle Bin"); if (closeAfter) host.closeWindow() }
            else if (++tries < 5) start()
            else win.toast("Couldn't delete " + label + " (the file is in use)")
        }
    }
    Timer { interval: 3000; repeat: true; running: !video.idle; onTriggered: win.saveProgress() }

    function toggleFullscreen() {
        if (host.windowTransitionBusy) return
        if (!video.idle && (miniMode || stageAnimating || stageOpening || stageBridgeActive || stagePreparing)) {
            pendingStartFullscreen=true
            if (miniMode) expandMini()
            return
        }
        host.toggleFullscreen()
    }
    // double-click and the square button: fullscreen first goes back to a window
    function toggleMaximized() { if (!host.windowTransitionBusy && !stagePreparing && !stageBridgeActive && !stageAnimating && !stageOpening) host.toggleMaximized() }
    function toggleMenu(name) { openMenu = openMenu === name ? "" : name; poke() }

    Timer { id: hideTimer; interval: cfg.hideDelay === "Never" ? 2147483647 : (parseInt(cfg.hideDelay) || 5) * 1000; onTriggered: if (win.openMenu === "" && !win.overBar && !video.idle && !win.hubShown && !together.startPending && !playbackCloseDialog.opened) win.uiShown = false }
    Timer { id: flashTimer; interval: 1100; onTriggered: flashBox.opacity = 0 }

    // playback progress under the GoodMPV button on the taskbar
    Timer {
        interval: 1000; repeat: true; running: true; triggeredOnStart: true
        onTriggered: host.setTaskProgress(video.idle || video.duration <= 0 ? -1 : video.position / video.duration, video.paused)
    }

    // ------------------------------------------------------------ video
    MpvItem {
        id: video
        // keep subtitles clear of the control bar while it's showing
        subLift: win.uiShown && !video.idle && !win.hubShown && win.height > 0 ? bar.height / win.height : 0
        settings: win.st
        Component.onCompleted: if (startFiles.length > 0) video.openMany(startFiles)
        onFinished: host.closeWindow()
        onMessage: (m) => win.toast(m)
        property string lastPath: ""
        property real lastPos: 0
        property real lastDur: 0
        property bool savedAtBoundary: false
        onPositionChanged: if (!loadingPath && win.sameMedia(path,lastPath) && win.sameMedia(loadedPath,lastPath) &&
                               duration > 0 && position > 0) {
            lastPos = position; lastDur = duration; savedAtBoundary = false
        }
        onFileStateChanged: {
            // Native file-loaded carries the exact playlist entry id. Old
            // queued path/duration notifications never identify a new show.
            if (loadingPath || win.sameMedia(loadedPath,lastPath)) return
            if (lastPath !== "" && !savedAtBoundary) { library.progress(lastPath,lastPos,lastDur); library.saveHistory() }
            lastPath = loadedPath; lastPos = 0; lastDur = 0; savedAtBoundary=false
            tracker.watch(loadedPath)
        }
        onTransitionFrameReady: (token,ok,w,h) => win.capturedStageFrame(token,ok,w,h)
        onOutputPixelsChanged: if(win.stageBridgeActive)Qt.callLater(win.probeEndpoint)
        onLoadFailed: failedPath => {
            if ((win.stageOpening && (win.openingPath === "" || win.sameMedia(win.openingPath,failedPath))) ||
                    (idle && !loadingPath)) {
                win.resetPresentation(); win.wantHub=true; win.refreshIdleLibrary()
            }
        }
        property bool wasIdle: true
        onIdleChanged: {
            if (wasIdle && !idle && win.cfg.startFull && !win.fullscreen) {
                if (win.stageAnimating || win.stageOpening) win.pendingStartFullscreen=true
                else win.toggleFullscreen()
            }
            wasIdle = idle
        }
        onVideoSizeChanged: win.fitVideo()
        // A newly loaded file may have the same dimensions as the last one.
        // Fit once when mpv confirms that file, not on pause/volume changes.
        onVideoFitRequested: (w, h) => win.fitVideo(w, h)
    }

    // window size: remember / fit the video / share of the screen
    function fitVideo(w, h) {
        if (cfg.winSize !== "Fit the video" || fullscreen || host.maximized) return
        var vs = (w !== undefined || h !== undefined) ? [w, h] : video.videoSize
        if (miniMode) return
        if (stageAnimating || stageOpening || stageBridgeActive || stagePreparing) {
            if(vs && vs.length>=2 && Number(vs[0])>0 && Number(vs[1])>0) pendingVideoFit=[Number(vs[0]),Number(vs[1])]
            return
        }
        if (!vs || vs.length < 2) return
        var vw = Number(vs[0]), vh = Number(vs[1])
        if (!isFinite(vw) || !isFinite(vh) || vw <= 0 || vh <= 0) return
        var sw = Screen.desktopAvailableWidth * 0.85, sh = Screen.desktopAvailableHeight * 0.85
        var f = Math.min(1, sw / vw, sh / vh)
        if (!isFinite(f) || f <= 0) return
        resizeCentered(Math.round(vw * f), Math.round(vh * f))
    }
    function resizeCentered(w, h) { host.resizeCentered(w, h) }
    Component.onCompleted: {
        host.setWindowTitle(hostTitle); host.setOnTop(onTopNow)
        var m = cfg.winSize, w = cfg.winW > 0 ? cfg.winW : 1280, h = cfg.winH > 0 ? cfg.winH : 720
        if (m === "50% of screen" || m === "75% of screen") {
            var f = m[0] === "5" ? 0.5 : 0.75
            w = Screen.desktopAvailableWidth * f; h = Screen.desktopAvailableHeight * f
        }
        host.placeOn(cfg.monitor || "last", w, h, cfg.winX, cfg.winY, cfg.lastScreen || "")
    }
    Connections {
        target: host
        function onClosing() {
            win.saveProgress(true)
            win.st.set("lastScreen", host.currentScreen())
            if (!host.fullscreen && !host.maximized) { win.st.set("winW", host.width); win.st.set("winH", host.height); win.st.set("winX", host.x); win.st.set("winY", host.y) }
        }
        function onStateChanged() {
            if (!win.cfg.pauseMin) return
            if (host.minimized && !video.paused && !video.idle) { video.togglePause(); win.pausedByMinimise = true }
            else if (!host.minimized && win.pausedByMinimise) { win.pausedByMinimise = false; if (video.paused) video.togglePause() }
        }
    }

    // Plain click shortcuts remain configurable. A double-LMB enters
    // fullscreen from a window, or goes straight to Mini-player from fullscreen.
    MouseArea {
        id: surface
        objectName: "playbackVideoClickSurface"
        anchors.fill: parent
        enabled: !win.hubShown && !win.stageAnimating
        // While the source frame is being prepared the old video surface is
        // still receiving native input. Consume repeat pairs instead of
        // cancelling/restarting an already accepted presentation request.
        readonly property bool presentationInputBlocked: win.stagePreparing ||
            win.stageBridgeActive || win.stageAnimating || win.stageOpening ||
            win.miniMode || (typeof host.windowTransitionBusy==="boolean" && host.windowTransitionBusy)
        onPresentationInputBlockedChanged: if(presentationInputBlocked) discardPendingClick()
        onEnabledChanged: if(!enabled) discardPendingClick()
        hoverEnabled: true
        acceptedButtons: Qt.LeftButton | Qt.RightButton
        property double usedAt: 0                            // when scrolling last used the held button: then it isn't a click
        property bool used: false
        onUsedAtChanged: used = true
        cursorShape: win.zHeld ? (pressedButtons & Qt.LeftButton ? Qt.ClosedHandCursor : Qt.OpenHandCursor)
                               : (win.uiShown || video.idle ? Qt.ArrowCursor : Qt.BlankCursor)
        property real lx: 0
        property real ly: 0
        onPositionChanged: (m) => {
            if (pressedButtons) {
                if (win.zHeld && (pressedButtons & Qt.LeftButton)) { used = true; video.panBy(m.x - lx, m.y - ly); lx = m.x; ly = m.y; return }
                if (Math.abs(m.x - lx) + Math.abs(m.y - ly) >= 6) used = true
            }
            win.poke()
        }
        onCanceled: used = true
        // A click while a menu is open only closes the menu; it doesn't pause or play.
        // Nor does the click that brings GoodMPV to the front from another app.
        property bool closing: false
        property bool focusing: false
        property double closedAt: 0
        // A press begun during a transition remains part of that consumed
        // gesture even if the frame settles before the second press arrives.
        property double blockedLeftAt: 0
        function blockedLeftGesture() {
            return Date.now()-blockedLeftAt<=Qt.styleHints.mouseDoubleClickInterval
        }
        onPressed: (m) => {
            if(m.button===Qt.LeftButton && presentationInputBlocked) {
                blockedLeftAt=Date.now();used=true;return
            }
            if (pressedButtons !== m.button) { used = true; return } // no plain click for overlapping buttons
            used = false
            lx = m.x; ly = m.y
            focusing = host.focusClick()
            closing = win.openMenu !== ""
            if (m.button === Qt.LeftButton && closing) { win.openMenu = ""; closedAt = Date.now() }
        }
        // Wait for the system double-click interval before dispatching a single click, so
        // double-click fullscreen never also fires the shortcut (which may not be reversible).
        property string pendingClickAction: ""
        function discardPendingClick() {
            if(typeof clickAction!=="undefined" && clickAction) clickAction.stop()
            pendingClickAction=""
        }
        function runPendingClick() {
            var a = pendingClickAction
            pendingClickAction = ""
            if (a !== "" && enabled && !presentationInputBlocked && !video.idle &&
                    !win.settingsOpen && !win.zHeld && !win.consoleOpen &&
                    !wizardLoader.active && !updatePanel.visible && !welcome.shown &&
                    win.openMenu === "" && !playbackCloseDialog.opened && win.keymap["MouseLeft"] === a) win.doAction(a)
        }
        Timer {
            id: clickAction
            interval: Qt.styleHints.mouseDoubleClickInterval + 10
            onTriggered: surface.runPendingClick()
        }
        function isPlainVideoClick(m) {
            return !used && !host.clickScrolled(m.button) && !closing && !focusing && !win.zHeld && !video.idle &&
                    !win.settingsOpen && win.openMenu === "" && Math.abs(m.x - lx) + Math.abs(m.y - ly) < 6
        }
        onReleased: (m) => {
            // Qt can omit its composed clicked signal for a native right click. The matching
            // release is the boundary we need; a held wheel, move, cancel or UI click is not a tap.
            if (m.button !== Qt.RightButton || !isPlainVideoClick(m)) return
            if (win.consoleOpen || wizardLoader.active || updatePanel.visible || welcome.shown ||
                    (win.uiShown && (m.y < topBar.height || m.y >= bar.y))) return
            var right = win.keymap["MouseRight"]
            if (right && right !== "kZoom") win.doAction(right)
        }
        onClicked: (m) => {
            if (m.button !== Qt.LeftButton || presentationInputBlocked || blockedLeftGesture() ||
                    !isPlainVideoClick(m) || Date.now()-closedAt<=Qt.styleHints.mouseDoubleClickInterval) return
            var a = win.keymap["MouseLeft"] || ""
            if (a === "" || a === "kZoom") return
            // Qt delivered a separate click, not a double-click (for example at another
            // position). Don't drop the previous single-click shortcut.
            if (clickAction.running) { clickAction.stop(); runPendingClick() }
            if (!enabled || presentationInputBlocked) return
            pendingClickAction = a
            clickAction.restart()
        }
        onDoubleClicked: (m) => {
            if (m.button !== Qt.LeftButton) { m.accepted = false; return }
            // An accepted native double-click never also dispatches either
            // click's configurable single-LMB action.
            m.accepted = true
            discardPendingClick()
            if (presentationInputBlocked || blockedLeftGesture() || used || closing || focusing ||
                    host.clickScrolled(Qt.LeftButton) || win.zHeld || Date.now() - usedAt < 700 ||
                    Date.now() - closedAt <= Qt.styleHints.mouseDoubleClickInterval ||
                    win.settingsOpen || win.consoleOpen || wizardLoader.active ||
                    updatePanel.visible || welcome.shown || win.openMenu !== "" ||
                    playbackCloseDialog.opened) return
            if (video.idle) win.toggleMaximized()
            else if (win.fullscreen && win.nativeMiniAvailable) win.backToLibrary()
            else win.toggleFullscreen() // no unsupported mini path that could stop playback
        }
        onWheel: (w) => win.scrollVideo(w, pressedButtons)
    }
    MouseArea {                                    // a button held on the video: scrolling belongs to it, also over the controls
        anchors.fill: parent; z: 100001
        acceptedButtons: Qt.NoButton
        enabled: surface.pressed && !win.hubShown && !win.settingsOpen && !playbackCloseDialog.opened && win.openMenu === ""
        onWheel: (w) => win.scrollVideo(w, surface.pressedButtons)
    }

    DropArea {
        enabled: !playbackCloseDialog.opened
        anchors.fill: parent
        onDropped: (d) => { if (d.hasUrls) win.openExternal(d.urls) }
    }

    FileDialog {
        id: fileDialog
        title: "Open a video"
        fileMode: FileDialog.OpenFiles
        nameFilters: ["Videos (*.mkv *.mp4 *.avi *.mov *.webm *.m4v *.ts *.m2ts *.wmv *.flv)", "All files (*)"]
        onAccepted: win.openExternal(selectedFiles)
    }

    // ------------------------------------------------------------ empty state
    Column {
        anchors.centerIn: parent
        spacing: 14
        visible: video.idle && !win.wantHub
        Image { source: "icons/logo.svg"; sourceSize: Qt.size(56, 56); anchors.horizontalCenter: parent.horizontalCenter }
        Text { text: "GoodMPV"; color: win.text1; font.pixelSize: 26; font.weight: Font.DemiBold; anchors.horizontalCenter: parent.horizontalCenter }
        Text { text: "Drop a video here, or"; color: win.text2; font.pixelSize: 14; anchors.horizontalCenter: parent.horizontalCenter }
        Button {
            id: openBtn
            anchors.horizontalCenter: parent.horizontalCenter
            text: "Open a file"
            onClicked: fileDialog.open()
            contentItem: Text { text: openBtn.text; color: "#141418"; font.pixelSize: 14; font.weight: Font.DemiBold; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
            background: Rectangle { implicitWidth: 140; implicitHeight: 38; radius: 9; color: openBtn.hovered ? "#FFAE45" : win.accent }
        }
        Button {
            id: libBtn
            anchors.horizontalCenter: parent.horizontalCenter
            text: "Open the library"
            onClicked: win.wantHub = true
            contentItem: Text { text: libBtn.text; color: win.text1; font.pixelSize: 13; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
            background: Rectangle { implicitWidth: 140; implicitHeight: 34; radius: 9; color: libBtn.hovered ? "#2A2A32" : "transparent"; border.color: "#34343C" }
        }
    }

    // what happens in the Watch together room (joined, disconnected, ready, falling behind...): the same
    // message as "Volume 80%", one after the other when several come at once
    property var notices: []
    function notice(msg) { if (cfg.osd === false) return; notices = notices.concat([msg]).slice(-5); if (!noticeGap.running) nextNotice() }
    function nextNotice() {
        if (notices.length === 0) return
        flash(notices[0], 2600)
        notices = notices.slice(1)
        noticeGap.restart()
    }
    Timer { id: noticeGap; interval: 2800; onTriggered: win.nextNotice() }
    Connections {
        target: together
        function onNotice(msg) { win.notice(msg) }
        // Keep the cancel control visible until the start is committed or canceled.
        function onStartChanged() { win.poke() }
    }
    Connections { target: anime4k; function onMessage(msg) { win.notice(msg) } }

    // ------------------------------------------------------------ library
    // library zoom, like a browser: the pages are laid out smaller or bigger, then scaled to fill
    readonly property real libZoom: Math.max(0.5, Math.min(2, (parseInt(String(win.cfg.libZoom || "100")) || 100) / 100))
    function zoomLibrary(d) {
        var steps = [50, 67, 75, 80, 90, 100, 110, 125, 150, 175, 200]
        var cur = Math.round(win.libZoom * 100), i = steps.indexOf(cur)
        if (i < 0) i = steps.indexOf(100)
        var n = d === 0 ? 100 : steps[Math.max(0, Math.min(steps.length - 1, i + d))]
        win.st.setKeep("libZoom", n + "%")
        win.toast("Library " + n + "%")
    }
    Hub {
        id: hub
        anchors.fill: parent
        zoom: win.libZoom
        visible: win.hubShown && !wizardLoader.active      // not drawn behind the setup
        motionCovered: win.settingsOpen || win.consoleOpen || win.stageAnimating || win.stageOpening || win.stageBridgeActive
        canBack: hub.page === "show" || hub.searchOpen || (hub.alternateHome && hub.layoutCursor > 0)
        canForward: win.fwdStack.length > 0 || (hub.alternateHome && hub.page === "home" && hub.layoutCursor < hub.layoutHistory.length-1)
        roomText: win.roomText
        roomTip: together.state === "reconnecting" ? together.status : ""
        // A single analytic texture pass only while the actual video is
        // floating/moving. Idle/full Library stays on its ordinary path.
        layer.enabled: win.stageMaskActive
        layer.effect: ShaderEffect {
            property vector4d videoRect: Qt.vector4d(win.stageRect.x,win.stageRect.y,win.stageRect.width,win.stageRect.height)
            property vector2d viewportSize: Qt.vector2d(hub.width,hub.height)
            property real cornerRadius: win.stageCorner
            fragmentShader: "shaders/video-hole.frag.qsb"
        }
        onPlay: (path, playlist) => win.playFrom(path,playlist,
            typeof hub.requestedPlayRect === "undefined" ? null : hub.requestedPlayRect,
            typeof hub.requestedPlayArt === "undefined" ? "" : hub.requestedPlayArt)
        onOpenSettings: win.openSettings()
        onToast: (m) => win.toast(m)
        onRequestRenameReview: folders => win.openRenameReview(folders, false)
        // Transfer focus directly while Hub's search field still holds it.
        // Clearing it first can leave Qt's internal root item focused.
        onSearchFocusReleased: {
            if (hub.searchHasFocus && !win.settingsOpen && !win.consoleOpen && !wizardLoader.active &&
                    !updatePanel.visible && !welcome.shown && win.openMenu === "")
                keys.forceActiveFocus()
        }
    }
    MouseArea {                                    // Ctrl + mouse wheel over the library: zoom
        anchors.fill: parent; z: 1
        enabled: win.hubShown; acceptedButtons: Qt.NoButton
        onWheel: (w) => {
            if (!(w.modifiers & Qt.ControlModifier)) { w.accepted = false; return }
            var now = Date.now()
            if (now - win.lastWheelZoom > 120) { win.zoomLibrary(w.angleDelta.y > 0 ? 1 : -1); win.lastWheelZoom = now }
            w.accepted = true
        }
    }
    property double lastWheelZoom: 0

    // One-time poster bridge for a new title: the real video starts in the
    // same native region. Its artwork fades as that exact file becomes ready.
    Rectangle {
        id: transitionFrame
        objectName: "transitionVideoFrame"
        z: 17
        x: win.stageRect.x; y: win.stageRect.y; width: win.stageRect.width; height: win.stageRect.height
        color: "black"; radius: win.stageCorner; clip: true
        visible: win.stageBridgeActive && win.stageFrameToken!=="" && transitionFrameImage.status===Image.Ready
        Image {
            id: transitionFrameImage
            objectName: "transitionVideoFrameImage"
            anchors.fill: parent; fillMode: Image.PreserveAspectFit
            asynchronous: false; cache: false
            source: win.stageFrameToken ? "image://motionframe/"+win.stageFrameToken : ""
            onStatusChanged: {
                if(status===Image.Ready){Qt.callLater(win.maybePrepaint);Qt.callLater(win.maybeFadeBridgeArt);Qt.callLater(win.maybeRevealBridge)}
                else if(status===Image.Error && win.stagePreparing)Qt.callLater(win.preparedFallback)
                else if(status===Image.Error && win.stageBridgeActive) {
                    win.releaseFrame(win.stageFrameToken);win.stageFrameToken="";win.stageFramePath=""
                    win.clearBridgeProof()
                    if(win.stageBridgeFirst){firstArtFade.stop();win.stageArtOpacity=1;win.stageArtFadeBegun=false}
                }
            }
        }
    }
    Rectangle {
        id: openingBridge
        objectName: "openingVideoArtwork"
        z: 18
        x: win.stageRect.x; y: win.stageRect.y; width: win.stageRect.width; height: win.stageRect.height
        radius: win.stageCorner
        color: "#0B0C10"
        readonly property real fadeTime: win.chosenMotion==="full" ? win.stageTime : win.stageProgress
        opacity: win.stageOpening && win.openingHasArtwork ? (win.stageBridgeActive ? win.stageArtOpacity :
                    (win.openingReady ? Math.max(0,1-Math.max(0,fadeTime-.30)/.58) : 1)) : 0
        visible: win.stageOpening && win.openingHasArtwork && opacity>0
        clip: true
        Image {
            id: openingArtImage
            anchors.fill: parent; source: win.openingArt; fillMode: Image.PreserveAspectCrop
            asynchronous: true; cache: true
            onStatusChanged: if(status===Image.Ready)Qt.callLater(win.readyFirstArtwork)
        }
    }
    MiniPlayer {
        id: miniPlayer
        z: 20
        x: win.stageRect.x; y: win.stageRect.y; width: win.stageRect.width; height: win.stageRect.height
        corner: win.stageCorner
        visible: win.miniMode && !video.idle && (!win.stageAnimating || win.chosenMotion==="reduced" || win.stageProgress>.70)
        opacity: win.stageAnimating ? (win.chosenMotion==="reduced" ? win.stageProgress :
                    Math.max(0,Math.min(1,(win.stageProgress-.70)/.30))) : 1
        interactionEnabled: !win.stagePreparing && !win.stageBridgeActive && (!win.stageAnimating || win.stageProgress>.86)
        animateChrome: win.chosenMotion==="full"
        safeBounds: win.miniBounds
        // Hidden/full/minimized mini chrome does not subscribe to per-frame
        // playback progress. Visible progress is sampled from notifications,
        // not a new timer; seeking still uses the exact duration.
        readonly property bool feedActive: visible && !host.minimized
        mediaTitle: feedActive ? (win.cfg.titleFmt==="File name" ? video.fileName : String(video.title||"").split(" · ")[0]) : ""
        episodeText: feedActive ? (win.cfg.titleFmt==="File name" ? video.title :
                     (String(video.title||"").split(" · ").slice(1).join(" · ") || (video.paused?"Paused":"Playing"))) : ""
        paused: feedActive && video.paused
        position: feedActive ? Math.max(0, Math.floor(Number(video.position||0)*4)/4) : 0
        duration: feedActive ? video.duration : 0
        accent: win.accent
        onGeometryRequested: (r,persist) => win.persistMini(r,persist)
        onExpandRequested: win.expandMini()
        onCloseRequested: win.closeMini()
        onPauseRequested: video.togglePause()
        onSeekRequested: seconds => video.seekTo(seconds)
    }

    // ------------------------------------------------------------ top bar (title + window buttons, like the mockup)
    Rectangle {
        id: topBar
        anchors { left: parent.left; right: parent.right; top: parent.top }
        height: 32
        visible: !win.hubShown
        color: video.idle ? "transparent" : "#8C000000"
        opacity: (win.uiShown || video.idle ? 1 : 0) * win.stageChrome
        Behavior on opacity { NumberAnimation { duration: 180 } }
        MouseArea { anchors.fill: parent; hoverEnabled: true; onDoubleClicked: win.toggleMaximized(); onPositionChanged: win.poke() }
        Row {
            visible: !video.idle
            anchors { left: parent.left; leftMargin: 14; right: miniTitleBtn.visible ? miniTitleBtn.left : topBtns.left; rightMargin: 10; verticalCenter: parent.verticalCenter }
            spacing: 10
            Text { id: ttl; text: win.shownTitle; color: "#F2F2F2"; font.pixelSize: 13; font.weight: Font.DemiBold; elide: Text.ElideRight
                width: Math.min(implicitWidth, parent.width - (qTag.visible ? qTag.width + 10 : 0)); anchors.verticalCenter: parent.verticalCenter }
            Rectangle { id: qTag; visible: qText.text !== ""; width: qText.implicitWidth + 12; height: 18; radius: 4; color: "transparent"; border.color: "#4DFFFFFF"
                anchors.verticalCenter: parent.verticalCenter
                Text { id: qText; anchors.centerIn: parent; color: "#D6D6D6"; font.pixelSize: 11; font.weight: Font.DemiBold
                    text: { var vs = video.videoSize, w = vs[0] || 0; return w >= 3200 ? "4K" : w >= 2400 ? "1440p" : w >= 1800 ? "1080p" : w >= 1200 ? "720p" : w > 0 ? vs[1] + "p" : "" } } }
        }
        IconButton {
            id: miniTitleBtn; objectName: "playbackMiniplayerButton"
            visible: !video.idle && win.nativeMiniAvailable
            anchors.right: topBtns.left; anchors.verticalCenter: parent.verticalCenter
            width: 35; height: 30; glyph: "unfullscreen"; iconSize: 16
            tip: "Mini-player (keep playing)"; onClicked: win.backToLibrary()
        }
        WinButtons { id: topBtns; objectName: "playbackWindowButtons"; anchors.right: parent.right; btnW: 40; btnH: 32; hover: "#24FFFFFF"; closeAction: function() { win.requestPlaybackClose() } }
    }

    // ------------------------------------------------------------ flash / zoom pill
    Rectangle {
        id: flashBox; z: 70
        anchors { horizontalCenter: parent.horizontalCenter; top: parent.top; topMargin: 46 }
        height: flashText.implicitHeight + 14; radius: height / 2; width: flashText.implicitWidth + 28
        color: "#B3000000"; opacity: 0; visible: !win.zHeld
        Behavior on opacity { NumberAnimation { duration: 160 } }
        Text { id: flashText; anchors.centerIn: parent; color: "#E8E8E8"; font.pixelSize: win.cfg.osdSize || 13 }
    }
    Rectangle {
        anchors { horizontalCenter: parent.horizontalCenter; top: parent.top; topMargin: 46 }
        visible: win.zHeld
        height: 32; radius: 16; width: zRow.implicitWidth + 28
        color: "#B3000000"
        Row {
            id: zRow; anchors.centerIn: parent; spacing: 10
            Text { text: Math.round(Math.pow(2, video.zoom) * 100) + "%"; color: "#E8E8E8"; font.pixelSize: 13; font.weight: Font.Bold }
            Text { text: "Drag to move · scroll to zoom · press Z twice to reset"; color: "#B8B8B8"; font.pixelSize: 13 }
        }
    }

    // ------------------------------------------------------------ control bar
    // One button per direction: left-click skips (5/10/30 s from Settings), middle-click jumps a
    // chapter, right-click steps one frame.
    component SkipButton: IconButton {
        id: sk
        property int dir: 1
        glyph: (dir < 0 ? "back" : "fwd") + ([5, 10, 30].indexOf(win.seekStep) >= 0 ? win.seekStep : 10); iconSize: 20
        tip: (dir < 0 ? "Back " : "Forward ") + win.seekStep + " seconds (" + (dir < 0 ? "←" : "→") + ")\nMiddle-click: " + (dir < 0 ? "previous" : "next")
             + " chapter\nRight-click: " + (dir < 0 ? "previous" : "next") + " frame"
        onClicked: { video.seekBy(dir * win.seekStep); win.poke() }
        function other(button) {
            if (button === Qt.MiddleButton) video.chapterStep(dir)
            else video.frameStep(dir)
            win.poke()
        }
        MouseArea { anchors.fill: parent; acceptedButtons: Qt.RightButton; onPressed: (m) => sk.other(m.button) }
    }

    component IconButton: Button {
        id: ib
        property string glyph: ""
        property int iconSize: 18
        property bool active: false
        property string tip: ""
        property string badge: ""
        property color badgeColor: "#5BD69A"
        property color dot: "transparent"
        property real dim: 1
        implicitWidth: 36 * win.k; implicitHeight: 36 * win.k
        padding: 0
        focusPolicy: Qt.NoFocus
        hoverEnabled: true
        ToolTip.visible: hovered && tip !== "" && win.openMenu === ""
        ToolTip.delay: 600
        ToolTip.text: tip
        contentItem: Item {
            Image { anchors.centerIn: parent; source: ib.glyph !== "" ? "icons/" + ib.glyph + ".svg" : ""; sourceSize: Qt.size(ib.iconSize * win.k, ib.iconSize * win.k); opacity: (ib.enabled ? 1 : 0.35) * ib.dim }
            Rectangle {
                visible: ib.badge !== ""
                anchors { top: parent.top; right: parent.right; topMargin: 3 * win.k; rightMargin: 1 * win.k }
                width: Math.max(14, bt.implicitWidth + 6) * win.k; height: 14 * win.k; radius: height / 2; color: ib.badgeColor
                Text { id: bt; anchors.centerIn: parent; text: ib.badge; color: "#0B0B0E"; font.pixelSize: Math.round(10 * win.k); font.weight: Font.Black }
            }
            Rectangle {
                visible: ib.dot !== Qt.color("transparent")
                anchors { top: parent.top; right: parent.right; topMargin: 7 * win.k; rightMargin: 7 * win.k }
                width: 7 * win.k; height: width; radius: width / 2; color: ib.dot; border.color: "#111111"; border.width: 2
            }
        }
        background: Rectangle { radius: 8; color: ib.active ? "#2EFFFFFF" : (ib.hovered && ib.enabled ? "#1FFFFFFF" : "transparent") }
    }

    Rectangle {
        id: bar
        objectName: "playbackBar"
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
        height: 68 * win.k + (controls.twoRows ? controls.rowHeight + controls.rowGap : 0)
        color: "#9E000000"
        visible: !video.idle && !win.hubShown
        opacity: (win.uiShown ? 1 : 0) * win.stageChrome
        enabled: win.uiShown && !win.hubShown
        Behavior on opacity { NumberAnimation { duration: 180 } }
        HoverHandler { onHoveredChanged: { win.overBar = hovered; win.poke() } }

        // seek bar
        Item {
            id: seek
            property bool noWindowDrag: true
            anchors { left: parent.left; right: parent.right; top: parent.top; leftMargin: 16; rightMargin: 16 }
            height: 22
            readonly property real frac: video.duration > 0 ? Math.min(1, video.position / video.duration) : 0
            property real dragFrac: -1
            readonly property real shown: dragFrac >= 0 ? dragFrac : frac

            Rectangle {
                id: track
                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter }
                height: seekMouse.containsMouse || seek.dragFrac >= 0 ? 6 : 4
                radius: height / 2
                color: "#38FFFFFF"
                Behavior on height { NumberAnimation { duration: 100 } }
                Rectangle {
                    height: parent.height; radius: parent.radius; color: "#52FFFFFF"
                    width: video.duration > 0 ? parent.width * Math.min(1, video.cacheTime / video.duration) : 0
                }
                Rectangle { height: parent.height; radius: parent.radius; color: win.accent; width: parent.width * seek.shown }
                Repeater {
                    model: video.chapters
                    Rectangle { x: track.width * modelData - 1; width: 2; height: track.height; color: "#000000"; visible: modelData > 0.001 }
                }
                Rectangle {
                    width: 12; height: 12; radius: 6; color: win.accent
                    x: track.width * seek.shown - 6; anchors.verticalCenter: parent.verticalCenter
                }
            }
            Rectangle {
                visible: seekMouse.containsMouse || seek.dragFrac >= 0
                property real f: seek.dragFrac >= 0 ? seek.dragFrac : Math.max(0, Math.min(1, seekMouse.mouseX / seek.width))
                x: Math.max(0, Math.min(seek.width - width, seek.width * f - width / 2))
                y: -22
                width: hoverTime.implicitWidth + 14; height: 20; radius: 4; color: "#F2F2F2"
                Text { id: hoverTime; anchors.centerIn: parent; text: win.fmt(parent.f * video.duration); color: "#000000"; font.pixelSize: 11; font.weight: Font.DemiBold }
            }
            MouseArea {
                id: seekMouse
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                acceptedButtons: Qt.LeftButton | Qt.RightButton
                function f(x) { return Math.max(0, Math.min(1, x / width)) }
                property bool rightBtn: false
                onPressed: (m) => {
                    rightBtn = m.button === Qt.RightButton
                    if (rightBtn) {                        // right-click: jump to the chapter nearest the cursor
                        var cs = video.chapters, at = f(m.x), best = -1
                        for (var i = 0; i < cs.length; i++) if (best < 0 || Math.abs(cs[i] - at) < Math.abs(best - at)) best = cs[i]
                        if (best >= 0) { video.seekFraction(best, true); win.poke() }
                        return
                    }
                    seek.dragFrac = f(m.x); video.seekFraction(seek.dragFrac, false)
                }
                onPositionChanged: (m) => { if (pressed && !rightBtn) { seek.dragFrac = f(m.x); video.seekFraction(seek.dragFrac, false) } }
                onReleased: (m) => { if (rightBtn) return; video.seekFraction(f(m.x), true); seek.dragFrac = -1 }
                onCanceled: {
                    if (!rightBtn && seek.dragFrac >= 0) video.cancelSeekPreview()
                    seek.dragFrac = -1
                }
                // scroll on the timeline: up jumps forward, down jumps back (one skip step per notch)
                property real wheelAcc: 0
                onWheel: (w) => {
                    wheelAcc += w.angleDelta.y
                    var notches = wheelAcc > 0 ? Math.floor(wheelAcc / 120) : Math.ceil(wheelAcc / 120)
                    if (notches === 0) return
                    wheelAcc -= notches * 120
                    video.seekBy(notches * win.seekStep); win.poke()
                }
            }
        }

        // buttons: stay centred where there is room, move within the free space otherwise.
        // At narrow widths a second row keeps every control available without overlap.
        Item {
            id: controls
            objectName: "playbackControls"
            anchors { left: parent.left; right: parent.right; top: seek.bottom; leftMargin: 16; rightMargin: 16 }
            readonly property real rowHeight: 40 * win.k
            readonly property real rowGap: 4
            readonly property real groupGap: 8
            readonly property bool twoRows: leftGroup.width + playGroup.width + rightGroup.width + 2 * groupGap > width
            readonly property bool sidesFit: leftGroup.width + rightGroup.width + groupGap <= width
            height: rowHeight * (twoRows ? 2 : 1) + (twoRows ? rowGap : 0)

            Row {
                id: leftGroup
                objectName: "playbackLeftGroup"
                x: 0
                y: (controls.twoRows ? controls.rowHeight + controls.rowGap : 0) + (controls.rowHeight - height) / 2
                spacing: 2
                IconButton { glyph: "library"; iconSize: 16; tip: "Back to the library"; onClicked: win.backToLibrary() }
                IconButton { glyph: "settings"; tip: "Settings"; onClicked: win.openSettings() }
                IconButton { id: audioBtn; glyph: "audio"; tip: "Audio"; active: win.openMenu === "audio"; onClicked: win.toggleMenu("audio") }
                IconButton { id: subsBtn; glyph: "subs"; tip: "Subtitles"; active: win.openMenu === "subs"; onClicked: { subsMenu.view = "main"; win.toggleMenu("subs") }
                    dot: subs.status === "busy" ? "#FFC266" : subs.status === "ok" ? "#5BD69A" : subs.status === "error" ? "#FF8A8A" : "transparent" }
                IconButton { glyph: video.muted || video.volume === 0 ? "muted" : "volume"; tip: video.muted ? "Unmute (M)" : "Mute (M)"; onClicked: video.toggleMute() }
                Slider {
                    id: vol
                    width: 72; height: 36
                    from: 0; to: video.volumeMax
                    value: video.muted ? 0 : video.volume
                    focusPolicy: Qt.NoFocus
                    onMoved: video.setVolume(value)
                    background: Rectangle {
                        x: vol.leftPadding; y: vol.topPadding + vol.availableHeight / 2 - height / 2
                        width: vol.availableWidth; height: 4; radius: 2; color: "#38FFFFFF"
                        Rectangle { width: vol.visualPosition * parent.width; height: parent.height; radius: 2; color: "#F2F2F2" }
                    }
                    handle: Rectangle {
                        x: vol.leftPadding + vol.visualPosition * (vol.availableWidth - width); y: vol.topPadding + vol.availableHeight / 2 - height / 2
                        width: 12; height: 12; radius: 6; color: "#F2F2F2"
                    }
                }
                Text {
                    objectName: "playbackTime"
                    anchors.verticalCenter: parent.verticalCenter
                    leftPadding: 12
                    text: win.cfg.timeFmt === "Time left" ? "−" + win.fmt(video.duration - video.position) : win.fmt(video.position) + " / " + win.fmt(video.duration)
                    color: "#E0E0E0"; font.pixelSize: 12; font.features: { "tnum": 1 }
                }
            }

            Row {
                id: playGroup
                objectName: "playbackMiddleGroup"
                // If the sides cannot share the lower row, keep the right group here.
                x: {
                    var start = controls.twoRows ? 0 : leftGroup.width + controls.groupGap
                    var end = controls.width - width - (controls.twoRows && controls.sidesFit ? 0 : rightGroup.width + controls.groupGap)
                    return Math.max(start, Math.min((controls.width - width) / 2, end))
                }
                y: (controls.rowHeight - height) / 2
                spacing: 6
                IconButton { glyph: "prevfile"; iconSize: 16; tip: "Previous file"; enabled: video.hasPrev; onClicked: video.fileStep(-1) }
                SkipButton { id: backSkip; dir: -1 }
                IconButton {
                    objectName: "playbackPlayPause"
                    glyph: together.startPending ? "clock" : (video.paused ? "play" : "pause")
                    iconSize: 20; implicitWidth: 40 * win.k; implicitHeight: 40 * win.k
                    active: together.startPending; dot: together.startPending ? "#FFC266" : "transparent"
                    tip: together.startPending ? "Cancel synchronized start" + (together.startText ? "\n" + together.startText : "")
                                               : (video.paused ? "Play" : "Pause") + win.keyTip("kPlay")
                    Accessible.name: tip
                    onClicked: video.togglePause()
                }
                SkipButton { id: fwdSkip; dir: 1 }
                IconButton { glyph: "nextfile"; iconSize: 16; tip: "Next file"; enabled: video.hasNext; onClicked: video.fileStep(1) }
            }

            Row {
                id: rightGroup
                objectName: "playbackRightGroup"
                anchors.right: parent.right
                y: (controls.twoRows && controls.sidesFit ? controls.rowHeight + controls.rowGap : 0) + (controls.rowHeight - height) / 2
                spacing: 2
                IconButton { id: togetherBtn; objectName: "watchTogetherButton"; glyph: "together"
                    tip: together.state === "reconnecting" ? together.status : together.state === "in" ? "Watch together: " + together.summary + (together.startPending && together.startText ? "\n" + together.startText : "") : "Watch together"
                    active: win.openMenu === "together"
                    badge: together.state === "in" ? String(together.users.length) : together.state === "reconnecting" ? "…" : ""; badgeColor: together.allReady && !together.startPending ? "#5BD69A" : "#FFC266"
                    onClicked: win.toggleMenu("together") }
                IconButton { id: simklBtn; objectName: "playbackTrackerButton"; visible: tracker.curState !== "off"
                    glyph: tracker.curState === "none" ? "simkl_none" : tracker.curState === "watched" ? "simkl_watched" : "simkl_watching"
                    dim: tracker.curState === "checking" ? 0.5 : 1
                    tip: tracker.curState === "none" ? tracker.curService + ": no match" : tracker.curState === "watched" ? tracker.curService + ": marked as watched" : tracker.curState === "checking" ? tracker.curService + ": looking it up…" : tracker.curService + ": watching"
                    active: win.openMenu === "simkl"; onClicked: win.toggleMenu("simkl") }
                IconButton { id: binBtn; glyph: "bin"; tip: "Delete"; active: win.openMenu === "bin"; onClicked: win.toggleMenu("bin") }
                IconButton { id: infoBtn; glyph: "info"; tip: "File info"; active: win.openMenu === "info"; onClicked: { infoPanel.rows = video.info().rows; win.toggleMenu("info") } }
                IconButton { objectName: "playbackFullscreen"; glyph: win.fullscreen ? "unfullscreen" : "fullscreen"; tip: "Fullscreen" + win.keyTip("kFull"); onClicked: win.toggleFullscreen() }
            }
        }
    }

    // ------------------------------------------------------------ menus
    component MenuPanel: Rectangle {
        color: win.panel
        radius: 10
        border.color: win.line
        border.width: 1
        visible: false
        z: 10
        MouseArea { anchors.fill: parent; hoverEnabled: true; onContainsMouseChanged: win.overBar = containsMouse }
        // the wheel over a menu scrolls the menu (plain, 100 px a notch) and never reaches the video,
        // where it would change the volume
        MouseArea {
            anchors.fill: parent; z: 100; acceptedButtons: Qt.NoButton
            onWheel: (w) => {
                w.accepted = true
                var kids = parent.children
                for (var i = 0; i < kids.length; i++) {
                    var f = kids[i]
                    if (f.visible && f.contentHeight !== undefined && f.contentY !== undefined && f.flickableDirection !== undefined) {
                        var d = (w.pixelDelta.y !== 0 && w.angleDelta.y % 120 !== 0) ? w.pixelDelta.y : w.angleDelta.y / 120 * 100
                        f.contentY = Math.max(0, Math.min(Math.max(0, f.contentHeight - f.height), f.contentY - d))
                        return
                    }
                }
            }
        }
    }
    component SectionLabel: Text {
        leftPadding: 12; topPadding: 8; bottomPadding: 4
        color: win.text2; font.pixelSize: 11; font.weight: Font.DemiBold; font.capitalization: Font.AllUppercase; font.letterSpacing: 0.6
    }
    component MenuRow: Rectangle {
        id: mr
        property string label: ""
        property string detail: ""
        property bool checked: false
        property string icon: ""
        property color tint: win.text1
        signal picked()
        width: parent ? parent.width : 0
        height: 34; radius: 6
        color: ma.containsMouse ? "#14FFFFFF" : "transparent"
        Image { x: 10; anchors.verticalCenter: parent.verticalCenter; source: "icons/check.svg"; sourceSize: Qt.size(14, 14); visible: mr.checked && mr.icon === "" }
        Image { x: 10; anchors.verticalCenter: parent.verticalCenter; source: mr.icon !== "" ? "icons/" + mr.icon + ".svg" : ""; sourceSize: Qt.size(16, 16); visible: mr.icon !== "" }
        Text {
            x: 32; anchors.verticalCenter: parent.verticalCenter; width: parent.width - 44
            text: mr.label + (mr.detail !== "" ? "  <font color='#8E8E98'>" + mr.detail + "</font>" : "")
            textFormat: Text.StyledText
            color: mr.tint; font.pixelSize: 13; font.weight: mr.checked ? Font.DemiBold : Font.Normal; elide: Text.ElideRight
        }
        MouseArea { id: ma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: mr.picked() }
    }
    component StepBtn: Button {
        id: sb
        implicitWidth: 28; implicitHeight: 26; padding: 0; focusPolicy: Qt.NoFocus
        contentItem: Text { text: sb.text; color: win.text1; font.pixelSize: 15; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
        background: Rectangle { radius: 6; color: sb.hovered ? "#2A2A32" : "#222228"; border.color: "#30303A" }
    }
    component StepRow: Item {
        id: sr
        property string label: ""
        property string value: ""
        signal minus()
        signal plus()
        width: parent ? parent.width : 0
        height: 36
        Text { x: 12; anchors.verticalCenter: parent.verticalCenter; text: sr.label; color: win.text1; font.pixelSize: 13 }
        Row {
            anchors { right: parent.right; rightMargin: 6; verticalCenter: parent.verticalCenter }
            spacing: 4
            StepBtn { text: "−"; onClicked: sr.minus() }
            Text { width: 64; anchors.verticalCenter: parent.verticalCenter; horizontalAlignment: Text.AlignHCenter; text: sr.value; color: win.text1; font.pixelSize: 13; font.features: { "tnum": 1 } }
            StepBtn { text: "+"; onClicked: sr.plus() }
        }
    }

    function menuX(btn, w) {
        var p = btn.mapToItem(win.contentItem, 0, 0)
        return Math.max(8, Math.min(win.width - w - 8, p.x))
    }

    MenuPanel {
        id: audioMenu
        visible: win.openMenu === "audio" && win.uiShown
        width: 340
        height: Math.min(audioCol.implicitHeight + 12, win.height - bar.height - 24)
        x: visible ? win.menuX(audioBtn, width) : 0
        anchors { bottom: bar.top; bottomMargin: 8 }
        Flickable {
            anchors.fill: parent; anchors.margins: 6
            contentHeight: audioCol.implicitHeight; clip: true
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { policy: audioCol.implicitHeight > height ? ScrollBar.AsNeeded : ScrollBar.AlwaysOff }
            Column {
                id: audioCol
                width: parent.width
                SectionLabel { text: "Audio track" }
                Repeater {
                    model: video.audioTracks
                    MenuRow { label: modelData.name; detail: modelData.detail; checked: modelData.selected; onPicked: video.setAudioTrack(modelData.id) }
                }
                Text { visible: video.audioTracks.length === 0; leftPadding: 32; height: 30; verticalAlignment: Text.AlignVCenter; text: "No audio in this file"; color: win.text2; font.pixelSize: 13 }
                Rectangle { width: parent.width; height: 1; color: win.line }
                StepRow { label: "Delay"; value: (video.audioDelay >= 0 ? "+" : "") + video.audioDelay.toFixed(win.delayStep < 0.1 ? 2 : 1) + " s"; onMinus: video.addAudioDelay(-win.delayStep); onPlus: video.addAudioDelay(win.delayStep) }
            }
        }
    }

    MenuPanel {
        id: subsMenu
        objectName: "subtitleTrackMenu"
        property string view: "main"
        property bool allLangs: false
        // Selected, external, preferred-language and English tracks stay in the first section.
        readonly property int others: {
            var n = 0
            for (var i = 0; i < video.subTracks.length; i++) if (video.subTracks[i].mine === false) n++
            return n
        }
        function clampTrackScroll() {
            var top = subsTrackFlick.originY
            var bottom = top + Math.max(0, subsTrackFlick.contentHeight - subsTrackFlick.height)
            subsTrackFlick.contentY = Math.max(top, Math.min(bottom, subsTrackFlick.contentY))
        }
        function toggleOtherLanguages() {
            if (others > 0) allLangs = !allLangs
        }
        onAllLangsChanged: if (!allLangs) Qt.callLater(clampTrackScroll)
        onOthersChanged: if (!others) allLangs = false
        visible: win.openMenu === "subs" && win.uiShown
        onVisibleChanged: if (!visible) {
            view = "main"
            allLangs = false
            Qt.callLater(() => { if (!subsMenu.visible) subsTrackFlick.contentY = subsTrackFlick.originY })
        }
        width: view === "search" ? 380 : 320
        height: Math.min((view === "search" ? searchCol.implicitHeight : subsCol.implicitHeight) + 12, win.height - bar.height - 24)
        x: visible ? win.menuX(subsBtn, width) : 0
        anchors { bottom: bar.top; bottomMargin: 8 }
        Flickable {
            id: subsTrackFlick
            objectName: "subtitleTrackList"
            visible: subsMenu.view === "main"
            anchors.fill: parent; anchors.margins: 6
            contentHeight: subsCol.implicitHeight; clip: true
            boundsBehavior: Flickable.StopAtBounds
            onContentHeightChanged: if (!subsMenu.allLangs) Qt.callLater(subsMenu.clampTrackScroll)
            onHeightChanged: if (!subsMenu.allLangs) Qt.callLater(subsMenu.clampTrackScroll)
            Column {
                id: subsCol
                width: parent.width
                SectionLabel { text: "Subtitles" }
                MenuRow {
                    label: "Off"
                    checked: { for (var i = 0; i < video.subTracks.length; i++) if (video.subTracks[i].selected) return false; return true }
                    onPicked: video.setSubTrack(0)
                }
                Repeater {                              // your language and English, plus selected / external tracks
                    model: video.subTracks
                    MenuRow {
                        objectName: "subtitleTrackPrimary-" + modelData.id
                        visible: modelData.mine !== false
                        label: modelData.name; detail: modelData.detail; checked: modelData.selected
                        onPicked: video.setSubTrack(modelData.id)
                    }
                }
                Text {
                    objectName: "subtitleNoPreferredTracks"
                    visible: video.subTracks.length > 0 && subsMenu.others === video.subTracks.length
                    width: parent.width; leftPadding: 32; rightPadding: 8; height: 30
                    verticalAlignment: Text.AlignVCenter; elide: Text.ElideRight
                    text: "None in " + (win.cfg.subLang && win.cfg.subLang !== "Off" && win.cfg.subLang !== "English" ? win.cfg.subLang + " or English" : "English")
                    color: win.text2; font.pixelSize: 13
                }
                Rectangle {                             // the other languages, folded away
                    objectName: "subtitleOtherLanguagesToggle"
                    readonly property bool expanded: subsMenu.allLangs
                    readonly property int otherCount: subsMenu.others
                    visible: otherCount > 0
                    width: parent.width; height: 30; radius: 6
                    color: otherLangMouse.containsMouse ? "#14FFFFFF" : "transparent"
                    Image {
                        x: 10; anchors.verticalCenter: parent.verticalCenter
                        source: "icons/chevron.svg"; sourceSize: Qt.size(14, 14); opacity: 0.7
                        rotation: subsMenu.allLangs ? 90 : 0
                        Behavior on rotation { NumberAnimation { duration: 120 } }
                    }
                    Text {
                        x: 32; anchors.verticalCenter: parent.verticalCenter; width: parent.width - 44
                        text: (subsMenu.allLangs ? "Hide other languages" : "Other languages") + "  <font color='#8E8E98'>" + subsMenu.others + "</font>"
                        textFormat: Text.StyledText; color: win.text1; font.pixelSize: 13; elide: Text.ElideRight
                    }
                    MouseArea {
                        id: otherLangMouse; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                        onClicked: subsMenu.toggleOtherLanguages()
                    }
                    Accessible.role: Accessible.Button
                    Accessible.name: (expanded ? "Hide other languages" : "Other languages") + " (" + otherCount + ")"
                    Accessible.onPressAction: subsMenu.toggleOtherLanguages()
                }
                Repeater {
                    model: video.subTracks
                    MenuRow {
                        objectName: "subtitleTrackOther-" + modelData.id
                        visible: modelData.mine === false && subsMenu.allLangs
                        label: modelData.name; detail: modelData.detail; checked: modelData.selected
                        onPicked: video.setSubTrack(modelData.id)
                    }
                }
                Rectangle { width: parent.width; height: 1; color: win.line }
                StepRow { label: "Delay"; value: (video.subDelay >= 0 ? "+" : "") + video.subDelay.toFixed(win.delayStep < 0.1 ? 2 : 1) + " s"; onMinus: video.addSubDelay(-win.delayStep); onPlus: video.addSubDelay(win.delayStep) }
                StepRow { label: "Size"; value: (win.cfg.subSize || 100) + "%"; onMinus: video.addSubScale(-0.1); onPlus: video.addSubScale(0.1) }
                Rectangle { width: parent.width; height: 1; color: win.line }
                Switch {
                    id: forceStyle
                    objectName: "forceSubtitleFontToggle"
                    width: parent.width; height: 36; padding: 0; leftPadding: 12; rightPadding: 8
                    text: "Forced subtitle font"
                    checked: win.cfg.forceSubStyle !== false
                    onToggled: settings.setKeep("forceSubStyle", checked)
                    Accessible.description: "Use your subtitle appearance. Turn off to keep the subtitle file's own styling."
                    ToolTip.visible: hovered; ToolTip.delay: 650; ToolTip.text: Accessible.description
                    background: Rectangle { radius: 6; color: forceStyle.hovered ? "#14FFFFFF" : "transparent" }
                    contentItem: Text {
                        text: forceStyle.text; rightPadding: 44; verticalAlignment: Text.AlignVCenter
                        color: win.text1; font.pixelSize: 13; elide: Text.ElideRight
                    }
                    indicator: Rectangle {
                        x: forceStyle.width - width - 8; anchors.verticalCenter: parent.verticalCenter
                        width: 32; height: 18; radius: 9
                        color: forceStyle.checked ? win.accent : "#34343C"
                        border.color: forceStyle.visualFocus ? win.text1 : (forceStyle.checked ? win.accent : "#686871")
                        Rectangle {
                            width: 12; height: 12; radius: 6; anchors.verticalCenter: parent.verticalCenter
                            x: forceStyle.checked ? parent.width - width - 3 : 3
                            color: forceStyle.checked ? "#21170D" : "#D2D2D8"
                        }
                    }
                }
                Rectangle { width: parent.width; height: 1; color: win.line }
                // what SubSource is doing for this video
                Item {
                    visible: subs.phase !== ""
                    width: parent.width; height: saCol.implicitHeight + 16
                    Image {
                        id: saIcon
                        x: 10; y: 9
                        source: subs.phase === "done" ? "icons/simkl_watched.svg" : subs.phase === "error" ? "icons/simkl_none.svg" : "icons/spinner.svg"
                        sourceSize: Qt.size(16, 16)
                        RotationAnimation on rotation { running: subs.phase === "searching" || subs.phase === "syncing"; from: 0; to: 360; duration: 900; loops: Animation.Infinite }
                        onSourceChanged: rotation = 0
                    }
                    Column {
                        id: saCol
                        x: 36; y: 8; width: parent.width - 46; spacing: 1
                        Text { width: parent.width; text: subs.head; color: win.text1; font.pixelSize: 13; font.weight: Font.DemiBold; elide: Text.ElideRight }
                        Text { width: parent.width; text: subs.text; color: "#C8C8C8"; font.pixelSize: 13; elide: Text.ElideMiddle; visible: text !== "" }
                    }
                }
                MenuRow { label: "Search SubSource…"; icon: "search"; onPicked: { subsMenu.view = "search"; subs.searchNow() } }
            }
        }
        Flickable {
            visible: subsMenu.view === "search"
            anchors.fill: parent; anchors.margins: 6
            contentHeight: searchCol.implicitHeight; clip: true
            boundsBehavior: Flickable.StopAtBounds
            Column {
                id: searchCol
                width: parent.width
                Item {
                    width: parent.width; height: 38
                    StepBtn { x: 2; anchors.verticalCenter: parent.verticalCenter; text: "‹"; onClicked: subsMenu.view = "main" }
                    Text { x: 40; anchors.verticalCenter: parent.verticalCenter; text: "SubSource"; color: win.text1; font.pixelSize: 13; font.weight: Font.DemiBold }
                    Rectangle {
                        anchors { right: parent.right; rightMargin: 6; verticalCenter: parent.verticalCenter }
                        width: langTag.implicitWidth + 10; height: 18; radius: 4; color: "transparent"; border.color: "#38FFFFFF"
                        Text { id: langTag; anchors.centerIn: parent; text: subs.language; color: "#C8C8C8"; font.pixelSize: 10; font.weight: Font.DemiBold }
                    }
                }
                Text { x: 8; width: parent.width - 16; bottomPadding: 6; text: subs.resultsText; color: subs.resultsState === "error" ? "#E8A0A0" : "#A8A8A8"; font.pixelSize: 12; wrapMode: Text.WordWrap }
                Repeater {
                    model: subs.results
                    Rectangle {
                        width: searchCol.width; height: 52; radius: 6
                        color: rma.containsMouse ? "#14FFFFFF" : "transparent"
                        Column {
                            x: 10; anchors.verticalCenter: parent.verticalCenter; width: parent.width - 20; spacing: 4
                            // long release names slide sideways while you point at them, so you can read all of it
                            Item {
                                id: nmBox
                                width: parent.width; height: nmT.implicitHeight; clip: true
                                Text {
                                    id: nmT
                                    readonly property real over: Math.max(0, implicitWidth - nmBox.width)
                                    width: rma.containsMouse ? implicitWidth : nmBox.width
                                    text: modelData.name; color: win.text1; font.pixelSize: 13; elide: Text.ElideRight
                                    SequentialAnimation on x {
                                        id: slide
                                        running: rma.containsMouse && nmT.over > 0; loops: Animation.Infinite
                                        PauseAnimation { duration: 500 }
                                        NumberAnimation { from: 0; to: -nmT.over; duration: nmT.over * 22 }
                                        PauseAnimation { duration: 1200 }
                                        NumberAnimation { to: 0; duration: 250; easing.type: Easing.OutCubic }
                                        onRunningChanged: if (!running) nmT.x = 0
                                    }
                                }
                            }
                            Row {
                                spacing: 4
                                Rectangle { visible: modelData.using === true; width: useT.implicitWidth + 10; height: 17; radius: 4; color: win.accent
                                    Text { id: useT; anchors.centerIn: parent; text: "In use"; color: "#1A1206"; font.pixelSize: 10; font.weight: Font.Bold } }
                                Rectangle { visible: modelData.got === true; width: gotT.implicitWidth + 10; height: 17; radius: 4; color: "#24FFFFFF"
                                    Text { id: gotT; anchors.centerIn: parent; text: "Downloaded"; color: "#E8E8EC"; font.pixelSize: 10; font.weight: Font.DemiBold } }
                                Repeater {
                                    model: modelData.tags
                                    Rectangle { width: tg.implicitWidth + 10; height: 17; radius: 4; color: "transparent"; border.color: "#38FFFFFF"
                                        Text { id: tg; anchors.centerIn: parent; text: modelData; color: "#C8C8C8"; font.pixelSize: 10; font.weight: Font.DemiBold } }
                                }
                                Text { leftPadding: 4; anchors.verticalCenter: parent.verticalCenter; text: modelData.meta; color: "#8E8E8E"; font.pixelSize: 11 }
                            }
                        }
                        MouseArea { id: rma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                            onClicked: { subs.pick(index); subsMenu.view = "main" } }
                    }
                }
                Text { x: 10; topPadding: 6; bottomPadding: 4; visible: subs.results.length > 0; text: "The one you pick is downloaded and synced to this video."; color: "#8E8E8E"; font.pixelSize: 12 }
            }
        }
    }

    MenuPanel {
        id: infoPanel
        property var rows: []
        visible: win.openMenu === "info" && win.uiShown
        width: 380
        height: infoCol.implicitHeight + 20
        x: visible ? win.menuX(infoBtn, width) : 0
        anchors { bottom: bar.top; bottomMargin: 8 }
        Column {
            id: infoCol
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14; topMargin: 10 }
            spacing: 6
            Repeater {
                model: infoPanel.rows
                Row {
                    width: infoCol.width; spacing: 10
                    Text { width: 118; text: modelData.k; color: win.text2; font.pixelSize: 13 }
                    Text { width: infoCol.width - 128; text: modelData.v; color: win.text1; font.pixelSize: 13; wrapMode: Text.WrapAnywhere }
                }
            }
        }
    }

    MenuPanel {
        id: binMenu
        visible: win.openMenu === "bin" && win.uiShown
        width: 240
        height: binCol.implicitHeight + 12
        x: visible ? win.menuX(binBtn, width) : 0
        anchors { bottom: bar.top; bottomMargin: 8 }
        Column {
            id: binCol
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 6 }
            MenuRow { label: "Delete, back to library"; icon: "grid_red"; tint: "#FF9E9E"; onPicked: win.deleteCurrent("library") }
            MenuRow { label: "Delete, close"; icon: "close_red"; tint: "#FF9E9E"; onPicked: win.deleteCurrent("close") }
            MenuRow { label: "Delete, next"; icon: "next_red"; tint: "#FF9E9E"; enabled: video.hasNext; opacity: enabled ? 1 : 0.4; onPicked: win.deleteCurrent("next") }
        }
    }

    MenuPanel {
        id: simklMenu
        property bool picking: false
        visible: win.openMenu === "simkl" && win.uiShown
        onVisibleChanged: if (!visible) picking = false
        width: picking ? 320 : 280
        height: simklCol.implicitHeight + 12
        x: visible ? win.menuX(simklBtn, width) : 0
        anchors { bottom: bar.top; bottomMargin: 8 }
        readonly property string st: tracker.curState
        readonly property string what: tracker.curTitle + (tracker.curCode !== "" ? " · " + tracker.curCode : "")
        Column {
            id: simklCol
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 6 }
            SectionLabel { text: tracker.curService }
            Item {
                visible: !simklMenu.picking
                width: parent.width; height: sBody.y + sBody.implicitHeight + 10
                Rectangle { x: 10; y: 8; width: 8; height: 8; radius: 4
                    color: simklMenu.st === "none" ? "#FF8A8A" : simklMenu.st === "watched" ? "#5BD69A" : "#F2F2F2" }
                Text { id: sHead; x: 28; y: 2; width: parent.width - 38; color: win.text1; font.pixelSize: 13; font.weight: Font.DemiBold
                    text: simklMenu.st === "none" ? "No match on " + tracker.curService : simklMenu.st === "watched" ? "Marked as watched" : simklMenu.st === "checking" ? "Looking it up…" : "Watching" }
                Text { id: sBody; x: 28; anchors.top: sHead.bottom; anchors.topMargin: 2; width: parent.width - 38; wrapMode: Text.WordWrap
                    color: "#B8B8B8"; font.pixelSize: 13; lineHeight: 1.1
                    text: simklMenu.st === "none" ? tracker.curService + " couldn’t find “" + tracker.fileTitle + "”. Nothing will be tracked until you pick the right title."
                        : simklMenu.st === "watched" ? simklMenu.what + " is marked as watched on " + tracker.curService + "."
                        : simklMenu.st === "checking" ? "Finding " + tracker.fileTitle + " on " + tracker.curService + "."
                        : simklMenu.what + " will be marked as watched on " + tracker.curService + " when you pass " + (win.cfg.skPct || 70) + "%." }
            }
            MenuRow { visible: !simklMenu.picking && simklMenu.st === "none"; label: "Pick the right title…"
                onPicked: { simklMenu.picking = true; tracker.setContext(""); pickField.text = tracker.fileTitle; tracker.search(tracker.fileTitle); pickField.forceActiveFocus() } }
            MenuRow { visible: !simklMenu.picking && simklMenu.st === "watching"; label: "Mark as watched"; onPicked: { tracker.watchNow(); win.openMenu = "" } }
            MenuRow { visible: !simklMenu.picking && simklMenu.st === "watched"; label: "Mark as not watched"; onPicked: { tracker.unwatch(); win.openMenu = "" } }
            // pick the right title
            Column {
                visible: simklMenu.picking
                width: parent.width; spacing: 6
                Row {
                    x: 4; spacing: 6
                    StepBtn { text: "‹"; onClicked: simklMenu.picking = false }
                    TextField {
                        id: pickField
                        width: simklCol.width - 46; height: 30
                        placeholderText: "Search " + tracker.curService; placeholderTextColor: "#5E5E66"
                        color: win.text1; font.pixelSize: 13; selectByMouse: true
                        background: Rectangle { radius: 7; color: "#24242A"; border.color: pickField.activeFocus ? win.accent : "#34343C" }
                        onAccepted: tracker.search(text)
                    }
                }
                Text { x: 10; visible: tracker.searching; text: "Searching…"; color: win.text2; font.pixelSize: 12 }
                Text { x: 10; visible: !tracker.searching && tracker.results.length === 0; text: tracker.searchError !== "" ? tracker.searchError : "No results. Try another spelling."; wrapMode: Text.WordWrap; width: parent.width - 20; color: win.text2; font.pixelSize: 12 }
                Repeater {
                    model: tracker.results
                    MenuRow { label: modelData.title; detail: modelData.year; onPicked: { tracker.pick(index); simklMenu.picking = false } }
                }
            }
        }
    }

    component Field: TextField {
        id: fld
        height: 34
        placeholderTextColor: "#5E5E66"
        color: win.text1; font.pixelSize: 13; selectByMouse: true; leftPadding: 10
        background: Rectangle { radius: 8; color: "#0FFFFFFF"; border.color: fld.activeFocus ? win.accent : "#29FFFFFF" }
    }
    component FieldLabel: Text { color: "#A8A8A8"; font.pixelSize: 12 }

    MenuPanel {
        id: togetherMenu
        objectName: "watchTogetherMenu"
        visible: win.openMenu === "together" && win.uiShown
        width: 380
        property var clocks: ({})
        onVisibleChanged: {
            if (visible) {
                clocks = together.clocks()
                if (togScroll) togScroll.contentY = 0
            } else {
                fileClickTimer.stop()
                filenameOwner = null
            }
        }
        // One tooltip for the whole roster, including click/touch. A second row
        // always replaces the first, and a closed menu never reopens an old tip.
        property Item filenameOwner: null
        function showFilename(button, clicked) {
            if (!visible || !button.visible || !button.filename) return
            filenameOwner = button
            if (clicked) fileClickTimer.restart()
            else fileClickTimer.stop()
        }
        function releaseFilename(button) {
            if (filenameOwner === button && !button.hovered && !button.visualFocus && !fileClickTimer.running)
                filenameOwner = null
        }
        Timer {
            id: fileClickTimer; interval: 4000
            onTriggered: { if (togetherMenu.filenameOwner) togetherMenu.releaseFilename(togetherMenu.filenameOwner) }
        }
        ToolTip {
            id: fileTip
            objectName: "watchTogetherFilenameTip"
            parent: togetherMenu.filenameOwner || togetherMenu
            visible: togetherMenu.visible && !!togetherMenu.filenameOwner && togetherMenu.filenameOwner.visible && text !== ""
            delay: fileClickTimer.running || (togetherMenu.filenameOwner && togetherMenu.filenameOwner.visualFocus) ? 0 : 250
            text: togetherMenu.filenameOwner ? togetherMenu.filenameOwner.filename : ""
            width: Math.min(win.width - 24, 440, filenameText.implicitWidth + leftPadding + rightPadding)
            contentItem: Text {
                id: filenameText
                objectName: "watchTogetherFilenameText"
                text: fileTip.text; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere
                color: fileTip.palette.toolTipText; font: fileTip.font
            }
        }
        Timer { running: togetherMenu.visible && togetherMenu.inRoom; interval: 100; repeat: true; onTriggered: togetherMenu.clocks = together.clocks() }
        readonly property string spread: {                // the furthest ahead minus the furthest behind
            var lo = Infinity, hi = -Infinity, n = 0, estimated = false
            for (var k in clocks) {
                var c = clocks[k]
                if (c.comparable !== true || !c.t || c.t === "-" || c.t === "\u2013" || !isFinite(Number(c.s))) continue
                n++; lo = Math.min(lo, Number(c.s)); hi = Math.max(hi, Number(c.s))
                if (c.estimated === true) estimated = true
            }
            return n > 1 ? (estimated ? "\u2248 " : "") + (hi - lo).toFixed(1) + " s apart" : ""
        }
        height: Math.min(togCol.implicitHeight + 12, Math.max(0, bar.y - topBar.height - 16))
        x: visible ? win.menuX(togetherBtn, width) : 0
        anchors { bottom: bar.top; bottomMargin: 8 }
        readonly property bool inRoom: together.state === "in"
        readonly property bool reconnecting: together.state === "reconnecting"
        readonly property bool showJoin: !inRoom && !reconnecting
        onInRoomChanged: if (togScroll) togScroll.contentY = 0
        readonly property bool custom: serverBox.currentIndex === together.servers.length
        function serverNow() { return custom ? addrField.text.trim() : together.servers[serverBox.currentIndex] }
        function joinNow(room) {
            if (custom) settings.set("spPass", passField.text)
            together.join(room, serverNow())
        }
        readonly property var colors: ["#7FB3FF", "#FF9EC7", "#9BE38B", "#C7A2FF", "#FFD27F", "#7FE0E0"]
        Flickable {
            id: togScroll
            objectName: "watchTogetherScroll"
            anchors.fill: parent; anchors.margins: 6
            contentWidth: width; contentHeight: togCol.implicitHeight
            flickableDirection: Flickable.VerticalFlick; boundsBehavior: Flickable.StopAtBounds
            clip: true; interactive: contentHeight > height
            function clampScroll() {
                contentY = Math.max(0, Math.min(Math.max(0, contentHeight - height), contentY))
            }
            onContentHeightChanged: Qt.callLater(clampScroll)
            onHeightChanged: Qt.callLater(clampScroll)
            ScrollBar.vertical: ScrollBar { policy: togScroll.interactive ? ScrollBar.AsNeeded : ScrollBar.AlwaysOff }
            Column {
                id: togCol
                width: parent.width
                SectionLabel { text: "Watch together" }

                // ---------------- not in a room
                Column {
                    visible: togetherMenu.showJoin
                    width: parent.width; spacing: 10; leftPadding: 10; rightPadding: 10; bottomPadding: 10; topPadding: 2
                    Column {
                        width: parent.width - 20; spacing: 4
                        FieldLabel { text: "Server" }
                        ComboBox {
                            id: serverBox
                            width: parent.width; height: 34
                            model: together.servers.concat(["Custom server…"])
                            Component.onCompleted: {
                                var cur = win.cfg.spServer || "syncplay.pl:8999"
                                var i = together.servers.indexOf(cur)
                                currentIndex = i >= 0 ? i : together.servers.length
                                if (i < 0) addrField.text = cur
                            }
                            contentItem: Text { leftPadding: 10; text: serverBox.displayText; color: win.text1; font.pixelSize: 13; verticalAlignment: Text.AlignVCenter }
                            background: Rectangle { radius: 8; color: "#0FFFFFFF"; border.color: serverBox.activeFocus ? win.accent : "#29FFFFFF" }
                            indicator: Image { x: serverBox.width - width - 10; anchors.verticalCenter: parent.verticalCenter; source: "icons/chevron.svg"; sourceSize: Qt.size(12, 12); rotation: 90 }
                            popup.background: Rectangle { color: win.panel; radius: 8; border.color: win.line }
                            delegate: ItemDelegate {
                                width: serverBox.width; height: 32
                                contentItem: Text { text: modelData; color: win.text1; font.pixelSize: 13; verticalAlignment: Text.AlignVCenter }
                                background: Rectangle { color: hovered ? "#14FFFFFF" : "transparent" }
                            }
                        }
                    }
                    Row {
                        visible: togetherMenu.custom
                        width: parent.width - 20; spacing: 8
                        Column { width: parent.width - 128; spacing: 4
                            FieldLabel { text: "Address" }
                            Field { id: addrField; width: parent.width; placeholderText: "myserver.com:8999" } }
                        Column { width: 120; spacing: 4
                            FieldLabel { text: "Password" }
                            Field { id: passField; width: parent.width; placeholderText: "If any"; echoMode: TextInput.Password; text: win.cfg.spPass || "" } }
                    }
                    Column {
                        width: parent.width - 20; spacing: 4
                        FieldLabel { text: "Room" }
                        Field { id: roomField; width: parent.width; placeholderText: "Type a room name"; onAccepted: togetherMenu.joinNow(text) }
                    }
                    Row {
                        width: parent.width - 20; spacing: 8
                        Button {
                            id: joinBtn; height: 36; width: parent.width
                            enabled: roomField.text.trim() !== "" && together.state !== "connecting"
                            text: together.state === "connecting" ? "Joining…" : "Join room"
                            onClicked: togetherMenu.joinNow(roomField.text)
                            contentItem: Text { text: joinBtn.text; color: "#1A1206"; font.pixelSize: 13; font.weight: Font.Bold; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                            background: Rectangle { radius: 8; color: win.accent; opacity: joinBtn.enabled ? 1 : 0.5 }
                        }
                    }
                    Text { visible: together.status !== ""; width: parent.width - 20; wrapMode: Text.WordWrap; text: together.status; color: "#E8A0A0"; font.pixelSize: 12 }
                    Text { width: parent.width - 20; wrapMode: Text.WordWrap; color: "#8E8E8E"; font.pixelSize: 12
                        text: "Joining as " + (win.cfg.name || "GoodMPV user") + " · rooms you join are saved here" }
                }
                Rectangle { visible: togetherMenu.showJoin && together.saved.length > 0; x: 4; width: parent.width - 8; height: 1; color: "#1AFFFFFF" }
                Item { visible: togetherMenu.showJoin && together.saved.length > 0; width: 1; height: 6 }
                Repeater {
                    model: togetherMenu.showJoin ? together.saved : []
                    Rectangle {
                        width: togCol.width; height: 46; radius: 6
                        color: svm.containsMouse ? "#14FFFFFF" : "transparent"
                        Rectangle { x: 12; anchors.verticalCenter: parent.verticalCenter; width: 8; height: 8; radius: 4; color: "#5BD69A" }
                        Column {
                            x: 30; anchors.verticalCenter: parent.verticalCenter; width: parent.width - 80; spacing: 1
                            Text { text: modelData.room; color: win.text1; font.pixelSize: 13; font.weight: Font.DemiBold; elide: Text.ElideRight; width: parent.width }
                            Text { text: modelData.server; color: "#9A9A9A"; font.pixelSize: 12 }
                        }
                        Text { anchors { right: forgetB.left; rightMargin: 8; verticalCenter: parent.verticalCenter }
                            text: "Join"; color: win.accent; font.pixelSize: 12; font.weight: Font.Bold }
                        MouseArea { id: svm; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                            onClicked: together.join(modelData.room, modelData.server) }
                        // remove a saved room
                        Rectangle {
                            id: forgetB
                            anchors { right: parent.right; rightMargin: 6; verticalCenter: parent.verticalCenter }
                            width: 30; height: 30; radius: 7; color: fgM.containsMouse ? "#1FFF5A5A" : "transparent"
                            Image { anchors.centerIn: parent; source: fgM.containsMouse ? "icons/bin_red.svg" : "icons/bin_grey.svg"; sourceSize: Qt.size(15, 15) }
                            MouseArea { id: fgM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                ToolTip.visible: containsMouse; ToolTip.delay: 500; ToolTip.text: "Remove " + modelData.room + " from this list"
                                onClicked: together.forget(modelData.room, modelData.server) }
                        }
                    }
                }

                // Keep the current room and cancellation available while retrying a lost connection.
                Item {
                    visible: togetherMenu.inRoom || togetherMenu.reconnecting
                    width: parent.width; height: 40
                    Column {
                        x: 10; anchors.verticalCenter: parent.verticalCenter; spacing: 1; width: parent.width - 84
                        Text { width: parent.width; elide: Text.ElideRight; textFormat: Text.PlainText; text: together.room; color: win.text1; font.pixelSize: 13; font.weight: Font.DemiBold }
                        Text {
                            objectName: "watchTogetherStartStatus"
                            width: parent.width; elide: Text.ElideRight; textFormat: Text.PlainText
                            text: togetherMenu.reconnecting ? together.status : together.startPending ? together.startText : ("on " + together.server + (togetherMenu.spread !== "" ? " · " + togetherMenu.spread : ""))
                            color: togetherMenu.reconnecting || together.startPending ? "#FFC266" : "#9A9A9A"; font.pixelSize: 11
                        }
                    }
                    Button {
                        id: leaveBtn
                        objectName: "watchTogetherLeaveButton"
                        anchors { right: parent.right; rightMargin: 10; verticalCenter: parent.verticalCenter }
                        height: 28; width: 56; text: togetherMenu.reconnecting ? "Cancel" : "Leave"
                        onClicked: together.leave()
                        contentItem: Text { text: leaveBtn.text; color: "#FF9E9E"; font.pixelSize: 12; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                        background: Rectangle { radius: 8; color: leaveBtn.hovered ? "#2EFFFFFF" : "#1AFFFFFF" }
                    }
                }
                Repeater {
                    model: togetherMenu.inRoom ? together.users : []
                    Item {
                        id: userRow
                        objectName: "watchTogetherUserRow"
                        width: togCol.width; height: !modelData.me && modelData.file ? 54 : 40
                        readonly property var clock: togetherMenu.clocks[modelData.name] || ({ t: "", d: "", s: 0, comparable: false })
                        readonly property bool knownClock: !!clock.t && clock.t !== "-" && clock.t !== "\u2013"
                        readonly property bool comparableClock: knownClock && clock.comparable === true && isFinite(Number(clock.s))
                        readonly property string titleText: modelData.me && video.idle ? "In the library"
                            : String(modelData.displayTitle || (modelData.file ? "Unknown title" : "No file open"))
                        readonly property string fileDetail: modelData.me && video.idle ? "" : String(modelData.realFilename || "")
                        readonly property string detailText: modelData.me || !modelData.file ? ""
                            : comparableClock ? String(clock.d || "") : knownClock ? "Not compared" : "Position unavailable"
                        readonly property color gapColor: Math.abs(clock.s) < 1 ? "#5BD69A" : Math.abs(clock.s) < 3 ? "#FFC266" : "#FF8A8A"
                        Rectangle {
                            x: 10; anchors.verticalCenter: parent.verticalCenter; width: 26; height: 26; radius: 13
                            color: modelData.me ? win.accent : togetherMenu.colors[index % togetherMenu.colors.length]
                            Text { anchors.centerIn: parent; textFormat: Text.PlainText; text: modelData.name.charAt(0).toUpperCase(); color: "#0B0B0E"; font.pixelSize: 12; font.weight: Font.Bold }
                        }
                        Column {
                            x: 46; anchors.verticalCenter: parent.verticalCenter; width: parent.width - 46 - pill.width - 20 - (timeT.visible ? timeT.width + 8 : 0); spacing: 1
                            Text { width: parent.width; elide: Text.ElideRight; textFormat: Text.PlainText; text: modelData.name + (modelData.me ? " (you)" : ""); color: win.text1; font.pixelSize: 13; font.weight: Font.DemiBold }
                            Item {
                                id: titleLine
                                width: parent.width; height: Math.max(titleT.implicitHeight, fileInfo.visible ? fileInfo.height : 0)
                                Text {
                                    id: titleT
                                    objectName: "watchTogetherUserTitle"
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: Math.min(implicitWidth, Math.max(0, titleLine.width - (fileInfo.visible ? fileInfo.width + 2 : 0)))
                                    elide: Text.ElideRight; textFormat: Text.PlainText; text: userRow.titleText; color: "#C6C6C6"; font.pixelSize: 12
                                }
                                ToolButton {
                                    id: fileInfo
                                    objectName: "watchTogetherFilenameInfo"
                                    anchors { left: titleT.right; leftMargin: 2; verticalCenter: parent.verticalCenter }
                                    width: 20; height: 18; padding: 0
                                    readonly property string filename: userRow.fileDetail
                                    visible: filename !== ""
                                    Accessible.name: "Show original filename"
                                    Accessible.description: userRow.fileDetail
                                    contentItem: Item { Image { anchors.centerIn: parent; source: "icons/info.svg"; sourceSize: Qt.size(13, 13); opacity: fileInfo.hovered || fileInfo.visualFocus ? 1 : 0.72 } }
                                    background: Rectangle { radius: 4; color: fileInfo.hovered || fileInfo.visualFocus ? "#24FFFFFF" : "transparent" }
                                    onHoveredChanged: {
                                        if (hovered) togetherMenu.showFilename(fileInfo, false)
                                        else togetherMenu.releaseFilename(fileInfo)
                                    }
                                    onVisualFocusChanged: {
                                        if (visualFocus) togetherMenu.showFilename(fileInfo, false)
                                        else togetherMenu.releaseFilename(fileInfo)
                                    }
                                    onClicked: {
                                        togetherMenu.showFilename(fileInfo, true)
                                        console.info("Watch Together: opened filename details")
                                    }
                                }
                            }
                            Text { objectName: "watchTogetherUserDetail"; visible: userRow.detailText !== ""; width: parent.width; elide: Text.ElideRight; textFormat: Text.PlainText; text: userRow.detailText; color: userRow.comparableClock ? userRow.gapColor : "#9A9A9A"; font.pixelSize: 11 }
                        }
                        Text {
                            id: timeT
                            objectName: "watchTogetherUserClock"
                            visible: text !== ""
                            anchors { right: pill.left; rightMargin: 10; verticalCenter: parent.verticalCenter }
                            textFormat: Text.PlainText; text: userRow.clock.t; color: win.text1; font.pixelSize: 14; font.weight: Font.DemiBold; font.features: { "tnum": 1 }
                        }
                        Rectangle {
                            id: pill
                            anchors { right: parent.right; rightMargin: 10; verticalCenter: parent.verticalCenter }
                            width: pillT.implicitWidth + 16; height: 20; radius: 10
                            color: modelData.ready ? "#295BD69A" : "#29FFC266"
                            Text { id: pillT; anchors.centerIn: parent; text: modelData.ready ? "Ready" : "Not ready"; color: modelData.ready ? "#5BD69A" : "#FFC266"; font.pixelSize: 11; font.weight: Font.DemiBold }
                        }
                    }
                }
                Rectangle { visible: togetherMenu.inRoom; x: 4; width: parent.width - 8; height: 1; color: "#1AFFFFFF" }
                ListView {
                    id: chatList
                    visible: togetherMenu.inRoom && count > 0
                    width: parent.width; height: Math.min(96, contentHeight); clip: true
                    model: together.log
                    verticalLayoutDirection: ListView.BottomToTop
                    onCountChanged: positionViewAtBeginning()
                    delegate: Text {
                        required property var modelData
                        width: chatList.width - 20; x: 10; topPadding: 2; bottomPadding: 2
                        wrapMode: Text.WordWrap; textFormat: Text.StyledText; font.pixelSize: 13
                        color: modelData.sys ? "#9A9A9A" : "#D8D8D8"; font.italic: modelData.sys
                        text: modelData.sys ? modelData.text : "<b><font color='" + (modelData.me ? win.accent : "#7FB3FF") + "'>" + modelData.who + "</font></b> " + modelData.text
                    }
                    // newest at the bottom
                    Component.onCompleted: positionViewAtBeginning()
                }
                Row {
                    visible: togetherMenu.inRoom
                    x: 4; spacing: 6; topPadding: 6; bottomPadding: 2
                    Field { id: chatField; width: togCol.width - 8 - 6 - sendBtn.width; height: 32; font.pixelSize: 13; placeholderText: "Message the room"
                        onAccepted: { together.say(text); text = "" } }
                    StepBtn { id: sendBtn; width: 52; height: 32; text: "Send"; onClicked: { together.say(chatField.text); chatField.text = "" } }
                }
                Rectangle {
                    visible: togetherMenu.inRoom
                    width: parent.width; height: 40; radius: 6
                    color: rdm.containsMouse ? "#14FFFFFF" : "transparent"
                    Rectangle { x: 10; anchors.verticalCenter: parent.verticalCenter; width: 16; height: 16; radius: 4
                        color: together.ready ? "#5BD69A" : "transparent"; border.width: 1.5; border.color: together.ready ? "#5BD69A" : "#66FFFFFF" }
                    Text { x: 36; anchors.verticalCenter: parent.verticalCenter; text: "I’m ready"; color: win.text1; font.pixelSize: 13 }
                    MouseArea { id: rdm; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: together.toggleReady() }
                }
            }
        }
    }

    // ------------------------------------------------------------ toast
    Rectangle {
        id: toastBox
        anchors { horizontalCenter: parent.horizontalCenter; bottom: parent.bottom; bottomMargin: video.idle ? 28 : bar.height + 20 }
        width: Math.min(win.width - 40, toastText.implicitWidth + 36); height: toastText.implicitHeight + 18; radius: 10
        color: "#E6202026"; border.color: "#34343C"
        opacity: 0; visible: opacity > 0; z: 60
        Behavior on opacity { NumberAnimation { duration: 160 } }
        Text { id: toastText; anchors.centerIn: parent; width: Math.min(implicitWidth, win.width - 76); color: win.text1; font.pixelSize: 13; wrapMode: Text.WordWrap; horizontalAlignment: Text.AlignHCenter }
        Timer { id: toastTimer; interval: 3500; onTriggered: toastBox.opacity = 0 }
    }

    // ------------------------------------------------------------ mouse: Back / Forward / middle = pause
    MouseArea {
        anchors.fill: parent
        z: 100000
        acceptedButtons: Qt.BackButton | Qt.ForwardButton | Qt.MiddleButton
        enabled: !win.keyCapture && !playbackCloseDialog.opened // A focused modal owns its input
        onPressed: (m) => {
            // The global middle-mouse shortcut must not steal the SubSource
            // badge's explicit open-title action. Only its visible hit area
            // owns middle click; the rest of the Library keeps normal bindings.
            if (m.button === Qt.MiddleButton && hub.visible && !win.settingsOpen && !win.consoleOpen
                    && win.openMenu === "" && !welcome.shown
                    && hub.arBadgeAt(hub.mapFromItem(win.contentItem, m.x, m.y))) {
                m.accepted = false
                return
            }
            var n = m.button === Qt.BackButton ? "MouseBack" : m.button === Qt.ForwardButton ? "MouseForward" : "MouseMiddle"
            var a = win.keymap[n]
            if (!a || a === "kZoom") { m.accepted = false; return }
            if (n === "MouseMiddle") {
                if (win.miniMode && !miniPlayer.contains(miniPlayer.mapFromItem(win.contentItem,m.x,m.y))) {
                    m.accepted=false; return
                }
                // the middle button on the skip buttons skips the other way
                var over = [backSkip, fwdSkip].find(b => b.visible && b.contains(b.mapFromItem(win.contentItem, m.x, m.y)))
                if (over && win.uiShown && !video.idle) { over.other(Qt.MiddleButton); return }
            }
            win.doAction(a)
        }
    }

    // ------------------------------------------------------------ keyboard
    // The native Host can own keyboard focus while the Qt overlay is a child.
    // Like the Console fallback, catch Find at application scope only in this
    // visible Library and never steal an explicitly user-bound shortcut.
    readonly property bool libraryFindAllowed: hub.visible && !hub.motionCovered &&
        !consoleOpen && consoleKeyboardContext && !win.keymap["Ctrl+F"]
    Shortcut {
        objectName: "libraryFindShortcut"
        sequence: "Ctrl+F"; context: Qt.ApplicationShortcut; autoRepeat: false
        enabled: win.libraryFindAllowed && (win.active || host.active) && (!keys.activeFocus || !win.active)
        onActivated: if (win.libraryFindAllowed) hub.focusSearch()
    }
    Shortcut {
        objectName: "consoleKeyboardShortcut"
        sequences: win.consoleKeySequences
        context: Qt.ApplicationShortcut
        autoRepeat: false
        enabled: (win.consoleShortcutAllowed && (!keys.activeFocus || !win.active)) || win.consoleHostCloseAllowed
        onActivated: if (win.consoleShortcutAllowed || win.consoleHostCloseAllowed) win.doAction("kConsole")
    }
    Item {
        id: keys
        anchors.fill: parent
        focus: true
        Component.onCompleted: forceActiveFocus()
        Keys.onPressed: (e) => {
            if (playbackCloseDialog.opened) { if (e.key === Qt.Key_Escape) playbackCloseDialog.close(); e.accepted = true; return }
            var a = win.keymap[settings.keyName(e.key, e.modifiers)]
            if (!a && e.key === Qt.Key_F && (e.modifiers & (Qt.ControlModifier|Qt.ShiftModifier|Qt.AltModifier|Qt.MetaModifier)) === Qt.ControlModifier && win.libraryFindAllowed) {
                e.accepted = true
                if (!e.isAutoRepeat) hub.focusSearch()
                return
            }
            if (!a) { e.accepted = false; return }
            if (a === "kConsole") {
                if (e.isAutoRepeat) { e.accepted = true; return }
                if (!win.consoleOpen && !win.consoleShortcutAllowed) { e.accepted = false; return }
            }
            e.accepted = true
            if (e.isAutoRepeat && win.isAnime4KAction(a)) return   // one toggle/mode per key press
            if (a === "kZoom") {
                if (e.isAutoRepeat) return
                var now = Date.now()
                if (now - win.lastZ < 350) { video.resetView(); win.lastZ = 0 } else win.lastZ = now
                win.zKey = e.key
                win.zHeld = true
                return
            }
            if (a === "kSpeedUp" || a === "kSpeedDown") {     // held: a step every quarter second, not at the keyboard's repeat rate
                if (e.isAutoRepeat && Date.now() - win.speedAt < 250) return
                win.speedAt = Date.now()
            }
            win.doAction(a)
        }
        Keys.onReleased: (e) => {
            if (win.zHeld && e.key === win.zKey && !e.isAutoRepeat) { win.zHeld = false; e.accepted = true }
        }
    }
    // ------------------------------------------------------------ settings overlay
    IconButton {
        visible: video.idle && !win.wantHub && !win.settingsOpen
        anchors { top: parent.top; right: parent.right; margins: 12 }
        glyph: "settings"; tip: "Settings"
        onClicked: win.openSettings()
    }
    UpdatePanel {
        id: updatePanel
        z: 95; accent: win.accent
        onClosed: {
            if (!win.settingsOpen) keys.forceActiveFocus()
            Qt.callLater(win.maybeReviewUnresolved)
        }
        Connections { target: updates; function onShowPanel(check) { updatePanel.open(check) } }
        // once after an update: what changed
        Component.onCompleted: if (startFiles.length === 0 && updates.justUpdated()) Qt.callLater(() => updatePanel.open(false, true))
    }
    Loader {
        id: consoleLoader
        anchors.fill: parent
        active: win.consoleOpen
        z: 90
        source: "Console.qml"
        onLoaded: item.closeKeyMatches = (key, modifiers) => win.consoleKeyMatches(key, modifiers)
        Connections { target: consoleLoader.item; function onClosed() { win.consoleOpen = false; keys.forceActiveFocus() }
                      function onNote(m) { win.toast(m) } }
    }
    Loader {
        id: settingsLoader
        anchors.fill: parent
        active: win.settingsOpen
        z: 50
        source: "SettingsPanel.qml"
        onLoaded: item.forceActiveFocus()
        Connections { target: settingsLoader.item; function onClosed() { win.settingsOpen = false; keys.forceActiveFocus() }
                      function onZoomNote(m) { win.toast(m) }
                      function onRenameReviewRequested() { win.openRenameReview(null, false) } }
    }

    PlaybackCloseDialog {
        id: playbackCloseDialog
        parent: win.contentItem
        accent: win.accent
        onChosen: (action, remember) => win.choosePlaybackClose(action, remember)
        onClosed: { if (!video.idle) win.poke(); keys.forceActiveFocus() }
    }

    RenameEpisodes {
        id: renameDialog
        parent: win.contentItem
        controller: library
        catalog: typeof renameCatalog !== "undefined" ? renameCatalog : null
        accent: win.accent
        libraryRoot: settings.values.libPath || ""
        onOperationAttempted: win.fwdStack = []
        onClosed: {
            if (win.settingsOpen && settingsLoader.item) settingsLoader.item.forceActiveFocus()
            else keys.forceActiveFocus()
            Qt.callLater(win.maybeReviewUnresolved)
        }
    }
    Connections {
        target: library
        ignoreUnknownSignals: true
        function onRenameReviewRequested() { Qt.callLater(win.maybeReviewUnresolved) }
        function onRenameReviewChanged() { Qt.callLater(win.maybeReviewUnresolved) }
        function onScanningChanged() { if (!library.scanning) Qt.callLater(win.maybeReviewUnresolved) }
    }
    Loader {
        id: wizardLoader
        anchors.fill: parent
        z: 70
        active: win.cfg.firstRun === true && !selftest && startFiles.length === 0
        source: "Wizard.qml"
        onActiveChanged: if (!active) Qt.callLater(win.maybeReviewUnresolved)
        onLoaded: item.player = video
        Connections { target: wizardLoader.item; function onFinished() { welcome.greet(true); wizardLoader.active = false; keys.forceActiveFocus() } }
    }

    // ------------------------------------------------------------ "Welcome back, <name>" on launch
    Rectangle {
        id: welcome
        // decided once at launch: finishing the wizard later must not bring this up (it was a black screen)
        property bool shown: false
        onShownChanged: if (!shown) Qt.callLater(win.maybeReviewUnresolved)
        property bool fadeIn: false
        property bool firstTime: false          // right after the wizard: "Welcome to your library"
        anchors.fill: parent
        z: 80
        color: "#0B0B0E"
        visible: shown
        opacity: 1
        Behavior on opacity { NumberAnimation { duration: 600; easing.type: Easing.InOutQuad } }
        MouseArea { anchors.fill: parent; hoverEnabled: true; onClicked: welcome.finish() }
        function start() { fadeIn = true; welcomeOut.start() }
        function finish() { fadeIn = false; opacity = 0; welcomeHide.start() }
        function greet(first) { firstTime = first; welcomeHide.stop(); opacity = 1; shown = true; Qt.callLater(start) }
        Component.onCompleted: {
            shown = !win.cfg.firstRun && !selftest && startFiles.length === 0 && win.wantHub
            if (shown) Qt.callLater(start)
        }
        Timer { id: welcomeOut; interval: 1900; onTriggered: { welcome.fadeIn = false; welcome.opacity = 0; welcomeHide.start() } }
        Timer { id: welcomeHide; interval: 650; onTriggered: welcome.shown = false }
        Column {
            anchors.centerIn: parent
            anchors.verticalCenterOffset: welcome.fadeIn ? 0 : 10
            Behavior on anchors.verticalCenterOffset { NumberAnimation { duration: 600; easing.type: Easing.OutCubic } }
            opacity: welcome.fadeIn ? 1 : 0
            Behavior on opacity { NumberAnimation { duration: 600 } }
            spacing: 6
            Text { anchors.horizontalCenter: parent.horizontalCenter; text: (welcome.firstTime ? "Welcome to your library" : "Welcome back") + ((win.cfg.name || "") !== "" ? "," : "")
                color: "#A8A8B2"; font.pixelSize: 20; font.weight: Font.Medium }
            Text { anchors.horizontalCenter: parent.horizontalCenter; visible: text !== ""; text: win.cfg.name || ""
                color: "#F2F2F4"; font.pixelSize: 64; font.weight: Font.Bold; font.letterSpacing: -1 }
        }
    }

    onActiveFocusItemChanged: if (activeFocusItem === null || activeFocusItem === win.contentItem) keys.forceActiveFocus()
    onActiveChanged: if (!active) win.zHeld = false
}
