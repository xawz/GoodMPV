import QtQuick
import QtQuick.Controls.Basic

// Native V5 Cinema stage and widescreen collections. The existing Hub supplies
// current library models and handles every real navigation/play action.
Rectangle {
    id: root
    objectName: "libraryCinemaLayout"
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
    property alias contentY: cinemaFlick.contentY

    color: "#0c0d10"
    readonly property real viewportH: height + 56
    readonly property real gutter: width <= 540 ? 16 : width <= 820 ? 23 : width <= 1150 ? Math.max(20, Math.min(46,width*.037)) : Math.max(23, Math.min(100,width*.05))
    readonly property real contentW: Math.max(0,width - 2 * gutter)
    readonly property real heroFontPx: width <= 540 ? Math.max(46,Math.min(66,width*.11))
        : width <= 820 ? Math.max(52,Math.min(81,width*.09))
        : viewportH <= 720 ? Math.max(52,Math.min(88,width*.06))
        : width <= 1150 ? Math.max(56,Math.min(98,width*.08))
        : Math.max(57,Math.min(139,width*.0725))
    readonly property real catalogFontPx: width <= 540 ? 42
        : width <= 1150 ? Math.max(40,Math.min(70,width*.055))
        : Math.max(44,Math.min(80,width*.05))
    readonly property var pages: ({
        continuing: ["continue","Continue watching","Pick up from the scene where you stopped."],
        upnext: ["upNext","My list","Your next available episodes."],
        coming: ["coming","Airing next","Upcoming episodes and premieres."],
        plan: ["plan","Plan to watch","Your selections for another night."],
        hold: ["hold","On hold","Series saved to return to later."],
        dropped: ["dropped","Dropped","Series and anime you decided not to continue."],
        completed: ["completed","Completed","Your completed films, series and anime."],
        recent: ["recent","Recently watched","Your most recent viewing history."],
        added: ["added","Recently added","New discoveries in your local library."],
        local: ["local","Found Local","The titles available on this PC."],
        library: ["local","My library","Movies, TV and anime in your local library."]
    })
    readonly property var navRoutes: ["home","continuing","upnext","coming","plan","hold","dropped","completed","recent","added","local"]
    readonly property string navRoute: route === "library" ? "local" : route
    readonly property var currentPage: pages[route] || pages.local
    readonly property var resumes: rows("continue")
    readonly property var nextQueue: rows("upNext")
    readonly property var featured: resumes.length ? resumes[0] : rows("local").length ? rows("local")[0] : rows("all").length ? rows("all")[0] : nextQueue.length ? nextQueue[0] : ({})
    readonly property bool hasFeatured: !!featured && String(featured.title || "") !== ""
    readonly property bool isResume: resumes.length > 0
    readonly property var filmstrip: resumes.length ? resumes : nextQueue.length ? nextQueue : rows("local")
    property int shown: 30

    function rows(key) { return shelves && shelves[key] ? shelves[key] : [] }
    function pct(p) { return Math.max(0,Math.min(100,Number(p)||0)) / 100 }
    function countText(n) { return n + (n === 1 ? " title" : " titles") }
    function validRating(c) {
        var n = Number(c.rating || 0)
        return isFinite(n) && n > 0 && n <= 10 ? n.toFixed(1) : ""
    }
    function meta(c) {
        return [String(c.kind || ""),c.year ? String(c.year) : "",validRating(c) ? "\u2605 " + validRating(c) : ""].filter(function(x) { return x !== "" }).join("  \u00b7  ")
    }
    function line(c) {
        return [String(c.next || ""),String(c.timeLeft || c.release || "")].filter(function(x) { return x !== "" }).join(" \u00b7 ")
    }
    function badge(c,key) {
        if (key === "upNext" && Number(c.remaining)>0) return c.remaining + " left"
        if (key === "coming") return String(c.tag || c.release || "Upcoming")
        if (key === "hold") return "On hold"
        if (key === "dropped") return "Dropped"
        if (key === "completed") return "Completed"
        return String(c.tag || "")
    }
    function resetScroll() { shown = 30; cinemaFlick.contentY = 0; Qt.callLater(more) }
    function more() {
        if (!visible || route === "home" || cinemaFlick.height <= 0 || shown >= rows(currentPage[0]).length) return
        if (cinemaFlick.contentY + 2 * cinemaFlick.height >= cinemaFlick.contentHeight) {
            shown += 30; Qt.callLater(more)
        }
    }
    function inView(item,prefetch) {
        if (!visible || !item || !item.visible || cinemaFlick.height <= 0) return false
        var p = item.mapToItem(cinemaFlick.contentItem, 0, 0)
        var h = cinemaFlick.height, pad = prefetch ? h : 0
        return p.y + item.height > cinemaFlick.contentY - pad && p.y < cinemaFlick.contentY + h + pad
    }
    function artForKey(key) {
        var suffix = String(key || "")
        if (!suffix) return null
        function findArt(item) {
            if (item.objectName === "libraryAltArtwork" && root.inView(item,false)) return item
            var kids = item.children || []
            for (var i=0;i<kids.length;i++) { var a=findArt(kids[i]); if(a) return a }
            return null
        }
        function findTile(item) {
            var name = String(item.objectName || "")
            if ((name === "libraryCinemaFeatured-" + suffix || name === "libraryCinemaFrame-" + suffix || name === "libraryCinemaGallery-" + suffix) && root.inView(item,false)) return findArt(item)
            var kids = item.children || []
            for (var i=0;i<kids.length;i++) { var a=findTile(kids[i]); if(a) return a }
            return null
        }
        return findTile(cinemaFlick.contentItem)
    }
    onRouteChanged: resetScroll()
    onFilterChanged: resetScroll()

    component CinemaAction: Button {
        id: actionButton
        property string label: ""
        property string glyph: "arrow"
        property bool primary: false
        width: actionContents.implicitWidth + (root.width <= 540 ? 28 : 46)
        height: root.width <= 540 || root.viewportH <= 720 ? 43 : 49
        padding: 0; text: label; Accessible.name: label
        background: Rectangle {
            radius: 7
            color: actionButton.primary ? (actionButton.hovered ? Qt.lighter(root.accent,1.18) : root.accent) : actionButton.hovered ? "#45ffffff" : "#24ffffff"
            border.color: actionButton.activeFocus ? "#f9f5f0" : actionButton.primary ? root.accent : "#75ffffff"
        }
        contentItem: Item {
            Row {
                id: actionContents
                anchors.centerIn: parent; spacing: root.width <= 540 ? 7 : 10
                LibraryAltGlyph { name: actionButton.glyph; tint: actionButton.primary ? "#1d150b" : "#ffffff"; width: root.width <= 540 ? 18 : 21; height: width; anchors.verticalCenter: parent.verticalCenter }
                Text { font.family: "Segoe UI"; text: actionButton.label; font.pixelSize: root.width <= 540 ? 12 : 14; font.weight: Font.DemiBold; color: actionButton.primary ? "#1d150b" : "white"; anchors.verticalCenter: parent.verticalCenter }
            }
        }
    }
    component NavStrip: Item {
        id: nav
        height: 52; width: parent ? parent.width : 0
        Rectangle { anchors.bottom: parent.bottom; height: 1; width: parent.width; color: "#303037" }
        Flickable {
            id: navFlick
            anchors.fill: parent; contentHeight: height; contentWidth: navRow.implicitWidth
            clip: true; boundsBehavior: Flickable.StopAtBounds
            ScrollBar.horizontal: ScrollBar { policy: ScrollBar.AsNeeded }
            Row {
                id: navRow
                spacing: root.width <= 820 ? 23 : Math.max(15, Math.min(37,root.width * .018))
                Repeater {
                    model: root.navRoutes
                    Button {
                        id: navButton
                        required property string modelData
                        objectName: "libraryCinemaNav-" + modelData
                        readonly property bool isCurrent: root.navRoute === modelData
                        readonly property string label: modelData === "home" ? "Home" : root.pages[modelData][1]
                        width: navContent.implicitWidth; height: 49; padding: 0
                        text: label; Accessible.name: label
                        background: Item {
                            Rectangle { visible: navButton.isCurrent; anchors.bottom: parent.bottom; width: parent.width; height: 2; color: root.accent }
                            Rectangle { visible: navButton.activeFocus; anchors.fill: parent; color: "transparent"; border.color: root.accent; radius: 3 }
                        }
                        contentItem: Row {
                            id: navContent; spacing: 7
                            LibraryAltGlyph { visible: navButton.modelData === "home"; name: "home"; width: 16; height: 16; tint: navButton.isCurrent ? root.accent : "#afadb3"; anchors.verticalCenter: parent.verticalCenter }
                            Text { font.family: "Segoe UI"; text: navButton.label; font.pixelSize: root.width <= 540 ? 12 : 13; font.weight: navButton.isCurrent ? Font.DemiBold : Font.Medium; color: navButton.isCurrent || navButton.hovered ? "#faf7f2" : "#afadb3"; anchors.verticalCenter: parent.verticalCenter }
                        }
                        onClicked: root.routeRequested(modelData)
                    }
                }
            }
        }
    }
    component Cue: Row {
        property string label: ""
        spacing: root.width <= 540 ? 7 : 10
        Rectangle { width: root.width <= 540 ? 22 : 30; height: 2; radius: 1; color: root.accent; anchors.verticalCenter: parent.verticalCenter }
        Text { font.family: "Segoe UI"; text: parent.label; color: "#e9ad67"; font.pixelSize: root.width <= 540 ? 10 : 11; font.weight: Font.Bold; font.letterSpacing: 1.7; anchors.verticalCenter: parent.verticalCenter }
    }
    component TitleStage: Item {
        id: hero
        objectName: "libraryCinemaFeatured-" + String(root.featured.key || root.featured.id || "")
        height: root.width <= 540 ? Math.max(515, Math.min(640,root.viewportH*.66))
              : root.width <= 820 ? Math.max(470, Math.min(650,root.viewportH*.66))
              : root.viewportH <= 720 ? Math.max(410, Math.min(500,root.viewportH*.68))
              : root.width <= 1150 ? Math.max(440, Math.min(680,root.viewportH*.65))
              : Math.max(440, Math.min(925,root.viewportH*.64))
        width: parent ? parent.width : 0; clip: true
        LibraryAltArt {
            id: heroArt
            anchors.fill: parent; radius: 0
            wide: true; live: root.visible && root.hasFeatured; showFallbackTitle: false; card: root.featured
        }
        Rectangle {
            anchors.fill: parent
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop {position: 0; color: "#f2090b0f"}
                GradientStop {position: .18; color: "#dc090b0f"}
                GradientStop {position: .45; color: "#90090b0f"}
                GradientStop {position: .76; color: "#28090b0f"}
                GradientStop {position: 1; color: "#0a090b0f"}
            }
        }
        Rectangle {
            anchors.fill: parent
            gradient: Gradient {
                GradientStop {position: 0; color: "#30090b0f"}
                GradientStop {position: .25; color: "#00000000"}
                GradientStop {position: .65; color: "#550b0d10"}
                GradientStop {position: .90; color: "#da0b0d10"}
                GradientStop {position: 1; color: "#0c0d10"}
            }
        }
        LibraryAltFilters {
            x: root.width <= 540 ? root.gutter : Math.max(root.gutter, hero.width-root.gutter-width)
            y: root.width <= 540 ? 76 : root.width <= 820 ? 78 : 82
            width: Math.min(naturalWidth,Math.max(0, hero.width-2*root.gutter))
            selected: root.filter; accent: root.accent; cinematic: true; pillHeight: root.width <= 540 ? 29 : 32
            onChosen: category => root.filterRequested(category)
            z: 3
        }
        Column {
            id: heroCopy
            anchors.left: parent.left; anchors.leftMargin: root.gutter
            anchors.bottom: parent.bottom; anchors.bottomMargin: root.width <= 540 ? 30 : root.viewportH <= 720 ? 28 : Math.max(34,Math.min(92,root.viewportH*.065))
            width: Math.max(0, Math.min(parent.width - 2*root.gutter, root.width <= 540 ? parent.width - 2*root.gutter : root.width <= 820 ? parent.width*.86 : root.width <= 1150 ? Math.min(780,parent.width*.7) : Math.min(930,parent.width*.60)))
            spacing: root.width <= 540 ? 12 : 16
            Cue { label: root.hasFeatured ? root.isResume ? "CONTINUE WATCHING" : "FROM YOUR LIBRARY" : "GOODMPV LIBRARY" }
            Text { font.family: "Segoe UI";
                width: parent.width
                text: root.hasFeatured ? String(root.featured.title || "") : "Your story awaits."
                color: "#ffffff"; font.weight: Font.Bold
                font.pixelSize: root.heroFontPx
                font.letterSpacing: -root.heroFontPx*.045
                wrapMode: Text.WordWrap; maximumLineCount: 2; elide: Text.ElideRight; lineHeight: .98
            }
            Text { font.family: "Segoe UI";
                visible: root.hasFeatured && text !== ""
                width: parent.width; text: root.meta(root.featured); elide: Text.ElideRight
                color: "#d9d9db"; font.pixelSize: root.width <= 540 ? 12 : 13; font.weight: Font.Medium
            }
            Text { font.family: "Segoe UI";
                visible: text !== ""; width: Math.min(530,parent.width)
                text: root.hasFeatured ? String(root.featured.description || "") : "Choose another category to browse your library."
                color: "#d1cfd0"; wrapMode: Text.WordWrap; maximumLineCount: 2; elide: Text.ElideRight
                font.pixelSize: root.width <= 540 ? 12 : Math.max(13,Math.min(17,root.width*.0102)); lineHeight: 1.2
            }
            Column {
                visible: root.hasFeatured && root.isResume
                width: Math.min(420,parent.width); spacing: 6
                Item {
                    width: parent.width; height: 16
                    Text { font.family: "Segoe UI"; width: Math.max(0,parent.width-leftLabel.width-8); text: String(root.featured.next || root.featured.kind || ""); color: "#f3eee9"; font.pixelSize: 12; font.weight: Font.DemiBold; elide: Text.ElideRight }
                    Text { font.family: "Segoe UI"; id: leftLabel; anchors.right: parent.right; text: String(root.featured.timeLeft || ""); color: "#b7b6b8"; font.pixelSize: 12 }
                }
                Rectangle {
                    width: parent.width; height: 4; radius: 2; color: "#3bf8f5f3"
                    Rectangle { width: parent.width*root.pct(root.featured.progress); height: parent.height; radius: 2; color: root.accent }
                }
            }
            Flow {
                visible: root.hasFeatured; width: parent.width; spacing: root.width <= 540 ? 8 : 12
                CinemaAction {
                    objectName: "libraryCinemaResume"; visible: root.isResume && root.featured.canPlay === true
                    label: "Resume watching"; glyph: "play"; primary: true
                    onClicked: root.playRequested(root.featured, heroArt)
                }
                CinemaAction {
                    objectName: "libraryCinemaDetails"; visible: root.hasFeatured
                    label: root.isResume ? "Details" : "View details"; glyph: "arrow"
                    onClicked: root.openRequested(root.featured,heroArt)
                }
            }
        }
        Row {
            visible: root.width > 820 && root.resumes.length > 1
            anchors { right: parent.right; rightMargin: root.gutter; bottom: parent.bottom; bottomMargin: Math.max(40,Math.min(91,root.viewportH*.065)) }
            spacing: 12
            Text { font.family: "Segoe UI"; text: "01"; color: "#e8e3df"; font.pixelSize: 25; font.weight: Font.Medium; anchors.verticalCenter: parent.verticalCenter }
            Rectangle { width: 60; height: 1; color: "#5ec9c7c4"; anchors.verticalCenter: parent.verticalCenter }
            Text { font.family: "Segoe UI"; text: String(root.resumes.length).padStart(2,"0"); color: "#a6a4a5"; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter }
        }
    }

    component FrameTile: Rectangle {
        id: frame
        property var card: ({})
        property bool featuredCard: false
        property bool resume: false
        objectName: "libraryCinemaFrame-" + String(card.key || card.id || "")
        radius: 7; color: "#1b2027"
        border.color: featuredCard || frameBtn.hovered || frameBtn.activeFocus ? root.accent : "#48ffffff"
        border.width: featuredCard || frameBtn.activeFocus ? 2 : 1
        Button {
            id: frameBtn
            anchors.fill: parent; anchors.margins: frame.border.width
            padding: 0; text: String(frame.card.title || "")
            Accessible.name: (frame.resume && frame.card.canPlay === true ? "Resume " : "Open ") + text
            background: Item {}
            ToolTip.visible: hovered; ToolTip.delay: 600; ToolTip.text: text
            contentItem: Item {
                LibraryAltArt {
                    id: frameArt
                    anchors.fill: parent; radius: 5; card: frame.card; wide: true
                    live: { cinemaFlick.contentY; cinemaFlick.height; root.route; return root.inView(frame,true) }
                }
                Rectangle {
                    anchors.fill: parent
                    gradient: Gradient { GradientStop {position: 0; color: "#32090a0c"} GradientStop {position: .35; color: "#15090a0c"} GradientStop {position: 1; color: "#e8090a0c"} }
                }
                Text { font.family: "Segoe UI";
                    x: 12; y: 11; width: Math.max(0,parent.width-60)
                    text: frame.featuredCard ? "FEATURED" : String(frame.card.kind || "").toUpperCase()
                    color: frame.featuredCard ? "#ffbe65" : "#e4e3e2"; font.pixelSize: 10; font.weight: Font.DemiBold; font.letterSpacing: .7; elide: Text.ElideRight
                }
                Rectangle {
                    anchors { right: parent.right; top: parent.top; margins: 9 }
                    width: 31; height: 31; radius: 15.5
                    color: frame.featuredCard ? root.accent : "#7512131a"; border.color: frame.featuredCard ? root.accent : "#60ffffff"
                    LibraryAltGlyph { anchors.centerIn: parent; width: 18; height: 18; name: frame.resume && frame.card.canPlay === true ? "play" : "arrow"; tint: frame.featuredCard ? "#15110a" : "#ffffff" }
                }
                Column {
                    anchors { left: parent.left; right: parent.right; bottom: parent.bottom; margins: 12; bottomMargin: 14 }
                    spacing: 4
                    Text { font.family: "Segoe UI"; width: parent.width; text: String(frame.card.title || ""); color: "#ffffff"; font.pixelSize: Math.max(14,Math.min(19,root.width*.0115)); font.weight: Font.DemiBold; elide: Text.ElideRight }
                    Text { font.family: "Segoe UI"; width: parent.width; text: root.line(frame.card) || String(frame.card.kind || ""); color: "#b9b7ba"; font.pixelSize: 11; elide: Text.ElideRight }
                }
                Rectangle {
                    visible: frame.resume
                    anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
                    height: 3; color: "#a81f2027"
                    Rectangle { width: parent.width*root.pct(frame.card.progress); height: parent.height; color: root.accent }
                }
            }
            onClicked: {
                if (frame.resume && frame.card.canPlay === true) root.playRequested(frame.card,frameArt)
                else root.openRequested(frame.card,frameArt)
            }
        }
    }
    component Filmstrip: Column {
        id: strip
        width: parent ? parent.width : 0
        spacing: 8
        Item {
            width: parent.width; height: 34
            Row {
                spacing: 10; anchors.verticalCenter: parent.verticalCenter
                Text { font.family: "Segoe UI"; text: root.isResume ? "Continue queue" : "Explore your library"; color: "#f6f4f1"; font.pixelSize: root.width <= 540 ? 16 : 18; font.weight: Font.DemiBold; anchors.verticalCenter: parent.verticalCenter }
                Text { font.family: "Segoe UI"; visible: root.width > 400; text: root.countText(root.filmstrip.length); color: "#929197"; font.pixelSize: 11; anchors.verticalCenter: parent.verticalCenter }
            }
            Button {
                id: moreBtn
                anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                width: root.isResume ? 76 : 122; height: 30; padding: 0
                text: root.isResume ? "View all" : "Browse collection"; Accessible.name: text
                background: Rectangle { color: "transparent"; radius: 5; border.color: moreBtn.activeFocus ? root.accent : "transparent" }
                contentItem: Row {
                    spacing: 5
                    Text { font.family: "Segoe UI"; text: moreBtn.text; color: moreBtn.hovered ? root.accent : "#a5a3aa"; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter }
                    LibraryAltGlyph { name: "chevron"; width: 14; height: 14; tint: moreBtn.hovered ? root.accent : "#a5a3aa"; anchors.verticalCenter: parent.verticalCenter }
                }
                onClicked: root.routeRequested(root.isResume ? "continuing" : root.nextQueue.length ? "upnext" : "local")
            }
        }
        ListView {
            id: frames
            objectName: "libraryCinemaFilmstrip"
            visible: root.filmstrip.length > 0
            width: parent.width
            height: root.width <= 540 ? 118 : Math.max(112,Math.min(175,root.width*.10)) + 6
            clip: true; orientation: ListView.Horizontal; spacing: root.width <= 540 ? 9 : 14
            boundsBehavior: Flickable.StopAtBounds; cacheBuffer: 240
            model: visible ? root.filmstrip : []
            readonly property int columns: Math.max(1,Math.min(4,root.filmstrip.length))
            ScrollBar.horizontal: ScrollBar { policy: ScrollBar.AsNeeded }
            delegate: FrameTile {
                required property var modelData
                required property int index
                width: root.width <= 540 ? 226 : Math.max(220,(frames.width-(frames.columns-1)*frames.spacing)/frames.columns)
                height: frames.height-6
                card: modelData; resume: root.isResume
                featuredCard: index === 0 && String(modelData.key || modelData.id) === String(root.featured.key || root.featured.id)
            }
        }
        Text { font.family: "Segoe UI"; visible: root.filmstrip.length === 0; width: parent.width; text: "Choose a category to get started."; color: "#a5a3aa"; font.pixelSize: 14; topPadding: 15; bottomPadding: 26 }
    }
    component GalleryTile: Rectangle {
        id: gallery
        property var card: ({})
        property string collectionKey: ""
        property real imageHeight: 220
        height: imageHeight + 76; radius: 9
        objectName: "libraryCinemaGallery-" + String(card.key || card.id || "")
        color: galleryBtn.hovered ? "#222229" : "#17181e"
        border.color: galleryBtn.activeFocus ? root.accent : galleryBtn.hovered ? "#946f40" : "#2d2e35"
        Button {
            id: galleryBtn
            anchors.fill: parent; anchors.margins: 1
            padding: 0; text: String(gallery.card.title || ""); Accessible.name: "Open " + text
            ToolTip.visible: hovered; ToolTip.text: text; ToolTip.delay: 600
            background: Item {}
            contentItem: Item {
                LibraryAltArt {
                    id: galleryArt
                    width: parent.width; height: gallery.imageHeight; radius: 7
                    card: gallery.card; wide: true
                    live: { cinemaFlick.contentY; cinemaFlick.height; return root.inView(gallery,true) }
                }
                Rectangle {
                    width: parent.width; height: gallery.imageHeight
                    gradient: Gradient { GradientStop {position:0;color:"#00000000"} GradientStop {position:.35;color:"#00000000"} GradientStop {position:1;color:"#99000000"} }
                }
                Rectangle {
                    visible: tagText.text !== ""
                    x: 14; y: 14; height: 25; radius: 5; width: Math.max(0,Math.min(parent.width-28,tagText.implicitWidth + 18))
                    color: "#d8151319"; border.color: "#55dcae5f"
                    Text { font.family: "Segoe UI"; id: tagText; anchors.centerIn: parent; width: parent.width-10; horizontalAlignment: Text.AlignHCenter; text: root.badge(gallery.card,gallery.collectionKey).toUpperCase(); color: "#ffcf95"; font.pixelSize: 10; font.weight: Font.DemiBold; elide: Text.ElideRight }
                }
                Rectangle {
                    x: parent.width-width-15; y: gallery.imageHeight-height-15
                    width: 32; height: 32; radius: 16; border.color: "#5ee5e0d8"; color: "#a30d0f13"
                    LibraryAltGlyph { anchors.centerIn: parent; width: 19; height: 19; name: "arrow"; tint: "#ffffff" }
                }
                Column {
                    x: 16; y: gallery.imageHeight + 14
                    width: Math.max(0,parent.width-x-16-(ratingText.visible ? ratingText.width+12 : 0)); spacing: 5
                    Text { font.family: "Segoe UI"; width: parent.width; text: String(gallery.card.title || ""); elide: Text.ElideRight; color: "#f6f4f1"; font.pixelSize: Math.max(15,Math.min(21,root.width*.013)); font.weight: Font.DemiBold }
                    Text { font.family: "Segoe UI"; width: parent.width; text: [String(gallery.card.next || gallery.card.release || gallery.card.kind || ""),gallery.card.year ? String(gallery.card.year) : ""].filter(function(x) { return x !== "" }).join(" \u00b7 "); color: "#aaa8ac"; font.pixelSize: 11; elide: Text.ElideRight }
                }
                Text { font.family: "Segoe UI";
                    id: ratingText
                    visible: root.validRating(gallery.card) !== ""
                    anchors.right: parent.right; anchors.rightMargin: 16
                    y: gallery.imageHeight + 30
                    text: "\u2605 " + root.validRating(gallery.card); color: "#f9c27f"; font.pixelSize: 12
                }
                Rectangle {
                    visible: gallery.collectionKey === "continue" && Number(gallery.card.progress)>0
                    width: parent.width; height: 4; color: "#3bf8f5f3"
                    Rectangle { width: parent.width*root.pct(gallery.card.progress); height: parent.height; color: root.accent }
                }
            }
            onClicked: root.openRequested(gallery.card,galleryArt)
        }
        LibraryAltBadge {
            x: 12; y: Math.max(0,gallery.imageHeight - 33)
            factory: root.arBadgeFactory; card: gallery.card
            inView: { cinemaFlick.contentY; cinemaFlick.height; return gallery.collectionKey === "upNext" && root.inView(gallery,false) }
        }
    }

    Component {
        id: homeBody
        Column {
            width: parent ? parent.width : 0
            spacing: 0
            TitleStage { width: parent.width }
            Column {
                x: root.gutter; width: root.contentW; spacing: 14
                NavStrip { width: parent.width }
                Filmstrip { width: parent.width }
                Item { width: 1; height: 24 }
            }
        }
    }
    Component {
        id: collectionBody
        Column {
            width: parent ? parent.width : 0
            spacing: 0
            Column {
                id: galleryCol
                x: root.gutter; width: root.contentW; spacing: 0
                readonly property var items: root.rows(root.currentPage[0])
                NavStrip { width: parent.width }
                Item { width: 1; height: root.width <= 540 ? 25 : 37 }
                Item {
                    id: galleryHeading
                    width: parent.width; height: root.width <= 820 ? headingCol.implicitHeight + filtersPanel.implicitHeight + 20 : Math.max(headingCol.implicitHeight,filtersPanel.implicitHeight)
                    Column {
                        id: headingCol
                        width: root.width <= 820 ? parent.width : Math.max(0,parent.width - Math.min(460,parent.width*.45) - 20)
                        spacing: 10
                        Cue { label: "YOUR COLLECTION" }
                        Text { font.family: "Segoe UI";
                            width: parent.width; text: root.currentPage[1]; color: "white"; font.weight: Font.Bold
                            font.pixelSize: root.catalogFontPx
                            font.letterSpacing: -root.catalogFontPx*.05; wrapMode: Text.WordWrap; maximumLineCount: 2; elide: Text.ElideRight
                        }
                        Text { font.family: "Segoe UI"; width: parent.width; text: root.currentPage[2]; wrapMode: Text.WordWrap; maximumLineCount: 3; elide: Text.ElideRight; color: "#a5a3aa"; font.pixelSize: root.width <= 540 ? 12 : 14 }
                    }
                    Flow {
                        id: filtersPanel
                        x: root.width <= 820 ? 0 : Math.max(0,parent.width-width)
                        y: root.width <= 820 ? headingCol.implicitHeight+16 : Math.max(0,headingCol.implicitHeight-implicitHeight)
                        width: root.width <= 820 ? parent.width : Math.min(parent.width*.45, countNote.implicitWidth + spacing + categoryFilters.naturalWidth)
                        spacing: 12
                        Text { font.family: "Segoe UI"; id: countNote; topPadding: 7; text: root.countText(galleryCol.items.length); color: "#a5a3aa"; font.pixelSize: 12 }
                        LibraryAltFilters { id: categoryFilters; width: Math.min(naturalWidth, filtersPanel.width); selected: root.filter; accent: root.accent; onChosen: category => root.filterRequested(category) }
                    }
                }
                Item { width: 1; height: root.width <= 540 ? 20 : 26 }
                Flow {
                    id: galleryGrid
                    visible: galleryCol.items.length > 0
                    width: parent.width
                    spacing: root.width <= 540 ? 12 : 17
                    readonly property int cols: root.width <= 540 ? 1 : root.width <= 820 ? 2 : 3
                    readonly property real colW: Math.max(0,(width-(cols-1)*spacing)/cols)
                    Repeater {
                        model: galleryCol.items.slice(0,root.shown)
                        GalleryTile {
                            required property var modelData
                            required property int index
                            readonly property bool featureSpan: index === 0 && galleryCol.items.length > 3 && galleryGrid.cols > 1
                            width: featureSpan ? galleryGrid.colW*2+galleryGrid.spacing : galleryGrid.colW
                            imageHeight: root.width <= 540 ? Math.max(145,Math.min(200,root.width*.42))
                                  : root.width <= 820 ? featureSpan ? Math.max(180,Math.min(265,root.width*.32)) : Math.max(155,Math.min(245,root.width*.22))
                                  : Math.max(150,Math.min(260,root.width*.16))
                            card: modelData; collectionKey: root.currentPage[0]
                        }
                    }
                }
                Text { font.family: "Segoe UI"; visible: galleryCol.items.length === 0; width: parent.width; text: "Nothing here yet."; color: "#a5a3aa"; font.pixelSize: 14; topPadding: 22; bottomPadding: 40 }
                Item { width: 1; height: 42 }
            }
        }
    }
    Flickable {
        id: cinemaFlick
        objectName: "libraryCinemaContent"
        anchors.fill: parent
        clip: true; boundsBehavior: Flickable.StopAtBounds
        contentWidth: width; contentHeight: Math.max(height, routeLoader.height)
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
        onContentYChanged: root.more()
        onHeightChanged: Qt.callLater(root.more)
        Loader {
            id: routeLoader
            width: cinemaFlick.width
            height: item ? item.implicitHeight : 0
            sourceComponent: root.route === "home" ? homeBody : collectionBody
            onLoaded: Qt.callLater(root.more)
        }
    }
}
