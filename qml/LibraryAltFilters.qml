import QtQuick
import QtQuick.Controls.Basic

Flow {
    id: filters
    objectName: "libraryAltFilters"
    property string selected: "All"
    property color accent: "#f59a23"
    property bool cinematic: false
    property int pillHeight: 32
    signal chosen(string category)
    readonly property real naturalWidth: {
        var total = 0, n = 0
        for (var i=0; i<children.length; i++) {
            var c = children[i]
            if (c.visible && c.width > 0 && c.height > 0) { total += c.width; n++ }
        }
        return total + Math.max(0,n-1)*spacing
    }
    spacing: cinematic ? 3 : 7
    Repeater {
        model: ["All", "Anime", "Movies", "TV Shows"]
        Button {
            id: pill
            required property string modelData
            objectName: "libraryAltFilter-" + modelData
            readonly property bool current: filters.selected === modelData
            text: modelData; width: Math.max(44, label.implicitWidth + 28)
            height: filters.pillHeight
            padding: 0
            Accessible.name: modelData; Accessible.checkable: true; Accessible.checked: current
            contentItem: Text { font.family: "Segoe UI";
                id: label; text: pill.text
                horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                color: pill.current ? "#16161a" : "#c4c6d0"
                font.pixelSize: filters.cinematic ? 11 : 12; font.weight: pill.current ? Font.Bold : Font.Medium
            }
            background: Rectangle {
                radius: filters.cinematic ? height / 2 : 7
                color: pill.current ? (filters.cinematic ? "#f6f3e8" : filters.accent) : pill.hovered ? "#282b32" : filters.cinematic ? "#98111418" : "#1d1e24"
                border.color: pill.activeFocus ? filters.accent : pill.current ? "transparent" : "#30323a"
            }
            onClicked: filters.chosen(modelData)
        }
    }
}
