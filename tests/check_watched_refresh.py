"""Regression checks for watched membership during a Simkl refresh."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

from PySide6.QtCore import QCoreApplication, QObject, Signal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goodmpv.library import Library

APP = QCoreApplication.instance() or QCoreApplication([])


class Settings(QObject):
    valueChanged = Signal(str, object)

    def __init__(self, folder):
        super().__init__()
        self.folder = folder

    def get(self, key):
        return None


class WatchedEpisodes(list):
    def __init__(self, episodes):
        super().__init__(episodes)
        self.passes = 0

    def __iter__(self):
        self.passes += 1
        return super().__iter__()


class WatchedRefreshTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.settings = Settings(folder.name)
        self.library = Library(self.settings)
        self.files = [
            dict(path=f"C:/TV/Example/S01E{episode:02}.mkv", kind="episode", season=1,
                 episode=episode)
            for episode in range(1, 5)
        ]
        self.matches = {
            file["path"]: dict(show={"ids": {"simkl": 123}}, episode=file)
            for file in self.files
        }

    @staticmethod
    def remote(watched, **overrides):
        row = dict(kind="shows", title="Example", ids={"simkl": 123}, status="watching",
                   count=1, watched=watched)
        return dict(row, **overrides)

    def test_watch_list_is_indexed_once_and_a_new_refresh_sees_new_data(self):
        self.library._items["tv"] = [
            dict(title="Example", eps=self.files, providerIdentity=dict(id=123, kind="tv")),
        ]
        watched = WatchedEpisodes([[1, 2]])
        remote = [self.remote(watched)]
        self.library.applyRemote(remote, {}, self.matches)
        self.assertEqual(watched.passes, 1)
        self.assertFalse(self.library.isWatched(self.files[0]["path"]))
        self.assertTrue(self.library.isWatched(self.files[1]["path"]))

        watched[:] = [[1, 1]]
        self.library.applyRemote(remote, {}, self.matches)
        self.assertEqual(watched.passes, 2)
        self.assertTrue(self.library.isWatched(self.files[0]["path"]))
        self.assertFalse(self.library.isWatched(self.files[1]["path"]))

    def test_absent_and_malformed_rows_do_not_replace_existing_exact_results(self):
        path = self.files[0]["path"]
        self.library.applyRemote([self.remote([[1, 1]])], {}, self.matches)
        expected = dict(self.library._sure)
        self.library.applyRemote([], {}, self.matches)
        self.library.applyRemote([self.remote([None])], {}, self.matches)
        self.assertEqual(self.library._sure, expected)
        self.assertTrue(self.library._sure[os.path.normcase(path)])

    def test_distinct_rows_with_same_provider_id_keep_separate_watch_lists(self):
        self.library._items["tv"] = [dict(title="Example", eps=self.files)]
        # Exact IDs resolve to the last provider row; the title fallback
        # resolves to the first. Each path keeps its existing precedence.
        remote = [
            self.remote([[1, 1]]),
            self.remote([[1, 2]], title="Other Show"),
        ]
        path = self.files[1]["path"]
        self.library.applyRemote(remote, {}, {path: self.matches[path]})
        self.assertTrue(self.library.isWatched(self.files[0]["path"]))
        self.assertTrue(self.library.isWatched(path))
        self.assertFalse(self.library.isWatched(self.files[2]["path"]))

    def test_completed_rows_do_not_need_a_watch_list(self):
        self.library.applyRemote([self.remote([None], status="completed")], {}, self.matches)
        self.assertEqual(len(self.library._sure), len(self.files))
        self.assertTrue(all(self.library._sure.values()))


if __name__ == "__main__":
    unittest.main()
