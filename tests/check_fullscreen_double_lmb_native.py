"""Fullscreen double-LMB native route regression. Never switches the test desktop.

Uses real GoodMPV + libmpv, a generated silent video, a temporary profile, and
WM_LBUTTONDOWN/UP/DBLCLK to owned test HWNDs. No real user's pointer, profile,
network, taskbar, media, or player instance is used.
"""
from __future__ import annotations
import argparse, ctypes as C, json, os, subprocess, sys, tempfile, time, traceback, uuid
from ctypes import wintypes as W
from pathlib import Path
from check_layout_perf import winapis, STARTUP, PROCINFO, make_video

HERE=Path(__file__).resolve()


def worker(a):
    p=Path(a.profile);source=Path(a.source)
    log=open(p/'gesture.log','w',encoding='utf8',buffering=1)
    sys.stdout=sys.stderr=log
    import faulthandler
    faulthandler.dump_traceback_later(25,repeat=True,file=log)
    try:return run_worker(a,p,source)
    finally:faulthandler.cancel_dump_traceback_later()


def run_worker(a,p,source):
    os.environ.update(GOODMPV_HOME=str(p),GOODMPV_SELFTEST=str(p),GOODMPV_NOFOCUS='1',
                      GOODMPV_ONEWINDOW='1' if a.one_window else '0')
    os.environ.pop('QT_QPA_PLATFORM',None);os.environ.pop('GOODMPV_QUICKAPI',None)
    sys.path.insert(0,str(source))
    from goodmpv import paths,console,native_taskbar
    from goodmpv.version import VERSION
    paths.LIB=str(Path(a.lib_dir).resolve())
    import urllib.request
    calls=[]
    def no_network(*args,**kw):calls.append(True);raise AssertionError('network forbidden')
    urllib.request.urlopen=console._real_urlopen=no_network
    native_taskbar.set_process_identity=lambda:None
    (p/'settings.json').write_text(json.dumps(dict(firstRun=False,seenVersion=VERSION,libPath='',
      autoScan=False,autoUpdate=False,posters=False,ssAuto=False,ssSync='Off',ssSave=False,
      subLang='Off',vol=0,remVol=False,hideDelay='Never',startFull=False,onTop='Never',
      winSize='Remember last size',winW=1000,winH=620,oneWindow=a.one_window,libraryMotion='full',
      kPlay=['Space','MouseMiddle'],kMute=['MouseLeft'],leftClickKeys=True,kFull=['F11'])),encoding='utf8')
    sys.argv=['main.py',str(p/'Fixture S01E01.mkv')]
    import main
    from PySide6.QtCore import Qt,QPointF,QTimer,QObject,QEvent
    from PySide6.QtGui import QGuiApplication
    u=C.windll.user32
    u.GetWindowThreadProcessId.argtypes=[W.HWND,C.POINTER(W.DWORD)]
    u.ClientToScreen.argtypes=[W.HWND,C.POINTER(W.POINT)]
    u.ScreenToClient.argtypes=[W.HWND,C.POINTER(W.POINT)]
    u.PostMessageW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM];u.PostMessageW.restype=W.BOOL
    u.SendMessageW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM];u.SendMessageW.restype=C.c_ssize_t
    passed=[];failures=[]
    def require(ok,label):
        assert ok,label
        passed.append(label);print('PASS:',label,flush=True)
    def owned(hwnd):
        pid=W.DWORD();return bool(hwnd and u.GetWindowThreadProcessId(hwnd,C.byref(pid)) and pid.value==os.getpid())
    def pack(x,y):return ((int(y)&0xffff)<<16)|(int(x)&0xffff)

    def selftest(engine,_):
        root=engine.rootObjects()[0];host=main.player.HOST;video=root.findChild(main.MpvItem)
        host._fullscreenTaskbars=lambda:()
        host.startMove=lambda:None
        surface=next(item for item in walk(root.contentItem()) if item.objectName()=="playbackVideoClickSurface")
        click_wait=QGuiApplication.styleHints().mouseDoubleClickInterval()+180
        tokens=[];states=[];mouse_events=[]
        class TraceMouse(QObject):
            def eventFilter(self,obj,event):
                if event.type() in (QEvent.MouseButtonPress,QEvent.MouseButtonRelease,QEvent.MouseButtonDblClick):
                    mouse_events.append((event.type().name,int(event.timestamp()),str(event.button())))
                return False
        trace=TraceMouse(root);root.installEventFilter(trace)
        def stage_token():
            t=root.property("stagePrepareToken")
            if t and (not tokens or tokens[-1]!=t):tokens.append(t)
        def state():states.append(bool(root.property('fullscreen')))
        root.stagePrepareTokenChanged.connect(stage_token)
        root.fullscreenChanged.connect(state)
        def ready():
            return (not any(root.property(k) for k in ('stagePreparing','stageBridgeActive','stageAnimating','stageOpening'))
                    and not getattr(host,'windowTransitionBusy',False))
        def wait(pred,label,n=140):
            for _ in range(n):
                if pred():return
                yield 50
            raise AssertionError(f'timeout {label}: fs={host._fs()} mini={root.property("miniMode")} blocked={surface.property("presentationInputBlocked")} stage={tokens}')
        def post(hwnd,msg,buttons,pt):
            assert owned(hwnd),'refuse sending to any window other than test process'
            pt=W.POINT(*pt);assert u.ScreenToClient(hwnd,C.byref(pt))
            assert u.PostMessageW(hwnd,msg,buttons,pack(pt.x,pt.y))
        def point(item=None):
            hwnd=host._ovHwnd;assert owned(hwnd)
            if item is None:local=QPointF(root.width()*.48,root.height()*.48)
            else:local=item.mapToScene(QPointF(item.width()*.5,item.height()*.5))
            origin=W.POINT(0,0);assert u.ClientToScreen(hwnd,C.byref(origin))
            dpr=root.devicePixelRatio()
            return hwnd,(origin.x+round(local.x()*dpr),origin.y+round(local.y()*dpr))
        def press_pair(count=1):
            # Windows' actual delivered pair includes the first down/up and a
            # WM_LBUTTONDBLCLK in place of the second down. No QML signal call.
            hwnd,pt=point();assert u.SendMessageW(hwnd,0x84,0,pack(*pt))==1
            first=len(mouse_events)
            # Send a realistic down/release/double-down/release cadence.
            # If the native surface is recreated mid-spam, use only the
            # currently owned overlay (never a stale or foreign HWND).
            for i in range(count):
                if i>0 and not surface.property("presentationInputBlocked"):
                    # The previous action already settled; do not simulate
                    # an unrelated deliberate gesture on a different page.
                    break
                hwnd,pt=point()
                for msg,btn,delay in ((0x0201,1,22),(0x0202,0,48),(0x0203,1,23),(0x0202,0,18)):
                    if not owned(hwnd):break
                    post(hwnd,msg,btn,pt);yield delay
            print("Native mouse delivery",mouse_events[first:],flush=True)
        def single(item=None):
            hwnd,pt=point(item)
            for msg,btn in ((0x0201,1),(0x0202,0)):post(hwnd,msg,btn,pt)
        def poke():root.setProperty('selftestCmd','poke')
        def cases():
            yield from wait(lambda: video.property('loadedPath') and not video.property('idle') and root.property('nativeMiniAvailable') and ready(),'real mpv source')
            yield 250;poke()
            initial_path=video.property('loadedPath');mpv=video.mpv;initial_paused=video.property('paused')
            muted=video.property('muted')
            single();yield click_wait
            require(muted!=video.property('muted') and initial_paused==video.property('paused') and not host._fs(),'native configurable single LMB uses Mute, not implicit Pause')
            single();yield click_wait
            require(muted==video.property('muted'),'two separate physical-like native singles remain distinct')
            root.setProperty('selftestCmd','audio');yield 120
            require(root.property('openMenu')=='audio','Audio menu present before dismiss gesture')
            yield from press_pair();yield click_wait
            print("MENU DISMISS STATE",root.property('openMenu'),host._fs(),muted,video.property('muted'),surface.property('closing'),surface.property('closedAt'),flush=True)
            require(root.property('openMenu')=='' and not host._fs() and muted==video.property('muted'),'menu-dismiss double gesture never invokes video navigation or mute')
            yield from press_pair(3)
            yield from wait(lambda:host._fs() and ready(),'fullscreen after windowed double')
            yield click_wait
            require(host._fs() and not root.property('miniMode') and muted==video.property('muted') and initial_paused==video.property('paused'),'windowed native double enters fullscreen, repeated pair cannot queue extra transition or configured mute')
            root.setProperty('selftestCmd','poke')
            start_token=len(tokens);before_state=len(states)
            yield from press_pair(5)
            yield from wait(lambda:root.property('miniMode') and not host._fs() and ready(),'direct native double fullscreen to mini')
            yield click_wait
            require(not host._fs() and root.property('miniMode') and root.property('hubShown'),'fullscreen native double returns to Library with mini directly')
            require(len(tokens)-start_token<=1 and all(v is False for v in states[before_state:]),'spammed native pairs do not restart source preparation or re-enter fullscreen')
            require(video.property('loadedPath')==initial_path and video.mpv is mpv and video.property('muted')==muted and video.property('paused')==initial_paused,'same loaded media and decoder; neither click executes mapped single action')
            require(not surface.property('pendingClickAction'),'no delayed single click left queued')
            root.setProperty('selftestCmd','expand-mini')
            yield 100
            yield from wait(lambda:not root.property('miniMode') and ready(),'expand back to full playback')
            require(not host._fs(),'expand after direct mini stays ordinary windowed playback')
            poke();yield 150
            def native_f11():
                hwnd=host._ovHwnd;assert owned(hwnd)
                vk=0x7A;scan=u.MapVirtualKeyW(vk,0)&0xff
                print('native F11 begin',host._fs(),ready(),flush=True)
                assert u.PostMessageW(hwnd,0x100,vk,1|(scan<<16))
                assert u.PostMessageW(hwnd,0x101,vk,1|(scan<<16)|(3<<30))
            native_f11()
            yield from wait(lambda:host._fs() and ready(),'explicit fullscreen keyboard')
            native_f11()
            yield from wait(lambda:not host._fs() and ready(),'explicit fullscreen keyboard leaves')
            require(not root.property('miniMode'),'F11 retains ordinary fullscreen toggle, not Mini')
            require(not calls,'zero external network requests')
        seq=cases()
        def step():
            try:QTimer.singleShot(max(0,next(seq)),step)
            except StopIteration:host.close()
            except Exception:
                err=traceback.format_exc();failures.append(err);print(err,flush=True);host.close()
        QTimer.singleShot(800,step)
    main._selftest=selftest
    code=main.main()
    print('RESULT',len(passed),'oneWindow',a.one_window,flush=True)
    return int(bool(code or failures or not passed))


