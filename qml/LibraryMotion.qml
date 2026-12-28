import QtQuick

// V6 Shared Element at the approved 0.8x speed. The live destination never
// moves as one page: its visible titles, cards and controls unfold in layers,
// while a single cached poster moves between exact, measured scene rectangles.
Item {
    id: motion
    objectName: "libraryNavigationMotion"
    anchors.fill: parent
    enabled: false
    z: 40
    clip: true
    property string mode: "full"
    property var pageItem: null
    property Item targetItem: null
    property rect fromRect: Qt.rect(0,0,0,0)
    property rect toRect: Qt.rect(0,0,0,0)
    property bool moving: false
    property bool revealing: false
    property bool waitingForArt: false
    property bool prepared: false
    readonly property bool preparedReady: prepared && ghostArt.status===Image.Ready && String(ghostArt.source)===sourceArt
    readonly property bool active: moving || revealing || waitingForArt
    property string sourceArt: ""
    property string sourceKey: ""
    property string targetArt: ""
    property int artEpoch: 0
    property size decodeSize: Qt.size(0,0)
    readonly property int decodeWidth: decodeSize.width
    property bool differentArt: false
    property bool fadeAlias: false
    property bool fallbackPage: false
    property var activeLayers: []
    readonly property int layerCount: activeLayers.length
    // Kept as compatibility properties for Reduced and the generic fallback.
    // Full never translates or dims an actual page containing a shared poster.
    property real offsetX: 0
    property real offsetY: 0
    property real pageOpacity: 1
    property real targetOpacity: 1
    property bool settleSent: true
    readonly property real approvedSpeed: .8
    readonly property int fullArrivalMs: Math.round(605/approvedSpeed)
    readonly property int sharedGeometryMs: Math.round(580/approvedSpeed)
    signal settled()

    Binding {
        target: motion.pageItem
        property: "opacity"
        value: motion.pageOpacity
        when: motion.revealing && motion.fallbackPage && motion.pageItem !== null
        restoreMode: Binding.RestoreBindingOrValue
    }
    Binding {
        target: motion.targetItem
        property: "opacity"
        value: motion.targetOpacity
        when: motion.moving && motion.targetItem !== null
        restoreMode: Binding.RestoreBindingOrValue
    }

    function mapped(item) {
        if (!item || !item.visible || !(item.width>0 && item.height>0)) return null
        return item.mapToItem(motion,0,0,item.width,item.height)
    }
    function intersects(a,b) {
        var x=Math.max(a.x,b.x), y=Math.max(a.y,b.y)
        return Qt.rect(x,y,Math.max(0,Math.min(a.x+a.width,b.x+b.width)-x),
                       Math.max(0,Math.min(a.y+a.height,b.y+b.height)-y))
    }
    function ratio(item,r) {
        if (!r || !(r.width>0 && r.height>0)) return 0
        var cut=intersects(r,Qt.rect(0,0,width,height))
        for (var p=item && item.parent;p && p!==motion.parent;p=p.parent) {
            if (!p.visible) return 0
            if (p.clip) {
                var box=mapped(p); if(!box)return 0
                cut=intersects(cut,box)
            }
            if (!(cut.width>0 && cut.height>0))return 0
        }
        return cut.width*cut.height/(r.width*r.height)
    }
    function portraitRect(r) { return r && r.width>12 && r.height>18 && r.width/r.height>=.48 && r.width/r.height<=.98 }
    function related(a,b) {
        if(!a||!b)return false
        for(var p=a;p;p=p.parent)if(p===b)return true
        for(var q=b;q;q=q.parent)if(q===a)return true
        return false
    }
    // Search only the clicked artwork subtree. Never substitute a background,
    // rating logo, an unrelated card or a guessed URL.
    function findImage(item,art,readyOnly) {
        if(!item || !item.visible) return null
        if(typeof item.source !== "undefined" && typeof item.sourceSize !== "undefined" &&
                String(item.source)===String(art) && item.width>12 && item.height>18 &&
                (!readyOnly || item.status===Image.Ready)) return item
        var kids=item.children||[]
        for(var i=0;i<kids.length;i++){var hit=findImage(kids[i],art,readyOnly);if(hit)return hit}
        return null
    }
    function actualPoster(item,art,readyOnly) {
        var exact=art?findImage(item,String(art),readyOnly):null
        if(exact)return exact
        // The rendered clicked portrait is the authority. A card may have
        // both local and catalogue art fields; ignore small badges/logos.
        var base=mapped(item),best=null,coverage=0
        if(!base)return null
        function visit(n) {
            if(!n||!n.visible)return
            if(typeof n.source!=="undefined" && typeof n.sourceSize!=="undefined" &&
               String(n.source||"") && (!readyOnly||n.status===Image.Ready)) {
                var box=mapped(n)
                if(box && portraitRect(box)) {
                    var overlap=intersects(box,base),score=overlap.width*overlap.height/(base.width*base.height)
                    if(score>=.70 && score>coverage){best=n;coverage=score}
                }
            }
            var kids=n.children||[]
            for(var i=0;i<kids.length;i++)visit(kids[i])
        }
        visit(item);return best
    }
    function classicScope(item) {
        for(var n=item;n&&n!==motion.parent;n=n.parent) {
            var name=String(n.objectName||"")
            if(/^(library.*Shelf|libraryRecentlyWatched|libraryGlobalSearchCards|libraryLocalSection-.+)$/.test(name))return name
        }
        return "classic-grid"
    }
    function shelfViewFor(item) {
        for(var n=item;n&&n!==motion.parent;n=n.parent)
            if(typeof n.motionShelfView!=="undefined" && n.motionShelfView && !n.expanded)
                return n.motionShelfView
        return null
    }
    function restoreClassicShelf(page,anchor) {
        if(!page || !anchor || !anchor.scope || typeof anchor.shelfOffset!=="number" ||
                !isFinite(anchor.shelfOffset))return
        var match=null,nodes=0,ambiguous=false
        function visit(item) {
            if(!item||!item.visible||++nodes>1800||ambiguous)return
            if(item.objectName===anchor.scope && typeof item.motionShelfView!=="undefined" &&
                    item.motionShelfView && !item.expanded) {
                if(match)ambiguous=true
                else match=item.motionShelfView
                return
            }
            var kids=item.children||[]
            for(var i=0;i<kids.length;i++)visit(kids[i])
        }
        visit(page)
        if(!match||ambiguous||nodes>1800||!match.visible||match.width<=0)return
        if(typeof match.forceLayout==="function")match.forceLayout()
        var wanted=match.originX+Math.max(0,Math.min(anchor.shelfOffset,
                                                  match.contentWidth-match.width))
        if(isFinite(wanted)&&Math.abs(match.contentX-wanted)>.5) {
            match.cancelFlick()
            match.contentX=wanted
            if(typeof match.forceLayout==="function")match.forceLayout()
        }
    }
    function capture(item,art,key,keepItem) {
        var exact=String(key||"")
        // On an interrupted reverse, sample the actual fully visible bridge,
        // even when two verified aliases have different art URLs.
        if(keepItem!==true && moving && ghost.visible && exact && exact===sourceKey && item===targetItem) {
            return {rect:Qt.rect(ghost.x,ghost.y,ghost.width,ghost.height),art:sourceArt,
                    key:exact,viewport:Qt.size(width,height),decodeW:Number(decodeSize.width),decodeH:Number(decodeSize.height)}
        }
        if(!item || !exact) return null
        var r=mapped(item)
        if(!portraitRect(r)||ratio(item,r)<(keepItem===true?.65:.72))return null
        var img=actualPoster(item,String(art||""),keepItem!==true)
        if(!img)return null
        var size=img.sourceSize
        // Prefer the exact already displayed decode dimensions: requesting a
        // differently-sized texture can miss the cache and discard the bridge.
        if(!size || !(size.width>0 || size.height>0) || size.width>1000 || size.height>1500)
            size=Qt.size(Math.ceil(Math.max(140,Math.min(560,r.width))),0)
        var out={rect:r,art:String(img.source),key:exact,scope:classicScope(item),viewport:Qt.size(width,height),decodeW:Number(size.width),decodeH:Number(size.height)}
        var shelf=shelfViewFor(item)
        if(shelf && shelf.visible && isFinite(shelf.contentX) && isFinite(shelf.originX))
            out.shelfOffset=Math.max(0,shelf.contentX-shelf.originX)
        if(keepItem===true)out.item=item
        return out
    }
    // Classic's repeated shelves and virtualized alternate cards: resolve a
    // real current visible item, never an old rectangle with no drawable target.
    function findLiveClassic(page,anchor,keepItem) {
        if(!page||!anchor||!anchor.key)return null
        var best=null,score=Infinity,nodes=0
        function visit(item) {
            if(!item||!item.visible||++nodes>1800)return
            if(item.clip){var r=mapped(item);if(r && ratio(item,r)<=0)return}
            var n=String(item.objectName||"")
            if(n==="libraryPosterArt"||n==="libraryShelfArt") {
                var card=n==="libraryPosterArt"?item.card:item.parent.card
                if(card && String(card.id||card.sid||"")===String(anchor.key) &&
                        (!anchor.scope || classicScope(item)===anchor.scope)) {
                    var art=n==="libraryShelfArt" && !item.parent.local?String(card.poster||""):String(card.art||card.poster||"")
                    var candidate=capture(item,art,anchor.key,keepItem)
                    if(candidate && (candidate.art===anchor.art ||
                                      (anchor.identity && candidate.scope===anchor.scope) ||
                                      (moving && keepItem!==true && item===targetItem))) {
                        var dx=candidate.rect.x-anchor.rect.x,dy=candidate.rect.y-anchor.rect.y
                        var d=(moving && keepItem!==true && item===targetItem)?-1:dx*dx+dy*dy
                        if(d<score){best=candidate;score=d}
                    }
                }
                return
            }
            var kids=item.children||[]
            for(var i=0;i<kids.length;i++)visit(kids[i])
        }
        visit(page)
        return best
    }

    // Warm exactly one already-displayed image while the outgoing page is
    // still visible. A failed/slow preparation never starts a late rewind.
    function prepareSource(origin) {
        cancel()
        if(mode!=="full"||!origin||!origin.art||!origin.key)return false
        var dw=Math.max(0,Math.round(Number(origin.decodeW)||0)),dh=Math.max(0,Math.round(Number(origin.decodeH)||0))
        if(!dw&&!dh)dw=Math.ceil(Math.max(160,Math.min(420,origin.rect.width)))
        decodeSize=Qt.size(dw,dh);sourceKey=String(origin.key)
        prepared=true;sourceArt=String(origin.art)
        return preparedReady
    }
    function removeLayers() {
        layerWait.stop()
        var saved=activeLayers;activeLayers=[]
        for(var i=0;i<saved.length;i++)if(saved[i]){saved[i].release();saved[i].destroy()}
    }
    function cancel() {
        settleSent=true;++artEpoch
        artWait.stop();geometry.stop();reducedArrival.stop();fallbackArrival.stop();backArrival.stop()
        revealing=false;moving=false;waitingForArt=false;fallbackPage=false;prepared=false
        removeLayers()
        pageItem=null;targetItem=null
        offsetX=0;offsetY=0;pageOpacity=1;targetOpacity=1
        ghost.opacity=1;sourceArt="";sourceKey="";targetArt="";decodeSize=Qt.size(0,0);differentArt=false;fadeAlias=false
    }
    function maybeSettle() {
        if(!active && !settleSent){settleSent=true;settled()}
    }
    function finishArrival() {
        revealing=false;fallbackPage=false
        removeLayers()
        offsetX=0;offsetY=0;pageOpacity=1;pageItem=null
        maybeSettle()
    }
    function finishGhost() {
        // Binding restores the destination in this same render turn. The
        // selected bitmap was fully opaque to the endpoint (unless exact-ID
        // artwork aliases require a short final cross-fade).
        moving=false;waitingForArt=false;prepared=false;artWait.stop();targetItem=null
        targetOpacity=1;ghost.opacity=1;sourceArt="";sourceKey="";targetArt="";decodeSize=Qt.size(0,0);differentArt=false;fadeAlias=false
        maybeSettle()
    }
    function startGhost() {
        if(!waitingForArt||ghostArt.status!==Image.Ready)return
        var current=targetItem?mapped(targetItem):null
        if(!current||ratio(targetItem,current)<.65||
           Math.abs(current.x-toRect.x)+Math.abs(current.y-toRect.y)+Math.abs(current.width-toRect.width)+Math.abs(current.height-toRect.height)>4) {
            finishGhost();return
        }
        artWait.stop()
        // Alias-only handoff: a fully opaque target below the fading ghost
        // avoids double-alpha dimming. Fall back to atomic handoff if not ready.
        fadeAlias=differentArt && !!findImage(targetItem,targetArt,true)
        moving=true;waitingForArt=false;targetOpacity=0;ghost.opacity=1
        geometry.restart()
    }

    function isCard(item) {
        var n=String(item.objectName||"")
        return /^(libraryShelfCard|libraryGlobalSearchCard|libraryDroppedCard|libraryOnHoldCard|libraryPosterCard|libraryContinueCard)$/.test(n) ||
          /^(librarySidebarPoster-|librarySidebarQueue-|libraryCinemaFeatured-|libraryCinemaFrame-|libraryCinemaGallery-|controlRoomRow-|posterWallCard-)/.test(n)
    }
    function isHeading(item) {
        var n=String(item.objectName||"")
        if(n==="libraryMotionHeading"||n==="libraryAltFilters"||n==="libraryMotionShelfArrow")return true
        var kids=item.children||[]
        for(var j=0;j<kids.length;j++)if(kids[j].objectName==="libraryMotionHeadingText")return true
        return typeof item.text!=="undefined" && typeof item.font!=="undefined" &&
                item.font && Number(item.font.pixelSize)>=18 && String(item.text||"")!==""
    }
    function viable(item) {
        var r=mapped(item)
        return r && r.width>=15 && r.height>=(item.objectName==="libraryMotionEpisodeDivider"?1:10) && ratio(item,r)>=.015 && item.opacity>0
    }
    function candidates(root,predicate,excludes,maxCount) {
        var matches=[],seen=0
        function visit(item) {
            if(!item||!item.visible||++seen>2200||matches.length>=maxCount)return
            if(item.clip){var clipBox=mapped(item);if(clipBox && ratio(item,clipBox)<=0)return}
            if(excludes.some(function(x){return x===item}))return
            if(predicate(item)&&viable(item)&&!excludes.some(function(x){return related(item,x)})) {
                matches.push(item);return
            }
            var kids=item.children||[]
            for(var i=0;i<kids.length;i++)visit(kids[i])
        }
        visit(root)
        matches.sort(function(a,b){var x=mapped(a),y=mapped(b);return Math.abs(x.y-y.y)>14?x.y-y.y:x.x-y.x})
        return matches
    }
    function addLayer(entries,item,index,dir,heading,dense,baseDelay,capDelay,forced,minOpacity) {
        if(!item || (!forced && !viable(item)) || entries.some(function(e){return related(e.subject,item)}))return
        var delay=Math.round(Math.min(capDelay,baseDelay+index*(dense?11:24))/approvedSpeed)
        var duration=Math.round((heading?330:dense?310:360)/approvedSpeed)
        var layer=layerFactory.createObject(motion,{
            subject:item,baseOpacity:item.opacity,initialOpacity:minOpacity!==undefined?minOpacity:(heading?.12:.06),
            dx:dir*(heading?12:dense?13:20),dy:heading?8:dense?13:18,
            initialScale:heading||dense?1:.985,delayMs:delay,durationMs:duration
        })
        if(layer){entries.push(layer);layer.begin()}
    }
    function buildLayers(page,shared,reverse,kind,detailCopy) {
        var rows=[],excluded=shared && shared.item?[shared.item]:[]
        var dir=(kind==="layout"||kind==="filter")?0:reverse?-1:1
        if(detailCopy) {
            var backdrops=candidates(page,function(e){return e.objectName==="libraryMotionBandBackground"},excluded,1)
            if(backdrops.length) {
                var background=layerFactory.createObject(motion,{
                    subject:backdrops[0],baseOpacity:backdrops[0].opacity,initialOpacity:.156,
                    dx:0,dy:0,initialScale:1,delayMs:0,durationMs:650,
                    curve:[.25,.12,.20,1,1,1]
                })
                if(background){rows.push(background);background.begin()}
            }
            var children=detailCopy.children||[], index=0
            for(var i=0;i<children.length&&index<14;i++) {
                var child=children[i],name=String(child.objectName||"")
                // The show copy is a bounded known positioner. Its nested
                // rows may not have implicit heights until the next polish.
                // Start their bindings now so they can never pop in bright.
                var known=/^(libraryMotionEyebrow|libraryShowTitle|libraryRatingsFlow|libraryShowActions)$/.test(name)
                if((!known && (!child.visible || child.opacity<=0 || child.width<=2)) ||
                    excluded.some(function(x){return related(x,child)}))continue
                if(name==="libraryShowTitle")index=Math.max(1,index)
                if(name==="libraryRatingsFlow")index=Math.max(3,index)
                if(name==="libraryShowActions")index=Math.max(5,index)
                addLayer(rows,child,index,dir,name==="libraryMotionEyebrow",false,78,205,true)
                index++
            }
            var poster=candidates(page,function(e){return e.objectName==="libraryShowArt"},excluded,1)
            if(poster.length)addLayer(rows,poster[0],0,dir,false,false,65,65)
            var done=excluded.concat(rows.map(function(x){return x.subject}))
            var extras=candidates(page,function(e){return /^(librarySideDetails|libraryNextCard|librarySeasonTabs|libraryMotionSeasonHeading|libraryMotionEpisodeDivider)$/.test(String(e.objectName||""))},done,8)
            extras.forEach(function(e,i){addLayer(rows,e,i+1,dir,false,true,135,225)})
            done=excluded.concat(rows.map(function(x){return x.subject}))
            candidates(page,isHeading,done,8).forEach(function(e,i){addLayer(rows,e,i+1,dir,true,false,135,205)})
            done=excluded.concat(rows.map(function(x){return x.subject}))
            var episodes=candidates(page,function(e){return e.objectName==="libraryEpisodeRow"},done,36)
            episodes.forEach(function(e,i){addLayer(rows,e,i+2,dir,false,true,165,285)})
        } else {
            // Include the entire intersecting viewport, not just the first 24
            // cards/5 headers. At 4K a bounded 64 is still one/two screens.
            // A readable low-opacity shelf avoids black upper / bright lower pop.
            var cards=candidates(page,isCard,excluded,65)
            var heads=candidates(page,isHeading,excluded.concat(cards),21)
            // Extra-dense 4K/zoom-out fallback: coherent viewport fade with
            // the independent shared poster still fully bright. Never leave
            // uncovered lower rows or exceed the bounded layer budget.
            if(cards.length>64||heads.length>20){
                fallbackPage=true;pageOpacity=.20;offsetX=0;offsetY=0;fallbackArrival.restart();return
            }
            heads.forEach(function(e,i){addLayer(rows,e,i,dir,true,false,15,115,false,.27)})
            cards.forEach(function(e,i){addLayer(rows,e,i+1,dir,false,String(e.objectName).indexOf("controlRoomRow-")===0,42,245,false,.20)})
        }
        activeLayers=rows
        if(rows.length) {
            layerWait.interval=Math.max.apply(null,rows.map(function(x){return x.delayMs+x.durationMs}))+18
            layerWait.restart()
        } else if(!shared) {
            fallbackPage=true;pageOpacity=.12;offsetX=dir*12;offsetY=8;fallbackArrival.restart()
        } else {
            // No suitable reveal layers, but the independent exact poster
            // bridge can still finish. Never fade its actual parent page.
            revealing=false;pageItem=null
        }
    }
    function reveal(page,origin,target,reverse,kind,detailCopy) {
        // A preflight miss must be a normal layered arrival, never a late
        // moving image after the final target has already been composed.
        var ready=mode==="full" && origin && preparedReady && sourceArt===String(origin.art) && sourceKey===String(origin.key)
        if(!ready)cancel()
        else prepared=false
        if(mode==="off"||!page||!visible)return
        settleSent=false;pageItem=page;revealing=true
        if(mode==="reduced"){fallbackPage=true;pageOpacity=.72;reducedArrival.restart();return}
        var sameIdentity=origin&&target&&String(origin.key||"")!==""&&String(origin.key)===String(target.key)
        var artAlias=sameIdentity&&origin.identity&&String(origin.identity)===String(target.identity)
        var shared=ready&&sameIdentity&&target.item&&portraitRect(origin.rect)&&portraitRect(target.rect)&&
                   (String(origin.art)===String(target.art)||artAlias)
        if(shared) {
            var sx=origin.rect.width/target.rect.width,sy=origin.rect.height/target.rect.height
            if(!isFinite(sx)||!isFinite(sy)||sx<.05||sy<.05||sx>12||sy>12||
                (Math.abs(origin.rect.x-target.rect.x)+Math.abs(origin.rect.y-target.rect.y)+
                 Math.abs(origin.rect.width-target.rect.width)+Math.abs(origin.rect.height-target.rect.height)<3))
                shared=false
        }
        // On detail Back only the selected poster travels. The incoming
        // library has its settled geometry from the first visible frame;
        // fade the stationary page as a single surface, including every
        // shelf/header/row, with the opaque ghost above it. This also covers
        // an unavailable shared-art target without sliding the library.
        if(kind==="detail-back") {
            fallbackPage=true;pageOpacity=.20;offsetX=0;offsetY=0
            backArrival.restart()
        } else {
            // Exclude the exact destination card, its ancestors and descendants:
            // nothing can translate/dim the poster independently of the bridge.
            buildLayers(page,shared?target:null,reverse,String(kind||"navigation"),detailCopy)
        }
        if(!shared){
            if(ready){sourceArt="";sourceKey="";decodeSize=Qt.size(0,0)}
            maybeSettle();return
        }
        fromRect=origin.rect;toRect=target.rect
        targetItem=target.item;sourceKey=String(origin.key);targetArt=String(target.art)
        differentArt=String(origin.art)!==targetArt
        ghost.x=fromRect.x;ghost.y=fromRect.y;ghost.width=fromRect.width;ghost.height=fromRect.height
        ghost.opacity=1;targetOpacity=1
        waitingForArt=true
        // Image was prepared before destination visibility. No delayed
        // status event is permitted to launch this morph later.
        startGhost()
    }
    onModeChanged: if(active||prepared)cancel()
    onWidthChanged: if(active||prepared)cancel()
    onHeightChanged: if(active||prepared)cancel()
    onVisibleChanged: if(!visible && (active||prepared))cancel()

    // A transient layer owns its transforms and restores the exact authored
    // opacity binding. Append/remove only its own transforms (not the target's
    // authored list). The selected items alone animate; no idle frame callback.
    Component {
        id: shiftFactory
        Translate {
            property var controller
            x: controller ? controller.dx*(1-controller.phase):0
            y: controller ? controller.dy*(1-controller.phase):0
        }
    }
    Component {
        id: scaleFactory
        Scale {
            property var controller
            origin.x: controller && controller.subject?controller.subject.width/2:0
            origin.y: controller && controller.subject?controller.subject.height/2:0
            xScale: controller?1+(controller.initialScale-1)*(1-controller.phase):1
            yScale: xScale
        }
    }
    Component {
        id: layerFactory
        Item {
            id: layer
            width:0;height:0;visible:false
            property Item subject:null
            property real baseOpacity:1
            property real initialOpacity:.06
            property real initialScale:1
            property real dx:0
            property real dy:0
            property int delayMs:0
            property int durationMs:450
            property real phase:0
            property var curve:[.24,.30,.25,1,1,1]
            property bool applied:false
            property var shift:null
            property var shrink:null
            Binding {
                target:layer.subject;property:"opacity"
                value:layer.baseOpacity*(layer.initialOpacity+(1-layer.initialOpacity)*layer.phase)
                when:layer.applied&&layer.subject!==null
                restoreMode:Binding.RestoreBindingOrValue
            }
            function begin() {
                if(!subject)return
                shift=shiftFactory.createObject(layer,{controller:layer})
                subject.transform.push(shift)
                if(initialScale!==1){shrink=scaleFactory.createObject(layer,{controller:layer});subject.transform.push(shrink)}
                applied=true;sequence.restart()
            }
            function detachTransform(t) {
                if(!t)return
                if(subject)for(var i=subject.transform.length-1;i>=0;i--)if(subject.transform[i]===t){subject.transform.splice(i,1);break}
                t.destroy()
            }
            function release() {
                sequence.stop();applied=false
                detachTransform(shift);shift=null
                detachTransform(shrink);shrink=null
            }
            SequentialAnimation {
                id:sequence
                PauseAnimation {duration:layer.delayMs}
                NumberAnimation {
                    target:layer;property:"phase";from:0;to:1;duration:layer.durationMs
                    easing.type:Easing.BezierSpline;easing.bezierCurve:layer.curve
                }
            }
        }
    }
    Timer { id:layerWait;repeat:false;onTriggered:motion.finishArrival() }
    Rectangle {
        id: ghost
        objectName: "librarySharedPosterGhost"
        visible:motion.moving && ghostArt.status===Image.Ready
        color:"#1a1a20";radius:8;clip:true
        Image {
            id:ghostArt
            anchors.fill:parent
            source:motion.sourceArt
            sourceSize:motion.decodeSize
            asynchronous:true;cache:true;smooth:true
            fillMode:Image.PreserveAspectCrop

        }
    }
    Timer {
        id:artWait;interval:100;repeat:false
        // Exact decoded request when possible; a slow/failed image never hides
        // the destination or extends an unbounded transition.
        onTriggered:if(motion.waitingForArt)motion.finishGhost()
    }
    ParallelAnimation {
        id:geometry
        NumberAnimation {target:ghost;property:"x";from:motion.fromRect.x;to:motion.toRect.x;duration:motion.sharedGeometryMs;easing.type:Easing.BezierSpline;easing.bezierCurve:[.32,.05,.19,1,1,1]}
        NumberAnimation {target:ghost;property:"y";from:motion.fromRect.y;to:motion.toRect.y;duration:motion.sharedGeometryMs;easing.type:Easing.BezierSpline;easing.bezierCurve:[.32,.05,.19,1,1,1]}
        NumberAnimation {target:ghost;property:"width";from:motion.fromRect.width;to:motion.toRect.width;duration:motion.sharedGeometryMs;easing.type:Easing.BezierSpline;easing.bezierCurve:[.32,.05,.19,1,1,1]}
        NumberAnimation {target:ghost;property:"height";from:motion.fromRect.height;to:motion.toRect.height;duration:motion.sharedGeometryMs;easing.type:Easing.BezierSpline;easing.bezierCurve:[.32,.05,.19,1,1,1]}
        SequentialAnimation {
            PauseAnimation {duration:motion.sharedGeometryMs-90}
            PropertyAction {target:motion;property:"targetOpacity";value:motion.fadeAlias?1:0}
            NumberAnimation {target:ghost;property:"opacity";from:1;to:motion.fadeAlias?0:1;duration:90;easing.type:Easing.InOutSine}
        }
        onFinished:motion.finishGhost()
    }
    ParallelAnimation {
        id:fallbackArrival
        NumberAnimation {target:motion;property:"offsetX";to:0;duration:413;easing.type:Easing.BezierSpline;easing.bezierCurve:[.24,.30,.25,1,1,1]}
        NumberAnimation {target:motion;property:"offsetY";to:0;duration:413;easing.type:Easing.BezierSpline;easing.bezierCurve:[.24,.30,.25,1,1,1]}
        NumberAnimation {target:motion;property:"pageOpacity";to:1;duration:413;easing.type:Easing.BezierSpline;easing.bezierCurve:[.24,.30,.25,1,1,1]}
        onFinished:motion.finishArrival()
    }
    NumberAnimation {
        id:backArrival
        target:motion;property:"pageOpacity";to:1;duration:450
        easing.type:Easing.BezierSpline;easing.bezierCurve:[.24,.30,.25,1,1,1]
        onFinished:motion.finishArrival()
    }
    NumberAnimation {
        id:reducedArrival
        target:motion;property:"pageOpacity";to:1;duration:130;easing.type:Easing.OutCubic
        onFinished:motion.finishArrival()
    }
}