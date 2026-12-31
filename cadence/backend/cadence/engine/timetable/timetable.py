"""What runs at this moment: the day, the night and the ends, in one answer."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime
from functools import cache

from ...ha.client import HAClient
from ...models import CarryOver, Chapter, DayPlan, ResolvedChapter, Template
from ..by_hand.hold import Hold
from ..by_hand.put_back import PutBack
from ..day.defaults import DayDefaults
from ..day.rows import DayRows
from ..place import Place
from ..schedule import (
    add_days,
    at,
    carried_until,
    has_ends,
    has_own_end,
    has_tails,
    latest_before,
    lets_run,
    midnight,
    next_after,
    next_of_the_night,
    of_the_night,
    runs_on_into,
)
from ..sky import SkyReading
from ..ties import Asks, Tells
from ..today import Moment, Today
from .chapter_holds import ChapterHolds
from .ends import Ends
from .found import Found, Night, Running, Runs, tail_to_come
from .gaps import Gaps
from .starts import Starts

log = logging.getLogger(__name__)


class Timetable:
    def __init__(
        self,
        ha: HAClient,
        ask: Asks,
        tell: Tells,
        place: Place,
        *,
        defaults: DayDefaults,
        rows: DayRows,
        chapter_holds: ChapterHolds,
        ends: Ends,
        starts: Starts,
        gaps: Gaps,
        hold: Hold,
        put_back: PutBack,
        reading: Callable[[], SkyReading | None],
    ) -> None:
        self.ha = ha
        self.ask = ask
        self.tell = tell
        self.place = place
        self.defaults = defaults
        self.rows = rows
        self.chapter_holds = chapter_holds
        self.ends = ends
        self.starts = starts
        self.gaps = gaps
        self.hold = hold
        self.put_back = put_back
        self.reading = reading  # the light as last read
        # What runs, as `what_runs` last found it, which alone sets it: `chapter` and `chapter_on` are read from it. None:
        # nothing does, or it has not been asked yet. Not saved.
        self.running: Running | None = None
        self.watch: set[str] = set()  # the motion sensors of the defaults the day picks, which wake the tick (not saved)

    @property
    def chapter(self) -> Chapter | None:
        """The chapter whose choice a change by hand follows, and whose a hold begun now is: the one running."""
        return self.running.chapter if self.running is not None else None

    @property
    def chapter_on(self) -> tuple[date, str] | None:
        """What tells one run of a chapter from another: the day and the id of the one running."""
        return (self.running.day, self.running.chapter.id) if self.running is not None else None

    def fading_out(self) -> bool:
        """Whether the running chapter, as `what_runs` last found it, is fading out to the default beneath."""
        return self.chapter_on is not None and self.ends.closing(*self.chapter_on) is not None

    def what_runs(self, moment: Moment, tmpl: Template | None, plan: DayPlan | None, chapters: list[ResolvedChapter]) -> Found:
        """What runs at this moment: the one answer there is to that, for the tick and for a look applied by hand. Sets `running`
        and, with it, how long a hold begun now lasts; returns what else it found, for the rest of the tick. `tmpl`, `plan` and
        `chapters` are today's (`rows.resolve`, `live`).

        It is not only a question: a start or an end that has come is remembered, said in Activity, and lets go of what it lets
        go of (a chapter's hold, a manual hold), as it does on any tick. A tick can come at any moment, so this can be asked at any
        moment, under the lock; the next tick finds the same and does not say it twice. It sends nothing. What the tick settles
        before it is taken as it stands: which template the day runs, Away, and the light as last read."""
        day, s = moment.day, moment.s
        yday = add_days(day, -1)
        asleep = self.ha.is_on(s.asleep_entity) if s.asleep_entity else None

        # Conditional chapters may start right now (before `Today` is made: reading today's default can say that it cannot be read,
        # and that line comes after these)
        self.starts.arm_waiting(moment, day, chapters, asleep)

        # Yesterday's last chapter (it may still be running, or holding this morning back)
        ytmpl, yplan, ych = self.rows.resolve(yday, s, live=True)
        t = self._today(moment, asleep, tmpl, plan, ytmpl, yplan)

        # What runs of the two days' rows. A start marked after midnight, last night's or tonight's: the night has a step of its
        # own. Never for a day and a day before that mark nothing.
        that_day = self._the_night if has_tails(ych) or has_tails(chapters) else self._the_day
        runs = that_day(t, chapters, ych)
        # Then the ends, and the default where no chapter runs, for a day that can have either
        ylast = runs.ylast
        if has_ends(chapters) or (ylast is not None and has_ends([ylast])) or t.dflt is not None or self.defaults.picks_default(t.ypick, s):
            runs = self._chapter_ends(t, runs)

        self._take(t, runs)
        carry_over = runs.carry_over
        if runs.carried and carry_over is not None and ytmpl is not None:
            carry_over = carry_over.model_copy(update={"template": ytmpl.name, "template_id": ytmpl.id})
        return Found(
            today=t,
            run=self.running,
            chapters=runs.chapters,
            carry_over=carry_over,
            nxt=runs.nxt,
            beneath=runs.beneath,
            night=runs.night,
            ytmpl=ytmpl,
            yplan=yplan,
        )

    def _today(
        self, moment: Moment, asleep: bool | None, tmpl: Template | None, plan: DayPlan | None, ytmpl: Template | None, yplan: DayPlan | None
    ) -> Today:
        """What is known of today. What picks today's default and yesterday's (as `defaults.day_pick` has it, from what is read already),
        and today's, read, are worked out here once and handed to whatever asks."""
        away = self.ask.away_look() is not None
        pick = self.defaults.pick_from(tmpl if away else None, plan, lambda: tmpl)
        ypick = self.defaults.pick_from(ytmpl if away else None, yplan, lambda: ytmpl)
        return Today(moment, asleep, pick, self.defaults.default_for(pick, moment.s), ypick, self.defaults.default_for)

    def _take(self, t: Today, runs: Runs) -> None:
        """Take `runs` for what runs from now on: `running`, `watch`, and how long a hold begun now lasts."""
        current, beneath = runs.current, runs.beneath
        self.watch = beneath.watch if beneath is not None else set()
        # The day the current chapter is of: yesterday's for one carried over; for the default, the day its run took over.
        src_day = add_days(t.day, -1) if runs.carried else t.day
        chapter_obj: Chapter | None = None
        if beneath is not None and beneath.running is not None and beneath.src is not None:
            chapter_obj, src_day = beneath.running, beneath.src
        elif current:
            chapter_obj = next((c for c in self.rows.chapters_for(src_day, t.s, live=True) if c.id == current.chapter_id), None)
        last_on = self.chapter_on
        self.running = None
        if current is not None and chapter_obj is not None:
            of_the_night = runs.night is not None and runs.carried
            self.running = Running(chapter_obj, current, src_day, carried=runs.carried, of_the_night=of_the_night)
        if self.chapter_on != last_on:
            self.put_back.chapter_began()
        # How long a hold begun from now on lasts, while the running chapter can end (None: until the next chapter). Set
        # with what runs, before anything can begin a hold, so that one begun as an end passes never reads the last chapter's.
        self.hold.chapter_end = None
        if current is not None and has_own_end(current):
            self.hold.chapter_end = self.ends.end_first(t.moment, current, src_day, runs.nxt)

    def _the_day(self, t: Today, chapters: list[ResolvedChapter], ych: list[ResolvedChapter]) -> Runs:
        """What runs of today's rows (`chapters`) and yesterday's (`ych`), on a day and after a day before that mark no start after
        midnight: the one rule for that, for the tick and for the ends step, which has the day worked out again when an end lets go
        of a chapter kept waiting. (With a mark in either, `_the_night` is asked instead, and answers the same and what it finds of
        the night.) Sets `chapter_holds.active`. The carry-over is until today's first start, as the holds leave it; the ends step
        cuts it to its own end."""
        day, s, now = t.day, t.s, t.now
        yday = add_days(day, -1)
        self.chapter_holds.apply(t.moment, yday, ych, {c.id: c for c in self.rows.chapters_for(yday, s, live=True)}, None)
        ystarted = [r for r in ych if r.enabled and r.start]
        ylast = ystarted[-1] if ystarted else None
        ych_obj = next((c for c in self.rows.chapters_for(yday, s, live=True) if ylast and c.id == ylast.chapter_id), None)
        by_id = {c.id: c for c in self.rows.chapters_for(day, s, live=True)}
        self.chapter_holds.active = self.chapter_holds.apply(t.moment, day, chapters, by_id, (ylast, ych_obj, yday) if ylast and ych_obj else None)
        # A start by the sun may come sooner by light, from the rows as the holds left them (nothing below the step's first
        # test for a day with no such start)
        self.starts._arm_light(t, day, chapters, self.reading(), carried=ylast)

        # Current chapter: latest started today, else carry over yesterday's last
        # (Into a day with no chapters only one with an end: else its default runs all day, or, with none, Cadence simply
        # leaves the building alone.)
        current = latest_before(chapters, now)
        carried = False
        carries = ylast is not None and runs_on_into(chapters, ylast, runs_default=t.dflt is not None)
        if current is None and carries:
            current = ylast
            carried = True
        carry_over = None
        if carries:
            first_today = min((datetime.fromisoformat(r.start) for r in chapters if r.enabled and r.start), default=None)
            if first_today is None or first_today > at(day, "00:00", self.place.tz()):
                carry_over = CarryOver(
                    chapter_id=ylast.chapter_id, name=ylast.name, color=ylast.color, until=first_today.isoformat() if first_today else None
                )
        nxt = next_after(chapters, now)
        if nxt is None:
            nxt = next((r for r in self.rows.resolve(add_days(day, 1), s, live=True)[2] if r.enabled), None)
        return Runs(chapters, ylast, current, carried, carry_over, nxt)

    def _the_night(self, t: Today, chapters: list[ResolvedChapter], ych: list[ResolvedChapter]) -> Runs:
        """The tick's carry-over for a night that runs past midnight. Entered only when yesterday's rows (`ych`) or today's
        (`chapters`) hold a start marked after midnight: a *tail*, a row of its own day that starts on the day after. A day
        and a day before that mark nothing never come here: `_the_day` is theirs.

        The two lists stay apart. Last night's rows, its tails included, run in order until today's first own chapter
        starts: the night's *bound*, the earliest start of today's rows that are not tails, once today's own waiting starts
        are armed (a first chapter still waiting for its condition bounds nothing until it starts). A tail at or after the
        bound never runs, so a tail and today's chapter both at 00:00 go to today. The bound is read before the holds: when
        the row that ran up to it holds today's first chapter back, that row runs on until the hold lets it start, and no
        later tail of the night runs meanwhile (the chapters after a holder wait); the carry-over then runs, as for any
        carried holder, until today's first own start as the holds leave it. A row of the night kept waiting by an earlier
        row's hold starts when the hold lets go, after midnight too, as long as that is before the bound, and the hold is
        the status's chapter hold while it holds. When today has no chapter of its own
        switched on (it runs no template, or one with only a default) nothing bounds the night: a tail with an end runs to
        its end, and one with none is not carried at all, so nothing runs for ever. Last night's own rows carry by the
        same rule as on any night (`runs_on_into`). Today's tails start tomorrow: they are never current today, nor armed, and
        are "next" only after today's own rows, and only when tomorrow's chapters let them run.

        Last night's tails that wait for a condition are armed after midnight, until the bound, under yesterday's key; the
        running row is `of_the_night`'s. A tail that has ended is still handed on as the carried row, as the tick hands on
        any carried chapter: the ends step ends it (nothing of it is sent, a hold begun before the end is released, a default
        follows it from its end: the night's own day's while a tail of it is still to come, else today's, see `Night`), and
        the row before it never comes back. Before Home Assistant has said where the building is (the clock
        reads UTC) no tail is armed, carried or named next: the night reads as a list with no mark.

        Sets `chapter_holds.active`. `ylast` is the night's row: the row carried now, or the last to run before the bound. The
        carry-over is that row, until the night's next tail or today's first start, whichever comes first (the ends step cuts it to
        its own end, as on any night). The next chapter is the earlier of the night's next tail and today's next, and `night` is
        what the ends and the default need of the night."""
        day, s, now = t.day, t.s, t.now
        yday = add_days(day, -1)
        own = [r for r in chapters if not r.tail]
        runs_own = any(r.enabled for r in own)
        # Last night's rows that may run today at all: its own, and (once the building's clock is known) its tails, but on a
        # day with no chapter of its own only those with an end. The bound is `of_the_night`'s to judge.
        known = self.place.known()
        yrows = [r for r in ych if not r.tail or (known and (runs_own or has_own_end(r)))]
        bound = min((datetime.fromisoformat(r.start) for r in own if r.enabled and r.start), default=None)
        runs = bound is None or now < bound  # the night runs on
        upto = now if runs else bound  # (once the bound has passed: the night as it stood then)
        if runs:  # last night's waiting tails (none before the building's clock is known: `night` holds no tail then)
            self.starts.arm_waiting(t.moment, yday, [r for r in yrows if r.tail], t.asleep)
        # Last night's holds, of the rows that may run (so no tail's before the place is known: its release is not judged,
        # remembered or logged by the UTC clock, and is still there for its real night). When the night holds a tail, a row
        # its hold keeps waiting starts when the hold lets go, however long after midnight, as long as that is before the
        # bound; and the hold is the status's while it holds.
        tails = has_tails(yrows)
        yby_id = {c.id: c for c in self.rows.chapters_for(yday, s, live=True)}
        yhold = self.chapter_holds.apply(t.moment, yday, yrows, yby_id, None, past_midnight=tails, bound=bound)
        if runs:  # and those by light, as the night's holds left them
            self.starts._arm_light(t, yday, yrows, self.reading(), bound=bound)
        ylast = of_the_night(yrows, upto, bound)
        if ylast is None:  # a tail that has ended (else nothing has started): handed on, for the ends step to end
            came = [r for r in yrows if r.tail and r.enabled and r.start and datetime.fromisoformat(r.start) <= upto]
            came = [r for r in came if bound is None or datetime.fromisoformat(r.start) < bound]
            ylast = came[-1] if came else None
        ych_obj = next((c for c in self.rows.chapters_for(yday, s, live=True) if ylast and c.id == ylast.chapter_id), None)
        by_id = {c.id: c for c in self.rows.chapters_for(day, s, live=True)}
        self.chapter_holds.active = self.chapter_holds.apply(t.moment, day, chapters, by_id, (ylast, ych_obj, yday) if ylast and ych_obj else None)
        if self.chapter_holds.active is None and tails:
            self.chapter_holds.active = yhold  # (the row it holds back is last night's; the holder is the night's running row)
        # Today's own start by light, as the holds left today's rows and last night's (the bound as it stood without it)
        self.starts._arm_light(t, day, chapters, self.reading(), carried=ylast, night=yrows, bound=bound)

        # Current chapter: the latest of today's own started, else last night's row. (Today's tails start tomorrow.)
        current = latest_before(chapters, now)
        carried = False
        carries = ylast is not None and runs_on_into(chapters, ylast, runs_default=t.dflt is not None)
        if current is None and carries:
            current, carried = ylast, True
        carry_over = None
        # The carry-over runs until today's first own start as the holds left it, as the tick reads a carried holder: while
        # the night's row holds that chapter back, it runs on (its `until` is then the next own start the holds leave).
        first = min((datetime.fromisoformat(r.start) for r in own if r.enabled and r.start), default=None)
        if carries and ylast is not None and (first is None or first > midnight(day, self.place.tz())):
            ahead = next_of_the_night(yrows, upto, bound)
            stops = [first, datetime.fromisoformat(ahead.start or ahead.nominal) if ahead is not None else None]
            until = min((x for x in stops if x is not None), default=None)
            # A row marked after midnight began after 00:00: the cards in buildings cannot be told when, `since` is for those that can
            late = ylast.tail and ylast.start is not None and datetime.fromisoformat(ylast.start) > midnight(day, self.place.tz())
            carry_over = CarryOver(
                chapter_id=ylast.chapter_id,
                name=ylast.name,
                color=ylast.color,
                until=until.isoformat() if until else None,
                since=ylast.start if late else None,
            )

        tomorrows = cache(lambda: self.rows.resolve(add_days(day, 1), s, live=True)[2])  # (worked out once, and only when asked for)
        nxt, coming = self._next_of_two(chapters, yrows, now, bound, tomorrows)

        # For the ends and the default. Last night is its own day's while a tail of it is still to come before the bound (one
        # that starts later, or one armed that waits for its condition): a gap before it is under that day's default. Once
        # none is, the night is over and today's default takes over, as after any end. On a day with no chapter of its own
        # the tails it lets run are those with an end (`yrows` holds only those), and nothing bounds them. Tonight is
        # today's past midnight when a tail of it can run: tomorrow lets it (rules 5 and 6, `lets_run`).
        def first_own(rows: list[ResolvedChapter]) -> datetime | None:
            starts = (datetime.fromisoformat(r.start) for r in rows if r.enabled and not r.tail and r.start)
            return min((x for x in starts if x <= now), default=None)

        found = Night(covering=latest_before(yrows, midnight(day, self.place.tz())), first=first_own(chapters), yfirst=first_own(yrows))
        stops = [first, datetime.fromisoformat(coming.start or coming.nominal) if coming is not None else None]
        found.until = min((x for x in stops if x is not None), default=None)
        found.owns = runs and tail_to_come(yrows, now, bound)
        found.keeps = any(r.tail and r.enabled and lets_run(r, tomorrows()) for r in chapters)
        return Runs(chapters, ylast, current, carried, carry_over, nxt, found)

    @staticmethod
    def _next_of_two(
        chapters: list[ResolvedChapter],
        yrows: list[ResolvedChapter],
        now: datetime,
        bound: datetime | None,
        tomorrows: Callable[[], list[ResolvedChapter]],
    ) -> tuple[ResolvedChapter | None, ResolvedChapter | None]:
        """What is next on a night past midnight, and the night's own next row while it runs (None: none). Next is today's next
        (tonight's tails after today's own rows, and only when tomorrow lets them run), or tomorrow's first; but last night's
        next tail while the night runs, when it comes first (one armed and waiting: at once)."""
        nxt = next_after(chapters, now)
        if nxt is not None and nxt.tail:
            later = [r for r in chapters if r.tail and r.enabled and datetime.fromisoformat(r.start or r.nominal) > now]
            nxt = next((r for r in later if lets_run(r, tomorrows())), None)
        if nxt is None:
            nxt = next((r for r in tomorrows() if r.enabled), None)
        if bound is not None and now >= bound:
            return nxt, None
        armed = (r for r in yrows if r.tail and r.enabled and r.pending_condition and datetime.fromisoformat(r.nominal) <= now)
        coming = next(armed, None) or next_of_the_night(yrows, now, bound)
        if coming is not None and (
            nxt is None or datetime.fromisoformat(coming.start or coming.nominal) < datetime.fromisoformat(nxt.start or nxt.nominal)
        ):
            nxt = coming
        return nxt, coming

    def _chapter_ends(self, t: Today, runs: Runs) -> Runs:
        """The tick's one step for chapters that end before the next one starts, and for the default. Entered only when a
        row of today's, or yesterday's last chapter, has an end, or when today or yesterday has a default (`defaults.picked`): a
        day whose chapters have no ends, where neither day has a default, never comes here.

        The running chapter's waiting end is armed (`ends.arm`); a chapter that started first has taken over, so an end
        is never armed for a chapter no longer running. Once the running chapter's end has come, nothing is current: the
        tick goes on exactly as before a day's first chapter with nothing carried over (nothing is sent, the status is
        idle, the lamp runner is told nothing runs), and a manual hold begun before the end is released as at any chapter
        change. The chapter the tick carries over from yesterday is judged by yesterday's row.

        A waiting end that comes on the chapter whose own hold keeps the next one waiting ends that hold too: the day's
        rows and holds are worked out again on this tick with the end in place, so the chapter kept waiting is current
        now, starting at the end, and nothing of the ended chapter is chosen or sent. The chapter that becomes current so
        is judged as any current chapter is, on the same tick: its own waiting end is armed, and may end it at once.

        When, once all that is settled, nothing is current, the default may be (`gaps.fill`): then the current chapter
        is the default's row, on this same tick.

        `runs.night` is what the night's step found (`_the_night`), for a night with a start marked after midnight (None for a day
        and a day before that mark nothing): the day is then worked out again by that step, last night's rows and holds
        included, so a hold of the night that an end lets go of lets the row it kept waiting start, a tail too.

        Before Home Assistant has ever said where the building is (a first start), the clock reads
        UTC and the chapter and day it names are not the building's: no waiting end is armed, judged or remembered, a fixed
        end that has passed by that clock releases nothing and says nothing, and the default does not take over.

        Returns `runs` as this leaves it: its carry-over ends when yesterday's last chapter does, and `beneath` is what was found of
        the default (None: nothing)."""
        runs = self._settle_ends(t, runs)
        known = self.place.known()  # the building's clock (not UTC on a first start, before the connection)
        day, now = t.day, t.now
        ylast, current, carry_over, night = runs.ylast, runs.current, runs.carry_over, runs.night
        src = add_days(day, -1) if runs.carried else day
        if carry_over is not None and ylast is not None:
            if ylast.end is not None and datetime.fromisoformat(ylast.end) <= midnight(day, self.place.tz()):
                carry_over = None  # it ended last night: nothing runs on into this day
            else:  # (until here `until` is when another takes over from it; a chapter with an end of its own always comes to this step)
                until = carried_until(ylast, datetime.fromisoformat(carry_over.until) if carry_over.until else None)
                carry_over = carry_over.model_copy(update={"until": until.isoformat() if until else None})
        ended: ResolvedChapter | None = None  # the chapter whose end has come
        if current is not None and current.end is not None and datetime.fromisoformat(current.end) <= now:
            if known and current.end_kind in ("clock", "sun") and self.chapter_on == (src, current.chapter_id):
                self.tell.log("info", "chapter", f"'{current.name}' ended")  # (a waiting end said so when it came)
            since = self.hold.since
            if self.hold.active and known and (not since or datetime.fromisoformat(since) < datetime.fromisoformat(current.end)):
                self.hold.release("released at chapter change", "chapter")
            ended = current
        beneath = self.gaps.fill(t, runs, src, ended) if known else None  # (the default does not take over on the UTC clock)
        carried = runs.carried
        if ended is not None:
            current, carried = None, False
        if beneath is not None and beneath.running is not None:
            current, carried = beneath.row, beneath.carried
            if beneath.night_of is not None and beneath.row is not None and night is not None:
                # The default filling a gap of the night is what runs on into this day, until the night's next row (or today's
                # first chapter). It began after 00:00 when a row of the night ended after it.
                late = datetime.fromisoformat(beneath.row.start or beneath.row.nominal) > midnight(day, self.place.tz())
                carry_over = CarryOver(
                    chapter_id=beneath.running.id,
                    name=beneath.running.name,
                    color=beneath.running.color,
                    until=night.until.isoformat() if night.until else None,
                    since=(beneath.row.start or beneath.row.nominal) if late else None,
                )
        return replace(runs, current=current, carried=carried, carry_over=carry_over, beneath=beneath)

    def _settle_ends(self, t: Today, runs: Runs) -> Runs:
        """Arm and judge the running chapter's waiting end. When it comes on the chapter whose own hold keeps the next
        one waiting, that hold ends with it (`chapter_holds.release`); the holds were worked out before the end came, so
        the day is worked out again here, as the tick does (`starts.arm_waiting`'s starts are replayed), and the
        chapter now current is judged the same way on this same tick. Each pass ends a chapter that had not ended."""
        day, yday = t.day, add_days(t.day, -1)
        passes = 0
        nightly = 0  # (last night's rows, when the night's step works the day out again: its holders can end in a chain too)
        while True:
            current, src = runs.current, yday if runs.carried else day
            holder_ended = False
            if self.place.known() and current is not None and current.end_pending:
                ch = next((c for c in self.rows.chapters_for(src, t.s, live=True) if c.id == current.chapter_id), None)
                if ch is not None and self.ends.arm(t, src, current, ch, runs.night):
                    holder_ended = bool(self.chapter_holds.active and self.chapter_holds.active["chapter_id"] == current.chapter_id)
            if not holder_ended:
                return runs
            passes += 1
            if passes > len(runs.chapters) + nightly + 1:  # (cannot happen: an end that came is never armed again)
                log.warning("the chapters' ends could not be settled in %d passes; the next tick goes on", passes - 1)
                return runs
            # (last night's rows too: its holds first, since the end lets the row it kept waiting start, a tail of the night included)
            _, _, chapters = self.rows.resolve(day, t.s, with_music=True, live=True)
            _, _, ych = self.rows.resolve(yday, t.s, live=True)
            that_day, nightly = (self._the_night, len(ych)) if runs.night is not None else (self._the_day, 0)
            runs = that_day(t, chapters, ych)
