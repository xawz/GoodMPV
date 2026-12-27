import QtQuick
import QtQuick.Controls.Basic
import "MiniGeometry.js" as Mini

// Controls draw over the one live Win32/libmpv surface beneath the library
// alpha hole. Nothing in here opens/owns a decoder or a second video window.
FocusScope {
    id: mini
    objectName: "miniPlayer"
    property bool noWindowDrag: true
    property rect safeBounds
    property string mediaTitle: ""
    property string episodeText: ""
    property bool paused: false
    property real position: 0
    property real duration: 0
    property color accent: "#F59A23"
    property real corner: 12
    property bool interactionEnabled: true
    property bool animateChrome: true
    signal geometryRequested(rect value, bool persist)
    signal expandRequested()
    signal closeRequested()
    signal pauseRequested()
    signal seekRequested(real seconds)

    function ownRect() { return Qt.rect(x,y,width,height) }
    function stamp(t) {
        t=Math.max(0,Math.floor(Number(t)||0))
        var h=Math.floor(t/3600),m=Math.floor(t/60)%60,s=t%60
        return (h?h+":"+(m<10?"0":""):"")+m+":"+(s<10?"0":"")+s
    }
    function keyboardDelta(event) {
        if (event.modifiers & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)) return null
        var step=(event.modifiers & Qt.ShiftModifier) ? 32 : 8
        if(event.key===Qt.Key_Left)return Qt.point(-step,0)
        if(event.key===Qt.Key_Right)return Qt.point(step,0)
        if(event.key===Qt.Key_Up)return Qt.point(0,-step)
        if(event.key===Qt.Key_Down)return Qt.point(0,step)
        return null
    }
    function arrowKey(event) {
        return [Qt.Key_Left,Qt.Key_Right,Qt.Key_Up,Qt.Key_Down].indexOf(event.key)>=0
    }
    readonly property bool chrome: hover.hovered || paused || drag.pressed || slider.pressed || activeFocus
    HoverHandler { id: hover }
    Rectangle {
        anchors.fill: parent; color: "transparent"; radius: mini.corner
        border.width: drag.activeFocus ? 2 : 1; border.color: drag.activeFocus ? mini.accent : "#52FFFFFF"
    }
    // Full surface left-drag/double click is explicit; controls and edge
    // handles are above it. There is no accidental click-to-pause after drag.
    MouseArea {
        id: drag; objectName: "miniDragRegion"
        anchors.fill: parent; acceptedButtons: Qt.LeftButton
        enabled: mini.interactionEnabled
        property bool noWindowDrag: true
        activeFocusOnTab: enabled
        Accessible.role: Accessible.Pane
        Accessible.name: "Move mini-player"
        Accessible.description: "Use arrow keys to move the mini-player, Shift for larger steps"
        property bool keyMoved: false
        Keys.onPressed: e => {
            var d=mini.keyboardDelta(e)
            if(!d){e.accepted=false;return}
            e.accepted=true;keyMoved=true
            mini.geometryRequested(Mini.moved(mini.ownRect(),d.x,d.y,mini.safeBounds),false)
        }
        Keys.onReleased: e => {
            if(!mini.arrowKey(e) || !keyMoved){e.accepted=false;return}
            e.accepted=true
            if(!e.isAutoRepeat){keyMoved=false;mini.geometryRequested(mini.ownRect(),true)}
        }
        onActiveFocusChanged: if(!activeFocus && keyMoved) { keyMoved=false; if(mini.visible && mini.interactionEnabled) mini.geometryRequested(mini.ownRect(),true) }
        property rect startRect
        property point startPoint
        property bool moved: false
        cursorShape: pressed ? Qt.ClosedHandCursor : Qt.OpenHandCursor
        onPressed: m => {
            startRect=mini.ownRect(); startPoint=mapToItem(null,m.x,m.y); moved=false
        }
        onPositionChanged: m => {
            if(!pressed)return
            var p=mapToItem(null,m.x,m.y),dx=p.x-startPoint.x,dy=p.y-startPoint.y
            if(Math.abs(dx)+Math.abs(dy)>4)moved=true
            if(moved)mini.geometryRequested(Mini.moved(startRect,dx,dy,mini.safeBounds),false)
        }
        onReleased: if(moved)mini.geometryRequested(mini.ownRect(),true)
        onCanceled: if(moved)mini.geometryRequested(mini.ownRect(),true)
        onDoubleClicked: if(!moved)mini.expandRequested()
    }
    component MiniButton: ToolButton {
        id: mb
        property string glyph
        property string label
        property bool noWindowDrag: true
        width: 30; height: 28
        Accessible.name: label
        contentItem: Image { source: "icons/"+mb.glyph+".svg"; fillMode: Image.PreserveAspectFit
            sourceSize: Qt.size(16,16); anchors.centerIn: parent }
        background: Rectangle { radius: 6; color: mb.hovered ? "#BB29292D" : "#94202024"
            border.width:mb.activeFocus ? 2 : 1; border.color: mb.activeFocus ? mini.accent : "#40FFFFFF" }
        ToolTip.visible: hovered
        ToolTip.text: label
    }
    Rectangle {
        id: header
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 3 }
        height: 38; radius: mini.corner-2; color: "#C20D0D11"
        opacity: mini.chrome ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: mini.animateChrome ? 140 : 0 } }
        Row {
            id: actions
            anchors { right: parent.right; rightMargin: 10; verticalCenter: parent.verticalCenter }
            spacing: 5
            MiniButton { objectName: "miniExpand"; glyph: "fullscreen"; label: "Expand player"
                enabled: mini.interactionEnabled; onClicked: mini.expandRequested() }
            MiniButton { objectName: "miniClose"; glyph: "win_close"; label: "Stop and close mini-player"
                enabled: mini.interactionEnabled; onClicked: mini.closeRequested() }
        }
        Column {
            anchors { left: parent.left; leftMargin: 13; right: actions.left; rightMargin: 6; verticalCenter: parent.verticalCenter }
            Text { width: parent.width; text: mini.mediaTitle; color: "#F4F4F6"; elide: Text.ElideRight
                font.pixelSize: 12; font.weight: Font.DemiBold }
            Text { width: parent.width; text: mini.episodeText; color: "#B5B5BF"; elide: Text.ElideRight; font.pixelSize: 10 }
        }
    }
    ToolButton {
        id: pauseButton
        objectName: "miniPlayPause"; property bool noWindowDrag: true
        anchors.centerIn: parent; width: 45; height: 45
        enabled: mini.interactionEnabled
        opacity: mini.chrome ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: mini.animateChrome ? 140 : 0 } }
        Accessible.name: mini.paused ? "Play" : "Pause"
        contentItem: Image { source: "icons/"+(mini.paused?"play":"pause")+".svg"
            sourceSize: Qt.size(22,22); fillMode: Image.PreserveAspectFit; anchors.centerIn: parent }
        background: Rectangle { radius: 23; color: "#B91A1B20"; border.color: mini.accent; border.width: pauseButton.activeFocus ? 2 : 1 }
        onClicked: mini.pauseRequested()
    }
    Rectangle {
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom; margins: 3 }
        height: mini.chrome ? 31 : 9; radius: mini.corner-2; color: "#CF0E0F12"
        Text { anchors { left: parent.left; leftMargin: 9; top: parent.top; topMargin: 2 }
            visible: mini.chrome; text: mini.stamp(mini.position); color: "#DFDFE5"; font.pixelSize: 10 }
        Text { anchors { right: parent.right; rightMargin: 9; top: parent.top; topMargin: 2 }
            visible: mini.chrome; text: mini.stamp(mini.duration); color: "#DFDFE5"; font.pixelSize: 10 }
        Slider {
            id: slider; objectName: "miniTimeline"; property bool noWindowDrag: true
            anchors { left: parent.left; right: parent.right; bottom: parent.bottom; margins: 6; bottomMargin: 1 }
            height: mini.chrome ? 17 : 7
            from: 0; to: 1; enabled: mini.interactionEnabled && mini.duration > 0
            Accessible.name: "Mini-player seek"
            Binding { target: slider; property: "value"; when: !slider.pressed
                value: mini.duration>0 ? Math.max(0,Math.min(1,mini.position/mini.duration)) : 0 }
            property bool wasPressed: false
            property real chosenValue: 0
            onPressedChanged: {
                if(pressed) { wasPressed=true; chosenValue=value }
                else if(wasPressed) {
                    wasPressed=false
                    if(mini.duration>0)mini.seekRequested(chosenValue*mini.duration)
                }
            }
            onMoved: {
                if(pressed) chosenValue=value
                else if(activeFocus && mini.duration>0)mini.seekRequested(value*mini.duration)
            }
            background: Rectangle {
                x: slider.leftPadding; y: slider.topPadding+slider.availableHeight/2-height/2
                width: slider.availableWidth; height: 3; radius: 2; color: "#65FFFFFF"
                Rectangle { width: parent.width*slider.visualPosition; height: parent.height; radius: 2; color: mini.accent }
            }
            handle: Rectangle { x: slider.leftPadding+slider.visualPosition*(slider.availableWidth-width)
                y: slider.topPadding+slider.availableHeight/2-height/2; width: mini.chrome ? 8 : 1
                height: width; radius: width/2; color: mini.accent
                border.width: slider.activeFocus ? 1 : 0; border.color: "#FFFFFF" }
        }
    }
    // These grips are inside the mini rectangle, not the native titlebar.
    // Edge drags keep the opposite edge centered; corners anchor the other
    // corner. The shared helper clamps every update to the client bounds.
    Repeater {
        model: ["N","S","E","W","NE","NW","SE","SW"]
        MouseArea {
            id: grip
            objectName: "miniResize-"+modelData
            property bool noWindowDrag: true
            readonly property bool horizontal: modelData === "N" || modelData === "S"
            readonly property bool vertical: modelData === "E" || modelData === "W"
            activeFocusOnTab: enabled && !horizontal && !vertical
            Accessible.role: Accessible.Grip
            Accessible.name: "Resize mini-player " + ({N:"top",S:"bottom",E:"right",W:"left",NE:"top-right",NW:"top-left",SE:"bottom-right",SW:"bottom-left"})[modelData]
            Accessible.description: "Use arrow keys to resize; Shift for larger steps"
            property bool keyResized: false
            Keys.onPressed: e => {
                var d=mini.keyboardDelta(e)
                if(!d || horizontal || vertical){e.accepted=false;return}
                e.accepted=true;keyResized=true
                mini.geometryRequested(Mini.resized(mini.ownRect(),modelData,d.x,d.y,mini.safeBounds),false)
            }
            Keys.onReleased: e => {
                if(!mini.arrowKey(e) || !keyResized){e.accepted=false;return}
                e.accepted=true
                if(!e.isAutoRepeat){keyResized=false;mini.geometryRequested(mini.ownRect(),true)}
            }
            onActiveFocusChanged: if(!activeFocus && keyResized) { keyResized=false; if(mini.visible && mini.interactionEnabled) mini.geometryRequested(mini.ownRect(),true) }
            Rectangle {
                anchors.fill: parent; visible: grip.activeFocus
                border.width: 1; border.color: mini.accent; color: "#AF342515"; radius: 2
            }
            readonly property bool rightEdge: modelData.indexOf("E")>=0
            readonly property bool bottomEdge: modelData.indexOf("S")>=0
            width: horizontal ? Math.max(1,mini.width-24) : vertical ? 7 : 12
            height: vertical ? Math.max(1,mini.height-24) : horizontal ? 7 : 12
            x: horizontal ? 12 : rightEdge ? mini.width-width : 0
            y: vertical ? 12 : bottomEdge ? mini.height-height : 0
            acceptedButtons: Qt.LeftButton
            enabled: mini.interactionEnabled
            hoverEnabled: true
            cursorShape: horizontal ? Qt.SizeVerCursor : vertical ? Qt.SizeHorCursor :
                         (modelData==="NW"||modelData==="SE") ? Qt.SizeFDiagCursor : Qt.SizeBDiagCursor
            property rect startRect
            property point startPoint
            property bool changed: false
            onPressed: m => { startRect=mini.ownRect(); startPoint=mapToItem(null,m.x,m.y); changed=false }
            onPositionChanged: m => {
                if(!pressed)return
                var p=mapToItem(null,m.x,m.y)
                changed=true
                mini.geometryRequested(Mini.resized(startRect,modelData,p.x-startPoint.x,p.y-startPoint.y,mini.safeBounds),false)
            }
            onReleased: if(changed)mini.geometryRequested(mini.ownRect(),true)
            onCanceled: if(changed)mini.geometryRequested(mini.ownRect(),true)
        }
    }
}
