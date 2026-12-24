"""Offline native Host.resizeCentered geometry regression (no app or windows)."""
from pathlib import Path
import sys
import unittest

from PySide6.QtCore import QRect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv.host import Host


class GeometryOnlyHost:
    """Use production centering code with exact Qt geometry, no window creation."""
    resizeCentered = Host.resizeCentered

    def __init__(self, x, y, w, h, minw=720, minh=420):
        self.rect = QRect(x, y, w, h)
        self.calls = []
        self.minimum = (minw, minh)

    def geometry(self):
        return QRect(self.rect)

    def minimumWidth(self):
        return self.minimum[0]

    def minimumHeight(self):
        return self.minimum[1]

    def setGeometry(self, rect):
        self.rect = QRect(rect)
        self.calls.append(QRect(rect))


class CenteringTests(unittest.TestCase):
    def test_same_size_never_calls_setgeometry(self):
        for w, h in ((1280, 720), (1279, 719), (720, 421), (900, 501)):
            with self.subTest(size=(w, h)):
                host = GeometryOnlyHost(-1801, 251, w, h)
                initial = host.geometry()
                for _ in range(50):
                    host.resizeCentered(w, h)
                self.assertEqual(host.geometry(), initial)
                self.assertEqual(host.calls, [])

    def test_same_size_after_minimum_clamp_noop(self):
        host = GeometryOnlyHost(120, 90, 720, 420)
        host.resizeCentered(320, 180)
        self.assertEqual(host.geometry(), QRect(120, 90, 720, 420))
        self.assertEqual(host.calls, [])

    def test_real_resize_keeps_midpoint(self):
        host = GeometryOnlyHost(-1730, -85, 1280, 720)
        host.resizeCentered(800, 480)
        self.assertEqual(host.geometry(), QRect(-1490, 35, 800, 480))
        self.assertEqual(len(host.calls), 1)
        host.resizeCentered(1280, 720)
        self.assertEqual(host.geometry(), QRect(-1730, -85, 1280, 720))

    def test_odd_even_resize_roundtrip_has_no_drift(self):
        host = GeometryOnlyHost(-1000, 151, 1280, 721)
        initial = host.geometry()
        for _ in range(20):
            host.resizeCentered(1279, 720)
            host.resizeCentered(1280, 721)
        self.assertEqual(host.geometry(), initial)
        self.assertEqual(len(host.calls), 40)

    def test_changed_size_clamps_then_stabilizes(self):
        host = GeometryOnlyHost(400, 300, 900, 500)
        host.resizeCentered(320, 180)
        expected = QRect(490, 340, 720, 420)
        self.assertEqual(host.geometry(), expected)
        for _ in range(20):
            host.resizeCentered(320, 180)
        self.assertEqual(host.geometry(), expected)
        self.assertEqual(host.calls, [expected])


if __name__ == "__main__":
    unittest.main(verbosity=2)
