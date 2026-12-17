import QtQuick
import QtQuick.Controls.Basic

// Check for updates and What's new. Opened from the library's update pill, from Settings, and once after an update.
Item {
    id: root
    anchors.fill: parent
    property color accent: "#F59A23"
    property bool shown: false
    property bool justDone: false                 // "you were just updated"
    property var notes: []
    readonly property bool busy: updates.state === "working" || updates.state === "restarting"
    readonly property bool offer: updates.available && !justDone
    signal closed()
    visible: opacity > 0
    opacity: shown ? 1 : 0
    Behavior on opacity { NumberAnimation { duration: 140 } }

    function open(check, done) {
        justDone = done === true
        notes = justDone ? updates.ownNotes() : updates.notes()
        shown = true
        forceActiveFocus()
        if (check) updates.check()
    }
    function close() { if (updates.state === "restarting") return; shown = false; justDone = false; closed() }
    Connections { target: updates; function onChanged() { if (root.shown && !root.busy && !root.justDone) root.notes = updates.notes() } }
    Keys.onEscapePressed: close()

    component Btn: Button {
        id: b
        property bool primary: false
        height: 36; leftPadding: 16; rightPadding: 16
        contentItem: Text { text: b.text; color: b.primary ? "#1A1206" : "#F2F2F4"; font.pixelSize: 13; font.weight: b.primary ? Font.Bold : Font.Medium; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
        background: Rectangle { radius: 8; color: b.primary ? root.accent : (b.hovered ? "#2E2E36" : "#26262C"); border.color: b.primary ? "transparent" : "#3A3A42"; opacity: b.enabled ? (b.primary && b.hovered ? 0.9 : 1) : 0.5 }
    }

    Rectangle { anchors.fill: parent; color: "#A6000000"
        MouseArea { anchors.fill: parent; hoverEnabled: true; acceptedButtons: Qt.AllButtons; onClicked: if (!root.busy) root.close(); onWheel: (w) => w.accepted = true } }
    Rectangle {
        id: box
        anchors.centerIn: parent
        width: Math.min(520, root.width - 32)
        height: Math.min(root.height - 32, head.height + Math.min(list.contentHeight, 420) + foot.height + 20)
        radius: 14; color: "#1A1A20"; border.color: "#34343C"
        MouseArea { anchors.fill: parent; hoverEnabled: true; acceptedButtons: Qt.AllButtons }

        Column {
            id: head
            x: 24; width: parent.width - 48; topPadding: 22; bottomPadding: 14; spacing: 4
            Text { color: "#F2F2F4"; font.pixelSize: 20; font.weight: Font.Bold; width: parent.width; elide: Text.ElideRight
                text: root.justDone ? "GoodMPV was updated" : root.offer ? "Update available" : "What’s new" }
            Text { color: "#9A9AA4"; font.pixelSize: 13; width: parent.width; elide: Text.ElideRight
                text: root.offer ? "You have " + updates.version + ". The new version is " + updates.newVersion + "." : "You have GoodMPV " + updates.version + "." }
        }
        ListView {
            id: list
            anchors { left: parent.left; right: parent.right; top: head.bottom; bottom: foot.top; leftMargin: 24; rightMargin: 12 }
            clip: true; spacing: 16; model: root.notes
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { policy: list.contentHeight > list.height ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff }
            delegate: Column {
                required property var modelData
                width: list.width - 16; spacing: 8
                Text { text: modelData.version + (modelData.date !== "" ? "  <font color='#7A7A84'>" + modelData.date + "</font>" : ""); textFormat: Text.StyledText; color: root.accent; font.pixelSize: 14; font.weight: Font.Bold }
                Repeater {
                    model: modelData.items
                    Row { spacing: 10; width: parent.width
                        Rectangle { y: 7; width: 5; height: 5; radius: 3; color: "#6A6A74" }
                        Text { width: parent.width - 15; wrapMode: Text.WordWrap; textFormat: Text.PlainText; text: modelData; color: "#D6D6DC"; font.pixelSize: 13; lineHeight: 1.15 } }
                }
            }
        }
        Item {
            id: foot
            anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
            height: btns.height + 40 + (root.busy ? 12 : 0)
            Rectangle { width: parent.width; height: 1; color: "#26262E" }
            Rectangle {
                visible: root.busy
                x: 24; y: 14; width: parent.width - 48; height: 4; radius: 2; color: "#2A2A32"
                Rectangle { height: 4; radius: 2; color: root.accent; width: Math.max(4, parent.width * updates.fraction) }
            }
            Text {
                anchors { left: parent.left; leftMargin: 24; right: btns.left; rightMargin: 12; verticalCenter: btns.verticalCenter }
                wrapMode: Text.WordWrap; maximumLineCount: 3; elide: Text.ElideRight
                text: updates.state === "available" || updates.state === "idle" || root.justDone ? "" : updates.message
                color: updates.state === "error" ? "#FF9E9E" : updates.state === "latest" ? "#5BD69A" : "#B8B8C0"; font.pixelSize: 13
            }
            Row {
                id: btns
                anchors { right: parent.right; rightMargin: 24; bottom: parent.bottom; bottomMargin: 20 }
                spacing: 8
                Btn { visible: !root.busy && !root.offer && !root.justDone; text: "Check for updates"; enabled: updates.state !== "checking"; onClicked: updates.check() }
                Btn { visible: updates.state !== "restarting"; text: root.busy ? "Cancel" : root.offer ? "Later" : "Close"
                    onClicked: if (root.busy) updates.cancel(); else root.close() }
                Btn { visible: root.offer && !root.busy; primary: true; text: "Update now"; onClicked: updates.install() }
            }
        }
    }
}
