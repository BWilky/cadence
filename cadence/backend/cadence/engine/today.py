"""What the engine knows of today when it works out what runs: one value, handed to every step that asks."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from functools import cached_property

from ..models import Chapter, DayPlan, Settings, Template

Pick = tuple[Template | None, DayPlan | None]  # what picks a day's default (`Engine._pick_from`): its template or the day itself, never both


@dataclass(frozen=True)
class Today:
    """Made in one place (`Engine._what_runs`), once each time what runs is asked, and the same until the tick, or the look applied
    by hand, that asked is over. What the steps find on the way (the rows, the current chapter, the night) is not part of it."""

    day: date
    s: Settings
    now: datetime
    asleep: bool | None
    pick: Pick
    dflt: Chapter | None  # today's default beneath, read. None: there is none, or one that cannot be read
    ypick: Pick  # what picks yesterday's
    read_default: Callable[[Template | None, DayPlan | None, Settings], Chapter | None]  # `Engine._default_for`

    @cached_property
    def ydflt(self) -> Chapter | None:
        """Yesterday's default beneath, read when something first asks for it, and once: most of a day nothing does."""
        return self.read_default(*self.ypick, self.s)
