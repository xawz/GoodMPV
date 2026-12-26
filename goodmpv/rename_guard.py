"""The Library owns classification of unresolved episode groups.

Provider callers must not guess from a numeric basename: a standalone film
can legitimately have a numeric title. Consult the current Library decision,
including retired names, before using a local path as remote identity.
"""
import os
import re


def rename_pending(library, path):
    check = getattr(library, "isRenamePending", None)
    return bool(path) and callable(check) and check(path) is True


def rename_unclassified(library, path):
    """Defer possible old numbered-file writes until initial scan classification."""
    if not path or not re.fullmatch(r"[0-9]{1,3}", os.path.splitext(os.path.basename(path))[0]):
        return False
    if getattr(library, "_scanned", True):
        return False
    root = getattr(library, "root", lambda: "")()
    if not root:
        return False
    try:
        root = os.path.normcase(os.path.abspath(root))
        return os.path.commonpath([root, os.path.normcase(os.path.abspath(path))]) == root
    except (TypeError, ValueError):
        return False
