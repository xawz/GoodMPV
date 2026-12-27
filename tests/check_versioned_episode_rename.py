"""Versioned title-less episode names, cache migration and real rename transaction.
Synthetic temp media only, no external account/provider or real library access.
"""
from __future__ import annotations
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QCoreApplication, QObject, Signal
from goodmpv.library import Library, parse
from goodmpv.rename_plan import detect_placeholders, plan_rename
from goodmpv import metatags

app = QCoreApplication.instance() or QCoreApplication([])
checks = 0
def check(value, label):
    global checks
    assert value, label
    checks += 1
    print('PASS:', label)
class Settings(QObject):
    valueChanged=Signal(str, 'QVariant')
    def __init__(self, root, profile):
        super().__init__(); self.root,self.folder=str(root),str(profile)
    def get(self,k):
        return {'libPath':self.root,'firstRun':False,'posters':False,'skAuto':False}.get(k)
def wait(lib):
    until=time.monotonic()+15
    while lib.scanning and time.monotonic()<until:
        app.processEvents(); time.sleep(.01)
    assert not lib.scanning and lib.scanState=='ready', lib.scanState
with tempfile.TemporaryDirectory(prefix='goodmpv-versioned-rename-') as td:
    base=Path(td); root=base/'media'; profile=base/'profile'; profile.mkdir()
    main=root/'TV'/'New folder'; variant=root/'TV'/'New folder (2)'; mixed=root/'TV'/'New folder (3)'; titled=root/'TV'/'Known'; movies=root/'Movies'
    for folder in (main,variant,mixed,titled,movies): folder.mkdir(parents=True)
    numbered=[main/f's02E{i}v2.mkv' for i in range(1,25)]
    varied=[variant/name for name in ('[Group]S02E01v3.MKV','s02e2v1.1080p.mkv','1080pS02E03v2.mkv','S02E04v3suffix.mkv')]
    ambiguous=[mixed/name for name in ('S02E01v2.mkv','S03E02v3.mkv','S02E03.S03E04.mkv')]
    real_films=[mixed/'1917.mkv',movies/'300.mkv',movies/'F1.mkv',movies/'Blade Runner 2099.mkv']
    prefixed=[titled/'FixtureTitleS02E10v2Ending.mkv',titled/'FixtureTitle.s02e11v3.WEB-DL.mkv']
    companions=[main/'s02E1v2.ar.srt',main/'s02E24v2.EN.ass',variant/'s02e2v1.1080p.en.srt']
    unrelated=[main/'s02E1.srt',main/'s02E2v3.ar.srt',main/'notes.txt']
    paths=numbered+varied+ambiguous+real_films+prefixed
    for i,path in enumerate(paths+companions+unrelated): path.write_bytes(('synthetic fixture %d'%i).encode())
    originals={path:path.read_bytes() for path in paths+companions+unrelated}
    check(all((p:=parse(str(path),str(root)))['kind']=='episode' and p['season']==2 and p['episode']==i and p['show']=='Unknown' for i,path in enumerate(numbered,1)), '24 exact versioned filenames parse actual season/episode and no invented title')
    check([p.episode for p in detect_placeholders(map(str,numbered))]==list(range(1,25)), '24 numbered placeholder paths include literal E24, not sort order')
    check([(p:=parse(str(path),str(root)))['season'] for path in varied]==[2]*4, 'release prefix/dotted suffix/mixed padding and revision variants recognized')
    check([p.episode for p in detect_placeholders(map(str,varied))]==[1,2,3,4], 'title-less revision and suffix variants share exact group')
    check(all((p:=parse(str(path),str(root)))['show']=='FixtureTitle' and p['season']==2 for path in prefixed), 'adjacent alphabetic title and suffix parse named TV series')
    check(all(parse(str(path),str(root))['kind']=='movie' for path in real_films), 'genuine numeric/movie titles unchanged')
    check([p.episode for p in detect_placeholders([str(main/'S02E01-720p.mkv'),str(main/'S02E02-10bit.mkv'),str(main/'S02E03-4k.mkv')])]==[1,2,3], 'technical numeric suffixes are not mistaken for multi-episode ranges')
    check(not detect_placeholders([str(main/'S02E1234.mkv'),str(main/'S02E01v1234.mkv'),str(main/'S02E01-E03.mkv'),str(main/'S02E01.S03E02.mkv')]), 'oversized numbers, multi-episode ranges and multiple codes never batch')
    check(parse(str(ambiguous[-1]),str(root)).get('ambiguousEpisodeCode'), 'multiple independent codes quarantined for individual identity')
    # Seed the exact 1.2.13 presentation bug: each versioned episode was a movie.
    def old_movie(path): return {'path':str(path),'file':path.name,'kind':'movie','category':'movie','title':path.stem,'year':0,'edition':'','quality':'','hdr':'','remux':False}
    stale=[old_movie(p) if p in numbered+varied+prefixed else parse(str(p),str(root)) for p in paths]
    (profile/'library.json').write_text(json.dumps({'root':str(root),'items':stale,'art':{}}),encoding='utf-8')
    first_key=os.path.normcase(str(numbered[0])); progress={'watched':True,'pos':17,'dur':60,'last':123}
    (profile/'history.json').write_text(json.dumps({first_key:progress}),encoding='utf-8')
    lib=Library(Settings(root,profile)); check(lib.loadCache(),'old movie cache safely loaded/reconciled')
    check(all(lib.isRenamePending(str(path)) for path in numbered+varied+ambiguous), 'all unresolved explicit codes blocked from automatic provider work immediately')
    check({item['title'] for item in lib._items['movies']}=={'1917','300','F1','Blade Runner 2099'}, '24 stale movie cards removed narrowly, real movies remain')
    check(lib._find('tv:fixturetitle') and len(lib._find('tv:fixturetitle')['eps'])==2, 'named glued S/E records repair to proper TV episodes')
    groups={row['folder']:row for row in lib.renameCandidates}
    g=groups.get(str(main),{}); check(g.get('count')==24 and g.get('season')=='2' and g.get('bulk') and len(g['files'])==24, 'coherent automatic 24-row group with inferred season 2')
    check(sum(row['folder']==str(main) for row in lib.unresolvedVideos)==24, 'unidentified count includes all 24 actual repro files')
    check(str(mixed) not in groups and not lib.inspectRenameFolder(str(mixed))['bulk'], 'mixed seasons/ambiguous codes/true movie not offered as one bulk identity')
    check(lib.inspectRenameFolder(str(main))['bulk'] and lib.inspectRenameFolder(str(main))['count']==24, 'manual Choose folder offers same coherent 24-row bulk group')
    # Pure legacy preview uses complete dot-containing filename stem too.
    plan=plan_rename(map(str,varied),map(str,list(variant.iterdir())),'Variant Show')
    check(not plan.errors and plan.season==2 and len(plan.rows)==4 and any(Path(a).name=='s02e2v1.1080p.en.srt' and Path(b).name=='Variant Show S02E02.en.srt' for a,b in plan.pairs),'exact dotted subtitle stem and recognized suffix preserved')
    # Exact catalog selection binds every real episode number, then actual
    # bridge preview/apply/Undo uses temporary file identities and journal.
    lib.renameCatalogChoice=lambda token: {'kind':'tv','id':321,'title':'Fixture Show','year':2020} if token=='fixture-choice' else None
    with patch.object(metatags,'read',return_value={}), patch.object(Library,'_startThumbs',lambda self:None):
        lib.scan(); wait(lib)
        group=next(row for row in lib.renameCandidates if row['folder']==str(main))
        selections=[{'path':row['path'],'stamp':row['stamp'],'choice':'fixture-choice','season':'2','episode':str(row['episode'])} for row in group['files']]
        bad=[dict(selections[0],season='1')]; check(bool(lib.previewIdentifiedRename(bad)['errors']), 'explicit S02 cannot silently be changed to S01')
        preview=lib.previewIdentifiedRename(selections); check(preview['token'] and preview['videos']==24 and preview['sidecars']==2, 'real exact bridge prepares 24 videos plus two exact companions')
        check(all(path.read_bytes()==data for path,data in originals.items()), 'preview remains read-only')
        result=lib.applyRename(preview['token']); check(result['ok'], 'real temp-folder confirmed rename transaction completes')
        wait(lib)
        for i,path in enumerate(numbered,1): assert (main/f'Fixture Show (2020) S02E{i:02d}.mkv').read_bytes()==originals[path]
        check(not any(path.exists() for path in numbered) and all(path.read_bytes()==originals[path] for path in unrelated+real_films+ambiguous+varied), 'all 24 indices moved, unrelated films/other folders retained byte-exact')
        check(lib.isWatched(str(main/'Fixture Show (2020) S02E01.mkv')), 'watch progress transfers to renamed exact episode')
        check(lib.undoRename()['ok'],'actual temp-folder undo completes'); wait(lib)
        check(all(path.read_bytes()==data for path,data in originals.items()) and lib._h(str(numbered[0]))==progress, 'Undo restores all original video/sidecar bytes and history')
print(f'{checks} focused versioned-episode and actual rename bridge checks passed.')