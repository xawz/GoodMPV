"""Real GoodMPV combined Library/Simkl search with isolated profile and mocked HTTP.

Exercises the actual QML scope/filter/result routes and selected exact remote
detail. Nothing is opened externally, played, signed in, or added to a list.
"""
import argparse
from collections import Counter
import json
from itertools import combinations
import os
from pathlib import Path
import sys
import tempfile
import threading
import traceback
import wave

from check_ar_status_integration import walk, variant
from check_playback_resize import native_resize


QUERY = "Global Catalog"
OLD = "Superseded Search"
EMPTY = "No Catalog Match"
ERROR = "Provider Unavailable"
CANCELLED = "Cancelled Online Search"
DUPLICATE = 305
ITEMS = {
    301: ("movies", QUERY, "tt1234567", 7.1, 8.2),
    302: ("anime", QUERY, "tt2345678", 8.3, 8.5),
    303: ("tv", QUERY, "tt3456789", 8.6, 7.9),
    304: ("tv", QUERY + " Unrated", "tt4567890", 6.5, None),
}
CATALOG = dict(ITEMS)
CATALOG[DUPLICATE] = ("tv", QUERY, "tt5678901", 7.8, 8.0)


def run(args, base):
    from PySide6.QtCore import QPointF, QTimer, Qt
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtQml import QQmlExpression, qmlContext
    from PySide6.QtTest import QTest

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from goodmpv.version import VERSION
    opened = []
    QDesktopServices.openUrl = staticmethod(lambda url: opened.append(url.toString()) or True)
    media = base / "media"
    folder = media / QUERY
    folder.mkdir(parents=True)
    local = folder / "Global.Catalog.S01E01.mkv"
    with wave.open(str(local), "wb") as f:
        f.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        f.writeframes(b"\0\0" * 800)
    (base / "settings.json").write_text(json.dumps(dict(
        libPath=str(media), autoScan=False, autoUpdate=False, firstRun=False, seenVersion=VERSION,
        posters=False, skClient="fake-client-only", simklToken="", ssKey="",
        ssAuto=False, ssSync="Off", ssSave=False, subLang="Off", skAuto=False, skLib=False,
        libZoom="100%", simklPicks={QUERY: {"kind": "show", "catalog_kind": "tv",
                                                "title": QUERY, "ids": {"simkl": DUPLICATE}}}
    )), encoding="utf-8")
    os.environ.update(GOODMPV_HOME=str(base), GOODMPV_NOFOCUS="1",
                      GOODMPV_SELFTEST=str(base), GOODMPV_ONEWINDOW="1" if args.one_window else "0")
    if args.screen:
        os.environ["GOODMPV_TESTSCREEN"] = args.screen
    from goodmpv import paths, library, console, simkl, showinfo
    if args.lib_dir:
        paths.LIB = str(Path(args.lib_dir).resolve())
    library.Library._startThumbs = lambda self: None
    parsed = [library.parse(str(local), str(media))]
    (base / "library.json").write_text(json.dumps(dict(root=str(media), items=parsed, art={})), encoding="utf-8")

    import urllib.request
    unexpected = []
    def no_network(*a, **kw):
        unexpected.append("real network")
        raise AssertionError("network forbidden in isolated search test")
    urllib.request.urlopen = no_network
    console._real_urlopen = no_network

    calls = []
    old_entered, old_release, old_done = [threading.Event() for _ in range(3)]
    new_entered, new_release = threading.Event(), threading.Event()
    cancel_entered, cancel_release, cancel_done = [threading.Event() for _ in range(3)]
    first_detail_entered, first_detail_release = threading.Event(), threading.Event()

    def raw(sid, thin):
        kind, title, imdb, rating, imdb_rating = CATALOG[sid]
        ids = {"simkl_id": sid}
        if imdb and (sid != 302 or thin):
            ids["imdb"] = imdb
        # The thin initial rating deliberately differs from full detail. This
        # proves that choosing a result loads the full exact provider resource.
        ratings = {"simkl": {"rating": 1.1 if thin else rating, "votes": 40}}
        if imdb_rating is not None and (sid != 302 or thin):
            ratings["imdb"] = {"rating": imdb_rating if sid == 302 or not thin else 2.2, "votes": 100}
        return dict(endpoint_type=kind, title=title, year=2024, ids=ids, ratings=ratings,
                    poster="", status="ended", runtime=24, overview="" if thin else "Exact fetched detail",
                    certification="TV-MA" if kind != "movies" else "PG-13")

    def request(method, path, cid, token="", body=None, params=None, **kw):
        params = dict(params or {})
        calls.append((method, path, params))
        if method != "GET" or cid != "fake-client-only" or token:
            unexpected.append(("unexpected credential/method", method, path))
            raise AssertionError("only signed-out fake-client GET requests allowed")
        if path == "/search/all":
            q = params.get("q")
            if q == OLD:
                old_entered.set()
                if not old_release.wait(20):
                    raise AssertionError("old response not released")
                old_done.set()
                return [dict(endpoint_type="tv", title="Obsolete fake search result",
                             year=2024, ids={"simkl_id": 999}, poster="")]
            if q == QUERY:
                new_entered.set()
                if not new_release.wait(20):
                    raise AssertionError("new response not released")
                return [raw(sid, True) for sid in CATALOG]
            if q == CANCELLED:
                cancel_entered.set()
                if not cancel_release.wait(20):
                    raise AssertionError("cancelled response not released")
                cancel_done.set()
                return [dict(endpoint_type="tv", title="Cancelled fake search result",
                             year=2024, ids={"simkl_id": 998}, poster="")]
            if q == EMPTY:
                return []
            if q == ERROR:
                raise simkl.SimklError("Synthetic provider timeout", status=503)
        for sid, (kind, *_) in CATALOG.items():
            if path == f"/{kind}/{sid}":
                if sid == 301:
                    first_detail_entered.set()
                    if not first_detail_release.wait(20):
                        raise AssertionError("movie detail not released")
                return raw(sid, False)
            if kind != "movies" and path == f"/{kind}/episodes/{sid}":
                return [dict(type="episode", season=1, episode=1, title="Exact first episode", aired=True)]
        unexpected.append(("wrong endpoint", method, path, params))
        raise AssertionError("unrequested catalog/account endpoint")

    # Both the public cross-catalog parser and full ShowInfo detail worker use
    # the real logic above this replaceable HTTP boundary.
    simkl._request = showinfo._request = request
    sys.argv = ["main.py"]
    import main
    passed, failures = [], []

    def require(condition, label):
        assert condition, label
        passed.append(label)
        print("PASS:", label, flush=True)

    def selftest(engine, _):
        root = engine.rootObjects()[0]
        host = main.player.HOST
        ctx = engine.rootContext()
        si = ctx.contextProperty("showInfo")
        lib = ctx.contextProperty("library")
        sk = ctx.contextProperty("simkl")
        service = ctx.contextProperty("globalSearch")
        settings = ctx.contextProperty("settings")
        hub = next(i for i in walk(root.contentItem()) if i.objectName() == "libraryHub")
        lib._stillsBusy = True

        def named(parent, name):
            return [i for i in walk(parent) if i.objectName() == name] if parent is not None else []

        def find(name, parent=None):
            return next(iter(named(hub if parent is None else parent, name)), None)

        def expression(item, code):
            expr = QQmlExpression(qmlContext(item), item, code)
            value = expr.evaluate()
            assert not expr.hasError(), expr.error().toString()
            return variant(value[0] if isinstance(value, tuple) else value)

        def wait(predicate, label, limit=45):
            for _ in range(limit):
                if predicate():
                    return
                yield 100
            raise AssertionError(f"timeout {label}: state={service.property('state')}, query={service.property('query')}, calls={calls}")

        def click_point(point, button=Qt.LeftButton):
            point = QPointF(point).toPoint()
            QTest.mouseMove(root, point)
            QTest.qWait(50)
            QTest.mouseClick(root, button, Qt.NoModifier, point)

        def click(item):
            assert item is not None and item.isVisible()
            click_point(item.mapToScene(QPointF(item.width()/2, item.height()/2)))

        def scope(value):
            QTest.qWait(180)
            item = find("librarySearchScope-" + value)
            click(item)
            assert hub.property("searchScope") == value, f"scope click did not reach {value}"

        def category(value):
            QTest.qWait(180)
            item = find("librarySearchType-" + value)
            click(item)
            assert hub.property("searchKind") == value, f"category click did not reach {value}"

        def query(text):
            field = find("librarySearchField")
            assert field is not None
            field.setProperty("text", text)   # invokes the real TextField's onTextChanged
            assert hub.property("query") == text

        def state():
            return service.property("state")

        def local_posters():
            return [i for i in named(hub, "libraryPosterArt") if i.isVisible()
                    and QUERY == str(variant(i.property("card")).get("title", ""))]

        def field_focused():
            field = find("librarySearchField")
            return bool(field and field.property("activeFocus"))

        def focus_field():
            field = find("librarySearchField")
            click(field)
            yield from wait(field_focused, "real field click focused for next click")

        def blank_click():
            # Blank margin of the actual home content, outside field, filters,
            # all cards and the settings button. Same native scene as real click.
            page = find("libraryHomePage")
            point = page.mapToScene(QPointF(8, min(80, page.height()/2))).toPoint()
            click_point(point)

        def open_search():
            click(find("librarySearchToggle"))
            yield from wait(lambda: hub.property("searchOpen") and field_focused(), "open and focus search")
            yield 180  # field width and Flow positions finish their animation

        def result_cards():
            return {int(variant(i.property("card"))["sid"]): i
                    for i in named(find("libraryGlobalSearchCards"), "libraryGlobalSearchCard") if i.isVisible()}

        def service_ids():
            return {int(r["sid"]) for r in variant(service.property("results"))}

        def fit_children(parent, items):
            boxes = []
            for item in items:
                pos = item.mapToItem(parent, QPointF(0, 0))
                x, y = pos.x(), pos.y()
                box = (x, y, x + item.width(), y + item.height())
                assert x >= -.5 and box[2] <= parent.width() + .5, (item.objectName(), box, parent.width())
                boxes.append(box)
            for a, b in combinations(boxes, 2):
                assert min(a[2], b[2]) - max(a[0], b[0]) <= .5 or min(a[3], b[3]) - max(a[1], b[1]) <= .5, boxes

        def status_visible():
            item = find("libraryGlobalSearchStatus")
            return bool(item and item.isVisible() and item.property("text"))

        def reveal(item):
            page = find("libraryHomePage")
            center = item.mapToItem(page, QPointF(item.width()/2, item.height()/2))
            if center.y() < 12 or center.y() > page.height() - 12:
                target = max(0, min(float(page.property("contentHeight")) - page.height(),
                                    float(page.property("contentY")) + center.y() - page.height()/2))
                page.setProperty("contentY", target)
                yield 180
            center = item.mapToItem(page, QPointF(item.width()/2, item.height()/2))
            assert 0 <= center.y() <= page.height(), ("card centre outside viewport", center, page.height())

        def open_result(sid):
            item = result_cards()[sid]
            yield from reveal(item)
            click(item)
            assert hub.property("page") == "show", "actual remote card click did not open detail"

        def navigate(button, fn, page):
            QTest.mouseClick(root, button, Qt.NoModifier, QPointF(200, 100).toPoint())
            if hub.property("page") != page:
                expression(root, fn + "()")
            assert hub.property("page") == page

        def rating(provider):
            return find("libraryRatingChip-" + provider)

        def checks():
            assert host.oneWindow == args.one_window, "requested overlay mode not active"
            require(service is not None and not sk.property("connected") and len(lib._byPath) == 1,
                    "isolated actual signed-out Library with one exact local title association")
            yield from open_search()
            require(hub.property("searchScope") == "all" and field_focused(),
                    "first search opens expanded and focused with default All sources")
            QTest.keyClick(root, Qt.Key_G)
            yield from wait(lambda: str(hub.property("query")).lower() == "g", "actual keyboard typing enters focused field")
            QTest.keyClick(root, Qt.Key_Backspace)
            yield from wait(lambda: hub.property("query") == "", "actual backspace clears field")
            blank_click()
            yield from wait(lambda: not field_focused(), "empty outside click relinquishes focus")
            require(hub.property("searchOpen") and hub.property("query") == "" and not calls,
                    "blank outside click leaves empty search expanded but defocused, no online request")

            yield from focus_field()
            settings_button = next(i for i in walk(hub) if i.isVisible() and i.property("icon") == "settings"
                                   and i.property("tip") == "Settings")
            click(settings_button)
            yield from wait(lambda: bool(root.property("settingsOpen")) and not field_focused(),
                            "empty search click through to Settings")
            require(hub.property("searchOpen"), "actual Settings click opens modal without search intercept or collapse")
            root.setProperty("settingsOpen", False)
            yield 250
            yield from focus_field()
            query(QUERY)
            yield 100  # QML local repeater polish is immediate within online debounce
            require(local_posters() and not calls and not result_cards(),
                    "default All immediately displays local match during online debounce")
            # Supersede before initial debounce so only OLD goes to HTTP.
            query(OLD)
            yield from wait(old_entered.is_set, "debounced old catalog query")
            require(state() == "loading" and status_visible(), "catalog loading shown explicitly")
            query(QUERY)
            old_release.set()
            yield from wait(lambda: old_done.is_set() and new_entered.is_set(), "new search queued")
            yield 200
            require(999 not in service_ids() and 999 not in result_cards() and state() == "loading" and local_posters(),
                    "stale response cannot populate newer All query; local match remains during loading")
            new_release.set()
            yield from wait(lambda: state() == "ready" and set(result_cards()) == set(ITEMS), "mixed catalog results")
            require(service_ids() == set(CATALOG) and len(local_posters()) == 1 and DUPLICATE not in result_cards(),
                    "same exact ID/kind shows once as local; all distinct same-name remote IDs remain")
            assert field_focused()
            blank_click()
            yield from wait(lambda: not field_focused(), "outside click gives up field focus")
            require(hub.property("searchOpen") and hub.property("query") == QUERY and set(result_cards()) == set(ITEMS)
                    and len(local_posters()) == 1,
                    "nonempty outside click loses typing focus but preserves search and both result sources")
            QTest.keyClick(root, Qt.Key_Equal, Qt.ControlModifier)
            yield from wait(lambda: settings.get("libZoom") == "110%", "normal zoom shortcut regains keyboard")
            require(hub.property("query") == QUERY and not field_focused(),
                    "normal Library keyboard shortcuts work immediately after outside click")
            QTest.keyClick(root, Qt.Key_0, Qt.ControlModifier)
            yield from wait(lambda: settings.get("libZoom") == "100%", "reset zoom from normal keyboard")
            yield 200
            yield from focus_field()
            require(hub.property("query") == QUERY, "refocus restores typing without losing query")

            for kind in ("movies", "anime", "tv", "all"):
                category(kind)
                expected = {sid for sid, row in ITEMS.items() if kind == "all" or row[0] == kind}
                yield from wait(lambda: set(result_cards()) == expected and len(local_posters()) == int(kind in ("tv", "all")),
                                f"local + online category {kind}")
            require(Counter((p, d.get("q")) for m,p,d in calls if p.startswith("/search/"))
                    == Counter({("/search/all", OLD): 1, ("/search/all", QUERY): 1}),
                    "category filters affect local and online cards without extra provider request")

            query(CANCELLED)
            yield from wait(cancel_entered.is_set, "new in-flight online lookup")
            scope("library")
            query(QUERY)
            cancel_release.set()
            yield from wait(cancel_done.is_set, "released canceled provider response")
            yield 600
            require(hub.property("searchScope") == "library" and state() == "idle" and not result_cards()
                    and len(local_posters()) == 1 and not service_ids(),
                    "switch to Library-only cancels in-flight Simkl and retains instant local result")
            before_library = len(calls)
            category("movies")
            yield from wait(lambda: not local_posters(), "Library-only Movies hides TV")
            category("tv")
            yield from wait(lambda: len(local_posters()) == 1, "Library-only TV restores local")
            category("all")
            require(len(calls) == before_library and not result_cards(),
                    "Library-only category filter works independently without online lookup")
            query(EMPTY)
            yield 500
            query(QUERY)
            yield 500
            require(len(calls) == before_library and not result_cards() and len(local_posters()) == 1,
                    "Library-only typing never starts Simkl requests")
            scope("all")
            yield from wait(lambda: set(result_cards()) == set(ITEMS), "restore All combined cached result")
            yield 220
            yield from focus_field()
            yield from reveal(local_posters()[0])
            click(local_posters()[0])
            yield from wait(lambda: hub.property("page") == "show", "actual local poster opens through outside search handler")
            yield 120  # deferred passive blur runs after the underlying card click
            cur = variant(hub.property("cur"))
            local_path = os.path.normcase(os.path.normpath(str(local)))
            assert not cur.get("remote") and local_path in [os.path.normcase(os.path.normpath(p)) for p in cur.get("paths", [])], cur
            require(not field_focused() and hub.property("query") == QUERY and hub.property("searchOpen"),
                    "same-click local poster navigation preserves exact file association and releases typing focus")
            root.setProperty("selftestCmd", "home")
            yield from wait(lambda: hub.property("page") == "home" and set(result_cards()) == set(ITEMS), "restore query after local detail")

            # The new catalogue UI must reflow at the same minimum width and
            # zoom which originally broke Library resize.
            settings.set("libZoom", "150%")
            native_resize(host, 720, 420, "right")
            yield 420
            assert abs(root.width()-720) <= 1 and abs(hub.property("zoom")-1.5) < .01
            type_flow = find("librarySearchTypeFilters")
            fit_children(type_flow, [find("librarySearchType-" + k) for k in ("all", "tv", "movies", "anime")])
            flow = find("libraryGlobalSearchCards")
            assert len(result_cards()) == 4
            fit_children(flow, list(result_cards().values()))
            require(True, "Simkl search filters and cards wrap without horizontal overflow or overlap at minimum width / 150% zoom")
            settings.set("libZoom", "100%")
            native_resize(host, 1280, 720, "right")
            yield 420

            # The three valid remote titles intentionally share the local file's name,
            # but no title selection may resolve loosely to that unrelated file.
            expected_opened = []
            for sid, (kind, title, imdb, sk_rate, imdb_rate) in ITEMS.items():
                if hub.property("page") != "home":
                    root.setProperty("selftestCmd", "home")
                    yield from wait(lambda: hub.property("page") == "home", "return catalog")
                if hub.property("searchScope") != "all":
                    scope("all")
                if hub.property("query") != QUERY:
                    query(QUERY)
                yield from wait(lambda: sid in result_cards(), f"exact catalog card {sid}")
                # Repeater delegates exist before Flow finishes its next polish;
                # wait for the rendered layout rather than click stacked newborn items.
                yield 250
                if sid == 301:
                    yield from focus_field()
                yield from open_result(sid)
                yield 100
                assert not field_focused() and hub.property("searchOpen") and hub.property("query") == QUERY
                cur = variant(hub.property("cur"))
                require(cur.get("remote") is True and cur.get("catalog") is True and cur.get("sid") == sid and
                        cur.get("skKind") == kind and not hub.property("myListDetail"),
                        f"exact {kind} result {sid} opens remote detail, not same-name local file; cur={cur!r}, myList={hub.property('myListDetail')!r}")
                if sid == 301:
                    yield from wait(first_detail_entered.is_set, "selected movie detail loading")
                    require(not variant(hub.property("si")).get("ok") and not opened,
                            "while selected full detail loads, no stale rating link is emitted")
                    first_detail_release.set()
                yield from wait(lambda: bool(variant(hub.property("si")).get("ok")) and rating("simkl") is not None and
                                rating("simkl").property("linkUrl") == f"https://simkl.com/{kind}/{sid}",
                                f"full provider detail {kind}/{sid}")
                detail = variant(hub.property("si"))
                require(detail.get("title") == title and detail.get("overview") == "Exact fetched detail"
                        and (detail.get("movie") is True) == (kind == "movies"),
                        f"{kind}/{sid} full provider page, exact metadata not thin search card")
                simkl_chip = rating("simkl")
                assert simkl_chip.property("linkUrl") == f"https://simkl.com/{kind}/{sid}"
                assert f"{sk_rate:.1f}" in simkl_chip.property("label")
                im = rating("imdb")
                if imdb_rate is None:
                    notice = find("libraryImdbRatingInfo")
                    opt_in = find("libraryEnableImdbRatings")
                    require(im is None and notice is not None and notice.isVisible() and
                            opt_in is not None and opt_in.isVisible(),
                            "missing IMDb rating remains honestly absent, explicit opt-in offered without automatic download")
                else:
                    url = f"https://www.imdb.com/title/{imdb}/"
                    assert im is not None and im.property("clickable") and im.property("linkUrl") == url
                    assert f"{imdb_rate:.1f}" in im.property("label")
                    before = len(opened)
                    yield 200  # rating Flow delegates settle after asynchronous metadata
                    click(im)
                    yield 150
                    if len(opened) == before:
                        expression(im, "activate()")
                        yield 100
                    expected_opened.append(url)
                    assert opened == expected_opened, ("rating opener result",opened,expected_opened)
                    require(True, ("same-ID anime IMDb search score and ID survive absent full fields"
                            if sid == 302 else f"exact {kind} IMDb full rating and click title URL"))
                    if sid == 301:
                        navigate(Qt.BackButton, "goBack", "home")
                        yield from wait(lambda: 301 in result_cards(), "Back restores catalog results")
                        navigate(Qt.ForwardButton, "goForward", "show")
                        restored = variant(hub.property("cur"))
                        yield from wait(lambda: rating("imdb") is not None and rating("imdb").property("linkUrl") == url,
                                        "Forward restores catalog full rating")
                        require(restored.get("sid") == 301 and restored.get("catalog") is True and
                                restored.get("remote") is True and opened == expected_opened,
                                "catalog Back/Forward preserves exact public movie route and query without opening links")

            root.setProperty("selftestCmd", "home")
            yield from wait(lambda: hub.property("page") == "home", "back to search")
            if hub.property("searchScope") != "all":
                scope("all")
            query(EMPTY)
            yield from wait(lambda: state() == "ready" and not result_cards() and status_visible(), "empty result state")
            require(not service_ids(), "actual empty catalog response, no stale cards")
            query(ERROR)
            yield from wait(lambda: state() == "error" and not result_cards() and status_visible(), "error state")
            require(not service_ids(), "catalog failure shown distinctly from true empty result")
            expected_details = {f"/{kind}/{sid}" for sid, (kind, *_) in CATALOG.items()}
            expected_eps = {f"/{kind}/episodes/{sid}" for sid, (kind, *_) in CATALOG.items() if kind != "movies"}
            actual_detail = {p for m,p,d in calls if not p.startswith("/search/")}
            require(not unexpected and actual_detail == expected_details | expected_eps
                    and not sk.property("connected") and getattr(sk, "remote", None) is None
                    and len(lib._byPath) == 1,
                    "only selected exact read-only detail endpoints, no account/write/library mutations or real network")

        seq = checks()
        def step():
            try:
                QTimer.singleShot(max(0, next(seq)), step)
            except StopIteration:
                host.close()
            except Exception:
                old_release.set()
                new_release.set()
                first_detail_release.set()
                cancel_release.set()
                failures.append(traceback.format_exc())
                print(failures[-1], flush=True)
                host.close()
        QTimer.singleShot(1300, step)

    main._selftest = selftest
    rc = main.main()
    print(f"{len(passed)} global catalog search assertions passed", flush=True)
    return int(bool(rc or failures or not passed))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--screen")
    p.add_argument("--one-window", action="store_true")
    p.add_argument("--lib-dir")
    with tempfile.TemporaryDirectory(prefix="goodmpv-global-search-", ignore_cleanup_errors=True) as folder:
        sys.exit(run(p.parse_args(), Path(folder)))









