"""Sign-ins in settings.json are locked to your Windows account (Windows' own data protection), so a
copy of the GoodMPV folder on someone else's PC isn't signed in as you."""
import base64
import ctypes
from ctypes import wintypes

MARK = "win:"


class _Blob(ctypes.Structure):
    _fields_ = [("n", wintypes.DWORD), ("p", ctypes.POINTER(ctypes.c_char))]


def _run(fn, data):
    src = _Blob(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_char)))
    out = _Blob()
    if not fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(out)):      # 1: never show a window
        raise OSError("Windows data protection failed")
    try:
        return ctypes.string_at(out.p, out.n)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(out.p, ctypes.c_void_p))


def lock(text):
    if not isinstance(text, str) or not text or text.startswith(MARK):
        return text
    try:
        return MARK + base64.b64encode(_run(ctypes.windll.crypt32.CryptProtectData, text.encode("utf-8"))).decode()
    except OSError:
        return text


def unlock(text):
    """The plain text, or "" when it was locked by another Windows account."""
    if not isinstance(text, str) or not text.startswith(MARK):
        return text
    try:
        return _run(ctypes.windll.crypt32.CryptUnprotectData, base64.b64decode(text[len(MARK):])).decode("utf-8")
    except (OSError, ValueError):
        return ""
