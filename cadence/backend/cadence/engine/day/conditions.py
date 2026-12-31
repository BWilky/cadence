"""A day's named conditions: switched in the app or by a calendar pick, and judged."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date

from ...ha.client import HAClient
from ...models import DayPick, NamedCondition, RuleCondition, Settings
from ...storylines import SwitchedByHand
from ..rules import DayFacts, Switch, condition_picks, eval_condition, named_conditions, picked, reads_sensor, winning_pick, with_named
from ..sensors import Sensors
from .calendars import CalendarReader, Calendars, DayRead

# Why a named condition that reads a sensor cannot be told on a day other than today (the Planner's days).
ON_THE_DAY = "it reads a sensor, so it can only be told on the day"


class DayConditions:
    def __init__(self, ha: HAClient, switched: SwitchedByHand, sensors: Sensors, calendars: CalendarReader) -> None:
        self.ha = ha
        self.switched = switched  # what is switched in the app, by date: the site's
        self.sensors = sensors
        self.calendars = calendars

    def by_hand(self, day: date, named: dict[str, NamedCondition]) -> dict[str, bool]:
        """The site's named conditions switched on or off by hand, in the app, for `day`, by id: a person's switches alone. What
        judges a condition takes `switches`. One that no longer exists (not in `named`) is left out. A site with no named
        condition never reads the switches."""
        if not named:
            return {}
        return {cid: v for cid, v in self.switched.on(day.isoformat()).items() if cid in named}

    @staticmethod
    def pick_titles(read: Calendars, s: Settings) -> dict[str, list[str] | None]:
        """The titles of a day's events by calendar set up, for the calendar picks among them; None for one that was not read.
        For `switches`, and for showing the picks (`day_views`, `try_event`, `coming_matches`): nothing else judges by them."""
        said = {cal: (read or {}).get(cal) for cal in s.calendars}
        return {cal: None if evs is None else [ev["summary"] for ev in evs] for cal, evs in said.items()}

    def switches(
        self, day: date, s: Settings, named: dict[str, NamedCondition], read: DayRead, app: Mapping[str, bool] | None = None, *, known: bool = False
    ) -> dict[str, bool | Switch]:
        """What switches the site's named conditions for `day`, by id: what every call that judges one takes. The calendar
        picks on what was read now, or with `known` on that and what the calendars not read last said (as `calendars.events`), and over them
        the app's switches (a plain bool): `app`, or the day's own. On what was read now, what a calendar not read last said is
        looked at too (`read.last`): where it would switch a condition otherwise than what was read does (on, off or not at all),
        the condition cannot be told, whatever its own conditions say (`picked`). A pick is part of what the calendar says, as an
        event is, never a person's switch: `RulesToday.switch_step` and what it keeps as seen read `by_hand`."""
        if app is None:
            app = self.by_hand(day, named)
        picks = picked(named, self.pick_titles(read.known if known else read.now, s), self.pick_titles(read.last, s))
        return {**picks, **{cid: on for cid, on in app.items() if cid in named}}

    def facts(
        self,
        day: date,
        s: Settings,
        conds: Iterable[RuleCondition],
        read: DayRead,
        *,
        live: bool,
        hand: Mapping[str, bool] | None = None,
        known: bool = False,
    ) -> DayFacts:
        """What `conds` are judged on for `day`: the one place it is put together, for the rules, the looks, the music and what is
        reported. The calendars, events and picks alike, as `read` has them now, or with `known` as they last said too. `live`: the
        sensors as they are. `hand`: other switches in the app than the day's own."""
        named = named_conditions(s)
        return DayFacts(
            day=day,
            events=self.calendars.events(read, s, with_named(conds, named), known=known),
            sensor=(lambda ref: self.sensors.state(ref, s)) if live else None,
            numeric=self.ha.numeric if live else None,
            named=named,
            switches=self.switches(day, s, named, read, hand, known=known),
        )

    def judge_all(self, day: date, s: Settings, read: DayRead, *, live: bool) -> list[tuple[NamedCondition, bool | None, str, bool | None]]:
        """Each of the site's named conditions judged for `day` with what is known now, in the site's order: (condition,
        answer, why, switched by hand for the date or None). The calendars, events and picks alike, as `read` has them
        (`calendars.day_read`), one that cannot be read as it last said (no call, and no wish left to ask again: what is reported asks for
        nothing); today (`live`) in the one read the tick judges with (`connected_only`), so that none can tell while Home
        Assistant is away. The switches for the date, and the sensors only when `live`. Not live, one that reads a sensor cannot be
        told: the why says it is told on the day, or names a calendar it reads (for a pick too) that could not be read, which is
        what can be put right. A site with no named condition reads nothing."""
        if not s.named_conditions:
            return []
        hand = self.by_hand(day, named_conditions(s))
        refs = [RuleCondition(kind="named", condition_id=n.id) for n in s.named_conditions]
        with self.calendars.without_asking():
            facts = self.facts(day, s, refs, read, live=live, hand=hand, known=True)
        out: list[tuple[NamedCondition, bool | None, str, bool | None]] = []
        for n, ref in zip(s.named_conditions, refs, strict=True):
            ok, why = eval_condition(ref, facts)
            if ok is None and not live and n.id not in hand:
                calendars = (eval_condition(c, facts) for c in n.conditions if c.kind == "calendar")
                switch = facts.switches.get(n.id)  # a `Switch` here names the calendar that could hold a pick: one with no read that counts
                unread = next((w for o, w in calendars if o is None), switch.by if isinstance(switch, Switch) else None)
                if unread is not None:
                    why = unread
                elif reads_sensor(ref, facts.named) and not any(c.kind == "named" for c in n.conditions):
                    why = ON_THE_DAY
            out.append((n, ok, why, hand.get(n.id)))
        return out

    @staticmethod
    def day_picks(cond: NamedCondition, titles: Mapping[str, list[str] | None], by_hand: bool | None) -> list[DayPick]:
        """The calendar picks for a condition on one day (`titles`: `pick_titles`), each with whether the condition goes by it:
        none while it is switched in the app (`by_hand`)."""
        picks = condition_picks(cond, titles)
        goes_by = winning_pick(picks) if by_hand is None else None
        return [DayPick(on=p.on, title=p.title, calendar=p.calendar, used=p is goes_by) for p in picks]
