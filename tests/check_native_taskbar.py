"""Focused taskbar relaunch contract, no user windows or pin operations."""
from contextlib import contextmanager
from pathlib import Path
import ctypes
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goodmpv import native_taskbar as t


class Store:
    def __init__(self):
        self.values = {6: "unrelated window property"}
        self.calls = []
        self.fail = set()
    def set(self, pid, value=None):
        self.calls.append((pid, value))
        if (pid, value) in self.fail:
            raise t._ShellError("mock SetValue", 0x80004005)
        if value is None:
            self.values.pop(pid, None)
        else:
            self.values[pid] = value
    def get(self, pid):
        return self.values.get(pid, "")


class TaskbarTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="synthetic GoodMPV ")
        self.path = str(Path(self.temp.name, "GoodMPV.exe").resolve())
        Path(self.path).touch()
        self.fake = Store()
        t._registered.clear(); t._targets.clear(); t._logged.clear()
        self.patches = [patch.object(t, "_owned", side_effect=lambda hwnd, **kw: hwnd == 101),
                        patch.object(t, "_store", self.open_store),
                        patch.object(t, "_icon", return_value=self.path + ",-1"),
                        patch.object(t, "_log")]
        for p in self.patches: p.start()
    def tearDown(self):
        for p in reversed(self.patches): p.stop()
        t._registered.clear(); t._targets.clear(); t._logged.clear()
        self.temp.cleanup()
    @contextmanager
    def open_store(self, hwnd):
        self.assertEqual(hwnd, 101)
        yield self.fake

    def test_exact_command_name_icon_and_id_last(self):
        self.assertTrue(t.configure_taskbar(101, self.path))
        expected=[(2, '"' + self.path + '"'),(4, "GoodMPV"),(3,self.path + ",-1"),(5,"GoodMPV.Player")]
        self.assertEqual(self.fake.calls,expected)
        self.assertEqual(t.taskbar_properties(101),dict(expected))
        self.assertTrue(t.configure_taskbar(101,self.path))
        self.assertEqual(self.fake.calls,expected)  # same verified native store, no repeated writes
        self.assertTrue(t.clear_taskbar(101))
        self.assertEqual(self.fake.calls,expected+[(5,None),(3,None),(4,None),(2,None)])
        self.assertEqual(self.fake.values,{6:"unrelated window property"})
        self.assertFalse(t.taskbar_properties(101))
        self.assertTrue(t.clear_taskbar(101))

    def test_foreign_window_or_python_target_not_modified(self):
        self.assertFalse(t.configure_taskbar(999,self.path))
        self.assertFalse(t.configure_taskbar(101,sys.executable))
        self.assertFalse(t.configure_taskbar(101,"GoodMPV.exe"))
        self.assertFalse(t.clear_taskbar(999))
        self.assertEqual(t.taskbar_properties(999),{})
        self.assertEqual(self.fake.calls,[])

    def test_optional_icon_failure_uses_fallback(self):
        self.fake.fail.add((3,self.path + ",-1"))
        self.assertTrue(t.configure_taskbar(101,self.path))
        self.assertNotIn(3,self.fake.values)
        self.assertEqual(self.fake.values[2],'"'+self.path+'"')
        self.assertEqual(self.fake.values[4],"GoodMPV")
        self.assertEqual(self.fake.calls[-1],(5,"GoodMPV.Player"))
        self.assertTrue(t.clear_taskbar(101))
        self.assertNotIn((3,None),self.fake.calls)

    def test_mandatory_failure_rolls_back_successful_properties(self):
        self.fake.fail.add((4,"GoodMPV"))
        self.assertFalse(t.configure_taskbar(101,self.path))
        self.assertEqual(self.fake.calls,[(2,'"'+self.path+'"'),(4,"GoodMPV"),(2,None)])
        self.assertEqual(self.fake.values,{6:"unrelated window property"})
        self.assertNotIn(101,t._registered)

    def test_partial_rollback_is_retried_on_close(self):
        self.fake.fail.update({(5,"GoodMPV.Player"),(4,None)})
        self.assertFalse(t.configure_taskbar(101,self.path))
        self.assertEqual(t._registered[101],{4:"GoodMPV"})
        self.fake.fail.clear()
        self.assertTrue(t.clear_taskbar(101))
        self.assertEqual(self.fake.values,{6:"unrelated window property"})

    def test_recycled_or_modified_window_not_assumed_registered(self):
        self.assertTrue(t.configure_taskbar(101,self.path))
        self.fake.values={6:"unrelated window property",4:"new window value"};self.fake.calls.clear()
        self.assertTrue(t.configure_taskbar(101,self.path))
        self.assertEqual(self.fake.calls[0],(2,'"'+self.path+'"')) # no clearing unrelated recycled value
        self.fake.values[4]="other app-owned display"
        self.assertTrue(t.clear_taskbar(101))
        self.assertEqual(self.fake.values,{6:"unrelated window property",4:"other app-owned display"})

    def test_abi_and_nonthrowing_shell_failure(self):
        self.assertEqual(ctypes.sizeof(t._GUID),16)
        self.assertEqual(ctypes.sizeof(t._KEY),20)
        self.assertEqual(ctypes.sizeof(t._PV),24 if ctypes.sizeof(ctypes.c_void_p)==8 else 16)
        class Native:
            identity=lambda self,app_id: 0
        with patch.object(t,"_api",return_value=Native()):
            self.assertTrue(t.set_process_identity())
        with patch.object(t,"_api",side_effect=OSError("unavailable")), patch.object(t,"_log",side_effect=RuntimeError("teardown")):
            self.assertFalse(t.set_process_identity())

if __name__ == "__main__":
    unittest.main(verbosity=2)
