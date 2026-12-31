"""A chapter that waits for a sensor to start, or that comes early by the light."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime

from ...ha.client import HAClient
from ...models import Chapter, ResolvedChapter, Settings
from ..day.rows import DayRows
from ..place import Place
from ..schedule import apply_overrides, latest_before, light_says, of_the_night
from ..sensors import Sensors
from ..sky import SkyReading
from ..ties import Asks, Tells
from ..today import Moment, Today
from .chapter_holds import ChapterHolds
from .ends import Ends
from .found import Night, tail_to_come
from .remembered import Remembered


class Starts:
    def __init__(
        self,
        ha: HAClient,
        ask: Asks,
        tell: Tells,
        place: Place,
        *,
        sensors: Sensors,
        rows: DayRows,
        remembered: Remembered,
        chapter_holds: ChapterHolds,
        ends: Ends,
        last_tick: Callable[[], str | None],
    ) -> None:
        self.ha = ha
        self.ask = ask
        self.tell = tell
        self.place = place
        self.sensors = sensors
        self.rows = rows
        self.remembered = remembered
        self.chapter_holds = chapter_holds
        self.ends = ends
        self.last_tick = last_tick  # when the last tick was (ISO), None before the first
        self.started_by: dict[str, str] = {}  # chapter id -> what started it this tick, for its `chapter` event

    def arm_waiting(self, moment: Moment, src: date, chapters: list[ResolvedChapter], asleep: bool | None) -> bool:
        """Start motion/asleep chapters whose condition has come true. Returns True if any fired. `src` is the rows' own day, whose
        key a start is remembered under: today, or yesterday for last night's starts marked after midnight."""
        s, now = moment.s, moment.now
        fired = False
        by_id = {c.id: c for c in self.rows.chapters_for(src, s, live=True)}
        for r in chapters:
            if not r.pending_condition or not r.enabled:
                continue
            ch = by_id.get(r.chapter_id)
            if not ch:
                continue
            nominal = datetime.fromisoformat(r.nominal)
            if now < nominal:
                continue
            latest = datetime.fromisoformat(r.latest) if r.latest else None
            cond = False
            if ch.start.kind == "asleep":
                cond = bool(asleep)
            elif ch.start.kind == "motion":
                m, _ = self.sensors.motion(s, ch)
                cond = bool(m)
            elif ch.start.kind == "sensor":
                st = self.sensors.state(ch.start.entity_id, s)
                cond = st is not None and st == ch.start.to_state
            start_at: datetime | None = None
            if cond:
                start_at = now
            elif latest and now >= latest:
                start_at = latest
            if start_at:
                key = self.rows.key(src, r.chapter_id)
                self.remembered.triggered[key] = start_at.isoformat()
                r.start = start_at.isoformat()
                r.pending_condition = False
                fired = True
                what = ch.start.kind if ch.start.kind != "sensor" else f"{self.sensors.label(ch.start.entity_id, s)} → {ch.start.to_state}"
                self.tell.log("info", "chapter", f"'{r.name}' triggered by {what}" + ("" if cond else " (hard start reached)"))
                self.started_by[r.chapter_id] = self._cause(ch, s) if cond else "hard start"
        if fired:
            self.remembered.prune(moment.day)
            self.tell.save()
        return fired

    def _arm_light(
        self,
        t: Today,
        src: date,
        rows: list[ResolvedChapter],
        reading: SkyReading | None,
        *,
        carried: ResolvedChapter | None = None,
        night: list[ResolvedChapter] | None = None,
        bound: datetime | None = None,
    ) -> bool:
        """Start sooner, by light, a chapter whose start by the sun carries a light level: a row with `light_from` (its window
        opens then and closes at its sun time, the row's `start` until it fires). Returns at once unless some row is one, so a
        template with none runs nothing below its first test.

        Called once the tick has applied the chapter holds, on the rows as the holds left them, and before the current chapter
        is chosen, so a start it makes is the current chapter at once. `src` is the rows' own day. For today's: `carried` is the
        row carried from last night (it is current while none of today's has started), `night` last night's rows and `bound` the
        night's bound as it stands without the early start (both only from the night's step). For last night's rows marked after
        midnight (`src` yesterday, from the night's step): only their tails may start, and the row running is `of_the_night`'s.

        It fires on a tick where Home Assistant is connected, the building's place is known (the clock is not UTC), the light
        reading is trusted (`steady`: live on every reading for a whole smoothing time since the tracker started, loaded, was
        held or last read nothing live; `fresh`: the sensor reported within the smoothing time, or the stale time when smoothing is off,
        and never longer ago than the stale time, however low the sun),
        `now` is inside the window, the row is switched on, and the smoothed light is past the level the way the start looks
        (`light_says`, read from the start as the day's overrides leave it). And only as the NEXT chapter, on a tick where
        nothing else moves: no other switched-on row is still to come before its sun time (a start at or after `now`; a row
        waiting for its condition from before then, or kept waiting by a hold; for today's list, last night's tails that the
        night will still run before the bound); the chapter running did not start on this tick (since the last tick's time: a
        row a hold let go, a start that came between ticks; any, on a first tick); its own waiting end would not come at once
        (asked of `ends.arm` itself, `ask`: read only; a fixed end is read against the sun time, so it is never due inside the
        window); and, asked last, when nothing else stands in
        the way, the chapter running has no hold that would keep it waiting. That is asked of `chapter_holds.release` itself (`ask`:
        read only), with this start as the next one due: while it holds nothing is recorded; when it would let go, the release
        is recorded through `chapter_holds.release` as at any start of the next chapter, and the chapter starts by light on that tick
        (the hold held only this chapter: no other row is to come before it). (A hold the holds found active is
        the running row's, as every row after it waits: today's, the carried row's, or the night's
        running row's.) Two starts by light in a row never start on the same tick, and none jumps over a chapter before it.
        It is remembered as a waiting start is (`triggered`, under `src`'s key, which `rows.resolve` replays), said in Activity and
        given `by: "light"` in the journal."""
        if not any(r.light_from for r in rows):
            return False
        if reading is None or not (reading.steady and reading.fresh) or not self.place.known() or not self.ha.connected.is_set():
            return False
        now, last_night = t.now, src != t.day

        if not last_night:
            candidates = [r for r in rows if not r.tail]
            others = list(rows)
            if night is not None:  # last night's tails the night will still run (a row its hold keeps waiting: the running row holds)
                others += [x for x in night if x.tail and (bound is None or (now < bound and datetime.fromisoformat(x.start or x.nominal) < bound))]
            running = latest_before(rows, now) or carried
        else:
            candidates = [r for r in rows if r.tail]
            others = [x for x in rows if x.tail]  # (last night's own rows still waiting: not armed after midnight, or held by the running row)
            running = of_the_night(rows, now, bound)

        for r in candidates:
            if not self._comes_by_light(t, src, r, rows, others, running, reading, bound):
                continue
            if running is not None and running.start:
                rday = date.fromisoformat(running.day) if running.day else src
                ch = next((c for c in self.rows.chapters_for(rday, t.s, live=True) if c.id == running.chapter_id), None)
                if ch is not None and ch.hold and self.rows.key(rday, ch.id) not in self.remembered.released:
                    if self.chapter_holds.release(t.moment, rday, running, ch, now, ask=True)[0]:
                        return False  # (asked only now, when nothing else stands in the way: it holds, nothing is recorded)
                    self.chapter_holds.release(t.moment, rday, running, ch, now)  # it lets go: recorded as at any start of the next chapter
            self.remembered.triggered[self.rows.key(src, r.chapter_id)] = now.isoformat()
            sun_at = datetime.fromisoformat(r.start)
            r.start = now.isoformat()
            r.by = "light"
            said = f"{round(reading.smoothed or 0)} lx (the sun time was {sun_at.astimezone(self.place.tz()).strftime('%H:%M')})"
            self.tell.log("info", "chapter", f"'{r.name}' started by light: {said}")
            self.started_by[r.chapter_id] = "light"
            self.remembered.prune(t.day)
            self.tell.save()
            return True  # (one a tick: any other is after it)
        return False

    def _comes_by_light(
        self,
        t: Today,
        src: date,
        r: ResolvedChapter,
        rows: list[ResolvedChapter],
        others: list[ResolvedChapter],
        running: ResolvedChapter | None,
        reading: SkyReading,
        bound: datetime | None,
    ) -> bool:
        """Whether row `r` is to start by light now, but for the hold of the chapter running: `_arm_light`'s questions, in its order.
        `others` are the rows that may still come before it. Asked: nothing is recorded."""
        now, last_night = t.now, src != t.day
        if not (r.light_from and r.start and r.enabled):
            return False
        sun_at = datetime.fromisoformat(r.start)
        if not datetime.fromisoformat(r.light_from) <= now < sun_at:
            return False  # (not open yet, or past: the sun time is the start, or it has started)
        if any(self._to_come(x, now, sun_at) for x in others if x is not r):
            return False  # not the next chapter: one placed before it has still to start
        if self._came_now(running, now):
            return False  # the chapter running started on this tick: it is entered first
        plan = None if self.ask.away_look() is not None else self.ask.plan(src)
        pairs = apply_overrides(self.rows.chapters_for(src, t.s, live=True), plan.chapter_overrides if plan else [])
        start = next((ch.start for ch, _ in pairs if ch.id == r.chapter_id), None)
        if start is None or not light_says(start, reading.smoothed):
            return False
        own = next((ch for ch in self.rows.chapters_for(src, t.s, live=True) if ch.id == r.chapter_id), None)
        # Asked as the ends step would judge it once the row has started: of last night's, the night is still its own day's while
        # another row of it is to come. (The ask may be what says, once per start, that the night's own default cannot be
        # read, `defaults.default_for`: the ends step, which reads the same one on this tick, then does not say it again.)
        then = Night(owns=last_night and tail_to_come([x for x in rows if x is not r], now, bound))
        # (its own waiting end would come at once: it would start and end on this tick)
        return not (own is not None and r.end_pending and self.ends.arm(t, src, r, own, then, ask=True))

    @staticmethod
    def _to_come(x: ResolvedChapter, now: datetime, before: datetime) -> bool:
        """Whether row `x` is still to come before `before`: it starts now or later (one that starts on this very tick has not
        run yet), or it waits, for its condition or for a hold, from before then."""
        if not x.enabled:
            return False
        if x.start is None:
            return x.pending_condition and datetime.fromisoformat(x.nominal) < before
        return now <= datetime.fromisoformat(x.start) < before

    def _came_now(self, x: ResolvedChapter | None, now: datetime) -> bool:
        """Whether row `x` started on this tick: after the last tick's time (any start, on a first tick) and by now. (Asked
        of the running row: any other started since is before it, and one starting at `now` is still to come.)"""
        if x is None or not x.enabled or x.start is None:
            return False
        start, last = datetime.fromisoformat(x.start), self.last_tick()
        return start <= now and (last is None or start > datetime.fromisoformat(last))

    def _cause(self, ch: Chapter, s: Settings) -> str:
        """What started a conditional chapter, for the day journal: the start sensor by name, or motion / asleep."""
        if ch.start.kind != "sensor":
            return ch.start.kind
        eid = ch.start.entity_id
        if eid and not eid.startswith("group:"):
            return str(self.ha.attr(eid, "friendly_name") or eid)
        return self.sensors.label(eid, s) or "sensor"
