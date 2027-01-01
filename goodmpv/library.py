"""GoodMPV library: scans the library folder and works out what each file is.

- TV episodes:  Show.S01E02.Title..., Show 1x02, "Show - S01E02"
- Anime:        "[Group] Show - 04 [v3]", "Show - 04", or anything under a folder named Anime
- Specials:     files in a show folder with no episode number (season 0)
- Movies:       "Title (2023)", "Title.2007.1080p...", with editions (Extended, Director's Cut, IMAX...)
                and several versions of one movie grouped together.

Watch progress (resume point, watched) is kept in history.json next to the settings.
"""
from __future__ import annotations

from .console import log as _log
from .episode_code import SEASON_EPISODE as SE, release_only_prefix, titleless_episode_code
import ctypes
import hashlib
import json
import os
import re
import secrets
import stat
import threading
import time
from collections import Counter
from ctypes import wintypes

from PySide6.QtCore import Property, QObject, QStandardPaths, QTimer, Signal, Slot

VIDEO_EXT = {".mkv", ".mp4", ".avi", ".mov", ".webm", ".m4v", ".ts", ".m2ts", ".wmv", ".flv", ".mpg", ".mpeg", ".ogv"}
SKIP_DIRS = {"$recycle.bin", "system volume information", "sample", "samples", "featurettes", "extras", "trailers", ".git"}
# only skipped right at the top of a drive, for someone who picks a whole drive as their library
SKIP_TOP = {"windows", "windows.old", "program files", "program files (x86)", "programdata", "recovery", "perflogs", "$windows.~bt", "$winreagent"}
ART_NAMES = ("poster.jpg", "poster.png", "folder.jpg", "folder.png", "cover.jpg", "cover.png")


class _LibraryUnavailable(OSError):
    """The configured root became unavailable, not an empty library."""


def _online_only(attrs):
    """OneDrive and the like: the file is listed here but lives online, and reading it would download it."""
    return bool(attrs & (0x1000 | 0x40000 | 0x400000))      # OFFLINE, RECALL_ON_OPEN, RECALL_ON_DATA_ACCESS


def _gentle_disk(process=False):
    """Low disk priority for this thread (or this whole process): everything else on the PC goes first."""
    try:
        nt, k = ctypes.windll.ntdll, ctypes.windll.kernel32
        low = wintypes.ULONG(1)
        if process:
            k.GetCurrentProcess.restype = wintypes.HANDLE
            nt.NtSetInformationProcess(wintypes.HANDLE(k.GetCurrentProcess()), 33, ctypes.byref(low), 4)
        else:
            k.GetCurrentThread.restype = wintypes.HANDLE
            nt.NtSetInformationThread(wintypes.HANDLE(k.GetCurrentThread()), 22, ctypes.byref(low), 4)
    except Exception:
        pass

_QUALITY = re.compile(r"\b(2160p|1080p|720p|576p|480p|4k|uhd)\b", re.I)
_EDITIONS = [
    ("Director's Cut", r"director'?s[ ._-]?cut|\bdc\b"), ("Extended", r"\bextended\b"), ("Theatrical", r"\btheatrical\b"),
    ("Unrated", r"\bunrated\b"), ("IMAX", r"\bimax\b"), ("Final Cut", r"final[ ._-]?cut"), ("Ultimate", r"\bultimate\b"),
    ("Remastered", r"\bremaster(ed)?\b"), ("Criterion", r"\bcriterion\b"), ("Special Edition", r"special[ ._-]?edition"),
]
_JUNK = re.compile(
    r"[ ._\-\[(](2160p|1080p|720p|576p|480p|4k|uhd|bluray|blu-ray|bdrip|brrip|bdremux|web-?dl|webrip|web|hdtv|dvdrip|remux|"
    r"hdr10\+?|hdr|dv|dovi|sdr|x26[45]|h\.?26[45]|hevc|avc|vc-1|aac|ac3|e-?ac-?3|ddp?\d?|dts(-hd)?|truehd|atmos|flac|"
    r"10bit|8bit|proper|repack|internal|amzn|nf|hmax|dsnp|atvp|multi|dual[ ._-]?audio|extended|unrated|imax|"
    r"director'?s[ ._-]?cut|theatrical|remaster(ed)?|criterion|complete|stabilized)\b.*$", re.I)
_GENERIC_DIR = re.compile(r"^(new folder( \(\d+\))?|(?:season|s)[ ._-]?\d+|specials?|extras?|movies?|films?|tv(?: ?shows?)?|shows|series|anime|"
                          r"downloads?|videos?|torrents?|complete|disc ?\d+|cd ?\d+)$", re.I)

XE = re.compile(r"(?:^|[ ._\-\[(])(\d{1,2})x(\d{2,3})(?=$|[ ._\-\])])")
PAREN_SE = re.compile(r"(?:^|[ ._\-\[])[Ss](\d{1,2})[ ._-]*\((\d{1,3})(?:\)|(?=$))(?=$|[ ._\-\])])")
ANIME_EP = re.compile(r"\s-\s(?:E|Ep|EP)?(\d{1,4})(?:v\d)?(?=\s|$|\[|\(|\.)")
BARE_EP = re.compile(r"(?:^|[ ._\-\[(])(?:E|Ep|Episode|#)[ ._]?(\d{1,4})(?:v\d)?(?=$|[ ._\-\])\[(])", re.I)
TAIL_EP = re.compile(r"[ ._\-](\d{1,4})(?:v\d)?(?:[ ._\-]*(?:[\[(][^\])]*[\])]|(?i:\d{3,4}p|4k|uhd|hdr\d*|dv|x26[45]|h\.?26[45]|hevc|avc|web-?dl|web-?rip|web|blu-?ray|bdrip|aac|flac|10bit)))*$")   # "Show 9 [1080p]"
GROUP = re.compile(r"^\[([^\]]+)\]\s*")
YEAR = re.compile(r"(?:^|[ ._(\[])((?:19|20)\d{2})(?=$|[ ._)\]])")


def _clean(s):
    s = re.sub(r"\[[^\]]*\]|\{[^}]*\}", " ", s)
    s = _JUNK.sub("", s)
    s = re.sub(r"[._]+", " ", s)
    s = re.sub(r"\s*\(\s*\)\s*", " ", s)
    return re.sub(r"\s+", " ", s).strip(" -–()[]")


def _key(title):
    return re.sub(r"[^a-z0-9]+", "", title.lower().replace("&", "and"))


_ROMAN = re.compile(r"(?i)^(ii|iii|iv|vi|vii|viii|ix|xi|xii)$")


def _title_case(s):
    if s and (s.islower() or s.isupper()):
        s = " ".join(w.capitalize() if len(w) > 2 or i == 0 else w for i, w in enumerate(s.lower().split()))
    # sequel numbers stay upper case: "Edgerunners ii" -> "Edgerunners II"
    return " ".join(w.upper() if _ROMAN.match(w) else w for w in s.split(" ")) if s else s


def parse(path, root="", meta=None):
    """Work out what one file is. Returns a dict with kind 'episode' or 'movie'.

    `meta` is what the file says about itself (metatags.read): its own title, and for TV
    files the show, season and episode. That wins over the file name wherever it is there;
    the name (and the folders) fill in the rest."""
    info = _parse_name(path, root)
    name = _meta_name(meta or {})
    if not name:
        return info
    m = _parse_name(path, root, name)
    if m.get("ambiguousEpisodeCode"):
        return info
    out = dict(info)
    out["fromMeta"] = True
    if m["kind"] == "episode" and (SE.search(name) or XE.search(name) or m.get("show") not in (None, "", "Unknown")):
        show = m["show"] if m.get("show") not in ("", "Unknown") else info.get("show", "Unknown")
        out.pop("ambiguousEpisodeCode", None)
        out.update(kind="episode", season=m["season"], episode=m["episode"], show=show,
                   epTitle=m.get("epTitle") or info.get("epTitle", ""),
                   category=info["category"] if info["kind"] == "episode" else m["category"])
        y = m.get("year") or info.get("year") or meta.get("year")
        if str(y).isdigit() and 1930 <= int(y) <= 2030:
            out["year"] = int(y)
        if _key(out["epTitle"]) == _key(out["show"]):
            out["epTitle"] = ""
    elif info["kind"] == "episode":
        # the file's title is just the episode's name
        t = _clean(name)
        if t and _key(t) != _key(info["show"]) and not re.fullmatch(r"(episode|ep|e)?\s*\d+", t, re.I):
            out["epTitle"] = t
    elif info["kind"] == "movie":
        out["title"] = m.get("title") or info["title"]
        out["year"] = m.get("year") or info.get("year") or 0
        if meta.get("year", "").isdigit() and not out["year"]:
            out["year"] = int(meta["year"])
        eds = [e for e in (info.get("edition") or "").split(" · ") + (m.get("edition") or "").split(" · ") if e]
        out["edition"] = " · ".join(dict.fromkeys(eds))
    else:
        return info
    return out


def _meta_name(meta):
    """The file's own title as a name the parser understands ("Show S01E02 Title", "Movie (2010)")."""
    t = (meta.get("title") or "").strip()
    t = re.sub(r"\.(nfo|mkv|mp4|m4v|avi|mov)$", "", t, flags=re.I)
    # "Boardwalk.Empire.Season.2.Episode.01.21" -> "Boardwalk.Empire S02E01 21"
    t = re.sub(r"[ ._-]*\bseason[ ._-]*(\d{1,2})[ ._-]*(?:episode|ep)[ ._-]*(\d{1,3})\b",
               lambda m: f" S{int(m.group(1)):02d}E{int(m.group(2)):02d} ", t, flags=re.I).strip()
    show, se, ep = (meta.get("show") or "").strip(), meta.get("season", ""), meta.get("episode", "")
    if show and str(ep).isdigit() and not (SE.search(t) or XE.search(t)):
        code = f"S{int(se):02d}E{int(ep):02d}" if str(se).isdigit() else f"S01E{int(ep):02d}"
        t = f"{show} {code} {t}".strip() if _key(t) != _key(show) else f"{show} {code}"
    if t and meta.get("year", "").isdigit() and not (SE.search(t) or XE.search(t)) and not YEAR.search(t):
        t = f"{t} ({meta['year']})"
    return t


def _parse_name(path, root="", name=None):
    """parse() from the file name alone (or from `name`, the file's own title, in its place)."""
    name = name or os.path.splitext(os.path.basename(path))[0]
    rel = os.path.relpath(os.path.dirname(path), root) if root else os.path.dirname(path)
    parts = [p for p in re.split(r"[\\/]", rel) if p not in ("", ".")]
    in_anime = any("anime" in p.lower() for p in parts)
    in_movies = any(re.fullmatch(r"movies?|films?", p, re.I) for p in parts)
    group = GROUP.match(name)
    info = {"path": path, "file": os.path.basename(path)}
    q = _QUALITY.search(name)
    info["quality"] = q.group(1).lower().replace("4k", "2160p").replace("uhd", "2160p") if q else ""
    hdr = re.search(r"\b(dv|dovi|dolby[ ._]?vision)\b", name, re.I) and "Dolby Vision" or (re.search(r"\bhdr", name, re.I) and "HDR") or ""
    info["hdr"] = hdr
    info["remux"] = bool(re.search(r"\bremux\b", name, re.I))

    codes = tuple(SE.finditer(name))
    if len(codes) > 1:
        # Do not guess which of two independent explicit season/episode codes
        # identifies this file or permit an automatic provider lookup.
        info.update(kind="episode", season=-1, episode=0, epTitle="", show="Unknown",
                    category="anime" if (in_anime or group) else "tv", ambiguousEpisodeCode=True)
        return info
    m = codes[0] if codes else XE.search(name)
    if not m and not in_movies and not (root and re.fullmatch(r"movies?|films?", os.path.basename(os.path.normpath(root)), re.I)):
        # "S1 (23)" (often a generic download name) can identify an episode only
        # if the name or folders identify the show. Do not invent a movie from it.
        pm = PAREN_SE.search(name)
        if pm and (_clean(name[:pm.start()]) or _show_from_dirs(parts)):
            m = pm
    if m:
        season, ep = int(m.group(1)), int(m.group(2))
        prefix = name[:m.start()]
        show = "" if m.re is SE and release_only_prefix(prefix) else _clean(prefix)
        after = name[m.end():]
        epname = "" if m.re is SE and release_only_prefix(after) else _clean(after)
        info.update(kind="episode", season=season, episode=ep, epTitle=epname if not YEAR.fullmatch(epname or "x") else "")
    else:
        am = ANIME_EP.search(GROUP.sub("", name)) if (group or in_anime) else None
        if am:
            base = GROUP.sub("", name)
            show = _clean(base[:am.start()])
            info.update(kind="episode", season=1, episode=int(am.group(1)), epTitle=_clean(base[am.end():]))
        elif (BARE_EP.search(GROUP.sub("", name)) or (_season_dir(parts) and not re.match(r"(?i)^(?:e|ep|episode)?[ ._-]?\d{1,3}(?:[ ._-]|$)", name) and TAIL_EP.search(GROUP.sub("", name)))) and \
                _clean(GROUP.sub("", name)[:(BARE_EP.search(GROUP.sub("", name)) or TAIL_EP.search(GROUP.sub("", name))).start()]):
            # "Show ii E09" / "Show #9" / "Show 9" (that one only in a season folder): no season in
            # the name -> the folder's ("Show S02", "Season 2"), else 1
            base = GROUP.sub("", name)
            bm = BARE_EP.search(base) or TAIL_EP.search(base)
            show = _clean(base[:bm.start()])
            fs = next((int(m.group(1)) for m in (re.search(r"(?:^|[ ._-])(?:s|season)[ ._-]?(\d{1,2})$", p.strip(), re.I) for p in reversed(parts)) if m), 1)
            info.update(kind="episode", season=fs, episode=int(bm.group(1)), epTitle=_clean(base[bm.end():]))
        else:
            show = ""
            info["kind"] = "movie"
            # "01 Title.mkv" inside a season folder (Show/S01, Show/Season 1): numbered episode
            sm = next((re.fullmatch(r"(?:season|s)[ ._-]?(\d{1,2})", p.strip(), re.I) for p in reversed(parts)
                       if re.fullmatch(r"(?:season|s)[ ._-]?(\d{1,2})", p.strip(), re.I)), None)
            nm = re.match(r"^(?:e|ep|episode)?[ ._-]?(\d{1,3})(?:[ ._-]+(.*))?$", name, re.I)
            if sm and nm:
                info.update(kind="episode", season=int(sm.group(1)), episode=int(nm.group(1)), epTitle=_clean(nm.group(2) or ""))

    if info["kind"] == "episode":
        if not show:
            show = _show_from_dirs(parts)
        ym = re.search(r"[ (]+((?:19|20)\d{2})\)?$", show)       # "The Grand Tour 2016" -> "The Grand Tour"
        if ym and 1930 <= int(ym.group(1)) <= 2030:              # (but keep "Blade Runner 2099")
            info["year"] = int(ym.group(1))
            show = show[:ym.start()].strip()
        info["show"] = _title_case(show) or "Unknown"
        info["category"] = "anime" if (in_anime or group) else "tv"
        return info

    # movie, or a special that lives in a show folder
    y = None
    for y_m in YEAR.finditer(name):
        if y_m.start() > 0 and 1930 <= int(y_m.group(1)) <= 2030:
            y = y_m
    title = _clean(name[:y.start()]) if y else _clean(name)
    info["year"] = int(y.group(1)) if y else 0
    info["title"] = _title_case(title) or name
    eds = [label for label, rx in _EDITIONS if re.search(rx, name, re.I)]
    info["edition"] = " · ".join(eds)
    info["category"] = "movie"
    if in_anime and not in_movies and not y:
        # e.g. "Initial D - Battle Stage" inside an anime show folder: a special of that show
        info.update(kind="special", category="anime", show=_title_case(_show_from_dirs(parts) or title.split(" - ")[0]),
                    epTitle=title.split(" - ", 1)[-1] if " - " in title else title)
    return info


def _season_dir(parts):
    return any(re.search(r"(?:^|[ ._-])(?:s|season)[ ._-]?(\d{1,2})$", p.strip(), re.I) for p in parts)


def _show_from_dirs(parts):
    for p in reversed(parts):
        if not _GENERIC_DIR.match(p.strip()):
            return _clean(p)
    return ""


def _len(sec):
    sec = int(max(0, sec or 0))
    if not sec:
        return ""
    h, m = sec // 3600, round(sec % 3600 / 60)
    if m == 60:
        h, m = h + 1, 0
    return f"{h} h {m} min" if h else f"{max(1, m)} min"


def _q(it):
    return " · ".join(b for b in (it.get("quality") or "", it.get("hdr") or "") if b)


def _posterColor(key):
    h = int(hashlib.md5(key.encode()).hexdigest()[:6], 16)
    palettes = [("#1F3A5F", "#F59A23"), ("#3B1F2B", "#E5484D"), ("#1E3B33", "#3DD68C"), ("#2B2350", "#B48CFF"),
                ("#3A2A14", "#FFB347"), ("#16333F", "#4DA3FF"), ("#3D1F1F", "#FF7A59"), ("#26303A", "#9EE7FF")]
    return palettes[h % len(palettes)]


def _find_art(folder):
    for n in ART_NAMES:
        p = os.path.join(folder, n)
        if os.path.isfile(p):
            return "file:///" + p.replace("\\", "/")
    return ""


def make_thumb(video, out, at="25%", height=540, info=None):
    """make_thumb_here in a separate, lowest-priority process: decoding 4K frames and
    trimming black bars is heavy, and in-process it would stutter playback and freeze the UI."""
    import subprocess
    import sys
    from .paths import HERE as here, helper
    try:
        if _online_only(os.stat(video).st_file_attributes):
            return False
        r = subprocess.run(helper("goodmpv.library", "--thumb", video, out, at, str(height)),
                           cwd=here, capture_output=True, text=True, timeout=180,
                           creationflags=0x08000000 | 0x00000040)      # no window, idle priority
        d = json.loads((r.stdout or "").strip().splitlines()[-1])
    except Exception as e:
        print("GoodMPV: thumbnail failed for", video, e)
        return False
    if info is not None and d.get("dur"):
        info["dur"] = d["dur"]
    return bool(d.get("ok"))


def make_thumb_here(video, out, at="25%", height=540, info=None):
    """Try a couple of spots until the frame isn't too dark. `info` (a dict) gets the duration."""
    ok = False
    for spot in (at, "40%", "60%"):
        ok, light = _grab(video, out, spot, height, info)
        if ok and light >= 45:
            return True
    return ok


