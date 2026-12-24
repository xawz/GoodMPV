"""Real GoodMPV global catalog search with isolated profile and mocked Simkl HTTP.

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
ITEMS = {
    301: ("movies", QUERY, "tt1234567", 7.1, 8.2),
    302: ("anime", QUERY, "tt2345678", 8.3, 8.5),
    303: ("tv", QUERY, "tt3456789", 8.6, 7.9),
    304: ("tv", QUERY + " Unrated", "tt4567890", 6.5, None),
}


def run(args, base):
    from PySide6.QtCore import QPointF, QTimer, Qt
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtQml import QQmlExpression, qmlContext
    from PySide6.QtTest import QTest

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
        libPath=str(media), autoScan=False, autoUpdate=False, firstRun=False,
        posters=False, skClient="fake-client-only", simklToken="", ssKey="",
        ssAuto=False, ssSync="Off", ssSave=False, subLang="Off", skAuto=False, skLib=False,
        libZoom="100%"
    )), encoding="utf-8")
    os.environ.update(GOODMPV_HOME=str(base), GOODMPV_NOFOCUS="1",
                      GOODMPV_SELFTEST=str(base), GOODMPV_ONEWINDOW="1" if args.one_window else "0")
    if args.screen:
        os.environ["GOODMPV_TESTSCREEN"] = args.screen
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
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
    first_detail_entered, first_detail_release = threading.Event(), threading.Event()

    def raw(sid, thin):
        kind, title, imdb, rating, imdb_rating = ITEMS[sid]
        ids = {"simkl_id": sid}
        if imdb:
            ids["imdb"] = imdb
        # The thin initial rating deliberately differs from full detail. This
        # proves that choosing a result loads the full exact provider resource.
        ratings = {"simkl": {"rating": 1.1 if thin else rating, "votes": 40}}
        if imdb_rating is not None:
            ratings["imdb"] = {"rating": 2.2 if thin else imdb_rating, "votes": 100}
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
                return [raw(sid, True) for sid in ITEMS]
            if q == EMPTY:
                return []
            if q == ERROR:
                raise simkl.SimklError("Synthetic provider timeout", status=503)
        for sid, (kind, *_) in ITEMS.items():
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

        def wait(predicate, label, limit=100):
            for _ in range(limit):
                if predicate():
                    return
                yield 100
            raise AssertionError(f"timeout {label}: state={service.property('state')}, query={service.property('query')}, calls={calls}")

        def click(item):
            assert item is not None and item.isVisible()
            point = item.mapToScene(QPointF(item.width()/2, item.height()/2)).toPoint()
            QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier, point)

        def scope(value):
            item = find("librarySearchScope-" + value)
            click(item)
            if hub.property("searchScope") != value:
                expression(item, "clicked()")
            assert hub.property("searchScope") == value

        def category(value):
            item = find("librarySearchType-" + value)
            click(item)
            if hub.property("searchKind") != value:
                expression(item, "clicked()")
            assert hub.property("searchKind") == value

        def query(text):
            field = find("librarySearchField")
            assert field is not None
            field.setProperty("text", text)   # invokes the real TextField's onTextChanged
            assert hub.property("query") == text

        def state():
            return service.property("state")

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

        def open_result(sid):
            item = result_cards()[sid]
            click(item)
            if hub.property("page") == "home":
                # QTest click can be consumed by native no-focus protection
                # in the secondary window. Invoke the actual delegate signal.
                area = next(i for i in item.childItems() if "MouseArea" in i.metaObject().className())
                expression(area, "clicked(null)")
            assert hub.property("page") == "show"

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
                    "isolated actual signed-out Library with one local title decoy")
            assert hub.property("searchScope") == "library"
            toggle = find("librarySearchToggle")
            click(toggle)
            if not hub.property("searchOpen"):
                expression(toggle, "clicked()")
            query(QUERY)
            yield 600
            local_posters = [i for i in named(hub, "libraryPosterArt") if i.isVisible()
                             and QUERY in str(variant(i.property("card")).get("title", ""))]
            require(local_posters and not calls and not result_cards(),
                    "default Library search filters instant local result without any catalog request")

            # Search only in the explicitly chosen catalog scope.
            query(OLD)
            scope("simkl")
            yield from wait(old_entered.is_set, "debounced old catalog query")
            require(state() == "loading" and status_visible(), "catalog loading shown explicitly")
            query(QUERY)
            old_release.set()
            yield from wait(lambda: old_done.is_set() and new_entered.is_set(), "new search queued")
            yield 200
            require(999 not in service_ids() and 999 not in result_cards() and state() == "loading",
                    "stale response cannot populate newer query while it loads")
            new_release.set()
            yield from wait(lambda: state() == "ready" and set(result_cards()) == set(ITEMS), "mixed catalog results")
            require(service_ids() == set(ITEMS), "actual All catalog mixes exact movies/anime/TV, no stale title")
            for kind in ("movies", "anime", "tv", "all"):
                category(kind)
                expected = {sid for sid, row in ITEMS.items() if kind == "all" or row[0] == kind}
                yield from wait(lambda: set(result_cards()) == expected, f"category {kind}")
            require(Counter((p, d.get("q")) for m,p,d in calls if p.startswith("/search/"))
                    == Counter({("/search/all", OLD): 1, ("/search/all", QUERY): 1}),
                    "category filters are local to one exact catalog response (no extra lookup)")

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

            # The three valid titles intentionally share the local file's name,
            # but no title selection may resolve loosely to that unrelated file.
            expected_opened = []
            for sid, (kind, title, imdb, sk_rate, imdb_rate) in ITEMS.items():
                if hub.property("page") != "home":
                    root.setProperty("selftestCmd", "home")
                    yield from wait(lambda: hub.property("page") == "home", "return catalog")
                if hub.property("searchScope") != "simkl":
                    scope("simkl")
                if hub.property("query") != QUERY:
                    query(QUERY)
                yield from wait(lambda: sid in result_cards(), f"exact catalog card {sid}")
                # Repeater delegates exist before Flow finishes its next polish;
                # wait for the rendered layout rather than click stacked newborn items.
                yield 250
                open_result(sid)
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
                    click(im)
                    if len(opened) == before:
                        expression(im, "activate()")
                    expected_opened.append(url)
                    require(opened == expected_opened, ("same-ID anime IMDb search score and ID survive absent full fields"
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
            if hub.property("searchScope") != "simkl":
                scope("simkl")
            query(EMPTY)
            yield from wait(lambda: state() == "ready" and not result_cards() and status_visible(), "empty result state")
            require(not service_ids(), "actual empty catalog response, no stale cards")
            query(ERROR)
            yield from wait(lambda: state() == "error" and not result_cards() and status_visible(), "error state")
            require(not service_ids(), "catalog failure shown distinctly from true empty result")
            expected_details = {f"/{kind}/{sid}" for sid, (kind, *_) in ITEMS.items()}
            expected_eps = {f"/{kind}/episodes/{sid}" for sid, (kind, *_) in ITEMS.items() if kind != "movies"}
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









