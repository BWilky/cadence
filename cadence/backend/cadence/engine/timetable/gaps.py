"""What runs when no chapter does: the default beneath, since when, and whose night it is."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from datetime import date, datetime

from ...models import Chapter, ResolvedChapter
from ..day.defaults import DayDefaults, is_default
from ..place import Place
from ..schedule import add_days, has_own_end, midnight
from ..ties import Asks
from ..today import Today
from .ends import Ends
from .found import Beneath, Runs


class Gaps:
    def __init__(self, ask: Asks, place: Place, defaults: DayDefaults, ends: Ends, *, chapter_on: Callable[[], tuple[date, str] | None]) -> None:
        self.ask = ask
        self.place = place
        self.defaults = defaults
        self.ends = ends
        self.chapter_on = chapter_on  # what ran when that was last asked: the day and the id of the chapter
        # (default id, date, when) the default last took over, for a run across several midnights. Not saved.
        self.took: tuple[str, date, datetime] | None = None
        # The day whose night's own default was last taken (a gap in a night with a row marked after midnight still to
        # come), and (today, when) that night was found over while it ran (`_night_gone`). In memory only.
        self.night_default: date | None = None
        self.night_went: tuple[date, datetime] | None = None

    def fill(self, t: Today, runs: Runs, src: date, ended: ResolvedChapter | None) -> Beneath | None:
        """The default, once the ends are settled. `runs` is what runs of the rows, `src` the day of its current chapter, and `ended`
        that chapter when its end has come (None: it has not): nothing is current then. `runs.night` is what the night's step
        found, for a night with a start marked after midnight (None for a day and a day before that mark nothing: everything
        below is then as it always was).

        A day's default is what `defaults.picked` says: its template's, else the storyline's, which a day that runs no template has too.
        When nothing is current, and the day runs a template or has a default, the default is current:
        - after a chapter of today ends, or yesterday's carried over ends after midnight: today's default, from the end;
        - before today's first chapter, with nothing carried: whatever default ran at midnight runs on (one run: its id has
          no date) when today's template picks the same chapter, or picks none and has chapters (until the first, as a
          chapter carried over would); otherwise today's default, from midnight. Yesterday's default ran at midnight when
          yesterday's last chapter ended before it, or none of yesterday's chapters started. Only yesterday is looked at.
        A default that ran across midnight keeps the date it took over on (its `applied` date), so nothing at midnight is a
        chapter change. While a chapter that will end runs and its end comes before the next start, the status's next
        chapter is the default after it (tomorrow's, for an end that cannot come before midnight); while the default runs
        and tomorrow's template picks another, with no chapter before it, that one at 00:00.

        A night with a start marked after midnight is its own day's while a row of it is still to come before the bound
        (`night.owns`): from 00:00 the default beneath it is that day's, whatever today's template picks (or whether today
        runs one), in a gap before a row of the night (one run with the one that ran at midnight, or from an end after
        midnight); it is carried and dated by that day, as the rows of the night are. Once none is to come the night is
        over: today's default takes over, dated by today, from the end of the night's last row, or, when a row that was to
        come no longer is while the night's default runs (switched off, or the template changed), from the tick that finds
        it so (`_night_gone`); none, when today picks none: nothing is current until today's first chapter. Which default
        ran at midnight is read from the row of the night at 00:00. When a row of tonight marked so will run after midnight
        (`night.keeps`), today's default runs on past midnight: no other is next at 00:00, and an end after midnight is
        followed by today's."""
        day, now, dflt = t.day, t.now, t.dflt
        night, was_carried = runs.night, runs.carried
        current = runs.current if ended is None else None
        mid = midnight(day, self.place.tz())
        yday = add_days(day, -1)
        owns = night is not None and night.owns
        # The default beneath such a night is its own day's, not the new date's that takes over when it is over.
        beneath = self.ends.default_beneath(t, night)[0]
        out = Beneath(info={"id": beneath.ref, "name": beneath.name, "color": beneath.color} if beneath is not None else None)
        gone: datetime | None = None  # (the night's default ran and none of the night is to come any more: since when)
        if owns:
            self.night_went = None
        elif night is not None and current is None:
            gone = self._night_gone(day, now)
        # (whether the day could run a default at all, asked first to be done with one that could not: `dflt` is there for a day
        # that runs no template, and is no case of its own)
        if current is None and (owns or t.pick.own is not None or dflt is not None):
            take: tuple[Chapter, datetime, bool] | None = None  # (the default, when it took over, whether yesterday's carried)
            one_run = False  # the default that ran at midnight runs on
            dated: date | None = None  # (the night's own day, for the night's default)
            if ended is not None and ended.end is not None and (not was_carried or datetime.fromisoformat(ended.end) > mid):
                if owns and was_carried:
                    # A row of last night ended after midnight, and another of it is still to come: the night's own day's
                    # default fills the gap, from the end (a night whose day picks none: nothing, as on a day with none).
                    if beneath is not None:
                        take, dated = (beneath, datetime.fromisoformat(ended.end), True), yday
                elif dflt is not None:
                    take = (dflt, gone or datetime.fromisoformat(ended.end), False)
            else:
                ymid = night.covering if night is not None else runs.ylast  # (last night's row at 00:00)
                yend = datetime.fromisoformat(ymid.end) if ymid is not None and ymid.end is not None else None
                ydflt = None
                if ymid is None or (yend is not None and yend < mid):
                    ydflt = t.ydflt  # it was running at midnight
                if owns:  # (it runs on, whatever today picks: the night is its day's, one run; none: nothing)
                    if ydflt is not None:
                        take, one_run, dated = (ydflt, yend if yend is not None else mid, True), True, yday
                elif gone is not None:
                    if dflt is not None:  # (the night is over: today's takes over from when that was found; none: nothing)
                        take = (dflt, gone, False)
                elif ydflt is not None and (dflt is None or dflt.id == ydflt.id):
                    # When it took over: at yesterday's last chapter's end; with none started yesterday that is not known,
                    # and a run first found today reads 00:00 today (one seen running before keeps its start, below).
                    took = yend if yend is not None else mid
                    if dflt is not None:
                        take, one_run = (dflt, took, False), True  # the same chapter: one run
                    elif runs.chapters:
                        take, one_run = (ydflt, took, True), True  # today's picks none: yesterday's runs on until today's first
                elif dflt is not None:
                    take = (dflt, mid, False)
            if take is not None:
                running, took, out.carried = take
                if one_run:
                    took = self._run_began(running, took, day)
                out.running, out.src = running, dated or took.date()
                self.took = (running.id, out.src, took)
                if dated is not None:
                    self.night_default = dated
                    out.night_of = dated
                out.row = ResolvedChapter(
                    chapter_id=running.id,
                    ref=running.ref,
                    name=running.name,
                    kind="clock",
                    start=took.isoformat(),
                    nominal=took.isoformat(),
                    fade_minutes=running.fade_minutes,
                    color=running.color,
                    variants=[v.model_dump() for v in running.variants],
                    note=running.note,
                    day=dated.isoformat() if dated else None,  # (the night's default: its look is dated by the night's day)
                )
        out.next = self._next(t, runs, src, current, out, beneath)
        out.watch = {c.motion_entity for c in (dflt, out.running) if c is not None and c.motion_entity}
        if out.running is None and out.info is None and out.next is None and not out.watch:
            return None
        return out

    def _next(self, t: Today, runs: Runs, src: date, current: ResolvedChapter | None, out: Beneath, beneath: Chapter | None) -> dict | None:
        """The status's next chapter where that is a default: after the one now running (`out`), or after the end of the `current`
        chapter (`beneath` follows it today). None: it is the next of the rows."""
        nxt, keeps = runs.nxt, runs.night is not None and runs.night.keeps
        tomorrow = add_days(t.day, 1)
        upto = midnight(tomorrow, self.place.tz())
        if out.running is not None:
            # Another default that takes over at 00:00 (tomorrow's template picks it, and no chapter starts first) is next.
            if not keeps and (nxt is None or datetime.fromisoformat(nxt.start or nxt.nominal) > upto):
                ahead = self.defaults.default_ahead(tomorrow, t.s)
                if ahead is not None and ahead["id"] != out.running.id:
                    return {**ahead, "at": upto.isoformat(), "kind": "clock", "beneath": True}
        elif current is not None and has_own_end(current):
            after = {"id": beneath.id, "name": beneath.name} if beneath is not None else None
            # An end that comes tomorrow, or a waiting one that cannot come before tomorrow: tomorrow's default follows it.
            ends = datetime.fromisoformat(current.end) if current.end is not None else self.ends.earliest(t.moment, current, src)
            if ends >= upto and not keeps:
                after = self.defaults.default_ahead(tomorrow, t.s)
            if after is not None and self.ends.comes_first(t.moment, current, src, nxt):
                if current.end is not None:
                    return {**after, "at": current.end, "kind": current.end_kind, "beneath": True}
                # a waiting end: shown as a waiting start is, from its earliest, pending
                return {**after, "at": ends.isoformat(), "kind": current.end_kind, "beneath": True, "pending_condition": True}
        return None

    def _run_began(self, running: Chapter, took: datetime, day: date) -> datetime:
        """When the run of the default that ran at midnight (`fill`'s one run) began: it is one run, however many
        midnights it has crossed, and keeps the date it took over on, so nothing at midnight is a chapter change.

        As `timetable.what_runs` itself last found it: when it found this default running then (`timetable.chapter_on`), the start it found
        with it (`took`), whatever has been applied since (a chapter's look by hand, or `applied` cleared by a template
        change that could not be applied): a look applied by hand never begins or ends a run, nor a night. After a restart
        (nothing in memory), from its `applied` record when that is this default's: 00:00 of the date it took over on.
        Otherwise `took`, as `fill` worked it out (only here: a default that did not run at midnight, after a day
        that ran nothing or while it could not be read, takes over again, a chapter change)."""
        kept = self.took
        if kept is not None and kept[0] == running.id and self.chapter_on() == (kept[1], running.id) and kept[1] <= day:
            return kept[2]
        have = self.ask.applied() or {}
        if have.get("chapter_id") == running.id:
            with contextlib.suppress(TypeError, ValueError):
                first = date.fromisoformat(have.get("date"))  # type: ignore[arg-type]
                if first != took.date() and first <= day:
                    return midnight(first, self.place.tz())
        return took

    def _night_gone(self, day: date, now: datetime) -> datetime | None:
        """When the night (last night's, with a row marked after midnight) was found over while its own default ran: a row
        of it that was to come no longer is (switched off, or the template changed), with no end to say when. The moment
        `timetable.what_runs` first finds it so, while the default it last found running is the night's own (`night_default`); that
        moment again each time after. None: not so. In memory only: after a restart the default beneath is as for a night
        with no mark."""
        went = self.night_went
        if went is not None and went[0] == day:
            return went[1]
        on = self.chapter_on()
        yday = add_days(day, -1)
        if self.night_default == yday and on is not None and on[0] == yday and is_default(on[1]):
            self.night_went = (day, now)
            return now
        return None
