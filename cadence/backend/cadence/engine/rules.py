"""Template rules: decide which template a day runs from its calendar, the date and live sensors.

Pure functions. The engine supplies the day's calendar events and two callbacks for live sensor
state, so the same code answers "what would this rule do on June 14?" in the planner and "does it
apply right now?" in the engine tick.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from datetime import date

from ..models import NamedCondition, RuleCondition, TemplateRule

SensorState = Callable[[str], str | None]  # entity or group:<id> -> "on" / "off" / None
Numeric = Callable[[str], float | None]
# What a calendar condition is given for one day: a list (every calendar was read), None (none was read), or, per calendar,
# {calendar id: its events, or None when that calendar was not read}. A calendar the condition lists that is not a key is not read.
Events = list[dict] | Mapping[str, list[dict] | None] | None


def _parse(spec: str) -> tuple[int | None, int, int]:
    """'2026-06-01' -> (2026, 6, 1); '06-01' -> (None, 6, 1)."""
    parts = spec.split("-")
    if len(parts) == 3:
        return int(parts[0]), int(parts[1]), int(parts[2])
    return None, int(parts[0]), int(parts[1])


def in_window(day: date, start: str | None, end: str | None) -> bool:
    """Inclusive date window. Either bound may be absolute (YYYY-MM-DD) or recurring (MM-DD).
    A recurring window whose end is before its start wraps the new year (Nov 15 – Feb 10)."""
    if not start and not end:
        return True
    md = (day.month, day.day)
    s = _parse(start) if start else None
    e = _parse(end) if end else None
    if s and e and s[0] is None and e[0] is None and (s[1], s[2]) > (e[1], e[2]):
        return md >= (s[1], s[2]) or md <= (e[1], e[2])
    if s:
        if s[0] is not None:
            if day < date(s[0], s[1], s[2]):
                return False
        elif md < (s[1], s[2]):
            return False
    if e:
        if e[0] is not None:
            if day > date(e[0], e[1], e[2]):
                return False
        elif md > (e[1], e[2]):
            return False
    return True


def _text_matches(cond: RuleCondition, text: str) -> bool:
    terms = [t.strip() for t in cond.terms if t and t.strip()]
    if not terms:
        return True
    low = text.lower()
    if cond.match == "contains":
        return any(t.lower() in low for t in terms)
    if cond.match == "exact":
        return any(t.lower() == low.strip() for t in terms)
    try:
        return re.search(terms[0], text, re.IGNORECASE) is not None
    except re.error:
        return False


def _event_matches(cond: RuleCondition, ev: dict) -> str | None:
    """The reason when the event matches the condition's type and words (not its calendars), else None."""
    if cond.all_day is not None and bool(ev.get("all_day")) != cond.all_day:
        return None
    text = ev.get(cond.field) or ""
    if _text_matches(cond, text):
        return f"calendar: {ev.get('summary') or text or 'event'}"
    return None


def _calendar(cond: RuleCondition, events: Events) -> tuple[bool | None, str]:
    """True with the matching event, False with no match, None when the calendars it looks at were not all read."""
    if isinstance(events, Mapping):
        looked_at = list(cond.calendars) if cond.calendars else list(events)
        unread: list[str] = []
        for cal in looked_at:
            evs = events.get(cal)
            if evs is None:
                unread.append(cal)
                continue
            for ev in evs:
                why = _event_matches(cond, ev)
                if why is not None:
                    return True, why
        if unread:
            return None, f'the calendar "{unread[0]}" could not be read' if len(unread) == 1 else "the calendar could not be read"
        return False, "no matching event"
    for ev in events or []:
        if cond.calendars and ev.get("calendar") not in cond.calendars:
            continue
        why = _event_matches(cond, ev)
        if why is not None:
            return True, why
    return False, "no matching event"


