"""Focused ratings chip linkage through real QML, with a mocked desktop opener."""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import traceback
import wave

from check_ar_status_integration import walk, variant


# Offscreen uses a software Qt Quick scene and installed local fonts.
def run(args, base):
    os.environ.update(GOODMPV_QUICKAPI="software", QT_QUICK_CONTROLS_STYLE="Basic")
    os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"]) / "Fonts"))
    from PySide6.QtCore import QPointF, QTimer, Qt
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtQml import QQmlExpression, qmlContext
    from PySide6.QtTest import QTest

    # Intercept the real OS opener before the app imports/starts. Even a broken
    # click or unexpected helper cannot open an external browser in this test.
    opened = []
    QDesktopServices.openUrl = staticmethod(lambda url: opened.append(url.toString()) or True)

    media = base / "media"
    folder = media / "Synthetic Series"
    folder.mkdir(parents=True)
    path = folder / "Synthetic.Series.S01E01.mkv"
    with wave.open(str(path), "wb") as f:
        f.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        f.writeframes(b"\0\0" * 800)
    anime_path = media / "Anime" / "Synthetic Anime" / "Synthetic.Anime.S01E01.mkv"
    anime_path.parent.mkdir(parents=True)
    anime_path.write_bytes(path.read_bytes())
    (base / "settings.json").write_text(json.dumps(dict(
        libPath=str(media), autoScan=False, autoUpdate=False, firstRun=False,
        posters=False, ssKey="", ssAuto=False, ssSync="Off", ssSave=False,
        subLang="Off", skAuto=False, skLib=False, libZoom="100%"
    )), encoding="utf-8")
    os.environ.update(GOODMPV_HOME=str(base), GOODMPV_NOFOCUS="1",
                      GOODMPV_SELFTEST=str(base), GOODMPV_ONEWINDOW="1" if args.one_window else "0")
    if args.screen:
        os.environ["GOODMPV_TESTSCREEN"] = args.screen
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from goodmpv import paths, library, console, showinfo
    rating_logs = []
    showinfo._log = lambda channel, message, *a, **kw: rating_logs.append((channel, message))
    if args.lib_dir:
        paths.LIB = str(Path(args.lib_dir).resolve())
    library.Library._startThumbs = lambda self: None
    parsed = [library.parse(str(path), str(media)), library.parse(str(anime_path), str(media))]
    assert parsed[1]["category"] == "anime", parsed[1]
    (base / "library.json").write_text(json.dumps(dict(root=str(media), items=parsed, art={})), encoding="utf-8")

    import urllib.request
    unexpected = []
    def no_network(*a, **kw):
        unexpected.append(True)
        raise AssertionError("unexpected real network attempt in isolated test")
    urllib.request.urlopen = no_network
    console._real_urlopen = no_network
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
        simkl = ctx.contextProperty("simkl")
        hub = next(i for i in walk(root.contentItem()) if i.objectName() == "libraryHub")
        lib._stillsBusy = True
        si._bg = simkl._bg = lambda *a, **kw: None
        simkl._token = lambda: "fake-simkl"
        now = dt.datetime.now(dt.timezone.utc)
        tv = 111
        movie = 222
        tv_title, movie_title = "Synthetic Series", "Synthetic Film"

        def metadata(title, sid, imdb, cert, ratings):
            return dict(title=title, year=2020, ids={"simkl": sid, "imdb": imdb},
                        status="ended", runtime=24, poster="", certification=cert,
                        ratings={k: {"rating": v} for k, v in ratings.items()})

        si._mem[tv] = dict(at=time.time(), kind="tv",
                           show=metadata(tv_title, tv, "tt1234567", "TV-MA",
                                         dict(simkl=8.4, imdb=7.9, mal=8.1)),
                           eps=[dict(type="episode", season=1, episode=1,
                                     title="Episode 1", aired=True)])
        anime, anime_title, mal_id = 333, "Synthetic Anime", 444
        anime_doc = dict(at=time.time(), kind="anime",
                         show=dict(metadata(anime_title, anime, "tt3333333", "PG",
                                            dict(simkl=7.3, imdb=8.4, mal=9.17)),
                                   type="anime"),
                         eps=[dict(type="episode", season=1, episode=1,
                                   title="Episode 1", aired=True)])
        anime_doc["show"]["ids"]["mal"] = mal_id
        si._mem[anime] = anime_doc
        si._mem[movie] = dict(at=time.time(), kind="movies",
                              show=metadata(movie_title, movie, "tt7654321", "PG-13",
                                            dict(simkl=7.1, imdb=8.2)),
                              eps=[])
        # A MAL-shaped field on a non-anime must never produce a MAL chip.
        si._mem[movie]["show"]["ids"]["mal"] = 888
        si._mem[movie]["show"]["ratings"]["mal"] = {"rating":7.9}
        # Account rows hold matched IDs only. IMDb must come from the precise
        # detail metadata, not a guessed title search.
        simkl.remote = [
            dict(ids={"simkl": tv}, title=tv_title, kind="shows", year=2020,
                 poster="", status="completed", total=1, count=1, notAired=0,
                 rating=9, watched=[[1, 1]], last="S01E01", lastAt=now.isoformat()),
            dict(ids={"simkl": anime, "mal": mal_id}, title=anime_title, kind="anime", year=2020,
                 poster="", status="completed", total=1, count=1, notAired=0,
                 rating=7, watched=[[1, 1]], last="S01E01", lastAt=now.isoformat()),
            dict(ids={"simkl": movie}, title=movie_title, kind="movies", year=2020,
                 poster="", status="completed", lastAt=(now-dt.timedelta(days=1)).isoformat())]
        simkl.changed.emit()
        lib.setProviderIdentity(str(anime_path), "anime", anime, anime_title, 2020)

        def named(parent, name):
            return [i for i in walk(parent) if i.objectName() == name] if parent is not None else []

        def find(name, parent=None):
            return next(iter(named(hub if parent is None else parent, name)), None)

        def evaluate(item, script):
            expr = QQmlExpression(qmlContext(item), item, script)
            value = expr.evaluate()
            assert not expr.hasError(), expr.error().toString()
            return variant(value[0] if isinstance(value, tuple) else value)

        def wait(predicate, label, limit=75):
            for _ in range(limit):
                if predicate():
                    return
                yield 100
            raise AssertionError("timeout: " + label)

        def recent_card(title):
            return next((c for c in named(find("libraryRecentlyWatched"), "libraryShelfCard")
                         if variant(c.property("card")).get("title") == title), None)

        def click(item, fallback=None, emitted=None):
            assert item is not None and item.isVisible()
            pt = item.mapToScene(QPointF(item.width()/2, item.height()/2)).toPoint()
            count = len(opened)
            QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier, pt)
            if fallback and ((emitted == "page" and hub.property("page") == "home")
                             or (emitted == "url" and len(opened) == count)):
                # No-focus secondary test windows may intercept synthetic
                # clicks. Invoke the actual bound delegate handler only.
                evaluate(item, fallback)

        def open_detail(title):
            card = recent_card(title)
            if card is None:
                # Offscreen renderer may not instantiate a below-the-fold
                # shelf delegate. Open via the real account-card bound route.
                sid = {tv_title: tv, movie_title: movie, anime_title: anime}[title]
                k = "movies" if sid == movie else ("anime" if sid == anime else "tv")
                assert evaluate(hub, "openSimkl(" + json.dumps(dict(sid=sid, kind=k, title=title, poster="")) + ", false)")
                assert hub.property("page") == "show"
                return
            assert card is not None
            click(card, None)
            if hub.property("page") == "home":
                area = next(i for i in card.childItems() if "MouseArea" in i.metaObject().className())
                evaluate(area, "clicked(null)")
            assert hub.property("page") == "show"

        def chip(provider):
            return find("libraryRatingChip-" + provider, find("libraryRatingsFlow"))

        def info_chip_texts():
            return [str(i.property("text") or "") for c in named(find("libraryRatingsFlow"), "libraryInfoChip")
                    for i in walk(c) if i.metaObject().indexOfProperty("text") >= 0 and i.isVisible()]

        def verify_icon(provider, number, url):
            c = chip(provider)
            assert c is not None and c.isVisible()
            assert c.property("provider") == provider
            assert c.property("linkUrl") == url
            assert bool(c.property("clickable")) == bool(url)
            mouse = find("libraryRatingClick-" + provider, c)
            assert mouse is not None and bool(mouse.property("enabled")) == bool(url)
            logo = find("libraryRatingLogo-" + provider, c)
            assert logo is not None and logo.isVisible() and logo.width() > 0 and logo.height() > 0
            src = logo.property("source").toString().replace("\\", "/")
            assert src.endswith("icons/" + provider + "_logo.png"), src
            assert evaluate(logo, "status === 1"), src
            number_label = next((i for i in walk(c) if i.metaObject().indexOfProperty("text") >= 0
                                 and str(number) in str(i.property("text")) and i.isVisible()), None)
            assert number_label is not None, (provider, number)
            l = logo.mapToItem(c, QPointF(0, 0))
            t = number_label.mapToItem(c, QPointF(0, 0))
            assert l.x() + logo.width() <= t.x() + .5, (provider, l, t)
            assert abs((l.y()+logo.height()/2) - (t.y()+number_label.height()/2)) <= 2.0
            indicator = find("libraryRatingExternal-" + provider, c)
            assert indicator is not None and bool(indicator.isVisible()) == bool(url)
            return c

        def no_simkl_action():
            actions = find("libraryShowActions")
            assert actions is not None
            for item in walk(actions):
                if not item.isVisible():
                    continue
                for prop in ("text", "label", "tip"):
                    if item.metaObject().indexOfProperty(prop) >= 0:
                        assert "Open on Simkl" not in str(item.property(prop) or ""), (prop, item)
            return True

        def verify_click(provider, url):
            c = chip(provider)
            before = len(opened)
            click(c, "activate()", "url")
            assert opened[before:] == [url], opened

        def checks():
            assert host.oneWindow == args.one_window, "requested overlay mode not active"
            yield from wait(lambda: hub.property("page") == "home", "library home")
            open_detail(tv_title)
            yield from wait(lambda: chip("simkl") is not None and chip("imdb") is not None,
                            "local TV ratings")
            cur = variant(hub.property("cur"))
            require(not cur.get("remote") and bool(cur.get("id")) and cur.get("title") == tv_title,
                    "actual local show detail matched to synthetic Simkl title")
            tv_urls = ("https://simkl.com/tv/111", "https://www.imdb.com/title/tt1234567/")
            verify_icon("simkl", "8.4", tv_urls[0])
            verify_icon("imdb", "7.9", tv_urls[1])
            require(not opened, "local ratings show actual original logos left of numbers, without auto-opening")
            text = info_chip_texts()
            require("TV-MA" in text and not any("MAL" in t for t in text)
                    and chip("mal") is None and any("Your rating" in t for t in text),
                    "TV-MA and personal rating unchanged; MAL is anime-only")
            require(no_simkl_action(), "no separate Open on Simkl action on TV detail")
            verify_click("simkl", tv_urls[0])
            verify_click("imdb", tv_urls[1])
            require(opened == list(tv_urls), "actual TV chips open exact canonical matched provider title URLs")

            root.setProperty("selftestCmd", "home")
            yield from wait(lambda: hub.property("page") == "home",
                            "return Home")
            assert not si.openRatingLink("simkl", tv_urls[0], tv_title)
            open_detail(movie_title)
            yield from wait(lambda: chip("simkl") is not None and chip("imdb") is not None and
                            variant(hub.property("si")).get("title") == movie_title, "remote movie ratings")
            cur = variant(hub.property("cur"))
            require(cur.get("remote") is True and cur.get("sid") == movie, "actual remote movie detail")
            mv_urls = ("https://simkl.com/movies/222", "https://www.imdb.com/title/tt7654321/")
            verify_icon("simkl", "7.1", mv_urls[0])
            verify_icon("imdb", "8.2", mv_urls[1])
            require(opened == list(tv_urls) and no_simkl_action(),
                    "remote movie ratings render logos, no separate Simkl action or auto-open")
            verify_click("simkl", mv_urls[0])
            verify_click("imdb", mv_urls[1])
            require(opened == list(tv_urls + mv_urls), "remote movie chips link to exact movie and IMDb item")

            # Malformed/missing IMDb data must leave numeric rating and logo
            # visible but disable the action; it is never a generic search.
            ids = si._mem[movie]["show"]["ids"]
            for invalid in ("https://www.imdb.com/find/?q=fake", None):
                if invalid is None:
                    ids.pop("imdb", None)
                else:
                    ids["imdb"] = invalid
                si._bump()
                yield from wait(lambda: chip("imdb") is not None and not chip("imdb").property("clickable"),
                                "missing/invalid IMDb disabled")
                c = verify_icon("imdb", "8.2", "")
                click(c)
                evaluate(c, "activate()")
                assert len(opened) == 4
            require(True, "invalid and missing IMDb IDs keep rating but both mouse and activate are inert")

            ids.update(simkl=999, imdb="tt7654321")
            si._bump()
            yield from wait(lambda: chip("simkl") is not None and not chip("simkl").property("clickable")
                            and chip("imdb") is not None and not chip("imdb").property("clickable"),
                            "conflicting fetched ID disables both links")
            for provider, number in (("simkl", "7.1"), ("imdb", "8.2")):
                c = verify_icon(provider, number, "")
                click(c)
                evaluate(c, "activate()")
            # The safe helper must not accept a generic URL or unrelated title.
            si.openRatingLink("imdb", "https://www.imdb.com/find/?q=fake", movie_title)
            si.openRatingLink("imdb", mv_urls[1], "Unrelated")
            relevant_logs = [m for channel, m in rating_logs if channel == "library" and m.startswith("Opening ")]
            require(relevant_logs == [f"Opening {p} rating for {title}" for title in (tv_title, movie_title) for p in ("Simkl", "IMDb")],
                    "console emits exactly one safe title/provider entry per actual valid click")
            require(len(opened) == 4 and not unexpected, "conflicting IDs preserve both rating chips but no opens; generic links refused, zero network")
            require(chip("mal") is None, "movie detail (even if MAL-like fields are present) excludes MAL")

            # Open the actual local anime detail through the same recent shelf
            # route as TV, but with an exact manually selected anime identity.
            root.setProperty("selftestCmd", "home")
            yield from wait(lambda: hub.property("page") == "home",
                            "local anime recent card")
            open_detail(anime_title)
            yield from wait(lambda: chip("mal") is not None and chip("mal").isVisible(),
                            "local matched anime rating")
            require(not variant(hub.property("cur")).get("remote"), "actual local anime detail")
            mal_url = "https://myanimelist.net/anime/444"
            verify_icon("mal", "9.17", mal_url)
            require(not find("libraryMalSeasonLink").isVisible(), "duplicate MAL action hidden on local anime")
            verify_click("mal", mal_url)
            require(opened[-1] == mal_url, "local anime original MAL logo left of community rating opens exact ID")
            require(not si.openRatingLink("mal", "https://myanimelist.net/anime/445", anime_title)
                    and not si.openRatingLink("mal", mal_url, "Unrelated"), "forged ID/unrelated-title refused")

            # On the exact same anime without a score retain a usable pill.
            anime_doc["show"]["ratings"].pop("mal")
            si._bump()
            yield from wait(lambda: chip("mal") is not None and
                            any(str(i.property("text") or "") == "MAL" for i in walk(chip("mal"))
                                if i.metaObject().indexOfProperty("text") >= 0), "local anime missing score")
            verify_icon("mal", "MAL", mal_url)
            verify_click("mal", mal_url)
            require(opened[-1] == mal_url and not find("libraryMalSeasonLink").isVisible(),
                    "unscored exact MAL pill clickable without redundant action")

            # An actual catalog-result detail goes through rememberCatalogResult,
            # exact typed public page, and ratings delegate, not direct mock UI.
            remote_sid, remote_mal, remote_title = 555, 666, "Synthetic Catalog Anime"
            remote_doc = dict(at=time.time(), kind="anime",
                              show=dict(title=remote_title, year=2021, status="ended",
                                        ids={"simkl": remote_sid}, type="anime",
                                        ratings={"simkl": {"rating": 8.1}}),
                              eps=[dict(type="episode", season=1, episode=1, title="Episode", aired=True)])
            si._catalog_mem[(remote_sid, "anime")] = remote_doc
            card = dict(source="simkl", sid=remote_sid, kind="anime", title=remote_title,
                        year=2021, ids={"simkl": remote_sid, "mal": remote_mal},
                        ratings={"mal":{"rating":8.73}})
            root.setProperty("selftestCmd", "home")
            yield from wait(lambda: hub.property("page") == "home", "home before catalog anime")
            require(bool(evaluate(hub, "openCatalogResult(" + json.dumps(card) + ")")),
                    "actual catalog result opens exact anime detail")
            yield from wait(lambda: chip("mal") is not None and chip("mal").isVisible(), "catalog anime MAL rating")
            remote_url = "https://myanimelist.net/anime/666"
            verify_icon("mal", "8.73", remote_url)
            verify_click("mal", remote_url)
            require(opened[-1] == remote_url and variant(hub.property("cur")).get("catalog"),
                    "exact remote catalog card community rating and ID carried into actual QML detail")
            require(not find("libraryMalSeasonLink").isVisible(), "remote anime no duplicate MAL action")
            remote_doc["show"]["ids"]["mal"] = 667
            si._bump()
            yield from wait(lambda: chip("mal") is None or not chip("mal").isVisible(), "conflicting MAL identity suppressed")
            require(not si.openRatingLink("mal", remote_url, remote_title) and
                    not si.openRatingLink("mal", "https://myanimelist.net/anime/667", remote_title),
                    "conflicting catalog detail MAL ID neither links nor score; stale issued URL refused")
            # A primary MAL-backed page uses its native negative SID, not a
            # fuzzy Simkl match. Keep deliberately distinct season page links.
            root.setProperty("selftestCmd", "home")
            yield from wait(lambda: hub.property("page") == "home", "home before MAL-backed anime")
            si._malOn = lambda: True
            native_title = "Native MAL Fixture"
            native_doc = dict(at=time.time(), kind="anime",
                              show=dict(title=native_title, ids={"mal":777}, year=2022,
                                        status="ended", ratings={"mal":{"rating":8.32}}),
                              eps=[dict(type="episode",season=1,episode=1,mal=777,malEp=1, title="First",aired=True),
                                   dict(type="episode",season=2,episode=1,mal=778,malEp=1, title="Second",aired=True)])
            si._mem["-777"] = native_doc
            require(bool(evaluate(hub,"openRemoteDetail(" + json.dumps(dict(sid=-777,kind="anime",title=native_title)) + ", false)")),
                    "actual MAL-backed anime detail via exact negative SID")
            yield from wait(lambda: chip("mal") is not None and chip("mal").isVisible(), "native MAL exact rating")
            verify_icon("mal", "8.32", "https://myanimelist.net/anime/777")
            require(not find("libraryMalSeasonLink").isVisible(), "native MAL first season action duplicate hidden")
            verify_click("mal", "https://myanimelist.net/anime/777")
            yield from wait(lambda: len(variant(hub.property("seasonsAll"))) == 2, "native MAL seasons")
            hub.setProperty("seasonLabel", variant(hub.property("seasonsAll"))[1]["label"])
            hub.setProperty("seasonIdx", 1)
            yield from wait(lambda: find("libraryMalSeasonLink").isVisible(), "distinct season MAL link")
            require(find("libraryMalSeasonLink").isVisible(), "distinct verified second-season MAL link preserved")
            native_doc["show"]["ids"]["mal"] = 779
            si._bump()
            yield from wait(lambda: chip("mal") is None or not chip("mal").isVisible(), "wrong MAL cache ID discarded")
            require(not si.openRatingLink("mal", "https://myanimelist.net/anime/777", native_title),
                    "mis-keyed native MAL cache cannot leave stale link")
            require(not unexpected, "MAL UI fixture performed no external network/account action")

        seq = checks()
        def step():
            try:
                QTimer.singleShot(max(0, next(seq)), step)
            except StopIteration:
                host.close()
            except Exception:
                failures.append(traceback.format_exc())
                print(failures[-1], flush=True)
                host.close()
        QTimer.singleShot(1300, step)

    main._selftest = selftest
    rc = main.main()
    print(f"{len(passed)} ratings-link assertions passed", flush=True)
    return int(bool(rc or failures or not passed))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screen")
    parser.add_argument("--one-window", action="store_true")
    parser.add_argument("--lib-dir")
    with tempfile.TemporaryDirectory(prefix="goodmpv-ratings-", ignore_cleanup_errors=True) as folder:
        sys.exit(run(parser.parse_args(), Path(folder)))



