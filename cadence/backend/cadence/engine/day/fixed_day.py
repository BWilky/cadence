"""A day that is fixed ("decide by" has passed), held against what the calendars would now give it: said, and nothing more."""

from __future__ import annotations

from typing import Any

from ...ha.client import HAClient
from ...models import DayPlan
from ..place import Place
from ..rules import named_conditions, rules_read_calendar
from ..ties import Asks, Tells
from ..today import Moment
from .conditions import DayConditions
from .decision import DayDecision, by_the_rules
from .defaults import DayDefaults


class FixedDay:
    def __init__(
        self, stored: Any, ha: HAClient, ask: Asks, tell: Tells, place: Place, conditions: DayConditions, decision: DayDecision, defaults: DayDefaults
    ) -> None:
        self.ha = ha
        self.ask = ask
        self.tell = tell
        self.place = place
        self.conditions = conditions
        self.decision = decision
        self.defaults = defaults
        # What today, once it is fixed, says of the calendar (`compare`): (its date, the text). None: nothing to say.
        # Kept in the runtime record while there is one, so a restart neither loses it nor says it again.
        self.says: tuple[str, str] | None = self._read_says(stored)
        # What it was last compared on, compared again only when some of it is new. In memory only.
        self.compared: tuple | None = None

    def compare(self, moment: Moment, plan: DayPlan | None) -> None:
        """Today, once "decide by" has passed, held against what the calendar and the rules would now give it: when that is
        another template, the Planner's today says so (`DayView.calendar_says`) and Activity says it once. It decides,
        changes and sends nothing.

        What they give is the first rule that holds with the sensors not read (a sensor rule can no longer take today), else
        the default. What stands is the decision's template, or the default on a day no rule took. The same template by
        another rule changes no light, so nothing is said. Compared only when something is new since it last was: the
        calendars' read, the rules, named conditions and calendars as set up, what stands, the app's switches for the day, or the
        storyline's default beneath every day, which the text names where no template is given.
        While a rule above the one that holds waits on a calendar not read (all are unread once the last read has run out),
        and while Home Assistant is not connected, the text stays as it is. What a calendar last said, which decides an open day,
        tells nothing here; a pick it held only keeps a condition it would switch otherwise from being told (`decision.judge_rules`). A
        day planned by hand and a decision that read a sensor, which the calendar alone cannot be held against, say nothing; so
        does a day that is open again, and a storyline none of whose rules reads a calendar. The text goes with its date.

        `plan`: the day's plan as this tick read it. With it, and with no template read before there is a name to write, a
        day whose calendar agrees with it costs no store read."""
        day, s, now = moment.day, moment.s, moment.now
        if not self.place.known():
            return  # the date may not be the building's yet
        iso = day.isoformat()
        fixed = not self.decision.scan_open(s, now) and rules_read_calendar(s)
        if not fixed or (self.says is not None and self.says[0] != iso):
            self._say(iso, "")
        if not fixed or not self.ha.connected.is_set():
            return
        dec = plan.decision if plan else None
        if (plan is not None and (plan.chapters is not None or plan.template_id)) or (dec is not None and not dec.ahead):
            self.compared = None  # given back to its rules, it is compared again
            self._say(iso, "")
            return
        hand = self.conditions.by_hand(day, named_conditions(s))
        new = (*self.decision.judged_by(day, s), s.default_template_id, s.default_chapter, dec, hand)
        if self.compared == new:
            return
        self.compared = new
        judged = self.decision.judge_rules(day, s, live=False, names=False)
        if judged.held:
            return  # (also when the last read has run out: a rule that is left to be told by a calendar waits then)
        gives = by_the_rules(s, judged)
        stands = dec.template_id if dec else s.default_template_id
        if gives.template_id == stands:
            self._say(iso, "")
            return
        by = "the default" if gives.rule_id is None else gives.rule_name
        name = self.defaults.name_in(self.ask.templates(), s, gives.template_id)
        text = f"the calendar and the rules now give {name} ({by}); today stays as decided"
        self._say(iso, text, {"date": iso, "rule": gives.rule_id, "template": gives.template_id, "stands": stands})

    def _say(self, iso: str, text: str, detail: dict | None = None) -> None:
        """Keep what the fixed day says of the calendar ("": nothing), and say it in Activity when it becomes another text."""
        says = (iso, text) if text else None
        if says == self.says:
            return
        self.says = says
        self.tell.save()
        if says is not None:
            self.tell.log("warning", "rule", f"{iso}: {text}", detail)

    @staticmethod
    def _read_says(raw: Any) -> tuple[str, str] | None:
        """What the runtime record kept of it (`[date, text]`), or None when it kept none or not that."""
        if isinstance(raw, list) and len(raw) == 2 and all(isinstance(x, str) for x in raw):
            return raw[0], raw[1]
        return None

    def kept_words(self) -> dict:
        """What a fixed day says of the calendar, for the runtime record (nothing to say: no key, as before)."""
        return {"calendar_says": list(self.says)} if self.says else {}
