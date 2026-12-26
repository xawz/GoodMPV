"""Real subtitle policy transitions on synthetic media; no window, network or real profile."""
import hashlib
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QImage

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv.paths import use_lib
use_lib()
from goodmpv.player import MpvItem
from goodmpv.settings import Settings
from check_subtitle_style_render import ASS_HEADER, embedded_fixture, metrics, write_files
import mpv

APP = QCoreApplication.instance() or QCoreApplication([])


class SubtitleModeTest(unittest.TestCase):
    def test_live_author_and_forced_styles(self):
        with tempfile.TemporaryDirectory(prefix="goodmpv-sub-mode-") as td:
            base = Path(td)
            video = base / "sample.mkv"
            embedded_fixture(video)
            external, ssa, srt, _, _ = write_files(base)
            tagged = base / "tagged.srt"
            tagged.write_text('1\n00:00:00,000 --> 00:00:15,000\n<font color="#ff0000">Example</font>\n', encoding="utf-8")
            # These two scripts differ only in their authored face. Narrow i
            # glyphs make the real monospace vs proportional shape unmistakable.
            faces = []
            for i, font in enumerate(("Courier New", "Arial")):
                path = base / f"face{i}.ass"
                path.write_text(ASS_HEADER + r"Dialogue: 0,0:00:00.00,0:00:14.00,Fancy,,0,0,0,,{\fn" +
                                font + r"\fs45\fsp0\fscx100\fscy100\bord0\shad0\1c&H0000FF&}iiiiiiiiiiiiiiii"
                                + "\n", encoding="utf-8")
                faces.append(path)
            files = [video, external, ssa, srt, tagged, *faces]
            original = {p: hashlib.sha256(p.read_bytes()).digest() for p in files}
            new_mpv = mpv.MPV

            def headless(**opts):
                opts.update(vo="null", ao="null", hwdec="no", screenshot_sw="yes",
                            config="no", load_scripts="no", pause=True)
                return new_mpv(**opts)

            with patch("goodmpv.paths.data_folder",return_value=td), patch("mpv.MPV",side_effect=headless):
                st = Settings()
                for k,v in dict(resume=False, subColor="#FFE45C", subSize=100, font="Arial").items():
                    st.set(k, v)
                p = MpvItem()
                try:
                    p.settings = st
                    m = p.mpv
                    m.command("loadfile", str(video))
                    m.wait_for_property("seekable", bool, timeout=6)
                    m.sid = 1
                    m.command("seek", 1, "absolute+exact")

                    def rendered(*, source_red=False):
                        end = time.monotonic() + 4
                        while True:
                            # Native subtitle frame from our fixture; never desktop/screen capture.
                            r = m.command("screenshot-raw", "subtitles")
                            im = QImage(r["data"], r["w"], r["h"], r["stride"], QImage.Format_RGB32)
                            out = metrics(im)
                            if source_red and out["red"] > 30: return out
                            if not source_red and out["area"] > 20 and out["red"] < 10: return out
                            if time.monotonic() > end:
                                self.fail(f"wrong style: red={out['red']}, yellow={out['area']}, expected red={source_red}")
                            time.sleep(.05)

                    self.assertIs(st.get("forceSubStyle"), True)
                    rendered()
                    for sidecar in (None, external, ssa, tagged, srt):
                        with self.subTest(track=sidecar.name if sidecar else "embedded"):
                            if sidecar: m.command("sub-add", str(sidecar), "select")
                            idx = m.sid
                            rendered()
                            st.set("forceSubStyle", False)
                            self.assertIn(m["sub-ass-override"], (False, "no"))
                            self.assertIn(m["embeddedfonts"], (True, "yes"))
                            rendered(source_red=sidecar != srt)
                            self.assertEqual(m.sid, idx)
                            self.assertAlmostEqual(float(m.time_pos), 1, places=2)
                            self.assertTrue(m.pause)
                            st.set("forceSubStyle", True)
                            self.assertEqual(m["sub-ass-override"], "strip")
                            self.assertIn(m["embeddedfonts"], (False, "no"))
                            rendered()
                            self.assertEqual(m.sid, idx)
                    st.set("forceSubStyle", False)
                    def ink_width(authored):
                        r = m.command("screenshot-raw", "subtitles")
                        im = QImage(r["data"], r["w"], r["h"], r["stride"], QImage.Format_RGB32)
                        im = im.convertToFormat(QImage.Format_RGB888)
                        data = im.constBits()
                        xmin, xmax = im.width(), -1
                        for y in range(im.height()):
                            row = data[y * im.bytesPerLine():]
                            for x in range(im.width()):
                                red, green, blue = row[3*x:3*x+3]
                                ink = red > 155 and green < 100 and blue < 100 if authored else red > 180 and green > 140 and blue < 145
                                if ink:
                                    xmin = min(x, xmin)
                                    xmax = max(x, xmax)
                        return xmax - xmin + 1
                    widths = []
                    for path in faces:
                        st.set("forceSubStyle", True)
                        m.command("sub-add", str(path), "select")
                        rendered()
                        forced = ink_width(False)
                        st.set("forceSubStyle", False)
                        rendered(source_red=True)
                        widths.append((forced, ink_width(True)))
                    self.assertEqual(widths[0][0], widths[1][0], widths)
                    self.assertGreater(widths[0][1], 1.55 * widths[1][1], widths)
                    self.assertIs(Settings().get("forceSubStyle"), False)  # popup edits persist immediately
                    st.begin()
                    st.resetTab("subs")
                    self.assertIs(st.get("forceSubStyle"), True)
                    st.cancel()
                    self.assertIs(st.get("forceSubStyle"), False)
                    m.command("loadfile", str(video))
                    m.wait_for_property("seekable", bool, timeout=6)
                    m.sid = 1
                    m.command("seek", 1, "absolute+exact")
                    rendered(source_red=True)
                    self.assertEqual(original, {p: hashlib.sha256(p.read_bytes()).digest() for p in files})
                finally:
                    p.shutdown()


if __name__ == "__main__":
    unittest.main(verbosity=2)
