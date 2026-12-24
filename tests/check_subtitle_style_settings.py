"""Settings-only forced text subtitle appearance checks; no real profile or player."""
from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv.paths import use_lib
use_lib()
from goodmpv.settings import Settings, _rows, schema, mpv_options

APP = QCoreApplication.instance() or QCoreApplication([])
LOOK = {"font": "Tahoma", "subSize": 135, "subColor": "#9EE7FF",
        "outline": 3.5, "shadow": False, "subPos": 12}


class TextSubtitleStyleChecks(unittest.TestCase):
    def setUp(self):
        self.profile = tempfile.TemporaryDirectory(prefix="goodmpv-text-style-settings-")
        self.addCleanup(self.profile.cleanup)
        self.file = Path(self.profile.name) / "settings.json"
        for target, kwargs in (("goodmpv.paths.data_folder", {"return_value": self.profile.name}),
                               ("goodmpv.settings.secret.lock", {"side_effect": lambda v: v}),
                               ("goodmpv.settings.secret.unlock", {"side_effect": lambda v: v})):
            mock = patch(target, **kwargs)
            mock.start()
            self.addCleanup(mock.stop)

    def settings(self, saved=None):
        if saved is not None:
            self.file.write_text(json.dumps(saved), encoding="utf-8")
        return Settings()

    def forced(self, settings):
        options = mpv_options(settings._v)
        self.assertEqual(options["sub-ass-override"], "strip")
        self.assertEqual(options["sub-shaper"], "complex")
        self.assertEqual(options["sub-vsfilter-bidi-compat"], "no")
        self.assertEqual(options["sub-font-provider"], "auto")
        self.assertEqual(options["embeddedfonts"], "no")
        return options

    def test_new_profile_forces_all_text_style(self):
        st = self.settings()
        opts = self.forced(st)
        self.assertEqual(opts["sub-font"], "Segoe UI")
        self.assertEqual(opts["sub-scale"], .60)
        self.assertEqual(opts["sub-color"], "#FFFFFF")
        self.assertEqual(opts["sub-outline-size"], 2.0)
        self.assertEqual(opts["sub-shadow-offset"], 1.5)
        self.assertEqual(opts["sub-pos"], 100)
        self.assertEqual(opts["sub-margin-y"], 22)

    def test_legacy_choices_ignored_but_saved_appearance_preserved(self):
        for old_choice in ("Keep original", "Use mine", "unknown", None):
            with self.subTest(old_choice=old_choice):
                saved = {"assStyle": old_choice, **LOOK, "subLang": "Arabic",
                         "extLoad": "Exact name only", "delayStep": "0.25 s",
                         "perShow": {"Synthetic Series": {"sub": "ara"}},
                         "extra": "sub-ass-override=scale\nsub-ass-force-style=old"}
                st = self.settings(saved)
                self.assertNotIn("assStyle", st._v)
                self.assertIsNone(st.get("assStyle"))
                for key, val in LOOK.items():
                    self.assertEqual(st.get(key), val)
                opts = self.forced(st)
                self.assertEqual(opts["sub-font"], "Tahoma")
                self.assertEqual(opts["sub-scale"], 1.35)
                self.assertEqual(opts["sub-color"], "#9EE7FF")
                self.assertEqual(opts["sub-outline-size"], 3.5)
                self.assertEqual(opts["sub-shadow-offset"], 0)
                self.assertEqual(opts["sub-pos"], 92)
                self.assertEqual(opts["sub-auto"], "exact")
                st.save()
                actual = json.loads(self.file.read_text(encoding="utf-8"))
                self.assertNotIn("assStyle", actual)
                for key, val in saved.items():
                    if key != "assStyle":
                        self.assertEqual(actual[key], val)
                self.forced(self.settings())

    def test_no_contradictory_option_and_visible_bitmap_note(self):
        rows = {r["key"]: (tab, group, r) for tab, group, r in _rows(schema())}
        self.assertNotIn("assStyle", rows)
        for key in LOOK:
            tab, group, row = rows[key]
            self.assertEqual((tab["id"], group["title"]), ("subs", "Look"))
            self.assertIn("all text subtitles", group["note"])
            self.assertIn("PGS/VobSub", group["note"])
        self.assertIn("all text subtitles", rows["font"][2]["help"])
        self.assertIn("all text subtitles", rows["subColor"][2]["help"])

    def test_live_change_reset_cancel_and_save_keep_forced_mode(self):
        st = self.settings(LOOK)
        st.begin()
        st.set("font", "Arial")
        st.set("subSize", 90)
        st.set("subPos", 2)
        opts = self.forced(st)
        self.assertEqual(opts["sub-font"], "Arial")
        self.assertEqual(opts["sub-scale"], .9)
        self.assertEqual(opts["sub-margin-y"], 11)
        st.cancel()
        for key, val in LOOK.items():
            self.assertEqual(st.get(key), val)
        self.forced(st)
        st.begin()
        st.resetTab("subs")
        self.forced(st)
        self.assertEqual(st.get("font"), "Segoe UI")
        st.done()
        self.forced(self.settings())


if __name__ == "__main__":
    unittest.main(verbosity=2)
