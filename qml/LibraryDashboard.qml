import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

// Native Control Room; all rows are read-only shared Hub model snapshots.
Item {
    id: dash
    objectName: "libraryDashboard"
    property var shelves: ({})
    property string route: "home"
    property string filter: "All"
    property color accent: "#F59A23"
    property string motion: "full"
    property bool sidebarCollapsed: false
    property Component arBadgeFactory: null
    property alias contentY: list.contentY
    signal routeRequested(string route)
    signal filterRequested(string filter)
    signal openRequested(var card, var origin)
    signal playRequested(var card, var origin)
    signal collapseRequested()
    readonly property color ink: "#EFF0F2"
    readonly property color muted: "#9398A5"
    readonly property color line: "#282A31"
    readonly property real pad: width<=690?12:width<=1270?20:28
    readonly property bool wideRail: width>1090
    readonly property var navs: [
        ["home","Watch queue","library.svg"],["library","My library","library.svg"],
        ["added","My added","open.svg"],["plan","Plan to watch","calendar.svg"],
        ["coming","Coming soon","calendar.svg"],["hold","On hold","pause.svg"],
        ["dropped","Dropped","drop.svg"],["completed","Completed","check.svg"],
        ["local","Found local","folder_missing.svg"]]
    readonly property var routeNames: ({home:"Watch queue",library:"My library",added:"My added",
        plan:"Plan to watch",coming:"Coming soon",hold:"On hold",dropped:"Dropped",completed:"Completed",
        local:"Found local",upnext:"Up next",continuing:"In progress",recent:"Recently watched"})
    readonly property var routeKeys: ({library:"all",added:"added",plan:"plan",coming:"coming",hold:"hold",
        dropped:"dropped",completed:"completed",local:"local",upnext:"upNext",recent:"recent",continuing:"continue"})
    readonly property bool queueRoute: ["home","upnext","continuing","recent"].indexOf(route)>=0
    property string sortField: "queue"
    property bool sortDescending: false
    property var subtitleSortSnapshot: ({})
    readonly property var columns: [
        {key:"title",label:"Title / series",part:0.25},{key:"episode",label:"Episode",part:0.13},
        {key:"progress",label:"Progress",part:0.17},{key:"status",label:"Status",part:0.14},
        {key:"subtitles",label:"Arabic subs",part:0.14},{key:"rating",label:"Rating",part:0.07},
        {key:"action",label:"Action",part:0.10}]
    readonly property var sorts: [
        {label:"Queue order",key:"queue",desc:false},{label:"Title A–Z",key:"title",desc:false},
        {label:"Title Z–A",key:"title",desc:true},{label:"Most progress",key:"progress",desc:true},
        {label:"Least progress",key:"progress",desc:false},{label:"Highest rated",key:"rating",desc:true},
        {label:"Lowest rated",key:"rating",desc:false},{label:"Status A–Z",key:"status",desc:false},
        {label:"Status Z–A",key:"status",desc:true},{label:"Episode ascending",key:"episode",desc:false},
        {label:"Episode descending",key:"episode",desc:true},{label:"Subtitles A–Z",key:"subtitles",desc:false},
        {label:"Subtitles Z–A",key:"subtitles",desc:true}]
    function rows(k){return (shelves&&shelves[k])||[]}
    function dated(r){return !!r.release&&!/announc|await|undated|unknown/i.test(String(r.release))}
    readonly property var scheduleDated:rows("coming").filter(function(r){return dated(r)})
    readonly property var scheduleUnknown:rows("coming").filter(function(r){return !dated(r)})
    function rowKey(r){return String(r.key||(String(r.source||"")+":"+String(r.id||"")))}
    readonly property var memberIndex:{
        var out=({}),keys=["continue","upNext","coming","plan","hold","dropped","recent","added","completed","local","all"]
        for(var i=0;i<keys.length;i++){
            var k=keys[i],a=rows(k)
            for(var j=0;j<a.length;j++){
                var rk="$"+rowKey(a[j]);if(!out[rk])out[rk]=({})
                out[rk][k]=true
            }
        }
        return out
    }
    function includes(k,r){var m=memberIndex["$"+rowKey(r)];return !!(m&&m[k])}
    function unique(a){
        var seen=({}),out=[]
        for(var i=0;i<a.length;i++){
            var r=a[i];if(!r)continue
            var key="$"+rowKey(r)
            if(seen[key]===undefined){seen[key]=out.length;out.push(r)}
            else if(!out[seen[key]].arCard&&r.arCard)
                out[seen[key]]=Object.assign({},out[seen[key]],{arCard:r.arCard,arStatus:r.arStatus})
        }
        return out
    }
    function forRoute(r){
        var a=r==="home"?rows("continue").concat(rows("upNext")):rows(routeKeys[r]||"all")
        if(["home","upnext","continuing","coming","plan","hold"].indexOf(r)>=0)
            a=a.filter(function(c){return !includes("dropped",c)})
        return unique(a)
    }
    function percent(r){return Math.max(0,Math.min(100,Math.round(Number(r.progress)||0)))}
    function state(r){
        var tag=String(r.tag||"").toUpperCase(),p=percent(r)
        if(tag.indexOf("DROPPED")>=0||includes("dropped",r))return ["Dropped","#C98F93"]
        if(tag.indexOf("CAUGHT UP")>=0)return ["Caught up","#8E93A2"]
        if(tag.indexOf("COMING SOON")>=0||(route==="coming"&&r.release))return ["Upcoming","#8E93A2"]
        if(tag.indexOf("ON HOLD")>=0||includes("hold",r))return ["On hold","#CFB690"]
        if(tag.indexOf("PREMIERE")>=0)return ["Premiere","#9EC3EF"]
        if(tag.indexOf("NEW EPISODE")>=0)return ["New episode","#9EC3EF"]
        if(p===100)return ["Watched","#7DC8A0"]
        if(p>0)return ["In progress","#F7B464"]
        if(includes("completed",r))return ["Watched","#7DC8A0"]
        if(Number(r.remaining)>0)return ["Ready","#7DC8A0"]
        if(includes("plan",r))return ["Planned","#8E93A2"]
        return ["Local","#8E93A2"]
    }
    function eligibleAr(r){
        if(!(route==="home"||route==="upnext")||!r.arCard||!includes("upNext",r)||includes("dropped",r)||includes("hold",r))return false
        var a=r.arCard
        if(typeof arStatus!=="undefined"&&typeof arStatus.isWatchedTarget==="function"){
            arStatus.rev
            return !arStatus.isWatchedTarget(a.arPath||"",a.arQuery||({}))
        }
        return a.arWatched!==true
    }
    function subLabel(r){
        if(!eligibleAr(r))return "—"
        if(typeof r.arStatus==="string"&&r.arStatus)return r.arStatus.toLowerCase()==="unknown"?"Unknown":r.arStatus
        if(r.arStatus&&r.arStatus.statusLabel)return String(r.arStatus.statusLabel)
        return "Unknown"
    }
    function captureSubtitleSort(){
        // Explicit sort can inspect cached status only. Never request a check
        // for off-screen rows, and do not rebuild this on every badge update.
        var out=({}),a=forRoute(route),names={available:"Available",missing:"Not found",error:"Check failed",checking:"Checking",unknown:"Unknown"}
        for(var i=0;i<a.length;i++){
            var r=a[i],label=subLabel(r)
            if(eligibleAr(r)&&typeof arStatus!=="undefined"&&typeof arStatus.badgeTarget==="function"){
                var c=r.arCard,d=arStatus.badgeTarget(c.arPath||"",c.arQuery||({}))||({})
                label=names[String(d.state||"unknown")]||"Unknown"
            }
            out["$"+rowKey(r)]=label
        }
        subtitleSortSnapshot=out
    }
    function progressText(r){
        var tag=String(r.tag||"").toUpperCase(),p=percent(r)
        if(tag.indexOf("COMING SOON")>=0||tag.indexOf("CAUGHT UP")>=0||route==="coming")
            return r.release||"Date to be announced"
        return r.timeLeft||(p===100?"Watched":Number(r.remaining)>0?r.remaining+" episodes left":p>0?p+"% played":"Not started")
    }
    function sortValue(r,k){
        return k==="title"?String(r.title||""):k==="episode"?String(r.next||""):k==="progress"?percent(r):
            k==="status"?state(r)[0]:k==="subtitles"?(subtitleSortSnapshot["$"+rowKey(r)]||"—"):k==="rating"?Number(r.rating)||0:""
    }
    readonly property var currentRows:{
        var a=forRoute(route);if(sortField==="queue")return a
        var k=sortField,d=sortDescending
        return a.map(function(r,i){return {row:r,index:i,value:sortValue(r,k)}}).sort(function(a,b){
            var av=a.value,bv=b.value,n
            if(k==="rating"&&(!!av!==!!bv))return av?-1:1
            n=typeof av==="number"?av-bv:String(av).localeCompare(String(bv),undefined,{numeric:true,sensitivity:"base"})
            return (d?-n:n)||a.index-b.index
        }).map(function(x){return x.row})
    }
    readonly property var queueTabs:queueRoute?[["home","All queue"],["continuing","In progress"],["upnext","Up next"],["recent","Recently watched"]]:
        route==="library"||route==="local"?[["library","All titles"],["local","Found local"]]:[[route,"All titles"]]
    function chooseSort(k,descending){
        if(k==="subtitles")captureSubtitleSort()
        sortField=k;sortDescending=descending;list.contentY=0
    }
    function setSort(k){chooseSort(k,sortField===k?!sortDescending:(k==="rating"||k==="progress"))}
    function resetSubtitleSort(){
        if(sortField==="subtitles"){sortField="queue";sortDescending=false;subtitleSortSnapshot=({})}
    }
    function sortIndex(){for(var i=0;i<sorts.length;i++)if(sorts[i].key===sortField&&(sortField==="queue"||sorts[i].desc===sortDescending))return i;return 0}
    function artForKey(wanted){
        for(var i=0;i<currentRows.length;i++)if(rowKey(currentRows[i])===String(wanted)){
            var d=list.itemAtIndex(i)
            return d&&d.rowInView?d.artItem:null
        }
        return null
    }
    onRouteChanged:if(list){resetSubtitleSort();list.contentY=0;tableScroll.contentX=0}
    onFilterChanged:if(list){resetSubtitleSort();list.contentY=0}

    component Chip:Button {
        id:c
        property string label:""
        property string iconName:""
        property string count:""
        property bool chosen:false
        property bool railStyle:false
        property bool typeStyle:false
        height:railStyle?38:30
        width:Math.max(40,labelText.implicitWidth+(count!==""?countText.implicitWidth+6:0)+(iconName!==""?22:0)+(railStyle?22:20))
        padding:0;activeFocusOnTab:true
        Accessible.name:label+(count!==""?", "+count:"")
        contentItem:Item{
            Row{anchors.centerIn:parent;spacing:6
                Image{visible:c.iconName!=="";source:visible?"icons/"+c.iconName:"";width:16;height:16;opacity:c.chosen?1:0.7;anchors.verticalCenter:parent.verticalCenter}
                Text{id:labelText;text:c.label;color:c.chosen?(c.typeStyle?"#17120A":dash.accent):(c.hovered?dash.ink:dash.muted);font.pixelSize:12;font.weight:Font.DemiBold;anchors.verticalCenter:parent.verticalCenter}
                Text{id:countText;visible:c.count!=="";text:c.count;color:c.chosen?"#E4B078":"#777D89";font.pixelSize:10;anchors.verticalCenter:parent.verticalCenter}
            }
        }
        background:Rectangle{
            radius:c.railStyle?0:5;color:c.railStyle?(c.hovered?"#1C1D22":"transparent"):c.typeStyle&&c.chosen?dash.accent:c.chosen?"#373027":c.hovered?"#25262D":"#191B20"
            border.color:c.activeFocus?dash.accent:c.railStyle?"transparent":c.chosen?(c.typeStyle?dash.accent:"#6C4F2B"):"#30313A"
            Rectangle{visible:c.railStyle&&c.chosen;anchors.left:parent.left;anchors.right:parent.right;anchors.bottom:parent.bottom;height:2;color:dash.accent}
        }
    }
    component RailHeader:Item{
        id:rh;property string kicker:"";property string label:"";property string iconName:""
        height:45
        Column{anchors.left:parent.left;anchors.verticalCenter:parent.verticalCenter;spacing:3
            Text{text:rh.kicker.toUpperCase();color:"#9297A5";font.pixelSize:10;font.weight:Font.DemiBold;font.letterSpacing:.7}
            Text{text:rh.label;color:dash.ink;font.pixelSize:16;font.weight:Font.DemiBold}
        }
        Image{anchors.right:parent.right;anchors.verticalCenter:parent.verticalCenter;source:rh.iconName?"icons/"+rh.iconName:"";width:19;height:19;opacity:.65}
    }
    component RailRow:Button{
        id:rr;property var card:({});property bool schedule:false;property bool awaiting:false
        width:parent?parent.width:0;height:51;padding:0;activeFocusOnTab:true
        Accessible.name:"Open "+String(card.title||"");onClicked:dash.openRequested(card,railArt)
        background:Rectangle{radius:4;color:rr.hovered?"#22242B":"transparent";border.color:rr.activeFocus?dash.accent:"transparent"}
        contentItem:Item{
            Rectangle{id:railArt;x:0;anchors.verticalCenter:parent.verticalCenter;width:rr.schedule?62:47;height:rr.schedule?33:31;radius:4;clip:true;color:rr.schedule?"#29231D":"#292A31";border.color:rr.schedule?"#463A2C":"transparent"
                Text{visible:rr.schedule;anchors.fill:parent;anchors.margins:3;text:rr.card.release||"Awaiting date";color:"#EFBF89";font.pixelSize:10;wrapMode:Text.WordWrap;horizontalAlignment:Text.AlignHCenter;verticalAlignment:Text.AlignVCenter;maximumLineCount:2;elide:Text.ElideRight}
                Image{visible:!rr.schedule;anchors.fill:parent;asynchronous:true;source:visible&&rr.visible?(rr.card.wide||rr.card.art||""):"";sourceSize.width:Math.ceil(47*Screen.devicePixelRatio);fillMode:Image.PreserveAspectCrop}
            }
            Column{anchors.left:railArt.right;anchors.leftMargin:9;anchors.right:arrow.left;anchors.rightMargin:6;anchors.verticalCenter:parent.verticalCenter;spacing:4
                Text{width:parent.width;text:rr.card.title||"";color:"#E2E4EB";font.pixelSize:12;font.weight:Font.DemiBold;elide:Text.ElideRight}
                Text{width:parent.width;text:[rr.card.next,rr.schedule?rr.card.kind:rr.awaiting?(rr.card.release||"Awaiting date"):(rr.card.timeLeft||"Recently watched")].filter(Boolean).join(" · ");color:"#858A98";font.pixelSize:10;elide:Text.ElideRight}
            }
            Image{id:arrow;anchors.right:parent.right;anchors.verticalCenter:parent.verticalCenter;source:"icons/chevron.svg";width:13;height:13;opacity:.75}
        }
        Rectangle{visible:rr.schedule;anchors.left:parent.left;anchors.right:parent.right;anchors.top:parent.top;height:1;color:"#272930"}
    }
    ColumnLayout {
        anchors.fill:parent;anchors.leftMargin:dash.pad;anchors.rightMargin:dash.pad
        anchors.topMargin:dash.width<=690?13:22;anchors.bottomMargin:20;spacing:12
        Item {
            Layout.fillWidth:true;implicitHeight:dash.width<=690?104:63
            Column {
                id:heading;anchors.left:parent.left;anchors.top:parent.top;spacing:4
                Text{text:"CONTROL ROOM";color:"#D2A369";font.pixelSize:11;font.weight:Font.DemiBold;font.letterSpacing:1.2}
                Text{text:dash.routeNames[dash.route]||"Watch queue";color:dash.ink;font.pixelSize:dash.width<=690?24:28;font.weight:Font.DemiBold}
                Text{text:dash.route==="home"?"Episodes, progress and next actions in one place.":"Manage your "+(dash.routeNames[dash.route]||"titles").toLowerCase()+" as a compact list.";color:dash.muted;font.pixelSize:12;elide:Text.ElideRight;width:Math.min(implicitWidth,dash.width-2*dash.pad)}
            }
            Flow {
                width:dash.width<=690?parent.width:257;spacing:4
                anchors.right:parent.right
                y:dash.width<=690?heading.height+8:parent.height-height
                height:childrenRect.height
                Repeater{model:["All","Anime","Movies","TV Shows"]
                    Chip{label:modelData;chosen:dash.filter===modelData;typeStyle:true;onClicked:dash.filterRequested(modelData)}
                }
            }
        }
        Flickable {
            id:nav;Layout.fillWidth:true;Layout.preferredHeight:38
            clip:true;contentWidth:navRow.implicitWidth;contentHeight:38
            flickableDirection:Flickable.HorizontalFlick;boundsBehavior:Flickable.StopAtBounds
            Row {
                id:navRow;spacing:3
                Repeater{model:dash.navs
                    Chip{label:modelData[1];iconName:modelData[2];count:String(dash.forRoute(modelData[0]).length)
                        chosen:dash.route===modelData[0]||(modelData[0]==="home"&&dash.queueRoute);railStyle:true
                        objectName:"controlRoomNav-"+modelData[0];onClicked:dash.routeRequested(modelData[0])
                    }
                }
            }
        }
        Rectangle{Layout.fillWidth:true;Layout.preferredHeight:1;color:dash.line}
        Item {
            id:workspace
            Layout.fillWidth:true;Layout.fillHeight:true
            readonly property real railW:dash.wideRail?Math.max(258,width*.21):width
            readonly property real gap:dash.width<=1270?14:20
            Rectangle {
                id:tablePanel
                width:dash.wideRail?Math.max(0,workspace.width-workspace.railW-workspace.gap):workspace.width
                height:dash.wideRail||!rail.visible?workspace.height:Math.max(0,Math.floor((workspace.height-workspace.gap)*.64))
                color:"#141519";border.color:dash.line;radius:8;clip:true
                ColumnLayout {
                    anchors.fill:parent;anchors.margins:1;spacing:0
                    Rectangle {
                        id:toolbar
                        Layout.fillWidth:true;implicitHeight:(sideBySide?Math.max(toolbarFlow.implicitHeight,30):toolbarFlow.implicitHeight+37)+20;color:"#191B20"
                        readonly property bool sideBySide:width>=600
                        Flow {
                            id:toolbarFlow;x:10;y:10;width:Math.max(0,parent.width-20-(toolbar.sideBySide?170:0));spacing:4
                            Repeater{model:dash.queueTabs
                                Chip{label:modelData[1];count:String(dash.forRoute(modelData[0]).length);chosen:dash.route===modelData[0];objectName:"controlRoomTab-"+modelData[0];onClicked:dash.routeRequested(modelData[0])}
                            }
                        }
                        Row {
                            anchors.right:parent.right;anchors.rightMargin:11;y:toolbar.sideBySide?10:toolbarFlow.y+toolbarFlow.implicitHeight+7
                            spacing:8
                            Text{text:"Sort";color:dash.muted;font.pixelSize:11;anchors.verticalCenter:parent.verticalCenter}
                            ComboBox{
                                id:sortBox;objectName:"controlRoomSort";width:132;height:30
                                textRole:"label";model:dash.sorts;currentIndex:dash.sortIndex()
                                Accessible.name:"Sort titles"
                                onActivated:(i)=>{var s=dash.sorts[i];dash.chooseSort(s.key,s.desc)}
                                font.pixelSize:11
                                contentItem:Text{leftPadding:8;rightPadding:16;verticalAlignment:Text.AlignVCenter;text:sortBox.displayText;color:"#D2D4DD";font:sortBox.font;elide:Text.ElideRight}
                                background:Rectangle{radius:5;color:"#121318";border.color:sortBox.activeFocus?dash.accent:"#34363F"}
                            }
                        }
                    }
                    Rectangle {
                        Layout.fillWidth:true;Layout.preferredHeight:34;color:"#15161B"
                        Text{anchors.left:parent.left;anchors.leftMargin:12;anchors.verticalCenter:parent.verticalCenter;text:dash.currentRows.length+" "+(dash.currentRows.length===1?"title":"titles");color:"#D4D6DD";font.pixelSize:11;font.weight:Font.DemiBold}
                        Text{anchors.right:parent.right;anchors.rightMargin:12;anchors.verticalCenter:parent.verticalCenter;text:tablePanel.width>340?"Arabic subtitle status · My List only":"";color:"#808592";font.pixelSize:10}
                        Rectangle{anchors.bottom:parent.bottom;anchors.left:parent.left;anchors.right:parent.right;height:1;color:dash.line}
                    }
                    Flickable {
                        id:tableScroll
                        objectName:"controlRoomTableScroll"
                        Layout.fillWidth:true;Layout.fillHeight:true;clip:true
                        contentWidth:Math.max(width,760);contentHeight:height;flickableDirection:Flickable.HorizontalFlick
                        boundsBehavior:Flickable.StopAtBounds
                        ScrollBar.horizontal:ScrollBar{policy:tableScroll.contentWidth>tableScroll.width?ScrollBar.AsNeeded:ScrollBar.AlwaysOff}
                        Rectangle {
                            id:tableHead;width:tableScroll.contentWidth;height:34;color:"#1A1B20"
                            Row{anchors.fill:parent
                                Repeater{model:dash.columns
                                    Button{
                                        id:sortCol;width:tableHead.width*modelData.part;height:34;padding:0
                                        enabled:modelData.key!=="action";activeFocusOnTab:enabled
                                        objectName:"controlRoomHeader-"+modelData.key
                                        Accessible.name:"Sort by "+modelData.label;onClicked:dash.setSort(modelData.key)
                                        contentItem:Text{leftPadding:11;verticalAlignment:Text.AlignVCenter;color:dash.sortField===modelData.key?"#EEB477":"#9398A5";font.pixelSize:10;font.weight:Font.DemiBold;elide:Text.ElideRight;text:modelData.label.toUpperCase()+(modelData.key==="action"?"":dash.sortField===modelData.key?(dash.sortDescending?" ↓":" ↑"):" ↕")}
                                        background:Rectangle{color:sortCol.hovered?"#25262C":"transparent";border.color:sortCol.activeFocus?dash.accent:"transparent"}
                                    }
                                }
                            }
                            Rectangle{anchors.bottom:parent.bottom;anchors.left:parent.left;anchors.right:parent.right;height:1;color:"#33353D"}
                        }
                        ListView {
                            id:list;objectName:"controlRoomRows"
                            y:tableHead.height;width:tableHead.width
                            height:Math.max(0,tableScroll.height-y-(tableScroll.contentWidth>tableScroll.width?9:0))
                            clip:true;model:dash.currentRows;cacheBuffer:0;reuseItems:true
                            boundsBehavior:Flickable.StopAtBounds
                            ScrollBar.vertical:ScrollBar{policy:ScrollBar.AsNeeded}
                            delegate:Rectangle {
                                id:entry
                                required property var modelData
                                required property int index
                                readonly property var card:modelData
                                readonly property var st:dash.state(card)
                                readonly property bool arEligible:dash.eligibleAr(card)
                                property bool pooled:false
                                ListView.onPooled:pooled=true
                                ListView.onReused:pooled=false
                                property alias artItem:thumb
                                readonly property bool rowInView:!pooled&&visible&&dash.visible&&y+height>list.contentY&&y<list.contentY+list.height
                                width:list.width;height:48
                                objectName:"controlRoomRow-"+String(card.key||card.id||"")
                                color:rowHover.hovered?"#202229":index%2?"#16171B":"#141519"
                                HoverHandler{id:rowHover}
                                Rectangle{height:1;anchors.bottom:parent.bottom;anchors.left:parent.left;anchors.right:parent.right;color:"#25272E"}
                                Row {
                                    anchors.fill:parent
                                    Button {
                                        id:titleButton;width:entry.width*.25;height:entry.height;padding:0;activeFocusOnTab:true
                                        Accessible.name:"Open "+String(entry.card.title||"")
                                        onClicked:dash.openRequested(entry.card,thumb)
                                        background:Rectangle{color:"transparent";border.color:titleButton.activeFocus?dash.accent:"transparent"}
                                        contentItem:Item{
                                            Rectangle{id:thumb;x:10;anchors.verticalCenter:parent.verticalCenter;width:25;height:37;radius:3;clip:true;color:"#21242B"
                                                Image{anchors.fill:parent;source:entry.rowInView?entry.card.art||"":"";asynchronous:true;sourceSize.width:Math.ceil(25*Screen.devicePixelRatio);fillMode:Image.PreserveAspectCrop}
                                            }
                                            Column{anchors.left:thumb.right;anchors.leftMargin:10;anchors.right:parent.right;anchors.rightMargin:9;anchors.verticalCenter:parent.verticalCenter;spacing:3
                                                Text{width:parent.width;text:entry.card.title||"";color:titleButton.hovered?"#FFBD78":"#ECEEF2";font.pixelSize:12;font.weight:Font.DemiBold;elide:Text.ElideRight}
                                                Text{width:parent.width;text:[entry.card.kind==="TV Shows"?"TV":entry.card.kind==="Movies"?"Movie":entry.card.kind,entry.card.year].filter(Boolean).join(" · ");color:"#828795";font.pixelSize:10;elide:Text.ElideRight}
                                            }
                                        }
                                    }
                                    Item {
                                        width:entry.width*.13;height:entry.height
                                        Column{anchors.left:parent.left;anchors.right:parent.right;anchors.margins:11;anchors.verticalCenter:parent.verticalCenter;spacing:3
                                            Text{width:parent.width;text:entry.card.next||(entry.card.kind==="Movies"?"Movie":"—");color:"#D3D6DE";font.family:"Consolas";font.pixelSize:12;font.weight:Font.DemiBold;elide:Text.ElideRight}
                                            Text{width:parent.width;text:entry.card.kind==="Movies"?"Feature film":Number(entry.card.remaining)>0?"Next episode":"Series";color:"#828795";font.pixelSize:10;elide:Text.ElideRight}
                                        }
                                    }
                                    Item {
                                        width:entry.width*.17;height:entry.height
                                        Column{anchors.left:parent.left;anchors.right:parent.right;anchors.margins:11;anchors.verticalCenter:parent.verticalCenter;spacing:5
                                            Rectangle{width:Math.min(parent.width,170);height:4;radius:2;color:"#30323A";Rectangle{width:parent.width*dash.percent(entry.card)/100;height:4;radius:2;color:dash.accent}}
                                            Text{width:parent.width;text:dash.progressText(entry.card);color:"#9398A6";font.pixelSize:10;elide:Text.ElideRight}
                                        }
                                    }
                                    Item {
                                        width:entry.width*.14;height:entry.height
                                        Row{anchors.left:parent.left;anchors.right:parent.right;anchors.margins:11;anchors.verticalCenter:parent.verticalCenter;spacing:6
                                            Rectangle{width:6;height:6;radius:3;color:entry.st[1];anchors.verticalCenter:parent.verticalCenter}
                                            Text{width:Math.max(0,parent.width-12);text:entry.st[0];color:entry.st[1];font.pixelSize:11;elide:Text.ElideRight;anchors.verticalCenter:parent.verticalCenter}
                                        }
                                    }
                                    Item {
                                        id:subCell;width:entry.width*.14;height:entry.height
                                        readonly property bool columnVisible:x+width>tableScroll.contentX&&x<tableScroll.contentX+tableScroll.width
                                        Row{anchors.left:parent.left;anchors.right:parent.right;anchors.margins:8;anchors.verticalCenter:parent.verticalCenter;spacing:3
                                            Loader{
                                                id:badge;active:entry.arEligible&&!entry.pooled&&!!dash.arBadgeFactory;sourceComponent:dash.arBadgeFactory
                                                visible:active;width:active?26:0;height:26
                                                Binding{target:badge.item;property:"path";value:entry.card.arCard?entry.card.arCard.arPath||"":"";when:!!badge.item}
                                                Binding{target:badge.item;property:"query";value:entry.card.arCard?entry.card.arCard.arQuery||({}):({});when:!!badge.item}
                                                Binding{target:badge.item;property:"target";value:entry.card.arCard?entry.card.arCard.arTarget||entry.card.arCard.cap||"":"";when:!!badge.item}
                                                Binding{target:badge.item;property:"requestInView";value:entry.arEligible&&entry.rowInView&&subCell.columnVisible;when:!!badge.item}
                                            }
                                            Text{width:Math.max(0,parent.width-badge.width-parent.spacing);anchors.verticalCenter:parent.verticalCenter;text:badge.item&&badge.item.statusLabel?badge.item.statusLabel:dash.subLabel(entry.card);color:badge.item&&badge.item.statusColor?badge.item.statusColor:"#8E93A2";font.pixelSize:11;elide:Text.ElideRight}
                                        }
                                    }
                                    Item{
                                        width:entry.width*.07;height:entry.height
                                        Row{anchors.centerIn:parent;spacing:4
                                            Text{visible:Number(entry.card.rating)>0;text:"★";color:"#D7A35E";font.pixelSize:12}
                                            Text{text:Number(entry.card.rating)>0?String(entry.card.rating):"—";color:"#D7DAE2";font.pixelSize:12}
                                        }
                                    }
                                    Item {
                                        width:entry.width*.10;height:entry.height
                                        Button{
                                            id:actionBtn;anchors.centerIn:parent;width:Math.max(30,parent.width-12);height:28;padding:0
                                            objectName:"controlRoomAction-"+String(entry.card.key||entry.card.id||"")
                                            property bool playable:entry.card.canPlay===true
                                            Accessible.name:(playable?(dash.percent(entry.card)>0&&dash.percent(entry.card)<100?"Resume ":"Play "):"Open details for ")+String(entry.card.title||"")
                                            onClicked:{if(playable)dash.playRequested(entry.card,thumb);else dash.openRequested(entry.card,thumb)}
                                            contentItem:Text{horizontalAlignment:Text.AlignHCenter;verticalAlignment:Text.AlignVCenter;text:actionBtn.playable?(dash.percent(entry.card)>0&&dash.percent(entry.card)<100?"▶ Resume":"▶ Play"):"Details ›";color:actionBtn.playable?"#F6B875":"#A8AEB9";font.pixelSize:11;font.weight:Font.DemiBold;elide:Text.ElideRight}
                                            background:Rectangle{radius:5;color:actionBtn.playable?(actionBtn.hovered?"#5B3B20":"#35291C"):(actionBtn.hovered?"#2B2E37":"#1B1D23");border.color:actionBtn.activeFocus?dash.accent:actionBtn.playable?"#5A4024":"#363943"}
                                        }
                                    }
                                }
                            }
                        }
                        Text{visible:dash.currentRows.length===0;x:12;y:tableHead.height+24;text:"No titles match this view.";color:dash.muted;font.pixelSize:12}
                    }
                    Rectangle{
                        Layout.fillWidth:true;Layout.preferredHeight:34;color:"#17181D"
                        Text{anchors.left:parent.left;anchors.leftMargin:12;anchors.verticalCenter:parent.verticalCenter;text:"✓ Library";color:"#80A994";font.pixelSize:11}
                        Text{anchors.right:parent.right;anchors.rightMargin:12;anchors.verticalCenter:parent.verticalCenter;text:tablePanel.width>245?"Use the title to open details.":"";color:"#858A97";font.pixelSize:11}
                    }
                }
            }
            Flickable {
                id:rail;objectName:"controlRoomSchedule"
                visible:dash.wideRail||(dash.width>690&&workspace.height>=260)
                x:dash.wideRail?tablePanel.width+workspace.gap:0
                y:dash.wideRail?0:tablePanel.height+workspace.gap
                width:workspace.railW;height:dash.wideRail?workspace.height:Math.max(0,workspace.height-y)
                clip:true;contentWidth:width;contentHeight:railContent.height;boundsBehavior:Flickable.StopAtBounds
                ScrollBar.vertical:ScrollBar{policy:ScrollBar.AsNeeded}
                Column{
                    id:railContent;width:Math.max(0,rail.width-5);spacing:14
                    Rectangle{
                        width:parent.width;height:scheduleColumn.implicitHeight+24;radius:8;color:"#141519";border.color:dash.line
                        Column{
                            id:scheduleColumn;x:12;y:10;width:Math.max(0,parent.width-24);spacing:3
                            RailHeader{width:parent.width;kicker:"Release calendar";label:"Schedule";iconName:"calendar.svg"}
                            Repeater{model:dash.scheduleDated;RailRow{card:modelData;schedule:true}}
                            Rectangle{visible:dash.scheduleUnknown.length>0;width:parent.width;height:1;color:dash.line}
                            Text{visible:dash.scheduleUnknown.length>0;text:"DATE TO BE ANNOUNCED";color:"#9A9EAB";font.pixelSize:10;font.weight:Font.DemiBold;topPadding:7;bottomPadding:3}
                            Repeater{model:dash.scheduleUnknown;RailRow{card:modelData;awaiting:true}}
                            Text{visible:dash.rows("coming").length===0;text:"No scheduled releases.";color:"#828795";font.pixelSize:11;topPadding:8;bottomPadding:8}
                            Button{id:fullSchedule;width:parent.width;height:30;padding:0;Accessible.name:"Full schedule";onClicked:dash.routeRequested("coming")
                                contentItem:Text{text:"Full schedule  ›";color:"#DCA86E";font.pixelSize:11;font.weight:Font.DemiBold;verticalAlignment:Text.AlignVCenter}
                                background:Rectangle{color:fullSchedule.hovered?"#22242B":"transparent";border.color:fullSchedule.activeFocus?dash.accent:"transparent"}
                            }
                        }
                    }
                    Rectangle{
                        width:parent.width;height:historyColumn.implicitHeight+24;radius:8;color:"#141519";border.color:dash.line
                        Column{
                            id:historyColumn;x:12;y:10;width:Math.max(0,parent.width-24);spacing:3
                            RailHeader{width:parent.width;kicker:"History";label:"Recently watched";iconName:"clock.svg"}
                            Repeater{model:dash.rows("recent");RailRow{card:modelData}}
                            Text{visible:dash.rows("recent").length===0;text:"No recent titles.";color:"#828795";font.pixelSize:11;topPadding:8;bottomPadding:8}
                        }
                    }
                }
            }
        }
    }
}
