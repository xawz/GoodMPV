"""Actual offscreen GoodMPV entrypoint regression for the 24-file versioned group.
Run with --all-patterns for supported older numeric/parenthesized/prefix families
through the current exact catalog picker, preview, confirm and Undo UI.
Only synthetic media/profile, local fake catalog responses and Qt window events.
"""
import io,json,os,sys,tempfile,time,traceback,urllib.parse,urllib.request
from pathlib import Path
from unittest.mock import patch
os.environ.update(QT_QPA_PLATFORM='offscreen',GOODMPV_QUICKAPI='software',GOODMPV_NOFOCUS='1',QT_QUICK_CONTROLS_STYLE='Basic')
os.environ.pop('GOODMPV_TESTSCREEN',None);os.environ.pop('GOODMPV_ONEWINDOW',None)
os.environ.setdefault('QT_QPA_FONTDIR',str(Path(os.environ['WINDIR'])/'Fonts'))
from PySide6.QtCore import QObject,QPointF,Qt,QTimer,QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtNetwork import QNetworkRequest
from PySide6.QtQml import QQmlExpression,qmlContext
from PySide6.QtTest import QTest
from check_ar_status_integration import walk,variant
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

# The three historical pre-catalog UI scripts used editable show titles.
# Exercise their supported numbered families through the current picker instead.
FAMILIES={
    'versioned':([f's02E{i}v2.mkv' for i in range(1,25)],'2',2),
    'bare-26':([f'{i:02d}.mkv' for i in range(1,27)],'',2),
    '0-parens':([f'0 ({i}).mkv' for i in (1,2,3)],'',2),
    'season-parens':([f's01 ({i}).mkv' for i in (1,2,3)],'1',1),
    'parenthesized':([f'({i:02d}).mkv' for i in (1,2,3)],'',2),
    'letter-prefix':([f'A{i:02d}.mkv' for i in (1,2,3)],'',2),
    'episode-label':([f'Episode {i}.mkv' for i in (1,2,3)],'',2),
}

