# -*- coding: utf-8 -*-
"""Actual native mini hit/routing QA on an unswitched Win32 desktop.

Only generated media and temporary profile. WindowFromPoint and WM_NCHITTEST
query real own HWNDs; posted WM_* input targets exactly the resolved same-PID
HWND. No SetCursorPos, SendInput, SwitchDesktop or external app input.
"""
from __future__ import annotations
import argparse, ctypes as C, json, math, os, subprocess, sys, tempfile, time, traceback, uuid
from pathlib import Path
from ctypes import wintypes as W
from check_layout_native_ui import setup
from check_layout_perf import winapis,STARTUP,PROCINFO

HERE=Path(__file__).resolve()

def worker(a):
    p=Path(a.profile);source=Path(a.source);f=json.loads((p/'fixture-demo.json').read_text(encoding='utf8'))
    log=open(p/'hit.log','w',encoding='utf8',buffering=1);sys.stdout=sys.stderr=log
    os.environ.update(GOODMPV_HOME=str(p),GOODMPV_SELFTEST=str(p),GOODMPV_NOFOCUS='1',QT_QPA_PLATFORM='windows',
                      GOODMPV_ONEWINDOW='1' if a.one_window else '0',GOODMPV_NOSHOT='1',
                      QT_QUICK_CONTROLS_STYLE='Basic',QT_QPA_FONTDIR=str(Path(os.environ['WINDIR'])/'Fonts'))
    os.environ.pop('GOODMPV_TESTSCREEN',None);os.environ.pop('GOODMPV_QUICKAPI',None)
    sys.path.insert(0,str(source));os.chdir(source)
    import urllib.request
    from PySide6.QtCore import QObject,Qt,QEvent,QPointF,QTimer,QUrl
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlExpression,qmlContext
    from PySide6.QtNetwork import QNetworkRequest
    from goodmpv import paths,console,netcache
    paths.LIB=str(Path(a.lib_dir).resolve())
    requests=[];labels=[];failures=[]
    def deny(*args,**kw):requests.append('urllib');raise AssertionError('external request denied')
    urllib.request.urlopen=console._real_urlopen=deny
    orig=netcache._Manager.createRequest
    def qreq(obj,op,req,data=None):
        if req.url().scheme() in ('http','https'):
            requests.append('Qt');req=QNetworkRequest(req);req.setUrl(QUrl.fromLocalFile(str(p/'blocked')))
        return orig(obj,op,req,data)
    netcache._Manager.createRequest=qreq
    sys.argv=['main.py']
    import main
    from check_ar_status_integration import walk
    U=C.WinDLL('user32',use_last_error=True)
    U.WindowFromPoint.argtypes=[W.POINT];U.WindowFromPoint.restype=W.HWND
    U.RealChildWindowFromPoint.argtypes=[W.HWND,W.POINT];U.RealChildWindowFromPoint.restype=W.HWND
    U.ChildWindowFromPointEx.argtypes=[W.HWND,W.POINT,W.UINT];U.ChildWindowFromPointEx.restype=W.HWND
    U.GetWindowThreadProcessId.argtypes=[W.HWND,C.POINTER(W.DWORD)];U.GetWindowThreadProcessId.restype=W.DWORD
    U.GetClassNameW.argtypes=[W.HWND,W.LPWSTR,C.c_int];U.GetClassNameW.restype=C.c_int
    U.GetParent.argtypes=[W.HWND];U.GetParent.restype=W.HWND
    U.GetWindowLongPtrW.argtypes=[W.HWND,C.c_int];U.GetWindowLongPtrW.restype=C.c_ssize_t
    U.ClientToScreen.argtypes=[W.HWND,C.POINTER(W.POINT)];U.ClientToScreen.restype=W.BOOL
    U.ScreenToClient.argtypes=[W.HWND,C.POINTER(W.POINT)];U.ScreenToClient.restype=W.BOOL
    U.PostMessageW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM];U.PostMessageW.restype=W.BOOL
    U.SendMessageW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM];U.SendMessageW.restype=C.c_ssize_t
    U.GetCapture.restype=W.HWND
    U.IsWindowVisible.argtypes=[W.HWND];U.IsWindowVisible.restype=W.BOOL
    U.GetWindowRect.argtypes=[W.HWND,C.POINTER(W.RECT)];U.GetWindowRect.restype=W.BOOL
    U.GetThreadDesktop.argtypes=[W.DWORD];U.GetThreadDesktop.restype=W.HANDLE
    K=C.WinDLL('kernel32');K.GetCurrentThreadId.restype=W.DWORD
    def win(h):
        if not h:return {"hwnd":"0x0","pid":0}
        pid=W.DWORD();U.GetWindowThreadProcessId(h,C.byref(pid));cls=C.create_unicode_buffer(120);U.GetClassNameW(h,cls,120)
        r=W.RECT();U.GetWindowRect(h,C.byref(r))
        return dict(hwnd=hex(int(h)),pid=int(pid.value),cls=cls.value,
                    rect=[r.left,r.top,r.right,r.bottom],visible=bool(U.IsWindowVisible(h)),
                    exstyle=hex(U.GetWindowLongPtrW(h,-20)&0xffffffff),parent=hex(int(U.GetParent(h) or 0)))
    def pack(x,y):return (int(x)&0xffff)|((int(y)&0xffff)<<16)
    def screen(hwnd,x,y):
        pt=W.POINT(round(x),round(y));assert U.ClientToScreen(hwnd,C.byref(pt));return pt
    def client(hwnd,pt):
        local=W.POINT(pt.x,pt.y);assert U.ScreenToClient(hwnd,C.byref(local));return local
    def own(h):
        pid=W.DWORD()
        return bool(h and U.GetWindowThreadProcessId(h,C.byref(pid)) and pid.value==os.getpid())
    def post(hwnd,msg,buttons,pt):
        assert own(hwnd),'refusing foreign or null native input target'
        c=client(hwnd,pt);assert -32768<=c.x<=32767 and -32768<=c.y<=32767
        assert U.PostMessageW(hwnd,msg,buttons,pack(c.x,c.y)),C.WinError(C.get_last_error())
    def req(ok,label):
        if ok:labels.append(label);print('PASS',label,flush=True)
        else:
            failures.append(label);print('FAIL',label,flush=True)
            if not a.baseline:raise AssertionError(label)
    def selftest(engine,_):
        root=engine.rootObjects()[0];host=main.player.HOST;video=root.findChild(main.MpvItem)
        ctx=engine.rootContext();st=ctx.contextProperty('settings')
        sk=ctx.contextProperty('simkl');si=ctx.contextProperty('showInfo')
        sk._bg=lambda *args,**kw:None;si._bg=lambda *args,**kw:None
        def ev(q,expr):
            x=QQmlExpression(qmlContext(q),q,expr);v=x.evaluate()
            if x.hasError():raise RuntimeError(x.error().toString())
            return v
        def find(name):
            return next((i for i in walk(root.contentItem()) if i.objectName()==name and i.isVisible()),None)
        def stage():
            v=root.property('stageRect');return tuple(float(fn()) for fn in (v.x,v.y,v.width,v.height))
        def wait(pred,label,n=150):
            for _ in range(n):
                if pred():return
                yield 50
            raise TimeoutError(label)
        events=[]
        class MouseProbe(QObject):
            def eventFilter(self,o,e):
                if e.type() in (QEvent.MouseButtonPress,QEvent.MouseButtonRelease,QEvent.MouseMove):
                    events.append((int(e.type()),round(e.position().x()),round(e.position().y()),bool(e.spontaneous())))
                return False
        probe=MouseProbe(root);root.installEventFilter(probe)
        def route_at(pt):
            # User32 chooses the topmost visible hit for this desk, not a
            # manually selected Qt window. Keep diagnostic alternate APIs too.
            hit=U.WindowFromPoint(pt)
            ov=host._ovHwnd
            direct=U.SendMessageW(ov,0x0084,0,pack(pt.x,pt.y))
            hp=client(host._myHwnd,pt)
            real_child=U.RealChildWindowFromPoint(host._myHwnd,hp)
            ex_child=U.ChildWindowFromPointEx(host._myHwnd,hp,1|2|4)
            return int(hit or 0),dict(hit=win(hit),overlay=win(ov),direct_ht=int(direct),
                real_child=win(real_child),ex_child=win(ex_child))
        def shot(name):
            if not a.shots:return
            dest=Path(a.shots);dest.mkdir(parents=True,exist_ok=True)
            im=root.grabWindow();assert not im.isNull() and im.save(str(dest/(name+f'-{int(a.one_window)+1}window.png')))
        def sequence():
            host.resize(1280,800);yield 1400
            req(bool(host.property('videoRegionAvailable')),'actual stable native video target')
            info=json.dumps(f['target'])
            ev(root,'playFrom('+info+',['+info+'])')
            yield from wait(lambda:not video.property('idle') and video.property('position')>.05 and not root.property('stageAnimating'),'real playback')
            target=host._videoTarget;hwnd=target.handle;mpv=id(video.mpv)
            root.setProperty('wantedMiniWidth',400.);root.setProperty('wantedMiniX',.5);root.setProperty('wantedMiniY',.5)
            root.setProperty('selftestCmd','mini')
            yield from wait(lambda:root.property('miniMode') and not root.property('stageAnimating'),'mini ready')
            yield 250
            initial=stage();print('START',initial,'host',win(host._myHwnd),'overlay',win(host._ovHwnd),'target',win(hwnd),flush=True)
            req(own(host._ovHwnd) and own(hwnd),'native overlay and mpv target both own fixture')
            shot('mini-idle')
            raw=root.grabWindow();ratio=raw.width()/root.width()
            def alpha_at(g):
                x,y=round(g.x()*ratio),round(g.y()*ratio)
                x=max(0,min(raw.width()-1,x));y=max(0,min(raw.height()-1,y))
                c=raw.pixelColor(x,y);return (c.red(),c.green(),c.blue(),c.alpha())
            alpha_samples={}
            for shape in ('miniResize-N','miniResize-S','miniResize-E','miniResize-W','miniResize-NE','miniResize-NW','miniResize-SE','miniResize-SW','miniDragRegion'):
                item=find(shape)
                if item is not None:
                    alpha_samples[shape]=alpha_at(item.mapToScene(QPointF(item.width()/2,item.height()/2)))
            print('RENDER_ALPHA',raw.hasAlphaChannel(),raw.width(),raw.height(),json.dumps(alpha_samples),flush=True)
            if not a.baseline:
                req(raw.hasAlphaChannel() and len(alpha_samples)==9 and all(v[3]>0 for v in alpha_samples.values()),
                    'rendered alpha hit surface exists at every grip and video drag centre')
            if a.visual_only:
                def effective(item):
                    result=1.
                    while item is not None:
                        result*=float(item.opacity())
                        if not item.isVisible():return 0.
                        item=item.parentItem()
                    return result
                def composed(name):
                    if not a.shots:return
                    im=host._picture()
                    assert not im.isNull()
                    r=stage();ratio=im.width()/root.width()
                    crop=im.copy(round(r[0]*ratio),round(r[1]*ratio),round(r[2]*ratio),round(r[3]*ratio))
                    dest=Path(a.shots);dest.mkdir(parents=True,exist_ok=True)
                    assert crop.save(str(dest/('visual-'+name+'.png')))
                mini=find('miniPlayer');play=find('miniPlayPause')
                chrome=('miniExpand','miniClose','miniTimeline')
                def chrome_values():return [effective(find(n)) if find(n) else 0 for n in chrome]
                def native_move(x,y):
                    wh=host._ovHwnd;scale=host.devicePixelRatio();p=screen(wh,x*scale,y*scale)
                    hit=U.WindowFromPoint(p)
                    assert own(hit)
                    post(hit,0x0200,0,p)
                def hover_inside():
                    r=stage();native_move(r[0]+r[2]*.22,r[1]+r[3]*.45)
                req(not mini.property('chrome') and effective(play)<.05 and max(chrome_values())<.05,'playing idle chrome hidden')
                composed('idle')
                hover_inside();yield 220
                req(mini.property('chrome') and effective(play)>.85 and min(chrome_values())>.85,'real native hover reveals only compact mini controls')
                composed('hover')
                wh=host._ovHwnd;scale=host.devicePixelRatio()
                pt=play.mapToScene(QPointF(play.width()/2,play.height()/2));pt=screen(wh,pt.x()*scale,pt.y()*scale)
                hit=U.WindowFromPoint(pt);assert own(hit)
                post(hit,0x0200,0,pt);yield 40;post(hit,0x0201,1,pt);yield 40;post(hit,0x0202,0,pt)
                yield from wait(lambda:video.property('paused'),'real pause button')
                native_move(12,100);yield 300
                req(not mini.property('chrome') and effective(play)>.85 and max(chrome_values())<.05,'paused idle only central Play visible')
                composed('paused')
                for label,width in (('min',240.),('max',840.)):
                    root.setProperty('wantedMiniWidth',width);yield 180
                    hover_inside();yield 200
                    r=stage()
                    controls=[find(n) for n in (*chrome,'miniPlayPause')]
                    inside=True
                    for control in controls:
                        if control is None:inside=False;break
                        point=control.mapToScene(QPointF(0,0))
                        inside=inside and point.x()>=r[0]-1 and point.y()>=r[1]-1 and point.x()+control.width()<=r[0]+r[2]+1 and point.y()+control.height()<=r[1]+r[3]+1
                    req(abs(r[2]-width)<2 and abs(r[2]/r[3]-16/9)<.02 and inside,label+' clean native controls inside aspect-resized mini')
                    composed(label)
                req(id(video.mpv)==mpv and target.handle==hwnd,'visual checks use same real decoder')
                req(not requests,'visual fixture no external network')
                root.setProperty('selftestCmd','close-mini');yield from wait(lambda:video.property('idle'),'close');return
            # Each point is the geometrical centre of the real current grip.
            edges={'N':(0,-20),'S':(0,20),'E':(35,0),'W':(-35,0),'NE':(35,-20),'NW':(-35,-20),'SE':(35,20),'SW':(-35,20)}
            for edge,(dx,dy) in edges.items():
                root.setProperty('wantedMiniWidth',400.);root.setProperty('wantedMiniX',.5);root.setProperty('wantedMiniY',.5)
                yield 100
                grip=find('miniResize-'+edge)
                if grip is None:
                    req(False,edge+' visible real grip');continue
                before=stage();scale=host.devicePixelRatio();wh=host._ovHwnd
                gp=grip.mapToScene(QPointF(grip.width()/2,grip.height()/2))
                pt=screen(wh,gp.x()*scale,gp.y()*scale)
                hit,detail=route_at(pt)
                print('HIT',edge,'grip',round(grip.width(),1),round(grip.height(),1),'cursor',str(grip.property('cursorShape')),json.dumps(detail),flush=True)
                if not own(hit):
                    req(False,edge+' native WindowFromPoint resolves own HWND');continue
                req(True,edge+' native WindowFromPoint resolves own HWND')
                # Queries establish real hit target; native WM input delivers to
                # that exact target rather than directly invoking QML/Qt geometry.
                events.clear();post(hit,0x0200,0,pt);yield 80
                post(hit,0x0201,1,pt);yield 100
                pressed=bool(grip.property('pressed'))
                end=W.POINT(pt.x+round(dx*scale),pt.y+round(dy*scale))
                for i in range(1,5):
                    pos=W.POINT(pt.x+round((end.x-pt.x)*i/4),pt.y+round((end.y-pt.y)*i/4))
                    post(hit,0x0200,1,pos);yield 35
                post(hit,0x0202,0,end);yield 220
                after=stage()
                print('DRAG',edge,'pressed',pressed,'before',before,'after',after,
                      'qt_native_events',events[-8:],'capture',hex(int(U.GetCapture() or 0)),flush=True)
                req(pressed,edge+' native routed press reaches actual QML grip')
                req(abs(after[2]-before[2])>8 and abs(after[2]/after[3]-16/9)<.03,edge+' routed resize updates native 16:9 geometry')
                if not a.baseline:
                    req(abs(target.physical[2]-round(after[2]*scale))<=2 and abs(target.physical[3]-round(after[3]*scale))<=2,edge+' actual mpv child bounds')
                    req(abs(float(st.get('miniWidth'))-after[2])<=2,edge+' width persisted by native release')
            req(target.handle==hwnd and id(video.mpv)==mpv and not video.property('idle'),'same live decoder and native target after all routes')
            req(not requests,'zero network')
            shot('mini-after-native-drags')
            root.setProperty('selftestCmd','close-mini')
            yield from wait(lambda:video.property('idle'),'close synthetic player')
        seq=sequence()
        def step():
            try:QTimer.singleShot(max(0,next(seq)),step)
            except StopIteration:host.close()
            except Exception:
                t=traceback.format_exc();failures.append(t);print(t,flush=True);host.close()
        QTimer.singleShot(1200,step)
    main._selftest=selftest;rc=main.main()
    print('NATIVE_HIT_REPORT',dict(passes=len(labels),fails=failures,one_window=a.one_window,requests=requests),flush=True)
    return int(bool(rc or requests or (failures and not a.baseline)))

