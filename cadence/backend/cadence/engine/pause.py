"""Cadence's one switch, while it is off: until somebody switches it on again, or for the rest of the day. Pure: the engine hands
it the time and the days' rows, keeps the answer (`Engine.paused`) and acts on it."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo

from ..models import ResolvedChapter
from .schedule import add_days, lets_run, midnight

# What the command `pause` and its route take, and what each asks of `Engine.pause`: (on, today).
MODES = {"on": (True, False), "today": (True, True), "off": (False, False)}

FIXED = ("clock", "sun")  # the kinds of a start or an end that comes at a time known ahead
NOON = time(12, 0)  # a change from then on is no morning's: outside, a day's first can be at dusk


@dataclass(frozen=True)
class Paused:
    """Cadence is switched off."""

    since: datetime  # when somebody switched it off, in the way it is off now
    today: bool  # for the rest of that day: it comes back by itself. Else only when somebody switches it on
    until: datetime | None = None  # when it comes back by itself, as last judged (`Engine._paused_until`). None: it does not

    @classmethod
    def read(cls, raw: Any) -> Paused | None:
        """The switch as it was stored (`stored`). None: it is on; so is one that cannot be read."""
        try:
            return cls(since=datetime.fromisoformat(raw["since"]), today=raw.get("today") is True) if raw else None
        except (AttributeError, KeyError, TypeError, ValueError):
            return None

    def stored(self) -> dict[str, str | bool]:
        """As the runtime record keeps it. Not until when: that is judged anew, since tomorrow's template can still change."""
        return {"since": self.since.isoformat(), "today": self.today}

    @property
    def off(self) -> str:
        """How it is off, as people are told it: "off", or "off until 06:46"."""
        return f"off until {self.until.strftime('%H:%M')}" if self.until is not None else "off"

    def shown(self) -> dict[str, str | None]:
        """As the status has it, for the pages and the cards."""
        return {"since": self.since.isoformat(), "until": self.until.isoformat() if self.until is not None else None}


class Fixed(NamedTuple):
    """When the light changes on one day at times known ahead."""

    starts: list[datetime]  # of the day's own chapters
    ends: list[datetime]  # after midnight, of the chapters of the night before


def _starts_by(r: ResolvedChapter) -> str | None:
    """When the row has started at the latest (ISO). None: it waits, and nothing says until when."""
    return r.start or r.latest


def fixed_changes(rows_today: list[ResolvedChapter], rows_yesterday: list[ResolvedChapter], day: date, tz: ZoneInfo) -> Fixed:
    """The fixed changes of `day`: the starts of its own rows by the clock or the sun (one that may come sooner by light counts from
    its sun time; one marked after midnight starts on the next day), and such an end of the chapter that runs on into it from the
    day before. A row that another row of its night takes over from before its end does not end then, and neither does one that waits
    for its start and may never have it."""
    starts = [datetime.fromisoformat(r.nominal) for r in rows_today if r.enabled and not r.tail and r.kind in FIXED]
    ends = []
    night = [r for r in rows_yesterday if r.enabled and _starts_by(r) and (not r.tail or lets_run(r, rows_today))]
    for i, r in enumerate(night):
        if r.end is None or r.end_kind not in FIXED:
            continue
        end = datetime.fromisoformat(r.end)
        taken_over = any(datetime.fromisoformat(_starts_by(later)) <= end for later in night[i + 1 :])
        if midnight(day, tz) < end < midnight(add_days(day, 1), tz) and not taken_over:
            ends.append(end)
    return Fixed(starts, ends)


def ends_at(since: datetime, that_day: Fixed, next_day: Fixed, tz: ZoneInfo) -> datetime:
    """When "off for the rest of today", switched off at `since`, is over: at the first fixed change of the next morning. That is
    still this day's own for as long as the morning has not begun, that is, no chapter of the day's own has started at a fixed time
    since midnight: later in the morning it would come back while today goes on. With no such change before noon on either day, when
    the day it was switched off on is over."""
    day = since.astimezone(tz).date()
    begun = any(midnight(day, tz) < start <= since for start in that_day.starts)
    ahead = [*next_day.starts, *next_day.ends, *([] if begun else [*that_day.starts, *that_day.ends])]
    mornings = (change for change in ahead if change > since and change.astimezone(tz).time() < NOON)
    return min(mornings, default=midnight(add_days(day, 1), tz))
