import QtQuick

// The short "How do I get a Simkl app ID?" tutorial, shown under the client ID box when
// the "How?" button beside Connect is pressed. Used by the wizard and Settings → Accounts.
Rectangle {
    id: help
    property color accent: settings.values.accent || "#F59A23"
    property string buttonName: "Connect"
    readonly property string link: "https://simkl.com/settings/developer/new/"
    property bool copied: false
    property var lines: [
                "Sign in on simkl.com (a free account is fine), then open <a href=\"" + help.link + "\" style=\"color:" + help.accent + ";text-decoration:none\">simkl.com/settings/developer/new</a>.",
                "Under <b>Which app type fits your sign-in?</b> pick <b>TV, devices &amp; command line</b>, then press <b>Continue to app setup</b>.",
                "Type any <b>App name</b>, for example <b>GoodMPV</b>. Everything else is optional. Press <b>Review app</b>, then create it.",
                "Copy the <b>Client ID</b> Simkl shows you. It isn’t a password, and there’s no secret to copy.",
                "Paste it in the box above and press <b>" + help.buttonName + "</b>. Then type the code GoodMPV shows at simkl.com/pin."
    ]
    TextEdit { id: clip; visible: false }
    height: steps.implicitHeight + 24
    radius: 10
    color: "#18181D"
    border.color: "#2E2E36"
    clip: true

    Column {
        id: steps
        x: 14; y: 12; width: parent.width - 28
        spacing: 10
        Repeater {
            model: help.lines
            Row {
                width: steps.width
                spacing: 10
                Rectangle {
                    width: 20; height: 20; radius: 10
                    color: Qt.rgba(help.accent.r, help.accent.g, help.accent.b, 0.16)
                    Text { anchors.centerIn: parent; text: index + 1; color: help.accent; font.pixelSize: 11; font.weight: Font.Bold }
                }
                Text {
                    width: parent.width - 30
                    anchors.verticalCenter: parent.verticalCenter
                    text: modelData
                    textFormat: Text.StyledText; linkColor: help.accent
                    wrapMode: Text.WordWrap
                    color: "#C8C8D0"; font.pixelSize: 12; lineHeight: 1.15
                    onLinkActivated: (l) => { if (l === "copy") { clip.text = mal.redirect; clip.selectAll(); clip.copy(); help.copied = true } else Qt.openUrlExternally(l) }
                    HoverHandler { cursorShape: parent.hoveredLink ? Qt.PointingHandCursor : Qt.ArrowCursor }
                }
            }
        }
    }
}