def run(base,family='versioned'):
    names,season_hint,season=FAMILIES[family]
    n=len(names)
    sidecars=[Path(names[0]).with_suffix('.ar.srt').name,Path(names[-1]).with_suffix('.en.ass').name]
    os.environ.update(GOODMPV_HOME=str(base),GOODMPV_SELFTEST=str(base))
    from goodmpv import console,library,netcache,paths
    # Worktrees may omit the untracked bundled mpv DLL; the test runner can
    # provide an existing, authorized local library directory.
    if not Path(paths.LIB).is_dir() and os.environ.get("GOODMPV_TEST_LIB"):
        paths.LIB=os.environ["GOODMPV_TEST_LIB"]
    from goodmpv.version import VERSION
    rootdir=base/'media'; group=rootdir/'TV'/'New folder'; mixed=rootdir/'TV'/'New folder (2)'; group.mkdir(parents=True);mixed.mkdir(parents=True)
    for directory,entries in [(group,names+sidecars+['notes.txt']),
                             (mixed,['S02E01v2.mkv','S03E02v3.mkv','1917.mkv'])]:
        for name in entries:(directory/name).write_bytes(('synthetic '+name).encode())
    def snapshots():return {p:p.read_bytes() for p in rootdir.rglob('*') if p.is_file()}
    original=snapshots()
    cache=[]
    for p in rootdir.rglob('*.mkv'):
        cache.append(dict(path=str(p),file=p.name,kind='movie',category='movie',title=p.stem,year=0,edition='',quality='',hdr='',remux=False))
    (base/'library.json').write_text(json.dumps(dict(root=str(rootdir),items=cache,art={})),encoding='utf-8')
    (base/'settings.json').write_text(json.dumps(dict(firstRun=False,seenVersion=VERSION,libPath=str(rootdir),autoScan=False,autoUpdate=False,posters=False,
        ssAuto=False,ssKey='',ssSync='Off',ssSave=False,subLang='Off',skAuto=False,skLib=False,simklToken='synthetic-token',skClient='synthetic-client',simklUser='SyntheticAccount',
        libZoom='100%',vol=0,startFull=False,onTop='Never',winW=1280,winH=800)),encoding='utf-8')
    (base/'simkl_list.json').write_text(json.dumps(dict(user='SyntheticAccount',items=[],activity='',at=time.time())),encoding='utf-8')
    checks=[]; errors=[]; unexpected=[]; writes=[]; queries=[]
    class Reply(io.BytesIO):
        def __init__(self,data):super().__init__(data);self.headers={'Content-Length':str(len(data))};self.status=200
    def reply(obj):return Reply(json.dumps(obj).encode())
    sid=87612; title='Fixture '+family.replace('-',' ').title()+' Series'; year=2020
    doc=dict(title=title,year=year,ids={'simkl':sid,'simkl_id':sid},type='tv',kind='tv',endpoint_type='tv',poster='',status='ended',runtime=24,ratings={'simkl':{'rating':8.5}},total_episodes=n)
    def urlopen(req,*args,**kwargs):
        url=req.full_url if hasattr(req,'full_url') else str(req);u=urllib.parse.urlsplit(url);method=req.get_method() if hasattr(req,'get_method') else 'GET';q=urllib.parse.parse_qs(u.query)
        if u.netloc=='api.simkl.com':
            if u.path=='/search/file':return reply({})
            if u.path.startswith('/search/'):
                queries.append(q.get('q',[''])[0]);return reply([doc] if q.get('q',[''])[0]==title else [])
            if u.path==f'/tv/{sid}':return reply(doc)
            if u.path==f'/tv/episodes/{sid}':return reply([dict(type='episode',season=season,episode=e,title=f'Episode {e}',aired=True) for e in range(1,n+1)])
            if u.path=='/sync/activities':return reply({'all':'synthetic'})
            if u.path.startswith('/sync/all-items/'):return reply({u.path.rsplit('/',1)[-1]:[]})
            if u.path.startswith('/calendar/'):return reply([])
            if u.path.startswith('/sync/'):writes.append((method,u.path));return reply({})
        unexpected.append((method,u.netloc,u.path));raise AssertionError('Unexpected external request in isolated test')
    orig_qreq=netcache._Manager.createRequest
    def qreq(obj,op,request,data=None):
        u=request.url()
        if u.scheme() in ('http','https'):
            unexpected.append(('Qt',u.host(),u.path()));request=QNetworkRequest(request);request.setUrl(QUrl.fromLocalFile(str(base/'blocked')))
        return orig_qreq(obj,op,request,data)
    sys.argv=['main.py'];import main
    class NullOutputs(main.player.mpv.MPV):
        def __init__(self,*args,**kw):kw.pop('wid',None);kw.update(vo='null',ao='null',hwdec='no');super().__init__(*args,**kw)
    class OffscreenHost(main.Host):
        def showEvent(self,ev):pass
        def _taskbar(self):return None
        def _updateFullscreenZOrder(self,*args,**kw):pass
        def attach(self,overlay):assert QGuiApplication.platformName()=='offscreen';overlay.resize(1280,800)
    def require(ok,label):assert ok,label;checks.append(label);print('PASS:',label,flush=True)
    def selftest(engine,_):
        win=engine.rootObjects()[0];ctx=engine.rootContext();lib=ctx.contextProperty('library');catalog=ctx.contextProperty('renameCatalog')
        def item(n):return next((i for i in walk(win.contentItem()) if i.objectName()==n and i.isVisible()),None)
        def dlg():return win.findChild(QObject,'libraryRenameDialog')
        def val(o,k):return variant(o.property(k))
        def evaluate(o,expr):q=QQmlExpression(qmlContext(o),o,expr);v=q.evaluate();assert not q.hasError(),q.error().toString();return v
        def wait(pred,label):
            for _ in range(300):
                if pred():return
                yield 25
            raise AssertionError('Timeout '+label)
        def click(o):
            assert o is not None and o.isVisible() and o.isEnabled(),o
            a=o.parentItem()
            while a is not None:
                if a.metaObject().indexOfProperty('contentY')>=0 and a.metaObject().indexOfProperty('contentItem')>=0:
                    pos=o.mapToItem(a.property('contentItem'),QPointF(0,0)).y();cy=a.property('contentY')
                    if pos<cy or pos+o.height()>cy+a.height():a.setProperty('contentY',max(0,min(pos-10,a.property('contentHeight')-a.height())));QGuiApplication.processEvents()
                    break
                a=a.parentItem()
            QTest.mouseClick(win,Qt.LeftButton,Qt.NoModifier,o.mapToScene(QPointF(o.width()/2,o.height()/2)).toPoint())
        def cases():
            yield from wait(lambda:not lib.scanning and lib.scanState=='ready','initial real library scan')
            require(sum(r['folder']==str(group) for r in lib.unresolvedVideos)==n,f'actual startup scanner identifies all {n} {family} files')
            require({x['title'] for x in lib._items['movies']}=={'1917'},'stale individual movie cards replaced, real film remains')
            win.setProperty('selftestCmd','settings');yield from wait(lambda:win.property('settingsOpen') and item('shortcutSettingsPanel') is not None,'settings')
            win.setProperty('selftestCmd','tab:library');yield from wait(lambda:item('libraryRenameSettingsAction') is not None,'rename settings action');click(item('libraryRenameSettingsAction'))
            yield from wait(lambda:dlg() is not None and dlg().property('opened'),'dialog');yield 150
            evaluate(dlg(),'browseFolder('+json.dumps(str(mixed))+')');yield 150
            require(not (val(dlg(),'manualGroup') or {}).get('bulk') and not any(r['folder']==str(mixed) for r in val(dlg(),'displayedGroups')),'manual mixed folder cannot be grouped; individual choices preserved')
            require(any(r['fileName']=='1917.mkv' for r in val(dlg(),'displayedFiles')),'unrelated movie still individually selectable')
            evaluate(dlg(),'browseFolder('+json.dumps(str(group))+')');yield 150
            groups=val(dlg(),'displayedGroups');ix=next(i for i,r in enumerate(groups) if r['folder']==str(group))
            require(groups[ix]['count']==n and groups[ix]['season']==season_hint,f'manual Choose Folder shows exactly one coherent {n}-video {family} group')
            yield from wait(lambda:item(f'libraryRenameCandidate-{ix}') is not None,'group card');click(item(f'libraryRenameCandidate-{ix}'));yield 120
            require(dlg().property('stage')=='identify' and len(val(dlg(),'selectedRows'))==n,'group card selects every existing episode in one action')
            item('libraryRenameCatalogQuery').setProperty('text',title);click(item('libraryRenameCatalogSearch'));yield from wait(lambda:catalog.property('state')=='ready' and bool(val(dlg(),'resultRows')),'mocked catalog result');yield 100
            click(item('libraryRenameCatalogResult-0'));yield from wait(lambda:item('libraryRenameFileSeason') is not None,'mapping season')
            require(str(item('libraryRenameFileSeason').property('text'))==season_hint and item('libraryRenameFileEpisode') is None,'appropriate explicit season prompt or exact season prefill; no individual numbering field')
            if not season_hint:item('libraryRenameFileSeason').setProperty('text',str(season))
            click(item('libraryRenameAddFile'));yield 150
            require(len(val(dlg(),'drafts'))==n,f'one selected Simkl identity adds {n} exact episode mappings')
            click(item('libraryRenamePreview'));yield from wait(lambda:item('libraryRenameApply') is not None and item('libraryRenameApply').isEnabled(),'preview')
            preview=val(dlg(),'preview');mapping={row['oldName']:row['newName'] for row in preview['rows']}
            expected={old:f'{title} ({year}) S{season:02d}E{i:02d}.mkv' for i,old in enumerate(names,1)}
            expected.update({sidecars[0]:f'{title} ({year}) S{season:02d}E01.ar.srt',sidecars[1]:f'{title} ({year}) S{season:02d}E{n:02d}.en.ass'})
            require(preview['videos']==n and preview['sidecars']==2 and mapping==expected and snapshots()==original,f'exact QML preview covers {n} files and two companions with no disk writes')
            click(item('libraryRenameApply'));yield from wait(lambda:dlg().property('stage')=='result' and not lib.scanning,'confirmed result')
            require((val(dlg(),'outcome') or {}).get('ok') and all((group/new).read_bytes()==original[group/old] for old,new in expected.items()),'actual QML confirm completes precise temporary rename')
            require(all(p.read_bytes()==data for p,data in original.items() if p.parent==mixed or p.name=='notes.txt'),'mixed folder and unrelated notes unchanged')
            click(item('libraryRenameUndo'));yield 100;require(snapshots()!=original,'Undo separate confirmation required');click(item('libraryRenameUndo'));yield from wait(lambda:snapshots()==original and not lib.scanning,'confirmed undo')
            require(snapshots()==original,'QML Undo restores all original filenames and bytes')
            require(queries==[title] and not unexpected and not writes,'only chosen exact mock catalog query; no real network/account mutations')
        g=cases()
        def step():
            try:QTimer.singleShot(next(g),step)
            except StopIteration:QGuiApplication.instance().quit()
            except Exception:errors.append(traceback.format_exc());print(errors[-1],flush=True);QGuiApplication.instance().quit()
        QTimer.singleShot(250,step)
    with patch.object(main,'_selftest',selftest),patch.object(main,'Host',OffscreenHost),patch.object(main.player.mpv,'MPV',NullOutputs),patch.object(library.Library,'_startThumbs',lambda self:None),patch.object(library.Library,'wantStills',lambda *a:None),patch.object(console,'_real_urlopen',urlopen),patch.object(urllib.request,'urlopen',urlopen),patch.object(netcache._Manager,'createRequest',qreq):rc=main.main()
    print(len(checks),f'actual entrypoint {family} group UI checks passed',flush=True)
    return bool(rc or errors or unexpected or writes or not checks)
if __name__=='__main__':
    import argparse,subprocess
    args=argparse.ArgumentParser(description=__doc__)
    args.add_argument('--family',choices=FAMILIES,default='versioned')
    args.add_argument('--all-patterns',action='store_true')
    arg=args.parse_args()
    if arg.all_patterns:
        for family in FAMILIES:
            code=subprocess.call([sys.executable,'-B',str(Path(__file__).resolve()),'--family',family])
            if code:sys.exit(code)
        print(f'{len(FAMILIES)} current catalog group UI families passed',flush=True)
    else:
        with tempfile.TemporaryDirectory(prefix='GoodMPV-group-UI-',ignore_cleanup_errors=True) as tmp:
            sys.exit(int(run(Path(tmp),arg.family)))