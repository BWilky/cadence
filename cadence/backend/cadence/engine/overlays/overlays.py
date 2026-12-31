"""What stands between the chapter's look and the lights: the switch, the manual hold, run only when occupied and Away, asked in one
order."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any, Protocol

from ...ha.client import HAClient
from ...models import PresenceConfig, PresenceRuntime
from ..applied import is_record_of, look_sent
from ..by_hand.hold import Hold
from ..day.decision import DayDecision
from ..pause import SWITCHED_OFF
from ..schedule import add_days, has_own_end
from ..sending.look_on import LookOn
from ..timetable.found import Found
from ..today import Moment
from .away import AwayMode
from .only_occupied import OnlyOccupied
from .switch import Switch

if TYPE_CHECKING:
    from ..day.settled import Settled


class Overlay(Protocol):
    """What each of the four answers. All but the hold also say why the chapter's look is not to go out (`stops`, in plain words; None:
    it may): whoever sends asks the hold by itself, at its own moments."""

    def stored(self) -> Any:
        """What it keeps over a restart, as the runtime record has it."""

    def shown(self, moment: Moment) -> Any:
        """Its part of the status."""


@dataclass(frozen=True)
class Counts:
    """What the day whose "run only when occupied" counts now says, before the building is stepped by it."""

    occupied: bool  # whether that day is occupied, and how that is known
    occupied_reason: str
    look_was_on: bool  # whether the running chapter's look was on as the tick began
    pcfg: PresenceConfig | None  # the day's settings. None: it does not run only when occupied, or Away decides


@dataclass(frozen=True)
class Stands:
    """How the building stands, once stepped."""

    pickup: str | None  # what has just brought it into use, so that the look comes up right now
    started: bool  # run only when occupied starts on this tick, if it runs
    presence: PresenceRuntime | None  # where it stands, while the day runs only when occupied and Cadence is on


class Overlays:
    def __init__(
        self,
        ha: HAClient,
        *,
        decision: DayDecision,
        switch: Switch,
        hold: Hold,
        only_occupied: OnlyOccupied,
        away_mode: AwayMode,
        look_on: LookOn,
        ticked: Callable[[], bool],
        fading_out: Callable[[], bool],
    ) -> None:
        self.ha = ha
        self.decision = decision
        self.switch = switch
        self.hold = hold
        self.only_occupied = only_occupied
        self.away_mode = away_mode
        self.look_on = look_on
        self.ticked = ticked  # a tick has got through since the start
        self.fading_out = fading_out  # the running chapter is fading out to the default beneath

    def why_not(self) -> str | None:
        """Why Cadence is not running the look (in plain words), or None when it is: it is switched on, a tick has got through since
        the start, the building is in use, the lights are not on their way back to the away look, nor to the default beneath,
        and a look is on."""
        if (why := self.switch.stops()) is not None:
            return why
        if not self.ticked():  # what runs is not worked out yet, nor what is still coming up from before the start
            return "Cadence has only just started"
        if (why := self.only_occupied.stops() or self.away_mode.stops()) is not None:
            return why
        if self.fading_out():  # a light changed now stays as set until the chapter has ended, and then goes with the rest
            return "the chapter is fading out"
        if self.look_on.record is None:
            return "no look is on"
        return None

    def look_is_on(self, src: date, chapter_id: str) -> bool:
        """Whether the look of `src`'s chapter `chapter_id` is on: `applied` is that chapter's record, the look was really sent, and
        "run only when occupied" has not emptied the building since, nor is fading it off. Every look that goes out writes a new
        record; a building that empties leaves the old one, so the record alone does not say that the lights are on. The mode's
        state goes when the mode ends: a tick that asks about the building it found asks before it steps or ends the mode."""
        on, presence = self.look_on.record, self.only_occupied.record
        return is_record_of(on, src, chapter_id) and look_sent(on) and (presence is None or presence.state == "in_use")

    def shown(self, moment: Moment) -> dict[str, Any]:
        """Their part of the status, by its names there."""
        four: dict[str, Overlay] = {"paused": self.switch, "hold": self.hold, "presence": self.only_occupied, "away": self.away_mode}
        return {name: one.shown(moment) for name, one in four.items()}

    def counting(self, day: Settled, found: Found) -> Counts:
        """Whose "run only when occupied" counts now, and whether that day is occupied: asked before the building is stepped, or the
        mode ended by the very template change that asks. It may say that the mode cannot run."""
        run, s = found.run, day.moment.s
        whose, tmpl, plan = day.moment.day, day.tmpl, day.plan
        # Today's, but for a chapter carried from yesterday that has an end of its own, which keeps its own day's until it ends. One
        # with none takes the new day's at 00:00 because that is what 0.29.0 did, and a building with no such end is promised no
        # change; stage 4 rebuilds this.
        if run is not None and run.carried and has_own_end(run.row):
            whose, tmpl, plan = add_days(whose, -1), found.ytmpl, found.yplan
        occupied, reason = (False, "none") if day.on_away else self.decision.occupancy(whose, s, plan)
        look_was_on = run is not None and self.look_is_on(run.day, run.chapter.id)
        # Set aside during an away period: Away decides what an empty building looks like, and when.
        pcfg = None if self.away_mode.record else self.only_occupied.config(tmpl, plan, s)
        self.only_occupied.goes_by(pcfg, s, off=self.switch.paused is not None)
        return Counts(occupied, reason, look_was_on, pcfg)

    async def step(self, day: Settled, found: Found, counts: Counts) -> Stands:
        """Step the building's state, before anything is chosen or applied."""
        pcfg, swap, on = counts.pcfg, day.swap, self.switch.paused is None
        pickup: str | None = None
        started = self.only_occupied.record is None
        if pcfg and on:
            if self.ha.connected.is_set():
                pickup = await self.only_occupied.step(pcfg, day.moment.s, day.moment.now)
        elif self.only_occupied.record:
            why = SWITCHED_OFF if pcfg else "away mode is on" if self.away_mode.record else "the day no longer runs only when occupied"
            # "Nothing changes until the next chapter" must not leave the lights stopped part-way down, nor the lamps.
            await self.only_occupied.end(why, lights_back=bool(on and swap and (found.carried or swap["when"] == "next_chapter")))
        return Stands(pickup, started, self.only_occupied.record if pcfg and self.switch.paused is None else None)
