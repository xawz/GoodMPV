"""Regression checks for subtitle decoding and on-disk repair."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv import subtext


ARABIC = "مرحبًا بالعالم، هذه ترجمة عربية للاختبار." * 3


class SubtitleEncodingChecks(unittest.TestCase):
    def test_ascii_subtitle_skips_legacy_repair_detection(self):
        expected = "1\n00:01:12,000 --> 00:01:14,000\nA subtitle line.\n\n"
        with patch.object(subtext, "_cp1252_bytes", side_effect=AssertionError("legacy encode")):
            for prefix in (b"", b"\xef\xbb\xbf"):
                with self.subTest(prefix=prefix):
                    self.assertEqual((expected, "utf-8"), subtext.decode(prefix + expected.encode()))

    def test_detects_arabic_encodings_and_preserves_other_text(self):
        legacy = ARABIC.encode("cp1256")
        garbled = legacy.decode("cp1252").encode()
        samples = (
            (legacy, ARABIC, "cp1256"),
            (garbled, ARABIC, "repaired"),
            (ARABIC.encode(), ARABIC, "utf-8"),
            (ARABIC.encode("utf-16"), ARABIC, "utf-16"),
            ("À bientôt!".encode(), "À bientôt!", "utf-8"),
            ("日本語の字幕".encode(), "日本語の字幕", "utf-8"),
            ("Café".encode("cp1252"), "Café", "cp1252"),
            (b"bad\x81", "bad\x81", "latin-1"),
            (b"\xef\xbb\xbf\xff", "\ufffd", "utf-8"),
        )
        for raw, expected, codec in samples:
            with self.subTest(codec=codec, raw=raw[:20]):
                self.assertEqual((expected, codec), subtext.decode(raw))

    def test_check_repairs_garbled_arabic_but_does_not_rewrite_other_files(self):
        with tempfile.TemporaryDirectory() as directory:
            text = Path(directory) / "example.srt"
            samples = (
                (b"Plain English.", None, b"Plain English."),
                (b"binary\0data", None, b"binary\0data"),
                (ARABIC.encode("cp1256"), "cp1256", ARABIC.encode("cp1256")),
                (ARABIC.encode("cp1256").decode("cp1252").encode(), "repaired", ARABIC.encode()),
            )
            for raw, action, expected in samples:
                with self.subTest(action=action):
                    text.write_bytes(raw)
                    self.assertEqual(action, subtext.check(str(text)))
                    self.assertEqual(expected, text.read_bytes())


if __name__ == "__main__":
    unittest.main()
