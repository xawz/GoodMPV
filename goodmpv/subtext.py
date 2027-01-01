"""Reading subtitle files in the right encoding.

Many Arabic (and Persian) subtitles are saved in the old Windows Arabic encoding (Windows-1256),
not UTF-8. Read as Western European text they turn into "ÃÊáÇ..." gibberish. This module:
- tells which files are Windows-1256 Arabic, so mpv can be told to read them that way,
- decodes subtitle bytes correctly for GoodMPV's own use (sync, downloads),
- spots files that were already turned into gibberish and saved as UTF-8 (older GoodMPV sync did
  this) and gets the Arabic back; that's exact, no guessing about the words."""
from __future__ import annotations

import os
import re

SUB_EXT = (".srt", ".ass", ".ssa", ".vtt", ".sub", ".txt")
_ARABIC = re.compile(r"[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]")


def _looks_arabic(text):
    letters = sum(1 for c in text if c.isalpha())
    arabic = len(_ARABIC.findall(text))
    return arabic >= 20 and arabic >= 0.4 * max(1, letters)


def _cp1252_bytes(text):
    """The bytes that, read as Windows-1252 (or Latin-1 for its 5 gaps), give `text`; None if impossible."""
    out = bytearray()
    for ch in text:
        try:
            out += ch.encode("cp1252")
        except UnicodeEncodeError:
            if ord(ch) < 256:
                out.append(ord(ch))
            else:
                return None
    return bytes(out)


def decode(raw):
    """Subtitle bytes → (text, how) where how is 'utf-8', 'cp1256', 'repaired' or another codec name."""
    if raw.startswith(b"\xef\xbb\xbf"):
        text, how = raw[3:].decode("utf-8", "replace"), "utf-8"
    elif raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", "replace"), "utf-16"
    else:
        try:
            text, how = raw.decode("utf-8"), "utf-8"
        except UnicodeDecodeError:
            ar = raw.decode("cp1256", "replace")
            if _looks_arabic(ar):
                return ar, "cp1256"
            for enc in ("cp1252", "latin-1"):
                try:
                    return raw.decode(enc), enc
                except UnicodeDecodeError:
                    continue
            return raw.decode("utf-8", "replace"), "utf-8"
    # ASCII maps to the same characters in both legacy code pages.
    if text.isascii():
        return text, how
    # valid UTF-8 – but is it Arabic that was turned into gibberish and saved again?
    if not _ARABIC.search(text[:20000]):
        b = _cp1252_bytes(text)
        if b is not None:
            ar = b.decode("cp1256", "replace")
            if _looks_arabic(ar):
                return ar, "repaired"
    return text, how


def read_text(path):
    with open(path, "rb") as f:
        return decode(f.read())[0]


def check(path):
    """What a subtitle file needs: None (fine), 'cp1256' (tell mpv) or 'repaired' (rewritten here as
    proper UTF-8, the gibberish undone)."""
    try:
        with open(path, "rb") as f:
            raw = f.read()                  # all of it: a repair writes the whole file back
        if b"\0" in raw[:4096]:             # picture subtitles (.sub) or UTF-16: nothing to do
            return None
    except OSError:
        return None
    text, how = decode(raw)
    if how == "cp1256":
        print("Arabic subtitle in Windows-1256, reading it as Arabic:", os.path.basename(path))
        return "cp1256"
    if how == "repaired":
        try:
            tmp = path + ".goodmpv-tmp"
            with open(tmp, "w", encoding="utf-8", newline="") as f:
                f.write(text)
            os.replace(tmp, path)
            print("Repaired garbled Arabic subtitle:", os.path.basename(path))
            return "repaired"
        except OSError:
            return None
    return None


def to_utf8(raw):
    """Downloaded subtitle bytes → UTF-8 bytes when they were Windows-1256 Arabic (else unchanged)."""
    text, how = decode(raw)
    return text.encode("utf-8") if how in ("cp1256", "repaired") else raw


def beside(video):
    """Subtitle files next to `video` that mpv may load with it (their names start with the video's)."""
    folder, name = os.path.split(video)
    stem = os.path.splitext(name)[0].lower()
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    return [os.path.join(folder, n) for n in names
            if n.lower().endswith(SUB_EXT) and n.lower().startswith(stem)]
