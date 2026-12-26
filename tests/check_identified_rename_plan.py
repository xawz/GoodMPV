"""Exact catalog-driven plan and native transaction checks; synthetic files only."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv.rename_plan import plan_identified_rename
from goodmpv import rename_transaction as rt

FOLDER = os.path.abspath(os.path.join(os.sep, "synthetic-rename", "one"))
OTHER = os.path.join(os.path.dirname(FOLDER), "two")


def files(*names, root=FOLDER):
    return [os.path.join(root, name) for name in names]


def choice(path, kind="tv", sid=123, title="Example", year=2024, season=None, episode=None):
    return dict(path=path, kind=kind, id=sid, title=title, year=year, season=season, episode=episode)


def pairs(plan):
    return [(os.path.basename(a), os.path.basename(b)) for a, b in plan.pairs]


class IdentifiedRenameTests(unittest.TestCase):
    def assert_refused(self, selected, sibling, **kw):
        p = plan_identified_rename(selected, sibling, **kw)
        self.assertTrue(p.errors, p)
        self.assertFalse(p.pairs, p)
        return p

    def test_mixed_exact_movies_tv_anime_multiple_parents(self):
        film, anime = files("random.file.MP4", "S03 (7).mkv")
        tv, sub = files("0 (10).mKv", "0 (10).AR.srt", root=OTHER)
        sidecar = files("random.file.en-US.forced.ass", "S03 (7).srt")
        selected = [choice(film, "movies", 1, "My Film", 2022),
                    choice(anime, "anime", 2, "Anime Name", 1998),
                    choice(tv, "tv", 3, "TV Show", 2020, 4)]
        plan = plan_identified_rename(selected, [film, anime, tv, sub, *sidecar])
        self.assertFalse(plan.errors, plan)
        self.assertEqual(pairs(plan), [
            ("random.file.MP4", "My Film (2022).MP4"),
            ("random.file.en-US.forced.ass", "My Film (2022).en-US.forced.ass"),
            ("S03 (7).mkv", "Anime Name (1998) S03E07.mkv"),
            ("S03 (7).srt", "Anime Name (1998) S03E07.srt"),
            ("0 (10).mKv", "TV Show (2020) S04E10.mKv"),
            ("0 (10).AR.srt", "TV Show (2020) S04E10.AR.srt"),
        ])
        self.assertEqual([(r.kind, r.id, r.season, r.episode, r.year) for r in plan.rows],
                         [("movies", 1, None, None, 2022), ("anime", 2, 3, 7, 1998), ("tv", 3, 4, 10, 2020)])
        self.assertTrue(all(os.path.dirname(a) == os.path.dirname(b) for a, b in plan.pairs))

    def test_missing_explicit_number_and_preserve_placeholders(self):
        unknown, ep, known = files("what.mkv", "(01).mkv", "S02E10.mkv")
        self.assert_refused([choice(unknown)], [unknown])
        self.assertTrue(self.assert_refused([choice(ep)], [ep]).needs_season)
        plan = plan_identified_rename([choice(unknown, season=0, episode=123)], [unknown])
        self.assertEqual(pairs(plan), [("what.mkv", "Example (2024) S00E123.mkv")])
        self.assertEqual(pairs(plan_identified_rename([choice(known)], [known])),
                         [("S02E10.mkv", "Example (2024) S02E10.mkv")])
        self.assert_refused([choice(known, season=1)], [known])
        self.assert_refused([choice(ep, season=1, episode=2)], [ep])
        self.assert_refused([choice(unknown, season=True, episode=1)], [unknown])
        self.assert_refused([choice(unknown, season=1, episode=1000)], [unknown])
        self.assert_refused([choice(unknown, kind="movies", season=1)], [unknown])

    def test_catalog_title_punctuation_unicode_exact_identity(self):
        path, sub = files("Stra\u00dfe.source.mkv", "STRASSE.SOURCE.ar.srt")
        title = "A: B / C? \u0627\u0644\u0641\u064a\u0644\u0645"
        p = plan_identified_rename([choice(path, kind="movies", title=title, year=0)], [path, sub])
        self.assertFalse(p.errors, p)
        self.assertEqual(p.rows[0].title, title)
        safe = "A\uFF1A B \uFF0F C\uFF1F \u0627\u0644\u0641\u064a\u0644\u0645"
        self.assertEqual(pairs(p), [("Stra\u00dfe.source.mkv", safe + ".mkv"),
                                  ("STRASSE.SOURCE.ar.srt", safe + ".ar.srt")])
        for title in ("", "..", "bad\0title", "bad\nname", "x" * 260):
            self.assert_refused([choice(path, kind="movies", title=title)], [path])
        self.assert_refused([choice(path, kind="movies", title="CON", year=0)], [path])

    def test_exact_sidecars_no_fuzzy_attachment(self):
        src, sub, other, unrelated, unrecognized = files("old.name.mkv", "old.name.ar.srt", "old.name.more.mkv", "old.name.more.en.ass", "old.name.blah.srt")
        p = plan_identified_rename([choice(src, kind="movies")], [src, sub, other, unrelated, unrecognized])
        self.assertEqual(pairs(p), [("old.name.mkv", "Example (2024).mkv"),
                                  ("old.name.ar.srt", "Example (2024).ar.srt")])
        self.assertIn("unrecognized subtitle suffix", p.skipped[0])
        competing = files("old.name.ar.mp4")[0]
        self.assert_refused([choice(src, kind="movies")], [src, sub, competing])
        self.assert_refused([choice(src, kind="movies")], [src, sub], regular_siblings=[src])
        self.assert_refused([choice(src, kind="movies")], [src, *files("Example (2024).en.ass")])

    def test_duplicate_logical_and_physical_destinations(self):
        a, b = files("one.mkv", "two.mp4")
        selected = [choice(a, season=1, episode=1), choice(b, season=1, episode=1)]
        self.assert_refused(selected, [a, b])
        self.assert_refused([choice(a, season=1, episode=1), choice(b, sid=99, season=1, episode=1)], [a, b])
        for conflict in ("Example (2024) S01E01.MKV", "Example (2024) S01E01.avi", "Example.2024.S01E01.1080p.mp4", "Example.S01E01.1080p.mp4"):
            self.assert_refused([choice(a, season=1, episode=1)], [a, *files(conflict)])
        self.assert_refused([choice(a, kind="movies")], [a, *files("Example.2024.1080p.mp4")])
        good = plan_identified_rename([choice(a, season=1, episode=1)], [a, *files("Example (1998) S01E01.mp4")])
        self.assertFalse(good.errors, good)
        self.assert_refused([choice(a, kind="movies"), choice(b, kind="movies", sid=0)], [a, b])

    def test_scope_unselected_and_invalid_input(self):
        a, b = files("opaque-name.mkv", "ignored.mkv")
        self.assert_refused([choice(a, kind="movies")], [a, *files("unselected.mkv", root=OTHER)])
        self.assert_refused([choice(a, kind="movies")], [b])
        self.assert_refused([choice(a, kind="movies")], [a, a.upper()])
        self.assert_refused([choice(a, kind="movies")], [a], regular_siblings=[b])
        self.assert_refused([choice(a, kind="movies")], [a], regular_siblings=[])
        self.assert_refused([choice("relative.mkv", kind="movies")], [a])
        self.assert_refused([choice(a, kind="tv", sid="abc", season=1, episode=1)], [a])
        self.assert_refused(None, None)
        p = plan_identified_rename([choice(a, kind="movies")], [a, b])
        self.assertFalse(p.errors, p)
        self.assertEqual(len(p.pairs), 1)

    def test_case_only_rename_preserves_correctly_spelled_subtitle(self):
        src, sub = files("example (2024).mkv", "Example (2024).ar.srt")
        p = plan_identified_rename([choice(src, kind="movies")], [src, sub])
        self.assertFalse(p.errors, p)
        self.assertEqual(pairs(p), [("example (2024).mkv", "Example (2024).mkv")])
        self.assertEqual(p.rows[0].sidecar_count, 0)

    @unittest.skipUnless(os.name == "nt", "native Windows NTFS transaction")
    def test_mixed_plan_commit_and_undo_exact_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            a, b = base / "a", base / "b"
            a.mkdir(); b.mkdir()
            movie, sub, tv = a / "unknown.movie.mp4", a / "unknown.movie.ar.srt", b / "01.mkv"
            expected = {movie: b"synthetic movie", sub: b"synthetic sub", tv: b"synthetic episode"}
            for path, data in expected.items():
                path.write_bytes(data)
            p = plan_identified_rename([choice(str(movie), "movies", 1, "Movie", 2020),
                                        choice(str(tv), "tv", 2, "Series", 2024, 2)],
                                       [str(path) for path in expected])
            self.assertFalse(p.errors, p)
            checked = rt.prepare_rename(p.pairs, allowed_dirs=[a, b])
            result = rt.execute_rename(checked, journal_dir=base / "journal")
            for old, new in result.pairs:
                self.assertFalse(Path(old).exists())
                self.assertEqual(Path(new).read_bytes(), expected[Path(old)])
            rt.undo_rename(base / "journal", result.transaction_id)
            for path, data in expected.items():
                self.assertEqual(path.read_bytes(), data)
            for _, new in result.pairs:
                self.assertFalse(Path(new).exists())


if __name__ == '__main__':
    unittest.main()
