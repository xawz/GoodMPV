import QtQuick

// Reuses the single normalized Library artwork/still URL. Offscreen delegates
// drop their image source rather than doing background loading or fetching.
Rectangle {
    id: art
    objectName: "libraryAltArtwork"
    property var card: ({})
    property bool wide: false
    property bool live: true
    property bool showFallbackTitle: true
    property real sharpness: 1
    readonly property string artUrl: String((wide ? (card.wide || card.still || card.art) : (card.art || card.wide || card.still)) || "")
    color: card.bg || "#23252d"
    radius: 8; clip: true
    gradient: Gradient {
        GradientStop { position: 0; color: card.bg || "#303740" }
        GradientStop { position: 1; color: Qt.darker(card.bg || "#23252d", 1.8) }
    }
    Image {
        id: sourceArt
        anchors.fill: parent
        source: art.live ? art.artUrl : ""
        fillMode: Image.PreserveAspectCrop
        asynchronous: true; cache: true; smooth: true; mipmap: true
        sourceSize.width: Math.min(2048, Math.max(1, Math.ceil(art.width * Math.max(1, Screen.devicePixelRatio) * art.sharpness)))
        visible: status === Image.Ready
    }
    Text { font.family: "Segoe UI";
        anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 10 }
        visible: art.showFallbackTitle && art.live && sourceArt.status !== Image.Ready
        text: String(art.card.title || "")
        color: "#d4d7df"; font.pixelSize: Math.max(11, Math.min(22, art.width * .14))
        font.weight: Font.DemiBold; wrapMode: Text.WordWrap; maximumLineCount: 3; elide: Text.ElideRight
        horizontalAlignment: Text.AlignHCenter
    }
}
