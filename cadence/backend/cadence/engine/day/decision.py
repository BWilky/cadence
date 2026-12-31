"""Which template a day runs, and why: a person's choice, the rules judged, or the default."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import NamedTuple

from ...models import DayPlan, RuleMatch, Settings, Template, TemplateKind
from ...store import KIND_TEMPLATE, Store
from ...storylines import StorylineStore
from ..place import Place
from ..rules import cannot_tell, match_rule, named_conditions, reads_sensor, waits_on_calendar
from ..schedule import at
from ..ties import Asks
from .calendars import LAST_KNOWN, CalendarReader, DayRead
from .conditions import DayConditions


class Judging(NamedTuple):
    """A day's rules judged (`DayDecision.judge_day`). The order of the fields matters: tests read `RulesToday.take(...)[1]` and `[2]`, `held`
    and `whys`, by position."""

    matches: list[RuleMatch]  # the rules that hold, in priority order: the first takes the day
    held: bool  # a rule above that first one (any rule, when none holds) cannot tell: the day waits
    whys: dict[str, str]  # each rule's reason, the ones that do not hold included
    pending: list[RuleMatch]  # the rules none of whose conditions is false but one cannot be told
    waits: set[str]  # those of them that wait on a calendar not read
    last_known: bool = False  # what a calendar not read last said told a rule: the first that holds, or one above it

    @property
    def first(self) -> RuleMatch | None:
        return self.matches[0] if self.matches else None


@dataclass(frozen=True)
class DayContext:
    """A day whose template is asked for (`decide_day`), and what is known of it."""

    day: date
    now: datetime
    settings: Settings
    plan: DayPlan | None  # what a person chose for the day, or the rule that took it
    judge: DayDecision  # judges its rules, when asked: the calendars, the conditions and the sensors are read only then
    details: bool = True  # today, while the default stands: also which rules may still take it, which has them judged


@dataclass(frozen=True)
class Decision:
    """Which template a day runs, and why."""

    kind: TemplateKind
    template_id: str | None
    reason: str
    rule_id: str | None = None
    rule_name: str | None = None
    decided: bool = False  # a rule took the day: it is on its plan
    predicted: bool = False  # a day ahead, as its calendars and its date tell it now
    conflicts: list[RuleMatch] = field(default_factory=list)  # the other rules that held
    pending: list[RuleMatch] = field(default_factory=list)  # the rules that may still take the day


def decide_day(ctx: DayContext) -> Decision:
    """How a day's template is chosen: the first of these that says. Nothing is written here."""
    return (
        own_chapters(ctx)  # the day has chapters of its own
        or chosen_by_hand(ctx)  # a person picked its template
        or already_decided(ctx)  # a rule took the day
        or past_day(ctx)  # none did: it ran on the default
        or today_so_far(ctx)  # it runs on the default, until a rule takes it
        or day_ahead(ctx)  # the first rule that holds, or the default
    )


def own_chapters(ctx: DayContext) -> Decision | None:
    if ctx.plan is None or ctx.plan.chapters is None:
        return None
    return Decision("own", None, "own chapters")


def chosen_by_hand(ctx: DayContext) -> Decision | None:
    if ctx.plan is None or not ctx.plan.template_id:
        return None
    return Decision("custom", ctx.plan.template_id, "chosen for this day")


def already_decided(ctx: DayContext) -> Decision | None:
    d = ctx.plan.decision if ctx.plan is not None else None
    if d is None:
        return None
    rules = ctx.settings.rules
    return Decision(
        "rule",
        d.template_id,
        " · ".join([d.rule_name, *([d.why] if d.why else []), *([LAST_KNOWN] if d.last_known else [])]),
        rule_id=d.rule_id,
        rule_name=d.rule_name,
        decided=True,
        conflicts=[
            RuleMatch(rule_id=r, rule_name=next((x.name for x in rules if x.id == r), r), template_id=None) for r in d.matched if r != d.rule_id
        ],
    )


def past_day(ctx: DayContext) -> Decision | None:
    """A past day no rule took ran on the default, and that is what it is: its rules are not judged again, so that a booking added
    after the day was fixed does not change the night that runs on from it past midnight."""
    return the_default(ctx.settings) if ctx.day < ctx.now.date() else None


