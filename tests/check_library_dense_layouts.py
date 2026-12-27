"""Native component-level synthetic regression; no account, provider, media or app profile."""
import os
import pathlib
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
from PySide6.QtCore import QByteArray, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine, QJSValue
from PySide6.QtQuick import QQuickWindow
from PySide6.QtTest import QTest


def variant(x):
    return x.toVariant() if isinstance(x, QJSValue) else x


def tree(item):
    yield item
    for child in item.childItems():
        yield from tree(child)


def visible_named(root, name, prefix=False):
    return [x for x in tree(root) if x.isVisible() and
            (x.objectName().startswith(name) if prefix else x.objectName() == name)]


def item(root, name):
    result = visible_named(root, name)
    assert len(result) == 1, (name, len(result))
    return result[0]


def click(window, target):
    p = target.mapToScene(QPointF(target.width()/2, target.height()/2))
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(round(p.x()), round(p.y())))
    QTest.qWait(50)


def row(key, title, kind="TV Shows", progress=0, **extra):
    return dict(key=key,id=key,title=title,kind=kind,year=2024,rating=8.2,
                next="S01E02",remaining=2,progress=progress,timeLeft="",tag="",
                release="",description="",art="",wide="",canPlay=False,
                source="fixture",raw={},arCard=None,**{}) | extra


def fixtures():
    resume = row("local-resume","Zulu resume",progress=63,canPlay=True)
    up = row("next","Alpha queue",arCard={"arPath":"","arQuery":{"title":"Alpha queue",
             "kind":"episode","season":1,"episode":2},"arTarget":"S01E02","arWatched":False},
             arStatus="Available")
    watched = row("watched","Beta watched",arCard={"arPath":"","arQuery":{"title":"Beta watched",
                  "kind":"episode","season":1,"episode":1},"arTarget":"S01E01","arWatched":True})
    dropped = row("drop","Dropped anime","Anime",tag="DROPPED")
    hold = row("hold","On hold","Anime",tag="ON HOLD")
    coming = row("future","Coming soon",tag="COMING SOON",release="January 10")
    recent = row("old","Recently watched",progress=100)
    filler = [row("title-%04d"%i,"Synthetic title %04d"%i) for i in range(900)]
    return dict(continue_=[resume],upNext=[up,watched],coming=[coming],plan=[],
                hold=[hold],dropped=[dropped],recent=[recent],added=[up],
                completed=[recent],local=[resume],all=[resume,up,watched,dropped,hold,coming,recent]+filler)


def main():
    app = QGuiApplication([])
    # The Windows offscreen plugin does not always enumerate the system font.
    font = pathlib.Path(os.environ.get("WINDIR","C:/Windows"))/"Fonts"/"segoeui.ttf"
    if font.is_file():
        QFontDatabase.addApplicationFont(str(font))
        app.setFont(QFont("Segoe UI",10))
    engine = QQmlEngine()
    warnings = []
    engine.warnings.connect(lambda errors:warnings.extend(e.toString() for e in errors))
    factory = QQmlComponent(engine)
    factory.setData(QByteArray(b'''import QtQuick
Item {
    objectName: "denseTestBadge"
    property string path: ""
    property var query: ({})
    property string target: ""
    property bool requestInView: false
    property string statusLabel: "Available"
    property color statusColor: "#7FE3B2"
}
'''), QUrl())
    assert factory.isReady(),[e.toString() for e in factory.errors()]
    shelves = fixtures()
    shelves["continue"] = shelves.pop("continue_")
    qml = pathlib.Path(__file__).resolve().parents[1]/"qml"
    checks = 0
    for name in ("LibraryDashboard","LibraryGallery"):
        component = QQmlComponent(engine,QUrl.fromLocalFile(str(qml/(name+".qml"))))
        assert component.isReady(),[e.toString() for e in component.errors()]
        root = component.createWithInitialProperties(dict(width=1440,height=820,shelves=shelves,arBadgeFactory=factory))
        assert root is not None,[e.toString() for e in component.errors()]
        win = QQuickWindow()
        win.setColor(QColor("#0F0F12"))
        win.resize(1440,820)
        root.setParentItem(win.contentItem())
        win.show()
        QTest.qWait(100)
        opened=[]; played=[]; filtered=[]
        root.routeRequested.connect(lambda r:root.setProperty("route",r))
        root.filterRequested.connect(lambda f:filtered.append(f))
        root.openRequested.connect(lambda c,o:opened.append((variant(c),o)))
        root.playRequested.connect(lambda c,o:played.append((variant(c),o)))
        def model():
            return variant(root.property("currentRows" if name=="LibraryDashboard" else "currentCards"))
        if name=="LibraryDashboard":
            assert [x["key"] for x in model()]==["local-resume","next","watched"]
            assert len(visible_named(root,"denseTestBadge"))==1
            click(win,item(root,"controlRoomHeader-title"))
            assert [x["key"] for x in model()]==["next","watched","local-resume"]
            click(win,item(root,"controlRoomHeader-title"))
            assert [x["key"] for x in model()]==["local-resume","watched","next"]
            click(win,item(root,"controlRoomAction-local-resume"))
            assert played and played[-1][0]["key"]=="local-resume" and played[-1][1] is not None
            click(win,item(root,"controlRoomNav-dropped"))
            assert root.property("route")=="dropped" and [x["key"] for x in model()]==["drop"]
            assert not visible_named(root,"denseTestBadge")
            click(win,item(root,"controlRoomAction-drop"))
            assert opened and opened[-1][0]["key"]=="drop"
            root.setProperty("route","library"); QTest.qWait(50)
            assert len(model())==907
            assert len(visible_named(root,"controlRoomRow-",True))<40
            checks+=9
            scroll="controlRoomRows"
        else:
            assert len(model())==907 and not visible_named(root,"denseTestBadge")
            assert len(visible_named(root,"posterWallCard-",True))<70
            click(win,item(root,"posterWallStatus-upnext"))
            assert [x["key"] for x in model()]==["next","watched"]
            assert len(visible_named(root,"denseTestBadge"))==1
            click(win,item(root,"posterWallStatus-dropped"))
            assert [x["key"] for x in model()]==["drop"] and not visible_named(root,"denseTestBadge")
            click(win,item(root,"posterWallOpen"))
            assert opened and opened[-1][0]["key"]=="drop"
            click(win,item(root,"posterWallType-Anime"))
            assert filtered==["Anime"]
            checks+=7
            scroll="posterWallGrid"
        for width,height in [(1440,820),(760,640),(320,600)]:
            root.setProperty("width",width); root.setProperty("height",height)
            win.resize(width,height);QTest.qWait(60)
            s=item(root,scroll)
            assert s.width()>0 and s.height()>25,(name,width,s.width(),s.height())
            checks+=1
        win.close();root.setParentItem(None);root.deleteLater();QTest.qWait(30)
    bad=[w for w in warnings if any(s in w for s in ("ReferenceError","TypeError","Binding loop","Unable to assign"))]
    assert not bad,bad
    print(f"{checks} native dense-layout regression checks passed; {len(warnings)} QML warnings.")


if __name__=="__main__":
    main()
