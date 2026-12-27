import QtQuick

// One transient, cached-art shared element plus a directional arrival of the
// real destination page. No texture capture, extra provider request or render
// timer while stationary. The caller owns page/scroll/history/focus.
Item {
    id: motion
    objectName: "libraryNavigationMotion"
    anchors.fill: parent
    enabled: false
    z: 40
    property string mode: "full"
    property var pageItem: null
    property var targetItem: null
    property rect fromRect: Qt.rect(0,0,0,0)
    property rect toRect: Qt.rect(0,0,0,0)
    property bool moving: false
    property bool revealing: false
    property bool waitingForArt: false
    readonly property bool active: moving || revealing || waitingForArt
    property string sourceArt: ""
    property int artEpoch: 0
    property int decodeWidth: 0
    // Hub's optional per-page Translate reads these; native geometry, zoom and
    // scroll bindings are never overwritten.
    property real offsetX: 0
    property real offsetY: 0
    property real pageOpacity: 1
    property real targetOpacity: 1
    property bool settleSent: true
    readonly property int fullArrivalMs: 500
    readonly property int sharedGeometryMs: 510
    signal settled()

    // Temporary bindings restore the authored values/bindings even when a
    // route or a lazy Loader interrupts the motion.
    Binding {
        target: motion.pageItem
        property: "opacity"
        value: motion.pageOpacity
        when: motion.revealing && motion.pageItem !== null
        restoreMode: Binding.RestoreBindingOrValue
    }
    Binding {
        target: motion.targetItem
        property: "opacity"
        value: motion.targetOpacity
        when: motion.moving && motion.targetItem !== null
        restoreMode: Binding.RestoreBindingOrValue
    }
    function visibleEnough(r) {
        if (!r || !(r.width > 12 && r.height > 12)) return false
        var overlapX = Math.max(0,Math.min(width,r.x+r.width)-Math.max(0,r.x))
        var overlapY = Math.max(0,Math.min(height,r.y+r.height)-Math.max(0,r.y))
        return overlapX*overlapY >= r.width*r.height*.55
    }
    // Destination only may retain the live item for the transient handoff.
    // Source/history captures remain plain geometry, exact art and identity.
    function capture(item, art, key, keepItem) {
        if (moving && ghost.visible && art && String(art)===sourceArt && ghost.width>12 && ghost.height>12) {
            return {rect:Qt.rect(ghost.x,ghost.y,ghost.width,ghost.height),art:sourceArt,key:String(key||""),viewport:Qt.size(width,height)}
        }
        if (!item || !item.visible || !art || item.width < 12 || item.height < 12) return null
        var r = item.mapToItem(motion, 0, 0, item.width, item.height)
        if (!visibleEnough(r)) return null
        var result={rect:r,art:String(art),key:String(key||""),viewport:Qt.size(width,height)}
        if (keepItem===true) result.item=item
        return result
    }
    function cancel() {
        settleSent=true; ++artEpoch
        artWait.stop(); geometry.stop(); incoming.stop(); reducedArrival.stop()
        revealing=false; moving=false; waitingForArt=false
        pageItem=null; targetItem=null
        offsetX=0; offsetY=0; pageOpacity=1; targetOpacity=1
        ghost.opacity=1; sourceArt=""; decodeWidth=0
    }
    function finishArrival() {
        offsetX=0; offsetY=0; pageOpacity=1
        revealing=false; pageItem=null
        maybeSettled()
    }
    function finishGhost() {
        artWait.stop()
        targetOpacity=1
        moving=false; waitingForArt=false
        targetItem=null; sourceArt=""; decodeWidth=0; ghost.opacity=1
        maybeSettled()
    }
    function maybeSettled() {
        if (!active && !settleSent) { settleSent=true; settled() }
    }
    function startGhost() {
        if (!waitingForArt || ghostArt.status !== Image.Ready || mode !== "full") return
        artWait.stop()
        // Set moving first so the Image source never briefly becomes empty.
        moving=true; waitingForArt=false
        targetOpacity=0; ghost.opacity=1
        geometry.restart()
    }
    function reveal(page, origin, target, reverse, kind) {
        cancel()
        if (mode === "off" || !page || !visible) return
        settleSent=false; pageItem=page
        var style=String(kind || "navigation")
        if (mode === "reduced") {
            pageOpacity=.72; revealing=true
            reducedArrival.restart()
            return
        }
        // In-out motion keeps the transition perceptible at real intermediate
        // frames instead of an almost-complete OutCubic jump at the start.
        offsetX=style==="filter" ? 0 : (reverse ? -24 : 24)
        offsetY=style==="filter" ? 8 : 6
        pageOpacity=style==="filter" ? .45 : .30
        revealing=true
        incoming.restart()
        // A morph is an exact same-art handoff; otherwise the directional
        // arrival still runs, with no incorrect/stale poster or blank target.
        if (!origin || !target || !origin.art || !target.art ||
                String(origin.art)!==String(target.art) ||
                (origin.key && target.key && String(origin.key)!==String(target.key)) ||
                !visibleEnough(origin.rect) || !visibleEnough(target.rect)) return
        var sx=origin.rect.width/target.rect.width, sy=origin.rect.height/target.rect.height
        if (!isFinite(sx) || !isFinite(sy) || sx<.05 || sy<.05 || sx>12 || sy>12) return
        if (Math.abs(origin.rect.x-target.rect.x)+Math.abs(origin.rect.y-target.rect.y)+
            Math.abs(origin.rect.width-target.rect.width)+Math.abs(origin.rect.height-target.rect.height)<3) return
        fromRect=origin.rect; toRect=target.rect
        targetItem=target.item || null
        ghost.x=fromRect.x; ghost.y=fromRect.y; ghost.width=fromRect.width; ghost.height=fromRect.height
        ghost.radius=9; ghost.opacity=1; targetOpacity=1
        decodeWidth=Math.ceil(Math.max(160,Math.min(420,Math.max(fromRect.width,toRect.width))))
        waitingForArt=true; sourceArt=String(origin.art)
        if (ghostArt.status === Image.Ready) startGhost()
        else if (waitingForArt) artWait.start()
    }
    onModeChanged: if (active) cancel()
    onWidthChanged: if (active) cancel()
    onHeightChanged: if (active) cancel()
    onVisibleChanged: if (!visible && active) cancel()
    Rectangle {
        id: ghost
        objectName: "librarySharedPosterGhost"
        visible: motion.moving && ghostArt.status === Image.Ready
        color: "#1a1a20"; radius: 8; clip: true
        Image {
            id: ghostArt
            anchors.fill: parent
            source: motion.sourceArt
            asynchronous: true; cache: true; smooth: true
            fillMode: Image.PreserveAspectCrop
            sourceSize.width: motion.decodeWidth
            onStatusChanged: {
                if (!motion.waitingForArt) return
                var epoch = motion.artEpoch
                // Cached images can become Ready synchronously while Image.source
                // is assigning. Finish/start from the next turn, not in its binding.
                Qt.callLater(function() {
                    if (!motion.waitingForArt || motion.artEpoch !== epoch) return
                    if (ghostArt.status===Image.Ready) motion.startGhost()
                    else if (ghostArt.status===Image.Error) motion.finishGhost()
                })
        }
        }
    }
    Timer {
        // At most a couple of frames for an already-displayed cached image.
        // The destination reveal starts immediately either way.
        id: artWait; interval: 36; repeat: false
        onTriggered: if (motion.waitingForArt) motion.finishGhost()
    }
    ParallelAnimation {
        id: geometry
        NumberAnimation { target: ghost; property: "x"; from: motion.fromRect.x; to: motion.toRect.x; duration: motion.sharedGeometryMs; easing.type: Easing.InOutSine }
        NumberAnimation { target: ghost; property: "y"; from: motion.fromRect.y; to: motion.toRect.y; duration: motion.sharedGeometryMs; easing.type: Easing.InOutSine }
        NumberAnimation { target: ghost; property: "width"; from: motion.fromRect.width; to: motion.toRect.width; duration: motion.sharedGeometryMs; easing.type: Easing.InOutSine }
        NumberAnimation { target: ghost; property: "height"; from: motion.fromRect.height; to: motion.toRect.height; duration: motion.sharedGeometryMs; easing.type: Easing.InOutSine }
        SequentialAnimation {
            PauseAnimation { duration: motion.sharedGeometryMs-90 }
            ParallelAnimation {
                NumberAnimation { target: ghost; property: "opacity"; from: 1; to: 0; duration: 90; easing.type: Easing.InOutSine }
                NumberAnimation { target: motion; property: "targetOpacity"; from: 0; to: 1; duration: 90; easing.type: Easing.InOutSine }
            }
        }
        onFinished: motion.finishGhost()
    }
    ParallelAnimation {
        id: incoming
        NumberAnimation { target: motion; property: "offsetX"; to: 0; duration: motion.fullArrivalMs; easing.type: Easing.InOutSine }
        NumberAnimation { target: motion; property: "offsetY"; to: 0; duration: motion.fullArrivalMs; easing.type: Easing.InOutSine }
        SequentialAnimation {
            NumberAnimation { target: motion; property: "pageOpacity"; to: .60; duration: 120; easing.type: Easing.InOutSine }
            NumberAnimation { target: motion; property: "pageOpacity"; to: 1; duration: motion.fullArrivalMs-120; easing.type: Easing.InOutSine }
        }
        onFinished: motion.finishArrival()
    }
    // Keep the existing accessibility semantics exactly: a quick opacity-only
    // arrival for Reduced, and no animation at all for Off.
    NumberAnimation {
        id: reducedArrival
        target: motion; property: "pageOpacity"; to: 1; duration: 130; easing.type: Easing.OutCubic
        onFinished: motion.finishArrival()
    }
}
