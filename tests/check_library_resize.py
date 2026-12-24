"""Native Window resize checks for Library header, filters, details and episode rows.

Run using the app's normal Python/libmpv:
    python -B tests/check_library_resize.py [--one-window] [--screen NAME] [--lib-dir PATH]
The Library/profile/account data are synthetic and temporary. No real mouse inputs.
"""
import argparse
from itertools import combinations
import json
import os
from pathlib import Path
import sys
import tempfile

from PySide6.QtCore import QPointF, QTimer
from PySide6.QtQml import QQmlExpression, qmlContext
from PySide6.QtQuick import QQuickItem
from check_playback_resize import native_resize


def walk(item):
    yield item
    for child in item.childItems():
        yield from walk(child)


def find(item, name):
    value = next((x for x in walk(item) if x.objectName() == name), None)
    assert value is not None, name
    return value


def assign(item, code):
    expr = QQmlExpression(qmlContext(item), item, code)
    expr.evaluate()
    assert not expr.hasError(), expr.error().toString()


def check_children(container, children=None):
    children = container.childItems() if children is None else children
    boxes = []
    for item in children:
        if not item.isVisible() or item.width() <= 0 or item.height() <= 0:
            continue
        p = item.mapToItem(container, QPointF(0, 0))
        x, y = p.x(), p.y()
        right, bottom = x + item.width(), y + item.height()
        name = item.objectName() or item.metaObject().className()
        assert x >= -0.5 and right <= container.width() + 0.5, ("horizontal overflow", name, x, right, container.width())
        assert y >= -0.5 and bottom <= container.height() + 0.5, ("vertical overflow", name, y, bottom, container.height())
        boxes.append((name, x, y, right, bottom))
    for a, b in combinations(boxes, 2):
        assert min(a[3], b[3]) - max(a[1], b[1]) <= 0.5 or min(a[4], b[4]) - max(a[2], b[2]) <= 0.5, ("overlap", a, b)


def verify(root, host, hub, case):
    view, zoom, width, height, edge = case
    assert root.size() == host.size()
    assert abs(root.width() - width) <= 1 and abs(root.height() - height) <= 1
    assert hub.isVisible()
    header = find(hub, "libraryHeader")
    actions = find(hub, "libraryHeaderActions")
    title = find(hub, "libraryBackTitle" if view == "show" else "libraryHomeTitle")
    check_children(header, [title, find(hub, "libraryWindowButtons"), actions])
    check_children(actions)
    page = find(hub, "libraryShowPage" if view == "show" else "libraryHomePage")
    assert abs(page.y() - header.height()) < 0.5, "header overlaps page"
    if view == "plan":
        filters = find(hub, "libraryPlanFilters")
        assert filters.isVisible(), "synthetic list not visible"
        check_children(filters)
        if width == 720:
            assert filters.height() > 28, "filters did not wrap"
    if view == "show":
        band = find(hub, "libraryShowBand")
        detail = find(hub, "libraryShowDetails")
        check_children(band, [find(hub, "libraryShowArt"), detail, find(hub, "libraryNextCard")])
        band_actions = find(hub, "libraryShowActions")
        check_children(band_actions)
        for group in band_actions.childItems():
            if group.isVisible() and group.metaObject().className().startswith("WrapFlow"):
                check_children(group)
        check_children(find(hub, "librarySeasonTabs"))
        episode = find(hub, "libraryEpisodeRow")
        ep_actions = find(episode, "libraryEpisodeActions")
        check_children(episode, [find(episode, "libraryEpisodeStill"), find(episode, "libraryEpisodeText"), ep_actions])
        check_children(ep_actions)
        if zoom >= 150 and width == 720:
            assert ep_actions.property("stacked"), "episode actions should reflow below the title/still"


