"""Subtitles: fetch from SubSource when a video has none in your language, then auto-sync them.

Auto-sync works offline: a hidden libmpv decodes the first 20 minutes of audio to
8 kHz mono, a simple voice detector marks where people talk, and the subtitle
timing is lined up with it by cross-correlation (constant shift, plus the common
23.976 <-> 25 fps speed mismatch). The shifted file is saved next to the video.
"""
from __future__ import annotations

import io
import json
import os
import re
import stat
import struct
import subprocess
import tempfile
import time
import threading
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot
from .rename_guard import rename_pending

SS_API = os.environ.get("GOODMPV_SUBSOURCE_API", "https://api.subsource.net/api/v1")
UA = "GoodMPV/1.0"
FRAME = 0.01                     # 10 ms analysis frames
SR = 8000
ANALYSE = 1200                   # seconds of audio used for syncing


# ====================================================================== subtitle files
_SRT_T = re.compile(r"(\d+):(\d\d):(\d\d)[,.](\d{1,3})")
_ASS_T = re.compile(r"(\d+):(\d\d):(\d\d)\.(\d\d)")


def _srt_sec(m):
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) + int(m.group(4).ljust(3, "0")) / 1000


def _srt_fmt(t):
    t = max(0.0, t)
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def _ass_fmt(t):
    t = max(0.0, t)
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def read_text(path):
    from .subtext import read_text as _rt     # knows Windows-1256 Arabic, not just Western text
    return _rt(path)


def cues(text):
    """[(start, end)] for an SRT or ASS file."""
    out = []
    if "[Events]" in text:
        for line in text.splitlines():
            if line.startswith("Dialogue:"):
                parts = line.split(",", 9)
                a, b = _ASS_T.match(parts[1].strip()), _ASS_T.match(parts[2].strip())
                if a and b:
                    out.append((_srt_sec(a), _srt_sec(b)))
    else:
        for line in text.splitlines():
            if "-->" in line:
                ts = _SRT_T.findall(line)
                if len(ts) == 2:
                    s = [int(x[0]) * 3600 + int(x[1]) * 60 + int(x[2]) + int(x[3].ljust(3, "0")) / 1000 for x in ts]
                    out.append((s[0], s[1]))
    return out


def retime(text, scale, shift):
    """New file text with every time t -> t * scale + shift."""
    f = lambda t: t * scale + shift
    if "[Events]" in text:
        lines = []
        for line in text.splitlines():
            if line.startswith("Dialogue:"):
                parts = line.split(",", 9)
                a, b = _ASS_T.match(parts[1].strip()), _ASS_T.match(parts[2].strip())
                if a and b:
                    parts[1], parts[2] = _ass_fmt(f(_srt_sec(a))), _ass_fmt(f(_srt_sec(b)))
                    line = ",".join(parts)
            lines.append(line)
        return "\n".join(lines) + "\n"
    return _SRT_T.sub(lambda m: _srt_fmt(f(_srt_sec(m))), text)


