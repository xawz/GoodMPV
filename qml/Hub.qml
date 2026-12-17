import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Dialogs

// Library hub (follows the Hub mockup): Continue watching, then TV shows / Movies / Anime
// (order from Settings), and a page per show or movie with seasons / versions.
Rectangle {
    id: hub
    color: "#0F0F12"

    signal play(string path, var playlist)
    signal openSettings()
    signal toast(string msg)
    property string roomText: ""
    property string roomTip: ""

    // Library zoom (Ctrl +/−, Ctrl+wheel): the pages under the title bar are laid out for a
    // smaller or bigger window and scaled to fill it, like zoom in a web browser
    property real zoom: 1
    readonly property real zk: Math.max(1, zoom)          // zoomed in: pictures drawn sharper to match
    readonly property color accent: settings.values.accent || "#F59A23"
    readonly property color text1: "#F2F2F4"
    readonly property color text2: "#A0A0AA"
    property string page: "home"          // "home" | "show"
    property var cur: ({})
    property string curId: ""
    property int seasonIdx: 0
    property string seasonLabel: ""
    // Simkl show info (signed-in users): details, next episode, progress, episodes not in your folder
    readonly property var si: {
        showInfo.rev; tracker.rev
        if (page !== "show") return ({})
        if (cur.remote) return showInfo.forId(cur.sid, cur.skKind)
        if (!cur.id || (cur.versions || []).length) return ({})
        return showInfo.forShow(cur.title || "", curId.split(":")[0], (cur.paths || [""])[0] || "")
    }
    readonly property bool siOk: si.ok === true
    readonly property var seasonsAll: siOk ? showInfo.seasons(cur.seasons || [], si) : (cur.seasons || [])
    property string query: ""
    // a button with a website's own icon (and a short label)
    component SiteButton: Button {
        id: sb
        property string logo: ""
        property string label: ""
        property string tip: ""
        height: 42; leftPadding: label !== "" ? 14 : 11; rightPadding: leftPadding
        ToolTip.visible: hovered && tip !== ""; ToolTip.delay: 400; ToolTip.text: tip
        contentItem: Row { spacing: 8
            Image { source: sb.logo !== "" ? "icons/" + sb.logo : ""; width: 20; height: 20; smooth: true; mipmap: true; anchors.verticalCenter: parent.verticalCenter }
            Text { visible: sb.label !== ""; text: sb.label; color: "#F2F2F4"; font.pixelSize: 14; font.weight: Font.DemiBold; anchors.verticalCenter: parent.verticalCenter } }
        background: Rectangle { radius: 10; color: sb.hovered ? "#66000000" : "#47000000"; border.color: "#2EFFFFFF" }
    }
    // Simkl-style home (signed-in users): Recently watched | My list, Airing next, Plan to watch, Found Local
    readonly property bool skHome: (simkl.connected || mal.active) && showInfo.lists.recent !== undefined && query === ""
    property string planTab: "TV"
    property string planSort: "Rank"
    property string localTab: ""
    property var exp: ({})
    function toggleExp(k) { var o = Object.assign({}, exp); o[k] = !o[k]; exp = o }

    // a title from Simkl: its normal page if it's in your folder, else a page built from Simkl
    function openSimkl(c) {
        var id = showInfo.localFor(c.sid, c.title)
        if (id) { openShow(id); return }
        curId = ""
        cur = { remote: true, sid: c.sid, skKind: c.kind, title: c.title, art: c.poster, bg: "#3A3D48", seasons: [],
                kindLabel: c.kind === "movies" ? "Movie" : (c.kind === "anime" ? "Anime" : "TV show") }
        seasonIdx = 0; seasonLabel = ""
        confirmPop.close(); page = "show"; showFlick.contentY = 0
    }

    function openShow(id) {
        curId = id; cur = library.detail(id)
        seasonIdx = cur.seasons ? Math.max(0, cur.seasons.length - 1) : 0
        // open on the season you're in
        if (cur.seasons && cur.resume) for (var i = 0; i < cur.seasons.length; i++)
            for (var j = 0; j < cur.seasons[i].eps.length; j++) if (cur.seasons[i].eps[j].path === cur.resume.path) seasonIdx = i
        seasonLabel = cur.seasons && cur.seasons.length ? cur.seasons[seasonIdx].label : ""
        confirmPop.close(); page = "show"; showFlick.contentY = 0
        library.wantStills(id)
    }
    function scrollHome(y) { if (page === "home") homeFlick.contentY = y; else showFlick.contentY = y }
    function refresh() { if (page === "show" && !cur.remote) { cur = library.detail(curId); if (!cur.id) page = "home" } }
    Connections { target: library; function onChanged() { hub.refresh() } }

    function matches(t) { return query === "" || t.toLowerCase().indexOf(query.toLowerCase()) >= 0 }

    // ------------------------------------------------------------------ header
    Rectangle {
        id: top
        anchors { left: parent.left; right: parent.right; top: parent.top }
        height: 56; color: "#0F0F12"; z: 5
        Rectangle { anchors { left: parent.left; right: parent.right; bottom: parent.bottom } height: 1; color: "#1E1E24" }
        MouseArea { anchors.fill: parent; onDoubleClicked: host.toggleMaximized() }

        // back to the library (show page)
        Rectangle {
            visible: hub.page === "show"
            x: 20; anchors.verticalCenter: parent.verticalCenter
            height: 36; radius: 8; width: backRow.implicitWidth + 20
            color: backM.containsMouse ? "#24242A" : "#1C1C22"
            Row { id: backRow; anchors.centerIn: parent; anchors.horizontalCenterOffset: -2; spacing: 6
                Image { source: "icons/back.svg"; width: 16; height: 16; sourceSize: Qt.size(Math.ceil(16 * hub.zk), Math.ceil(16 * hub.zk)); anchors.verticalCenter: parent.verticalCenter }
                Text { text: "Library"; color: hub.text1; font.pixelSize: 13; font.weight: Font.Medium; anchors.verticalCenter: parent.verticalCenter } }
            MouseArea { id: backM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: hub.page = "home" }
        }
        // logo + title (home)
        Row {
            visible: hub.page === "home"
            x: 20; anchors.verticalCenter: parent.verticalCenter; spacing: 10
            Rectangle { width: 26; height: 26; radius: 7; color: hub.accent; anchors.verticalCenter: parent.verticalCenter
                Image { anchors.centerIn: parent; anchors.horizontalCenterOffset: 1; source: "icons/play_dark.svg"; width: 11; height: 13; sourceSize: Qt.size(Math.ceil(11 * hub.zk), Math.ceil(13 * hub.zk)) } }
            Text { text: "Library"; color: hub.text1; font.pixelSize: 16; font.weight: Font.Bold; anchors.verticalCenter: parent.verticalCenter }
        }

        WinButtons { id: hubBtns; anchors { right: parent.right; top: parent.top } }
        Row {
            anchors { right: hubBtns.left; rightMargin: 8; verticalCenter: parent.verticalCenter }
            spacing: 4
            // Watch together room
            Rectangle {
                id: roomPill
                visible: hub.roomText !== ""
                readonly property bool open: roomHover.hovered
                height: 30; radius: 15; color: open ? "#2EFFC266" : "#1FFFC266"; border.color: "#59FFC266"
                width: roomRow.implicitWidth + (open ? 14 : 24); anchors.verticalCenter: parent.verticalCenter
                Behavior on width { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }
                clip: true
                HoverHandler { id: roomHover }
                ToolTip.visible: open && hub.roomTip !== "" && !leaveM.containsMouse; ToolTip.text: hub.roomTip; ToolTip.delay: 600
                Row { id: roomRow; x: 12; anchors.verticalCenter: parent.verticalCenter; spacing: 8
                    Image { source: "icons/together.svg"; width: 15; height: 15; sourceSize: Qt.size(Math.ceil(15 * hub.zk), Math.ceil(15 * hub.zk)); anchors.verticalCenter: parent.verticalCenter; opacity: 0.85 }
                    Text { text: hub.roomText; color: "#FFD79A"; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter }
                    Rectangle {
                        visible: roomPill.open
                        width: leaveT.implicitWidth + 20; height: 22; radius: 11; anchors.verticalCenter: parent.verticalCenter
                        color: leaveM.containsMouse ? "#E5484D" : "#33FF6B6B"
                        Text { id: leaveT; anchors.centerIn: parent; text: "Leave"; color: leaveM.containsMouse ? "#FFFFFF" : "#FF9E9E"; font.pixelSize: 12; font.weight: Font.DemiBold }
                        MouseArea { id: leaveM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                            onClicked: { together.leave(); hub.toast("Left the Watch together room") } }
                    } }
            }
            Item { width: hub.roomText !== "" ? 4 : 0; height: 1 }
            // the MyAnimeList sign-in ran out (about once a month without use)
            Rectangle {
                visible: mal.expired
                height: 30; radius: 15; width: malRow.implicitWidth + 24; anchors.verticalCenter: parent.verticalCenter
                color: malM.containsMouse ? "#33FF8A8A" : "#1FFF8A8A"; border.color: "#59FF8A8A"
                Row { id: malRow; anchors.centerIn: parent; spacing: 8
                    Image { source: "icons/mal_logo.png"; width: 15; height: 15; smooth: true; mipmap: true; anchors.verticalCenter: parent.verticalCenter }
                    Text { text: mal.state === "waiting" ? "Waiting for your browser…" : "Sign in to MyAnimeList again"; color: "#FFB8B8"; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter } }
                MouseArea { id: malM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                    onClicked: if (mal.state !== "waiting") mal.connectAccount()
                    ToolTip.visible: containsMouse; ToolTip.delay: 500
                    ToolTip.text: mal.state === "error" && mal.message !== "" ? mal.message : (mal.pending > 0 ? mal.pending + (mal.pending === 1 ? " change is" : " changes are") + " waiting to be sent" : "Your sign-in ran out") }
            }
            Item { visible: mal.expired; width: 4; height: 1 }
            // a new version of GoodMPV
            Rectangle {
                visible: updates.available
                height: 30; radius: 15; width: upRow.implicitWidth + 24; anchors.verticalCenter: parent.verticalCenter
                color: upM.containsMouse ? "#335BD69A" : "#1F5BD69A"; border.color: "#595BD69A"
                Row { id: upRow; anchors.centerIn: parent; spacing: 8
                    Rectangle { width: 7; height: 7; radius: 4; color: "#5BD69A"; anchors.verticalCenter: parent.verticalCenter }
                    Text { text: "Update " + updates.newVersion; color: "#B6F0D0"; font.pixelSize: 12; font.weight: Font.DemiBold; anchors.verticalCenter: parent.verticalCenter } }
                MouseArea { id: upM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: updates.show(false)
                    ToolTip.visible: containsMouse; ToolTip.delay: 500; ToolTip.text: "See what’s new and update" }
            }
            Item { visible: updates.available; width: 4; height: 1 }
            // scan status / manual rescan
            Rectangle {
                id: pill
                height: 30; radius: 15; anchors.verticalCenter: parent.verticalCenter
                color: pillM.containsMouse && !library.scanning ? "#22222A" : "#1A1A20"; border.color: "#26262E"
                width: pillRow.implicitWidth + 24
                Row {
                    id: pillRow; anchors.centerIn: parent; spacing: 8
                    Image {
                        anchors.verticalCenter: parent.verticalCenter
                        source: library.scanning ? "icons/spinner.svg" : "icons/check_green.svg"; width: 14; height: 14; sourceSize: Qt.size(Math.ceil(14 * hub.zk), Math.ceil(14 * hub.zk))
                        RotationAnimation on rotation { running: library.scanning; from: 0; to: 360; loops: Animation.Infinite; duration: 900 }
                        onSourceChanged: rotation = 0
                    }
                    Text { text: library.scanText; color: "#C8C8D0"; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter }
                    Image { visible: !library.scanning; source: "icons/refresh.svg"; width: 13; height: 13; sourceSize: Qt.size(Math.ceil(26 * hub.zk), Math.ceil(26 * hub.zk)); opacity: 0.7; anchors.verticalCenter: parent.verticalCenter }
                }
                MouseArea { id: pillM; anchors.fill: parent; hoverEnabled: true; cursorShape: library.scanning ? Qt.ArrowCursor : Qt.PointingHandCursor
                    onClicked: if (!library.scanning) library.rescan()
                    ToolTip.visible: containsMouse && !library.scanning; ToolTip.text: "Scan the library folder again"; ToolTip.delay: 500 }
            }
            Item { width: 4; height: 1 }
            // search
            TextField {
                id: searchField
                visible: width > 1
                width: hub.searchOpen ? 220 : 0
                Behavior on width { NumberAnimation { duration: 120 } }
                height: 32; anchors.verticalCenter: parent.verticalCenter
                placeholderText: "Search your library"; placeholderTextColor: "#5E5E66"
                color: hub.text1; font.pixelSize: 13; leftPadding: 10; selectByMouse: true
                background: Rectangle { radius: 8; color: "#17171C"; border.color: searchField.activeFocus ? hub.accent : "#2E2E36" }
                onTextChanged: { hub.query = text.trim(); if (hub.page !== "home" && text !== "") hub.page = "home" }
                Keys.onEscapePressed: { text = ""; hub.searchOpen = false }
            }
            HeadBtn { icon: "search"; tip: "Search library"; onClicked: { hub.searchOpen = !hub.searchOpen; if (hub.searchOpen) searchField.forceActiveFocus(); else searchField.text = "" } }
            HeadBtn { icon: "settings"; tip: "Settings"; onClicked: hub.openSettings() }
        }
    }
    property bool searchOpen: false

    component HeadBtn: Item {
        id: hb
        property string icon: ""
        property string tip: ""
        signal clicked()
        width: 36; height: 36; anchors.verticalCenter: parent.verticalCenter
        Rectangle { anchors.fill: parent; radius: 8; color: hbM.containsMouse ? "#1AFFFFFF" : "transparent" }
        Image { anchors.centerIn: parent; source: "icons/" + hb.icon + ".svg"; width: 18; height: 18; sourceSize: Qt.size(Math.ceil(18 * hub.zk), Math.ceil(18 * hub.zk)) }
        MouseArea { id: hbM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: hb.clicked()
            ToolTip.visible: containsMouse; ToolTip.text: hb.tip; ToolTip.delay: 600 }
    }

    component PlainWheel: MouseArea {
        property Flickable target
        anchors.fill: parent; z: 100; acceptedButtons: Qt.NoButton
        onWheel: (w) => {
            var d = (w.pixelDelta.y !== 0 && w.angleDelta.y % 120 !== 0) ? w.pixelDelta.y : w.angleDelta.y / 120 * 100
            target.contentY = Math.max(0, Math.min(Math.max(0, target.contentHeight - target.height), target.contentY - d))
            w.accepted = true
        }
    }

    // poster art: the folder's own poster, or a frame from the video, or a coloured placeholder
    component Art: Rectangle {
        id: ar
        property var card: ({})
        property bool live: hub.visible          // false: let go of the picture (off screen, or a video is playing)
        property bool titleOnArt: !(ar.card.art || "").includes("/posters/")      // official posters carry their own title
        radius: 10; clip: true
        gradient: Gradient { GradientStop { position: 0; color: ar.card.bg || "#222" } GradientStop { position: 1; color: Qt.darker(ar.card.bg || "#222", 1.8) } }
        Rectangle { visible: !ar.card.art; width: ar.width * 0.42; height: width; radius: width / 2; color: ar.card.fg || "#888"; opacity: 0.85; x: ar.width * 0.29; y: ar.height * 0.2 }
        Image { anchors.fill: parent; source: ar.live ? (ar.card.art || "") : ""; visible: source != ""; fillMode: Image.PreserveAspectCrop; asynchronous: true; sourceSize.height: Math.ceil(ar.height * Screen.devicePixelRatio * hub.zk) }
        Rectangle { visible: ar.titleOnArt; anchors { left: parent.left; right: parent.right; bottom: parent.bottom } height: parent.height * 0.5
            gradient: Gradient { GradientStop { position: 0; color: "#00000000" } GradientStop { position: 1; color: "#E6000000" } } }
        Text {
            visible: ar.titleOnArt
            anchors { left: parent.left; right: parent.right; bottom: parent.bottom; margins: 14; bottomMargin: 12 }
            text: (ar.card.title || "").toUpperCase(); color: "#FFFFFF"; wrapMode: Text.WordWrap; maximumLineCount: 3; elide: Text.ElideRight
            font.pixelSize: Math.max(13, ar.width * 0.15); font.weight: Font.Black; font.family: "Bahnschrift"; lineHeight: 0.88
        }
    }

    component InfoLine: Item {
        property string k; property string v
        width: parent ? parent.width : 0; height: 20
        Text { text: parent.k; color: hub.text2; font.pixelSize: 13 }
        Text { anchors.right: parent.right; width: parent.width - 130; horizontalAlignment: Text.AlignRight; elide: Text.ElideRight; text: parent.v; color: "#C8C8D0"; font.pixelSize: 13 }
    }

    component Poster: Item {
        id: po
        property var card
        signal open()
        width: 180; height: art.height + 10 + meta.implicitHeight
        Art {
            id: art
            card: po.card
            live: { hub.viewY; hub.viewH; homeCol.height; return hub.inView(po) }
            width: 180; height: 270
            y: pm.containsMouse ? -4 : 0
            Behavior on y { NumberAnimation { duration: 200; easing.type: Easing.OutCubic } }
            Rectangle {
                visible: po.card.isNew === true
                x: 10; y: 10; height: 20; radius: 5; color: hub.accent; width: newT.implicitWidth + 14
                Text { id: newT; anchors.centerIn: parent; text: "NEW EPISODE"; color: "#1A1206"; font.pixelSize: 10; font.weight: Font.Bold; font.letterSpacing: 0.4 }
            }
            Rectangle {
                readonly property string txt: { showInfo.rev; return po.card.badge || (po.card.kind === "show" ? showInfo.badgeFor(po.card.title || "") : "") }
                visible: po.card.isNew !== true && txt !== ""
                x: 10; y: 10; height: 20; radius: 5; color: txt === "OUT NOW" ? hub.accent : "#B3000000"; width: edT.implicitWidth + 14
                Text { id: edT; anchors.centerIn: parent; text: parent.txt; color: parent.txt === "OUT NOW" ? "#1A1206" : "#F2F2F4"; font.pixelSize: 10; font.weight: Font.Bold; font.letterSpacing: 0.4 }
            }
        }
        Column {
            id: meta
            y: 280; x: 2; width: 176; spacing: 3
            Text { width: parent.width; text: po.card.title; color: hub.text1; font.pixelSize: 14; font.weight: Font.DemiBold; elide: Text.ElideRight }
            Text { width: parent.width; text: po.card.sub; color: hub.text2; font.pixelSize: 12; elide: Text.ElideRight }
        }
        MouseArea { id: pm; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: po.open() }
    }

    // Simkl-style poster card: count of episodes left, a tag (premiere, ended…), caption under it
    component SkCard: Item {
        id: kc
        property var card: ({})
        property bool local: false
        readonly property bool live: { hub.viewY; hub.viewH; homeCol.height; return hub.inView(kc) }
        width: 140; height: 238
        Rectangle {
            id: kart
            width: 140; height: 210; radius: 8; clip: true; color: "#1C1C22"
            y: kcM.containsMouse ? -3 : 0
            Behavior on y { NumberAnimation { duration: 160; easing.type: Easing.OutCubic } }
            Text { visible: !kc.local && kimg.status !== Image.Ready; anchors.fill: parent; anchors.margins: 12; text: kc.card.title || ""
                color: "#C8C8D0"; font.pixelSize: 15; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; maximumLineCount: 4; elide: Text.ElideRight }
            Image { id: kimg; anchors.fill: parent; visible: !kc.local; source: kc.local || !kc.live ? "" : (kc.card.poster || ""); fillMode: Image.PreserveAspectCrop
                asynchronous: true; sourceSize.width: Math.ceil(140 * Screen.devicePixelRatio * hub.zk) }
            Art { anchors.fill: parent; visible: kc.local; card: kc.local ? kc.card : ({}); radius: 8; live: kc.live }
            Rectangle {
                readonly property string txt: { showInfo.rev; return !kc.local ? "" : (kc.card.isNew ? "NEW EPISODE" : (kc.card.badge || (kc.card.kind === "show" ? showInfo.badgeFor(kc.card.title || "") : ""))) }
                readonly property bool hot: txt === "OUT NOW" || txt === "NEW EPISODE"
                visible: txt !== ""
                x: 7; y: 7; height: 20; radius: 5; color: hot ? hub.accent : "#B3000000"; width: lbT.implicitWidth + 12
                Text { id: lbT; anchors.centerIn: parent; text: parent.txt; color: parent.hot ? "#1A1206" : "#F2F2F4"; font.pixelSize: 10; font.weight: Font.Bold; font.letterSpacing: 0.4 }
            }
            Rectangle {
                visible: (kc.card.cnt || 0) > 0
                anchors { right: parent.right; bottom: parent.bottom; margins: 7 }
                height: 22; radius: 11; width: Math.max(22, cntT.implicitWidth + 12); color: "#E5484D"
                Text { id: cntT; anchors.centerIn: parent; text: kc.card.cnt || ""; color: "#FFFFFF"; font.pixelSize: 11; font.weight: Font.Black }
            }
            Rectangle {
                visible: (kc.card.tag || "") !== ""
                anchors { horizontalCenter: parent.horizontalCenter; bottom: parent.bottom; bottomMargin: 8 }
                height: 20; radius: 5; width: Math.min(parent.width - 12, tgT.implicitWidth + 16); color: kc.card.tagBg || "#BF000000"
                Text { id: tgT; anchors.centerIn: parent; text: kc.card.tag || ""; color: kc.card.tagFg || "#E8E8EC"; font.pixelSize: 10; font.weight: Font.Bold; font.letterSpacing: 0.3 }
            }
        }
        Text { y: 218; width: 140; horizontalAlignment: kc.local ? Text.AlignLeft : Text.AlignHCenter; elide: Text.ElideRight
            text: kc.local ? (kc.card.title || "") : (kc.card.cap || "")
            color: kc.card.hot ? hub.accent : (kc.local ? "#E8E8EC" : hub.text2); font.pixelSize: 12; font.weight: kc.card.hot ? Font.Bold : Font.DemiBold
            font.features: { "tnum": 1 } }
        MouseArea { id: kcM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
            ToolTip.visible: containsMouse && !kc.local; ToolTip.delay: 600
            ToolTip.text: (kc.card.title || "") + (kc.card.code ? " · " + kc.card.code : "")
            onClicked: kc.local ? hub.openShow(kc.card.id) : hub.openSimkl(kc.card) }
    }

    // where the home page is scrolled to, updated a few times a second (posters far off screen let go of their pictures)
    property real viewY: 0
    property real viewH: 0
    Timer { id: viewTick; interval: 120; onTriggered: { hub.viewY = homeFlick.contentY; hub.viewH = homeFlick.height } }
    Connections { target: homeFlick
        function onContentYChanged() { if (!viewTick.running) viewTick.start() }
        function onHeightChanged() { viewTick.restart() } }
    // the same for the show page's episode list
    property real sViewY: 0
    property real sViewH: 0
    Timer { id: sViewTick; interval: 120; onTriggered: { hub.sViewY = showFlick.contentY; hub.sViewH = showFlick.height } }
    Connections { target: showFlick
        function onContentYChanged() { if (!sViewTick.running) sViewTick.start() }
        function onHeightChanged() { sViewTick.restart() }
        function onVisibleChanged() { sViewTick.restart() } }
    function inShowView(item) {
        if (!hub.visible || hub.page !== "show" || !item) return false
        var y = item.mapToItem(showFlick.contentItem, 0, 0).y
        var h = Math.max(sViewH, showFlick.height)
        return y + item.height > sViewY - h && y < sViewY + 2 * h
    }
    function inView(item) {
        if (!hub.visible || hub.page !== "home" || !item || !item.visible) return false
        var y = item.mapToItem(homeFlick.contentItem, 0, 0).y
        var h = Math.max(viewH, homeFlick.height)
        return y + item.height > viewY - h && y < viewY + 2 * h      // the screen, plus one screen above and below
    }

    // true when an item's bottom is within a screen of the visible part of the home page
    function nearEnd(item) {
        if (!item.visible || hub.page !== "home") return false
        var y = item.mapToItem(homeFlick.contentItem, 0, item.height).y
        return y - (homeFlick.contentY + homeFlick.height) < homeFlick.height
    }

    // a row of cards that scrolls sideways (arrows), or every card when expanded
    component Shelf: Item {
        id: sh
        property var cards: []
        property bool expanded: false
        property bool local: false
        width: parent ? parent.width : 0
        height: expanded ? flowBox.implicitHeight : 238
        ListView {
            id: lv
            visible: !sh.expanded
            y: -4; width: parent.width; height: parent.height + 4
            orientation: ListView.Horizontal; spacing: 14; clip: true
            // hold the left button on a row and drag to swipe it (a quick flick keeps it gliding);
            // the window doesn't move from here, and a click without dragging still opens the card
            interactive: true; boundsBehavior: Flickable.StopAtBounds
            flickDeceleration: 2500; maximumFlickVelocity: 4000; pressDelay: 0
            model: sh.expanded ? [] : sh.cards
            delegate: Item { width: 140; height: 242; SkCard { y: 4; card: modelData; local: sh.local } }
            Behavior on contentX { enabled: !lv.dragging && !lv.flicking; NumberAnimation { duration: 280; easing.type: Easing.OutCubic } }
        }
        Flow {
            id: flowBox
            visible: sh.expanded; width: parent.width; spacing: 14
            // big libraries: build the cards a screenful at a time as you scroll, not all 400 at once
            property int shown: 42
            Repeater { model: sh.expanded ? sh.cards.slice(0, flowBox.shown) : []; SkCard { card: modelData; local: sh.local } }
            function more() { if (sh.expanded && shown < sh.cards.length && hub.nearEnd(flowBox)) { shown += 42; Qt.callLater(more) } }
            Connections { target: homeFlick; function onContentYChanged() { flowBox.more() } }
            onHeightChanged: Qt.callLater(more)
        }
        Repeater {
            model: [-1, 1]
            Item {
                readonly property bool can: !sh.expanded && (modelData < 0 ? lv.contentX > lv.originX + 1 : lv.contentX < lv.originX + lv.contentWidth - lv.width - 1)
                visible: can
                x: modelData < 0 ? 0 : sh.width - width; y: 0; width: 64; height: 210
                Rectangle { anchors.fill: parent
                    gradient: Gradient { orientation: Gradient.Horizontal
                        GradientStop { position: 0; color: modelData < 0 ? "#0F0F12" : "#000F0F12" }
                        GradientStop { position: 1; color: modelData < 0 ? "#000F0F12" : "#0F0F12" } } }
                Rectangle {
                    width: 36; height: 36; radius: 18; anchors.verticalCenter: parent.verticalCenter
                    x: modelData < 0 ? 4 : parent.width - width - 4
                    color: arM.containsMouse ? "#3A3A44" : "#E61C1C22"; border.color: "#33FFFFFF"
                    Image { anchors.centerIn: parent; source: "icons/back.svg"; width: 16; height: 16; sourceSize: Qt.size(Math.ceil(16 * hub.zk), Math.ceil(16 * hub.zk)); rotation: modelData < 0 ? 0 : 180 }
                    MouseArea { id: arM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                        onClicked: lv.contentX = Math.max(lv.originX, Math.min(lv.originX + lv.contentWidth - lv.width, lv.contentX + modelData * lv.width * 0.8)) }
                }
            }
        }
    }

    component Pill: Rectangle {
        id: pl
        property string label: ""
        property bool on: false
        signal clicked()
        height: 28; radius: 7; width: plT.implicitWidth + 24; anchors.verticalCenter: parent ? parent.verticalCenter : undefined
        color: on ? "#F2F2F4" : (plM.containsMouse ? "#1C1C22" : "transparent"); border.color: on ? "#F2F2F4" : "#2A2A32"
        Text { id: plT; anchors.centerIn: parent; text: pl.label; color: pl.on ? "#111114" : "#B8B8C0"; font.pixelSize: 12; font.weight: Font.DemiBold }
        MouseArea { id: plM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: pl.clicked() }
    }

    component SeeAll: Rectangle {
        id: sa
        property bool open: false
        signal clicked()
        height: 26; radius: 6; width: saT.implicitWidth + 20; color: "transparent"; anchors.verticalCenter: parent ? parent.verticalCenter : undefined
        border.color: saM.containsMouse ? "#5A5A64" : "#34343C"
        Text { id: saT; anchors.centerIn: parent; text: sa.open ? "SHOW LESS" : "SEE ALL"; color: saM.containsMouse ? "#FFFFFF" : "#C8C8D0"; font.pixelSize: 11; font.weight: Font.Bold; font.letterSpacing: 0.4 }
        MouseArea { id: saM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: sa.clicked() }
    }

    component SecTitle: Text { color: hub.text1; font.pixelSize: 19; font.weight: Font.Bold; anchors.verticalCenter: parent ? parent.verticalCenter : undefined }

    component Divider: Item { width: parent ? parent.width : 0; height: 61
        Rectangle { y: 30; width: parent.width; height: 1; color: "#1E1E24" } }

    // ------------------------------------------------------------------ home
    Flickable {
        id: homeFlick
        visible: hub.page === "home"
        x: 0; y: top.height
        width: hub.width / hub.zoom; height: (hub.height - top.height) / hub.zoom
        scale: hub.zoom; transformOrigin: Item.TopLeft
        contentHeight: homeCol.implicitHeight + 48
        clip: true; boundsBehavior: Flickable.StopAtBounds; interactive: false     // wheel scrolls; a left-drag moves the window
        ScrollBar.vertical: ScrollBar {}
        PlainWheel { target: homeFlick }
        Column {
            id: homeCol
            x: 32; width: homeFlick.width - 64
            topPadding: 24

            // the first scan of a folder: nothing to show yet
            Item {
                visible: library.scanning && library.sections.length === 0
                width: parent.width; height: visible ? 190 : 0
                ScanBar { accent: hub.accent; width: Math.min(560, parent.width); anchors.centerIn: parent }
            }
            // empty / no folder
            Column {
                visible: !library.scanning && library.sections.length === 0
                width: parent.width; spacing: 12; topPadding: 80
                Text { anchors.horizontalCenter: parent.horizontalCenter; text: settings.values.libPath ? "Nothing found in your library folder" : "Choose your library folder"
                    color: hub.text1; font.pixelSize: 20; font.weight: Font.DemiBold }
                Text { anchors.horizontalCenter: parent.horizontalCenter; width: 460; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap
                    text: "GoodMPV looks in one folder for your movies, TV shows and anime, including all the folders inside it."; color: hub.text2; font.pixelSize: 13 }
                Button {
                    id: pickBtn; anchors.horizontalCenter: parent.horizontalCenter; text: "Choose folder…"
                    onClicked: libDlg.open()
                    contentItem: Text { text: pickBtn.text; color: "#141418"; font.pixelSize: 14; font.weight: Font.DemiBold; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                    background: Rectangle { implicitWidth: 160; implicitHeight: 38; radius: 9; color: hub.accent }
                }
            }

            // continue watching
            Column {
                visible: library.continueItem.title !== undefined && hub.query === ""
                width: parent.width; spacing: 14; bottomPadding: 34
                Text { text: "Continue watching"; color: hub.text1; font.pixelSize: hub.skHome ? 19 : 18; font.weight: hub.skHome ? Font.Bold : Font.DemiBold }
                Rectangle {
                    readonly property var c: library.continueItem
                    width: 460; height: 110; radius: 12; color: cwM.containsMouse ? "#1C1C22" : "#17171C"; border.color: "#24242C"
                    Rectangle {
                        x: 10; anchors.verticalCenter: parent.verticalCenter; width: 160; height: 90; radius: 8; clip: true; color: parent.c.bg || "#222"
                        Image { anchors.fill: parent; fillMode: Image.PreserveAspectCrop; asynchronous: true
                            source: parent.parent.c.still || parent.parent.c.art || ""; sourceSize.width: Math.ceil(320 * hub.zk) }
                    }
                    Column {
                        x: 186; anchors.verticalCenter: parent.verticalCenter; spacing: 6; width: parent.width - 186 - 60
                        Text { text: parent.parent.c.title || ""; color: hub.text1; font.pixelSize: 15; font.weight: Font.DemiBold; elide: Text.ElideRight; width: parent.width }
                        Text { text: parent.parent.c.sub || ""; color: "#A8A8B2"; font.pixelSize: 13; elide: Text.ElideRight; width: parent.width }
                        Rectangle { width: parent.width; height: 4; radius: 2; color: "#2A2A32"
                            Rectangle { width: Math.max(4, parent.width * (parent.parent.parent.c.progress || 0)); height: 4; radius: 2; color: hub.accent } }
                    }
                    Rectangle {
                        anchors { right: parent.right; rightMargin: 14; verticalCenter: parent.verticalCenter }
                        width: 34; height: 34; radius: 17; color: hub.accent
                        Image { anchors.centerIn: parent; anchors.horizontalCenterOffset: 1; source: "icons/play_dark.svg"; width: 13; height: 13; sourceSize: Qt.size(Math.ceil(13 * hub.zk), Math.ceil(13 * hub.zk)) }
                    }
                    MouseArea { id: cwM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                        onClicked: { var c = library.continueItem; hub.play(c.path, library.playlistFor(c.path)) } }
                }
            }

            // coming up (Simkl): next episodes of shows you're watching
            Column {
                visible: !hub.skHome && hub.query === "" && showInfo.upcoming.length > 0
                width: parent.width; spacing: 14; bottomPadding: showInfo.returning !== "" ? 0 : 34
                Text { text: "Coming up"; color: hub.text1; font.pixelSize: 18; font.weight: Font.DemiBold }
                Flow {
                    width: parent.width; spacing: 14
                    Repeater {
                        model: showInfo.upcoming
                        Rectangle {
                            width: 300; height: 92; radius: 12; color: upM.containsMouse ? "#1C1C22" : "#17171C"; border.color: "#24242C"
                            Rectangle {
                                x: 10; anchors.verticalCenter: parent.verticalCenter; width: 48; height: 72; radius: 6; clip: true; color: "#26262E"
                                Image { anchors.fill: parent; source: modelData.poster; fillMode: Image.PreserveAspectCrop; asynchronous: true; sourceSize.width: Math.ceil(96 * hub.zk) }
                            }
                            Column {
                                x: 72; anchors.verticalCenter: parent.verticalCenter; width: parent.width - 84; spacing: 4
                                Text { width: parent.width; text: modelData.title; color: hub.text1; font.pixelSize: 14; font.weight: Font.DemiBold; elide: Text.ElideRight }
                                Text { width: parent.width; text: modelData.code; color: hub.text2; font.pixelSize: 13; elide: Text.ElideRight }
                                Rectangle {
                                    height: 22; radius: 11; width: upT.implicitWidth + 16; color: modelData.hot ? hub.accent : "#24242C"
                                    Text { id: upT; anchors.centerIn: parent; text: modelData.when; color: modelData.hot ? "#1A1206" : "#E8E8EC"; font.pixelSize: 12; font.weight: Font.Bold }
                                }
                            }
                            MouseArea { id: upM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                onClicked: { var id = showInfo.libraryId(modelData.title); if (id) hub.openShow(id); else showInfo.openUrl(modelData.url) } }
                        }
                    }
                }
            }
            Row {
                visible: !hub.skHome && hub.query === "" && showInfo.returning !== ""
                spacing: 10; topPadding: 14; bottomPadding: 34
                Image { source: "icons/calendar.svg"; width: 15; height: 15; sourceSize: Qt.size(Math.ceil(15 * hub.zk), Math.ceil(15 * hub.zk)); anchors.verticalCenter: parent.verticalCenter }
                Text { width: homeCol.width - 25; elide: Text.ElideRight; text: "Returning: " + showInfo.returning; color: hub.text2; font.pixelSize: 13; anchors.verticalCenter: parent.verticalCenter }
            }

            // ---- Simkl-style home
            Column {
                id: skCol
                visible: hub.skHome
                width: parent.width
                readonly property var lst: showInfo.lists
                readonly property var recent: lst.recent || []

                Row {
                    width: parent.width; spacing: 28
                    Column {
                        id: recCol
                        visible: skCol.recent.length > 0
                        width: 2 * 140 + 14; spacing: 14
                        Item { width: parent.width; height: 30
                            Row { spacing: 12; height: parent.height; SecTitle { text: "Recently watched" } } }
                        Row { spacing: 14; Repeater { model: skCol.recent; SkCard { card: modelData } } }
                    }
                    Rectangle { visible: recCol.visible; width: 1; height: recCol.height; color: "#1E1E24" }
                    Column {
                        width: parent.width - (recCol.visible ? recCol.width + 1 + 56 : 0); spacing: 14
                        Item { width: parent.width; height: 30
                            Row { spacing: 12; height: parent.height
                                SecTitle { text: "My list" }
                                SeeAll { visible: (skCol.lst.mylist || []).length > 6; open: hub.exp.mylist === true; onClicked: hub.toggleExp("mylist") } } }
                        Shelf { visible: (skCol.lst.mylist || []).length > 0; cards: skCol.lst.mylist || []; expanded: hub.exp.mylist === true }
                        Text { visible: (skCol.lst.mylist || []).length === 0; height: 60; verticalAlignment: Text.AlignVCenter
                            text: "You're all caught up. New episodes of the shows you watch show up here."; color: hub.text2; font.pixelSize: 13 }
                    }
                }

                Divider { visible: (skCol.lst.airing || []).length > 0 }
                Column {
                    visible: (skCol.lst.airing || []).length > 0
                    width: parent.width; spacing: 14
                    Item { width: parent.width; height: 30
                        Row { spacing: 12; height: parent.height
                            SecTitle { text: "Airing next" }
                            SeeAll { visible: (skCol.lst.airing || []).length > 7; open: hub.exp.airing === true; onClicked: hub.toggleExp("airing") } }
                        Text { anchors { right: parent.right; verticalCenter: parent.verticalCenter } text: skCol.lst.today || ""; color: "#8A8A94"; font.pixelSize: 13 } }
                    Shelf { cards: skCol.lst.airing || []; expanded: hub.exp.airing === true }
                }

                Divider { visible: planShelf.any }
                Column {
                    visible: planShelf.any
                    width: parent.width; spacing: 14
                    Item { width: parent.width; height: 30
                        Row { spacing: 6; height: parent.height
                            SecTitle { text: "Plan to watch"; rightPadding: 10 }
                            Repeater { model: ["TV", "Anime", "Movies"]
                                Pill { visible: ((skCol.lst.plan || {})[modelData] || []).length > 0; label: modelData; on: planShelf.tab === modelData; onClicked: hub.planTab = modelData } }
                            Item { width: 6; height: 1 }
                            SeeAll { visible: planShelf.cards.length > 7; open: hub.exp.plan === true; onClicked: hub.toggleExp("plan") } }
                        Row { anchors { right: parent.right; verticalCenter: parent.verticalCenter } spacing: 6; height: parent.height
                            Text { text: "Sort by"; color: "#8A8A94"; font.pixelSize: 13; anchors.verticalCenter: parent.verticalCenter; rightPadding: 4 }
                            Repeater { model: ["Rank", "Rating", "Date added", "Release date"]
                                Pill { label: modelData; on: hub.planSort === modelData; onClicked: hub.planSort = modelData } } } }
                    Shelf {
                        id: planShelf
                        readonly property bool any: ["TV", "Anime", "Movies"].some(function (k) { return ((skCol.lst.plan || {})[k] || []).length > 0 })
                        readonly property string tab: ((skCol.lst.plan || {})[hub.planTab] || []).length > 0 ? hub.planTab
                            : (["TV", "Anime", "Movies"].filter(function (k) { return ((skCol.lst.plan || {})[k] || []).length > 0 })[0] || "TV")
                        cards: { showInfo.rev; return showInfo.planList(tab, hub.planSort) }
                        expanded: hub.exp.plan === true
                    }
                }

                Divider { visible: library.sections.length > 0 }
                Column {
                    id: localCol
                    visible: library.sections.length > 0
                    width: parent.width; spacing: 14
                    readonly property var sec: {
                        var s = library.sections
                        for (var i = 0; i < s.length; i++) if (s[i].label === hub.localTab) return s[i]
                        return s.length ? s[0] : ({ items: [] })
                    }
                    Item { width: parent.width; height: 30
                        Row { spacing: 6; height: parent.height
                            SecTitle { text: "Found Local"; rightPadding: 10 }
                            Repeater { model: library.sections
                                Pill { label: modelData.label + " · " + modelData.items.length; on: localCol.sec.label === modelData.label; onClicked: hub.localTab = modelData.label } }
                            Item { width: 6; height: 1 }
                            SeeAll { visible: localCol.sec.items.length > 7; open: hub.exp.local === true; onClicked: hub.toggleExp("local") } } }
                    Shelf { local: true; cards: localCol.sec.items; expanded: hub.exp.local === true }
                }
            }

            Text {
                visible: hub.query !== "" && !hubHasHits()
                topPadding: 40; text: "Nothing in your library matches “" + hub.query + "”"; color: hub.text2; font.pixelSize: 14
                function hubHasHits() {
                    var secs = library.sections
                    for (var i = 0; i < secs.length; i++) for (var j = 0; j < secs[i].items.length; j++) if (hub.matches(secs[i].items[j].title)) return true
                    return false
                }
            }

            Repeater {
                model: library.sections
                Column {
                    readonly property var hits: modelData.items.filter(function (x) { return hub.matches(x.title) })
                    visible: !hub.skHome && hits.length > 0
                    width: homeCol.width; spacing: 14; bottomPadding: 34
                    Row {
                        spacing: 10
                        Text { id: secT; text: modelData.label; color: hub.text1; font.pixelSize: 18; font.weight: Font.DemiBold }
                        Text { text: parent.parent.hits.length; color: hub.text2; font.pixelSize: 13; anchors.baseline: secT.baseline }
                    }
                    Flow {
                        id: secFlow
                        width: parent.width; spacing: 24
                        property int shown: 30          // a screenful at a time as you scroll (big libraries)
                        Repeater {
                            model: parent.parent.hits.slice(0, secFlow.shown)
                            Poster { card: modelData; onOpen: hub.openShow(modelData.id) }
                        }
                        function more() { if (shown < parent.hits.length && hub.nearEnd(secFlow)) { shown += 30; Qt.callLater(more) } }
                        Connections { target: homeFlick; function onContentYChanged() { secFlow.more() } }
                        onHeightChanged: Qt.callLater(more)
                    }
                }
            }
        }
    }

    // ------------------------------------------------------------------ show / movie page
    Flickable {
        id: showFlick
        visible: hub.page === "show"
        x: 0; y: top.height
        width: hub.width / hub.zoom; height: (hub.height - top.height) / hub.zoom
        scale: hub.zoom; transformOrigin: Item.TopLeft
        contentHeight: band.height + (movieRow.visible ? movieRow.height + 48 : Math.max(listCol.implicitHeight, sideCol.visible ? sideCol.implicitHeight + 48 : 0) + 68)
        clip: true; boundsBehavior: Flickable.StopAtBounds; interactive: false
        ScrollBar.vertical: ScrollBar {}
        PlainWheel { target: showFlick }

        readonly property bool remote: hub.cur.remote === true
        readonly property bool isMovie: (hub.cur.versions || []).length > 0 || (remote && hub.cur.skKind === "movies")
        readonly property string firstPath: (hub.cur.paths || [""])[0] || ""
        // MyAnimeList has an entry per season, so there the match is the one of the season you're looking at
        readonly property string service: { tracker.rev; return remote ? ((hub.cur.sid || 0) < 0 ? "MyAnimeList" : "Simkl") : tracker.serviceFor(firstPath) }
        readonly property string matchPath: {
            if (service !== "MyAnimeList" || isMovie || remote) return firstPath
            var eps = (hub.cur.seasons || []).length && listCol.season ? (listCol.season.eps || []) : []
            for (var i = 0; i < eps.length; i++) if (eps[i].path && eps[i].simkl !== true && (eps[i].season || 0) > 0) return eps[i].path
            return firstPath
        }
        readonly property string matchText: { tracker.rev; return matchPath !== "" ? tracker.matchFor(matchPath) : "" }
        readonly property bool tracked: { tracker.rev; return tracker.tracks(firstPath) }
        readonly property bool unmatched: { tracker.rev; return matchPath !== "" && tracker.noMatch(matchPath) }

        Rectangle {
            id: band
            width: parent.width; height: Math.max(225, bandCol.implicitHeight) + 56
            color: Qt.darker(hub.cur.bg || "#222", 1.25)
            Rectangle { anchors { left: parent.left; right: parent.right; bottom: parent.bottom } height: 1; color: "#1E1E24" }
            Art {
                id: bandArt
                x: 32; y: 28; width: 150; height: 225; titleOnArt: !hub.cur.art
                card: hub.cur.remote ? Object.assign({}, hub.cur, { art: hub.cur.art || hub.si.poster || "" }) : (hub.cur.id ? hub.cur : ({}))
            }
            Column {
                id: bandCol
                anchors { left: bandArt.right; leftMargin: 28; right: parent.right; rightMargin: nextCard.visible ? 32 + nextCard.width + 28 : 32; bottom: parent.bottom; bottomMargin: 28 }
                spacing: 10
                Row {
                    spacing: 10
                    Text { text: (hub.cur.kindLabel || "").toUpperCase(); color: "#BFFFFFFF"; font.pixelSize: 12; font.weight: Font.DemiBold; font.letterSpacing: 1; anchors.verticalCenter: parent.verticalCenter }
                    Rectangle {
                        visible: hub.siOk && (hub.si.badge || "") !== ""
                        height: 20; radius: 10; width: stRow.implicitWidth + 16; anchors.verticalCenter: parent.verticalCenter
                        color: hub.si.badgeGreen ? "#295BD69A" : "#33FFFFFF"
                        Row { id: stRow; anchors.centerIn: parent; spacing: 5
                            Rectangle { visible: hub.si.badgeGreen === true; width: 6; height: 6; radius: 3; color: "#5BD69A"; anchors.verticalCenter: parent.verticalCenter }
                            Text { text: hub.si.badge || ""; color: hub.si.badgeGreen ? "#7FE3B2" : "#E8E8EC"; font.pixelSize: 11; font.weight: Font.Bold; font.letterSpacing: 0.4 } }
                    }
                    Rectangle {
                        visible: showFlick.remote
                        height: 20; radius: 10; width: ndT.implicitWidth + 16; anchors.verticalCenter: parent.verticalCenter; color: "#1FFFFFFF"
                        Text { id: ndT; anchors.centerIn: parent; text: "NOT ON YOUR DRIVE"; color: "#D8D8DE"; font.pixelSize: 11; font.weight: Font.Bold; font.letterSpacing: 0.4 }
                    }
                }
                Text { width: parent.width; text: hub.cur.title || ""; color: hub.text1; font.pixelSize: 40; font.weight: Font.Bold; wrapMode: Text.WordWrap; maximumLineCount: 2; elide: Text.ElideRight; lineHeight: 1.05 }
                Text { width: parent.width; text: hub.siOk && hub.si.line ? hub.si.line : (showFlick.remote ? (hub.si.loading ? "Loading from " + showFlick.service + "…" : "") : (hub.cur.summary || "")); color: "#D1FFFFFF"; font.pixelSize: 14; elide: Text.ElideRight }
                Flow {
                    visible: hub.siOk && (hub.si.chips || []).length > 0
                    width: parent.width; spacing: 8
                    Repeater {
                        model: hub.siOk ? hub.si.chips : []
                        Rectangle {
                            height: 26; radius: 13; width: chipRow.implicitWidth + 20; color: "#52000000"; border.color: "#24FFFFFF"
                            Row { id: chipRow; anchors.centerIn: parent; spacing: 5
                                Text { visible: modelData.star; text: "\u2605"; color: "#F5C451"; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter }
                                Text { text: modelData.text; color: "#E8E8EC"; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter } }
                        }
                    }
                }
                Text {
                    visible: hub.siOk && (hub.si.overview || "") !== ""
                    width: Math.min(parent.width, 640); text: hub.si.overview || ""; color: "#C7FFFFFF"; font.pixelSize: 14; lineHeight: 1.15
                    wrapMode: Text.WordWrap; maximumLineCount: 3; elide: Text.ElideRight
                }
                // what it's matched to
                Row {
                    visible: !showFlick.remote && showFlick.tracked && (showFlick.matchText !== "" || showFlick.unmatched)
                    spacing: 6
                    Image { source: showFlick.matchText !== "" ? "icons/simkl_watched.svg" : "icons/simkl_none.svg"; width: 14; height: 14; sourceSize: Qt.size(Math.ceil(14 * hub.zk), Math.ceil(14 * hub.zk)); anchors.verticalCenter: parent.verticalCenter }
                    Text { anchors.verticalCenter: parent.verticalCenter; color: "#BFFFFFFF"; font.pixelSize: 13
                        text: showFlick.matchText !== "" ? "Matched on " + showFlick.service + " as " + showFlick.matchText : "No match on " + showFlick.service }
                    Text { anchors.verticalCenter: parent.verticalCenter; leftPadding: 4; text: showFlick.matchText !== "" ? "Wrong match?" : "Pick the right title"; color: "#FFFFFF"; font.pixelSize: 13; font.underline: true
                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                            onClicked: { tracker.setContext(showFlick.matchPath); matchField.text = hub.cur.title; tracker.search(hub.cur.title); matchPop.open() } } }
                }
                Item { width: 1; height: 8 }
                Item {
                    width: parent.width; height: 42
                    Row {
                        id: remoteBtns
                        visible: showFlick.remote
                        spacing: 10
                        Button {
                            id: rExtBtn
                            visible: hub.siOk && hub.si.movie === true && hub.si.ext !== undefined      // shows: the season buttons and each episode's own
                            height: 42; leftPadding: 18; rightPadding: 18
                            onClicked: showInfo.openUrl(hub.si.ext.url)
                            contentItem: Row { spacing: 8
                                Image { source: "icons/ext_logo.png"; width: 18; height: 18; sourceSize: Qt.size(Math.ceil(18 * hub.zk), Math.ceil(18 * hub.zk)); mipmap: true; anchors.verticalCenter: parent.verticalCenter }
                                Text { text: rExtBtn.visible ? hub.si.ext.label : ""; color: "#1A1206"; font.pixelSize: 14; font.weight: Font.Bold; anchors.verticalCenter: parent.verticalCenter } }
                            background: Rectangle { radius: 10; color: rExtBtn.hovered ? Qt.lighter(hub.accent, 1.08) : hub.accent }
                        }
                        SiteButton { visible: hub.siOk && hub.si.movie === true; logo: visible ? hub.si.alt.icon : ""; tip: visible ? hub.si.alt.tip : ""; onClicked: showInfo.openUrl(hub.si.alt.url) }
                        Button {
                            id: rSkBtn
                            visible: hub.siOk && hub.si.movie === true
                            height: 42; leftPadding: 16; rightPadding: 16
                            onClicked: showInfo.openUrl(hub.si.simklUrl)
                            contentItem: Row { spacing: 8
                                Image { source: "icons/open_external.svg"; width: 15; height: 15; sourceSize: Qt.size(Math.ceil(15 * hub.zk), Math.ceil(15 * hub.zk)); anchors.verticalCenter: parent.verticalCenter }
                                Text { text: "Open on Simkl"; color: hub.text1; font.pixelSize: 14; font.weight: Font.DemiBold; anchors.verticalCenter: parent.verticalCenter } }
                            background: Rectangle { radius: 10; color: rSkBtn.hovered ? "#66000000" : "#47000000"; border.color: "#2EFFFFFF" }
                        }
                        Button {
                            id: rWBtn
                            visible: hub.siOk && hub.si.movie === true && !hub.si.watched && hub.si.released === true
                            height: 42; leftPadding: 16; rightPadding: 16
                            onClicked: { showInfo.markMovieWatched(hub.cur.sid); hub.toast(hub.cur.title + " · marked as watched on Simkl") }
                            contentItem: Row { spacing: 8
                                Image { source: "icons/check_green.svg"; width: 16; height: 16; sourceSize: Qt.size(Math.ceil(16 * hub.zk), Math.ceil(16 * hub.zk)); anchors.verticalCenter: parent.verticalCenter }
                                Text { text: "Mark as watched"; color: hub.text1; font.pixelSize: 14; font.weight: Font.DemiBold; anchors.verticalCenter: parent.verticalCenter } }
                            background: Rectangle { radius: 10; color: rWBtn.hovered ? "#66000000" : "#47000000"; border.color: "#2EFFFFFF" }
                        }
                    }
                    Button {
                        id: resumeBtn
                        visible: !showFlick.remote
                        height: 42
                        text: hub.cur.resume ? hub.cur.resume.label : ""
                        onClicked: hub.play(hub.cur.resume.path, showFlick.isMovie ? [hub.cur.resume.path] : hub.cur.paths)
                        contentItem: Row { spacing: 8
                            Image { source: "icons/play_dark.svg"; width: 14; height: 14; sourceSize: Qt.size(Math.ceil(14 * hub.zk), Math.ceil(14 * hub.zk)); anchors.verticalCenter: parent.verticalCenter }
                            Text { text: resumeBtn.text; color: "#1A1206"; font.pixelSize: 14; font.weight: Font.Bold; anchors.verticalCenter: parent.verticalCenter } }
                        leftPadding: 18; rightPadding: 18
                        background: Rectangle { radius: 10; color: resumeBtn.hovered ? Qt.lighter(hub.accent, 1.08) : hub.accent }
                    }
                    // the season you're looking at on ext.to + uindex.org (anime: nyaa.si), then its Simkl / MyAnimeList page
                    Row {
                        id: siteBtns
                        visible: !showFlick.isMovie && hub.si.movie !== true
                        x: (showFlick.remote ? (remoteBtns.width > 0 ? remoteBtns.width + 10 : 0) : resumeBtn.width + 10)
                        spacing: 10
                        readonly property bool anime: hub.siOk ? hub.si.anime === true : hub.curId.indexOf("anime:") === 0
                        readonly property int season: { var s = listCol.season; return s && s.eps && s.eps.length ? (s.eps[0].season || 0) : 0 }
                        // names on the Simkl / MyAnimeList buttons only when they fit
                        readonly property bool wide: parent.width - x - (bandBtns.visible ? bandBtns.width + 20 : 0) >= (anime ? 470 : 320)
                        Repeater {
                            model: siteBtns.visible ? showInfo.seasonLinks(hub.siOk ? hub.si.title : (hub.cur.title || ""), hub.siOk ? (hub.si.altTitle || "") : "", siteBtns.season, siteBtns.anime) : []
                            SiteButton { logo: modelData.icon; label: modelData.code; tip: modelData.tip; onClicked: showInfo.openUrl(modelData.url) }
                        }
                        SiteButton { visible: hub.siOk && (hub.si.simklUrl || "") !== ""; logo: "simkl_logo.png"; label: siteBtns.wide ? "Open on Simkl" : ""; tip: "Open on Simkl"; onClicked: showInfo.openUrl(hub.si.simklUrl) }
                        SiteButton { visible: hub.siOk && (hub.si.malUrl || "") !== ""; logo: "mal_logo.png"; label: siteBtns.wide ? "Open on MyAnimeList" : ""; tip: "Open on MyAnimeList"
                            onClicked: showInfo.openUrl((hub.si.malUrls || {})[String(siteBtns.season)] || hub.si.malUrl) }
                    }
                    Row {
                        id: bandBtns
                        visible: !showFlick.remote
                        anchors.right: parent.right; spacing: 10
                        Button {
                            id: dropBtn
                            visible: showFlick.tracked
                            height: 42; leftPadding: 16; rightPadding: 16
                            onClicked: hub.askConfirm("drop", dropBtn)
                            contentItem: Row { spacing: 8
                                Image { source: "icons/drop.svg"; width: 16; height: 16; sourceSize: Qt.size(Math.ceil(16 * hub.zk), Math.ceil(16 * hub.zk)); anchors.verticalCenter: parent.verticalCenter }
                                Text { text: "Drop"; color: hub.text1; font.pixelSize: 14; font.weight: Font.DemiBold; anchors.verticalCenter: parent.verticalCenter } }
                            background: Rectangle { radius: 10; color: dropBtn.hovered ? "#66000000" : "#47000000"; border.color: "#2EFFFFFF" }
                        }
                        Button {
                            id: delBtn
                            width: 42; height: 42; padding: 0
                            onClicked: hub.askConfirm("delete", delBtn)
                            ToolTip.visible: hovered; ToolTip.delay: 400; ToolTip.text: "Delete " + (hub.cur.title || "")
                            contentItem: Item { Image { anchors.centerIn: parent; source: "icons/bin.svg"; width: 18; height: 18; sourceSize: Qt.size(Math.ceil(18 * hub.zk), Math.ceil(18 * hub.zk)) } }
                            background: Rectangle { radius: 10; color: delBtn.hovered ? "#66000000" : "#47000000"; border.color: "#2EFFFFFF" }
                        }
                    }
                }
            }
        }

        // next episode (Simkl)
        Rectangle {
            id: nextCard
            parent: band
            visible: hub.siOk && hub.si.next && hub.si.next.code !== undefined
            anchors { right: parent.right; rightMargin: 32; verticalCenter: parent.verticalCenter }
            width: 330; height: ncCol.implicitHeight + 36; radius: 14; color: "#61000000"; border.color: "#24FFFFFF"
            Column {
                id: ncCol
                x: 18; y: 18; width: parent.width - 36; spacing: 12
                Text { text: nextCard.visible ? (hub.si.next.label || "NEXT EPISODE") : ""; color: "#B3FFFFFF"; font.pixelSize: 11; font.weight: Font.Bold; font.letterSpacing: 0.9 }
                Column { width: parent.width; spacing: 3
                    Text { width: parent.width; text: nextCard.visible ? hub.si.next.code : ""; color: hub.text1; font.pixelSize: 17; font.weight: Font.Bold; elide: Text.ElideRight }
                    Text { width: parent.width; text: nextCard.visible ? hub.si.next.when : ""; color: "#C7FFFFFF"; font.pixelSize: 13; wrapMode: Text.WordWrap } }
                Row { spacing: 8
                    Text { id: bigT; text: nextCard.visible ? hub.si.next.big : ""; color: hub.accent; font.pixelSize: 34; font.weight: Font.Bold; font.features: { "tnum": 1 } }
                    Text { anchors.baseline: bigT.baseline; text: nextCard.visible ? hub.si.next.small : ""; color: "#B3FFFFFF"; font.pixelSize: 13 } }
            }
        }

        // your progress + show details (Simkl)
        Column {
            id: sideCol
            visible: hub.siOk && !showFlick.isMovie
            x: showFlick.width - 32 - width; y: band.height + 20 + 48
            width: 330; spacing: 14
            Rectangle {
                width: parent.width; height: pc.implicitHeight + 32; radius: 14; color: "#17171C"; border.color: "#24242C"
                Column {
                    id: pc; x: 18; y: 16; width: parent.width - 36; spacing: 12
                    readonly property var p: hub.si.progress || ({})
                    Text { text: "YOUR PROGRESS"; color: hub.text2; font.pixelSize: 11; font.weight: Font.Bold; font.letterSpacing: 0.9 }
                    Row { spacing: 8
                        Text { id: pcBig; text: (pc.p.watched || 0) + " / " + (pc.p.aired || 0); color: hub.text1; font.pixelSize: 28; font.weight: Font.Bold; font.features: { "tnum": 1 } }
                        Text { anchors.baseline: pcBig.baseline; text: "aired episodes watched"; color: hub.text2; font.pixelSize: 13 } }
                    Rectangle { width: parent.width; height: 6; radius: 3; color: "#2A2A32"
                        Rectangle { width: Math.max(6, parent.width * (pc.p.frac || 0)); height: 6; radius: 3; color: hub.accent } }
                    Column { width: parent.width; spacing: 7
                        InfoLine { k: "Left to catch up"; v: pc.p.left || "" }
                        InfoLine { k: "Up next for you"; v: pc.p.upNext || "" }
                        InfoLine { k: pc.p.sinceLabel || "Watching since"; v: pc.p.since || "" }
                        InfoLine { k: "On " + (hub.si.service || "Simkl") + " as"; v: pc.p.status || "" } }
                }
            }
            Rectangle {
                width: parent.width; height: ic.implicitHeight + 32; radius: 14; color: "#17171C"; border.color: "#24242C"
                Column {
                    id: ic; x: 18; y: 16; width: parent.width - 36; spacing: 10
                    readonly property var i: hub.si.info || ({})
                    Text { text: "SHOW"; color: hub.text2; font.pixelSize: 11; font.weight: Font.Bold; font.letterSpacing: 0.9 }
                    Column { width: parent.width; spacing: 7
                        InfoLine { k: "Status"; v: ic.i.status || "" }
                        InfoLine { k: "Airs"; v: ic.i.airs || "" }
                        InfoLine { k: ic.i.networkLabel || "Network"; v: ic.i.network || "" }
                        InfoLine { k: "Episodes"; v: ic.i.episodes || "" } }
                }
            }
            Rectangle {
                visible: showFlick.remote
                width: parent.width; height: noteT.implicitHeight + 32; radius: 14; color: "#14141A"; border.color: "#24242C"
                Image { x: 18; y: 17; source: "icons/folder_missing.svg"; width: 20; height: 20; sourceSize: Qt.size(Math.ceil(20 * hub.zk), Math.ceil(20 * hub.zk)); opacity: 0.6 }
                Text { id: noteT; x: 50; y: 16; width: parent.width - 68; wrapMode: Text.WordWrap; color: hub.text2; font.pixelSize: 13; lineHeight: 1.15
                    text: "Save the episodes in your library folder and they show up here, ready to play." }
            }
            Text { leftPadding: 4; text: "Info from " + (hub.si.service || "Simkl") + " · " + (hub.si.updated || ""); color: "#6E6E78"; font.pixelSize: 12 }
        }

        // a movie that isn't in your folder: details from Simkl
        Row {
            id: movieRow
            visible: showFlick.remote && showFlick.isMovie && hub.siOk
            x: 32; y: band.height + 26; width: showFlick.width - 64; spacing: 20
            readonly property real cw: (width - 40) / 3
            height: 186
            Repeater {
                model: [{ t: "MOVIE", rows: hub.si.details || [] }, { t: "ON SIMKL", rows: hub.si.mine || [] }]
                Rectangle {
                    width: movieRow.cw; height: movieRow.height; radius: 14; color: "#17171C"; border.color: "#24242C"
                    Column {
                        x: 18; y: 16; width: parent.width - 36; spacing: 10
                        Text { text: modelData.t; color: hub.text2; font.pixelSize: 11; font.weight: Font.Bold; font.letterSpacing: 0.9 }
                        Column { width: parent.width; spacing: 7
                            Repeater { model: modelData.rows; InfoLine { k: modelData.k; v: modelData.v } } }
                    }
                }
            }
            Rectangle {
                width: movieRow.cw; height: movieRow.height; radius: 14; color: "#14141A"; border.color: "#24242C"
                Column {
                    x: 18; y: 16; width: parent.width - 36; spacing: 10
                    Row { spacing: 12; width: parent.width
                        Image { source: "icons/folder_missing.svg"; width: 20; height: 20; sourceSize: Qt.size(Math.ceil(20 * hub.zk), Math.ceil(20 * hub.zk)); opacity: 0.6 }
                        Text { width: parent.width - 32; wrapMode: Text.WordWrap; color: hub.text2; font.pixelSize: 13; lineHeight: 1.15
                            text: "Save it in your library folder and this page turns into the normal movie page with a Play button." } }
                    Text { leftPadding: 32; text: "Info from " + (hub.si.service || "Simkl") + " · " + (hub.si.updated || ""); color: "#6E6E78"; font.pixelSize: 12 }
                }
            }
        }

        Column {
            id: listCol
            visible: !(showFlick.remote && showFlick.isMovie)
            y: band.height + 20
            x: 32; width: showFlick.width - 64 - (sideCol.visible ? sideCol.width + 28 : 0)
            // season tabs
            Row {
                visible: !showFlick.isMovie && hub.seasonsAll.length > 1
                spacing: 6; bottomPadding: 14
                Repeater {
                    model: showFlick.isMovie ? [] : hub.seasonsAll
                    Rectangle {
                        height: 34; radius: 17; width: sT.implicitWidth + 28
                        readonly property bool on: listCol.season !== null && listCol.season.label === modelData.label
                        readonly property bool now: modelData.label === listCol.watchingSeason      // the one you're in the middle of
                        color: now ? (on ? "#BFEFD3" : sM.containsMouse ? "#1E3A2B" : "#16291F") : on ? "#F2F2F4" : (sM.containsMouse ? "#1C1C22" : "transparent")
                        border.color: now ? (on ? "#BFEFD3" : "#2F5E45") : on ? "#F2F2F4" : "#2E2E36"
                        Text { id: sT; anchors.centerIn: parent; text: modelData.label; color: parent.on ? "#111114" : parent.now ? "#8FDDB0" : "#C8C8D0"; font.pixelSize: 13; font.weight: Font.DemiBold }
                        MouseArea { id: sM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: hub.seasonLabel = modelData.label }
                    }
                }
            }
            readonly property string watchingSeason: showFlick.isMovie ? "" : showInfo.watchingSeason(hub.seasonsAll, hub.cur.resume ? hub.cur.resume.path : "")
            readonly property var season: {
                var s = hub.seasonsAll
                if (!s.length) return null
                for (var i = 0; i < s.length; i++) if (s[i].label === hub.seasonLabel) return s[i]
                if (showFlick.remote) {           // open on the season with your next episode
                    for (var k = 0; k < s.length; k++) if (s[k].eps.some(function (e) { return e.ext })) return s[k]
                    return s[s.length - 1]
                }
                return s[Math.min(hub.seasonIdx, s.length - 1)]
            }
            // your files and the ones you still have to watch first (in order); below the line the ones
            // you've watched and no longer have. Watched but still on the drive stays where it is.
            function gone(e) { return e.watched === true && e.simkl === true }
            readonly property var rows: showFlick.isMovie ? (hub.cur.versions || []) : (season
                ? season.eps.filter(function (e) { return !gone(e) }).concat(season.eps.filter(gone))
                : [])
            Row {
                x: 12; spacing: 10; bottomPadding: 8
                Text { id: lt; text: showFlick.isMovie ? "Versions" : (listCol.season ? listCol.season.label : ""); color: hub.text1; font.pixelSize: 16; font.weight: Font.DemiBold }
                Text { anchors.baseline: lt.baseline; color: hub.text2; font.pixelSize: 13
                    readonly property int n: listCol.rows.filter(function (r) { return r.simkl !== true }).length
                    text: showFlick.remote ? "From " + showFlick.service + " · nothing of this show is on your drive yet" : showFlick.isMovie ? "Found in your folder" : (hub.siOk ? "" : (n + (n === 1 ? " episode" : " episodes") + " in folder")) }
            }
            // long shows (One Piece: 1,100+ episodes) build their rows 40 at a time as you scroll
            property int shown: 40
            onRowsChanged: shown = 40
            function more() {
                if (hub.page !== "show" || shown >= rows.length) return
                var bottom = listCol.y + listCol.height
                if (bottom - (showFlick.contentY + showFlick.height) < showFlick.height) { shown += 40; Qt.callLater(more) }
            }
            onHeightChanged: Qt.callLater(more)
            Connections { target: showFlick; function onContentYChanged() { listCol.more() } }
            Repeater {
                model: listCol.rows.slice(0, listCol.shown)
                Item {
                    // a line above the first episode that's watched and gone
                    readonly property bool sepOn: !showFlick.isMovie && index > 0 && listCol.gone(modelData) && !listCol.gone(listCol.rows[index - 1])
                    width: listCol.width; height: 92 + (sepOn ? 34 : 0)
                    Rectangle {
                        visible: parent.sepOn
                        x: 12; y: 16; width: parent.width - 24; height: 2; radius: 1
                        gradient: Gradient { orientation: Gradient.Horizontal
                            GradientStop { position: 0.0; color: "#00F59A23" }
                            GradientStop { position: 0.12; color: hub.accent }
                            GradientStop { position: 0.88; color: hub.accent }
                            GradientStop { position: 1.0; color: "#00F59A23" } }
                    }
                    Rectangle {
                        y: sepOn ? 34 : 0
                        width: listCol.width; height: 92; radius: 12
                        color: rowM.containsMouse || binM.containsMouse ? "#1C1C22" : "transparent"
                        readonly property bool sk: modelData.simkl === true
                        opacity: sk && modelData.future && !modelData.soon ? 0.6 : 1
                        // not on your drive, already out, not watched yet: pointing at it offers "Mark as watched"
                        readonly property bool canMark: sk && !modelData.watched && modelData.future !== true && ((hub.si.sid || 0) > 0 ? simkl.connected : (hub.si.sid || 0) < 0)
                        MouseArea { id: rowM; anchors.fill: parent; hoverEnabled: true; cursorShape: parent.sk ? Qt.ArrowCursor : Qt.PointingHandCursor
                            onClicked: if (!parent.sk) hub.play(modelData.path, showFlick.isMovie ? [modelData.path] : hub.cur.paths) }
                        Rectangle {
                            id: still
                            x: 12; anchors.verticalCenter: parent.verticalCenter; width: 128; height: 72; radius: 8; clip: true
                            color: parent.sk || modelData.watched ? "#17171C" : Qt.darker(hub.cur.bg || "#222", 1.4)
                            border.color: (parent.sk || modelData.watched) && stImg.status !== Image.Ready ? "#2E2E36" : "transparent"
                            // watched and gone: no picture, just a quiet tick
                            readonly property bool gone: listCol.gone(modelData)
                            readonly property bool near: { hub.sViewY; hub.sViewH; return hub.inShowView(still) }
                            Image { id: stImg; anchors.fill: parent; source: still.gone || !still.near ? "" : (modelData.still || ""); fillMode: Image.PreserveAspectCrop; asynchronous: true; sourceSize.width: Math.ceil(256 * hub.zk) }
                            Image { visible: modelData.watched === true && stImg.status !== Image.Ready; anchors.centerIn: parent; source: "icons/check_green.svg"; width: 22; height: 22; sourceSize: Qt.size(Math.ceil(22 * hub.zk), Math.ceil(22 * hub.zk)); opacity: 0.6 }
                            Image { visible: !modelData.watched && parent.parent.sk && stImg.status !== Image.Ready; anchors.centerIn: parent; source: modelData.missing ? "icons/folder_missing.svg" : "icons/clock.svg"; width: 22; height: 22; sourceSize: Qt.size(Math.ceil(22 * hub.zk), Math.ceil(22 * hub.zk))
                                opacity: showFlick.remote && modelData.missing ? 0.55 : 1 }
                        }
                        Column {
                            anchors { left: still.right; leftMargin: 16; right: rightBox.left; rightMargin: 12; verticalCenter: parent.verticalCenter }
                            spacing: 4
                            Text { width: parent.width; text: showFlick.isMovie ? modelData.name : modelData.label; color: hub.text1; font.pixelSize: 15; font.weight: Font.DemiBold; elide: Text.ElideRight }
                            Text { width: parent.width; text: modelData.info + (modelData.watched && modelData.partial ? " · stopped with " + modelData.left : ""); color: hub.text2; font.pixelSize: 13; elide: Text.ElideRight }
                        }
                        Row {
                            id: rightBox
                            anchors { right: parent.right; rightMargin: 12; verticalCenter: parent.verticalCenter }
                            spacing: 8
                            Item {
                                width: 210; height: 36
                                // "Watched"; hover it to mark the episode as not watched
                                Rectangle {
                                    visible: modelData.watched
                                    anchors { right: parent.right; rightMargin: -10; verticalCenter: parent.verticalCenter }
                                    height: 30; radius: 15; width: wRow.implicitWidth + 20
                                    color: uwM.containsMouse ? "#1FF59A23" : "transparent"; border.color: uwM.containsMouse ? "#59F59A23" : "transparent"
                                    Row {
                                        id: wRow; anchors.centerIn: parent; spacing: 8
                                        Image { source: uwM.containsMouse ? "icons/undo.svg" : "icons/check_green.svg"; width: 16; height: 16; sourceSize: Qt.size(Math.ceil(16 * hub.zk), Math.ceil(16 * hub.zk)); anchors.verticalCenter: parent.verticalCenter }
                                        Text { text: uwM.containsMouse ? "Mark as not watched" : "Watched"; color: uwM.containsMouse ? "#FFC27A" : hub.text2; font.pixelSize: 13
                                            font.weight: uwM.containsMouse ? Font.DemiBold : Font.Normal; anchors.verticalCenter: parent.verticalCenter }
                                    }
                                    MouseArea {
                                        id: uwM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            var sid = hub.si.sid || 0
                                            var sks = modelData.skSeason !== undefined ? modelData.skSeason : modelData.season    // Simkl's numbering
                                            if (modelData.simkl === true) showInfo.unwatchEpisode(sid, sks, modelData.episode)
                                            else { tracker.unwatchPath(modelData.path); if (sid) showInfo.forgetSeen(sid, sks, modelData.episode) }
                                            hub.toast((hub.cur.title || "") + " · " + (modelData.code || "") + " marked as not watched")
                                        }
                                    }
                                }
                                Row {
                                    visible: modelData.partial === true && !modelData.watched
                                    anchors { right: parent.right; verticalCenter: parent.verticalCenter }
                                    spacing: 8
                                    Rectangle { width: 90; height: 4; radius: 2; color: "#2A2A32"; anchors.verticalCenter: parent.verticalCenter
                                        Rectangle { width: Math.max(3, 90 * modelData.progress); height: 4; radius: 2; color: hub.accent } }
                                    Text { text: modelData.left || ""; color: hub.text2; font.pixelSize: 13; anchors.verticalCenter: parent.verticalCenter }
                                }
                                Rectangle {
                                    id: markBtn
                                    readonly property bool hov: rowM.containsMouse || mwM.containsMouse
                                    visible: parent.parent.parent.canMark && hov
                                    anchors { right: parent.right; rightMargin: -10; verticalCenter: parent.verticalCenter }
                                    height: 30; radius: 15; width: mwRow.implicitWidth + 20
                                    color: mwM.containsMouse ? "#295BD69A" : "#14FFFFFF"; border.color: mwM.containsMouse ? "#665BD69A" : "#24FFFFFF"
                                    Row {
                                        id: mwRow; anchors.centerIn: parent; spacing: 8
                                        Image { source: "icons/check_green.svg"; width: 16; height: 16; sourceSize: Qt.size(Math.ceil(16 * hub.zk), Math.ceil(16 * hub.zk)); anchors.verticalCenter: parent.verticalCenter }
                                        Text { text: "Mark as watched"; color: mwM.containsMouse ? "#7FE3B2" : "#E8E8EC"; font.pixelSize: 13; font.weight: Font.DemiBold; anchors.verticalCenter: parent.verticalCenter }
                                    }
                                    MouseArea {
                                        id: mwM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            showInfo.watchEpisode(hub.si.sid || 0, modelData.skSeason !== undefined ? modelData.skSeason : modelData.season, modelData.episode)
                                            hub.toast((hub.cur.title || "") + " · " + (modelData.code || "") + " marked as watched")
                                        }
                                    }
                                }
                                Rectangle {
                                    visible: modelData.missing === true && !modelData.watched && !showFlick.remote && !markBtn.visible
                                    anchors { right: parent.right; verticalCenter: parent.verticalCenter }
                                    height: 24; radius: 12; width: misT.implicitWidth + 18; color: "#24F59A23"
                                    Text { id: misT; anchors.centerIn: parent; text: "Out now · not in your folder"; color: "#FFC27A"; font.pixelSize: 12; font.weight: Font.DemiBold }
                                }
                                Rectangle {
                                    visible: modelData.future === true
                                    anchors { right: parent.right; verticalCenter: parent.verticalCenter }
                                    height: 24; radius: 12; width: futT.implicitWidth + 18; color: modelData.soon ? "#1E1E26" : "transparent"
                                    Text { id: futT; anchors.centerIn: parent; text: modelData.whenText || ""; color: modelData.soon ? "#E8E8EC" : hub.text2; font.pixelSize: 12; font.weight: modelData.soon ? Font.DemiBold : Font.Normal }
                                }
                            }
                            Rectangle {
                                width: 36; height: 36; radius: 8
                                visible: modelData.ext === true
                                color: extM.containsMouse ? "#14FFFFFF" : "transparent"
                                opacity: extM.containsMouse ? 1 : 0.9
                                Image { anchors.centerIn: parent; source: "icons/ext_logo.png"; width: 22; height: 22; sourceSize: Qt.size(Math.ceil(22 * hub.zk), Math.ceil(22 * hub.zk)); smooth: true; mipmap: true }
                                MouseArea { id: extM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                    ToolTip.visible: containsMouse; ToolTip.delay: 400; ToolTip.text: "Find " + (modelData.code || "") + " on ext.to"
                                    onClicked: showInfo.openUrl(modelData.extUrl) }
                            }
                            Rectangle {
                                width: 36; height: 36; radius: 8
                                visible: modelData.ext === true && modelData.alt !== undefined && modelData.alt.url !== undefined
                                color: altM.containsMouse ? "#14FFFFFF" : "transparent"
                                opacity: altM.containsMouse ? 1 : 0.9
                                Image { anchors.centerIn: parent; source: parent.visible ? "icons/" + modelData.alt.icon : ""; width: 22; height: 22; smooth: true; mipmap: true }
                                MouseArea { id: altM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                    ToolTip.visible: containsMouse; ToolTip.delay: 400; ToolTip.text: parent.visible ? modelData.alt.tip : ""
                                    onClicked: showInfo.openUrl(modelData.alt.url) }
                            }
                            Item { visible: modelData.ext !== true && hub.siOk && !showFlick.isMovie; width: 80; height: 36 }
                            Rectangle {
                                width: 36; height: 36; radius: 8
                                opacity: parent.parent.sk ? 0 : 1; enabled: !parent.parent.sk
                                color: binM.containsMouse ? "#1FFF5A5A" : "transparent"
                                Image { anchors.centerIn: parent; source: binM.containsMouse ? "icons/bin_red.svg" : "icons/bin_grey.svg"; width: 17; height: 17; sourceSize: Qt.size(Math.ceil(17 * hub.zk), Math.ceil(17 * hub.zk)) }
                                MouseArea { id: binM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                    ToolTip.visible: containsMouse; ToolTip.delay: 500; ToolTip.text: "Delete " + (showFlick.isMovie ? modelData.name : modelData.code)
                                    onClicked: {
                                        var lbl = showFlick.isMovie ? modelData.name : modelData.code
                                        if (library.recycleFiles([modelData.path])) hub.toast(hub.cur.title + " · " + lbl + " moved to the Recycle Bin")
                                    }
                                }
                            }
                            Text { width: 64; anchors.verticalCenter: parent.verticalCenter; horizontalAlignment: Text.AlignRight
                                text: modelData.len || ""; color: "#C8C8D0"; font.pixelSize: 13; font.features: { "tnum": 1 } }
                        }
                    }
                }
            }
        }
    }

    // ------------------------------------------------------------------ delete / drop confirm (under the button)
    property string confirmMode: "delete"
    function askConfirm(mode, btn) {
        if (confirmPop.visible && confirmMode === mode) { confirmPop.close(); return }
        confirmMode = mode
        var p = bandBtns.mapToItem(hub, bandBtns.width, bandBtns.height)
        confirmPop.x = p.x - confirmPop.width
        confirmPop.y = p.y + 10
        confirmPop.open()
    }
    Popup {
        id: confirmPop
        parent: hub
        width: 290; padding: 14
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        background: Rectangle { color: "#1E1E24"; radius: 12; border.color: "#34343C" }
        readonly property string what: hub.cur.title || ""
        readonly property int n: hub.cur.count || 0
        readonly property string word: (hub.cur.versions || []).length ? (n === 1 ? "file" : "files") : (n === 1 ? "episode" : "episodes")
        contentItem: Column {
            spacing: 12
            Text {
                width: 262; wrapMode: Text.WordWrap; color: "#E8E8EC"; font.pixelSize: 13; lineHeight: 1.1
                text: hub.confirmMode === "drop"
                      ? "Drop " + confirmPop.what + "? It’s marked as Dropped on " + showFlick.service + ", and all " + confirmPop.n + " " + confirmPop.word + " in your folder go to the Recycle Bin, with their subtitles."
                      : "Delete " + confirmPop.what + " and all " + confirmPop.n + " " + confirmPop.word + " in your folder? They go to the Recycle Bin with their subtitles, and folders left empty go too."
            }
            Row {
                anchors.right: parent.right; spacing: 8
                Button {
                    id: cancelB; height: 34; leftPadding: 14; rightPadding: 14; text: "Cancel"; onClicked: confirmPop.close()
                    contentItem: Text { text: cancelB.text; color: "#F2F2F4"; font.pixelSize: 13; verticalAlignment: Text.AlignVCenter }
                    background: Rectangle { radius: 8; color: cancelB.hovered ? "#2E2E36" : "#26262C"; border.color: "#3A3A42" }
                }
                Button {
                    id: goB; height: 34; leftPadding: 14; rightPadding: 14; text: hub.confirmMode === "drop" ? "Drop" : "Delete"
                    contentItem: Text { text: goB.text; color: "#FFFFFF"; font.pixelSize: 13; font.weight: Font.DemiBold; verticalAlignment: Text.AlignVCenter }
                    background: Rectangle { radius: 8; color: goB.hovered ? "#F05A5F" : "#E5484D" }
                    onClicked: {
                        var t = hub.cur.title, n = confirmPop.n, w = confirmPop.word, paths = hub.cur.paths, drop = hub.confirmMode === "drop"
                        var svc = showFlick.service
                        if (drop) tracker.drop(paths[0])
                        confirmPop.close()
                        if (library.recycleFiles(paths)) {
                            hub.page = "home"
                            hub.toast(drop ? t + " dropped on " + svc + " · " + n + " " + w + " moved to the Recycle Bin" : t + " · " + n + " " + w + " moved to the Recycle Bin")
                        } else hub.toast("Couldn't move " + t + " to the Recycle Bin")
                    }
                }
            }
        }
    }

    // ------------------------------------------------------------------ wrong Simkl match
    Popup {
        id: matchPop
        parent: hub
        x: 32 + 150 + 28; y: top.height + band.height - 40
        width: 340; padding: 10
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        onClosed: tracker.setContext("")
        background: Rectangle { color: "#1E1E24"; radius: 12; border.color: "#34343C" }
        contentItem: Column {
            spacing: 6
            Text { text: "PICK THE RIGHT TITLE"; color: "#A8A8A8"; font.pixelSize: 11; font.weight: Font.DemiBold; font.letterSpacing: 0.6; leftPadding: 2 }
            TextField {
                id: matchField
                width: 320; height: 32
                placeholderText: "Search " + showFlick.service; placeholderTextColor: "#5E5E66"
                color: hub.text1; font.pixelSize: 13; selectByMouse: true; leftPadding: 10
                background: Rectangle { radius: 8; color: "#17171C"; border.color: matchField.activeFocus ? hub.accent : "#2E2E36" }
                onAccepted: tracker.search(text)
            }
            Text { visible: tracker.searching; text: "Searching…"; color: hub.text2; font.pixelSize: 12; leftPadding: 4 }
            Text { visible: !tracker.searching && tracker.results.length === 0; text: tracker.searchError !== "" ? tracker.searchError : "No results. Try another spelling."; wrapMode: Text.WordWrap; width: parent.width; color: hub.text2; font.pixelSize: 12; leftPadding: 4 }
            Repeater {
                model: tracker.results
                Rectangle {
                    width: 320; height: 34; radius: 6; color: mrM.containsMouse ? "#14FFFFFF" : "transparent"
                    Text { x: 10; anchors.verticalCenter: parent.verticalCenter; width: parent.width - 20; elide: Text.ElideRight; textFormat: Text.StyledText
                        text: modelData.title + "  <font color='#8E8E98'>" + modelData.year + "</font>"; color: hub.text1; font.pixelSize: 13 }
                    MouseArea { id: mrM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                        onClicked: { tracker.pick(index); matchPop.close() } }
                }
            }
        }
    }

    FolderDialog {
        id: libDlg
        title: "Choose your library folder"
        onAccepted: { settings.set("libPath", decodeURIComponent(String(selectedFolder).replace(/^file:\/{3}/, "")).replace(/\//g, "\\")); library.scan() }
    }
}
