"""Bounded, read-only embedded Arabic subtitle probe.

Matroska/WebM track headers and ISO BMFF (MP4/M4V/MOV) track metadata
are read directly; video/audio/subtitle payloads are never decoded. No
ffprobe, player instance, network lookup, or external subtitle discovery.
Return "yes", "no", or "unknown"; unsupported, incomplete or ambiguous
metadata must not become a false negative in the Library.
"""
from __future__ import annotations

import os
import re
import stat
import struct
import time
import unicodedata


YES, NO, UNKNOWN, ERROR = "yes", "no", "unknown", "error"
# Limit header I/O and work even for malformed or unusually large containers.
_MAX_BYTES = 2 * 1024 * 1024
_MAX_ELEMENTS = 20000
_MAX_SECONDS = 1.5       # cooperative deadline; a blocking filesystem read may take longer
_MAX_TEXT = 4096
_ARABIC_CODES = frozenset("""
    ar ara arb aao abh abv acm acq acw acx acy adf aeb aec afb ajp apc apd
    arq ars ary arz auz avl ayl ayn ayp bbz pga shu ssh
""".split())
_ARABIC_NAMES = frozenset(("arabic", "العربية", "عربي", "عربى", "عربية", "عربیه", "اللغة العربية"))
_QUESTIONABLE = frozenset(("", "und", "unknown", "undetermined", "mul", "multiple", "mis"))
_TAG = re.compile(r"^[a-z]{2,3}(?:-[a-z0-9]{1,8})*$")
_ARABIC_NAME = re.compile(r"(?<!\w)(?:arabic|العربية|عربي|عربى|عربية|عربیه)(?!\w)")
_NEGATIVE_ARABIC = re.compile(r"(?<!\w)(?:not|non|no)[\s_-]+arabic(?!\w)")


def _normal(s):
    return " ".join("".join(c for c in unicodedata.normalize("NFKC", s or "").casefold()
                             if not unicodedata.combining(c)).split())


def _arabic_name(s):
    t = _normal(s)
    if _NEGATIVE_ARABIC.search(t):
        return False
    # "Arabic (SDH)", "Arabic - Forced" etc. are positive hints. Do not infer
    # the language merely from the presence of Arabic-script characters.
    return (t in _ARABIC_NAMES or t.strip(" [](){}") in _ARABIC_CODES
            or bool(_ARABIC_NAME.search(t)))


def _language(s, names=()):
    """Classify one already-confirmed subtitle track."""
    t = _normal(s).replace("_", "-")
    primary = t.split("-", 1)[0]
    if t in _ARABIC_NAMES or (_TAG.fullmatch(t) and primary in _ARABIC_CODES):
        return YES
    hint = any(_arabic_name(n) for n in names if n)
    if primary not in _QUESTIONABLE and _TAG.fullmatch(t):
        # Conflicting explicit non-Arabic language and Arabic name: we cannot
        # know which one is wrong without looking at the subtitle content.
        return UNKNOWN if hint else NO
    if hint:
        return YES
    return UNKNOWN


class _Incomplete(Exception):
    """Inconclusive, unsupported, or intentionally bounded inspection."""


class _Malformed(_Incomplete):
    """An invalid or truncated structural field in a recognized container."""


class _ProbeFailed(_Incomplete):
    """Actual I/O/short read or elapsed probe deadline."""


class _Reader:
    def __init__(self, file, size):
        self.file = file
        self.size = size
        self.remaining = _MAX_BYTES
        self.elements = _MAX_ELEMENTS
        self.deadline = time.monotonic() + _MAX_SECONDS
        self.recognized = False

    def check(self):
        if time.monotonic() > self.deadline:
            raise _ProbeFailed("probe deadline")

    def read(self, pos, n):
        self.check()
        if pos < 0 or n < 0 or pos + n > self.size:
            raise _Malformed("invalid read range")
        if n > self.remaining:
            raise _Incomplete("header byte budget")
        self.remaining -= n
        self.file.seek(pos)
        data = self.file.read(n)
        if len(data) != n:
            raise _ProbeFailed("short read")
        self.check()
        return data

    def element(self):
        self.check()
        self.elements -= 1
        if self.elements < 0:
            raise _Incomplete("too many header elements")

    def text(self, start, end):
        if end - start > _MAX_TEXT:
            raise _Incomplete("oversize metadata text")
        return self.read(start, end - start).decode("utf-8", "replace").strip("\x00 ")

    def uint(self, start, end):
        if not 1 <= end - start <= 8:
            raise _Malformed("invalid integer")
        return int.from_bytes(self.read(start, end - start), "big")


