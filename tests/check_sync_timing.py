"""Offline deterministic tests for the SyncPlay clock calculations."""
import unittest

from goodmpv.sync_timing import measure, lead_time, project_position, MAX_RTT


class SyncTimingTests(unittest.TestCase):
    def test_symmetric_clock_offset_and_latency(self):
        # Different monotonic origins; 100 ms each way, no preparation.
        o, rtt = measure(100, 900.1, 900.1, 100.2)
        self.assertAlmostEqual(800, o)
        self.assertAlmostEqual(.2, rtt)
        # Remote clock can equally well be behind the initiating clock.
        o, rtt = measure(900, 100.1, 100.1, 900.2)
        self.assertAlmostEqual(-800, o)
        self.assertAlmostEqual(.2, rtt)

    def test_preparation_time_is_not_network_latency(self):
        o, rtt = measure(10, 50.15, 55.15, 15.3)
        self.assertAlmostEqual(40, o)
        self.assertAlmostEqual(.3, rtt)

    def test_asymmetric_path_and_jitter_bound(self):
        # Actual offset 80, forward delay .3 / backward .1.
        o, rtt = measure(20, 100.3, 102.3, 22.4)
        self.assertAlmostEqual(80.1, o)
        self.assertAlmostEqual(.4, rtt)
        self.assertLessEqual(abs(o - 80), rtt / 2 + 1e-9)

    def test_invalid_exchange_and_outliers(self):
        for ts in [(1, 3, 2, 2), (2, 3, 3, 1), (1, 3, 5, 2),
                   (1, 2, 2, 1 + MAX_RTT + 1), (1, float("nan"), 1, 2),
                   (None, 1, 1, 2), (1, 2, float("inf"), 3),
                   (True, 2, 2, 3)]:
            self.assertIsNone(measure(*ts), ts)

    def test_lead_is_adaptive_and_bounded(self):
        self.assertEqual(.75, lead_time([]))
        self.assertEqual(.75, lead_time([.1, .2, .4]))
        self.assertAlmostEqual(2.45, lead_time([.2, 3.0, 1.0]))
        self.assertEqual(4, lead_time([MAX_RTT]))
        self.assertAlmostEqual(1.75, lead_time([2, 99999, -10, float("nan"), None]))

    def test_late_commit_projects_media_position(self):
        self.assertEqual(60, project_position(60, 1000, 997, 1))
        self.assertEqual(60, project_position(60, 1000, 1000, 1))
        self.assertAlmostEqual(62.5, project_position(60, 1000, 1002.5, 1))
        self.assertAlmostEqual(63.75, project_position(60, 1000, 1002.5, 1.5))

    def test_invalid_position_projection(self):
        for args in [(-1, 10, 10, 1), (1, float("nan"), 10, 1),
                     (1, 10, float("inf"), 1), (1, 10, 10, 0),
                     (None, 10, 10, 1)]:
            with self.assertRaises(ValueError):
                project_position(*args)


if __name__ == "__main__":
    unittest.main()

