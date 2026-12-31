"""What the parts round the engine may ask of it, and what they may tell it. What one part alone needs besides is handed to it as it is made
(`Engine.__init__`); none of them sees the engine."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, tzinfo
from typing import Any

from ..models import CadenceScene, Chapter, DayPlan, LampGroup, LampScene, Settings, Template
from .suntimes import Sun


@dataclass(frozen=True)
class Asks:
    """What they may ask. Made once, of functions that ask the engine each time."""

    now: Callable[[], datetime]  # the time in the building
    clock: Callable[[], float]  # the same in seconds, for how long ago something was: a keypad light sent, a sensor on, a calendar read
    settings: Callable[[], Settings]
    scenes: Callable[[], dict[str, CadenceScene]]
    dry_run: Callable[[], bool]  # nothing may be sent
    chapter: Callable[[], Chapter | None]  # the one running: a change by hand follows its choice, and a hold is its
    applied: Callable[[], dict | None]  # the record of the look that is on (`applied.py` reads it)
    why_not: Callable[[], str | None]  # why Cadence is not running the look, in plain words; None when it is
    plan: Callable[[date], DayPlan | None]  # what a day's own plan says of it
    templates: Callable[[], dict[str, Template]]
    away_look: Callable[[], Template | None]  # the Away template while the building is on away lights
    lamp_groups: Callable[[], list[LampGroup]]
    lamp_scenes: Callable[[], dict[str, LampScene]]
    monotonic: Callable[[], float]  # seconds by a clock that nothing puts forward or back

    @property
    def running(self) -> bool:
        """Whether Cadence is running the look, so that a change to it is someone's doing."""
        return self.why_not() is None


@dataclass(frozen=True)
class Place:
    """Where the building is, for what reads its clock and its sun."""

    tz: Callable[[], tzinfo]  # UTC until it is known
    sun: Callable[[], Sun | None]
    known: Callable[[], bool]  # whether Home Assistant has ever said: until then the clock and the date may not be the building's


@dataclass(frozen=True)
class Tells:
    """What they may tell it."""

    log: Callable[..., Any]  # a line in Activity: (level, kind, message, detail)
    event: Callable[..., Any]  # an event in the day journal: (type, **fields)
    save: Callable[[], Any]  # something kept over a restart has changed
    wake: Callable[[], Any]  # a tick soon: something it decides by, or the pages show, has changed
