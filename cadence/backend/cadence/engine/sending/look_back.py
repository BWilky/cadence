"""Whether the look that is on goes out again, and why: a hold over, a Resume, Cadence on again, an outage."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from ...ha.client import HAClient
from ...models import Variant
from ..applied import is_record_of
from ..by_hand.hold import Hold
from ..day.settled import Settled
from ..lamp_runner import LampRunner
from ..place import Place
from ..timetable.found import Found, Running
from ..today import Start
from .after_outage import AfterOutage
from .look_on import LookOn
from .look_wanted import Wanted


@dataclass(frozen=True)
class Again:
    """Whether the look that is on is to go out again."""

    chapter_changed: bool  # it is another chapter's: the one running has its own look to come
    look: Variant | None  # the look to go back to
    why: str | None  # what Activity says before it. None: it does not go out again
    resumed: bool  # for a person's Resume: at once
    after_outage: bool
    at_once: bool  # a chapter that comes on goes at once


class LookBack:
    def __init__(self, ha: HAClient, place: Place, *, lamps: LampRunner, hold: Hold, outage: AfterOutage, look_on: LookOn) -> None:
        self.ha = ha
        self.place = place
        self.lamps = lamps
        self.hold = hold
        self.outage = outage
        self.look_on = look_on
        # The next tick connected to Home Assistant puts the running chapter's look back at once: a person's Resume released a hold
        # (`resume`), or Cadence came back on by itself ("look": a chapter that has started since comes on as at any chapter
        # change), or a person switched it on ("chapter": that one at once too, since it can have started hours ago). In memory
        # only: a restart before that tick loses it, and the lights stay as they are.
        self.resumed: Literal["look", "chapter"] | None = None

    def resume(self, reason: str) -> None:
        """A person's Resume (the `resume` command from Home Assistant and the cards, or the Now page): the hold ends as with
        `hold.release`, and the running chapter's look is put back at once on the next tick connected to Home Assistant,
        by the path a timed hold takes when its minutes are up, with its limits (that path keeps the chapter's fade). A
        release with no hold in force changes nothing, as before. It never waits for Home Assistant: the tick does the
        sending, as for a template change."""
        held = self.hold.active
        self.hold.release(reason, "resume")
        if held:
            self.put_back("look")

    def put_back(self, how: Literal["look", "chapter"] | None) -> None:
        """The next tick connected to Home Assistant puts the look back (see `resumed`). None: a look just picked by hand stands."""
        self.resumed = how

    def judge(self, start: Start, day: Settled, found: Found, wanted: Wanted, *, here: bool, judging: bool) -> Again:
        """Whether the chapter changed, and whether its look is to go out again. A hold that is over is released here."""
        run, now = found.run, start.moment.now
        # Chapter boundary => release a hold
        chapter_changed = run is not None and not is_record_of(self.look_on.record, run.day, run.row.chapter_id)
        # (Not on a first start, before Home Assistant has ever said where the building is: the clock is UTC then,
        # and the chapter it names is not the building's.)
        hold_over = chapter_changed and self.place.known()
        # A timed hold (a chapter that holds for a set time) also ends when its minutes are up. The lights then fade back
        # to the chapter's look, by the same path and on the same conditions as any look. While Home Assistant is
        # not connected (the first tick after a start runs before it is) the hold waits, so the fade back is not lost.
        timed_out = bool(
            self.hold.timed and self.hold.until and now >= datetime.fromisoformat(self.hold.until) and self.ha.connected.is_set()
        )
        why: str | None = None
        resumed = at_once = False
        if self.hold.active and hold_over:
            self.hold.release("released at chapter change", "chapter")
        elif self.hold.active and timed_out:
            since, until = self.hold.since, self.hold.until
            self.hold.release("timeout elapsed", "timeout")
            lasted = (datetime.fromisoformat(until) - datetime.fromisoformat(since)).total_seconds() / 60 if since and until else 0
            why = f"Hold over after {round(lasted, 1):g} minutes: fading back to "
        if self.resumed and self.ha.connected.is_set():
            # A person's Resume since the last tick (`resume`), or Cadence is on again (`Switch.on`): the look goes back by the
            # fade back's path, on the same conditions (a hold begun again since is one of them), but at once, as a look
            # applied by hand is. When the chapter changed meanwhile its own look comes up, as at any chapter change, and at once
            # only for a person who switched Cadence on. Taken once; while Home Assistant is not connected it waits, as a timed
            # hold's end does.
            at_once, self.resumed = self.resumed == "chapter", None
            if not chapter_changed:
                why, resumed = "Resumed: back to ", True
        # After an outage the look goes out again by the fade back's path, on the same conditions, once its keypads are
        # there. What sends a look of its own on this tick, or is to, ends that: a hold's end, a Resume, a template change, or a
        # chapter that changed meanwhile, whose own look comes up as at any chapter change. So does a fade-out: the default's
        # look goes out when it is over, as after a restart.
        look = self._to_go_back_to(run, wanted.variant) if run is not None else None
        ended = chapter_changed or day.swap is not None or why is not None or wanted.fading
        after_outage = self.outage.look_again(start.moment.s, now, look, mono=start.mono, here=here, ended=ended, judging=judging)
        return Again(chapter_changed, look, after_outage or why, resumed=resumed, after_outage=after_outage is not None, at_once=at_once)

    def _to_go_back_to(self, run: Running, variant: Variant | None) -> Variant | None:
        """The look a fade back sends: the one the tick picks now (`variant`), but on a chapter that does not change look while
        it runs the look it had."""
        if not run.chapter.reevaluate and is_record_of(self.look_on.record, run.day, run.chapter.id):
            return next((v for v in run.chapter.variants if v.key == self.look_on.record.get("variant_key")), variant)
        return variant

    def fade_left(self, now: datetime) -> float | None:
        """Seconds left of the fade of the look that is on, had nothing come between; None when it would be over. Known across
        a lost connection and a restart, which both clear `transition`: from the `applied` record (`fade_ends`, kept while the
        look is sent again after an outage), or, for a look from before the setting was on, from its lamps' saved fade."""
        raw = (self.look_on.record or {}).get("fade_ends")
        try:
            left = (datetime.fromisoformat(raw) - now).total_seconds() if raw else None
        except (TypeError, ValueError):
            left = None
        if left is None and self.lamps.fade is not None:
            left = self.lamps.fade.ends - self.lamps.clock()
        return left if left is not None and left > 0 else None
