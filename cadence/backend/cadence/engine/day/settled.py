"""Which template the building runs now: the rules, the switch and Away, asked in turn."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from ...models import DayPlan, EngineStatus, ResolvedChapter, Template
from ...store import KIND_TEMPLATE, Store
from ...storylines import StorylineStore
from ..applied import is_record_of, look_sent
from ..overlays.away import AwayMode
from ..overlays.overlays import Counts, Overlays
from ..overlays.switch import Switch
from ..reporting.day_journal import DayJournal
from ..sending.actions import Executor
from ..sending.look_on import LookOn
from ..timetable.found import Found
from ..today import Moment, Start, Today
from .choices import Choices
from .decision import DayDecision
from .fixed_day import FixedDay
from .rows import DayRows
from .rules_today import RulesToday
from .template_change import Swap


@dataclass(frozen=True)
class Settled:
    """The day as a tick has it, once settled."""

    moment: Moment
    tmpl: Template | None  # the template the building runs: the day's own, or the Away template
    plan: DayPlan | None
    chapters: list[ResolvedChapter]  # today's rows by it
    swap: Swap | None  # the template change this tick carries out
    taken: bool  # a rule has taken the day on this tick, where none had
    on_away: bool  # the building is on away lights


class Settling:
    def __init__(
        self,
        store: Store | StorylineStore,
        *,
        exec: Executor,
        rules_today: RulesToday,
        decision: DayDecision,
        rows: DayRows,
        choices: Choices,
        fixed_day: FixedDay,
        switch: Switch,
        away_mode: AwayMode,
        overlays: Overlays,
        look_on: LookOn,
        day_journal: DayJournal,
        last_status: Callable[[], EngineStatus | None],
    ) -> None:
        self.store = store
        self.exec = exec
        self.rules_today = rules_today
        self.decision = decision
        self.rows = rows
        self.choices = choices
        self.fixed_day = fixed_day
        self.switch = switch
        self.away_mode = away_mode
        self.overlays = overlays
        self.look_on = look_on
        self.day_journal = day_journal
        self.last_status = last_status  # which template the last tick ran

    def settle(self, start: Start) -> Settled:
        """The template the building runs now: what the rules say of the day, then the switch, then Away."""
        moment, swap = start.moment, start.swap
        day, s = moment.day, moment.s
        # A named condition switched by hand for today judges the day first, whatever the time (rule 15).
        comes = self.rules_today.switch_step(moment, swap["when"] if swap else None)
        taken = False
        if comes is None:
            taken = self.rules_today.scan(moment)
            if taken:
                self.exec.cancel_all_fades()
            else:
                comes = self.rules_today.judge_again(moment, swap["when"] if swap else None)
        if comes and swap is None:
            # Today's decision was replaced: the new template comes in as a template changed by hand does (`template_change.ask`),
            # from its next chapter today, or at once when it has none still to start today; a person's own change on this
            # tick keeps what they asked for.
            swap = self._rules_change(self.decision.template_for(day, s), comes)
        # Today's own chapters, now that the rules have had their say: what the building runs, unless it is on away lights (below).
        # From them it is judged whether Cadence is switched off, before anything asks.
        tmpl, plan, chapters = self.rows.resolve(day, s)
        self.switch.judge(moment, chapters)
        # Away mode: step the period first. It decides which template the building runs on right now.
        move = self.away_mode.step(moment)
        on_away = self.away_mode.look() is not None
        if move:
            if swap:
                swap["outcome"] = "away"
            swap = {"when": "now", "music": "auto", "changed": True, "away": True, **move}
        elif swap and on_away:
            swap["outcome"] = "away"  # the choice is saved; the away lights stay until someone is there
            swap = None
        if on_away:
            tmpl, plan, chapters = self.rows.resolve(day, s, live=True)
        self.choices.enrich_music(chapters, {c.id: c for c in self.rows.chapters_for(day, s, live=True)}, day, s)
        self.fixed_day.compare(moment, plan)  # (what the day runs is settled: what the calendar would now give is only said)
        return Settled(moment, tmpl, plan, chapters, swap, taken, on_away)

    def first_decision(self, day: Settled, found: Found, counts: Counts) -> Settled:
        """The day as it was settled; with a template change when a rule has just taken it and nothing would be sent for that. A first
        decision needs none as a rule: its chapter comes on because it is another than the one on. One the tick could not tell from
        that comes in at once, by the change a replaced decision with nothing left to start makes."""
        if not day.taken or day.swap is not None or day.on_away or found.run is None or found.carried:
            return day
        if not self._passes_for_the_one_on(found.today, day.tmpl, found.run.row, lit_when_empty=counts.pcfg is None):
            return day
        return replace(day, swap=self._rules_change(day.tmpl, "now"))

    def _passes_for_the_one_on(self, t: Today, tmpl: Template | None, current: ResolvedChapter, *, lit_when_empty: bool) -> bool:
        """Whether the chapter that is current today, of a template a rule has just given the day where none had, would be
        taken for the one that counts as on though its look is not: nothing would be sent. It has that one's id, the template
        is another than the day ran, and that one was only noted (an empty building, never sent), or was sent and the
        building has emptied since, or uses another shared chapter (a duplicated template keeps the ids of its places). The
        same shared chapter already on is left on. The default beneath is no chapter of the template, and is left as it was.
        A chapter that waits for the next one (`deferred`: a template change "from the next chapter") goes on waiting.

        What the day ran is what the last tick ran, not always the default: after the Planner's Reset the same rule takes the
        day again. (No tick since a start: the default, as for any day no rule has.) `lit_when_empty`: the new day does not
        run only when occupied. One that does leaves an emptied building dark, and whoever comes in gets the look."""
        if tmpl is None or not is_record_of(self.look_on.record, t.day, current.chapter_id) or self.look_on.record.get("deferred"):
            return False
        last = self.last_status()
        ran = last.template_id if last is not None else t.s.default_template_id
        chapter = next((c for c in tmpl.chapters if c.id == current.chapter_id), None)
        if tmpl.id == ran or chapter is None:
            return False
        # (An emptied building that the new day leaves dark too is as it should be, when its look had been sent.)
        if not self.overlays.look_is_on(t.day, current.chapter_id) and (lit_when_empty or not look_sent(self.look_on.record)):
            return True
        raw = self.store.get(KIND_TEMPLATE, ran) if ran else None
        before = next((c for c in Template(**raw).chapters if c.id == chapter.id), None) if raw else None
        return before is not None and before.ref != chapter.ref

    def _rules_change(self, after: Template | None, when: str) -> Swap:
        """A template change the rules make on this tick, said, as the tick carries out one a person asks for."""
        self.day_journal.say_template(after, when)
        return {"when": when, "music": "auto", "fade_seconds": None, "changed": True}
