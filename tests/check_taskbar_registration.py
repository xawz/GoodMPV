"""Real Windows Host taskbar identity regression (no pinning or taskbar changes).

Runs the actual source app in an isolated no-focus profile with silent synthetic
media. A prior packaged EXE is copied into a temporary spaced path only to
verify real relaunch metadata/icon extraction; that EXE is never launched.
"""
import argparse
import ctypes as C
from ctypes import wintypes
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import traceback
import uuid
import wave

from check_playback_resize import native_resize


class GUID(C.Structure):
    _fields_ = [("Data1", C.c_uint32), ("Data2", C.c_uint16), ("Data3", C.c_uint16),
                ("Data4", C.c_ubyte * 8)]

    @classmethod
    def parse(cls, text):
        return cls.from_buffer_copy(uuid.UUID(text).bytes_le)


class PROPERTYKEY(C.Structure):
    _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]


class PROPVARIANT(C.Structure):
    # These AppUserModel properties are VT_LPWSTR; a pointer pair supplies
    # the complete native union storage (24 bytes x64 / 16 bytes x86).
    _fields_ = [("vt", C.c_ushort), ("w1", C.c_ushort), ("w2", C.c_ushort), ("w3", C.c_ushort),
                ("ptr", C.c_void_p), ("padding", C.c_void_p)]


APP_MODEL = GUID.parse("9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3")
I_PROPERTY_STORE = GUID.parse("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99")
PIDS = (2, 3, 4, 5)
# Independent function objects: production uses ctypes.windll's cached
# wrappers and its own ABI types, so never overwrite/reuse its argtypes.
shell = C.WinDLL("shell32")
ole = C.WinDLL("ole32")
user = C.WinDLL("user32")
kernel = C.WinDLL("kernel32")
shell.SHGetPropertyStoreForWindow.argtypes = [wintypes.HWND, C.POINTER(GUID), C.POINTER(C.c_void_p)]
shell.SHGetPropertyStoreForWindow.restype = C.c_long
ole.PropVariantClear.argtypes = [C.POINTER(PROPVARIANT)]
ole.PropVariantClear.restype = C.c_long
ole.CoTaskMemFree.argtypes = [C.c_void_p]
shell.GetCurrentProcessExplicitAppUserModelID.argtypes = [C.POINTER(C.c_void_p)]
shell.GetCurrentProcessExplicitAppUserModelID.restype = C.c_long
shell.CommandLineToArgvW.argtypes = [wintypes.LPCWSTR, C.POINTER(C.c_int)]
shell.CommandLineToArgvW.restype = C.POINTER(wintypes.LPWSTR)
kernel.LocalFree.argtypes = [C.c_void_p]
kernel.LocalFree.restype = C.c_void_p
user.GetForegroundWindow.restype = wintypes.HWND
user.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
user.GetWindow.restype = wintypes.HWND
user.GetParent.argtypes = [wintypes.HWND]
user.GetParent.restype = wintypes.HWND
user.GetWindowLongPtrW.argtypes = [wintypes.HWND, C.c_int]
user.GetWindowLongPtrW.restype = C.c_ssize_t
user.IsWindow.argtypes = [wintypes.HWND]
user.IsWindow.restype = wintypes.BOOL
user.IsIconic.argtypes = [wintypes.HWND]
user.IsIconic.restype = wintypes.BOOL
user.ShowWindow.argtypes = [wintypes.HWND, C.c_int]
user.ShowWindow.restype = wintypes.BOOL


