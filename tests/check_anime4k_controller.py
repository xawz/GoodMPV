"""Restored Anime4K + subtitle-language folding contract, no real media/GPU."""
from pathlib import Path
import os
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QCoreApplication, QObject, Signal
from goodmpv.paths import use_lib
use_lib()
from goodmpv import anime4k as a
from goodmpv.player import MpvItem, show_key


class Settings(QObject):
    valueChanged = Signal(str, "QVariant")
    def __init__(self):
        super().__init__()
        self._v = {"a4k":"Off", "a4kQ":"High", "a4kMode":"Automatic", "a4kShows":{}, "subLang":"Arabic", "vol":70}
    def get(self, key): return self._v.get(key)
    def setKeep(self, key, value):
        self._v[key] = value
        self.valueChanged.emit(key, value)


class FakeMPV:
    def __init__(self):
        self.s = {"idle-active":False, "path":r"Z:\Synthetic Show\Synthetic.Show.S01E01.mkv",
                  "video-params":{"w":1280,"h":720}, "osd-dimensions":{"w":1920,"h":1080},
                  "frame-drop-count":0, "pause":False, "seeking":False, "paused-for-cache":False}
        self.writes = []
    def _get_property(self, key): return self.s.get(key)
    def __setitem__(self, key, value): self.writes.append((key, value))


class ControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QCoreApplication.instance() or QCoreApplication([])
    def setUp(self):
        self.st = Settings(); self.mpv = FakeMPV(); self.isAnime = True
        self.obj = a.Anime4K(self.st, lambda p:self.isAnime)
        self.obj.attach(types.SimpleNamespace(mpv=self.mpv)); self.obj._t.stop()
    def tearDown(self): self.obj.close()
    def test_all_presets_and_license(self):
        root = Path(a.DIR)
        self.assertEqual(len(list(root.glob("*.glsl"))),14)
        self.assertTrue((root/"LICENSE.txt").read_text().startswith("MIT License"))
        self.assertIn("bloc97",(root/"README.txt").read_text())
        for mode in a.MODES:
            for quality in a.QUALITY:
                fs = a.shaders(mode,quality)
                self.assertTrue(all(Path(p).is_file() and Path(p).parent==root for p in fs))
                self.assertTrue(fs[0].endswith("Anime4K_Clamp_Highlights.glsl"))
        self.assertEqual([a.mode_for(n) for n in (1080,720,480)],["A","B","C"])

    def test_automatic_gates_and_resolution_quality(self):
        self.obj.update();self.assertFalse(self.obj.active)
        self.st.setKeep("a4k","Anime only"); self.assertTrue(self.obj.active)
        self.assertEqual(self.mpv.writes[-1],("glsl-shaders",a.shaders("B","High")))
        self.st.setKeep("a4kQ","Fast");self.assertEqual(self.mpv.writes[-1][1],a.shaders("B","Fast"))
        self.mpv.s["video-params"]={"w":1920,"h":1080};self.obj.update()
        self.assertFalse(self.obj.active);self.assertEqual(self.mpv.writes[-1],("glsl-shaders",[]))
        self.mpv.s["video-params"]={"w":640,"h":480};self.obj.update()
        self.assertEqual(self.mpv.writes[-1][1],a.shaders("C","Fast"))
        self.isAnime=False;self.mpv.s["path"]=r"Z:\Synthetic Film.mkv";self.obj.update();self.assertFalse(self.obj.active)
        self.st.setKeep("a4k","Always");self.assertTrue(self.obj.active)
        self.mpv.s["current-tracks/video/image"]=True;self.obj.update();self.assertFalse(self.obj.active)
        self.mpv.s["current-tracks/video/image"]=False; self.mpv.s["idle-active"]=True;self.obj.update();self.assertFalse(self.obj.active)

    def test_manual_modes_remember_show_and_close(self):
        key=show_key(self.mpv.s["path"]);self.assertTrue(key)
        self.assertIn("on",self.obj.toggle());self.assertEqual(self.st.get("a4kShows")[key]["on"],True)
        self.assertIn("A+A",self.obj.setMode("A+A"));self.assertEqual(self.mpv.writes[-1][1],a.shaders("A+A","High"))
        self.mpv.s["path"]=r"Z:\Synthetic Show\Synthetic.Show.S01E02.mkv";self.obj.update()
        self.assertEqual(show_key(self.mpv.s["path"]),key);self.assertTrue(self.obj.active)
        self.assertIn("off",self.obj.setMode("A+A"));self.assertFalse(self.obj.active)
        self.assertIn("B+B",self.obj.nextMode());self.assertTrue(self.obj.active)
        self.assertEqual(self.st.get("a4kShows")[key],{"on":True,"mode":"B+B"})
        self.obj.close(); writes=len(self.mpv.writes)
        self.assertFalse(self.obj.active);self.assertFalse(self.obj._t.isActive())
        self.st.setKeep("a4kMode","A");self.assertEqual(len(self.mpv.writes),writes)

    def test_dropped_frames_step_down_then_pause_and_manual_retry(self):
        clock=[0.0]; notices=[];self.obj.message.connect(notices.append)
        with patch.object(a.time,"monotonic",side_effect=lambda:clock[0]):
            self.st.setKeep("a4k","Always");self.assertEqual(self.obj._on,("B","High"))
            self.mpv.s["seeking"]=True;clock[0]=3;self.mpv.s["frame-drop-count"]=100;self.obj.update()
            self.mpv.s["seeking"]=False;clock[0]=4;self.obj.update();self.assertEqual(self.obj._on,("B","High"))
            clock[0]=10;self.obj.update();clock[0]=11;self.mpv.s["frame-drop-count"]=112;self.obj.update()
            self.assertEqual(self.obj._on,("B","Fast"))
            clock[0]=17;self.obj.update();clock[0]=18;self.mpv.s["frame-drop-count"]=124;self.obj.update()
            self.assertFalse(self.obj.active);self.assertEqual(self.mpv.writes[-1][1],[])
            self.assertEqual(len(notices),2)
            self.obj.toggle();self.assertEqual(self.obj._on,("B","Fast"))


