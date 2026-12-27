import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

// Native virtualized poster wall. The Hub supplies existing cached rows;
// switching status or view never issues a provider request.
Item {
    id: wall
    objectName:"libraryGallery"
    property var shelves:({})
    property string route:"home"
    property string filter:"All"
    property color accent:"#F59A23"
    property string motion:"full"
    property bool sidebarCollapsed:false
    property Component arBadgeFactory:null
    property alias contentY:grid.contentY
    signal routeRequested(string route)
    signal filterRequested(string filter)
    signal openRequested(var card,var origin)
    signal playRequested(var card,var origin)
    signal collapseRequested()
    readonly property color ink:"#F2F2F4"
    readonly property color muted:"#92929E"
    readonly property color line:"#292930"
    readonly property real inset:Math.max(12,Math.min(28,width*.016))
    readonly property real gap:Math.max(10,Math.min(19,width*.0115))
    readonly property real minCard:width>=1750?151:width<=520?112:width<=860?120:146
    readonly property var statuses:[
        ["home","All","all"],["continuing","Continue watching","continue"],["upnext","My list","upNext"],
        ["coming","Airing next","coming"],["plan","Plan to watch","plan"],["hold","On hold","hold"],
        ["dropped","Dropped","dropped"],["recent","Recently watched","recent"],["added","Recently added","added"],
        ["completed","Completed","completed"],["local","Local library","local"]]
    readonly property var routeKeys:({home:"all",library:"local",local:"local",continuing:"continue",
        upnext:"upNext",recent:"recent",added:"added",coming:"coming",plan:"plan",hold:"hold",dropped:"dropped",completed:"completed"})
    readonly property var order:["continue","upNext","coming","plan","hold","dropped","recent","added","completed","local","all"]
    readonly property string current:routeKeys[route]||"all"
    function key(r){return String(r.key||String(r.source||"")+":"+String(r.id||""))}
    function rawRows(k){return (shelves&&shelves[k])||[]}
    readonly property var droppedKeys:{
        var a=rawRows("dropped"),out=({})
        for(var i=0;i<a.length;i++)out["$"+key(a[i])]=true
        return out
    }
    function isDropped(r){return String(r.tag||"").toUpperCase().indexOf("DROPPED")>=0||!!droppedKeys["$"+key(r)]}
    function rows(k){
        var a=rawRows(k)
        return ["continue","upNext","coming","plan","hold","completed"].indexOf(k)>=0?a.filter(function(r){return !isDropped(r)}):a
    }
    function unique(a){
        var seen=({}),out=[]
        for(var i=0;i<a.length;i++){
            var r=a[i];if(!r)continue
            var k="$"+key(r)
            if(seen[k]===undefined){seen[k]=out.length;out.push(r)}
            else if(!out[seen[k]].arCard&&r.arCard)
                out[seen[k]]=Object.assign({},out[seen[k]],{arCard:r.arCard,arStatus:r.arStatus})
        }
        return out
    }
    readonly property var memberships:{
        var m=({})
        for(var i=0;i<order.length;i++){
            var k=order[i],a=rows(k)
            for(var j=0;j<a.length;j++){
                var rk="$"+key(a[j]);if(!m[rk])m[rk]=({})
                m[rk][k]=true
            }
        }
        return m
    }
    function member(r,k){var m=memberships["$"+key(r)];return !!(m&&m[k])}
    readonly property var allCards:{
        var a=[]
        for(var i=0;i<order.length;i++)a=a.concat(rows(order[i]))
        return unique(a)
    }
    readonly property var currentCards:current==="all"?allCards:unique(rows(current))
    function count(k){return k==="all"?allCards.length:unique(rows(k)).length}
    function percent(r){return Math.max(0,Math.min(100,Math.round(Number(r.progress)||0)))}
    function status(r){
        var tag=String(r.tag||"").toUpperCase()
        if(isDropped(r))return ["Dropped","#D68C92",false]
        if(tag.indexOf("PREMIERE")>=0)return ["Premiere",accent,true]
        if(tag.indexOf("NEW EPISODE")>=0)return ["New episode",accent,true]
        if(tag.indexOf("COMING SOON")>=0)return ["Coming soon","#89BCF7",false]
        if(tag.indexOf("CAUGHT UP")>=0)return ["Caught up","#78C4A1",false]
        if(member(r,"continue"))return ["In progress",accent,false]
        if(tag.indexOf("ON HOLD")>=0||member(r,"hold"))return ["On hold","#C8ADDF",false]
        if(member(r,"upNext"))return ["My list",accent,false]
        if(member(r,"plan"))return ["Planned","#A1A5AD",false]
        if(member(r,"completed"))return ["Completed","#78C4A1",false]
        if(member(r,"recent"))return ["Recently watched","#A1A5AD",false]
        if(member(r,"added"))return ["Recently added","#A1A5AD",false]
        if(member(r,"coming"))return ["Airing next","#89BCF7",false]
        return ["Local","#A1A5AD",false]
    }
    function arEligible(r){
        if(current!=="upNext"||!r.arCard||isDropped(r)||member(r,"hold"))return false
        var a=r.arCard
        if(typeof arStatus!=="undefined"&&typeof arStatus.isWatchedTarget==="function"){
            arStatus.rev
            return !arStatus.isWatchedTarget(a.arPath||"",a.arQuery||({}))
        }
        return a.arWatched!==true
    }
    function artForKey(wanted){
        for(var i=0;i<currentCards.length;i++)if(key(currentCards[i])===String(wanted)){
            var d=grid.itemAtIndex(i)
            return d&&d.cardInView?d.artItem:null
        }
        return null
    }
    onRouteChanged:if(grid)grid.contentY=0
    onFilterChanged:if(grid)grid.contentY=0

    component Chip:Button{
        id:c
        property string label:""
        property string countText:""
        property bool chosen:false
        property bool typeStyle:false
        height:30
        width:Math.max(36,labelT.implicitWidth+(countText!==""?nT.implicitWidth+6:0)+18)
        padding:0;activeFocusOnTab:true
        Accessible.name:label+(countText!==""?", "+countText:"")
        contentItem:Item{
            Row{anchors.centerIn:parent;spacing:6
                Text{id:labelT;text:c.label;color:c.chosen?(c.typeStyle?"#19130A":wall.accent):(c.hovered?wall.ink:wall.muted);font.pixelSize:wall.width<=860?11:11.5;font.weight:Font.DemiBold;anchors.verticalCenter:parent.verticalCenter}
                Text{id:nT;visible:c.countText!=="";text:c.countText;color:c.chosen?wall.accent:wall.muted;font.pixelSize:10;anchors.verticalCenter:parent.verticalCenter}
            }
        }
        background:Rectangle{
            radius:6;color:c.chosen?(c.typeStyle?wall.accent:"#211C16"):c.hovered?"#1A1A20":c.typeStyle?"#19191F":"transparent"
            border.color:c.activeFocus?wall.accent:c.chosen?(c.typeStyle?wall.accent:"#624520"):c.typeStyle?"#303038":"transparent"
        }
    }

    ColumnLayout{
        anchors.fill:parent;anchors.leftMargin:wall.inset;anchors.rightMargin:wall.inset
        anchors.topMargin:wall.width<=520?13:17;anchors.bottomMargin:20;spacing:10
        Item{
            Layout.fillWidth:true;implicitHeight:wall.width<=580?65:30
            Row{anchors.left:parent.left;anchors.top:parent.top;spacing:9
                Text{text:"Library";color:wall.ink;font.pixelSize:wall.width<=520?17:19;font.weight:Font.Bold}
                Text{text:wall.currentCards.length+" "+(wall.currentCards.length===1?"title":"titles");color:wall.muted;font.pixelSize:11;anchors.baseline:parent.children[0].baseline}
            }
            Flow{
                anchors.right:parent.right;y:wall.width<=580?34:0;width:wall.width<=580?parent.width:257;spacing:4;height:childrenRect.height
                Repeater{model:["All","Anime","Movies","TV Shows"]
                    Chip{label:modelData;chosen:wall.filter===modelData;typeStyle:true;objectName:"posterWallType-"+modelData;onClicked:wall.filterRequested(modelData)}
                }
            }
        }
        Flow{
            id:statusFlow;Layout.fillWidth:true;spacing:4
            Repeater{model:wall.statuses
                Chip{label:modelData[1];countText:String(wall.count(modelData[2]));chosen:wall.current===modelData[2]
                    objectName:"posterWallStatus-"+modelData[0];onClicked:wall.routeRequested(modelData[0])}
            }
        }
        Rectangle{Layout.fillWidth:true;Layout.preferredHeight:1;color:wall.line}
        Item{
            Layout.fillWidth:true;Layout.fillHeight:true
            GridView{
                id:grid
                objectName:"posterWallGrid"
                anchors.fill:parent;clip:true
                readonly property int columnCount:Math.max(1,Math.floor((width+wall.gap)/(wall.minCard+wall.gap)))
                readonly property real cardW:Math.max(1,width/columnCount-wall.gap)
                cellWidth:width/columnCount
                cellHeight:cardW*1.5+43+wall.gap
                model:wall.currentCards
                cacheBuffer:0;reuseItems:true;boundsBehavior:Flickable.StopAtBounds
                ScrollBar.vertical:ScrollBar{policy:ScrollBar.AsNeeded}
                delegate:Item{
                    id:tile
                    required property var modelData
                    required property int index
                    readonly property var card:modelData
                    readonly property var tag:wall.status(card)
                    readonly property real progress:wall.percent(card)
                    readonly property bool inProgress:wall.member(card,"continue")&&progress>0&&progress<100
                    readonly property bool hasCount:wall.member(card,"upNext")&&!wall.isDropped(card)&&Number(card.remaining)>0
                    readonly property bool waiting:String(card.tag||"").toUpperCase().indexOf("COMING SOON")>=0||String(card.tag||"").toUpperCase().indexOf("CAUGHT UP")>=0
                    readonly property bool hasBadge:wall.arEligible(card)
                    property bool pooled:false
                    GridView.onPooled:pooled=true
                    GridView.onReused:pooled=false
                    readonly property bool cardInView:!pooled&&wall.visible&&visible&&y+height>grid.contentY&&y<grid.contentY+grid.height
                    property alias artItem:art
                    width:grid.cellWidth;height:grid.cellHeight
                    objectName:"posterWallCard-"+String(card.key||card.id||"")
                    HoverHandler{id:cardHover}
                    Rectangle{
                        id:art;objectName:"posterWallArt"
                        width:grid.cardW;height:width*1.5;radius:6;clip:true
                        color:"#1A1A20";border.color:cardHover.hovered||openBtn.activeFocus?wall.accent:wall.line
                        Text{anchors.fill:parent;anchors.margins:10;visible:posterImg.status!==Image.Ready;text:String(tile.card.title||"");font.pixelSize:Math.max(12,parent.width*.10);font.weight:Font.DemiBold;color:"#D8D8DF";wrapMode:Text.WordWrap;maximumLineCount:4;elide:Text.ElideRight}
                        Image{id:posterImg;anchors.fill:parent;anchors.margins:1;source:tile.cardInView?(tile.card.art||""):"";asynchronous:true;fillMode:Image.PreserveAspectCrop;sourceSize.width:Math.ceil(art.width*Screen.devicePixelRatio);cache:true}
                        Rectangle{
                            anchors.fill:parent
                            opacity:cardHover.hovered||openBtn.activeFocus||playBtn.activeFocus?1:0
                            gradient:Gradient{GradientStop{position:0;color:"#30101116"}GradientStop{position:.43;color:"#99101116"}GradientStop{position:1;color:"#F2101116"}}
                            Behavior on opacity{enabled:wall.motion!=="off";NumberAnimation{duration:wall.motion==="full"?160:70}}
                            Column{
                                anchors.left:parent.left;anchors.right:parent.right;anchors.bottom:parent.bottom
                                anchors.leftMargin:10;anchors.rightMargin:10;anchors.bottomMargin:48;spacing:5
                                Text{width:parent.width;text:tile.card.title||"";color:"white";font.pixelSize:wall.width<=860?12:14;font.weight:Font.Bold;wrapMode:Text.WordWrap;maximumLineCount:3;elide:Text.ElideRight}
                                Text{width:parent.width;text:[tile.card.kind,tile.card.year].filter(Boolean).join(" · ");color:"#D5D6DB";font.pixelSize:11;elide:Text.ElideRight}
                                Text{visible:Number(tile.card.rating)>0;text:"★ "+String(tile.card.rating||"");color:"#F3B86D";font.pixelSize:11}
                                Text{width:parent.width;text:tile.inProgress?(Math.round(tile.progress)+"% watched"+(tile.card.timeLeft?" · "+tile.card.timeLeft:"")):tile.waiting?(tile.card.release||"Date to be announced"):tile.hasCount?tile.card.remaining+" unwatched":"View details";color:"#D5D6DB";font.pixelSize:11;maximumLineCount:2;wrapMode:Text.WordWrap;elide:Text.ElideRight}
                                Text{text:"View details ›";color:wall.accent;font.pixelSize:11;font.weight:Font.DemiBold}
                            }
                        }
                        Button{
                            id:openBtn;objectName:"posterWallOpen"
                            anchors.fill:parent;padding:0;activeFocusOnTab:true
                            Accessible.name:"Open "+String(tile.card.title||"")+", "+tile.tag[0]
                            onClicked:wall.openRequested(tile.card,art)
                            background:Rectangle{color:"transparent";border.color:openBtn.activeFocus?wall.accent:"transparent";radius:6}
                            contentItem:Item{}
                        }
                        Rectangle{
                            x:7;y:7;height:18
                            width:Math.min(art.width-(tile.hasCount?40:14),tagRow.implicitWidth+12)
                            radius:4;color:tile.tag[2]?wall.accent:"#D916171B";clip:true
                            Row{id:tagRow;anchors.left:parent.left;anchors.leftMargin:6;anchors.verticalCenter:parent.verticalCenter;spacing:4
                                Rectangle{width:5;height:5;radius:2.5;color:tile.tag[2]?"#17120B":tile.tag[1];anchors.verticalCenter:parent.verticalCenter}
                                Text{text:tile.tag[0];color:tile.tag[2]?"#17120B":"#F3F3F5";font.pixelSize:9;font.weight:Font.DemiBold;anchors.verticalCenter:parent.verticalCenter}
                            }
                        }
                        Rectangle{
                            visible:tile.hasCount;anchors.right:parent.right;anchors.top:parent.top;anchors.margins:7
                            width:Math.max(21,nText.implicitWidth+10);height:18;radius:4;color:"#ED4851"
                            Text{id:nText;anchors.centerIn:parent;text:tile.card.remaining||"";color:"white";font.pixelSize:10;font.weight:Font.Bold}
                        }
                        Rectangle{
                            visible:tile.inProgress;anchors.bottom:parent.bottom;anchors.left:parent.left;anchors.right:parent.right;height:4;color:"#D414151C"
                            Rectangle{width:parent.width*tile.progress/100;height:4;color:wall.accent}
                        }
                        Button{
                            id:playBtn;objectName:"posterWallPlay"
                            visible:tile.card.canPlay===true&&!tile.waiting
                            anchors.right:parent.right;anchors.bottom:parent.bottom;anchors.rightMargin:9;anchors.bottomMargin:10
                            width:28;height:28;padding:0;activeFocusOnTab:visible
                            Accessible.name:(tile.inProgress?"Resume ":"Play ")+String(tile.card.title||"")
                            onClicked:wall.playRequested(tile.card,art)
                            background:Rectangle{radius:14;color:cardHover.hovered||playBtn.activeFocus?wall.accent:"#E0141519";border.color:cardHover.hovered||playBtn.activeFocus?wall.accent:"#42FFFFFF"}
                            contentItem:Item{Image{anchors.centerIn:parent;width:14;height:14;source:cardHover.hovered||playBtn.activeFocus?"icons/play_dark.svg":"icons/play_small.svg"}}
                        }
                        Loader{
                            id:badge;active:tile.hasBadge&&!tile.pooled&&!!wall.arBadgeFactory;sourceComponent:wall.arBadgeFactory
                            anchors.left:parent.left;anchors.bottom:parent.bottom;anchors.leftMargin:7;anchors.bottomMargin:8;width:26;height:26
                            Binding{target:badge.item;property:"path";value:tile.card.arCard?tile.card.arCard.arPath||"":"";when:!!badge.item}
                            Binding{target:badge.item;property:"query";value:tile.card.arCard?tile.card.arCard.arQuery||({}):({});when:!!badge.item}
                            Binding{target:badge.item;property:"target";value:tile.card.arCard?tile.card.arCard.arTarget||tile.card.arCard.cap||"":"";when:!!badge.item}
                            Binding{target:badge.item;property:"requestInView";value:tile.hasBadge&&tile.cardInView;when:!!badge.item}
                        }
                    }
                    Button{
                        id:caption;anchors.top:art.bottom;anchors.topMargin:5;width:art.width;height:18;padding:0;activeFocusOnTab:false
                        onClicked:wall.openRequested(tile.card,art)
                        contentItem:Text{text:tile.card.title||"";color:caption.hovered?wall.accent:wall.ink;font.pixelSize:12;font.weight:Font.DemiBold;elide:Text.ElideRight;verticalAlignment:Text.AlignVCenter}
                        background:Item{}
                    }
                    Item{
                        anchors.top:caption.bottom;width:art.width;height:16
                        Text{anchors.left:parent.left;anchors.right:percentText.left;anchors.rightMargin:4;anchors.verticalCenter:parent.verticalCenter;text:tile.waiting?(tile.card.release||"Date to be announced"):tile.card.next||tile.card.kind||"";color:wall.muted;font.pixelSize:11;elide:Text.ElideRight}
                        Text{id:percentText;visible:tile.inProgress;anchors.right:parent.right;anchors.verticalCenter:parent.verticalCenter;text:tile.inProgress?Math.round(tile.progress)+"%":"";color:wall.accent;font.pixelSize:10}
                    }
                }
            }
            Column{
                visible:wall.currentCards.length===0;anchors.horizontalCenter:parent.horizontalCenter;y:65;spacing:12
                Image{anchors.horizontalCenter:parent.horizontalCenter;width:24;height:24;source:"icons/library.svg";opacity:.6}
                Text{anchors.horizontalCenter:parent.horizontalCenter;text:"No matching titles";color:wall.ink;font.pixelSize:18;font.weight:Font.DemiBold}
                Text{anchors.horizontalCenter:parent.horizontalCenter;text:"Choose another status or category.";color:wall.muted;font.pixelSize:13}
                Chip{anchors.horizontalCenter:parent.horizontalCenter;label:"Show all titles";onClicked:wall.routeRequested("home")}
            }
        }
    }
}
