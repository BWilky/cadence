"""The Planner's days, as each is or would be, and a template that may not be saved laid out on one."""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

from ..chapters import join
from ..engine.day.decision import Decision
from ..engine.schedule import add_days, carried_until, has_own_end, has_tails, midnight, next_of_the_night, of_the_night, runs_on_into
from ..models import CarryOver, DayCondition, DayPlan, DayView, ResolvedChapter, Settings, Template
from .rule_checks import ANSWERS

if TYPE_CHECKING:
    from ..engine.engine import Engine


async def day_views(engine: Engine, start: date, end: date) -> list[DayView]:
    s = engine.settings()
    per_day = await engine.calendars.fetch(start, end)  # each calendar's events by day; a calendar not read shows none
    out: list[DayView] = []
    d = start
    today = engine.now().date()
    periods = engine.away_mode.days(s)
    while d <= end:
        tmpl, plan, chapters = engine.rows.resolve(d, s, with_music=True)
        if d == today and engine.last_status is not None and not engine.away_mode.look():
            # today reflects live holds/triggers: its own rows, then the rows marked after midnight that start tomorrow
            chapters = [*engine.last_status.timeline, *engine.last_status.after_midnight]
        chapters = [*(r for r in chapters if not r.tail), *(r for r in chapters if r.tail)]  # a day's tails come after its own rows
        sr = engine.place.sun().event(d, "sunrise") if engine.place.sun() else None
        ss = engine.place.sun().event(d, "sunset") if engine.place.sun() else None
        _, _, ych = engine.rows.resolve(add_days(d, -1), s)
        pick = engine.defaults.pick_from(None, plan, lambda tmpl=tmpl: tmpl)
        beneath = engine.defaults.beneath_of(pick, s)  # the day's own template's default, the day's own, or the storyline's
        carry = _carried_into(engine, d, chapters, ych, runs_default=beneath is not None)
        occ, why = engine.decision.occupancy(d, s, plan)
        dec = engine.decision.decide(d, s, plan)
        read = engine.calendars.day_read(d, s, connected_only=d == today)
        titles = engine.conditions.pick_titles(read.known, s)
        conditions = [
            DayCondition(id=n.id, name=n.name, answer=ANSWERS[ok], why=w, by_hand=hand, picks=engine.conditions.day_picks(n, titles, hand))  # type: ignore[arg-type]
            for n, ok, w, hand in engine.conditions.judge_all(d, s, read, live=d == today)
        ]
        says = engine.fixed_day.says if d == today and dec.kind not in ("own", "custom") else None
        out.append(
            DayView(
                date=d.isoformat(),
                template_id=tmpl.id if tmpl else None,
                template_name=tmpl.name if tmpl else None,
                plan=plan,
                chapters=chapters,
                occupied=occ,
                occupied_reason=why,  # type: ignore[arg-type]
                detached=bool(plan and plan.chapters is not None),
                template_kind=dec.kind,
                template_reason=dec.reason,
                rule_id=dec.rule_id,
                rule_name=dec.rule_name,
                decided=dec.decided,
                predicted=dec.predicted,
                conflicts=dec.conflicts,
                pending_rules=dec.pending,
                events=[ev for evs in per_day.get(d.isoformat(), {}).values() if evs for ev in evs],
                sunrise=sr.isoformat() if sr else None,
                sunset=ss.isoformat() if ss else None,
                carry_over=carry,
                away=any(p.start <= d.isoformat() <= p.end for p in periods),
                beneath=beneath,
                conditions=conditions,
                open_until=_open_until(engine, d, today, s, plan, dec),
                calendar_says=says[1] if says is not None and says[0] == d.isoformat() else "",
            )
        )
        d = add_days(d, 1)
    return out


def preview_template(engine: Engine, t: Template, day: date) -> dict:
    """A template that may not be saved, laid out on `day` as the Planner would draw it from that template alone:
    its chapters joined with the stored shared chapters, with their start times, their ends and their music, and the
    default it names (`beneath`: {id, name, color}, or None when it names none or a chapter that is gone). Writes and
    says nothing."""
    s = engine.settings()
    template = Template(**join(t.model_dump(), engine.store.chapter_defs()))
    chapters = engine.rows.laid_out(day, template, None, s)
    engine.choices.enrich_music(chapters, {c.id: c for c in template.chapters}, day, s)
    sr = engine.place.sun().event(day, "sunrise") if engine.place.sun() else None
    ss = engine.place.sun().event(day, "sunset") if engine.place.sun() else None
    return {
        "date": day.isoformat(),
        "chapters": chapters,
        "sunrise": sr.isoformat() if sr else None,
        "sunset": ss.isoformat() if ss else None,
        # the default the draft names (else the storyline's), read from the stored chapters
        "beneath": engine.defaults.beneath_of(engine.defaults.pick_from(None, None, lambda: t), s),
    }