def _aggregate(states):
    # No is only valid if every subtitle track can be ruled out, or none exist.
    if YES in states:
        return YES
    return UNKNOWN if UNKNOWN in states else NO


# ------------------------------------------------------------------ EBML / Matroska
def _vint(r, pos, end, *, identity=False):
    if pos >= end:
        raise _Malformed("missing EBML vint")
    b = r.read(pos, 1)[0]
    if not b:
        raise _Malformed("invalid EBML vint")
    n = 9 - b.bit_length()
    if n > (4 if identity else 8) or pos + n > end:
        raise _Malformed("truncated EBML vint")
    v = b if identity else b & ((1 << (8 - n)) - 1)
    if n > 1:
        v = (v << (8 * (n - 1))) | int.from_bytes(r.read(pos + 1, n - 1), "big")
    return (None if not identity and v == (1 << (7 * n)) - 1 else v), n


def _ebml_element(r, pos, end):
    r.element()
    eid, a = _vint(r, pos, end, identity=True)
    length, b = _vint(r, pos + a, end)
    start = pos + a + b
    stop = end if length is None else start + length
    if stop > end:
        raise _Malformed("truncated EBML element")
    return eid, start, stop, length is None


def _ebml_children(r, start, end):
    while start < end:
        eid, s, e, indefinite = _ebml_element(r, start, end)
        if indefinite:
            raise _Incomplete("unknown-sized nested EBML element")
        yield eid, s, e
        start = e


def _mkv_track(r, start, end):
    track_type = None
    lang, ietf, name = "", None, ""
    for eid, s, e in _ebml_children(r, start, end):
        if eid == 0x83:        # TrackType (0x11 = subtitle; 1=video, 2=audio)
            if track_type is not None:
                raise _Malformed("duplicate track type")
            track_type = r.uint(s, e)
        elif eid == 0x22B59C:  # Language (ISO 639-2)
            lang = r.text(s, e)
        elif eid == 0x22B59D:  # LanguageIETF (BCP 47, takes precedence)
            ietf = r.text(s, e)
        elif eid == 0x536E:    # Name
            name = r.text(s, e)
    if track_type is None:
        raise _Incomplete("missing track type")
    if track_type == 0x11:
        return _language(lang if ietf is None else ietf, (name,))
    # Other recognized track types are not subtitles (including Arabic audio).
    if track_type not in (1, 2, 3, 0x10, 0x12, 0x20, 0x21):
        return UNKNOWN
    return NO


def _mkv_tracks(r, start, end):
    states = []
    for eid, s, e in _ebml_children(r, start, end):
        if eid == 0xAE:
            states.append(_mkv_track(r, s, e))
    return _aggregate(states) if states else UNKNOWN


def _seek_tracks(r, start, end, segment_start, segment_end):
    for eid, s, e in _ebml_children(r, start, end):
        if eid != 0x4DBB:       # Seek
            continue
        target, position = None, None
        for cid, a, b in _ebml_children(r, s, e):
            if cid == 0x53AB:
                target = r.uint(a, b)
            elif cid == 0x53AC:
                position = r.uint(a, b)
        if target == 0x1654AE6B and position is not None:
            pos = segment_start + position
            if segment_start <= pos < segment_end:
                try:
                    tid, ts, te, indefinite = _ebml_element(r, pos, segment_end)
                except _Incomplete:
                    continue
                if tid == target and not indefinite:
                    return _mkv_tracks(r, ts, te)
    return None


def _mkv(r):
    # Other formats mislabeled as MKV must be unknown, not shown as a parse error.
    if r.size < 4 or r.read(0, 4) != b"\x1a\x45\xdf\xa3":
        return UNKNOWN
    r.recognized = True
    eid, s, e, indefinite = _ebml_element(r, 0, r.size)
    if eid != 0x1A45DFA3 or indefinite:
        raise _Incomplete("no EBML header")
    doc_types = [r.text(a, b) for child, a, b in _ebml_children(r, s, e) if child == 0x4282]
    if doc_types not in (["matroska"], ["webm"]):
        raise _Incomplete("unrecognized document type")
    pos = e
    while pos < r.size:
        eid, s, e, indefinite = _ebml_element(r, pos, r.size)
        if eid == 0x18538067:           # Segment, may have unknown size
            seg_start, seg_end = s, e
            cur = s
            while cur < seg_end:
                child, a, b, unknown = _ebml_element(r, cur, seg_end)
                if child == 0x1654AE6B:  # Tracks
                    if unknown:
                        raise _Incomplete("incomplete track header")
                    return _mkv_tracks(r, a, b)
                if child == 0x114D9B74 and not unknown:    # SeekHead
                    result = _seek_tracks(r, a, b, seg_start, seg_end)
                    if result is not None:
                        return result
                if unknown:   # can't jump past e.g. an unknown-sized Cluster
                    break
                cur = b
            return UNKNOWN
        if indefinite:
            break
        pos = e
    return UNKNOWN


