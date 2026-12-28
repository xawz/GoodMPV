import QtQuick
import QtQuick.Effects
import QtQuick.Controls.Basic
import QtQuick.Dialogs
import "LibraryModels.js" as LayoutModels

// Library hub (follows the Hub mockup): Continue watching, then TV shows / Movies / Anime
// (order from Settings), and a page per show or movie with seasons / versions.
Rectangle {
    id: hub
    color: "#0F0F12"
    objectName: "libraryHub"

    // A flow with the width its visible children would need on a single line.
    component WrapFlow: Flow {
        readonly property real naturalWidth: {
            var total = 0, count = 0
            for (var i = 0; i < children.length; i++) {
                var c = children[i]
                if (c.visible && c.width > 0 && c.height > 0) {
                    total += c.width; count++
                }
            }
            return total + Math.max(0, count - 1) * spacing
        }
    }

    signal play(string path, var playlist)
    signal openSettings()
    signal toast(string msg)
    signal detailOpened()
    signal layoutNavigated()
    signal backRequested()
    signal forwardRequested()
    signal homeRequested()
    property bool canBack: false
    property bool canForward: false
    signal searchFocusReleased()
    signal renameAttempted()
    signal requestRenameReview(var folders)
    property string roomText: ""
    property string roomTip: ""
    readonly property var renameCandidates: typeof library.renameCandidates !== "undefined" ? library.renameCandidates : []
    readonly property int unresolvedCount: typeof library.unresolvedCount !== "undefined" ? Number(library.unresolvedCount) : 0
    function openRenameFolders(folders) {
        releaseSearchFocus()
        requestRenameReview(folders || renameCandidates)
    }

    // Library zoom (Ctrl +/−, Ctrl+wheel): the pages under the title bar are laid out for a
    // smaller or bigger window and scaled to fill it, like zoom in a web browser
    property real zoom: 1
    readonly property real zk: Math.max(1, zoom)          // zoomed in: pictures drawn sharper to match
    readonly property color accent: settings.values.accent || "#F59A23"
    readonly property color text1: "#F2F2F4"
    readonly property color text2: "#A0A0AA"
    property string page: "home"          // "home" | "show"
    // The original Classic shelves remain the default and the canonical search
    // surface. Only one alternative layout is loaded, and only when visible.
    readonly property string libraryLayout: String(settings.values.libraryLayout || "simkl")
    readonly property string motionMode: typeof settings.motionMode !== "undefined" ? settings.motionMode : String(settings.values.libraryMotion || "full")
    readonly property bool alternateHome: libraryLayout !== "simkl" && !searchOpen && query === ""
    readonly property bool classicActive: !alternateHome
    property string layoutRoute: "home"
    property string layoutFilter: "All"
    property var layoutHistory: ["home"]
    property int layoutCursor: 0
    property var layoutScroll: ({})
    property string activeLayoutScrollKey: ""
    property bool restoringLayoutScroll: false
    property int layoutNavSerial: 0
    readonly property var layoutNames: ({simkl:"Simkl original",sidebar:"Sidebar",cinematic:"Cinema stage",dashboard:"Control Room",gallery:"Poster Wall"})
    readonly property var layoutFiles: ({sidebar:"LibrarySidebar.qml",cinematic:"LibraryCinema.qml",dashboard:"LibraryDashboard.qml",gallery:"LibraryGallery.qml"})
    readonly property var layoutShelves: {
        if (!hub.alternateHome || !hub.visible || (hub.page !== "home" && !hub.pendingDetailReveal)) return ({})
        showInfo.rev
        var locals = typeof library.layoutLocalItems !== "undefined" ? library.layoutLocalItems : []
        if (typeof library.layoutLocalItems === "undefined") {
            var secs = library.sections || []
            for (var i=0;i<secs.length;++i) locals = locals.concat(secs[i].items || [])
        }
        var resumes = typeof library.continueItems !== "undefined" ? library.continueItems : (library.continueItem && library.continueItem.title ? [library.continueItem] : [])
        return LayoutModels.project(locals, resumes, showInfo.lists || ({}), hub.layoutFilter)
    }
    function scrollKey() { return libraryLayout+"|"+layoutRoute+"|"+layoutFilter }
    function saveAltScroll() {
        if (restoringLayoutScroll || !alternateLoader.item || activeLayoutScrollKey === "") return
        var y = Number(alternateLoader.item.contentY)
        if (!isFinite(y)) return
        var o=Object.assign({},layoutScroll);o[activeLayoutScrollKey]=Math.max(0,y);layoutScroll=o
    }
    function restoreAltScroll() {
        var key=scrollKey();restoringLayoutScroll=true;activeLayoutScrollKey=key
        Qt.callLater(function(){if(activeLayoutScrollKey!==key)return;if(alternateLoader.item && typeof alternateLoader.item.contentY !== "undefined") alternateLoader.item.contentY=Number(layoutScroll[key]||0);restoringLayoutScroll=false})
    }
    function changeLayoutRoute(route, record, reverse) {
        if (["home","library","added","plan","coming","hold","dropped","completed","upnext","recent","continuing","local"].indexOf(route)<0 || route===layoutRoute) return false
        saveAltScroll();navigationMotion.cancel()
        if(record!==false){var h=layoutHistory.slice(0,layoutCursor+1);h.push(route);layoutHistory=h;layoutCursor=h.length-1;layoutNavigated()}
        restoringLayoutScroll=true;++layoutNavSerial;layoutRoute=route;restoreAltScroll()
        if(alternateLoader.item&&hub.page==="home")navigationMotion.reveal(alternateLoader.item,null,null,!!reverse)
        return true
    }
    function layoutBack() { if(!alternateHome || page!=="home" || layoutCursor<=0)return false;--layoutCursor;return changeLayoutRoute(layoutHistory[layoutCursor],false,true) }
    function layoutForward() { if(!alternateHome || page!=="home" || layoutCursor>=layoutHistory.length-1)return false;++layoutCursor;return changeLayoutRoute(layoutHistory[layoutCursor],false,false) }
    function changeLayoutFilter(filter) {
        if(["All","Anime","Movies","TV Shows"].indexOf(filter)<0 || filter===layoutFilter)return
        saveAltScroll();restoringLayoutScroll=true;++layoutNavSerial;layoutFilter=filter;restoreAltScroll()
        if(alternateLoader.item&&hub.page==="home")navigationMotion.reveal(alternateLoader.item,null,null,false,"filter")
    }
    // The chosen layout may be constructed underneath Settings. Reveal it
    // only when the covering panel is gone, so the user sees the transition.
    property bool motionCovered: false
    property bool layoutRevealPending: false
    property bool layoutMotionInitialized: false
    Component.onCompleted: layoutMotionInitialized = true
    function revealChangedLayout() {
        if (!layoutRevealPending || motionCovered || !visible || page !== "home") return
        if (alternateHome && !alternateLoader.item) return
        layoutRevealPending = false
        navigationMotion.reveal(homePageItem(),null,null,false,"layout")
    }
    onLibraryLayoutChanged: {
        restoringLayoutScroll=true; ++layoutNavSerial
        if(navigationMotion)cancelVisualPreparation()
        if(page==="home") {
            if(layoutMotionInitialized) layoutRevealPending=true
            Qt.callLater(restoreAltScroll)
            Qt.callLater(revealChangedLayout)
        }
    }
    onMotionCoveredChanged: {
        if (motionCovered && navigationMotion)cancelVisualPreparation()
        else revealChangedLayout()
    }
    onVisibleChanged: { if(!visible && navigationMotion)cancelVisualPreparation(); else if(visible)Qt.callLater(revealChangedLayout) }
    onWidthChanged: if(pendingDetailReveal||pendingHomeMotion)cancelVisualPreparation()
    onHeightChanged: if(pendingDetailReveal||pendingHomeMotion)cancelVisualPreparation()
    onMotionModeChanged: if(motionMode!=="full"&&(pendingDetailReveal||pendingHomeMotion))cancelVisualPreparation()
    property rect requestedPlayRect: Qt.rect(0,0,0,0)
    property url requestedPlayArt: ""
    function cardArt(card) { return String((card || ({})).art || (card || ({})).poster || "") }
    function playWithOrigin(path,list,origin,art) {
        if(!path)return
        saveAltScroll()
        var r=origin && origin.visible ? origin.mapToItem(null,0,0,origin.width,origin.height) : Qt.rect(0,0,0,0)
        requestedPlayRect = r.width>12 && r.height>12 ? r : Qt.rect(0,0,0,0)
        requestedPlayArt=String(art||"")
        play(String(path),list || [String(path)])
    }
    property var pendingDetailOrigin: null
    property var pendingDetailReveal:null
    Timer {id:detailMotionPrep;interval:16;repeat:false;onTriggered:hub.advanceDetailReveal()}
    Timer {id:homeMotionPrep;interval:16;repeat:false;onTriggered:hub.revealHomeMotion()}
    property var lastDetailAnchor: null
    property string lastDetailIdentity: ""
    function motionKind(value) {
        var k=String(value||"").toLowerCase()
        return ["tv","shows","show","tv shows"].indexOf(k)>=0?"tv":(["movies","movie"].indexOf(k)>=0?"movies":k==="anime"?"anime":"")
    }
    function prepareDetail(card, origin, key) {
        saveAltScroll()
        var actual=origin && typeof origin.artUrl!=="undefined" && origin.artUrl ? String(origin.artUrl) : cardArt(card)
        pendingDetailOrigin=navigationMotion.capture(origin,actual,key||String((card||{}).id||(card||{}).sid||""))
        if(pendingDetailOrigin) {
            var raw=(card||{}).raw||({})
            pendingDetailOrigin.layoutKey=scrollKey()
            pendingDetailOrigin.queryKey=query+"|"+searchScope+"|"+searchKind
            pendingDetailOrigin.expectedLocal=String((card||{}).source==="local"?((card||{}).localId||(card||{}).id||""):((card||{}).id||""))
            pendingDetailOrigin.expectedSid=Number((card||{}).sid||raw.sid||0)
            pendingDetailOrigin.expectedKind=motionKind(raw.kind||(card||{}).kind)
        }
        navigationMotion.cancel()
    }
    function detailIdentity(route) {
        if(!route)return ""
        return route.type==="local" ? "local:"+String(route.id||"") : "provider:"+String(route.kind||"")+":"+String(route.sid||"")
    }
    // Different URI representations of a displayed poster are safe to bridge
    // only for the same exact selected local group / typed provider identity.
    // In particular do not use the provider's title-only compatibility path.
    function verifiedMotionIdentity(source,route) {
        if(!source||!route)return ""
        var identity=detailIdentity(route)
        if(source.identity===identity)return identity
        if(route.type==="local") {
            if((source.expectedLocal===String(route.id)) || (source.routeLocal===String(route.id)))return identity
            var chosen=cur.providerIdentity||({})
            if(source.expectedSid && Number(chosen.id)===Number(source.expectedSid) &&
               source.expectedKind && motionKind(chosen.kind)===source.expectedKind)return identity
        } else if(source.expectedSid && Number(source.expectedSid)===Number(route.sid) &&
                  source.expectedKind && source.expectedKind===motionKind(route.kind))return identity
        return ""
    }
    function homePageItem() { return hub.alternateHome && alternateLoader.item ? alternateLoader.item : homeFlick }
    function returnTarget(anchor,keepItem) {
        if(!anchor||anchor.layoutKey!==scrollKey()||(anchor.queryKey!==undefined&&anchor.queryKey!==query+"|"+searchScope+"|"+searchKind))return null
        var current=null
        if(alternateLoader.item && typeof alternateLoader.item.artForKey==="function") {
            var item=alternateLoader.item.artForKey(anchor.key)
            var actual=item && typeof item.artUrl!=="undefined" ? String(item.artUrl||"") : ""
            if(actual && (actual===anchor.art || anchor.identity))
                current=navigationMotion.capture(item,actual,anchor.key,!!keepItem)
        } else current=navigationMotion.findLiveClassic(homeFlick,anchor,!!keepItem)
        if(current) {
            current.layoutKey=scrollKey()
            current.queryKey=anchor.queryKey
            current.scope=anchor.scope||current.scope
            current.routeLocal=anchor.routeLocal||""
            current.identity=anchor.identity||""
            current.expectedLocal=anchor.expectedLocal||""
            current.expectedSid=anchor.expectedSid||0
            current.expectedKind=anchor.expectedKind||""
        }
        return current
    }
    property var pendingHomeMotion:null
    function cancelVisualPreparation() {
        detailMotionPrep.stop();homeMotionPrep.stop()
        pendingDetailReveal=null;pendingHomeMotion=null
        navigationMotion.cancel()
    }
    function finishHomeMotion(request,target) {
        homeMotionPrep.stop()
        navigationMotion.reveal(homePageItem(),request.source,target,true,"detail-back")
        pendingHomeMotion=null
    }
    function revealHomeMotion() {
        if(!pendingHomeMotion||page!=="home")return
        var request=pendingHomeMotion
        if(motionCovered || !visible){cancelVisualPreparation();return}
        if(motionMode!=="full"){finishHomeMotion(request,null);return}
        if(alternateHome&&!alternateLoader.item){
            if(++request.attempts<8 && Date.now()-request.started<160)homeMotionPrep.restart()
            else cancelVisualPreparation()
            return
        }
        if(!request.placed){
            request.placed=true
            if(alternateLoader.item&&alternateHome){
                var key=scrollKey();restoringLayoutScroll=true;activeLayoutScrollKey=key
                if(typeof alternateLoader.item.contentY!=="undefined")alternateLoader.item.contentY=Number(layoutScroll[key]||0)
                restoringLayoutScroll=false
            } else homeCol.forceLayout()
        }
        // Restore only the exact clicked horizontal shelf, before measuring
        // its current live delegate. Incoming Home stays visually hidden.
        if(!alternateHome && request.anchor && request.anchor.layoutKey===scrollKey() &&
                request.anchor.queryKey===query+"|"+searchScope+"|"+searchKind)
            navigationMotion.restoreClassicShelf(homeFlick,request.anchor)
        ++request.attempts
        var target=returnTarget(request.anchor,true),prev=request.previous
        // The same delegate's temporary zero/old geometry is not a target.
        // Two actual polish/frame samples must agree before exposing it.
        var stable=target&&prev&&target.key===prev.key&&target.art===prev.art&&
            Math.abs(target.rect.x-prev.x)+Math.abs(target.rect.y-prev.y)+
            Math.abs(target.rect.width-prev.w)+Math.abs(target.rect.height-prev.h)<=2
        if(stable&&navigationMotion.preparedReady){finishHomeMotion(request,target);return}
        if(request.attempts>=8||(request.attempts>=2&&Date.now()-request.started>=160)||!request.source||!request.anchor){finishHomeMotion(request,null);return}
        request.previous=target?{key:target.key,art:target.art,x:target.rect.x,y:target.rect.y,w:target.rect.width,h:target.rect.height}:null
        homeMotionPrep.restart()
    }
    function goHome() {
        if(page!=="show")return false
        if(pendingDetailReveal){cancelVisualPreparation();page="home";restoreAltScroll();return true}
        var anchor=lastDetailAnchor,identity=detailIdentity(detailRoute())
        var source=navigationMotion.capture(bandArt,cardArt(bandArt.card),anchor?anchor.key:"")
        if(source&&anchor&&anchor.identity===identity)source.identity=identity
        navigationMotion.prepareSource(source)
        pendingHomeMotion={source:source,anchor:anchor,heldInfo:si,attempts:0,started:Date.now(),placed:false,previous:null}
        page="home"
        if(motionMode==="full"&&source)homeMotionPrep.restart()
        else revealHomeMotion()
        return true
    }
    function fromAltMyList(card) { return layoutRoute==="upnext" || (layoutRoute==="home" && (libraryLayout==="sidebar" || libraryLayout==="dashboard") && (card.bucket==="upNext" || !!card.arCard)) }
    function openLayoutCard(card, origin) {
        if(!card)return false
        var raw=card.raw||({}),fromMyList=fromAltMyList(card)
        prepareDetail(card,origin,card.key)
        if(card.source==="local" && card.localId) {
            if(pendingDetailOrigin)pendingDetailOrigin.routeLocal=String(card.localId)
            return openShow(String(card.localId),fromMyList)
        }
        if(card.tag==="DROPPED" || card.tag==="ON HOLD") {
            return card.tag==="DROPPED" ? openDropped(Object.assign({},raw,{localId:card.localId||raw.localId||""})) : openHold(Object.assign({},raw,{localId:card.localId||raw.localId||""}))
        }
        if(card.localId){
            if(pendingDetailOrigin)pendingDetailOrigin.routeLocal=String(card.localId)
            if(openShow(String(card.localId),fromMyList,true))return true
        }
        return openSimkl(raw,fromMyList)
    }
    function playLayoutCard(card, origin) {
        if(!card)return
        var path=String(card.path||""), local=card.localId ? library.detail(String(card.localId)) : ({})
        if(path && !detailContainsPath(local,path)) local=detailAtPath(path)
        if(!local || !local.id || (path && !detailContainsPath(local,path))) { openLayoutCard(card,origin);return }
        if(!path)path=String((local.resume||{}).path||(local.paths||[""])[0]||"")
        if(!detailContainsPath(local,path)){openLayoutCard(card,origin);return}
        var originArt = origin && typeof origin.artUrl !== "undefined" && origin.artUrl ? String(origin.artUrl) :
                        libraryLayout === "cinematic" ? (card.wide || card.art) : (card.art || card.wide)
        playWithOrigin(path,library.playlistFor(path),origin,originArt)
    }
    LibraryMotion { id: navigationMotion; mode: hub.motionMode }
    Component { id: alternateArBadge; ArBadge {} }
    onPageChanged: {
        // Result selection can change pages before a passive tap completes.
        // Leave the search query/open state intact, but release its typing focus.
        if(page!=="home" && pendingHomeMotion)pendingHomeMotion=null
        if (page !== "home" && searchHasFocus) releaseSearchFocus()
        if (page !== "show" && typeof matchPop !== "undefined") matchPop.close()
        if (page !== "show" && typeof watchPrompt !== "undefined") watchPrompt.close()
        if (page !== "show" && typeof showInfo !== "undefined" && typeof showInfo.clearRatingLinks === "function") showInfo.clearRatingLinks()
    }
    property var cur: ({})
    property string curId: ""
    onCurIdChanged: if (typeof watchPrompt !== "undefined" && watchPrompt.visible) watchPrompt.close()
    property bool myListDetail: false    // episode badges only on details opened from My list
    property string rematchAnchor: ""
    property int seasonIdx: 0
    property string seasonLabel: ""
    // Simkl show info (signed-in users): details, next episode, progress, episodes not in your folder
    readonly property var si: {
        showInfo.rev; tracker.rev
        if (page !== "show") {
            // Preserve already-resolved visual metadata while the outgoing
            // detail is held; never initiate another provider lookup on Home.
            if(pendingHomeMotion && pendingHomeMotion.heldInfo)return pendingHomeMotion.heldInfo
            if (typeof showInfo.clearRatingLinks === "function") showInfo.clearRatingLinks()
            return ({})
        }
        if (cur.remote) return showInfo.forId(cur.sid, cur.skKind, cur.catalog === true)
        if (!cur.id) {
            if (typeof showInfo.clearRatingLinks === "function") showInfo.clearRatingLinks()
            return ({})
        }
        return showInfo.forShow(cur.title || "", cur.category || curId.split(":")[0], (cur.paths || [""])[0] || "")
    }
    readonly property bool siOk: si.ok === true
    readonly property var seasonsAll: siOk ? showInfo.seasons(cur.seasons || [], si) : (cur.seasons || [])
    property string query: ""
    property string searchScope: "all"   // All combines the local Library and debounced Simkl catalogue search.
    property string searchKind: "all"
    readonly property bool searchHasFocus: searchOpen && searchField.activeFocus
    readonly property bool keyboardPopupOpen: confirmPop.visible || matchPop.visible || libDlg.visible || watchPrompt.visible
    property int searchSession: 0
    readonly property string onlineQuery: query.trim().replace(/\s+/g, " ")
    readonly property bool globalSearchActive: searchOpen && searchScope === "all" && page === "home" && hub.visible
    readonly property bool globalSearchCurrent: typeof globalSearch !== "undefined" &&
                                                       globalSearch.query === onlineQuery && globalSearch.kind === searchKind

    function localSectionKind(section) {
        var label = String(section.label || "").toLowerCase()
        return label === "tv shows" ? "tv" : label === "movies" ? "movies" : label === "anime" ? "anime" : ""
    }
    // Use one filtered local result model for the displayed sections, count,
    // and exact remote de-duplication. No category filters change the normal
    // home screen until a search query is entered.
    readonly property var localSearchSections: {
        if (!hub.classicActive) return []
        var out = [], secs = library.sections
        var kind = searchOpen && query !== "" ? searchKind : "all"
        for (var i = 0; i < secs.length; i++) {
            var sec = secs[i]
            if (kind !== "all" && localSectionKind(sec) !== kind) continue
            var hits = (sec.items || []).filter(function (item) { return hub.matches(item.title) })
            if (hits.length) out.push({ label: sec.label, items: hits })
        }
        return out
    }
    readonly property int localHitCount: {
        var count = 0
        for (var i = 0; i < localSearchSections.length; i++) count += localSearchSections[i].items.length
        return count
    }
    readonly property var localVisibleIds: {
        var ids = []
        for (var i = 0; i < localSearchSections.length; i++)
            for (var j = 0; j < localSearchSections[i].items.length; j++) {
                var id = String(localSearchSections[i].items[j].id || "")
                if (id) ids.push(id)
            }
        return ids
    }
    readonly property var rawGlobalCards: globalSearchActive && globalSearchCurrent ? globalSearch.results : []
    readonly property var globalCards: {
        var rows = rawGlobalCards
        if (!rows.length || !localVisibleIds.length) return rows
        if (typeof showInfo !== "undefined" && typeof showInfo.filterCatalogDuplicates === "function") {
            showInfo.rev; tracker.rev
            // Only verified exact provider identity may hide a duplicate of
            // a matching local card. Similar titles remain distinct.
            var filtered = showInfo.filterCatalogDuplicates(rows, localVisibleIds)
            return filtered === undefined || filtered === null ? rows : filtered
        }
        return rows
    }
    function syncGlobalSearch() {
        if (typeof globalSearch === "undefined") return
        if (!globalSearchActive || onlineQuery.length < 2) { globalSearch.cancel(); return }
        globalSearch.request(onlineQuery, searchKind)  // the controller owns debounce, cache and stale-response cancellation
    }
    onGlobalSearchActiveChanged: syncGlobalSearch()
    onOnlineQueryChanged: {
        if(navigationMotion&&(navigationMotion.active||pendingDetailReveal||pendingHomeMotion))cancelVisualPreparation()
        if (page === "home" && homeFlick) homeFlick.contentY = 0
        syncGlobalSearch()
    }
    onSearchKindChanged: {
        if(navigationMotion&&(navigationMotion.active||pendingDetailReveal||pendingHomeMotion))cancelVisualPreparation()
        if (page === "home" && homeFlick) homeFlick.contentY = 0
        syncGlobalSearch()
    }
    function releaseSearchFocus() {
        // Do not override focus acquired by the control the user actually clicked.
        if (!searchField.activeFocus) return
        // Let Main hand off the still-active text field deterministically to
        // its shortcut item; clear directly only if Main cannot claim focus.
        searchFocusReleased()
        if (searchField.activeFocus) searchField.focus = false
    }
    function blurSearchAt(point) {
        if (!searchHasFocus || !point) return
        var fieldPoint = searchBox.mapFromItem(hub, point.x, point.y)
        if (searchBox.contains(fieldPoint)) return
        var togglePoint = searchToggle.mapFromItem(hub, point.x, point.y)
        if (searchToggle.contains(togglePoint)) return
        releaseSearchFocus()
    }
    function closeSearch() {
        searchSession++
        releaseSearchFocus()
        searchOpen = false
        searchField.text = ""
        searchScope = "all"
        searchKind = "all"
    }
    function focusSearch() {
        if (!searchOpen) {
            searchSession++
            searchScope = "all"; searchKind = "all"
            page = "home"; searchOpen = true
        } else if (page !== "home") page = "home"
        searchField.forceActiveFocus()
    }
    function toggleSearch() {
        if (searchOpen) { closeSearch(); return }
        focusSearch()
    }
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
    readonly property bool skHome: hub.classicActive && (simkl.connected || mal.active) && showInfo.lists.recent !== undefined && query === ""
    property string planTab: "TV"
    property string planSort: "Rank"
    property string holdTab: "TV"
    property string droppedTab: "TV"
    property string localTab: ""
    property var exp: ({})
    function toggleExp(k) { var o = Object.assign({}, exp); o[k] = !o[k]; exp = o }

    // A show detail has a real local library identity OR a stable account title identity.
    // Never use the empty local ID of a remote card as a Forward-history entry.
    property int detailSerial: 0
    function validRemote(c) {
        var sid = c ? Number(c.sid) : 0
        return c && isFinite(sid) && sid !== 0 && Math.floor(sid) === sid &&
               ["tv", "anime", "movies"].indexOf(String(c.kind || "")) >= 0
    }
    function clearInvalidDetail() {
        cancelVisualPreparation(); pendingDetailOrigin=null; lastDetailAnchor=null; lastDetailIdentity=""
        confirmPop.close(); matchPop.close(); page = "home"
        curId = ""; cur = ({}); myListDetail = false
        seasonIdx = 0; seasonLabel = ""; detailSerial++
    }
    function commitDetailReveal(source) {
        detailMotionPrep.stop()
        if(page!=="show"){cancelVisualPreparation();return}
        ratingsFlow.forceLayout();bandActions.forceLayout();imdbInfo.forceLayout()
        bandCol.forceLayout();listCol.forceLayout()
        if(typeof sideCol.forceLayout==="function")sideCol.forceLayout()
        var target=navigationMotion.capture(bandArt,cardArt(bandArt.card),source?source.key:"",true)
        if(target&&source&&source.identity)target.identity=source.identity
        navigationMotion.reveal(showFlick,source,target,false,"navigation",bandCol)
        pendingDetailReveal=null
    }
    function advanceDetailReveal() {
        if(!pendingDetailReveal||page!=="show")return
        var request=pendingDetailReveal
        if(request.serial!==detailSerial||motionCovered||!visible){cancelVisualPreparation();return}
        ++request.attempts
        if(motionMode!=="full"||navigationMotion.preparedReady||request.attempts>=8||Date.now()-request.started>=160)commitDetailReveal(request.source)
        else detailMotionPrep.restart()
    }
    function finishDetailOpen() {
        var source=pendingDetailOrigin;pendingDetailOrigin=null
        saveAltScroll();detailMotionPrep.stop();homeMotionPrep.stop();pendingHomeMotion=null
        navigationMotion.prepareSource(source)
        confirmPop.close();matchPop.close();detailSerial++
        pendingDetailReveal=motionMode==="full"&&source&&!searchOpen?{source:source,serial:detailSerial,attempts:0,started:Date.now()}:null
        page="show";showFlick.contentY=0
        var route=detailRoute()
        lastDetailIdentity=detailIdentity(route)
        if(source)source.identity=verifiedMotionIdentity(source,route)
        lastDetailAnchor=source;detailOpened()
        if(pendingDetailReveal&&!navigationMotion.preparedReady)detailMotionPrep.restart()
        else commitDetailReveal(source)
        return true
    }

    function openRemoteDetail(c, fromMyList) {
        if (!validRemote(c)) { clearInvalidDetail(); return false }
        myListDetail = fromMyList === true
        curId = ""
        cur = { remote: true, catalog: c.catalog === true, sid: Number(c.sid), skKind: String(c.kind),
                title: String(c.title || "Unknown title"), art: String(c.poster || ""),
                bg: "#3A3D48", seasons: [],
                kindLabel: c.kind === "movies" ? "Movie" : (c.kind === "anime" ? "Anime" : "TV show") }
        seasonIdx = 0; seasonLabel = ""
        return finishDetailOpen()
    }

    function openCatalogResult(c) {
        if (validRemote(c) && typeof showInfo.rememberCatalogResult === "function")
            showInfo.rememberCatalogResult(c)
        return openRemoteDetail(Object.assign({}, c, { catalog: true }), false)
    }

    // On fresh account-card entry, prefer an available local detail. If the
    // match went stale, still open the actual remote title rather than a blank page.
    function openSimkl(c, fromMyList) {
        if (!validRemote(c)) { clearInvalidDetail(); return false }
        var id = showInfo.localFor(c.sid, c.title || "")
        if(id) {
            // Preserve the actual chosen route; never make an extra artwork match.
            if(pendingDetailOrigin&&Number(c.sid)===pendingDetailOrigin.expectedSid&&motionKind(c.kind)===pendingDetailOrigin.expectedKind)
                pendingDetailOrigin.routeLocal=String(id)
            if(openShow(id,fromMyList===true,true))return true
        }
        return openRemoteDetail(c, fromMyList)
    }

    // Hold rows are explicitly mapped by the backend. In particular, never
    // use a title-only local fallback for a remote account title on this list.
    function openHold(c) {
        if (!c || ["tv", "anime"].indexOf(String(c.kind || "")) < 0) return false
        if(c.localId) {
            if(pendingDetailOrigin)pendingDetailOrigin.routeLocal=String(c.localId)
            if(openShow(String(c.localId),false,true))return true
        }
        if (validRemote(c)) return openRemoteDetail(c, false)
        toast("This held title is no longer available. Refresh the Library.")
        return false
    }

    function openDropped(c) {
        if(!c || ["tv","anime"].indexOf(String(c.kind||""))<0)return false
        if(c.localId) {
            if(pendingDetailOrigin)pendingDetailOrigin.routeLocal=String(c.localId)
            if(openShow(String(c.localId),false,true))return true
        }
        if(validRemote(c))return openRemoteDetail(c,false)
        toast("This dropped title is no longer available. Refresh the Library.")
        return false
    }

    function openShow(id, fromMyList, allowRemoteFallback) {
        var wanted = String(id || "")
        var detail = wanted !== "" ? library.detail(wanted) : ({})
        if (!detail || !detail.id || String(detail.id) !== wanted) {
            if (!allowRemoteFallback) clearInvalidDetail()
            return false
        }
        myListDetail = fromMyList === true
        curId = wanted; cur = detail
        seasonIdx = cur.seasons ? Math.max(0, cur.seasons.length - 1) : 0
        // open on the season you're in
        if (cur.seasons && cur.resume) for (var i = 0; i < cur.seasons.length; i++)
            for (var j = 0; j < cur.seasons[i].eps.length; j++) if (cur.seasons[i].eps[j].path === cur.resume.path) seasonIdx = i
        seasonLabel = cur.seasons && cur.seasons.length ? cur.seasons[seasonIdx].label : ""
        finishDetailOpen()
        library.wantStills(wanted)
        return true
    }

    // Store only scalar, stable route fields, never a mutable model/delegate or
    // the fetched show data. Restore from the same identity, including entry origin.
    function detailRoute() {
        if (page !== "show") return null
        var route = { fromMyList: myListDetail, seasonLabel: String(seasonLabel || ""),
                      seasonIdx: seasonIdx, scrollY: showFlick.contentY }
        if (cur.remote === true) {
            var card = { sid: Number(cur.sid), kind: String(cur.skKind || ""),
                         title: String(cur.title || ""), poster: String(cur.art || "") }
            if (!validRemote(card)) return null
            return Object.assign(route, { type: "remote", sid: card.sid, kind: card.kind,
                                          title: card.title, poster: card.poster, catalog: cur.catalog === true })
        }
        if (!cur.id || !curId || String(cur.id) !== curId) return null
        return Object.assign(route, { type: "local", id: curId,
            path: String((cur.resume || {}).path || (cur.paths || [""])[0] || "") })
    }

    function detailContainsPath(detail, path) {
        if (!detail || !detail.id || !path) return false
        var want = String(path).replace(/\\/g, "/").toLowerCase()
        return (detail.paths || []).some(p => String(p).replace(/\\/g, "/").toLowerCase() === want)
    }

    function detailAtPath(path) {
        if (!path || typeof library.detailForPath !== "function") return ({})
        var detail = library.detailForPath(String(path))
        return detailContainsPath(detail, path) ? detail : ({})
    }

    function localDetailRoute(id, path) {
        var detail = id ? library.detail(String(id)) : ({})
        if (path && !detailContainsPath(detail, path)) {
            // The old ID can still refer to a different same-title show.
            // Never follow that group when the stored file disagrees.
            return detailAtPath(path)
        }
        return detail && detail.id ? detail : ({})
    }

    function restoreDetail(route) {
        if (!route) { clearInvalidDetail(); return false }
        pendingDetailOrigin=page==="home"&&lastDetailAnchor&&lastDetailIdentity===detailIdentity(route)?returnTarget(lastDetailAnchor):null
        // Replay the original remote identity directly; a newly downloaded
        // title can be resolved on a fresh card click, not via a loose title
        // match that silently changes this history entry.
        var local = route.type === "local" ? localDetailRoute(route.id, route.path || "") : ({})
        var opened = route.type === "remote"
            ? openRemoteDetail({ sid: route.sid, kind: route.kind, title: route.title, poster: route.poster, catalog: route.catalog === true }, route.fromMyList)
            : route.type === "local" && local.id ? openShow(local.id, route.fromMyList) : false
        if (!opened) { clearInvalidDetail(); return false }
        var idx = Number(route.seasonIdx)
        if (isFinite(idx) && idx >= 0) seasonIdx = Math.floor(idx)
        seasonLabel = String(route.seasonLabel || "")
        var serial = detailSerial, wantedY = Number(route.scrollY) || 0
        Qt.callLater(function () {
            if (page === "show" && detailSerial === serial)
                showFlick.contentY = Math.max(0, Math.min(wantedY, showFlick.contentHeight - showFlick.height))
        })
        return true
    }

    function scrollHome(y) { if (page === "home") { if(alternateHome&&alternateLoader.item)alternateLoader.item.contentY=y;else homeFlick.contentY=y } else showFlick.contentY = y }
    function refresh() {
        if (page === "show" && !cur.remote) {
            var anchorPath = rematchAnchor || (cur.resume || {}).path || (cur.paths || [""])[0] || ""
            var detail = localDetailRoute(curId, anchorPath)
            // An ordinary episode deletion may remove the resume target.
            // Preserve the detail only if another original file still agrees.
            if (!detail.id && !rematchAnchor) {
                var oldPaths = cur.paths || []
                for (var k = 0; k < oldPaths.length && !detail.id; k++)
                    detail = localDetailRoute(curId, oldPaths[k])
            }
            if (!detail || !detail.id) { clearInvalidDetail(); return }
            // A confirmed provider match may change the category and group ID.
            // Stay on the same media and preserve the selected season.
            var chosen = seasonLabel
            curId = String(detail.id)
            cur = detail
            var seasons = seasonsAll || []
            if (seasons.length) {
                var idx = seasons.findIndex(s => s.label === chosen)
                seasonIdx = idx >= 0 ? idx : Math.max(0, Math.min(seasons.length - 1, seasonIdx))
                seasonLabel = seasons[seasonIdx].label
            }
        }
    }
    Connections { target: library; function onChanged() { hub.refresh() } }

    function matches(t) { return query === "" || t.toLowerCase().indexOf(query.toLowerCase()) >= 0 }
    function localCatalogBadge(card) {
        var identity = card.providerIdentity || ({})
        if (identity.id) {
            // A same-name show can have a different release status.
            return typeof showInfo.badgeForId === "function" ? showInfo.badgeForId(Number(identity.id)) : ""
        }
        return showInfo.badgeFor(card.title || "")
    }

    // ------------------------------------------------------------------ header
    Rectangle {
        id: top
        objectName: "libraryHeader"
        readonly property bool compactNav: width < 710
        readonly property real titleRight: navRow.x+navRow.width
        readonly property real searchLeft: titleRight+12
        readonly property real searchRight: hubBtns.x-headerActions.width-18
        readonly property bool searchStacked: headerActions.stacked || searchRight-searchLeft < 160
        anchors { left: parent.left; right: parent.right; top: parent.top }
        height: 56 + (headerActions.stacked ? headerActions.implicitHeight+8 : 0) + (searchStacked ? 46 : 0)
        color: hub.libraryLayout === "simkl" ? "#0F0F12" : hub.libraryLayout === "dashboard" ? "#14171A" : hub.libraryLayout === "cinematic" ? "#0D1015" : "#121318"; z: 5
        Rectangle { anchors { left: parent.left; right: parent.right; bottom: parent.bottom } height: 1; color: "#1E1E24" }
        MouseArea { anchors.fill: parent; onDoubleClicked: host.toggleMaximized() }

        Row {
            id: navRow
            objectName: "libraryNavigation"
            x: top.width < 480 ? 8 : 20; y: (56-height)/2; height:36
            spacing: top.compactNav ? 3 : 8
            HeaderNavButton {
                visible: hub.libraryLayout === "sidebar" && top.width >= 420
                objectName: "librarySidebarToggle"; glyph: "library_menu"; label: "Collapse or expand sidebar"
                onClicked: settings.setKeep("librarySidebarCollapsed",!(settings.values.librarySidebarCollapsed===true))
            }
            Button {
                id: homeTitle
                objectName: "libraryHomeTitle"
                width: top.compactNav ? 34 : brandText.implicitWidth+43; height:36
                padding:0; activeFocusOnTab:true; Accessible.name:"GoodMPV home"
                onClicked:hub.homeRequested()
                background:Rectangle{radius:7;color:homeTitle.hovered?"#202127":"transparent";border.color:homeTitle.activeFocus?hub.accent:"transparent"}
                contentItem:Item {
                    Row {
                        anchors.centerIn:parent; spacing:9
                        Rectangle {
                            width:27;height:27;radius:7;color:"transparent";border.width:1.5;border.color:hub.accent
                            Image{anchors.centerIn:parent;anchors.horizontalCenterOffset:1;source:"icons/library_brand.svg";width:12;height:14;sourceSize:Qt.size(16,18)}
                        }
                        Text {id:brandText;visible:!top.compactNav;text:"GoodMPV";font.pixelSize:16;font.weight:Font.Bold;color:hub.text1;anchors.verticalCenter:parent.verticalCenter}
                    }
                }
            }
            HeaderNavButton { objectName:"libraryBackTitle"; glyph:"library_arrow"; label:"Back"; enabled:hub.canBack; onClicked:hub.backRequested() }
            HeaderNavButton { objectName:"libraryForward"; glyph:"library_arrow"; turn:180; label:"Forward"; enabled:hub.canForward; onClicked:hub.forwardRequested() }
            Rectangle {visible:!top.compactNav;width:1;height:23;color:"#35353C";anchors.verticalCenter:parent.verticalCenter}
            HeaderNavButton {objectName:"libraryHomeButton";glyph:"library_home";label:"Home";showLabel:!top.compactNav;onClicked:hub.homeRequested()}
        }
        WinButtons { id: hubBtns; objectName: "libraryWindowButtons"; anchors { right: parent.right; top: parent.top } }
        WrapFlow {
            id: headerActions
            objectName: "libraryHeaderActions"
            readonly property bool stacked: naturalWidth > hubBtns.x - 8 - top.titleRight - 8
            x: stacked ? 20 : hubBtns.x - 8 - width
            y: stacked ? 58 : (56 - implicitHeight) / 2
            width: stacked ? Math.max(1,top.width-40) : naturalWidth
            height: implicitHeight
            spacing: 6
            // Watch together room
            Rectangle {
                id: roomPill
                visible: hub.roomText !== ""
                readonly property bool open: roomHover.hovered
                height: 30; radius: 15; color: open ? "#2EFFC266" : "#1FFFC266"; border.color: "#59FFC266"
                width: Math.min(top.width - 40, 24 + 15 + 8 + roomLabel.implicitWidth + (open ? 8 + leaveBtn.width : 0))
                clip: true
                HoverHandler { id: roomHover }
                ToolTip.visible: open && !leaveM.containsMouse; ToolTip.text: hub.roomTip || hub.roomText; ToolTip.delay: 600
                Row { id: roomRow; x: 12; anchors.verticalCenter: parent.verticalCenter; spacing: 8
                    Image { source: "icons/together.svg"; width: 15; height: 15; sourceSize: Qt.size(Math.ceil(15 * hub.zk), Math.ceil(15 * hub.zk)); anchors.verticalCenter: parent.verticalCenter; opacity: 0.85 }
                    Text {
                        id: roomLabel
                        width: Math.max(0, roomPill.width - 24 - 15 - 8 - (roomPill.open ? 8 + leaveBtn.width : 0))
                        elide: Text.ElideRight; text: hub.roomText; color: "#FFD79A"; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter
                    }
                    Rectangle {
                        id: leaveBtn
                        visible: roomPill.open
                        width: leaveT.implicitWidth + 20; height: 22; radius: 11; anchors.verticalCenter: parent.verticalCenter
                        color: leaveM.containsMouse ? "#E5484D" : "#33FF6B6B"
                        Text { id: leaveT; anchors.centerIn: parent; text: "Leave"; color: leaveM.containsMouse ? "#FFFFFF" : "#FF9E9E"; font.pixelSize: 12; font.weight: Font.DemiBold }
                        MouseArea { id: leaveM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                            onClicked: { together.leave(); hub.toast("Left the Watch together room") } }
                    } }
            }
            // the MyAnimeList sign-in ran out (about once a month without use)
            Rectangle {
                visible: mal.expired
                height: 30; radius: 15; width: malRow.implicitWidth + 24
                color: malM.containsMouse ? "#33FF8A8A" : "#1FFF8A8A"; border.color: "#59FF8A8A"
                Row { id: malRow; anchors.centerIn: parent; spacing: 8
                    Image { source: "icons/mal_logo.png"; width: 15; height: 15; smooth: true; mipmap: true; anchors.verticalCenter: parent.verticalCenter }
                    Text { text: mal.state === "waiting" ? "Waiting for your browser…" : "Sign in to MyAnimeList again"; color: "#FFB8B8"; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter } }
                MouseArea { id: malM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                    onClicked: if (mal.state !== "waiting") mal.connectAccount()
                    ToolTip.visible: containsMouse; ToolTip.delay: 500
                    ToolTip.text: mal.state === "error" && mal.message !== "" ? mal.message : (mal.pending > 0 ? mal.pending + (mal.pending === 1 ? " change is" : " changes are") + " waiting to be sent" : "Your sign-in ran out") }
            }
            // a new version of GoodMPV
            Rectangle {
                visible: updates.available
                height: 30; radius: 15; width: upRow.implicitWidth + 24
                color: upM.containsMouse ? "#335BD69A" : "#1F5BD69A"; border.color: "#595BD69A"
                Row { id: upRow; anchors.centerIn: parent; spacing: 8
                    Rectangle { width: 7; height: 7; radius: 4; color: "#5BD69A"; anchors.verticalCenter: parent.verticalCenter }
                    Text { text: "Update " + updates.newVersion; color: "#B6F0D0"; font.pixelSize: 12; font.weight: Font.DemiBold; anchors.verticalCenter: parent.verticalCenter } }
                MouseArea { id: upM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: updates.show(false)
                    ToolTip.visible: containsMouse; ToolTip.delay: 500; ToolTip.text: "See what’s new and update" }
            }
            // Automatic local-library scan status, not a refresh button.
            Rectangle {
                id: pill
                objectName: "librarySyncStatus"
                readonly property string statusState: typeof library.scanState !== "undefined" ? String(library.scanState) : (library.scanning ? "scanning" : "idle")
                readonly property string statusText: typeof library.scanState !== "undefined" || library.scanning ? (library.scanText || "Library status unavailable") : "Library status unavailable"
                readonly property bool busy: statusState === "scanning"
                readonly property bool ready: statusState === "ready"
                readonly property bool failed: statusState === "offline" || statusState === "error"
                height: 30; radius: 15
                color: "#1A1A20"; border.color: "#26262E"
                width: Math.min(Math.max(0, top.width - 40), 24 + 14 + 8 + scanLabel.implicitWidth)
                Accessible.role: Accessible.StaticText
                Accessible.name: statusText
                Row {
                    id: pillRow; anchors.centerIn: parent; spacing: 8
                    Image {
                        objectName: "librarySyncStatusIcon"
                        anchors.verticalCenter: parent.verticalCenter
                        source: pill.busy ? "icons/spinner.svg" : pill.ready ? "icons/check_green.svg" : pill.failed ? "icons/close_red.svg" : "icons/clock.svg"
                        width: 14; height: 14; sourceSize: Qt.size(Math.ceil(14 * hub.zk), Math.ceil(14 * hub.zk))
                        RotationAnimation on rotation { running: pill.busy; from: 0; to: 360; loops: Animation.Infinite; duration: 900 }
                        onSourceChanged: rotation = 0
                    }
                    Text {
                        id: scanLabel
                        objectName: "librarySyncStatusLabel"
                        width: Math.max(0, pill.width - 24 - 14 - 8); elide: Text.ElideRight
                        text: pill.statusText; color: pill.failed ? "#FF9E9E" : "#C8C8D0"; font.pixelSize: 12
                        anchors.verticalCenter: parent.verticalCenter
                    }
                }
                HoverHandler { id: scanStatusHover }
                ToolTip.visible: scanStatusHover.hovered && scanLabel.truncated
                ToolTip.text: statusText
                ToolTip.delay: 600
            }
            HeaderNavButton { objectName:"librarySettingsButton"; glyph:"settings"; label:"Settings"; onClicked:hub.openSettings() }
        }
        Rectangle {
            id: searchBox
            objectName: "librarySearchBox"
            width: top.searchStacked ? Math.max(80,Math.min(440,top.width-32)) : Math.max(80,Math.min(440,top.searchRight-top.searchLeft))
            x: top.searchStacked ? (top.width-width)/2 : Math.max(top.searchLeft,Math.min((top.width-width)/2,top.searchRight-width))
            y: top.searchStacked ? 56+(headerActions.stacked?headerActions.implicitHeight+8:0)+5 : 10
            height:36; radius:8; color:"#17171C"; border.color:searchField.activeFocus?hub.accent:"#2E2E36"
            HeaderNavButton {
                id:searchToggle; objectName:"librarySearchToggle"; glyph:"search"; label:"Search Library and Simkl"
                width:36;height:34;anchors.left:parent.left;anchors.verticalCenter:parent.verticalCenter
                onClicked:hub.focusSearch()
            }
            TextField {
                id:searchField; objectName:"librarySearchField"
                anchors {left:searchToggle.right;right:searchKey.left;verticalCenter:parent.verticalCenter;rightMargin:clearSearchBtn.visible?28:3}
                height:34; visible:true; background:Item{}
                placeholderText:hub.searchScope==="all"?"Search Library and Simkl":"Search your library";placeholderTextColor:"#8B8B96"
                color:hub.text1;font.pixelSize:13;leftPadding:1;rightPadding:2;selectByMouse:true
                Accessible.name:"Search Library and Simkl"
                onActiveFocusChanged: if(activeFocus && !hub.searchOpen) hub.focusSearch()
                onTextChanged:{hub.query=text.trim();if(text!=="" && !hub.searchOpen)hub.focusSearch();if(hub.page!=="home" && text!=="")hub.page="home"}
                Keys.onEscapePressed:hub.closeSearch()
            }
            HeaderNavButton {
                id:clearSearchBtn; objectName:"librarySearchClear"; glyph:"win_close";label:"Clear search"
                visible:searchField.text!=="";width:25;height:26;anchors.right:searchKey.left;anchors.verticalCenter:parent.verticalCenter
                onClicked:hub.closeSearch()
            }
            Rectangle {
                id:searchKey;visible:searchBox.width>=230;width:visible?42:0;height:20;radius:4
                anchors.right:parent.right;anchors.rightMargin:7;anchors.verticalCenter:parent.verticalCenter
                color:"#212128";border.color:"#36363F"
                Text{anchors.centerIn:parent;text:"Ctrl F";color:"#A1A1AA";font.pixelSize:10}
            }
        }
    }
    property bool searchOpen: false

    // Observe the ancestor's pointer events, rather than putting a separate
    // glass pane above the controls. DragThreshold uses a passive grab.
    TapHandler {
        id: searchOutsideTap
        enabled: hub.searchOpen && hub.visible
        target: null
        acceptedButtons: Qt.LeftButton | Qt.RightButton | Qt.MiddleButton
        gesturePolicy: TapHandler.DragThreshold
        property bool focusedAtPress: false
        property int sessionAtPress: -1
        onPressedChanged: if (pressed) {
            focusedAtPress = hub.searchHasFocus
            sessionAtPress = hub.searchSession
        }
        onTapped: (p, button) => {
            if (!focusedAtPress) return
            var point = Qt.point(p.position.x, p.position.y)
            var session = sessionAtPress
            Qt.callLater(() => { if (hub.searchSession === session) hub.blurSearchAt(point) })
        }
    }

    component HeaderNavButton: Button {
        id:hb
        property string glyph:""
        property string label:""
        property bool showLabel:false
        property int turn:0
        width:showLabel?66:34;height:36;padding:0;activeFocusOnTab:enabled
        Accessible.name:label
        background:Rectangle{radius:7;color:hb.hovered&&hb.enabled?"#24252C":"transparent";border.color:hb.activeFocus?hub.accent:"transparent"}
        contentItem:Item{
            Row{
                anchors.centerIn:parent;spacing:5
                Image{source:"icons/"+hb.glyph+".svg";width:18;height:18;rotation:hb.turn;opacity:hb.enabled?1:.30;sourceSize:Qt.size(22,22);anchors.verticalCenter:parent.verticalCenter}
                Text{visible:hb.showLabel;text:hb.label;font.pixelSize:12;color:hub.text1;opacity:hb.enabled?1:.35;anchors.verticalCenter:parent.verticalCenter}
            }
        }
        ToolTip.visible:hovered;ToolTip.text:label;ToolTip.delay:550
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

    // Subtitle lookups are limited to cards in the actual viewport (artwork can
    // preload a screen ahead, but subtitle providers need not).
    property int arPulse: 0
    Timer { interval: 60000; repeat: true; running: hub.visible; onTriggered: hub.arPulse++ }
    // Refill visible targets as the bounded provider queue completes; requests
    // are deduplicated by the controller, including checking and fresh results.
    Connections {
        target: typeof arStatus === "undefined" ? null : arStatus
        ignoreUnknownSignals: true
        function onChanged() { if (hub.visible) hub.arPulse++ }
        function onActionMessage(message) { if (hub.visible && message) hub.toast(String(message)) }
    }

    // Only created My List badge items register here. The top-level middle-button
    // shortcut uses the actual (scaled, clipped) icon hit region to let that
    // one click reach the badge, without changing other mouse shortcuts.
    property var arBadgeItems: []
    function registerArBadge(item) {
        if (item && arBadgeItems.indexOf(item) < 0) arBadgeItems.push(item)
    }
    function unregisterArBadge(item) {
        var i = arBadgeItems.indexOf(item)
        if (i >= 0) arBadgeItems.splice(i, 1)
    }
    function arBadgeAt(point) {
        if (!hub.visible || !point || point.x < 0 || point.y < 0 || point.x >= hub.width || point.y >= hub.height) return false
        for (var i = arBadgeItems.length - 1; i >= 0; i--) {
            var b = arBadgeItems[i]
            if (!b || !b.visible || !b.enabled) continue
            var p = b.mapFromItem(hub, point.x, point.y)
            if (p.x < 0 || p.y < 0 || p.x >= b.width || p.y >= b.height) continue
            var clipped = false, owner = b.parent
            while (owner && owner !== hub) {
                if (!owner.visible) { clipped = true; break }
                if (owner.clip) {
                    var q = owner.mapFromItem(hub, point.x, point.y)
                    if (q.x < 0 || q.y < 0 || q.x >= owner.width || q.y >= owner.height) { clipped = true; break }
                }
                owner = owner.parent
            }
            if (!clipped && owner === hub) return true
        }
        return false
    }

    function arOnScreen(item, showPage) {
        if((showPage && pendingDetailReveal)||(!showPage && pendingHomeMotion))return false
        if (!hub.visible || hub.page !== (showPage ? "show" : "home") || !item || !item.visible) return false
        var f = showPage ? showFlick : homeFlick
        var y = showPage ? hub.sViewY : hub.viewY
        // Follow layout changes as well as the throttled scroll position.
        var layoutHeight = f.contentHeight, ix = item.x, iy = item.y
        var p = item.mapToItem(f.contentItem, 0, 0)
        return p.y + item.height > y && p.y < y + f.height &&
               p.x + item.width > 0 && p.x < f.width
    }
    function cancelWatchedAr(path, query) {
        if (typeof arStatus === "undefined" || typeof arStatus.cancelTarget !== "function") return
        if (path !== "" || (query && query.kind === "episode" && (query.title || "") !== "" && (query.episode || 0) > 0))
            arStatus.cancelTarget(path, query || ({}))
    }
    function arPointerOver(mouse, badge) {
        if (!mouse.containsMouse || !badge.visible) return false
        var x = badge.x + badge.parent.x, y = badge.y + badge.parent.y
        var p = badge.mapFromItem(mouse, mouse.mouseX, mouse.mouseY)
        return p.x >= 0 && p.y >= 0 && p.x < badge.width && p.y < badge.height
    }

    // Exact-episode SubSource badge: left refreshes this target; middle opens its verified title page.
    component ArBadge: Item {
        id: ab
        objectName: "libraryArBadge"
        property string path: ""
        property var query: ({})
        property string target: ""
        readonly property bool hasTarget: path !== "" || (query && query.kind === "episode" &&
                                                        (query.title || "") !== "" && (query.episode || 0) > 0)
        property bool requestInView: false
        property bool hoveredByCard: false
        readonly property var statusInfo: {
            if (typeof arStatus === "undefined") return ({})
            arStatus.rev
            return ab.hasTarget ? (arStatus.badgeTarget(ab.path, ab.query) || ({})) : ({})
        }
        readonly property string badgeState: statusInfo.state || "unknown"
        readonly property double checked: statusInfo.checked || 0
        readonly property bool refreshing: statusInfo.refreshing === true || badgeState === "checking"
        readonly property string refreshHint: String(statusInfo.refreshHint || "")
        readonly property bool canOpenTitle: statusInfo.canOpenTitle === true
        readonly property string targetIdentity: JSON.stringify([path, query || ({})])
        // Use the actual SubSource artwork in its native colors; only the state
        // treatment changes. Neutral/unverified must not imply a confirmed miss.
        readonly property url iconSource: Qt.resolvedUrl("icons/subsource_logo.png")
        readonly property string iconTreatment: badgeState === "available" ? "original" :
                                                 badgeState === "missing" ? "dimmed" :
                                                 badgeState === "error" ? "red" : "neutral"
        readonly property real iconOpacity: iconTreatment === "neutral" ? 0.22 : (iconTreatment === "dimmed" ? 0.48 : 1)
        readonly property color statusColor: badgeState === "available" ? "#7FE3B2" :
                                              badgeState === "missing" ? "#C8C8D0" :
                                              badgeState === "error" ? "#FF7474" : "#81818A"
        readonly property string statusLabel: badgeState === "available" ? "Available" :
                                               badgeState === "missing" ? "Not found" :
                                               badgeState === "error" ? "Check failed" :
                                               badgeState === "checking" ? "Checking" : "Unknown"
        function episodeCode(season, episode) {
            var s = Number(season), e = Number(episode)
            if (!isFinite(s) || !isFinite(e) || s < 0 || e < 1 || Math.floor(s) !== s || Math.floor(e) !== e) return ""
            return "S" + (s < 10 ? "0" : "") + s + "E" + (e < 10 ? "0" : "") + e
        }
        readonly property string episodeId: {
            var code = String(target || "").match(/\bS(\d+)\s*E(\d+)\b/i)
            if (code) {
                var exact = episodeCode(code[1], code[2])
                if (exact) return exact
            }
            if (query && query.kind === "episode") {
                var fromQuery = episodeCode(query.season, query.episode)
                if (fromQuery) return fromQuery
            }
            return "Episode not known"
        }
        readonly property string tip: {
            var lines = String(statusInfo.tip || "").split("\n")
            if (lines.length !== 3 || !lines[0].startsWith("SubSource: ") ||
                    !lines[1].startsWith("Embedded: ") || !lines[2].startsWith("Last checked: "))
                lines = ["SubSource: Not checked", "Embedded: Not checked", "Last checked: Never"]
            return episodeId + "\n" + lines.join("\n")
        }
        readonly property string actionHint: !hasTarget ? "No exact episode selected." :
            "Left click: Refresh" + (refreshing ? " (checking now)" : "") +
            "\n" + (statusInfo.canOpenTitle === false ? "Middle click: SubSource title page unavailable" : "Middle click: Open verified SubSource title page") +
            (refreshHint !== "" ? "\n" + refreshHint : "")
        readonly property bool pointerHovered: badgeHover.hovered || badgeActions.containsMouse
        readonly property bool isHovered: pointerHovered || hoveredByCard
        width: 26; height: 26  // transparent mouse/keyboard hit area, no background or border
        activeFocusOnTab: requestInView && visible
        Accessible.role: Accessible.Button
        Accessible.name: "Arabic subtitles: " + statusLabel
        Accessible.description: tip + "\n" + actionHint
        Accessible.onPressAction: ab.refreshTarget()
        ToolTip.visible: requestInView && visible && (isHovered || activeFocus)
        ToolTip.delay: 500
        ToolTip.text: tip + "\n\n" + actionHint
        HoverHandler { id: badgeHover }
        function refreshTarget() {
            if (!visible || !hasTarget) { hub.toast("No exact episode selected."); return }
            if (typeof arStatus === "undefined" || typeof arStatus.manualRefreshTarget !== "function") {
                hub.toast("Subtitle refresh is unavailable."); return
            }
            if (arStatus.manualRefreshTarget(path, query)) {
                hub.toast("Subtitle refresh queued: " + episodeId)
            } else {
                var status = arStatus.badgeTarget(path, query) || ({})
                hub.toast(String(status.refreshHint || (ab.refreshing ? "Subtitle check already running." : "Subtitle refresh is unavailable right now.")))
            }
        }
        function openTitlePage() {
            if (!visible || !hasTarget) { hub.toast("No exact episode selected."); return }
            if (typeof arStatus === "undefined" || typeof arStatus.openTitleTarget !== "function" ||
                    !arStatus.openTitleTarget(path, query))
                hub.toast("No verified SubSource title page for this episode yet.")
        }
        Keys.onPressed: (e) => {
            if (e.key !== Qt.Key_Return && e.key !== Qt.Key_Enter && e.key !== Qt.Key_Space) return
            if (e.modifiers !== Qt.NoModifier && e.modifiers !== Qt.ShiftModifier) return
            e.accepted = true
            if (e.isAutoRepeat) return
            if (e.modifiers === Qt.ShiftModifier) ab.openTitlePage()
            else ab.refreshTarget()
        }
        function check() {
            if (requestInView && visible && hasTarget && typeof arStatus !== "undefined") arStatus.requestTarget(path, query)
        }
        function queueCheck() {
            if (requestInView && visible && hasTarget) Qt.callLater(check)
        }
        Component.onCompleted: { hub.registerArBadge(ab); queueCheck() }
        Component.onDestruction: if (hub) hub.unregisterArBadge(ab)
        onPathChanged: queueCheck()
        onQueryChanged: queueCheck()
        onHasTargetChanged: queueCheck()
        onRequestInViewChanged: queueCheck()
        onVisibleChanged: queueCheck()
        Connections { target: hub; function onArPulseChanged() { ab.queueCheck() } }
        Image {
            objectName: "librarySubSourceIcon"
            anchors.centerIn: parent; width: 20; height: 20
            source: ab.iconSource; fillMode: Image.PreserveAspectFit; smooth: true; mipmap: true
            opacity: ab.iconOpacity
            // Dimming leaves the original pixels and hue intact. Only real errors tint the logo.
            layer.enabled: ab.iconTreatment === "red"
            layer.effect: MultiEffect {
                autoPaddingEnabled: false
                saturation: -1
                colorization: ab.iconTreatment === "red" ? 1 : 0
                colorizationColor: "#FF7474"
            }
        }
        MouseArea {
            id: badgeActions
            objectName: "librarySubSourceActionArea"
            anchors.fill: parent
            hoverEnabled: true
            acceptedButtons: Qt.LeftButton | Qt.MiddleButton
            cursorShape: ab.hasTarget ? Qt.PointingHandCursor : Qt.ArrowCursor
            property string pressedIdentity: ""
            property int pressedButton: Qt.NoButton
            property real pressX: 0
            property real pressY: 0
            property bool moved: false
            onPressed: (m) => {
                pressedIdentity = ab.targetIdentity
                pressedButton = m.button
                pressX = m.x; pressY = m.y
                moved = (m.buttons & (Qt.LeftButton | Qt.MiddleButton)) === (Qt.LeftButton | Qt.MiddleButton)
                m.accepted = true
            }
            onPositionChanged: (m) => {
                if (pressed && Math.abs(m.x - pressX) + Math.abs(m.y - pressY) >= 6) moved = true
            }
            onCanceled: { pressedIdentity = ""; pressedButton = Qt.NoButton; moved = true }
            onClicked: (m) => {
                m.accepted = true
                if (moved || m.button !== pressedButton || pressedIdentity !== ab.targetIdentity) return
                hub.releaseSearchFocus() // the badge owns this completed click, so explicitly release typing focus
                if (m.button === Qt.LeftButton) ab.refreshTarget()
                else if (m.button === Qt.MiddleButton) ab.openTitlePage()
            }
        }
    }

    // poster art: the folder's own poster, or a frame from the video, or a coloured placeholder
    component Art: Rectangle {
        id: ar
        property var card: ({})
        property bool live: hub.visible          // false: let go of the picture (off screen, or a video is playing)
        property bool reserveArBadge: false
        property bool titleOnArt: !(ar.card.art || "").includes("/posters/")      // official posters carry their own title
        radius: 10; clip: true
        gradient: Gradient { GradientStop { position: 0; color: ar.card.bg || "#222" } GradientStop { position: 1; color: Qt.darker(ar.card.bg || "#222", 1.8) } }
        Rectangle { visible: !ar.card.art; width: ar.width * 0.42; height: width; radius: width / 2; color: ar.card.fg || "#888"; opacity: 0.85; x: ar.width * 0.29; y: ar.height * 0.2 }
        Image { anchors.fill: parent; source: ar.live ? (ar.card.art || "") : ""; visible: source != ""; fillMode: Image.PreserveAspectCrop; asynchronous: true; sourceSize.height: Math.ceil(ar.height * Screen.devicePixelRatio * hub.zk) }
        Rectangle { visible: ar.titleOnArt; anchors { left: parent.left; right: parent.right; bottom: parent.bottom } height: parent.height * 0.5
            gradient: Gradient { GradientStop { position: 0; color: "#00000000" } GradientStop { position: 1; color: "#E6000000" } } }
        Text {
            visible: ar.titleOnArt
            anchors { left: parent.left; right: parent.right; bottom: parent.bottom; margins: 14; bottomMargin: ar.reserveArBadge ? 38 : 12 }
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
        objectName: "libraryPosterCard"
        property var card
        signal open()
        property string retainedArt:""
        readonly property bool currentlyLive:{hub.viewY;hub.viewH;homeCol.height;return hub.inView(po)}
        readonly property bool retainCandidate:{hub.viewY;hub.viewH;return currentlyLive&&hub.homeArtOnScreen(po)}
        function rememberArt(){if(hub.page==="home")retainedArt=retainCandidate?hub.cardArt(card):""}
        onRetainCandidateChanged:rememberArt()
        onCardChanged:rememberArt()
        Component.onCompleted:rememberArt()
        readonly property bool live:currentlyLive||(hub.visible&&hub.classicActive&&hub.page==="show"&&retainedArt!==""&&retainedArt===hub.cardArt(card))
        width: 180; height: art.height + 10 + meta.implicitHeight
        Art {
            id: art
            objectName: "libraryPosterArt"
            card: po.card
            live: po.live
            width: 180; height: 270
            y: pm.containsMouse ? -4 : 0
            Behavior on y { enabled: hub.motionMode === "full"; NumberAnimation { duration: 200; easing.type: Easing.OutCubic } }
            Rectangle {
                visible: po.card.isNew === true
                x: 10; y: 10; height: 20; radius: 5; color: hub.accent; width: newT.implicitWidth + 14
                Text { id: newT; anchors.centerIn: parent; text: "NEW EPISODE"; color: "#1A1206"; font.pixelSize: 10; font.weight: Font.Bold; font.letterSpacing: 0.4 }
            }
            Rectangle {
                readonly property string txt: { showInfo.rev; return po.card.badge || (po.card.kind === "show" ? hub.localCatalogBadge(po.card) : "") }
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
        MouseArea { id: pm; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: { hub.prepareDetail(po.card,art); po.open() } }
    }

    // Simkl-style poster card: count of episodes left, a tag (premiere, ended…), caption under it
    component SkCard: Item {
        id: kc
        objectName: searchResult ? "libraryGlobalSearchCard" : droppedCard ? "libraryDroppedCard" : holdCard ? "libraryOnHoldCard" : "libraryShelfCard"
        property bool searchResult: false
        property bool holdCard: false
        property bool droppedCard: false
        property var card: ({})
        property bool local: false
        property bool showAr: false
        function watchedTargetNow() {
            if (!showAr) return false
            if (typeof arStatus !== "undefined" && typeof arStatus.isWatchedTarget === "function")
                return arStatus.isWatchedTarget(kc.card.arPath || "", kc.card.arQuery || ({}))
            return kc.card.arWatched === true
        }
        readonly property bool arWatched: {
            if (typeof arStatus !== "undefined") arStatus.rev
            return watchedTargetNow()
        }
        readonly property bool arEligible: showAr && !arWatched
        readonly property bool arCancelEligible: arWatched && hub.page === "home"
        function cancelWatchedLookup() {
            if (hub.page === "home" && watchedTargetNow()) hub.cancelWatchedAr(kc.card.arPath || "", kc.card.arQuery || ({}))
        }
        onArCancelEligibleChanged: cancelWatchedLookup()
        onCardChanged: {cancelWatchedLookup();rememberArt()}
        Component.onCompleted: {cancelWatchedLookup();rememberArt()}
        property real shelfScroll: 0
        property string retainedArt:""
        readonly property bool currentlyLive:{hub.viewY;hub.viewH;homeCol.height;return hub.inView(kc)}
        readonly property bool retainCandidate:{hub.viewY;hub.viewH;shelfScroll;return currentlyLive&&hub.homeArtOnScreen(kc)}
        function rememberArt(){if(hub.page==="home")retainedArt=retainCandidate?(local?hub.cardArt(card):String(card.poster||"")):""}
        onRetainCandidateChanged:rememberArt()
        readonly property bool live:currentlyLive||(hub.visible&&hub.classicActive&&hub.page==="show"&&retainedArt!==""&&retainedArt===(local?hub.cardArt(card):String(card.poster||"")))
        width: 140; height: searchResult ? 270 : 238
        readonly property real searchImdbRating: Number(card.imdbRating || 0)
        readonly property real searchSimklRating: Number(card.simklRating || 0)
        readonly property bool hasImdbScore: searchResult && isFinite(searchImdbRating) && searchImdbRating > 0 && searchImdbRating <= 10
        readonly property bool hasSimklScore: searchResult && isFinite(searchSimklRating) && searchSimklRating > 0 && searchSimklRating <= 10
        readonly property string searchMeta: (card.year ? String(card.year) + " · " : "") +
                                                (card.kind === "movies" ? "Movie" : (card.kind === "anime" ? "Anime" : "TV show"))
        activeFocusOnTab: searchResult || holdCard || droppedCard
        Accessible.role: searchResult || holdCard || droppedCard ? Accessible.Button : Accessible.NoRole
        Accessible.name: searchResult || holdCard || droppedCard ? ((card.title || "") + ", " + searchMeta + (droppedCard ? ", dropped" : holdCard ? (card.localOnly === true ? ", on hold in GoodMPV only" : ", on hold") : "")) : ""
        function activateCard() {
            hub.prepareDetail(kc.card,kart)
            if(kc.searchResult)hub.openCatalogResult(kc.card)
            else if(kc.droppedCard)hub.openDropped(kc.card)
            else if(kc.holdCard)hub.openHold(kc.card)
            else if(kc.local)hub.openShow(kc.card.id,false)
            else hub.openSimkl(kc.card,kc.showAr)
        }
        Accessible.onPressAction: if(searchResult||holdCard||droppedCard)activateCard()
        Keys.onPressed: (e) => {
            if ((kc.searchResult || kc.holdCard || kc.droppedCard) && (e.key === Qt.Key_Return || e.key === Qt.Key_Enter || e.key === Qt.Key_Space)) { e.accepted=true; activateCard() }
        }
        Rectangle {
            id: kart
            objectName: "libraryShelfArt"
            width: 140; height: 210; radius: 8; clip: true; color: "#1C1C22"
            border.color: (kc.searchResult || kc.holdCard || kc.droppedCard) && kc.activeFocus ? hub.accent : "transparent"
            // Keep this card's badge over the whole-card MouseArea. The rest of
            // the artwork remains transparent to pointer presses.
            z: kc.arEligible ? 1 : 0
            y: kcM.containsMouse || (shelfBadgeSlot.item && shelfBadgeSlot.item.pointerHovered) ? -3 : 0
            Behavior on y { enabled: hub.motionMode === "full"; NumberAnimation { duration: 160; easing.type: Easing.OutCubic } }
            Text { visible: !kc.local && kimg.status !== Image.Ready; anchors.fill: parent; anchors.margins: 12; text: kc.card.title || ""
                color: "#C8C8D0"; font.pixelSize: 15; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; maximumLineCount: 4; elide: Text.ElideRight }
            Image { id: kimg; anchors.fill: parent; visible: !kc.local; source: kc.local || !kc.live ? "" : (kc.card.poster || ""); fillMode: Image.PreserveAspectCrop
                asynchronous: true; sourceSize.width: Math.ceil(140 * Screen.devicePixelRatio * hub.zk) }
            Art { anchors.fill: parent; visible: kc.local; card: kc.local ? kc.card : ({}); radius: 8; live: kc.live; reserveArBadge: kc.arEligible }
            Rectangle {
                readonly property string txt: { showInfo.rev; return !kc.local ? "" : (kc.card.isNew ? "NEW EPISODE" : (kc.card.badge || (kc.card.kind === "show" ? hub.localCatalogBadge(kc.card) : ""))) }
                readonly property bool hot: txt === "OUT NOW" || txt === "NEW EPISODE"
                visible: txt !== ""
                x: 7; y: 7; height: 20; radius: 5; color: hot ? hub.accent : "#B3000000"; width: lbT.implicitWidth + 12
                Text { id: lbT; anchors.centerIn: parent; text: parent.txt; color: parent.hot ? "#1A1206" : "#F2F2F4"; font.pixelSize: 10; font.weight: Font.Bold; font.letterSpacing: 0.4 }
            }
            Rectangle {
                objectName: "libraryShelfEpisodeCount"
                visible: !kc.droppedCard && (kc.card.cnt || 0) > 0 && !(kc.holdCard && kc.card.localOnly === true)
                anchors { right: parent.right; bottom: parent.bottom; margins: 7 }
                height: 22; radius: 11; width: Math.max(22, cntT.implicitWidth + 12); color: "#E5484D"
                Text { id: cntT; anchors.centerIn: parent; text: kc.card.cnt || ""; color: "#FFFFFF"; font.pixelSize: 11; font.weight: Font.Black }
            }
            Rectangle {
                objectName: "libraryShelfTag"
                visible: (kc.card.tag || "") !== ""
                anchors { horizontalCenter: parent.horizontalCenter; bottom: parent.bottom; bottomMargin: kc.arEligible ? 35 : 8 }
                height: 20; radius: 5; width: Math.min(parent.width - 12, tgT.implicitWidth + 16); color: kc.card.tagBg || "#BF000000"
                Text { id: tgT; anchors.centerIn: parent; text: kc.card.tag || ""; color: kc.card.tagFg || "#E8E8EC"; font.pixelSize: 10; font.weight: Font.Bold; font.letterSpacing: 0.3 }
            }
            Loader {
                id: shelfBadgeSlot
                objectName: "libraryMyListBadgeSlot"
                active: kc.arEligible
                anchors { left: parent.left; bottom: parent.bottom; margins: 7 }
                sourceComponent: ArBadge {
                    id: shelfBadge
                    // Backend identifies the exact NEXT episode shown under this card.
                    // Never substitute a generic local show poster's resume path.
                    path: kc.card.arPath || ""
                    query: kc.card.arQuery || ({})
                    target: kc.card.arTarget || (kc.card.cap || "")
                    requestInView: { kc.shelfScroll; return kc.arEligible && hub.arOnScreen(kart, false) }
                    hoveredByCard: hub.arPointerOver(kcM, shelfBadge)
                }
            }
        }
        Text { y: 218; width: 140; horizontalAlignment: kc.local || kc.searchResult ? Text.AlignLeft : Text.AlignHCenter; elide: Text.ElideRight
            text: kc.local || kc.searchResult ? (kc.card.title || "") : (kc.card.cap || "")
            color: kc.card.hot ? hub.accent : (kc.local || kc.searchResult ? "#E8E8EC" : hub.text2); font.pixelSize: kc.searchResult ? 13 : 12; font.weight: kc.card.hot ? Font.Bold : Font.DemiBold
            font.features: { "tnum": 1 } }
        Text { visible: kc.searchResult; y: 236; width: 140; elide: Text.ElideRight
            text: kc.searchMeta; color: hub.text2; font.pixelSize: 12 }
        Row {
            visible: kc.hasImdbScore || kc.hasSimklScore
            y: 252; spacing: 10
            Row {
                visible: kc.hasImdbScore; spacing: 4
                Image { source: visible ? "icons/imdb_logo.png" : ""; width: 14; height: 14; smooth: true; fillMode: Image.PreserveAspectFit
                    sourceSize: Qt.size(Math.ceil(14 * Screen.devicePixelRatio * hub.zk), Math.ceil(14 * Screen.devicePixelRatio * hub.zk)) }
                Text { text: kc.hasImdbScore ? kc.searchImdbRating.toFixed(1) : ""; color: hub.text1; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter }
            }
            Row {
                visible: kc.hasSimklScore; spacing: 4
                Image { source: visible ? "icons/simkl_logo.png" : ""; width: 14; height: 14; smooth: true; fillMode: Image.PreserveAspectFit
                    sourceSize: Qt.size(Math.ceil(14 * Screen.devicePixelRatio * hub.zk), Math.ceil(14 * Screen.devicePixelRatio * hub.zk)) }
                Text { text: kc.hasSimklScore ? kc.searchSimklRating.toFixed(1) : ""; color: hub.text1; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter }
            }
        }
        MouseArea { id: kcM; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
            ToolTip.visible: containsMouse && !kc.local && !(shelfBadgeSlot.item && shelfBadgeSlot.item.isHovered); ToolTip.delay: 600
            ToolTip.text: (kc.card.title || "") + (kc.card.code ? " · " + kc.card.code : "") + (kc.holdCard && kc.card.localOnly === true ? " · On hold in GoodMPV" : "")
            onClicked: kc.activateCard() }
    }

    // where the home page is scrolled to, updated a few times a second (posters far off screen let go of their pictures)
    property real viewY: 0
    property real viewH: 0
    Timer { id: viewTick; interval: 120; onTriggered: { hub.viewY = homeFlick.contentY; hub.viewH = homeFlick.height } }
    Connections { target: homeFlick
        function onContentYChanged() {
            if(hub.page==="home" && navigationMotion.active)navigationMotion.cancel()
            if (!viewTick.running) viewTick.start()
        }
        function onHeightChanged() { viewTick.restart() } }
    // the same for the show page's episode list
    property real sViewY: 0
    property real sViewH: 0
    Timer { id: sViewTick; interval: 120; onTriggered: { hub.sViewY = showFlick.contentY; hub.sViewH = showFlick.height } }
    Connections { target: showFlick
        function onContentYChanged() {
            if(hub.page==="show" && navigationMotion.active)navigationMotion.cancel()
            if (!sViewTick.running) sViewTick.start()
        }
        function onHeightChanged() { sViewTick.restart() }
        function onVisibleChanged() { sViewTick.restart() } }
    function inShowView(item) {
        if (!hub.visible || hub.page !== "show" || !item) return false
        var y = item.mapToItem(showFlick.contentItem, 0, 0).y
        var h = Math.max(sViewH, showFlick.height)
        return y + item.height > sViewY - h && y < sViewY + 2 * h
    }
    function inView(item) {
        if (!hub.visible || (hub.page!=="home"&&!hub.pendingDetailReveal) || !item || !item.visible) return false
        var y = item.mapToItem(homeFlick.contentItem, 0, 0).y
        var h = Math.max(viewH, homeFlick.height)
        return y + item.height > viewY - h && y < viewY + 2 * h      // the screen, plus one screen above and below
    }

    // true when an item's bottom is within a screen of the visible part of the home page
    function homeArtOnScreen(item) {
        if(!item||!item.visible)return false
        var r=item.mapToItem(homeFlick,0,0,item.width,item.height)
        return r.x+r.width>0&&r.x<homeFlick.width&&r.y+r.height>0&&r.y<homeFlick.height
    }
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
        property bool showAr: false
        property bool holdCard: false
        property bool droppedCard: false
        // Read/write only during exact scoped navigation preflight.
        property alias motionShelfView: lv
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
            delegate: Item { width: 140; height: 242; SkCard { y: 4; card: modelData; local: sh.local; showAr: sh.showAr; holdCard: sh.holdCard; droppedCard: sh.droppedCard; shelfScroll: lv.contentX } }
            Behavior on contentX { enabled: hub.motionMode === "full" && !hub.pendingHomeMotion && !lv.dragging && !lv.flicking; NumberAnimation { duration: 280; easing.type: Easing.OutCubic } }
        }
        Flow {
            id: flowBox
            visible: sh.expanded; width: parent.width; spacing: 14
            // big libraries: build the cards a screenful at a time as you scroll, not all 400 at once
            property int shown: 42
            Repeater { model: sh.expanded ? sh.cards.slice(0, flowBox.shown) : []; SkCard { card: modelData; local: sh.local; showAr: sh.showAr; holdCard: sh.holdCard; droppedCard: sh.droppedCard } }
            function more() { if (sh.expanded && shown < sh.cards.length && hub.nearEnd(flowBox)) { shown += 42; Qt.callLater(more) } }
            Connections { target: homeFlick; function onContentYChanged() { flowBox.more() } }
            onHeightChanged: Qt.callLater(more)
        }
        Repeater {
            model: [-1, 1]
            Item {
                objectName: "libraryMotionShelfArrow"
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

    component SecTitle: Text { objectName: "libraryMotionHeadingText"; color: hub.text1; font.pixelSize: 19; font.weight: Font.Bold; anchors.verticalCenter: parent ? parent.verticalCenter : undefined }

    component Divider: Item { width: parent ? parent.width : 0; height: 61
        Rectangle { y: 30; width: parent.width; height: 1; color: "#1E1E24" } }

    // ------------------------------------------------------------------ alternative native Library layouts
    Loader {
        id: alternateLoader
        transform: Translate { x: (navigationMotion.pageItem === alternateLoader.item) ? navigationMotion.offsetX : 0; y: (navigationMotion.pageItem === alternateLoader.item) ? navigationMotion.offsetY : 0 }
        objectName: "libraryAlternateLayoutLoader"
        opacity: hub.pendingHomeMotion!==null && hub.motionMode==="full" ? 0 : (hub.layoutRevealPending && !hub.motionCovered && hub.motionMode==="full" ? .12 : 1)
        active: hub.visible && (hub.page==="home"||hub.pendingDetailReveal!==null) && hub.alternateHome
        enabled: hub.page==="home" && !hub.pendingHomeMotion
        visible: active
        x: 0; y: top.height
        width: hub.width / hub.zoom; height: Math.max(0,(hub.height-top.height)/hub.zoom)
        scale: hub.zoom; transformOrigin: Item.TopLeft
        source: hub.layoutFiles[hub.libraryLayout] || ""
        onLoaded: {
            item.shelves=Qt.binding(function(){return hub.layoutShelves})
            item.route=Qt.binding(function(){return hub.layoutRoute})
            item.filter=Qt.binding(function(){return hub.layoutFilter})
            item.accent=Qt.binding(function(){return hub.accent})
            item.motion=Qt.binding(function(){return hub.motionMode})
            item.sidebarCollapsed=Qt.binding(function(){return settings.values.librarySidebarCollapsed===true})
            item.arBadgeFactory=Qt.binding(function(){return hub.page==="home"&&!hub.pendingHomeMotion?alternateArBadge:null})
            restoreAltScroll()
            if(hub.pendingHomeMotion&&!homeMotionPrep.running)homeMotionPrep.restart()
            Qt.callLater(revealChangedLayout)
        }
    }
    Connections {
        target: alternateLoader.item
        ignoreUnknownSignals: true
        function onContentYChanged() {
            if(alternateLoader.active) {
                if(!hub.restoringLayoutScroll && navigationMotion.active)navigationMotion.cancel()
                hub.saveAltScroll()
            }
        }
        function onRouteRequested(route) { hub.changeLayoutRoute(route,true) }
        function onFilterRequested(filter) { hub.changeLayoutFilter(filter) }
        function onOpenRequested(card,origin) { hub.openLayoutCard(card,origin) }
        function onPlayRequested(card,origin) { hub.playLayoutCard(card,origin) }
        function onCollapseRequested() { settings.setKeep("librarySidebarCollapsed",!(settings.values.librarySidebarCollapsed===true)) }
    }

    // ------------------------------------------------------------------ home
    Flickable {
        id: homeFlick
        transform: Translate { x: (navigationMotion.pageItem === homeFlick) ? navigationMotion.offsetX : 0; y: (navigationMotion.pageItem === homeFlick) ? navigationMotion.offsetY : 0 }
        objectName: "libraryHomePage"
        opacity: hub.pendingHomeMotion!==null && hub.motionMode==="full" ? 0 : (hub.layoutRevealPending && !hub.motionCovered && hub.motionMode==="full" ? .12 : 1)
        visible: (hub.page==="home"||hub.pendingDetailReveal!==null) && hub.classicActive
        enabled: hub.page==="home" && !hub.pendingHomeMotion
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

            Column {
                objectName: "librarySearchControls"
                visible: hub.searchOpen
                width: parent.width; spacing: 12; bottomPadding: 20
                Flow {
                    width: parent.width; spacing: 8
                    SecTitle { anchors.verticalCenter: undefined; text: "Search"; rightPadding: 6 }
                    Repeater {
                        model: [{ k: "all", t: "All" }, { k: "library", t: "Library" }]
                        Pill {
                            objectName: "librarySearchScope-" + modelData.k
                            anchors.verticalCenter: undefined; label: modelData.t; on: hub.searchScope === modelData.k
                            onClicked: { hub.searchScope = modelData.k; homeFlick.contentY = 0; hub.releaseSearchFocus() }
                        }
                    }
                    Pill {
                        objectName: "librarySearchClear"
                        anchors.verticalCenter: undefined; label: "Clear"; visible: hub.query !== ""
                        onClicked: { searchField.text = ""; hub.releaseSearchFocus() }
                    }
                }
                Flow {
                    objectName: "librarySearchTypeFilters"
                    width: parent.width; spacing: 6
                    Text { text: "Type"; color: hub.text2; font.pixelSize: 13; topPadding: 6; rightPadding: 6 }
                    Repeater {
                        model: [{ k: "all", t: "Any type" }, { k: "tv", t: "TV Shows" },
                                { k: "movies", t: "Movies" }, { k: "anime", t: "Anime" }]
                        Pill {
                            objectName: "librarySearchType-" + modelData.k
                            anchors.verticalCenter: undefined; label: modelData.t; on: hub.searchKind === modelData.k
                            onClicked: { hub.searchKind = modelData.k; hub.releaseSearchFocus() }
                        }
                    }
                }
            }
            // the first scan of a folder: nothing to show yet
            Item {
                visible: library.scanning && library.sections.length === 0 && hub.query === ""
                width: parent.width; height: visible ? 190 : 0
                ScanBar { accent: hub.accent; width: Math.min(560, parent.width); anchors.centerIn: parent }
            }
            // empty / no folder
            Column {
                visible: !library.scanning && library.sections.length === 0 && hub.query === "" && hub.renameCandidates.length === 0 && hub.unresolvedCount === 0
                width: parent.width; spacing: 12; topPadding: 80
                Text { anchors.horizontalCenter: parent.horizontalCenter; text: settings.values.libPath ? "Nothing found in your library folder" : "Choose your library folder"
                    color: hub.text1; font.pixelSize: 20; font.weight: Font.DemiBold }
                Text { anchors.horizontalCenter: parent.horizontalCenter; width: Math.min(460, parent.width); horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap
                    text: "GoodMPV looks in one folder for your movies, TV shows and anime, including all the folders inside it."; color: hub.text2; font.pixelSize: 13 }
                Button {
                    id: pickBtn; anchors.horizontalCenter: parent.horizontalCenter; text: "Choose folder…"
                    onClicked: libDlg.open()
                    contentItem: Text { text: pickBtn.text; color: "#141418"; font.pixelSize: 14; font.weight: Font.DemiBold; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                    background: Rectangle { implicitWidth: 160; implicitHeight: 38; radius: 9; color: hub.accent }
                }
            }

            Rectangle {
                id: renameBanner
                objectName: "libraryRenameBanner"
                visible: hub.query === "" && !library.scanning && (hub.unresolvedCount > 0 || hub.renameCandidates.length > 0)
                width: parent.width; height: visible ? unresolvedText.implicitHeight + 24 : 0
                radius: 10; color: "#211C16"; border.color: "#584329"
                Column {
                    id: unresolvedText; x: 12; y: 12; width: parent.width - 24; spacing: 4
                    Text { width: parent.width; text: hub.unresolvedCount > 0 ? hub.unresolvedCount + (hub.unresolvedCount === 1 ? " video needs identification" : " videos need identification") : "Numbered videos are available to review"
                        wrapMode: Text.WordWrap; color: "#FFD19A"; font.pixelSize: 14; font.weight: Font.DemiBold }
                    Text { width: parent.width; text: "Review in Settings → Library → Rescan & Rename."; wrapMode: Text.WordWrap; color: hub.text2; font.pixelSize: 12 }
                }
            }
            Item { visible: renameBanner.visible; width: 1; height: visible ? 24 : 0 }

            // continue watching
            Column {
                visible: hub.classicActive && library.continueItem.title !== undefined && hub.query === ""
                width: parent.width; spacing: 14; bottomPadding: 34
                Text { text: "Continue watching"; color: hub.text1; font.pixelSize: hub.skHome ? 19 : 18; font.weight: hub.skHome ? Font.Bold : Font.DemiBold }
                Rectangle {
                    objectName: "libraryContinueCard"
                    readonly property var c: hub.classicActive ? library.continueItem : ({})
                    width: Math.min(460, parent.width); height: 110; radius: 12; color: cwM.containsMouse ? "#1C1C22" : "#17171C"; border.color: "#24242C"
                    Rectangle {
                        id: continueArt
                        objectName: "libraryContinueArt"
                        x: 10; anchors.verticalCenter: parent.verticalCenter; width: Math.min(160, parent.width * 0.35); height: width * 9 / 16; radius: 8; clip: true; color: parent.c.bg || "#222"
                        Image { anchors.fill: parent; fillMode: Image.PreserveAspectCrop; asynchronous: true
                            source: parent.parent.c.still || parent.parent.c.art || ""; sourceSize.width: Math.ceil(320 * hub.zk) }
                    }
                    Column {
                        x: continueArt.x + continueArt.width + 16; anchors.verticalCenter: parent.verticalCenter; spacing: 6; width: parent.width - x - 60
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
                        onClicked: { var c = library.continueItem; hub.playWithOrigin(c.path,library.playlistFor(c.path),continueArt,c.still||c.art) } }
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
                        model: hub.classicActive ? showInfo.upcoming : []
                        Rectangle {
                            width: Math.min(300, parent.width); height: 92; radius: 12; color: comingUpMouse.containsMouse ? "#1C1C22" : "#17171C"; border.color: "#24242C"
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
                            MouseArea { id: comingUpMouse; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    var sid = Number(modelData.sid || 0)
                                    var id = sid ? showInfo.localFor(sid, modelData.title) : showInfo.libraryId(modelData.title)
                                    if (id) hub.openShow(id, false); else showInfo.openUrl(modelData.url)
                                } }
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
                readonly property var lst: hub.classicActive ? showInfo.lists : ({})
                readonly property var recent: lst.recent || []

                Flow {
                    id: recentLayout
                    readonly property bool sideBySide: width >= 660
                    width: parent.width; spacing: 28
                    Column {
                        id: recCol
                        objectName: "libraryRecentlyWatched"
                        visible: skCol.recent.length > 0
                        width: 2 * 140 + 14; spacing: 14
                        Item { width: parent.width; height: 30
                            Row { spacing: 12; height: parent.height; SecTitle { text: "Recently watched" } } }
                        Row { spacing: 14; Repeater { model: skCol.recent; SkCard { card: modelData } } }
                    }
                    Rectangle { visible: recCol.visible && recentLayout.sideBySide; width: 1; height: recCol.height; color: "#1E1E24" }
                    Column {
                        width: parent.width - (recCol.visible && recentLayout.sideBySide ? recCol.width + 1 + 56 : 0); spacing: 14
                        Item { width: parent.width; height: 30
                            Row { spacing: 12; height: parent.height
                                SecTitle { text: "My list" }
                                SeeAll { visible: (skCol.lst.mylist || []).length > 6; open: hub.exp.mylist === true; onClicked: hub.toggleExp("mylist") } } }
                        Shelf { objectName: "libraryMyListShelf"; showAr: true; visible: (skCol.lst.mylist || []).length > 0; cards: skCol.lst.mylist || []; expanded: hub.exp.mylist === true }
                        Text { visible: (skCol.lst.mylist || []).length === 0; height: 60; verticalAlignment: Text.AlignVCenter
                            width: parent.width; wrapMode: Text.WordWrap; text: "You're all caught up. New episodes of the shows you watch show up here."; color: hub.text2; font.pixelSize: 13 }
                    }
                }

                Divider { visible: (skCol.lst.airing || []).length > 0 }
                Column {
                    visible: (skCol.lst.airing || []).length > 0
                    width: parent.width; spacing: 14
                    Flow {
                        width: parent.width; spacing: 12
                        SecTitle { anchors.verticalCenter: undefined; text: "Airing next" }
                        SeeAll { anchors.verticalCenter: undefined; visible: (skCol.lst.airing || []).length > 7; open: hub.exp.airing === true; onClicked: hub.toggleExp("airing") }
                        Text { text: skCol.lst.today || ""; color: "#8A8A94"; font.pixelSize: 13 }
                    }
                    Shelf { objectName: "libraryAiringShelf"; cards: skCol.lst.airing || []; expanded: hub.exp.airing === true }
                }

                Divider { visible: planShelf.any }
                Column {
                    visible: planShelf.any
                    width: parent.width; spacing: 14
                    Flow {
                        objectName: "libraryPlanFilters"
                        width: parent.width; spacing: 6
                        SecTitle { anchors.verticalCenter: undefined; text: "Plan to watch"; rightPadding: 10 }
                        Repeater { model: ["TV", "Anime", "Movies"]
                            Pill { anchors.verticalCenter: undefined; visible: ((skCol.lst.plan || {})[modelData] || []).length > 0; label: modelData; on: planShelf.tab === modelData; onClicked: hub.planTab = modelData } }
                        SeeAll { anchors.verticalCenter: undefined; visible: planShelf.cards.length > 7; open: hub.exp.plan === true; onClicked: hub.toggleExp("plan") }
                        Text { text: "Sort by"; color: "#8A8A94"; font.pixelSize: 13; rightPadding: 4 }
                        Repeater { model: ["Rank", "Rating", "Date added", "Release date"]
                            Pill { anchors.verticalCenter: undefined; label: modelData; on: hub.planSort === modelData; onClicked: hub.planSort = modelData } }
                    }
                    Shelf {
                        id: planShelf
                        objectName: "libraryPlanShelf"
                        readonly property bool any: ["TV", "Anime", "Movies"].some(function (k) { return ((skCol.lst.plan || {})[k] || []).length > 0 })
                        readonly property string tab: ((skCol.lst.plan || {})[hub.planTab] || []).length > 0 ? hub.planTab
                            : (["TV", "Anime", "Movies"].filter(function (k) { return ((skCol.lst.plan || {})[k] || []).length > 0 })[0] || "TV")
                        cards: { if(!hub.classicActive)return []; showInfo.rev; return showInfo.planList(tab, hub.planSort) }
                        expanded: hub.exp.plan === true
                    }
                }
            }

            // Account holds and locally held files share one shelf. Keep it
            // below Plan to watch and available even without a connected account.
            Divider { visible: holdCol.visible }
            Column {
                id: holdCol
                objectName: "libraryOnHoldSection"
                visible: hub.query === "" && rows.length > 0
                width: parent.width; spacing: 14
                readonly property var rows: (hub.classicActive ? ((showInfo.lists || {}).hold || []) : []).filter(function(c) { return c.kind === "tv" || c.kind === "anime" })
                function forTab(tab) {
                    var kind = tab === "TV" ? "tv" : "anime"
                    return rows.filter(function(c) { return c.kind === kind })
                }
                readonly property var tabs: ["TV", "Anime"].filter(function(k) { return holdCol.forTab(k).length > 0 })
                readonly property string tab: tabs.indexOf(hub.holdTab) >= 0 ? hub.holdTab : (tabs[0] || "TV")
                Flow {
                    objectName: "libraryHoldFilters"
                    width: parent.width; spacing: 6
                    SecTitle { anchors.verticalCenter: undefined; text: "On hold"; rightPadding: 10 }
                    Repeater { model: ["TV", "Anime"]
                        Pill { objectName: "libraryHoldTab-" + modelData; anchors.verticalCenter: undefined; visible: holdCol.tabs.indexOf(modelData) >= 0; label: modelData; on: holdCol.tab === modelData; onClicked: hub.holdTab = modelData } }
                    SeeAll { anchors.verticalCenter: undefined; visible: holdShelf.cards.length > 7; open: hub.exp.hold === true; onClicked: hub.toggleExp("hold") }
                }
                Shelf { id: holdShelf; objectName: "libraryOnHoldShelf"; holdCard: true; cards: holdCol.forTab(holdCol.tab); expanded: hub.exp.hold === true }
            }

            Divider { visible: droppedCol.visible }
            Column {
                id: droppedCol
                objectName: "libraryDroppedSection"
                visible: hub.query === "" && rows.length > 0
                width: parent.width; spacing: 14
                readonly property var rows: (hub.classicActive ? ((showInfo.lists || {}).dropped || []) : []).filter(function(c) { return c.kind === "tv" || c.kind === "anime" })
                function forTab(tab) {
                    var kind = tab === "TV" ? "tv" : "anime"
                    return rows.filter(function(c) { return c.kind === kind })
                }
                readonly property var tabs: ["TV", "Anime"].filter(function(k) { return droppedCol.forTab(k).length > 0 })
                readonly property string tab: tabs.indexOf(hub.droppedTab) >= 0 ? hub.droppedTab : (tabs[0] || "TV")
                Flow {
                    objectName: "libraryDroppedFilters"
                    width: parent.width; spacing: 6
                    SecTitle { anchors.verticalCenter: undefined; text: "Dropped"; rightPadding: 10 }
                    Repeater { model: ["TV", "Anime"]
                        Pill { objectName: "libraryDroppedTab-" + modelData; anchors.verticalCenter: undefined; visible: droppedCol.tabs.indexOf(modelData) >= 0; label: modelData; on: droppedCol.tab === modelData; onClicked: hub.droppedTab = modelData } }
                    SeeAll { anchors.verticalCenter: undefined; visible: droppedShelf.cards.length > 7; open: hub.exp.dropped === true; onClicked: hub.toggleExp("dropped") }
                }
                Shelf { id: droppedShelf; objectName: "libraryDroppedShelf"; droppedCard: true; cards: droppedCol.forTab(droppedCol.tab); expanded: hub.exp.dropped === true }
            }

            Divider { visible: hub.skHome && library.sections.length > 0 }
            Column {
                    id: localCol
                    visible: hub.skHome && library.sections.length > 0
                    width: parent.width; spacing: 14
                    readonly property var sec: {
                        var s = hub.classicActive ? library.sections : []
                        for (var i = 0; i < s.length; i++) if (s[i].label === hub.localTab) return s[i]
                        return s.length ? s[0] : ({ items: [] })
                    }
                    Flow {
                        objectName: "libraryLocalFilters"
                        width: parent.width; spacing: 6
                        SecTitle { anchors.verticalCenter: undefined; text: "Found Local"; rightPadding: 10 }
                        Repeater { model: hub.classicActive ? library.sections : []
                            Pill { anchors.verticalCenter: undefined; label: modelData.label + " · " + modelData.items.length; on: localCol.sec.label === modelData.label; onClicked: hub.localTab = modelData.label } }
                        SeeAll { anchors.verticalCenter: undefined; visible: localCol.sec.items.length > 7; open: hub.exp.local === true; onClicked: hub.toggleExp("local") }
                    }
                    Shelf { objectName: "libraryFoundLocalShelf"; local: true; cards: localCol.sec.items; expanded: hub.exp.local === true }
            }

            Column {
                objectName: "libraryLocalSearchSummary"
                visible: hub.query !== ""
                width: parent.width; spacing: 8; bottomPadding: 16
                readonly property int hitCount: hub.localHitCount
                Text { text: "Library matches · " + parent.hitCount; color: hub.text1; font.pixelSize: 18; font.weight: Font.DemiBold }
                Text { visible: parent.hitCount === 0; width: parent.width; wrapMode: Text.WordWrap
                    text: "Nothing in your library matches “" + hub.query + "”"; color: hub.text2; font.pixelSize: 14 }
            }

            Repeater {
                model: hub.localSearchSections
                Column {
                    objectName: "libraryLocalSection-"+String(modelData.label||"")
                    readonly property var hits: modelData.items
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
                            Poster { card: modelData; onOpen: hub.openShow(modelData.id, false) }
                        }
                        function more() { if (shown < parent.hits.length && hub.nearEnd(secFlow)) { shown += 30; Qt.callLater(more) } }
                        Connections { target: homeFlick; function onContentYChanged() { secFlow.more() } }
                        onHeightChanged: Qt.callLater(more)
                    }
                }
            }

            Column {
                id: simklSearch
                objectName: "librarySimklSearchResults"
                visible: hub.searchOpen && hub.searchScope === "all" && hub.query !== ""
                width: parent.width; spacing: 14; bottomPadding: 34
                readonly property string resultState: typeof globalSearch === "undefined" ? "unavailable" :
                                                      hub.globalSearchCurrent ? globalSearch.state :
                                                      hub.onlineQuery.length < 2 ? "idle" : "loading"
                readonly property string resultMessage: typeof globalSearch !== "undefined" && hub.globalSearchCurrent ? globalSearch.message : ""
                Flow {
                    width: parent.width; spacing: 8
                    Image { source: "icons/simkl_logo.png"; width: 20; height: 20; fillMode: Image.PreserveAspectFit
                        sourceSize: Qt.size(Math.ceil(20 * Screen.devicePixelRatio * hub.zk), Math.ceil(20 * Screen.devicePixelRatio * hub.zk)); smooth: true; mipmap: true }
                    SecTitle { anchors.verticalCenter: undefined; text: "Simkl results" }
                    Text { text: "Online" + (simklSearch.resultState === "ready" ? " · " + hub.globalCards.length : ""); color: hub.text2; font.pixelSize: 13; topPadding: 4 }
                }
                Text {
                    objectName: "libraryGlobalSearchStatus"
                    visible: hub.onlineQuery.length < 2 || simklSearch.resultState !== "ready" || hub.globalCards.length === 0
                    width: parent.width; font.pixelSize: 14; wrapMode: Text.WordWrap
                    color: simklSearch.resultState === "error" || simklSearch.resultState === "unavailable" ? "#FFB8B8" : hub.text2
                    text: hub.onlineQuery.length < 2 ? "Type at least two characters to search Simkl." :
                          simklSearch.resultState === "loading" ? "Searching Simkl..." :
                          simklSearch.resultState === "ready" && hub.rawGlobalCards.length > 0 && hub.globalCards.length === 0 ? "Matching Simkl titles already appear in your Library." :
                          simklSearch.resultMessage || (simklSearch.resultState === "ready" ? "No matching titles on Simkl." :
                          simklSearch.resultState === "unavailable" ? "Simkl search is unavailable." :
                          simklSearch.resultState === "error" ? "Could not search Simkl. Try again." : "Waiting to search Simkl...")
                }
                Button {
                    objectName: "libraryGlobalSearchRetry"
                    visible: simklSearch.resultState === "error" && typeof globalSearch !== "undefined"
                    text: "Try again"; height: 32; leftPadding: 12; rightPadding: 12
                    onClicked: if (typeof globalSearch.retry === "function") globalSearch.retry()
                               else hub.syncGlobalSearch()
                    contentItem: Text { text: parent.text; color: hub.text1; font.pixelSize: 13; verticalAlignment: Text.AlignVCenter }
                    background: Rectangle { radius: 7; color: parent.hovered ? "#292930" : "#1C1C22"; border.color: "#34343C" }
                }
                Flow {
                    objectName: "libraryGlobalSearchCards"
                    visible: hub.globalCards.length > 0
                    width: parent.width; spacing: 14
                    Repeater { model: hub.globalCards; SkCard { card: modelData; searchResult: true } }
                }
            }
        }
    }

    // ------------------------------------------------------------------ show / movie page
    Flickable {
        id: showFlick
        transform: Translate { x: (navigationMotion.pageItem === showFlick) ? navigationMotion.offsetX : 0; y: (navigationMotion.pageItem === showFlick) ? navigationMotion.offsetY : 0 }
        objectName: "libraryShowPage"
        visible: hub.page==="show" || (hub.pendingHomeMotion!==null&&hub.motionMode==="full")
        opacity: hub.pendingDetailReveal!==null?0:1
        enabled: hub.page==="show" && !hub.pendingDetailReveal
        x: 0; y: top.height
        width: hub.width / hub.zoom; height: (hub.height - top.height) / hub.zoom
        scale: hub.zoom; transformOrigin: Item.TopLeft
        contentHeight: movieRow.visible ? movieRow.y + movieRow.height + 48
            : Math.max(listCol.y + listCol.height, sideCol.visible ? sideCol.y + sideCol.height : 0) + 48
        clip: true; boundsBehavior: Flickable.StopAtBounds; interactive: false
        ScrollBar.vertical: ScrollBar {}
        PlainWheel { target: showFlick }

        readonly property bool remote: hub.cur.remote === true
        readonly property bool localValid: !remote && !!hub.cur.id && (hub.cur.paths || []).length > 0
        readonly property bool isMovie: (hub.cur.versions || []).length > 0 || (remote && hub.cur.skKind === "movies")
        readonly property string firstPath: (hub.cur.paths || [""])[0] || ""
        readonly property var renameFolders: {
            hub.renameCandidates
            return localValid && typeof library.renameFolders === "function" ? library.renameFolders(hub.curId) : []
        }
        // MyAnimeList has an entry per season, so there the match is the one of the season you're looking at
        readonly property string service: { tracker.rev; return remote ? ((hub.cur.sid || 0) < 0 ? "MyAnimeList" : "Simkl") : tracker.serviceFor(firstPath) }
        readonly property string matchPath: {
            if (service !== "MyAnimeList" || isMovie || remote) return firstPath
            var eps = (hub.cur.seasons || []).length && listCol.season ? (listCol.season.eps || []) : []
            for (var i = 0; i < eps.length; i++) if (eps[i].path && eps[i].simkl !== true && (eps[i].season || 0) > 0) return eps[i].path
            return firstPath
        }
        readonly property var exactMatch: !remote ? (hub.cur.providerIdentity || ({})) : ({})
        // A manually selected Simkl catalog identity is metadata, not a
        // scrobble-provider setting. MAL still owns anime when configured.
        readonly property string matchService: exactMatch.id ? "Simkl" : service
        readonly property string matchText: {
            tracker.rev
            if (exactMatch.id) return String(exactMatch.title || "") + (exactMatch.year ? " (" + exactMatch.year + ")" : "")
            return matchPath !== "" ? tracker.matchFor(matchPath) : ""
        }
        readonly property bool tracked: { tracker.rev; return tracker.tracks(firstPath) }
        readonly property bool unmatched: { tracker.rev; return matchPath !== "" && tracker.noMatch(matchPath) }
        readonly property bool holdContext: hub.page === "show" && !isMovie && hub.si.movie !== true && hub.si.animeType !== "movie" && (holdKind === "tv" || holdKind === "anime") && (localValid || (remote && hub.validRemote({sid: hub.cur.sid, kind: hub.cur.skKind})))
        readonly property int holdSid: remote ? Number(hub.cur.sid || 0) : 0
        readonly property string holdKind: remote ? String(hub.cur.skKind || "") :
            hub.cur.category === "movie" ? "movies" : String(hub.cur.category || "")
        readonly property var holdInfo: {
            tracker.rev; showInfo.rev
            if (!holdContext || typeof tracker.holdInfo !== "function") return ({})
            return tracker.holdInfo(remote ? "" : firstPath, holdSid, holdKind) || ({})
        }
        readonly property bool planContext: hub.page === "show" &&
            ["tv", "anime", "movies"].indexOf(holdKind) >= 0 &&
            (localValid || (remote && hub.validRemote({sid:hub.cur.sid,kind:hub.cur.skKind})))
        readonly property var planInfo: {
            tracker.rev; showInfo.rev
            if (!planContext || typeof tracker.planInfo !== "function") return ({})
            return tracker.planInfo(remote ? "" : matchPath, holdSid, holdKind) || ({})
        }
        readonly property string planLabel: planInfo.waiting === true ? "Confirmed - syncing" :
            planInfo.busy === true ? "Saving..." : planInfo.planned === true ? "Planned to watch" : "Plan to Watch"
        readonly property string planTip: planInfo.error ? String(planInfo.error) :
            planInfo.waiting === true ? "The provider confirmed the change. Waiting for its list refresh." :
            planInfo.busy === true ? "Saving Plan to Watch status." :
            planInfo.planned === true ? "Already on Plan to Watch." :
            planInfo.available !== true ? String(planInfo.reason || "Waiting for an exact account match.") :
            "Move this exact title to Plan to Watch on " + String(planInfo.provider || "") + ". Files and watched progress stay unchanged."
        function setPlan() {
            if (!planContext || planInfo.busy === true || planInfo.available !== true) return
            if (!tracker.setPlan(remote ? "" : matchPath, holdSid, holdKind))
                hub.toast("Couldn't change Plan to Watch status. Check the title and try again.")
        }
        readonly property string holdAction: holdInfo.busy === true ? "Saving…" :
            String(holdInfo.label || (holdInfo.held === true ? "Resume" : "On hold"))
        readonly property var infoChips: {
            var chips = hub.si.chips || []
            // The account status is still true in its own progress panel.
            // On the header do not confuse that status with a local hold.
            return holdInfo.held === true && holdInfo.local === true ? chips.filter(function(c) {
                return String(c.text || "").indexOf("On your list") !== 0
            }) : chips
        }
        readonly property string holdTip: holdInfo.error ? String(holdInfo.error) :
            holdInfo.busy === true ? "Saving On hold status…" :
            holdInfo.available !== true ? "This title's exact identity isn't available yet." :
            holdInfo.local === true ? (holdInfo.held === true ? "Remove the local On hold flag; your files and progress stay unchanged." : "Put this title on hold in GoodMPV only; your account list stays unchanged.") :
            holdInfo.held === true ? "Return to " + String(holdInfo.resumeLabel || "the previous list") + "; your files and progress stay unchanged." :
            holdInfo.mixed === true ? "Put the remaining matched seasons on hold; your files and progress stay unchanged." : "Put this title on hold without deleting any files or changing watch progress."
        function toggleHold() {
            if (!holdContext || holdInfo.available !== true || holdInfo.busy === true || typeof tracker.toggleHold !== "function") return
            // The backend revalidates the exact local group or signed remote
            // ID. It owns the result and error state; never update the button
            // or show a successful toast before a confirmed status change.
            if (!tracker.toggleHold(remote ? "" : firstPath, holdSid, holdKind,
                                    String(hub.si.title || hub.cur.title || ""), Number(hub.si.year || hub.cur.year || 0)))
                hub.toast("Couldn't change On hold status. Check the title and try again.")
        }

        Rectangle {
            id: band
            objectName: "libraryShowBand"
            readonly property bool compact: width < 560
            readonly property bool stackNext: nextCard.visible && width < 1020
            readonly property real mainBottom: compact ? bandArt.y + bandArt.height + 20 + bandCol.implicitHeight
                : 28 + Math.max(bandArt.height, bandCol.implicitHeight, nextCard.visible && !stackNext ? nextCard.height : 0)
            width: parent.width
            height: mainBottom + (stackNext ? 20 + nextCard.height : 0) + 28
            color: "transparent"
            Rectangle {
                objectName: "libraryMotionBandBackground"
                anchors.fill: parent; z: -1
                color: Qt.darker(hub.cur.bg || "#222", 1.25)
            }
            Rectangle { anchors { left: parent.left; right: parent.right; bottom: parent.bottom } height: 1; color: "#1E1E24" }
            Art {
                id: bandArt
                objectName: "libraryShowArt"
                x: 32; y: 28; width: 150; height: 225; titleOnArt: !hub.cur.art
                card: hub.cur.remote ? Object.assign({}, hub.cur, { art: hub.cur.art || hub.si.poster || "" }) : (hub.cur.id ? hub.cur : ({}))
            }
            Column {
                id: bandCol
                objectName: "libraryShowDetails"
                x: band.compact ? 32 : bandArt.x + bandArt.width + 28
                y: band.compact ? bandArt.y + bandArt.height + 20 : band.mainBottom - implicitHeight
                width: band.width - x - (nextCard.visible && !band.stackNext ? 32 + nextCard.width + 28 : 32)
                spacing: 10
                Flow {
                    objectName: "libraryMotionEyebrow"
                    width: parent.width; spacing: 10
                    Text { objectName: "libraryShowKind"; text: (hub.cur.kindLabel || "").toUpperCase(); color: "#BFFFFFFF"; font.pixelSize: 12; font.weight: Font.DemiBold; font.letterSpacing: 1 }
                    Rectangle {
                        visible: hub.siOk && (hub.si.badge || "") !== ""
                        height: 20; radius: 10; width: stRow.implicitWidth + 16
                        color: hub.si.badgeGreen ? "#295BD69A" : "#33FFFFFF"
                        Row { id: stRow; anchors.centerIn: parent; spacing: 5
                            Rectangle { visible: hub.si.badgeGreen === true; width: 6; height: 6; radius: 3; color: "#5BD69A"; anchors.verticalCenter: parent.verticalCenter }
                            Text { text: hub.si.badge || ""; color: hub.si.badgeGreen ? "#7FE3B2" : "#E8E8EC"; font.pixelSize: 11; font.weight: Font.Bold; font.letterSpacing: 0.4 } }
                    }
                    Rectangle {
                        visible: showFlick.remote
                        height: 20; radius: 10; width: ndT.implicitWidth + 16; color: "#1FFFFFFF"
                        Text { id: ndT; anchors.centerIn: parent; text: hub.cur.catalog === true ? "SIMKL CATALOG" : "NOT ON YOUR DRIVE"; color: "#D8D8DE"; font.pixelSize: 11; font.weight: Font.Bold; font.letterSpacing: 0.4 }
                    }
                }
                Text { objectName: "libraryShowTitle"; width: parent.width; text: hub.cur.title || ""; color: hub.text1; font.pixelSize: 40; font.weight: Font.Bold; wrapMode: Text.WordWrap; maximumLineCount: 2; elide: Text.ElideRight; lineHeight: 1.05 }
                Text {
                    width: parent.width
                    text: hub.siOk && hub.si.line ? hub.si.line : (showFlick.remote ? (hub.si.error || (hub.si.loading ? "Loading from " + showFlick.service + "." : "")) : (hub.cur.summary || ""))
                    color: showFlick.remote && hub.si.error ? "#FFB8B8" : "#D1FFFFFF"; font.pixelSize: 14
                    wrapMode: showFlick.remote && hub.si.error ? Text.WordWrap : Text.NoWrap; elide: Text.ElideRight
                }
                Flow {
                    id: ratingsFlow
                    objectName: "libraryRatingsFlow"
                    visible: showFlick.infoChips.length > 0
                    width: parent.width; spacing: 8
                    Repeater {
                        model: showFlick.infoChips
                        Rectangle {
                            id: ratingChip
                            objectName: ratingProvider ? "libraryRatingChip-" + provider : "libraryInfoChip"
                            readonly property string provider: String(modelData.provider || "")
                            readonly property bool ratingProvider: provider === "simkl" || provider === "imdb" || provider === "mal"
                            readonly property string linkUrl: ratingProvider ? String(modelData.url || "") : ""
                            readonly property bool clickable: ratingProvider && linkUrl !== ""
                            readonly property string label: String(modelData.text || "")
                            readonly property string providerName: provider === "simkl" ? "Simkl" : provider === "imdb" ? "IMDb" : "MyAnimeList"
                            readonly property string titleName: String(hub.si.title || "")
                            readonly property string tip: !ratingProvider ? "" : clickable ?
                                ((modelData.unscored === true ? "Rating unavailable. " : "") + "Open " + titleName + " on " + providerName) :
                                "Exact " + providerName + " page unavailable"
                            readonly property bool legacyStar: !ratingProvider && modelData.star === true
                            readonly property real adornmentWidth: (ratingProvider ? 23 : legacyStar ? starLabel.implicitWidth + 5 : 0) + (clickable ? 16 : 0)
                            readonly property bool noWindowDrag: clickable
                            height: 26; radius: 13
                            width: Math.max(0, Math.min(ratingsFlow.width, ratingLabel.implicitWidth + adornmentWidth + 20))
                            color: clickable && (ratingHover.hovered || activeFocus) ? "#80000000" : "#52000000"
                            border.color: clickable && activeFocus ? hub.accent : clickable && ratingHover.hovered ? "#66FFFFFF" : "#24FFFFFF"
                            activeFocusOnTab: clickable
                            Accessible.role: clickable ? Accessible.Link : Accessible.StaticText
                            Accessible.name: label
                            Accessible.description: tip
                            Accessible.onPressAction: activate()
                            ToolTip.visible: ratingProvider && (ratingHover.hovered || activeFocus)
                            ToolTip.text: tip; ToolTip.delay: 450
                            function activate() {
                                if (clickable) showInfo.openRatingLink(provider, linkUrl, titleName)
                            }
                            Keys.onPressed: (e) => {
                                if (ratingChip.clickable && (e.key === Qt.Key_Return || e.key === Qt.Key_Enter || e.key === Qt.Key_Space)) {
                                    e.accepted = true
                                    ratingChip.activate()
                                }
                            }
                            HoverHandler { id: ratingHover; cursorShape: ratingChip.clickable ? Qt.PointingHandCursor : Qt.ArrowCursor }
                            Row {
                                anchors.centerIn: parent; spacing: 5
                                Image {
                                    objectName: "libraryRatingLogo-" + ratingChip.provider
                                    visible: ratingChip.ratingProvider
                                    source: visible ? "icons/" + ratingChip.provider + "_logo.png" : ""
                                    width: 18; height: 18; fillMode: Image.PreserveAspectFit
                                    sourceSize: Qt.size(Math.ceil(18 * Screen.devicePixelRatio * hub.zk), Math.ceil(18 * Screen.devicePixelRatio * hub.zk))
                                    smooth: true; mipmap: true; anchors.verticalCenter: parent.verticalCenter
                                }
                                Text {
                                    id: starLabel; visible: ratingChip.legacyStar
                                    text: "\u2605"; color: "#F5C451"; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter
                                }
                                Text {
                                    id: ratingLabel; text: ratingChip.label; color: "#E8E8EC"; font.pixelSize: 12
                                    width: Math.max(0, Math.min(implicitWidth, ratingChip.width - ratingChip.adornmentWidth - 20))
                                    elide: Text.ElideRight; anchors.verticalCenter: parent.verticalCenter
                                }
                                Image {
                                    objectName: "libraryRatingExternal-" + ratingChip.provider
                                    visible: ratingChip.clickable; source: "icons/open_external.svg"; width: 11; height: 11
                                    sourceSize: Qt.size(Math.ceil(11 * hub.zk), Math.ceil(11 * hub.zk))
                                    opacity: 0.8; anchors.verticalCenter: parent.verticalCenter
                                }
                            }
                            MouseArea {
                                objectName: "libraryRatingClick-" + ratingChip.provider
                                anchors.fill: parent; enabled: ratingChip.clickable
                                cursorShape: Qt.PointingHandCursor
                                onClicked: ratingChip.activate()
                            }
                        }
                    }
                }
                Column {
                    id: imdbInfo
                    objectName: "libraryImdbRatingInfo"
                    readonly property string ratingState: hub.si.imdbRatingState || ""
                    readonly property bool offer: hub.si.imdbRatingOffer === true
                    visible: offer || ["checking", "unavailable", "error"].indexOf(ratingState) >= 0 || (hub.si.imdbAttribution || "") !== ""
                    width: parent.width; spacing: 6
                    Text {
                        visible: imdbInfo.offer
                        width: parent.width; wrapMode: Text.WordWrap; color: hub.text2; font.pixelSize: 12
                        text: "Optional IMDb ratings for personal/non-commercial use. Downloads about 9 MB, stored locally and refreshed weekly on demand."
                    }
                    Button {
                        objectName: "libraryEnableImdbRatings"
                        visible: imdbInfo.offer
                        height: 32; leftPadding: 12; rightPadding: 12; text: "Enable IMDb ratings"
                        ToolTip.visible: hovered; ToolTip.delay: 500
                        ToolTip.text: "Personal/non-commercial use only. Terms: https://developer.imdb.com/non-commercial-datasets/"
                        onClicked: showInfo.enableImdbRatings()
                        contentItem: Text { text: parent.text; color: hub.text1; font.pixelSize: 12; verticalAlignment: Text.AlignVCenter }
                        background: Rectangle { radius: 7; color: parent.hovered ? "#33333B" : "#1C1C22"; border.color: "#50505A" }
                    }
                    Text {
                        objectName: "libraryImdbRatingStatus"
                        visible: !imdbInfo.offer && ["checking", "unavailable", "error"].indexOf(imdbInfo.ratingState) >= 0
                        width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 12
                        text: imdbInfo.ratingState === "checking" ? "Checking IMDb rating..." :
                              imdbInfo.ratingState === "error" ? "Could not load IMDb rating." : "IMDb rating not available."
                        color: imdbInfo.ratingState === "error" ? "#FFB8B8" : hub.text2
                    }
                    Text {
                        objectName: "libraryImdbRatingAttribution"
                        visible: (hub.si.imdbAttribution || "") !== ""
                        width: parent.width; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        text: hub.si.imdbAttribution || ""; color: hub.text2; font.pixelSize: 11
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
                        text: showFlick.matchText !== "" ? "Matched on " + showFlick.matchService + " as " + showFlick.matchText : "No match on " + showFlick.matchService }
                    Text { id: matchLink; anchors.verticalCenter: parent.verticalCenter; leftPadding: 4; text: showFlick.matchText !== "" ? "Wrong match?" : "Pick the right title"; color: "#FFFFFF"; font.pixelSize: 13; font.underline: true
                        MouseArea { objectName: "libraryMatchOpen"; anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                            onClicked: hub.openMatch(showFlick.matchPath, matchLink) } }
                }
                Text {
                    objectName: "libraryHoldStatus"
                    visible: showFlick.holdContext && (showFlick.holdInfo.held === true || showFlick.holdInfo.mixed === true || !!showFlick.holdInfo.error)
                    width: parent.width; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    text: showFlick.holdInfo.error ? String(showFlick.holdInfo.error) :
                        showFlick.holdInfo.mixed === true ? "Some matched seasons are on hold" :
                        showFlick.holdInfo.local === true ? "On hold in GoodMPV (local only)" : "On hold"
                    color: showFlick.holdInfo.error ? "#FFB8B8" : "#FFD19A"; font.pixelSize: 13; font.weight: Font.DemiBold
                }
                Text {
                    objectName: "libraryPlanStatus"
                    visible: showFlick.planContext && (!!showFlick.planInfo.error || showFlick.planInfo.waiting === true)
                    width: parent.width; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    text: showFlick.planInfo.error ? String(showFlick.planInfo.error) : "Plan to Watch confirmed. Waiting for the account list to refresh."
                    color: showFlick.planInfo.error ? "#FFB8B8" : "#FFD19A"; font.pixelSize: 13; font.weight: Font.DemiBold
                }
                Item { width: 1; height: 8 }
                WrapFlow {
                    id: bandActions
                    objectName: "libraryShowActions"
                    width: parent.width; spacing: 10
                    height: implicitHeight
                    WrapFlow {
                        id: remoteBtns
                        visible: showFlick.remote
                        width: Math.min(parent.width, naturalWidth); height: implicitHeight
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
                            id: rWBtn
                            visible: simkl.connected && hub.siOk && hub.si.movie === true && !hub.si.watched && hub.si.released === true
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
                        visible: showFlick.localValid && !!(hub.cur.resume && hub.cur.resume.path)
                        height: 42
                        text: hub.cur.resume ? hub.cur.resume.label : ""
                        onClicked: hub.playWithOrigin(hub.cur.resume.path,showFlick.isMovie ? [hub.cur.resume.path] : hub.cur.paths,bandArt,cardArt(bandArt.card))
                        contentItem: Row { spacing: 8
                            Image { source: "icons/play_dark.svg"; width: 14; height: 14; sourceSize: Qt.size(Math.ceil(14 * hub.zk), Math.ceil(14 * hub.zk)); anchors.verticalCenter: parent.verticalCenter }
                            Text { text: resumeBtn.text; color: "#1A1206"; font.pixelSize: 14; font.weight: Font.Bold; anchors.verticalCenter: parent.verticalCenter } }
                        leftPadding: 18; rightPadding: 18
                        background: Rectangle { radius: 10; color: resumeBtn.hovered ? Qt.lighter(hub.accent, 1.08) : hub.accent }
                    }
                    // the season you're looking at on ext.to + uindex.org (anime: nyaa.si), then its MyAnimeList page
                    WrapFlow {
                        id: siteBtns
                        visible: !showFlick.isMovie && hub.si.movie !== true
                        width: Math.min(parent.width, naturalWidth); height: implicitHeight
                        spacing: 10
                        readonly property bool anime: !showFlick.remote && hub.cur.category ? hub.cur.category === "anime" : (hub.siOk ? hub.si.anime === true : hub.curId.indexOf("anime:") === 0)
                        readonly property int season: { var s = listCol.season; return s && s.eps && s.eps.length ? (s.eps[0].season || 0) : 0 }
                        // Keep a genuinely different season page, but don't duplicate the exact MAL rating link.
                        readonly property bool wide: parent.width >= (anime ? 470 : 320)
                        readonly property string selectedMalUrl: String((hub.si.malUrls || {})[String(season)] || hub.si.malUrl || "")
                        readonly property string malChipUrl: {
                            var chips = hub.si.chips || []
                            for (var i = 0; i < chips.length; ++i)
                                if (chips[i].provider === "mal") return String(chips[i].url || "")
                            return ""
                        }
                        readonly property bool distinctMalSeason: anime && /^https:\/\/myanimelist\.net\/anime\/[1-9][0-9]{0,18}$/.test(selectedMalUrl)
                            && selectedMalUrl !== malChipUrl
                        Repeater {
                            model: siteBtns.visible ? showInfo.seasonLinks(hub.siOk ? hub.si.title : (hub.cur.title || ""), hub.siOk ? (hub.si.altTitle || "") : "", siteBtns.season, siteBtns.anime) : []
                            SiteButton { logo: modelData.icon; label: modelData.code; tip: modelData.tip; onClicked: showInfo.openUrl(modelData.url) }
                        }
                        SiteButton {
                            objectName: "libraryMalSeasonLink"
                            visible: hub.siOk && siteBtns.distinctMalSeason
                            logo: "mal_logo.png"; label: siteBtns.wide ? "Season on MyAnimeList" : ""; tip: "Open this season on MyAnimeList"
                            onClicked: showInfo.openUrl(siteBtns.selectedMalUrl)
                        }
                    }
                    Button {
                        id: holdBtn
                        objectName: "libraryHoldButton"
                        visible: showFlick.holdContext && (showFlick.holdInfo.available === true || showFlick.holdInfo.held === true || showFlick.holdInfo.busy === true || !!showFlick.holdInfo.error)
                        enabled: showFlick.holdInfo.available === true && showFlick.holdInfo.busy !== true && showFlick.planInfo.busy !== true
                        height: 42; leftPadding: 16; rightPadding: 16; text: showFlick.holdAction
                        ToolTip.visible: hovered; ToolTip.delay: 450; ToolTip.text: showFlick.holdTip
                        onClicked: showFlick.toggleHold()
                        contentItem: Row { spacing: 8
                            Image { source: showFlick.holdInfo.held === true ? "icons/play.svg" : "icons/pause.svg"; width: 16; height: 16; opacity: holdBtn.enabled ? 1 : 0.5; sourceSize: Qt.size(Math.ceil(16 * hub.zk), Math.ceil(16 * hub.zk)); anchors.verticalCenter: parent.verticalCenter }
                            Text { text: holdBtn.text; color: holdBtn.enabled ? (showFlick.holdInfo.held === true ? "#FFD19A" : hub.text1) : hub.text2; font.pixelSize: 14; font.weight: Font.DemiBold; anchors.verticalCenter: parent.verticalCenter } }
                        background: Rectangle { radius: 10; color: holdBtn.enabled && holdBtn.hovered ? "#66000000" : "#47000000"; border.color: showFlick.holdInfo.held === true ? "#806448" : "#2EFFFFFF" }
                    }
                    Button {
                        id: planBtn
                        objectName: "libraryPlanButton"
                        visible: showFlick.planContext
                        enabled: showFlick.planInfo.available === true && showFlick.planInfo.busy !== true
                        height: 42; leftPadding: 16; rightPadding: 16; text: showFlick.planLabel
                        ToolTip.visible: hovered; ToolTip.delay: 450; ToolTip.text: showFlick.planTip
                        Accessible.description: showFlick.planTip
                        onClicked: showFlick.setPlan()
                        contentItem: Row { spacing: 8
                            Image { source: showFlick.planInfo.planned === true ? "icons/check_green.svg" : "icons/clock.svg"; width: 16; height: 16; opacity: planBtn.enabled || showFlick.planInfo.planned === true ? 1 : 0.5; sourceSize: Qt.size(Math.ceil(16 * hub.zk), Math.ceil(16 * hub.zk)); anchors.verticalCenter: parent.verticalCenter }
                            Text { text: planBtn.text; color: planBtn.enabled || showFlick.planInfo.planned === true ? hub.text1 : hub.text2; font.pixelSize: 14; font.weight: Font.DemiBold; anchors.verticalCenter: parent.verticalCenter } }
                        background: Rectangle { radius: 10; color: planBtn.enabled && planBtn.hovered ? "#66000000" : "#47000000"; border.color: showFlick.planInfo.planned === true ? "#426957" : "#2EFFFFFF" }
                    }
                    Row {
                        id: bandBtns
                        visible: showFlick.localValid
                        spacing: 10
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
            objectName: "libraryNextCard"
            parent: band
            visible: hub.siOk && hub.si.next && hub.si.next.code !== undefined
            x: band.stackNext ? 32 : band.width - 32 - width
            y: band.stackNext ? band.mainBottom + 20 : (band.mainBottom + 28 - height) / 2
            width: Math.min(330, band.width - 64); height: ncCol.implicitHeight + 36; radius: 14; color: "#61000000"; border.color: "#24FFFFFF"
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
            objectName: "librarySideDetails"
            visible: hub.siOk && !showFlick.isMovie
            readonly property bool stacked: showFlick.width < 1020
            x: stacked ? 32 : showFlick.width - 32 - width
            y: stacked ? listCol.y + listCol.height + 20 : band.height + 20 + 48
            width: Math.min(330, showFlick.width - 64); spacing: 14
            Rectangle {
                visible: hub.cur.catalog !== true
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
                    text: hub.cur.catalog === true ? "Use Library search to open downloaded episodes. This page shows the online Simkl catalog entry." : "Save the episodes in your library folder and they show up here, ready to play." }
            }
            Text { leftPadding: 4; text: "Info from " + (hub.si.service || "Simkl") + " · " + (hub.si.updated || ""); color: "#6E6E78"; font.pixelSize: 12 }
        }

        // a movie that isn't in your folder: details from Simkl
        Flow {
            id: movieRow
            visible: showFlick.remote && showFlick.isMovie && hub.siOk
            x: 32; y: band.height + 26; width: showFlick.width - 64; spacing: 20
            readonly property int columns: Math.max(1, Math.min(3, Math.floor((width + spacing) / (280 + spacing))))
            readonly property real cw: (width - (columns - 1) * spacing) / columns
            height: implicitHeight
            Repeater {
                model: hub.cur.catalog === true ? [{ t: "MOVIE", rows: hub.si.details || [] }] : [{ t: "MOVIE", rows: hub.si.details || [] }, { t: "ON SIMKL", rows: hub.si.mine || [] }]
                Rectangle {
                    width: movieRow.cw; height: 186; radius: 14; color: "#17171C"; border.color: "#24242C"
                    Column {
                        x: 18; y: 16; width: parent.width - 36; spacing: 10
                        Text { text: modelData.t; color: hub.text2; font.pixelSize: 11; font.weight: Font.Bold; font.letterSpacing: 0.9 }
                        Column { width: parent.width; spacing: 7
                            Repeater { model: modelData.rows; InfoLine { k: modelData.k; v: modelData.v } } }
                    }
                }
            }
            Rectangle {
                width: movieRow.cw; height: 186; radius: 14; color: "#14141A"; border.color: "#24242C"
                Column {
                    x: 18; y: 16; width: parent.width - 36; spacing: 10
                    Row { spacing: 12; width: parent.width
                        Image { source: "icons/folder_missing.svg"; width: 20; height: 20; sourceSize: Qt.size(Math.ceil(20 * hub.zk), Math.ceil(20 * hub.zk)); opacity: 0.6 }
                        Text { width: parent.width - 32; wrapMode: Text.WordWrap; color: hub.text2; font.pixelSize: 13; lineHeight: 1.15
                            text: hub.cur.catalog === true ? "Use Library search to open a downloaded copy. This page shows the online Simkl catalog entry." : "Save it in your library folder and this page turns into the normal movie page with a Play button." } }
                    Text { leftPadding: 32; text: "Info from " + (hub.si.service || "Simkl") + " · " + (hub.si.updated || ""); color: "#6E6E78"; font.pixelSize: 12 }
                }
            }
        }

        Column {
            id: listCol
            objectName: "libraryEpisodeList"
            visible: !(showFlick.remote && showFlick.isMovie)
            y: band.height + 20
            x: 32; width: showFlick.width - 64 - (sideCol.visible && !sideCol.stacked ? sideCol.width + 28 : 0)
            // season tabs
            Flow {
                objectName: "librarySeasonTabs"
                visible: !showFlick.isMovie && hub.seasonsAll.length > 1
                width: parent.width; spacing: 6; bottomPadding: 14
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
                objectName: "libraryMotionSeasonHeading"
                x: 12; spacing: 10; bottomPadding: 8
                Text { id: lt; text: showFlick.isMovie ? "Versions" : (listCol.season ? listCol.season.label : ""); color: hub.text1; font.pixelSize: 16; font.weight: Font.DemiBold }
                Text { anchors.baseline: lt.baseline; color: hub.text2; font.pixelSize: 13
                    readonly property int n: listCol.rows.filter(function (r) { return r.simkl !== true }).length
                    text: showFlick.remote ? (hub.cur.catalog === true ? "From Simkl · online catalog" : "From " + showFlick.service + " · nothing of this show is on your drive yet") : showFlick.isMovie ? "Found in your folder" : (hub.siOk ? "" : (n + (n === 1 ? " episode" : " episodes") + " in folder")) }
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
                    width: listCol.width; height: episodeBody.height + (sepOn ? 34 : 0)
                    Rectangle {
                        objectName: "libraryMotionEpisodeDivider"
                        visible: parent.sepOn
                        x: 12; y: 16; width: parent.width - 24; height: 2; radius: 1
                        gradient: Gradient { orientation: Gradient.Horizontal
                            GradientStop { position: 0.0; color: "#00F59A23" }
                            GradientStop { position: 0.12; color: hub.accent }
                            GradientStop { position: 0.88; color: hub.accent }
                            GradientStop { position: 1.0; color: "#00F59A23" } }
                    }
                    Rectangle {
                        id: episodeBody
                        objectName: "libraryEpisodeRow"
                        y: sepOn ? 34 : 0
                        width: listCol.width; height: 92 + (rightBox.stacked ? rightBox.height + 8 : 0); radius: 12
                        color: rowM.containsMouse || binM.containsMouse || (episodeBadgeSlot.item && episodeBadgeSlot.item.pointerHovered) ? "#1C1C22" : "transparent"
                        readonly property bool sk: modelData.simkl === true
                        readonly property bool watched: modelData.watched === true
                        readonly property string arPath: modelData.arPath || (episodeBody.sk ? "" : (modelData.path || ""))
                        readonly property var arQuery: modelData.arQuery || ({})
                        readonly property bool arCancelEligible: hub.myListDetail && hub.page === "show" && watched
                        // A watched row may replace an unwatched delegate while its exact
                        // lookup is queued. Cancel only watched targets, never navigation.
                        function cancelWatchedLookup() {
                            if (hub.myListDetail && hub.page === "show" && modelData.watched === true)
                                hub.cancelWatchedAr(modelData.arPath || (modelData.simkl === true ? "" : (modelData.path || "")), modelData.arQuery || ({}))
                        }
                        onArCancelEligibleChanged: cancelWatchedLookup()
                        onArPathChanged: cancelWatchedLookup()
                        onArQueryChanged: cancelWatchedLookup()
                        Component.onCompleted: cancelWatchedLookup()
                        opacity: sk && modelData.future && !modelData.soon ? 0.6 : 1
                        // not on your drive, already out, not watched yet: pointing at it offers "Mark as watched"
                        readonly property bool canMark: !showFlick.isMovie && !modelData.watched && modelData.future !== true && (modelData.season || 0) > 0 && (modelData.episode || 0) > 0 &&
                            (sk ? (hub.si.remoteWatchEnabled !== false && ((hub.si.sid || 0) > 0 ? simkl.connected : (hub.si.sid || 0) < 0)) : !!modelData.path)
                        MouseArea { id: rowM; anchors.fill: parent; hoverEnabled: true; cursorShape: parent.sk ? Qt.ArrowCursor : Qt.PointingHandCursor
                            onClicked: if (!parent.sk) hub.playWithOrigin(modelData.path,showFlick.isMovie ? [modelData.path] : hub.cur.paths,still,modelData.still||cardArt(bandArt.card)) }
                        Rectangle {
                            id: still
                            objectName: "libraryEpisodeStill"
                            x: 12; y: 10; width: 128; height: 72; radius: 8; clip: true
                            color: parent.sk || modelData.watched ? "#17171C" : Qt.darker(hub.cur.bg || "#222", 1.4)
                            border.color: (parent.sk || modelData.watched) && stImg.status !== Image.Ready ? "#2E2E36" : "transparent"
                            // watched and gone: no picture, just a quiet tick
                            readonly property bool gone: listCol.gone(modelData)
                            readonly property bool near: { hub.sViewY; hub.sViewH; return hub.inShowView(still) }
                            Image { id: stImg; anchors.fill: parent; source: still.gone || !still.near ? "" : (modelData.still || ""); fillMode: Image.PreserveAspectCrop; asynchronous: true; sourceSize.width: Math.ceil(256 * hub.zk) }
                            Image { visible: modelData.watched === true && stImg.status !== Image.Ready; anchors.centerIn: parent; source: "icons/check_green.svg"; width: 22; height: 22; sourceSize: Qt.size(Math.ceil(22 * hub.zk), Math.ceil(22 * hub.zk)); opacity: 0.6 }
                            Image { visible: !modelData.watched && parent.parent.sk && stImg.status !== Image.Ready; anchors.centerIn: parent; source: modelData.missing ? "icons/folder_missing.svg" : "icons/clock.svg"; width: 22; height: 22; sourceSize: Qt.size(Math.ceil(22 * hub.zk), Math.ceil(22 * hub.zk))
                                opacity: showFlick.remote && modelData.missing ? 0.55 : 1 }
                            Loader {
                                id: episodeBadgeSlot
                                objectName: "libraryMyListEpisodeBadgeSlot"
                                active: hub.myListDetail && hub.page === "show" && !episodeBody.watched
                                anchors { left: parent.left; bottom: parent.bottom; margins: 5 }
                                sourceComponent: ArBadge {
                                    id: episodeBadge
                                    path: episodeBody.arPath
                                    query: episodeBody.arQuery
                                    target: modelData.arTarget || (showFlick.isMovie ? (modelData.name || "") : (modelData.code || ""))
                                    requestInView: !episodeBody.watched && hub.arOnScreen(still, true)
                                    hoveredByCard: hub.arPointerOver(rowM, episodeBadge)
                                }
                            }
                        }
                        Column {
                            objectName: "libraryEpisodeText"
                            anchors { left: still.right; leftMargin: 16; right: rightBox.stacked ? parent.right : rightBox.left; rightMargin: 12; verticalCenter: still.verticalCenter }
                            spacing: 4
                            Text { width: parent.width; text: showFlick.isMovie ? modelData.name : modelData.label; color: hub.text1; font.pixelSize: 15; font.weight: Font.DemiBold; elide: Text.ElideRight }
                            Text { width: parent.width; text: modelData.info + (modelData.watched && modelData.partial ? " · stopped with " + modelData.left : ""); color: hub.text2; font.pixelSize: 13; elide: Text.ElideRight }
                        }
                        WrapFlow {
                            id: rightBox
                            objectName: "libraryEpisodeActions"
                            readonly property bool stacked: naturalWidth + 12 + still.width + 16 + 100 + 24 > episodeBody.width
                            anchors { right: parent.right; rightMargin: 12 }
                            y: stacked ? 92 : (92 - height) / 2
                            width: Math.min(naturalWidth, parent.width - 24); height: implicitHeight
                            spacing: 8
                            Item {
                                width: Math.max(modelData.watched === true ? Math.max(180, watchedBadge.width) : 0,
                                                episodeBody.canMark ? markBtn.width : 0,
                                                modelData.missing === true && !modelData.watched && !showFlick.remote ? missingBadge.width : 0,
                                                modelData.future === true ? futureBadge.width : 0)
                                height: 36
                                // "Watched"; hover it to mark the episode as not watched
                                Rectangle {
                                    id: watchedBadge
                                    visible: modelData.watched === true
                                    anchors { right: parent.right; verticalCenter: parent.verticalCenter }
                                    height: 30; radius: 15; width: wRow.implicitWidth + 20
                                    color: uwM.containsMouse ? "#1FF59A23" : "transparent"; border.color: uwM.containsMouse ? "#59F59A23" : "transparent"
                                    Row {
                                        id: wRow; anchors.centerIn: parent; spacing: 8
                                        Image { source: uwM.containsMouse ? "icons/undo.svg" : "icons/check_green.svg"; width: 16; height: 16; sourceSize: Qt.size(Math.ceil(16 * hub.zk), Math.ceil(16 * hub.zk)); anchors.verticalCenter: parent.verticalCenter }
                                        Text { text: uwM.containsMouse ? "Mark as not watched" : "Watched"; color: uwM.containsMouse ? "#FFC27A" : hub.text2; font.pixelSize: 13
                                            font.weight: uwM.containsMouse ? Font.DemiBold : Font.Normal; anchors.verticalCenter: parent.verticalCenter }
                                    }
                                    MouseArea {
                                        id: uwM; anchors.fill: parent; hoverEnabled: enabled; cursorShape: Qt.PointingHandCursor
                                        enabled: modelData.simkl !== true || hub.si.remoteWatchEnabled !== false
                                        onClicked: {
                                            if (modelData.simkl === true && hub.si.remoteWatchEnabled === false) return
                                            var sid = hub.si.sid || 0
                                            var sks = modelData.skSeason !== undefined ? modelData.skSeason : modelData.season    // Simkl's numbering
                                            if (modelData.simkl === true) showInfo.unwatchEpisode(sid, sks, modelData.episode)
                                            else { tracker.unwatchPath(modelData.path); if (sid && hub.si.remoteWatchEnabled !== false) showInfo.forgetSeen(sid, sks, modelData.episode) }
                                            hub.toast((hub.cur.title || "") + " · " + (modelData.code || "") + " marked as not watched")
                                        }
                                    }
                                }
                                Row {
                                    visible: modelData.partial === true && !modelData.watched && !markBtn.visible
                                    anchors { right: parent.right; verticalCenter: parent.verticalCenter }
                                    spacing: 8
                                    Rectangle { width: 90; height: 4; radius: 2; color: "#2A2A32"; anchors.verticalCenter: parent.verticalCenter
                                        Rectangle { width: Math.max(3, 90 * modelData.progress); height: 4; radius: 2; color: hub.accent } }
                                    Text { text: modelData.left || ""; color: hub.text2; font.pixelSize: 13; anchors.verticalCenter: parent.verticalCenter }
                                }
                                Rectangle {
                                    id: markBtn
                                    objectName: "libraryMarkWatchedButton"
                                    readonly property bool hov: rowM.containsMouse || mwM.containsMouse
                                    visible: parent.parent.parent.canMark && hov
                                    anchors { right: parent.right; verticalCenter: parent.verticalCenter }
                                    height: 30; radius: 15; width: mwRow.implicitWidth + 20
                                    color: mwM.containsMouse ? "#295BD69A" : "#14FFFFFF"; border.color: mwM.containsMouse ? "#665BD69A" : "#24FFFFFF"
                                    Row {
                                        id: mwRow; anchors.centerIn: parent; spacing: 8
                                        Image { source: "icons/check_green.svg"; width: 16; height: 16; sourceSize: Qt.size(Math.ceil(16 * hub.zk), Math.ceil(16 * hub.zk)); anchors.verticalCenter: parent.verticalCenter }
                                        Text { text: "Mark as watched"; color: mwM.containsMouse ? "#7FE3B2" : "#E8E8EC"; font.pixelSize: 13; font.weight: Font.DemiBold; anchors.verticalCenter: parent.verticalCenter }
                                    }
                                    MouseArea {
                                        id: mwM; objectName: "libraryMarkWatchedAction"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                        enabled: episodeBody.canMark
                                        onClicked: hub.openManualWatch(modelData)
                                    }
                                }
                                Rectangle {
                                    id: missingBadge
                                    visible: modelData.missing === true && !modelData.watched && !showFlick.remote && !markBtn.visible
                                    anchors { right: parent.right; verticalCenter: parent.verticalCenter }
                                    height: 24; radius: 12; width: misT.implicitWidth + 18; color: "#24F59A23"
                                    Text { id: misT; anchors.centerIn: parent; text: "Out now · not in your folder"; color: "#FFC27A"; font.pixelSize: 12; font.weight: Font.DemiBold }
                                }
                                Rectangle {
                                    id: futureBadge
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
                            Text { width: 64; height: 36; verticalAlignment: Text.AlignVCenter; horizontalAlignment: Text.AlignRight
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
        if (hub.page !== "show" || !showFlick.localValid) return
        if (confirmPop.visible && confirmMode === mode) { confirmPop.close(); return }
        confirmMode = mode
        var p = btn.mapToItem(hub, btn.width, btn.height)
        confirmPop.x = Math.max(0, Math.min(hub.width - confirmPop.width, p.x - confirmPop.width))
        confirmPop.y = Math.max(0, Math.min(hub.height - confirmPop.height, p.y + 10))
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
                        if (hub.page !== "show" || !showFlick.localValid) { confirmPop.close(); return }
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

    // Only this Library episode interaction requests catch-up choices.
    // The player and automatic progress continue to use their original paths.
    function openManualWatch(row) {
        if (page !== "show" || !row || row.watched === true || typeof showInfo.manualWatchPlan !== "function") return
        var localGroup = showFlick.remote ? "" : hub.curId
        var sid = Number(hub.si.sid || hub.cur.sid || 0)
        var kind = showFlick.remote ? String(hub.cur.skKind || "") : (hub.si.anime === true ? "anime" : String(hub.cur.category || ""))
        var result = showInfo.manualWatchPlan(localGroup, sid, kind, row.simkl === true ? "" : String(row.path || ""),
                                              Number(row.season || 0), Number(row.episode || 0)) || ({})
        if (result.error) { hub.toast(String(result.error)); return }
        if (!result.token || !result.options || !result.options.length) return
        watchPrompt.plan = result
        watchPrompt.token = String(result.token)
        watchPrompt.detailId = hub.curId
        watchPrompt.open()
    }
    function applyWatchChoice(tok, choice) {
        watchPrompt.token = ""
        showInfo.applyManualWatch(tok, choice)
        watchPrompt.close()
    }
    Connections {
        target: showInfo
        ignoreUnknownSignals: true
        function onManualWatchResult(message) { hub.toast(String(message)) }
    }
    Popup {
        id: watchPrompt
        objectName: "libraryManualWatchPopup"
        parent: hub
        width: Math.min(460, Math.max(260, hub.width - 30))
        x: Math.max(0, (hub.width - width) / 2)
        y: Math.max(0, (hub.height - height) / 2)
        padding: 18
        modal: true
        focus: true
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        property var plan: ({})
        property string token: ""
        property string detailId: ""
        onClosed: {
            if (token && typeof showInfo.cancelManualWatch === "function") showInfo.cancelManualWatch(token)
            token = ""; plan = ({}); detailId = ""
        }
        background: Rectangle { color: "#1E1E24"; radius: 14; border.color: "#34343C" }
        contentItem: Column {
            spacing: 10
            Text { width: parent.width; wrapMode: Text.WordWrap; color: hub.text1; font.pixelSize: 19; font.weight: Font.DemiBold
                text: "Mark " + String(watchPrompt.plan.code || "") + " as watched?" }
            Text { width: parent.width; wrapMode: Text.WordWrap; color: hub.text2; font.pixelSize: 13
                text: "Earlier episodes are still unwatched. Choose exactly which known episodes to mark. Unreleased or unverified episodes are excluded." }
            Text { visible: watchPrompt.plan.mal === true; width: parent.width; wrapMode: Text.WordWrap; color: "#FFC27A"; font.pixelSize: 12
                text: "MyAnimeList stores a watched episode count. GoodMPV remembers any unselected earlier gaps locally." }
            Text { visible: watchPrompt.plan.hasLocalOnly === true; width: parent.width; wrapMode: Text.WordWrap; color: hub.text2; font.pixelSize: 12
                text: watchPrompt.plan.localOnly === true ? "Only known episodes in your library can be marked here." : "Some known episodes have no exact provider match and can only be marked locally." }
            Repeater {
                model: watchPrompt.plan.options || []
                Button {
                    id: watchChoice
                    objectName: "manualWatchChoice_" + String(modelData.id)
                    width: parent.width; height: Math.max(44, choiceText.implicitHeight + 16)
                    leftPadding: 12; rightPadding: 12
                    background: Rectangle { radius: 9; color: watchChoice.hovered ? "#26392F" : "#27272F"; border.color: watchChoice.hovered ? "#5BD69A" : "#373741" }
                    contentItem: Row {
                        spacing: 10
                        Text { id: choiceText; width: Math.max(140, watchChoice.width - 96); wrapMode: Text.WordWrap; color: hub.text1; font.pixelSize: 14
                            text: String(modelData.label || "") }
                        Text { color: "#9BE6BA"; font.pixelSize: 13; font.weight: Font.DemiBold; anchors.verticalCenter: parent.verticalCenter
                            text: String(modelData.count || 0) + (modelData.count === 1 ? " ep" : " eps") }
                    }
                    onClicked: {
                        var tok = watchPrompt.token
                        var choice = String(modelData.id)
                        if (hub.page !== "show" || hub.curId !== watchPrompt.detailId || !tok) { watchPrompt.close(); return }
                        hub.applyWatchChoice(tok, choice)
                    }
                }
            }
            Button {
                id: cancelWatchChoice
                objectName: "manualWatchCancel"
                anchors.right: parent.right; height: 34; text: "Cancel"
                contentItem: Text { text: cancelWatchChoice.text; color: hub.text1; font.pixelSize: 13; verticalAlignment: Text.AlignVCenter }
                background: Rectangle { radius: 8; color: cancelWatchChoice.hovered ? "#363640" : "#26262C"; border.color: "#3A3A42" }
                onClicked: watchPrompt.close()
            }
        }
    }

    // ------------------------------------------------------------------ explicit title rematch
    function openMatch(path, anchor) {
        if (!path) return
        matchPop.contextPath = String(path)
        tracker.setContext(path)
        matchField.text = hub.cur.title || ""
        var point = anchor.mapToItem(hub, 0, anchor.height + 8)
        matchPop.x = Math.max(10, Math.min(hub.width - matchPop.width - 10, point.x))
        matchPop.y = Math.max(10, Math.min(hub.height - matchPop.height - 10, point.y))
        matchPop.open()
        tracker.search(matchField.text)
        matchField.forceActiveFocus()
    }
    function pickMatch(index) {
        rematchAnchor = matchPop.contextPath
        var accepted = tracker.pick(index)
        if (accepted !== false) {
            refresh()
            matchPop.close()
        }
        rematchAnchor = ""
    }
    function matchResultMeta(r) {
        var provider = r.mal ? "MyAnimeList" : "Simkl"
        var kind = r.catalog_kind === "anime" ? "Anime" :
                   r.catalog_kind === "tv" || r.catalog_kind === "show" ? "TV show" :
                   r.catalog_kind === "movie" || r.catalog_kind === "movies" ? "Movie" : ""
        var yr = String(r.release_year || r.year || "")
        if (kind && r.release_year) yr = yr + " · " + kind
        return yr.indexOf(provider) >= 0 ? yr : [yr, provider].filter(t => t).join(" · ")
    }
    Popup {
        id: matchPop
        objectName: "libraryMatchPopup"
        property string contextPath: ""
        parent: hub
        width: Math.min(420, hub.width - 20)
        padding: 12
        focus: true
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        onClosed: tracker.setContext("")
        // Search replies can make the list taller after opening. Keep it on screen.
        onHeightChanged: if (visible) y = Math.max(10, Math.min(y, hub.height - height - 10))
        background: Rectangle { color: "#1E1E24"; radius: 12; border.color: "#34343C" }
        contentItem: Column {
            spacing: 8
            Text {
                text: "PICK THE RIGHT TITLE"; color: "#A8A8A8"; font.pixelSize: 11; font.weight: Font.DemiBold; font.letterSpacing: 0.6; leftPadding: 2
            }
            Row {
                width: parent.width; spacing: 6
                TextField {
                    id: matchField
                    objectName: "libraryMatchField"
                    width: parent.width - matchSearch.width - parent.spacing; height: 34
                    placeholderText: "Search title"; placeholderTextColor: "#5E5E66"
                    color: hub.text1; font.pixelSize: 13; selectByMouse: true; leftPadding: 10
                    background: Rectangle { radius: 8; color: "#17171C"; border.color: matchField.activeFocus ? hub.accent : "#2E2E36" }
                    onTextEdited: if (tracker.searching || tracker.results.length) tracker.setContext(matchPop.contextPath)
                    onAccepted: tracker.search(text)
                }
                Button {
                    id: matchSearch
                    objectName: "libraryMatchSearch"
                    text: "Search"; height: 34; leftPadding: 12; rightPadding: 12
                    enabled: matchField.text.trim() !== ""
                    onClicked: tracker.search(matchField.text)
                    contentItem: Text { text: matchSearch.text; color: "#17171C"; font.pixelSize: 13; font.weight: Font.DemiBold; verticalAlignment: Text.AlignVCenter }
                    background: Rectangle { radius: 8; color: matchSearch.enabled ? hub.accent : "#686872" }
                }
            }
            Text {
                objectName: "libraryMatchStatus"
                visible: tracker.searching || tracker.results.length === 0
                text: tracker.searching ? "Searching..." :
                      tracker.searchError !== "" ? tracker.searchError : "No results. Try another spelling, then Search."
                textFormat: Text.PlainText
                wrapMode: Text.WordWrap; width: parent.width; color: hub.text2; font.pixelSize: 12; leftPadding: 4
            }
            ListView {
                id: matchResults
                objectName: "libraryMatchResults"
                visible: count > 0
                width: parent.width
                height: visible ? Math.max(0, Math.min(318, hub.height - 150, count * 49)) : 0
                model: tracker.results
                spacing: 3; clip: true; boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar {}
                delegate: Rectangle {
                    id: matchRow
                    required property var modelData
                    required property int index
                    width: matchResults.width - 6; height: 46; radius: 7
                    color: mrM.containsMouse ? "#2D2D36" : "transparent"
                    Column {
                        anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; leftMargin: 10; rightMargin: 10 }
                        spacing: 3
                        Text { width: parent.width; elide: Text.ElideRight; textFormat: Text.PlainText; text: matchRow.modelData.title || ""; color: hub.text1; font.pixelSize: 13; font.weight: Font.DemiBold }
                        Text { width: parent.width; elide: Text.ElideRight; textFormat: Text.PlainText; text: hub.matchResultMeta(matchRow.modelData); color: hub.text2; font.pixelSize: 12 }
                    }
                    MouseArea {
                        id: mrM
                        objectName: "libraryMatchRow-" + matchRow.index
                        anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                        onClicked: hub.pickMatch(matchRow.index)
                    }
                }
            }
        }
    }

    FolderDialog {
        id: libDlg
        title: "Choose your library folder"
        onAccepted: { settings.set("libPath", decodeURIComponent(String(selectedFolder).replace(/^file:\/{3}/, "")).replace(/\//g, "\\")) }
    }
}
