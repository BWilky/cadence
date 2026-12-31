"""A chapter that keeps the next one waiting: whether its hold still does, and what it leaves of the rows behind it."""

from __future__ import annotations

from datetime import date, datetime

from ...models import Chapter, ResolvedChapter
from ..day.rows import DayRows
from ..schedule import hold_end
from ..sensors import Sensors
from ..ties import Place, Tells
from ..today import Moment
from .remembered import Remembered


class ChapterHolds:
    def __init__(self, tell: Tells, place: Place, sensors: Sensors, rows: DayRows, remembered: Remembered) -> None:
        self.tell = tell
        self.place = place
        self.sensors = sensors
        self.rows = rows
        self.remembered = remembered
        self.active: dict | None = None  # the hold that keeps a chapter waiting now, as the status tells it

    def release(
        self, moment: Moment, src: date, r: ResolvedChapter, ch: Chapter, next_start: datetime | None, *, ask: bool = False
    ) -> tuple[bool, datetime | None, datetime | None]:
        """Evaluate a chapter's hold. `src` is the chapter's own day. Returns (active_now, release_time, hard_end).

        `ask`: only answer whether the hold would let the next chapter start now: the same rules, but nothing is remembered in
        `released`, saved, logged or sent (a start by light asks before it starts; the release is recorded when it does)."""
        if not ch.hold or not r.start:
            return False, None, None
        now = moment.now
        start = datetime.fromisoformat(r.start)
        # A chapter that started by light reads its hard end against its sun time (`nominal`), as its end is read: a template
        # means the same on a dark day as on a clear one. Every other row counts from its start, as always.
        base = datetime.fromisoformat(r.nominal) if r.by == "light" else start
        end = hold_end(src, base, ch.hold.latest, self.place.tz(), tail=r.tail)  # (a row marked after midnight: from its start's date)
        key = self.rows.key(src, ch.id)
        rel = self.remembered.released.get(key)
        if rel:
            return False, datetime.fromisoformat(rel), end
        if next_start is None or now < next_start:
            # The following chapter isn't due yet — the hold has nothing to hold back.
            return False, None, end
        cut = datetime.fromisoformat(r.end) if r.end is not None else None
        if self.place.known() and cut is not None and cut <= now and (end is None or cut < end):
            # The chapter's own end ends its hold: what it kept waiting starts at the end (or when it was due, if later).
            # Not before Home Assistant has said where the building is (a first start): the clock reads UTC then, and an
            # end passed by it is not the building's. The hold's own sensor and hard end, below, are as they always were.
            release = max(cut, next_start)
            if ask:
                return False, release, end
            self.remembered.released[key] = release.isoformat()
            self.tell.save()
            self.tell.log("info", "chapter", f"'{ch.name}' hold ended with the chapter")
            if self.active and self.active["chapter_id"] == ch.id:
                self.tell.event("chapter_hold_released", name=ch.name, why="hard_end")
            return False, release, end
        st = self.sensors.state(ch.hold.entity_id, moment.s)
        cond = st is not None and st == ch.hold.while_state
        if cond and (end is None or now < end):
            return True, None, end
        # Released: either the sensor cleared or the hard end passed. Remember when.
        release = now if (end is None or now < end) else end
        release = max(release, next_start)
        if ask:
            return False, release, end
        self.remembered.released[key] = release.isoformat()
        self.tell.save()
        self.tell.log(
            "info",
            "chapter",
            f"'{ch.name}' hold released" + ("" if cond else f" ({ch.hold.entity_id} {st})")
            if (end is None or now < end)
            else f"'{ch.name}' hold reached its hard end",
        )
        if self.active and self.active["chapter_id"] == ch.id:
            # Only a hold that was holding is released: one whose sensor was clear when the next chapter came due
            # never held anything back.
            self.tell.event("chapter_hold_released", name=ch.name, why="sensor_cleared" if (end is None or now < end) else "hard_end")
        return False, release, end

    def apply(
        self,
        moment: Moment,
        src: date,
        chapters: list[ResolvedChapter],
        by_id: dict[str, Chapter],
        carried: tuple[ResolvedChapter, Chapter, date] | None,
        *,
        past_midnight: bool = False,
        bound: datetime | None = None,
    ) -> dict | None:
        """Defer chapters that are held back by an earlier chapter's hold. `src` is the rows' own day. Returns the active hold, if any.

        A chapter whose hold lets go only after `src` has ended stays waiting for good: the next day's chapters take over
        instead. Except for last night's rows when they hold a start marked after midnight (`past_midnight`): the night
        runs on past midnight, so a row kept waiting starts when the hold lets go, up to `bound` (today's first own start;
        None: none known); at or after it, today's chapters take over instead."""
        now = moment.now
        active: dict | None = None
        release: datetime | None = None
        holder_name = ""
        started = [r for r in chapters if r.enabled and r.start]

        def first_due(after: datetime) -> datetime | None:
            for r in chapters:
                if r.enabled and r.start and datetime.fromisoformat(r.start) > after:
                    return datetime.fromisoformat(r.start)
            return None

        # Yesterday's last chapter may still be holding into this morning.
        if carried:
            cr, cch, cday = carried
            if cch.hold and cr.start:
                nxt = min((datetime.fromisoformat(r.start) for r in started), default=None)
                act, rel, end = self.release(moment, cday, cr, cch, nxt)
                if act:
                    active = {
                        "chapter": cch.name,
                        "chapter_id": cch.id,
                        "entity_id": cch.hold.entity_id,
                        "label": self.sensors.label(cch.hold.entity_id, moment.s),
                        "while_state": cch.hold.while_state,
                        "until": end.isoformat() if end else None,
                    }
                    holder_name = cch.name
                release = rel

        for r in chapters:
            if not r.enabled or not r.start:
                continue
            start = datetime.fromisoformat(r.start)
            if active and start <= now:
                r.start = None
                r.pending_condition = True
                r.held_by = holder_name
                continue
            if release and start < release:
                if (bound is not None and release >= bound) if past_midnight else release.date() != src:
                    # Released only after this day ended (or its night): the next day's chapters take over instead.
                    r.start = None
                    r.pending_condition = True
                    r.held_by = holder_name or "hold"
                    continue
                r.start = release.isoformat()
                start = release
            ch = by_id.get(r.chapter_id)
            if ch and ch.hold and start <= now:
                act, rel, end = self.release(moment, src, r, ch, first_due(start))
                if act:
                    active = {
                        "chapter": ch.name,
                        "chapter_id": ch.id,
                        "entity_id": ch.hold.entity_id,
                        "label": self.sensors.label(ch.hold.entity_id, moment.s),
                        "while_state": ch.hold.while_state,
                        "until": end.isoformat() if end else None,
                    }
                    holder_name = ch.name
                    release = None
                else:
                    active = None
                    release = rel
        return active