def read_native(hwnd):
    """Independent read of the Windows shell property store, not module cache."""
    obj = C.c_void_p()
    hr = shell.SHGetPropertyStoreForWindow(hwnd, C.byref(I_PROPERTY_STORE), C.byref(obj))
    if hr < 0 or not obj:
        raise AssertionError(f"SHGetPropertyStoreForWindow failed: {hr:#x}")
    vtable = C.cast(obj, C.POINTER(C.POINTER(C.c_void_p))).contents
    release = C.WINFUNCTYPE(C.c_ulong, C.c_void_p)(vtable[2])
    get = C.WINFUNCTYPE(C.c_long, C.c_void_p, C.POINTER(PROPERTYKEY),
                         C.POINTER(PROPVARIANT))(vtable[5])
    out = {}
    try:
        for pid in PIDS:
            pv = PROPVARIANT()
            key = PROPERTYKEY(APP_MODEL, pid)
            try:
                rc = get(obj, C.byref(key), C.byref(pv))
                if rc < 0:
                    # Some Windows versions return ERROR_NOT_FOUND rather than
                    # VT_EMPTY for an unset optional window key.
                    if (rc & 0xffffffff) == 0x80070490:
                        continue
                    raise AssertionError(f"GetValue PKEY {pid} failed: {rc:#x}")
                if pv.vt == 0:
                    continue
                assert pv.vt == 31, (pid, pv.vt)
                value = C.wstring_at(pv.ptr) if pv.ptr else ""
                if value:
                    out[pid] = value
            finally:
                ole.PropVariantClear(C.byref(pv))
        return out
    finally:
        release(obj)


def process_id():
    value = C.c_void_p()
    hr = shell.GetCurrentProcessExplicitAppUserModelID(C.byref(value))
    try:
        return C.wstring_at(value) if hr >= 0 and value else ""
    finally:
        if value:
            ole.CoTaskMemFree(value)


def parse_command(command):
    n = C.c_int()
    vector = shell.CommandLineToArgvW(command, C.byref(n))
    assert vector
    try:
        return [vector[i] for i in range(n.value)]
    finally:
        kernel.LocalFree(C.cast(vector, C.c_void_p))


