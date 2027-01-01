"""What goes out on this tick, if anything."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, timedelta

from ...ha.client import HAClient
from ...models import Chapter
from ..by_hand.hold import Hold
from ..by_hand.keypad_changes import KeypadChanges
from ..day.choices import Choices
from ..day.settled import Settled
from ..day.template_change import Swap
from ..overlays.away import AwayMode
from ..overlays.overlays import Stands
from ..reporting.day_journal import minutes
from ..ties import Tells
from ..timetable.ends import Ends
from ..timetable.found import Found
from ..timetable.quiet import quiet_for
from ..today import ByHand, Start
from .after_outage import AfterOutage
from .chapter_music import ChapterMusic
from .look_back import Again, LookBack
from .look_on import LookOn
from .look_wanted import Wanted
from .sender import Send


@dataclass(frozen=True)
class Chosen:
    """What goes out on a tick, and what held as it was chosen."""

    send: Send | None  # None: nothing does
    here: bool  # Home Assistant has been there since the tick began
    judging: bool  # a change by hand is being judged: to put back, or hold


class NextLook:
    def __init__(
        self,
        ha: HAClient,
        tell: Tells,
        *,
        choices: Choices,
        chapter_music: ChapterMusic,
        ends: Ends,
        hold: Hold,
        keypad_changes: KeypadChanges,
        away_mode: AwayMode,
        outage: AfterOutage,
        look_on: LookOn,
        look_back: LookBack,
    ) -> None:
        self.ha = ha
        self.tell = tell
        self.choices = choices
        self.chapter_music = chapter_music
        self.ends = ends
        self.hold = hold
        self.keypad_changes = keypad_changes
        self.away_mode = away_mode
        self.outage = outage
        self.look_on = look_on
        self.look_back = look_back
        # Whether the last tick to get through what it sends saw someone on the running chapter's motion sensor, for the look that
        # comes on at once for someone just seen. None: it could not tell, or there has been none since the start. Not saved.
        self.last_sighting: bool | None = None

    def choose(self, start: Start, day: Settled, found: Found, stands: Stands, wanted: Wanted, waits: str | None) -> Chosen:
        """What goes out on this tick, if anything. A hold that it ends is released here, just before it is sent."""
        judging = self.keypad_changes.judging_to_put_back
        here = start.connected and self.ha.connected.is_set()
        again = self.look_back.judge(start, day, found, wanted, here=here, judging=judging)
        send = self._goes_out(day, found, stands, wanted, waits, again, judging, start.by_hand)
        return Chosen(send, here=here, judging=judging)

    def _goes_out(
        self,
        day: Settled,
        found: Found,
        stands: Stands,
        wanted: Wanted,
        waits: str | None,
        again: Again,
        judging: bool,
        by_hand: ByHand | None,
    ) -> Send | None:
        """The first of the seven that fits."""
        fades_to, of = self.ends.default_beneath(found.today, found.night) if wanted.quiet_act == "close" else (None, None)
        if wanted.swap_applies and waits:
            self._change_waits(day.swap, stands, waits)
            return None
        if wanted.swap_applies:
            return self._for_a_change(day, found, wanted)
        if wanted.can_apply and by_hand is not None:
            return self._asked_for(found, wanted, by_hand)
        if wanted.can_apply and stands.pickup:
            return self._for_an_arrival(found, stands.pickup, wanted)
        if fades_to is not None:
            return self._fade_out(day, found, wanted, again, fades_to, of)
        if wanted.quiet_act == "reopen" and (wanted.seen_by or not self.hold.active):
            return self._back_from_a_fade_out(found, wanted, again)
        if not wanted.can_apply or not wanted.in_use or self.hold.active or wanted.fading:
            # (While the chapter fades out none of its looks is sent but the one brought back above: not a new look of it, nor
            # the one a hold's end or a Resume puts back, for a keypad pressed in the moment the fade-out was being sent.)
            return None
        if (self.look_on.record or {}).get("deferred") and not again.chapter_changed:
            return None  # a swap "from the next chapter"
        return self._the_look_again(day, found, wanted, again) if again.why else self._a_new_look(day, found, wanted, again, judging)

    def _change_waits(self, swap: Swap, stands: Stands, waits: str) -> None:
        """A template change that waits for the sensors: nothing is sent and a manual hold stays ("empty", "fading_off" or "quiet")."""
        swap["outcome"] = waits
        if stands.presence and waits == "quiet" and swap["changed"] and stands.started:
            # Lights found on as the switch started run only when occupied: the hold just begun is the switch's,
            # and the first person seen gets the new look (`OnlyOccupied.step`).
            stands.presence.awaits_arrival = True
            self.tell.save()
            swap["arrival"] = True
        elif waits == "quiet" and not stands.started:
            swap["by_hand"] = True  # someone switched or touched a light: the hold is theirs, and is left alone

    def _for_a_change(self, day: Settled, found: Found, wanted: Wanted) -> Send:
        """The look for a template change. (Someone who walked in on this tick gets it here too, with the fade that was asked for.)"""
        run, swap = found.run, day.swap
        if self.hold.active:
            if swap.get("away"):
                self.hold.release("released by away mode", "away")
            else:
                self.hold.release("released by template change", "template")
        # music auto (and now: auto, without waiting for the song to end): when the new chapter's music is what already plays, it is left playing
        music = run.chapter.music
        actions = music.actions(self.choices.music(run.chapter, run.day, day.moment.s, live=True)) if music else []
        same_music = self.chapter_music.signature(actions) == self.look_on.music_on().get("sig")
        keep_music = swap["music"] == "keep" or (swap["music"] in ("auto", "now") and same_music)
        swap.update(outcome="applied", chapter=run.row.chapter_id, variant=wanted.key)
        return Send(
            found.today,
            run,
            wanted.variant,
            entering_chapter=True,
            ctx=wanted.ctx,
            fade_seconds_override=swap["fade_seconds"],
            music="keep" if keep_music else "restart" if swap["music"] == "restart" else "run",
            music_when="now" if swap["music"] == "now" else None,
            prefix=swap.get("prefix") or "Template change → ",
            transition=swap.get("transition", True),
        )

    def _asked_for(self, found: Found, wanted: Wanted, by_hand: ByHand) -> Send:
        """The look a person asked for: of the chapter they started early, or of the one running, sent again."""
        return Send(
            found.today,
            found.run,
            wanted.variant,
            entering_chapter=True,
            ctx=wanted.ctx,
            manual=not by_hand.new,
            fade_seconds_override=by_hand.fade_seconds,
            music=by_hand.music,
            music_when=by_hand.music_when,
            prefix="Started early: " if by_hand.new else None,
        )

    def _for_an_arrival(self, found: Found, pickup: str, wanted: Wanted) -> Send:
        """The look for a building that has just come into use."""
        if self.hold.active:
            self.hold.release("released: the building is in use again", "in_use")
        self.tell.event("lights_on", cause=pickup)  # (before the look, as the journal has it)
        return Send(found.today, found.run, wanted.variant, entering_chapter=True, ctx=wanted.ctx, quick=True, prefix=f"In use ({pickup}) → ")

    def _fade_out(self, day: Settled, found: Found, wanted: Wanted, again: Again, fades_to: Chapter, of: date) -> Send:
        """The building has been quiet for the end's minutes: the lights fade to the default beneath, over its own fade. The
        chapter is still the one on until that is over, and the record says so (`closing`)."""
        run, s, now = found.run, day.moment.s, day.moment.now
        if self.hold.active:
            self.hold.release("released: the building is quiet", "quiet")
        quiet = quiet_for(run.chapter.end) / timedelta(minutes=1)
        fade = self.ends.fade_out_to(fades_to, s)
        was_on = wanted.key if again.chapter_changed else self.look_on.record.get("variant_key")  # (the chapter's look, which the record keeps)
        return Send(
            found.today,
            replace(run, chapter=fades_to, day=of),  # (the default's look, under the row of the chapter that fades out)
            self.choices.look(fades_to, None, wanted.ctx, of, s),
            entering_chapter=True,
            ctx=wanted.ctx,
            music="keep",
            prefix=f"'{run.row.name}' has been quiet for {quiet:g} min: fading to ",
            closing={"chapter_id": run.row.chapter_id, "variant_key": was_on, "until": (now + fade).isoformat()},
            then=("fading_off", {"quiet": minutes(quiet), "fade": minutes(fade / timedelta(minutes=1))}),
        )

    def _back_from_a_fade_out(self, found: Found, wanted: Wanted, again: Again) -> Send:
        """The look back from the fade-out to the default beneath. Someone seen ends a manual hold, as someone who walks in does. When
        nobody was, and it is the chapter's end that is gone, the look waits for the hold, also for one that began on this very tick."""
        run, seen_by = found.run, wanted.seen_by
        if self.hold.active:
            self.hold.release("released: the building is in use again", "in_use")
        why = f"Someone is here ({seen_by})" if seen_by else f"'{run.row.name}' no longer ends when the building is quiet"
        return Send(
            found.today,
            run,
            again.look,
            entering_chapter=True,
            ctx=wanted.ctx,
            music="keep",
            quick=True,
            prefix=f"{why}: back to ",
            then=("lights_on", {"cause": seen_by}) if seen_by else None,
        )

    def _the_look_again(self, day: Settled, found: Found, wanted: Wanted, again: Again) -> Send | None:
        """The hold's minutes are up, a person resumed, or Cadence is back after an outage: the chapter's look again, its
        music left as it is; at the chapter's own fade, but at once for a person's Resume (`quick`: only the fade and
        what follows from it, the slow fade's `transition`, change; it is not a look applied by hand), and after an
        outage over what is left of the look's own fade when it would still be under way."""
        record = self.look_on.record or {}
        if record.get("noted"):
            return None  # never on (an empty building, a template change that waited): there is nothing to go back to
        # (a chapter with no look of its own fades the lamps of the default beneath: None is that look)
        same = (again.look.key if again.look else None) == record.get("variant_key")
        left = self.look_back.fade_left(day.moment.now) if again.after_outage and same else None
        returning = self.away_mode.record is not None and self.away_mode.record.state == "returning"
        return Send(
            found.today,
            found.run,
            again.look,
            entering_chapter=True,
            ctx=wanted.ctx,
            music="keep",
            quick=again.resumed,
            prefix=again.why,
            fade_left=left,
            transition=not (left and returning),  # (the fade back to the away lights has its own state)
        )

    def _a_new_look(self, day: Settled, found: Found, wanted: Wanted, again: Again, judging: bool) -> Send | None:
        """The look of a chapter that comes on, or another look of the one running."""
        run = found.run
        if not again.chapter_changed:
            # (While a change on a chapter that puts its lights back is judged, no new look of the chapter is sent,
            # as none would be under the hold a chapter that holds begins at once.)
            if self.look_on.record.get("variant_key") == wanted.key or judging or not run.chapter.reevaluate:
                return None
        if self.outage.resend is not None:
            return None  # (while the look to send again after an outage waits, neither: the look that goes out then is the one wanted then)
        # A change of look inside the running chapter goes at once, as for whoever walks in, when someone is seen now,
        # nobody was at the last tick, and the look would be another with nobody seen. Any other change, and a chapter
        # that comes on, takes the chapter's fade. It compares with the last tick, not with when the look was chosen:
        # people come and go without the look changing. The last tick must have found nobody. One that could not tell
        # (none yet after a start, Home Assistant away, a sensor not answering, a mode that had its own idea of motion)
        # does not say that anyone has just come: someone found by the first tick that can tell gets the look at the
        # chapter's pace, and once a tick has found nobody, whoever comes next gets it at once.
        just_seen = False
        if wanted.seen is True and self.last_sighting is False and not again.chapter_changed:
            unseen = self.choices.look(run.chapter, run.row.forced_variant, {**wanted.ctx, "motion": False}, run.day, day.moment.s)
            just_seen = (unseen.key if unseen else None) != wanted.key
        quick = just_seen or again.at_once
        return Send(found.today, run, wanted.variant, entering_chapter=again.chapter_changed, ctx=wanted.ctx, quick=quick)
