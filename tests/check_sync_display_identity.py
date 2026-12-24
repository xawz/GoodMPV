"""Pure Watch Together labels and comparable identities; no files or network."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv.sync_display import describe_media, same_media, _describe_leaf


class DisplayIdentityTests(unittest.TestCase):
    def same(self, a, b):
        return same_media(describe_media(a), describe_media(b))

    def test_clean_show_and_movie_labels(self):
        for name in (
            "Fargo.S04E01.1080p.x265-GRP.mkv", "Fargo 4x01 720p.mp4",
            "Fargo.Season.4.Episode.1.WEB-DL.mkv", "Fargo S4 (01).mkv",
            "Fargo.S04E01",
        ):
            with self.subTest(name=name):
                self.assertEqual(describe_media(name).label, "Fargo S04E01")
                self.assertTrue(self.same(name, "Fargo.S04E01.mkv"))
        self.assertEqual(describe_media("Synthetic Movie (2024) 1080p BluRay.mkv").label,
                         "Synthetic Movie (2024)")
        self.assertEqual(describe_media("1917 (2019) 2160p.mkv").label, "1917 (2019)")

    def test_absolute_anime_not_guessed_season(self):
        anime = "[Group] Synthetic Anime - 05 [1080p].mkv"
        item = describe_media(anime)
        self.assertEqual(item.label, "Synthetic Anime Episode 05")
        self.assertIsNone(item.season)
        self.assertEqual(item.numbering, "absolute")
        self.assertTrue(self.same(anime, "Synthetic Anime Episode 5 WEB-DL.mp4"))
        self.assertFalse(self.same(anime, "Synthetic Anime S01E05.mkv"))
        self.assertTrue(self.same(anime, "Synthetic Anime #05.mkv"))
        self.assertFalse(self.same(anime, "[Another] Synthetic Anime - 06 [1080p].mkv"))
        self.assertFalse(describe_media("Potential Movie - 05.mkv").reliable)

    def test_year_kind_and_episode_guard(self):
        self.assertTrue(self.same("Fargo.2014.S04E01.2160p.mkv", "Fargo S04E01 1080p.mp4"))
        self.assertFalse(self.same("Fargo.2014.S04E01.mkv", "Fargo.2021.S04E01.mp4"))
        self.assertFalse(self.same("Fargo S04E01.mkv", "Fargo S04E02.mkv"))
        self.assertFalse(self.same("Fargo S04E01.mkv", "Fargo S05E01.mkv"))
        self.assertFalse(self.same("Fargo S04E01.mkv", "Fargo (1996).mkv"))
        self.assertTrue(self.same("Synthetic Movie.2024.2160p.mkv", "Synthetic Movie (2024) BluRay.mp4"))
        self.assertFalse(self.same("Synthetic Movie (2024).mkv", "Synthetic Movie (1999).mkv"))
        self.assertFalse(self.same("Synthetic Movie (2024).mkv", "Synthetic Movie 1080p.mkv"))

    def test_movie_and_episode_cut_mismatch(self):
        movie = "Synthetic Movie (2024) Extended Cut 1080p.mkv"
        self.assertTrue(self.same(movie, "Synthetic Movie.2024.EXTENDED.2160p.mp4"))
        self.assertFalse(self.same(movie, "Synthetic Movie (2024) Theatrical.mkv"))
        self.assertFalse(self.same(movie, "Synthetic Movie (2024) BluRay.mkv"))
        self.assertFalse(self.same("Fargo S04E01 Uncut.mkv", "Fargo S04E01 Censored.mp4"))

    def test_ranges_packs_repeated_and_unknown(self):
        for name in ("Fargo.S04E01-E02.mkv", "Fargo.S04E01E02.mkv",
                     "Fargo.S04E01.S04E02.mkv", "Fargo S04E01 Episode 1.mkv",
                     "Fargo S04 Complete 1080p.mkv", "Fargo S04E00.mkv",
                     "S04E01.mkv", "Episode 01.mkv", "Unknown.mkv"):
            with self.subTest(name=name):
                self.assertFalse(describe_media(name).reliable)
                self.assertFalse(self.same(name, "Fargo.S04E01.mkv"))
        self.assertIn("E02", describe_media("Fargo.S04E01-E02.mkv").label)
        self.assertFalse(self.same("Synthetic Anime Episode 03-04.mkv", "Synthetic Anime Episode 03.mkv"))

    def test_unicode_no_ascii_collision(self):
        self.assertTrue(self.same("Ｆａｒｇｏ.S04E01.mkv", "fargo s04e01.mkv"))
        self.assertTrue(self.same("日本 Show S01E01.mkv", "日本.Show.S01E01.mp4"))
        self.assertFalse(self.same("日本 Show S01E01.mkv", "中国 Show S01E01.mp4"))
        self.assertFalse(self.same("اسم أ S01E01.mkv", "اسم ب S01E01.mkv"))
        self.assertFalse(self.same("AB S01E01.mkv", "A B S01E01.mkv"))

    def test_leaf_privacy_and_url_sanitization(self):
        result = describe_media(r"C:\Synthetic Private Folder\Fargo.S04E01.mkv")
        self.assertEqual(result.basename, "Fargo.S04E01.mkv")
        self.assertEqual(result.label, "Fargo S04E01")
        self.assertNotIn("Private Folder", str(result))
        for name in ("https://mock:password@example.invalid/file.mkv?key=secret",
                     "example.invalid/file.mkv?token=secret", "rtsp://example.invalid/secret",
                     "video.mkv?token=secret", "video.mkv?secret", "video.mkv#token=secret",
                     "video.mp4#opaque-secret", "VIDEO.M2TS#opaque-secret"):
            result = describe_media(name)
            self.assertEqual(result.label, "Online media")
            self.assertEqual(result.basename, "")
            self.assertFalse(result.reliable)
            self.assertNotIn("secret", str(result))
            self.assertFalse(same_media(result, result))
        self.assertEqual(describe_media("Synthetic Anime #05.mkv").label, "Synthetic Anime Episode 05")
        for name in ("[Hidden]", "9a" * 32, "Private file.mkv"):
            result = describe_media(name)
            self.assertFalse(result.reliable)
            self.assertEqual(result.label, "Private/unknown media")
            self.assertEqual(result.basename, "")

    def test_controls_and_untrusted_input_cannot_compare(self):
        for name in ("Far\u202ego S04E01.mkv", "Fargo\x00 S04E01.mkv",
                     "A" * 6000, [], {"file": "Fargo S04E01.mkv"}, None):
            result = describe_media(name)
            self.assertFalse(result.reliable)
            self.assertNotIn("\x00", result.label)
            self.assertNotIn("\u202e", result.label)
        self.assertFalse(self.same("Fargo\x00 S04E01.mkv", "Fargo S04E01.mkv"))

    def test_cache_bounded_and_immutable(self):
        item = describe_media("Fargo S04E01.mkv")
        self.assertIs(item, describe_media("Fargo S04E01.mkv"))
        with self.assertRaises(AttributeError):
            item.label = "changed"
        for i in range(300):
            describe_media(f"Synthetic Show {i} S01E01.mkv")
        self.assertLessEqual(_describe_leaf.cache_info().currsize, 256)


if __name__ == "__main__":
    unittest.main(verbosity=2)