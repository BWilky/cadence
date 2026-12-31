"""Cadence's one switch, while it is off: until somebody switches it on again, or for the rest of the day. Pure: the engine hands
it the time and the days' rows, keeps the answer (`Engine.paused`) and acts on it."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo

from ..models import ResolvedChapter
from .schedule import add_days, lets_run, midnight

# What the command `switch` and its route take: how Cadence is then to be. Off lasts until it is switched on, or for the rest of today.
SWITCH_MODES = ("on", "off", "off_today")
SWITCHED_OFF = "Cadence is off"  # why something is not done, as Activity says it (until when, and whose: `Engine._as_switched`, to whoever asks)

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
        """The switch as it was stored (`stored`). None: it is on; so is one that cannot be read, or whose time is in no time zone."""
        try:
            since = datetime.fromisoformat(raw["since"]) if raw else None
            return cls(since=since, today=raw.get("today") is True) if since is not None and since.tzinfo is not None else None
        except (AttributeError, KeyError, TypeError, ValueError):
            return None

    def stored(self) -> dict[str, str | bool]:
        """As the runtime record keeps it. Not until when: that is judged anew, since tomorrow's template can still change."""
        return {"since": self.since.isoformat(), "today": self.today}

    @property
    def till(self) -> str:
        """Until when it is off, as it ends a sentence: " until 06:46". Nothing, when only somebody ends it."""
        return f" until {self.until.strftime('%H:%M')}" if self.until is not None else ""

    @property
    def off(self) -> str:
        """How it is off, as people are told it: "off", or "off until 06:46"."""
        return f"off{self.till}"

    def shown(self) -> dict[str, str | None]:
        """As the status has it, for the pages and the cards."""
        return {"since": self.since.isoformat(), "until": self.until.isoformat() if self.until is not None else None}


class Fixed(NamedTuple):
    """When the light changes on one day at times known ahead, and when its morning begins."""

    starts: list[datetime]  # of the day's own chapters
    ends: list[datetime]  # after midnight, of the chapters of the night before
    begins: datetime | None  # by when the first of its own chapters since midnight has started, whatever starts it. None: not known


def _started_by(r: ResolvedChapter, over: datetime) -> datetime | None:
    """When the row has started at the latest. None: it waits, and nothing says until when. `over` is the midnight its day ends at:
    only a tick of its own date starts a row that waits (`Timetable.what_runs`), so a hard start from then on never comes; that of a
    row marked after midnight does (`Timetable._the_night`)."""
    if r.start:
        return datetime.fromisoformat(r.start)
    hard = datetime.fromisoformat(r.latest) if r.latest else None
    return hard if hard is not None and (r.tail or hard < over) else None


def fixed_changes(rows_today: list[ResolvedChapter], rows_yesterday: list[ResolvedChapter], day: date, tz: ZoneInfo) -> Fixed:
    """The fixed changes of `day`: the starts of its own rows by the clock or the sun (one that may come sooner by light counts from
    its sun time; one marked after midnight starts on the next day), and such an end of the chapter that runs on into it from the
    day before. A row that another row of its night takes over from before its end does not end then, and neither does one that waits
    for its start and may never have it."""
    begin, over = midnight(day, tz), midnight(add_days(day, 1), tz)
    own = [r for r in rows_today if r.enabled and not r.tail]
    starts = [datetime.fromisoformat(r.nominal) for r in own if r.kind in FIXED]
    # as they really started, by light or by a sensor; one that waits, at its hard start, which a tick records only after it has passed
    begins = min((by for r in own if (by := _started_by(r, over)) and by > begin), default=None)
    ends = []
    may_run = (r for r in rows_yesterday if r.enabled and (not r.tail or lets_run(r, rows_today)))
    night = [(r, by) for r in may_run if (by := _started_by(r, begin))]
    for i, (r, _) in enumerate(night):
        if r.end is None or r.end_kind not in FIXED:
            continue
        end = datetime.fromisoformat(r.end)
        taken_over = any(by <= end for _, by in night[i + 1 :])
        if begin < end < over and not taken_over:
            ends.append(end)
    return Fixed(starts, ends, begins)


def ends_at(since: datetime, that_day: Fixed, next_day: Fixed, tz: ZoneInfo) -> datetime:
    """When "off for the rest of today", switched off at `since`, is over: at the first fixed change of the next morning. That is
    still this day's own when its morning had not begun by then, that is, no chapter of the day's own had started since midnight:
    later in the morning it would come back while today goes on. With no such change before noon on either day, when the day it was
    switched off on is over."""
    begun = that_day.begins is not None and that_day.begins <= since
    ahead = [*next_day.starts, *next_day.ends, *([] if begun else [*that_day.starts, *that_day.ends])]
    mornings = (change for change in ahead if change > since and change.astimezone(tz).time() < NOON)
    return min(mornings, default=midnight(add_days(since.astimezone(tz).date(), 1), tz))
