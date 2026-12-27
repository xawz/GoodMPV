"""Exact per-file Ignore/restore preferences, isolated synthetic library/profile."""
from pathlib import Path
import json
import os
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QCoreApplication, QObject, Signal
from goodmpv.library import Library, parse
from goodmpv.rename_guard import rename_pending

APP = QCoreApplication.instance() or QCoreApplication([])


class Settings(QObject):
    valueChanged = Signal(str, "QVariant")

    def __init__(self, root, profile):
        super().__init__()
        self.root, self.folder = str(root), str(profile)

    def get(self, key):
        return {"libPath": self.root, "firstRun": False, "posters": False}.get(key)


@unittest.skipUnless(os.name == 'nt', 'native local NTFS identity tests')
class IgnoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(prefix='goodmpv-ignore-test-')
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.profile, self.root = base/'profile', base/'library'
        self.profile.mkdir(); self.root.mkdir()
        self.folder = self.root/'New folder'; self.folder.mkdir()
        self.videos = [str(self.folder/f'{i:02d}.mkv') for i in range(1,4)]
        self.film = str(self.folder/'Known Film (2003).mkv')
        self.paths = self.videos + [self.film]
        for i, path in enumerate(self.paths):
            Path(path).write_bytes(f'synthetic-{i}'.encode())
        self.sub = self.folder/'01.ar.srt'; self.sub.write_bytes(b'synthetic subtitles')
        self.history = {os.path.normcase(self.videos[0]): {"watched":True,"pos":120,"dur":420,"last":123}}
        (self.profile/'history.json').write_text(json.dumps(self.history),encoding='utf-8')
        self.parsed = [parse(path, str(self.root)) for path in self.paths]
        self.config = Settings(self.root, self.profile)
        self.lib = self.make_lib()
        self.lib._saveCache(self.parsed)
        self.suppress = patch.multiple(Library, startPosters=lambda self: None, _startThumbs=lambda self: None)
        self.suppress.start(); self.addCleanup(self.suppress.stop)

    def make_lib(self, live=True):
        lib = Library(self.config)
        lib._build(self.parsed)
        lib._lastRoot = str(self.root)
        lib._scanned = True
        lib._scanState = 'ready' if live else 'cached'
        return lib

    def row(self, path, lib=None):
        lib = lib or self.lib
        return next(r for r in lib.renameFiles(str(self.folder)) if r['path']==path)

    def ignored(self, path, lib=None):
        lib = lib or self.lib
        return next(r for r in lib.ignoredVideos if r['path']==path)

    def test_ignore_single_unresolved_not_group_then_restore(self):
        a, b, c = self.videos
        before = {p: Path(p).read_bytes() for p in self.paths + [str(self.sub)]}
        self.assertEqual(len(self.lib.unresolvedVideos),3)
        row = self.row(a)
        self.assertTrue(self.lib.ignoreRenameFile(a, row['stamp'])['ok'])
        self.assertEqual([r['path'] for r in self.lib.unresolvedVideos], [b,c])
        self.assertEqual(self.lib.renameCandidates[0]['count'],2)
        self.assertNotIn(a, {r['path'] for r in self.lib.renameFiles(str(self.folder))})
        self.assertEqual(len(self.lib._allParsed),4)
        self.assertEqual(set(self.lib._byPath), {self.film})
        self.assertTrue(rename_pending(self.lib,a))
        self.assertIsNone(self.lib.providerIdentity(a))
        self.assertEqual(self.lib.identityPaths(a), ())
        self.assertTrue(self.ignored(a)['active'])
        self.assertEqual(self.lib._hist,self.history)
        self.assertEqual({p: Path(p).read_bytes() for p in before},before)
        restored = self.lib.unignoreRenameFile(a,self.ignored(a)['stamp'])
        self.assertTrue(restored['ok'],restored)
        self.assertEqual(len(self.lib.unresolvedVideos),3)
        self.assertFalse(self.lib.ignoredVideos)
        self.assertTrue(rename_pending(self.lib,a)) # unresolved, not ignored
        self.assertEqual(self.lib._hist,self.history)
        self.assertEqual({p: Path(p).read_bytes() for p in before},before)

    def test_valid_item_ignored_from_provider_and_cards_persisted_restart(self):
        row = self.row(self.film)
        self.assertTrue(self.lib.ignoreRenameFile(self.film,row['stamp'])['ok'])
        self.assertFalse(self.lib._items['movies'])
        self.assertTrue(rename_pending(self.lib,self.film))
        self.assertNotIn(self.film,self.lib._byPath)
        self.assertFalse(self.lib.groupIdFor(self.film))
        # Fresh process-equivalent Library reads persisted preference before cache load.
        other = Library(self.config)
        self.assertTrue(rename_pending(other,self.film))
        self.assertTrue(other.loadCache())
        self.assertTrue(self.ignored(self.film,other)['active'])
        self.assertFalse(other._items['movies'])
        self.assertIsNone(other.providerIdentity(self.film))
        token=self.ignored(self.film,other)['stamp']
        self.assertTrue(other.unignoreRenameFile(self.film,token)['ok'])
        self.assertFalse(other.ignoredVideos)
        self.assertIn(self.film,other._byPath)
        self.assertFalse(rename_pending(other,self.film))

    def test_same_path_new_file_and_stale_stamp(self):
        old = self.row(self.film)
        self.assertTrue(self.lib.ignoreRenameFile(self.film,old['stamp'])['ok'])
        original = Path(self.film)
        original.rename(original.with_suffix('.old'))
        original.write_bytes(b'new-synthetic-file')
        self.assertFalse(rename_pending(self.lib,self.film))
        self.assertFalse(self.lib.ignoreRenameFile(self.film,old['stamp'])['ok'])
        restarted = self.make_lib()
        self.assertIn(self.film,restarted._byPath)
        self.assertFalse(self.ignored(self.film,restarted)['active'])
        self.assertFalse(rename_pending(restarted,self.film))
        # Can remove just the stale preference using its exact saved record.
        self.assertTrue(restarted.unignoreRenameFile(self.film,self.ignored(self.film,restarted)['stamp'])['ok'])
        self.assertEqual(original.read_bytes(), b'new-synthetic-file')

    def test_reject_bad_path_stamp_failed_save_and_ignored_preview(self):
        a=self.videos[0]; row=self.row(a)
        outside=Path(self.tmp.name)/'outside.mkv'; outside.write_bytes(b'not-library')
        self.assertFalse(self.lib.ignoreRenameFile(str(outside),Library._renameSelectionStamp(str(outside)))['ok'])
        self.assertFalse(self.lib.ignoreRenameFile(a,'stale')['ok'])
        with patch.object(self.lib,'_writeRenameJson',side_effect=OSError('test disk failure')):
            self.assertFalse(self.lib.ignoreRenameFile(a,row['stamp'])['ok'])
        self.assertFalse(self.lib.ignoredVideos)
        self.assertEqual(len(self.lib.unresolvedVideos),3)
        self.assertTrue(self.lib.ignoreRenameFile(a,row['stamp'])['ok'])
        self.assertFalse(self.lib.unignoreRenameFile(a,'wrong')['ok'])
        with patch.object(self.lib,'_writeRenameJson',side_effect=OSError('test disk failure')):
            self.assertFalse(self.lib.unignoreRenameFile(a,self.ignored(a)['stamp'])['ok'])
        result = self.lib.previewIdentifiedRename([dict(path=a,stamp=row['stamp'],choice='fake')])
        self.assertFalse(result['token'])
        self.assertIn('ignored',result['errors'][0].lower())
        group=self.lib.previewRename(str(self.folder),'New Show','1')
        self.assertTrue(group['token'],group)
        self.assertEqual(group['videos'],2)
        self.assertFalse(any(r.get('oldName')=='01.mkv' for r in group['rows']))
        token=group['token']
        self.assertTrue(self.lib.unignoreRenameFile(a,self.ignored(a)['stamp'])['ok'])
        self.assertFalse(self.lib.applyRename(token)['ok'])
        self.assertTrue(Path(a).exists())

    def test_ignored_hardlink_refused(self):
        a=self.videos[0]; row=self.row(a)
        alias=self.folder/'hardlink.mkv'
        try: os.link(a,alias)
        except OSError: self.skipTest('hardlink unavailable on fixture volume')
        self.assertFalse(self.lib.ignoreRenameFile(a,row['stamp'])['ok'])
        self.assertFalse(self.lib.ignoredVideos)


if __name__ == '__main__':
    unittest.main()
