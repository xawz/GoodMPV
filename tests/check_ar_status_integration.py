"""Real GoodMPV UI regression for the My List-only Arabic subtitle badges.

Run: python -B tests/check_ar_status_integration.py [--one-window] [--screen NAME] [--lib-dir PATH]
Uses a temporary synthetic Library and simulated Simkl lists, and exercises the
real SubSource matcher with mocked metadata responses. No live account, API,
media, or user settings. Two processes verify durable positive results.
"""
import argparse
from collections import Counter
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import wave
import urllib.error


FILES = {
    "e1": "Synthetic Series/Synthetic.Series.S01E01.Pilot.mkv",
    "e3": "Synthetic Series/Synthetic.Series.S01E03.Local.Release.mkv",
    "other": "Local Only/Local.Only.S01E01.mkv",
}
TREATMENTS = {
    "available": "original",
    "missing": "dimmed",
    "unknown": "neutral",
    "checking": "neutral",
    "error": "red",
}
FORBIDDEN_SHELVES = ("libraryRecentlyWatched", "libraryAiringShelf",
                     "libraryPlanShelf", "libraryFoundLocalShelf")


def walk(item):
    yield item
    for child in item.childItems():
        yield from walk(child)


def ancestors(item):
    while item is not None:
        yield item
        item = item.parentItem()


def variant(value):
    return value.toVariant() if hasattr(value, "toVariant") else value


def synthetic_profile(base, ar_fixture=False):
    media = base / "media"
    # The full AR integration keeps the originally watched E01 fixture and
    # obtains embedded-positive coverage from a genuinely unwatched E04.
    # Other suites import these helpers and keep their original fixtures.
    files = dict(FILES, e4="Synthetic Series/Synthetic.Series.S01E04.mkv") if ar_fixture else FILES
    for name in files.values():
        path = media / name
        path.parent.mkdir(parents=True, exist_ok=True)
        # Fixtures are stat-identifiable silent files and release-like names.
        # Embedded scans are mocked, and they are never played or decoded.
        with wave.open(str(path), "wb") as f:
            f.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            f.writeframes(b"\0\0" * 800)
    (base / "settings.json").write_text(json.dumps(dict(
        libPath=str(media), autoScan=False, autoUpdate=False, firstRun=False,
        posters=False, ssKey="synthetic-integration-key", ssAuto=False,
        ssSync="Off", ssSave=False, subLang="Off", skAuto=False,
        skLib=False, libZoom="100%"
    )), encoding="utf-8")


def fixture_lists(ar_fixture=False):
    recent_at = dt.datetime.now(dt.timezone.utc).isoformat()
    prior = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=2)).isoformat()
    tomorrow = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)).isoformat()

    def item(sid, title, status, total, count, **extra):
        row = dict(ids={"simkl": sid}, title=title, kind="shows", year=2020,
                   poster="", status=status, total=total, count=count,
                   notAired=0, watched=[])
        row.update(extra)
        return row

    items = [
        item(101, "Synthetic Series", "watching", 4 if ar_fixture else 3, 1,
             next="S01E02", watched=[[1, 1]], last="S01E01", lastAt=recent_at),
        item(102, "Remote Series", "watching", 12, 11,
             next="S02E12"),
        item(103, "Ambiguous Series", "watching", 2, 0),
        item(104, "Recent Only", "completed", 1, 1, last="S01E01", lastAt=prior),
        item(105, "Plan Only", "plantowatch", 1, 0),
    ]
    eps = lambda season, numbers: [
        dict(type="episode", season=season, episode=n, title=f"Episode {n}", aired=True)
        for n in numbers
    ]
    catalog = {}
    for row in items:
        sid = row["ids"]["simkl"]
        rows = eps(1, (1, 2, 3, 4) if ar_fixture else (1, 2, 3)) if sid == 101 else eps(2, (12,)) if sid == 102 else []
        catalog[sid] = dict(at=time.time(), kind="tv",
                            show=dict(title=row["title"], year=2020, ids=row["ids"],
                                      status="airing", runtime=24, poster=""),
                            eps=rows)
    calendar = [dict(ids={"simkl_id": 105}, title="Plan Only", date=tomorrow,
                     episode={"season": 1, "episode": 1}, poster="")]
    return items, catalog, calendar