def today_so_far(ctx: DayContext) -> Decision | None:
    """Today, which a rule takes in the tick alone (`RulesToday.scan`). While the day is open the default is provisional: `pending`
    has the rules that may still take it, and the reason says so when what a calendar last said left it to the default
    (`LAST_KNOWN`). Once it is fixed nothing judges it."""
    day, s, judge = ctx.day, ctx.settings, ctx.judge
    if day != ctx.now.date():
        return None
    runs = the_default(s)
    if not ctx.details or not judge.scan_open(s, ctx.now):
        return runs
    dated = judge.judge_rules(day, s, live=False)
    if dated.waits:  # (only a rule that waits on a calendar can have been told by what one last said)
        judged = judge.judge_day(day, s, live=True)
        if judged.first is None and judged.last_known:
            runs = replace(runs, reason=f"default · {LAST_KNOWN}")
    matches, _ = judge.match_rules(day, s, live=True)
    holding = {m.rule_id for m in matches}
    return replace(runs, pending=[p for p in dated.pending if p.rule_id not in holding] + matches)


def day_ahead(ctx: DayContext) -> Decision:
    """A day to come, as far as its calendars and its date tell it: no sensor is read."""
    return by_the_rules(ctx.settings, ctx.judge.judge_day(ctx.day, ctx.settings, live=False))


def by_the_rules(s: Settings, judged: Judging) -> Decision:
    """What a day's rules, judged, give it when nobody has planned it and none has taken it: the first that holds, else the default.
    Asked of a day ahead, of a fixed day held against its calendars (`FixedDay.compare`) and of an event tried (`try_event`). The
    reason says when what a calendar last said told a rule, the first or one above it (`LAST_KNOWN`)."""
    as_known = f" · {LAST_KNOWN}" if judged.last_known else ""
    m = judged.first
    if m is None:
        return replace(the_default(s), reason=f"default{as_known}", pending=judged.pending, predicted=True)
    order = [r.id for r in s.rules]
    return Decision(
        "rule",
        m.template_id,
        f"{m.rule_name} · {m.why}{as_known}",
        rule_id=m.rule_id,
        rule_name=m.rule_name,
        predicted=True,
        conflicts=judged.matches[1:],
        pending=[p for p in judged.pending if order.index(p.rule_id) < order.index(m.rule_id)],  # only a higher rule can still win
    )


def the_default(s: Settings) -> Decision:
    return Decision("default" if s.default_template_id else "none", s.default_template_id, "default")


