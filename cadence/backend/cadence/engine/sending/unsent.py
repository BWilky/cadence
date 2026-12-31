"""What counts as on though nothing is sent: the chapter of an empty building, and a template change that waits."""

from __future__ import annotations

from datetime import datetime

from ...ha.client import HAClient
from ...models import ResolvedChapter
from ..by_hand.hold import Hold
from ..day.defaults import DayDefaults
from ..day.rows import DayRows
from ..day.settled import Settled
from ..overlays.only_occupied import LIGHTS_FOUND_ON, OnlyOccupied
from ..overlays.overlays import Counts, Stands
from ..overlays.switch import Switch
from ..schedule import add_days, has_own_end, lets_run, next_after
from ..ties import Tells
from ..timetable.found import Found
from .lamp_night import LampNight
from .look_on import LookOn
from .look_wanted import Wanted


class Unsent:
    def __init__(
        self,
        ha: HAClient,
        tell: Tells,
        *,
        rows: DayRows,
        defaults: DayDefaults,
        switch: Switch,
        hold: Hold,
        only_occupied: OnlyOccupied,
        lamp_night: LampNight,
        look_on: LookOn,
    ) -> None:
        self.ha = ha
        self.tell = tell
        self.rows = rows
        self.defaults = defaults
        self.switch = switch
        self.hold = hold
        self.only_occupied = only_occupied
        self.lamp_night = lamp_night
        self.look_on = look_on

    def count(self, day: Settled, found: Found, counts: Counts, stands: Stands, wanted: Wanted) -> str | None:
        """What counts as on though nothing is sent: the chapter of an empty building, and a template change that does not apply now.
        Returns why a change that would apply waits for the sensors: "empty", "fading_off", "quiet", or None."""
        run, swap, presence = found.run, day.swap, stands.presence
        # A template change into a day that runs only when occupied lets the sensors decide. It comes up only when the
        # building is in use: not into an empty building (whoever walks in gets it at once), not over a fade-off (it
        # carries on), and not over lights found on with nobody on the sensors (they get the usual quiet time, under a
        # hold, as when run only when occupied starts on a lit building). Why it waits is the swap's outcome.
        waits: str | None = None
        if presence and wanted.swap_applies:
            if presence.state in ("empty", "fading_off"):
                waits = presence.state
            elif self.only_occupied.hold_wanted:
                waits = "quiet"
        if swap and self.only_occupied.record and self.only_occupied.record.awaits_arrival:
            self.only_occupied.record.awaits_arrival = False  # a later switch settles what an earlier one left waiting
            self.tell.save()
        if run is not None:
            # (a night with a start marked after midnight: the row marked so that comes next, if one does)
            self.lamp_night.at_change(run.row, run.day.isoformat(), found.night, day.moment.day)
        if presence and run is not None and (presence.state != "in_use" or self.only_occupied.hold_wanted):
            # Nothing is sent to an empty building, and lights someone set by hand are theirs: the chapter
            # counts as current without being applied, so it is neither applied late nor releases their hold.
            music: dict | None = None
            if waits and swap and swap["changed"]:
                # The new template's chapter, even with the old one's id (Duplicate keeps them): its look is the one
                # counted as current, and its music is left for whoever comes in, unless the switch keeps what plays.
                music = {**self.look_on.music_on(), "key": f"{run.day.isoformat()}|{run.row.chapter_id}" if swap["music"] == "keep" else None}
            self.look_on.note_current(run, wanted.variant, day.moment.now, wanted.ctx["sky"], music=music)
        if self.only_occupied.hold_wanted:  # (after the chapter is noted: a hold on one not noted yet would end at once, as at a new chapter)
            reason, self.only_occupied.hold_wanted = self.only_occupied.hold_wanted, None
            if presence:
                self.hold.begin(reason, by_hand=reason != LIGHTS_FOUND_ON)
        if swap and not wanted.swap_applies:
            self._not_applied_now(day, found, counts, wanted)
        return waits

    def _not_applied_now(self, day: Settled, found: Found, counts: Counts, wanted: Wanted) -> None:
        """A template change that does not apply now: what counts as on from here, and what came of the change."""
        run, swap, now = found.run, day.swap, day.moment.now
        # It never rewrites or forgets the record of a chapter it is not about and whose look is on (`Overlays.look_is_on`, as
        # the tick began): that chapter goes on as it was. A chapter of yesterday's is one, and so is a default beneath that is
        # still the day's default after the change.
        dflt = found.today.dflt
        keeps_record = counts.look_was_on and (not wanted.about_it or (dflt is not None and run.chapter.id == dflt.id))
        if not wanted.can_apply:
            swap["outcome"] = "off" if self.switch.paused is not None else "disconnected" if not self.ha.connected.is_set() else "nothing"
            if swap["changed"] and swap["outcome"] != "nothing" and not keeps_record:
                # Not applied now. Forget what was applied, so the new template's look comes up as soon as
                # Cadence can act again, even when its chapter has the same id as the old one.
                self.look_on.record = None
                self.tell.save()
            return
        # From the next chapter, or the new template has not started yet today: the chapter counts as current without being
        # applied, and stays that way through variant changes until a chapter starts. Nothing is sent, so a fade-out of it that
        # is under way goes on, and the record still says so.
        if not keeps_record:
            self.look_on.record = {
                "date": run.day.isoformat(),
                "chapter_id": run.row.chapter_id,
                "variant_key": wanted.key,
                "at": now.isoformat(),
                "scenes": [],
                "music": self.look_on.music_on(),
                "deferred": True,
                **({"closing": wanted.closing} if wanted.fading else {}),
            }
            self.tell.save()
        if not run.carried:
            swap["outcome"] = "next_chapter"
            if upcoming := self._takes_over_at(day, found):
                start = datetime.fromisoformat(upcoming.start).strftime("%H:%M") if upcoming.start else None
                swap["next"] = {"name": upcoming.name, "start": start}
            return
        swap["outcome"] = "not_started"
        if next_after(found.chapters, now) is None and (
            has_own_end(run.row) or self.defaults.picks_default(self.defaults.pick_of_no_template(), day.moment.s)
        ):
            # Nothing of today's is still to start: what is on from yesterday runs on, to its own end when it has one, and only
            # then what is beneath today, if anything. (A storyline with neither an end nor a default is told what it was.)
            swap.update(outcome="runs_on", runs_on={"name": run.row.name, "ends": has_own_end(run.row)})

    def _takes_over_at(self, day: Settled, found: Found) -> ResolvedChapter | None:
        """Where a new template takes over: its own next chapter today (the answer names it)."""
        now = day.moment.now
        upcoming = next_after(found.chapters, now)
        if upcoming is None or not upcoming.tail:
            return upcoming
        # A row marked after midnight starts tomorrow, and runs only if tomorrow lets it: the new template does not
        # take over at it otherwise, and the answer says "from the next chapter".
        after = self.rows.resolve(add_days(day.moment.day, 1), day.moment.s, live=True)[2]
        later = (r for r in found.chapters if r.tail and r.enabled and datetime.fromisoformat(r.start or r.nominal) > now)
        return next((r for r in later if lets_run(r, after)), None)
