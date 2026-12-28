"""Fullscreen curtain and child alpha lifetime guards without actual HWNDs."""
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch
from PySide6.QtGui import QColor, QImage
from PySide6.QtCore import QObject, QCoreApplication, QThread, Signal as QtSignal

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from goodmpv import host as hm
from goodmpv.host import Host, _Curtain


class Signal:
    def __init__(self):
        self.events=[]; self.hook=None
    def emit(self,*args):
        self.events.append(args)
        if self.hook:self.hook(*args)


class Timer:
    callbacks=[]
    def __init__(self):self.active=False;self.starts=0;self.stops=0
    def start(self):self.active=True;self.starts+=1
    def stop(self):self.active=False;self.stops+=1
    def isActive(self):return self.active
    @staticmethod
    def singleShot(*args):
        Timer.callbacks.append(args[-1])


def image():
    im=QImage(4,4,QImage.Format_RGB32);im.fill(QColor("red"));return im


class Overlay:
    def grabWindow(self):return image()


class Curtain:
    def __init__(self):
        self.callbacks=[];self.lifts=0;self.fail=False
    def show_at(self,*args):
        if self.fail:raise RuntimeError("synthetic curtain failure")
        self.callbacks.append(args[-2])
    def lift(self):self.lifts+=1


class FakeHost:
    _smooth=Host._smooth
    _curtainStartDeadline=Host._curtainStartDeadline
    _afterCurtain=Host._afterCurtain
    _windowPaintSettled=Host._windowPaintSettled
    _waitTick=Host._waitTick
    _finishWindowTransition=Host._finishWindowTransition
    _cancelWindowTransition=Host._cancelWindowTransition
    _renewChild=Host._renewChild
    _refreshFullscreenChild=Host._refreshFullscreenChild
    _childSurfaceStable=Host._childSurfaceStable
    _armWindowPaintWhenStable=Host._armWindowPaintWhenStable

    def __init__(self):
        self._windowTransitionBusy=False
        self._windowTransitionSerial=0
        self._windowTransitionApplied=False
        self._windowPaintReady=False
        self._waitSerial=0
        self._zClosing=False
        self._bridgePaintSerial=-1
        self._bridgePaintEpoch=0
        self._childRenewing=False;self._childRefreshPending=False
        self.arms=[]
        self._overlay=Overlay()
        self._curtain=Curtain()
        self._videoTarget=None
        self._waitT=Timer()
        self.windowTransitionChanged=Signal()
        self.actions=[]
        self.captures=0
        self.size=(800,450)
        self._childStamp=((800,450),(800,450),1.,False)
        self.stamp=self._childStamp
        self.oneWindow=True
        self._ovHwnd=1
        self._fsTransition=False
        self._resizeT=Timer()
        self.changes=[]
        self.capture_hook=None

    def grabFrame(self):
        self.captures+=1
        if self.capture_hook:self.capture_hook()
        return image()
    def videoSize(self):return self.size
    def armBridgePaint(self,serial):
        assert serial>=0 or self._childSurfaceStable(), "negative proof armed before final child"
        self._bridgePaintSerial=serial;self.arms.append(serial)
    def cancelBridgePaint(self):self._bridgePaintSerial=-1;self._bridgePaintEpoch+=1
    def _queueResizeCursorRepair(self):pass
    def _updateFullscreenZOrder(self,force=False):pass
    def _cancelFullscreenSettle(self):pass
    def _queueFullscreenZOrder(self):pass
    def _overlaySurfaceStamp(self):return self.stamp
    def _newChild(self):
        self.changes.append("newChild");self._childStamp=self.stamp
    def _syncVideoRegion(self):self.changes.append("syncTarget")


