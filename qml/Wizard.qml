import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Dialogs

// First run, as in the Wizard mockup: "Hello", then name, folder, languages, sound and
// accounts, then a summary. HDR / Dolby Vision use the defaults (no screen question). Everything can be changed later in Settings.
Rectangle {
    id: wiz
    color: "#0F0F12"
    signal finished()
    property var player
    property int step: 0
    readonly property var steps: ["name", "folder", "lang", "sound", "accounts", "done"]
    readonly property string cur: steps[step]
    readonly property color accent: settings.values.accent || "#F59A23"
    readonly property color text1: "#F2F2F4"
    readonly property color text2: "#A8A8B2"
    readonly property color text3: "#8E8E98"
    readonly property string name: (settings.values.name || "").trim()
    property bool hello: true
    MouseArea { anchors.fill: parent; hoverEnabled: true; acceptedButtons: Qt.AllButtons; onWheel: (w) => w.accepted = true }   // block clicks and hovering to the app behind

    // which accounts were connected here (for "Skip for now" and the summary)
    readonly property bool skOn: simkl.connected
    readonly property bool ssOn: (settings.values.ssKey || "") !== ""
    readonly property bool wtOn: together.checkState === "ok"
    readonly property var connectedNames: [skOn ? "Simkl" : "", mal.active ? "MyAnimeList" : "", ssOn ? "SubSource" : "", wtOn ? "Syncplay" : ""].filter(function (x) { return x !== "" })

    readonly property bool nextDisabled: (cur === "name" && name === "") || (cur === "folder" && !settings.values.libPath)   // a scan carries on in the background

    function go(i) { step = i; if (cur === "folder" && settings.values.libPath && !library.scanning && library.counts.tv + library.counts.movies + library.counts.anime === 0) library.scan() }
    function next() {
        if (nextDisabled) return
        if (cur === "done") finish()
        else go(step + 1)
    }
    // tell Main first: marking setup done unloads this wizard right away
    function finish() { finished(); settings.set("firstRun", false); settings.save() }

    readonly property var headings: ({
        name: ["What should we call you?", "Your name will be used in Watch together."],
        folder: ["Where are your movies and shows?", "Pick the folder you keep them in. The player sorts everything into Movies, TV shows and Anime for you."],
        lang: ["Which languages do you like?", "Anime and everything else can have their own audio language."],
        sound: ["Pick your audio output", ""],
        accounts: ["Connect your accounts", "Track what you watch, get subtitles automatically and watch with friends."],
        done: ["You’re all set", "Everything here can be changed any time in Settings, and changes apply straight away."]
    })

    // ------------------------------------------------------------ pieces
    component WButton: Button {
        id: wb
        property bool primary: false
        focusPolicy: Qt.NoFocus
        implicitHeight: 40
        leftPadding: primary ? 22 : 18; rightPadding: leftPadding
        contentItem: Text { text: wb.text; color: wb.primary ? "#1A1206" : wiz.text1; font.pixelSize: 14; font.weight: wb.primary ? Font.Bold : Font.DemiBold
            horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
        background: Rectangle {
            radius: 10
            color: wb.primary ? wiz.accent : (wb.hovered ? "#24242B" : "#1C1C22")
            border.color: wb.primary ? "transparent" : "#34343C"
            opacity: wb.enabled ? 1 : 0.4
        }
    }
    component WCombo: ComboBox {
        id: wc
        property string key: ""
        width: 180; height: 40; focusPolicy: Qt.NoFocus
        currentIndex: Math.max(0, model.indexOf(settings.values[key]))
        onActivated: (i) => settings.set(key, model[i])
        contentItem: Text { leftPadding: 12; rightPadding: 28; text: wc.displayText; color: wiz.text1; font.pixelSize: 14; verticalAlignment: Text.AlignVCenter; elide: Text.ElideRight }
        indicator: Text { x: wc.width - 24; anchors.verticalCenter: parent.verticalCenter; text: "⌄"; color: wiz.text3; font.pixelSize: 14 }
        background: Rectangle { radius: 9; color: "#1C1C22"; border.color: "#34343C" }
        delegate: ItemDelegate { width: wc.width; height: 34
            contentItem: Text { text: modelData; color: wiz.text1; font.pixelSize: 13; verticalAlignment: Text.AlignVCenter }
            background: Rectangle { color: parent.hovered ? "#2E2E36" : "transparent"; radius: 6 } }
        popup.background: Rectangle { color: "#1E1E24"; radius: 10; border.color: "#34343C" }
    }
    component Box: Rectangle { radius: 12; color: "#141418"; border.color: "#26262E" }
    component RowLine: Rectangle { anchors { left: parent.left; right: parent.right; bottom: parent.bottom } height: 1; color: "#24242A" }
    component Note: Text { width: parent.width; color: wiz.text3; font.pixelSize: 12; wrapMode: Text.WordWrap }
    component Spinner: Image { source: "icons/spinner.svg"; sourceSize: Qt.size(18, 18)
        RotationAnimation on rotation { from: 0; to: 360; duration: 900; loops: Animation.Infinite; running: visible } }

    // ------------------------------------------------------------ the steps
    Column {
        id: page
        anchors.centerIn: parent
        width: Math.min(640, parent.width - 48)
        spacing: 22
        opacity: wiz.hello ? 0 : 1
        Behavior on opacity { NumberAnimation { duration: 500 } }

        // dots + "Step N of 5"
        Row {
            spacing: 8
            Repeater {
                model: 5
                Rectangle { anchors.verticalCenter: parent.verticalCenter; height: 6; radius: 3; width: index === wiz.step ? 28 : 6
                    color: index <= wiz.step ? wiz.accent : "#34343C"; Behavior on width { NumberAnimation { duration: 250 } } }
            }
            Text { leftPadding: 8; text: wiz.cur === "done" ? "Done" : "Step " + (wiz.step + 1) + " of 5"; color: wiz.text3; font.pixelSize: 12 }
        }

        Column {
            width: parent.width; spacing: 6
            Text { width: parent.width; wrapMode: Text.WordWrap; color: wiz.text1; font.pixelSize: 30; font.weight: Font.Bold
                text: wiz.headings[wiz.cur][0] + (wiz.cur === "done" && wiz.name ? ", " + wiz.name : "") }
            Text { visible: text !== ""; width: parent.width; wrapMode: Text.WordWrap; color: wiz.text2; font.pixelSize: 15; lineHeight: 1.2; text: wiz.headings[wiz.cur][1] }
        }

        // ---- name
        TextField {
            id: nameField
            visible: wiz.cur === "name"
            width: parent.width; height: 52
            text: settings.values.name || ""
            placeholderText: "Your name"; placeholderTextColor: "#5E5E66"
            color: wiz.text1; font.pixelSize: 18; leftPadding: 14; selectByMouse: true
            background: Rectangle { radius: 9; color: "#1C1C22"; border.color: nameField.activeFocus ? wiz.accent : "#34343C"; border.width: nameField.activeFocus ? 2 : 1 }
            onTextEdited: settings.set("name", text.trim())
            onAccepted: wiz.next()
        }

        // ---- folder
        Column {
            visible: wiz.cur === "folder"
            width: parent.width; spacing: 14
            Row {
                width: parent.width; spacing: 10
                Rectangle {
                    width: parent.width - browse.width - 10; height: 40; radius: 9; color: "#1C1C22"; border.color: "#34343C"
                    Text { anchors { fill: parent; leftMargin: 12; rightMargin: 12 } verticalAlignment: Text.AlignVCenter; elide: Text.ElideMiddle
                        text: settings.values.libPath || "No folder chosen yet"; color: settings.values.libPath ? "#C8C8D0" : "#5E5E66"; font.pixelSize: 14 }
                }
                WButton { id: browse; text: "Browse…"; onClicked: libDlg.open() }
            }
            Box {
                visible: (settings.values.libPath || "") !== ""
                width: parent.width; height: library.scanning ? 90 : 50
                ScanBar { visible: library.scanning; accent: wiz.accent; x: 16; width: parent.width - 32; anchors.verticalCenter: parent.verticalCenter }
                Row {
                    visible: !library.scanning
                    anchors { left: parent.left; leftMargin: 16; verticalCenter: parent.verticalCenter }
                    spacing: 12
                    Image { source: "icons/check_green.svg"; sourceSize: Qt.size(18, 18); anchors.verticalCenter: parent.verticalCenter }
                    Text {
                        anchors.verticalCenter: parent.verticalCenter; textFormat: Text.StyledText; font.pixelSize: 14
                        color: wiz.text1
                        function n(c, one, many) { return "<b>" + c + " " + (c === 1 ? one : many) + "</b>" }
                        text: "Found " + n(library.counts.movies, "movie", "movies") + ", " + n(library.counts.tv, "TV show", "TV shows") + " and " + n(library.counts.anime, "anime", "anime")
                    }
                }
            }
            Note { visible: library.scanning; text: "You can continue. This carries on in the background." }
            FolderDialog {
                id: libDlg
                title: "Choose your library folder"
                onAccepted: { settings.set("libPath", decodeURIComponent(String(selectedFolder).replace(/^file:\/{3}/, "")).replace(/\//g, "\\")); settings.save(); library.scan() }   // (does nothing if the new folder already started one)
            }
        }

        // ---- languages
        Column {
            visible: wiz.cur === "lang"
            width: parent.width; spacing: 14
            Box {
                width: parent.width; height: langCol.implicitHeight
                Column {
                    id: langCol; width: parent.width
                    Repeater {
                        model: [{ head: "Audio" }, { label: "Anime", key: "audAnime" }, { label: "Movies and TV shows", key: "audOther" }, { label: "Subtitles", key: "subLang" }]
                        Item {
                            width: langCol.width; height: modelData.head ? 36 : 52
                            Text { visible: !!modelData.head; x: 14; anchors.verticalCenter: parent.verticalCenter; text: modelData.head || ""
                                color: wiz.text3; font.pixelSize: 12; font.weight: Font.DemiBold; font.capitalization: Font.AllUppercase; font.letterSpacing: 0.7 }
                            Text { visible: !modelData.head; x: 14; anchors.verticalCenter: parent.verticalCenter; text: modelData.label || ""; color: wiz.text1; font.pixelSize: 14; font.weight: Font.Medium }
                            WCombo { visible: !modelData.head; key: modelData.key || ""; anchors { right: parent.right; rightMargin: 14; verticalCenter: parent.verticalCenter }
                                model: modelData.key === "subLang" ? ["English", "Arabic", "Spanish", "French", "German", "Japanese", "Korean", "Chinese", "Off"]
                                                                   : ["Japanese", "English", "Original language", "Arabic", "Spanish", "French", "German", "Korean", "Chinese"] }
                            RowLine { visible: index < 3 }
                        }
                    }
                }
            }
            Note { text: "If a file doesn’t have your language, the original plays. Changes you make for one show are remembered for its next episodes." }
        }

        // ---- sound
        Column {
            visible: wiz.cur === "sound"
            width: parent.width; spacing: 14
            Box {
                width: parent.width; height: Math.min(devCol.implicitHeight + 12, 342); clip: true
                Flickable {
                    anchors.fill: parent; anchors.margins: 6
                    contentHeight: devCol.implicitHeight; boundsBehavior: Flickable.StopAtBounds
                    ScrollBar.vertical: ScrollBar {}
                    Column {
                        id: devCol; width: parent.width
                        Repeater {
                            model: wiz.player ? wiz.player.audioDevices : []
                            Rectangle {
                                readonly property bool chosen: (settings.values.device || "auto") === modelData.id
                                width: devCol.width; height: 40; radius: 8
                                color: chosen ? Qt.rgba(wiz.accent.r, wiz.accent.g, wiz.accent.b, 0.1) : (dM.containsMouse ? "#1C1C22" : "transparent")
                                Image { visible: parent.chosen; x: 12; anchors.verticalCenter: parent.verticalCenter; source: "icons/check.svg"; sourceSize: Qt.size(16, 16) }
                                Text { x: 40; anchors.verticalCenter: parent.verticalCenter; width: parent.width - 150; elide: Text.ElideRight; text: modelData.name
                                    color: wiz.text1; font.pixelSize: 14; font.weight: parent.chosen ? Font.DemiBold : Font.Normal }
                                Text { visible: index === 0; anchors { right: parent.right; rightMargin: 12; verticalCenter: parent.verticalCenter } text: "Recommended"; color: wiz.text3; font.pixelSize: 12 }
                                MouseArea { id: dM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: settings.set("device", modelData.id) }
                            }
                        }
                    }
                }
            }
            Row {
                width: parent.width; spacing: 10
                Text { width: parent.width - rescan.width - 10; anchors.verticalCenter: parent.verticalCenter; color: wiz.text3; font.pixelSize: 12
                    readonly property int n: wiz.player ? Math.max(0, wiz.player.audioDevices.length - 1) : 0
                    text: "Found " + n + " audio device" + (n === 1 ? "" : "s") + " on this PC." }
                WButton { id: rescan; implicitHeight: 32; leftPadding: 12; rightPadding: 12; text: "Scan again"; onClicked: if (wiz.player) wiz.player.refreshDevices() }
            }
        }

        // ---- accounts
        Column {
            visible: wiz.cur === "accounts"
            width: parent.width; spacing: 14
            Box {
                width: parent.width; height: accCol.implicitHeight
                Column {
                    id: accCol; width: parent.width

                    // Simkl
                    Item {
                        width: accCol.width; height: Math.max(68, skInfo.implicitHeight + 24)
                        Image { id: skLogo; x: 14; y: skHelp.visible ? 16 : (parent.height - height) / 2; width: 38; height: 38; source: "icons/simkl_logo.png"; smooth: true; mipmap: true }
                        Column {
                            id: skInfo
                            anchors { left: skLogo.right; leftMargin: 12; right: skAct.left; rightMargin: 12; verticalCenter: parent.verticalCenter }
                            spacing: 6
                            Text { text: "Simkl"; color: wiz.text1; font.pixelSize: 14; font.weight: Font.DemiBold }
                            Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 12; textFormat: Text.StyledText; linkColor: wiz.accent
                                onLinkActivated: (l) => Qt.openUrlExternally(l)
                                HoverHandler { cursorShape: parent.hoveredLink ? Qt.PointingHandCursor : Qt.ArrowCursor }
                                color: simkl.state === "error" && !simkl.connected ? "#E8A0A0" : wiz.text3
                                text: simkl.connected ? "Marks what you watch as watched at " + (settings.values.skPct || 75) + "%" + (simkl.user ? " · " + simkl.user : "")
                                    : simkl.pin !== "" ? "Type this code at " + simkl.pinUrl.replace("https://", "") + ". This connects by itself."
                                    : simkl.state === "error" && simkl.message ? simkl.message
                                    : skCid.ask ? "Paste a free Simkl app ID from <a href=\"https://simkl.com/settings/developer/new\" style=\"color:#F59A23;text-decoration:none\">simkl.com/settings/developer/new</a> (type “TV, devices &amp; command line”)."
                                    : "Marks what you watch as watched at " + (settings.values.skPct || 75) + "%" }
                            Row {
                                visible: skCid.ask || simkl.pin !== ""
                                spacing: 8
                                TextField {
                                    id: skCid
                                    property bool on: false
                                    readonly property bool ask: on && !simkl.connected && simkl.pin === ""
                                    visible: ask
                                    width: 220; height: 34; text: settings.values.skClient || ""
                                    placeholderText: "Simkl client ID"; placeholderTextColor: "#5E5E66"; selectByMouse: true
                                    color: wiz.text1; font.pixelSize: 13; leftPadding: 10
                                    background: Rectangle { radius: 8; color: "#1C1C22"; border.color: skCid.activeFocus ? wiz.accent : "#34343C" }
                                    onAccepted: skGo.clicked()
                                }
                                WButton { id: skGo; visible: skCid.ask; primary: true; implicitHeight: 34; text: "Connect"; enabled: skCid.text.trim() !== ""
                                    onClicked: { settings.set("skClient", skCid.text.trim()); settings.save(); skCid.on = false; skHelp.open = false; simkl.connectAccount() } }
                                WButton { visible: skCid.ask; implicitHeight: 34; leftPadding: 12; rightPadding: 12; text: skHelp.open ? "Hide help" : "How?"
                                    onClicked: skHelp.open = !skHelp.open }
                                Rectangle { visible: simkl.pin !== ""; height: 34; width: pinT.implicitWidth + 20; radius: 8; color: "#26262C"; border.color: "#3A3A42"
                                    Text { id: pinT; anchors.centerIn: parent; text: simkl.pin; color: wiz.text1; font.pixelSize: 18; font.weight: Font.Bold; font.letterSpacing: 2; font.family: "Consolas" } }
                                WButton { visible: simkl.pin !== ""; implicitHeight: 34; text: "Open page"; onClicked: Qt.openUrlExternally(simkl.pinLink) }
                            }
                            SimklHelp { id: skHelp; property bool open: false; visible: open && skCid.ask; width: parent.width; accent: wiz.accent }
                        }
                        Item {
                            id: skAct
                            anchors { right: parent.right; rightMargin: 14; verticalCenter: parent.verticalCenter }
                            width: skCid.ask ? 0 : 200; height: 40
                            WButton { anchors.right: parent.right; visible: !simkl.connected && simkl.pin === "" && simkl.state !== "waiting" && !skCid.ask; text: "Connect"
                                onClicked: { if (!simkl.hasClient) { skCid.on = true; skCid.forceActiveFocus() } else simkl.connectAccount() } }
                            Row { anchors.right: parent.right; visible: !simkl.connected && (simkl.pin !== "" || simkl.state === "waiting"); spacing: 8; anchors.verticalCenter: parent.verticalCenter
                                Spinner { anchors.verticalCenter: parent.verticalCenter }
                                Text { anchors.verticalCenter: parent.verticalCenter; text: "Waiting for simkl.com…"; color: "#C8C8D0"; font.pixelSize: 13 } }
                            Row { anchors.right: parent.right; visible: simkl.connected; spacing: 6; anchors.verticalCenter: parent.verticalCenter
                                Image { source: "icons/check_green.svg"; sourceSize: Qt.size(16, 16); anchors.verticalCenter: parent.verticalCenter }
                                Text { text: "Connected"; color: "#5BD69A"; font.pixelSize: 13; font.weight: Font.DemiBold; anchors.verticalCenter: parent.verticalCenter } }
                        }
                        RowLine {}
                    }

                    // MyAnimeList
                    Item {
                        width: accCol.width; height: Math.max(68, malInfo.implicitHeight + 24)
                        Image { id: malLogo; x: 14; y: malHelp.visible ? 16 : (parent.height - height) / 2; width: 38; height: 38; source: "icons/mal_logo.png"; smooth: true; mipmap: true }
                        Column {
                            id: malInfo
                            anchors { left: malLogo.right; leftMargin: 12; right: malAct.left; rightMargin: 12; verticalCenter: parent.verticalCenter }
                            spacing: 6
                            Text { text: "MyAnimeList"; color: wiz.text1; font.pixelSize: 14; font.weight: Font.DemiBold }
                            Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 12; textFormat: Text.StyledText; linkColor: wiz.accent
                                onLinkActivated: (l) => Qt.openUrlExternally(l)
                                HoverHandler { cursorShape: parent.hoveredLink ? Qt.PointingHandCursor : Qt.ArrowCursor }
                                color: mal.state === "error" && !mal.active ? "#E8A0A0" : wiz.text3
                                text: mal.active ? "Keeps track of your anime" + (mal.user ? " · " + mal.user : "")
                                    : mal.state === "waiting" ? "Press Allow on the page that opened in your browser. This connects by itself."
                                    : mal.state === "error" && mal.message ? mal.message
                                    : malCid.ask ? "Paste a free client ID from <a href=\"https://myanimelist.net/apiconfig\" style=\"color:#F59A23;text-decoration:none\">myanimelist.net/apiconfig</a>."
                                    : "For your anime. Movies and TV shows stay on Simkl" }
                            Row {
                                visible: malCid.ask
                                spacing: 8
                                TextField {
                                    id: malCid
                                    property bool on: false
                                    readonly property bool ask: on && !mal.active && mal.state !== "waiting"
                                    visible: ask
                                    width: 220; height: 34; text: settings.values.malClient || ""
                                    placeholderText: "MyAnimeList client ID"; placeholderTextColor: "#5E5E66"; selectByMouse: true
                                    color: wiz.text1; font.pixelSize: 13; leftPadding: 10
                                    background: Rectangle { radius: 8; color: "#1C1C22"; border.color: malCid.activeFocus ? wiz.accent : "#34343C" }
                                    onAccepted: malGo.clicked()
                                }
                                WButton { id: malGo; primary: true; implicitHeight: 34; text: "Connect"; enabled: malCid.text.trim() !== ""
                                    onClicked: { settings.set("malClient", malCid.text.trim()); settings.save(); malHelp.open = false; mal.connectAccount() } }
                                WButton { implicitHeight: 34; leftPadding: 12; rightPadding: 12; text: malHelp.open ? "Hide help" : "How?"
                                    onClicked: malHelp.open = !malHelp.open }
                            }
                            MalHelp { id: malHelp; property bool open: false; visible: open && malCid.ask; width: parent.width; accent: wiz.accent }
                        }
                        Item {
                            id: malAct
                            anchors { right: parent.right; rightMargin: 14; verticalCenter: parent.verticalCenter }
                            width: malCid.ask ? 0 : 200; height: 40
                            WButton { anchors.right: parent.right; visible: !mal.active && mal.state !== "waiting" && !malCid.ask; text: "Connect"
                                onClicked: { if (!mal.hasClient) { malCid.on = true; malCid.forceActiveFocus() } else { malCid.on = true; mal.connectAccount() } } }
                            Row { anchors.right: parent.right; visible: mal.state === "waiting"; spacing: 8; anchors.verticalCenter: parent.verticalCenter
                                Spinner { anchors.verticalCenter: parent.verticalCenter }
                                WButton { implicitHeight: 34; leftPadding: 12; rightPadding: 12; text: "Cancel"; onClicked: mal.cancelConnect() } }
                            Row { anchors.right: parent.right; visible: mal.active && mal.state !== "waiting"; spacing: 6; anchors.verticalCenter: parent.verticalCenter
                                Image { source: "icons/check_green.svg"; sourceSize: Qt.size(16, 16); anchors.verticalCenter: parent.verticalCenter }
                                Text { text: "Connected"; color: "#5BD69A"; font.pixelSize: 13; font.weight: Font.DemiBold; anchors.verticalCenter: parent.verticalCenter } }
                        }
                        RowLine { visible: !skHelp.visible && !malHelp.visible }
                    }

                    // SubSource
                    Item {
                        visible: !skHelp.visible && !malHelp.visible      // room for the help
                        width: accCol.width; height: Math.max(68, ssInfo.implicitHeight + 24)
                        Image { id: ssLogo; x: 14; anchors.verticalCenter: parent.verticalCenter; width: 38; height: 38; source: "icons/subsource_logo.png"; smooth: true; mipmap: true }
                        Column {
                            id: ssInfo
                            anchors { left: ssLogo.right; leftMargin: 12; right: ssAct.left; rightMargin: 12; verticalCenter: parent.verticalCenter }
                            spacing: 6
                            Text { text: "SubSource"; color: wiz.text1; font.pixelSize: 14; font.weight: Font.DemiBold }
                            Text { width: parent.width; wrapMode: Text.WordWrap; color: wiz.text3; font.pixelSize: 12; textFormat: Text.StyledText; linkColor: wiz.accent
                                onLinkActivated: (l) => Qt.openUrlExternally(l)
                                HoverHandler { cursorShape: parent.hoveredLink ? Qt.PointingHandCursor : Qt.ArrowCursor }
                                text: ssKey.ask ? "Paste your API key from <a href=\"https://subsource.net/dashboard/api\" style=\"color:#F59A23;text-decoration:none\">subsource.net/dashboard/api</a>. It stays on this computer."
                                                    : "Finds and syncs subtitles automatically" }
                            Row {
                                visible: ssKey.ask
                                spacing: 8
                                TextField {
                                    id: ssKey
                                    property bool on: false
                                    readonly property bool ask: on && !wiz.ssOn
                                    visible: ask
                                    width: 220; height: 34; placeholderText: "Paste your API key"; placeholderTextColor: "#5E5E66"; selectByMouse: true
                                    color: wiz.text1; font.pixelSize: 13; leftPadding: 10; echoMode: TextInput.Password
                                    background: Rectangle { radius: 8; color: "#1C1C22"; border.color: ssKey.activeFocus ? wiz.accent : "#34343C" }
                                    onAccepted: ssGo.clicked()
                                }
                                WButton { id: ssGo; primary: true; implicitHeight: 34; text: "Save"; enabled: ssKey.text.trim() !== ""
                                    onClicked: { settings.set("ssKey", ssKey.text.trim()); settings.save(); ssKey.on = false } }
                            }
                        }
                        Item {
                            id: ssAct
                            anchors { right: parent.right; rightMargin: 14; verticalCenter: parent.verticalCenter }
                            width: 200; height: 40
                            WButton { anchors.right: parent.right; visible: !wiz.ssOn && !ssKey.ask; text: "Connect"; onClicked: { ssKey.on = true; ssKey.forceActiveFocus() } }
                            Row { anchors.right: parent.right; visible: wiz.ssOn; spacing: 6; anchors.verticalCenter: parent.verticalCenter
                                Image { source: "icons/check_green.svg"; sourceSize: Qt.size(16, 16); anchors.verticalCenter: parent.verticalCenter }
                                Text { text: "Connected"; color: "#5BD69A"; font.pixelSize: 13; font.weight: Font.DemiBold; anchors.verticalCenter: parent.verticalCenter } }
                        }
                        RowLine {}
                    }

                    // Syncplay (watch together)
                    Item {
                        visible: !skHelp.visible && !malHelp.visible      // room for the help
                        width: accCol.width; height: 68
                        Image { id: wtLogo; x: 14; anchors.verticalCenter: parent.verticalCenter; width: 38; height: 38; source: "icons/syncplay_logo.png"; smooth: true; mipmap: true }
                        Column {
                            anchors { left: wtLogo.right; leftMargin: 12; right: wtAct.left; rightMargin: 12; verticalCenter: parent.verticalCenter }
                            spacing: 2
                            Text { text: "Syncplay"; color: wiz.text1; font.pixelSize: 14; font.weight: Font.DemiBold }
                            Text { width: parent.width; elide: Text.ElideRight; font.pixelSize: 12
                                color: together.checkState === "fail" ? "#E8A0A0" : wiz.text3
                                text: together.checkState === "fail" ? "Couldn’t reach " + (settings.values.spServer || "syncplay.pl:8995") + ". Try again later in Settings."
                                    : "Watch together on syncplay" }
                        }
                        Item {
                            id: wtAct
                            anchors { right: parent.right; rightMargin: 14; verticalCenter: parent.verticalCenter }
                            width: 200; height: 40
                            WButton { anchors.right: parent.right; visible: together.checkState === "idle" || together.checkState === "fail"; text: together.checkState === "fail" ? "Try again" : "Turn on"
                                onClicked: together.checkServer() }
                            Row { anchors.right: parent.right; visible: together.checkState === "busy"; spacing: 8; anchors.verticalCenter: parent.verticalCenter
                                Spinner { anchors.verticalCenter: parent.verticalCenter }
                                Text { anchors.verticalCenter: parent.verticalCenter; text: "Checking server…"; color: "#C8C8D0"; font.pixelSize: 13 } }
                            Row { anchors.right: parent.right; visible: together.checkState === "ok"; spacing: 6; anchors.verticalCenter: parent.verticalCenter
                                Image { source: "icons/check_green.svg"; sourceSize: Qt.size(16, 16); anchors.verticalCenter: parent.verticalCenter }
                                Text { text: "Connected"; color: "#5BD69A"; font.pixelSize: 13; font.weight: Font.DemiBold; anchors.verticalCenter: parent.verticalCenter } }
                        }
                    }
                }
            }
            Note { text: "All optional. You can connect any of these later in Settings → Accounts." }
        }

        // ---- done: summary
        Box {
            visible: wiz.cur === "done"
            width: parent.width; height: sumCol.implicitHeight + 32
            Column {
                id: sumCol
                x: 18; y: 16; width: parent.width - 36; spacing: 8
                Repeater {
                    model: [
                        { k: "Name", v: wiz.name || "—" },
                        { k: "Library", v: (settings.values.libPath || "—") + (settings.values.libPath ? " · " + (library.scanning ? "still scanning" : (library.counts.tv + library.counts.movies + library.counts.anime) + " titles") : "") },
                        { k: "Audio", v: "Anime: " + settings.values.audAnime + " · Others: " + settings.values.audOther },
                        { k: "Subtitles", v: settings.values.subLang },
                        { k: "Sound", v: wiz.deviceName() },
                        { k: "Accounts", v: wiz.connectedNames.length ? wiz.connectedNames.join(", ") : "None yet" }
                    ]
                    Row {
                        spacing: 12
                        Text { width: 150; text: modelData.k; color: wiz.text3; font.pixelSize: 14 }
                        Text { width: sumCol.width - 162; text: modelData.v; color: wiz.text1; font.pixelSize: 14; elide: Text.ElideMiddle }
                    }
                }
            }
        }

        // ---- footer
        Item {
            width: parent.width; height: 46
            WButton { anchors.bottom: parent.bottom; visible: wiz.step > 0; text: "Back"; onClicked: { simkl.cancelConnect(); mal.cancelConnect(); wiz.go(wiz.step - 1) } }
            Row {
                anchors { right: parent.right; bottom: parent.bottom }
                spacing: 10
                Button {
                    id: skip
                    visible: wiz.cur === "accounts" && wiz.connectedNames.length === 0
                    focusPolicy: Qt.NoFocus; implicitHeight: 40
                    contentItem: Text { text: "Skip for now"; color: skip.hovered ? wiz.text1 : wiz.text2; font.pixelSize: 14; verticalAlignment: Text.AlignVCenter }
                    background: Item { implicitWidth: 100 }
                    onClicked: { simkl.cancelConnect(); mal.cancelConnect(); wiz.next() }
                }
                WButton { primary: true; enabled: !wiz.nextDisabled; text: wiz.cur === "done" ? "Open my library" : "Continue"; onClicked: wiz.next() }
            }
        }
    }

    function deviceName() {
        var d = settings.values.device || "auto", l = player ? player.audioDevices : []
        for (var i = 0; i < l.length; i++) if (l[i].id === d) return l[i].name
        return "Autoselect device"
    }

    // ------------------------------------------------------------ "Hello"
    Rectangle {
        anchors.fill: parent
        color: "#0B0B0E"
        visible: opacity > 0
        opacity: wiz.hello ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: 500 } }
        Column {
            id: helloCol
            anchors.centerIn: parent
            spacing: 10
            property bool shown: false
            opacity: shown ? 1 : 0
            transform: Translate { y: helloCol.shown ? 0 : 10; Behavior on y { NumberAnimation { duration: 600; easing.type: Easing.OutCubic } } }
            Behavior on opacity { NumberAnimation { duration: 600 } }
            Text { anchors.horizontalCenter: parent.horizontalCenter; text: "Hello"; color: wiz.text1; font.pixelSize: 72; font.weight: Font.Bold }
            Text { anchors.horizontalCenter: parent.horizontalCenter; text: "Let’s get your player set up."; color: wiz.text2; font.pixelSize: 18; font.weight: Font.Medium }
        }
        MouseArea { anchors.fill: parent; enabled: wiz.hello; onClicked: { helloCol.shown = false; wiz.hello = false } }
    }
    Timer { running: true; interval: 80; onTriggered: helloCol.shown = true }
    Timer { running: true; interval: 1900; onTriggered: helloCol.shown = false }
    Timer { running: true; interval: 2550; onTriggered: { wiz.hello = false; nameField.forceActiveFocus() } }
}