def run(args):
    with tempfile.TemporaryDirectory(prefix="goodmpv-library-resize-", ignore_cleanup_errors=True) as folder:
        os.environ.update(GOODMPV_HOME=folder, GOODMPV_NOFOCUS="1", GOODMPV_SELFTEST=folder,
                          GOODMPV_ONEWINDOW="1" if args.one_window else "0")
        if args.screen:
            os.environ["GOODMPV_TESTSCREEN"] = args.screen
        (Path(folder) / "settings.json").write_text(json.dumps({
            "autoUpdate": False, "autoScan": False, "firstRun": False, "ssAuto": False,
            "ssSync": "Off", "ssSave": False, "subLang": "Off",
        }), encoding="utf-8")
        from goodmpv import paths
        if args.lib_dir:
            paths.LIB = str(Path(args.lib_dir).resolve())
        sys.argv = ["main.py"]
        import main

        cases = [(view, zoom, w, h, edge)
                 for view, zoom in (("home", 100), ("room", 100), ("show", 100),
                                    ("show", 150), ("show", 200), ("plan", 100), ("plan", 200))
                 for w, h, edge in ((1280, 720, "right"), (900, 500, "top"),
                                    (720, 420, "left"), (1280, 720, "bottom-right"))]
        failures, tested = [], []

        def selftest(engine, _):
            root = engine.rootObjects()[0]
            host = main.player.HOST
            hub = find(root.contentItem(), "libraryHub")
            settings = engine.rootContext().contextProperty("settings")
            simkl = engine.rootContext().contextProperty("simkl")
            show_info = engine.rootContext().contextProperty("showInfo")
            original_token = simkl._token
            # The connected state is simulated only in this process. No account actions/network.
            simkl._bg = lambda *a: None
            show_info._bg = lambda *a: None
            cards = [dict(sid=i + 1, title=f"Synthetic title {i}", kind="tv", poster="",
                          rank=i + 1, rating=5, added=i, released=i, cap="Example") for i in range(12)]
            current = dict(id="anime:resize-test", title="Synthetic test series with a long title", paths=[],
                           bg="#3A3D48", summary="10 seasons", kindLabel="Anime",
                           resume=dict(label="Continue S01E01", path="synthetic"),
                           seasons=[dict(label=f"Season {i + 1}", eps=[dict(label="Episode 1",
                               info="Synthetic episode", season=i + 1, episode=1, path="synthetic",
                               len="24:00", watched=True, partial=False, simkl=False)]) for i in range(10)])

            def advance():
                if len(tested) == len(cases):
                    simkl._token = original_token
                    host.close()
                    return
                case = cases[len(tested)]
                view, zoom, w, h, edge = case
                try:
                    assert host.oneWindow == args.one_window
                    settings.set("libZoom", f"{zoom}%")
                    if view == "show":
                        assign(hub, 'roomText=""; searchOpen=false; curId="anime:resize-test"; cur='
                               + json.dumps(current) + '; seasonIdx=0; page="show"')
                    elif view == "plan":
                        assign(hub, 'page="home"; searchOpen=false; roomText=""')
                        simkl._token = lambda: "synthetic-layout-test"
                        simkl.changed.emit()
                        show_info._lists = dict(recent=cards[:2], mylist=cards, airing=cards,
                                                plan={k: cards for k in ("TV", "Anime", "Movies")},
                                                today="Synthetic schedule")
                        show_info.changed.emit()
                    else:
                        room = "Watch together — resize regression room — 3 people" if view == "room" else ""
                        assign(hub, 'page="home"; searchOpen=true; roomText=' + json.dumps(room))
                    native_resize(host, w, h, edge)
                except Exception as exc:
                    failures.append((case, str(exc)))
                    tested.append(case)
                    QTimer.singleShot(0, advance)
                    return

                def check():
                    try:
                        verify(root, host, hub, case)
                    except Exception as exc:
                        failures.append((case, str(exc)))
                    tested.append(case)
                    QTimer.singleShot(0, advance)

                QTimer.singleShot(420, check)
            QTimer.singleShot(1500, advance)

        main._selftest = selftest
        code = main.main()
        for failure in failures:
            print("FAIL:", failure)
        print(f"{len(tested) - len(failures)}/{len(cases)} Library resize cases passed")
        return 1 if code or failures or len(tested) != len(cases) else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--one-window", action="store_true")
    parser.add_argument("--screen")
    parser.add_argument("--lib-dir")
    sys.exit(run(parser.parse_args()))
