"""Isolated exact packaged native startup, never-switched desktop, private fixture only."""
import ctypes as C, ctypes.wintypes as W, importlib.util, json, os, pathlib, subprocess, sys, tempfile, time, uuid
root=pathlib.Path(sys.argv[1]); exe=pathlib.Path(sys.argv[2]); out=pathlib.Path(sys.argv[3]); assert exe.is_file()
from hashlib import sha256
assert sha256(exe.read_bytes()).hexdigest()==sys.argv[4].lower()
spec=importlib.util.spec_from_file_location('fixtures',root/'tests/check_layout_perf.py'); f=importlib.util.module_from_spec(spec); spec.loader.exec_module(f); k,u,_=f.winapis()
callback=C.WINFUNCTYPE(W.BOOL,W.HWND,W.LPARAM)
u.EnumDesktopWindows.argtypes=[W.HANDLE,callback,W.LPARAM]; u.IsWindowVisible.argtypes=[W.HWND];u.IsHungAppWindow.argtypes=[W.HWND];u.GetWindowThreadProcessId.argtypes=[W.HWND,C.POINTER(W.DWORD)];u.GetWindowRect.argtypes=[W.HWND,C.POINTER(W.RECT)];u.GetClassNameW.argtypes=[W.HWND,W.LPWSTR,C.c_int];u.GetWindowTextW.argtypes=[W.HWND,W.LPWSTR,C.c_int];u.GetWindow.argtypes=[W.HWND,W.UINT];u.GetWindow.restype=W.HWND
u.SendMessageTimeoutW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM,W.UINT,W.UINT,C.POINTER(C.c_size_t)];u.SendMessageTimeoutW.restype=W.LPARAM;u.PostMessageW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM]
profile=out/('package-native-'+uuid.uuid4().hex);profile.mkdir();(profile/'settings.json').write_text(json.dumps(dict(firstRun=False,seenVersion='1.3.4',autoUpdate=False,autoScan=True,posters=False,ssAuto=False,skAuto=False,skLib=False,simklToken='',skClient='',malToken='',malOn=False,ssKey='',libraryLayout='simkl',libraryMotion='full',oneWindow=True,gpuApi='Vulkan',hwdec='Auto (recommended)',deband=True,vol=0,extra='ao=null',libraryFolders=[],winSize='75% of screen')),'utf-8')
for key in list(os.environ):
 if key.startswith('GOODMPV_') or key=='QT_QPA_PLATFORM': os.environ.pop(key,None)
os.environ.update(GOODMPV_HOME=str(profile),GOODMPV_NOFOCUS='1',PYTHONDONTWRITEBYTECODE='1')
name='GoodMPVPackage137-'+uuid.uuid4().hex;desk=u.CreateDesktopW(name,None,None,0,0x000F01FF,None);assert desk
u.GetThreadDesktop.argtypes=[W.DWORD];u.GetThreadDesktop.restype=W.HANDLE;u.SetThreadDesktop.argtypes=[W.HANDLE];u.SetThreadDesktop.restype=W.BOOL;orig=u.GetThreadDesktop(k.GetCurrentThreadId());u.EnumWindows.argtypes=[callback,W.LPARAM];u.EnumWindows.restype=W.BOOL
u.EnumChildWindows.argtypes=[W.HWND,callback,W.LPARAM];u.EnumChildWindows.restype=W.BOOL
u.IsZoomed.argtypes=[W.HWND];u.IsZoomed.restype=W.BOOL
u.GetClientRect.argtypes=[W.HWND,C.POINTER(W.RECT)]
u.GetDpiForWindow.argtypes=[W.HWND];u.GetDpiForWindow.restype=W.UINT
def child_for(hwnd,pid):
 found=[]
 @callback
 def cb(w,l):
  own=W.DWORD();u.GetWindowThreadProcessId(w,C.byref(own));r=W.RECT();u.GetWindowRect(w,C.byref(r));cls=C.create_unicode_buffer(128);u.GetClassNameW(w,cls,128)
  if own.value==pid and u.IsWindowVisible(w) and cls.value.endswith('QWindowIcon') and r.right-r.left>300 and r.bottom-r.top>200:found.append(w)
  return True
 u.EnumChildWindows(hwnd,cb,0)
 return found[0] if found else None
def own_ping(w):
 result=C.c_size_t()
 return bool(u.SendMessageTimeoutW(w,0,0,0,2,1000,C.byref(result))) and not u.IsHungAppWindow(w)
def send_key(w,v):
 assert u.PostMessageW(w,0x100,v,1)
 assert u.PostMessageW(w,0x101,v,0xc0000001)
