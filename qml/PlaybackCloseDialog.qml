import QtQuick
import QtQuick.Controls.Basic

// A modal for the playback X only. No default destructive action or outside
// click-through; Escape and Cancel dismiss without changing preferences.
Popup {
    id: dlg
    objectName: "playbackCloseDialog"
    property color accent: "#F59A23"
    signal chosen(string action, bool remember)
    function ask() {
        if (opened) return
        rememberChoice.checked = false
        open()
    }
    function choose(action) {
        const remember = rememberChoice.checked
        close()
        chosen(action, remember)
    }
    width: Math.min(420, parent ? Math.max(260, parent.width - 32) : 420)
    x: parent ? Math.round((parent.width - width) / 2) : 0
    y: parent ? Math.round((parent.height - height) / 2) : 0
    padding: 20
    modal: true
    focus: true
    closePolicy: Popup.CloseOnEscape
    background: Rectangle { color: "#1A1A20"; radius: 14; border.color: "#34343C" }
    contentItem: Column {
        spacing: 14
        Text {
            width: parent.width
            text: "Close the player?"
            color: "#F2F2F4"; font.pixelSize: 20; font.weight: Font.DemiBold
        }
        Text {
            width: parent.width
            text: "Close GoodMPV or return to your library."
            color: "#B8B8C0"; font.pixelSize: 13; wrapMode: Text.WordWrap
        }
        Row {
            width: parent.width; spacing: 9
            Button {
                id: closeBtn
                objectName: "playbackCloseExit"
                width: (parent.width - parent.spacing) / 2; height: 40
                text: "Close GoodMPV"
                onClicked: dlg.choose("Close GoodMPV")
                contentItem: Text { text: closeBtn.text; color: "#F2F2F4"; font.pixelSize: 13; font.weight: Font.DemiBold; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                background: Rectangle { radius: 8; color: closeBtn.hovered || closeBtn.activeFocus ? "#34343C" : "#292930"; border.color: "#41414A" }
            }
            Button {
                id: libraryBtn
                objectName: "playbackCloseLibrary"
                width: (parent.width - parent.spacing) / 2; height: 40
                text: "Back to Library"
                onClicked: dlg.choose("Back to Library")
                contentItem: Text { text: libraryBtn.text; color: "#17171B"; font.pixelSize: 13; font.weight: Font.DemiBold; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                background: Rectangle { radius: 8; color: libraryBtn.hovered || libraryBtn.activeFocus ? Qt.lighter(dlg.accent, 1.12) : dlg.accent }
            }
        }
        CheckBox {
            id: rememberChoice
            objectName: "playbackCloseRemember"
            text: "Remember my choice"
            contentItem: Text { text: rememberChoice.text; leftPadding: rememberChoice.indicator.width + rememberChoice.spacing; color: "#F2F2F4"; font.pixelSize: 13; verticalAlignment: Text.AlignVCenter }
            indicator: Rectangle {
                implicitWidth: 20; implicitHeight: 20
                x: rememberChoice.leftPadding; y: (rememberChoice.height - height) / 2
                radius: 5; color: rememberChoice.checked ? dlg.accent : "#202026"; border.color: rememberChoice.activeFocus ? dlg.accent : "#4A4A54"
                Text { anchors.centerIn: parent; text: "✓"; color: "#17171B"; font.pixelSize: 14; font.weight: Font.Bold; visible: rememberChoice.checked }
            }
        }
        Text {
            width: parent.width
            text: "Change this later in Settings > General."
            color: "#8E8E98"; font.pixelSize: 12; wrapMode: Text.WordWrap
        }
        Button {
            id: cancelBtn
            objectName: "playbackCloseCancel"
            anchors.right: parent.right
            text: "Cancel"; height: 32; width: 82
            onClicked: dlg.close()
            contentItem: Text { text: cancelBtn.text; color: "#D8D8DE"; font.pixelSize: 13; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
            background: Rectangle { radius: 7; color: cancelBtn.hovered || cancelBtn.activeFocus ? "#303038" : "transparent" }
        }
    }
}