# ====================================================================== audio -> speech
def decode_audio(video, seconds=ANALYSE):
    """Decode the start of the audio to an 8 kHz mono WAV with a hidden libmpv. Returns numpy int16 array."""
    import mpv
    import numpy as np
    fd, wav = tempfile.mkstemp(suffix=".wav", prefix="goodmpv-sync-")
    os.close(fd)
    m = mpv.MPV(vo="null", video="no", sub="no", ao="pcm", ao_pcm_file=wav, ao_pcm_waveheader="yes",
                audio_samplerate=SR, audio_channels="mono", audio_format="s16", untimed="yes",
                end=str(seconds), keep_open="no", idle="yes", input_default_bindings="no", ytdl="no",
                vd_lavc_threads=1, ad_lavc_threads=1, demuxer_max_bytes="16MiB")
    # idle=yes keeps mpv alive after the audio ends, so waiting for the end can't race its shutdown
    # (with idle=no it sometimes shut down first: "libmpv core has been shutdown", and sync failed)
    try:
        m.play(video)
        try:
            m.wait_for_playback(timeout=600)
        except mpv.ShutdownError:
            pass                         # finished anyway: the WAV is complete
    finally:
        m.terminate()
    try:
        raw = open(wav, "rb").read()
    finally:
        os.remove(wav)
    # mpv writes WAVE_FORMAT_EXTENSIBLE, which the wave module can't read: find the data chunk ourselves
    i = 12
    while i + 8 <= len(raw):
        cid, size = raw[i:i + 4], int.from_bytes(raw[i + 4:i + 8], "little")
        if cid == b"data":
            body = raw[i + 8:i + 8 + (size if 0 < size < len(raw) else len(raw))]
            return np.frombuffer(body[:len(body) // 2 * 2], dtype=np.int16)
        i += 8 + size + (size & 1)
    return np.zeros(0, dtype=np.int16)


def speech_signal(pcm):
    """1 where someone is probably talking, per 10 ms frame (WebRTC voice detector)."""
    import numpy as np
    import webrtcvad
    vad = webrtcvad.Vad(1)
    n = int(SR * FRAME)
    frames = len(pcm) // n
    raw = pcm[:frames * n].tobytes()
    step = n * 2
    return np.fromiter((vad.is_speech(raw[i * step:(i + 1) * step], SR) for i in range(frames)), dtype=np.float32, count=frames)


def cue_signal(cs, frames, scale=1.0):
    import numpy as np
    sig = np.zeros(frames, dtype=np.float32)
    for a, b in cs:
        i, j = int(a * scale / FRAME), int(b * scale / FRAME)
        if j <= 0 or i >= frames:
            continue
        sig[max(0, i):min(frames, j)] = 1.0
    return sig


def best_offset(speech, cs, max_shift=120.0):
    """Returns (scale, shift_seconds, confidence 0..1): new_time = old_time * scale + shift."""
    import numpy as np
    frames = len(speech)
    if frames == 0 or not cs:
        return 1.0, 0.0, 0.0
    # too few lines inside the analysed audio to trust any match (a lone line "fits" anywhere)
    if sum(1 for a, b in cs if a < frames * FRAME + max_shift and b > -max_shift) < 20:
        return 1.0, 0.0, 0.0
    a = speech - speech.mean()
    lim = int(min(max_shift, frames * FRAME / 4) / FRAME)     # short audio: a wide search finds false matches
    n = 1 << int(np.ceil(np.log2(frames * 2)))
    fa = np.fft.rfft(a, n)
    results = []
    for scale in (1.0, 25 / 23.976, 23.976 / 25):
        sub = cue_signal(cs, frames, scale)
        if sub.sum() < 50:
            continue
        b = sub - sub.mean()
        corr = np.fft.irfft(fa * np.conj(np.fft.rfft(b, n)), n)      # corr[k] = sum a[i+k] * b[i]
        cand = np.concatenate([corr[-lim:], corr[:lim + 1]])
        lags = np.arange(-lim, lim + 1)
        overlap = (frames - np.abs(lags)) / frames                    # fewer overlapping frames at big lags
        cand = cand / np.maximum(overlap, 0.75)
        i = int(np.argmax(cand))
        # how far the best lag stands out from the best lag elsewhere (>2 s away)
        away = np.abs(lags - lags[i]) > int(2 / FRAME)
        z = (cand[i] - cand[away].max()) / (cand.std() + 1e-6)
        if scale != 1.0:
            z -= 0.5                     # a speed change must clearly beat a plain shift
        results.append((z, scale, lags[i] * FRAME))
    if not results:
        return 1.0, 0.0, 0.0
    z, scale, shift = max(results)
    conf = float(max(0.0, min(1.0, z / 2)))
    # second opinion: true (Pearson) correlation at every lag. The match must be its clear winner
    # too, else leave the file alone (music-heavy audio can fool the first test into a big wrong move)
    r, lags = _pearson(speech, cue_signal(cs, frames, scale), lim)
    best = int(np.argmax(r))
    margin = r[best] - r[np.abs(lags - lags[best]) > int(2 / FRAME)].max()
    if abs(lags[best] * FRAME - shift) > 0.5 or margin < 0.03:
        conf = 0.0
    return scale, float(shift), conf


def _pearson(a, b, lim):
    """Correlation of two 0/1 signals for every lag in -lim..lim, over just the overlapping part."""
    import numpy as np
    frames = len(a)
    n = 1 << int(np.ceil(np.log2(frames * 2)))
    xy = np.fft.irfft(np.fft.rfft(a, n) * np.conj(np.fft.rfft(b, n)), n)
    lags = np.arange(-lim, lim + 1)
    xy = np.concatenate([xy[-lim:], xy[:lim + 1]])
    ca, cb = np.concatenate([[0.0], np.cumsum(a)]), np.concatenate([[0.0], np.cumsum(b)])
    lo, hi = np.maximum(0, lags), np.minimum(frames, frames + lags)
    m = np.maximum(hi - lo, 1)
    ma, mb = (ca[hi] - ca[lo]) / m, (cb[hi - lags] - cb[lo - lags]) / m
    r = (xy / m - ma * mb) / (np.sqrt(ma * (1 - ma) * mb * (1 - mb)) + 1e-9)
    r[m < frames * 0.5] = -1.0
    return r, lags


def sync_file(video, sub_path, out_path=None):
    """Line up `sub_path` with the speech in `video`. Returns (out_path, shift, scale, confidence)."""
    text = read_text(sub_path)
    cs = cues(text)
    speech = speech_signal(decode_audio(video))
    scale, shift, conf = best_offset(speech, cs)
    out_path = out_path or sub_path
    if conf >= 0.25 and (abs(shift) >= 0.1 or scale != 1.0):
        with open(out_path, "w", encoding="utf-8", newline="") as f:
            f.write(retime(text, scale, shift))
    elif out_path != sub_path:
        with open(out_path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
    return out_path, shift, scale, conf


def sync_file_isolated(video, sub_path, out_path=None):
    """sync_file in a separate, low-priority process. The analysis is heavy pure-Python work;
    run in-process it would hold Python's lock and freeze the interface for seconds."""
    import subprocess
    import sys
    from .paths import HERE as here, helper
    flags = 0x08000000 | 0x00000040          # CREATE_NO_WINDOW | IDLE_PRIORITY_CLASS: never competes with playback
    r = subprocess.run(helper("goodmpv.subtitles", "--sync", video, sub_path, out_path or sub_path),
                       cwd=here, capture_output=True, text=True, timeout=900, creationflags=flags)
    line = (r.stdout or "").strip().splitlines()[-1:] or [""]
    try:
        d = json.loads(line[0])
    except ValueError:
        raise RuntimeError("sync failed: " + (r.stderr or "").strip()[-300:])
    if "error" in d:
        raise RuntimeError(d["error"])
    return d["out"], d["shift"], d["scale"], d["conf"]


# ====================================================================== SubSource
class SubSourceError(Exception):
    pass


def _ss(path, key, params=None, raw=False):
    url = SS_API + path + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, headers={"X-API-Key": key, "User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            if raw:
                data = r.read(_MAX_DOWNLOAD_BYTES + 1)
                if len(data) > _MAX_DOWNLOAD_BYTES:
                    raise SubSourceError("The subtitle download is too large")
                return data, r.headers.get("Content-Disposition", "")
            data = r.read()
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise SubSourceError("SubSource refused the API key") from None
        if e.code == 429:
            raise SubSourceError("SubSource limit reached, try again later") from None
        if e.code == 404:
            if raw:
                raise SubSourceError("The subtitle download is no longer available") from None
            return {"data": []}
        raise SubSourceError(f"SubSource error {e.code}") from None
    except (urllib.error.URLError, OSError) as e:
        raise SubSourceError(f"Can't reach SubSource ({getattr(e, 'reason', e)})") from None
    try:
        return json.loads(data)
    except ValueError:
        raise SubSourceError("SubSource sent something unexpected") from None


def _items(res):
    if isinstance(res, list):
        return res
    if isinstance(res, dict):
        for k in ("data", "results", "items", "movies", "subtitles", "subs", "found"):
            v = res.get(k)
            if isinstance(v, list):
                return v
            if isinstance(v, dict):
                inner = _items(v)
                if inner:
                    return inner
    return []


def _pick(d, *keys, default=None):
    for k in keys:
        if isinstance(d, dict) and d.get(k) not in (None, ""):
            return d[k]
    return default


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def _release(s):
    n = _pick(s, "releaseInfo", "release_info", "releaseName", "name", "fileName", default="Subtitle")
    if isinstance(n, list):
        n = n[0] if n else "Subtitle"
    return str(n)


def search_subtitles(key, info, language, release_name, prefer_hi=False):
    """info: {title, year, season, episode, kind}. Returns subtitles, best match first:
    [{sid, name, hi, downloads, same}]"""
    q = {"q": info["title"], "searchType": "text"}
    if info.get("year") and info["kind"] != "episode":
        q["year"] = info["year"]
    if info["kind"] == "episode":
        q["type"] = "series"
        q["season"] = info["season"]
    else:
        q["type"] = "movie"
    found = _items(_ss("/movies/search", key, q))
    if not found:
        raise SubSourceError(f"SubSource has nothing for {info['title']}")
    want = _norm(info["title"])

    def score(m):
        t = _norm(_pick(m, "title", "name", "fullName", default=""))
        s = 3 if t == want else (1 if want in t or t in want else 0)
        if info.get("year") and str(_pick(m, "releaseYear", "year", default="")) == str(info["year"]):
            s += 2
        if info["kind"] == "episode" and str(_pick(m, "season", "seasonNumber", default=info["season"])) == str(info["season"]):
            s += 1
        return s
    movie = max(found, key=score)
    mid = _pick(movie, "movieId", "id", "_id", "linkName")
    subs = []
    for page in range(1, 11):                      # 20 per page; popular titles have hundreds
        res = _ss("/subtitles", key, {"movieId": mid, "language": language.lower(), "page": page, "limit": 100})
        subs += _items(res)
        pg = res.get("pagination") if isinstance(res, dict) else None
        if not pg or page >= int(pg.get("pages") or 1):
            break
    if not subs:
        raise SubSourceError(f"No {language} subtitles on SubSource for {info['title']}")
    toks = [t for t in re.findall(r"[a-z0-9]{3,}", os.path.splitext(release_name)[0].lower())
            if t not in (_norm(info["title"]),)]
    ep_tag = f"s{info['season']:02d}e{info['episode']:02d}" if info["kind"] == "episode" else ""

    def names(s):
        n = _pick(s, "releaseInfo", "release_info", "releaseName", "name", "fileName", default=["Subtitle"])
        return [str(x) for x in (n if isinstance(n, list) else [n])] or ["Subtitle"]

    def best_name(s):
        # one subtitle lists several releases: the one closest to this file
        return max(names(s), key=lambda n: (bool(ep_tag) and ep_tag in _norm(n), sum(1 for tok in toks if tok in _norm(n))))

    def sscore(s):
        r = _norm(best_name(s))
        sc = 0
        if ep_tag:
            allr = " ".join(_norm(n) for n in names(s))
            sc += 10 if ep_tag in allr else (-10 if re.search(r"s\d\de\d\d", allr) else 0)
        sc += sum(1 for tok in toks if tok in r)
        if _pick(s, "hearingImpaired", "hi", default=False):
            sc += 1 if prefer_hi else -1
        return sc
    if ep_tag:
        def other_ep(s):
            allr = " ".join(_norm(n) for n in names(s))
            return ep_tag not in allr and re.search(r"s\d\de\d\d", allr) is not None
        subs = [x for x in subs if not other_ep(x)]          # only this episode (and full-season packs)
        if not subs:
            raise SubSourceError(f"No {language} subtitles for {info['title']} S{info['season']:02d}E{info['episode']:02d} on SubSource yet")
    ranked = sorted(subs, key=sscore, reverse=True)
    out = []
    for s in ranked[:12]:
        name = best_name(s)
        r = _norm(name)
        hit = sum(1 for tok in toks if tok in r)
        out.append({"sid": str(_pick(s, "subtitleId", "id", "_id", default="")), "name": name,
                    "hi": bool(_pick(s, "hearingImpaired", "hi", default=False)),
                    "downloads": _pick(s, "downloads", "downloadCount", "download_count", default=None),
                    "same": bool(toks) and hit >= max(3, int(len(toks) * 0.7))})
    return out


def download_subtitle(key, sid, info):
    data, disp = _ss(f"/subtitles/{sid}/download", key, raw=True)
    return _unpack(data, info, disp)


def find_subtitle(key, info, language, release_name):
    """Best match, downloaded. Returns (filename, bytes)."""
    return download_subtitle(key, search_subtitles(key, info, language, release_name)[0]["sid"], info)


# Archives are untrusted. Never extract an archive to disk, even to a temporary
# directory. Only a single validated regular subtitle member may reach mpv.
_SUB_EXTS = (".srt", ".ass", ".ssa", ".vtt")
_RAW_EXTS = _SUB_EXTS + (".sub", ".txt")
_MAX_DOWNLOAD_BYTES = 32 * 1024 * 1024
_MAX_MEMBER_BYTES = 8 * 1024 * 1024
_MAX_ARCHIVE_BYTES = 64 * 1024 * 1024   # declared combined uncompressed size
_MAX_ARCHIVE_ENTRIES = 512
_MAX_LIST_BYTES = 1024 * 1024
_MAX_ZIP_DIRECTORY = 512 * 1024
_ARCHIVE_TIMEOUT = 30
_BAD_WINDOWS_NAME = re.compile(r'[<>:"|?*\\\x00-\x1f\x7f-\x9f]')
_WINDOWS_DEVICES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    p + n for p in ("COM", "LPT") for n in "123456789¹²³"
}


def _safe_member(name, directory=False):
    # Do not normalize unsafe paths into safe-looking ones. Validate each
    # component as supplied, reject traversal, absolute paths, NTFS streams,
    # device names, control escapes, duplicate slashes, and trailing dots.
    if (not isinstance(name, str) or not name or len(name) > 1024 or
            _BAD_WINDOWS_NAME.search(name)):
        raise SubSourceError("The archive contains an unsafe or unsupported filename")
    clean = name[:-1] if directory and name.endswith("/") else name
    parts = clean.split("/")
    if any(not p or p in (".", "..") or p[-1] in " ." or p[0] == " " or
           p.split(".", 1)[0].upper() in _WINDOWS_DEVICES or len(p) > 255 for p in parts):
        raise SubSourceError("The archive contains an unsafe or unsupported filename")
    return clean


def _validate_members(rows):
    """Return safe (original name, size) regular subtitle candidates."""
    if len(rows) > _MAX_ARCHIVE_ENTRIES:
        raise SubSourceError("The subtitle archive contains too many files")
    seen, candidates, total = {}, [], 0
    for name, size, directory in rows:
        clean = _safe_member(name, directory)
        identity = clean.casefold()
        if identity in seen:
            raise SubSourceError("The subtitle archive contains duplicate filenames")
        seen[identity] = directory
        if size < 0 or (directory and size != 0):
            raise SubSourceError("The subtitle archive contains invalid file sizes")
        total += size
        if total > _MAX_ARCHIVE_BYTES:
            raise SubSourceError("The subtitle archive is too large when opened")
        if not directory and clean.lower().endswith(_SUB_EXTS):
            if not 0 < size <= _MAX_MEMBER_BYTES:
                raise SubSourceError("A subtitle in the archive is empty or too large")
            candidates.append((name, size))
    # A regular file may not also be the parent of a second member. Apart
    # from being malformed, that could change bsdtar's exact path selection.
    for name in seen:
        parts = name.split("/")
        if any(seen.get("/".join(parts[:i])) is False for i in range(1, len(parts))):
            raise SubSourceError("The subtitle archive contains conflicting filenames")
    return candidates


_PAIR = re.compile(r"(?i)s(\d{1,3})[ ._-]*e(\d{1,4})(?!\d)|(?<!\d)(\d{1,2})x(\d{1,4})(?!\d)")
_EP_ONLY = re.compile(r"(?i)(?<![a-z0-9])(?:episode|ep|e)[ ._-]*(\d{1,4})(?!\d)")
_SEASON_ONLY = re.compile(r"(?i)(?<![a-z0-9])(?:season|s)[ ._-]*(\d{1,3})(?!\d)")
_MULTI_EP = re.compile(r"(?i)^[ ._-]*e\d|^\s*(?:-|~|to)\s*\d{1,3}(?![a-z0-9])")


def _episode_match(name, season, episode):
    pairs = list(_PAIR.finditer(name))
    # Filenames carrying ranges or multiple episode markers are ambiguous.
    if any(_MULTI_EP.match(name[m.end():]) for m in pairs):
        return "other"
    tags = {(int(m.group(1) or m.group(3)), int(m.group(2) or m.group(4))) for m in pairs}
    eps = {int(m.group(1)) for m in _EP_ONLY.finditer(name)}
    seasons = {int(m.group(1)) for m in _SEASON_ONLY.finditer(name)}
    if (tags and tags != {(season, episode)}) or (eps and eps != {episode}) or (seasons and seasons != {season}):
        return "other"
    return "exact" if tags or (eps and seasons) else "unknown"


def _pick_sub(candidates, info):
    if not candidates:
        raise SubSourceError("The download had no subtitle file in it")
    if info.get("kind") == "episode":
        try:
            season, episode = int(info["season"]), int(info["episode"])
        except (KeyError, TypeError, ValueError):
            raise SubSourceError("The episode is not known") from None
        if season < 1 or episode < 1:
            raise SubSourceError("The episode is not known")
        matches = [(n, size) for n, size in candidates if _episode_match(n, season, episode) == "exact"]
        if len(matches) == 1:
            return matches[0]
        if len(candidates) == 1 and _episode_match(candidates[0][0], season, episode) == "unknown":
            return candidates[0]      # ordinary single-file downloads often omit the episode number
        raise SubSourceError("The archive does not identify one subtitle for this episode")
    # Movie downloads can contain several encodes of the chosen subtitle.
    # Preserve the original deterministic first validated member, unlike an
    # episode pack where choosing an unverified episode would be incorrect.
    return candidates[0]


def _zip_sub(data, info):
    # Bound central-directory allocation before Python loads all ZipInfo
    # records. Multi-disk and ZIP64 archives are unnecessary for tiny subtitles.
    eocd = data.rfind(b"PK\x05\x06", max(0, len(data) - 65557))
    if eocd < 0 or eocd + 22 > len(data):
        raise SubSourceError("The downloaded ZIP is invalid")
    _, disk, central_disk, disk_count, count, size, offset, comment = struct.unpack_from("<4s4H2IH", data, eocd)
    if (disk or central_disk or disk_count != count or count > _MAX_ARCHIVE_ENTRIES or
            size > _MAX_ZIP_DIRECTORY or offset + size != eocd or eocd + 22 + comment != len(data)):
        raise SubSourceError("The subtitle ZIP is unsupported or too large")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            entries = z.infolist()
            if len(entries) != count:
                raise SubSourceError("The downloaded ZIP is invalid")
            rows = []
            for entry in entries:
                mode = stat.S_IFMT(entry.external_attr >> 16)
                dos = entry.external_attr & 0xffff
                directory = entry.is_dir()
                if (entry.orig_filename != entry.filename or dos & 0x400 or
                        mode not in (0, stat.S_IFDIR if directory else stat.S_IFREG) or
                        (dos & 0x10 and not directory) or entry.flag_bits & 1):
                    raise SubSourceError("The subtitle ZIP contains links, encrypted or unsupported files")
                rows.append((entry.filename, entry.file_size, directory))
            name, expected = _pick_sub(_validate_members(rows), info)
            entry = z.getinfo(name)
            if entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise SubSourceError("The subtitle ZIP uses unsupported compression")
            with z.open(entry) as f:
                content = f.read(_MAX_MEMBER_BYTES + 1)
            if len(content) != expected or len(content) > _MAX_MEMBER_BYTES:
                raise SubSourceError("The downloaded subtitle has an invalid size")
            return name.rsplit("/", 1)[-1], content
    except SubSourceError:
        raise
    except (OSError, RuntimeError, ValueError, zipfile.BadZipFile, NotImplementedError, zlib.error):
        raise SubSourceError("Couldn't open the downloaded ZIP") from None


# bsdtar's verbose listing (with numeric owners) provides entry type and size,
# unlike a plain -tf name list. Reject formats we cannot parse reliably.
_TAR_ROW = re.compile(r"^([-d][rwxstST-]{9})\s+(\d{1,10})\s+\d{1,10}\s+\d{1,10}\s+(\d{1,12})\s+[A-Za-z]{3}\s+\d{1,2}\s+(?:\d{2}:\d{2}|\d{4})\s+(.+)$")


def _tar_output(tar, args, limit, deadline):
    # Both streams are capped. communicate()/capture_output could allocate
    # attacker-controlled amounts before noticing the limit. No shell or
    # output path, and one overall deadline across all archive operations.
    env = os.environ.copy()
    env.update(LC_ALL="C", LANG="C")
    left = deadline - time.monotonic()
    if left <= 0:
        raise SubSourceError("The subtitle archive took too long to open")
    try:
        proc = subprocess.Popen([tar, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=env,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError:
        raise SubSourceError("Couldn't start the Windows archive reader") from None
    output, errors = bytearray(), bytearray()
    overflow = threading.Event()

    def read(pipe, buf, cap):
        try:
            while not overflow.is_set():
                block = pipe.read(min(65536, cap - len(buf) + 1))
                if not block:
                    return
                if len(buf) + len(block) > cap:
                    overflow.set()
                    proc.kill()
                    return
                buf.extend(block)
        except (OSError, ValueError):
            overflow.set()
            try:
                proc.kill()
            except OSError:
                pass

    threads = [threading.Thread(target=read, args=(proc.stdout, output, limit), daemon=True),
               threading.Thread(target=read, args=(proc.stderr, errors, 65536), daemon=True)]
    for thread in threads:
        thread.start()
    timed_out = False
    try:
        proc.wait(timeout=max(0.001, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        timed_out = True
        proc.kill()
        proc.wait()
    finally:
        for thread in threads:
            thread.join(timeout=2)
        proc.stdout.close()
        proc.stderr.close()
    if timed_out:
        raise SubSourceError("The subtitle archive took too long to open")
    if overflow.is_set() or any(t.is_alive() for t in threads):
        raise SubSourceError("The subtitle archive is too large or malformed")
    if proc.returncode or errors:
        raise SubSourceError("Couldn't open the downloaded RAR or 7z file")
    return bytes(output)


def _tar_rows(output):
    try:
        lines = output.decode("utf-8", errors="strict").splitlines()
    except UnicodeError:
        raise SubSourceError("The subtitle archive has unsupported filenames") from None
    if len(lines) > _MAX_ARCHIVE_ENTRIES:
        raise SubSourceError("The subtitle archive contains too many files")
    rows = []
    for line in lines:
        m = _TAR_ROW.fullmatch(line)
        if not m:
            raise SubSourceError("The subtitle archive contains links or unsupported files")
        mode, links, size, name = m.groups()
        if mode[0] == "-" and int(links) > 1:
            raise SubSourceError("The subtitle archive contains links")
        rows.append((name, int(size), mode[0] == "d"))
    return rows


def _unrar(data, info):
    tar = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "tar.exe")
    if os.name != "nt" or not os.path.isfile(tar):
        raise SubSourceError("This Windows installation cannot open RAR or 7z subtitles")
    deadline = time.monotonic() + _ARCHIVE_TIMEOUT
    # Only the original compressed input goes on disk. No archive-controlled
    # file, folder, link, permissions or reparse point is ever created.
    with tempfile.TemporaryDirectory(prefix="goodmpv-sub-") as folder:
        if getattr(os.lstat(folder), "st_file_attributes", 0) & 0x400:
            raise SubSourceError("The temporary archive folder is not safe")
        src = os.path.join(folder, "download")
        with open(src, "xb") as f:
            f.write(data)
        rows = _tar_rows(_tar_output(tar, ["-tvf", src, "--numeric-owner"], _MAX_LIST_BYTES, deadline))
        name, expected = _pick_sub(_validate_members(rows), info)
        # bsdtar accepts *patterns*, not literal strings. Escape brackets
        # and prove that the exact argument selects just this one member.
        # Other wildcard characters and backslashes were already rejected.
        pattern = name.replace("[", r"\[").replace("]", r"\]")
        selected = _tar_output(tar, ["-tf", src, "--", pattern], _MAX_LIST_BYTES, deadline)
        try:
            exact = selected.decode("utf-8", errors="strict").splitlines()
        except UnicodeError:
            exact = []
        if exact != [name]:
            raise SubSourceError("The subtitle archive member could not be selected safely")
        content = _tar_output(tar, ["-xOf", src, "--", pattern], expected, deadline)
        if len(content) != expected:
            raise SubSourceError("The downloaded subtitle has an invalid size")
        return name.rsplit("/", 1)[-1], content


def _unpack(data, info, disp=""):
    if not isinstance(data, bytes) or not data or len(data) > _MAX_DOWNLOAD_BYTES:
        raise SubSourceError("The subtitle download is empty or too large")
    if data[:2] == b"PK":
        return _zip_sub(data, info)
    if data.startswith((b"Rar!\x1a\x07\x00", b"Rar!\x1a\x07\x01\x00", b"7z\xbc\xaf\x27\x1c")):
        result = _unrar(data, info)
        from .console import log
        log("subtitles", "Opened a " + ("RAR" if data.startswith(b"Rar!") else "7z") + " subtitle archive")
        return result
    if data.startswith((b"Rar!", b"7z\xbc", b"MZ", b"\x7fELF", b"\x1f\x8b")):
        raise SubSourceError("The download isn't a supported subtitle file")
    m = re.search(r'filename="?([^";]+)', disp or "", re.I)
    name = _safe_member(m.group(1).strip() if m else "subtitle.srt")
    if not name.lower().endswith(_RAW_EXTS) or len(data) > _MAX_MEMBER_BYTES:
        raise SubSourceError("The download isn't a supported subtitle file")
    if info.get("kind") == "episode":
        _pick_sub([(name, len(data))], info)  # reject an explicitly different episode
    return name.rsplit("/", 1)[-1], data


# ====================================================================== controller
LANG_CODES = {"English": ("en", "eng"), "Arabic": ("ar", "ara"), "Spanish": ("es", "spa"), "French": ("fr", "fre", "fra"),
              "German": ("de", "ger", "deu"), "Japanese": ("ja", "jpn"), "Korean": ("ko", "kor"), "Chinese": ("zh", "chi", "zho")}


def _count(n):
    try:
        n = int(n)
    except (TypeError, ValueError):
        return ""
    return f"{n / 1000:.1f}k downloads".replace(".0k", "k") if n >= 1000 else f"{n} downloads"


class Subtitles(QObject):
    """Watches the player; when a file has no subtitles in your language, finds them on
    SubSource, downloads the best match and syncs it to the dialogue. Everything it is
    doing shows in the subtitle menu (and as a dot on the subtitle button), never as a pop-up."""
    toast = Signal(str)
    _done = Signal(object, object)
    statusChanged = Signal()

    def __init__(self, settings, library, parent=None):
        super().__init__(parent)
        self._st, self._lib = settings, library
        self._player = None
        self._tried = set()
        self._done.connect(self._finish)
        self._check = QTimer(self, singleShot=True, interval=2500)    # let tracks settle after a file loads
        self._check.timeout.connect(self._maybeFetch)
        self._for = ""            # the file the state below belongs to
        self._phase = ""          # "" | searching | syncing | done | error
        self._head = ""
        self._text = ""
        self._results = []
        self._raw = []            # search results as found (rows are rebuilt from these)
        self._resState = ""       # "" | searching | ready | error
        self._resText = ""
        self._job = 0
        self._syncing = False
        # Track workers through delivery of their GUI callback, independently
        # of the current video's status. Closing a video doesn't stop an
        # in-flight download/sync from writing a subtitle at its old path.
        self._renameJobs = 0

    def renameBusy(self):
        return self._renameJobs > 0

    def _startRenameTrackedJob(self, fn, cb):
        self._renameJobs += 1

        def finish(res):
            try:
                cb(res)
            finally:
                self._renameJobs -= 1

        def run():
            try:
                res = fn()
            except Exception as e:
                res = e
            self._done.emit(finish, res)
        try:
            threading.Thread(target=run, daemon=True).start()
        except Exception:
            self._renameJobs -= 1
            raise

    # ------------------------------------------------------------ state for QML
    def _emit(self):
        self.statusChanged.emit()

    def _set(self, phase, head, text=""):
        self._phase, self._head, self._text = phase, head, text
        self._emit()

    def _statusP(self):
        return {"searching": "busy", "syncing": "busy", "done": "ok", "error": "error"}.get(self._phase, "")
    status = Property(str, _statusP, notify=statusChanged)
    def _statusTextP(self): return self._head + (" · " + self._text if self._text else "")
    statusText = Property(str, _statusTextP, notify=statusChanged)
    def _phaseP(self): return self._phase
    phase = Property(str, _phaseP, notify=statusChanged)
    def _headP(self): return self._head
    head = Property(str, _headP, notify=statusChanged)
    def _textP(self): return self._text
    text = Property(str, _textP, notify=statusChanged)
    def _resultsP(self): return self._results
    results = Property("QVariantList", _resultsP, notify=statusChanged)
    def _resStateP(self): return self._resState
    resultsState = Property(str, _resStateP, notify=statusChanged)
    def _resTextP(self): return self._resText
    resultsText = Property(str, _resTextP, notify=statusChanged)
    def _langP(self):
        lang = str(self._st.get("subLang") or "English")
        return "English" if lang == "Off" else lang
    language = Property(str, _langP, notify=statusChanged)

    # ------------------------------------------------------------ plumbing
    def attach(self, player):
        self._player = player
        player.tracksChanged.connect(self._onTracks)

    def _onTracks(self):
        path = self._player.property("path") if self._player is not None else ""
        if path != self._for:
            self._for = path or ""
            self._job += 1
            self._phase = self._head = self._text = ""
            self._results, self._raw, self._resState, self._resText = [], [], "", ""
            self._emit()
        elif self._raw:
            self._rows()               # the subtitle in use may have changed
        self._check.start()

    # ------------------------------------------------------------ which subtitles you got, and which is on
    def _pickedPath(self):
        return os.path.join(self._st.folder, "subs_picked.json")

    def _picked(self):
        try:
            with open(self._pickedPath(), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _notePick(self, video, sid, out):
        d = self._picked()
        rec = d.setdefault(os.path.normcase(video), {"got": []})
        rec["sid"], rec["file"] = sid, os.path.normcase(out)
        if sid not in rec["got"]:
            rec["got"].append(sid)
        try:
            with open(self._pickedPath() + ".tmp", "w", encoding="utf-8") as f:
                json.dump(d, f)
            os.replace(self._pickedPath() + ".tmp", self._pickedPath())
        except OSError:
            pass

    def _rows(self):
        p = self._player
        path = p.property("path") if p is not None else ""
        rec = self._picked().get(os.path.normcase(path or ""), {})
        cur = ""
        try:
            t = p.mpv._get_property("current-tracks/sub") if p is not None else None
            cur = os.path.normcase((t or {}).get("external-filename") or "")
        except Exception:
            pass
        on = rec.get("sid") if cur and cur == rec.get("file") else ""
        self._results = [self._row(r, i, r["sid"] == on, r["sid"] in rec.get("got", [])) for i, r in enumerate(self._raw)]
        self._emit()

    def _bg(self, fn, cb):
        job = self._job

        self._startRenameTrackedJob(fn, lambda r: cb(r) if job == self._job else None)

    @Slot(object, object)
    def _finish(self, cb, res):
        # GUI-thread guard for post-download loading, sync and result callbacks.
        # The _bg wrapper still discards callbacks for an obsolete video.
        try:
            cb(res)
        except Exception as exc:
            from .console import log
            log("subtitles", "Subtitle completion failed (" + type(exc).__name__ + ")", "error")
            self._syncing = False
            if self._resState == "searching":
                self._resState, self._resText = "error", "Couldn't finish loading subtitles"
            self._set("error", "Couldn't load the subtitles", "The subtitle could not be loaded. Try again.")

    def _key(self):
        return str(self._st.get("ssKey") or "").strip()

    def _info(self, path):
        d = self._lib.describe(path)
        # Explicit catalogue selections may intentionally correct the
        # filename parser (including movie/anime/TV and an exact episode).
        # Use that chosen identity, not the former or sanitized raw title.
        get_item = getattr(self._lib, "item", None)
        selected = get_item(path) if callable(get_item) else {}
        if selected.get("providerIdentity"):
            identity = selected["providerIdentity"]
            return {"title": identity["title"], "year": identity.get("year", 0),
                    "kind": "episode" if selected["kind"] == "episode" else "movie",
                    "season": selected.get("season", 1), "episode": selected.get("episode", 1),
                    "code": d.get("code", "")}
        from .library import parse
        it = parse(path, "")
        return {"title": d["title"].split(" (")[0] if d["category"] == "movie" else d["title"], "year": it.get("year", 0),
                "kind": "episode" if it["kind"] == "episode" else "movie",
                "season": it.get("season", 1), "episode": it.get("episode", 1),
                "code": d.get("code", "")}

    # ------------------------------------------------------------ automatic: subtitle files already there
    _regLock = threading.Lock()

    def _regPath(self):
        return os.path.join(self._st.folder, "synced.json")

    def _reg(self):
        try:
            with open(self._regPath(), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _stamp(path):
        s = os.stat(path)
        return [s.st_size, int(s.st_mtime)]

    def _remember(self, path):
        """Note that this subtitle file is in sync, so it isn't checked again (until it changes)."""
        with self._regLock:
            reg = self._reg()
            try:
                reg[os.path.normcase(path)] = self._stamp(path)
            except OSError:
                return
            tmp = self._regPath() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(reg, f)
            os.replace(tmp, self._regPath())

    def _autoSyncFiles(self, video):
        """Sync subtitle files sitting next to the video (ones you added yourself or downloaded
        earlier) once, in the background. Built-in subtitles are always in sync already."""
        if str(self._st.get("ssSync") or "Automatic") == "Off" or getattr(self, "_syncing", False):
            return
        tl = self._player.mpv._get_property("track-list") or []
        reg = self._reg()
        todo = []
        for t in tl:
            f = t.get("external-filename") if t.get("type") == "sub" and t.get("external") else None
            if not f or not f.lower().endswith((".srt", ".ass", ".ssa")) or not os.path.isfile(f):
                continue
            try:
                if reg.get(os.path.normcase(f)) == self._stamp(f):
                    continue
            except OSError:
                continue
            todo.append((t.get("id"), f))
        if not todo:
            return
        self._syncing = True
        self._set("syncing", "Syncing to this video…", os.path.basename(todo[0][1]))

        def work():
            out = []
            for tid, f in todo:
                try:
                    _, sh, scale, conf = sync_file_isolated(video, f)
                    self._remember(f)              # in sync now (or no confident fix): don't redo every time
                    out.append((tid, f, sh, scale, conf))
                except Exception as e:
                    print("GoodMPV: sync failed:", f, e)
            return out

        def done(res):
            self._syncing = False
            p = self._player
            # This callback must release the auto-sync flag even after a
            # video change, but old results must never overwrite the new
            # video's status, reload its track, or leave it unscheduled.
            try:
                current = p.property("path") if p is not None else ""
            except RuntimeError:
                return
            if current != video:
                if current:
                    self._check.start()
                return
            if isinstance(res, Exception) or not res:
                self._set("", "")
                return
            moved = [(tid, f, sh, sc) for tid, f, sh, sc, conf in res if conf >= 0.25 and (abs(sh) >= 0.1 or sc != 1.0)]
            for tid, *_ in moved:
                try:
                    p.mpv.command("sub-reload", str(tid))
                except Exception:
                    pass
            if moved:
                tid, f, sh, sc = moved[0]
                self._set("done", "Synced to this video",
                          f"{os.path.basename(f)} · shifted {sh:+.1f} s" + (" · speed fixed" if sc != 1.0 else ""))
            else:
                self._set("", "")                  # already in sync: nothing worth showing

        self._startRenameTrackedJob(work, done)  # always report back, even after switching files

    def _maybeFetch(self):
        p, st = self._player, self._st
        if p is not None and not p.property("idle") and p.property("path"):
            try:
                self._autoSyncFiles(p.property("path"))
            except Exception:                  # the player is closing (GoodMPV shutting down)
                return
        if p is None or p.property("idle") or not st.get("ssAuto"):
            return
        lang = str(st.get("subLang") or "English")
        path = p.property("path")
        if lang == "Off" or not path or rename_pending(self._lib, path) or path in self._tried or not os.path.isfile(path):
            return
        from .player import show_key
        from .settings import show_prefs
        if st.get("subRemember") and show_prefs(st._v, path, show_key(path)).get("sub") == "off":
            return                       # you turned subtitles off for this show: don't fetch any
        codes = LANG_CODES.get(lang, (lang[:2].lower(),))
        subs = p.property("subTracks")
        tl = p.mpv._get_property("track-list") or []
        if st.get("ssSkip"):
            if any(t.get("type") == "sub" and str(t.get("lang", "")).lower() in codes for t in tl):
                return
            if any(lang.lower() in (s.get("name") or "").lower() for s in subs):
                return
        self._tried.add(path)
        if not self._key():
            self._set("error", "Add your SubSource API key", "Settings → Subtitles → SubSource API key")
            return
        self.fetch(path)

    # ------------------------------------------------------------ automatic: best match
    @Slot(str)
    def fetch(self, path):
        if rename_pending(self._lib, path):
            self._set("error", "Rename numbered episodes first", "SubSource needs the confirmed show and episode name.")
            return
        key, lang = self._key(), self._langP()
        if not key:
            self._set("error", "Add your SubSource API key", "Settings → Subtitles → SubSource API key")
            return
        info = self._info(path)
        what = info["code"] or info["title"]
        self._set("searching", "Looking on SubSource…", f"Finding {lang} subtitles for {what}")

        def done(res):
            if rename_pending(self._lib, path):
                return
            if isinstance(res, Exception):
                self._set("error", "No subtitles found" if "nothing" in str(res) or "No " in str(res) else "SubSource didn't work", str(res))
                return
            self._raw = res
            self._resState = "ready"
            self._resText = self._resLine(info, len(res))
            self._rows()
            self._get(path, res[0], info)
        self._bg(lambda: search_subtitles(key, info, lang, os.path.basename(path), bool(self._st.get("ssHI"))), done)

    def _row(self, r, i, using=False, got=False):
        tags = []
        if i == 0:
            tags.append("Best match")
        if r["hi"]:
            tags.append("HI")
        meta = " · ".join(x for x in ["Same release as your file" if r["same"] else "",
                                      "Hearing impaired" if r["hi"] else "", _count(r["downloads"])] if x)
        return {"sid": r["sid"], "name": r["name"], "tags": tags, "meta": meta, "using": using, "got": got and not using}

    def _resLine(self, info, n):
        what = info["title"] + (" " + info["code"] if info["code"] and info["code"] != "Special" else "")
        return f"{n} result{'s' if n != 1 else ''} for {what}, best match first"

    def _get(self, path, r, info):
        """Download subtitle r, sync it, load it."""
        if rename_pending(self._lib, path):
            return
        key, lang = self._key(), self._langP()
        sync = str(self._st.get("ssSync") or "Automatic") != "Off"
        keep = self._st.get("ssSave")
        cache = os.path.join(self._st.folder, "subs")
        name = r["name"]
        self._set("syncing" if sync else "searching", "Syncing to this video…" if sync else "Downloading…", name)

        def work():
            if rename_pending(self._lib, path):
                raise SubSourceError("Rename numbered episodes first")
            fname, data = download_subtitle(key, r["sid"], info)
            ext = os.path.splitext(fname)[1].lower() or ".srt"
            base = os.path.splitext(path)[0] if keep else os.path.join(cache, os.path.splitext(os.path.basename(path))[0])
            if not keep:
                os.makedirs(cache, exist_ok=True)
            out = base + "." + LANG_CODES.get(lang, (lang[:2].lower(),))[0] + ext
            if ext in (".srt", ".ass", ".ssa", ".vtt", ".sub", ".txt"):
                from .subtext import to_utf8
                data = to_utf8(data)          # old Windows Arabic files → UTF-8, so they show right everywhere
            with open(out, "wb") as f:
                f.write(data)
            shift, failed = None, ""
            if sync and ext in (".srt", ".ass", ".ssa"):
                try:
                    _, sh, scale, conf = sync_file_isolated(path, out)
                    self._remember(out)
                    if conf >= 0.25:
                        shift = (sh, scale)
                    else:
                        failed = "no confident match, left as downloaded"
                except Exception as e:
                    print("GoodMPV: sync failed:", e)
                    failed = "sync failed, left as downloaded"
            return out, shift, failed

        def done(res):
            if isinstance(res, Exception):
                self._set("error", "Download failed", str(res))
                return
            out, shift, failed = res
            self._notePick(path, r["sid"], out)
            if self._player is not None and self._player.property("path") == path:
                self._player.addSubFile(out)
            if self._raw:
                self._rows()
            text = name + (" · " + failed if failed else "")
            if shift is not None:
                sh, scale = shift
                if abs(sh) >= 0.1:
                    text += f" · shifted {sh:+.1f} s"
                if scale != 1.0:
                    text += " · speed fixed"
            self._set("done", f"{lang} from SubSource" + (" · synced" if sync and not failed else ""), text)
        self._bg(work, done)

    # ------------------------------------------------------------ manual: Search SubSource…
    @Slot()
    def searchNow(self):
        p = self._player
        path = p.property("path") if p is not None else ""
        if not path:
            return
        if rename_pending(self._lib, path):
            self._resState, self._resText, self._results = "error", "Rename numbered episodes first, then search SubSource.", []
            self._raw = []
            self._emit()
            return
        if self._resState in ("searching", "ready"):
            return
        key, lang = self._key(), self._langP()
        if not key:
            self._resState, self._resText, self._results = "error", "Add your SubSource API key in Settings → Subtitles.", []
            self._emit()
            return
        info = self._info(path)
        self._resState, self._resText, self._results = "searching", "Searching…", []
        self._emit()

        def done(res):
            if rename_pending(self._lib, path):
                return
            if isinstance(res, Exception):
                self._resState, self._resText = "error", str(res)
            else:
                self._raw = res
                self._resState, self._resText = "ready", self._resLine(info, len(res))
                self._rows()
            self._emit()
        self._bg(lambda: search_subtitles(key, info, lang, os.path.basename(path), bool(self._st.get("ssHI"))), done)

    @Slot(int)
    def pick(self, index):
        p = self._player
        path = p.property("path") if p is not None else ""
        if not path or rename_pending(self._lib, path) or not (0 <= index < len(self._results)):
            return
        self._get(path, self._results[index], self._info(path))

    @Slot()
    def syncCurrent(self):
        """Sync the selected external subtitle to the audio."""
        p = self._player
        if p is None or p.property("idle"):
            return
        tl = p.mpv._get_property("track-list") or []
        cur = next((t for t in tl if t.get("type") == "sub" and t.get("selected")), None)
        if not cur or not cur.get("external") or not cur.get("external-filename"):
            self._set("error", "Can't sync this one", "Only subtitle files can be synced, not ones inside the video")
            return
        src, video = cur["external-filename"], p.property("path")
        self._set("syncing", "Syncing to this video…", os.path.basename(src))

        def done(res):
            if isinstance(res, Exception):
                self._set("error", "Couldn't sync", str(res))
                return
            out, shift, scale, conf = res
            if conf < 0.25:
                self._set("error", "Couldn't sync", "No confident match, subtitles left as they were")
                return
            p.mpv.command("sub-reload")
            self._remember(src)
            self._set("done", "Synced to this video", f"{os.path.basename(src)} · shifted {shift:+.1f} s" + (" · speed fixed" if scale != 1.0 else ""))
        self._bg(lambda: sync_file_isolated(video, src), done)


def worker(argv):                   # worker for sync_file_isolated: argv = ["--sync", video, sub, out]
    import sys
    sys.argv = [""] + list(argv)
    if len(sys.argv) == 5 and sys.argv[1] == "--sync":
        from .paths import use_lib
        use_lib()
        import locale
        locale.setlocale(locale.LC_NUMERIC, "C")
        try:
            out, sh, sc, conf = sync_file(sys.argv[2], sys.argv[3], sys.argv[4])
            print(json.dumps({"out": out, "shift": float(sh), "scale": float(sc), "conf": float(conf)}))
        except Exception as e:
            print(json.dumps({"error": str(e)}))


if __name__ == "__main__":
    import sys
    worker(sys.argv[1:])
