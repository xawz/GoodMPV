import QtQuick
import QtQuick.Controls.Basic

// The debug console (`): drops down over the top of the window. Everything GoodMPV does,
// live playback stats on the left, and an mpv command line. The log itself is goodmpv/console.py.
Item {
    id: root
    signal closed()
    signal note(string msg)
    property real slide: 0
    property bool paused: false
    property int histPos: 0
    property var closeKeyMatches: null
    function isCloseKey(e) {
        return e.key === Qt.Key_Escape || (closeKeyMatches && closeKeyMatches(e.key, e.modifiers))
    }
    readonly property var groups: [["", "All"], ["player", "Player"], ["mpv", "mpv"], ["library", "Library"], ["simkl", "Accounts"],
                                   ["subtitles", "Subtitles"], ["together", "Together"], ["window", "Window"], ["app", "App"]]
    readonly property var srcColors: ({ player: "#7FB8FF", mpv: "#9FE1CB", library: "#97C459", simkl: "#F0997B", subtitles: "#C8A2FF",
                                        together: "#ED93B1", window: "#B8B8C2", app: "#B8B8C2", interface: "#B8B8C2", settings: "#B8B8C2" })
    readonly property string mono: "Consolas"

    Behavior on slide { NumberAnimation { duration: 160; easing.type: Easing.OutCubic } }
    Component.onCompleted: { slide = 1; logs.setOpen(true); cmd.forceActiveFocus(); list.positionViewAtEnd() }
    Component.onDestruction: logs.setOpen(false)
    function close() { root.closed() }

    component Chip: Rectangle {
        property string label
        property bool on: false
        property color fg: "#B8B8C2"
        signal clicked()
        height: 24; radius: 6
        width: chipText.implicitWidth + 18
        color: on ? "#F59A23" : (chipM.containsMouse ? "#30303A" : "#26262E")
        Text { id: chipText; anchors.centerIn: parent; text: parent.label; font.pixelSize: 12; color: parent.on ? "#1A1205" : parent.fg }
        MouseArea { id: chipM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: parent.clicked() }
    }
    component Btn: Rectangle {
        property string label
        property string tip
        property bool on: false
        signal clicked()
        height: 26; radius: 6
        width: btnText.implicitWidth + 20
        color: on ? "#3A3020" : (btnM.containsMouse ? "#30303A" : "#1F1F26")
        border.color: on ? "#F59A23" : "transparent"
        Text { id: btnText; anchors.centerIn: parent; text: parent.label; font.pixelSize: 12; color: parent.on ? "#F59A23" : "#D0D0D8" }
        MouseArea { id: btnM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: parent.clicked() }
        ToolTip.visible: btnM.containsMouse && tip !== ""
        ToolTip.text: tip
        ToolTip.delay: 500
    }

    Rectangle {
        id: panel
        property bool noWindowDrag: true             // dragging in here never moves the window
        width: parent.width
        height: Math.max(280, Math.round(parent.height * 0.5))
        y: Math.round((root.slide - 1) * height)
        color: "#F20D0D10"

        // keeps clicks, the wheel and hover from reaching what's under the panel
        MouseArea { anchors.fill: parent; acceptedButtons: Qt.AllButtons; hoverEnabled: true; onWheel: (w) => w.accepted = true }
        Rectangle { anchors { left: parent.left; right: parent.right; bottom: parent.bottom } height: 1; color: "#F59A23" }

        // ---- top row: filters, search, buttons
        Item {
            id: head
            anchors { left: parent.left; right: parent.right; top: parent.top; leftMargin: 12; rightMargin: 12 }
            height: 42
            Row {
                id: chips
                anchors.verticalCenter: parent.verticalCenter
                spacing: 6
                Text { text: "Console"; color: "#F2F2F4"; font.pixelSize: 14; font.weight: Font.DemiBold; anchors.verticalCenter: parent.verticalCenter; rightPadding: 6 }
                Repeater {
                    model: root.groups
                    Chip { label: modelData[1]; on: !logs.errorsOnly && logs.group === modelData[0]; onClicked: logs.setGroup(modelData[0]) }
                }
                Chip { label: "Errors " + logs.errors; fg: logs.errors > 0 ? "#FF8A8A" : "#B8B8C2"; on: logs.errorsOnly; onClicked: logs.setGroup(logs.errorsOnly ? "" : "errors") }
            }
            Row {
                anchors { right: parent.right; verticalCenter: parent.verticalCenter }
                spacing: 6
                TextField {
                    id: search
                    width: 170; height: 26
                    placeholderText: "Search"
                    placeholderTextColor: "#6E6E78"
                    color: "#F2F2F4"; font.pixelSize: 12
                    leftPadding: 8; topPadding: 0; bottomPadding: 0
                    background: Rectangle { radius: 6; color: "#1F1F26"; border.color: search.activeFocus ? "#F59A23" : "transparent" }
                    onTextChanged: logs.setSearch(text)
                    Keys.onPressed: (e) => { if (root.isCloseKey(e)) { e.accepted = true; if (!e.isAutoRepeat) root.close() } }
                }
                Btn { label: root.paused ? "Resume" : "Pause"; on: root.paused; tip: "Stop the log from scrolling so you can read it"
                      onClicked: { root.paused = !root.paused; if (!root.paused) list.positionViewAtEnd() } }
                Btn { label: "Copy"; tip: "Copy the lines shown to the clipboard"; onClicked: root.note(logs.copyShown() + " lines copied") }
                Btn { label: "Save"; tip: "Save the lines shown to a text file"; onClicked: { var p = logs.save(); root.note("Saved to " + p) } }
                Btn { label: "Clear"; tip: "Empty the log"; onClicked: logs.clear() }
                Btn { label: "✕"; tip: "Close (console shortcut or Esc)"; onClicked: root.close() }
            }
        }
        Rectangle { id: headLine; anchors { left: parent.left; right: parent.right; top: head.bottom } height: 1; color: "#26262E" }

        // ---- left: live stats
        Flickable {
            id: statsBox
            objectName: "consoleStatsPane"
            anchors { left: parent.left; top: headLine.bottom; bottom: footLine.top }
            width: 236
            clip: true
            contentHeight: statsCol.height + 16
            interactive: contentHeight > height
            Column {
                id: statsCol
                x: 12; y: 8
                width: statsBox.width - 24
                Repeater {
                    model: logs.stats
                    Column {
                        width: statsCol.width
                        Text {
                            visible: index === 0 || logs.stats[index - 1][0] !== modelData[0]
                            text: modelData[0]; color: "#F59A23"; font.pixelSize: 11
                            topPadding: index === 0 ? 0 : 8; bottomPadding: 2
                        }
                        Item {
                            width: parent.width; height: 19
                            Text { objectName: "consoleStatLabel"; text: modelData[1]; color: "#8E8E98"; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter
                                   width: Math.min(implicitWidth, parent.width * 0.52); elide: Text.ElideRight }
                            Text { objectName: "consoleStatValue"; text: modelData[2]; color: "#F2F2F4"; font.pixelSize: 12; anchors { right: parent.right; verticalCenter: parent.verticalCenter }
                                   width: Math.min(implicitWidth, parent.width * 0.46); elide: Text.ElideLeft; horizontalAlignment: Text.AlignRight }
                        }
                    }
                }
            }
        }
        Rectangle { anchors { left: statsBox.right; top: headLine.bottom; bottom: footLine.top } width: 1; color: "#26262E" }

        // ---- the log
        ListView {
            id: list
            anchors { left: statsBox.right; right: parent.right; top: headLine.bottom; bottom: footLine.top; leftMargin: 1 }
            clip: true
            model: logs.view
            boundsBehavior: Flickable.StopAtBounds
            topMargin: 6; bottomMargin: 6
            property bool follow: true
            onCountChanged: if (follow && !root.paused) Qt.callLater(list.positionViewAtEnd)
            onMovementEnded: follow = atYEnd
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
            Text {
                anchors.centerIn: parent
                visible: list.count === 0
                text: logs.errorsOnly ? "No errors" : "Nothing logged yet"
                color: "#6E6E78"; font.pixelSize: 13
            }
            delegate: Rectangle {
                width: list.width - 10
                height: msgText.height + 3
                color: rowM.containsMouse ? "#1A1A22" : "transparent"
                readonly property color lvl: model.level === "error" ? "#FF8A8A" : model.level === "warn" ? "#FFD27A" : model.level === "cmd" ? "#F59A23" : "#E6E6EC"
                Text { x: 12; y: 1; width: 58; text: model.time; color: "#6E6E78"; font.family: root.mono; font.pixelSize: 12 }
                Text { x: 74; y: 1; width: 74; text: model.src; color: model.level === "error" ? "#FF8A8A" : (root.srcColors[model.src] || "#B8B8C2")
                       font.family: root.mono; font.pixelSize: 12; elide: Text.ElideRight }
                Text {
                    id: msgText
                    x: 152; y: 1
                    width: parent.width - 160
                    text: (model.level === "warn" ? "warn: " : model.level === "error" ? "error: " : "") + model.msg
                    color: parent.lvl
                    font.family: root.mono; font.pixelSize: 12
                    wrapMode: Text.WrapAtWordBoundaryOrAnywhere
                    textFormat: Text.PlainText
                }
                MouseArea {
                    id: rowM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                    onClicked: { logs.copyRow(index); root.note("Line copied") }
                }
            }
        }

        // ---- bottom: mpv command line
        Rectangle { id: footLine; anchors { left: parent.left; right: parent.right; bottom: foot.top } height: 1; color: "#26262E" }
        Item {
            id: foot
            anchors { left: parent.left; right: parent.right; bottom: parent.bottom; bottomMargin: 1 }
            height: 34
            Text { id: prompt; x: 12; anchors.verticalCenter: parent.verticalCenter; text: "›"; color: "#F59A23"; font.pixelSize: 16; font.family: root.mono }
            TextField {
                id: cmd
                anchors { left: prompt.right; right: lineCount.left; verticalCenter: parent.verticalCenter; leftMargin: 6; rightMargin: 8 }
                height: 28
                placeholderText: "mpv command, like set volume 50 · cycle sub · show-text hello"
                placeholderTextColor: "#6E6E78"
                color: "#F2F2F4"
                font.family: root.mono; font.pixelSize: 12
                background: Item {}
                onAccepted: { logs.run(text); text = ""; root.histPos = 0; root.paused = false; list.follow = true }
                Keys.onPressed: (e) => {
                    if (root.isCloseKey(e)) { e.accepted = true; if (!e.isAutoRepeat) root.close() }
                    else if (e.key === Qt.Key_Up) { var h = logs.history(root.histPos + 1); if (h !== "") { root.histPos++; text = h } e.accepted = true }
                    else if (e.key === Qt.Key_Down) { root.histPos = Math.max(0, root.histPos - 1); text = root.histPos ? logs.history(root.histPos) : ""; e.accepted = true }
                }
            }
            Text { id: lineCount; anchors { right: parent.right; rightMargin: 12; verticalCenter: parent.verticalCenter }
                   text: logs.count + " lines"; color: "#6E6E78"; font.pixelSize: 11 }
        }
    }
}
