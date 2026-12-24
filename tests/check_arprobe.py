"""Offline synthetic container-header tests for embedded AR subtitle probing.

No real media or user profile is needed; these files intentionally contain
only metadata, not decodable packets.
"""
import os
from pathlib import Path
import stat
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv import arprobe


def ebml_id(n):
    return n.to_bytes((n.bit_length() + 7) // 8, "big")


def vint(n):
    for size in range(1, 9):
        if n < (1 << (7 * size)) - 1:
            return ((1 << (7 * size)) | n).to_bytes(size, "big")
    raise ValueError(n)


def elem(ident, value):
    return ebml_id(ident) + vint(len(value)) + value


def mkv_track(typ, lang=None, ietf=None, name=None, codec="S_TEXT/ASS"):
    body = elem(0x83, bytes((typ,))) + elem(0x86, codec.encode())
    if lang is not None:
        body += elem(0x22B59C, lang.encode())
    if ietf is not None:
        body += elem(0x22B59D, ietf.encode())
    if name is not None:
        body += elem(0x536E, name.encode())
    return elem(0xAE, body)


def mkv(tracks, *, before=b"", seek=False, unknown_size=False, doc="matroska"):
    table = elem(0x1654AE6B, b"".join(tracks))

    def seek_header(pos):
        return elem(0x114D9B74, elem(0x4DBB, elem(0x53AB, ebml_id(0x1654AE6B))
                                    + elem(0x53AC, pos.to_bytes(4, "big"))))

    sh = seek_header(len(seek_header(0)) + len(before)) if seek else b""
    segment = sh + before + table
    head = elem(0x1A45DFA3, elem(0x4282, doc.encode()))
    if unknown_size:
        return head + ebml_id(0x18538067) + b"\xff" + segment
    return head + elem(0x18538067, segment)


def box(typ, payload=b"", *, extended=False):
    if extended:
        return struct.pack(">I4sQ", 1, typ, 16 + len(payload)) + payload
    return struct.pack(">I4s", 8 + len(payload), typ) + payload


def packed_lang(s):
    return sum((ord(c) - 96) << shift for c, shift in zip(s, (10, 5, 0)))


def mp4_track(ident, handler, lang="und", *, v=0, ietf=None, title="", codec=None, chapter_refs=()):
    head = bytes((v, 0, 0, 0))
    tkhd = box(b"tkhd", head + b"\x00" * (16 if v else 8) + struct.pack(">I", ident) + b"\x00"*40)
    field = packed_lang(lang) if isinstance(lang, str) else lang
    mdhd = box(b"mdhd", head + b"\x00" * (28 if v else 16) + struct.pack(">HH", field, 0))
    hdlr = box(b"hdlr", b"\x00"*8 + handler + b"\x00"*12 + title.encode() + b"\x00")
    elng = box(b"elng", b"\x00"*4 + ietf.encode() + b"\x00") if ietf is not None else b""
    minf = b""
    if codec is not None:
        minf = box(b"minf", box(b"stbl", box(b"stsd", b"\x00"*4 + struct.pack(">I", 1) + box(codec, b"\x00"*8))))
    refs = box(b"tref", box(b"chap", b"".join(struct.pack(">I", i) for i in chapter_refs))) if chapter_refs else b""
    return box(b"trak", tkhd + box(b"mdia", mdhd + hdlr + elng + minf) + refs)


def mp4(tracks, before=b"", extended=False):
    return box(b"ftyp", b"isom\x00\x00\x02\x00isom") + before + box(b"moov", b"".join(tracks), extended=extended)


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="goodmpv-arprobe-test-")
        self.addCleanup(self.temp.cleanup)

    def probe(self, data, ext=".mkv", **kwargs):
        path = Path(self.temp.name) / ("synthetic" + ext)
        path.write_bytes(data)
        return arprobe.probe_embedded(path, **kwargs)

    def test_mkv_audio_is_not_subtitle(self):
        self.assertEqual(self.probe(mkv([mkv_track(1), mkv_track(2, "ara")])), "no")

    def test_mkv_definite_languages(self):
        for lang in ("ara", "ar", "Arabic", "arb", "arz", "ara-SA", "ar_EG"):
            with self.subTest(lang=lang):
                self.assertEqual(self.probe(mkv([mkv_track(1), mkv_track(0x11, lang)])), "yes")
        self.assertEqual(self.probe(mkv([mkv_track(1), mkv_track(0x11, "eng"), mkv_track(0x11, "jpn")])), "no")

    def test_mkv_bitmap_text_and_webm(self):
        for codec in ("S_HDMV/PGS", "S_VOBSUB", "S_TEXT/UTF8", "S_TEXT/ASS"):
            self.assertEqual(self.probe(mkv([mkv_track(0x11, "ara", codec=codec)])), "yes")
        self.assertEqual(self.probe(mkv([mkv_track(0x11, "ar")], doc="webm"), ".webm"), "yes")

    def test_mkv_ietf_precedence(self):
        self.assertEqual(self.probe(mkv([mkv_track(0x11, "eng", "ar-EG")])), "yes")
        self.assertEqual(self.probe(mkv([mkv_track(0x11, "ara", "en-US")])), "no")
        self.assertEqual(self.probe(mkv([mkv_track(0x11, "ara", "und")])), "unknown")

    def test_missing_conflicting_and_name_only(self):
        for name in ("Arabic (SDH)", "العربية", "عربي", "[ara]"):
            self.assertEqual(self.probe(mkv([mkv_track(0x11, "und", name=name)])), "yes")
        self.assertEqual(self.probe(mkv([mkv_track(0x11, "eng", name="Arabic")])), "unknown")
        self.assertEqual(self.probe(mkv([mkv_track(0x11, "und", name="فارسی")])), "unknown")
        self.assertEqual(self.probe(mkv([mkv_track(0x11, name="Not Arabic")])), "unknown")
        self.assertEqual(self.probe(mkv([mkv_track(0x11)])), "unknown")
        self.assertEqual(self.probe(mkv([mkv_track(0x11, "eng"), mkv_track(0x11)])), "unknown")
        self.assertEqual(self.probe(mkv([mkv_track(0x11), mkv_track(0x11, "ara")])), "yes")

    def test_mkv_skip_cluster_and_seek_head(self):
        # Probe skips the cluster and follows SeekHead even if the cluster uses indefinite size.
        media = elem(0x1F43B675, b"\x00" * (3 * 1024 * 1024))
        self.assertEqual(self.probe(mkv([mkv_track(0x11, "ara")], before=media)), "yes")
        unknown_cluster = ebml_id(0x1F43B675) + b"\xff" + b"\x00"*20
        self.assertEqual(self.probe(mkv([mkv_track(0x11, "ara")], before=unknown_cluster,
                                        seek=True, unknown_size=True)), "yes")
        self.assertEqual(self.probe(mkv([mkv_track(0x11, "ara")], before=unknown_cluster,
                                        unknown_size=True)), "unknown")

    def test_mkv_no_table_and_truncated(self):
        self.assertEqual(self.probe(mkv([])), "unknown")
        good = mkv([mkv_track(1), mkv_track(0x11, "ara")])
        self.assertEqual(self.probe(good[:-2]), "unknown")
        malformed_track = elem(0xAE, elem(0x22B59C, b"ara"))
        self.assertEqual(self.probe(mkv([malformed_track])), "unknown")

    def test_mp4_audio_and_languages(self):
        self.assertEqual(self.probe(mp4([mp4_track(1,b"vide","und"), mp4_track(2,b"soun","ara")]), ".mp4"), "no")
        for handler, codec in [(b"sbtl",b"tx3g"),(b"subp",b"dvbs"),(b"subt",b"stpp"),(b"text",b"wvtt"),
                               (b"clcp", b"c608"), (b"unkn",b"wvtt")]:
            with self.subTest(handler=handler, codec=codec):
                self.assertEqual(self.probe(mp4([mp4_track(1,handler,"ara",codec=codec)]), ".mp4"), "yes")
        self.assertEqual(self.probe(mp4([mp4_track(1,b"sbtl","eng")]), ".mp4"), "no")
        self.assertEqual(self.probe(mp4([mp4_track(1,b"sbtl","und")]), ".m4v"), "unknown")

    def test_mp4_mdhd_v1_and_extended_language(self):
        self.assertEqual(self.probe(mp4([mp4_track(1,b"subt","eng",v=1,ietf="ar-MA")]), ".mp4"), "yes")
        self.assertEqual(self.probe(mp4([mp4_track(1,b"subt","ara",ietf="en-US")]), ".mp4"), "no")
        self.assertEqual(self.probe(mp4([mp4_track(1,b"text",12)]), ".mov"), "yes")
        self.assertEqual(self.probe(mp4([mp4_track(1,b"text","und",title="Arabic SDH")]), ".mp4"), "yes")

    def test_mp4_chapter_track_not_subtitle(self):
        video = mp4_track(1,b"vide","eng",chapter_refs=(2,))
        chapters = mp4_track(2,b"text","ara")
        self.assertEqual(self.probe(mp4([video,chapters]), ".mov"), "no")
        self.assertEqual(self.probe(mp4([video,chapters,mp4_track(3,b"sbtl","ara")]), ".mov"), "yes")

    def test_mp4_seek_moov_skip_media_and_extended_box(self):
        media = box(b"mdat", b"\x00" * (3 * 1024 * 1024))
        self.assertEqual(self.probe(mp4([mp4_track(1,b"sbtl","ara")], before=media,extended=True), ".mp4"), "yes")
        self.assertEqual(self.probe(mp4([mp4_track(1,b"sbtl","ara")])[:-2], ".mp4"), "unknown")
        self.assertEqual(self.probe(mp4([]), ".mp4"), "unknown")
        self.assertEqual(self.probe(box(b"mdat",b"payload"), ".mp4"), "unknown")

    def test_unsupported_missing_bad_and_budget(self):
        self.assertEqual(self.probe(b"some file", ".avi"), "unknown")
        self.assertEqual(self.probe(b"bad mkv"), "unknown")
        self.assertEqual(self.probe(b"bad mp4", ".mp4"), "unknown")
        self.assertEqual(arprobe.probe_embedded(Path(self.temp.name) / "missing.mkv"), "unknown")
        good = mkv([mkv_track(0x11, "ara")])
        with mock.patch.object(arprobe, "_MAX_ELEMENTS", 1):
            self.assertEqual(self.probe(good), "unknown")
        with mock.patch.object(arprobe, "_MAX_BYTES", 2):
            self.assertEqual(self.probe(good), "unknown")
        with mock.patch.object(arprobe, "_MAX_SECONDS", -1):
            self.assertEqual(self.probe(good), "unknown")


    def test_explicit_error_vs_unknown(self):
        arabic = mkv([mkv_track(0x11, "ara")])
        english = mkv([mkv_track(0x11, "eng")])
        self.assertEqual(self.probe(arabic, report_errors=True), "yes")
        self.assertEqual(self.probe(english, report_errors=True), "no")
        self.assertEqual(self.probe(mkv([mkv_track(0x11)]), report_errors=True), "unknown")
        self.assertEqual(self.probe(b"not MKV", report_errors=True), "unknown")
        self.assertEqual(self.probe(b"not ISO BMFF", ".mp4", report_errors=True), "unknown")
        self.assertEqual(self.probe(b"unsupported", ".avi", report_errors=True), "unknown")
        self.assertEqual(self.probe(arabic[:-2], report_errors=True), "error")
        self.assertEqual(self.probe(mp4([mp4_track(1, b"sbtl", "ara")])[:-2],
                                    ".mp4", report_errors=True), "error")
        self.assertEqual(self.probe(arabic[:-2]), "unknown")  # old API unchanged
        self.assertEqual(arprobe.probe_embedded(Path(self.temp.name) / "missing.mkv",
                                                  report_errors=True), "error")
        with mock.patch.object(arprobe, "open", side_effect=PermissionError("test"), create=True):
            self.assertEqual(self.probe(arabic, report_errors=True), "error")
        with mock.patch.object(arprobe, "_MAX_ELEMENTS", 1):
            self.assertEqual(self.probe(arabic, report_errors=True), "unknown")
        with mock.patch.object(arprobe, "_MAX_BYTES", 2):
            self.assertEqual(self.probe(arabic, report_errors=True), "unknown")
        with mock.patch.object(arprobe, "_MAX_SECONDS", -1):
            self.assertEqual(self.probe(arabic, report_errors=True), "error")
        with mock.patch.object(arprobe, "_readable", return_value=False):
            self.assertEqual(self.probe(arabic, report_errors=True), "unknown")

    def test_cloud_placeholders(self):
        for attr in (0x1000,0x40000,0x400000):
            self.assertFalse(arprobe._readable(SimpleNamespace(st_mode=stat.S_IFREG,st_file_attributes=attr)))
        self.assertTrue(arprobe._readable(SimpleNamespace(st_mode=stat.S_IFREG,st_file_attributes=0)))


if __name__ == "__main__":
    unittest.main(verbosity=2)

