"""Focused exact same-ID catalog rating hint checks, offline."""
from collections import OrderedDict
from types import SimpleNamespace
from pathlib import Path
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv.showinfo import ShowInfo


class HintTests(unittest.TestCase):
    def test_exact_hint_only_fills_missing_score_and_id(self):
        model = SimpleNamespace(_catalog_hints=OrderedDict(), _catalog_valid=ShowInfo._catalog_valid)
        card = {"source": "simkl", "sid": 42, "kind": "anime",
                "ids": {"simkl": 42, "imdb": "tt1234567"},
                "ratings": {"imdb": {"rating": 8.1}, "simkl": {"rating": 7.2}}}
        ShowInfo.rememberCatalogResult(model, card)
        doc = {"kind": "anime", "show": {"title": "Verified", "ids": {"simkl": 42},
                                         "ratings": {"simkl": {"rating": 8.7}}}, "eps": []}
        merged = ShowInfo._catalog_with_hint(model, doc, 42, "anime")
        self.assertEqual(merged["show"]["ids"]["imdb"], "tt1234567")
        self.assertEqual(merged["show"]["ratings"]["imdb"]["rating"], 8.1)
        self.assertEqual(merged["show"]["ratings"]["simkl"]["rating"], 8.7)
        self.assertNotIn("imdb", doc["show"]["ids"])
        self.assertNotIn("imdb", doc["show"]["ratings"])
        direct = dict(doc, show=dict(doc["show"], ids={"simkl": 42, "imdb": "tt7654321"}))
        rejected = ShowInfo._catalog_with_hint(model, direct, 42, "anime")
        self.assertNotIn("imdb", rejected["show"]["ratings"])
        self.assertIs(ShowInfo._catalog_with_hint(model, doc, 43, "anime"), doc)
        invalid_card = dict(card, sid=99)
        ShowInfo.rememberCatalogResult(model, invalid_card)
        self.assertNotIn((99, "anime"), model._catalog_hints)


if __name__ == "__main__":
    unittest.main(verbosity=2)