def describe_condition(c: RuleCondition, named: Mapping[str, NamedCondition] | None = None) -> str:
    """Short human label for the editor and the planner tooltip."""
    neg = "not " if c.negate else ""
    if c.kind == "named":
        if named is None:
            return f"{neg}a named condition"
        found = named.get(c.condition_id or "")
        return neg + (found.name if found else "a condition that was removed")
    if c.kind == "calendar":
        terms = ", ".join(t for t in c.terms if t.strip())
        what = f"{c.field} {c.match} {terms}" if terms else "any event"
        return f"{neg}calendar {what}"
    if c.kind == "weekday":
        names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        return neg + ", ".join(names[d] for d in sorted(set(c.weekdays)) if 0 <= d <= 6)
    if c.kind == "date_range":
        return f"{neg}{c.start or '…'} – {c.end or '…'}"
    if c.kind == "entity":
        return f"{neg}{c.entity_id or '?'} is {c.state}"
    parts = []
    if c.above is not None:
        parts.append(f"> {c.above:g}")
    if c.below is not None:
        parts.append(f"< {c.below:g}")
    return f"{neg}{c.entity_id or '?'} {' and '.join(parts) or '?'}"


def _named(
    cond: RuleCondition,
    day: date,
    events: Events,
    sensor_state: SensorState | None,
    numeric: Numeric | None,
    named: Mapping[str, NamedCondition] | None,
    by_hand: Mapping[str, bool] | None,
) -> tuple[bool | None, str]:
    """A named condition's answer before the outer `negate`: by hand first, then its conditions (False wins, then None)."""
    found = (named or {}).get(cond.condition_id or "")
    if found is None:
        return None, "the condition was removed"
    switched = (by_hand or {}).get(found.id)
    if switched is not None:
        return switched, "switched on by hand" if switched else "switched off by hand"
    if found.by_hand and not found.conditions:
        return False, "not switched on"
    if not found.conditions:
        return None, "the condition has nothing to judge"  # only from a hand-edited store; all-of-nothing must not hold
    cannot: str | None = None
    whys: list[str] = []
    for inner in found.conditions:
        if inner.kind == "named":
            ok, why = None, "a condition cannot use another"
        else:
            ok, why = _eval(inner, day, events, sensor_state, numeric, None, None, strict=True)
        if ok is False:
            return False, why
        if ok is None and cannot is None:
            cannot = why
        whys.append(why)
    if cannot is not None:
        return None, cannot
    return True, "; ".join(whys)


def eval_condition(
    cond: RuleCondition,
    day: date,
    events: Events,
    sensor_state: SensorState | None,
    numeric: Numeric | None,
    named: Mapping[str, NamedCondition] | None = None,
    by_hand: Mapping[str, bool] | None = None,
) -> tuple[bool | None, str]:
    """(result, why). result None means it cannot be judged: a live sensor on another day, or missing data.
    `named` and `by_hand` (the answers switched by hand for this day) are only read by a condition of kind "named"."""
    return _eval(cond, day, events, sensor_state, numeric, named, by_hand, strict=False)


