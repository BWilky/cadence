"""Today given to one of the rules, and judged again when the calendars, the rules or a switch by hand change."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from functools import partial
from typing import Any

from ...ha.client import HAClient
from ...models import DayPlan, ResolvedChapter, RuleMatch, Settings, TemplateDecision
from ...store import KIND_PLAN, Store
from ...storylines import StorylineStore
from ..place import Place
from ..rules import named_conditions, rules_read_calendar
from ..schedule import add_days, at, lets_run
from ..ties import Asks, Tells
from ..today import Moment
from .calendars import LAST_KNOWN, CalendarReader
from .conditions import DayConditions
from .decision import DayDecision, Judging
from .defaults import DayDefaults
from .plan_edits import apply_extras, take_back
from .rows import DayRows


class RulesToday:
    def __init__(
        self,
        stored: dict,
        ha: HAClient,
        store: Store | StorylineStore,
        ask: Asks,
        tell: Tells,
        place: Place,
        *,
        calendars: CalendarReader,
        conditions: DayConditions,
        decision: DayDecision,
        defaults: DayDefaults,
        rows: DayRows,
        save_plan: Callable[[DayPlan], None],
    ) -> None:
        """`stored`: the runtime record as the start found it."""
        self.ha = ha
        self.store = store
        self.ask = ask
        self.tell = tell
        self.place = place
        self.calendars = calendars
        self.conditions = conditions
        self.decision = decision
        self.defaults = defaults
        self.rows = rows
        self.save_plan = save_plan
        # Today's switches by hand as this storyline last judged its day with them (`switch_step`): a change to one its
        # rules use judges the day again. Kept in the runtime record while it holds a switch (`_hand_kept`), so a switch not
        # yet judged is still judged after a restart; with none kept, nothing was seen switched.
        self.hand_seen: tuple[str, dict[str, bool]] | None = self._read_hand_seen(stored.get("hand_seen"))
        self.hand_saved = self._hand_kept()  # what the runtime record holds of it
        # The last date that needs no late judging (`_rules_for_today`): judged on the calendars while it was open, taken by a rule,
        # or in a person's hand. None: nothing is known of the days before. Kept in the runtime record while a rule of this
        # storyline reads a calendar, so that a restart after "decide by" tells a day that was judged from one that was missed.
        self.judged_on: str | None = self._read_date(stored.get("judged_on"))
        self.judged_saved = self.judged_on  # what the runtime record holds of it
        # What today's decision was last judged on (`DayDecision.judged_by`): judged again only when some of it is new
        # (`judge_again`). In memory: after a restart the first tick judges it once more.
        self.judged: tuple[str, float | None, tuple] | None = None
        # What today's decision dropped by the Planner's Reset had set (`planner.reset_day`): the scan's next decision for that day
        # takes it back first (`scan`). In memory only.
        self.reset_set: tuple[str, dict] | None = None

    def scan(self, moment: Moment) -> bool:
        """Day-of rule check. When the building's place is known and today's rules give the day, which no rule has yet, to one
        (`_rules_for_today`), record the decision on the day plan, with whether it was made from calendars and dates alone
        (`ahead`) and as last known, and apply the rule's extras, recording what they set (`set`). Home Assistant need not be
        connected, as before: while it is not, no calendar is taken as read, nor as it last read (a rule above that is left to be
        told by one holds the day), and the sensors read as they last did. Returns True when a rule took the day."""
        day, s = moment.day, moment.s
        plan = self.ask.plan(day)
        if not self.place.known():
            return False  # the clock may not be the building's yet
        judged = self._rules_for_today(moment, plan)
        if judged is None or judged.held or not judged.matches:
            return False
        matches = judged.matches
        m, others = matches[0], [x.rule_name for x in matches[1:]]
        plan = plan or DayPlan(date=day.isoformat())
        dropped, self.reset_set = self.reset_set, None
        if dropped is not None and dropped[0] == plan.date:
            take_back(plan, dropped[1])  # what a decision dropped by a Reset set: the new decision sets its own
        self._decide_by(moment, judged, plan)
        self.store.put(KIND_PLAN, plan.date, plan.model_dump())
        self.judged = self.decision.judged_by(day, s)  # judged again only on newer answers or rules
        detail = {"date": plan.date, "rule": m.rule_id, "template": m.template_id, "why": m.why, "also_matched": others}
        tname = self.defaults.day_called(m.template_name or m.template_id or None, s).bare
        self.tell.log(
            "info", "rule", f"'{m.rule_name}' takes {plan.date}: {tname} ({m.why})" + (f", {LAST_KNOWN}" if judged.last_known else ""), detail
        )
        if others:
            self.tell.log("warning", "rule", f"{plan.date}: {len(matches)} rules matched; '{m.rule_name}' wins. Also: {', '.join(others)}", detail)
        return True

    def _rules_for_today(self, moment: Moment, plan: DayPlan | None) -> Judging | None:
        """Today's rules judged, for a day that is still to be given to one; None when it is not: a rule has it, a person has it
        in hand (own chapters, a template chosen), or its time has passed.

        While the day is open it is judged on every tick (`decision.judge_day`). While Home Assistant is not connected it waits where a
        calendar rule stands above: nothing can be sent, and the first connected tick asks for the calendars.

        Once "decide by" has passed it is judged once more, on the first connected tick, when nobody could judge it while it was
        open (the calendars not read, Home Assistant away, Cadence stopped). Only calendars and dates count then: a sensor can
        no longer take today. `judged_on`, set here alone, tells such a day: an earlier date. Never when nothing is known of the
        days before, nor for a storyline that leaves its days no open time, nor for one whose rules read no calendar."""
        day, s, now = moment.day, moment.s, moment.now
        if not s.rules:
            return None
        iso, before, judged = day.isoformat(), self.judged_on, None
        reads, connected, is_open = rules_read_calendar(s), self.ha.connected.is_set(), self.decision.scan_open(s, now)
        if plan is not None and (plan.decision or plan.chapters is not None or plan.template_id):
            done = is_open or plan.decision is not None
        elif is_open:
            judged = self.decision.judge_day(day, s, live=True)
            done = connected and not judged.last_known and not self.decision.reaches(s, judged.matches, judged.waits)  # no calendar is waited for
        else:
            done = connected
            if reads and connected and before is not None and before < iso and self.decision.scan_open(s, at(day, "00:00", self.place.tz())):
                judged = self.decision.judge_day(day, s, live=False)
        if reads and done:
            self.judged_on = iso
        return judged

    def _decide_by(self, moment: Moment, judged: Judging, plan: DayPlan) -> None:
        """Put on the day what a judging gives it: the first rule's decision, and what that rule sets beside its template. The
        caller saves the plan."""
        m, s = judged.matches[0], moment.s
        plan.decision = TemplateDecision(
            template_id=m.template_id,
            rule_id=m.rule_id,
            rule_name=m.rule_name,
            why=m.why,
            at=moment.now.isoformat(),
            matched=[x.rule_id for x in judged.matches],
            ahead=self.decision.ahead(s, m.rule_id),
            last_known=judged.last_known,
        )
        plan.decision.set = apply_extras(plan, next(r for r in s.rules if r.id == m.rule_id))

    def take(self, day: date, s: Settings, hand: dict[str, bool] | None = None) -> Judging:
        """Today's rules judged live (`decision.judge_day`), for a day that is judged again."""
        return self.decision.judge_day(day, s, live=True, hand=hand)

    def note_reset(self, value: tuple[str, dict]) -> None:
        """What today's decision dropped by a Reset had set, by its date (`reset_set`)."""
        self.reset_set = value

    def switch_step(self, moment: Moment, when: str | None = None) -> str | None:
        """Rule 15: a named condition an enabled rule of this storyline uses, switched on or off by hand for today (or put back
        to its own rules) since the day was last judged with its switches, judges today's day again by the switch's own
        effect (`_judge_switch`): also after "decide by", also a decision that read a sensor, and also a day no rule
        has taken. It waits (it is not taken as seen) while Home Assistant has not said where the building is, is not
        connected, or a rule above the one that would win cannot tell, and is tried on each tick until it can be judged;
        what was seen is kept across a restart (`_hand_kept`). A change only to conditions no enabled rule uses is taken as
        seen. A day's switches are new to it until it is judged with them: one set days ahead, or seen only on another day,
        is judged like one made today (the scan's first decision counts it, and a day held past "decide by" judges it once
        it can tell). Returns how the day's template changes, as `judge_again` does."""
        day, s = moment.day, moment.s
        named = named_conditions(s)
        if not named:
            return None  # nothing can be switched: the switches are never read
        iso, hand = day.isoformat(), self.conditions.by_hand(day, named)
        seen = self.hand_seen
        if seen is not None and seen[0] != iso and not hand:
            self._see_hand(iso, hand)
            return None
        # None seen (none kept), or only another day's: whatever is switched today is new to this storyline.
        was = seen[1] if seen is not None and seen[0] == iso else {}
        if was == hand:
            self.hand_seen = (iso, hand)
            return None
        used = {c.condition_id for r in s.rules if r.enabled for c in r.conditions if c.kind == "named"}
        if not {cid for cid in set(was) | set(hand) if was.get(cid) != hand.get(cid)} & used:
            self._see_hand(iso, hand)
            return None
        return self._judge_switch(moment, when, hand, was)

    def _judge_switch(self, moment: Moment, when: str | None, hand: dict[str, bool], was: dict[str, bool]) -> str | None:
        """Today judged for its switches by hand, now `hand`, changed from `was`, the ones this storyline last judged it with
        (`switch_step`). A person did it, so the switch is judged by its own effect whatever the decision and the time: the
        day is judged twice with everything else as it is now, once with `was` and once with `hand`, and only when the two
        winners differ (rule, template or what the rule sets beside it) does the new one come in (`_replace_decision`): the
        day is then brought up to date with everything as it is now. Otherwise nothing is said; and a decision made as last
        known is one like any other only when it took the switch to make it certain: a day that was so without it, by a
        calendar that has answered since the day was fixed, keeps its words. Also after "decide by", also a decision that read
        a sensor, and also a day with no decision. Before "decide by" a day no rule has taken is left to the ordinary scan
        (`scan`), which makes a first decision at once, as for a calendar; while that scan is held the switch is not
        taken as seen, so a day still held at "decide by" judges it by its own effect. A day planned by hand is never touched,
        and its switches are left unjudged: putting it back to automatic judges them (`TemplateChange.ask`). Once judged they are
        taken as seen; while the switch cannot be judged now (a rule above the winner cannot tell with the new switches: once
        "decide by" has passed, what a calendar not read last said does not tell it; the place not known, not connected) they
        are not, and the next tick tries again. Returns as `judge_again` does."""
        day, s, now = moment.day, moment.s, moment.now
        if not self.place.known() or not self.ha.connected.is_set():
            return None
        plan, iso, is_open = self.ask.plan(day), day.isoformat(), self.decision.scan_open(s, now)
        dec = plan.decision if plan else None
        if plan is not None and (plan.chapters is not None or plan.template_id):
            return None
        if dec is None and is_open:
            if not self.take(day, s).held:
                self._see_hand(iso, hand)
            return None  # a first decision: the scan takes the day, at once; held, the switch waits unseen
        before, after = self.take(day, s, was), self.take(day, s)

        def told(judged: Judging) -> bool:
            return not judged.held and (is_open or not judged.last_known)

        if not told(after):
            return None
        self._see_hand(iso, hand)
        same = told(before) and self._winner(before.matches, s) == self._winner(after.matches, s)
        if self._as_decided(dec, after.first, s, plan):
            if not after.last_known and (before.last_known or not same):
                self._no_longer_last_known(plan)
            return None  # the day already runs what the switch gives it
        if same:
            return None  # the switch changes no winner: nothing else gets in through it
        return self._replace_decision(moment, when, plan, after)

    def judge_again(self, moment: Moment, when: str | None = None) -> str | None:
        """Today's decision, when it may still change (`TemplateDecision.may_change`), judged again until the "decide by" time
        (`decision.scan_open`, the meaning `scan` gives it): each time the calendars have been read since it was last judged,
        and when this storyline's rules, the site's named conditions or its calendars were saved changed since
        (`decision.judged_by`), on any site and also while no calendar can be read. The same rule winning as it decided
        (`_as_decided`: its template and what it sets beside it unedited) changes nothing, and nothing is said; judged on what
        is read, it is no longer as last known. Another rule winning, none, or the same rule edited, replaces the decision
        (`_replace_decision`). While a rule above the one that would win cannot tell, the decision stays: also with what the
        calendars not read last said, which does not count for a decision that read a sensor (it is settled, but for the read
        that was missing: judged on that too, it would follow its sensor at every read). Never a day with a template chosen or
        chapters of its own, never before the building's place is known nor while Home Assistant is not connected.
        Returns how the day's template changes (`_replace_decision`), None when it stays."""
        day, s, now = moment.day, moment.s, moment.now
        if not self.place.known() or not self.ha.connected.is_set() or not self.decision.scan_open(s, now):
            return None
        plan = self.ask.plan(day)
        dec = plan.decision if plan else None
        if dec is None or not dec.may_change or plan.chapters is not None or plan.template_id:
            return None
        was, self.judged = self.judged, self.decision.judged_by(day, s)
        if self.judged == was:
            return None  # the same answers and the same rules are never judged twice
        edited = was is not None and was[2] != self.judged[2]
        if s.calendars and self.calendars.day_read(day, s).now is None and not edited:
            return None  # the calendars not read yet: judged on their answers once they are, or once the rules are saved changed
        judged = self.take(day, s)
        if judged.held or (judged.last_known and not dec.ahead):
            return None
        if self._as_decided(dec, judged.first, s, plan):
            if not judged.last_known:
                self._no_longer_last_known(plan)
            return None  # the same rule, unedited: nothing to change
        return self._replace_decision(moment, when, plan, judged)

    @staticmethod
    def _as_decided(dec: TemplateDecision | None, new: RuleMatch | None, s: Settings, plan: DayPlan | None) -> bool:
        """Whether the rule that wins now gives the day what its stored decision gave it: the same rule, its template, and
        what the rule sets beside it (occupied, its note) as the decision recorded it (`set`) against the rule as it
        now stands. A field the decision did not set differs only when the rule now sets it and the day leaves it free (as
        `apply_extras` would write it); a field it set and a person changed since is not the rule's edit. No rule and no
        decision are the same."""
        if dec is None or new is None or plan is None:
            return dec is None and new is None
        rule = next((r for r in s.rules if r.id == new.rule_id), None)
        if rule is None or (new.rule_id, new.template_id) != (dec.rule_id, dec.template_id):
            return False
        note = rule.note.strip()
        sets = (
            ("occupied", rule.set_occupied, plan.occupied is None),
            ("note", note or None, note not in plan.notes),
        )
        return all(dec.set[key] == wants if key in dec.set else wants is None or not free for key, wants, free in sets)

    def _winner(self, matches: list[RuleMatch], s: Settings) -> tuple | None:
        """What a judging gives the day: the winning rule, its template and what it sets beside it; None for no rule."""
        if not matches:
            return None
        m = matches[0]
        rule = next((r for r in s.rules if r.id == m.rule_id), None)
        extras = (rule.set_occupied, rule.note.strip()) if rule else None
        return (m.rule_id, m.template_id, extras)

    def _replace_decision(self, moment: Moment, when: str | None, plan: DayPlan | None, judged: Judging) -> str | None:
        """Today brought up to date with a judging that gives it something else than it has: what the old rule set is taken
        back where the day still holds it (`take_back`), the new rule's decision and extras are recorded, or no decision when
        no rule holds, and one Activity line says so and how the new template comes in.
        Returns how the day's template changes, as a template changed by hand does: from its next chapter today, or at once
        ("now") when it has none still to start today; `when` is how a person asked for it, when one did. None when the
        template stays."""
        day, s = moment.day, moment.s
        self.judged = self.decision.judged_by(day, s)
        plan = plan or DayPlan(date=day.isoformat())
        dec, new = plan.decision, judged.first
        was_tid = dec.template_id if dec else s.default_template_id
        was_by = dec.rule_name if dec else "the default"
        if dec is not None:
            take_back(plan, dec.set)
        if new is None:
            plan.decision = None
            now_tid, by, why = s.default_template_id, "the default", judged.whys.get(dec.rule_id) or "no rule takes the day"
        else:
            self._decide_by(moment, judged, plan)
            now_tid, by, why = new.template_id, new.rule_name, new.why
        self.save_plan(plan)
        changes = now_tid != was_tid
        if changes and when is None:
            when = "next_chapter" if self._still_to_start(moment) else "now"
        name = partial(self.defaults.name_in, self.ask.templates(), s)
        detail = {
            "date": plan.date,
            "rule": new.rule_id if new else None,
            "template": now_tid,
            "was_rule": dec.rule_id if dec else None,
            "was_template": was_tid,
            "why": why,
            "when": when if changes else None,
        }
        comes = {"now": ", at once", "next_chapter": ", from the next chapter"}.get(when or "", "") if changes else ""
        line = f"{plan.date}: now {name(now_tid)} ({by}), was {name(was_tid)} ({was_by}): {why}{comes}"
        self.tell.log("info", "rule", line + (f", {LAST_KNOWN}" if judged.last_known else ""), detail)
        return when if changes else None

    def _no_longer_last_known(self, plan: DayPlan | None) -> None:
        """A decision made as last known that a judging now bears out is one like any other: saved, and nothing said."""
        if plan is not None and plan.decision is not None and plan.decision.last_known:
            plan.decision.last_known = False
            self.save_plan(plan)

    def _still_to_start(self, moment: Moment) -> bool:
        """Whether the day's template, as it resolves now, has a chapter still to start today: one that has not started (a
        chapter waiting for its condition counts, and so does one marked after midnight when tomorrow lets it run, `lets_run`:
        tomorrow is resolved only for such a row, on this path where a decision is being replaced)."""
        day, s, now = moment.day, moment.s, moment.now
        after: list[ResolvedChapter] | None = None
        for r in self.rows.resolve(day, s)[2]:
            if not r.enabled or not ((r.start is None and r.pending_condition) or datetime.fromisoformat(r.start or r.nominal) > now):
                continue
            if r.tail:
                if after is None:
                    after = self.rows.resolve(add_days(day, 1), s, live=True)[2]
                if not lets_run(r, after):
                    continue
            return True
        return False

    def _see_hand(self, iso: str, hand: dict[str, bool]) -> None:
        """Remember today's switches as this storyline has judged its day with them; the runtime record is written when what
        it keeps of them changes."""
        self.hand_seen = (iso, dict(hand))
        if self._hand_kept() != self.hand_saved:
            self.tell.save()

    def _hand_kept(self) -> list | None:
        """What the runtime record keeps of the switches seen: only while they hold a switch, so a site that never switched
        anything writes no more than before. None is read back as nothing seen switched."""
        seen = self.hand_seen
        return [seen[0], dict(seen[1])] if seen and seen[1] else None

    @staticmethod
    def _read_hand_seen(raw: Any) -> tuple[str, dict[str, bool]] | None:
        """What the runtime record kept of the switches seen (`[date, {condition id: bool}]`), or None when it kept none or
        not that."""
        if isinstance(raw, list) and len(raw) == 2 and isinstance(raw[0], str) and isinstance(raw[1], dict):
            return raw[0], {k: v for k, v in raw[1].items() if isinstance(k, str) and isinstance(v, bool)}
        return None

    def kept_switches(self) -> dict:
        """The switches seen, for the runtime record that is being written (nothing seen switched: no key, as before)."""
        self.hand_saved = self._hand_kept()
        return {"hand_seen": self.hand_saved} if self.hand_saved else {}

    def keep_judged_on(self, s: Settings) -> None:
        """At the end of a tick: the last date judged is written when it is new; none is kept for a storyline whose rules read no
        calendar."""
        if not rules_read_calendar(s):
            self.judged_on = None
        if self.judged_on != self.judged_saved:
            self.tell.save()

    def kept_judged_on(self) -> dict:
        """The last date judged, for the runtime record that is being written (no rule reads a calendar: no key, as before)."""
        self.judged_saved = self.judged_on
        return {"judged_on": self.judged_on} if self.judged_on else {}

    @staticmethod
    def _read_date(raw: Any) -> str | None:
        """A date the runtime record kept, or None when it kept none or not that."""
        try:
            return raw if isinstance(raw, str) and date.fromisoformat(raw).isoformat() == raw else None
        except ValueError:
            return None
