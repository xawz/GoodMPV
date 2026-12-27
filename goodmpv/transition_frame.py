"""Transient screenshots of our own mpv output used only during stage motion.

QML requests an exact opaque token. No desktop capture, files, image URLs from
the network, or last-frame fallback. Copies in this store are bounded and
implicitly shared with Qt's image-loader thread until that request completes.
"""
from __future__ import annotations

from collections import OrderedDict
import re
from threading import Lock

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImage
from PySide6.QtQuick import QQuickImageProvider

_MAX_W, _MAX_H = 1600, 900
_MAX_FRAMES = 3
# Native high-resolution window screenshots are allowed, but reject malformed
# dimensions/stride before handing their backing memory to QImage.
_MAX_SOURCE_SIDE = 16384
_MAX_SOURCE_BYTES = 256 * 1024 * 1024
_TOKEN = re.compile(r"[A-Za-z0-9_-]{1,96}\Z")
_LOCK = Lock()
_FRAMES: OrderedDict[str, QImage] = OrderedDict()

# mpv's bgr0 is native little-endian BGRX on the Windows build. Explicitly
# ignore the fourth byte in all 32-bit layouts, even if zero or transparent:
# the real window composition must stay opaque while covering the native VO.
_FORMATS = {
    "bgr0": (4, QImage.Format_RGB32),
    "bgra": (4, QImage.Format_RGB32),
    "rgb0": (4, QImage.Format_RGBX8888),
    "rgba": (4, QImage.Format_RGBX8888),
    "rgb24": (3, QImage.Format_RGB888),
    "bgr24": (3, QImage.Format_BGR888),
}


def _bounded(image: QImage) -> QImage:
    if image.isNull():
        return QImage()
    if image.width() > _MAX_W or image.height() > _MAX_H:
        image = image.scaled(_MAX_W, _MAX_H, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    # RGB888 conversion removes alpha entirely, and .copy() detaches from
    # the command-reply bytes or arbitrary caller-owned external pixel memory.
    return image.convertToFormat(QImage.Format_RGB888).copy()


def decode_window_frame(result) -> tuple[QImage | None, int, int]:
    """Parse mpv screenshot-raw node result, retain actual output dimensions.

    Usable image is bounded, opaque and detached. Raw width/height are returned
    only on successful decode, for endpoint renderer-readiness verification.
    This function may run on the libmpv event thread, never using a QPixmap.
    """
    if not isinstance(result, dict):
        return None, 0, 0
    try:
        w, h, stride = result["w"], result["h"], result["stride"]
        if any(type(n) is not int for n in (w, h, stride)):
            return None, 0, 0
        fmt = result["format"]
        if isinstance(fmt, bytes):
            fmt = fmt.decode("ascii")
        channels, qt_format = _FORMATS[fmt]
        data = result["data"]
        if not isinstance(data, (bytes, bytearray, memoryview)):
            return None, 0, 0
        if not (0 < w <= _MAX_SOURCE_SIDE and 0 < h <= _MAX_SOURCE_SIDE):
            return None, 0, 0
        if not (w * channels <= stride and stride * h <= _MAX_SOURCE_BYTES):
            return None, 0, 0
        if len(data) < stride * h or len(data) > _MAX_SOURCE_BYTES:
            return None, 0, 0
        raw = QImage(bytes(data), w, h, stride, qt_format)
        image = _bounded(raw)
        return (image, w, h) if not image.isNull() else (None, 0, 0)
    except (KeyError, TypeError, ValueError, RuntimeError, OverflowError, MemoryError, UnicodeError):
        return None, 0, 0


def _valid_token(token) -> bool:
    return isinstance(token, str) and _TOKEN.fullmatch(token) is not None


def store_frame(token: str, image: QImage) -> bool:
    """Store one exact request token. Caller fences stale generations first."""
    if not _valid_token(token) or not isinstance(image, QImage) or image.isNull():
        return False
    try:
        owned = _bounded(image)
    except (MemoryError, RuntimeError, ValueError):
        return False
    if owned.isNull():
        return False
    with _LOCK:
        _FRAMES.pop(token, None)
        _FRAMES[token] = owned
        while len(_FRAMES) > _MAX_FRAMES:
            _FRAMES.popitem(last=False)
    return True


def clear_frame(token: str):
    if _valid_token(token):
        with _LOCK:
            _FRAMES.pop(token, None)


def clear_frames():
    with _LOCK:
        _FRAMES.clear()


class TransitionImageProvider(QQuickImageProvider):
    def __init__(self):
        super().__init__(QQuickImageProvider.ImageType.Image)

    def requestImage(self, id: str, size: QSize, requestedSize: QSize) -> QImage:
        # Copy the implicitly-shared handle while locked. Actual scaling can
        # happen outside the lock; clearing the store cannot free this image
        # while the Qt image loader still owns its reference.
        with _LOCK:
            image = QImage(_FRAMES[id]) if _valid_token(id) and id in _FRAMES else QImage()
        if size is not None:
            size.setWidth(image.width())
            size.setHeight(image.height())
        if image.isNull() or requestedSize is None:
            return image
        # Optional downsize only, preserve pixel aspect ratio and the storage
        # bounds. QML draws the returned texture at its animated rectangle.
        rw, rh = requestedSize.width(), requestedSize.height()
        scale = min(1.0, rw / image.width() if rw > 0 else 1.0,
                     rh / image.height() if rh > 0 else 1.0)
        if scale < 1.0:
            return image.scaled(max(1, round(image.width() * scale)),
                                max(1, round(image.height() * scale)),
                                Qt.KeepAspectRatio, Qt.SmoothTransformation)
        return image


# Both naming conventions describe the same single in-memory provider.
MotionFrame = TransitionImageProvider
