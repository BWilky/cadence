"""Template rules: decide which template a day runs from its calendar, the date and live sensors.

Pure functions. The engine supplies the day's calendar events and two callbacks for live sensor
state, so the same code answers "what would this rule do on June 14?" in the planner and "does it
apply right now?" in the engine tick.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from datetime import date, datetime, time, timedelta, tzinfo
from typing import NamedTuple

from ..models import NamedCondition, RuleCondition, Settings, TemplateRule

SensorState = Callable[[str], str | None]  # entity or group:<id> -> "on" / "off" / None
Numeric = Callable[[str], float | None]
# What a calendar condition is given for one day: a list (every calendar was read), None (none was read), or, per calendar,
# {calendar id: its events, or None when that calendar was not read}. A calendar the condition lists that is not a key is not read.
Events = list[dict] | Mapping[str, list[dict] | None] | None
PICK_TITLE = re.compile(r"^\s*cadence\s*:\s*(.*?)\s*$", re.IGNORECASE)  # the title of an event that is a calendar pick


class Switch(NamedTuple):
    """What switches a named condition for one day, in place of its own conditions."""

    on: bool | None  # None: it cannot be told whether a pick switches it, for a calendar that was not read
    by: str | None = None  # None: switched in the app; the event's title: a calendar pick; with on=None: why it cannot be told
    was_picked: bool = False  # with on=None: a calendar not read last held a pick that counts, so its own conditions do not count


class ConditionPick(NamedTuple):
    """A calendar event that switches a named condition for one day."""

    on: bool
    title: str
    calendar: str


Switches = Mapping[str, bool | Switch]  # condition id -> its switch for the day; a plain bool is a switch in the app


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


def event_days(start: str, end: str, tz: tzinfo) -> tuple[date, date] | None:
    """The first and last local date an event covers, from its start and end as Home Assistant writes them; None when one
    does not read. All day (a date alone): the end is exclusive. Timed: both in `tz` (one with no offset is local already),
    and an end at midnight does not count the date that begins there."""
    try:
        if len(start) == 10:
            first = date.fromisoformat(start)
            last = date.fromisoformat(end[:10]) if end else first
            before = last > first
        else:
            begins = _local(start, tz)
            ends = _local(end, tz) if end else begins
            first, last = begins.date(), ends.date()
            before = ends > begins and ends.time() == time(0)
        return first, last - timedelta(days=1) if before else last
    except (ValueError, OverflowError):  # (overflow: a date the zone takes past the first or last year there is)
        return None


def _local(when: str, tz: tzinfo) -> datetime:
    at = datetime.fromisoformat(when)
    return at.replace(tzinfo=tz) if at.tzinfo is None else at.astimezone(tz)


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


def _not_read(calendars: list[str]) -> str:
    """Why nothing can be told from these calendars, which were not read."""
    return f'the calendar "{calendars[0]}" could not be read' if len(calendars) == 1 else "the calendar could not be read"


def matching_events(cond: RuleCondition, events: Events) -> Iterator[tuple[dict, str]]:
    """Each of the day's events the calendar condition matches, with the reason, in the order looked at: the list's, or, per
    calendar, the condition's order of calendars (the read's, when it names none). A calendar not read has none to match."""
    if isinstance(events, Mapping):
        looked_at = [ev for cal in cond.calendars or events for ev in events.get(cal) or []]
    else:
        looked_at = [ev for ev in events or [] if not cond.calendars or ev.get("calendar") in cond.calendars]
    for ev in looked_at:
        why = _event_matches(cond, ev)
        if why is not None:
            yield ev, why


def _calendar(cond: RuleCondition, events: Events) -> tuple[bool | None, str]:
    """True with the first matching event, False with no match, None when the calendars it looks at were not all read."""
    first = next(matching_events(cond, events), None)
    if first is not None:
        return True, first[1]
    unread = [cal for cal in cond.calendars or events if events.get(cal) is None] if isinstance(events, Mapping) else []
    return (None, _not_read(unread)) if unread else (False, "no matching event")


def rule_events(rule: TemplateRule, events: Events, named: Mapping[str, NamedCondition]) -> list[dict]:
    """The events of the day that count for the rule: those a calendar condition matches, one of its own or one of a named
    condition it uses (one not in `named` has none). An event that switches the named condition, as a calendar pick, is none of
    that condition's: its own conditions do not count then. Each event is there once, however many conditions match it. A
    condition that asks for no matching event is left out, and so is a named condition that the rule asks not to hold. Whether
    the rule holds is not said here: `match_rule` says that."""
    asked_for: list[tuple[RuleCondition, NamedCondition | None]] = []  # each condition, and the named one it is of
    for cond in rule.conditions:
        if not cond.negate:
            used = named.get(cond.condition_id or "") if cond.kind == "named" else None
            asked_for += [(cond, None)] if used is None else [(inner, used) for inner in used.conditions]
    matched: list[dict] = []
    counts: set[int] = set()
    for cond, of in asked_for:
        if cond.kind == "calendar" and not cond.negate:
            for ev, _ in matching_events(cond, events):
                if not any(ev is seen for seen in matched):  # (two events alike are two events)
                    matched.append(ev)
                if of is None or not condition_picks(of, {ev["calendar"]: [ev["summary"]]}):
                    counts.add(id(ev))
    return [ev for ev in matched if id(ev) in counts]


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


def pick_word(title: str | None) -> str | None:
    """The word of an event titled `Cadence: <word>`, its inner spaces joined to one; None for any other title."""
    found = PICK_TITLE.match(title or "")
    return " ".join(found[1].split()) or None if found else None


def spelt(word: str, conditions: Iterable[NamedCondition]) -> str:
    """A pick's word as the first of the conditions that has it spells it (capitals do not count), or as it is when none has."""
    return next((w for c in conditions for w in (*c.on_words, *c.off_words) if w.casefold() == word.casefold()), word)


