"""Windows GUI regression check for overlapping playback controls.

Run from the checkout, using the same Python and libmpv as main.py:
    python -B tests/check_playback_resize.py
    python -B tests/check_playback_resize.py --one-window
Optional: --screen NAME (a secondary monitor), --lib-dir PATH (existing libmpv).
Uses temporary settings and silent synthetic media; does not move the real mouse.
"""
import argparse
import ctypes
from ctypes import wintypes
from itertools import combinations
import json
import os
from pathlib import Path
import sys
import tempfile
import wave

from PySide6.QtCore import QTimer
from PySide6.QtQuick import QQuickItem
from PySide6.QtQml import QQmlExpression, qmlContext

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

u = ctypes.windll.user32
u.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
u.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                          ctypes.c_int, ctypes.c_int, wintypes.UINT)
SWP_NOZORDER_NOACTIVATE_NOOWNERZORDER = 0x0004 | 0x0010 | 0x0200


def native_resize(host, width, height, edge):
    hwnd = int(host.winId())
    rect = wintypes.RECT()
    assert u.GetWindowRect(hwnd, ctypes.byref(rect))
    scale = host.devicePixelRatio()
    w, h = round(width * scale), round(height * scale)
    x = rect.right - w if edge == "left" else rect.left
    y = rect.bottom - h if edge == "top" else rect.top
    assert u.SetWindowPos(hwnd, None, x, y, w, h, SWP_NOZORDER_NOACTIVATE_NOOWNERZORDER)


def check_layout(root, host, video, case):
    size, tracker, long_time, width, height, edge = case
    assert not video.property("idle"), "silent test media did not open"
    assert abs(root.width() - width) <= 1 and abs(root.height() - height) <= 1
    assert root.size() == host.size(), "interface and video host sizes disagree"

    def item(name):
        value = root.findChild(QQuickItem, name)
        assert value is not None, name
        return value

    area = item("playbackControls")
    bar = item("playbackBar")
    assert bar.isVisible()
    assert item("playbackTrackerButton").isVisible() == tracker
    groups = [item("playback" + name + "Group") for name in ("Left", "Middle", "Right")]
    boxes = []
    for group in groups:
        assert group.isVisible() and group.width() > 0 and group.height() > 0
        left, top = group.x(), group.y()
        right, bottom = left + group.width(), top + group.height()
        assert left >= -0.5 and right <= area.width() + 0.5, (group.objectName(), "horizontal overflow")
        assert top >= -0.5 and bottom <= area.height() + 0.5, (group.objectName(), "vertical overflow")
        boxes.append((left, top, right, bottom))
    for (a, b) in combinations(boxes, 2):
        overlap_x = min(a[2], b[2]) - max(a[0], b[0])
        overlap_y = min(a[3], b[3]) - max(a[1], b[1])
        assert overlap_x <= 0.5 or overlap_y <= 0.5, ("button groups overlap", boxes)
    assert area.y() + area.height() <= bar.height() + 0.5, "bar clips its controls"
    assert abs(video.property("subLift") - bar.height() / root.height()) < 0.01, "subtitle clearance"
    if long_time:
        assert item("playbackTime").property("text") == "12345:45:56 / 99999:59:59"
    if width >= 1280:
        assert not area.property("twoRows"), "wide window should restore its original single row"
        assert abs(groups[1].x() + groups[1].width() / 2 - area.width() / 2) < 1, "playback not centred"
    if width == 720 and size == "Large":
        assert area.property("twoRows"), "large buttons need two rows at minimum width"
        if tracker and long_time:
            assert not area.property("sidesFit"), "test must exercise the alternate two-row arrangement"


def run(args):
    with tempfile.TemporaryDirectory(prefix="goodmpv-resize-", ignore_cleanup_errors=True) as folder:
        base = Path(folder)
        os.environ.update(GOODMPV_HOME=folder, GOODMPV_NOFOCUS="1", GOODMPV_SELFTEST=folder,
                          GOODMPV_ONEWINDOW="1" if args.one_window else "0")
        if args.screen:
            os.environ["GOODMPV_TESTSCREEN"] = args.screen
        (base / "settings.json").write_text(json.dumps({
            "vol": 0, "lastVolume": 0, "remVol": False, "autoUpdate": False, "autoScan": False,
            "firstRun": False, "hideDelay": "Never",
            "ssAuto": False, "ssSync": "Off", "ssSave": False, "subLang": "Off",
        }), encoding="utf-8")
        sample = base / "silence.wav"
        with wave.open(str(sample), "wb") as media:
            media.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            media.writeframes(b"\0\0" * 8000 * 90)

        from goodmpv import paths
        if args.lib_dir:
            paths.LIB = str(Path(args.lib_dir).resolve())
        sys.argv = ["main.py", str(sample)]
        import main

        cases = [(size, tracker, False, width, height, edge)
                 for size in ("Compact", "Normal", "Large")
                 for tracker in (False, True)
                 for width, height, edge in ((1280, 720, "right"), (900, 500, "top"),
                                             (830, 500, "left"), (720, 420, "bottom-right"),
                                             (1280, 720, "right"))]
        cases.extend([("Large", True, True, 720, 420, "left"),
                      ("Large", True, True, 1280, 720, "right")])
        failures = []
        tested = []

        def selftest(engine, _):
            root = engine.rootObjects()[0]
            host = main.player.HOST
            video = root.findChild(main.MpvItem)
            st = engine.rootContext().contextProperty("settings")
            time_text = root.findChild(QQuickItem, "playbackTime")
            tracker_button = root.findChild(QQuickItem, "playbackTrackerButton")

            def advance():
                if len(tested) == len(cases):
                    host.close()
                    return
                case = cases[len(tested)]
                size, tracker, long_time, width, height, edge = case
                try:
                    assert host.oneWindow == args.one_window
                    st.set("barSize", size)
                    tracker_button.setVisible(tracker)
                    # Exercise timestamps longer than the synthetic media can produce.
                    if long_time:
                        expr = QQmlExpression(qmlContext(time_text), time_text,
                                              'text = "12345:45:56 / 99999:59:59"')
                        expr.evaluate()
                        assert not expr.hasError(), expr.error().toString()
                    root.setProperty("selftestCmd", "poke")
                    native_resize(host, width, height, edge)
                except Exception as exc:
                    failures.append((case, str(exc)))
                    tested.append(case)
                    QTimer.singleShot(0, advance)
                    return

                def verify():
                    try:
                        root.setProperty("selftestCmd", "poke")
                        check_layout(root, host, video, case)
                    except Exception as exc:
                        failures.append((case, str(exc)))
                    tested.append(case)
                    QTimer.singleShot(0, advance)

                QTimer.singleShot(350, verify)

            QTimer.singleShot(2500, advance)

        main._selftest = selftest
        code = main.main()
        for failure in failures:
            print("FAIL:", failure)
        print(f"{len(tested) - len(failures)}/{len(cases)} resize cases passed")
        return 1 if code or failures or len(tested) != len(cases) else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--one-window", action="store_true")
    parser.add_argument("--screen")
    parser.add_argument("--lib-dir")
    sys.exit(run(parser.parse_args()))