def walk(item):
    yield item
    for child in item.childItems():yield from walk(child)


def supervise(a):
    with tempfile.TemporaryDirectory(prefix='goodmpv-fs-double-native-',ignore_cleanup_errors=True) as folder:
        p=Path(folder);os.environ['QT_QPA_PLATFORM']='offscreen'
        from PySide6.QtGui import QGuiApplication
        app=QGuiApplication([]);make_video(p/'Fixture S01E01.mkv')
        k,u,_=winapis();desk=handle=None
        try:
            # Never call SwitchDesktop or SendInput.
            name='GoodMPVGesture-'+uuid.uuid4().hex;desk=u.CreateDesktopW(name,None,None,0,0x000F01FF,None)
            if not desk:raise C.WinError(C.get_last_error())
            cmd_args=[sys.executable,'-B',str(HERE),'--worker','--source',a.source,'--lib-dir',a.lib_dir,'--profile',folder]
            if a.one_window:cmd_args.append('--one-window')
            si=STARTUP();si.cb=C.sizeof(si);si.lpDesktop=name;pi=PROCINFO()
            cmd=C.create_unicode_buffer(subprocess.list2cmdline(cmd_args))
            if not k.CreateProcessW(sys.executable,cmd,None,None,False,0x08000400,None,a.source,C.byref(si),C.byref(pi)):raise C.WinError(C.get_last_error())
            handle=pi.hProcess;k.CloseHandle(pi.hThread);seen=0;deadline=time.monotonic()+65
            while k.WaitForSingleObject(handle,250)==258:
                if time.monotonic()>deadline:raise TimeoutError('isolated gesture worker')
                f=p/'gesture.log'
                if f.exists():
                    data=f.read_text(encoding='utf8',errors='replace');print(data[seen:],end='',flush=True);seen=len(data)
            code=W.DWORD();k.GetExitCodeProcess(handle,C.byref(code))
            f=p/'gesture.log'
            if f.exists():print(f.read_text(encoding='utf8',errors='replace')[seen:],end='',flush=True)
            return int(bool(code.value))
        finally:
            if handle:
                if k.WaitForSingleObject(handle,0)==258:k.TerminateProcess(handle,1);k.WaitForSingleObject(handle,5000)
                k.CloseHandle(handle)
            if desk:u.CloseDesktop(desk)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--source',required=True);ap.add_argument('--lib-dir',required=True)
    ap.add_argument('--one-window',action='store_true');ap.add_argument('--worker',action='store_true');ap.add_argument('--profile')
    a=ap.parse_args();sys.exit(worker(a) if a.worker else supervise(a))
