import QtQuick
import QtQuick.Controls.Basic

// Native implementation of the approved V5 Sidebar. Models, navigation,
// playback, provider identity and badge queries remain owned by Hub.
Rectangle {
    id: root
    objectName: "librarySidebarLayout"
    property var shelves: ({})
    property string route: "home"
    property string filter: "All"
    property color accent: "#f59a23"
    property string motion: "full"
    property bool sidebarCollapsed: false
    property Component arBadgeFactory: null
    signal routeRequested(string route)
    signal filterRequested(string filter)
    signal openRequested(var card, var origin)
    signal playRequested(var card, var origin)
    signal collapseRequested()
    property alias contentY: mainFlick.contentY

    color: "#111216"
    readonly property bool narrowNav: width <= 620
    readonly property bool compactNav: sidebarCollapsed || width <= 820
    readonly property real railWidth: narrowNav ? width : compactNav ? 68 : width <= 1110 ? 198 : 236
    readonly property int navCols: width <= 450 ? 4 : 8
    readonly property real railHeight: narrowNav ? (sidebarCollapsed ? 48 : 16 + Math.ceil(8 / navCols) * 43 + (Math.ceil(8 / navCols) - 1) * 4) : height
    readonly property real pagePad: width <= 620 ? 15 : width <= 820 ? 20 : width <= 1110 ? 28 : Math.max(28, Math.min(64, width * .034))
    readonly property var primaryNav: [
        { route: "home", icon: "home", name: "Home" },
        { route: "library", icon: "library", name: "My Library" },
        { route: "added", icon: "plus", name: "My Added" }
    ]
    readonly property var watchNav: [
        { route: "plan", icon: "bookmark", name: "Plan to Watch" },
        { route: "coming", icon: "calendar", name: "Coming Soon" },
        { route: "hold", icon: "pause", name: "On Hold" },
        { route: "dropped", icon: "close", name: "Dropped" },
        { route: "completed", icon: "check", name: "Completed" }
    ]
    readonly property var pages: ({
        home: ["Home", "Your next watch, without the clutter."],
        library: ["My Library", "Your local movies, anime and TV shows.", "local"],
        local: ["Found Local", "Your videos available on this device.", "local"],
        added: ["My Added", "Titles you have added to your watchlists.", "added"],
        plan: ["Plan to Watch", "Saved for when you are ready.", "plan"],
        coming: ["Coming Soon", "Upcoming episodes and releases.", "coming"],
        hold: ["On Hold", "Pick up these titles whenever you like.", "hold"],
        dropped: ["Dropped", "Titles you decided to stop watching.", "dropped"],
        completed: ["Completed", "Titles you have finished watching.", "completed"],
        recent: ["Recently Watched", "Return to the titles you have watched most recently.", "recent"],
        continuing: ["Continue Watching", "Resume your unfinished videos.", "continue"],
        upnext: ["Up Next", "New episodes and titles ready to watch.", "upNext"]
    })
    readonly property string selectedNav: route === "recent" || route === "local" ? "library" : route === "continuing" || route === "upnext" ? "home" : route
    readonly property var currentPage: pages[route] || pages.home
    property int shown: 36

    function rows(name) { return shelves && shelves[name] ? shelves[name] : [] }
    function countText(n) { return n + (n === 1 ? " title" : " titles") }
    function pct(v) { return Math.max(0, Math.min(100, Number(v) || 0)) / 100 }
    function cardMeta(c, resume) {
        if (resume) return [c.next || "", c.timeLeft || ""].filter(function(x) { return x !== "" }).join(" \u00b7 ")
        return [c.kind || "", c.year ? String(c.year) : ""].filter(function(x) { return x !== "" }).join(" \u00b7 ")
    }
    function maxRows() {
        if (route === "home") return Math.max(rows("continue").length, rows("upNext").length)
        return rows(currentPage[2] || "all").length
    }
    function resetScroll() {
        shown = 36; mainFlick.contentY = 0
        Qt.callLater(more)
    }
    function more() {
        if (!visible || mainFlick.height <= 0 || shown >= maxRows()) return
        if (mainFlick.contentY + 2 * mainFlick.height >= mainFlick.contentHeight) {
            shown += 36
            Qt.callLater(more)
        }
    }
    function inView(item, prefetch) {
        if (!visible || !item || !item.visible || mainFlick.height <= 0) return false
        var p = item.mapToItem(mainFlick.contentItem, 0, 0)
        var h = mainFlick.height
        var pad = prefetch ? h : 0
        return p.y + item.height > mainFlick.contentY - pad && p.y < mainFlick.contentY + h + pad
    }
    function artForKey(key) {
        var suffix = String(key || "")
        if (!suffix) return null
        function findArt(item) {
            if (item.objectName === "libraryAltArtwork" && root.inView(item,false)) return item
            var kids = item.children || []
            for (var i=0;i<kids.length;i++) {
                var found = findArt(kids[i]); if (found) return found
            }
            return null
        }
        function findTile(item) {
            var name = String(item.objectName || "")
            if ((name === "librarySidebarPoster-" + suffix || name === "librarySidebarQueue-" + suffix) && root.inView(item,false))
                return findArt(item)
            var kids = item.children || []
            for (var i=0;i<kids.length;i++) {
                var found = findTile(kids[i]); if (found) return found
            }
            return null
        }
        return findTile(mainFlick.contentItem)
    }
    onRouteChanged: resetScroll()
    onFilterChanged: resetScroll()

    component NavButton: Button {
        id: nav
        property string destination: ""
        property string iconName: "home"
        property string label: ""
        property bool compact: root.compactNav
        property bool collapseButton: false
        readonly property bool selected: !collapseButton && root.selectedNav === destination
        height: collapseButton ? 43 : root.narrowNav ? 43 : 52
        padding: 0
        objectName: "librarySidebarNav-" + (collapseButton ? "collapse" : destination)
        Accessible.name: label
        ToolTip.visible: hovered && compact; ToolTip.text: label; ToolTip.delay: 400
        background: Rectangle {
            radius: 9
            color: nav.selected ? "#342819" : nav.hovered ? "#22242a" : "transparent"
            border.color: nav.activeFocus ? root.accent : nav.selected ? "#503820" : "transparent"
        }
        contentItem: Item {
            Rectangle {
                visible: nav.selected && !root.narrowNav
                x: -13; y: 9; width: 3; height: parent.height - 18; radius: 2; color: root.accent
            }
            LibraryAltGlyph {
                id: ico
                x: nav.compact ? (parent.width - width) / 2 : 14
                anchors.verticalCenter: parent.verticalCenter
                width: 20; height: 20; name: nav.iconName
                tint: nav.selected ? root.accent : nav.hovered ? "#f4f4f6" : "#979ba6"
            }
            Text { font.family: "Segoe UI";
                visible: !nav.compact
                x: ico.x + ico.width + 14; width: Math.max(0, parent.width - x - 8)
                anchors.verticalCenter: parent.verticalCenter
                text: nav.label; elide: Text.ElideRight
                color: nav.selected ? root.accent : nav.hovered ? "#f4f4f6" : "#979ba6"
                font.pixelSize: nav.collapseButton ? 12 : root.width <= 1110 ? 13 : 14
                font.weight: nav.selected ? Font.DemiBold : Font.Medium
            }
        }
        onClicked: collapseButton ? root.collapseRequested() : root.routeRequested(destination)
    }
    Rectangle {
        id: navRail
        objectName: "librarySidebarNavigation"
        x: 0; y: 0; width: root.railWidth; height: root.railHeight
        color: "#17181c"; clip: true
        Rectangle { visible: !root.narrowNav; anchors.right: parent.right; height: parent.height; width: 1; color: "#292b33" }
        Rectangle { visible: root.narrowNav; anchors.bottom: parent.bottom; width: parent.width; height: 1; color: "#292b33" }
        Loader {
            anchors.fill: parent
            sourceComponent: root.narrowNav ? horizontalNavigation : desktopNavigation
        }
    }
    Component {
        id: desktopNavigation
        Flickable {
            id: railFlick
            clip: true; boundsBehavior: Flickable.StopAtBounds
            contentWidth: width
            contentHeight: Math.max(height, collapse.y + collapse.height + 18)
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
            Column {
                id: navColumn
                x: root.compactNav ? 8 : root.width <= 1110 ? 10 : 13
                y: root.compactNav ? 22 : 28
                width: railFlick.width - 2 * x
                spacing: 5
                Repeater {
                    model: root.primaryNav
                    NavButton {
                        required property var modelData
                        width: navColumn.width
                        label: modelData.name; iconName: modelData.icon; destination: modelData.route
                    }
                }
                Item { width: parent.width; height: 21 }
                Rectangle { width: parent.width - 16; x: 8; height: 1; color: "#292b33" }
                Text { font.family: "Segoe UI"; visible: !root.compactNav; x: 15; topPadding: 12; bottomPadding: 8; text: "WATCHLIST"; color: "#797f8c"; font.pixelSize: 10; font.weight: Font.Bold; font.letterSpacing: 1.1 }
                Item { visible: root.compactNav; width: 1; height: 8 }
                Repeater {
                    model: root.watchNav
                    NavButton {
                        required property var modelData
                        width: navColumn.width
                        label: modelData.name; iconName: modelData.icon; destination: modelData.route
                    }
                }
            }
            NavButton {
                id: collapse
                x: navColumn.x; width: navColumn.width
                y: Math.max(navColumn.y + navColumn.implicitHeight + 20, railFlick.height - height - 18)
                collapseButton: true
                label: root.sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"
                iconName: root.sidebarCollapsed ? "forward" : "back"
            }
        }
    }
    Component {
        id: horizontalNavigation
        Item {
            Flow {
                visible: !root.sidebarCollapsed
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                spacing: 4
                Repeater {
                    model: root.primaryNav.concat(root.watchNav)
                    NavButton {
                        required property var modelData
                        compact: true
                        width: Math.floor((parent.width - (root.navCols - 1) * 4) / root.navCols)
                        label: modelData.name; iconName: modelData.icon; destination: modelData.route
                    }
                }
            }
            NavButton {
                visible: root.sidebarCollapsed
                x: 10; anchors.verticalCenter: parent.verticalCenter
                width: 42; compact: true; collapseButton: true; iconName: "forward"; label: "Expand sidebar"
            }
        }
    }

    component SectionHead: Item {
        id: head
        property string title: ""
        property string subtitle: ""
        property string destination: ""
        width: parent ? parent.width : 0
        height: subtitle ? 50 : 34
        Column {
            x: 0; y: 0; width: Math.max(0, parent.width - (moreBtn.visible ? moreBtn.width + 12 : 0))
            spacing: 5
            Text { font.family: "Segoe UI"; width: parent.width; text: head.title; color: "#f4f4f6"; font.pixelSize: root.width <= 820 ? 19 : 21; font.weight: Font.DemiBold; elide: Text.ElideRight }
            Text { font.family: "Segoe UI"; visible: head.subtitle !== ""; width: parent.width; text: head.subtitle; color: "#979ba6"; font.pixelSize: 12; elide: Text.ElideRight }
        }
        Button {
            id: moreBtn
            visible: head.destination !== ""
            anchors.right: parent.right; height: 30; width: 84; padding: 0
            text: "View all"; Accessible.name: "View all " + head.title
            background: Rectangle { color: "transparent"; radius: 5; border.color: moreBtn.activeFocus ? root.accent : "transparent" }
            contentItem: Row {
                spacing: 4
                Text { font.family: "Segoe UI"; text: moreBtn.text; color: moreBtn.hovered ? root.accent : "#979ba6"; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter }
                LibraryAltGlyph { width: 13; height: 13; name: "chevron"; tint: moreBtn.hovered ? root.accent : "#979ba6"; anchors.verticalCenter: parent.verticalCenter }
            }
            onClicked: root.routeRequested(head.destination)
        }
    }
    component EmptyCard: Rectangle {
        property string message: "No titles to show for this filter."
        width: parent ? parent.width : 0; height: 102
        color: "#111216"; radius: 9; border.color: "#292b33"
        LibraryAltGlyph { x: 18; anchors.verticalCenter: parent.verticalCenter; width: 22; height: 22; name: "library" }
        Text { font.family: "Segoe UI"; x: 51; width: Math.max(0, parent.width - 69); anchors.verticalCenter: parent.verticalCenter; text: parent.message; color: "#979ba6"; font.pixelSize: 13; wrapMode: Text.WordWrap }
    }
    component PosterTile: Item {
        id: tile
        property var card: ({})
        property bool resume: false
        height: picture.height + (resume ? 65 : 51)
        objectName: "librarySidebarPoster-" + String(card.key || card.id || "")
        Button {
            id: posterButton
            anchors.fill: parent
            padding: 0
            text: String(tile.card.title || "")
            Accessible.name: (tile.resume && tile.card.canPlay ? "Resume " : "Open ") + text
            ToolTip.visible: hovered; ToolTip.delay: 600; ToolTip.text: text
            background: Rectangle { color: "transparent"; radius: 9; border.width: posterButton.activeFocus ? 2 : 0; border.color: root.accent }
            contentItem: Item {
                LibraryAltArt {
                    id: picture
                    width: parent.width; height: width * 1.5; radius: 9
                    card: tile.card
                    live: { mainFlick.contentY; mainFlick.height; return root.inView(tile, true) }
                    Rectangle {
                        visible: !tile.resume && String(tile.card.tag || "") !== ""
                        x: 8; y: 8; width: Math.min(parent.width - 16, tagLabel.implicitWidth + 12); height: 21; radius: 4
                        color: "#e8101116"
                        Text { font.family: "Segoe UI"; id: tagLabel; anchors.centerIn: parent; width: parent.width - 8; text: String(tile.card.tag || ""); font.pixelSize: 9; color: "#f0f0f0"; font.weight: Font.Bold; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight }
                    }
                    Rectangle {
                        visible: !tile.resume && Number(tile.card.remaining) > 0
                        anchors { right: parent.right; top: parent.top; margins: 8 }
                        width: Math.max(25, countLabel.implicitWidth + 12); height: 25; radius: 6; color: "#b63b45"
                        Text { font.family: "Segoe UI"; id: countLabel; anchors.centerIn: parent; text: String(tile.card.remaining || ""); color: "white"; font.pixelSize: 12; font.weight: Font.Bold }
                    }
                    Rectangle {
                        visible: tile.resume && tile.card.canPlay === true
                        anchors { right: parent.right; bottom: parent.bottom; margins: 10 }
                        width: 36; height: 36; radius: 18; color: root.accent
                        LibraryAltGlyph { anchors.centerIn: parent; name: "play"; width: 21; height: 21; tint: "#16130f" }
                    }
                }
                Text { font.family: "Segoe UI";
                    y: picture.height + 10; width: parent.width
                    text: String(tile.card.title || ""); color: posterButton.hovered ? root.accent : "#f4f4f6"
                    font.pixelSize: root.width <= 620 ? 13 : 14; font.weight: Font.DemiBold; elide: Text.ElideRight
                }
                Text { font.family: "Segoe UI";
                    y: picture.height + 32; width: parent.width
                    text: root.cardMeta(tile.card, tile.resume); font.pixelSize: root.width <= 620 ? 11 : 12
                    color: "#979ba6"; elide: Text.ElideRight
                }
                Rectangle {
                    visible: tile.resume; y: picture.height + 57; width: parent.width; height: 4; radius: 2; color: "#33353d"
                    Rectangle { width: parent.width * root.pct(tile.card.progress); height: parent.height; radius: 2; color: root.accent }
                }
            }
            onClicked: {
                if (tile.resume && tile.card.canPlay === true) root.playRequested(tile.card, picture)
                else root.openRequested(tile.card, picture)
            }
        }
    }
    component QueueTile: Rectangle {
        id: queueTile
        property var card: ({})
        property bool coming: false
        property bool myList: false
        height: 80; radius: 10
        objectName: "librarySidebarQueue-" + String(card.key || card.id || "")
        color: queueBtn.hovered ? "#22242b" : "#191a20"
        border.color: queueBtn.activeFocus ? root.accent : queueBtn.hovered ? "#49413a" : "#2b2d35"
        Button {
            id: queueBtn
            anchors.fill: parent
            padding: 0; text: String(queueTile.card.title || "")
            Accessible.name: "Open " + text
            background: Item {}
            contentItem: Item {
                LibraryAltArt {
                    id: rowArt
                    x: 9; anchors.verticalCenter: parent.verticalCenter; width: 43; height: 61; radius: 5
                    card: queueTile.card
                    live: { mainFlick.contentY; mainFlick.height; return root.inView(queueTile, true) }
                }
                Column {
                    x: 65; anchors.verticalCenter: parent.verticalCenter
                    width: Math.max(0, rowArrow.x - x - 12 - (queueCount.visible || calendarIcon.visible ? 43 : 0))
                    spacing: 5
                    Text { font.family: "Segoe UI"; width: parent.width; text: String(queueTile.card.title || ""); color: queueBtn.hovered ? root.accent : "#f4f4f6"; font.pixelSize: 14; font.weight: Font.DemiBold; elide: Text.ElideRight }
                    Text { font.family: "Segoe UI"; width: parent.width; text: queueTile.coming ? String(queueTile.card.release || "Date to be announced") : [queueTile.card.next || "", queueTile.card.kind || ""].filter(function(x) { return x !== "" }).join(" \u00b7 "); color: "#979ba6"; font.pixelSize: 12; elide: Text.ElideRight }
                }
                Rectangle {
                    id: queueCount
                    visible: !queueTile.coming && Number(queueTile.card.remaining) > 0
                    anchors.right: rowArrow.left; anchors.rightMargin: 12; anchors.verticalCenter: parent.verticalCenter
                    width: Math.max(25, counter.implicitWidth + 12); height: 25; radius: 6; color: "#b63b45"
                    Text { font.family: "Segoe UI"; id: counter; anchors.centerIn: parent; text: String(queueTile.card.remaining || ""); color: "white"; font.pixelSize: 12; font.weight: Font.Bold }
                }
                LibraryAltGlyph {
                    id: calendarIcon; visible: queueTile.coming
                    anchors.right: rowArrow.left; anchors.rightMargin: 12; anchors.verticalCenter: parent.verticalCenter
                    width: 19; height: 19; name: "calendar"; tint: "#a18b6a"
                }
                LibraryAltGlyph {
                    id: rowArrow
                    anchors.right: parent.right; anchors.rightMargin: 13; anchors.verticalCenter: parent.verticalCenter
                    width: 16; height: 16; name: "chevron"; tint: "#7e818b"
                }
            }
            onClicked: root.openRequested(queueTile.card, rowArt)
        }
        LibraryAltBadge {
            x: 12; y: queueTile.height - 32
            factory: root.arBadgeFactory; card: queueTile.card
            inView: { mainFlick.contentY; mainFlick.height; return queueTile.myList && root.inView(queueTile, false) }
        }
    }
    component PosterGrid: Flow {
        id: grid
        property var items: []
        property bool resume: false
        property int limit: root.shown
        width: parent ? parent.width : 0
        spacing: root.width <= 620 ? 12 : resume ? 24 : 19
        readonly property real preferred: resume
            ? root.width <= 620 ? Math.max(128, Math.min(155, root.width * .42))
                          : root.width <= 820 ? Math.max(122, Math.min(150, root.width * .19))
                          : root.width <= 1110 ? Math.max(123, Math.min(175, root.width * .13))
                          : Math.max(140, Math.min(206, root.width * .122))
            : root.width <= 620 ? Math.max(123, Math.min(150, root.width * .40))
                          : Math.max(128, Math.min(174, root.width * .097))
        readonly property real cardWidth: root.width <= 370 ? Math.max(50, (width - spacing) / 2) : Math.max(60, Math.min(width, preferred))
        Repeater {
            model: grid.items.slice(0, grid.limit)
            PosterTile { required property var modelData; card: modelData; resume: grid.resume; width: grid.cardWidth }
        }
    }
    component QueueGrid: Flow {
        id: grid
        property var items: []
        property bool coming: false
        property bool myList: false
        property int limit: root.shown
        width: parent ? Math.min(1200, parent.width) : 0
        spacing: 9
        readonly property int cols: root.width > 820 && width >= 520 ? 2 : 1
        Repeater {
            model: grid.items.slice(0, grid.limit)
            QueueTile {
                required property var modelData
                card: modelData; coming: grid.coming; myList: grid.myList
                width: Math.max(0, (grid.width - (grid.cols - 1) * grid.spacing) / grid.cols)
            }
        }
    }
    Component {
        id: homeBody
        Column {
            spacing: 34
            Column {
                width: parent.width; spacing: 11
                SectionHead { title: "Continue Watching"; subtitle: root.countText(root.rows("continue").length); destination: "continuing" }
                PosterGrid { items: root.rows("continue"); resume: true; visible: items.length > 0; limit: Math.min(root.shown, 12) }
                EmptyCard { visible: root.rows("continue").length === 0; message: "No unfinished videos to show for this filter." }
            }
            Column {
                width: parent.width; spacing: 11
                SectionHead { title: "Up Next"; subtitle: "Ready to watch"; destination: "upnext" }
                QueueGrid { items: root.rows("upNext"); myList: true; visible: items.length > 0 }
                EmptyCard { visible: root.rows("upNext").length === 0; message: "No new episodes to show for this filter." }
            }
        }
    }
    Component {
        id: libraryBody
        Column {
            spacing: 34
            Column {
                visible: root.rows("recent").length > 0
                width: parent.width; spacing: 12
                SectionHead { title: "Recently Watched"; destination: "recent" }
                QueueGrid { items: root.rows("recent"); limit: 4 }
            }
            Column {
                width: parent.width; spacing: 12
                SectionHead { title: "Local titles"; subtitle: root.countText(root.rows("local").length) }
                PosterGrid { items: root.rows("local"); visible: items.length > 0 }
                EmptyCard { visible: root.rows("local").length === 0 }
            }
        }
    }
    Component {
        id: collectionBody
        Column {
            spacing: 12
            readonly property var items: root.rows(root.currentPage[2] || "all")
            readonly property bool queue: root.route === "coming" || root.route === "upnext"
            Loader {
                width: parent.width
                active: parent.items.length > 0
                sourceComponent: parent.queue ? routeQueue : routePoster
                height: item ? item.implicitHeight : 0
            }
            EmptyCard { visible: parent.items.length === 0 }
            Component {
                id: routeQueue
                QueueGrid { items: root.rows(root.currentPage[2] || "all"); coming: root.route === "coming"; myList: root.route === "upnext" }
            }
            Component {
                id: routePoster
                PosterGrid { items: root.rows(root.currentPage[2] || "all"); resume: root.route === "continuing" }
            }
        }
    }

    Flickable {
        id: mainFlick
        objectName: "librarySidebarContent"
        x: root.narrowNav ? 0 : navRail.width
        y: root.narrowNav ? navRail.height : 0
        width: Math.max(0, root.width - x)
        height: Math.max(0, root.height - y)
        contentWidth: width
        contentHeight: contentCol.y + contentCol.implicitHeight + 48
        clip: true; boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
        onContentYChanged: root.more()
        onHeightChanged: Qt.callLater(root.more)
        Column {
            id: contentCol
            width: Math.max(0, Math.min(1420, mainFlick.width - 2 * root.pagePad))
            x: (mainFlick.width - width) / 2
            y: root.width <= 620 ? 23 : root.width <= 820 ? 25 : root.width <= 1110 ? 30 : 38
            spacing: 0
            Item {
                width: parent.width; height: pageHeading.implicitHeight + 25
                Column {
                    id: pageHeading
                    width: Math.max(0, parent.width - (routeCount.visible ? routeCount.width + 10 : 0))
                    spacing: 8
                    Text { font.family: "Segoe UI"; width: parent.width; text: root.currentPage[0]; color: "#f4f4f6"; font.pixelSize: root.width <= 620 ? 28 : root.width <= 820 ? 29 : 34; font.weight: Font.Bold; elide: Text.ElideRight }
                    Text { font.family: "Segoe UI"; width: parent.width; text: root.currentPage[1]; wrapMode: Text.WordWrap; color: "#979ba6"; font.pixelSize: root.width <= 620 ? 12 : 14; maximumLineCount: 3; elide: Text.ElideRight }
                }
                Text { font.family: "Segoe UI";
                    id: routeCount
                    visible: root.route !== "home"; anchors.right: parent.right; y: 24
                    text: root.countText(root.rows(root.currentPage[2] || "all").length); color: "#979ba6"; font.pixelSize: 12
                }
            }
            LibraryAltFilters { width: parent.width; accent: root.accent; selected: root.filter; onChosen: category => root.filterRequested(category) }
            Item { width: 1; height: root.width <= 820 ? 26 : 34 }
            Loader {
                id: bodyLoader
                width: parent.width; height: item ? item.implicitHeight : 0
                sourceComponent: root.route === "home" ? homeBody : root.route === "library" ? libraryBody : collectionBody
                onLoaded: Qt.callLater(root.more)
            }
        }
    }
}
