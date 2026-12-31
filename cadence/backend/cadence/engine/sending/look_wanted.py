"""Which look the running chapter is to have at this moment, for the light and for whoever is there."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from ...ha.client import HAClient
from ...models import Chapter, ResolvedChapter, Settings, Variant
from ..applied import is_record_of, look_sent
from ..by_hand.hold import Hold
from ..day.choices import Choices
from ..day.settled import Settled
from ..daylight import Daylight
from ..overlays.away import AwayMode
from ..overlays.overlays import Counts, Stands
from ..overlays.switch import Switch
from ..sensors import Sensors
from ..timetable.chapter_holds import ChapterHolds
from ..timetable.ends import Ends
from ..timetable.found import Found, Running
from ..timetable.timetable import Timetable
from ..today import Moment
from .look_on import LookOn


@dataclass(frozen=True)
class Wanted:
    """The look the running chapter is to have at this moment, and what it was chosen by."""

    variant: Variant | None
    ctx: dict  # what the look was chosen by: the light, motion, asleep, occupied
    held: str | None  # why the look keeps the light level it was chosen with, when that shows
    seen: bool | None  # whether someone is seen on the chapter's own sensor. None: it cannot tell, or a mode has its own idea of motion
    motion: bool | None  # what the look took for motion, and from which sensor
    motion_entity: str | None
    can_apply: bool  # a chapter runs, Cadence is on and Home Assistant is there
    in_use: bool  # not an empty building, nor one fading off
    about_it: bool  # the template change of this tick is about the chapter running
    swap_applies: bool  # ... and it applies now
    fading: bool  # the chapter is fading out to the default beneath, by the mark (`closing`) its record had then
    closing: dict | None
    quiet_act: str | None  # what the chapter's quiet end asks: "close" or "reopen", and who was seen
    seen_by: str | None

    @property
    def key(self) -> str | None:
        return self.variant.key if self.variant else None


class LookWanted:
    def __init__(
        self,
        ha: HAClient,
        *,
        sensors: Sensors,
        daylight: Daylight,
        choices: Choices,
        timetable: Timetable,
        chapter_holds: ChapterHolds,
        ends: Ends,
        switch: Switch,
        hold: Hold,
        away_mode: AwayMode,
        look_on: LookOn,
    ) -> None:
        self.ha = ha
        self.sensors = sensors
        self.daylight = daylight
        self.choices = choices
        self.timetable = timetable
        self.chapter_holds = chapter_holds
        self.ends = ends
        self.switch = switch
        self.hold = hold
        self.away_mode = away_mode
        self.look_on = look_on

    def find(self, day: Settled, found: Found, counts: Counts, stands: Stands) -> Wanted:
        """The look for the light and for whoever is there. Only a question: nothing is said, saved or sent."""
        run, swap, s = found.run, day.swap, day.moment.s
        # Whether this tick's template change is about the chapter running. A change of today's template is not about one still
        # running from yesterday; a change Away makes is, whatever the hour: the building is moving to another template altogether.
        about_it = bool(swap and (not found.carried or swap.get("away")))
        can_apply = run is not None and self.switch.paused is None and self.ha.connected.is_set()
        swap_applies = about_it and can_apply and swap["when"] == "now"
        seen, motion, motion_entity = self._who_is_there(found, counts, stands, s)
        in_use = stands.presence is None or stands.presence.state == "in_use"
        fading = self.timetable.fading_out()
        closing = self.look_on.record["closing"] if fading else None
        # What this tick sends for the running chapter's end "when the building is quiet" (`ends.arm`): the fade-out to the default
        # beneath ("close"), or the look back ("reopen", with who was seen). Nothing beside another look that goes out: a
        # template change, someone who just walked in.
        quiet_act: str | None = None
        seen_by: str | None = None
        if can_apply and in_use and swap is None and not stands.pickup:
            quiet_act, seen_by = self._quiet_end_asks(run, fading)
        # The sky is held back: during a deliberate fade, or near the chapter's end, the running chapter's look keeps
        # the light level it was chosen with. Only the level: motion, asleep and occupied still change the look at once.
        # A look that is not on yet is not held: a new chapter, a template change, someone walking into an empty
        # building get the look for the sky as it is now, and so do a fade-out and a look that comes back from one.
        held: str | None = None
        if run is not None and not swap_applies and not stands.pickup and quiet_act is None:
            held = self._sky_held(found, day.moment)
        ctx = {**self.daylight.context(self.daylight.sky.state), "motion": motion, "asleep": found.today.asleep, "occupied": counts.occupied}
        live_ctx = ctx
        if held:
            ctx = {**ctx, **self.daylight.context(self.look_on.record["sky"])}
        variant = self.choices.look(run.chapter, run.row.forced_variant, ctx, run.day, s) if run is not None else None  # judged for its own day
        if held:
            # Now says "holding" only when it changes something people would see: the live level would choose another
            # look, and the building's lights are on (run only when occupied keeps them off while it is empty).
            live = self.choices.look(run.chapter, run.row.forced_variant, live_ctx, run.day, s)
            if (live.key if live else None) == (variant.key if variant else None) or not in_use:
                held = None
        return Wanted(
            variant=variant,
            ctx=ctx,
            held=held,
            seen=seen,
            motion=motion,
            motion_entity=motion_entity,
            can_apply=can_apply,
            in_use=in_use,
            about_it=about_it,
            swap_applies=swap_applies,
            fading=fading,
            closing=closing,
            quiet_act=quiet_act,
            seen_by=seen_by,
        )

    def _who_is_there(self, found: Found, counts: Counts, stands: Stands, s: Settings) -> tuple[bool | None, bool | None, str | None]:
        """What the looks take for motion: the building in use, or a visit, in the two modes; else whether someone is seen on the
        chapter's own sensor, which nobody asks in the modes (`seen`, the first, is None then, as when the sensor cannot tell). The
        last: the sensor asked."""
        if stands.presence:
            return None, stands.presence.state == "in_use", self.sensors.label(counts.pcfg.sensor, s)
        if self.away_mode.record:
            return None, self.away_mode.record.state == "visit", self.sensors.label(s.away.sensor, s)
        seen, motion_entity = self.sensors.motion(s, found.run.chapter if found.run is not None else None)
        return seen, seen, motion_entity

    def _quiet_end_asks(self, run: Running, fading: bool) -> tuple[str | None, str | None]:
        """What the running chapter's quiet end asks of this tick, and who was seen. Nothing for a chapter that waits for the next one,
        whose look was never sent, unless it is fading out."""
        record = self.look_on.record
        if is_record_of(record, run.day, run.chapter.id) and record.get("deferred") and not fading:
            return None, None
        quiet_act, seen_by = self.ends.quiet_act or (None, None)
        if fading and quiet_act is None and not self.hold.active and (run.chapter.end is None or run.chapter.end.kind != "quiet"):
            quiet_act = "reopen"  # a fade-out belongs to a quiet end: this chapter's was taken away or changed meanwhile
        return quiet_act, seen_by

    def _sky_held(self, found: Found, moment: Moment) -> str | None:
        """Why the look that is on keeps the light level it was chosen with (`_sky_quiet`), else None."""
        run, record, beneath = found.run, self.look_on.record or {}, found.beneath
        if not (
            run.chapter.reevaluate
            and isinstance(record.get("sky"), str)  # (a look applied before light levels were remembered: not held)
            and self.daylight.sky.cfg.index(record["sky"]) is not None  # (a level since taken out of Settings: not held)
            and is_record_of(record, run.day, run.chapter.id)
            and look_sent(record)
        ):
            return None
        # When the running chapter stops being current, if that is known and may come before the next start: its fixed end,
        # or another default taking over at midnight. None for a chapter with no end (the next start alone counts).
        ends_at = run.row.end
        if beneath is not None and beneath.running is not None and beneath.next is not None:
            ends_at = beneath.next["at"]
        return self._sky_quiet(moment.now, run.chapter, found.nxt, moment.s, ends_at)

    def _sky_quiet(self, now: datetime, chapter: Chapter, nxt: ResolvedChapter | None, s: Settings, ends_at: str | None = None) -> str | None:
        """Why a change of light level must not move the lights right now, else None.
        "transition": a fade Cadence started on purpose is under way (a chapter's, a variant's, a template change's, the
        fade back to the away lights). Once it has landed the look follows the level as it then is, with no extra wait.
        "chapter_end": the next chapter can start within `quiet_end_minutes` (the chapter's own, if it has a pace of its
        own, else the building's), or within this chapter's fade if that is longer; or the running chapter stops being
        current within that time at a moment already known, `ends_at` (its fixed end, or another default taking over at
        midnight), whichever comes first. A waiting end is not known until it comes, and does not count.
        It comes up on the look for the level as it then is, so nothing is lost; a step now would only be a
        second change minutes before the first. A next chapter that is armed and waiting for its condition counts from
        its hard start (`latest`): it could start any moment, but a chapter waiting for motion all day must not keep the
        sky quiet all day. With no hard start, or while a chapter hold keeps this chapter on past the next one's start,
        the end is unknown and the rule does not apply."""
        if self.look_on.transition and now < datetime.fromisoformat(self.look_on.transition["until"]):
            return "transition"
        if self.away_mode.record and self.away_mode.record.state == "returning":
            return "transition"
        if ends_at is not None:  # (only for a chapter with a fixed end, or the default with another after it at midnight)
            quiet = chapter.pace.quiet_end_minutes if chapter.pace else s.sky.quiet_end_minutes
            if datetime.fromisoformat(ends_at) - now < timedelta(minutes=max(quiet, chapter.fade_minutes)):
                return "chapter_end"
        if nxt is not None and self.chapter_holds.active is None:
            armed = nxt.start is None and now >= datetime.fromisoformat(nxt.nominal)
            ends = nxt.latest if armed else nxt.start or nxt.nominal
            quiet = chapter.pace.quiet_end_minutes if chapter.pace else s.sky.quiet_end_minutes
            if ends and datetime.fromisoformat(ends) - now < timedelta(minutes=max(quiet, chapter.fade_minutes)):
                return "chapter_end"
        return None