# ------------------------------------------------------------------ ISO BMFF / QuickTime
_SUB_HANDLERS = {b"text", b"sbtl", b"subt", b"clcp", b"subp", b"scap"}
_SUB_CODES = {b"tx3g", b"text", b"wvtt", b"stpp", b"c608", b"c708", b"subp", b"dvbs", b"vobs"}
_OTHER_HANDLERS = {b"vide", b"soun", b"hint", b"meta", b"mdir", b"tmcd", b"data", b"pict",
                   b"auxv", b"odsm", b"sdsm", b"ocsm", b"ipzm", b"m7sm", b"crsm", b"fdsm"}


def _atoms(r, start, end):
    while start < end:
        r.element()
        if end - start < 8:
            raise _Malformed("truncated atom header")
        size, typ = struct.unpack(">I4s", r.read(start, 8))
        header = 8
        if size == 1:
            if end - start < 16:
                raise _Malformed("truncated extended atom header")
            size = int.from_bytes(r.read(start + 8, 8), "big")
            header = 16
        elif size == 0:
            size = end - start
        if typ == b"uuid":
            header += 16
        if size < header or start + size > end:
            raise _Malformed("invalid atom size")
        yield typ, start + header, start + size
        start += size


def _mp4_lang(r, start, end):
    if end <= start:
        raise _Malformed("empty mdhd")
    version = r.read(start, 1)[0]
    off = {0: 20, 1: 32}.get(version)
    if off is None:
        raise _Incomplete("unsupported mdhd version")
    if start + off + 4 > end:
        raise _Malformed("truncated mdhd")
    encoded = r.uint(start + off, start + off + 2)
    if encoded == 12:             # legacy QuickTime Macintosh language code for Arabic
        return "ara"
    if encoded & 0x8000:
        return ""
    chars = ((encoded >> 10) & 31, (encoded >> 5) & 31, encoded & 31)
    return "".join(chr(c + 96) for c in chars) if all(1 <= c <= 26 for c in chars) else ""


def _mp4_track_id(r, start, end):
    if start >= end:
        raise _Malformed("empty tkhd")
    off = {0: 12, 1: 20}.get(r.read(start, 1)[0])
    if off is None:
        raise _Incomplete("unsupported tkhd version")
    if start + off + 4 > end:
        raise _Malformed("truncated tkhd")
    n = r.uint(start + off, start + off + 4)
    if not n:
        raise _Malformed("invalid track id")
    return n


def _mp4_samples(r, start, end):
    codes = set()
    for typ, s, e in _atoms(r, start, end):     # children of minf
        if typ != b"stbl":
            continue
        for typ, a, b in _atoms(r, s, e):
            if typ == b"stsd":
                if b - a < 8:
                    raise _Malformed("truncated sample table")
                expected = r.uint(a + 4, a + 8)
                entries = list(_atoms(r, a + 8, b))
                if len(entries) != expected:
                    raise _Malformed("sample description count mismatch")
                codes.update(t for t, _, _ in entries)
    return codes


def _mp4_handler(r, start, end):
    if end - start < 24:
        raise _Malformed("truncated handler")
    kind = r.read(start + 8, 4)
    name = ""
    if end > start + 24:
        raw = r.read(start + 24, min(_MAX_TEXT, end - start - 24))
        # QuickTime Pascal strings vs ISO's NUL-terminated name.
        if raw and raw[0] == len(raw) - 1:
            raw = raw[1:]
        name = raw.decode("utf-8", "replace").strip("\x00 ")
    return kind, name


def _mp4_names(r, start, end):
    names = []
    for typ, s, e in _atoms(r, start, end):
        if typ == b"name":
            names.append(r.text(s, e))
        elif typ == b"\xa9nam" and e - s >= 4:
            n = r.uint(s, s + 2)    # legacy QT text: count and Macintosh language
            if 0 < n <= e - s - 4 and n <= _MAX_TEXT:
                names.append(r.text(s + 4, s + 4 + n))
    return names


