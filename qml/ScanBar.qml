import QtQuick

// How far the library scan is, and what it is looking at right now.
// Nothing here spins or slides by itself: on a slow PC a moving picture is work too.
Column {
    id: bar
    property color accent: "#F59A23"
    readonly property bool counting: library.scanFraction < 0
    spacing: 9
    Item {
        width: parent.width; height: 18
        Text { anchors.left: parent.left; color: "#F2F2F4"; font.pixelSize: 14; font.weight: Font.DemiBold
            text: bar.counting ? "Looking for videos…" : "Reading your videos" }
        Text { anchors.right: parent.right; color: "#A8A8B2"; font.pixelSize: 13
            text: bar.counting ? library.scanFound.toLocaleString(Qt.locale("en_US"), "f", 0) + " found"
                               : library.scanDone.toLocaleString(Qt.locale("en_US"), "f", 0) + " of " + library.scanFound.toLocaleString(Qt.locale("en_US"), "f", 0) + " · " + Math.floor(library.scanFraction * 100) + "%" }
    }
    Rectangle {
        width: parent.width; height: 6; radius: 3; color: "#26262E"
        Rectangle { height: parent.height; radius: 3; color: bar.accent; visible: !bar.counting
            width: Math.max(6, parent.width * Math.max(0, library.scanFraction)) }
    }
    Text { width: parent.width; height: 16; elide: Text.ElideMiddle; color: "#8E8E98"; font.pixelSize: 12; textFormat: Text.PlainText; text: library.scanItem }
}
