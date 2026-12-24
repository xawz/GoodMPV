"""Windows Shell relaunch identity for GoodMPV's own native taskbar window.

This does not pin the app, change Explorer, write the registry, or touch any
external window. The running host supplies the metadata required for the
normal Windows Pin to taskbar action. A portable executable can be relaunched
without a Start-menu shortcut. Source-mode Python is never a relaunch target.

https://learn.microsoft.com/windows/win32/shell/appids
https://learn.microsoft.com/windows/win32/api/shellapi/nf-shellapi-shgetpropertystoreforwindow
https://learn.microsoft.com/windows/win32/properties/props-system-appusermodel-relaunchdisplaynameresource
"""
from __future__ import annotations

from contextlib import contextmanager
import ctypes as C
from ctypes import wintypes as W
import os
from pathlib import Path
import uuid

from .console import log as _log

APP_ID = "GoodMPV.Player"
DISPLAY_NAME = "GoodMPV"
RELAUNCH_COMMAND, RELAUNCH_ICON, RELAUNCH_NAME, APPLICATION_ID = 2, 3, 4, 5
_KEYS = (RELAUNCH_COMMAND, RELAUNCH_NAME, RELAUNCH_ICON, APPLICATION_ID)
_P, _HR = C.c_void_p, C.c_long
_RPC_E_CHANGED_MODE = 0x80010106


class _GUID(C.Structure):
    _fields_ = [("d1", W.DWORD), ("d2", W.WORD), ("d3", W.WORD), ("d4", C.c_ubyte * 8)]


def _guid(value):
    return _GUID.from_buffer_copy(uuid.UUID(value).bytes_le)


