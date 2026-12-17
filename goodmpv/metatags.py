"""Read the title a video file carries inside it (its metadata), without playing it.

MKV / WebM: Segment Info "Title", plus the TITLE / SHOW / SEASON / EPISODE tags if the
            file has them near the start.
MP4 / MOV / M4V: the iTunes-style tags ©nam (title), tvsh (show), tvsn / tves (season /
            episode), ©day (year).

Only headers are read (a few hundred KB at most), so a library of a thousand files is
read in seconds. Results are cached by the caller against the file's size and date.
"""
from __future__ import annotations

import os
import re
import struct

_MAX_HEAD = 4 * 1024 * 1024        # never read more than this from the start of an MKV


# ---------------------------------------------------------------- MKV (EBML)
def _vint(buf, i, keep_marker=False):
    """EBML variable-size integer at buf[i]. Returns (value, length) or (None, 0)."""
    if i >= len(buf):
        return None, 0
    b = buf[i]
    n = 1
    mask = 0x80
    while n <= 8 and not (b & mask):
        mask >>= 1
        n += 1
    if n > 8 or i + n > len(buf):
        return None, 0
    v = b if keep_marker else (b & (mask - 1))
    for k in range(1, n):
        v = (v << 8) | buf[i + k]
    if not keep_marker and v == (1 << (7 * n)) - 1:
        v = -1                                    # "unknown size"
    return v, n


def _els(buf, start, end):
    """Child elements of buf[start:end]: yields (id, data_start, data_end)."""
    i = start
    while i < end:
        eid, n1 = _vint(buf, i, keep_marker=True)
        if eid is None:
            return
        size, n2 = _vint(buf, i + n1)
        if size is None:
            return
        ds = i + n1 + n2
        de = end if size < 0 else min(end, ds + size)
        yield eid, ds, de
        if size < 0:
            return
        i = de


def _mkv(path):
    out = {}
    with open(path, "rb") as f:
        buf = f.read(256 * 1024)
        size = os.fstat(f.fileno()).st_size
        segs = [(e, s, d) for e, s, d in _els(buf, 0, len(buf)) if e == 0x18538067]
        if not segs:
            return out
        _, seg_start, _ = segs[0]
        tags_pos = None

        def read_info(b, s, e):
            for eid, ds, de in _els(b, s, e):
                if eid == 0x7BA9:                                 # Title
                    out["title"] = b[ds:de].decode("utf-8", "replace").strip("\x00 ")

        def read_tags(b, s, e):
            for eid, ds, de in _els(b, s, e):
                if eid != 0x7373:                                 # Tag
                    continue
                target = 50
                for cid, cs, ce in _els(b, ds, de):
                    if cid == 0x63C0:                             # Targets
                        for tid, ts, te in _els(b, cs, ce):
                            if tid == 0x68CA:                     # TargetTypeValue
                                target = int.from_bytes(b[ts:te], "big") if te > ts else 50
                    elif cid == 0x67C8:                           # SimpleTag
                        name = val = ""
                        for sid, ss, se in _els(b, cs, ce):
                            if sid == 0x45A3:
                                name = b[ss:se].decode("utf-8", "replace").upper()
                            elif sid == 0x4487:
                                val = b[ss:se].decode("utf-8", "replace").strip("\x00 ")
                        if not val:
                            continue
                        if name == "TITLE":
                            # 70 = collection / show, 60 = season, 50 = movie or episode
                            out["showTag" if target >= 60 else "tagTitle"] = val
                        elif name in ("PART_NUMBER", "EPISODE") and target <= 50:
                            out.setdefault("episode", val)
                        elif name == "PART_NUMBER" and target == 60:
                            out.setdefault("season", val)
                        elif name in ("DATE_RELEASED", "DATE_RECORDED") and "year" not in out:
                            out["year"] = val[:4]

        for eid, ds, de in _els(buf, seg_start, len(buf)):
            if eid == 0x1549A966:                                 # Info
                read_info(buf, ds, de)
            elif eid == 0x114D9B74:                               # SeekHead: where Tags live
                for sid, ss, se in _els(buf, ds, de):
                    if sid != 0x4DBB:
                        continue
                    which = pos = None
                    for cid, cs, ce in _els(buf, ss, se):
                        if cid == 0x53AB:
                            which = int.from_bytes(buf[cs:ce], "big")
                        elif cid == 0x53AC:
                            pos = int.from_bytes(buf[cs:ce], "big")
                    if which == 0x1254C367 and pos is not None:
                        tags_pos = seg_start + pos
            elif eid == 0x1254C367:                               # Tags right here
                read_tags(buf, ds, de)
            elif eid == 0x1F43B675:                               # first Cluster: headers are over
                break
        if tags_pos is not None and "tagTitle" not in out and "showTag" not in out and tags_pos < size:
            f.seek(tags_pos)
            tb = f.read(min(_MAX_HEAD, size - tags_pos))
            for eid, ds, de in _els(tb, 0, len(tb)):
                if eid == 0x1254C367:
                    read_tags(tb, ds, de)
                break
    return out


