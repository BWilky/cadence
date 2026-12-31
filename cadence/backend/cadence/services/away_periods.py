"""The site's away periods: added, removed, ended early, and the away lights asked for now."""

from __future__ import annotations

import contextlib
import uuid
from datetime import date
from typing import TYPE_CHECKING

from ..engine.schedule import add_days, day_label
from ..engine.today import Moment
from ..models import AwayPeriod
from ..store import KIND_AWAY, KIND_PLAN
from .conditions import say_for_site

if TYPE_CHECKING:
    from ..engine.engine import Engine

MAX_AWAY_DAYS = 366


def _away_elsewhere(engine: Engine) -> bool:
    """Whether another storyline of the site is set up for Away. One that cannot be read is not: its trouble is its own."""
    for eng in engine.others():
        with contextlib.suppress(Exception):
            if eng.away_mode.setup(eng.settings())[0]:
                return True
    return False


def away_add(engine: Engine, start: date | str, end: date | str, note: str = "", who: str | None = None) -> tuple[bool, str]:
    """Schedule an away period of whole days, for the whole site: it covers each storyline that is set up for Away, and it
    is refused only when none is. One that touches or overlaps others is joined with them."""
    try:
        start = date.fromisoformat(start) if isinstance(start, str) else start
        end = date.fromisoformat(end) if isinstance(end, str) else end
    except ValueError:
        return False, "Dates must be YYYY-MM-DD"
    s = engine.settings()
    cfg, _, problem = engine.away_mode.setup(s)
    if not cfg and not _away_elsewhere(engine):
        return False, f"Away mode is not set up yet ({problem}). Set it up in Cadence under Settings → Away mode."
    today = engine.now().date()
    if end < start:
        return False, "The end date is before the start date"
    if end < today:
        return False, "That period is already in the past"
    if (end - start).days >= MAX_AWAY_DAYS:
        return False, f"That is too long: a period can be at most {MAX_AWAY_DAYS} days"
    notes = [note.strip()] if note.strip() else []
    for p in engine.away_mode.periods():
        ps, pe = date.fromisoformat(p.start), date.fromisoformat(p.end)
        if ps <= add_days(end, 1) and pe >= add_days(start, -1):
            start, end = min(start, ps), max(end, pe)
            if p.note and p.note not in notes:
                notes.append(p.note)
            engine.store.delete(KIND_AWAY, p.id)
    period = AwayPeriod(
        id=uuid.uuid4().hex[:10],
        start=start.isoformat(),
        end=end.isoformat(),
        note="; ".join(notes),
        created_at=engine.now().isoformat(),
        created_by=who,
    )
    engine.store.put(KIND_AWAY, period.id, period.model_dump())
    if start <= today:
        message = f"Away is on until {day_label(end, engine.now())}"
    else:
        message = f"Away from {day_label(start, engine.now())} to {day_label(end, engine.now())}"
    own = sum(
        1
        for raw in engine.store.list_range(KIND_PLAN, start.isoformat(), end.isoformat())
        if raw.get("template_id") or raw.get("chapters") is not None
    )
    if own and cfg:  # (a storyline that is not set up has no away lights on any day)
        days = "1 day in it has" if own == 1 else f"{own} days in it have"
        message += f". {days} a hand-picked template or chapters: on those too, the away lights return whenever the building is quiet"
    say_for_site(engine, "info", "away", message, {"period": period.model_dump(), "user_id": who})
    engine.days_ahead.every_stale()
    engine.wake()
    return True, message


def away_remove(engine: Engine, period_id: str) -> tuple[bool, str]:
    raw = engine.store.get(KIND_AWAY, period_id) if period_id else None
    if not raw:
        return False, "No such away period"
    p = AwayPeriod(**raw)
    engine.store.delete(KIND_AWAY, period_id)
    message = f"Away period {day_label(date.fromisoformat(p.start), engine.now())} to {day_label(date.fromisoformat(p.end), engine.now())} removed"
    say_for_site(engine, "info", "away", message, {"period": raw})
    engine.days_ahead.every_stale()
    engine.wake()
    return True, message


def away_end(engine: Engine) -> tuple[bool, str]:
    """End the period that is running now, for the whole site: each storyline it covers hands its lights back on its next
    tick. Periods still to come are kept."""
    period = engine.away_mode.period_of(engine.now().date())
    if not period:
        return False, "Away mode is not on"
    engine.store.delete(KIND_AWAY, period.id)
    say_for_site(engine, "info", "away", "Away ended early", {"period": period.model_dump()})
    if engine.away_mode.record:
        engine.away_mode.event("ended", "ended early")
    engine.days_ahead.every_stale()
    engine.wake()
    return True, "Away ended"


async def away_go(engine: Engine) -> tuple[bool, str]:
    """Go to the away lights now, for someone on their way out: the sensors are ignored for a while. In every storyline
    that has a visit; the answer is the first one's, this storyline's own when it has one."""
    engines = (engine, *engine.others())
    visited = [eng for eng in engines if eng.away_mode.record and eng.away_mode.record.state == "visit"]
    if not visited:
        return (True, "Already on the away lights") if any(eng.away_mode.record for eng in engines) else (False, "Away mode is not on")
    for eng in visited:
        eng.away_mode.ask_to_go()  # taken on its next tick
    minutes = visited[0].settings().away.fade_back_minutes
    return True, f"Going to the away lights over {minutes:g} min" if minutes >= 1 else "Going to the away lights"


def away_view(engine: Engine) -> dict:
    """Away mode as the app's Settings page shows it."""
    return engine.away_mode.shown(Moment(engine.settings(), engine.now()))