class TestCurtainGuards(unittest.TestCase):
    def setUp(self):
        Timer.callbacks.clear()
        self.timerpatch=patch.object(hm,"QTimer",Timer);self.timerpatch.start()
        self.addCleanup(self.timerpatch.stop)
        self.host=FakeHost()
        self.rect=(0,0,800,450)

    def smooth(self,label="first"):
        self.host._smooth(lambda:self.host.actions.append(label),self.rect)

    def paint(self,index=0):
        self.host._curtain.callbacks[index]()

    def ticks(self,n):
        for _ in range(n):
            if self.host._waitT.active:self.host._waitTick()

    def ready(self):
        if self.host._bridgePaintSerial==-1:self.ticks(1)
        serial=-1000-self.host._windowTransitionSerial
        self.assertEqual(self.host._bridgePaintSerial,serial)
        self.host.cancelBridgePaint()
        self.host._windowPaintSettled(serial)

    def test_reserve_before_capture_and_overlap_rejected(self):
        self.host.capture_hook=lambda:self.smooth("reentrant")
        self.smooth()
        self.smooth("overlap")
        self.assertTrue(self.host._windowTransitionBusy)
        self.assertEqual(self.host.captures,1)
        self.assertEqual(len(self.host._curtain.callbacks),1)
        self.paint()
        self.paint()  # duplicate queued paint callback cannot reapply
        self.assertEqual(self.host.actions,["first"])
        self.assertEqual(self.host._waitT.starts,1)
        self.ticks(5)
        self.assertTrue(self.host._windowTransitionBusy)  # overlay proof required
        self.ready()
        self.ticks(1)
        self.assertFalse(self.host._windowTransitionBusy)
        self.assertEqual(self.host._curtain.lifts,1)
        self.assertEqual(len(self.host.windowTransitionChanged.events),2)

    def test_active_unavailable_output_is_not_ready(self):
        self.smooth();self.paint();self.ready()
        self.host.size=(0,0)
        self.ticks(12)
        self.assertTrue(self.host._windowTransitionBusy)
        self.assertEqual(self.host._waitOk,0)
        self.host.size=(800,450);self.ticks(4)
        self.assertFalse(self.host._windowTransitionBusy)

    def test_idle_no_video_requires_fresh_overlay(self):
        self.smooth();self.paint()
        self.host.size=None
        self.ticks(6)
        self.assertTrue(self.host._windowTransitionBusy)
        self.ready();self.ticks(1)
        self.assertFalse(self.host._windowTransitionBusy)

    def test_bounded_no_paint_no_output(self):
        self.smooth();self.paint()
        self.host.size=(0,0)
        self.ticks(74)
        self.assertTrue(self.host._windowTransitionBusy)
        self.ticks(1)
        self.assertFalse(self.host._windowTransitionBusy)
        self.assertFalse(self.host._waitT.active)
        self.assertEqual(self.host._bridgePaintSerial,-1)

    def test_start_deadline_applies_once_and_discards_late_reveal(self):
        self.smooth()
        self.assertEqual(len(Timer.callbacks),1)
        Timer.callbacks[0]()
        self.assertEqual(self.host.actions,["first"])
        self.paint()
        self.assertEqual(self.host.actions,["first"])
        self.ready();self.ticks(4)
        self.assertFalse(self.host._windowTransitionBusy)

    def test_close_cancel_stale_callback_and_new_serial(self):
        self.smooth("old")
        old_serial=self.host._windowTransitionSerial
        old_callback=self.host._curtain.callbacks[0]
        old_deadline=Timer.callbacks[0]
        self.host._cancelWindowTransition()
        self.assertFalse(self.host._windowTransitionBusy)
        self.smooth("new")
        self.assertNotEqual(self.host._windowTransitionSerial,old_serial)
        old_callback();old_deadline()
        self.host._windowPaintSettled(-1000-old_serial)
        self.assertFalse(self.host._windowPaintReady)
        self.assertEqual(self.host.actions,[])
        self.paint(1);self.ready();self.ticks(4)
        self.assertEqual(self.host.actions,["new"])
        self.assertFalse(self.host._windowTransitionBusy)

    def test_cancel_reentrantly_from_busy_notification_before_capture(self):
        def changed():
            if self.host._windowTransitionBusy:
                self.host.windowTransitionChanged.hook=None
                self.host._cancelWindowTransition()
        self.host.windowTransitionChanged.hook=changed
        self.smooth("cancelled")
        self.assertFalse(self.host._windowTransitionBusy)
        self.assertEqual(self.host.captures,0)
        self.assertEqual(self.host._curtain.callbacks,[])
        self.assertEqual(self.host.actions,[])
        self.smooth("next");self.paint();self.ready();self.ticks(4)
        self.assertEqual(self.host.actions,["next"])

    def test_cancel_during_capture_never_shows_stale_curtain(self):
        def cancel():
            self.host.capture_hook=None
            self.host._cancelWindowTransition()
        self.host.capture_hook=cancel
        self.smooth("cancelled")
        self.assertFalse(self.host._windowTransitionBusy)
        self.assertEqual(self.host.captures,1)
        self.assertEqual(self.host._curtain.callbacks,[])
        self.assertEqual(Timer.callbacks,[])
        self.assertEqual(self.host.actions,[])

    def test_cancel_during_native_change_never_arms_stale_wait(self):
        def change():
            self.host.actions.append("applied")
            self.host._cancelWindowTransition()
        self.host._smooth(change,self.rect);self.paint()
        self.assertEqual(self.host.actions,["applied"])
        self.assertFalse(self.host._windowTransitionBusy)
        self.assertEqual(self.host._waitT.starts,0)
        self.assertEqual(self.host._bridgePaintSerial,-1)
        self.paint()
        self.assertEqual(self.host.actions,["applied"])
    def test_show_failure_and_native_change_failure_cleanup(self):
        self.host._curtain.fail=True
        self.smooth()
        self.assertEqual(self.host.actions,["first"])
        self.ready();self.ticks(4)
        self.assertFalse(self.host._windowTransitionBusy)
        self.host._curtain.fail=False
        def fail():raise RuntimeError("synthetic change failure")
        self.host._smooth(fail,self.rect);self.paint()
        self.assertFalse(self.host._windowTransitionBusy)
        self.assertFalse(self.host._waitT.active)

    def test_no_target_immediate_change_and_cleanup(self):
        self.host._smooth(lambda:self.host.actions.append("immediate"),None)
        self.assertEqual(self.host.actions,["immediate"])
        self.assertFalse(self.host._windowTransitionBusy)
        self.assertEqual(self.host.captures,0)
        self.host._zClosing=True;self.smooth()
        self.assertEqual(self.host.actions,["immediate"])

    def test_no_negative_proof_until_deferred_child_is_stable(self):
        def native_change():
            self.host.actions.append("maximize")
            self.host.stamp=((1200,700),(1200,700),1.,False)
            self.host._resizeT.start()
        self.host._smooth(native_change,self.rect);self.paint()
        self.assertEqual(self.host.arms,[])  # no proof in native placement stack
        self.ticks(7)
        self.assertEqual(self.host.arms,[])  # pending native recreation
        self.host._resizeT.stop();self.host._renewChild()
        self.assertEqual(self.host.changes,["newChild"])
        self.ticks(1)
        self.assertEqual(self.host.arms,[-1000-self.host._windowTransitionSerial])
        self.ready();self.ticks(1)
        self.assertFalse(self.host._windowTransitionBusy)

    def test_stale_proof_is_invalidated_by_new_child_stamp(self):
        self.smooth();self.paint();self.ticks(1)
        serial=-1000-self.host._windowTransitionSerial
        self.assertEqual(self.host.arms,[serial])
        self.host._refreshFullscreenChild()
        self.host._windowPaintSettled(serial)
        self.assertFalse(self.host._windowPaintReady)
        self.ticks(5)
        self.assertTrue(self.host._windowTransitionBusy)
        # Real _newChild disarms the previous relay before destroying HWND;
        # simulate that here, then confirm a fresh proof is required.
        self.host.cancelBridgePaint()
        self.host._resizeT.stop();self.host._renewChild()
        self.ticks(1)
        self.assertEqual(self.host.arms,[serial,serial])
        self.ready();self.ticks(1)
        self.assertFalse(self.host._windowTransitionBusy)

    def test_actual_new_child_disarms_before_destroy_and_exact_rearm(self):
        class Child:
            def __init__(self,host,cancel=False):self.host=host;self.cancel=cancel
            def isActive(self):return False
            def destroy(self):
                assert self.host._childRenewing and self.host._ovHwnd==0
                assert self.host._bridgePaintSerial==-1
                self.host.changes.append("destroy")
                if self.cancel:self.host.cancelBridgePaint()
            def setParent(self,host):assert host is self.host
            def setGeometry(self,*args):pass
            def show(self):self.host.changes.append("show")
            def winId(self):return 2
        class ActualChild(FakeHost):
            _newChild=Host._newChild
            def width(self):return 800
            def height(self):return 450
            def _retireFullscreenMark(self,*a):pass
            def _keepOnTop(self):pass
            def isActive(self):return False
        with patch.object(hm,"_log",lambda *a:None):
            for serial,cancel,expected_arm in ((31,False,[31]),(31,True,[]),(-1021,False,[])):
                h=ActualChild();h._overlay=Child(h,cancel)
                h._bridgePaintSerial=serial
                h._newChild()
                self.assertEqual(h.changes,["destroy","show"])
                self.assertEqual(h._ovHwnd,2);self.assertFalse(h._childRenewing)
                self.assertEqual(h.arms,expected_arm)
    def test_real_curtain_lift_invalidates_scheduled_reveal(self):
        class Fake:
            _reveal=_Curtain._reveal;lift=_Curtain.lift
            def __init__(self):
                self._generation=10;self._then=lambda:None;self._img=image();self.opacity=[]
            def setOpacity(self,v):self.opacity.append(v)
            def winId(self):return 123  # fake only, user32 patched below
        class FakeUser32:
            @staticmethod
            def SetWindowPos(*a):return True
        f=Fake();done=[]
        with patch.object(hm,"_u",FakeUser32()),patch.object(hm,"_dwm",None):
            f.lift();f._reveal(lambda:done.append("old"),10)
            self.assertEqual(done,[])
            self.assertEqual(f.opacity,[0.0])
            self.assertIsNone(f._then)
            self.assertIsNone(f._img)
            f._reveal(lambda:done.append("new"),11)
            self.assertEqual(done,["new"])
            self.assertEqual(f.opacity,[0.0,1.0])

    def test_child_refresh_logical_physical_dpi_and_fullscreen_signature(self):
        self.host._renewChild()
        self.assertEqual(self.host.changes,[])
        self.host.stamp=((800,450),(800,450),1.,True)
        self.host._fsTransition=True
        self.host._renewChild()
        self.assertEqual(self.host.changes,[])  # intermediate geometry
        self.host._fsTransition=False
        self.host._renewChild()
        self.assertEqual(self.host.changes,["newChild"])  # same-size fullscreen
        self.host._renewChild()
        self.assertEqual(self.host.changes,["newChild"])
        self.host.stamp=((800,450),(1000,563),1.25,True)
        self.host._renewChild()
        self.assertEqual(self.host.changes,["newChild","newChild"])
        self.host._refreshFullscreenChild()
        self.assertEqual(self.host.changes,["newChild","newChild"])  # queued, not synchronous
        self.assertTrue(self.host._childRefreshPending and self.host._resizeT.isActive())
        self.assertFalse(self.host._childSurfaceStable())
        self.host._resizeT.stop();self.host._renewChild()
        self.assertEqual(self.host.changes,["newChild","newChild","newChild"])
        self.assertTrue(self.host._childSurfaceStable())
        self.host._renewChild()
        self.assertEqual(len(self.host.changes),3)  # once only
        self.host.oneWindow=False
        self.host._refreshFullscreenChild();self.host._renewChild(force=True)
        self.assertEqual(len(self.host.changes),3)  # no child recreation in two-window


