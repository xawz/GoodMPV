"""Where GoodMPV's own files are, both when run from source and as the packaged GoodMPV.exe,
and how to start its background helpers (thumbnails, subtitle sync) in either case."""
import os
import sys

FROZEN = bool(getattr(sys, "frozen", False))
# the app's files (qml, lib): next to main.py, or inside the package (_internal) when frozen
HERE = getattr(sys, "_MEIPASS", None) if FROZEN else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(HERE, "lib")


def use_lib():
    """Let Windows find libmpv-2.dll."""
    os.environ["PATH"] = LIB + os.pathsep + os.environ.get("PATH", "")
    if hasattr(os, "add_dll_directory"):
        os.add_dll_directory(LIB)


def helper(module, *args):
    """Command line that runs `module`'s worker in a separate process."""
    if FROZEN:
        return [sys.executable, "--worker", module, *args]
    return [sys.executable, "-m", module, *args]


def worker_stdout():
    """GoodMPV.exe has no console, so print() would go nowhere: write to the pipe we were given."""
    if sys.stdout is None:
        import ctypes
        import msvcrt
        h = ctypes.windll.kernel32.GetStdHandle(-11)
        if h and h != -1:
            sys.stdout = open(msvcrt.open_osfhandle(h, os.O_WRONLY), "w", buffering=1, encoding="utf-8")


# ------------------------------------------------------------------ where your data lives
# Settings, history, pictures, downloaded subtitles and caches: the "data" folder next to
# GoodMPV.exe, so everything is in one folder. Windows' own folder for app data is only used when
# that folder can't be written to (Program Files), or when running from source.
_data = None


def _old_folder():
    return os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "GoodMPV")


def _writable(folder):
    try:
        os.makedirs(folder, exist_ok=True)
        probe = os.path.join(folder, ".write-test")
        with open(probe, "w") as f:
            f.write("x")
        os.remove(probe)
        return True
    except OSError:
        return False


def _files(folder):
    out = {}
    for d, _, names in os.walk(folder):
        for n in names:
            p = os.path.join(d, n)
            out[os.path.relpath(p, folder)] = os.path.getsize(p)
    return out


def _fix_paths(new, old):
    """Saved lists that name files in the old folder (your subtitle picks) now name the new one."""
    import json
    import re
    pat = re.compile(re.escape(json.dumps(old, ensure_ascii=False)[1:-1]), re.I)
    for name in ("subs_picked.json", "synced.json"):
        p = os.path.join(new, name)
        try:
            with open(p, encoding="utf-8") as f:
                text = f.read()
            fixed = pat.sub(lambda m: json.dumps(os.path.normcase(new) if m.group(0).islower() else new, ensure_ascii=False)[1:-1], text)
            if fixed != text:
                with open(p + ".tmp", "w", encoding="utf-8") as f:
                    f.write(fixed)
                os.replace(p + ".tmp", p)
        except OSError:
            pass


def move_data(old, new):
    """Move everything from `old` to `new` (which has no settings yet). True if `new` is ready to use.
    The old folder only goes once every file is confirmed in the new one."""
    import shutil
    if not os.path.isfile(os.path.join(old, "settings.json")):
        return True                                # nothing to bring along
    try:
        if os.path.isdir(new) and not os.listdir(new):
            os.rmdir(new)
        if not os.path.exists(new):
            os.rename(old, new)                    # same drive: instant, all or nothing
            _fix_paths(new, old)
            return True
    except OSError:
        pass
    part = new + ".moving"                         # another drive (or a file in use): copy, check, then switch
    try:
        shutil.rmtree(part, ignore_errors=True)
        shutil.copytree(old, part)
        if _files(old) != _files(part):
            raise OSError("the copy is not complete")
        if os.path.isdir(new):
            shutil.copytree(new, part, dirs_exist_ok=True)
            shutil.rmtree(new)
        os.rename(part, new)
    except OSError as e:
        print("GoodMPV: couldn't move your data, still using", old, e)
        shutil.rmtree(part, ignore_errors=True)
        return False
    _fix_paths(new, old)
    shutil.rmtree(old, ignore_errors=True)
    return True


def data_folder():
    global _data
    if _data is None:
        old = _old_folder()
        _data = os.environ.get("GOODMPV_HOME") or old
        if FROZEN and not os.environ.get("GOODMPV_HOME"):
            new = os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "data")
            if os.path.isfile(os.path.join(new, "settings.json")):
                _data = new
            elif _writable(os.path.dirname(new)) and move_data(old, new):
                _data = new
        os.makedirs(_data, exist_ok=True)
    return _data


def setup_data():
    """Call before Qt starts: its caches and our temporary files go in the data folder too."""
    import shutil
    import time
    base = data_folder()
    cache, temp = os.path.join(base, "cache"), os.path.join(base, "temp")
    os.makedirs(cache, exist_ok=True)
    os.makedirs(temp, exist_ok=True)
    os.environ["QML_DISK_CACHE_PATH"] = os.path.join(cache, "qml")
    os.environ["QSG_RHI_DISABLE_DISK_CACHE"] = "1"  # nothing was ever stored in it, but Qt made an empty folder in AppData
    os.environ["TMPDIR"] = temp                    # Python's temporary files, also in our helpers
    for n in os.listdir(temp):                     # left behind by a crash
        p = os.path.join(temp, n)
        try:
            if time.time() - os.path.getmtime(p) > 86400:
                shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
        except OSError:
            pass
    if FROZEN and os.path.basename(base) == "data" and not os.environ.get("GOODMPV_HOME"):
        local = os.path.join(os.environ.get("LOCALAPPDATA") or "", "GoodMPV")
        if os.environ.get("LOCALAPPDATA") and os.path.isdir(os.path.join(local, "cache")):
            shutil.rmtree(os.path.join(local, "cache"), ignore_errors=True)     # Qt's old cache: rebuilt by itself
            try:
                os.rmdir(local)
            except OSError:
                pass
