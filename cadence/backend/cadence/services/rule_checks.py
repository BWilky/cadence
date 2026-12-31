"""The app's checking tools for the template rules: preview a rule, try an event, what is coming. They write and decide nothing."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import date
from typing import TYPE_CHECKING

from ..engine.day.calendars import DAYS_AHEAD, DayRead
from ..engine.day.conditions import ON_THE_DAY
from ..engine.day.decision import by_the_rules
from ..engine.day.rules import match_rule, named_conditions, pick_word, picked, reads_sensor, rule_events, spelt
from ..engine.schedule import add_days
from ..models import Settings, TemplateRule

if TYPE_CHECKING:
    from ..engine.engine import Engine

ANSWERS = {True: "holds", False: "does not hold", None: "cannot tell"}  # a judging's answer, in the Planner's words


async def preview_rule(engine: Engine, rule: TemplateRule, start: date, end: date) -> list[dict]:
    """Days in [start, end] the rule would take on its calendar and date conditions alone (live sensor
    conditions are reported as 'day-of', those read through a named condition too, and so is a day whose calendar
    could not be read; a named condition switched for the date, by hand or by a calendar pick, is judged). Other rules
    are ignored: this previews the rule by itself."""
    s = engine.settings()
    per_day = await engine.calendars.fetch(start, end)
    out: list[dict] = []
    d = start
    while d <= end:
        read = engine.calendars.day_read(d, s, per_day[d.isoformat()])
        facts = engine.conditions.facts(d, s, rule.conditions, read, live=False)
        # The events as read now (`day_read` says why), the picks as last known too.
        ok, why = match_rule(rule, replace(facts, switches=engine.conditions.switches(d, s, facts.named, read, known=True)))
        if ok is not False:
            out.append({"date": d.isoformat(), "why": why, "day_of": ok is None})
        d = add_days(d, 1)
    return out


def rule_reads_sensor(engine: Engine, rule: TemplateRule) -> bool:
    """Whether the rule reads a sensor, directly or through a named condition it uses: the rule preview's `live`."""
    return reads_sensor(rule, named_conditions(engine.settings()))


def _none_paused(s: Settings) -> Settings:
    """The settings with every rule on: what the two checking tools judge, so that a paused rule can be checked first."""
    return s.model_copy(update={"rules": [r.model_copy(update={"enabled": True}) for r in s.rules]})


def try_event(
    engine: Engine, title: str, day: date, *, location: str = "", description: str = "", calendar: str | None = None, all_day: bool = True
) -> dict:
    """What the rules as saved make of an event: each judged on a `day` with that event alone, on `calendar` or on every one
    set up, with no switch in the app and no sensor read. A paused rule is judged as if it were on, and never wins. `pick`:
    what the title switches as a calendar pick (None when it is none); it is an event for the rules all the same. `counts`:
    whether it counts for the rule as one (`rules.rule_events`), whatever the rule's other conditions say. Nothing is
    decided, stored or sent."""
    s = engine.settings()
    named, names = named_conditions(s), {tid: t.name for tid, t in engine.templates().items()}
    event = {"summary": title, "all_day": all_day, "location": location, "description": description}
    said = {cal: [{**event, "calendar": cal}] if calendar in (None, cal) else [] for cal in s.calendars}
    with engine.calendars.without_asking():
        judged = engine.decision.judge_rules(day, _none_paused(s), live=False, hand={}, names=False, read=DayRead(said, said))
    word, switched = pick_word(title), picked(named, engine.conditions.pick_titles(said, s))
    answers = {**{m.rule_id: True for m in judged.matches}, **{m.rule_id: None for m in judged.pending}}
    rules = []
    for r in s.rules:
        ok = answers.get(r.id, False)
        why = ON_THE_DAY if ok is None and reads_sensor(r, named) else judged.whys[r.id]
        told = {"answer": ANSWERS[ok], "why": why, "counts": bool(rule_events(r, said, named))}
        rules.append({"id": r.id, "name": r.name, "enabled": r.enabled, "template": names.get(r.template_id), **told})
    on = {r.id for r in s.rules if r.enabled}
    runs = by_the_rules(s, judged._replace(matches=[m for m in judged.matches if m.rule_id in on]))
    switches = [{"id": n.id, "name": n.name, "on": switched[n.id].on} for n in s.named_conditions if n.id in switched]
    return {
        "date": day.isoformat(),
        "pick": {"word": spelt(word, s.named_conditions), "switches": switches} if word is not None else None,
        "rules": rules,
        "winner": runs.rule_id,
        "runs": names.get(runs.template_id),
    }