def max_button(w):
 rc=W.RECT();assert u.GetClientRect(w,C.byref(rc))
 dpi=max(96,u.GetDpiForWindow(w));x=rc.right-round(66*dpi/96);y=round(28*dpi/96);lp=(y<<16)|(x&65535)
 assert u.PostMessageW(w,0x200,0,lp);time.sleep(.08)
 assert u.PostMessageW(w,0x201,1,lp);time.sleep(.08)
 assert u.PostMessageW(w,0x202,0,lp)

si=f.STARTUP();si.cb=C.sizeof(si);si.lpDesktop=name;pi=f.PROCINFO();cmd=C.create_unicode_buffer(subprocess.list2cmdline([str(exe)]));h=None;samples=[];ok_since=None;hwnd=None
try:
 assert k.CreateProcessW(str(exe),cmd,None,None,False,0x08000000,None,str(exe.parent),C.byref(si),C.byref(pi)),C.WinError(C.get_last_error());h=pi.hProcess;k.CloseHandle(pi.hThread);pid=int(pi.dwProcessId);t=time.monotonic();actions=0;next_action=7.;action_started=None;old_state=None;old_child=None;distinct=0;action_results=[];escape_sent=False
 assert u.SetThreadDesktop(desk),C.WinError(C.get_last_error())
 print('Exact packaged native PID',pid,'private desktop',flush=True)
 while time.monotonic()-t<130:
  assert k.WaitForSingleObject(h,0)==258,'Fixture exited before readiness';found=[]
  @callback
  def enum(w,l):
   owner=W.DWORD();u.GetWindowThreadProcessId(w,C.byref(owner));r=W.RECT();u.GetWindowRect(w,C.byref(r));cls=C.create_unicode_buffer(128);u.GetClassNameW(w,cls,128);title=C.create_unicode_buffer(128);u.GetWindowTextW(w,title,128)
   if owner.value==pid and u.IsWindowVisible(w) and not u.GetWindow(w,4) and cls.value.startswith('Qt') and cls.value.endswith('QWindowIcon') and r.right-r.left>300 and r.bottom-r.top>200: found.append((w,r.right-r.left,r.bottom-r.top,title.value))
   return True
  u.EnumWindows(enum,0);now=time.monotonic()
  if found:
   hwnd,width,height,title=found[0];child=child_for(hwnd,pid);ready=bool(child) and own_ping(hwnd) and own_ping(child);samples.append([round(now-t,2),ready,width,height,hex(int(child)) if child else None]);
   if now-t>=4 and child and not escape_sent:
    send_key(child,27);escape_sent=True
   if action_started is not None:
    if ready and bool(u.IsZoomed(hwnd))!=old_state and child!=old_child:
     action_results.append([actions,round(now-action_started,2),bool(u.IsZoomed(hwnd)),width,height]);distinct+=1;action_started=None;next_action=now-t+.7
    elif now-action_started>8: raise RuntimeError("Exact packaged maximize/restore did not settle")
   elif actions<6 and ready and now-t>=next_action:
    old_child=child;old_state=bool(u.IsZoomed(hwnd));actions+=1;action_started=now
    max_button(child);print("Native package title control action",actions,"wasMax",old_state,flush=True)
   if ready:
    if ok_since is None: ok_since=now
    if now-ok_since>=65 and actions==6 and len(action_results)==6: break
   else: ok_since=None
  time.sleep(2)
 assert len(action_results)==6 and distinct==6, 'Six actual titlebar actions did not recreate child exactly'
 assert ok_since is not None and time.monotonic()-ok_since>=65,'Native packaged fixture not sustained responsive'
 assert hwnd and u.PostMessageW(hwnd,0x0010,0,0),'Fixture graceful close not sent';assert k.WaitForSingleObject(h,10000)==0,'Fixture graceful exit timed out';exit_code=W.DWORD();k.GetExitCodeProcess(h,C.byref(exit_code));assert exit_code.value==0,exit_code.value
 observed=json.loads((profile/'settings.json').read_text('utf-8-sig'));assert observed['seenVersion']=='1.3.7';assert observed['libraryLayout']=='simkl' and observed['libraryMotion']=='full'
 summary=dict(pid=pid,samples=len(samples),seconds=round(time.monotonic()-ok_since,2),allLast65Responsive=True,normalUpgrade=True,exitCode=exit_code.value,synthetic=True,titleActions=action_results,distinctChildren=distinct);(profile/'native-package-summary.json').write_text(json.dumps(dict(summary=summary,checks=samples)),'utf-8');print(json.dumps(summary),flush=True)
finally:
 if h:
  if k.WaitForSingleObject(h,0)==258: k.TerminateProcess(h,99);k.WaitForSingleObject(h,5000)
  k.CloseHandle(h)
 u.SetThreadDesktop(orig);u.CloseDesktop(desk)