def supervise(a):
    with tempfile.TemporaryDirectory(prefix='goodmpv-native-hit-',ignore_cleanup_errors=True) as d:
        p=setup(Path(d),Path(a.source),Path(a.preview),a.one_window)
        k,u,_=winapis();handle=desk=None
        try:
            name='GoodMPVFixture-'+uuid.uuid4().hex
            desk=u.CreateDesktopW(name,None,None,0,0x000F01FF,None)
            if not desk:raise C.WinError(C.get_last_error())
            args=[sys.executable,'-B',str(HERE),'--worker','--source',a.source,'--preview',a.preview,'--profile',str(p),'--lib-dir',a.lib_dir]
            if a.one_window:args.append('--one-window')
            if a.baseline:args.append('--baseline')
            if a.visual_only:args.append('--visual-only')
            if a.shots:args+=['--shots',a.shots]
            si=STARTUP();si.cb=C.sizeof(si);si.lpDesktop=name;pi=PROCINFO();cmd=C.create_unicode_buffer(subprocess.list2cmdline(args))
            if not k.CreateProcessW(sys.executable,cmd,None,None,False,0x08000400,None,a.source,C.byref(si),C.byref(pi)):raise C.WinError(C.get_last_error())
            handle=pi.hProcess;k.CloseHandle(pi.hThread)
            print('FIXTURE PID',int(pi.dwProcessId),flush=True)
            deadline=time.perf_counter()+120;seen=0;log=p/'hit.log'
            while k.WaitForSingleObject(handle,500)==258:
                if time.perf_counter()>deadline:raise TimeoutError('native hit test')
                if log.exists():
                    data=log.read_text(encoding='utf8',errors='replace');print(data[seen:],end='',flush=True);seen=len(data)
            code=W.DWORD();k.GetExitCodeProcess(handle,C.byref(code))
            if log.exists():print(log.read_text(encoding='utf8',errors='replace')[seen:],end='',flush=True)
            return int(bool(code.value))
        finally:
            if handle:
                if k.WaitForSingleObject(handle,0)==258:k.TerminateProcess(handle,1);k.WaitForSingleObject(handle,5000)
                k.CloseHandle(handle)
            if desk:u.CloseDesktop(desk)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--source',required=True);p.add_argument('--preview',required=True);p.add_argument('--lib-dir',required=True)
    p.add_argument('--worker',action='store_true');p.add_argument('--profile');p.add_argument('--one-window',action='store_true');p.add_argument('--baseline',action='store_true');p.add_argument('--shots');p.add_argument('--visual-only',action='store_true')
    a=p.parse_args();return worker(a) if a.worker else supervise(a)
if __name__=='__main__':raise SystemExit(main())
