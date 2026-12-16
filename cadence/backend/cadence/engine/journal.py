"""The day journal: the day's typed events, each stamped with the band the building is in from then on."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

log = logging.getLogger(__name__)

MAX_EVENTS = 60
REPEAT_SECONDS = 60

_STAMPS = ("t", "band")


class Journal:
    """The current day's events, oldest first, plus what the engine last saw (`marks`)."""

    def __init__(self, date: str = "", events: list[dict] | None = None, dropped: int = 0, marks: dict | None = None) -> None:
        self.date = date
        self.events: list[dict] = events if events is not None else []
        self.dropped = dropped
        self.marks: dict = marks if marks is not None else {}

    @classmethod
    def load(cls, raw: Any) -> Journal:
        """A journal from its stored form; an empty one when there is none. Never raises: whatever cannot be
        read (a field of the wrong kind, an event with no type or no time) is left out, with one warning."""
        if raw is None:
            return cls()
        if not isinstance(raw, dict):
            log.warning("The stored day journal could not be read (%s); today's events start again", type(raw).__name__)
            return cls()
        lost: list[str] = []
        date = raw.get("date", "")
        if not isinstance(date, str):
            lost.append("date")
            date = ""
        stored = raw.get("events", [])
        if not isinstance(stored, list):
            lost.append("events")
            stored = []
        events = [dict(e) for e in stored if _readable(e)]
        if len(events) < len(stored):
            lost.append(f"{len(stored) - len(events)} of {len(stored)} events")
        dropped = raw.get("dropped", 0)
        if not isinstance(dropped, int) or isinstance(dropped, bool) or dropped < 0:
            lost.append("dropped")
            dropped = 0
        marks = raw.get("marks", {})
        if not isinstance(marks, dict):
            lost.append("marks")
            marks = {}
        if lost:
            log.warning("Part of the stored day journal could not be read and was left out: %s", ", ".join(lost))
        return cls(date=date, events=events, dropped=dropped, marks=dict(marks))

    def dump(self) -> dict:
        """The stored form, for `load`."""
        return {
            "date": self.date,
            "events": [dict(e) for e in self.events],
            "dropped": self.dropped,
            "marks": dict(self.marks),
        }

    def roll(self, day: str) -> bool:
        """Start `day` with no events, keeping the marks. True if the date changed."""
        if day == self.date:
            return False
        self.date = day
        self.events = []
        self.dropped = 0
        return True

    def add(self, at: datetime, type: str, **fields) -> dict | None:
        """Record an unsettled event; None when it repeats the latest one of its type within a minute."""
        t = at.isoformat(timespec="seconds")
        kept = {k: v for k, v in fields.items() if v is not None}
        latest = next((e for e in reversed(self.events) if e["type"] == type), None)
        if latest is not None and _fields(latest) == {"type": type, **kept}:
            since = datetime.fromisoformat(t) - datetime.fromisoformat(latest["t"])
            if since.total_seconds() < REPEAT_SECONDS:
                return None
        event = {"t": t, "type": type, **kept}
        self._append(event)
        return event

    def settle(self, at: datetime, band: str, *, force: bool = False) -> bool:
        """Stamp every unsettled event with `band`. With none to stamp, add a `state` event when the band
        moved (or `force`). True if anything was stamped or added."""
        unsettled = [e for e in self.events if "band" not in e]
        for e in unsettled:
            e["band"] = band
        changed = bool(unsettled)
        if not unsettled and (force or band != self.marks.get("band")):
            self._append({"t": at.isoformat(timespec="seconds"), "type": "state", "band": band})
            changed = True
        self.marks["band"] = band
        return changed

    def published(self) -> list[dict]:
        """The settled events, oldest first."""
        return [dict(e) for e in self.events if "band" in e]

    def _append(self, event: dict) -> None:
        self.events.append(event)
        over = len(self.events) - MAX_EVENTS
        if over > 0:
            del self.events[:over]
            self.dropped += over


def _readable(event: Any) -> bool:
    """A stored event the journal can work with: a type, a time with its zone, and a band if it has one."""
    if not isinstance(event, dict) or not isinstance(event.get("type"), str) or not isinstance(event.get("t"), str):
        return False
    if "band" in event and not isinstance(event["band"], str):
        return False
    try:
        return datetime.fromisoformat(event["t"]).tzinfo is not None
    except ValueError:
        return False


def _fields(event: dict) -> dict:
    """An event's type and fields, without its time and band."""
    return {k: v for k, v in event.items() if k not in _STAMPS}
