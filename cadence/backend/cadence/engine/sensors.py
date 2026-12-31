"""What a sensor, or a Cadence group of them, says: its state, who it sees, since when not, its name for people."""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterable
from datetime import datetime
from typing import NamedTuple

from ..ha.client import HAClient
from ..models import Chapter, Settings


class Seen(NamedTuple):
    """Whether a sensor reference sees someone (`Sensors.seen`)."""

    on: bool | None  # None: no opinion (unavailable, unknown, an empty or missing group, Home Assistant not connected)
    since: datetime | None  # when it is off: when it last changed, the latest of a group's members, readable or not; else None


class Sensors:
    """A sensor reference (`ref`) is a Home Assistant entity or a Cadence sensor group, `group:<id>`."""

    def __init__(self, ha: HAClient, clock: Callable[[], float]) -> None:
        self.ha = ha
        self.clock = clock  # `Asks.clock`
        self.motion_last_on: dict[str, float] = {}  # sensor reference -> when it last saw someone (not saved)

    def state(self, ref: str | None, s: Settings) -> str | None:
        """State of a sensor reference: a Home Assistant entity or a Cadence sensor group (group:<id>)."""
        if not ref:
            return None
        if ref.startswith("group:"):
            g = next((g for g in s.sensor_groups if g.id == ref[6:]), None)
            if not g or not g.entities:
                return None
            states = [self.ha.is_on(e) for e in g.entities]
            known = [x for x in states if x is not None]
            if not known:
                return None
            on = any(known) if g.mode == "any" else all(known)
            return "on" if on else "off"
        return self.ha.state(ref)

    def seen(self, ref: str | None, s: Settings) -> Seen:
        """Whether a sensor reference sees someone, and since when not. While Home Assistant is not connected the states kept
        from before say nothing of now."""
        state = self.state(ref, s) if self.ha.connected.is_set() else None
        if state in (None, "unknown", "unavailable"):
            return Seen(None, None)
        if state == "on":
            return Seen(True, None)
        # A member that dropped out counts from when it did: it may have seen someone until then.
        return Seen(False, self.last_change(self.members(ref, s)))

    def last_change(self, entities: Iterable[str]) -> datetime | None:
        """When one of these last changed state, dropping out and coming back included. None: not known of any."""
        changed: list[datetime] = []
        for e in entities:
            with contextlib.suppress(KeyError, TypeError, ValueError):  # (no time given, or one that cannot be read)
                changed.append(datetime.fromisoformat(self.ha.states[e]["last_changed"]))
        return max(changed, default=None)

    def seen_by(self, ref: str | None, s: Settings) -> str:
        """Who a sensor reference sees, for people: the name of the first of its members that is on, else its own label."""
        for e in sorted(self.members(ref, s)):
            if self.ha.is_on(e):
                return str(self.ha.attr(e, "friendly_name") or e)
        return self.label(ref, s) or "sensor"

    def label(self, ref: str | None, s: Settings) -> str | None:
        if not ref:
            return None
        if ref.startswith("group:"):
            g = next((g for g in s.sensor_groups if g.id == ref[6:]), None)
            return f"{g.name} (group)" if g else ref
        return ref

    def members(self, ref: str | None, s: Settings) -> set[str]:
        if not ref:
            return set()
        if ref.startswith("group:"):
            g = next((g for g in s.sensor_groups if g.id == ref[6:]), None)
            return set(g.entities) if g else set()
        return {ref}

    def saw_someone(self, ref: str) -> None:
        """Someone is seen now: `motion` counts its hold from here."""
        self.motion_last_on[ref] = self.clock()

    def motion(self, s: Settings, chapter: Chapter | None, *, ask: bool = False) -> tuple[bool | None, str | None]:
        """Whether there is motion for the chapter: its sensor (an entity or a Cadence group) is on, or was within its hold.
        `ask`: only answer (a start by light asking whether an end on motion would come): the time motion was last seen is
        not remembered."""
        ref = (chapter.motion_entity if chapter and chapter.motion_entity else None) or s.motion_entity
        if not ref:
            return None, None
        seen = self.seen(ref, s)
        if seen.on:
            if not ask:
                self.saw_someone(ref)
            return True, ref
        hold = (chapter.motion_hold_minutes if chapter else 5) * 60
        last = self.motion_last_on.get(ref)
        if last is None and seen.on is False:
            # Nothing is remembered: from the last change of a sensor that can be read. (Not `since`: one that has just dropped out
            # keeps a building from being quiet, but it has not seen anybody come.)
            cleared = self.last_change(e for e in self.members(ref, s) if self.ha.is_on(e) is not None)
            last = cleared.timestamp() if cleared is not None else None
        if last is not None and self.clock() - last < hold:
            return True, ref
        return seen.on, ref