class TestQueuedPaintRelay(unittest.TestCase):
    def test_real_qt_queued_delivery_and_canceled_same_serial_lifetime(self):
        app=QCoreApplication.instance() or QCoreApplication([])
        class Overlay(QObject):
            frameSwapped=QtSignal()
            def __init__(self):super().__init__();self.updates=0
            def isExposed(self):return True
            def update(self):self.updates+=1
        class GuiHost(QObject):
            videoBridgePainted=QtSignal(int)
            armBridgePaint=Host.armBridgePaint
            cancelBridgePaint=Host.cancelBridgePaint
            _bridgeFrameOnGui=Host._bridgeFrameOnGui
            def __init__(self):
                super().__init__();self._zClosing=False;self._childRenewing=False
                self._bridgePaintEpoch=0;self._bridgePaintSerial=-1
                self._bridgePaintOverlay=None;self._bridgePaintRelay=None
                self._bridgePaintCount=0;self._overlay=Overlay()
        h=GuiHost();events=[]
        h.videoBridgePainted.connect(lambda serial:events.append((serial,QThread.currentThread()==app.thread())))
        def emit_worker():
            t=threading.Thread(target=h._overlay.frameSwapped.emit);t.start();t.join(2)
            self.assertFalse(t.is_alive())
        h.armBridgePaint(77);old=h._bridgePaintRelay
        emit_worker()
        self.assertEqual(h._bridgePaintCount,0)  # no worker-side Python delivery
        h.cancelBridgePaint();self.assertFalse(old.active)
        h.armBridgePaint(77)  # immutable new receiver, deliberately same serial
        app.processEvents()
        self.assertEqual(h._bridgePaintCount,0)  # stale queued relay cannot certify
        emit_worker();app.processEvents()
        self.assertEqual(h._bridgePaintCount,1);self.assertEqual(events,[])
        emit_worker();app.processEvents()
        self.assertEqual(events,[(77,True)])
        self.assertEqual(h._bridgePaintSerial,-1)
        h.cancelBridgePaint();app.processEvents()

if __name__=="__main__":
    unittest.main(verbosity=2)
