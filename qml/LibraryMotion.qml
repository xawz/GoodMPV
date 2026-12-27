import QtQuick

// A single transient same-art item; no texture capture, render timer or work
// when stationary. The real detail/library items remain the interaction owners.
Item {
    id: motion
    anchors.fill: parent
    enabled: false
    z: 40
    property string mode: "full"
    property var pageItem: null
    property rect fromRect: Qt.rect(0,0,0,0)
    property rect toRect: Qt.rect(0,0,0,0)
    property bool moving: false
    property string sourceArt: ""
    property bool active: moving || fade.running
    signal settled()

    function capture(item, art, key) {
        if (moving && art && String(art)===sourceArt && ghost.width>12 && ghost.height>12) return {rect:Qt.rect(ghost.x,ghost.y,ghost.width,ghost.height),art:sourceArt,key:String(key||""),viewport:Qt.size(width,height)}
        if (!item || !item.visible || !art || item.width < 12 || item.height < 12) return null
        var r = item.mapToItem(motion, 0, 0, item.width, item.height)
        if (!(r.width > 12 && r.height > 12) || r.x + r.width < 0 || r.y + r.height < 0 || r.x > width || r.y > height) return null
        return {rect: r, art: String(art), key: String(key || ""), viewport: Qt.size(width,height)}
    }
    function cancel() {
        geometry.stop(); fade.stop()
        if (pageItem) pageItem.opacity = 1
        pageItem = null
        moving = false; sourceArt = ""
    }
    function finish() { moving = false; sourceArt = ""; if (!fade.running) settled() }
    function reveal(page, origin, target, reverse) {
        cancel(); if (mode === "off" || !page || !visible) return
        pageItem = page; page.opacity = mode === "full" ? 0.58 : 0.72
        fade.duration = mode === "reduced" ? 130 : 275
        fade.restart()
        if (mode !== "full" || !origin || !origin.art || !target || !(origin.rect.width > 0 && target.rect.width > 0)) return
        fromRect = origin.rect; toRect = target.rect; sourceArt = origin.art
        ghost.x = fromRect.x; ghost.y = fromRect.y; ghost.width = fromRect.width; ghost.height = fromRect.height; ghost.radius = 9
        moving = true; geometry.restart()
    }
    onModeChanged: if (mode !== "full") cancel()
    onWidthChanged: if(active)cancel()
    onHeightChanged: if(active)cancel()
    Rectangle {
        id: ghost
        objectName: "librarySharedPosterGhost"
        visible: motion.moving && ghostArt.status === Image.Ready
        color: "#1A1A20"; radius: 8; clip: true
        Image { id: ghostArt; anchors.fill: parent; source: motion.moving ? motion.sourceArt : ""; asynchronous: true; cache: true; fillMode: Image.PreserveAspectCrop; smooth: true
            sourceSize.width: motion.moving ? Math.ceil(Math.max(160, Math.min(420, Math.max(motion.fromRect.width, motion.toRect.width)))) : 0 }
    }
    ParallelAnimation {
        id: geometry
        NumberAnimation { target: ghost; property: "x"; from: motion.fromRect.x; to: motion.toRect.x; duration: 355; easing.type: Easing.OutCubic }
        NumberAnimation { target: ghost; property: "y"; from: motion.fromRect.y; to: motion.toRect.y; duration: 355; easing.type: Easing.OutCubic }
        NumberAnimation { target: ghost; property: "width"; from: motion.fromRect.width; to: motion.toRect.width; duration: 355; easing.type: Easing.OutCubic }
        NumberAnimation { target: ghost; property: "height"; from: motion.fromRect.height; to: motion.toRect.height; duration: 355; easing.type: Easing.OutCubic }
        onFinished: motion.finish()
    }
    NumberAnimation {
        id: fade
        target: motion.pageItem
        property: "opacity"; to: 1; duration: 275; easing.type: Easing.OutCubic
        onFinished: { if (motion.pageItem) motion.pageItem.opacity = 1; motion.pageItem = null; if (!motion.moving) motion.settled() }
    }
}