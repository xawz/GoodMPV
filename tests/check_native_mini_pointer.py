"""Native mini hit-test and Windows message delivery on a never-switched desktop.
No real mouse input, user profile, network, foreground or playback is touched.
"""
from __future__ import annotations
import argparse, ctypes as C, json, os, subprocess, sys, tempfile, time, traceback, uuid
from ctypes import wintypes as W
from pathlib import Path
from check_layout_perf import winapis, STARTUP, PROCINFO, make_video
HERE=Path(__file__).resolve()


def worker(a):
    p=Path(a.profile);source=Path(a.source);log=open(p/'pointer.log','w',encoding='utf8',buffering=1);sys.stdout=sys.stderr=log
    os.environ.update(GOODMPV_HOME=str(p),GOODMPV_SELFTEST=str(p),GOODMPV_NOFOCUS='1',GOODMPV_ONEWINDOW='1' if a.one_window else '0')
    os.environ.pop('QT_QPA_PLATFORM',None);os.environ.pop('GOODMPV_QUICKAPI',None)
    sys.path.insert(0,str(source))
    from goodmpv import paths,console,native_taskbar
    from goodmpv.version import VERSION
    paths.LIB=str(Path(a.lib_dir).resolve())
    import urllib.request
    network=[]
    def no_network(*x,**y):network.append(True);raise AssertionError('network forbidden')
    urllib.request.urlopen=console._real_urlopen=no_network
    native_taskbar.set_process_identity=lambda:None
    (p/'settings.json').write_text(json.dumps(dict(firstRun=False,seenVersion=VERSION,libPath='',autoScan=False,autoUpdate=False,posters=False,ssAuto=False,ssSync='Off',ssSave=False,subLang='Off',vol=0,remVol=False,hideDelay='Never',startFull=False,onTop='Never',winSize='Remember last size',winW=1000,winH=620,oneWindow=a.one_window,libraryMotion='off')),encoding='utf8')
    sys.argv=['main.py',str(p/'Fixture S01E01.mkv')]
    import main
    from PySide6.QtCore import Qt,QPointF,QTimer
    from PySide6.QtQuick import QQuickItem
    U=C.windll.user32
    U.WindowFromPoint.argtypes=[W.POINT];U.WindowFromPoint.restype=W.HWND
    U.GetWindowThreadProcessId.argtypes=[W.HWND,C.POINTER(W.DWORD)]
    U.GetWindowLongPtrW.argtypes=[W.HWND,C.c_int];U.GetWindowLongPtrW.restype=C.c_ssize_t
    U.GetClassNameW.argtypes=[W.HWND,W.LPWSTR,C.c_int]
    U.GetClientRect.argtypes=[W.HWND,C.POINTER(W.RECT)]
    U.ClientToScreen.argtypes=[W.HWND,C.POINTER(W.POINT)]
    U.ScreenToClient.argtypes=[W.HWND,C.POINTER(W.POINT)]
    U.SendMessageW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM];U.SendMessageW.restype=C.c_ssize_t
    U.PostMessageW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM]
    U.GetCapture.restype=W.HWND
    U.IsChild.argtypes=[W.HWND,W.HWND]
    failures=[];checks=[]
    def require(ok,label):
        assert ok,label
        checks.append(label);print('PASS:',label,flush=True)
    def cls(hwnd):
        n=C.create_unicode_buffer(80);U.GetClassNameW(hwnd,n,80);return n.value
    def own(hwnd):
        pid=W.DWORD();return bool(hwnd and U.GetWindowThreadProcessId(hwnd,C.byref(pid)) and pid.value==os.getpid())
    def lp(x,y):return ((int(y)&0xffff)<<16)|(int(x)&0xffff)
    def post(hwnd,msg,flags,screen):
        assert own(hwnd),'only the isolated test window may receive synthetic messages'
        q=W.POINT(*screen);assert U.ScreenToClient(hwnd,C.byref(q))
        assert U.PostMessageW(hwnd,msg,flags,lp(q.x,q.y))

    def selftest(engine,_):
        root=engine.rootObjects()[0];h=main.player.HOST;video=root.findChild(main.MpvItem)
        top_moves=[]
        # Never enter an OS drag even on the private desktop. Record if the
        # real native delivery incorrectly tries to steal a mini gesture.
        h.startMove=lambda:top_moves.append(True)
        h._fullscreenTaskbars=lambda:()
        def wait(pred,label,n=100):
            for _ in range(n):
                if pred():return
                yield 50
            raise AssertionError('timeout '+label)
        def find(name):
            todo=[root.contentItem()]
            while todo:
                item=todo.pop()
                if item.objectName()==name:return item
                todo.extend(item.childItems())
            raise AssertionError('missing '+name)
        def pos(item,fx=.5,fy=.5):
            local=item.mapToScene(QPointF(item.width()*fx,item.height()*fy))
            pt=W.POINT(0,0);assert U.ClientToScreen(h._ovHwnd,C.byref(pt));dpr=root.devicePixelRatio()
            return pt.x+round(local.x()*dpr),pt.y+round(local.y()*dpr)
        def rect():
            r=root.property('stageRect');return (r.x(),r.y(),r.width(),r.height())
        def point_hit(point):
            hwnd=U.WindowFromPoint(W.POINT(*point))
            # Ask Win32's actual hit window for its own nonclient result.
            hit=U.SendMessageW(hwnd,0x84,0,lp(*point)) if own(hwnd) else None
            return (hwnd,hit)
        def overlay_hit(hwnd):
            return bool(hwnd and (hwnd==h._ovHwnd or U.IsChild(h._ovHwnd,hwnd)))
        def route(name,dx,dy,fx=.5,fy=.5):
            pt=pos(find(name),fx,fy);hit,code=point_hit(pt)
            print('ROUTE',name,'actual',hex(hit or 0),cls(hit) if hit else '',code,'overlay',hex(h._ovHwnd),flush=True)
            if not overlay_hit(hit) or code not in (1,None):return False
            post(hit,0x0200,0,pt);yield 60;post(hit,0x0201,1,pt);yield 50
            if hasattr(h,"_videoRegionAtQtPoint"):
                require(h._drag.start is None,"native mini press does not arm top-level drag even without a grabber")
            for i in range(1,7):
                dest=(pt[0]+round(dx*i/6),pt[1]+round(dy*i/6))
                cap=U.GetCapture();receiver=cap if own(cap) else hit
                post(receiver,0x0200,1,dest);yield 35
            cap=U.GetCapture();receiver=cap if own(cap) else hit
            post(receiver,0x0202,0,(pt[0]+dx,pt[1]+dy));yield 150
            return True
        def cases():
            yield from wait(lambda:video.property('duration')>0 and not video.property('idle') and root.property('nativeMiniAvailable'),'real mpv load')
            root.setProperty('selftestCmd','mini')
            yield from wait(lambda:root.property('miniMode') and not root.property('stageAnimating'),'settled mini')
            yield 350
            target=h._videoTarget;instance=video.mpv;before=rect();print('NATIVE WINDOWS host',hex(h._myHwnd),'overlay',hex(h._ovHwnd),'ex',hex(U.GetWindowLongPtrW(h._ovHwnd,-20)&0xffffffff),'video',hex(target.handle),'rect',before,flush=True)
            names=['miniDragRegion']+['miniResize-'+x for x in ('N','S','E','W','NE','NW','SE','SW')]
            hit_results={}
            for name in names:
                item=find(name);pt=pos(item,.24,.48) if name=='miniDragRegion' else pos(item)
                hwnd,code=point_hit(pt);hit_results[name]=(bool(overlay_hit(hwnd)),cls(hwnd) if hwnd else '',code)
                print('HIT',name,pt,hex(hwnd or 0),hit_results[name],flush=True)
            if a.baseline:
                print('BASELINE actual transparent-hit misses',sum(not v[0] for v in hit_results.values()),flush=True)
                return
            require(all(v[0] and v[2]==1 for v in hit_results.values()),'all physical grip/drag points resolve actual Qt client HWND')
            if hasattr(h,"_videoRegionAtQtPoint"):
                client=W.POINT(0,0);assert U.ClientToScreen(h._myHwnd,C.byref(client))
                for name in names:
                    item=find(name);fx,fy=(.24,.48) if name=="miniDragRegion" else (.5,.5)
                    pt=pos(item,fx,fy)
                    local=item.mapToScene(QPointF(item.width()*fx,item.height()*fy))
                    q=root.mapToGlobal(local.toPoint())
                    require(h._videoRegionAtQtPoint(q) and h._videoRegionAtPhysicalPoint(*pt,client),
                            "mini cursor/press ownership matches physical and logical "+name)
                require(not h._videoRegionAtQtPoint(root.mapToGlobal(QPointF(10,60).toPoint()))
                        and not h._videoRegionAtPhysicalPoint(client.x+10,client.y+60,client),
                        "ordinary library outside mini retains host cursor/drag behavior")
            # At bottom-right, first move into open middle before enlarging.
            old=rect();ok=yield from route('miniDragRegion',-140,-90,.24,.48);new=rect()
            require(ok and new[0]<old[0]-60 and new[1]<old[1]-30 and abs(new[2]-old[2])<1,'native Win32 drag changes mini position, not top-level window')
            old=rect();ok=yield from route('miniResize-SE',72,40);new=rect()
            require(ok and new[2]>old[2]+20 and abs(new[2]/new[3]-16/9)<.02,'native Win32 SE resize changes width and preserves aspect')
            old=rect();ok=yield from route('miniResize-W',-45,0);new=rect()
            require(ok and new[2]>old[2]+20 and abs(new[2]/new[3]-16/9)<.02,'native Win32 W edge resize')
            require(not top_moves and h._videoTarget.handle==target.handle and video.mpv is instance and not network,'no native host move, one decoder and target, no network')
        seq=cases()
        def step():
            try:QTimer.singleShot(max(0,next(seq)),step)
            except StopIteration:h.close()
            except Exception:
                e=traceback.format_exc();failures.append(e);print(e,flush=True);h.close()
        QTimer.singleShot(900,step)
    main._selftest=selftest
    code=main.main()
    print('RESULT',len(checks),'oneWindow',a.one_window,'baseline',a.baseline,flush=True)
    return int(bool(code or failures or (not a.baseline and not checks)))


