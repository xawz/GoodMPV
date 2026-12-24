"""Exact local rating association and fallback dispatch, all synthetic and offline."""
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv.showinfo import ShowInfo, rating_chips


def account(title, year=2020, sid=42):
    return {"title": title, "year": year, "kind": "shows", "ids": {"simkl": sid}}


def document(title, year=2020, sid=42, **extra):
    return {"kind": "tv", "show": {"title": title, "year": year, "ids": {"simkl": sid},
                                    "ratings": {"imdb": {"rating": 8.1}}, **extra}, "eps": []}


def model(*, title="Synthetic Title", year=2020, other=None, exact=False):
    remote = {42: account(title, year)}
    if other is not None:
        remote[99] = other
    m = SimpleNamespace(_lib=SimpleNamespace(item=lambda _: {"year": year}), _remote=remote,
                        _on=lambda: True, _skOn=lambda: True,
                        _tr=SimpleNamespace(ownsMal=lambda _: False), clearRatingLinks=Mock(),
                        _idFor=lambda *a, **k: (42, exact), _remap=Mock(return_value={}),
                        _local_rating=Mock(return_value={"title": title, "chips": []}),
                        _build=Mock(return_value={"ok": True}))
    m._ratingLocalMatch = lambda *a: ShowInfo._ratingLocalMatch(m, *a)
    return m


class RatingModelTests(unittest.TestCase):
    def test_unicode_collision_never_identifies_other_title(self):
        local = "\u65e5\u672c Show"
        other = "\u4e2d\u56fd Show"
        m = model(title=other)
        self.assertFalse(ShowInfo._ratingLocalMatch(m, local, "fixture.mkv", 42, document(other), False))

    def test_known_wrong_year_and_competing_same_title(self):
        m = model()
        self.assertFalse(ShowInfo._ratingLocalMatch(m, "Synthetic Title", "fixture.mkv", 42, document("Synthetic Title", 2010), False))
        m._remote[99] = account("Synthetic Title", 2020, 99)
        self.assertFalse(ShowInfo._ratingLocalMatch(m, "Synthetic Title", "fixture.mkv", 42, document("Synthetic Title"), False))
        m._remote[99]["year"] = 2010
        self.assertTrue(ShowInfo._ratingLocalMatch(m, "Synthetic Title", "fixture.mkv", 42, document("Synthetic Title"), False))
        m._remote[99]["year"] = None
        self.assertFalse(ShowInfo._ratingLocalMatch(m, "Synthetic Title", "fixture.mkv", 42, document("Synthetic Title"), False))

    def test_exact_unicode_aliases_and_same_id_account_only(self):
        m = model(title="Original Title")
        d = document("Original Title", en_title="English Title", alt_titles=[{"name": "\u65e5\u672c\u8a9e"}], all_titles=["Local Alias"])
        for alias in ("English Title", "\u65e5\u672c\u8a9e", "Local Alias"):
            self.assertTrue(ShowInfo._ratingLocalMatch(m, alias, "fixture.mkv", 42, d, False))
        m._remote[42] = account("Account Alias")
        self.assertTrue(ShowInfo._ratingLocalMatch(m, "Account Alias", "fixture.mkv", 42, d, False))
        m._remote[42]["ids"]["simkl"] = 99
        self.assertFalse(ShowInfo._ratingLocalMatch(m, "Account Alias", "fixture.mkv", 42, d, False))

    def test_conflicting_detail_id_never_verifies_title_only(self):
        m = model()
        self.assertFalse(ShowInfo._ratingLocalMatch(m, "Synthetic Title", "fixture.mkv", 42, document("Synthetic Title", sid=99), False))

    def test_wrong_title_uses_ratings_only_fallback_not_remote_rows(self):
        m = model(title="Other Title")
        m._get = Mock(return_value=document("Other Title"))
        result = ShowInfo.forShow(m, "Synthetic Title", "tv", "fixture.mkv")
        self.assertEqual(result["chips"], [])
        m._local_rating.assert_called_once_with("Synthetic Title", "tv", "fixture.mkv")
        m._build.assert_not_called()
        m._remap.assert_not_called()

    def test_manual_or_exact_file_match_remains_authoritative(self):
        m = model(title="Different Provider Name", exact=True)
        d = document("Different Provider Name", year=2010)
        m._get = Mock(return_value=d)
        self.assertTrue(ShowInfo._ratingLocalMatch(m, "Local Name", "fixture.mkv", 42, d, True))
        self.assertTrue(ShowInfo.forShow(m, "Local Name", "tv", "fixture.mkv")["ok"])
        m._build.assert_called_once_with(42, d, False, {})
        m._local_rating.assert_not_called()
        # A rating can still be genuine on an explicitly matched provider page
        # even though its external link is unusable (bad IMDb ID, conflict).
        chips, _ = rating_chips(42, "tv", {"ids": {"simkl": 99, "imdb": "invalid"}, "ratings": {"imdb": {"rating": 8.1}}})
        self.assertEqual(chips[0]["text"], "8.1 IMDb")
        self.assertEqual(chips[0]["url"], "")

    def test_verified_title_association_keeps_existing_show_rows(self):
        m = model()
        d = document("Synthetic Title")
        m._get = Mock(return_value=d)
        self.assertTrue(ShowInfo.forShow(m, "Synthetic Title", "tv", "fixture.mkv")["ok"])
        m._build.assert_called_once_with(42, d, False, {})
        m._local_rating.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