def phase(args):
    from PySide6.QtCore import QTimer, QPointF, Qt
    from PySide6.QtGui import QColor
    from PySide6.QtQml import QQmlExpression, qmlContext
    from PySide6.QtTest import QTest

    base = Path(args.profile)
    media = base / "media"
    files = dict(FILES, e4="Synthetic Series/Synthetic.Series.S01E04.mkv")
    paths_for = {k: str(media / v) for k, v in files.items()}
    norm = lambda p: os.path.normcase(os.path.normpath(str(p)))
    by_path = {norm(v): k for k, v in paths_for.items()}
    os.environ.update(GOODMPV_HOME=str(base), GOODMPV_NOFOCUS="1",
                      GOODMPV_SELFTEST=str(base), GOODMPV_ONEWINDOW="1" if args.one_window else "0")
    if args.screen:
        os.environ["GOODMPV_TESTSCREEN"] = args.screen
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from goodmpv import paths, library, subavailability, subtitle_status_online
    if args.lib_dir:
        paths.LIB = str(Path(args.lib_dir).resolve())
    library.Library._startThumbs = lambda self: None
    parsed = [library.parse(p, str(media)) for p in paths_for.values()]
    (base / "library.json").write_text(json.dumps(dict(root=str(media), items=parsed, art={})), encoding="utf-8")

    import urllib.request
    unexpected_network = []
    def no_network(*a, **kw):
        unexpected_network.append(True)
        raise AssertionError("unexpected real network attempt in isolated test")
    urllib.request.urlopen = no_network
    from goodmpv import console
    console._real_urlopen = no_network

    lock = threading.Lock()
    probes = Counter()
    provider_calls = []
    call_errors = []
    mock_pending = threading.Event()
    release_mock = threading.Event()

    def probe(path, **kwargs):
        k = by_path.get(norm(path))
        with lock:
            if k is None:
                call_errors.append("unknown file was probed")
                return "unknown"
            probes[k] += 1
        return "yes" if k in ("e1", "e4", "other") else "no"

    def request(path, key, params):
        with lock:
            provider_calls.append((path, dict(params)))
        if key != "synthetic-integration-key":
            call_errors.append("wrong synthetic provider key")
            raise AssertionError("wrong synthetic key")
        # Real provider matcher consumes unmodified mock SubSource metadata.
        # No subtitle content, download endpoint, or actual request is involved.
        if path == "/movies/search":
            title = params["q"]
            if title == "Provider Error Series":
                raise urllib.error.HTTPError("https://example.invalid/mock", 503, "mock server failure", {}, None)
            if title == "Synthetic Series" and args.phase == "fresh" and not release_mock.is_set():
                mock_pending.set()
                if not release_mock.wait(8):
                    raise AssertionError("mock provider not released")
            mid, season = {"Synthetic Series": (201, 1), "Remote Series": (202, 2)}.get(title, (None, None))
            if mid is None or params.get("season") != season:
                call_errors.append("unrequested provider title/season: " + repr(params))
                raise AssertionError("unexpected title/season")
            return {"success": True, "data": [{"movieId": mid, "title": title, "alternateTitle": None, "type": "tvseries",
                               "season": season, "releaseYear": 2020}]}
        if path == "/subtitles":
            mid = str(params.get("movieId"))
            assert params["language"] == "arabic"
            # E02 / S02E12 have Arabic, on a different release than any local
            # file. E03 has definitively no exact episode listing.
            if mid == "201":
                name = "Synthetic.Series.S01E02.Other-Release.1080p"
            elif mid == "202":
                name = "Remote.Series.S02E12.WEB-DL.Different-Team"
            else:
                call_errors.append("unrequested provider title ID: " + str(mid))
                raise AssertionError("unexpected title ID")
            return {"success": True, "data": [{"subtitleId": 1, "movieId": int(mid), "foreignParts": False, "releaseInfo": [name], "language": "arabic"}],
                    "pagination": {"page": 1, "limit": 100, "total": 1, "pages": 1}, "filters": {"movieId": int(mid), "language": "arabic"}}
        call_errors.append("unexpected provider endpoint")
        raise AssertionError("this test must never download subtitles")

    subavailability.probe_embedded = probe
    subtitle_status_online._request = request
    sys.argv = ["main.py"]
    import main
    failures, passed = [], []

    def require(condition, label):
        assert condition, label
        passed.append(label)
        print("PASS:", label, flush=True)

    def selftest(engine, _):
        root = engine.rootObjects()[0]
        host = main.player.HOST
        ctx = engine.rootContext()
        service = ctx.contextProperty("arStatus")
        lib = ctx.contextProperty("library")
        si = ctx.contextProperty("showInfo")
        simkl = ctx.contextProperty("simkl")
        hub = next(i for i in walk(root.contentItem()) if i.objectName() == "libraryHub")
        lib._stillsBusy = True
        # Simulate only in-process connection and the already-cached metadata.
        # All background account requests stay disabled; no real token exists.
        si._bg = lambda *a, **kw: None
        simkl._bg = lambda *a, **kw: None
        simkl._token = lambda: "fake-simkl-integration"
        items, catalog, cal = fixture_lists(ar_fixture=True)
        si._mem.update(catalog)
        si._calSk = cal
        simkl.remote = items
        simkl.changed.emit()

        def cmd(s):
            root.setProperty("selftestCmd", s)

        def find(name):
            return next((i for i in walk(hub) if i.objectName() == name), None)

        def find_named(parent, name):
            return [i for i in walk(parent) if i.objectName() == name] if parent is not None else []

        def badge_list(parent=None, *, visible=False):
            return [i for i in walk(parent or hub) if i.objectName() == "libraryArBadge"
                    and (not visible or i.isVisible())]

        def card_value(item):
            c = variant(item.property("card"))
            return c if isinstance(c, dict) else {}

        def cards_under(parent):
            return [i for i in walk(parent) if i.objectName() == "libraryShelfCard"] if parent else []

        def click_card(shelf, title):
            card = next((i for i in cards_under(find(shelf)) if card_value(i).get("title") == title), None)
            assert card is not None and card.isVisible(), (shelf, title)
            pt = card.mapToScene(QPointF(card.width() / 2, card.height() / 3)).toPoint()
            QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier, pt)
            if hub.property("page") == "home":
                # The app runs without activation on a secondary monitor: native
                # focus interception can consume a synthetic click. Invoke this
                # actual delegate's MouseArea signal in that case, not the Hub
                # method directly, so the scope binding is still under test.
                area = next(i for i in card.childItems() if "MouseArea" in i.metaObject().className())
                signal = QQmlExpression(qmlContext(area), area, "clicked(null)")
                signal.evaluate()
                assert not signal.hasError(), signal.error().toString()
            assert hub.property("page") == "show", (shelf, title, pt)


        def query(badge):
            q = variant(badge.property("query"))
            return q if isinstance(q, dict) else {}

        def badge_key(badge):
            q = query(badge)
            if q.get("title") and q.get("season") and q.get("episode"):
                return q["title"], int(q["season"]), int(q["episode"])
            local = badge.property("path") or ""
            k = by_path.get(norm(local))
            if k in ("e1", "e3", "e4"):
                return "Synthetic Series", 1, int(k[-1])
            return None

        def state(badge):
            return badge.property("badgeState")

        def scoped_badge(title, se, ep, parent=None):
            return next((b for b in badge_list(parent, visible=True) if badge_key(b) == (title, se, ep)), None)

        def wait(predicate, label, limit=100):
            for _ in range(limit):
                if predicate():
                    return
                yield 100
            raise AssertionError("timeout: " + label + "; badges=" + repr([
                (b.property("path"), query(b), state(b), b.property("tip"))
                for b in badge_list(visible=True)]))

        def all_states(parent, expected):
            for (title, se, ep), expected_state in expected.items():
                badge = scoped_badge(title, se, ep, parent)
                if badge is None or state(badge) != expected_state:
                    return False
            return True

        def verify_badge(b, expected, target_text=None):
            assert b is not None and state(b) == expected, (b, expected)
            treatment = b.property("iconTreatment")
            assert treatment == TREATMENTS[expected], (expected, treatment)
            opacity = float(b.property("iconOpacity"))
            assert abs(opacity - ({"missing": .48, "unknown": .22, "checking": .22}.get(expected, 1.0))) < .02, (expected, opacity)
            icons = [i for i in walk(b) if i.objectName() == "librarySubSourceIcon"]
            assert len(icons) == 1, "not exactly one provider logo"
            icon = icons[0]
            loaded_expr = QQmlExpression(qmlContext(icon), icon, "status === 1")
            loaded = loaded_expr.evaluate()
            assert not loaded_expr.hasError() and (loaded[0] if isinstance(loaded, tuple) else loaded), "provider logo did not load"
            assert abs(float(icon.property("opacity")) - opacity) < .02
            # The logo is the entire badge: no colored/root Rectangle, border,
            # backdrop, or any extra visual child that paints a tile.
            assert b.metaObject().indexOfProperty("color") < 0
            assert b.metaObject().indexOfProperty("border") < 0
            assert not any("QuickRectangle" in i.metaObject().className() and i.isVisible()
                           for i in walk(b) if i is not b), "badge contains visible backing tile"
            layer_expr = QQmlExpression(qmlContext(icon), icon, "layer.enabled")
            layer = layer_expr.evaluate()
            layer = layer[0] if isinstance(layer, tuple) else layer
            assert not layer_expr.hasError() and bool(layer) == (expected == "error"), (expected, layer)

            source = icon.property("source")
            source = source.toString() if hasattr(source, "toString") else str(source)
            assert source.replace("\\", "/").endswith("/icons/subsource_logo.png"), source
            assert not any("QuickText" in i.metaObject().className() and i.isVisible()
                           for i in walk(b) if i is not b), "AR badge rendered extra text"

            # Loader's child badge should remain within its artwork and not
            # overlap shelf count/tag labels.
            art = next((p for p in ancestors(b) if p.objectName() in
                        ("libraryShelfArt", "libraryEpisodeStill")), None)
            assert art is not None
            p = b.mapToItem(art, QPointF(0, 0))
            assert p.x() >= -.5 and p.y() >= -.5
            assert p.x() + b.width() <= art.width() + .5
            assert p.y() + b.height() <= art.height() + .5
            for name in ("libraryShelfEpisodeCount", "libraryShelfTag"):
                for other in find_named(art, name):
                    if not other.isVisible():
                        continue
                    q = other.mapToItem(art, QPointF(0, 0))
                    overlap_x = min(p.x() + b.width(), q.x() + other.width()) - max(p.x(), q.x())
                    overlap_y = min(p.y() + b.height(), q.y() + other.height()) - max(p.y(), q.y())
                    assert overlap_x <= .5 or overlap_y <= .5, name
            tip = b.property("tip")
            assert isinstance(tip, str), tip
            lines = tip.splitlines()
            assert len(lines) == 4, tip
            assert lines[0] == b.property("episodeId"), tip
            assert all(lines[i].startswith(label) for i, label in enumerate(
                ("SubSource: ", "Embedded: ", "Last checked: "), 1)), tip
            if target_text:
                assert lines[0].lower().replace(" ", "") == target_text.lower().replace(" ", ""), (target_text, tip)


        def verify_home_scope():
            shelf = find("libraryMyListShelf")
            assert shelf is not None and shelf.isVisible()
            assert len(cards_under(shelf)) == 3
            assert len(badge_list(shelf)) == 3
            assert all(any(p.objectName() == "libraryMyListShelf" for p in ancestors(b))
                       for b in badge_list()), "badge instance outside My List home shelf"
            for name in FORBIDDEN_SHELVES:
                other = find(name)
                assert other is not None and other.isVisible(), name
                assert cards_under(other), name + " contains no rendered card; test would be vacuous"
                assert not badge_list(other), name
            require(True, "My List alone has home AR badges; all four other shelves have actual cards and no badge")

        expected_home = {("Synthetic Series", 1, 2): "available", ("Remote Series", 2, 12): "available"}
        expected_detail = {("Synthetic Series", 1, 2): "available", ("Synthetic Series", 1, 3): "missing",
                           ("Synthetic Series", 1, 4): "available"}

        def checks():
            require(host.oneWindow == args.one_window and hub.isVisible() and hub.property("skHome"),
                    "actual connected Library home is open in requested window mode")
            if args.phase == "fresh":
                yield from wait(lambda: mock_pending.is_set() and
                                scoped_badge("Synthetic Series", 1, 2, find("libraryMyListShelf")) is not None,
                                "provider request held while checking")
                verify_badge(scoped_badge("Synthetic Series", 1, 2, find("libraryMyListShelf")),
                             "checking", "S01E02")
                require(True, "checking uses one authentic logo with neutral low opacity and no backing")
                release_mock.set()
            yield from wait(lambda: find("libraryMyListShelf") is not None and
                            all_states(find("libraryMyListShelf"), expected_home), "My List exact next-episode status")

            verify_home_scope()
            shelf = find("libraryMyListShelf")
            for (title, se, ep), expected in expected_home.items():
                b = scoped_badge(title, se, ep, shelf)
                verify_badge(b, expected, f"S{se:02d}E{ep:02d}")
                assert not b.property("path"), "episode has no matching local file"
            require(True, "both My List remote next episodes show authentic full-color logo despite no local files")
            syn_card = next(c for c in cards_under(shelf) if card_value(c).get("title") == "Synthetic Series")
            model = card_value(syn_card)
            require("E02" in model.get("cap", "") and model.get("arQuery", {}).get("episode") == 2,
                    "card's exact AR target matches displayed E02, not local E01 resume")
            ambiguous = next((b for b in badge_list(shelf, visible=True) if not query(b)), None)
            assert ambiguous is not None
            verify_badge(ambiguous, "unknown")
            require(not ambiguous.property("hasTarget"), "ambiguous count-only My List card stays neutral without guessing an episode")

            if args.phase == "restart":
                require(not provider_calls and not probes, "remote known-positive badges persist across process restart without API or local probe")
                click_card("libraryMyListShelf", "Synthetic Series")
                cmd("scroll:260")
                yield from wait(lambda: hub.property("myListDetail") and
                                all_states(None, expected_detail), "persisted exact row statuses")
                require(not provider_calls and not probes, "local and online known-positive detail rows also restored without rechecking")
                require(not unexpected_network and not call_errors, "restart completely offline")
                return

            require(set(probes) == set(), "no embedded probing for My List remote episodes or non-My-List shelves")
            click_card("libraryMyListShelf", "Synthetic Series")
            cmd("scroll:260")
            yield from wait(lambda: hub.property("myListDetail") and hub.property("page") == "show"
                            and all_states(None, expected_detail), "exact My List detail rows")
            for (title, se, ep), expected in expected_detail.items():
                b = scoped_badge(title, se, ep)
                verify_badge(b, expected, f"S{se:02d}E{ep:02d}")
                assert any(p.objectName() == "libraryEpisodeStill" for p in ancestors(b))
            require(scoped_badge("Synthetic Series", 1, 1) is None, "watched E01 no badge; unwatched E02/E04 full-color and E03 dim verified absence")
            require(not badge_list(find("libraryShowArt")), "no AR badge in show hero")
            require(all(any(p.objectName() == "libraryEpisodeStill" for p in ancestors(b))
                        for b in badge_list(visible=True)), "only individual episode rows have visible AR on detail")
            require(probes["e4"] == 1 and probes["e1"] == 0 and "other" not in probes, "local embedded Arabic checked only for allowed unwatched exact file")

            # The same title opened from Recently watched is not a My List
            # detail and must not display (or request) episode AR.
            cmd("home")
            yield 250
            click_card("libraryRecentlyWatched", "Synthetic Series")
            yield from wait(lambda: hub.property("page") == "show" and not hub.property("myListDetail"),
                            "same title opened from Recently watched")
            require(not badge_list(visible=True), "same detail via Recently watched has no visible AR badges")
            cmd("home")
            yield 250
            click_card("libraryMyListShelf", "Remote Series")
            yield from wait(lambda: hub.property("myListDetail") and
                            all_states(None, {("Remote Series", 2, 12): "available"}), "fully remote show detail episode")
            verify_badge(scoped_badge("Remote Series", 2, 12), "available", "S02E12")
            require(not scoped_badge("Remote Series", 2, 12).property("path"), "fully remote detail can verify exact Arabic without downloading a video")
            require(not badge_list(find("libraryShowArt")), "remote hero also has no AR badge")

            # When the displayed next episode changes, the list card must
            # switch to that episode's prior authoritative negative, not carry
            # over the old green availability.
            cmd("home")
            si._remote[101]["next"] = "S01E03"
            si._makeLists(); si._bump()
            yield from wait(lambda: all_states(find("libraryMyListShelf"),
                                {("Synthetic Series", 1, 3): "missing"}), "My List next switched from E02 to E03")
            verify_badge(scoped_badge("Synthetic Series", 1, 3, find("libraryMyListShelf")),
                         "missing", "S01E03")
            require(True, "changing displayed next episode never inherits the previous available state")
            # An actual verification failure must be red, not confused with a
            # verified absence (grayscale) or an ambiguous target (neutral).
            si._remote[106] = dict(ids={"simkl": 106}, title="Provider Error Series", kind="shows",
                                   year=2020, poster="", status="watching", total=7, count=6,
                                   notAired=0, watched=[], next="S03E07")
            si._makeLists(); si._bump()
            yield from wait(lambda: all_states(find("libraryMyListShelf"),
                                {("Provider Error Series", 3, 7): "error"}), "actual provider error")
            verify_badge(scoped_badge("Provider Error Series", 3, 7, find("libraryMyListShelf")),
                         "error", "S03E07")
            require(True, "actual provider HTTP failure uses red treatment, separate from dim original absent and neutral unknown")
            require(not unexpected_network and not call_errors, "only intended exact synthetic provider calls, zero real network")
            require(all(p[0] in ("/movies/search", "/subtitles") for p in provider_calls)
                    and not any(p[1].get("q") in ("Local Only", "Recent Only", "Plan Only", "Ambiguous Series")
                                for p in provider_calls), "excluded shelves and ambiguous card never make provider lookups")

        seq = checks()
        def step():
            try:
                QTimer.singleShot(max(0, next(seq)), step)
            except StopIteration:
                host.close()
            except Exception:
                release_mock.set()
                failures.append(traceback.format_exc())
                print(failures[-1], flush=True)
                host.close()
        QTimer.singleShot(1300, step)

    main._selftest = selftest
    rc = main.main()
    print(f"{len(passed)} My List Arabic {args.phase} integration checks passed", flush=True)
    return int(bool(rc or failures or not passed))


def run(args):
    if args.phase:
        return phase(args)
    with tempfile.TemporaryDirectory(prefix="goodmpv-ar-mylist-", ignore_cleanup_errors=True) as folder:
        synthetic_profile(Path(folder), ar_fixture=True)
        cmd = [sys.executable, "-B", str(Path(__file__).resolve()), "--profile", folder]
        if args.one_window:
            cmd += ["--one-window"]
        if args.screen:
            cmd += ["--screen", args.screen]
        if args.lib_dir:
            cmd += ["--lib-dir", args.lib_dir]
        for step in (("fresh",) if args.fresh_only else ("fresh", "restart")):
            result = subprocess.run(cmd + ["--phase", step], timeout=90)
            if result.returncode:
                return result.returncode
        return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--one-window", action="store_true")
    parser.add_argument("--screen")
    parser.add_argument("--fresh-only", action="store_true")
    parser.add_argument("--lib-dir")
    parser.add_argument("--phase", choices=("fresh", "restart"), help=argparse.SUPPRESS)
    parser.add_argument("--profile", help=argparse.SUPPRESS)
    sys.exit(run(parser.parse_args()))










