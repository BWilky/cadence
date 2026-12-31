"""Named conditions switched on or off by hand, for a date and the whole site."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from ..engine.day.rules import named_conditions
from ..engine.schedule import add_days, day_label
from ..storylines import BY_HAND_KEPT_DAYS

if TYPE_CHECKING:
    from ..engine.engine import Engine


def say_for_site(engine: Engine, level: str, kind: str, message: str, detail: dict | None = None) -> None:
    """Say something of the whole site's: in the first storyline's log, whichever storyline it was asked from (the
    line the switches by hand are given, so an engine of no site says it in its own)."""
    engine.switches.say(level, kind, message, detail)


def switch_condition(engine: Engine, condition_id: str, day: date, value: bool | None, who: str | None = None) -> tuple[bool, str]:
    """Switch a named condition on (True) or off (False) by hand for `day`, for the whole site, or put it back to its own
    rules (None). Refused for a condition that does not exist and for a date more than a week before today (in the
    building's zone); none is too far ahead. A change is said once, in the site's main log; every storyline's engine
    judges with it from its next tick, today's day again (`RulesToday.switch_step`). The same value again changes nothing."""
    named = named_conditions(engine.settings())
    cond = named.get(condition_id)
    if cond is None:
        return False, f"Unknown condition '{condition_id}'"
    oldest = add_days(engine.now().date(), -BY_HAND_KEPT_DAYS)
    if day < oldest:
        return False, f"{day.isoformat()} is more than {BY_HAND_KEPT_DAYS} days ago"
    how = "switched on by hand" if value else "switched off by hand" if value is False else "back to its own rules"
    message = f"{cond.name}: {how} for {day_label(day, engine.now())}"
    if engine.switches.switch(day.isoformat(), condition_id, value, oldest=oldest.isoformat(), known=set(named)):
        say_for_site(engine, "info", "condition", message, {"condition": condition_id, "date": day.isoformat(), "value": value, "user_id": who})
        engine.wake()
    return True, message


def switched_by_hand(engine: Engine, first: date, last: date) -> dict[str, dict[str, bool]]:
    """What is switched by hand from `first` to `last`, by date, conditions that no longer exist left out."""
    named = named_conditions(engine.settings())
    if not named:
        return {}
    out = {d: {cid: v for cid, v in ids.items() if cid in named} for d, ids in engine.switches.between(first.isoformat(), last.isoformat()).items()}
    return {d: ids for d, ids in out.items() if ids}
