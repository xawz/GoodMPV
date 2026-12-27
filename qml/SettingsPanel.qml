import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Dialogs
import QtQuick.Shapes

// Settings overlay. Every change applies to the player immediately.
// Cancel puts back what you had when you opened it; Apply / Done save to disk.
Item {
    id: root
    objectName: "shortcutSettingsPanel"
    anchors.fill: parent
    signal closed()
    signal renameReviewRequested()

    property color accent: settings.values.accent || "#F59A23"
    readonly property color card: "#17171C"
    readonly property color panel: "#1E1E24"
    readonly property color line: "#2A2A32"
    readonly property color text1: "#F2F2F4"
    readonly property color text2: "#8E8E98"

    property string tab: "general"
    property string query: ""
    property bool dirty: false
    property var vals: settings.values

    Connections { target: settings; function onChanged() { root.dirty = settings.dirty() } }
    Component.onCompleted: { settings.begin(); dirty = false; forceActiveFocus() }
    Keys.onEscapePressed: {
        if (capturing !== "") stopCapture()
        else finish()
    }
    // zoom keys (Settings → Shortcuts → Zoom) work here too and zoom this window
    function hasKey(action, name) {
        var l = vals[action]
        if (!l) return false
        for (var i = 0; i < l.length; i++) if (l[i] === name) return true
        return false
    }
    Keys.onPressed: (e) => {
        var n = settings.keyName(e.key, e.modifiers)
        if (n === "") return
        if (hasKey("kLibIn", n)) { zoomBy(1); e.accepted = true }
        else if (hasKey("kLibOut", n)) { zoomBy(-1); e.accepted = true }
        else if (hasKey("kLibReset", n)) { zoomBy(0); e.accepted = true }
    }
    readonly property real zoom: Math.max(0.5, Math.min(2, (parseInt(String(vals.setZoom || "100")) || 100) / 100))
    property double lastWheel: 0
    signal zoomNote(string m)
    function zoomBy(d) {
        var steps = [50, 67, 75, 80, 90, 100, 110, 125, 150, 175, 200]
        var i = steps.indexOf(Math.round(zoom * 100)); if (i < 0) i = steps.indexOf(100)
        var n = d === 0 ? 100 : steps[Math.max(0, Math.min(steps.length - 1, i + d))]
        settings.setKeep("setZoom", n + "%")          // kept even if you press Cancel
        zoomNote("Settings " + n + "%")
    }

    // ------------------------------------------------------------ shortcut editing
    property string capturing: ""          // the shortcut row waiting for a key
    property string keyNote: ""
    property string lastKeyRow: ""
    function keyList(v) {                  // a list from Python as a plain JS array of names
        var out = []
        if (!v || typeof v === "string") return out
        for (var i = 0; i < v.length; i++) out.push(String(v[i]))
        return out
    }
    function scrollTo(y) { flick.contentY = Math.max(0, Math.min(y, flick.contentHeight - flick.height)) }
    function startCapture(a) { keyNote = ""; capMouse.held = 0; capturing = a; capKeys.forceActiveFocus() }
    function stopCapture() { capturing = ""; root.forceActiveFocus() }
    function takeKey(name) {
        var a = capturing
        lastKeyRow = a
        stopCapture()
        if (a === "" || name === "") return
        if (a === "kZoom" && name.indexOf("Mouse") + name.indexOf("Wheel") > -2) { say("This one needs a key you can hold."); return }
        if (["kLibIn", "kLibOut", "kLibReset"].indexOf(a) >= 0 && name.indexOf("Wheel") >= 0) { say("Scrolling shortcuts work over the video. Here, Ctrl and the wheel already zooms."); return }
        if (["kLibIn", "kLibOut", "kLibReset"].indexOf(a) >= 0 && (name === "MouseLeft" || name === "MouseRight")) { say("Mouse click shortcuts work over the video."); return }
        var other = settings.bindKey(a, name)
        keyNote = other !== "" ? settings.keyLabel(name) + " is also on " + other + ". Remove one of the red ones." : ""
        if (keyNote !== "") noteT.restart()
    }
    function say(m) { keyNote = m; noteT.restart() }
    Timer { id: noteT; interval: 6000; onTriggered: root.keyNote = "" }
    Item {
        id: capKeys
        Keys.onPressed: (e) => {
            e.accepted = true
            if (e.key === Qt.Key_Escape && e.modifiers === Qt.NoModifier) { root.stopCapture(); return }
            var n = settings.keyName(e.key, e.modifiers)
            if (n !== "") root.takeKey(n)
        }
    }
    MouseArea {                            // while waiting: a button or scrolling becomes the shortcut
        id: capMouse
        anchors.fill: parent; z: 1000
        property int held: 0               // left / right held down: the scroll that follows goes with it
        property real downX: 0
        property real downY: 0
        property bool invalidClick: false
        onPositionChanged: (m) => {
            if (held && Math.abs(m.x - downX) + Math.abs(m.y - downY) >= 6) invalidClick = true
        }
        // stays a moment after the first notch, so the rest of the scroll doesn't move the list
        visible: root.capturing !== "" || pressed || capWheel.running
        Timer { id: capWheel; interval: 400 }
        acceptedButtons: Qt.AllButtons
        // Only record a plain click on release; a wheel event first records the chord instead.
        onReleased: (m) => {
            var wasHeld = (held & m.button) !== 0
            held &= ~m.button
            if (root.capturing === "") return
            if (wasHeld && !held && !invalidClick && !host.clickScrolled(m.button) && Math.abs(m.x - downX) + Math.abs(m.y - downY) < 6)
                root.takeKey(m.button === Qt.RightButton ? "MouseRight" : "MouseLeft")
            else root.stopCapture()
        }
        onCanceled: { held = 0; invalidClick = true }
        onPressed: (m) => {
            if (root.capturing === "") return
            if (m.button === Qt.LeftButton || m.button === Qt.RightButton) {
                invalidClick = held !== 0
                if (!held) { downX = m.x; downY = m.y }
                held |= m.button
            }
            else if (m.button === Qt.BackButton) root.takeKey("MouseBack")
            else if (m.button === Qt.ForwardButton) root.takeKey("MouseForward")
            else if (m.button === Qt.MiddleButton) root.takeKey("MouseMiddle")
            else root.stopCapture()
        }
        onWheel: (w) => {
            w.accepted = true
            var d = w.angleDelta.y || w.angleDelta.x || w.pixelDelta.y || w.pixelDelta.x
            capWheel.restart()
            if (d !== 0 && root.capturing !== "") root.takeKey(settings.wheelName(held, w.modifiers, d > 0))
        }
    }

    function customServer(v) { return String(v || "") !== "" && ["syncplay.pl:8999", "syncplay.pl:8998", "syncplay.pl:8997", "syncplay.pl:8996", "syncplay.pl:8995"].indexOf(String(v)) < 0 }
    function finish() { settings.done(); closed() }
    function cancel() { settings.cancel(); closed() }

    // rows to show: one tab, or search results across all tabs
    readonly property var shown: {
        var m = settings.model, q = query.trim().toLowerCase(), out = []
        for (var i = 0; i < m.length; i++) {
            var t = m[i]
            if (q === "" && t.id !== tab) continue
            for (var j = 0; j < t.groups.length; j++) {
                var g = t.groups[j], rows = []
                for (var k = 0; k < g.rows.length; k++) {
                    var r = g.rows[k]
                    if (q === "" || r.label.toLowerCase().indexOf(q) >= 0 || (r.help || "").toLowerCase().indexOf(q) >= 0)
                        rows.push(r)
                }
                // This is a review action, not a stored setting. Keep it in
                // Library / Folder and searchable without saving fake values.
                if (t.id === "library" && g.title === "Folder") {
                    var review = {key:"rescanRename", type:"action", label:"Rescan & Rename",
                                  help:"Review unidentified video files, select exact Simkl titles and confirm filename changes.",
                                  opts:"Review files"}
                    if (q === "" || review.label.toLowerCase().indexOf(q) >= 0 || review.help.toLowerCase().indexOf(q) >= 0)
                        rows.push(review)
                }
                if (rows.length) out.push({ title: q === "" ? g.title : t.label + " · " + g.title, note: q === "" ? g.note : "", rows: rows })
            }
        }
        return out
    }
    readonly property string tabLabel: {
        var m = settings.model
        for (var i = 0; i < m.length; i++) if (m[i].id === tab) return m[i].label
        return ""
    }

    // dim the video, click outside = keep changes and close
    Rectangle { anchors.fill: parent; color: "#99000000" }
    // the backdrop: nothing behind Settings reacts, not even to hovering (poster names, highlights)
    MouseArea { anchors.fill: parent; hoverEnabled: true; acceptedButtons: Qt.AllButtons; onClicked: root.finish(); onWheel: (w) => w.accepted = true }
    MouseArea {                                    // Ctrl + mouse wheel anywhere: zoom Settings
        anchors.fill: parent; z: 2000; acceptedButtons: Qt.NoButton
        onWheel: (w) => {
            if (!(w.modifiers & Qt.ControlModifier)) { w.accepted = false; return }
            var now = Date.now()
            if (now - root.lastWheel > 120) { root.zoomBy(w.angleDelta.y > 0 ? 1 : -1); root.lastWheel = now }
            w.accepted = true
        }
    }

    Rectangle {
        id: box
        width: Math.min((parent.width - 48) / root.zoom, 980)
        height: Math.min((parent.height - 48) / root.zoom, 640)
        anchors.centerIn: parent
        scale: root.zoom
        radius: 14
        color: root.card
        border.color: "#26262E"
        MouseArea { anchors.fill: parent; hoverEnabled: true; acceptedButtons: Qt.AllButtons; onWheel: (w) => w.accepted = true }

        // ---------------------------------------------------------------- header
        Item {
            id: header
            anchors { left: parent.left; right: parent.right; top: parent.top }
            height: 56
            Text { x: 20; anchors.verticalCenter: parent.verticalCenter; text: "Settings"; color: root.text1; font.pixelSize: 17; font.weight: Font.DemiBold }
            Rectangle {
                anchors.centerIn: parent
                width: Math.min(360, box.width - 320); height: 34; radius: 8
                color: "#222228"; border.color: search.activeFocus ? root.accent : "#30303A"
                Text { x: 12; anchors.verticalCenter: parent.verticalCenter; text: "⌕"; color: root.text2; font.pixelSize: 15 }
                TextField {
                    id: search
                    anchors { fill: parent; leftMargin: 30; rightMargin: 8 }
                    placeholderText: "Search all settings"
                    placeholderTextColor: "#6E6E78"
                    color: root.text1; font.pixelSize: 13
                    background: null
                    onTextChanged: root.query = text
                    Keys.onEscapePressed: { if (text !== "") text = ""; else root.finish() }
                }
            }
            CloseButton { anchors { right: parent.right; rightMargin: 12; verticalCenter: parent.verticalCenter } onClicked: root.finish() }
            Rectangle { anchors { left: parent.left; right: parent.right; bottom: parent.bottom } height: 1; color: "#24242C" }
        }

        // ---------------------------------------------------------------- sidebar
        Column {
            id: side
            anchors { left: parent.left; top: header.bottom; bottom: footer.top; margins: 10 }
            width: 170
            spacing: 2
            Repeater {
                model: settings.model
                Rectangle {
                    width: side.width; height: 36; radius: 8
                    readonly property bool cur: root.query === "" && root.tab === modelData.id
                    color: cur ? "#2A2A32" : (tabMouse.containsMouse ? "#202026" : "transparent")
                    Shape {
                        x: 12; y: 10; width: 16; height: 16
                        scale: 16 / 24; transformOrigin: Item.TopLeft
                        ShapePath {
                            strokeColor: parent.parent.cur ? root.accent : "#B8B8C0"; strokeWidth: 2; fillColor: "transparent"
                            capStyle: ShapePath.RoundCap; joinStyle: ShapePath.RoundJoin
                            PathSvg { path: modelData.icon }
                        }
                    }
                    Text { x: 40; anchors.verticalCenter: parent.verticalCenter; text: modelData.label; color: root.text1; font.pixelSize: 13; font.weight: parent.cur ? Font.DemiBold : Font.Normal }
                    MouseArea { id: tabMouse; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: { search.text = ""; root.tab = modelData.id; flick.contentY = 0 } }
                }
            }
        }
        Rectangle { anchors { left: side.right; leftMargin: 10; top: header.bottom; bottom: footer.top } width: 1; color: "#24242C" }

        // ---------------------------------------------------------------- content
        Flickable {
            id: flick
            anchors { left: side.right; leftMargin: 11; right: parent.right; top: header.bottom; bottom: footer.top }
            contentHeight: content.implicitHeight + 32
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

            // Plain wheel scrolling: each notch jumps straight 100 px, no animation.
            readonly property real maxY: Math.max(0, contentHeight - height)
            MouseArea {
                anchors.fill: parent
                z: 100
                acceptedButtons: Qt.NoButton
                onWheel: (w) => {
                    var d = (w.pixelDelta.y !== 0 && w.angleDelta.y % 120 !== 0) ? w.pixelDelta.y : w.angleDelta.y / 120 * 100
                    flick.contentY = Math.max(0, Math.min(flick.maxY, flick.contentY - d))
                    w.accepted = true
                }
            }
            Column {
                id: content
                x: 20; y: 16
                width: flick.width - 40
                spacing: 6
                Text { text: root.query === "" ? root.tabLabel : "Results for “" + root.query + "”"; color: root.text1; font.pixelSize: 18; font.weight: Font.DemiBold; bottomPadding: 4 }
                Text { visible: root.query !== "" && root.shown.length === 0; text: "No setting matches that search. Try a simpler word like “subtitle” or “volume”."; color: root.text2; font.pixelSize: 13 }
                // ---- account cards (Accounts tab)
                Column {
                    visible: root.tab === "accounts" && root.query === ""
                    width: content.width; spacing: 6
                    AccountCard {
                        heading: "Simkl"; logo: "icons/simkl_logo.png"
                        title: simkl.connected ? "Connected" + (simkl.user ? " as " + simkl.user : "")
                             : simkl.pin !== "" ? "Enter this code at " + simkl.pinUrl.replace("https://", "")
                             : skEnter.on ? "Paste your Simkl client ID" : "Simkl"
                        body: simkl.connected ? (simkl.syncLine || "Episodes and movies you finish are marked watched automatically.")
                            : simkl.pin !== "" ? "Your browser opened Simkl. Sign in there and type the code. This window connects by itself (waiting…)."
                            : simkl.state === "error" && simkl.message !== "" ? simkl.message
                            : skEnter.on ? "Simkl needs a free app ID: create one at <a href=\"https://simkl.com/settings/developer/new\" style=\"color:#F59A23;text-decoration:none\">simkl.com/settings/developer/new</a> (type “TV, devices &amp; command line”) and paste its Client ID. It stays on this computer."
                            : "Keep track of what you watch. Episodes and movies are marked watched automatically. You sign in on simkl.com, so your password never goes into the player."
                        bodyError: simkl.state === "error" && !simkl.connected && simkl.pin === ""
                        belowOn: skEnter.help && skEnter.on && !simkl.connected && simkl.pin === ""
                        below: Component { SimklHelp { buttonName: "Save"; accent: root.accent } }
                        Row {
                            spacing: 8
                            QtObject { id: skEnter; property bool on: false; property bool opened: false; property bool help: false }
                            Connections { target: simkl; function onChanged() { if (simkl.pin !== "" && !skEnter.opened) { skEnter.opened = true; Qt.openUrlExternally(simkl.pinLink) } if (simkl.pin === "") skEnter.opened = false } }
                            PlainButton { visible: !simkl.connected && simkl.pin === "" && !skEnter.on; primary: true; text: simkl.state === "waiting" ? "Connecting…" : "Connect Simkl"
                                onClicked: { if (!simkl.hasClient) { skEnter.on = true; skCid.text = ""; skCid.forceActiveFocus() } else simkl.connectAccount() } }
                            TextField {
                                id: skCid
                                visible: skEnter.on && !simkl.connected && simkl.pin === ""
                                width: 220; height: 34; placeholderText: "Paste your client ID"; placeholderTextColor: "#5E5E66"
                                color: root.text1; font.pixelSize: 13; leftPadding: 10; selectByMouse: true
                                background: Rectangle { radius: 8; color: "#24242A"; border.color: skCid.activeFocus ? root.accent : "#34343C" }
                                onAccepted: skSave.clicked()
                            }
                            PlainButton { id: skSave; visible: skCid.visible; primary: true; text: "Save"; enabled: skCid.text.trim() !== ""
                                onClicked: { settings.set("skClient", skCid.text.trim()); settings.save(); skEnter.on = false; skEnter.help = false; simkl.connectAccount() } }
                            PlainButton { visible: skCid.visible; text: skEnter.help ? "Hide help" : "How?"; onClicked: skEnter.help = !skEnter.help }
                            PlainButton { visible: skCid.visible; text: "Cancel"; onClicked: { skEnter.on = false; skEnter.help = false } }
                            Rectangle {
                                visible: simkl.pin !== ""
                                height: 38; radius: 8; color: "#26262C"; border.color: "#3A3A42"; width: pinT.implicitWidth + 24
                                Text { id: pinT; anchors.centerIn: parent; text: simkl.pin; color: root.text1; font.pixelSize: 20; font.weight: Font.Bold; font.letterSpacing: 2; font.family: "Consolas" }
                            }
                            PlainButton { visible: simkl.pin !== ""; text: copied.on ? "Copied" : "Copy code"; onClicked: { clip.text = simkl.pin; clip.selectAll(); clip.copy(); copied.on = true } }
                            QtObject { id: copied; property bool on: false }
                            TextEdit { id: clip; visible: false }
                            PlainButton { visible: simkl.pin !== ""; text: "Cancel"; onClicked: { simkl.cancelConnect(); copied.on = false } }
                            PlainButton { visible: simkl.connected; text: "Disconnect"; danger: true; onClicked: simkl.disconnect() }
                        }
                    }
                    AccountCard {
                        heading: "MyAnimeList"; logo: "icons/mal_logo.png"
                        title: mal.expired ? "Sign in again" : mal.active ? "Connected" + (mal.user ? " as " + mal.user : "")
                             : mal.state === "waiting" ? "Allow GoodMPV in your browser"
                             : malEnter.on ? "Paste your client ID" : "MyAnimeList"
                        body: mal.state === "waiting" ? "Your browser opened MyAnimeList. Sign in there and press Allow. This window connects by itself (waiting…)."
                            : mal.state === "error" && mal.message !== "" ? mal.message
                            : mal.expired ? "Your sign-in ran out. What you watch is kept and sent once you sign in again" + (mal.pending > 0 ? " (" + mal.pending + " waiting)." : ".")
                            : mal.active ? (mal.syncLine || "Anime you finish is marked watched automatically") + (simkl.connected ? ". Movies and TV shows go to Simkl." : "")
                            : malEnter.on ? "MyAnimeList needs a free client ID: create one at <a href=\"https://myanimelist.net/apiconfig\" style=\"color:#F59A23;text-decoration:none\">myanimelist.net/apiconfig</a> and paste it here. It stays on this computer."
                            : "Keep track of your anime on MyAnimeList instead of Simkl. Movies and TV shows stay on Simkl. You sign in on myanimelist.net, so your password never goes into the player."
                        bodyError: mal.state === "error"
                        belowOn: malEnter.help && malCid.visible
                        below: Component { MalHelp { buttonName: "Save"; accent: root.accent } }
                        Row {
                            spacing: 8
                            QtObject { id: malEnter; property bool on: false; property bool help: false }
                            PlainButton { visible: mal.state !== "waiting" && (!mal.active || mal.expired) && !malEnter.on; primary: true; text: mal.expired ? "Sign in" : "Connect MyAnimeList"
                                onClicked: { if (!mal.hasClient) { malEnter.on = true; malCid.text = ""; malCid.forceActiveFocus() } else mal.connectAccount() } }
                            PlainButton { visible: mal.state === "error" && !malEnter.on && mal.hasClient && (settings.values.malClient || "") !== ""; text: "Change client ID"
                                onClicked: { malEnter.on = true; malCid.text = settings.values.malClient; malCid.forceActiveFocus() } }
                            TextField {
                                id: malCid
                                visible: malEnter.on && mal.state !== "waiting" && (!mal.active || mal.expired)
                                width: 220; height: 34; placeholderText: "Paste your client ID"; placeholderTextColor: "#5E5E66"
                                color: root.text1; font.pixelSize: 13; leftPadding: 10; selectByMouse: true
                                background: Rectangle { radius: 8; color: "#24242A"; border.color: malCid.activeFocus ? root.accent : "#34343C" }
                                onAccepted: malSave.clicked()
                            }
                            PlainButton { id: malSave; visible: malCid.visible; primary: true; text: "Save"; enabled: malCid.text.trim() !== ""
                                onClicked: { settings.set("malClient", malCid.text.trim()); settings.save(); malEnter.on = false; malEnter.help = false; mal.connectAccount() } }
                            PlainButton { visible: malCid.visible; text: malEnter.help ? "Hide help" : "How?"; onClicked: malEnter.help = !malEnter.help }
                            PlainButton { visible: malCid.visible; text: "Cancel"; onClicked: { malEnter.on = false; malEnter.help = false } }
                            PlainButton { visible: mal.state === "waiting"; text: "Cancel"; onClicked: mal.cancelConnect() }
                            PlainButton { visible: mal.active && mal.state !== "waiting" && !malCid.visible; text: "Disconnect"; danger: true; onClicked: mal.disconnect() }
                        }
                    }
                    AccountCard {
                        heading: "SubSource"; logo: "icons/subsource_logo.png"
                        id: ssCard
                        readonly property bool hasKey: (settings.values.ssKey || "") !== ""
                        title: hasKey ? "Connected" : ssEnter.on ? "Paste your SubSource API key" : "SubSource"
                        body: hasKey ? "Subtitles are found and synced automatically. Options are in Subtitles → SubSource."
                            : ssEnter.on ? "Get your key at <a href=\"https://subsource.net/dashboard/api\" style=\"color:#F59A23;text-decoration:none\">subsource.net/dashboard/api</a>. It stays on this computer."
                            : "Finds subtitles in your languages when a file has none, and syncs their timing to the video."
                        Row {
                            spacing: 8
                            QtObject { id: ssEnter; property bool on: false }
                            PlainButton { visible: !ssCard.hasKey && !ssEnter.on; primary: true; text: "Connect SubSource"
                                onClicked: { ssEnter.on = true; ssKeyF.text = ""; ssKeyF.forceActiveFocus() } }
                            TextField {
                                id: ssKeyF
                                visible: ssEnter.on && !ssCard.hasKey
                                width: 200; height: 34; placeholderText: "Paste your API key"; placeholderTextColor: "#5E5E66"
                                color: root.text1; font.pixelSize: 13; leftPadding: 10; selectByMouse: true; echoMode: TextInput.Password
                                background: Rectangle { radius: 8; color: "#24242A"; border.color: ssKeyF.activeFocus ? root.accent : "#34343C" }
                                onAccepted: ssSaveB.clicked()
                            }
                            PlainButton { id: ssSaveB; visible: ssKeyF.visible; primary: true; text: "Save"; enabled: ssKeyF.text.trim() !== ""
                                onClicked: { settings.set("ssKey", ssKeyF.text.trim()); settings.save(); ssEnter.on = false } }
                            PlainButton { visible: ssKeyF.visible; text: "Cancel"; onClicked: ssEnter.on = false }
                            PlainButton { visible: ssCard.hasKey; text: "Disconnect"; danger: true; onClicked: { settings.set("ssKey", ""); settings.save() } }
                        }
                    }
                }
                Repeater {
                    model: root.shown
                    Column {
                        width: content.width
                        spacing: 6
                        topPadding: 8
                        Text { text: modelData.title; color: root.text2; font.pixelSize: 11; font.weight: Font.DemiBold; font.capitalization: Font.AllUppercase; font.letterSpacing: 0.6 }
                        Rectangle {
                            width: parent.width
                            height: rowsCol.implicitHeight
                            radius: 10; color: root.panel; border.color: root.line
                            Column {
                                id: rowsCol
                                width: parent.width
                                Repeater {
                                    id: rowsRep
                                    model: modelData.rows
                                    SettingRow { row: modelData; width: rowsCol.width; last: index === rowsRep.count - 1 }
                                }
                            }
                        }
                        Text { visible: modelData.note !== ""; width: parent.width; text: modelData.note; color: root.text2; font.pixelSize: 12; wrapMode: Text.WordWrap }
                        Text { visible: root.keyNote !== "" && modelData.rows.some(function (r) { return r.key === root.lastKeyRow })
                               width: parent.width; text: root.keyNote; color: root.accent; font.pixelSize: 12; wrapMode: Text.WordWrap }
                    }
                }
            }
        }

        // ---------------------------------------------------------------- footer
        Item {
            id: footer
            anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
            height: 60
            Rectangle { anchors { left: parent.left; right: parent.right; top: parent.top } height: 1; color: "#24242C" }
            PlainButton { x: 14; anchors.verticalCenter: parent.verticalCenter; text: "Reset this tab"; flat: true; visible: root.query === ""; onClicked: settings.resetTab(root.tab) }
            Row {
                anchors { right: parent.right; rightMargin: 14; verticalCenter: parent.verticalCenter }
                spacing: 8
                PlainButton { text: "Cancel"; onClicked: root.cancel() }
                PlainButton { text: "Apply"; enabled: root.dirty; onClicked: { settings.apply(); root.dirty = false } }
                PlainButton { text: "Done"; primary: true; onClicked: root.finish() }
            }
        }
    }

    // ==================================================================== pieces
    component CloseButton: Button {
        id: cb
        implicitWidth: 32; implicitHeight: 32; padding: 0; focusPolicy: Qt.NoFocus
        contentItem: Text { text: "✕"; color: "#C8C8D0"; font.pixelSize: 14; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
        background: Rectangle { radius: 8; color: cb.hovered ? "#2A2A32" : "transparent" }
    }
    component PlainButton: Button {
        id: pb
        property bool primary: false
        property bool danger: false
        focusPolicy: Qt.NoFocus
        implicitHeight: 34
        leftPadding: 16; rightPadding: 16
        contentItem: Text {
            text: pb.text; font.pixelSize: 13; font.weight: pb.primary ? Font.DemiBold : Font.Medium
            color: pb.primary ? "#141418" : pb.danger ? "#FF8A8A" : (pb.enabled ? root.text1 : "#5E5E66")
            horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
        }
        background: Rectangle {
            radius: 8
            color: pb.primary ? (pb.hovered ? Qt.lighter(root.accent, 1.1) : root.accent)
                              : (pb.flat ? (pb.hovered ? "#24242A" : "transparent") : (pb.hovered && pb.enabled ? "#2E2E36" : "#26262C"))
            border.color: pb.primary || pb.flat ? "transparent" : pb.danger ? "#5A2E33" : "#34343C"
        }
    }

    component AccountCard: Column {
        id: ac
        property string heading: ""
        property string logo: ""
        property string title: ""
        property string body: ""
        property bool bodyError: false
        default property alias actions: actRow.data
        property Component below: null       // optional extra box under the card (e.g. a tutorial)
        property bool belowOn: false
        width: parent ? parent.width : 0
        spacing: 6; topPadding: 8
        Text { text: ac.heading; color: root.text2; font.pixelSize: 11; font.weight: Font.DemiBold; font.capitalization: Font.AllUppercase; font.letterSpacing: 0.6 }
        Rectangle {
            width: parent.width; height: Math.max(76, info.implicitHeight + 32, actRow.implicitHeight + 32); radius: 12
            color: "transparent"; border.color: "#26262C"
            Image {
                id: logo
                x: 16; anchors.verticalCenter: parent.verticalCenter; width: 44; height: 44
                source: ac.logo; smooth: true; mipmap: true
            }
            Column {
                id: info
                anchors { left: logo.right; leftMargin: 16; right: actRow.left; rightMargin: 16; verticalCenter: parent.verticalCenter }
                spacing: 3
                Text { width: parent.width; text: ac.title; color: root.text1; font.pixelSize: 14; font.weight: Font.DemiBold; wrapMode: Text.WordWrap }
                Text { width: parent.width; text: ac.body; color: ac.bodyError ? "#E8A0A0" : root.text2; font.pixelSize: 12; wrapMode: Text.WordWrap; lineHeight: 1.15
                    textFormat: Text.StyledText; linkColor: root.accent; onLinkActivated: (l) => Qt.openUrlExternally(l)
                    HoverHandler { cursorShape: parent.hoveredLink ? Qt.PointingHandCursor : Qt.ArrowCursor } }
            }
            Item {
                id: actRow
                anchors { right: parent.right; rightMargin: 16; verticalCenter: parent.verticalCenter }
                implicitWidth: childrenRect.width; implicitHeight: childrenRect.height
                width: implicitWidth; height: implicitHeight
            }
        }
        Loader { active: ac.below !== null && ac.belowOn; visible: active; width: parent.width; sourceComponent: ac.below }
    }

    component SettingRow: Item {
        id: sr
        property var row
        property bool last: false
        readonly property var value: root.vals[row.key]
        implicitHeight: row.type === "layoutpick" ? (ctl.item ? ctl.item.implicitHeight + 54 : 280) : row.type === "text" ? 104 : row.type === "order" ? 150 : row.type === "server" && root.customServer(sr.value) ? 96
                        : row.type === "key" && ctl.item ? Math.max(54, ctl.item.height + 28)
                        : (row.type === "simkl" && (simkl.state !== "idle" || !simkl.connected) ? (simkl.pin !== "" ? 112 : 72) : 54)
        height: implicitHeight
        function setv(v) { settings.set(row.key, v) }

        Rectangle { visible: !sr.last; anchors { left: parent.left; right: parent.right; bottom: parent.bottom; leftMargin: 14; rightMargin: 14 } height: 1; color: "#26262E" }
        Row {
            id: labelRow
            x: 16; y: row.type === "text" || row.type === "order" || row.type === "layoutpick" ? 14 : row.type === "server" && root.customServer(sr.value) ? 18 : (sr.height - height) / 2
            spacing: 6
            Text { text: row.label; color: root.text1; font.pixelSize: 13; anchors.verticalCenter: parent.verticalCenter }
            Rectangle {
                width: 15; height: 15; radius: 8; color: "transparent"; border.color: helpMouse.containsMouse ? "#C8C8D0" : "#6E6E78"
                anchors.verticalCenter: parent.verticalCenter
                Text { anchors.centerIn: parent; text: "i"; color: helpMouse.containsMouse ? "#E8E8EC" : "#8E8E98"; font.pixelSize: 10; font.weight: Font.Bold }
                MouseArea { id: helpMouse; anchors.fill: parent; anchors.margins: -4; hoverEnabled: true }
                ToolTip {
                    // Centred over the ⓘ. Width comes from the unwrapped text, capped at 340: a wrapping
                    // Text reports its one-line width, which used to push long help far off to the left.
                    visible: helpMouse.containsMouse
                    delay: 150
                    padding: 10
                    TextMetrics { id: helpTm; font.pixelSize: 12; text: row.help || "" }
                    implicitWidth: Math.min(340, Math.ceil(helpTm.advanceWidth) + 2 * padding + 2)
                    width: implicitWidth
                    x: Math.round((parent.width - width) / 2)
                    y: -height - 8
                    contentItem: Text { text: row.help; color: "#E8E8EC"; font.pixelSize: 12; wrapMode: Text.WordWrap }
                    background: Rectangle { color: "#2A2A32"; radius: 8; border.color: "#3A3A44" }
                }
            }
        }
        Loader {
            id: ctl
            anchors { right: parent.right; rightMargin: 14; left: row.type === "layoutpick" ? parent.left : undefined; leftMargin: 14 }
            y: row.type === "text" || row.type === "layoutpick" ? 40 : row.type === "order" ? 12 : row.type === "server" && root.customServer(sr.value) ? 10 : (sr.height - height) / 2
            sourceComponent: ({ toggle: toggleC, select: selectC, seg: segC, slider: sliderC, swatch: swatchC,
                                path: pathC, text: textC, key: keyC, action: actionC, line: lineC, simkl: simklC,
                                order: orderC, server: serverC, layoutpick: layoutPickC })[row.type]
        }

        Component {
            id: layoutPickC
            LibraryLayoutPicker { width: Math.max(0,sr.width-28); selected: String(sr.value||"simkl"); accent: root.accent; onChosen: (layout)=>sr.setv(layout) }
        }
        Component {
            id: orderC
            Column {
                id: oc
                spacing: 6
                readonly property var items: String(sr.value || "TV shows, Movies, Anime").split(",").map(function (x) { return x.trim() })
                function move(i, d) {
                    var a = items.slice(), j = i + d
                    if (j < 0 || j >= a.length) return
                    var t = a[i]; a[i] = a[j]; a[j] = t
                    sr.setv(a.join(", "))
                }
                Repeater {
                    model: oc.items
                    Rectangle {
                        id: orow
                        readonly property int idx: index
                        width: 280; height: 36; radius: 8; color: "#24242A"; border.color: "#34343C"
                        Text { x: 12; anchors.verticalCenter: parent.verticalCenter; text: (orow.idx + 1) + ".  " + modelData; color: root.text1; font.pixelSize: 13 }
                        Row {
                            anchors { right: parent.right; rightMargin: 4; verticalCenter: parent.verticalCenter }
                            spacing: 2
                            Repeater {
                                model: [-1, 1]
                                Rectangle {
                                    readonly property bool can: modelData < 0 ? orow.idx > 0 : orow.idx < oc.items.length - 1
                                    width: 28; height: 28; radius: 6; color: am.containsMouse && can ? "#34343C" : "transparent"
                                    Text { anchors.centerIn: parent; text: modelData < 0 ? "↑" : "↓"; color: parent.can ? root.text1 : "#4A4A52"; font.pixelSize: 14 }
                                    MouseArea { id: am; anchors.fill: parent; hoverEnabled: true; cursorShape: parent.can ? Qt.PointingHandCursor : Qt.ArrowCursor
                                        onClicked: if (parent.can) oc.move(orow.idx, modelData) }
                                }
                            }
                        }
                    }
                }
            }
        }
        Component {
            id: serverC
            Column {
                spacing: 8
                ComboBox {
                    id: scb
                    width: 280; height: 34; focusPolicy: Qt.NoFocus
                    model: row.opts
                    currentIndex: root.customServer(sr.value) ? row.opts.length - 1 : Math.max(0, row.opts.indexOf(sr.value))
                    onActivated: (i) => { if (i === row.opts.length - 1) { sr.setv("myserver.com:8999"); } else sr.setv(row.opts[i]) }
                    contentItem: Text { leftPadding: 12; rightPadding: 28; text: scb.displayText; color: root.text1; font.pixelSize: 13; verticalAlignment: Text.AlignVCenter }
                    indicator: Text { x: scb.width - 24; anchors.verticalCenter: parent.verticalCenter; text: "⌄"; color: root.text2; font.pixelSize: 14 }
                    background: Rectangle { radius: 8; color: scb.hovered ? "#2A2A32" : "#24242A"; border.color: "#34343C" }
                    delegate: ItemDelegate { width: scb.width; height: 32
                        contentItem: Text { text: modelData; color: root.text1; font.pixelSize: 13; verticalAlignment: Text.AlignVCenter }
                        background: Rectangle { color: parent.hovered ? "#2E2E36" : "transparent"; radius: 6 } }
                    popup.background: Rectangle { color: "#1E1E24"; radius: 10; border.color: "#34343C" }
                }
                TextField {
                    id: addr
                    visible: root.customServer(sr.value)
                    width: 280; height: 34; text: root.customServer(sr.value) ? sr.value : ""
                    placeholderText: "myserver.com:8999"; placeholderTextColor: "#5E5E66"
                    color: root.text1; font.pixelSize: 13; leftPadding: 12; selectByMouse: true
                    background: Rectangle { radius: 8; color: "#24242A"; border.color: addr.activeFocus ? root.accent : "#34343C" }
                    onEditingFinished: if (text.trim() !== "") sr.setv(text.trim())
                }
            }
        }
        Component {
            id: toggleC
            Rectangle {
                width: 38; height: 22; radius: 11
                color: sr.value ? root.accent : "#3A3A44"
                Behavior on color { ColorAnimation { duration: 120 } }
                Rectangle { width: 16; height: 16; radius: 8; y: 3; x: sr.value ? 19 : 3; color: "#FFFFFF"; Behavior on x { NumberAnimation { duration: 120 } } }
                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: sr.setv(!sr.value) }
            }
        }
        Component {
            id: selectC
            ComboBox {
                id: cbx
                objectName: row.key === "libraryLayout" ? "libraryLayoutSetting" : row.key === "libraryMotion" ? "libraryMotionSetting" : ""
                width: 280; height: 34
                focusPolicy: row.key === "libraryLayout" || row.key === "libraryMotion" ? Qt.StrongFocus : Qt.NoFocus
                model: row.opts
                readonly property var ids: row.optIds || row.opts
                currentIndex: Math.max(0, ids.indexOf(sr.value))
                onActivated: (i) => sr.setv(ids[i])
                font.pixelSize: 13
                contentItem: Text { leftPadding: 12; rightPadding: 28; text: cbx.displayText; color: root.text1; font.pixelSize: 13; verticalAlignment: Text.AlignVCenter; elide: Text.ElideRight }
                indicator: Text { x: cbx.width - 24; anchors.verticalCenter: parent.verticalCenter; text: "⌄"; color: root.text2; font.pixelSize: 14 }
                background: Rectangle { radius: 8; color: cbx.hovered ? "#2A2A32" : "#24242A"; border.color: "#34343C" }
                delegate: ItemDelegate {
                    width: cbx.width; height: 32
                    highlighted: cbx.highlightedIndex === index
                    contentItem: Text { text: modelData; color: root.text1; font.pixelSize: 13; font.weight: index === cbx.currentIndex ? Font.DemiBold : Font.Normal; verticalAlignment: Text.AlignVCenter; elide: Text.ElideRight }
                    background: Rectangle { color: parent.highlighted ? "#2E2E36" : "transparent"; radius: 6 }
                }
                popup: Popup {
                    y: cbx.height + 4; width: cbx.width; padding: 4
                    implicitHeight: Math.min(contentItem.implicitHeight + 8, 320)
                    contentItem: ListView { clip: true; implicitHeight: contentHeight; model: cbx.popup.visible ? cbx.delegateModel : null; currentIndex: cbx.highlightedIndex; ScrollIndicator.vertical: ScrollIndicator {} }
                    background: Rectangle { color: "#1E1E24"; radius: 10; border.color: "#34343C" }
                }
            }
        }
        Component {
            id: segC
            Rectangle {
                height: 34; radius: 8; color: "#24242A"; border.color: "#34343C"
                width: segRow.implicitWidth + 6
                Row {
                    id: segRow; x: 3; anchors.verticalCenter: parent.verticalCenter; spacing: 2
                    Repeater {
                        model: row.opts
                        Rectangle {
                            height: 28; radius: 6
                            width: Math.max(56, segT.implicitWidth + 24)
                            color: sr.value === modelData ? "#3A3A44" : (segM.containsMouse ? "#2C2C34" : "transparent")
                            Text { id: segT; anchors.centerIn: parent; text: modelData; color: sr.value === modelData ? root.text1 : "#B8B8C0"; font.pixelSize: 13; font.weight: sr.value === modelData ? Font.DemiBold : Font.Normal }
                            MouseArea { id: segM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: sr.setv(modelData) }
                        }
                    }
                }
            }
        }
        Component {
            id: sliderC
            Row {
                spacing: 12
                Slider {
                    id: sl
                    width: 200; height: 30
                    from: row.opts.min; to: row.opts.max; stepSize: row.opts.step; snapMode: Slider.SnapAlways
                    value: sr.value
                    focusPolicy: Qt.NoFocus
                    onMoved: sr.setv(Math.round(value / row.opts.step) * row.opts.step)
                    background: Rectangle {
                        x: sl.leftPadding; y: sl.topPadding + sl.availableHeight / 2 - 2
                        width: sl.availableWidth; height: 4; radius: 2; color: "#3A3A44"
                        Rectangle { width: sl.visualPosition * parent.width; height: 4; radius: 2; color: root.accent }
                    }
                    handle: Rectangle {
                        x: sl.leftPadding + sl.visualPosition * (sl.availableWidth - width); y: sl.topPadding + sl.availableHeight / 2 - 8
                        width: 16; height: 16; radius: 8; color: "#FFFFFF"
                    }
                }
                Text { width: 64; anchors.verticalCenter: parent.verticalCenter; text: sr.value + row.opts.unit; color: root.text1; font.pixelSize: 13; font.features: { "tnum": 1 } }
            }
        }
        Component {
            id: swatchC
            Row {
                spacing: 10
                Repeater {
                    model: row.opts
                    Rectangle {
                        width: 26; height: 26; radius: 13
                        color: "transparent"
                        border.color: sr.value === modelData ? "#FFFFFF" : "transparent"; border.width: 2
                        Rectangle { anchors.centerIn: parent; width: 18; height: 18; radius: 9; color: modelData; border.color: "#00000040" }
                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: sr.setv(modelData) }
                    }
                }
            }
        }
        Component {
            id: pathC
            Row {
                spacing: 8
                Rectangle {
                    width: 260; height: 34; radius: 8; color: "#24242A"; border.color: "#34343C"
                    Text { anchors { fill: parent; leftMargin: 12; rightMargin: 12 } text: sr.value; color: root.text1; font.pixelSize: 13; verticalAlignment: Text.AlignVCenter; elide: Text.ElideMiddle }
                }
                PlainButton { text: "Browse…"; onClicked: folderDlg.open() }
                FolderDialog {
                    id: folderDlg
                    currentFolder: "file:///" + String(sr.value).replace(/\\/g, "/")
                    onAccepted: sr.setv(decodeURIComponent(String(selectedFolder).replace(/^file:\/{3}/, "")).replace(/\//g, "\\"))
                }
            }
        }
        Component {
            id: textC
            Rectangle {
                width: sr.width - 32; height: 52; radius: 8; color: "#24242A"; border.color: ta.activeFocus ? root.accent : "#34343C"
                ScrollView {
                    anchors.fill: parent
                    TextArea {
                        id: ta
                        text: sr.value
                        placeholderText: "e.g. sub-ass-vsfilter-aspect-compat=no"
                        placeholderTextColor: "#5E5E66"
                        color: root.text1; font.family: "Consolas"; font.pixelSize: 12
                        background: null
                        onEditingFinished: sr.setv(text)
                        onActiveFocusChanged: if (!activeFocus) sr.setv(text)
                    }
                }
            }
        }
        Component {
            id: lineC
            TextField {
                id: lf
                property bool secret: row.key === "spPass" || row.key === "ssKey" || row.key === "skClient"
                property bool reveal: false
                width: 260; height: 34
                text: sr.value || ""
                echoMode: secret && !reveal ? TextInput.Password : TextInput.Normal
                rightPadding: secret ? 36 : 8
                placeholderText: row.key === "name" ? "e.g. Sam" : (row.key === "ssKey" || row.key === "skClient" ? "Paste it here" : "")
                placeholderTextColor: "#5E5E66"
                color: root.text1; font.pixelSize: 13
                selectByMouse: true
                background: Rectangle { radius: 8; color: "#24242A"; border.color: parent.activeFocus ? root.accent : "#34343C" }
                onEditingFinished: sr.setv(text.trim())
                onActiveFocusChanged: if (!activeFocus) sr.setv(text.trim())
                Item {
                    visible: lf.secret
                    width: 32; height: parent.height; anchors.right: parent.right
                    Image { anchors.centerIn: parent; source: lf.reveal ? "icons/eye_off.svg" : "icons/eye.svg"; sourceSize: Qt.size(18, 18); opacity: eyeM.containsMouse ? 1 : 0.7 }
                    MouseArea { id: eyeM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: lf.reveal = !lf.reveal }
                    ToolTip.visible: eyeM.containsMouse; ToolTip.delay: 500; ToolTip.text: lf.reveal ? "Hide" : "Show"
                }
            }
        }
        Component {
            id: simklC
            Column {
                spacing: 6
                width: 300
                // connected
                Row {
                    visible: simkl.connected
                    anchors.right: parent.right; spacing: 10
                    Text { anchors.verticalCenter: parent.verticalCenter; text: "Connected" + (simkl.user ? " as " + simkl.user : ""); color: "#5BD69A"; font.pixelSize: 13 }
                    PlainButton { text: "Disconnect"; onClicked: simkl.disconnect() }
                }
                // not connected
                Row {
                    visible: !simkl.connected && simkl.pin === ""
                    anchors.right: parent.right; spacing: 10
                    PlainButton { text: simkl.state === "waiting" ? "Connecting…" : "Connect Simkl"; enabled: simkl.state !== "waiting"; onClicked: simkl.connectAccount() }
                }
                Column {
                    visible: simkl.pin !== ""
                    anchors.right: parent.right; spacing: 4
                    Text { anchors.right: parent.right; text: "Go to " + simkl.pinUrl.replace("https://", "") + " and enter"; color: root.text2; font.pixelSize: 12 }
                    Row {
                        anchors.right: parent.right; spacing: 10
                        Text { text: simkl.pin; color: root.text1; font.pixelSize: 24; font.weight: Font.Bold; font.letterSpacing: 3; font.family: "Consolas" }
                        PlainButton { text: "Open page"; onClicked: Qt.openUrlExternally(simkl.pinLink) }
                        PlainButton { text: "Cancel"; onClicked: simkl.cancelConnect() }
                    }
                }
                Text {
                    visible: simkl.message !== "" && !simkl.connected
                    anchors.right: parent.right; width: 300; horizontalAlignment: Text.AlignRight; wrapMode: Text.WordWrap
                    text: simkl.message; color: simkl.state === "error" ? "#E8A0A0" : root.text2; font.pixelSize: 12
                }
            }
        }
        Component {
            id: keyC
            Flow {                                    // goes on to a second line when a row has many
                id: kr
                spacing: 6
                width: {
                    var w = -spacing
                    for (var i = 0; i < children.length; i++) if (children[i].visible && children[i].width > 0) w += children[i].width + spacing
                    return Math.max(0, Math.min(Math.ceil(w), sr.width - labelRow.width - 50))
                }
                readonly property var keys: root.keyList(sr.value)
                readonly property bool capturing: root.capturing === row.key
                readonly property bool changed: keys.join("|") !== root.keyList(row["default"]).join("|")
                Repeater {
                    model: kr.keys
                    Rectangle {                       // a key: click it to remove it (it turns red under the mouse)
                        id: chip
                        objectName: "shortcutChip-" + row.key + "-" + modelData
                        // the other rows with the same key: then it's red everywhere it is
                        readonly property string clash: { root.vals; return settings.keyClash(row.key, modelData) }
                        height: 26; radius: 6
                        color: clash !== "" ? (chipM.containsMouse ? "#6B2329" : "#521B20") : chipM.containsMouse ? "#3A2226" : "#2A2A32"
                        border.color: clash !== "" ? "#FF5A62" : chipM.containsMouse ? "#B0464E" : "#3A3A44"
                        width: keyT.implicitWidth + 16
                        Behavior on color { ColorAnimation { duration: 90 } }
                        Text { id: keyT; x: 8; anchors.verticalCenter: parent.verticalCenter; text: settings.keyLabel(modelData)
                               color: chip.clash !== "" ? "#FFB3B3" : chipM.containsMouse ? "#FF9A9A" : root.text1; font.pixelSize: 12; font.weight: Font.DemiBold
                               font.strikeout: chipM.containsMouse }
                        MouseArea { id: chipM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                    enabled: !kr.capturing
                                    onClicked: settings.unbindKey(row.key, modelData) }
                        ToolTip { visible: chipM.containsMouse; delay: chip.clash !== "" ? 150 : 500
                            text: chip.clash !== "" ? "Also on " + chip.clash + ". Right now it does: " + settings.keyOwner(modelData) + ".\nClick to remove it here" : "Click to remove" }
                    }
                }
                Rectangle {                                   // + : press a key for this row
                    objectName: "shortcutAdd-" + row.key
                    height: 26; radius: 6
                    visible: kr.capturing || kr.keys.length < 6
                    width: kr.capturing ? capT.implicitWidth + 20 : 28
                    color: kr.capturing ? Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.16) : (addM.containsMouse ? "#2A2A32" : "transparent")
                    border.color: kr.capturing ? root.accent : "#3A3A44"
                    Text { id: capT; anchors.centerIn: parent; text: kr.capturing ? (capMouse.held ? "Release to bind, or scroll." : "Click, key or scroll.") : "+"
                        color: kr.capturing ? root.accent : root.text2; font.pixelSize: kr.capturing ? 12 : 15; font.weight: Font.DemiBold }
                    MouseArea { id: addM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                        onClicked: kr.capturing ? root.stopCapture() : root.startCapture(row.key) }
                    ToolTip { visible: addM.containsMouse && !kr.capturing; delay: 400; text: "Add a key"
                        contentItem: Text { text: "Add a key"; color: "#E8E8EC"; font.pixelSize: 12 }
                        background: Rectangle { color: "#2A2A32"; radius: 8; border.color: "#3A3A44" } }
                }
                Rectangle {                                   // ↺ : back to how it was
                    height: 26; width: 28; radius: 6; visible: kr.changed && !kr.capturing
                    color: rsM.containsMouse ? "#2A2A32" : "transparent"
                    Text { anchors.centerIn: parent; text: "↺"; color: rsM.containsMouse ? root.text1 : root.text2; font.pixelSize: 15 }
                    MouseArea { id: rsM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                        onClicked: { root.keyNote = ""; settings.resetKey(row.key) } }
                    ToolTip { visible: rsM.containsMouse; delay: 400
                        contentItem: Text { text: "Back to " + root.keyList(row["default"]).map(function (k) { return settings.keyLabel(k) }).join(", "); color: "#E8E8EC"; font.pixelSize: 12 }
                        background: Rectangle { color: "#2A2A32"; radius: 8; border.color: "#3A3A44" } }
                }
            }
        }
        Component {
            id: actionC
            PlainButton {
                objectName: row.key === "rescanRename" ? "libraryRenameSettingsAction" : ""
                text: row.opts
                enabled: row.key !== "rescanRename" || (settings.values.libPath || "") !== "" || library.renameUndoAvailable === true
                onClicked: {
                    if (row.key === "rescanRename") root.renameReviewRequested()
                    else if (row.key === "cfg") settings.openFolder()
                    else if (row.key === "reset") resetDlg.open()
                    else if (row.key === "audSaved") { manage.kind = "audio"; manage.open() }
                    else if (row.key === "subSaved") { manage.kind = "sub"; manage.open() }
                    else if (row.key === "rescan") library.rescan()
                    else if (row.key === "update") updates.show(true)
                    else if (row.key === "whatsNew") updates.show(false)
                }
            }
        }
    }

    // ==================================================================== dialogs
    component DialogBox: Popup {
        parent: root
        anchors.centerIn: parent
        modal: true
        padding: 20
        background: Rectangle { color: "#1E1E24"; radius: 12; border.color: "#34343C" }
        Overlay.modal: Rectangle { color: "#66000000" }
    }

    DialogBox {
        id: resetDlg
        width: 380
        contentItem: Column {
            spacing: 10
            Text { text: "Reset all settings?"; color: root.text1; font.pixelSize: 16; font.weight: Font.DemiBold }
            Text { width: 340; text: "Every setting goes back to its default. Your remembered audio and subtitle choices are cleared too."; color: "#B8B8C0"; font.pixelSize: 13; wrapMode: Text.WordWrap }
            Item { width: 1; height: 6 }
            Row {
                anchors.right: parent.right; spacing: 8
                PlainButton { text: "Cancel"; onClicked: resetDlg.close() }
                PlainButton { text: "Reset all"; primary: true; onClicked: { settings.resetAll(); root.dirty = settings.dirty(); resetDlg.close() } }
            }
        }
    }

    DialogBox {
        id: manage
        property string kind: "audio"
        property var items: []
        width: 440
        onAboutToShow: items = settings.savedShows(kind)
        Connections { target: settings; function onChanged() { if (manage.visible) manage.items = settings.savedShows(manage.kind) } }
        contentItem: Column {
            spacing: 10
            Text { text: manage.kind === "audio" ? "Shows with their own audio" : "Shows with their own subtitles"; color: root.text1; font.pixelSize: 16; font.weight: Font.DemiBold }
            Text { visible: manage.items.length === 0; width: 400; text: "None yet. When you change the " + (manage.kind === "audio" ? "audio" : "subtitles") + " during an episode, that show keeps your choice and appears here."; color: "#B8B8C0"; font.pixelSize: 13; wrapMode: Text.WordWrap }
            Repeater {
                model: manage.items
                Rectangle {
                    width: 400; height: 44; radius: 8; color: "#24242A"
                    Text { x: 12; anchors.verticalCenter: parent.verticalCenter; width: 260; elide: Text.ElideRight; text: modelData.show; color: root.text1; font.pixelSize: 13 }
                    Text { anchors { right: clr.left; rightMargin: 10; verticalCenter: parent.verticalCenter } text: modelData.lang; color: root.text2; font.pixelSize: 13 }
                    PlainButton { id: clr; anchors { right: parent.right; rightMargin: 6; verticalCenter: parent.verticalCenter } implicitHeight: 30; text: "Clear"; onClicked: settings.forgetShow(modelData.show, manage.kind) }
                }
            }
            Item { width: 1; height: 4 }
            PlainButton { anchors.right: parent.right; text: "Close"; onClicked: manage.close() }
        }
    }
}