def coming_matches(engine: Engine) -> dict:
    """What each rule made of the calendars, from today to the last of the coming days: the events that count for it
    (`rules.rule_events`) on the days it does not fail, and whether it has the day (`takes`: `decision.decide`); the days it has
    through a calendar pick, with no event that counts for it (`by_pick`: a condition it uses goes by the pick); and every
    calendar pick with what it switched. A paused rule is judged as if it were on; it takes no day to come, but has today when
    it took it before it was paused. The days are those of `calendars.day_read`, a calendar that cannot be read as it last said
    (`as_last_known` on what comes from there); `unread`: the calendars of which nothing is known for one of the days. No
    sensor is read, no calendar asked for, now or by the next tick, and nothing is stored."""
    s = engine.settings()
    named, tried = named_conditions(s), _none_paused(s)
    today = engine.now().date()
    days = [add_days(today, n) for n in range(DAYS_AHEAD + 1)]
    events: dict[str, list[dict]] = {r.id: [] for r in s.rules}
    by_pick: dict[str, list[str]] = {r.id: [] for r in s.rules}
    picks: list[dict] = []
    unread: set[str] = set()
    with engine.calendars.without_asking():
        for d in days:
            iso, read = d.isoformat(), engine.calendars.day_read(d, s)
            unread |= engine.calendars.unread(read.known or {}, s)
            kept = {cal: {"as_last_known": True} for cal in engine.calendars.unread(read.now or {}, s)}
            known = DayRead(read.known, read.known)
            judged = engine.decision.judge_rules(d, tried, live=False, names=False, read=known)
            stands = {m.rule_id for m in (*judged.matches, *judged.pending)}
            has_day = engine.decision.decide(d, s, engine.plan(d), details=False).rule_id
            on_day = engine.calendars.events(known, s, [])
            day_picks = _picks_on(engine, d, engine.conditions.pick_titles(read.known, s), s)
            goes_by = {x["id"] for p in day_picks for x in p["switches"] if x["used"]}  # the conditions that go by a pick
            for r in (r for r in s.rules if r.id in stands):
                found = rule_events(r, on_day, named)
                if r.id == has_day and not found and any(c.kind == "named" and c.condition_id in goes_by for c in r.conditions):
                    by_pick[r.id].append(iso)
                for ev in found:
                    entry = {"date": iso, "calendar": ev["calendar"], "title": ev["summary"], "all_day": ev["all_day"], "takes": r.id == has_day}
                    events[r.id].append({**entry, **kept.get(ev["calendar"], {})})
            picks += [{"date": iso, **p, **kept.get(p["calendar"], {})} for p in day_picks]
    return {
        "from": days[0].isoformat(),
        "to": days[-1].isoformat(),
        "unread": [cal for cal in s.calendars if cal in unread],
        "rules": [{"id": r.id, "name": r.name, "enabled": r.enabled, "events": events[r.id], "by_pick": by_pick[r.id]} for r in s.rules],
        "picks": picks,
    }


def _picks_on(engine: Engine, day: date, titles: Mapping[str, list[str] | None], s: Settings) -> list[dict]:
    """Every calendar pick among a day's titles (`conditions.pick_titles`), one twice on a calendar said once, with each condition it
    switches and whether that goes by it (`conditions.day_picks`). One whose word no condition has switches nothing, and is there."""
    hand = engine.conditions.by_hand(day, named_conditions(s))
    of = [(n, engine.conditions.day_picks(n, titles, hand.get(n.id))) for n in s.named_conditions]
    out: list[dict] = []
    for calendar, listed in titles.items():
        for title in dict.fromkeys(listed or []):
            word = pick_word(title)
            if word is None:
                continue
            switches = []
            for n, picks in of:
                pick = next((p for p in picks if (p.calendar, p.title) == (calendar, title)), None)  # (of two alike, the first is gone by)
                if pick is not None:
                    switches.append({"id": n.id, "name": n.name, "on": pick.on, "used": pick.used})
            out.append({"calendar": calendar, "title": title, "word": spelt(word, s.named_conditions), "switches": switches})
    return out
