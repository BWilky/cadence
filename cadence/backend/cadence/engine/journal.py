"""The day journal: the day's typed events, each stamped with the band the building is in from then on."""

from __future__ import annotations

from datetime import datetime

MAX_EVENTS = 60
REPEAT_SECONDS = 60

_STAMPS = ("t", "band")


class Journal:
    """The current day's events, oldest first, plus what the engine last saw (`marks`)."""

    def __init__(self, date: str = "", events: list[dict] | None = None, dropped: int = 0,
                 marks: dict | None = None) -> None:
        self.date = date
        self.events: list[dict] = events if events is not None else []
        self.dropped = dropped
        self.marks: dict = marks if marks is not None else {}

    @classmethod
    def load(cls, raw: dict | None) -> Journal:
        """A journal from its stored form; an empty one when there is none."""
        raw = raw or {}
        return cls(
            date=str(raw.get("date", "")),
            events=[dict(e) for e in raw.get("events", [])],
            dropped=int(raw.get("dropped", 0)),
            marks=dict(raw.get("marks", {})),
        )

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


def _fields(event: dict) -> dict:
    """An event's type and fields, without its time and band."""
    return {k: v for k, v in event.items() if k not in _STAMPS}