def supervise(a):
    with tempfile.TemporaryDirectory(prefix='goodmpv-mini-native-pointer-',ignore_cleanup_errors=True) as folder:
        p=Path(folder)
        # The supervisor creates only a synthetic silent fixture. The
        # worker uses a separate Win32 desktop that is NEVER switched to.
        os.environ['QT_QPA_PLATFORM']='offscreen'
        from PySide6.QtGui import QGuiApplication
        app=QGuiApplication([]);make_video(p/'Fixture S01E01.mkv')
        k,u,_=winapis();desk=handle=None
        try:
            name='GoodMPVPointer-'+uuid.uuid4().hex;desk=u.CreateDesktopW(name,None,None,0,0x000F01FF,None)
            if not desk:raise C.WinError(C.get_last_error())
            args=[sys.executable,'-B',str(HERE),'--worker','--source',a.source,'--lib-dir',a.lib_dir,'--profile',folder]
            if a.one_window:args.append('--one-window')
            if a.baseline:args.append('--baseline')
            si=STARTUP();si.cb=C.sizeof(si);si.lpDesktop=name;pi=PROCINFO();cmd=C.create_unicode_buffer(subprocess.list2cmdline(args))
            if not k.CreateProcessW(sys.executable,cmd,None,None,False,0x08000400,None,a.source,C.byref(si),C.byref(pi)):raise C.WinError(C.get_last_error())
            handle=pi.hProcess;k.CloseHandle(pi.hThread);seen=0;deadline=time.monotonic()+50
            while k.WaitForSingleObject(handle,250)==258:
                if time.monotonic()>deadline:raise TimeoutError('isolated pointer worker')
                f=p/'pointer.log'
                if f.exists():
                    data=f.read_text(encoding='utf8',errors='replace');print(data[seen:],end='',flush=True);seen=len(data)
            code=W.DWORD();k.GetExitCodeProcess(handle,C.byref(code))
            f=p/'pointer.log'
            if f.exists():print(f.read_text(encoding='utf8',errors='replace')[seen:],end='',flush=True)
            return int(bool(code.value))
        finally:
            if handle:
                if k.WaitForSingleObject(handle,0)==258:k.TerminateProcess(handle,1);k.WaitForSingleObject(handle,5000)
                k.CloseHandle(handle)
            if desk:u.CloseDesktop(desk)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--source',required=True);ap.add_argument('--lib-dir',required=True)
    ap.add_argument('--one-window',action='store_true');ap.add_argument('--baseline',action='store_true');ap.add_argument('--worker',action='store_true');ap.add_argument('--profile')
    a=ap.parse_args();sys.exit(worker(a) if a.worker else supervise(a))