def _carried_into(engine: Engine, day: date, rows: list[ResolvedChapter], ych: list[ResolvedChapter], *, runs_default: bool) -> CarryOver | None:
    """What the Planner draws carried into `day` of the day before (`ych`): its last chapter, until the first of its end and the day's
    own first chapter. `runs_default`: the day has a default."""
    if has_tails(ych) or has_tails(rows):  # a night with a row marked after midnight: its own reading (nothing else reads it)
        return _night_carry_over(engine, day, rows, ych, runs_default=runs_default)
    ystarted = [r for r in ych if r.enabled and (r.start or r.nominal)]
    yl = ystarted[-1] if ystarted else None
    if yl is None or not runs_on_into(rows, yl, runs_default=runs_default):
        return None
    first = min((datetime.fromisoformat(r.start or r.nominal) for r in rows if r.enabled), default=None)
    until = carried_until(yl, first)
    if until is not None and until <= midnight(day, engine.place.tz()):
        return None  # it ended last night, or a chapter starts at 00:00
    return CarryOver(chapter_id=yl.chapter_id, name=yl.name, color=yl.color, until=until.isoformat() if until else None)


def _night_carry_over(engine: Engine, day: date, rows: list[ResolvedChapter], ych: list[ResolvedChapter], *, runs_default: bool) -> CarryOver | None:
    """What the Planner draws carried into `day` when its rows, or the day before's, hold a row marked after midnight: the
    row of the day before that covers 00:00 (`of_the_night`, so a tail only when it starts at 00:00), until the first of
    its end (a waiting end not come, its hard latest), the night's next row after midnight and the day's first chapter of
    its own. What is carried is the tick's rule (`runs_on_into`); `runs_default`: the day has a default. Where a day and
    the day before mark nothing, the caller reads it, by the same rule."""
    mid = midnight(day, engine.place.tz())
    own = [r for r in rows if not r.tail]
    runs_own = any(r.enabled for r in own)
    yrows = [r for r in ych if not r.tail or runs_own or has_own_end(r)]
    bound = min((datetime.fromisoformat(r.start or r.nominal) for r in own if r.enabled), default=None)
    # (a chapter that waits for its condition counts from the time it is armed at, as the days' other readings do)
    known = [r.model_copy(update={"start": r.start or r.nominal}) for r in yrows if r.enabled]
    yl = of_the_night(known, mid, bound)
    if yl is None or not runs_on_into(rows, yl, runs_default=runs_default):
        return None
    if bound is not None and bound <= mid:
        return None
    ahead = next_of_the_night(yrows, mid, bound)
    stops = [bound, datetime.fromisoformat(ahead.start or ahead.nominal) if ahead is not None else None]
    until = carried_until(yl, min((x for x in stops if x is not None), default=None))
    if until is not None and until <= mid:
        return None  # it ended last night: nothing runs on into this day
    return CarryOver(chapter_id=yl.chapter_id, name=yl.name, color=yl.color, until=until.isoformat() if until else None)


def _open_until(engine: Engine, day: date, today: date, s: Settings, plan: DayPlan | None, dec: Decision) -> str | None:
    """The storyline's "decide by" time while the day's decision may still change (rule 11): today's decision as stored,
    or the one predicted for a day ahead, was made from calendars and dates alone (or today's as last known), and "decide
    by" has not passed. None for a day planned by hand, a decision that read a sensor, a day with no decision, a past
    day, a site with no rule."""
    if not s.rules or dec.kind != "rule" or day < today:
        return None
    if dec.decided:
        ahead = bool(plan and plan.decision and plan.decision.may_change)
    else:
        ahead = engine.decision.ahead(s, dec.rule_id)
    if not ahead or (day == today and not engine.decision.scan_open(s)):
        return None
    return s.rule_scan_until
