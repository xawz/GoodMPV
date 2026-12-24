"""Offline conservative timeline/drift policy regression."""
from pathlib import Path
import math
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv.sync_drift import Correction, DriftPolicy, same_timeline, timeline_match


def f(name="Fargo.S04E01.1080p.x265-GRP.mkv", size=987654321, duration=3600.0):
    return {"name": name, "size": size, "duration": duration}


class DriftTests(unittest.TestCase):
    def test_exact_and_renamed_descriptor(self):
        self.assertEqual(timeline_match(f(), f()), "exact")
        spaced = f("Fargo  S04E01.mkv")
        self.assertEqual(timeline_match(spaced, spaced), "exact")
        self.assertEqual(timeline_match(spaced, f("Fargo S04E01.mkv")), "descriptor")
        self.assertFalse(same_timeline(spaced, f("Fargo S04E01.mkv", size=1)))
        self.assertEqual(timeline_match(f(), f("Fargo 4x01.mkv", duration=3600.5)), "descriptor")
        self.assertEqual(timeline_match(f("Film (2024).mkv"), f("Film.2024.1080p.mp4")), "descriptor")
        self.assertTrue(same_timeline(f("[Group] Synthetic Anime - 05 [1080p].mkv"),
                                      f("[Other] Synthetic Anime - 05 [720p].mkv")))
        self.assertFalse(same_timeline(f(), f("Fargo 4x01.mkv", duration=3600.501)))
        self.assertFalse(same_timeline(f(), f("Fargo 4x01.mkv", size=987654320)))

    def test_never_same_title_alone(self):
        for a, b in (
            ("Film (2024).mkv", "Film (2023).mkv"),
            ("Film (2024).mkv", "Film (2024) Extended.mkv"),
            ("Film.mkv", "Film.mp4"),
            ("Fargo S04E01.mkv", "Fargo S04E02.mkv"),
            ("Fargo S04E01.mkv", "Fargo S04E01-E02.mkv"),
            ("Fargo S04E01.mkv", "Fargo Episode 01.mkv"),
            ("日本 Show S01E01.mkv", "中国 Show S01E01.mkv"),
        ):
            with self.subTest(a=a, b=b):
                self.assertFalse(same_timeline(f(a), f(b)))

    def test_invalid_descriptor(self):
        bad = (None, {}, f(size=0), f(size=-10), f(size=True), f(size=987654321.1),
               f(size="hashed"), f(size=2**64), f(duration=True), f(duration=float("nan")),
               f(duration=float("inf")), f(duration=-3), f(name=""),
               f(name="Private file.mkv"), f(name="aa"*32),
               f(name="video.mp4#opaque"), f(name="video.mp4?secret"),
               f(name="C:/synthetic/Fargo.mkv"), f(name="AB\u202e.mkv"))
        for b in bad:
            with self.subTest(value=b):
                self.assertFalse(same_timeline(b, b))
                self.assertFalse(same_timeline(f(), b))

    def observe(self, p, t, gap, nominal=1., peer=None, uncertainty=0.,
                key="same-file-reference", **kw):
        return p.observe(t, key, gap, nominal, nominal if peer is None else peer, uncertainty, **kw)

    def test_nudge_both_directions_and_relative_speed(self):
        for nominal in (.5, 1., 2.):
            for sign in (-1, 1):
                p = DriftPolicy()
                self.assertEqual(self.observe(p, 1., sign*.4, nominal).kind, "none")
                a = self.observe(p, 2., sign*.4, nominal)
                self.assertEqual(a.kind, "nudge")
                self.assertTrue(.92 <= a.factor <= 1.08)
                self.assertLess((a.factor - 1) * sign, 0)
                self.assertEqual(self.observe(p, 3., sign*.1, nominal).factor, 1.)
        slow, fast = DriftPolicy(), DriftPolicy()
        for p, nominal in ((slow, .5), (fast, 2.)):
            self.observe(p, 1., .4, nominal)
        self.assertLess(self.observe(slow, 2., .4, .5).factor,
                        self.observe(fast, 2., .4, 2.).factor)

    def test_nudge_actually_closes_gap_against_measured_rate(self):
        for sign, rate in ((1, .95), (-1, 1.05)):
            p = DriftPolicy()
            self.observe(p, 1., sign*.2, peer=rate)
            a = self.observe(p, 2., sign*.2, peer=rate)
            self.assertEqual(a.kind, "nudge")
            self.assertLess(sign * (a.factor - rate), 0)
        for sign, rate in ((1, .92), (-1, 1.08)):
            p = DriftPolicy()
            self.observe(p, 1., sign*.2, peer=rate)
            self.assertEqual(self.observe(p, 2., sign*.2, peer=rate).factor, 1.)
        for sign, rate in ((1, 1.07), (-1, .93)):
            p = DriftPolicy()
            self.observe(p, 1., sign*.16, peer=rate)
            self.assertEqual(self.observe(p, 2., sign*.16, peer=rate).factor, 1.)

    def test_two_large_consistent_samples_and_rewind_setting(self):
        for gap in (-1.5, 1.5):
            p = DriftPolicy()
            self.assertEqual(self.observe(p, 1., gap).kind, "none")
            self.assertEqual(self.observe(p, 2., gap).kind, "seek")
            self.assertEqual(self.observe(p, 2., gap).kind, "none")
        p = DriftPolicy()
        self.observe(p, 1., 1.5, rewind=False)
        a = self.observe(p, 2., 1.5, rewind=False)
        self.assertEqual(a.kind, "nudge")
        self.assertLess(a.factor, 1.)
        p = DriftPolicy()
        self.observe(p, 1., -1.5, rewind=False, catch=False)
        self.assertEqual(self.observe(p, 2., -1.5, rewind=False, catch=False).kind, "seek")
        p = DriftPolicy()
        self.observe(p, 1., 1.5, rewind=False, catch=False)
        self.assertEqual(self.observe(p, 2., 1.5, rewind=False, catch=False).kind, "none")

    def test_jitter_duplicate_outlier_and_discontinuity(self):
        p = DriftPolicy()
        self.observe(p, 1., .35, uncertainty=.25)
        self.assertEqual(self.observe(p, 2., .35, uncertainty=.25).kind, "none")
        p.reset()
        self.observe(p, 1., 1.5)
        self.assertEqual(self.observe(p, 1.01, 1.5).kind, "none")
        self.assertEqual(self.observe(p, 2., -1.5).kind, "none")
        self.assertEqual(self.observe(p, 3., -6.).kind, "none")
        self.assertEqual(self.observe(p, 4., -5.9).kind, "seek")
        p.reset()
        self.observe(p, 1., 1.5, uncertainty=.4)
        self.assertEqual(self.observe(p, 2., 1.5, uncertainty=.4).kind, "nudge")

    def test_stale_and_identity_and_nominal_reset(self):
        p = DriftPolicy()
        self.observe(p, 1., 1.5)
        self.assertEqual(self.observe(p, 7.1, 1.5).kind, "none")
        self.assertEqual(self.observe(p, 8., 1.5, key="another-reference").kind, "none")
        self.assertEqual(self.observe(p, 9., 1.5, nominal=2., key="another-reference").kind, "none")
        self.assertEqual(self.observe(p, 10., 1.5, nominal=2., key="another-reference").kind, "seek")
        self.assertEqual(self.observe(p, 9., 1.5, nominal=2., key="another-reference").kind, "none")
        p.reset()
        self.assertEqual(self.observe(p, 11., 1.5).kind, "none")

    def test_unknown_stalled_mismatched_rate_unready(self):
        for pace in (0., .8, 1.5, float("nan"), float("inf"), True):
            p = DriftPolicy()
            for t in (1., 2., 3.):
                self.assertEqual(p.observe(t, "same", 3., 1., pace).kind, "none")
        p = DriftPolicy()
        self.observe(p, 1., .4)
        self.assertEqual(self.observe(p, 2., .4).kind, "nudge")
        self.assertEqual(self.observe(p, 3., -.4, ready=False).factor, 1.)
        self.assertEqual(self.observe(p, 4., -.4).kind, "none")
        self.assertEqual(p.observe(5., "same", 4., 1., None).kind, "none")
        self.assertEqual(self.observe(p, 6., 3., uncertainty=.9).kind, "none")

    def test_invalid_observation_and_setting_toggle(self):
        for raw in (None, "junk", float("nan"), float("inf"), True):
            p = DriftPolicy()
            self.assertEqual(self.observe(p, 1., raw), Correction(reason="unavailable"))
        p = DriftPolicy()
        self.observe(p, 1., .4)
        self.assertEqual(self.observe(p, 2., .4).kind, "nudge")
        self.assertEqual(self.observe(p, 3., .4, catch=False).factor, 1.)
        self.assertEqual(self.observe(p, 4., .4, catch=False).kind, "none")
        self.assertEqual(self.observe(p, 5., .4, catch=True).kind, "none")


if __name__ == "__main__":
    unittest.main(verbosity=2)