def _mp4_track(r, start, end):
    ident = None
    mdia = None
    names = []
    chapter_ids = set()
    for typ, s, e in _atoms(r, start, end):
        if typ == b"tkhd":
            ident = _mp4_track_id(r, s, e)
        elif typ == b"mdia":
            if mdia is not None:
                raise _Malformed("duplicate media box")
            mdia = (s, e)
        elif typ == b"udta":
            names.extend(_mp4_names(r, s, e))
        elif typ == b"name":
            names.append(r.text(s, e))
        elif typ == b"tref":
            for ref, a, b in _atoms(r, s, e):
                if ref == b"chap":
                    if b - a > _MAX_TEXT:
                        raise _Incomplete("chapter reference budget")
                    if (b - a) % 4:
                        raise _Malformed("invalid chapter references")
                    data = r.read(a, b - a)
                    chapter_ids.update(int.from_bytes(data[i:i+4], "big") for i in range(0, len(data), 4))
    if ident is None or mdia is None:
        raise _Incomplete("incomplete media track")
    lang, ietf, handler = None, None, None
    codecs = set()
    for typ, s, e in _atoms(r, *mdia):
        if typ == b"mdhd":
            lang = _mp4_lang(r, s, e)
        elif typ == b"elng":
            if e - s < 4:
                raise _Malformed("truncated extended language")
            ietf = r.text(s + 4, e)
        elif typ == b"hdlr":
            handler, name = _mp4_handler(r, s, e)
            names.append(name)
        elif typ == b"minf":
            codecs.update(_mp4_samples(r, s, e))
    if lang is None or handler is None:
        raise _Incomplete("missing language or handler metadata")
    if handler in _OTHER_HANDLERS:
        kind, status = "other", NO
    elif handler in _SUB_HANDLERS or codecs & _SUB_CODES:
        kind, status = "subtitle", _language(lang if ietf is None else ietf, names)
    else:
        kind, status = "unknown", UNKNOWN
    return ident, kind, status, chapter_ids


def _mp4(r):
    if r.size < 8:
        return UNKNOWN
    # Common ISO BMFF/QuickTime leading boxes identify a real container. An
    # arbitrary mislabeled file should not become a red MP4 parser failure.
    r.recognized = r.read(4, 4) in {b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip",
                                  b"pdin", b"styp", b"sidx", b"pnot"}
    for typ, start, end in _atoms(r, 0, r.size):
        if typ != b"moov":
            continue
        r.recognized = True
        tracks, chapter_ids = {}, set()
        for child, s, e in _atoms(r, start, end):
            if child == b"trak":
                ident, kind, status, refs = _mp4_track(r, s, e)
                if ident in tracks:
                    raise _Malformed("duplicate track id")
                tracks[ident] = kind, status
                chapter_ids.update(refs)
        # A QuickTime chapter track is timed text but not a subtitle.
        if not tracks:
            return UNKNOWN
        return _aggregate([status for ident, (kind, status) in tracks.items()
                           if not (ident in chapter_ids and kind == "subtitle")])
    return UNKNOWN


def _signature(info):
    return info.st_size, info.st_mtime_ns, info.st_dev, info.st_ino


def _readable(info):
    # Avoid hydrating online-only cloud files.
    attrs = getattr(info, "st_file_attributes", 0)
    return stat.S_ISREG(info.st_mode) and not (attrs & (0x1000 | 0x40000 | 0x400000))


def probe_embedded(path, *, report_errors=False):
    """Embedded Arabic subtitle availability, without starting playback.

    The default API remains "yes"/"no"/"unknown". Opt into "error" for
    actual I/O failures, a probe deadline exceeded, or malformed recognized
    container structures. Unsupported containers, intentionally skipped
    cloud files, bounded or ambiguous metadata, and changed file identity
    remain unknown. File-cache callers must still verify the fingerprint.
    """
    try:
        ext = os.path.splitext(os.fspath(path))[1].lower()
        parser = _mkv if ext in (".mkv", ".webm") else _mp4 if ext in (".mp4", ".m4v", ".mov") else None
        if parser is None:
            return UNKNOWN
        before = os.stat(path)
        if not _readable(before):
            return UNKNOWN
        with open(path, "rb") as file:
            if _signature(os.fstat(file.fileno())) != _signature(before):
                return UNKNOWN
            reader = _Reader(file, before.st_size)
            try:
                result = parser(reader)
            except _ProbeFailed:
                result = ERROR
            except (_Malformed, struct.error):
                result = ERROR if reader.recognized else UNKNOWN
            except _Incomplete:
                result = UNKNOWN
            except OSError:
                result = ERROR
            if _signature(os.fstat(file.fileno())) != _signature(before):
                return UNKNOWN
        if _signature(os.stat(path)) != _signature(before):
            return UNKNOWN
        return result if report_errors or result != ERROR else UNKNOWN
    except OSError:
        return ERROR if report_errors else UNKNOWN
    except (ValueError, TypeError, OverflowError):
        return UNKNOWN