def run(args, base):
    from PySide6.QtCore import QTimer

    base = base.resolve()
    # The packaged test target is NOT launched; only read as a private fixture
    # for the shell's icon-resource lookup, quoted path, and relaunch command.
    target = base / "Synthetic Install With Spaces" / "GoodMPV.exe"
    target.parent.mkdir()
    shutil.copyfile(Path(args.exe).resolve(strict=True), target)
    sample = base / "synthetic-silence.wav"
    with wave.open(str(sample), "wb") as f:
        f.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        f.writeframes(b"\0\0" * 8000 * 30)
    os.environ.update(GOODMPV_HOME=str(base), GOODMPV_SELFTEST=str(base), GOODMPV_NOFOCUS="1",
                      GOODMPV_ONEWINDOW="1" if args.one_window else "0",
                      GOODMPV_TESTSCREEN=args.screen)
    from goodmpv.version import VERSION
    from goodmpv import paths, native_taskbar, host as host_module
    (base / "settings.json").write_text(json.dumps(dict(
        firstRun=False, seenVersion=VERSION, autoScan=False, autoUpdate=False,
        posters=False, ssAuto=False, ssSync="Off", ssSave=False, subLang="Off",
        vol=0, remVol=False, hideDelay="Never"
    )), encoding="utf-8")
    if args.lib_dir:
        paths.LIB = str(Path(args.lib_dir).resolve())

    import urllib.request
    from goodmpv import console
    unexpected = []
    def no_network(*a, **kw):
        unexpected.append(True)
        raise AssertionError("network forbidden in taskbar identity test")
    urllib.request.urlopen = no_network
    console._real_urlopen = no_network

    # Inspect the actual native store before/after the production close cleanup
    # while its HWND still exists. No synthetic return values are substituted.
    clears = []
    original_clear = host_module.clear_taskbar
    def traced_clear(hwnd):
        hwnd = int(hwnd)
        before = read_native(hwnd) if user.IsWindow(hwnd) else None
        ok = original_clear(hwnd)
        after = read_native(hwnd) if user.IsWindow(hwnd) else None
        clears.append((hwnd, before, ok, after))
        return ok
    host_module.clear_taskbar = traced_clear

    sys.argv = ["main.py", str(sample)]
    import main
    passed, failures = [], []
    tested_hosts = []

    def require(condition, label):
        assert condition, label
        passed.append(label)
        print("PASS:", label, flush=True)

    def selftest(engine, _):
        root = engine.rootObjects()[0]
        h = main.player.HOST
        video = root.findChild(main.MpvItem)

        def own_hwnds():
            return int(h.winId()), int(root.winId())

        def verify_props(hwnd):
            expected = {2: f'"{target}"', 3: f"{target},-1", 4: "GoodMPV", 5: "GoodMPV.Player"}
            actual = read_native(hwnd)
            assert actual == expected, (actual, expected)
            assert native_taskbar.taskbar_properties(hwnd) == expected
            assert parse_command(actual[2]) == [str(target)], actual[2]
            return actual

        def check_topology():
            hwnd, overlay = own_hwnds()
            assert hwnd != overlay and not user.GetWindow(hwnd, 4)  # GW_OWNER
            if h.oneWindow:
                assert user.GetParent(overlay) == hwnd and user.GetWindowLongPtrW(overlay, -16) & 0x40000000
            else:
                assert user.GetWindow(overlay, 4) == hwnd  # native owned overlay
            assert read_native(overlay) == {}, read_native(overlay)
            assert native_taskbar.taskbar_properties(overlay) == {}
            assert user.GetForegroundWindow() not in (hwnd, overlay), "test window took foreground"
            return hwnd, overlay

        def wait(predicate, label, limit=45):
            for _ in range(limit):
                if predicate():
                    return
                yield 100
            raise AssertionError("timeout: " + label)

        def checks():
            require(h.oneWindow == args.one_window, "requested actual overlay mode is active")
            hwnd, overlay = check_topology()
            tested_hosts.append(hwnd)
            require(process_id() == "GoodMPV.Player", "process uses stable explicit GoodMPV.Player identity")
            require(not getattr(h, "_taskbarIdentityHwnd", 0) and not read_native(hwnd),
                    "source development startup does not create Python relaunch metadata")
            assert video is not None
            yield from wait(lambda: not video.property("idle"), "silent synthetic fixture opening")
            h.setTaskbarIdentity(str(target))
            yield from wait(lambda: getattr(h, "_taskbarIdentityHwnd", 0) == hwnd,
                            "native host taskbar registration")
            verify_props(hwnd)
            require(True, "actual host property store has exact ID, GoodMPV name, quoted EXE-only command and resource icon")
            check_topology()
            require(True, "owned/child overlay has no separate AppUserModel or relaunch properties")

            native_resize(h, 900, 500, "right")
            yield 350
            current, _ = check_topology()
            tested_hosts.append(current)
            verify_props(current)
            require(h.width() == 900 and h.height() == 500, "resize retains host identity and unregistered overlay")

            # Native no-activate transitions exercise the taskbar-facing host
            # without moving the desktop pointer or taking another app's focus.
            user.ShowWindow(current, 7)  # SW_SHOWMINNOACTIVE
            yield from wait(lambda: user.IsIconic(current), "native minimize")
            verify_props(current)
            user.ShowWindow(current, 4)  # SW_SHOWNOACTIVATE
            yield from wait(lambda: not user.IsIconic(current), "native restore")
            yield 200
            current, _ = check_topology()
            tested_hosts.append(current)
            verify_props(current)
            require(True, "minimize/restore retains only the exact host taskbar identity without focus theft")

        seq = checks()
        def step():
            try:
                QTimer.singleShot(max(0, next(seq)), step)
            except StopIteration:
                h.close()
            except Exception:
                failures.append(traceback.format_exc())
                print(failures[-1], flush=True)
                h.close()
        QTimer.singleShot(1300, step)

    main._selftest = selftest
    rc = main.main()
    try:
        if not failures:
            expected = [row for row in clears if row[0] in tested_hosts and row[1] and row[1].get(5) == "GoodMPV.Player"]
            require(expected and any(row[2] and row[3] == {} for row in expected),
                    "actual close cleanup removes explicit native host properties before HWND destruction")
            require(not unexpected, "isolated test made no external network requests")
    except Exception:
        failures.append(traceback.format_exc())
        print(failures[-1], flush=True)
    print(f"{len(passed)} real-host taskbar registration assertions passed", flush=True)
    return int(bool(rc or failures or not passed))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screen", required=True)
    parser.add_argument("--one-window", action="store_true")
    parser.add_argument("--lib-dir")
    parser.add_argument("--exe", default=str(Path(__file__).resolve().parents[1] /
                        "dist" / "release-1.2.0" / "GoodMPV" / "GoodMPV.exe"))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    with tempfile.TemporaryDirectory(prefix="goodmpv-taskbar-test-", ignore_cleanup_errors=True) as folder:
        sys.exit(run(parser.parse_args(), Path(folder)))


