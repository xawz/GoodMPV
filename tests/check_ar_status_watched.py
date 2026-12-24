"""Focused real Library watched-row AR exclusion and queued-request cancellation.

No real account, provider, media playback or user profile. Run in one isolated
no-focus window on a dedicated test monitor.
"""
from collections import Counter
import datetime as dt
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import traceback
import wave

from check_ar_status_integration import walk, variant


def run(args, base):
    from PySide6.QtCore import QPointF, QTimer, Qt
    from PySide6.QtQml import QQmlExpression, qmlContext
    from PySide6.QtTest import QTest

    media = base / "media"
    folder = media / "Synthetic Series"
    folder.mkdir(parents=True)
    local = folder / "Synthetic.Series.S01E01.mkv"
    with wave.open(str(local), "wb") as f:
        f.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        f.writeframes(b"\0\0" * 800)
    (base / "settings.json").write_text(json.dumps(dict(
        libPath=str(media), autoScan=False, autoUpdate=False, firstRun=False,
        posters=False, ssKey="synthetic-key", ssAuto=False, ssSync="Off",
        ssSave=False, subLang="Off", skAuto=False, skLib=False, libZoom="100%"
    )), encoding="utf-8")
    os.environ.update(GOODMPV_HOME=str(base), GOODMPV_NOFOCUS="1",
                      GOODMPV_SELFTEST=str(base), GOODMPV_ONEWINDOW="1" if args.one_window else "0")
    if args.screen:
        os.environ["GOODMPV_TESTSCREEN"] = args.screen
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

    from goodmpv import paths, library, subavailability, console
    if args.lib_dir:
        paths.LIB = str(Path(args.lib_dir).resolve())
    library.Library._startThumbs = lambda self: None
    parsed = [library.parse(str(local), str(media))]
    (base / "library.json").write_text(json.dumps(dict(root=str(media), items=parsed, art={})), encoding="utf-8")

    import urllib.request
    unexpected = []
    def no_network(*a, **kw):
        unexpected.append(True)
        raise AssertionError("unexpected network attempt in isolated test")
    urllib.request.urlopen = no_network
    console._real_urlopen = no_network

    probes, calls = Counter(), Counter()
    entered, release = threading.Event(), threading.Event()
    sid = 101

    def probe(path, **kw):
        probes[path] += 1
        return "yes"

    def online(key, info, release_name, **kw):
        ep = info["episode"]
        calls[ep] += 1
        if ep == 3:
            entered.set()
            if not release.wait(12):
                raise AssertionError("mock provider not released")
        return "available"

    subavailability.probe_embedded = probe
    subavailability.check_arabic = online
    subavailability._PROVIDER_GAP = 0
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
        service = ctx.contextProperty("arStatus")
        lib = ctx.contextProperty("library")
        si = ctx.contextProperty("showInfo")
        simkl = ctx.contextProperty("simkl")
        hub = next(i for i in walk(root.contentItem()) if i.objectName() == "libraryHub")
        lib._stillsBusy = True
        si._bg = simkl._bg = lambda *a, **kw: None
        simkl._token = lambda: "fake-simkl"
        si._mem[sid] = dict(at=time.time(), kind="tv",
                            show=dict(title="Synthetic Series", year=2020, ids={"simkl": sid},
                                      status="airing", runtime=24, poster=""),
                            eps=[dict(type="episode", season=1, episode=n, title=f"Episode {n}",
                                      aired=True) for n in range(1, 6)])
        simkl.remote = [dict(ids={"simkl": sid}, title="Synthetic Series", kind="shows", year=2020,
                             poster="", status="watching", total=5, count=2, notAired=0,
                             watched=[[1, 1], [1, 2]], next="S01E03", last="S01E02",
                             lastAt=dt.datetime.now(dt.timezone.utc).isoformat())]
        simkl.changed.emit()

        def named(parent, name):
            return [i for i in walk(parent) if i.objectName() == name] if parent is not None else []

        def find(name):
            return next(iter(named(hub, name)), None)

        def evaluate(item, script):
            expr = QQmlExpression(qmlContext(item), item, script)
            value = expr.evaluate()
            assert not expr.hasError(), expr.error().toString()
            return variant(value[0] if isinstance(value, tuple) else value)

        def rows():
            return {int(evaluate(row, "modelData").get("episode", 0)): row
                    for row in named(find("libraryEpisodeList"), "libraryEpisodeRow")}

        def badges(row):
            return named(row, "libraryArBadge")

        def row_badge(ep):
            return next(iter(badges(rows().get(ep))), None)

        def card():
            shelf = find("libraryMyListShelf")
            return next((i for i in named(shelf, "libraryShelfCard")
                         if variant(i.property("card")).get("title") == "Synthetic Series"), None)

        def card_ep():
            c = card()
            return (variant(c.property("card")).get("arQuery", {}) or {}).get("episode") if c else None

        def click_card():
            c = card()
            assert c is not None and c.isVisible()
            pt = c.mapToScene(QPointF(c.width()/2, c.height()/3)).toPoint()
            QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier, pt)
            if hub.property("page") == "home":
                area = next(i for i in c.childItems() if "MouseArea" in i.metaObject().className())
                evaluate(area, "clicked(null)")
            assert hub.property("page") == "show" and hub.property("myListDetail")

        def wait(predicate, label, limit=75):
            for _ in range(limit):
                if predicate():
                    return
                yield 100
            raise AssertionError(f"timeout {label}; calls={calls}; probes={probes}; current rows={list(rows())}")

        def pulse():
            hub.setProperty("arPulse", hub.property("arPulse") + 1)

        def checks():
            assert host.oneWindow == args.one_window, "requested overlay mode not active"
            yield from wait(lambda: entered.is_set() and card_ep() == 3, "exact Home E03 lookup")
            require(calls == Counter({3: 1}) and not probes, "Home next E03 starts the only intended check")
            click_card()
            yield from wait(lambda: set(rows()) == {1, 2, 3, 4, 5}, "five real episode rows")
            data = {ep: evaluate(row, "modelData") for ep, row in rows().items()}
            require(bool(data[1].get("path")) and data[1].get("watched") is True and
                    data[2].get("simkl") is True and data[2].get("watched") is True,
                    "fixture actually contains one watched local episode and one watched remote episode")
            for ep in (1, 2):
                slot = find("libraryEpisodeList")
                row = rows()[ep]
                require(not badges(row) and not named(row, "librarySubSourceIcon") and
                        all(not b.property("active") for b in named(row, "libraryMyListEpisodeBadgeSlot")),
                        f"watched E{ep:02d} has no badge Image and no active badge loader")
            require(row_badge(3) is not None, "unwatched E03 retains the badge")
            # Scroll the real detail viewport until E04 is eligible. While E03
            # owns the network lock, E04 can queue but cannot call the provider.
            evaluate(hub, "scrollHome(320)")
            pulse()
            def fourth_pending():
                b = row_badge(4)
                if b is None:
                    return False
                q = variant(b.property("query"))
                target = service._target(b.property("path"), q)
                return target and target["slot"] in service._pending
            yield from wait(fourth_pending, "E04 waiting behind E03")
            si.watchEpisode(sid, 1, 4)
            yield from wait(lambda: 4 in rows() and evaluate(rows()[4], "modelData").get("watched") is True
                            and not row_badge(4), "marked E04 badge removed")
            require(4 not in calls, "mark-watched removes E04 loader before its queued online request")
            release.set()
            yield from wait(lambda: not service._pending and row_badge(3) is not None and
                            row_badge(3).property("badgeState") == "available", "unwatched E03 verified")
            for _ in range(3):
                pulse()
                yield 180
            require(not probes and all(ep not in calls for ep in (1, 2, 4)),
                    "watched local/remote/queued E04 make zero embedded or online calls despite repeated pulses")
            require(calls[3] == 1, "unwatched E03 checked once and confirmed")

            # A positive may stay cached, but its now-watched row must no
            # longer instantiate a badge; exact next E05 remains appropriate.
            si.watchEpisode(sid, 1, 3)
            yield from wait(lambda: 3 in rows() and evaluate(rows()[3], "modelData").get("watched") is True
                            and not row_badge(3), "verified E03 now watched has no badge")
            root.setProperty("selftestCmd", "home")
            yield from wait(lambda: hub.property("page") == "home" and card_ep() == 5,
                            "Home next advances to exact E05")
            yield from wait(lambda: calls[5] == 1 and not service._pending, "new exact E05 remains eligible")
            # A temporarily stale account next pointer must not resurrect a
            # watched episode/logo, even if a valid positive is cached.
            si._remote[sid]["next"] = "S01E03"
            si._makeLists()
            si._bump()
            yield from wait(lambda: card_ep() == 3 and card() is not None and
                            not named(card(), "libraryArBadge"), "stale watched Home target suppressed")
            pulse()
            yield 180
            require(not named(card(), "libraryArBadge") and calls[3] == 1,
                    "stale watched Home next cannot show cached logo or trigger a new check")
            require(calls == Counter({3: 1, 5: 1}) and not probes and not unexpected,
                    "no watched checks, only exact unwatched E03/E05, zero real network")

        seq = checks()
        def step():
            try:
                QTimer.singleShot(max(0, next(seq)), step)
            except StopIteration:
                host.close()
            except Exception:
                release.set()
                failures.append(traceback.format_exc())
                print(failures[-1], flush=True)
                host.close()
        QTimer.singleShot(1300, step)

    main._selftest = selftest
    rc = main.main()
    print(f"{len(passed)} watched-episode AR assertions passed", flush=True)
    return int(bool(rc or failures or not passed))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--screen")
    p.add_argument("--one-window", action="store_true")
    p.add_argument("--lib-dir")
    with tempfile.TemporaryDirectory(prefix="goodmpv-ar-watched-", ignore_cleanup_errors=True) as tmp:
        sys.exit(run(p.parse_args(), Path(tmp)))