def condition_picks(cond: NamedCondition, titles: Mapping[str, list[str] | None]) -> list[ConditionPick]:
    """The calendar picks that switch the condition on one day, in the order of the calendars and then of their events.
    `titles` is, per calendar set up, the titles of the day's events, or None for one with no read the caller goes by: none
    for the day, not now, or too long ago."""
    on, off = {w.casefold() for w in cond.on_words}, {w.casefold() for w in cond.off_words}
    picks: list[ConditionPick] = []
    for calendar, listed in titles.items():
        for title in listed or []:
            word = (pick_word(title) or "").casefold()
            if word in on or word in off:
                picks.append(ConditionPick(word in on, title, calendar))
    return picks


def winning_pick(picks: list[ConditionPick]) -> ConditionPick | None:
    """The one a condition goes by, of its picks on one day: the first that switches it on, else the first. None of none."""
    return next((p for p in picks if p.on), picks[0] if picks else None)


def picked(
    named: Mapping[str, NamedCondition], titles: Mapping[str, list[str] | None], last: Mapping[str, list[str] | None] | None = None
) -> dict[str, Switch]:
    """What the calendar picks make of each condition that has words, by its id: of two picks on one day "on" wins. A condition
    no pick switches is absent. `last`: the titles as each calendar last said them, for a calendar not read. Where what it last
    said would switch the condition otherwise than what was read does (on, off or not at all), the condition cannot be told,
    whatever its own conditions say (`was_picked`). Where it last held no pick, or nothing is known of it, it could still hold
    one: with none seen, the condition is told by its own conditions only while they hold (`_named`)."""
    unread = [calendar for calendar, listed in titles.items() if listed is None]
    with_last = {calendar: (last or {}).get(calendar) if listed is None else listed for calendar, listed in titles.items()}
    switches: dict[str, Switch] = {}
    for cid, cond in named.items():
        if not (cond.on_words or cond.off_words):
            continue
        pick, known = winning_pick(condition_picks(cond, titles)), winning_pick(condition_picks(cond, with_last))
        if known is not None and (pick is None or pick.on != known.on):
            switches[cid] = Switch(None, _not_read(unread), was_picked=True)
        elif pick is not None:
            switches[cid] = Switch(pick.on, pick.title)
        elif unread:
            switches[cid] = Switch(None, _not_read(unread))
    return switches


def _named(
    cond: RuleCondition,
    day: date,
    events: Events,
    sensor_state: SensorState | None,
    numeric: Numeric | None,
    named: Mapping[str, NamedCondition] | None,
    by_hand: Switches | None,
) -> tuple[bool | None, str]:
    """A named condition's answer before the outer `negate`: its switch first (in the app or by a calendar pick), then its
    own conditions. Where a calendar not read could hold a pick, "does not hold" cannot be told either, and where it last held one
    that counts, nor can "holds"."""
    found = (named or {}).get(cond.condition_id or "")
    if found is None:
        return None, "the condition was removed"
    switched = (by_hand or {}).get(found.id)
    switch = switched if switched is None or isinstance(switched, Switch) else Switch(switched)
    if switch is not None and switch.on is not None:
        by = "by hand" if switch.by is None else f"by the calendar: {switch.by}"
        return switch.on, f"switched {'on' if switch.on else 'off'} {by}"
    ok, why = _own_conditions(found, day, events, sensor_state, numeric)
    if switch is not None and (ok is False or switch.was_picked):
        return None, switch.by or _not_read([])
    return ok, why


