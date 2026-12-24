"""Anime4K preference and legacy shortcut migration; isolated synthetic settings only."""
from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv.paths import use_lib
use_lib()  # register bundled DLLs just as main.py does; no player is instantiated
from goodmpv.settings import Settings, _rows, schema

APP = QCoreApplication.instance() or QCoreApplication([])
DEFAULT_KEYS = {"kAnime4K": ["Ctrl+A"], "kAnime4KMode": ["Ctrl+Shift+A"],
                "kA4k_A": ["Ctrl+1"], "kA4k_B": ["Ctrl+2"], "kA4k_C": ["Ctrl+3"],
                "kA4k_AA": ["Ctrl+4"], "kA4k_BB": ["Ctrl+5"], "kA4k_CA": ["Ctrl+6"]}
DEFAULT_PREFS = {"a4k": "Off", "a4kMode": "Automatic", "a4kQ": "High", "a4kShows": {}}


class Anime4KSettingsChecks(unittest.TestCase):
    def setUp(self):
        self.profile = tempfile.TemporaryDirectory(prefix="goodmpv-a4k-settings-")
        self.addCleanup(self.profile.cleanup)
        self.file = Path(self.profile.name) / "settings.json"
        # Do not access the app's real data folder or any Windows account secrets.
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

    def test_fresh_defaults_and_exact_schema_groups(self):
        s = self.settings()
        for k, v in {**DEFAULT_PREFS, **DEFAULT_KEYS}.items():
            self.assertEqual(s.get(k), v)
        rows = {row["key"]: (tab["id"], group["title"], row) for tab, group, row in _rows(schema())}
        for key, options in (("a4k", ["Off", "Anime only", "Always"]),
                             ("a4kMode", ["Automatic", "A", "B", "C", "A+A", "B+B", "C+A"]),
                             ("a4kQ", ["Fast", "High"])):
            self.assertEqual(rows[key][:2], ("video", "Anime upscaling (Anime4K)"))
            self.assertEqual(rows[key][2]["opts"], options)
        for key, default in DEFAULT_KEYS.items():
            self.assertIn(key, s.keyActions)
            self.assertEqual(rows[key][:2], ("keys", "Anime upscaling (Anime4K)"))
            self.assertEqual(rows[key][2]["default"], default)
            self.assertEqual(s.keyClash(key, default[0]), "")

    def test_current_shortcuts_win_when_restored_keys_absent(self):
        saved = {"leftClickKeys": True, "scrollKeys": True, "kSpeedDown": ["S"],
                 "kMute": ["Ctrl+A"], "kShot": ["Ctrl+1", "Ctrl+4"], "kPlay": ["Space", "MouseRight"],
                 "kAnime4KMode": ["Ctrl+F8"], "kA4k_B": [], "kA4k_C": ["Ctrl+F9"]}
        s = self.settings(saved)
        self.assertEqual(s.get("kMute"), ["Ctrl+A"])
        self.assertEqual(s.get("kShot"), ["Ctrl+1", "Ctrl+4"])
        self.assertEqual(s.get("kPlay"), ["Space", "MouseRight"])
        self.assertEqual(s.get("kAnime4K"), [])
        self.assertEqual(s.get("kA4k_A"), [])
        self.assertEqual(s.get("kA4k_AA"), [])
        self.assertEqual(s.get("kAnime4KMode"), ["Ctrl+F8"])
        self.assertEqual(s.get("kA4k_B"), [])
        self.assertEqual(s.get("kA4k_C"), ["Ctrl+F9"])
        self.assertEqual(s.get("kA4k_BB"), ["Ctrl+5"])
        self.assertEqual(s.get("kA4k_CA"), ["Ctrl+6"])
        self.assertEqual(s.keyOwner("Ctrl+A"), "Mute")
        s.save()
        s.unbindKey("kMute", "Ctrl+A")  # never silently restore an explicit empty row on next launch
        again = self.settings()
        self.assertEqual(again.get("kAnime4K"), [])
        self.assertEqual(again.get("kA4k_B"), [])

    def test_explicit_legacy_anime4k_overrides_keep_all_existing_values(self):
        values = {"a4k": "Anime only", "a4kMode": "B+B", "a4kQ": "Fast",
                  "a4kShows": {"fixture-show": {"on": True, "mode": "C+A"},
                               "fixture-film": {"on": False}},
                  "kAnime4K": ["Ctrl+F"], "kAnime4KMode": [], "kA4k_A": ["F1"],
                  "kA4k_B": ["F2"], "kA4k_C": [], "kA4k_AA": ["F4"],
                  "kA4k_BB": ["F5"], "kA4k_CA": ["F6"], "leftClickKeys": True}
        s = self.settings(values)
        for k in (*DEFAULT_PREFS, *DEFAULT_KEYS):
            self.assertEqual(s.get(k), values[k])
        s.save()
        again = self.settings()
        for k in (*DEFAULT_PREFS, *DEFAULT_KEYS):
            self.assertEqual(again.get(k), values[k])

    def test_malformed_values_are_safe_and_do_not_replace_valid_fields(self):
        saved = {"a4k": "not a mode", "a4kMode": ["A"], "a4kQ": None,
                 "a4kShows": {"fixture-good": {"on": True, "mode": "A+A", "future": "keep"},
                              "fixture-invalid": {"on": "yes", "mode": "bad"},
                              "fixture-on": {"on": False, "mode": "bad"},
                              "fixture-mode": {"on": 1, "mode": "C"}, "fixture-unknown": 4},
                 "kShot": ["Ctrl+4"], "kA4k_AA": "invalid"}
        s = self.settings(saved)
        self.assertEqual(s.get("a4k"), "Off")
        self.assertEqual(s.get("a4kMode"), "Automatic")
        self.assertEqual(s.get("a4kQ"), "High")
        self.assertEqual(s.get("a4kShows"), {"fixture-good": {"on": True, "mode": "A+A", "future": "keep"},
                                            "fixture-on": {"on": False}, "fixture-mode": {"mode": "C"}})
        self.assertEqual(s.get("kA4k_AA"), [])
        self.assertEqual(s.get("kShot"), ["Ctrl+4"])
        s.set("a4kShows", None)
        self.assertEqual(s.get("a4kShows"), {})

    def test_legacy_left_click_scroll_and_speed_migrations_remain_intact(self):
        s = self.settings({"kPlay": ["Space"], "kShot": ["S"], "kSeekBack": ["Left"],
                           "kAnime4K": ["MouseLeft"]})
        # Explicit Anime4K left-click owner must not be stolen by playback migration.
        self.assertEqual(s.get("kAnime4K"), ["MouseLeft"])
        self.assertEqual(s.get("kPlay"), ["Space"])
        self.assertEqual(s.get("kShot"), ["Shift+S"])
        self.assertEqual(s.get("kSpeedDown"), ["S"])
        self.assertIn("MouseLeft+WheelDown", s.get("kSeekBack"))
        self.assertTrue(s.get("leftClickKeys"))
        self.assertTrue(s.get("scrollKeys"))

    def test_per_show_memory_set_keep_survives_cancel_without_saving_unrelated_edits(self):
        s = self.settings({"a4kQ": "High"})
        s.begin()
        s.set("a4kQ", "Fast")
        expected = {"fixture-show": {"on": True, "mode": "B"}}
        s.setKeep("a4kShows", expected)
        persisted = json.loads(self.file.read_text(encoding="utf-8"))
        self.assertEqual(persisted["a4kQ"], "High")
        self.assertEqual(persisted["a4kShows"], expected)
        s.cancel()
        self.assertEqual(s.get("a4kQ"), "High")
        self.assertEqual(s.get("a4kShows"), expected)
        self.assertEqual(self.settings().get("a4kShows"), expected)


if __name__ == "__main__":
    unittest.main(verbosity=2)
