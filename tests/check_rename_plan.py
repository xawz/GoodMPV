"""Pure, scoped placeholder rename planning tests; no media filesystem access."""
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv.rename_plan import detect_placeholders, placeholder_identity, placeholder_number, plan_rename


FOLDER = os.path.abspath(os.path.join(os.sep, "virtual-tests", "NotRealMedia"))
OTHER = os.path.join(os.path.dirname(FOLDER), "Another")
def files(*names, root=FOLDER):
    return [os.path.join(root, name) for name in names]
def leaf_pairs(plan):
    return [(os.path.basename(a), os.path.basename(b)) for a, b in plan.pairs]


class RenamePlanTests(unittest.TestCase):
    def test_numeric_season_required_exact_index_and_extension(self):
        media = files("0 (10).mKv", "0 (2).mp4", "0 (1).mkv", "Existing Show S05E03.mkv")
        unavailable = plan_rename(media, media, "New Show")
        self.assertTrue(unavailable.needs_season)
        self.assertFalse(unavailable.pairs)
        self.assertIsNone(unavailable.season)
        plan = plan_rename(media, media, "New Show", 7)
        self.assertFalse(plan.errors)
        self.assertEqual(leaf_pairs(plan), [("0 (1).mkv", "New Show S07E01.mkv"),
                                           ("0 (2).mp4", "New Show S07E02.mp4"),
                                           ("0 (10).mKv", "New Show S07E10.mKv")])
        self.assertEqual([row.episode for row in plan.rows], [1, 2, 10])
        self.assertIn("Existing Show", plan.skipped[0])

    def test_bare_26_episode_sequence_preserves_actual_numbers_and_subtitles(self):
        media = files(*(f"{n:02d}.mkv" for n in range(26, 0, -1)))
        sidecars = files("01.ar.srt", "10.EN.ass", "26.srt", "01.unknown.srt", "27.en.ass")
        detected = detect_placeholders(media)
        self.assertEqual([item.episode for item in detected], list(range(1, 27)))
        self.assertTrue(all(item.bare and item.season is None for item in detected))
        pending = plan_rename(media, media + sidecars, "Numbered Show", allow_bare=False)
        self.assertTrue(pending.needs_season)
        self.assertFalse(pending.pairs)
        plan = plan_rename(media, media + sidecars, "Numbered Show", 4, allow_bare=False)
        self.assertFalse(plan.errors)
        self.assertEqual(len(plan.rows), 26)
        self.assertEqual(len(plan.pairs), 29)
        out = dict(leaf_pairs(plan))
        self.assertEqual(out["01.mkv"], "Numbered Show S04E01.mkv")
        self.assertEqual(out["10.mkv"], "Numbered Show S04E10.mkv")
        self.assertEqual(out["26.mkv"], "Numbered Show S04E26.mkv")
        self.assertEqual(out["01.ar.srt"], "Numbered Show S04E01.ar.srt")
        self.assertEqual(out["10.EN.ass"], "Numbered Show S04E10.EN.ass")
        self.assertEqual(out["26.srt"], "Numbered Show S04E26.srt")
        self.assertNotIn("01.unknown.srt", out)
        self.assertNotIn("27.en.ass", out)

    def test_bare_manual_scope_and_duplicates(self):
        media = files("01.mkv", "10.mp4", "26.MKV")
        self.assertFalse(detect_placeholders(media))
        self.assertEqual([p.episode for p in detect_placeholders(media, allow_bare=True)], [1, 10, 26])
        self.assertFalse(plan_rename(media, media, "Show", 8, allow_bare=False).pairs)
        self.assertEqual([r.episode for r in plan_rename(media, media, "Show", 8, allow_bare=True).rows], [1, 10, 26])
        one = files("05.mkv")
        self.assertFalse(detect_placeholders(one))
        self.assertEqual(detect_placeholders(one, allow_bare=True)[0].episode, 5)
        duplicate = files("01.mkv", "1.mp4", "02.mkv")
        self.assertFalse(detect_placeholders(duplicate))
        self.assertTrue(plan_rename(duplicate, duplicate, "Show", 1, allow_bare=True).errors)
        self.assertFalse(plan_rename(duplicate, duplicate, "Show", 1, allow_bare=True).pairs)

    def test_bare_auto_context_preserves_numeric_movies_and_explicit_placeholders(self):
        for names in (("9.mkv",), ("21.mkv",), ("300.mkv",), ("1917.mkv",),
                      ("9.mkv", "21.mkv", "300.mkv"), ("300.mkv", "301.mkv", "302.mkv"),
                      ("01.mkv", "02.mkv"), ("01.mkv", "03.mkv", "04.mkv"),
                      ("01.mkv", "02.mkv", "03.mkv", "1917.mkv"),
                      ("01.mkv", "02.mkv", "03.mkv", "300.mkv"),
                      ("01.mkv", "02.mkv", "03.mkv", "00.mkv")):
            self.assertFalse(detect_placeholders(files(*names)), names)
        year = files("1917.mkv")
        self.assertFalse(detect_placeholders(year, allow_bare=True))
        self.assertFalse(plan_rename(year, year, "Show", 1, allow_bare=True).pairs)
        self.assertEqual(len(detect_placeholders(files("1.mkv", "2.mkv", "3.mkv"))), 3)
        self.assertEqual(len(detect_placeholders(files("04.mkv", "05.mkv", "06.mkv"))), 3)
        self.assertFalse(detect_placeholders(files("01.mkv") + files("02.mkv", "03.mkv", root=OTHER)))
        self.assertFalse(detect_placeholders(files("01.mkv") + files("02.mkv", "03.mkv", root=FOLDER.swapcase())))
        partial = files("01.mkv", "02.mkv")
        self.assertFalse(plan_rename(partial, partial + files("03.mkv"), "Show", 1,
                                    regular_siblings=partial).pairs)
        mixed = files("0 (1).mkv", "300.mkv", "1917.mkv")
        self.assertEqual(len(detect_placeholders(mixed)), 1)
        plan = plan_rename(mixed, mixed, "Show", 1, allow_bare=False)
        self.assertEqual(leaf_pairs(plan), [("0 (1).mkv", "Show S01E01.mkv")])
        # An incomplete index must not hide contrary evidence from the
        # transaction's complete directory snapshot.
        batch = files("01.mkv", "02.mkv", "03.mkv")
        self.assertFalse(plan_rename(batch, batch + year, "Show", 1, allow_bare=False).pairs)

    def test_plain_and_parenthesized_numbers_share_one_context_family(self):
        media = files("(1).mkv", "02.mp4", "(03).MKV")
        sidecars = files("(1).ar.srt", "(03).en.ass", "03.en.ass", "(03).unknown.srt")
        items = detect_placeholders(media)
        self.assertEqual([(p.family, p.episode) for p in items], [("number", 1), ("number", 2), ("number", 3)])
        self.assertTrue(all(p.bare for p in items))
        self.assertTrue(plan_rename(media, media + sidecars, "Show").needs_season)
        plan = plan_rename(media, media + sidecars, "Show", 5)
        self.assertFalse(plan.errors)
        mapped = dict(leaf_pairs(plan))
        self.assertEqual(mapped["(1).mkv"], "Show S05E01.mkv")
        self.assertEqual(mapped["(03).MKV"], "Show S05E03.MKV")
        self.assertEqual(mapped["(1).ar.srt"], "Show S05E01.ar.srt")
        self.assertEqual(mapped["(03).en.ass"], "Show S05E03.en.ass")
        self.assertNotIn("03.en.ass", mapped)
        one = files("(01).mkv")
        self.assertFalse(detect_placeholders(one))
        self.assertEqual(detect_placeholders(one, allow_bare=True)[0].episode, 1)

    def test_letter_and_named_episode_prefixes_preserve_indices(self):
        letter = files("A01.mkv", "a (2).mp4", "A-03.MKV")
        sidecars = files("a (2).ar.srt", "A-03.en.ass", "A03.en.ass", "A01.srt")
        self.assertEqual([p.family for p in detect_placeholders(letter)], ["letter:a"] * 3)
        plan = plan_rename(letter, letter + sidecars, "Show", 2)
        self.assertFalse(plan.errors)
        mapped = dict(leaf_pairs(plan))
        self.assertEqual(mapped["A01.mkv"], "Show S02E01.mkv")
        self.assertEqual(mapped["a (2).ar.srt"], "Show S02E02.ar.srt")
        self.assertEqual(mapped["A-03.en.ass"], "Show S02E03.en.ass")
        self.assertNotIn("A03.en.ass", mapped)
        explicit = files("E01.mkv", "Ep 02.mkv", "Episode 3.mp4")
        self.assertEqual([p.family for p in detect_placeholders(explicit)], ["episode"] * 3)
        self.assertEqual([p.episode for p in detect_placeholders(explicit)], [1, 2, 3])
        self.assertEqual([p.episode for p in plan_rename(explicit, explicit, "Show", 1).rows], [1, 2, 3])
        incomplete = files("Episode 8.mkv", "ep_10.mp4")
        self.assertFalse(detect_placeholders(incomplete))
        self.assertEqual([p.episode for p in plan_rename(incomplete, incomplete, "Show", 1, allow_bare=True).rows], [8, 10])

    def test_mixed_prefixes_and_duplicates_never_form_ambiguous_plan(self):
        for names in (
            ("A01.mkv", "A02.mkv", "A03.mkv", "B04.mkv", "B05.mkv", "B06.mkv"),
            ("A01.mkv", "B02.mkv", "C03.mkv"),
            ("01.mkv", "A02.mkv", "A03.mkv"),
            ("E01.mkv", "Ep 1.mp4", "Episode 2.mkv"),
            ("01.mkv", "(1).mp4", "(02).mkv"),
        ):
            with self.subTest(names=names):
                paths = files(*names)
                self.assertFalse(detect_placeholders(paths))
                plan = plan_rename(paths, paths, "Show", 1, allow_bare=True)
                self.assertTrue(plan.errors)
                self.assertFalse(plan.pairs)
        legacy_mixed = files("0 (1).mkv", "(2).mkv")
        self.assertTrue(plan_rename(legacy_mixed, legacy_mixed, "Show", 1, allow_bare=True).errors)

    def test_letter_only_named_films_and_season_packs_are_not_inferred(self):
        titles = files("A.mkv", "B.mkv", "C.mkv", "Rocky 1.mkv", "Star Wars 2.mkv",
                       "Blade Runner 2049.mkv", "1917.mkv", "1917 (1).mkv", "ABC01.mkv")
        self.assertFalse(detect_placeholders(titles))
        self.assertFalse(detect_placeholders(titles, allow_bare=True))
        self.assertFalse(plan_rename(titles, titles, "Show", 1, allow_bare=True).pairs)
        self.assertFalse(detect_placeholders(files("F1.mkv")))
        seasons_only = files("S01.mkv", "S02.mkv", "S03.mkv")
        self.assertFalse(detect_placeholders(seasons_only))
        self.assertEqual(len(detect_placeholders(seasons_only, allow_bare=True)), 3)
        self.assertIsNone(placeholder_number("A"))
        self.assertIsNone(placeholder_number("Rocky 1"))
        self.assertIsNone(placeholder_number("1917 (1)"))
        self.assertEqual(placeholder_identity("A01"), ("letter:a", 1))
        self.assertEqual(placeholder_identity("F1"), ("letter:f", 1))
        self.assertEqual(placeholder_identity("Ep 02"), ("episode", 2))
        self.assertEqual(placeholder_identity("(03)"), ("number", 3))
        self.assertEqual(placeholder_number("Episode 8"), 8)
        self.assertEqual(placeholder_number("0(2)"), 2)
        self.assertEqual(placeholder_number("S1 ( 3 )"), 3)
        self.assertIsNone(placeholder_number("A1917"))

    def test_titleless_explicit_season_episode_is_unambiguous(self):
        media = files("S02E01.mkv", "s02_e10.MKV")
        sidecar = files("S02E01.ar.srt")
        items = detect_placeholders(media)
        self.assertEqual([(p.season, p.episode, p.bare) for p in items], [(2, 1, False), (2, 10, False)])
        plan = plan_rename(media, media + sidecar, "Show")
        self.assertFalse(plan.errors)
        self.assertEqual(leaf_pairs(plan), [("S02E01.mkv", "Show S02E01.mkv"),
                                           ("S02E01.ar.srt", "Show S02E01.ar.srt"),
                                           ("s02_e10.MKV", "Show S02E10.MKV")])
        self.assertTrue(plan_rename(media, media, "Show", 1).errors)

    def test_explicit_season_and_numeric_mixture(self):
        media = files("s01 (1).mkv", "S01 (010).mkv")
        plan = plan_rename(media, media, "Show")
        self.assertEqual(plan.season, 1)
        self.assertFalse(plan.needs_season)
        self.assertEqual(leaf_pairs(plan)[1][1], "Show S01E10.mkv")
        self.assertTrue(plan_rename(media, media, "Show", "2").errors)
        mixed = media + files("0 (2).mp4")
        self.assertTrue(plan_rename(mixed, mixed, "Show").needs_season)
        self.assertFalse(plan_rename(mixed, mixed, "Show", "01").errors)
        different = media + files("S02 (3).mp4")
        self.assertTrue(plan_rename(different, different, "Show", "2").errors)

    def test_subtitle_companions_match_exact_stems_and_known_suffixes(self):
        media = files("0 (1).mkv", "0 (10).MP4")
        good = files("0 (1).ar.srt", "0 (1).EN.ass", "0 (1).srt", "0 (1).en-US.forced.SSA",
                     "0 (10).en.srt", "0 (10).index.idx", "0 (1).Arabic.srt",
                     "0 (10).zh-Hans.srt", "0 (1).idx", "0 (1).sub")
        other = files("0 (1).spoiler.srt", "0 (11).en.ass", "0 (1).nfo", "0 (1) not matching.srt",
                      "0 (10).ar.srt", "0 (1).unrelated.en.ass")
        plan = plan_rename(media, media + good + other, "\u0627\u0644\u0645\u0633\u0644\u0633\u0644 Show", 1)
        out = dict(leaf_pairs(plan))
        self.assertEqual(out["0 (1).ar.srt"], "\u0627\u0644\u0645\u0633\u0644\u0633\u0644 Show S01E01.ar.srt")
        self.assertEqual(out["0 (1).EN.ass"], "\u0627\u0644\u0645\u0633\u0644\u0633\u0644 Show S01E01.EN.ass")
        self.assertEqual(out["0 (1).en-US.forced.SSA"], "\u0627\u0644\u0645\u0633\u0644\u0633\u0644 Show S01E01.en-US.forced.SSA")
        self.assertEqual([row.sidecar_count for row in plan.rows], [7, 3])
        self.assertNotIn("0 (1).spoiler.srt", out)
        self.assertNotIn("0 (1).unrelated.en.ass", out)
        self.assertNotIn("0 (10).index.idx", out)
        self.assertNotIn("0 (11).en.ass", out)
        self.assertFalse(plan.errors)

    def test_detect_only_anchored_exact_patterns(self):
        entries = files("0 (1).mkv", "s02 (23).mkv", "S00 (5).mkv",
                        "Show (1).mkv", "0 (1) 1080p.mkv", "s01 (0).mkv", "s01 (1000).mkv",
                        "s01 (1).srt", "0 (1).ar.mp4", "0 (1).txt", "s123 (1).mkv")
        detected = detect_placeholders(entries)
        self.assertEqual([(os.path.basename(x.path), x.season, x.episode) for x in detected],
                         [("0 (1).mkv", None, 1), ("S00 (5).mkv", 0, 5), ("s02 (23).mkv", 2, 23)])
        self.assertTrue(plan_rename([entries[5]], [entries[5]], "Show").errors)
        self.assertTrue(plan_rename([entries[6]], [entries[6]], "Show").errors)

    def test_duplicate_episodes_and_existing_windows_collisions(self):
        media = files("0 (1).mkv")
        for obstacle in files("Show S01E01.mkv", "SHOW s01e01.MKV", "show s01e01.mp4", "Show.S01E01.1080p.mkv", "Show - 1x01.mkv", "[Group] Show.S01E01-E03.mkv"):
            with self.subTest(obstacle=obstacle):
                plan = plan_rename(media, media + [obstacle], "Show", 1)
                self.assertTrue(plan.errors)
                self.assertFalse(plan.pairs)
        dupes = files("0 (1).mkv", "0 (01).mp4")
        self.assertTrue(plan_rename(dupes, dupes, "Show", 1).errors)
        companions = files("0 (1).ar.srt", "SHoW s01e01.AR.SRT")
        plan = plan_rename(media, media + companions, "Show", 1)
        self.assertTrue(plan.errors)
        self.assertFalse(plan.pairs)
        ambiguous = media + files("0 (1).mp4", "0 (1).ar.srt")
        self.assertTrue(plan_rename(media, ambiguous, "Show", 1).errors)

    def test_name_validation_and_scope(self):
        media = files("0 (1).mkv")
        for title in ("", " ", "Show.", " Show", "Show ", "Show/Other", r"..\Other",
                      "Show: Title", "Show?Title", "CON", "NUL.txt", "LPT\u00b9",
                      "Show\u0000", "x" * 250, "Show S01E01", "Show 1x02"):
            with self.subTest(title=title):
                plan = plan_rename(media, media, title, 1)
                self.assertTrue(plan.errors)
                self.assertFalse(plan.pairs)
        for season in (True, 100, -1, "abc", 1.5):
            self.assertTrue(plan_rename(media, media, "Show", season).errors)
        self.assertTrue(plan_rename([], media, "Show", 1).errors)
        self.assertTrue(plan_rename(["relative.mkv"], ["relative.mkv"], "Show", 1).errors)
        self.assertTrue(plan_rename(media, [], "Show", 1).errors)
        self.assertTrue(plan_rename(media, media + files("0 (1).ar.srt", root=OTHER), "Show", 1).errors)
        self.assertTrue(plan_rename(media + media, media, "Show", 1).errors)

    def test_regular_files_and_collision_directories(self):
        media = files("0 (1).mkv")
        sidecar = files("0 (1).srt")
        siblings = media + sidecar
        plan = plan_rename(media, siblings, "Show", 1, regular_siblings=media)
        self.assertFalse(plan.pairs)
        self.assertIn("not a regular subtitle", plan.errors[0])
        self.assertTrue(plan_rename(media, siblings, "Show", 1, regular_siblings=sidecar).errors)
        future_directory = files("Show S01E01.mkv")
        self.assertTrue(plan_rename(media, siblings + future_directory, "Show", 1,
                                    regular_siblings=media+sidecar).errors)


if __name__ == "__main__":
    unittest.main(verbosity=2)
