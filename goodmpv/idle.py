"""While GoodMPV sits idle (nothing playing, no mouse or keys for a while, or minimised) it hands
its memory back to Windows, so Task Manager shows a small number. Windows gives the pages back the
moment they're touched again, so using the app afterwards feels the same."""
import ctypes
import gc
import sys

from PySide6.QtCore import QEvent, QObject, QTimer

_ACTIVE = {QEvent.MouseMove, QEvent.MouseButtonPress, QEvent.Wheel, QEvent.KeyPress, QEvent.TouchBegin}


class IdleTrim(QObject):
    def __init__(self, app, playing, after_ms=20000):
        super().__init__(app)
        self._playing = playing            # callable: True while a video is loaded
        self._trimmed = False
        self._timer = QTimer(self, singleShot=True, interval=after_ms)
        self._timer.timeout.connect(self.trim)
        self._timer.start()
        app.installEventFilter(self)
        app.applicationStateChanged.connect(self._onState)

    def eventFilter(self, obj, ev):
        if ev.type() in _ACTIVE:
            self._trimmed = False
            self._timer.start()            # restarts the countdown
        return False

    def _onState(self, state):
        from PySide6.QtCore import Qt
        if state != Qt.ApplicationActive:      # minimised or another window in front: trim soon
            self._timer.start(3000)
        else:
            self._timer.setInterval(20000)

    def trim(self):
        self._timer.setInterval(20000)
        if self._trimmed:
            return
        if self._playing():
            self._timer.start()            # check again later: you'll be back in the library at some point
            return
        self._trimmed = True
        gc.collect()
        if sys.platform == "win32":
            try:
                k = ctypes.windll.kernel32
                k.SetProcessWorkingSetSize(ctypes.c_void_p(-1), ctypes.c_size_t(-1), ctypes.c_size_t(-1))
            except Exception:
                pass
