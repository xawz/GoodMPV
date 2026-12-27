import QtQuick

// Shared local vector glyphs; no image requests or provider dependencies.
Canvas {
    id: glyph
    property string name: "library"
    property color tint: "#a0a0aa"
    implicitWidth: 18; implicitHeight: 18
    renderTarget: Canvas.Image
    onNameChanged: requestPaint()
    onTintChanged: requestPaint()
    onWidthChanged: requestPaint()
    onHeightChanged: requestPaint()
    function line(c, pts, close) {
        c.beginPath()
        c.moveTo(pts[0], pts[1])
        for (var i = 2; i < pts.length; i += 2) c.lineTo(pts[i], pts[i+1])
        if (close) c.closePath()
        c.stroke()
    }
    onPaint: {
        var c = getContext("2d")
        c.clearRect(0, 0, width, height)
        c.save()
        c.scale(width / 24, height / 24)
        c.strokeStyle = tint; c.fillStyle = tint
        c.lineWidth = 1.7; c.lineCap = "round"; c.lineJoin = "round"
        switch (name) {
        case "home":
            line(c,[3,10,12,3,21,10,21,20,15,20,15,14,9,14,9,20,3,20,3,10],false); break
        case "library":
            c.strokeRect(3,5,18,14); line(c,[7,9,12,9],false); line(c,[7,13,17,13],false); line(c,[7,16,14,16],false); break
        case "plus": line(c,[12,5,12,19],false); line(c,[5,12,19,12],false); break
        case "bookmark": line(c,[6,4,18,4,18,20,12,16,6,20,6,4],false); break
        case "calendar":
            c.strokeRect(3,5,18,16); line(c,[7,3,7,7],false); line(c,[17,3,17,7],false); line(c,[3,10,21,10],false)
            line(c,[8,14,10,14],false); line(c,[14,14,16,14],false); line(c,[8,18,10,18],false); break
        case "pause": c.fillRect(7,5,3,14); c.fillRect(14,5,3,14); break
        case "check": line(c,[5,12,10,17,19,7],false); break
        case "close": line(c,[6,6,18,18],false); line(c,[18,6,6,18],false); break
        case "back": line(c,[15,5,8,12,15,19],false); break
        case "forward": case "chevron": line(c,[9,5,16,12,9,19],false); break
        case "arrow": line(c,[4,12,19,12],false); line(c,[13,6,19,12,13,18],false); break
        case "star":
            line(c,[12,3,14.8,8.7,21,9.6,16.5,14,17.5,20.2,12,17.2,6.5,20.2,7.5,14,3,9.6,9.2,8.7,12,3],false); break
        case "play":
            c.beginPath(); c.moveTo(8,5); c.lineTo(19,12); c.lineTo(8,19); c.closePath(); c.fill(); break
        default: c.strokeRect(4,4,16,16)
        }
        c.restore()
    }
}
