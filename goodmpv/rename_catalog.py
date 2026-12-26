"""Separate, exact catalogue choice for the local rename workflow.

Uses the existing debounced, bounded public catalogue search. A result must be
chosen from the current response; QML carries an opaque confirmation token,
not user-editable provider identifiers or a trusted title string.
"""
from __future__ import annotations

from collections import OrderedDict
import secrets
import time

from PySide6.QtCore import Slot

from .global_search import GlobalSearch


class RenameCatalog(GlobalSearch):
    def __init__(self, settings, simkl, parent=None):
        self._choices = OrderedDict()
        super().__init__(settings, simkl, parent)

    @Slot(str, int, result="QVariantMap")
    def choose(self, kind, sid):
        if self._closed or self._state != "ready":
            return {}
        matches = [r for r in self._results if r["kind"] == kind and r["sid"] == sid]
        if len(matches) != 1:
            return {}
        r = matches[0]
        result = {"kind": r["kind"], "id": r["sid"], "title": r["title"],
                  "year": r.get("year") or 0}
        # Multiple files can use the same selected catalogue choice.
        token = secrets.token_urlsafe(24)
        self._choices[token] = (time.monotonic(), result)
        while len(self._choices) > 256:
            self._choices.popitem(last=False)
        return dict(result, token=token)

    def resolve(self, token):
        value = self._choices.get(token) if isinstance(token, str) else None
        if self._closed or not value or time.monotonic() - value[0] > 1800:
            return None
        return dict(value[1])

    @Slot()
    def clearChoices(self):
        self._choices.clear()
        self.cancel()

    def close(self):
        self._choices.clear()
        super().close()