def _eval(
    cond: RuleCondition,
    day: date,
    events: Events,
    sensor_state: SensorState | None,
    numeric: Numeric | None,
    named: Mapping[str, NamedCondition] | None,
    by_hand: Mapping[str, bool] | None,
    strict: bool,
) -> tuple[bool | None, str]:
    """`strict` is the mode used inside a named condition: a sensor that is unavailable or unknown cannot be told."""
    ok: bool | None
    why = describe_condition(cond, named)
    if cond.kind == "named":
        ok, why = _named(cond, day, events, sensor_state, numeric, named, by_hand)
        if ok is None:
            return None, why
        if cond.negate:
            ok = not ok
            label = describe_condition(cond.model_copy(update={"negate": False}), named)
            why = f"{label} {'holds' if not ok else 'does not hold'}: {why}"
        return ok, why
    if cond.kind == "calendar":
        if events is None:
            return None, "calendar not loaded"
        ok, why = _calendar(cond, events)
        if ok is None:
            return None, why
    elif cond.kind == "weekday":
        ok = day.weekday() in set(cond.weekdays)
        why = day.strftime("%A")
    elif cond.kind == "date_range":
        ok = in_window(day, cond.start, cond.end)
        why = f"{'in' if ok else 'outside'} {cond.start or '…'} – {cond.end or '…'}"
    elif cond.kind == "entity":
        if sensor_state is None or not cond.entity_id:
            return None, why
        st = sensor_state(cond.entity_id)
        if st is None:
            return None, f"{cond.entity_id} {'is not answering' if strict else 'unavailable'}"
        # Inside a named condition "unavailable" is cannot-tell, so a condition asking for the state "unavailable" is too.
        if strict and st in ("unavailable", "unknown"):
            return None, f"{cond.entity_id} is not answering"
        ok = st == cond.state
        why = f"{cond.entity_id} is {st}"
    else:  # numeric
        if numeric is None or not cond.entity_id:
            return None, why
        val = numeric(cond.entity_id)
        if val is None:
            return None, f"{cond.entity_id} {'is not answering' if strict else 'has no number'}"
        ok = (cond.above is None or val > cond.above) and (cond.below is None or val < cond.below)
        why = f"{cond.entity_id} = {val:g}"
    if cond.negate:
        ok = not ok
        if cond.kind != "calendar":
            why = "not " + why
        else:
            why = "no matching event" if ok else why
    return ok, why


def reads_sensor(x: RuleCondition | TemplateRule, named: Mapping[str, NamedCondition] | None = None) -> bool:
    """True when judging the condition (or any condition of the rule) needs a live sensor, directly or through a named
    condition it uses. An unknown named condition, and one that is only switched by hand, read none."""
    if isinstance(x, TemplateRule):
        return any(reads_sensor(c, named) for c in x.conditions)
    if x.kind == "named":
        found = (named or {}).get(x.condition_id or "")
        return found is not None and any(c.kind in ("entity", "numeric") for c in found.conditions)
    return x.kind in ("entity", "numeric")


def match_rule(
    rule: TemplateRule,
    day: date,
    events: Events,
    sensor_state: SensorState | None = None,
    numeric: Numeric | None = None,
    named: Mapping[str, NamedCondition] | None = None,
    by_hand: Mapping[str, bool] | None = None,
) -> tuple[bool | None, str]:
    """Does the rule take this day? (True/False, why) or (None, why) when a condition cannot be judged
    (a live sensor on a day other than today). An enabled rule with no conditions matches every day
    in its validity window."""
    if not rule.enabled:
        return False, "disabled"
    if not in_window(day, rule.valid_from, rule.valid_until):
        return False, "outside validity window"
    whys: list[str] = []
    undecided = False
    for c in rule.conditions:
        ok, why = eval_condition(c, day, events, sensor_state, numeric, named, by_hand)
        if ok is False:
            return False, why
        if ok is None:
            undecided = True
        whys.append(why)
    if undecided:
        return None, "; ".join(whys)
    return True, "; ".join(whys) if whys else "every day"


def cannot_tell(
    rule: TemplateRule,
    day: date,
    events: Events,
    sensor_state: SensorState | None,
    numeric: Numeric | None,
    named: Mapping[str, NamedCondition] | None = None,
    by_hand: Mapping[str, bool] | None = None,
) -> bool:
    """Whether the rule, judged live (sensors read now), neither holds nor fails because a calendar it reads was not read or
    a named condition in it cannot be told. A rule that waits only on a plain sensor (one with no answer) is not: that is
    today's "pending", which never holds a day back. Every other function here answers as before."""
    ok, _ = match_rule(rule, day, events, sensor_state, numeric, named, by_hand)
    if ok is not None:
        return False
    return any(
        c.kind in ("calendar", "named") and eval_condition(c, day, events, sensor_state, numeric, named, by_hand)[0] is None
        for c in rule.conditions
    )
