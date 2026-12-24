"""Focused actual GoodMPV player/QML sync-start smoke, no real room or network."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import traceback
import wave

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def run(args):
    with tempfile.TemporaryDirectory(prefix="goodmpv-sync-start-ui-", ignore_cleanup_errors=True) as tmp:
        os.environ.update(GOODMPV_HOME=tmp, GOODMPV_SELFTEST=tmp, GOODMPV_NOFOCUS="1", GOODMPV_ONEWINDOW="1" if args.one_window else "0")
        if args.screen:
            os.environ["GOODMPV_TESTSCREEN"] = args.screen
        base = Path(tmp)
        (base/"settings.json").write_text(json.dumps(dict(firstRun=False, autoScan=False, autoUpdate=False,
            posters=False, ssAuto=False, ssSync="Off", ssSave=False, subLang="Off", vol=0,
            remVol=False, hideDelay="Never", spReady=True)), encoding="utf-8")
        sample = base/"synthetic.wav"
        with wave.open(str(sample), "wb") as f:
            f.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            f.writeframes(b"\0\0" * 8000 * 40)
        from goodmpv import paths
        if args.lib_dir:
            paths.LIB = str(Path(args.lib_dir).resolve())
        sys.argv = ["main.py", str(sample)]
        import main
        errors, passed = [], []

        def require(condition, label):
            assert condition, label
            passed.append(label)
            print("PASS:", label, flush=True)

        def selftest(engine, _):
            root = engine.rootObjects()[0]
            p = root.findChild(main.MpvItem)
            sync = engine.rootContext().contextProperty("together")
            host = main.player.HOST
            wires = []
            def send(m):
                wires.append(m)
                b = ((m.get("Set") or {}).get("file") or {}).get("goodmpv") or {}
                control = b.get("sync")
                if not control or control.get("op") != "prepare":
                    return
                ready = dict(v=1, op="ready", id=control["id"], owner=control["owner"], t0=control["t0"],
                             t1=control["t0"] + 1000.08, t2=control["t0"] + 1000.26)
                f = dict(sync._fileMsg, goodmpv=dict(p=control["pos"], s=1.0, x=True, sync=ready))
                QTimer.singleShot(350, lambda: sync._msgSet({"user":{"Beta":{"room":{"name":"synthetic-room"}, "file":f}}}))
            sync._send = send
            def button():
                b = root.findChild(QQuickItem, "playbackPlayPause")
                assert b is not None
                return b
            def press():
                b = button()
                QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier,
                                 b.mapToScene(QPointF(b.width()/2, b.height()/2)).toPoint())
            def until(pred, label, n=50):
                for _ in range(n):
                    if pred():
                        return
                    yield 100
                raise AssertionError(label)
            def checks():
                assert host.oneWindow == args.one_window, "requested overlay mode not active"
                yield from until(lambda:p.syncReady() and not p.syncPaused(),"real test player ready")
                require(True,"real mpv file started, decoder ready")
                press()
                yield from until(p.syncPaused,"solo pause through UI")
                require(not sync.startPending,"outside-room ordinary Play/Pause unchanged")
                sync._room, sync._me, sync._state = "synthetic-room", "Alpha", "in"
                sync._sendFile()
                sync._users = {n:{"features":{"goodmpv":3}, "file":dict(sync._fileMsg), "isReady":True}
                               for n in ("Alpha","Beta")}
                sync.changed.emit()
                sync._watch.start()
                press()
                yield 100
                require(sync.startPending and p.syncPaused(), "real Play control holds actual mpv paused during preparation")
                require(button().property("glyph") == "clock" and "Cancel synchronized start" in button().property("tip"),
                        "pending control shows clock and cancel hint")
                yield from until(lambda:not sync.startPending and not p.syncPaused(),"actual deadline unpause")
                require(any(((m.get("State") or {}).get("playstate") or {}).get("paused") is False
                            for m in wires), "deadline releases actual player and reports ordinary State")
                press()
                yield from until(p.syncPaused,"pause")
                press()
                yield 80
                require(sync.startPending and p.syncPaused(),"second coordinated attempt remains paused")
                press()
                yield 1200
                require(not sync.startPending and p.syncPaused(),"second real click cancels before stale acknowledgement can resume")
                sync.leave(quiet=True)
            it = checks()
            def step():
                try:
                    QTimer.singleShot(max(0,next(it)), step)
                except StopIteration:
                    host.close()
                except Exception:
                    errors.append(traceback.format_exc())
                    print(errors[-1],flush=True)
                    sync.leave(quiet=True)
                    host.close()
            QTimer.singleShot(1300,step)
        main._selftest = selftest
        rc = main.main()
        print(f"{len(passed)} focused real-player SyncPlay UI checks passed",flush=True)
        return int(bool(rc or errors or not passed))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screen")
    parser.add_argument("--one-window", action="store_true")
    parser.add_argument("--lib-dir")
    sys.exit(run(parser.parse_args()))

