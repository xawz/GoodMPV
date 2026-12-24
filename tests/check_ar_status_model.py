"""Headless exact watched My List model checks, with synthetic metadata only."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv.showinfo import ShowInfo, _key


class Fixture:
    # Actual pure model methods, no QObject, files, app, or provider connection.
    isArabicWatched = ShowInfo.isArabicWatched
    _arLocalPaths = ShowInfo._arLocalPaths
    _myListCard = ShowInfo._myListCard
    _arLocalChanged = ShowInfo._arLocalChanged
    _arQuery = staticmethod(ShowInfo._arQuery)
    _nextCode = ShowInfo._nextCode
    _kind = staticmethod(ShowInfo._kind)
    _unwatched = staticmethod(ShowInfo._unwatched)
    _card = ShowInfo._card

    def _malOn(self):
        return True

    def _bump(self):
        self.bumps += 1

    def __init__(self):
        self._remote = {10: {"watched": [[1, 1]]}, 11: {"watched": [[1, 2]]}}
        self._mal = SimpleNamespace(watchedOf=lambda n: {2} if n == 12 else set())
        self._lib = SimpleNamespace(_byPath={}, scanning=False, _items={},
                                    isWatched=lambda p: p in self.watched)
        self.watched = set()
        self.bumps = 0
        for path, title, ep, season, year, watched in (
                ("watch", "Example", 2, 1, 2026, True),
                ("unwatch", "Example", 2, 1, 2026, False),
                ("other_ep", "Example", 1, 1, 2026, True),
                ("other_title", "Other", 2, 1, 2026, True),
                ("other_year", "Example", 2, 1, 1990, True),
                ("remap", "Example", 2, 2, 2026, True)):
            self.add(path, title, ep, season, year, watched)

    def add(self, path, title, episode=2, season=1, year=2026, watched=False):
        item = dict(path=path, kind="episode", show=title, episode=episode, season=season, year=year)
        self._lib._byPath[path] = item
        if watched:
            self.watched.add(path)
        return item

    def groups(self):
        grouped = {}
        for e in self._lib._byPath.values():
            # Legacy library groups may accidentally merge non-Latin titles.
            key = ("tv", _key(e["show"]))
            group = grouped.setdefault(key, [dict(title=e["show"], eps=[])])[0]
            group["eps"].append(e)
        self._lib._items = {"tv": [g[0] for g in grouped.values()]}
        return grouped


def query(**kw):
    return dict(dict(kind="episode", title="Example", year=2026,
                     season=1, episode=2, service_id=10), **kw)


class ExactModelTests(unittest.TestCase):
    def test_exact_simkl_local_and_remapped_watched(self):
        f = Fixture()
        cases = [
            ("", query(episode=1), True),
            ("", query(), False),
            ("", query(service_id=11), True),
            ("watch", query(), True),
            ("unwatch", query(), False),
            ("other_ep", query(), False),
            ("other_title", query(), False),
            ("other_year", query(), False),
            ("remap", query(), False),
            ("remap", query(localSeason=2), True),
            ("", query(watch_local_paths=["unwatch", "watch"]), True),
            ("", query(watch_local_paths=["other_ep", "other_title"]), False),
            ("unwatch", query(service_id=11, watch_local_rewatch=True), False),
            ("watch", query(service_id=11, watch_local_rewatch=True), True),
        ]
        for path, target, expected in cases:
            with self.subTest(path=path, target=target):
                self.assertEqual(expected, f.isArabicWatched(path, target))

    def test_exact_mal_relative_watch(self):
        f = Fixture()
        self.assertTrue(f.isArabicWatched("", query(service_id=-12)))
        self.assertFalse(f.isArabicWatched("", query(service_id=-12, episode=3)))
        self.assertTrue(f.isArabicWatched("", query(service_id=-13, episode=18,
                                                   watch_service_id=-12, watch_episode=2)))
        self.assertFalse(f.isArabicWatched("", query(service_id=-12, episode=18,
                                                    watch_service_id=-13, watch_episode=2)))

    def test_unicode_group_collision_and_refresh(self):
        f = Fixture()
        wrong_title = "中国 Show"
        right_title = "日本 Show"
        f.add("wrong", wrong_title, watched=True)
        f.add("right", right_title)
        f.add("same-old-year", right_title, year=2000, watched=True)
        f.add("same-other-ep", right_title, episode=1, watched=True)
        target = query(title=right_title, watch_local_paths=["wrong"])
        groups = f.groups()
        self.assertEqual(_key(wrong_title), _key(right_title))
        self.assertEqual(["right"], f._arLocalPaths(target, groups, "tv"))
        self.assertFalse(f.isArabicWatched("", target))
        self.assertFalse(f.isArabicWatched("wrong", target))
        card = f._myListCard(10, dict(title=right_title, year=2026,
                                     next="S01E02", total=3, count=1), groups)
        self.assertEqual("right", card["arPath"])
        self.assertEqual(["right"], card["arQuery"]["watch_local_paths"])
        self.assertFalse(card["arWatched"])

        # Remove exact local episode while stale legacy group and watched
        # previous/other titles remain. The pathless exact query stays valid.
        del f._lib._byPath["right"]
        f.groups()
        f._lists = {"mylist": [card]}
        f._arLocalChanged()
        updated = f._lists["mylist"][0]
        self.assertEqual("", updated["arPath"])
        self.assertNotIn("watch_local_paths", updated["arQuery"])
        self.assertEqual(right_title, updated["arQuery"]["title"])
        self.assertFalse(updated["arWatched"])
        self.assertEqual(1, f.bumps)

    def test_pure_unicode_empty_legacy_bucket(self):
        f = Fixture()
        wrong_title = "中国"
        right_title = "日本"
        f.add("wrong", wrong_title, watched=True)
        f.add("right", right_title)
        target = query(title=right_title)
        self.assertEqual("", _key(right_title))
        self.assertEqual(["right"], f._arLocalPaths(target, f.groups(), "tv"))
        self.assertFalse(f.isArabicWatched("wrong", target))
        f.watched.add("right")
        self.assertTrue(f.isArabicWatched("right", target))


if __name__ == "__main__":
    unittest.main(verbosity=2)