def _grab(video, out, at, height=540, info=None):
    """Grab one frame with a hidden mpv, trim black bars, save as JPEG. Returns True on success."""
    import tempfile
    import mpv
    from PySide6.QtGui import QImage
    tmp = tempfile.mkdtemp(prefix="goodmpv-thumb-")
    try:
        m = mpv.MPV(vo="image", vo_image_outdir=tmp, vo_image_format="png", frames="1", start=at, audio="no", sub="no",
                    hwdec="no", vf=f"scale=-2:{height}", idle="no", input_default_bindings="no", ytdl="no", tone_mapping="auto",
                    # one frame: the nearest keyframe will do, and more decoding threads only cost memory
                    # (a 4K film took 1 GB and five cores this way)
                    hr_seek="no", vd_lavc_threads="2", zimg_threads="1", cache="no", demuxer_max_bytes="16MiB", demuxer_readahead_secs="0")
        try:
            if info is not None:
                m.observe_property("duration", lambda _n, v: info.__setitem__("dur", v) if v else None)
            m.play(video)
            m.wait_for_playback(timeout=60)
        finally:
            m.terminate()
        files = os.listdir(tmp)
        if not files:
            return False, 0
        img = QImage(os.path.join(tmp, files[0]))
        if img.isNull():
            return False, 0
        w, h = img.width(), img.height()

        def dark_row(y):
            return all(QImage.pixelColor(img, x, y).lightness() < 24 for x in range(0, w, max(1, w // 24)))
        top, bot = 0, h - 1
        while top < h // 3 and dark_row(top):
            top += 1
        while bot > h * 2 // 3 and dark_row(bot):
            bot -= 1
        img = img.copy(0, top, w, bot - top + 1)
        sm = img.scaled(16, 16)
        light = sum(sm.pixelColor(x, y).lightness() for x in range(16) for y in range(16)) / 256
        # write under another name first: the library may be reading this picture right now
        ok = img.save(out + ".part", "JPG", 88)
        if ok:
            os.replace(out + ".part", out)
        return ok, light
    except Exception as e:
        print("GoodMPV: thumbnail failed for", video, e)
        return False, 0
    finally:
        for f in os.listdir(tmp):
            os.remove(os.path.join(tmp, f))
        os.rmdir(tmp)


# ---------------------------------------------------------------------- Recycle Bin
class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
                ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL), ("hNameMappings", ctypes.c_void_p),
                ("lpszProgressTitle", wintypes.LPCWSTR)]


def recycle(paths):
    """Move files to the Recycle Bin (never a permanent delete). Returns True on success."""
    paths = [os.path.abspath(p) for p in paths if os.path.exists(p)]
    if not paths:
        return True
    FO_DELETE, FOF_ALLOWUNDO, FOF_NOCONFIRMATION, FOF_SILENT, FOF_NOERRORUI = 3, 0x40, 0x10, 0x4, 0x400
    op = _SHFILEOPSTRUCTW(None, FO_DELETE, "\0".join(paths) + "\0\0", None,
                          FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI, False, None, None)
    res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    return res == 0 and not op.fAnyOperationsAborted


SUB_EXT = (".srt", ".ass", ".ssa", ".vtt", ".sub", ".idx", ".sup")
# what can be left in a folder once its videos are gone, without the folder being worth keeping
LEFTOVER_EXT = SUB_EXT + (".nfo", ".txt", ".jpg", ".jpeg", ".png", ".webp", ".sfv", ".md5", ".url", ".nzb", ".torrent")


def companions(paths, root, extra_dirs=()):
    """What goes to the Recycle Bin along with these videos: their subtitle files (same name,
    any language: "Show S01E01.ar.srt"), and folders that are left with only leftovers in them
    (never the library folder itself). Returns (files, folders)."""
    gone = {os.path.normcase(os.path.abspath(p)) for p in paths}
    files = []
    for p in paths:
        folder, name = os.path.split(os.path.abspath(p))
        base = os.path.splitext(name)[0].lower()
        for d in (folder,) + tuple(extra_dirs):
            try:
                names = os.listdir(d)
            except OSError:
                continue
            for n in names:
                low = n.lower()
                if low.endswith(SUB_EXT) and (low.startswith(base + ".") or os.path.splitext(low)[0] == base):
                    f = os.path.join(d, n)
                    if os.path.normcase(f) not in gone:
                        files.append(f)
                        gone.add(os.path.normcase(f))
    rootn = os.path.normcase(os.path.abspath(root)) if root else ""

    def leftover_only(d, removing):
        try:
            entries = list(os.scandir(d))
        except OSError:
            return False
        for e in entries:
            fp = os.path.normcase(os.path.abspath(e.path))
            if fp in removing:
                continue
            if e.is_dir(follow_symlinks=False):
                if not leftover_only(e.path, removing):
                    return False
            elif not e.name.lower().endswith(LEFTOVER_EXT):
                return False
        return True

    folders = []
    if rootn:
        seen = set()
        for p in paths:
            d = os.path.dirname(os.path.abspath(p))
            while True:
                dn = os.path.normcase(d)
                if dn == rootn or not dn.startswith(rootn + os.sep) or dn in seen:
                    break
                if not leftover_only(d, gone | {os.path.normcase(x) for x in folders}):
                    break
                seen.add(dn)
                folders.append(d)
                d = os.path.dirname(d)
    # a folder that goes takes its files with it
    folders = [f for f in folders if not any(os.path.normcase(f).startswith(os.path.normcase(o) + os.sep) for o in folders)]
    files = [f for f in files if not any(os.path.normcase(f).startswith(os.path.normcase(o) + os.sep) for o in folders)]
    return files, folders


# ---------------------------------------------------------------------- library object
class Library(QObject):
    changed = Signal()
    scanningChanged = Signal()
    historyChanged = Signal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self._settings = settings
        self._items = {"movies": [], "tv": [], "anime": []}
        self._byPath = {}           # recognized media only, safe for providers
        self._allParsed = {}        # includes unclassified files for cache, scope and rename
        self._parsedByKey = {}
        self._movieTitles = Counter()
        self._movieIdentities = Counter()
        self._pendingRenamePaths = frozenset()
        self._unresolvedVideos = []
        self._renameIgnored = self._readRenameJson("rename-ignored.json")
        self._ignoredPaths = frozenset()
        self._ignoredVideos = []
        self._refreshIgnored()
        review_state = self._readRenameJson("rename-review-state.json").get("state")
        # Only an actual new setup (or a new setup awaiting its still
        # incomplete first scan) is eligible for unsolicited review.
        self._renameReviewState = review_state
        self._renameReviewEligible = (review_state == "awaiting" or
                                      (review_state != "done" and settings.get("firstRun") is True))
        self._renameReviewInitialRoot = ""
        self._renameReviewPending = False
        self._posterAllowed = frozenset()
        self._pendingPosterFiles = frozenset()
        self._renameCandidates = []
        self._renamePreview = None
        self._renameUndo = None
        self._renameScope = None
        self._renameBusy = False
        self._renameRecovery = None
        self._renamedOldPaths = set()
        self._renameNames = self._readRenameJson("rename-names.json")
        self._renameIdentified = self._readRenameJson("rename-identities.json")
        # Manual Simkl identity is scoped to a local show folder/title/year,
        # never to a global title string or a particular release filename.
        self._providerPicks = self._readRenameJson("provider-identities.json")
        self._providerResolved = {}
        self._legacyHydrated = {}
        self._providerScopes = {}
        self._legacyScopes = {}
        self._groupByPath = {}
        self._noAuto = set()
        self._sure = {}
        self._ctimes = {}
        self._scanning = False
        self._lastFound = -1
        self._newCount = 0
        self._scanned = False
        self._scanState = "idle"
        self._scanFailure = ""
        self.histPath = os.path.join(settings.folder, "history.json")
        try:
            with open(self.histPath, encoding="utf-8") as f:
                self._hist = json.load(f)
        except (OSError, ValueError):
            self._hist = {}
        self._histDirty = False
        # With hundreds of titles, rebuilding the library list is the expensive part, and several
        # parts of the page ask for it after every change: build it once per change and share it.
        self._memo = {}
        self._artDirs = {}            # folder -> poster.jpg / folder.jpg in it ("" if none)
        self._dirFiles = {}           # thumbs / posters folder -> set of file names in it
        self.changed.connect(self._forget)
        self._soonT = QTimer(self); self._soonT.setSingleShot(True); self._soonT.setInterval(1500)
        self._soonT.timeout.connect(self.changed.emit)
        self._scanDone.connect(self._onScanDone)
        self._progress.connect(self._onProgress)
        self.scanningChanged.connect(self.scanTextChanged)
        self.progressChanged.connect(self.scanTextChanged)
        settings.valueChanged.connect(self._onSetting)

    watchedNow = Signal(str)     # a file just crossed the "counts as watched" point

    @Slot()
    def _forget(self):
        self._memo = {}

    def _soon(self):
        """A batch of pictures arrived: refresh the page at most every 1.5 s, not per picture."""
        self._dirFiles = {}
        # (every 4 s while a whole library is being fetched: redrawing the page is work too)
        self._soonT.setInterval(4000 if self._postersBusy or self._thumbsBusy else 1500)
        if not self._soonT.isActive():
            self._soonT.start()

    def _has(self, path):
        """os.path.isfile, from memory for GoodMPV's own picture folders (thousands of checks per refresh)."""
        d, n = os.path.split(path)
        if d not in (os.path.join(self._settings.folder, "thumbs"), os.path.join(self._settings.folder, "posters")):
            return os.path.isfile(path)
        names = self._dirFiles.get(d)
        if names is None:
            try:
                names = set(os.listdir(d))
            except OSError:
                names = set()
            self._dirFiles[d] = names
        return n in names

    def _folderArt(self, folder):
        a = self._artDirs.get(folder)
        if a is None:
            a = self._artDirs[folder] = _find_art(folder)
        return a

    @Slot(str, "QVariant")
    def _onSetting(self, key, value):
        if key == "secOrder":
            self.changed.emit()
        elif key == "libPath":
            # A folder changed during setup invalidates the previous
            # completed-scan evidence and any not-yet-displayed prompt.
            self._renameReviewInitialRoot = ""
            self.dismissRenameReview()
            self._renamePreview = None
            self._renameUndo = None
            self.renameUndoChanged.emit()
            self.scan()
        elif key == "firstRun" and not value:       # setup is finished: now the pictures can start
            if self._renameReviewEligible and not self._renameReviewInitialRoot:
                self._persistRenameReviewState("awaiting")
            self._maybeOfferRenameReview()
            self.startPosters()
            self._startThumbs()

    playing = staticmethod(lambda: False)           # set in main: is a video open?
    _frameLock = threading.Lock()

    def _frame(self, *a):
        """make_thumb, one at a time in the whole app, and never while a video is open."""
        with self._frameLock:
            while self.playing():
                time.sleep(1)
            if not os.path.isfile(a[0]):
                return False
            return make_thumb(*a)

    _scanDone = Signal(object, int)

    # ---- how far the scan is: (videos read, videos found, what is being looked at)
    progressChanged = Signal()
    _progress = Signal(int, int, str)
    _prog = (0, 0, "")

    @Slot(int, int, str)
    def _onProgress(self, done, total, what):
        self._prog = (done, total, what)
        self.progressChanged.emit()

    scanDone = Property(int, lambda self: self._prog[0], notify=progressChanged)
    scanFound = Property(int, lambda self: self._prog[1], notify=progressChanged)
    scanItem = Property(str, lambda self: self._prog[2], notify=progressChanged)
    # 0..1, or -1 while it is still looking for videos and can't know how many there are
    scanFraction = Property(float, lambda self: self._prog[0] / self._prog[1] if self._prog[1] and self._prog[0] >= 0 else -1.0, notify=progressChanged)

    # ------------------------------------------------------------ scanning
    def _isScanning(self): return self._scanning
    scanning = Property(bool, _isScanning, notify=scanningChanged)
    scanState = Property(str, lambda self: self._scanState, notify=scanningChanged)

    def _scanText(self):
        if self._scanning:
            f = self.scanFraction
            return "Scanning " + os.path.basename(self.root().rstrip("\\/")) + (f" · {int(f * 100)}%" if f >= 0 else "…")
        if not self.root():
            return "No library folder"
        if self._scanState == "offline":
            return "Folder unavailable" + (" · cached library kept" if self._scanned else "")
        if self._scanState == "error":
            return "Couldn't finish scan" + (" · previous library kept" if self._scanned else "")
        if self._scanState == "cached":
            return "Cached library"
        if self._scanState != "ready":
            return "Waiting to scan"
        if self._newCount > 0:
            return f"Up to date · {self._newCount} new"
        return "Up to date" + (" · nothing new" if self._scanned and self._lastFound >= 0 and self._newCount == 0 and self._manual else "")
    scanTextChanged = Signal()
    scanText = Property(str, _scanText, notify=scanTextChanged)
    _manual = False

    def root(self):
        return str(self._settings.get("libPath") or "")

    def folderUnavailable(self, root):
        """A confirmed missing watched root does not mean its videos were deleted."""
        if root and root == self.root() and not self._scanning and self._scanState != "offline":
            self._scanState = "offline"
            self.scanningChanged.emit()
            _log("library", "Library folder unavailable; keeping the last scan.", "warn")

    @Slot()
    def rescan(self):
        self._manual = True
        self.scan()

    @Slot()
    def scan(self):
        self._beginScan()

    def _beginScan(self, folder=None):
        root = self.root()
        if self._scanning:
            if root != self._scanRoot:              # another folder was picked: stop this one, then start that
                self._scanAgain = True
            return
        self._renameScope = folder
        self._scanning = True
        self._scanState = "scanning"
        self._scanFailure = ""
        self._scanAgain = False
        self._scanRoot = root
        self._prog = (-1, 0, "")
        self.progressChanged.emit()
        self.scanningChanged.emit()
        self._scanT0 = time.time()
        _log("library", "Rescanning selected folder" if folder else "Scanning the library folder")
        threading.Thread(target=self._scanThread, args=(root, folder), daemon=True).start()

    # ------------------------------------------------------------ cache + thumbnails
    def _cachePath(self):
        return os.path.join(self._settings.folder, "library.json")

    def _saveCache(self, parsed, root=None, art=None):
        try:
            with open(self._cachePath() + ".tmp", "w", encoding="utf-8") as f:
                json.dump({"root": root or self.root(), "items": parsed, "art": dict(self._artDirs if art is None else art)}, f)
            os.replace(self._cachePath() + ".tmp", self._cachePath())
        except OSError:
            pass

    def loadCache(self):
        """Show the last scan straight away while a fresh scan runs."""
        try:
            with open(self._cachePath(), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return False
        if not isinstance(data, dict) or data.get("root") != self.root() or not isinstance(data.get("items"), list):
            return False
        art = data.get("art")
        self._artDirs = dict(art) if isinstance(art, dict) else {}
        try:
            self._build(data["items"])
        except (KeyError, TypeError, ValueError, AttributeError):
            # A damaged cache should lead to the normal startup scan, not a
            # failed launch or partially installed stale list.
            self._artDirs = {}
            self._build([])
            _log("library", "Saved library cache could not be read; refreshing it.", "warn")
            return False
        self._lastRoot = self.root()
        # A pre-existing cache is not a first successful live scan. A
        # persisted awaiting state is different: setup was started by this
        # version and deliberately waits for its first complete live scan.
        if self._renameReviewState != "awaiting":
            self._renameReviewEligible = False
        self._scanned = True
        self._scanState = "cached"
        self.scanningChanged.emit()
        self.changed.emit()
        # Startup immediately scans the configured folder. Defer new thumbnail
        # or poster work until a complete scan confirms that it is available.
        return True

    # ---- per-file extras: episode stills and lengths (thumbs/meta.json)
    _meta = None
    _metaDirty = False

    def _metaGet(self, path):
        if self._meta is None:
            try:
                with open(os.path.join(self._settings.folder, "thumbs", "meta.json"), encoding="utf-8") as f:
                    self._meta = json.load(f)
            except (OSError, ValueError):
                self._meta = {}
        return self._meta.get(os.path.normcase(path), {})

    def _metaSave(self):
        if self._meta is None or not self._metaDirty:
            return
        # Clear before snapshotting so a worker changing metadata during the save
        # can mark it dirty again rather than losing that notification.
        self._metaDirty = False
        try:
            os.makedirs(os.path.join(self._settings.folder, "thumbs"), exist_ok=True)
            p = os.path.join(self._settings.folder, "thumbs", "meta.json")
            with open(p + ".tmp", "w", encoding="utf-8") as f:
                json.dump(dict(self._meta), f)
            os.replace(p + ".tmp", p)
        except OSError:
            self._metaDirty = True
            raise

    def stillFor(self, video):
        d = os.path.join(self._settings.folder, "thumbs")
        return os.path.join(d, "s_" + hashlib.md5(os.path.normcase(video).encode("utf-8")).hexdigest() + ".jpg")

    _stillsBusy = False
    _stillDone = Signal()

    @Slot(str)
    def wantStills(self, item_id):
        """Make the small episode/version pictures (and learn lengths) for one show or movie page."""
        x = self._find(item_id)
        if not x or self._stillsBusy:
            return
        files = x["eps"] if "eps" in x else x["versions"]
        jobs = [f["path"] for f in files if not self._has(self.stillFor(f["path"])) or not self._metaGet(f["path"]).get("dur")]
        if not jobs:
            return
        self._metaGet("")                       # load
        self._stillsBusy = True
        os.makedirs(os.path.join(self._settings.folder, "thumbs"), exist_ok=True)
        if not getattr(self, "_stillConnected", False):
            self._stillDone.connect(self._onStill)
            self._stillConnected = True

        def work():
            for i, v in enumerate(jobs):
                info = {}
                self._frame(v, self.stillFor(v), "20%", 180, info)
                if info.get("dur"):
                    self._meta[os.path.normcase(v)] = {"dur": round(float(info["dur"]), 1)}
                    self._metaDirty = True
                if i % 2 == 1 or i == len(jobs) - 1:
                    self._stillDone.emit()
            self._stillsBusy = False
            self._stillDone.emit()
        threading.Thread(target=work, daemon=True).start()

    @Slot()
    def _onStill(self):
        self._metaSave()
        self._dirFiles = {}
        self.changed.emit()          # the show page is waiting for these: show them now

    def _dur(self, path):
        return self._h(path).get("dur") or self._metaGet(path).get("dur") or 0

    _ctimes = {}

    def _added(self, path):
        t = self._ctimes.get(path)
        if t is None:
            try:
                t = os.path.getctime(path)
            except OSError:
                t = 0
            self._ctimes[path] = t
        return t

    # ------------------------------------------------------------ official posters
    posterSource = None            # set in main: (kind, title, year) -> image URL or None (Simkl, else posters.py)
    _postersBusy = False
    _posterDone = Signal()

    def _prunePictures(self):
        """Pictures of files that are gone (deleted here or in Explorer): removed from GoodMPV's own
        thumbs and posters folders. Never while the library folder can't be reached (a drive that
        isn't plugged in would look empty), and never with nothing found."""
        root = self.root()
        if not root or not os.path.isdir(root) or not self._byPath:
            return
        keep = set()
        for pth in self._allParsed:
            keep.add(os.path.basename(self.thumbFor(pth)))
            keep.add(os.path.basename(self.stillFor(pth)))
        for lst in self._items.values():
            for x in lst:
                try:
                    keep.add(os.path.basename(self.posterFor(x)))
                except (KeyError, TypeError):
                    pass
        gone = 0
        # Preserve existing generated art for a reversibly ignored exact
        # identity; no fetch is necessary when the item is restored.
        keep.update(record.get("poster", "") for record in self._renameIgnored.values()
                    if isinstance(record, dict) and isinstance(record.get("poster"), str)
                    and re.fullmatch(r"[0-9a-f]{32}\.jpg", record["poster"]))
        for sub in ("thumbs", "posters"):
            d = os.path.join(self._settings.folder, sub)
            if not self._safePictureCache(d):
                continue
            try:
                names = os.listdir(d)
            except OSError:
                continue
            for n in names:
                if n.endswith(".jpg") and n not in keep:
                    try:
                        os.remove(os.path.join(d, n))
                        gone += 1
                    except OSError:
                        pass
        if gone:
            self._dirFiles = {}
            print("GoodMPV: removed", gone, "pictures of files no longer in the library")

    @staticmethod
    def _safePictureCache(folder):
        """Generated-art cleanup never follows a redirected cache directory."""
        try:
            st = os.lstat(folder)
            return (stat.S_ISDIR(st.st_mode)
                    and not getattr(st, "st_file_attributes", 0) & 0x400
                    and os.path.normcase(os.path.realpath(folder)) == os.path.normcase(os.path.abspath(folder)))
        except OSError:
            return False

    def _prunePendingPosters(self):
        """Only discard generated posters/miss/retry markers for now-unidentified
        numeric episodes, never local media, local folder art or watch state."""
        if not self._pendingPosterFiles:
            return
        removed = 0
        self._metaGet("")
        safe_cache = self._safePictureCache(os.path.join(self._settings.folder, "posters"))
        ignored_posters = {r.get("poster") for r in self._renameIgnored.values()
                           if isinstance(r, dict) and isinstance(r.get("poster"), str)}
        for path in self._pendingPosterFiles - self._posterAllowed:
            if os.path.basename(path) in ignored_posters:
                continue
            # This filename was derived by posterFor, inside our private cache.
            try:
                if safe_cache:
                    st = os.lstat(path)
                    if stat.S_ISREG(st.st_mode) and not getattr(st, "st_file_attributes", 0) & 0x400:
                        os.remove(path)
                        removed += 1
            except OSError:
                pass
            for prefix in ("posterMiss:", "posterRetry:"):
                if self._meta.pop(prefix + path, None) is not None:
                    self._metaDirty = True
        try:
            self._metaSave()
        except OSError:
            pass
        if removed:
            self._dirFiles = {}
            _log("library", f"Removed {removed} stale generated posters for unrecognized episode filenames.")

    def posterFor(self, x):
        from .posters import exact_identity
        identity = exact_identity(x.get("providerIdentity"))
        if identity:
            kind, sid, year = identity
            # Distinct exact provider identity, not a shared title alias.
            key = f"simkl|{kind}|{sid}|{year or ''}"
        else:
            # Library now retains show years. Reuse all old unpicked show
            # posters except explicit same-title year-disambiguated groups.
            year = x.get("year") if x.get("category") == "movie" or "versions" in x or ":year:" in str(x.get("id") or "") else 0
            key = f"{x.get('category', '')}|{x['title'].lower()}|{year or ''}"
        return os.path.join(self._settings.folder, "posters", hashlib.md5(key.encode("utf-8")).hexdigest() + ".jpg")

    def refreshPosterIdentities(self):
        """Invalidate the changed card's art key without deleting other posters.

        An old request might still finish, but it can only write its old
        identity path. The new card will never display that result.
        """
        self._posterAllowed = frozenset(self.posterFor(x) for lst in self._items.values() for x in lst)
        self._dirFiles = {}
        self._memo = {}
        self.startPosters()

    @Slot()
    def startPosters(self):
        """Download missing official posters in the background, one at a time."""
        if not self.posterSource or not self._settings.get("posters") or self._settings.get("firstRun"):
            return
        if self._postersBusy:
            # A manual re-match during existing work needs another pass.
            self._postersAgain = True
            return
        from .posters import exact_identity
        self._postersAgain = False
        self._metaGet("")
        now = time.time()
        jobs, seen = [], set()
        for lst in self._items.values():
            for x in lst:
                out = self.posterFor(x)
                exact = exact_identity(x.get("providerIdentity"))
                if out in seen or (not exact and self._folderArt(x["folder"])) or self._has(out):
                    continue
                miss = self._meta.get("posterMiss:" + out, {}).get("miss", 0)
                if now - miss < 7 * 86400:                 # no provider had a poster last week: don't ask every start
                    continue
                retry = self._meta.get("posterRetry:" + out, {}).get("retry", 0)
                if now - retry < 15 * 60:                  # temporary error: do not retry on every immediate refresh
                    continue
                seen.add(out)
                kind = "movie" if "versions" in x else ("anime" if x.get("category") == "anime" else "tv")
                identity = {"kind": exact[0], "id": exact[1], "year": exact[2]} if exact else None
                jobs.append((kind, x["title"], x.get("year") or 0, out, identity))
        if not jobs:
            return
        self._postersBusy = True
        os.makedirs(os.path.join(self._settings.folder, "posters"), exist_ok=True)
        if not getattr(self, "_posterConnected", False):
            self._posterDone.connect(self._onPoster)
            self._posterConnected = True
        src = self.posterSource

        # three at a time: a library of hundreds of titles fills in within a few minutes
        q = list(jobs)
        lock = threading.Lock()
        left = [3]

        def fetch(kind, title, year, out, identity):
            import urllib.request
            if out not in self._posterAllowed:
                return
            try:
                url = src(kind, title, year, identity) if identity is not None else src(kind, title, year)
                if url and out in self._posterAllowed:
                    req = urllib.request.Request(url, headers={"User-Agent": "GoodMPV/1.0 (desktop media player; posters)"})
                    data = urllib.request.urlopen(req, timeout=20).read()
                    if len(data) > 2000 and out in self._posterAllowed:
                        with open(out + ".part", "wb") as f:
                            f.write(data)
                        if out in self._posterAllowed:
                            os.replace(out + ".part", out)
                        else:
                            # A rematch removed this exact identity while it
                            # was being written; don't revive its old jpg.
                            try:
                                os.remove(out + ".part")
                            except OSError:
                                pass
                if out not in self._posterAllowed:
                    return
                if not os.path.isfile(out):
                    self._meta["posterMiss:" + out] = {"miss": time.time()}
                    self._metaDirty = True
                if self._meta.pop("posterRetry:" + out, None) is not None:
                    self._metaDirty = True
            except Exception as e:
                if out not in self._posterAllowed:
                    return
                # Distinct from a genuine no-result: retry after a short cooldown.
                self._meta["posterRetry:" + out] = {"retry": time.time()}
                self._metaDirty = True
                print("GoodMPV: poster failed for", title, e)

        def work():
            while True:
                with lock:
                    if not q:
                        left[0] -= 1
                        if left[0] == 0:
                            self._postersBusy = False
                            self._posterDone.emit()
                        return
                    job = q.pop(0)
                fetch(*job)
                time.sleep(0.3)                     # still gentle with the free poster sites
                self._posterDone.emit()
        for _ in range(3):
            threading.Thread(target=work, daemon=True).start()

    @Slot()
    def _onPoster(self):
        # A background request started before a new batch was recognized must
        # not resurrect a stale bogus movie poster/retry marker.
        self._prunePendingPosters()
        self._metaSave()
        self._soon()
        if not self._postersBusy:
            if getattr(self, "_postersAgain", False):
                self._postersAgain = False
                self.startPosters()
            if not self._postersBusy:
                self._startThumbs()      # frames only for what got no poster

    def thumbFor(self, video):
        d = os.path.join(self._settings.folder, "thumbs")
        return os.path.join(d, hashlib.md5(os.path.normcase(video).encode("utf-8")).hexdigest() + ".jpg")

    _thumbsBusy = False
    _thumbDone = Signal()

    def _startThumbs(self):
        if self._settings.get("firstRun"):          # not while someone is still setting the app up
            return
        if self._thumbsBusy:
            self._thumbsAgain = True
            return
        jobs = []
        posters = bool(self.posterSource and self._settings.get("posters"))
        from .posters import exact_identity
        self._metaGet("")
        for lst in self._items.values():
            for x in lst:
                src = (x["eps"] if "eps" in x else x["versions"])
                exact = exact_identity(x.get("providerIdentity"))
                if not src or (self._folderArt(x["folder"]) and not (posters and exact)):
                    continue
                if posters and (self._has(self.posterFor(x)) or "posterMiss:" + self.posterFor(x) not in self._meta):
                    continue            # has an official poster, or one may still come: no need for a frame yet
                v = src[0]["path"]
                t = self.thumbFor(v)
                if not self._has(t):
                    jobs.append((v, t, "25%" if "eps" in x else "30%"))
        if not jobs:
            return
        self._thumbsBusy, self._thumbsAgain = True, False
        os.makedirs(os.path.join(self._settings.folder, "thumbs"), exist_ok=True)
        if not getattr(self, "_thumbConnected", False):
            self._thumbDone.connect(self._onThumb)
            self._thumbConnected = True

        # one at a time: two 4K films at once could fill the memory of a smaller PC
        def work():
            for v, t, at in jobs:
                self._frame(v, t, at)
                self._thumbDone.emit()
            self._thumbsBusy = False
            self._thumbDone.emit()
        threading.Thread(target=work, daemon=True).start()

    @Slot()
    def _onThumb(self):
        self._soon()
        if not self._thumbsBusy and getattr(self, "_thumbsAgain", False):
            self._startThumbs()

    def _art(self, x):
        from .posters import exact_identity
        posters = self._settings.get("posters")
        # An explicit selected provider identity outranks generic local art
        # when official posters are enabled. Never rewrite the folder's files.
        if not (posters and exact_identity(x.get("providerIdentity"))):
            a = self._folderArt(x["folder"])
            if a:
                return a
        if posters:
            pp = self.posterFor(x)
            if self._has(pp):
                return "file:///" + pp.replace("\\", "/")
        src = x["eps"] if "eps" in x else x["versions"]
        if src:
            t = self.thumbFor(src[0]["path"])
            if self._has(t):
                return "file:///" + t.replace("\\", "/")
        return ""

    def _scanThread(self, root, folder=None):
        _gentle_disk()
        parsed, files, art = [], [], {}
        # A scoped refresh rebuilds only this immediate directory. Untouched
        # files, tags, and folder art remain exactly as in the last complete scan.
        base = list(self._allParsed.values()) if folder else []
        base_art = dict(self._artDirs) if folder else {}
        base_times = dict(self._ctimes) if folder else {}
        try:
            if root and not os.path.isdir(root):
                raise _LibraryUnavailable()
            files = self._walk(folder or root, art, recurse=not folder) if root else []
            if root and not os.path.isdir(root):
                raise _LibraryUnavailable()
            tags, times = self._readTags(files, root, scope=folder)
            if not self._scanAgain:
                for i, f in enumerate(files):
                    if self._scanAgain:
                        break
                    parsed.append(parse(f, root, tags.get(f)))
                    if i % 25 == 24:
                        time.sleep(0)               # let the interface in between
                if not self._scanAgain:
                    if root and not os.path.isdir(root):
                        raise _LibraryUnavailable()
                    if folder:
                        if not os.path.isdir(folder):
                            raise _LibraryUnavailable()
                        k = self._renameKey(folder)
                        different_folder = lambda p: self._renameKey(os.path.dirname(p)) != k
                        parsed = [it for it in base if different_folder(it["path"])] + parsed
                        art = {**{d: x for d, x in base_art.items() if self._renameKey(d) != k}, **art}
                        times = {**{p: x for p, x in base_times.items() if different_folder(p)}, **times}
                    self._scanArt, self._scanTimes = art, times
                    self._saveCache(parsed, root, art)
        except _LibraryUnavailable:
            self._scanFailure, parsed = "offline", None
        except Exception as e:
            self._scanFailure = "offline" if root and not os.path.isdir(root) else "error"
            _log("library", f"Library scan stopped ({type(e).__name__})", "warn")
            parsed = None
        self._scanDone.emit(parsed, len(parsed) if parsed is not None else len(files))

    _scanAgain = False
    _scanRoot = None
    _scanArt = {}
    _scanTimes = {}
    _toldAt = 0.0

    def _tell(self, done, total, what, now=False):
        """Progress for the interface, at most a few times a second."""
        t = time.monotonic()
        if now or t - self._toldAt >= 0.15:
            self._toldAt = t
            self._progress.emit(done, total, what)

    def _walk(self, root, art, recurse=True):
        """Every video under root. `art` gets each video folder's own poster picture, so the page doesn't
        have to look for them on the disk later. Links to folders are followed once, never in circles."""
        files, todo, linked = [], [root], set()
        whole_drive = os.path.dirname(os.path.abspath(root)) == os.path.abspath(root)
        while todo and not self._scanAgain:
            d = todo.pop()
            self._tell(-1, len(files), os.path.relpath(d, root) if d != root else "")
            names, dirs, found = {}, [], False
            try:
                with os.scandir(d) as it:
                    for e in it:
                        try:
                            if e.is_dir():
                                if not recurse:
                                    continue
                                low = e.name.lower()
                                if low in SKIP_DIRS or low.startswith(".") or (whole_drive and d == root and low in SKIP_TOP):
                                    continue
                                if e.stat(follow_symlinks=False).st_reparse_tag in (0xA0000003, 0xA000000C):
                                    real = os.path.normcase(os.path.realpath(e.path))
                                    top = os.path.normcase(os.path.realpath(root))
                                    if real in linked or (top + os.sep).startswith(real.rstrip(os.sep) + os.sep) or real.startswith(top.rstrip(os.sep) + os.sep):
                                        continue
                                    linked.add(real)
                                dirs.append(e.path)
                            else:
                                names[e.name.lower()] = e.name
                                if os.path.splitext(e.name)[1].lower() in VIDEO_EXT and "sample" not in e.name.lower():
                                    files.append(e.path)
                                    found = True
                        except (FileNotFoundError, NotADirectoryError):
                            continue
            except (FileNotFoundError, NotADirectoryError):
                if d == root:
                    raise _LibraryUnavailable() from None
                continue  # a directory was removed during the scan
            except OSError:
                if d == root or not os.path.isdir(root):
                    raise _LibraryUnavailable() from None
                # An unreadable subtree cannot be treated as deleted files.
                # Keep the previous complete library instead of pruning it.
                raise
            if found:
                a = next((names[n] for n in ART_NAMES if n in names), "")
                art[d] = "file:///" + os.path.join(d, a).replace("\\", "/") if a else ""
            todo.extend(reversed(dirs))
        return files

    def _readTags(self, files, root, scope=None):
        """Each file's own title (metadata), read only for new or changed files."""
        from . import metatags
        p = os.path.join(self._settings.folder, "tags.json")
        try:
            with open(p, encoding="utf-8") as f:
                cache = json.load(f)
        except (OSError, ValueError):
            cache = {}
        if not isinstance(cache, dict):
            cache = {}
        out, fresh, changed, times = {}, {}, False, {}

        def save(d):
            try:
                with open(p + ".tmp", "w", encoding="utf-8") as f:
                    json.dump(d, f)
                os.replace(p + ".tmp", p)
            except OSError:
                pass
        saved = time.monotonic()
        for i, path in enumerate(files):
            if self._scanAgain:
                break
            self._tell(i, len(files), os.path.relpath(path, root))
            k = os.path.normcase(path)
            try:
                st = os.stat(path)
            except OSError:
                continue
            times[path] = st.st_ctime
            sig = [st.st_size, int(st.st_mtime)]
            c = cache.get(k)
            if isinstance(c, list) and len(c) == 2 and c[0] == sig and isinstance(c[1], dict):
                meta = c[1]
            elif _online_only(st.st_file_attributes):
                continue
            else:
                meta = metatags.read(path)
                changed = True
                if time.monotonic() - saved > 20:       # a long first scan that gets closed carries on from here
                    saved = time.monotonic()
                    save(dict(cache, **fresh))
            fresh[k] = [sig, meta]
            # An explicit, confirmed rename is the user's chosen identity.
            # Trust that name only while the same native file stamp still
            # matches; a newly downloaded replacement gets normal tag parsing.
            if self._renameNames.get(self._renameKey(path)) != self._renameStamp(st) and meta:
                out[path] = meta
        if self._scanAgain or (root and not os.path.isdir(root)):
            save(dict(cache, **fresh))
        elif scope:
            k = self._renameKey(scope)
            merged = {p: v for p, v in cache.items() if self._renameKey(os.path.dirname(p)) != k}
            merged.update(fresh)
            if merged != cache:
                save(merged)
        elif changed or len(fresh) != len(cache):
            save(fresh)
        self._tell(len(files), len(files), "", True)
        return out, times

    @Slot(object, int)
    def _onScanDone(self, parsed, count):
        scope, self._renameScope = self._renameScope, None
        if self._scanAgain or parsed is None:      # another folder was picked meanwhile, or it failed
            again, self._scanAgain = self._scanAgain, False
            self._scanning = False
            if again:
                self.scan()
            else:
                self._scanState = self._scanFailure or "error"
                self.scanningChanged.emit()
                _log("library", "Library refresh incomplete; keeping the last scan.", "warn")
            return
        old = set(self._allParsed)
        old_pending = self._pendingRenamePaths
        self._artDirs = dict(self._scanArt)
        self._ctimes = dict(self._scanTimes)
        self._build(parsed)
        if scope is None:
            self._persistHydratedIdentities()
        # A newly discovered replacement using an old name is a different
        # file, and must be able to receive legitimate fresh watch updates.
        self._renamedOldPaths.difference_update(self._renameKey(p) for p in self._allParsed)
        same_root = getattr(self, "_lastRoot", None) == self.root()
        self._newCount = len(set(self._allParsed) - old) if (self._scanned and same_root and old) else 0
        if self._pendingRenamePaths and self._pendingRenamePaths != old_pending:
            _log("library", f"{len(self._pendingRenamePaths)} videos need identification; skipping automatic metadata searches.")
        _log("library", f"{'Selected folder rescan' if scope else 'Scan'} done: {count} library files, {self._newCount} new, {time.time() - getattr(self, '_scanT0', time.time()):.1f} s")
        self._lastRoot = self.root()
        self._prunePendingPosters()
        self._prunePictures()
        self._startThumbs()
        self.startPosters()
        self._lastFound = count
        self._scanned = True
        self._scanning = False
        self._scanState = "ready" if self.root() else "idle"
        if self._renameReviewEligible and scope is None and self.root() and self._scanState == "ready":
            self._renameReviewInitialRoot = self.root()
            if self._settings.get("firstRun"):
                self._persistRenameReviewState("awaiting")
        # A deferred initial prompt is unnecessary if a successful later
        # scan finds no remaining eligible unidentified files.
        if self._renameReviewPending and not any(row.get("eligible") for row in self._unresolvedVideos):
            self.dismissRenameReview()
        self.scanningChanged.emit()
        self.changed.emit()
        self._maybeOfferRenameReview()

    renameReviewChanged = Signal()
    renameReviewRequested = Signal()
    renameReviewPending = Property(bool, lambda self: self._renameReviewPending, notify=renameReviewChanged)

    def _persistRenameReviewState(self, state):
        if self._renameReviewState == state:
            return
        # This is an app-owned flag, separate from the settings/account data.
        # Even a disk error cannot cause repeat modal offers during this run.
        self._renameReviewState = state
        try:
            self._writeRenameJson("rename-review-state.json", {"state": state})
        except OSError:
            _log("library", "Could not save the initial rename review flag.", "warn")

    def _maybeOfferRenameReview(self):
        if (not self._renameReviewEligible or self._settings.get("firstRun") or
                self._scanning or self._scanState != "ready" or not self.root() or
                self._renameReviewInitialRoot != self.root()):
            return
        # Only the initial scan can schedule an automatic review. A request
        # may wait while the wizard, playback or another modal is open;
        # keep that request awaiting until QML actually opens/dismisses it.
        self._renameReviewEligible = False
        if not any(row.get("eligible") for row in self._unresolvedVideos):
            self._persistRenameReviewState("done")
            return
        self._persistRenameReviewState("awaiting")
        self._renameReviewPending = True
        self.renameReviewChanged.emit()
        _log("library", f"Initial scan found {self.unresolvedCount} unidentified videos; review is available.")
        self.renameReviewRequested.emit()

    @Slot()
    def dismissRenameReview(self):
        if self._renameReviewPending:
            self._renameReviewPending = False
            self._persistRenameReviewState("done")
            self.renameReviewChanged.emit()


    @staticmethod
    def _providerKind(value):
        return {"tv": "tv", "show": "tv", "shows": "tv", "anime": "anime",
                "movie": "movies", "movies": "movies"}.get(value) if isinstance(value, str) else None

    @staticmethod
    def _providerId(value):
        s = str(value or "")
        if not re.fullmatch(r"[1-9][0-9]{0,9}", s):
            return 0
        n = int(s)
        return n if n <= 2147483647 else 0

    @classmethod
    def _providerIdFromIds(cls, ids):
        if not isinstance(ids, dict):
            return 0
        a, b = cls._providerId(ids.get("simkl")), cls._providerId(ids.get("simkl_id"))
        if (ids.get("simkl") and not a) or (ids.get("simkl_id") and not b) or (a and b and a != b):
            return 0
        return a or b

    @staticmethod
    def _sourceTitle(it):
        return str((it.get("title") if it.get("kind") == "movie" else it.get("show")) or "")

    def _providerScope(self, it):
        """A physical local group, independent of any provider classification."""
        path = str(it.get("path") or "")
        title = self._sourceTitle(it)
        if not path or not title or title == "Unknown":
            return ""
        kind = "movie" if it.get("kind") == "movie" else "show"
        folder = os.path.abspath(os.path.dirname(path))
        # New episodes in conventional season subfolders share the same
        # explicit show pick. Do not merge distinct same-title show folders.
        if kind == "show":
            while re.fullmatch(r"(?:season|s)[ ._-]?\d{1,2}", os.path.basename(folder), re.I):
                parent = os.path.dirname(folder)
                if parent == folder:
                    break
                folder = parent
        year = int(it.get("year") or 0)
        if not year and kind == "show":
            named = re.fullmatch(r"(.+?)[ ._-]+\(?((?:19|20)[0-9]{2})\)?", os.path.basename(folder))
            if named and _key(_clean(named.group(1))) == _key(title):
                year = int(named.group(2))
        return json.dumps([self._renameKey(folder), kind, title.casefold(), year],
                          ensure_ascii=False, separators=(",", ":"))

    def _validProviderIdentity(self, source, record):
        if not isinstance(record, dict):
            return None
        kind = self._providerKind(record.get("kind"))
        sid = self._providerId(record.get("id"))
        title = record.get("title")
        if (not kind or not sid or not isinstance(title, str) or not title.strip()
                or len(title) > 1024 or (kind == "movies") != (source.get("kind") == "movie")):
            return None
        try:
            year = int(record.get("year") or 0)
        except (ValueError, TypeError, OverflowError):
            year = 0
        return {"kind": kind, "id": sid, "title": title,
                "year": year if 0 <= year <= 9999 else 0}

    def legacyProviderPick(self, path, picks=None):
        """Read the former title-only setting only when it is unambiguous locally."""
        if not path:
            return None
        it = self._parsedByKey.get(self._renameKey(path))
        if not it:
            return None
        title = self._sourceTitle(it)
        typ = "movie" if it.get("kind") == "movie" else "show"
        scopes = self._legacyScopes.get((typ, title.casefold()), ())
        if len(scopes) != 1 or self._providerScope(it) not in scopes:
            return None
        candidates = self._settings.get("simklPicks") if picks is None else picks
        if not isinstance(candidates, dict):
            return None
        pick = candidates.get(title)
        if not pick:
            same = [v for k, v in candidates.items() if isinstance(k, str) and k.casefold() == title.casefold()]
            pick = same[0] if len(same) == 1 else None
        if (not isinstance(pick, dict) or (pick.get("kind") in ("movie", "movies")) != (typ == "movie")
                or not self._providerIdFromIds(pick.get("ids"))):
            return None
        return pick

    def _confirmedRenameRecord(self, path):
        """Only a confirmed exact choice for the same native file is trusted."""
        record = self._renameIdentified.get(self._renameKey(path))
        if not isinstance(record, dict):
            return None
        try:
            st = os.lstat(path)
            if (not stat.S_ISREG(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400
                    or record.get("stamp") != self._renameStamp(st)):
                return None
            kind = record.get("kind")
            if kind not in ("movies", "tv", "anime") or not self._providerId(record.get("id")):
                return None
            title, year = record.get("title"), record.get("year")
            if not isinstance(title, str) or not title.strip() or len(title) > 1024:
                return None
            if type(year) is not int or not 0 <= year <= 9999:
                return None
            if kind != "movies" and (type(record.get("season")) is not int
                    or not 0 <= record["season"] <= 99 or type(record.get("episode")) is not int
                    or not 1 <= record["episode"] <= 999):
                return None
            return record
        except (OSError, ValueError, TypeError):
            return None

    def _confirmedRenameItem(self, raw, record):
        if not record:
            return raw
        out = dict(raw)
        out.pop("fromMeta", None)
        if record["kind"] == "movies":
            for key in ("show", "season", "episode", "epTitle"):
                out.pop(key, None)
            out.update(kind="movie", category="movie", title=record["title"],
                       year=record["year"], edition=out.get("edition", ""))
        else:
            for key in ("title", "edition"):
                out.pop(key, None)
            out.update(kind="episode", category=record["kind"], show=record["title"],
                       year=record["year"], season=record["season"], episode=record["episode"], epTitle="")
        return out

    def _resolveProviderIdentity(self, it, scope):
        exact = self._validProviderIdentity(it, self._providerPicks.get(scope)) if scope else None
        if exact:
            return exact
        legacy = self.legacyProviderPick(it["path"])
        if not legacy:
            return None
        # An earlier picker saved some exact Simkl IDs without their catalog
        # type. Recover it only from the exact selected ID's cached provider
        # document. The outer kind was the requested endpoint, which can be
        # wrong (e.g. /tv returned an anime); the inner explicit type wins.
        sid = self._providerIdFromIds(legacy.get("ids"))
        record = {"kind": legacy.get("catalog_kind"), "id": sid,
                  "title": legacy.get("title"), "year": legacy.get("year") or 0}
        if sid and not self._providerKind(record["kind"]):
            cache = os.path.join(self._settings.folder, "simkl_info", f"{sid}.json")
            try:
                # Bounded exact-ID cache read; no searching guessed titles,
                # other profile records, or contacting any provider.
                if os.path.getsize(cache) <= 16 * 1024 * 1024:
                    with open(cache, encoding="utf-8") as f:
                        doc = json.load(f)
                    show = doc.get("show") if isinstance(doc, dict) else None
                    if isinstance(show, dict) and self._providerIdFromIds(show.get("ids")) == sid:
                        wanted_title, cached_title = record["title"], show.get("title")
                        if (isinstance(wanted_title, str) and isinstance(cached_title, str)
                                and (_key(wanted_title) == _key(cached_title) if _key(wanted_title)
                                     else wanted_title.casefold() == cached_title.casefold())):
                            record.update(kind=show.get("type"), title=cached_title, year=show.get("year") or 0)
            except (OSError, ValueError, TypeError, AttributeError):
                pass
        resolved = self._validProviderIdentity(it, record)
        if resolved and scope:
            # Persist only once a complete local scan confirms the scope is
            # unique. Cached data can be used immediately for presentation.
            self._legacyHydrated[scope] = resolved
        return resolved


    def _persistHydratedIdentities(self):
        """Retain exact legacy choices verified by the complete local scan."""
        added = {scope: value for scope, value in self._legacyHydrated.items()
                 if scope not in self._providerPicks}
        if not added:
            return
        records = dict(self._providerPicks, **added)
        try:
            self._writeRenameJson("provider-identities.json", records)
        except OSError:
            return
        self._providerPicks = records
        # For old history's category/title marker, only an entirely migrated
        # raw group may move. Keep path progress and ambiguous group history.
        raw_groups = {}
        for k, raw in self._parsedByKey.items():
            if raw["kind"] == "episode":
                old_id = raw["category"] + ":" + _key(raw["show"])
                raw_groups.setdefault(old_id, []).append(k)
        for old_id, keys in raw_groups.items():
            if not all(self._providerScopes.get(k) in added for k in keys):
                continue
            new_ids = {self._groupByPath.get(k) for k in keys}
            if len(new_ids) != 1 or not next(iter(new_ids)) or self._find(old_id):
                continue
            marker = self._hist.get("show:" + old_id)
            if marker:
                new_key = "show:" + next(iter(new_ids))
                if marker.get("last", 0) >= self._hist.get(new_key, {}).get("last", 0):
                    self._hist[new_key] = dict(marker)
                self._hist.pop("show:" + old_id, None)
                self._histDirty = True
        if self._histDirty:
            try:
                self.saveHistory()
            except OSError:
                pass
        _log("library", f"Recovered {len(added)} verified catalog selections from existing saved matches.")

    @Slot(str, result="QVariant")
    def providerIdentity(self, path):
        if not path or self._ignoredFile(path):
            return None
        key = self._renameKey(path)
        # A confirmed rename is an exact, native-stamped per-file choice.
        # A replacement at that same path must not inherit the stale cache.
        if key in self._renameIdentified:
            record = self._confirmedRenameRecord(path)
            return {k: record[k] for k in ("kind", "id", "title", "year")} if record else None
        if key in self._providerResolved:
            return dict(self._providerResolved[key])
        # Preserve explicit choices for a directly opened file not yet in the
        # indexed Library. Never use a title-only match outside the index.
        if key not in self._parsedByKey:
            try:
                it = parse(path, "")
                identity = self._validProviderIdentity(it, self._providerPicks.get(self._providerScope(it)))
                if identity:
                    return identity
            except (ValueError, TypeError):
                pass
        return None

    def identityPaths(self, path):
        if not path or self.isRenamePending(path):
            return ()
        key = self._renameKey(path)
        scope = self._providerScopes.get(key)
        if not scope:
            return (str(path),)
        # A per-file selection must never spread through a similarly named
        # but unrelated group; ordinary scoped picks must not overwrite it.
        exact = self._confirmedRenameRecord(path)
        return tuple(it["path"] for k, it in self._parsedByKey.items()
                     if self._providerScopes.get(k) == scope and k not in self._pendingRenamePaths
                     and (all(self._providerResolved.get(k, {}).get(field) == exact[field]
                              for field in ("kind", "id", "year"))
                          and bool(self._confirmedRenameRecord(it["path"])) if exact
                          else not self._confirmedRenameRecord(it["path"])))

    @Slot(str, result=str)
    def groupIdFor(self, path):
        return self._groupByPath.get(self._renameKey(path), "") if path else ""

    @Slot(str, result="QVariantMap")
    def detailForPath(self, path):
        return self.detail(self.groupIdFor(path))

    @staticmethod
    def _showHistoryKey(it):
        return "show:" + (it.get("groupId") or it["category"] + ":" + _key(it["show"]))

    def setProviderIdentity(self, path, kind, remote_id, title, year=0):
        """Persist an explicit user choice and rebuild the exact local group.

        This does not rename files, alter episode numbers, change accounts,
        or issue remote watched updates.
        """
        if not path or self.isRenamePending(path):
            return ()
        key = self._renameKey(path)
        try:
            source = self._parsedByKey.get(key) or parse(path, "")
            scope = self._providerScope(source)
            identity = self._validProviderIdentity(source, {
                "kind": kind, "id": remote_id, "title": title, "year": year})
        except (TypeError, ValueError, OverflowError):
            return ()
        if not scope or not identity:
            return ()
        affected = self.identityPaths(path)
        if not affected:
            return ()
        old_groups = {self.groupIdFor(p) for p in affected}
        old_groups.discard("")
        picks = dict(self._providerPicks)
        file_choices = dict(self._renameIdentified)
        exact = self._confirmedRenameRecord(path)
        try:
            if exact:
                for selected in affected:
                    k = self._renameKey(selected)
                    record = self._confirmedRenameRecord(selected)
                    if record:
                        file_choices[k] = dict(record, **identity)
                self._writeRenameJson("rename-identities.json", file_choices)
            else:
                picks[scope] = identity
                self._writeRenameJson("provider-identities.json", picks)
        except OSError:
            _log("library", "Couldn't save the selected catalog identity.", "warn")
            return ()
        self._providerPicks = picks
        self._renameIdentified = file_choices
        for p in affected:
            self._sure.pop(self._renameKey(p), None)
        self._build(list(self._allParsed.values()))
        # Per-file history stays untouched. Carry forward only markers that
        # belonged to an entirely moved group, or verified watched files.
        new_groups = {self.groupIdFor(p) for p in affected}
        new_groups.discard("")
        if len(new_groups) == 1:
            new_key = "show:" + next(iter(new_groups))
            for gid in old_groups:
                if gid == new_key[5:] or self._find(gid):
                    continue
                old_key = "show:" + gid
                marker = self._hist.get(old_key)
                if marker:
                    if marker.get("last", 0) >= self._hist.get(new_key, {}).get("last", 0):
                        self._hist[new_key] = dict(marker)
                    # The entire old indexed group moved. Do not let a
                    # subsequently found same-title remake inherit its marker.
                    self._hist.pop(old_key, None)
                    self._histDirty = True
        for p in affected:
            it = self._byPath.get(p)
            h = self._h(p)
            if it and it.get("kind") == "episode" and h.get("watched"):
                k = self._showHistoryKey(it)
                if h.get("last", 0) >= self._hist.get(k, {}).get("last", 0):
                    self._placeIn(p, h)
                    self._histDirty = True
        try:
            self.saveHistory()
        except OSError:
            _log("library", "Catalog identity saved; local history will be saved again later.", "warn")
        refresh = getattr(self, "refreshPosterIdentities", None)
        if callable(refresh):
            refresh()
        self.changed.emit()
        _log("library", f"Selected catalog identity applied to {len(affected)} local files ({identity['kind']}).")
        return affected

    def _repairEpisodeCacheItem(self, it):
        """Reconcile only stale movie records with newly recognized S/E codes.

        A fresh scan still reads the file's existing tag cache; a meaningful
        embedded movie title and an exact user-confirmed identity must not be
        overwritten by migration. Nothing is written here.
        """
        if it.get("kind") != "movie" or not it.get("path"):
            return it
        path = it["path"]
        stem = os.path.splitext(os.path.basename(path))[0]
        if not SE.search(stem):
            return it
        fresh = parse(path, self.root())
        if fresh.get("kind") != "episode":
            return it
        if it.get("fromMeta"):
            label = str(it.get("title") or "").strip()
            ph, tagged = titleless_episode_code(stem), titleless_episode_code(label)
            echo = bool(ph and tagged and tuple(map(int, ph.group(1, 2))) == tuple(map(int, tagged.group(1, 2))))
            if label and not echo and label.casefold() != _title_case(_clean(stem)).casefold():
                return it
        return fresh

    def _build(self, parsed):
        self._dirFiles = {}
        self._memo = {}
        shows, movies = {}, {}
        # Reclassify cached indexes as well as freshly scanned indexes before
        # constructing any cards or initiating metadata/poster work.
        # Reconcile only cached movie cards whose filename is now an explicit
        # episode code, before provider scope resolution or automatic requests.
        obsolete = set(getattr(self, "_staleEpisodePosters", ()))
        repaired = []
        for it in parsed:
            fixed = self._repairEpisodeCacheItem(it)
            if fixed is not it:
                try:
                    obsolete.add(self.posterFor(it))
                except (KeyError, TypeError, ValueError):
                    pass
            repaired.append(fixed)
        self._staleEpisodePosters = frozenset(obsolete)
        self._allParsed = {it["path"]: it for it in repaired}
        # Verify the exact ignored file identity before constructing the
        # provider or presentation index. Raw parser/cache entries are kept
        # only to make this local preference reversible.
        self._refreshIgnored()
        # Keep raw scan/cache data unchanged. Exact confirmed identities are
        # applied only to their stamped native files in the presentation model.
        confirmed = {}
        for p in self._allParsed:
            if self._renameKey(p) in self._ignoredPaths:
                continue
            if self._renameKey(p) in self._renameIdentified:
                record = self._confirmedRenameRecord(p)
                if record:
                    confirmed[self._renameKey(p)] = record
        self._parsedByKey = {self._renameKey(p): self._confirmedRenameItem(it, confirmed.get(self._renameKey(p)))
                             for p, it in self._allParsed.items()
                             if self._renameKey(p) not in self._ignoredPaths}
        self._providerScopes = {k: self._providerScope(it) for k, it in self._parsedByKey.items()}
        legacy_scopes = {}
        for k, it in self._parsedByKey.items():
            scope = self._providerScopes[k]
            if scope:
                typ = "movie" if it.get("kind") == "movie" else "show"
                legacy_scopes.setdefault((typ, self._sourceTitle(it).casefold()), set()).add(scope)
        self._legacyScopes = legacy_scopes
        self._legacyHydrated = {}
        resolved_by_scope = {}
        resolved_by_path = {}
        for k, it in self._parsedByKey.items():
            scope = self._providerScopes[k]
            if k in confirmed:
                resolved_by_path[k] = {name: confirmed[k][name] for name in ("kind", "id", "title", "year")}
                continue
            if k in self._renameIdentified:
                # This path was replaced; do not revive its previous pick
                # through an ambiguous local folder/legacy title match.
                continue
            if scope and scope not in resolved_by_scope:
                resolved_by_scope[scope] = self._resolveProviderIdentity(it, scope)
            if scope and resolved_by_scope.get(scope):
                resolved_by_path[k] = resolved_by_scope[scope]
        self._providerResolved = resolved_by_path
        self._groupByPath = {}
        movies_only = [it for it in self._parsedByKey.values() if it.get("kind") == "movie"]
        self._movieTitles = Counter(str(it.get("title") or "").casefold() for it in movies_only)
        self._movieIdentities = Counter((str(it.get("title") or "").casefold(), it.get("year") or 0) for it in movies_only)
        self._updateRenameCandidates()
        self._byPath = {}
        pending_posters = set()
        show_years = {}
        for raw in self._allParsed.values():
            if self._renameKey(raw["path"]) in self._ignoredPaths:
                continue
            if raw["kind"] in ("episode", "special") and raw.get("year"):
                show_years.setdefault((raw["category"], _key(raw["show"])), set()).add(raw["year"])
        for it in self._parsedByKey.values():
            if self._renameKey(it["path"]) in self._pendingRenamePaths:
                if it.get("kind") == "movie":
                    pending_posters.add(self.posterFor(it))
                elif it.get("show"):
                    # An unidentified anime special/episode can also have
                    # been given its own bogus generated show poster.
                    pending_posters.add(self.posterFor({"category": it.get("category", ""),
                                                        "title": it["show"], "year": 0}))
                continue
            key = self._renameKey(it["path"])
            identity = self._providerResolved.get(key)
            # Provider classification and IDs belong only to the presentation
            # and matching snapshot; the raw scanner record remains unchanged.
            it = dict(it)
            if identity:
                it["providerIdentity"] = dict(identity)
                it["category"] = "movie" if identity["kind"] == "movies" else identity["kind"]
            if it["kind"] in ("episode", "special"):
                cat = it["category"]
                raw_key = _key(it["show"])
                k = cat + ":" + raw_key
                if identity:
                    k += ":simkl:" + str(identity["id"])
                elif len(show_years.get((cat, raw_key), ())) > 1 and it.get("year"):
                    k += ":year:" + str(it["year"])
                group = shows.setdefault(k, {"id": k, "title": it["show"], "category": cat, "eps": [],
                                             "year": (identity or {}).get("year") or it.get("year", 0),
                                             "folder": os.path.dirname(it["path"])})
                group["eps"].append(it)
            else:
                k = "movie:" + _key(it["title"]) + str(it.get("year") or "")
                if identity:
                    k += ":simkl:" + str(identity["id"])
                group = movies.setdefault(k, {"id": k, "title": it["title"], "year": (identity or {}).get("year") or it.get("year", 0),
                                              "category": "movie", "versions": [], "folder": os.path.dirname(it["path"])})
                group["versions"].append(it)
            if identity:
                group["providerIdentity"] = dict(identity)
            it["groupId"] = k
            self._byPath[it["path"]] = it
            self._groupByPath[key] = k
        out = {"movies": [], "tv": [], "anime": []}
        for s in shows.values():
            s["eps"].sort(key=lambda e: (e.get("season", 0) if e["kind"] == "episode" else 999, e.get("episode", 0), e["file"]))
            out["anime" if s["category"] == "anime" else "tv"].append(s)
        for m in movies.values():
            m["versions"].sort(key=lambda v: (-int((v["quality"] or "0p")[:-1] or 0), v["edition"]))
            out["movies"].append(m)
        for k in out:
            out[k].sort(key=lambda x: x["title"].lower())
        self._items = out
        self._posterAllowed = frozenset(self.posterFor(x) for lst in out.values() for x in lst)
        self._pendingPosterFiles = frozenset(pending_posters | obsolete)

    # ------------------------------------------------------------ history
    def _h(self, path):
        return self._hist.get(os.path.normcase(path), {})

    DONE = 0.92          # from here on only the credits are left

    def _stopped(self, h, dur):
        """Stopped partway: there is still something to see, also when it already counts as watched
        (that happens before the end, see "Mark as watched at")."""
        return bool(dur) and 0.01 < h.get("pos", 0) / dur < self.DONE

    def _placeIn(self, path, h):
        """Remember how far you are in this show. Episodes are often deleted once watched, and their
        history goes with them; this still knows which one comes next."""
        it = self._byPath.get(path)
        if it and it["kind"] == "episode" and h.get("watched"):
            self._hist[self._showHistoryKey(it)] = {"season": it["season"], "episode": it["episode"], "last": h.get("last", 0)}

    @Slot(str, float, float)
    def progress(self, path, pos, dur):
        """Called by the player every few seconds and when a file ends."""
        if not path or dur <= 0 or self._renameKey(path) in self._renamedOldPaths:
            return
        k = os.path.normcase(path)
        h = self._hist.setdefault(k, {})
        h.update(pos=round(pos, 1), dur=round(dur, 1), last=time.time())
        pct = float(self._settings.get("skPct") or 70) / 100.0
        if pos / dur >= pct and not h.get("watched") and self._settings.get("skAuto") and k not in self._noAuto:
            h["watched"] = True
            self.watchedNow.emit(path)
            self.historyChanged.emit()
            self.changed.emit()
        self._placeIn(path, h)
        self._histDirty = True

    @Slot()
    def saveHistory(self):
        if not self._histDirty:
            return
        tmp = self.histPath + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._hist, f)
        os.replace(tmp, self.histPath)
        self._histDirty = False
        self.changed.emit()       # Continue watching / progress bars

    _noAuto = set()

    @Slot(str)
    def holdAuto(self, path):
        """Don't auto-mark this file again this session (after 'Mark as not watched')."""
        self._noAuto.add(os.path.normcase(path))

    def item(self, path):
        cached = self._byPath.get(path)
        record = self._confirmedRenameRecord(path) if self._renameKey(path) in self._renameIdentified else None
        if cached and (self._renameKey(path) not in self._renameIdentified or record):
            return cached
        it = self._confirmedRenameItem(parse(path, ""), record)
        identity = self.providerIdentity(path)
        if identity:
            it["category"] = "movie" if identity["kind"] == "movies" else identity["kind"]
            it["providerIdentity"] = identity
        return it

    _sure = {}

    def applyRemote(self, remote, picks, matches=None, anime=True):
        """Simkl's watched progress -> watched ticks here, episode by episode (people skip seasons).
        Ticks you made by watching or by hand stay; a TV episode's tick that only came from an account
        goes again when Simkl says you haven't seen it.
        `matches` is what Simkl said each file is (path -> its answer): that pairs files with the
        right Simkl entry and numbering even when titles or seasons differ (sequels on Simkl).
        anime=False: the anime is MyAnimeList's (a TV show on Simkl can have the same name)."""
        by_title, by_id = {}, {}
        for r in remote:
            kind = self._providerKind(r.get("kind"))
            if not kind:
                continue
            by_title.setdefault((kind, _key(r["title"])), []).append(r)
            sid = self._providerIdFromIds(r.get("ids"))
            if sid:
                by_id[sid] = r
        # Rows selected by exact ID and by title can differ, even if their IDs
        # match. Reuse membership only for the same row in this refresh.
        watched_by_row = {}

        def watched_episodes(row):
            identity = id(row)
            if identity not in watched_by_row:
                watched_by_row[identity] = {tuple(episode) for episode in row.get("watched") or []}
            return watched_by_row[identity]

        changed = False
        sure = self._sure            # file -> what Simkl says about exactly this one
        for pth, m in (matches or {}).items():
            if self.isRenamePending(pth):
                continue
            try:
                ids = (m or {}).get("show", {}).get("ids") or {}
                sid = self._providerIdFromIds(ids)
                chosen = self.providerIdentity(pth)
                if chosen and (chosen["id"] != sid or (chosen["kind"] == "anime" and not anime)):
                    continue
                r = by_id.get(sid)
                if chosen and r and self._providerKind(r.get("kind")) != chosen["kind"]:
                    continue
                ep = (m or {}).get("episode") or {}
                if not r or not ep.get("episode"):
                    continue
                exact_record = self._confirmedRenameRecord(pth)
                if exact_record and exact_record["kind"] != "movies":
                    # A cached pre-rename answer for the same provider ID
                    # must not mark a different episode watched.
                    key = (exact_record["season"], exact_record["episode"])
                    if (int(ep.get("season", 1)), int(ep["episode"])) != key:
                        continue
                else:
                    key = (int(ep.get("season") or 1), int(ep["episode"]))
                sure[os.path.normcase(pth)] = r["status"] == "completed" or key in watched_episodes(r)
                if sure[os.path.normcase(pth)]:
                    h = self._hist.setdefault(os.path.normcase(pth), {})
                    if not h.get("watched"):
                        h["watched"] = True
                        h.setdefault("last", 0)
                        changed = True
            except (TypeError, ValueError, AttributeError):
                continue
        for cat, lst in self._items.items():
            if cat == "anime" and not anime:
                continue
            for x in lst:
                movie = "versions" in x
                files = x.get("versions") if movie else x.get("eps")
                explicit = x.get("providerIdentity")
                wanted_kind = "movies" if movie else cat
                if explicit:
                    r = by_id.get(explicit["id"])
                    if r and self._providerKind(r.get("kind")) != explicit["kind"]:
                        r = None
                else:
                    pick = self.legacyProviderPick(files[0]["path"], picks) if files else None
                    ids = (pick or {}).get("ids") or {}
                    sid = self._providerIdFromIds(ids)
                    r = by_id.get(sid) if sid else None
                    if r and self._providerKind(r.get("kind")) != wanted_kind:
                        r = None
                    # An explicit ID absent from this account list must not
                    # fall back to another show with the same display name.
                    if not sid:
                        hits = by_title.get((wanted_kind, _key(x["title"])), ())
                        year = x.get("year") or 0
                        if year:
                            hits = [h for h in hits if not h.get("year") or h["year"] == year]
                        r = hits[0] if len(hits) == 1 else None
                if not r:
                    continue
                if movie:
                    targets = [v["path"] for v in x["versions"]] if r["status"] == "completed" else []
                else:
                    if r["status"] == "completed":
                        targets = [e["path"] for e in x["eps"]]
                    else:
                        seen = watched_episodes(r)
                        eps = [e for e in x["eps"] if e["kind"] == "episode"]
                        targets = [e["path"] for e in eps if (e["season"], e["episode"]) in seen
                                   and sure.get(os.path.normcase(e["path"])) is not False]
                        if r["kind"] == "shows" and (seen or not r.get("count")):
                            for e in eps:
                                if self.isRenamePending(e["path"]):
                                    continue
                                k = os.path.normcase(e["path"])
                                h = self._hist.get(k) or {}
                                if (e["season"], e["episode"]) not in seen and not sure.get(k) \
                                        and h.get("watched") and not h.get("last") and not h.get("pos"):
                                    h["watched"] = False
                                    changed = True
                for pth in targets:
                    if self.isRenamePending(pth):
                        continue
                    h = self._hist.setdefault(os.path.normcase(pth), {})
                    if not h.get("watched"):
                        h["watched"] = True
                        h.setdefault("last", 0)
                        changed = True
        if changed:
            self._histDirty = True
            self.saveHistory()
            self.changed.emit()

    def tick(self, paths):
        """Mark files as watched because an account says so. Only ever adds ticks."""
        new = [p for p in paths if not self.isRenamePending(p) and not self._h(p).get("watched")]
        for p in new:
            h = self._hist.setdefault(os.path.normcase(p), {})
            h["watched"] = True
            h.setdefault("last", 0)
        if new:
            self._histDirty = True
            self.saveHistory()

    @Slot(str, result=bool)
    def isWatched(self, path):
        return bool(self._h(path).get("watched"))

    @Slot(str, bool)
    def setWatched(self, path, on):
        if self._renameKey(path) in self._renamedOldPaths:
            return
        h = self._hist.setdefault(os.path.normcase(path), {})
        changed_watch = bool(h.get("watched")) != bool(on)
        h["watched"] = bool(on)
        if not on:
            h["pos"] = 0
        h["last"] = time.time()
        it = self._byPath.get(path)
        if on:
            self._placeIn(path, h)
        elif it and it["kind"] == "episode":
            k = self._showHistoryKey(it)
            if (self._hist.get(k, {}).get("season"), self._hist.get(k, {}).get("episode")) == (it["season"], it["episode"]):
                del self._hist[k]
        self._histDirty = True
        self.saveHistory()
        if changed_watch:
            self.historyChanged.emit()
        self.changed.emit()

    # ------------------------------------------------------------ models for QML
    @staticmethod
    def _arFields(file, target=""):
        # The badge identifies only the exact file the card represents or plays.
        if not file or not file.get("path"):
            return {"arPath": "", "arTarget": "No exact local file selected"}
        label = file.get("code") or (f"S{file['season']:02d}E{file['episode']:02d}" if file.get("kind") == "episode"
                                     else file.get("label") or file.get("file") or os.path.basename(file["path"]))
        return {"arPath": file["path"], "arTarget": (target + ": " if target else "") + label}

    @staticmethod
    def _nextEpisode(eps):
        # Shared by grouped card and Play/Resume, never a show-wide subtitle assertion.
        nxt = None
        played = [e for e in eps if e["last"]]
        if played:
            last = max(played, key=lambda e: e["last"])
            i = eps.index(last)
            if not last["watched"] or last["partial"]:
                nxt = last
            elif i + 1 < len(eps) and not eps[i + 1]["watched"]:
                nxt = eps[i + 1]
        return nxt or next((e for e in eps if not e["watched"] and e["season"] > 0), None) or next((e for e in eps if not e["watched"]), None)

    def _epRow(self, e):
        h = self._h(e["path"])
        dur = self._dur(e["path"])
        pos = h.get("pos", 0)
        frac = (pos / dur) if dur else 0
        if e["kind"] == "special":
            label, code = e.get("epTitle") or e["file"], "Special"
        else:
            code = f"S{e['season']:02d}E{e['episode']:02d}"
            label = e.get("epTitle") or f"Episode {e['episode']}"
        still = self.stillFor(e["path"])
        watched = bool(h.get("watched"))
        partial = self._stopped(h, dur) if watched else frac > 0.01
        return {**self._arFields(dict(e, code=code)), "path": e["path"], "code": code, "label": label, "season": e.get("season", 0) if e["kind"] == "episode" else 0,
                "episode": e.get("episode", 0), "watched": watched, "progress": frac if partial else 0, "partial": partial,
                "last": h.get("last", 0), "info": " · ".join(b for b in (code, _q(e)) if b),
                "len": _len(dur), "left": (_len(dur - pos) + " left") if partial and dur else "",
                "still": ("file:///" + still.replace("\\", "/")) if self._has(still) else ""}

    def _card(self, x):
        bg, fg = _posterColor(x["id"])
        art = self._art(x)
        if x["category"] == "movie":
            vs = x["versions"]
            h = [self._h(v["path"]) for v in vs]
            watched = any(hh.get("watched") for hh in h)
            sub = str(x["year"]) if x["year"] else ""
            if len(vs) > 1:
                sub += (" · " if sub else "") + f"{len(vs)} versions"
            elif vs[0]["quality"]:
                sub += (" · " if sub else "") + vs[0]["quality"]
            last = max((hh.get("last", 0) for hh in h), default=0)
            ed = next((v["edition"] for v in vs if v["edition"]), "")
            return {**self._arFields(vs[0], "Default version"), "id": x["id"], "title": x["title"], "category": x["category"], "year": x.get("year", 0),
                    "providerIdentity": x.get("providerIdentity") or {}, "sub": sub, "bg": bg, "fg": fg, "art": art, "kind": "movie",
                    "watched": watched, "badge": ed.upper(), "isNew": False, "last": last}
        eps = [self._epRow(e) for e in x["eps"]]
        seasons = sorted({e["season"] for e in eps if e["season"] > 0})
        unwatched = [e for e in eps if not e["watched"]]
        n = len([e for e in eps if e["season"] > 0]) or len(eps)
        sub = (f"{len(seasons)} seasons · " if len(seasons) > 1 else (f"Season {seasons[0]} · " if seasons else "")) + f"{n} episode" + ("s" if n != 1 else "")
        newest = max((e["last"] for e in eps), default=0)
        # NEW EPISODE: something you haven't watched arrived after you last watched this show
        is_new = bool(newest) and any(self._added(e["path"]) > newest for e in unwatched)
        nxt = self._nextEpisode(eps) or (eps[0] if eps else None)
        return {**self._arFields(nxt, "Next to play"), "id": x["id"], "title": x["title"], "category": x["category"], "year": x.get("year", 0),
                "providerIdentity": x.get("providerIdentity") or {}, "sub": sub, "bg": bg, "fg": fg, "art": art, "kind": "show",
                "watched": not unwatched, "badge": "", "isNew": is_new, "last": newest}

    def _sections(self):
        if "sections" not in self._memo:
            self._memo["sections"] = self._sectionsNow()
        return self._memo["sections"]

    def _sectionsNow(self):
        order = [x.strip() for x in str(self._settings.get("secOrder") or "TV shows, Movies, Anime").split(",")]
        names = {"TV shows": "tv", "Movies": "movies", "Anime": "anime"}
        out = []
        for label in order:
            k = names.get(label)
            if k and self._items[k]:
                out.append({"label": label, "items": [self._card(x) for x in self._items[k]]})
        return out

    sections = Property("QVariantList", _sections, notify=changed)

    def _counts(self):
        return {k: len(v) for k, v in self._items.items()}
    counts = Property("QVariantMap", _counts, notify=changed)

    def _find(self, item_id):
        for lst in self._items.values():
            for x in lst:
                if x["id"] == item_id:
                    return x
        return None

    def _continue(self):
        if "continue" not in self._memo:
            self._memo["continue"] = self._continueNow()
        return self._memo["continue"]

    def _continueNow(self):
        """Most recent thing to keep watching: an unfinished file, or the next episode."""
        best = None
        for lst in self._items.values():
            for x in lst:
                files = x["eps"] if "eps" in x else x["versions"]
                for i, f in enumerate(files):
                    h = self._h(f["path"])
                    if not h.get("last"):
                        continue
                    target, pos = f, h.get("pos", 0)
                    if h.get("watched") and not self._stopped(h, self._dur(f["path"])):
                        if "eps" not in x or i + 1 >= len(files):
                            continue
                        target, pos = files[i + 1], self._h(files[i + 1]["path"]).get("pos", 0)
                        if self._h(target["path"]).get("watched"):
                            continue
                    if best is None or h["last"] > best[0]:
                        best = (h["last"], x, target, pos)
                # the episode you watched last is deleted: the next one you have
                at = self._hist.get("show:" + x["id"]) if "eps" in x else None
                if at and (best is None or at["last"] > best[0]):
                    here = (at["season"], at["episode"])
                    eps = [f for f in files if f["kind"] == "episode"]
                    if not any((f["season"], f["episode"]) == here for f in eps):
                        f = next((f for f in eps if (f["season"], f["episode"]) > here and not self._h(f["path"]).get("watched")), None)
                        if f:
                            best = (at["last"], x, f, self._h(f["path"]).get("pos", 0))
        return self._continueCard(best)

    def _continueCard(self, best):
        if not best:
            return {}
        last, x, f, pos = best
        dur = self._dur(f["path"])
        frac = pos / dur if dur else 0
        bg, fg = _posterColor(x["id"])
        left = max(0, dur - pos)
        t = int(left)
        left_txt = (f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}") + " left" if dur else ""
        if "eps" in x and f["kind"] == "episode":
            bits = [f"S{f['season']:02d}", f"E{f['episode']:02d}"]
        elif "eps" in x:
            bits = ["Special"]
        else:
            bits = [str(x["year"])] if x["year"] else []
            if f["edition"]:
                bits.append(f["edition"])
        bits.append(left_txt if frac > 0.01 else "Up next")
        still = self.stillFor(f["path"])
        return {**self._arFields(f, "Continue watching"), "id": x["id"], "title": x["title"], "sub": " · ".join(bits), "path": f["path"], "progress": frac, "bg": bg, "fg": fg,
                "art": self._art(x), "still": ("file:///" + still.replace("\\", "/")) if self._has(still) else "",
                "left": int(left / 60), "kind": "show" if "eps" in x else "movie",
                "category": x.get("category", "tv" if "eps" in x else "movie"), "year": x.get("year", 0), "last": last,
                "code": (f"S{f['season']:02d}E{f['episode']:02d}" if "eps" in x and f["kind"] == "episode" else "Special" if "eps" in x else "Movie"),
                "timeLeft": left_txt if frac > 0.01 else "Up next", "providerIdentity": x.get("providerIdentity") or {}}

    continueItem = Property("QVariantMap", _continue, notify=changed)

    def _continueItems(self):
        """Distinct recent local resume targets, derived only on alternative pages.

        Use the same exact next-file/history policy as the original single card.
        Do not request posters, thumbnails, metadata, or provider calls here.
        """
        if "continueItems" in self._memo:
            return self._memo["continueItems"]
        candidates = []
        for groups in self._items.values():
            for group in groups:
                files = group["eps"] if "eps" in group else group["versions"]
                best = None
                for i, media in enumerate(files):
                    history = self._h(media["path"])
                    if not history.get("last"):
                        continue
                    target, pos = media, history.get("pos", 0)
                    if history.get("watched") and not self._stopped(history, self._dur(media["path"])):
                        if "eps" not in group or i + 1 >= len(files):
                            continue
                        target = files[i + 1]
                        target_history = self._h(target["path"])
                        if target_history.get("watched"):
                            continue
                        pos = target_history.get("pos", 0)
                    if best is None or history["last"] > best[0]:
                        best = (history["last"], group, target, pos)
                at = self._hist.get("show:" + group["id"]) if "eps" in group else None
                if at and (best is None or at["last"] > best[0]):
                    here = (at["season"], at["episode"])
                    episodes = [e for e in files if e["kind"] == "episode"]
                    if not any((e["season"], e["episode"]) == here for e in episodes):
                        target = next((e for e in episodes if (e["season"], e["episode"]) > here and not self._h(e["path"]).get("watched")), None)
                        if target:
                            best = (at["last"], group, target, self._h(target["path"]).get("pos", 0))
                if best is not None:
                    candidates.append(best)
        candidates.sort(key=lambda entry: entry[0], reverse=True)
        self._memo["continueItems"] = [self._continueCard(entry) for entry in candidates]
        return self._memo["continueItems"]

    continueItems = Property("QVariantList", _continueItems, notify=changed)

    def _layoutLocalItems(self):
        """Existing indexed cards with scan-known added dates. No extra disk probes."""
        if "layoutLocalItems" not in self._memo:
            groups = {item["id"]: item for values in self._items.values() for item in values}
            result = []
            for section in self._sections():
                for card in section.get("items", []):
                    group = groups.get(card["id"]) or {}
                    files = group.get("eps") or group.get("versions") or []
                    added = max((self._ctimes.get(item["path"], 0) for item in files), default=0)
                    result.append(dict(card, added=added))
            self._memo["layoutLocalItems"] = result
        return self._memo["layoutLocalItems"]

    layoutLocalItems = Property("QVariantList", _layoutLocalItems, notify=changed)

    @Slot(str, result="QVariantMap")
    def detail(self, item_id):
        x = self._find(item_id)
        if not x:
            return {}
        card = self._card(x)
        card["kindLabel"] = {"movie": "Movie", "anime": "Anime"}.get(x["category"], "TV show")
        card["category"] = x["category"]
        card["year"] = x.get("year", 0)
        card["providerIdentity"] = x.get("providerIdentity") or {}
        if x["category"] == "movie":
            vers = []
            for v in x["versions"]:
                h = self._h(v["path"])
                dur = self._dur(v["path"])
                pos = h.get("pos", 0)
                watched = bool(h.get("watched"))
                partial = self._stopped(h, dur) if watched else dur and pos / dur > 0.01
                still = self.stillFor(v["path"])
                name = (v["edition"] + (" Edition" if v["edition"] and "edition" not in v["edition"].lower() and "cut" not in v["edition"].lower() else "")) if v["edition"] else "Theatrical"
                vers.append({**self._arFields(v), "path": v["path"], "label": name, "name": name, "file": v["file"],
                             "info": _q(v) + (" · Remux" if v["remux"] else ""), "len": _len(dur),
                             "watched": watched, "partial": bool(partial), "progress": pos / dur if partial else 0,
                             "left": (_len(dur - pos) + " left") if partial else "",
                             "still": ("file:///" + still.replace("\\", "/")) if self._has(still) else ""})
            n = len(vers)
            card["versions"] = vers
            card["paths"] = [v["path"] for v in x["versions"]]
            card["count"] = n
            card["summary"] = (f"{x['year']} · " if x["year"] else "") + f"{n} version" + ("s" if n != 1 else "") + " in your folder"
            card["resume"] = {"path": vers[0]["path"], "label": ("Resume " if vers[0]["partial"] else "Play ") + vers[0]["name"]}
            return card
        eps = [self._epRow(e) for e in x["eps"]]
        seasons = {}
        for e in eps:
            seasons.setdefault(e["season"], []).append(e)
        card["seasons"] = [{"label": f"Season {s}" if s > 0 else "Specials", "eps": seasons[s]} for s in sorted(seasons, key=lambda s: (s == 0, s))]
        nxt = self._nextEpisode(eps)
        card["resume"] = ({"path": nxt["path"], "label": ("Resume " if nxt["progress"] > 0 else "Play ") + nxt["code"]} if nxt else
                          {"path": eps[0]["path"], "label": "Watch again"} if eps else {})
        card["paths"] = [e["path"] for e in eps]
        card["count"] = len(eps)
        yr = next((e.get("year") for e in x["eps"] if e.get("year")), 0)
        ns = len([s for s in seasons if s > 0]) or 1
        card["summary"] = (f"{yr} · " if yr else "") + f"{ns} season" + ("s" if ns != 1 else "") + f" · {len(eps)} episode" + ("s" if len(eps) != 1 else "") + " in your folder"
        return card

    @Slot(str, result="QVariantList")
    def playlistFor(self, path):
        """The files that should follow `path`: the rest of its show, in order."""
        it = self._byPath.get(path)
        if it and it["kind"] in ("episode", "special"):
            k = self.groupIdFor(path)
            x = self._find(k)
            if x:
                return [e["path"] for e in x["eps"]]
        return [path]

    @Slot(str, result=str)
    def showOf(self, path):
        it = self._byPath.get(path)
        return it["show"] if it and it["kind"] in ("episode", "special") else ""

    @Slot(str, result="QVariantMap")
    def describe(self, path):
        """Title pieces for the player: show / code / episode title, or movie title."""
        it = self.item(path)
        if it["kind"] == "episode":
            return {"title": it["show"], "code": f"S{it['season']:02d}E{it['episode']:02d}", "ep": it.get("epTitle", ""),
                    "category": it["category"]}
        if it["kind"] == "special":
            return {"title": it["show"], "code": "Special", "ep": it.get("epTitle", ""), "category": it["category"]}
        t = it["title"] + (f" ({it['year']})" if it.get("year") else "")
        return {"title": t, "code": "", "ep": it.get("edition", ""), "category": "movie"}


    # ------------------------------------------------------------ confirmed batch rename
    # All preview state is private to the backend. QML only holds an opaque
    # token; it never supplies filesystem pairs to the commit operation.
    renameUndoChanged = Signal()
    renameUndoAvailable = Property(bool, lambda self: self._renameUndo is not None,
                                   notify=renameUndoChanged)
    renameCandidates = Property("QVariantList", lambda self: self._renameCandidates, notify=changed)
    unresolvedVideos = Property("QVariantList", lambda self: self._unresolvedVideos, notify=changed)
    ignoredVideos = Property("QVariantList", lambda self: self._ignoredVideos, notify=changed)
    renamePendingFiles = Property("QVariantList", lambda self: self._unresolvedVideos, notify=changed)
    unresolvedCount = Property(int, lambda self: len(self._unresolvedVideos), notify=changed)

    @staticmethod
    def _renameKey(path):
        return os.path.normcase(os.path.abspath(path))

    @staticmethod
    def _renameStamp(st):
        return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]

    def _readRenameJson(self, name):
        try:
            with open(os.path.join(self._settings.folder, name), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _writeRenameJson(self, name, data):
        p = os.path.join(self._settings.folder, name)
        with open(p + ".rename.tmp", "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(p + ".rename.tmp", p)

    def _renameFolder(self, folder):
        root = self.root()
        if not root or not folder:
            raise ValueError("Choose a folder inside your configured Library.")
        folder, root = os.path.abspath(folder), os.path.abspath(root)
        # Avoid even enumerating external shares or redirecting junctions from
        # this manual operation. The filesystem transaction repeats all checks.
        if folder.startswith(("\\\\", "//")) or root.startswith(("\\\\", "//")):
            raise ValueError("Renaming is only supported on local folders.")
        try:
            if os.path.commonpath([self._renameKey(root), self._renameKey(folder)]) != self._renameKey(root):
                raise ValueError()
        except ValueError:
            raise ValueError("Choose a folder inside your configured Library.") from None
        if not os.path.isdir(folder):
            raise ValueError("The selected folder is unavailable.")
        if self._renameKey(os.path.realpath(folder)) != self._renameKey(folder):
            raise ValueError("Linked folders cannot be renamed.")
        # A Windows reparse point may resolve to itself; check each ancestor.
        here = folder
        while here != os.path.dirname(here):
            st = os.lstat(here)
            if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
                raise ValueError("Linked folders cannot be renamed.")
            here = os.path.dirname(here)
        return folder

    def _renameListing(self, folder):
        folder = self._renameFolder(folder)
        media, siblings, regular = [], [], []
        with os.scandir(folder) as it:
            for entry in it:
                if len(siblings) >= 8192:
                    raise ValueError("This folder is too large for a safe batch rename.")
                siblings.append(entry.path)
                st = entry.stat(follow_symlinks=False)
                if not stat.S_ISREG(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
                    continue
                regular.append(entry.path)
                if os.path.splitext(entry.name)[1].lower() in VIDEO_EXT and "sample" not in entry.name.lower():
                    media.append(entry.path)
        return folder, tuple(media), tuple(siblings), tuple(regular)

    @staticmethod
    def _ignoreNativeStamp(path):
        """Ordinary native file identity, including creation time against ID reuse.

        A modified/replaced file is no longer the exact content the user chose
        to ignore. No content, remote metadata or media streams are read here.
        """
        st = os.lstat(path)
        if (not stat.S_ISREG(st.st_mode) or getattr(st, "st_file_attributes", 0) & (0x400 | 0x1000 | 0x40000 | 0x400000)
                or st.st_nlink != 1 or not st.st_ino):
            raise ValueError("Choose an ordinary local video file.")
        basic = Library._renameStamp(st)
        creation = getattr(st, "st_birthtime_ns", st.st_ctime_ns)
        selector = ":".join(str(x) for x in basic)
        return selector, selector + ":" + str(creation)

    def _ignoreRecord(self, path):
        """Accept only a well-formed local, exact per-path preference."""
        if (not self._renameIgnored or not isinstance(path, str)
                or not path or not os.path.isabs(path)):
            return None
        key = self._renameKey(path)
        record = self._renameIgnored.get(key)
        if not isinstance(record, dict):
            return None
        saved_path, stamp = record.get("path"), record.get("stamp")
        if (not isinstance(saved_path, str) or not os.path.isabs(saved_path)
                or saved_path.startswith(("\\\\", "//")) or self._renameKey(saved_path) != key
                or os.path.splitext(saved_path)[1].lower() not in VIDEO_EXT
                or not isinstance(stamp, str) or not re.fullmatch(r"[0-9]+:[0-9]+:[0-9]+:-?[0-9]+:-?[0-9]+", stamp)):
            return None
        return record

    def _ignoreStatus(self, path, record):
        try:
            _, stamp = self._ignoreNativeStamp(path)
        except OSError:
            # An unplugged/offline/missing file cannot be reidentified by a
            # provider. Keep any cached representation hidden until readable.
            return "unavailable"
        except (ValueError, TypeError):
            return "changed"
        return "active" if stamp == record["stamp"] else "changed"

    def _ignoredFile(self, path):
        record = self._ignoreRecord(path)
        # A readable replacement at the same spelling is always evaluated as
        # a new file, before provider work, even before the next Library scan.
        return bool(record and self._ignoreStatus(path, record) in ("active", "unavailable"))

    def _refreshIgnored(self):
        if not self._renameIgnored:
            self._ignoredPaths, self._ignoredVideos = frozenset(), []
            return
        indexed = {key: p for p in self._allParsed
                   if (key := self._renameKey(p)) in self._renameIgnored}
        rows, hidden = [], set()
        for key, raw in self._renameIgnored.items():
            if not isinstance(raw, dict) or not isinstance(raw.get("path"), str):
                continue
            path = raw["path"]
            record = self._ignoreRecord(path)
            if record is not raw or self._renameKey(path) != key:
                continue
            active_path = indexed.get(key)
            state = self._ignoreStatus(active_path, record) if active_path else "outside"
            if state in ("active", "unavailable"):
                hidden.add(key)
            reason = {"active": "Ignored video", "unavailable": "Original file unavailable",
                      "changed": "Original file changed; replacement is not ignored",
                      "outside": "Not in the current library"}[state]
            rows.append({"path": path, "file": os.path.basename(path), "fileName": os.path.basename(path),
                         "folder": os.path.dirname(path), "title": "", "reason": reason,
                         "kind": "", "season": -1, "episode": 0, "stamp": record["stamp"],
                         "eligible": True, "active": state == "active"})
        self._ignoredPaths = frozenset(hidden)
        self._ignoredVideos = sorted(rows, key=self._renameInventorySort)

    def _changeIgnored(self, records):
        # Commit the preference before changing the UI or provider model. A
        # failure leaves the previous durable and in-memory state unchanged.
        self._writeRenameJson("rename-ignored.json", records)
        self._renameIgnored = records
        self._renamePreview = None
        self._build(list(self._allParsed.values()))
        if self._renameReviewPending and not any(row.get("eligible") for row in self._unresolvedVideos):
            self.dismissRenameReview()
        self.changed.emit()

    @Slot(str, str, result="QVariantMap")
    def ignoreRenameFile(self, path, stamp):
        from .rename_transaction import RenameError, _local_ntfs
        guard = self._renameGuard()
        if guard:
            return self._renameProblem(guard)
        try:
            if not isinstance(path, str) or not os.path.isabs(path):
                raise ValueError("Select a video from the local Library.")
            folder, media, _, _ = self._renameListing(os.path.dirname(path))
            if path not in media:
                raise ValueError("The selected video changed. Refresh the list.")
            # Identity must be reliably native and not a shared/network file.
            _local_ntfs(path)
            selector, native = self._ignoreNativeStamp(path)
            if not stamp or selector != stamp:
                raise ValueError("The selected video changed. Refresh the list.")
            key = self._renameKey(path)
            previous = self._ignoreRecord(path)
            if previous and previous["stamp"] == native:
                return {"ok": True}
            record = {"path": path, "stamp": native}
            group = self._find(self.groupIdFor(path))
            if group:
                record["poster"] = os.path.basename(self.posterFor(group))
            new = dict(self._renameIgnored, **{key: record})
            self._changeIgnored(new)
            _log("library", "Ignored one selected video; retained the original file and local watch data.")
            return {"ok": True}
        except (OSError, ValueError, TypeError, RenameError) as e:
            _log("library", "Ignore request refused; no media changed.", "warn")
            return {"ok": False, "error": str(e) if isinstance(e, (ValueError, RenameError)) else "Couldn't save the ignored video preference."}

    @Slot(str, str, result="QVariantMap")
    def unignoreRenameFile(self, path, stamp):
        # This is solely removal of an exact saved preference. A missing or
        # replaced original can be removed from Settings safely without
        # opening media, affecting its replacement or requiring it online.
        if self._scanning or self._renameBusy or self._renameRecovery:
            return self._renameProblem("Wait until the current Library operation is complete.")
        record = self._ignoreRecord(path)
        if not record or not stamp or record["stamp"] != stamp or record["path"] != path:
            return self._renameProblem("This ignored-file entry changed. Refresh the list.")
        try:
            new = dict(self._renameIgnored)
            new.pop(self._renameKey(path), None)
            self._changeIgnored(new)
            _log("library", "Removed one ignored-video preference; no file changed.")
            # A recognized local item can now have its ordinary artwork and
            # metadata refreshed (only after a complete live scan).
            if self._scanState == "ready" and not self._scanning:
                self.startPosters()
                self._startThumbs()
            return {"ok": True}
        except (OSError, ValueError, TypeError):
            _log("library", "Couldn't restore the ignored-video preference.", "warn")
            return {"ok": False, "error": "Couldn't save the ignored video preference."}

    @Slot(str, result=bool)
    def isRenamePending(self, path):
        """Prevent online guesses for unidentified, retired or ignored files."""
        if not path:
            return False
        key = self._renameKey(path)
        return (self._ignoredFile(path) or key in self._pendingRenamePaths or key in self._renamedOldPaths
                or (key in self._renameIdentified and key in self._providerResolved
                    and not self._confirmedRenameRecord(path)))

    def _placeholderLabel(self, label, placeholder, field):
        """Metadata echoing the unnamed stem is not an actual media identity.

        Reconcile an equivalent explicit episode label, prefix/parenthesis
        spelling or the Library's cleaned form of that same filename. A
        different real metadata title (even a different numeric film title)
        remains usable and is never automatically renamed.
        """
        from .rename_plan import placeholder_identity
        label = str(label or "").strip()
        if not label:
            return True
        # Same family and episode are required; an embedded title "F1"
        # in A01.mkv may be the real film name, not our file stem.
        expected = (placeholder.family, placeholder.episode)
        if placeholder_identity(label) == expected:
            return True
        # _clean strips a final ')' from parsed movie titles. Recognize that
        # one exact lost delimiter, not arbitrary malformed/partial titles.
        if re.fullmatch(r"[A-Za-z] *\( *[0-9]+", label) and placeholder_identity(label + ")") == expected:
            return True
        original = parse(placeholder.path, self.root())
        fallback = str(original.get(field) or "").strip()
        return bool(fallback) and label.casefold() == fallback.casefold()

    def _bareNeedsName(self, it, placeholder):
        if self._providerResolved.get(self._renameKey(placeholder.path)):
            return False
        if not placeholder.bare:
            # Explicit codes are strong numbering evidence, not permission to
            # overwrite a credible different embedded movie identity.
            if it and it.get("kind") == "movie" and it.get("fromMeta"):
                return self._placeholderLabel(it.get("title"), placeholder, "title")
            return True
        if not it:
            return True
        if it["kind"] == "episode" and it.get("show") not in ("", "Unknown", None):
            # Already recognized by actual episode metadata or season folder.
            return False
        if it.get("kind") == "movie":
            title = str(it.get("title") or "").strip()
            year = it.get("year") or 0
            # Explicit user picks live in title-keyed settings, not path-keyed
            # records. Keep them only when the title uniquely identifies this
            # indexed file; an unrelated same-name real movie must not approve
            # the numbered episode by accident.
            sp = (self._settings.get("simklPicks") or {}).get(title)
            mp = (self._settings.get("malPicks") or {}).get(f"film|{title}|{year}")
            if self._movieTitles[title.casefold()] == 1 and isinstance(sp, dict) and sp.get("kind") == "movie":
                ids = sp.get("ids") or {}
                if isinstance(ids, dict) and (ids.get("simkl") or ids.get("simkl_id")):
                    return False
            if self._movieIdentities[(title.casefold(), year)] == 1 and isinstance(mp, dict) and mp.get("mal"):
                return False
        if it.get("kind") == "movie" and it.get("fromMeta"):
            title = str(it.get("title") or "").strip()
            # A credible supplied actual title should continue to be honored;
            # a tag that repeats the numeric episode filename is not one.
            return self._placeholderLabel(title, placeholder, "title")
        if it.get("kind") == "special" and it.get("fromMeta"):
            title = str(it.get("epTitle") or "").strip()
            return self._placeholderLabel(title, placeholder, "epTitle")
        return True

    def _renameDetected(self, files, *, manual=False):
        from .rename_plan import detect_placeholders
        # Keep ignored siblings as numbering evidence, but never offer them
        # for a move. Ignoring 01 in 01/02/03 must not invent movies 02/03.
        return tuple(p for p in detect_placeholders(files, allow_bare=manual)
                     if not self._ignoredFile(p.path)
                     and self._bareNeedsName(self._parsedByKey.get(self._renameKey(p.path)), p))

    @staticmethod
    def _opaqueRenameName(stem):
        """Specific locally meaningless filenames, never a failed search.

        Bare numerals, short letter names, ordinary words and titled releases
        may be genuine movies. The separate contextual placeholder detector
        handles proven numeric cohorts; do not expand it by guessing titles.
        """
        value = stem.strip()
        if not any(c.isalnum() for c in value):
            return True
        if re.fullmatch(r"(?i)[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", value):
            return True
        if re.fullmatch(r"(?i)[0-9a-f]{24,64}", value) and any(c.isdigit() for c in value):
            return True
        if re.fullmatch(r"(?i)(?:video|file|download|recording|clip|untitled|new[ ._-]+video)[ ._-]*\(?[0-9]{1,5}\)?", value):
            return True
        # Release-tag-only bundles are not a title, but a single bracketed
        # name such as [REC] can be a real movie.
        if not _clean(value) and _QUALITY.search(value):
            return True
        return False

    def _unrecognizedRenameReason(self, path, it):
        """Require positive local evidence of missing identity.

        No network response, missing poster, account state, timeout or
        provider match cache ever enters this decision.
        """
        if not it or self._providerResolved.get(self._renameKey(path)):
            return ""
        stem = os.path.splitext(os.path.basename(path))[0]
        kind = it.get("kind")
        if kind in ("episode", "special"):
            if it.get("ambiguousEpisodeCode"):
                return "Multiple episode codes; choose its exact identity"
            show = str(it.get("show") or "").strip()
            if show and show.casefold() != "unknown":
                return ""
            # "Unknown S01E01" can literally be someone's named show;
            # don't confuse that supplied title with our fallback sentinel.
            marker = SE.search(stem) or XE.search(stem)
            if marker and _clean(stem[:marker.start()]) and not (marker.re is SE and release_only_prefix(stem[:marker.start()])):
                return ""
            if it.get("fromMeta") and show and it.get("year"):
                return ""
            if kind == "special" and it.get("epTitle") and not self._opaqueRenameName(str(it["epTitle"])):
                return ""
            return "Missing series title"
        if kind != "movie":
            return ""
        title = str(it.get("title") or "").strip()
        if it.get("year") and title and not self._opaqueRenameName(title):
            return ""
        if it.get("fromMeta") and title and not self._opaqueRenameName(title):
            # A meaningful tag may rescue an otherwise opaque filename.
            fallback = str(parse(path, self.root()).get("title") or "").strip()
            if title.casefold() != fallback.casefold():
                return ""
        if not title or self._opaqueRenameName(stem):
            return "Filename has no recognizable title"
        return ""

    def _renameInventoryRow(self, path, it, placeholder=None, reason="", folder_ok=True):
        folder, name = os.path.dirname(path), os.path.basename(path)
        kind = (it or {}).get("kind")
        season, episode = -1, 0
        if placeholder is not None:
            season = placeholder.season if placeholder.season is not None else -1
            episode = placeholder.episode
        elif kind == "episode":
            try:
                season, episode = int(it.get("season", -1)), int(it.get("episode") or 0)
            except (ValueError, TypeError):
                pass
        title = "" if reason else str((it or {}).get("show" if kind in ("episode", "special") else "title") or "")
        suggestion = "" if reason else "movies" if kind == "movie" else str((it or {}).get("category") or "")
        stamp = ""
        if folder_ok:
            try:
                stamp = self._renameSelectionStamp(path)
            except (OSError, ValueError, TypeError):
                pass
        return {"path": path, "file": name, "fileName": name, "folder": folder,
                "title": title, "reason": reason or "Choose its correct identity",
                "kind": suggestion, "season": season, "episode": episode,
                "stamp": stamp, "eligible": bool(stamp)}

    @staticmethod
    def _renameInventorySort(row):
        return (row["folder"].casefold(), row["episode"] if row["episode"] > 0 else 99999,
                row["fileName"].casefold())

    @staticmethod
    def _candidate(folder, detected, manual=False):
        seasons = {p.season for p in detected}
        season = str(next(iter(seasons))) if len(seasons) == 1 and None not in seasons else ""
        # Only one compatible numbering family/season and unique real episode
        # indices may share a single Simkl selection. Mixed/duplicate files
        # remain eligible for explicit individual identification.
        bulk = (bool(detected) and len({p.family for p in detected}) == 1
                and len(seasons - {None}) <= 1
                and len({p.episode for p in detected}) == len(detected))
        return {"folder": folder, "label": os.path.basename(folder.rstrip("/\\")) or folder,
                "count": len(detected), "season": season, "manual": manual, "bulk": bulk}

    def _updateRenameCandidates(self):
        groups = {}
        for path in self._allParsed:
            groups.setdefault(os.path.dirname(path), []).append(path)
        rows, pending, unresolved = [], set(), []
        for folder, paths in groups.items():
            detected = self._renameDetected(paths)
            ph_by_key = {self._renameKey(ph.path): ph for ph in detected}
            group_files = []
            needed = []
            for path in paths:
                key = self._renameKey(path)
                if key in self._ignoredPaths:
                    continue
                it = self._parsedByKey.get(key) or {}
                ph = ph_by_key.get(key)
                reason = self._unrecognizedRenameReason(path, it)
                if ph is not None and ph.bare:
                    reason = "Numbered file needs a series title"
                elif (ph is not None and (ph.season is not None or re.fullmatch(
                          r"0+ +\([0-9]+\)", os.path.splitext(os.path.basename(path))[0]))
                      and it.get("kind") == "movie"
                      and self._placeholderLabel(it.get("title"), ph, "title")):
                    # A season-coded placeholder which the local parser
                    # couldn't classify as an actual show is not a movie.
                    # A bare numeric title without a season marker stays
                    # protected by the ordinary numeric-film rules.
                    reason = "Season-coded file needs a series title"
                if reason:
                    pending.add(key)
                if reason or ph is not None:
                    needed.append((path, it, ph, reason))
            # Snapshot only review/manual candidates, not the whole library.
            # A folder that disappeared, or traverses a link outside the
            # configured root, is non-actionable during a cached refresh.
            if needed:
                try:
                    self._renameFolder(folder)
                    folder_ok = True
                except (OSError, ValueError):
                    folder_ok = False
                for path, it, ph, reason in needed:
                    row = self._renameInventoryRow(path, it, ph, reason, folder_ok)
                    if reason:
                        unresolved.append(row)
                    if ph is not None:
                        group_files.append(row)
            if detected:
                candidate = self._candidate(folder, detected)
                if candidate["bulk"]:
                    rows.append(dict(candidate, files=sorted(group_files, key=self._renameInventorySort)))
        self._pendingRenamePaths = frozenset(pending)
        self._unresolvedVideos = sorted(unresolved, key=self._renameInventorySort)
        self._renameCandidates = sorted(rows, key=lambda r: (r["label"].casefold(), r["folder"].casefold()))

    @Slot(str, result="QVariantList")
    def renameFolders(self, item_id):
        item = self._find(item_id)
        if not item:
            return []
        files = item.get("eps") or item.get("versions") or []
        folders = {os.path.dirname(f["path"]) for f in files}
        return [r for r in self._renameCandidates if r["folder"] in folders]

    @Slot(str, result="QVariantMap")
    def inspectRenameFolder(self, folder):
        try:
            folder, media, _, _ = self._renameListing(folder)
            detected = self._renameDetected(media, manual=True)
            files = [self._renameInventoryRow(ph.path, self._parsedByKey.get(self._renameKey(ph.path)), ph)
                     for ph in detected]
            # Explicit folder browsing inventories every path. It is not
            # sufficient proof that arbitrary numeric/movie names belong to
            # one series; a bulk card requires the automatic coherent cohort.
            candidate = self._candidate(folder, detected, manual=True)
            auto = self._renameDetected(media)
            candidate["bulk"] = (candidate["bulk"] and len(detected) > 1
                                 and {self._renameKey(p.path) for p in detected} == {self._renameKey(p.path) for p in auto})
            return dict(candidate, files=sorted(files, key=self._renameInventorySort))
        except (ValueError, OSError) as e:
            return {"error": str(e) if isinstance(e, ValueError) else "Couldn't read the selected folder."}

    @Slot(str, result="QVariantList")
    def renameFiles(self, folder):
        """Explicit immediate-folder inventory; no network or whole-drive walk."""
        try:
            from .rename_plan import detect_placeholders
            folder, media, _, _ = self._renameListing(folder)
            placeholders = {self._renameKey(ph.path): ph for ph in detect_placeholders(media, allow_bare=True)}
            rows = []
            for path in media:
                if self._ignoredFile(path):
                    continue
                key = self._renameKey(path)
                it = self._parsedByKey.get(key) or parse(path, self.root())
                rows.append(self._renameInventoryRow(path, it, placeholders.get(key),
                                                     self._unrecognizedRenameReason(path, it)))
            return sorted(rows, key=self._renameInventorySort)
        except (OSError, ValueError, TypeError):
            return []

    @staticmethod
    def _renameProblem(message):
        _log("library", "Rename request refused; preview or state needs refreshing.", "warn")
        return {"ok": False, "error": message}

    def _renameFailure(self, operation, error):
        recovery = getattr(error, "recovery_id", None)
        if recovery:
            self._renameRecovery = recovery
            _log("library", f"{operation} needs recovery; transaction {recovery}.", "warn")
            return {"ok": False, "error": f"{error} Recovery transaction: {recovery}. Do not rename these files again until recovered."}
        _log("library", f"{operation} refused ({type(error).__name__}); original names retained.", "warn")
        return {"ok": False, "error": str(error) if not isinstance(error, OSError) else "Couldn't safely finish the operation."}

    renameMediaBusy = staticmethod(lambda: False)

    def _renameGuard(self):
        if self._renameRecovery:
            return "Recover the interrupted rename before starting another rename."
        if self._scanning or self._renameBusy:
            return "Wait for the current Library scan to finish, then try again."
        if self.playing():
            return "Close the current video before renaming Library files."
        if self.renameMediaBusy():
            return "Wait for the current subtitle download or sync to finish."
        if not self._scanned or getattr(self, "_lastRoot", None) != self.root():
            return "Wait until the configured Library is scanned."
        if self._scanState != "ready":
            return "Refresh the available Library folder before renaming."
        return ""

    def _resumeName(self, path):
        # Bundled libmpv writes MD5 of the case-preserving absolute Windows
        # path as uppercase hexadecimal. Never guess from basename alone.
        return os.path.join(self._settings.folder, "resume",
                            hashlib.md5(os.path.abspath(path).encode("utf-8")).hexdigest().upper())

    renameCatalogChoice = staticmethod(lambda token: None)

    @staticmethod
    def _renameSelectionStamp(path):
        st = os.lstat(path)
        if (not stat.S_ISREG(st.st_mode) or getattr(st, "st_file_attributes", 0) & (0x400 | 0x1000 | 0x40000 | 0x400000)
                or st.st_nlink != 1):
            raise ValueError("The selected file isn't an ordinary local video.")
        return ":".join(str(x) for x in Library._renameStamp(st))

    def _checkRenameHistory(self, pairs):
        sources = {self._renameKey(a) for a, _ in pairs}
        resume_sources = {self._resumeName(a) for a, _ in pairs if os.path.splitext(a)[1].lower() in VIDEO_EXT}
        choices = self._readRenameJson("subs_picked.json")
        synced = self._readRenameJson("synced.json")
        for _, b in pairs:
            key = self._renameKey(b)
            if os.path.splitext(b)[1].lower() in VIDEO_EXT and key in self._hist and key not in sources:
                raise ValueError("A destination already has saved watch history. Choose a different name rather than overwrite it.")
            if (os.path.splitext(b)[1].lower() in VIDEO_EXT and self._resumeName(b) not in resume_sources
                    and os.path.lexists(self._resumeName(b))):
                raise ValueError("A destination already has a saved playback position. Choose a different name.")
            if key not in sources and key in self._renameIdentified:
                raise ValueError("A destination already has a saved exact media identity. Choose a different name.")
            if key not in sources and (key in choices or key in synced):
                raise ValueError("A destination already has saved subtitle information. Choose a different name.")

    @Slot(str, str, str, bool, result="QVariantMap")
    @Slot(str, str, str, result="QVariantMap")
    def previewRename(self, folder, title, seasonText, manual=False):
        from .rename_plan import plan_rename
        from .rename_transaction import RenameError, prepare_rename
        self._renamePreview = None
        base = {"token": "", "rows": [], "videos": 0, "sidecars": 0, "errors": [], "skipped": []}
        guard = self._renameGuard()
        if guard:
            _log("library", "Rename preview refused: playback, scan, or recovery is active.", "warn")
            return dict(base, errors=[guard])
        try:
            folder, media, siblings, regular = self._renameListing(folder)
            seasonText = seasonText.strip()
            if seasonText and not re.fullmatch(r"[0-9]{1,2}", seasonText):
                raise ValueError("Enter a season number from 0 to 99, or leave blank to infer it.")
            # Exclude files with a credible existing identity. Keep the full
            # sibling snapshot for the collision and contextual-batch checks.
            from .rename_plan import detect_placeholders
            ineligible = {self._renameKey(ph.path) for ph in detect_placeholders(media, allow_bare=True)
                          if not self._bareNeedsName(self._parsedByKey.get(self._renameKey(ph.path)), ph)}
            selected = tuple(p for p in media if self._renameKey(p) not in ineligible
                             and not self._ignoredFile(p))
            plan = plan_rename(selected, siblings, title, int(seasonText) if seasonText else None,
                               regular_siblings=regular, allow_bare=bool(manual))
            if plan.errors or plan.needs_season or not plan.pairs:
                _log("library", "Rename preview needs a different title, season, or unambiguous files.", "warn")
                return dict(base, errors=list(plan.errors) or ["No recognizable episode filenames to rename."],
                            skipped=list(plan.skipped))
            for row in plan.rows:
                identity = parse(row.target, self.root())
                if (identity.get("kind"), identity.get("season"), identity.get("episode")) != ("episode", row.season, row.episode) \
                        or not _clean(title) or identity.get("show") == "Unknown":
                    raise ValueError("This title doesn't produce a recognizable episode. Enter a plain show title.")
                # The confirmed title must be the title the Library will
                # actually identify, not a cleaned-away prefix/folder guess.
                entered = _title_case(_clean(title))
                if identity.get("show") != entered and not (identity.get("year") and entered == f"{identity.get('show')} {identity['year']}"):
                    raise ValueError("This title is ambiguous to the Library. Enter a plain show title.")
            self._checkRenameHistory(plan.pairs)
            checked = prepare_rename(plan.pairs, allowed_dirs=[folder])
            token = secrets.token_urlsafe(24)
            rows = [{"oldName": os.path.basename(a), "newName": os.path.basename(b),
                     "sidecar": os.path.splitext(a)[1].lower() not in VIDEO_EXT} for a, b in checked.pairs]
            videos = sum(not r["sidecar"] for r in rows)
            self._renamePreview = (token, self.root(), folder, checked, time.monotonic(),
                                   frozenset(map(self._renameKey, siblings)), frozenset(map(self._renameKey, regular)))
            _log("library", f"Rename preview: {videos} episodes, {len(rows) - videos} sidecars; no files changed.")
            return dict(base, token=token, rows=rows, videos=videos, sidecars=len(rows)-videos,
                        skipped=list(plan.skipped))
        except (ValueError, RenameError, OSError) as e:
            _log("library", f"Rename preview refused ({type(e).__name__}); no files changed.", "warn")
            return dict(base, errors=[str(e) if isinstance(e, (ValueError, RenameError)) else "Couldn't read or validate the selected folder."])

    @Slot("QVariantList", result="QVariantMap")
    def previewIdentifiedRename(self, selections):
        """Freeze exact catalogue selections and source identities; no file writes."""
        from .rename_plan import plan_identified_rename
        from .rename_transaction import RenameError, prepare_rename
        self._renamePreview = None
        base = {"token": "", "rows": [], "videos": 0, "sidecars": 0, "errors": [], "skipped": []}
        guard = self._renameGuard()
        if guard:
            return dict(base, errors=[guard])
        try:
            if not selections or len(selections) > 512:
                raise ValueError("Select 1 to 512 videos for a rename preview.")
            folders, chosen, stamps = {}, [], {}
            def number(value, limit, allow_zero):
                if value in ("", None, -1, "-1"):
                    return None
                if isinstance(value, bool) or not re.fullmatch(r"[0-9]{1,3}", str(value)):
                    raise ValueError("Enter a valid season and episode number.")
                n = int(value)
                if not (0 if allow_zero else 1) <= n <= limit:
                    raise ValueError("Season must be 0–99 and episode must be 1–999.")
                return n
            for item in selections:
                if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                    raise ValueError("Select a video from the local Library.")
                path = item["path"]
                if not os.path.isabs(path):
                    raise ValueError("Select a video from the local Library.")
                folder = self._renameFolder(os.path.dirname(path))
                if folder not in folders:
                    if len(folders) >= 32:
                        raise ValueError("Review at most 32 folders in one batch. Split larger selections.")
                    folders[folder] = self._renameListing(folder)
                    if sum(len(row[2]) for row in folders.values()) > 16384:
                        raise ValueError("The selected folders contain too many files for one safe preview. Split the batch.")
                listing = folders[folder]
                if path not in listing[1] or self._ignoredFile(path):
                    raise ValueError("A selected file is no longer available for rename. Refresh the list or restore ignored files first.")
                stamp = item.get("stamp")
                if not isinstance(stamp, str) or stamp != self._renameSelectionStamp(path):
                    raise ValueError("A selected file changed. Refresh the list and select it again.")
                if self._renameKey(path) in stamps:
                    raise ValueError("A video was selected more than once.")
                stamps[self._renameKey(path)] = stamp
                identity = self.renameCatalogChoice(item.get("choice"))
                if not identity:
                    raise ValueError("Select an exact Simkl search result again; the selection expired.")
                kind = identity["kind"]
                chosen.append(dict(identity, path=path,
                                   season=None if kind == "movies" else number(item.get("season"), 99, True),
                                   episode=None if kind == "movies" else number(item.get("episode"), 999, False)))
            siblings = tuple(p for row in folders.values() for p in row[2])
            regular = tuple(p for row in folders.values() for p in row[3])
            plan = plan_identified_rename(chosen, siblings, regular_siblings=regular)
            if plan.errors or not plan.pairs:
                return dict(base, errors=list(plan.errors) or ["No files need renaming."], skipped=list(plan.skipped))
            self._checkRenameHistory(plan.pairs)
            checked = prepare_rename(plan.pairs, allowed_dirs=list(folders))
            for row in plan.rows:
                if stamps.get(self._renameKey(row.source)) != self._renameSelectionStamp(row.source):
                    raise ValueError("A selected file changed. Refresh the list.")
            identities = {self._renameKey(row.target): {"kind": row.kind, "id": row.id,
                           "title": row.title, "year": row.year, "season": row.season, "episode": row.episode,
                           "stamp": [int(x) for x in stamps[self._renameKey(row.source)].split(":")]}
                          for row in plan.rows}
            token = secrets.token_urlsafe(24)
            rows = [{"oldName": os.path.basename(a), "newName": os.path.basename(b),
                     "folder": os.path.dirname(a),
                     "sidecar": os.path.splitext(a)[1].lower() not in VIDEO_EXT} for a, b in checked.pairs]
            videos = sum(not r["sidecar"] for r in rows)
            self._renamePreview = (token, self.root(), tuple(folders), checked, time.monotonic(),
                                   frozenset(map(self._renameKey, siblings)), frozenset(map(self._renameKey, regular)),
                                   identities)
            _log("library", f"Identified rename preview: {videos} videos, {len(rows)-videos} sidecars; no files changed.")
            return dict(base, token=token, rows=rows, videos=videos, sidecars=len(rows)-videos,
                        skipped=list(plan.skipped))
        except (ValueError, RenameError, OSError, KeyError, TypeError) as e:
            _log("library", "Identified rename preview refused; no files changed.", "warn")
            return dict(base, errors=[str(e) if isinstance(e, (ValueError, RenameError))
                                      else "Couldn't validate the selected files. Refresh and try again."])

    @Slot(str)
    def discardRename(self, token):
        if self._renamePreview and self._renamePreview[0] == token:
            self._renamePreview = None

    def _renameRegistry(self, name, mapping, picked=False):
        records = self._readRenameJson(name)
        before = dict(records)
        for old, new in mapping.items():
            if old not in before or new in before and new not in mapping:
                continue
            records.pop(old, None)
            records[new] = before[old]
        if picked:
            for key, rec in list(records.items()):
                if isinstance(rec, dict) and isinstance(rec.get("file"), str):
                    replacement = mapping.get(self._renameKey(rec["file"]))
                    if replacement:
                        records[key] = dict(rec, file=replacement)
        if records != before:
            self._writeRenameJson(name, records)

    def _migrateRenamed(self, pairs, original_names=None, identities=None):
        """Only confirmed, completed moves reach here. Never send account writes
        or transfer subtitle-provider identities from a previous guess."""
        mapping = {self._renameKey(a): self._renameKey(b) for a, b in pairs}
        videos = [(a, b) for a, b in pairs if os.path.splitext(a)[1].lower() in VIDEO_EXT]
        warn = []
        old_paths = {self._renameKey(p): p for p in self._allParsed}
        self._metaGet("")
        obsolete_shows = []
        for a, b in videos:
            old, new = self._renameKey(a), self._renameKey(b)
            self._renamedOldPaths.add(old)
            self._renamedOldPaths.discard(new)
            if old in self._hist:
                self._hist[new] = self._hist.pop(old)
                self._histDirty = True
            if old in self._noAuto:
                self._noAuto.discard(old)
                self._noAuto.add(new)
            self._sure.pop(old, None)
            self._sure.pop(new, None)
            # Transfer exact native mpv resume config, not shared parent-folder
            # redirect files. Use the actual indexed path spelling if present.
            src, dst = self._resumeName(old_paths.get(old, a)), self._resumeName(b)
            try:
                if os.path.isfile(src) and not os.path.lexists(dst):
                    os.rename(src, dst)
            except OSError:
                warn.append("playback position")
            if old in self._meta:
                self._meta[new] = self._meta.pop(old)
                self._metaDirty = True
            # Thumbnails and stills are keyed by path, not media. Retain the
            # decoded image but don't overwrite an older destination cache.
            for picture in (self.thumbFor, self.stillFor):
                src, dst = picture(a), picture(b)
                try:
                    if os.path.isfile(src) and not os.path.lexists(dst):
                        os.rename(src, dst)
                except OSError:
                    pass
            self._renameIdentified.pop(old, None)
            selected = (identities or {}).get(new)
            if selected:
                try:
                    # Native rename preserves file identity; never stamp a
                    # replacement that may have appeared after handles closed.
                    if selected.get("stamp") == self._renameStamp(os.lstat(b)):
                        self._renameIdentified[new] = dict(selected)
                    else:
                        warn.append("exact catalog identity")
                except OSError:
                    warn.append("exact catalog identity")
            self._renameNames.pop(old, None)
            if original_names is None:
                if selected:
                    if new in self._renameIdentified:
                        self._renameNames[new] = list(selected["stamp"])
                    else:
                        self._renameNames.pop(new, None)
                else:
                    try:
                        self._renameNames[new] = self._renameStamp(os.stat(b))
                    except OSError:
                        warn.append("identity")
            elif new in original_names:
                self._renameNames[new] = original_names[new]
            else:
                self._renameNames.pop(new, None)

            # Update the in-memory snapshot immediately: if the subsequent
            # metadata refresh fails, it must not resurrect nonexistent paths.
            prev = self._allParsed.pop(old_paths.get(old, a), None)
            prev_grouped = self._byPath.pop(old_paths.get(old, a), None)
            it = parse(b, self.root())
            self._allParsed[b] = it
            self._byPath[b] = it
            if prev:
                self._ctimes.pop(prev["path"], None)
                old_item = prev_grouped or prev
                if old_item["kind"] == "episode":
                    obsolete_shows.append((self._showHistoryKey(old_item),
                                            old_item["season"], old_item["episode"], self._hist.get(new, {}).get("last", 0)))
        self._build(list(self._allParsed.values()))
        for _, b in videos:
            it, h = self._byPath.get(b), self._h(b)
            if it and it["kind"] == "episode" and h.get("watched"):
                show_key = self._showHistoryKey(it)
                if h.get("last", 0) >= self._hist.get(show_key, {}).get("last", 0):
                    self._placeIn(b, h)
                    self._histDirty = True
        # Remove a stale show-level pointer only when it is exactly the
        # renamed watched episode and no file of that old show remains.
        for key, season, episode, last in obsolete_shows:
            marker = self._hist.get(key)
            if marker == {"season": season, "episode": episode, "last": last} and not self._find(key[5:]):
                self._hist.pop(key, None)
                self._histDirty = True
        try:
            self._writeRenameJson("rename-names.json", self._renameNames)
        except OSError:
            warn.append("filename identity")
        try:
            self._writeRenameJson("rename-identities.json", self._renameIdentified)
        except OSError:
            warn.append("exact catalog identity")
        try:
            self.saveHistory()
        except OSError:
            warn.append("history")
        try:
            self._metaSave()
        except OSError:
            warn.append("thumbnail metadata")
        # Preserve synchronized-subtitle registry and explicit subtitle choices,
        # but never move profile-wide cached downloads by guessing their owner.
        from .subtitles import Subtitles
        for name, pick in (("synced.json", False), ("subs_picked.json", True)):
            try:
                if pick:
                    self._renameRegistry(name, mapping, picked=True)
                else:
                    with Subtitles._regLock:
                        self._renameRegistry(name, mapping)
            except (OSError, ValueError):
                warn.append("subtitle registry")
        self._saveCache(list(self._allParsed.values()))
        self.changed.emit()
        if warn:
            _log("library", "Rename completed; some local metadata needs a retry.", "warn")
        return ("Files renamed, but some profile metadata couldn't be saved. "
                "Your existing files and transaction journal are retained." if warn else "")

    @Slot(str, result="QVariantMap")
    def applyRename(self, token):
        from .rename_transaction import RenameError, execute_rename
        preview = self._renamePreview
        self._renamePreview = None            # one-use approval
        guard = self._renameGuard()
        if guard:
            return self._renameProblem(guard)
        if not preview or preview[0] != token or preview[1] != self.root() or time.monotonic() - preview[4] > 900:
            return self._renameProblem("This preview expired. Preview the files again.")
        _, root, folder, plan, _, names, regular = preview[:7]
        folders = (folder,) if isinstance(folder, str) else folder
        identities = preview[7] if len(preview) > 7 else None
        try:
            listings = [self._renameListing(f) for f in folders]
            siblings = [p for row in listings for p in row[2]]
            files = [p for row in listings for p in row[3]]
            if names != frozenset(map(self._renameKey, siblings)) or regular != frozenset(map(self._renameKey, files)):
                return self._renameProblem("The folder changed after preview. Preview the files again.")
            self._checkRenameHistory(plan.pairs)
            before = {self._renameKey(a): self._renameNames[self._renameKey(a)] for a, _ in plan.pairs
                      if self._renameKey(a) in self._renameNames}
            before_identities = {self._renameKey(a): record for a, _ in plan.pairs
                                 if (record := self._confirmedRenameRecord(a))}
            self._renameBusy = True
            # The durable pre-move native journal retains exact choices if
            # the process stops before profile migration can finish.
            metadata = {"identified": identities, "previousIdentities": before_identities} if identities else None
            result = execute_rename(plan, journal_dir=os.path.join(self._settings.folder, "rename-journal"),
                                    metadata=metadata)
            # From this point the requested media rename is complete. If a
            # bookkeeping write fails, don't pretend the media didn't move.
            self._renameUndo = (root, folders, result.transaction_id, before, result.pairs, before_identities)
            self.renameUndoChanged.emit()
            try:
                warning = self._migrateRenamed(result.pairs, identities=identities)
            except Exception as e:
                warning = "Files renamed, but some local metadata couldn't be migrated. The rename journal and Undo are retained."
                _log("library", f"Rename metadata migration incomplete ({type(e).__name__}).", "warn")
            _log("library", f"Rename confirmed: {len(result.pairs)} files; refreshing selected folders.")
            self._beginScan(folders[0] if len(folders) == 1 else None)
            return {"ok": True, "renamed": len(result.pairs), "warning": warning}
        except (ValueError, RenameError, OSError) as e:
            return self._renameFailure("Rename", e)
        finally:
            self._renameBusy = False

    @Slot(result="QVariantMap")
    def undoRename(self):
        from .rename_transaction import RenameError, undo_rename
        guard = self._renameGuard()
        if guard:
            return self._renameProblem(guard)
        undo = self._renameUndo
        if not undo or undo[0] != self.root():
            return self._renameProblem("There is no current rename to undo.")
        _, folders, tx, before, forward, before_identities = undo
        try:
            for folder in folders:
                self._renameFolder(folder)
            if any(os.path.splitext(b)[1].lower() in VIDEO_EXT and self._ignoredFile(b) for _, b in forward):
                return self._renameProblem("Restore the ignored file before undoing its rename.")
            self._checkRenameHistory([(b, a) for a, b in forward])
            self._renameBusy = True
            result = undo_rename(os.path.join(self._settings.folder, "rename-journal"), tx)
            self._renameUndo = None
            self.renameUndoChanged.emit()
            try:
                warning = self._migrateRenamed(result.pairs, original_names=before, identities=before_identities)
            except Exception as e:
                warning = "Original filenames restored, but some local metadata couldn't be migrated. The transaction journal is retained."
                _log("library", f"Undo metadata migration incomplete ({type(e).__name__}).", "warn")
            _log("library", f"Rename undone: {len(forward)} files; refreshing selected folders.")
            self._beginScan(folders[0] if len(folders) == 1 else None)
            return {"ok": True, "renamed": len(forward), "warning": warning}
        except (ValueError, RenameError, OSError) as e:
            return self._renameFailure("Undo", e)
        finally:
            self._renameBusy = False

    # ------------------------------------------------------------ deleting (Recycle Bin)
    @Slot("QVariantList", result=bool)
    def recycleFiles(self, paths):
        if self._renameBusy or self._renameScope:
            return False
        paths = [str(p) for p in paths]
        # the videos, their subtitles (next to them, and the ones GoodMPV downloaded for them),
        # and folders left with nothing worth keeping: all to the Recycle Bin
        try:
            subs, folders = companions(paths, self.root(), (os.path.join(self._settings.folder, "subs"),))
        except Exception as e:
            print("GoodMPV: delete clean-up skipped:", e)
            subs, folders = [], []
        top = [p for p in paths if not any(os.path.normcase(os.path.abspath(p)).startswith(os.path.normcase(f) + os.sep) for f in folders)]
        ok = recycle(top + subs + folders)
        if ok:
            for p in paths:
                self._allParsed.pop(p, None)
                self._byPath.pop(p, None)
                self._hist.pop(os.path.normcase(p), None)
            self._histDirty = True
            self.saveHistory()
            self._build(list(self._allParsed.values()))
            self._saveCache(list(self._allParsed.values()))
            self._prunePictures()
            self.changed.emit()
            self._startThumbs()          # a show's poster came from the file that was just deleted
        return ok


def worker(argv):                   # worker for make_thumb: argv = ["--thumb", video, out, at, height]
    import sys
    sys.argv = [""] + list(argv)
    if len(sys.argv) == 6 and sys.argv[1] == "--thumb":
        from .paths import use_lib
        use_lib()
        import locale
        locale.setlocale(locale.LC_NUMERIC, "C")
        info = {}
        _gentle_disk(process=True)
        ok = make_thumb_here(sys.argv[2], sys.argv[3], sys.argv[4], int(sys.argv[5]), info)
        print(json.dumps({"ok": bool(ok), "dur": float(info["dur"]) if info.get("dur") else None}))


if __name__ == "__main__":
    import sys
    worker(sys.argv[1:])
