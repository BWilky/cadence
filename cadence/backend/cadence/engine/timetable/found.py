"""What the timetable answers with."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

from ...models import CarryOver, Chapter, DayPlan, ResolvedChapter, Template
from ..today import Today


@dataclass(frozen=True)
class Running:
    """The chapter running (`Timetable.running`): one of today's, yesterday's after midnight, or the default."""

    chapter: Chapter
    row: ResolvedChapter
    day: date  # its own day: yesterday for one carried past midnight; for the default, the day its run took over on, or its night's
    carried: bool  # yesterday's, running on into today (the default too, while it is yesterday's or last night's that runs)
    of_the_night: bool  # ... and carried by the night's step (`Timetable._the_night`): a row of last night


@dataclass(frozen=True)
class Runs:
    """What runs of today's rows and last night's, as one step of `Timetable.what_runs` leaves it for the next."""

    chapters: list[ResolvedChapter]  # today's rows
    ylast: ResolvedChapter | None  # yesterday's last chapter, or, on a night past midnight, its row now carried or last to run
    current: ResolvedChapter | None  # the chapter running
    carried: bool  # ... is yesterday's
    carry_over: CarryOver | None
    nxt: ResolvedChapter | None
    night: Night | None = None  # None for a day and a day before that mark no start after midnight
    beneath: Beneath | None = None  # the default, as the step for the ends finds it (None: that step was not needed, or found none)


@dataclass(frozen=True)
class Found:
    """What `Timetable.what_runs` found, for the rest of the tick."""

    today: Today
    run: Running | None  # the chapter running
    chapters: list[ResolvedChapter]  # today's rows, as the holds and the ends leave them
    carry_over: CarryOver | None
    nxt: ResolvedChapter | None
    beneath: Beneath | None  # the default, as the step for the ends found it (None: that step was not needed, or found none)
    night: Night | None  # None for a day and a day before that mark no start after midnight
    ytmpl: Template | None  # yesterday's template and plan
    yplan: DayPlan | None

    @property
    def carried(self) -> bool:
        """Whether the chapter running is yesterday's, running on into today."""
        return self.run is not None and self.run.carried


@dataclass
class Night:
    """What the tick's step for a night with a start marked after midnight found (`Timetable._the_night`), for the ends and the
    default. Never made for a day and a day before that mark nothing."""

    covering: ResolvedChapter | None = None  # last night's row at 00:00: whether last night's default ran at midnight
    # Last night still runs (before the bound, if today has one) and a row of it marked after midnight that today lets run
    # is still to come: the night is its own day's, so the default beneath it (in a gap before that row) is that day's,
    # carried and dated by that day, and its gaps end no night. Once none is to come (its last row has ended, or one to
    # come no longer is) the night is over: today's default takes over, as in a day with no mark, and the night ends.
    owns: bool = False
    # Tonight has a row marked after midnight that tomorrow lets run: today's default runs on past midnight (tomorrow's
    # `owns`), so no other default is "next at 00:00", an end after midnight is followed by today's, and today's gaps end
    # no night.
    keeps: bool = False
    # When today's and yesterday's first own chapter started (None: none has): a day's night begins at its first own
    # chapter, so the night's gaps keep it only from then (`LampNight.at_change`). Read from the lists and the clock.
    first: datetime | None = None
    yfirst: datetime | None = None
    # While the night runs on: when its row now running stops being the one that runs by the schedule alone, the night's next
    # row (a tail still to come, or one armed that waits) or today's first own start, whichever is first (None: neither).
    until: datetime | None = None


@dataclass
class Beneath:
    """What the tick's step for ends and the default found (`Timetable._chapter_ends`)."""

    running: Chapter | None = None  # the default, when it is the current chapter
    row: ResolvedChapter | None = None  # ... and its row: start (and nominal) when it took over, kind "clock"
    src: date | None = None  # the date its run took over on: its `applied` date, unchanged by midnight (or the night's own day)
    carried: bool = False  # yesterday's default running on into a day whose template picks none, or a night's own default
    info: dict | None = None  # the day's default, when it can be read: {id, name, color}, for the status
    next: dict | None = None  # the status's next chapter while a chapter whose end comes first runs: the default
    watch: set[str] = field(default_factory=set)  # motion sensors of the defaults, to wake the tick
    night_of: date | None = None  # the night's own day, when the default running is the one that fills a gap of that night


def tail_to_come(rows: list[ResolvedChapter], now: datetime, bound: datetime | None) -> bool:
    """Whether a row of last night that starts after midnight (a tail) is still to come before the night's `bound` (None:
    nothing bounds it): it starts later, or it waits, for its condition or for a hold."""
    for r in rows:
        ref = datetime.fromisoformat(r.start or r.nominal)
        if r.tail and r.enabled and (r.start is None and r.pending_condition or ref > now) and (bound is None or ref < bound):
            return True
    return False
