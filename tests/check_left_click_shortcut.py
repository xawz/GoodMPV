"""Real GoodMPV GUI check for configurable left/right click shortcuts and held-button wheel chords.

Run with the normal Python/libmpv:
    python -B tests/check_left_click_shortcut.py [--one-window] [--screen NAME] [--lib-dir PATH]
Uses synthetic silent audio, a temporary profile, and Qt events to the test window only.
"""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import traceback
import wave

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QMouseEvent, QWheelEvent
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def walk(item):
    yield item
    for child in item.childItems():
        yield from walk(child)


def run(args):
    with tempfile.TemporaryDirectory(prefix="goodmpv-left-click-", ignore_cleanup_errors=True) as folder:
        base = Path(folder)
        os.environ.update(GOODMPV_HOME=folder, GOODMPV_NOFOCUS="1", GOODMPV_SELFTEST=folder,
                          GOODMPV_ONEWINDOW="1" if args.one_window else "0")
        if args.screen:
            os.environ["GOODMPV_TESTSCREEN"] = args.screen
        seed = dict(kPlay=["Space", "MouseMiddle"], scrollKeys=True, vol=0, lastVolume=0,
                    remVol=False, autoUpdate=False, autoScan=False, firstRun=False, ssAuto=False,
                    ssSync="Off", ssSave=False, subLang="Off", hideDelay="Never")
        (base / "settings.json").write_text(json.dumps(seed), encoding="utf-8")
        sample = base / "silence.wav"
        with wave.open(str(sample), "wb") as f:
            f.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            f.writeframes(b"\0\0" * 8000 * 180)
        from goodmpv import paths
        if args.lib_dir:
            paths.LIB = str(Path(args.lib_dir).resolve())
        sys.argv = ["main.py", str(sample)]
        import main
        from goodmpv.settings import Settings

        passed, failures = [], []

        def require(condition, label):
            assert condition, label
            passed.append(label)
            print("PASS:", label, flush=True)

        def selftest(engine, _):
            root = engine.rootObjects()[0]
            host = main.player.HOST
            video = root.findChild(main.MpvItem)
            st = engine.rootContext().contextProperty("settings")
            wait_click = QGuiApplication.styleHints().mouseDoubleClickInterval() + 160

            def cmd(s):
                root.setProperty("selftestCmd", s)

            def find(name):
                item = next((i for i in walk(root.contentItem()) if i.objectName() == name and i.isVisible()), None)
                assert item is not None, name
                return item

            def center():
                return QPoint(root.width() // 2, root.height() // 2)

            def plain_click(button=Qt.LeftButton, pt=None):
                QTest.mouseClick(root, button, Qt.NoModifier, pt if pt is not None else center())

            def click_item(item):
                p = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
                plain_click(pt=p.toPoint())

            def mouse_event(kind, p, button, buttons):
                p = QPointF(p)
                QGuiApplication.sendEvent(root, QMouseEvent(kind, p, root.mapToGlobal(p),
                                                            button, buttons, Qt.NoModifier))

            def wheel_combo(up, button=Qt.LeftButton, count=1, delta=120):
                p = QPointF(center())
                mouse_event(QEvent.MouseButtonPress, p, button, button)
                for _ in range(count):
                    QGuiApplication.sendEvent(root, QWheelEvent(p, root.mapToGlobal(p), QPoint(),
                        QPoint(0, delta if up else -delta), button, Qt.NoModifier, Qt.NoScrollPhase, False))
                mouse_event(QEvent.MouseButtonRelease, p, button, Qt.NoButton)

            def drag_click(button=Qt.LeftButton):
                p = QPointF(center())
                dest = p + QPointF(25, 12)
                mouse_event(QEvent.MouseButtonPress, p, button, button)
                mouse_event(QEvent.MouseMove, dest, Qt.NoButton, button)
                mouse_event(QEvent.MouseButtonRelease, dest, button, Qt.NoButton)

            def shortcut_add():
                click_item(find("shortcutAdd-kPlay"))
                assert root.property("keyCapture"), "actual + did not start shortcut capture"

            def paused():
                return video.property("paused")

            def muted():
                return video.property("muted")

            def keys():
                return st.get("kPlay")

            def migration_profile(name, profile):
                target = base / name
                target.mkdir()
                (target / "settings.json").write_text(json.dumps(profile), encoding="utf-8")
                old = paths._data
                try:
                    paths._data = str(target)
                    return Settings()
                finally:
                    paths._data = old

            def checks():
                require(host.oneWindow == args.one_window and not video.property("idle"), "actual player is ready")
                require(keys() == ["Space", "MouseMiddle", "MouseLeft"], "legacy implicit Left migrates into Play/Pause")
                require(st.get("kSeekFwd").count("MouseLeft+WheelUp") == 1
                        and st.keyClash("kPlay", "MouseLeft") == "", "plain Left does not collide with held-wheel shortcuts")
                legacy = migration_profile("sparse-legacy", dict(kMute=["MouseLeft"], scrollKeys=True))
                require("MouseLeft" not in legacy.get("kPlay") and legacy.get("kMute") == ["MouseLeft"],
                        "legacy explicit owner elsewhere is preserved")
                explicit = migration_profile("explicit-unbound", dict(kPlay=["Space"], leftClickKeys=True, scrollKeys=True))
                require(explicit.get("kPlay") == ["Space"], "explicit unbind is preserved")
                fresh = migration_profile("six-legacy", dict(kPlay=["A","B","C","D","E","F"], scrollKeys=True))
                require(fresh.get("kPlay") == ["A","B","C","D","E","F","MouseLeft"],
                        "migration preserves all legacy shortcuts")
                explicit.resetKey("kPlay")
                require(explicit.get("kPlay") == ["Space", "MouseMiddle", "MouseLeft"], "reset restores Left-click default")

                original_pause = paused()
                cmd("settings"); cmd("tab:keys"); cmd("sscroll:0")
                yield 350
                click_item(find("shortcutChip-kPlay-MouseLeft"))
                yield 100
                require("MouseLeft" not in keys(), "actual chip-click removes Left")
                shortcut_add()
                require(root.property("keyCapture"), "actual + button starts capture without recording its own release")
                plain_click()
                yield 100
                require(not root.property("keyCapture") and keys().count("MouseLeft") == 1, "next plain Left is captured")
                shortcut_add(); plain_click()
                yield 100
                require(keys().count("MouseLeft") == 1, "duplicate capture is deduplicated")
                click_item(find("shortcutChip-kPlay-MouseLeft"))
                yield 100
                shortcut_add(); wheel_combo(False)
                yield 500  # the capture wheel shield intentionally lasts 400 ms
                require("MouseLeft+WheelDown" in keys() and "MouseLeft" not in keys()
                        and not root.property("keyCapture"), "Left+wheel capture does not also bind plain Left")
                st.unbindKey("kPlay", "MouseLeft+WheelDown")
                yield 180  # allow the shortcut-chip Flow to polish after removing the chord
                shortcut_add(); plain_click(Qt.RightButton)
                yield 100
                require(not root.property("keyCapture") and "MouseRight" in keys() and "MouseLeft" not in keys(),
                        "plain Right records separately from Left")
                st.unbindKey("kPlay", "MouseRight")
                yield 180
                shortcut_add(); drag_click()
                yield 100
                require(not root.property("keyCapture") and "MouseLeft" not in keys(), "capture drag does not bind Left")
                shortcut_add(); QTest.keyClick(root, Qt.Key_Escape)
                yield 100
                require(root.property("settingsOpen") and not root.property("keyCapture") and "MouseLeft" not in keys(), "Escape cancels capture without closing Settings")
                shortcut_add(); plain_click()
                yield 100
                require("MouseLeft" in keys() and paused() == original_pause, "capture does not affect playback")
                cmd("done")
                yield 300
                saved = json.loads((base / "settings.json").read_text(encoding="utf-8"))
                require(saved.get("leftClickKeys") and "MouseLeft" in saved["kPlay"], "Done persists editable Left binding")

                before = paused(); plain_click()
                yield wait_click
                require(paused() != before, "mapped single Left pauses/resumes playback")
                plain_click()
                yield wait_click
                require(paused() == before, "second separate Left toggles back")

                st.unbindKey("kPlay", "MouseLeft")
                before = paused(); plain_click()
                yield wait_click
                require(paused() == before and "MouseLeft" not in Settings().get("kPlay"), "unbound click does nothing and survives reload")

                st.bindKey("kMute", "MouseLeft")
                before_mute, before_pause = muted(), paused(); plain_click()
                yield wait_click
                require(muted() != before_mute and paused() == before_pause, "rebound Left dispatches Mute, not hidden pause")
                st.bindKey("kPlay", "MouseLeft")
                require(st.keyClash("kPlay", "MouseLeft") == "Mute" and st.keyOwner("MouseLeft") == "Play / pause",
                        "duplicate plain token uses standard clash/first owner handling")
                before_mute, before_pause = muted(), paused(); plain_click()
                yield wait_click
                require(muted() == before_mute and paused() != before_pause, "duplicate binding fires only first action")

                st.unbindKey("kPlay", "MouseLeft")
                before_mute, before_pause = muted(), paused()
                cmd("poke")
                yield 100
                audio = next(i for i in walk(root.contentItem()) if i.property("tip") == "Audio" and i.isVisible())
                click_item(audio)
                yield wait_click
                require(root.property("openMenu") == "audio" and muted() == before_mute and paused() == before_pause,
                        "normal Audio button click remains a UI click")
                plain_click()
                yield wait_click
                require(root.property("openMenu") == "" and muted() == before_mute and paused() == before_pause,
                        "click to dismiss menu does not execute Left shortcut")
                host._focusClick = True
                plain_click()
                host._focusClick = False
                yield wait_click
                require(muted() == before_mute and paused() == before_pause, "focus-only click stays consumed")

                # A slow double-click must not execute a non-reversible/mapped shortcut.
                plain_click()
                yield min(340, QGuiApplication.styleHints().mouseDoubleClickInterval() - 50)
                # A real Qt double-click consists of a press/double-click/release on the second click.
                p = QPointF(center())
                mouse_event(QEvent.MouseButtonPress, p, Qt.LeftButton, Qt.LeftButton)
                mouse_event(QEvent.MouseButtonDblClick, p, Qt.LeftButton, Qt.LeftButton)
                mouse_event(QEvent.MouseButtonRelease, p, Qt.LeftButton, Qt.NoButton)
                yield wait_click + 650
                require(host._fs() and muted() == before_mute and paused() == before_pause,
                        f"double-click toggles fullscreen without Mute or Pause (fullscreen={host._fs()}, mute={muted()}, pause={paused()})")
                host.toggleFullscreen()
                yield 900

                st.unbindKey("kMute", "MouseLeft")
                st.bindKey("kPlay", "MouseLeft")
                before_pause = paused(); before_pos = video.property("position")
                wheel_combo(True)
                yield wait_click + 350
                require(paused() == before_pause and video.property("position") >= before_pos + 6,
                        "Left+wheel still seeks without a delayed pause")
                before_pause = paused(); QTest.mouseClick(root, Qt.MiddleButton, Qt.NoModifier, center())
                yield 250
                require(paused() != before_pause, "Middle mouse binding still works")
                before_pause = paused(); QTest.keyClick(root, Qt.Key_Space)
                yield 250
                require(paused() != before_pause, "Space binding still works")

                # Exercise the native drag filter without moving the person's actual window/cursor.
                moves = []; old_move = host.startMove
                host.startMove = lambda: moves.append(True)
                before_pause = paused()
                try:
                    drag_click()
                finally:
                    host.startMove = old_move
                yield wait_click
                require(moves and paused() == before_pause, "window drag route remains active and consumes the click")

                cmd("settings"); cmd("tab:keys"); cmd("sscroll:0")
                yield 250
                click_item(find("shortcutChip-kPlay-MouseLeft")); cmd("cancel")
                yield 200
                require("MouseLeft" in keys(), "Cancel restores shortcut edit snapshot")

                # A single RMB and its two held-wheel directions are three independent bindings.
                # Rebind a synthetic profile only; the shipped chapter/volume defaults do not change.
                require("MouseRight" not in keys() and st.keyOwner("MouseRight") == "",
                        "unconfigured profiles do not acquire a bare RMB binding")
                before_pause = paused(); plain_click(Qt.RightButton)
                yield wait_click
                require(paused() == before_pause, "unbound bare right click is inert")
                st.unbindKey("kChapNext", "MouseRight+WheelUp")
                st.unbindKey("kChapPrev", "MouseRight+WheelDown")
                cmd("settings"); cmd("tab:keys"); cmd("sscroll:0")
                yield 300
                shortcut_add()
                p = QPointF(center())
                mouse_event(QEvent.MouseButtonPress, p, Qt.RightButton, Qt.RightButton)
                yield 300
                require(root.property("keyCapture") and "MouseRight" not in keys(), "RMB capture waits for release")
                mouse_event(QEvent.MouseButtonRelease, p, Qt.RightButton, Qt.NoButton)
                yield 160
                require(not root.property("keyCapture") and keys().count("MouseRight") == 1,
                        "actual Play/Pause + records bare RMB without a scroll")
                for action, up in (("kVolUp", True), ("kVolDown", False)):
                    cmd("capture:" + action); wheel_combo(up, Qt.RightButton)
                    yield 500
                    chord = "MouseRight+Wheel" + ("Up" if up else "Down")
                    require(chord in st.get(action) and "MouseRight" not in st.get(action)
                            and not root.property("keyCapture"), action + " records only its RMB wheel direction")
                shortcut_add(); drag_click(Qt.RightButton)
                yield 100
                require(not root.property("keyCapture") and keys().count("MouseRight") == 1,
                        "right drag exits capture without adding an extra shortcut")
                before = list(keys()); shortcut_add(); QTest.keyClick(root, Qt.Key_Escape)
                yield 100
                require(list(keys()) == before and not root.property("keyCapture"), "Esc remains recorder cancellation")
                cmd("done")
                yield 200
                persisted = Settings()
                require("MouseRight" in persisted.get("kPlay") and "MouseRight+WheelUp" in persisted.get("kVolUp")
                        and "MouseRight+WheelDown" in persisted.get("kVolDown"),
                        "three independent bindings survive settings reload")
                before_pause = paused()
                mouse_event(QEvent.MouseButtonPress, p, Qt.RightButton, Qt.RightButton)
                yield 400
                require(paused() == before_pause, "RMB press alone does not execute a shortcut")
                mouse_event(QEvent.MouseButtonRelease, p, Qt.RightButton, Qt.NoButton)
                yield 200
                require(paused() != before_pause, "bare RMB release toggles Play/Pause once")
                before_pause = paused()
                vol = video.property("volume")
                wheel_combo(True, Qt.RightButton, count=2)
                yield 200
                require(video.property("volume") == vol + 10 and paused() == before_pause,
                        "held RMB + two wheel-up notches raises volume only")
                wheel_combo(False, Qt.RightButton)
                yield 200
                require(video.property("volume") == vol + 5 and paused() == before_pause,
                        "held RMB + wheel-down lowers volume only")
                wheel_combo(True, Qt.RightButton, delta=25)
                yield 200
                require(paused() == before_pause and video.property("volume") == vol + 5,
                        "below-notch wheel movement suppresses bare RMB")
                mouse_event(QEvent.MouseButtonPress, p, Qt.RightButton, Qt.RightButton)
                for phase, dy in ((Qt.ScrollBegin, 0), (Qt.ScrollUpdate, 2), (Qt.ScrollEnd, 0)):
                    QGuiApplication.sendEvent(root, QWheelEvent(p, root.mapToGlobal(p), QPoint(0, dy),
                        QPoint(), Qt.RightButton, Qt.NoModifier, phase, False))
                yield 750
                mouse_event(QEvent.MouseButtonRelease, p, Qt.RightButton, Qt.NoButton)
                yield 200
                require(paused() == before_pause, "pixel-only wheel scroll and late release never fire bare RMB")
                st.unbindKey("kVolUp", "MouseRight+WheelUp")
                vol = video.property("volume"); wheel_combo(True, Qt.RightButton)
                yield 200
                require(video.property("volume") == vol + 5 and paused() == before_pause,
                        "unassigned held wheel retains volume fallback and suppresses bare RMB")
                drag_click(Qt.RightButton)
                yield 200
                require(paused() == before_pause, "right drag is never a bare click")
                host._focusClick = True; plain_click(Qt.RightButton); host._focusClick = False
                yield 200
                require(paused() == before_pause, "right focus-only click is not a shortcut")
                cmd("audio"); plain_click(Qt.RightButton)
                yield 200
                require(root.property("openMenu") == "audio" and paused() == before_pause,
                        "right click with an open audio menu does not affect playback")
                cmd("close"); cmd("poke")
                yield 100
                target = audio.mapToScene(QPointF(audio.width() / 2, audio.height() / 2)).toPoint()
                plain_click(Qt.RightButton, target)
                yield 200
                require(paused() == before_pause, "right-click over a playback control is not a video shortcut")
                plain_click(Qt.RightButton)
                yield 200
                require(paused() != before_pause, "fresh plain RMB works after wheel and other gestures")
                cmd("settings"); cmd("tab:keys"); cmd("sscroll:0")
                yield 250
                click_item(find("shortcutChip-kPlay-MouseRight")); cmd("done")
                yield 200
                persisted = Settings()
                require("MouseRight" not in persisted.get("kPlay") and
                        "MouseRight+WheelDown" in persisted.get("kVolDown"), "removing RMB leaves its wheel shortcut intact")

            iterator = checks()
            def advance():
                try:
                    QTimer.singleShot(max(0, next(iterator)), advance)
                except StopIteration:
                    host.close()
                except Exception:
                    failures.append(traceback.format_exc())
                    print(failures[-1], flush=True)
                    host.close()
            QTimer.singleShot(2000, advance)

        main._selftest = selftest
        code = main.main()
        print(f"{len(passed)} mouse-shortcut regression assertions passed", flush=True)
        return 1 if code or failures or not passed else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--one-window", action="store_true")
    parser.add_argument("--screen")
    parser.add_argument("--lib-dir")
    sys.exit(run(parser.parse_args()))
