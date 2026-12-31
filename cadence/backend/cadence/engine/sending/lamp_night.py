"""When a change of chapter ends the night for the lamps left alone."""

from __future__ import annotations

from datetime import date, datetime

from ...models import ResolvedChapter
from ..day.defaults import is_default
from ..lamp_runner import LampRunner
from ..place import Place
from ..schedule import add_days
from ..timetable.found import Night
from .look_lamps import LookLamps


class LampNight:
    def __init__(self, place: Place, lamps: LampRunner, look_lamps: LookLamps) -> None:
        self.place = place
        self.lamps = lamps
        self.look_lamps = look_lamps
        self.seen: tuple[str, str] | None = None  # (date, chapter id) the tick last found current

    def at_change(self, current: ResolvedChapter | None, src_iso: str, night: Night | None = None, day: date | None = None) -> None:
        """A change the schedule makes to or from the default ends the night for the lamps left alone (by day, too, under
        the default): the default taking over, and a chapter starting while the default is current. It ends whether the
        new chapter's look is sent now or only noted (an empty building), once, as the tick first finds the new chapter
        current. A look applied by hand neither ends nor begins a night, nor does the tick's return from it to the chapter
        the schedule has current: the change is judged against the chapter the tick last found current, never against
        what was last applied. Sends nothing. Never for a day with no default: neither chapter is a default. Nothing on a
        tick before Home Assistant has ever said where the building is (a first start): the clock is UTC then, and the
        chapter it finds is not the building's, so it is neither noted nor judged.

        With a start marked after midnight (a *tail*) in today's list or yesterday's (`night`, what the night's step found;
        None for a day and a day before that mark nothing, which end it as above), a tail's start never ends a night, and a
        day's night begins at its first own chapter and runs until its last tail. Before that first chapter all is as
        above: the first chapter starting under the default ends the night. From it, while a tail of the day of the chapter
        before is still to come (last night's, `night.owns`; today's, before midnight, one tomorrow lets run,
        `night.keeps`), neither the default taking over nor a later chapter of that same day (its own, or the night's
        default after midnight, dated by that day) ends it. With none of that day to come, all is as above again; and a
        chapter of a later day starting under the default ends it. A day with only tails has no first chapter: nothing
        but the default after its last tail ends its night. When a day's first own chapter started is read from the lists
        and the clock (`night.first`, `night.yfirst`), so a restart at any hour reads the same."""
        if current is None or not self.place.known():
            return  # (nothing current is no change: the next chapter is judged against the last one current)
        now_on, before = (src_iso, current.chapter_id), self.seen
        self.seen = now_on  # (in memory only: the first tick after a start ends no night)
        if before is None or before == now_on or not (is_default(current.chapter_id) or is_default(before[1])):
            return
        if night is not None and day is not None:
            if current.tail:
                return  # (a tail's start never ends a night)
            # When the night of the chapter before began (its day's first own chapter's start), and whether a tail of that
            # day is still to come: the night's gaps and later chapters keep it only from the one and while the other.
            began = {day.isoformat(): night.first, add_days(day, -1).isoformat(): night.yfirst}.get(before[0])
            to_come = (night.owns and before[0] == add_days(day, -1).isoformat()) or (night.keeps and before[0] == day.isoformat())
            if began is not None and to_come:
                if is_default(current.chapter_id):
                    return  # (a gap inside the night)
                if current.day == before[0] and current.start is not None and datetime.fromisoformat(current.start) > began:
                    return  # (a later chapter of the same day)
        try:
            self.lamps.end_night()
        except Exception as exc:  # noqa: BLE001 — the lamps must never stop the tick
            self.look_lamps.broke(exc)
