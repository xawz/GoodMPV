"""The Library owns classification of unresolved episode groups.

Provider callers must not guess from a numeric basename: a standalone film
can legitimately have a numeric title. Consult the current Library decision,
including retired names, before using a local path as remote identity.
"""
import os
from .rename_plan import detect_placeholders


def rename_pending(library, path):
    check = getattr(library, "isRenamePending", None)
    return bool(path) and callable(check) and check(path) is True


def rename_unclassified(library, path):
    """Defer possible old numbered-file writes until initial scan classification."""
    if not path or getattr(library, "_scanned", True):
        return False
    # Use the same pure recognizer as the rename preview. This only postpones
    # a pre-existing queued write until the Library's real folder context
    # decides; it does NOT mark an isolated filename as rename-pending.
    if not detect_placeholders((path,), allow_bare=True):
        return False
    root = getattr(library, "root", lambda: "")()
    if not root:
        return False
    try:
        root = os.path.normcase(os.path.abspath(root))
        return os.path.commonpath([root, os.path.normcase(os.path.abspath(path))]) == root
    except (TypeError, ValueError):
        return False