class _KEY(C.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", W.DWORD)]


# PROPVARIANT includes a counted-array pair: on Win64 the union is 16 bytes
# and the entire variant is 24. Using only a scalar pointer would undersize it.
class _CA(C.Structure):
    _fields_ = [("count", W.ULONG), ("ptr", _P)]


class _Value(C.Union):
    _fields_ = [("text", _P), ("ca", _CA), ("large", C.c_ulonglong)]


class _PV(C.Structure):
    _fields_ = [("vt", C.c_ushort), ("r1", C.c_ushort), ("r2", C.c_ushort), ("r3", C.c_ushort), ("u", _Value)]


_FMTID = _guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3")
_IID_PROPERTY_STORE = _guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")
_api_instance = None
_registered = {}  # hwnd -> property/value pairs this module set (UI thread only)
_targets = {}      # successful relaunch path, for same-window idempotence
_logged = set()


class _ShellError(Exception):
    def __init__(self, operation, hr):
        self.operation, self.hr = operation, hr & 0xffffffff
        super().__init__(operation, self.hr)


def _check(hr, operation):
    if hr < 0:
        raise _ShellError(operation, hr)


def _note(tag, error=None):
    # No executable path, HWND, HRESULT payload, credential or repeated frame
    # messages. A bounded transition log suffices when Windows refuses a call.
    code = (error.operation, error.hr) if isinstance(error, _ShellError) else (tag, 0)
    key = (tag, code)
    if key in _logged or len(_logged) >= 24:
        return
    _logged.add(key)
    try:
        if error is None:
            _log("window", tag)
        elif isinstance(error, _ShellError):
            _log("window", f"{tag}: {error.operation} (HRESULT 0x{error.hr:08X})", "warn")
        else:
            _log("window", tag, "warn")
    except Exception:
        pass                          # console may already be tearing down


def _fn(dll, name, result, *args):
    fn = getattr(dll, name)
    fn.restype, fn.argtypes = result, args
    return fn


class _Win:
    def __init__(self):
        shell, u, ole, k = C.windll.shell32, C.windll.user32, C.windll.ole32, C.windll.kernel32
        self.identity = _fn(shell, "SetCurrentProcessExplicitAppUserModelID", _HR, W.LPCWSTR)
        self.store = _fn(shell, "SHGetPropertyStoreForWindow", _HR, W.HWND, C.POINTER(_GUID), C.POINTER(_P))
        self.is_window = _fn(u, "IsWindow", W.BOOL, W.HWND)
        self.pid = _fn(u, "GetWindowThreadProcessId", W.DWORD, W.HWND, C.POINTER(W.DWORD))
        self.ancestor = _fn(u, "GetAncestor", W.HWND, W.HWND, W.UINT)
        self.window = _fn(u, "GetWindow", W.HWND, W.HWND, W.UINT)
        # Style values are 32-bit even for a 64-bit HWND.
        self.style = _fn(u, "GetWindowLongW", W.LONG, W.HWND, C.c_int)
        self.extract_icon = _fn(shell, "ExtractIconExW", W.UINT, W.LPCWSTR, C.c_int, C.POINTER(W.HICON), C.POINTER(W.HICON), W.UINT)
        self.destroy_icon = _fn(u, "DestroyIcon", W.BOOL, W.HICON)
        self.load_resource = _fn(k, "LoadLibraryExW", W.HMODULE, W.LPCWSTR, W.HANDLE, W.DWORD)
        self.find_resource = _fn(k, "FindResourceW", _P, W.HMODULE, _P, _P)
        self.free_library = _fn(k, "FreeLibrary", W.BOOL, W.HMODULE)
        self.co_init = _fn(ole, "CoInitializeEx", _HR, _P, W.DWORD)
        self.co_uninit = _fn(ole, "CoUninitialize", None)
        self.alloc = _fn(ole, "CoTaskMemAlloc", _P, C.c_size_t)
        self.clear_variant = _fn(ole, "PropVariantClear", _HR, C.POINTER(_PV))


def _api():
    global _api_instance
    if _api_instance is None:
        _api_instance = _Win()
    return _api_instance


def set_process_identity():
    """The same version-independent process ID used before Qt creates windows."""
    if os.name != "nt":
        return False
    try:
        _check(_api().identity(APP_ID), "SetCurrentProcessExplicitAppUserModelID")
        return True
    except Exception as exc:
        _note("Taskbar process identity unavailable", exc)
        return False


def _owned(hwnd, *, top=False):
    if os.name != "nt" or isinstance(hwnd, bool) or not isinstance(hwnd, int) or hwnd <= 0:
        return False
    a = _api()
    pid = W.DWORD()
    if not a.is_window(hwnd) or not a.pid(hwnd, C.byref(pid)) or pid.value != os.getpid():
        return False
    if top:
        # Configure only the unowned, top-level taskbar host; never its
        # overlay, popups, child windows or any other application's window.
        if int(a.ancestor(hwnd, 2) or 0) != hwnd or a.window(hwnd, 4):  # GA_ROOT, GW_OWNER
            return False
        ex = a.style(hwnd, -20)
        if (a.style(hwnd, -16) & 0x40000000) or (ex & 0x80 and not ex & 0x40000):
            return False                          # WS_CHILD, WS_EX_TOOLWINDOW/APPWINDOW
    return True


def _executable(path):
    if not isinstance(path, (str, os.PathLike)):
        return ""
    try:
        p = Path(path)
        if p.name.casefold() != "goodmpv.exe" or not p.is_absolute() or not p.is_file():
            return ""
        resolved = p.resolve(strict=True)
        value = str(resolved)
        if resolved.name.casefold() != "goodmpv.exe" or '"' in value or any(ord(c) < 32 for c in value):
            return ""
        return value
    except (OSError, ValueError, TypeError, RuntimeError):
        return ""


def _icon(executable):
    # PyInstaller embeds RT_GROUP_ICON ID 1. Verify it at runtime; the minus
    # denotes a resource ID, not the icon ordinal. Otherwise omit this
    # OPTIONAL property and let Shell use the relaunch executable's icon.
    if "," in executable:
        return ""
    a = _api()
    # ExtractIconEx(-1) is also the resource-count sentinel on some Shell
    # implementations. Check group ID 1 through resource-only loading (no exe
    # entry point executed) and independently verify extraction of an icon.
    module = a.load_resource(executable, None, 0x02 | 0x20)  # AS_DATAFILE | AS_IMAGE_RESOURCE
    if not module:
        return ""
    try:
        if not a.find_resource(module, _P(1), _P(14)):  # MAKEINTRESOURCE(1), RT_GROUP_ICON
            return ""
    finally:
        a.free_library(module)
    icon = W.HICON()
    try:
        count = int(a.extract_icon(executable, 0, C.byref(icon), None, 1))
        return f"{executable},-1" if count == 1 and icon.value else ""
    finally:
        if icon.value:
            a.destroy_icon(icon)


def _method(p, index, result, *args):
    methods = C.cast(p, C.POINTER(C.POINTER(_P))).contents
    return C.WINFUNCTYPE(result, _P, *args)(methods[index])


class _Store:
    def __init__(self, store, api):
        self.store, self.api = store, api

    def _clear_variant(self, variant):
        try:
            _check(self.api.clear_variant(C.byref(variant)), "PropVariantClear")
        except Exception as error:
            # A successful SetValue took effect even if releasing its input
            # failed; keep that key tracked for host-close cleanup.
            _note("Taskbar property allocation cleanup unavailable", error)

    def set(self, pid, value=None):
        key, variant = _KEY(_FMTID, pid), _PV()
        try:
            if value is not None:
                buf = C.create_unicode_buffer(value)
                mem = self.api.alloc(C.sizeof(buf))
                if not mem:
                    raise _ShellError("CoTaskMemAlloc", 0x8007000E)
                # The COM PROPVARIANT owns this UTF-16 allocation, not a
                # borrowed Python string buffer. SetValue copies it.
                variant.vt, variant.u.text = 31, mem  # VT_LPWSTR
                C.memmove(mem, buf, C.sizeof(buf))
            _check(_method(self.store, 6, _HR, C.POINTER(_KEY), C.POINTER(_PV))(
                self.store, C.byref(key), C.byref(variant)), f"SetValue property {pid}")
        finally:
            self._clear_variant(variant)

    def get(self, pid):
        key, variant = _KEY(_FMTID, pid), _PV()
        try:
            _check(_method(self.store, 5, _HR, C.POINTER(_KEY), C.POINTER(_PV))(
                self.store, C.byref(key), C.byref(variant)), f"GetValue property {pid}")
            return C.wstring_at(variant.u.text) if variant.vt in (8, 31) and variant.u.text else ""
        finally:
            self._clear_variant(variant)


@contextmanager
def _store(hwnd):
    a = _api()
    hr = a.co_init(None, 2)             # COINIT_APARTMENTTHREADED
    # Qt may already have selected a COM apartment. RPC_E_CHANGED_MODE means
    # COM is initialized; use that apartment without uninitializing it.
    if hr < 0 and (hr & 0xffffffff) != _RPC_E_CHANGED_MODE:
        _check(hr, "CoInitializeEx")
    initialized = hr >= 0
    p = _P()
    try:
        _check(a.store(hwnd, C.byref(_IID_PROPERTY_STORE), C.byref(p)), "SHGetPropertyStoreForWindow")
        if not p:
            raise _ShellError("SHGetPropertyStoreForWindow", 0x80004005)
        yield _Store(p, a)
    finally:
        try:
            if p:
                _method(p, 2, W.ULONG)(p)    # IUnknown.Release
        finally:
            if initialized:
                a.co_uninit()


def configure_taskbar(hwnd, executable):
    """Apply relaunch command/name/icon then window AppID; never pin directly."""
    try:
        path = _executable(executable)
        if not path or not _owned(hwnd, top=True):
            return False
        if hwnd in _registered:
            # Even an own HWND can be recycled. Reuse registration only if
            # the current property store still contains our exact values.
            existing = _registered[hwnd]
            if APPLICATION_ID in existing and _targets.get(hwnd) == path:
                with _store(hwnd) as store:
                    if all(store.get(pid) == value for pid, value in existing.items()):
                        return True
            if not clear_taskbar(hwnd):
                return False
        try:
            icon = _icon(path)
        except Exception as error:
            icon = ""
            _note("Taskbar icon resource unavailable; using executable icon", error)
        entries = [(RELAUNCH_COMMAND, f'"{path}"'), (RELAUNCH_NAME, DISPLAY_NAME)]
        if icon:
            entries.append((RELAUNCH_ICON, icon))
        entries.append((APPLICATION_ID, APP_ID))   # Shell refreshes when ID is set
        written = {}
        with _store(hwnd) as store:
            try:
                for pid, value in entries:
                    try:
                        store.set(pid, value)
                    except _ShellError as error:
                        if pid != RELAUNCH_ICON:
                            raise
                        _note("Taskbar icon resource unavailable; using executable icon", error)
                        continue                    # optional, verified fallback
                    written[pid] = value
            except Exception:
                # Undo only what this function has successfully set; do not
                # erase other window properties or leave a partial command/name.
                for pid in reversed(list(written)):
                    try:
                        store.set(pid)
                        written.pop(pid)
                    except Exception as error:
                        _note("Taskbar relaunch cleanup unavailable", error)
                if written:
                    _registered[hwnd] = dict(written)
                raise
        _registered[hwnd] = dict(written)
        _targets[hwnd] = path
        _note("Taskbar relaunch metadata registered")
        return True
    except Exception as error:
        _note("Taskbar relaunch metadata unavailable", error)
        return False


def clear_taskbar(hwnd):
    """Remove only this module's owned properties, before the host is destroyed."""
    try:
        if not _owned(hwnd, top=True):
            _registered.pop(hwnd, None)
            _targets.pop(hwnd, None)
            return False
        written = dict(_registered.get(hwnd, {}))
        if not written:
            return True
        with _store(hwnd) as store:
            for pid in reversed(list(written)):
                try:
                    # A recycled HWND or another app-owned component may
                    # have changed a value. Leave unrelated properties alone.
                    if store.get(pid) == written[pid]:
                        store.set(pid)              # VT_EMPTY; SetValue immediate
                    written.pop(pid)
                except Exception as error:
                    _note("Taskbar relaunch cleanup unavailable", error)
        if written:
            _registered[hwnd] = dict(written)
            return False
        _registered.pop(hwnd, None)
        _targets.pop(hwnd, None)
        return True
    except Exception as error:
        _note("Taskbar relaunch cleanup unavailable", error)
        return False


def taskbar_properties(hwnd):
    """Read only our four known properties on an owned HWND (diagnostic/test)."""
    try:
        if not _owned(hwnd):
            return {}
        with _store(hwnd) as store:
            return {k: v for k in _KEYS if (v := store.get(k))}
    except Exception as error:
        _note("Taskbar relaunch metadata read unavailable", error)
        return {}
