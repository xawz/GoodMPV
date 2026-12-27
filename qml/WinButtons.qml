import QtQuick

// Minimise / maximise / close, drawn like the mockups (the window has no Windows title bar).
Row {
    id: wb
    property int btnW: 44
    property int btnH: 56
    property color hover: "#1AFFFFFF"
    // By default only the app closes. Playback may supply its own X action.
    property var closeAction: null
    Repeater {
        model: ["min", host.maximized ? "restore" : "max", "close"]
        Rectangle {
            width: wb.btnW; height: wb.btnH
            color: m.containsMouse ? wb.hover : "transparent"
            Image { anchors.centerIn: parent; source: "icons/win_" + modelData + ".svg"; sourceSize: Qt.size(11, 11) }
            MouseArea {
                objectName: modelData === "min" ? "windowMinimize" : modelData === "close" ? "windowClose" : "windowMaximize"
                id: m; anchors.fill: parent; hoverEnabled: true
                objectName: modelData === "close" ? (wb.objectName || "windowButtons") + "Close" : ""
                onClicked: {
                    if (modelData === "min") host.minimize()
                    else if (modelData === "close") {
                        if (wb.closeAction) wb.closeAction()
                        else host.closeWindow()
                    } else host.toggleMaximized()
                }
            }
        }
    }
}