class DayDecision:
    def __init__(
        self,
        store: Store | StorylineStore,
        ask: Asks,
        place: Place,
        calendars: CalendarReader,
        conditions: DayConditions,
    ) -> None:
        self.store = store
        self.ask = ask
        self.place = place
        self.calendars = calendars
        self.conditions = conditions

    def decide(self, day: date, s: Settings, plan: DayPlan | None, *, details: bool = True) -> Decision:
        """What `day` runs, and why: `decide_day`, asked with what is known of the day now."""
        return decide_day(DayContext(day=day, now=self.ask.now(), settings=s, plan=plan, judge=self, details=details))

    def judge_day(self, day: date, s: Settings, *, live: bool, hand: dict[str, bool] | None = None) -> Judging:
        """The one judging of a day's rules, today's and a coming day's: on what the calendars are read to say now; and where a
        calendar not read keeps a rule above the first that holds (any rule, when none holds) from being told, once more with
        what it last said, its events and its picks, exactly as if that were the read (`DayRead.known`: while it counts,
        `LAST_KNOWN_HOURS`). `last_known` says whether that told the first rule, or one above it. A rule that still cannot tell (a
        calendar with no read that counts, a named condition's sensor with no answer) holds the day: `held`. A rule that waits
        only on a plain sensor never does, as before.
        `live`: today as it stands, sensors read now. `hand`: other switches by hand than the day's own (a switch judged by its
        own effect); the calendar picks are the same either way."""
        read = self.calendars.day_read(day, s, connected_only=live)
        now = self.judge_rules(day, s, live=live, hand=hand, read=read)
        if read.known is read.now or not self.reaches(s, now.matches, now.waits):
            return now
        known = self.judge_rules(day, s, live=live, hand=hand, read=DayRead(read.known, read.known))
        return known._replace(last_known=self.reaches(s, known.matches, now.waits - known.waits))

    def judge_rules(
        self,
        day: date,
        s: Settings,
        *,
        live: bool,
        hand: dict[str, bool] | None = None,
        names: bool = True,
        read: DayRead | None = None,
    ) -> Judging:
        """The rules judged once for `day`, on what was read now (`read.now`; the day's own read, when none is given). What the
        calendars not read last said decides nothing here; it is looked at (`read.last`) only for the picks that would switch a
        condition otherwise than what was read does, which then cannot be told (`conditions.switches`). When not live, no sensor is read,
        and only a calendar not read holds the day (`waits`). `names`: false leaves the matches without their template's name, and
        the templates unread. For `judge_day`; by itself only where what was last said must not count, or to check the rules on a
        read given as the day's (`try_event`, `coming_matches`)."""
        read = read or self.calendars.day_read(day, s)
        facts = self.conditions.facts(day, s, (c for r in s.rules if r.enabled for c in r.conditions), read, live=live, hand=hand)
        templates = self.ask.templates() if names else {}
        matches: list[RuleMatch] = []
        pending: list[RuleMatch] = []
        cannot: set[str] = set()
        waits: set[str] = set()
        whys: dict[str, str] = {}
        for rule in s.rules:
            ok, why = match_rule(rule, facts)
            whys[rule.id] = why
            if ok is False:
                continue
            t = templates.get(rule.template_id) if rule.template_id else None
            m = RuleMatch(rule_id=rule.id, rule_name=rule.name, template_id=rule.template_id, template_name=t.name if t else None, why=why)
            (matches if ok else pending).append(m)
            if ok is None and cannot_tell(rule, facts):
                cannot.add(rule.id)
                if waits_on_calendar(rule, facts):
                    waits.add(rule.id)
        return Judging(matches, self.reaches(s, matches, cannot if live else waits), whys, pending, waits)

    def match_rules(self, day: date, s: Settings, *, live: bool) -> tuple[list[RuleMatch], list[RuleMatch]]:
        """(matches, pending): enabled rules whose conditions hold on `day`, in priority order, and rules none of whose
        conditions is false but one cannot be told: when not judging live, one that reads sensors, so can only be settled
        on the day itself; or one that a calendar not read for `day` leaves to be told, by an event or a pick, whatever that
        calendar last said (`judge_rules`)."""
        judged = self.judge_rules(day, s, live=live)
        return judged.matches, judged.pending

    @staticmethod
    def reaches(s: Settings, matches: list[RuleMatch], ids: set[str]) -> bool:
        """Whether one of the rules `ids` is the first that holds or stands above it (is any rule at all, when none holds)."""
        first = matches[0].rule_id if matches else None
        for rule in s.rules:
            if rule.id in ids:
                return True
            if rule.id == first:
                return False
        return False

    def ahead(self, s: Settings, rule_id: str) -> bool:
        """Whether a decision for `rule_id` is made from calendars and dates alone: no sensor read in that rule nor in any
        enabled rule above it, through their named conditions too."""
        named = named_conditions(s)
        for rule in s.rules:
            if rule.id == rule_id:
                return not reads_sensor(rule, named)
            if rule.enabled and reads_sensor(rule, named):
                return False
        return True

    def scan_open(self, s: Settings, now: datetime | None = None) -> bool:
        now = now or self.ask.now()
        return now < at(now.date(), s.rule_scan_until, self.place.tz())

    def judged_by(self, day: date, s: Settings) -> tuple[str, float | None, tuple]:
        """What a judging of today made now rests on: the day, the calendars' read, and as set up this storyline's rules, the
        site's named conditions and its calendars. Today is judged again only once one of them is new (no store read: the tick
        reads Settings)."""
        return (day.isoformat(), self.calendars.read_at(day), (s.rules, s.named_conditions, s.calendars))

    def template_for(self, day: date, s: Settings) -> Template | None:
        tid = self.decide(day, s, self.ask.plan(day), details=False).template_id
        if not tid:
            return None
        raw = self.store.get(KIND_TEMPLATE, tid)
        return Template(**raw) if raw else None

    def occupancy(self, day: date, s: Settings, plan: DayPlan | None) -> tuple[bool, str]:
        """Is the day occupied, for variant conditions? Forced in the planner > set by the rule that took the
        day (recorded on the plan) > occupied whenever it has a template or chapters of its own. A day with neither is vacant,
        also while the storyline's default runs."""
        if plan and plan.occupied is not None:
            return (True, "forced") if plan.occupied else (False, "forced_off")
        runs = self.decide(day, s, plan if plan is not None else self.ask.plan(day), details=False)
        if runs.kind == "rule":
            return bool(runs.template_id), "rule"
        if runs.kind == "own" or runs.template_id:
            return True, "template"
        return False, "none"
