"""A line in Activity: stored, told to the pages, and logged with the add-on's own."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from ...storylines import StorylineStore

log = logging.getLogger(__name__)


class Activity:
    def __init__(self, store: StorylineStore, emit: Callable[[dict], Any]) -> None:
        self.store = store
        self.emit = emit

    def log(self, level: str, kind: str, message: str, detail: dict | None = None) -> None:
        entry = self.store.log(level, kind, message, detail)
        self.emit({"type": "log", "entry": entry})
        getattr(log, level if level != "warn" else "warning", log.info)("%s: %s", kind, message)
