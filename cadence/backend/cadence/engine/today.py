"""What the engine goes by when it works out what a day runs: the moment it works at, and what it knows of today."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from functools import cached_property
from typing import TYPE_CHECKING

from ..models import Chapter, DayPlan, Settings, Template

if TYPE_CHECKING:
    from .day.template_change import Swap


@dataclass(frozen=True)
class Moment:
    """The moment a tick, or a look applied by hand, works at: taken once, as it begins, and the same until it is over, whatever
    is waited for or saved meanwhile. The steps that settle what the day is (the rules, Away) go by it, before there is a `Today`."""

    s: Settings
    now: datetime

    @property
    def day(self) -> date:
        return self.now.date()


@dataclass(frozen=True)
class ByHand:
    """A look a person asked for, which the next tick sends (`ByRequest.look`)."""

    fade_seconds: float
    music: str  # when the chapter's music runs (`Send.music`)
    music_when: str | None  # and whether it waits for the song to end (`Send.music_when`)
    new: bool  # the chapter was started early by it; False: the one running, sent again


@dataclass(frozen=True)
class Start:
    """What a tick has from its beginning, whatever is waited for or changes meanwhile."""

    moment: Moment
    mono: float  # the monotonic clock at that moment, to judge an outage by
    connected: bool  # whether Home Assistant was there. Whether it is there now is asked anew, wherever it matters
    swap: Swap | None  # the template change a person asked for, which this tick carries out
    by_hand: ByHand | None = None  # the look a person asked for, likewise


@dataclass(frozen=True)
class Pick:
    """What picks a day's default beneath. `DayDefaults.pick_from` alone makes one, so whoever is handed it need not ask again whose
    choice it is."""

    own: Template | DayPlan | None  # the day's template, or the day itself when it has chapters of its own. None: it runs no template


@dataclass(frozen=True)
class Today:
    """What is known of today once Away and the day's template are settled. Made in one place (`Timetable._today`), each time what
    runs is asked, and the same until the tick, or the look applied by hand, that asked is over. What the steps find on the way (the
    rows, the current chapter, the night) is not part of it.

    All of it is worked out as it is made, but for `ydflt`. That is read when something first asks for it (whether yesterday's
    default ran at midnight, what fills a gap in last night, the lamps beneath a look of yesterday's), and kept. So a `Today` is
    never to be `replace`d: the copy would read it again, and the two could differ."""

    moment: Moment  # read as `day`, `s` and `now`, below; itself only to be handed to a step that takes no more
    asleep: bool | None
    pick: Pick
    dflt: Chapter | None  # today's default beneath, read. None: there is none, or one that cannot be read
    ypick: Pick  # what picks yesterday's
    read_default: Callable[[Pick, Settings], Chapter | None]  # `DayDefaults.default_for`

    @property
    def day(self) -> date:
        return self.moment.day

    @property
    def s(self) -> Settings:
        return self.moment.s

    @property
    def now(self) -> datetime:
        return self.moment.now

    @cached_property
    def ydflt(self) -> Chapter | None:
        """Yesterday's default beneath. None as for `dflt`."""
        return self.read_default(self.ypick, self.s)
