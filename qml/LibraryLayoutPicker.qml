import QtQuick
import QtQuick.Controls.Basic

// Lightweight visual chooser: silhouettes only, never instantiate a hidden
// Library or its data/images to display a settings thumbnail.
Flow {
    id: picker
    objectName: "libraryLayoutSetting"
    property string selected: "simkl"
    property color accent: "#F59A23"
    signal chosen(string layout)
    spacing: 10
    readonly property int columns: width >= 530 ? 3 : width >= 310 ? 2 : 1
    readonly property real cardWidth: Math.floor((width-spacing*(columns-1))/columns)
    readonly property var designs: [
        {key:"simkl",title:"Simkl original",detail:"Familiar shelves"},
        {key:"sidebar",title:"Sidebar",detail:"Focused watchlist"},
        {key:"cinematic",title:"Cinema stage",detail:"Immersive feature"},
        {key:"dashboard",title:"Control Room",detail:"Episode-first table"},
        {key:"gallery",title:"Poster Wall",detail:"Continuous artwork grid"}]
    Repeater {
        model: picker.designs
        Button {
            id: option
            readonly property var design: modelData
            readonly property int n: index
            objectName: "libraryLayoutOption-" + design.key
            width: picker.cardWidth; height: 108; topPadding: 8; bottomPadding: 8; leftPadding: 9; rightPadding: 9
            checkable: true; checked: picker.selected === design.key
            focusPolicy: Qt.StrongFocus
            Accessible.name: design.title + ", " + design.detail
            onClicked: picker.chosen(design.key)
            background: Rectangle { radius: 10; color: option.checked ? "#292219" : option.hovered ? "#292930" : "#202027"; border.color: option.checked || option.activeFocus ? picker.accent : "#36363F"; border.width: option.checked ? 2 : 1 }
            contentItem: Column {
                spacing: 6
                Rectangle {
                    id: mini
                    width: parent.width; height: 55; radius: 5; color: "#111116"; border.color: "#35353D"; clip: true
                    Rectangle { x: 5; y: 5; width: mini.width-10; height: 3; radius: 1; color: "#4A484D" }
                    // Classic: continue band and poster shelf.
                    Item { anchors.fill: parent; visible: option.n === 0
                        Rectangle { x: 6; y: 12; width: mini.width*.39; height: 9; radius: 2; color: "#735237" }
                        Repeater { model: 6; Rectangle { x: 6+index*(mini.width-12)/6; y: 25; width: (mini.width-12)/6-3; height: 22; radius: 2; color: index%2 ? "#3A5356" : "#635044" } }
                    }
                    // Sidebar rail and portrait resumes.
                    Item { anchors.fill: parent; visible: option.n === 1
                        Rectangle { x: 5; y: 11; width: 20; height: 38; radius: 2; color: "#323137"
                            Rectangle { x: 2; y: 3; width: 16; height: 5; radius: 1; color: picker.accent } }
                        Repeater { model: 4; Rectangle { x: 29+index*(mini.width-35)/4; y: 12; width: (mini.width-35)/4-3; height: 23; radius: 2; color: index%2 ? "#3B5156" : "#69513D" } }
                        Rectangle { x: 29; y: 40; width: mini.width-35; height: 8; radius: 2; color: "#38363D" }
                    }
                    // Cinema stage plus wide filmstrip.
                    Item { anchors.fill: parent; visible: option.n === 2
                        Rectangle { x: 5; y: 11; width: mini.width-10; height: 27; radius: 3
                            gradient: Gradient { orientation: Gradient.Horizontal; GradientStop { position: 0; color: "#252A32" } GradientStop { position: 1; color: "#8F714F" } }
                            Rectangle { x: 6; y: 12; width: parent.width*.27; height: 5; color: "#E2D0B1" }
                            Rectangle { x: 6; y: 20; width: parent.width*.18; height: 4; color: picker.accent }
                        }
                        Repeater { model: 4; Rectangle { x: 5+index*(mini.width-10)/4; y: 42; width: (mini.width-10)/4-3; height: 7; radius: 1; color: "#5C5147" } }
                    }
                    // Control room table/schedule rail.
                    Item { anchors.fill: parent; visible: option.n === 3
                        Rectangle { x: 5; y: 11; width: mini.width*.66; height: 38; radius: 2; color: "#22262A"
                            Repeater { model: 6; Rectangle { x: 4; y: 3+index*6; width: parent.width-8; height: 3; color: index===0 ? "#BD8240" : "#4B4E51" } }
                        }
                        Rectangle { x: mini.width*.66+9; y: 11; width: mini.width*.34-14; height: 38; radius: 2; color: "#38383D" }
                    }
                    // Uniform Poster Wall.
                    Item { anchors.fill: parent; visible: option.n === 4
                        Repeater { model: 12; Rectangle { x: 5+(index%6)*(mini.width-10)/6; y: 11+Math.floor(index/6)*19; width: (mini.width-10)/6-3; height: 17; radius: 1; color: ["#4D5F60","#705640","#564B65"][index%3] } }
                    }
                }
                Text { width: parent.width; text: option.design.title + (option.checked ? "  ✓" : ""); color: option.checked ? picker.accent : "#F2F2F4"; font.pixelSize: 12; font.weight: Font.DemiBold; elide: Text.ElideRight }
                Text { width: parent.width; text: option.design.detail; color: "#A0A0AA"; font.pixelSize: 10; elide: Text.ElideRight }
            }
        }
    }
}