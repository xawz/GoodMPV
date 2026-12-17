import QtQuick

// Minimise / maximise / close, drawn like the mockups (the window has no Windows title bar).
Row {
    id: wb
    property int btnW: 44
    property int btnH: 56
    property color hover: "#1AFFFFFF"
    Repeater {
        model: ["min", host.maximized ? "restore" : "max", "close"]
        Rectangle {
            width: wb.btnW; height: wb.btnH
            color: m.containsMouse ? wb.hover : "transparent"
            Image { anchors.centerIn: parent; source: "icons/win_" + modelData + ".svg"; sourceSize: Qt.size(11, 11) }
            MouseArea {
                id: m; anchors.fill: parent; hoverEnabled: true
                onClicked: modelData === "min" ? host.minimize() : modelData === "close" ? host.closeWindow() : host.toggleMaximized()
            }
        }
    }
}
