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
    readonly property bool compact: width < 280
    readonly property bool tiny: width < 190
    readonly property bool micro: width < 150
    readonly property real controlInset: micro ? 13 : 16
    readonly property real topInset: 8
    property bool resizing: false
    readonly property bool gripFocus: {
        for (var i=0;i<resizeHandles.count;i++) {
            var item=resizeHandles.itemAt(i)
            if(item && item.activeFocus) return true
        }
        return false
    }
    readonly property bool keyboardChrome: drag.activeFocus || gripFocus ||
        expandButton.visualFocus || closeButton.visualFocus || pauseButton.visualFocus || slider.visualFocus
    readonly property bool chrome: hover.hovered || drag.pressed || slider.pressed || resizing || keyboardChrome
    readonly property bool showPlay: (chrome || paused) && !resizing
    HoverHandler { id: hover }
    // Win32 layered-window hit testing treats zero-alpha pixels as holes.
    // This near-invisible input floor keeps all eight grip regions and the
    // live-video drag surface owned by Qt without dimming the image.
    Rectangle { anchors.fill: parent; color: "#02000000" }
    Rectangle {
        anchors.fill: parent; color: "transparent"; radius: mini.corner
        border.width: 1
        border.color: drag.activeFocus ? Qt.rgba(mini.accent.r,mini.accent.g,mini.accent.b,.70) : "#2DFFFFFF"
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
        width: mini.micro ? 19 : mini.tiny ? 24 : mini.compact ? 27 : 30
        height: width; padding: 0
        Accessible.name: label
        contentItem: Item {
            // Never let Control resize the glyph to fill the entire button.
            Image { anchors.centerIn: parent; width: mini.micro ? 12 : 15; height: width
                source: "icons/"+mb.glyph+".svg"; fillMode: Image.PreserveAspectFit
                sourceSize: Qt.size(Math.ceil(width*Screen.devicePixelRatio),Math.ceil(height*Screen.devicePixelRatio)) }
        }
        background: Rectangle {
            radius: 6
            color: mb.hovered ? "#AC35363D" : "#7514151B"
            border.width: 1
            border.color: mb.visualFocus ? mini.accent : mb.hovered ? "#40FFFFFF" : "#20FFFFFF"
        }
        ToolTip.visible: hovered && mini.chrome
        ToolTip.delay: 450
        ToolTip.text: label
    }

    // No opaque header slab: a gentle gradient fades into the live picture,
    // and is only used while interacting with the mini-player.
    Rectangle {
        anchors { left: parent.left; right: parent.right; top: parent.top }
        height: Math.min(mini.height*.52,mini.compact ? 50 : 61)
        radius: mini.corner
        opacity: mini.chrome ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: mini.animateChrome ? 135 : 0 } }
        gradient: Gradient {
            GradientStop { position: 0; color: "#D907080B" }
            GradientStop { position: .48; color: "#8007080B" }
            GradientStop { position: 1; color: "#0007080B" }
        }
    }
    Item {
        id: header
        anchors { left: parent.left; right: parent.right; top: parent.top
            leftMargin: mini.controlInset; rightMargin: mini.controlInset; topMargin: mini.topInset }
        height: mini.micro ? 20 : 36
        Row {
            id: actions
            anchors.right: parent.right
            y: mini.micro ? Math.max(13,mini.height*.34-mini.topInset) : 0
            spacing: mini.compact ? 3 : 4
            opacity: mini.chrome ? 1 : 0
            Behavior on opacity { NumberAnimation { duration: mini.animateChrome ? 135 : 0 } }
            MiniButton {
                id: expandButton; objectName: "miniExpand"; glyph: "fullscreen"; label: "Expand player"
                enabled: mini.interactionEnabled; onClicked: mini.expandRequested()
            }
            MiniButton {
                id: closeButton; objectName: "miniClose"; glyph: "win_close"; label: "Stop and close mini-player"
                enabled: mini.interactionEnabled; onClicked: mini.closeRequested()
            }
        }
        Grid {
            id: dragDots
            visible: !mini.micro
            x: 0; y: 4
            columns: 2; rows: 3; spacing: 2
            opacity: mini.chrome ? .72 : .50
            Repeater { model: 6; Rectangle { width: 2; height: 2; radius: 1; color: "#E7E7EB" } }
        }
        Column {
            anchors { left: parent.left; right: parent.right
                leftMargin: mini.micro ? 0 : 13
                rightMargin: mini.micro ? 0 : actions.width+7 }
            y: mini.micro ? 0 : 1
            spacing: 2
            Text {
                width: parent.width; text: mini.mediaTitle; color: "#F4F4F6"
                style: Text.Outline; styleColor: "#58000000"; elide: Text.ElideRight
                font.pixelSize: mini.micro ? 9 : mini.tiny ? 10 : mini.compact ? 11 : 12
                font.weight: Font.DemiBold
            }
            Text {
                visible: !mini.micro && mini.episodeText !== ""
                width: parent.width; text: mini.episodeText; color: "#D1D2D9"
                style: Text.Outline; styleColor: "#50000000"; elide: Text.ElideRight
                font.pixelSize: mini.tiny ? 9 : 10
            }
        }
    }

    ToolButton {
        id: pauseButton
        objectName: "miniPlayPause"; property bool noWindowDrag: true
        width: mini.micro ? 19 : mini.tiny ? 30 : mini.compact ? 36 : 41
        height: width; padding: 0
        x: mini.micro ? mini.controlInset : (mini.width-width)/2
        y: mini.micro ? Math.max(21,mini.height*.34) :
            mini.tiny ? mini.height*.54-height/2 :
            mini.compact ? mini.height*.53-height/2 : (mini.height-height)/2
        enabled: mini.interactionEnabled
        opacity: mini.showPlay ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: mini.animateChrome ? 135 : 0 } }
        Accessible.name: mini.paused ? "Play" : "Pause"
        contentItem: Item {
            Image { anchors.centerIn: parent; width: mini.micro ? 12 : mini.tiny ? 15 : 18; height: width
                source: "icons/"+(mini.paused?"play":"pause")+".svg"
                sourceSize: Qt.size(Math.ceil(width*Screen.devicePixelRatio),Math.ceil(height*Screen.devicePixelRatio))
                fillMode: Image.PreserveAspectFit }
        }
        background: Rectangle {
            radius: mini.micro ? 5 : width/2
            color: pauseButton.hovered ? "#C022252C" : "#B5101115"
            border.color: pauseButton.visualFocus || pauseButton.hovered ? mini.accent : "#42FFFFFF"
            border.width: 1
        }
        onClicked: mini.pauseRequested()
    }

    Rectangle {
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
        height: Math.min(mini.height*.45,mini.compact ? 42 : 52)
        radius: mini.corner
        opacity: mini.chrome ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: mini.animateChrome ? 135 : 0 } }
        gradient: Gradient {
            GradientStop { position: 0; color: "#0006070A" }
            GradientStop { position: .55; color: "#7606070A" }
            GradientStop { position: 1; color: "#D906070A" }
        }
    }
    Item {
        id: footer
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom
            leftMargin: mini.controlInset; rightMargin: mini.controlInset; bottomMargin: 7 }
        height: mini.tiny ? 13 : 27
        Text {
            anchors { left: parent.left; top: parent.top; topMargin: 0 }
            visible: !mini.tiny
            opacity: mini.chrome ? 1 : 0
            text: mini.stamp(mini.position); color: "#DFDFE5"; font.pixelSize: 10
        }
        Text {
            anchors { right: parent.right; top: parent.top; topMargin: 0 }
            visible: !mini.tiny
            opacity: mini.chrome ? 1 : 0
            text: mini.stamp(mini.duration); color: "#DFDFE5"; font.pixelSize: 10
        }
        Slider {
            id: slider; objectName: "miniTimeline"; property bool noWindowDrag: true
            anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
            height: mini.tiny ? 12 : 14
            padding: 0; leftPadding: 0; rightPadding: 0; topPadding: 0; bottomPadding: 0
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
                width: slider.availableWidth; height: 3; radius: 1.5; color: "#48FFFFFF"
                Rectangle { width: parent.width*slider.visualPosition; height: parent.height; radius: 1.5; color: mini.accent }
            }
            handle: Rectangle {
                x: slider.leftPadding+slider.visualPosition*(slider.availableWidth-width)
                y: slider.topPadding+slider.availableHeight/2-height/2
                width: 7; height: width; radius: width/2; color: mini.accent
                opacity: mini.chrome || slider.pressed || slider.visualFocus ? 1 : 0
                border.width: slider.visualFocus ? 1 : 0; border.color: "#FFFFFF"
            }
        }
    }

    Rectangle {
        anchors.centerIn: parent
        visible: mini.resizing
        width: dimensionText.implicitWidth+16; height: 24; radius: 6
        color: "#DA101116"; border.color: "#35FFFFFF"
        Text { id: dimensionText; anchors.centerIn: parent; color: "#F1F2F5"; font.pixelSize: 11
            font.weight: Font.DemiBold; text: Math.round(mini.width)+" × "+Math.round(mini.height) }
    }
    // These grips are inside the mini rectangle, not the native titlebar.
    // Edge drags keep the opposite edge centered; corners anchor the other
    // corner. The shared helper clamps every update to the client bounds.
    Repeater {
        id: resizeHandles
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
                e.accepted=true;keyResized=true;mini.resizing=true
                mini.geometryRequested(Mini.resized(mini.ownRect(),modelData,d.x,d.y,mini.safeBounds),false)
            }
            Keys.onReleased: e => {
                if(!mini.arrowKey(e) || !keyResized){e.accepted=false;return}
                e.accepted=true
                if(!e.isAutoRepeat){keyResized=false;mini.resizing=false;mini.geometryRequested(mini.ownRect(),true)}
            }
            onActiveFocusChanged: if(!activeFocus && keyResized) { keyResized=false; mini.resizing=false; if(mini.visible && mini.interactionEnabled) mini.geometryRequested(mini.ownRect(),true) }
            Rectangle {
                anchors.fill: parent; visible: grip.activeFocus
                border.width: 1; border.color: mini.accent; color: "#18000000"; radius: 2
            }
            // The actual 7px/12px hit zones remain unmodified. Show a tiny
            // corner mark on hover/focus and a subdued edge hint on hover.
            Item {
                anchors.centerIn: parent; width: 12; height: 12
                visible: !grip.horizontal && !grip.vertical
                opacity: mini.chrome || grip.activeFocus ? (grip.containsMouse || grip.activeFocus ? .95 : .58) : 0
                rotation: modelData==="NW" ? 180 : modelData==="NE" ? -90 : modelData==="SW" ? 90 : 0
                Rectangle { x: 2; y: 6; width: 8; height: 1; rotation: -45; radius: .5
                    color: grip.containsMouse || grip.activeFocus ? mini.accent : "#ECECEF" }
                Rectangle { x: 5; y: 9; width: 5; height: 1; rotation: -45; radius: .5
                    color: grip.containsMouse || grip.activeFocus ? mini.accent : "#ECECEF" }
            }
            Rectangle {
                anchors.centerIn: parent
                visible: (grip.horizontal || grip.vertical) && grip.containsMouse
                width: grip.horizontal ? Math.min(32,grip.width) : 1
                height: grip.vertical ? Math.min(32,grip.height) : 1
                radius: .5; color: mini.accent; opacity: .7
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
            onPressed: m => { startRect=mini.ownRect(); startPoint=mapToItem(null,m.x,m.y); changed=false; mini.resizing=false }
            onPositionChanged: m => {
                if(!pressed)return
                var p=mapToItem(null,m.x,m.y)
                changed=true; mini.resizing=true
                mini.geometryRequested(Mini.resized(startRect,modelData,p.x-startPoint.x,p.y-startPoint.y,mini.safeBounds),false)
            }
            onReleased: { mini.resizing=false; if(changed)mini.geometryRequested(mini.ownRect(),true) }
            onCanceled: { mini.resizing=false; if(changed)mini.geometryRequested(mini.ownRect(),true) }
        }
    }
}
