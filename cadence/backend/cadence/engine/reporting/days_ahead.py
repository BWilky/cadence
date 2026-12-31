"""Tomorrow for the status, and the coming days for sensor.cadence_days, as they are predicted now."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from datetime import date, datetime, timedelta

from ...models import AwayPeriod, Settings, Template
from ..day.calendars import DAYS_AHEAD, CalendarReader
from ..day.conditions import DayConditions
from ..day.decision import DayDecision, Decision
from ..day.defaults import DayDefaults
from ..day.rows import DayRows
from ..place import Place
from ..publish import build_days
from ..schedule import add_days, has_own_end
from ..ties import Asks
from .day_journal import minutes

log = logging.getLogger(__name__)

DAYS_EVERY = timedelta(minutes=1)  # how often the coming days are worked out again when nothing has asked for it sooner


class DaysAhead:
    def __init__(
        self,
        ask: Asks,
        place: Place,
        *,
        calendars: CalendarReader,
        conditions: DayConditions,
        decision: DayDecision,
        defaults: DayDefaults,
        rows: DayRows,
        away_on: Callable[[date, Settings], Template | None],
        away_days: Callable[[Settings], list[AwayPeriod]],
        others: Callable[[], Iterable[DaysAhead]],
        storyline: str,
        storyline_name: Callable[[], str],
    ) -> None:
        self.ask = ask
        self.place = place
        self.calendars = calendars
        self.conditions = conditions
        self.decision = decision
        self.defaults = defaults
        self.rows = rows
        self.away_on = away_on  # the Away template on a day Away will run
        self.away_days = away_days  # the periods whose days it will run on
        self.others = others  # those of the site's other storylines
        self.storyline = storyline
        self.storyline_name = storyline_name
        # sensor.cadence_days: the entity last built, and the date and time its days were worked out (None: do it again
        # on the next tick). Kept in memory only.
        self.entities: dict[str, tuple[str, dict]] | None = None
        self.made: tuple[date, datetime] | None = None
        self.failed: str | None = None  # why the coming days could not be worked out, logged once
        self.tomorrow_failed: str | None = None  # why tomorrow's chapters could not be worked out, logged once

    def tomorrow(self, day: date, s: Settings) -> dict | None:
        """The day after `day` for the status entity: its template and enabled chapters as the planner
        predicts them now. Inside an away period, with Away set up, they are the Away template's: what an
        empty building runs. None for a day with no template and no chapters of its own, also when the storyline's default
        runs all day: the cards read null as "no template"."""
        nxt = add_days(day, 1)
        away = self.away_on(nxt, s)
        tmpl, plan, chapters = self.rows.resolve(nxt, s, away=away)
        if tmpl is None and not chapters:
            return None
        dec = Decision("away", None, "Away mode") if away else self.decision.decide(nxt, s, plan)
        beneath = self.defaults.beneath_of(self.defaults.pick_from(away, plan, lambda: tmpl), s)
        return {
            "date": nxt.isoformat(),
            "template": tmpl.name if tmpl else None,
            "template_id": tmpl.id if tmpl else None,
            "template_kind": dec.kind,
            "pending": bool(dec.pending),  # a rule may still change the template
            "away": away is not None,
            "chapters": [
                {
                    "id": r.chapter_id,
                    "name": r.name,
                    "color": r.color,
                    "kind": r.kind,
                    "nominal": r.nominal,
                    "latest": r.latest,
                    "fade": minutes(r.fade_minutes),
                    # Only for a chapter with an end, as on today's rows.
                    **({"end": r.end, "end_pending": r.end_pending} if has_own_end(r) else {}),
                    # Only for a start by light: `nominal` is its sun time, the latest it starts; the window opens at `light_from`.
                    **({"light_from": r.light_from} if r.light_from else {}),
                }
                for r in chapters
                if r.enabled and not r.tail  # (a row marked after midnight is the day after's, as on today's timeline)
            ],
            # Only when the day has a default that can be read: {id, name, color}.
            **({"beneath": beneath} if beneath is not None else {}),
        }

    def tomorrow_or_none(self, day: date, s: Settings) -> dict | None:
        """`tomorrow`, and None when it cannot be worked out, logged once."""
        try:
            tomorrow = self.tomorrow(day, s)
            self.tomorrow_failed = None
            return tomorrow
        except Exception as exc:  # noqa: BLE001 — a preview of tomorrow must never break a tick
            if self.tomorrow_failed != str(exc):
                self.tomorrow_failed = str(exc)
                log.warning("could not work out tomorrow's chapters", exc_info=True)
            return None

    def coming(self, day: date, s: Settings) -> list[dict]:
        """The DAYS_AHEAD days after `day` for sensor.cadence_days, in date order: the template each runs as the planner
        predicts it now, how that was decided (`decision.decide`'s kind), whether a rule judged only on the day may still take
        it, and whether it is inside an away period Away will run on. Inside one the day still names its own template,
        what someone walking in gets (unlike `tomorrow`, which names the Away template). A day on which named conditions
        hold also names them (`holds`)."""
        templates = self.ask.templates()
        periods = self.away_days(s)
        out = []
        for n in range(1, DAYS_AHEAD + 1):
            d = add_days(day, n)
            iso = d.isoformat()
            dec = self.decision.decide(d, s, self.ask.plan(d))
            t = templates.get(dec.template_id) if dec.template_id else None
            entry = {
                "date": iso,
                "template": t.name if t else None,
                "template_id": t.id if t else None,
                "kind": dec.kind,
                "pending": bool(dec.pending),
                "away": any(p.start <= iso <= p.end for p in periods),
            }
            # Only when some named condition holds on the day (switched on counts; one that cannot be told does not): their
            # names, in the site's order. A site with none posts what it always did. Nothing is judged on a tick before
            # Home Assistant has said where the building is (its first answer works the days out again).
            named = self.conditions.judge_all(d, s, self.calendars.day_read(d, s), live=False) if self.place.known() else []
            holds = [n.name for n, ok, _, _ in named if ok is True]
            if holds:
                entry["holds"] = holds
            out.append(entry)
        return out

    def stale(self) -> None:
        """A plan, a template or the settings were saved: work out sensor.cadence_days again on the next tick, not up to
        a minute later. Call it beside every such save, the web routes' included."""
        self.made = None

    def every_stale(self) -> None:
        """Something of the whole site's was saved: `stale` for every storyline."""
        for days in (self, *self.others()):
            days.stale()

    def step(self, day: date, s: Settings, now: datetime) -> None:
        """Work out the coming days again when the date has changed, a plan was saved or DAYS_EVERY has passed; else
        keep the last list, so the tick is not slowed. A failure is logged once and leaves the last good list posted."""
        made = self.made
        if made and made[0] == day and timedelta(0) <= now - made[1] < DAYS_EVERY:
            return
        self.made = (day, now)
        try:
            days = self.coming(day, s)
            self.entities = build_days(days, storyline=self.storyline, storyline_name=self.storyline_name())
            self.failed = None
        except Exception as exc:  # noqa: BLE001 — the coming days must never break a tick
            if self.failed != str(exc):
                self.failed = str(exc)
                log.warning("could not work out the coming days", exc_info=True)