class PlayerParityTests(unittest.TestCase):
    def test_subtitle_mine_cache_and_language_invalidation(self):
        st=Settings(); tracks=[{"type":"sub","id":1,"lang":"ara"},{"type":"sub","id":2,"lang":"eng"},
                              {"type":"sub","id":3,"lang":"jpn"},{"type":"sub","id":4,"lang":"jpn","selected":True},
                              {"type":"sub","id":5,"lang":"fra","external":True},{"type":"audio","id":6,"lang":"jpn"}]
        class Fake:
            _settings=st
            _cache={}
            tracksChanged=Mock()
            _applyLangsNow=Mock()
            def _g(self, key, default=None): return tracks if key=="track-list" else default
            _tracks=MpvItem._tracks
            _subTracks=MpvItem._subTracks
            _audioTracks=MpvItem._audioTracks
            _onSetting=MpvItem._onSetting
        f=Fake();self.assertEqual([t["mine"] for t in f._subTracks()],[True,True,False,True,True]);self.assertTrue(f._audioTracks()[0]["mine"])
        st._v["subLang"]="Japanese"
        with patch("goodmpv.settings.mpv_options",return_value={}):f._onSetting("subLang","Japanese")
        f.tracksChanged.emit.assert_called_once();f._applyLangsNow.assert_called_once()
        self.assertEqual([t["mine"] for t in f._subTracks()],[False,True,True,True,True]);self.assertIn("audio",f._cache)

    def test_original_gpu_shader_cache_path(self):
        with tempfile.TemporaryDirectory() as folder:
            st=Settings();st.folder=folder
            class Fake:
                _settings=None
                mpv=types.SimpleNamespace()
                settingsChanged=Mock()
                _setOpt=Mock();_applyExtra=Mock();_applyLog=Mock();_onSetting=Mock()
                _setSettings=MpvItem._setSettings
            class Native(dict):pass
            f=Fake();f.mpv=Native()
            with patch("goodmpv.settings.mpv_options",return_value={}):f._setSettings(st)
            self.assertEqual(f.mpv["gpu-shader-cache-dir"],os.path.join(folder,"cache","shaders"));self.assertTrue(Path(f.mpv["gpu-shader-cache-dir"]).is_dir())
            self.assertEqual(f.mpv["watch-later-directory"],os.path.join(folder,"resume"))

if __name__=="__main__":unittest.main(verbosity=2)