def _own_conditions(
    found: NamedCondition,
    day: date,
    events: Events,
    sensor_state: SensorState | None,
    numeric: Numeric | None,
) -> tuple[bool | None, str]:
    """What a named condition's own conditions say, with no switch for the day (False wins, then None)."""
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
    by_hand: Switches | None = None,
) -> tuple[bool | None, str]:
    """(result, why). result None means it cannot be judged: a live sensor on another day, or missing data.
    `named` and `by_hand` (what is switched for this day, in the app or by a calendar pick) are only read by a condition of
    kind "named"."""
    return _eval(cond, day, events, sensor_state, numeric, named, by_hand, strict=False)


def _eval(
    cond: RuleCondition,
    day: date,
    events: Events,
    sensor_state: SensorState | None,
    numeric: Numeric | None,
    named: Mapping[str, NamedCondition] | None,
    by_hand: Switches | None,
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


def reads_calendar(x: RuleCondition | TemplateRule, named: Mapping[str, NamedCondition] | None = None) -> bool:
    """True when judging the condition (or any condition of the rule) needs the calendar: a calendar condition, or a named
    one that holds a calendar condition or has words a calendar pick can switch it by. An unknown named condition does not."""
    if isinstance(x, TemplateRule):
        return any(reads_calendar(c, named) for c in x.conditions)
    if x.kind == "named":
        found = (named or {}).get(x.condition_id or "")
        return found is not None and bool(found.on_words or found.off_words or any(c.kind == "calendar" for c in found.conditions))
    return x.kind == "calendar"


def match_rule(
    rule: TemplateRule,
    day: date,
    events: Events,
    sensor_state: SensorState | None = None,
    numeric: Numeric | None = None,
    named: Mapping[str, NamedCondition] | None = None,
    by_hand: Switches | None = None,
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
    by_hand: Switches | None = None,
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


def waits_on_calendar(
    rule: TemplateRule,
    day: date,
    events: Events,
    named: Mapping[str, NamedCondition] | None = None,
    by_hand: Switches | None = None,
) -> bool:
    """Whether the rule, judged without sensors, neither holds nor fails, and a calendar not read is a reason: one that a
    calendar condition of its own or of a named condition in it reads, or that a calendar pick could be on. A rule that waits
    on a sensor alone does not."""
    if match_rule(rule, day, events, named=named, by_hand=by_hand)[0] is not None:
        return False
    return any(_untold_by_calendar(c, day, events, named, by_hand) for c in rule.conditions)


def _untold_by_calendar(
    cond: RuleCondition, day: date, events: Events, named: Mapping[str, NamedCondition] | None, by_hand: Switches | None
) -> bool:
    """Whether the condition, judged without sensors, cannot be told and a calendar not read is a reason."""
    if eval_condition(cond, day, events, None, None, named, by_hand)[0] is not None:
        return False
    if cond.kind != "named":
        return cond.kind == "calendar"
    found = (named or {}).get(cond.condition_id or "")
    if found is None:
        return False
    if isinstance((by_hand or {}).get(found.id), Switch):
        return True  # (one that is on or off would have answered: a calendar not read could hold a pick)
    return any(_untold_by_calendar(c, day, events, None, None) for c in found.conditions)


def named_conditions(s: Settings) -> dict[str, NamedCondition]:
    """The site's named conditions, by id, as the judging takes them."""
    return {n.id: n for n in s.named_conditions}


def rules_read_calendar(s: Settings) -> bool:
    """Whether an enabled rule of this storyline reads a calendar, directly or through a named condition it uses."""
    named = named_conditions(s)
    return any(r.enabled and reads_calendar(r, named) for r in s.rules)


def with_named(conds: Iterable[RuleCondition], named: dict[str, NamedCondition]) -> list[RuleCondition]:
    """`conds` and, after each named condition, the conditions it is made of: what reads a calendar, for asking. One with
    words reads every calendar set up, as a plain calendar condition does: a pick could be on any."""
    out: list[RuleCondition] = []
    for c in conds:
        out.append(c)
        found = named.get(c.condition_id or "") if c.kind == "named" else None
        if found is not None:
            out.extend(found.conditions)
            if found.on_words or found.off_words:
                out.append(RuleCondition(kind="calendar"))
    return out