# ---------------------------------------------------------------- MP4 (ISO BMFF)
def _atoms(f, start, end):
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        hdr = f.read(8)
        if len(hdr) < 8:
            return
        size, typ = struct.unpack(">I4s", hdr)
        hl = 8
        if size == 1:
            ext = f.read(8)
            if len(ext) < 8:
                return
            size = struct.unpack(">Q", ext)[0]
            hl = 16
        elif size == 0:
            size = end - pos
        if size < hl:
            return
        yield typ, pos + hl, min(end, pos + size)
        pos += size


def _mp4(path):
    out = {}
    keys = {b"\xa9nam": "title", b"tvsh": "show", b"\xa9day": "year", b"tvsn": "season", b"tves": "episode"}
    with open(path, "rb") as f:
        end = os.fstat(f.fileno()).st_size
        for typ, s, e in _atoms(f, 0, end):
            if typ != b"moov":
                continue
            for t2, s2, e2 in _atoms(f, s, e):
                if t2 != b"udta":
                    continue
                for t3, s3, e3 in _atoms(f, s2, e2):
                    if t3 != b"meta":
                        continue
                    for t4, s4, e4 in _atoms(f, s3 + 4, e3):          # meta is a full box: skip version/flags
                        if t4 != b"ilst":
                            continue
                        for t5, s5, e5 in _atoms(f, s4, e4):
                            k = keys.get(t5)
                            if not k:
                                continue
                            for t6, s6, e6 in _atoms(f, s5, e5):
                                if t6 != b"data" or e6 - s6 < 8:
                                    continue
                                f.seek(s6)
                                d = f.read(min(e6 - s6, 4096))
                                kind = int.from_bytes(d[1:4], "big")
                                body = d[8:]
                                if k in ("season", "episode") and kind in (0, 21):
                                    out[k] = str(int.from_bytes(body, "big")) if body else ""
                                else:
                                    out[k] = body.decode("utf-8", "replace").strip("\x00 ")
            break
    if "year" in out:
        out["year"] = out["year"][:4]
    return out


def read(path):
    """{'title', 'show', 'season', 'episode', 'year'}: whatever the file says, cleaned up; {} if nothing useful."""
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext in (".mkv", ".webm", ".mka"):
            raw = _mkv(path)
            title = raw.get("tagTitle") or raw.get("title") or ""
            res = {"title": title, "show": raw.get("showTag", ""), "season": raw.get("season", ""),
                   "episode": raw.get("episode", ""), "year": raw.get("year", "")}
        elif ext in (".mp4", ".m4v", ".mov"):
            res = _mp4(path)
        else:
            return {}
    except (OSError, ValueError, struct.error):
        return {}
    res = {k: v for k, v in res.items() if v}
    if res.get("title") and not useful(res["title"], path):
        res.pop("title")
    if res.get("show") and not useful(res["show"], path):
        res.pop("show")
    return res


# Titles that are really adverts, encoder names or the release name: ignore them.
_JUNK = re.compile(r"(https?://|www\.|\.(com|org|net|to|tv|me|io|cc|xyz|ru)\b|@|encoded|ripped|rarbg|yts|yify|eztv|"
                   r"torrent|psarips|pahe|subscene|opensubtitles|visit|downloaded|telegram|t\.me|join us|mkvmerge|handbrake|"
                   r"untitled|^title$|^video$|^movie$|^track ?\d*$|^\d+$|^-+$)", re.I)
_RELEASE = re.compile(r"\b(2160p|1080p|720p|480p|x26[45]|h\.?26[45]|hevc|web-?dl|webrip|bluray|remux|ddp?\d|atmos|aac)\b", re.I)


def useful(text, path=""):
    t = (text or "").strip()
    if len(t) < 2 or len(t) > 160 or _JUNK.search(t):
        return False
    stem = os.path.splitext(os.path.basename(path))[0] if path else ""
    if stem and re.sub(r"\W+", "", t.lower()) == re.sub(r"\W+", "", stem.lower()):
        return False                       # just the file name again: nothing new
    if len(_RELEASE.findall(t)) >= 2:
        return False                       # a release name ("Show.S01E02.1080p.WEB-DL.x264-GRP")
    return True


if __name__ == "__main__":
    import sys
    for p in sys.argv[1:]:
        print(os.path.basename(p), "->", read(p), "| raw:", _mkv(p) if p.lower().endswith(".mkv") else _mp4(p))
