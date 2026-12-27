"""Focused synthetic frame decode/store tests; no real player, media, files or UI."""
import os
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QSize, QUrl
from PySide6.QtGui import QColor, QGuiApplication, QImage
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtTest import QTest
from goodmpv.transition_frame import (MotionFrame, TransitionImageProvider,
    clear_frame, clear_frames, decode_window_frame, store_frame)

APP = QGuiApplication.instance() or QGuiApplication([])
COLORS = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (31, 73, 129)]


def raw(fmt="bgr0", w=2, h=2):
    channels = 3 if fmt.endswith("24") else 4
    stride = ((w * channels + 3) // 4) * 4 + 4
    data = bytearray()
    for y in range(h):
        for x in range(w):
            r, g, b = COLORS[(x + y * w) % len(COLORS)]
            data += bytes((b, g, r) if fmt.startswith("bgr") else (r, g, b))
            if channels == 4:
                data.append(0)  # transparent/unused byte MUST stay opaque
        data += bytes(stride - w * channels)
    return {"w": w, "h": h, "stride": stride, "format": fmt, "data": bytes(data)}


def color(image, x=0, y=0):
    return image.pixelColor(x, y).getRgb()


def solid(rgb):
    image = QImage(8, 4, QImage.Format_RGB888)
    image.fill(QColor(*rgb))
    return image


class TransitionFrameTests(unittest.TestCase):
    def setUp(self):
        clear_frames()
        self.provider = TransitionImageProvider()

    def tearDown(self):
        clear_frames()

    def get(self, token, req=None, size=None):
        return self.provider.requestImage(token, size if size is not None else QSize(),
                                          req if req is not None else QSize())

    def test_exact_formats_stride_and_opaque_channels(self):
        for fmt in ("bgr0", "bgra", "rgb0", "rgba", "rgb24", "bgr24"):
            with self.subTest(fmt=fmt):
                node = raw(fmt)
                if fmt in ("bgra", "rgb0"):
                    node["format"] = fmt.encode("ascii")
                image, w, h = decode_window_frame(node)
                self.assertIsNotNone(image)
                self.assertEqual((w, h), (2, 2))
                self.assertFalse(image.hasAlphaChannel())
                for idx, rgb in enumerate(COLORS):
                    self.assertEqual(color(image, idx % 2, idx // 2), (*rgb, 255))

    def test_invalid_formats_and_dimensions(self):
        base = raw()
        for update in ({"format": "yuv420p"}, {"format": b"\xff"}, {"w": 0}, {"h": -1},
                       {"w": True}, {"w": 2.1}, {"h": 999999}, {"stride": 1},
                       {"stride": -12}, {"stride": 1 << 29}, {"data": b"\0" * 3},
                       {"data": [255] * 24}, {"format": None}):
            with self.subTest(update=str(update)[:100]):
                self.assertEqual(decode_window_frame(dict(base, **update)), (None, 0, 0))
        self.assertEqual(decode_window_frame(None), (None, 0, 0))
        self.assertEqual(decode_window_frame({}), (None, 0, 0))

    def test_downscale_bounds_and_original_readiness_dimensions(self):
        w, h = 1920, 1080
        # One opaque color with zero fourth byte over source bigger than cache cap.
        image, rw, rh = decode_window_frame({"w": w, "h": h, "stride": w * 4,
            "format": "bgr0", "data": bytes((129, 73, 31, 0)) * (w * h)})
        self.assertIsNotNone(image)
        self.assertEqual((rw, rh), (w, h))
        self.assertEqual((image.width(), image.height()), (1600, 900))
        self.assertEqual(color(image, 800, 450), (31, 73, 129, 255))

    def test_external_backing_detached(self):
        node = raw()
        node["data"] = bytearray(node["data"])
        image, _, _ = decode_window_frame(node)
        node["data"][:] = bytes(len(node["data"]))
        self.assertEqual(color(image), (255, 0, 0, 255))
        self.assertTrue(store_frame("g1-old", image))
        image.fill(QColor("blue"))
        self.assertEqual(color(self.get("g1-old")), (255, 0, 0, 255))

    def test_exact_token_and_no_fallback(self):
        self.assertIs(MotionFrame, TransitionImageProvider)
        self.assertTrue(store_frame("1-old", solid((255, 0, 0))))
        self.assertTrue(store_frame("2-new", solid((0, 0, 255))))
        self.assertEqual(color(self.get("1-old")), (255, 0, 0, 255))
        self.assertEqual(color(self.get("2-new")), (0, 0, 255, 255))
        for invalid in ("../1-old", "1-old?x", "1-old/extra", "", "x" * 100, "missing"):
            self.assertTrue(self.get(invalid).isNull())
            if invalid != "missing":
                self.assertFalse(store_frame(invalid, solid((0, 0, 0))))
        clear_frame("1-old")
        self.assertTrue(self.get("1-old").isNull())
        self.assertFalse(self.get("2-new").isNull())
        clear_frames()
        self.assertTrue(self.get("2-new").isNull())

    def test_provider_detaches_mutation_and_reports_original_size(self):
        self.assertTrue(store_frame("one", solid((31, 73, 129))))
        result = self.get("one")
        result.fill(QColor("red"))
        self.assertEqual(color(self.get("one")), (31, 73, 129, 255))
        size = QSize()
        result = self.get("one", QSize(4, 4), size)
        self.assertEqual((size.width(), size.height()), (8, 4))
        self.assertEqual((result.width(), result.height()), (4, 2))
        result = self.get("one", QSize(800, 800))
        self.assertEqual((result.width(), result.height()), (8, 4))

    def test_bounded_fifo_and_unique_token_replace(self):
        for k in range(4):
            self.assertTrue(store_frame(str(k), solid((k, 0, 0))))
        self.assertTrue(self.get("0").isNull())
        for k in range(1, 4):
            self.assertEqual(color(self.get(str(k))), (k, 0, 0, 255))
        self.assertTrue(store_frame("1", solid((20, 0, 0))))
        self.assertEqual(color(self.get("1")), (20, 0, 0, 255))
        self.assertTrue(store_frame("4", solid((40, 0, 0))))
        self.assertTrue(self.get("2").isNull())
        self.assertFalse(self.get("1").isNull())

    def test_actual_qml_provider_uses_exact_fresh_url(self):
        # Real QML Image loads the provider via Qt's own loader (no desktop).
        self.assertTrue(store_frame("qml-old", solid((255, 0, 0))))
        self.assertTrue(store_frame("qml-new", solid((0, 0, 255))))
        engine = QQmlEngine()
        engine.addImageProvider("motionframe", TransitionImageProvider())
        component = QQmlComponent(engine)
        component.setData(b"""import QtQuick
Image { property int statusValue: status; source: "image://motionframe/qml-old"
        cache: false; asynchronous: true }""", QUrl())
        item = component.create()
        self.assertIsNotNone(item, component.errorString())
        def wait_ready():
            for _ in range(100):
                if item.property("statusValue") == 1:
                    break
                QTest.qWait(5)
            self.assertEqual(item.property("statusValue"), 1)
            self.assertEqual(item.property("sourceSize"), QSize(8, 4))
        try:
            wait_ready()
            clear_frame("qml-old")
            item.setProperty("source", QUrl("image://motionframe/qml-new"))
            wait_ready()
            self.assertEqual(item.property("source"), QUrl("image://motionframe/qml-new"))
        finally:
            item.deleteLater()
            engine.deleteLater()
            APP.processEvents()
    def test_qt_reader_and_clear_same_token_threads(self):
        self.assertTrue(store_frame("thread", solid((31, 73, 129))))
        def read():
            result = self.get("thread")
            if not result.isNull():
                self.assertEqual(color(result), (31, 73, 129, 255))
            return result
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(read) for _ in range(120)]
            clear_frame("thread")
            results = [f.result() for f in futures]
        self.assertTrue(self.get("thread").isNull())
        for result in results:
            if not result.isNull():
                self.assertEqual(color(result), (31, 73, 129, 255))


if __name__ == "__main__":
    unittest.main(verbosity=2)
