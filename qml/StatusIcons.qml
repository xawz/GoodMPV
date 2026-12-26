import QtQuick
import QtQuick.Controls.Basic

// Quiet status icons for Simkl, SubSource and Watch together: hover for details, no pop-ups.
Row {
    id: icons
    spacing: 6

    component StatusIcon: Item {
        id: si
        property string glyph
        property string state: ""          // ok | busy | error
        property string tip: ""
        width: 28; height: 28
        Rectangle { anchors.fill: parent; radius: 8; color: m.containsMouse ? "#2A2A32" : "#991A1A20"; border.color: "#2A2A32" }
        Image { anchors.centerIn: parent; source: "icons/" + si.glyph + (si.glyph.indexOf(".") < 0 ? ".svg" : ""); width: 15; height: 15; sourceSize: si.glyph.indexOf(".") < 0 ? Qt.size(15, 15) : undefined; smooth: true; mipmap: true; opacity: 0.9 }
        Rectangle {
            width: 8; height: 8; radius: 4
            anchors { right: parent.right; bottom: parent.bottom; margins: 3 }
            border.color: "#141418"; border.width: 1
            color: si.state === "error" ? "#E5484D" : (si.state === "busy" ? "#F5B83D" : "#5BD69A")
            SequentialAnimation on opacity {
                running: si.state === "busy"; loops: Animation.Infinite
                NumberAnimation { to: 0.3; duration: 500 } NumberAnimation { to: 1; duration: 500 }
                onRunningChanged: if (!running) parent.opacity = 1
            }
        }
        MouseArea { id: m; anchors.fill: parent; hoverEnabled: true }
        ToolTip.visible: m.containsMouse && si.tip !== ""
        ToolTip.text: si.tip
        ToolTip.delay: 150
    }

    StatusIcon {
        visible: simkl.connected || simkl.status === "error"
        glyph: "simkl"
        state: simkl.status === "" ? "ok" : simkl.status
        tip: (simkl.statusText || ("Simkl · connected as " + simkl.user)) + (simkl.pending > 0 ? " · " + simkl.pending + " waiting" : "")
    }
    StatusIcon {
        visible: mal.active
        glyph: "mal_logo.png"
        state: mal.expired ? "error" : (mal.status === "" ? "ok" : mal.status)
        tip: (mal.statusText || ("MyAnimeList · connected as " + mal.user)) + (mal.pending > 0 && mal.statusText.indexOf("waiting") < 0 ? " · " + mal.pending + " waiting" : "")
    }
    StatusIcon {
        visible: subs.status !== ""
        glyph: "subs"
        state: subs.status
        tip: subs.statusText
    }
    StatusIcon {
        visible: together.state !== "off" || together.icon === "error"
        glyph: "together"
        state: together.state === "connecting" || together.state === "reconnecting" ? "busy" : (together.state === "in" ? "ok" : "error")
        tip: together.state === "in"
             ? "Watch together · " + together.room + " · " + together.users.length + (together.users.length === 1 ? " person" : " people") + (together.iconText ? "\n" + together.iconText : "")
             : (together.status || together.iconText)
    }
}
