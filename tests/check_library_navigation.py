"""Isolated Recently watched Back/Forward navigation regression.

Run using the app Python/libmpv:
  python -B tests/check_library_navigation.py --screen NAME [--one-window] [--lib-dir PATH]
Exercises actual QML card delegates and X1/X2 mouse-button events in the
normal main.py entry point. All Library/account metadata and art are synthetic.
No actual media playback, private settings, real network, or desktop input.
"""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import traceback

from check_ar_status_integration import FILES, fixture_lists, synthetic_profile, variant, walk


def run(args):
    from PySide6.QtCore import QEvent, QPointF, QTimer, Qt
    from PySide6.QtGui import QGuiApplication, QImage, QColor, QMouseEvent
    from PySide6.QtQml import QQmlExpression, qmlContext
    from PySide6.QtTest import QTest

    with tempfile.TemporaryDirectory(prefix="goodmpv-library-navigation-", ignore_cleanup_errors=True) as folder:
        base = Path(folder)
        synthetic_profile(base)
        cfg = json.loads((base / "settings.json").read_text(encoding="utf-8"))
        # No provider credentials even simulated for this navigation-only test.
        cfg.update(ssKey="", autoUpdate=False, autoScan=False, posters=False,
                   winW=1280, winH=720, skLib=False)
        (base / "settings.json").write_text(json.dumps(cfg), encoding="utf-8")
        os.environ.update(GOODMPV_HOME=folder, GOODMPV_NOFOCUS="1", GOODMPV_SELFTEST=folder,
                          GOODMPV_ONEWINDOW="1" if args.one_window else "0",
                          GOODMPV_TESTSCREEN=args.screen)
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from goodmpv import paths, library, showinfo, subavailability, console
        if args.lib_dir:
            paths.LIB = str(Path(args.lib_dir).resolve())
        # Protect synthetic fixtures and avoid all media/player and network work.
        library.Library._startThumbs = lambda self: None
        subavailability.probe_embedded = lambda *a, **kw: "no"
        import urllib.request
        unexpected = []
        def no_network(*a, **kw):
            unexpected.append(True)
            raise AssertionError("unexpected real network in isolated navigation test")
        urllib.request.urlopen = no_network
        console._real_urlopen = no_network

        # Distinct local artwork for each route; no URL can escape to a server.
        def poster(name, color, target=None):
            image = QImage(80, 120, QImage.Format_RGB32)
            image.fill(QColor(color))
            p = target if target is not None else base / (name + ".png")
            assert image.save(str(p))
            return "file:///" + p.as_posix() if target is not None else p.as_uri()
        # The startup scan rediscovers actual folder artwork rather than
        # retaining a cache-only poster outside the fixture library.
        art_local = poster("local-show", "#266E88", (base / "media" / FILES["e1"]).parent / "poster.png")
        art_recent = poster("remote-recent", "#98395D")
        art_next = poster("remote-next", "#467F39")
        art_by_key = {"local": art_local, "recent": art_recent, "next": art_next}
        showinfo.poster_url = lambda p, size="m": art_by_key.get(p, "")

        media = base / "media"
        parsed = [library.parse(str(media / v), str(media)) for v in FILES.values()]
        art = {str((media / FILES["e1"]).parent): art_local}
        (base / "library.json").write_text(json.dumps(dict(root=str(media), items=parsed, art=art)),
                                           encoding="utf-8")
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
            lib = ctx.contextProperty("library")
            si = ctx.contextProperty("showInfo")
            simkl = ctx.contextProperty("simkl")
            hub = next(i for i in walk(root.contentItem()) if i.objectName() == "libraryHub")
            lib._stillsBusy = True
            si._bg = lambda *a, **kw: None
            simkl._bg = lambda *a, **kw: None
            simkl._token = lambda: "synthetic-navigation-account"
            items, catalog, cal = fixture_lists()
            # Remote-only Recently watched entry has two actual seasons, not
            # a fabricated hub.cur. The other remote is a My List entry.
            for row in items:
                sid = row["ids"]["simkl"]
                key = {101: "local", 102: "next", 104: "recent"}.get(sid, "")
                row["poster"] = key
                catalog[sid]["show"]["poster"] = key
                if sid == 104:
                    row.update(total=4, count=4, watched=[[1,1],[1,2],[2,1],[2,2]],
                               last="S02E02")
                    catalog[sid]["eps"] = [
                        dict(type="episode", season=sea, episode=ep,
                             title=f"Recent episode {sea}.{ep}", aired=True)
                        for sea in (1, 2) for ep in (1, 2)]
            si._mem.update(catalog)
            si._calSk = cal
            simkl.remote = items
            simkl.changed.emit()

            def find(name, parent=None):
                return next((i for i in walk(parent or hub) if i.objectName() == name), None)

            def value(item, key):
                return variant(item.property(key))

            def evaluate(item, expr):
                q = QQmlExpression(qmlContext(item), item, expr)
                out = q.evaluate()
                assert not q.hasError(), q.error().toString()
                return variant(out[0] if isinstance(out, tuple) else out)

            def cards_under(shelf):
                p = find(shelf)
                return [i for i in walk(p) if i.objectName()=="libraryShelfCard"] if p else []

            def card(shelf,title):
                return next((i for i in cards_under(shelf) if (value(i,"card") or {}).get("title")==title), None)

            def visible_rows():
                return [i for i in walk(hub) if i.objectName()=="libraryEpisodeRow" and i.isVisible()]

            def wait(pred,label,limit=100):
                for _ in range(limit):
                    if pred():
                        return
                    yield 70
                raise AssertionError(f"{label}: page={value(hub,'page')!r}, "
                                     f"cur={value(hub,'cur')!r}, rows={len(visible_rows())}")

            def click_card(shelf,title):
                item=card(shelf,title)
                assert item is not None and item.isVisible(), (shelf,title)
                pt=item.mapToScene(QPointF(item.width()/2,item.height()/3)).toPoint()
                QTest.mouseClick(root,Qt.LeftButton,Qt.NoModifier,pt)
                if hub.property("page")=="home":
                    # Non-activated isolated windows can consume the first
                    # synthetic click. Invoke the actual card's MouseArea
                    # signal, preserving its opener and scope bindings.
                    area=next(i for i in item.childItems() if "MouseArea" in i.metaObject().className())
                    evaluate(area,"clicked(null)")
                assert hub.property("page")=="show",(shelf,title,"click did not open detail")

            def side(which):
                button=Qt.BackButton if which=="back" else Qt.ForwardButton
                p=QPointF(root.width()/2, root.height()/2)
                # QTest sends the actual side-button event to QML's mapped
                # Back/Forward mouse area, without moving the desktop mouse.
                QTest.mouseClick(root,button,Qt.NoModifier,p.toPoint())

            def expect_detail(title, poster_url, remote, episodes, *, sid=None, mylist=False):
                cur=value(hub,"cur") or {}
                assert hub.property("page")=="show" and cur.get("title")==title,(title,cur)
                assert bool(cur.get("remote"))==remote,(title,cur)
                if remote:
                    assert cur.get("sid")==sid and cur.get("skKind")=="tv",(title,cur)
                else:
                    assert cur.get("id") and hub.property("curId")==cur["id"],cur
                assert bool(hub.property("myListDetail"))==mylist,(title,"wrong entry scope")
                si_data=value(hub,"si") or {}
                assert si_data.get("ok") is True and si_data.get("title")==title,(title,si_data)
                art_item=find("libraryShowArt")
                art_card=value(art_item,"card") or {}
                assert art_card.get("art")==poster_url,(title,"wrong displayed poster",art_card.get("art"))
                all_seasons=value(hub,"seasonsAll") or []
                actual={f"S{int(e.get('season',0)):02d}E{int(e.get('episode',0)):02d}"
                        for season in all_seasons for e in (season.get("eps") or [])}
                assert actual==set(episodes),(title,actual,episodes)
                assert visible_rows(),(title,"no actual episode delegates")

            def ready(title):
                cur=value(hub,"cur") or {}
                data=value(hub,"si") or {}
                return hub.property("page")=="show" and cur.get("title")==title and data.get("ok") is True and bool(visible_rows())

            recent_codes={"S01E01","S01E02","S02E01","S02E02"}
            local_codes={"S01E01","S01E02","S01E03"}
            next_codes={"S02E12"}

            def sequence():
                yield from wait(lambda: hub.property("page")=="home" and card("libraryRecentlyWatched","Recent Only") is not None
                                and card("libraryRecentlyWatched","Synthetic Series") is not None,
                                "Recently watched fixtures")
                require(host.oneWindow==args.one_window, "actual requested window mode")
                click_card("libraryRecentlyWatched","Recent Only")
                yield from wait(lambda:ready("Recent Only"),"initial remote Recently watched")
                expect_detail("Recent Only",art_recent,True,recent_codes,sid=104)
                require(True,"remote Recently watched opens correct title, poster and four episodes")

                # Preserve a user-selected season, not just the default page.
                hub.setProperty("seasonLabel","Season 2")
                yield 150
                assert hub.property("seasonLabel")=="Season 2"
                for repeat in range(2):
                    side("back")
                    yield from wait(lambda:hub.property("page")=="home","X1 Back from remote detail")
                    side("forward")
                    yield from wait(lambda:ready("Recent Only"),"X2 Forward remote detail restored")
                    expect_detail("Recent Only",art_recent,True,recent_codes,sid=104)
                    assert hub.property("seasonLabel")=="Season 2","season selection not restored"
                    require(True,f"remote X1/X2 round trip {repeat+1}: identity, art, episodes and season")

                side("back")
                yield from wait(lambda:hub.property("page")=="home","remote back before fresh remote")
                click_card("libraryMyListShelf","Remote Series")
                yield from wait(lambda:ready("Remote Series"),"fresh different remote detail")
                expect_detail("Remote Series",art_next,True,next_codes,sid=102,mylist=True)
                assert not (value(root,"fwdStack") or []),"new remote route retained stale Forward"
                side("forward")
                yield 220
                expect_detail("Remote Series",art_next,True,next_codes,sid=102,mylist=True)
                require(True,"fresh remote navigation clears stale Forward from empty local id")

                side("back")
                yield from wait(lambda:hub.property("page")=="home","My List Back")
                side("forward")
                yield from wait(lambda:ready("Remote Series"),"My List Forward")
                expect_detail("Remote Series",art_next,True,next_codes,sid=102,mylist=True)
                require(True,"My List route retains its own identity and My List scope")

                side("back")
                yield from wait(lambda:hub.property("page")=="home","home before local Recent")
                click_card("libraryRecentlyWatched","Synthetic Series")
                yield from wait(lambda:ready("Synthetic Series"),"local Recently watched initial")
                expect_detail("Synthetic Series",art_local,False,local_codes)
                require(True,"local Recently watched resolves its local entry and art")
                side("back")
                yield from wait(lambda:hub.property("page")=="home","local Back")
                side("forward")
                yield from wait(lambda:ready("Synthetic Series"),"local Forward")
                expect_detail("Synthetic Series",art_local,False,local_codes)
                require(True,"local X1/X2 restores merged episode list and correct poster")

                side("back")
                yield from wait(lambda:hub.property("page")=="home","local Back before deleted target")
                # Simulate disappearance from this process's synthetic Library.
                # No user files are removed; the history route still references the prior id.
                lib._build([x for x in parsed if x.get("show")!="Synthetic Series"])
                lib.changed.emit()
                side("forward")
                yield 250
                assert hub.property("page")=="home" and not (value(root,"fwdStack") or []),(
                    "missing local route should not open a blank detail")
                require(True,"invalid local Forward target safely stays at Library home")
                require(not unexpected,"no external network requests")

            gen=sequence()
            def step():
                try:
                    delay=next(gen)
                    QTimer.singleShot(delay,step)
                except StopIteration:
                    host.close()
                except Exception:
                    failures.append(traceback.format_exc())
                    host.close()
            QTimer.singleShot(900,step)
            # Defensive timeout; temporary profile must never leave app running.
            def watchdog():
                if not failures and not passed:
                    failures.append("navigation test did not start")
                if host.isVisible():
                    failures.append("navigation test timed out")
                    host.close()
            QTimer.singleShot(60000,watchdog)

        main._selftest=selftest
        result=main.main()
        for failure in failures:
            print("FAIL:",failure)
        print(f"{len(passed)} Library navigation checks passed ({'one-window' if args.one_window else 'two-window'})",flush=True)
        return 1 if result or failures or len(passed)!=10 else 0


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--one-window",action="store_true")
    parser.add_argument("--screen",required=True,help="secondary monitor name substring")
    parser.add_argument("--lib-dir")
    sys.exit(run(parser.parse_args()))

