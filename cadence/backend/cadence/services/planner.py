"""What the Planner does to a day: gives it chapters of its own, resets it, copies it onto others, says whether anyone is there."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from ..engine.day.plan_edits import is_empty
from ..models import Chapter, DayPlan, Settings
from ..store import KIND_PLAN

if TYPE_CHECKING:
    from ..engine.engine import Engine


def _snapshot_chapters(engine: Engine, day: date, s: Settings, plan: DayPlan | None) -> tuple[list[Chapter], list]:
    """The chapters a day effectively runs, as standalone copies, with start/enabled overrides folded in.
    Variant overrides are returned separately (a Chapter has no forced-variant field)."""
    chapters = [c.model_copy(deep=True) for c in engine.rows.chapters_for(day, s)]
    overrides = list(plan.chapter_overrides) if plan else []
    by_id = {o.chapter_id: o for o in overrides}
    for c in chapters:
        o = by_id.get(c.id)
        if not o:
            continue
        if o.start is not None:
            c.start = o.start.model_copy(deep=True)
        if o.enabled is not None:
            c.enabled = o.enabled
    ids = {c.id for c in chapters}
    keep = [o.model_copy(update={"start": None, "enabled": None}) for o in overrides if o.variant_key and o.chapter_id in ids]
    return chapters, keep


def detach_day(engine: Engine, day: date, *, force_occupied: bool = True) -> DayPlan:
    """Give a day its own copy of the chapters it currently follows. Idempotent. The copy belongs to
    this date only: it is not a template and nothing else can reference it."""
    plan = engine.plan(day) or DayPlan(date=day.isoformat())
    if plan.chapters is None:
        s = engine.settings()
        if force_occupied and not engine.decision.occupancy(day, s, plan)[0]:
            plan.occupied = True  # refining a day that runs nothing: it now counts as occupied
            engine.store.put(KIND_PLAN, plan.date, plan.model_dump())
        chapters, keep = _snapshot_chapters(engine, day, s, plan)
        tmpl = engine.decision.template_for(day, s)
        plan.presence = tmpl.presence.model_copy(deep=True) if tmpl and tmpl.presence else None
        plan.default_chapter = tmpl.default_chapter if tmpl else None
        plan.unnamed_lamps = tmpl.unnamed_lamps if tmpl else None
        plan.chapters = chapters
        plan.chapter_overrides = keep
        plan.extra_chapters = []
        engine.store.put(KIND_PLAN, plan.date, plan.model_dump())
        engine.activity.log("info", "plan", f"{plan.date} now runs its own chapters", {"date": plan.date, "chapters": len(chapters)})
        engine.days_ahead.stale()
        engine.wake()
    return plan


def reset_day(engine: Engine, day: date) -> DayPlan | None:
    """Drop a day's own chapters, tweaks and any rule decision so rules and the default decide it again.
    Keeps occupancy and notes; but what today's dropped decision set is remembered (`RulesToday.reset_set`): when the scan takes
    the day again, it takes that back where the day still holds it (`take_back`) before it applies its own rule's, so a
    later replacement can take that back. When no rule takes the day again, they stay, as before."""
    plan = engine.plan(day)
    if not plan:
        return None
    if plan.decision is not None and day == engine.now().date():
        engine.rules_today.note_reset((plan.date, dict(plan.decision.set)))
    plan.chapters = None
    plan.extra_chapters = []
    plan.chapter_overrides = []
    plan.decision = None
    plan.presence = None
    plan.default_chapter, plan.unnamed_lamps = None, None
    if is_empty(plan):
        engine.store.delete(KIND_PLAN, plan.date)
        plan = None
    else:
        engine.store.put(KIND_PLAN, plan.date, plan.model_dump())
    engine.activity.log("info", "plan", f"{day.isoformat()} back on its template", {"date": day.isoformat()})
    engine.days_ahead.stale()
    engine.wake()
    return plan


def set_occupied(engine: Engine, day: date, value: bool | None) -> DayPlan | None:
    plan = engine.plan(day) or DayPlan(date=day.isoformat())
    plan.occupied = value
    if is_empty(plan):
        engine.store.delete(KIND_PLAN, plan.date)
        plan = None
    else:
        engine.store.put(KIND_PLAN, plan.date, plan.model_dump())
    how = "forced on" if value else "forced off" if value is False else "automatic"
    engine.activity.log("info", "plan", f"{day.isoformat()} occupancy: {how}", {"date": day.isoformat()})
    engine.days_ahead.stale()
    engine.wake()
    return plan


def copy_day(engine: Engine, source: date, targets: list[date]) -> list[DayPlan]:
    """Paste one day's chapters onto other days. Targets become detached and forced occupied; their notes and any
    explicit template choice are left alone."""
    s, src_plan = engine.settings(), engine.plan(source)
    chapters, keep = _snapshot_chapters(engine, source, s, src_plan)
    src_tmpl = engine.decision.template_for(source, s)
    src_presence = src_plan.presence if src_plan and src_plan.chapters is not None else (src_tmpl.presence if src_tmpl else None)
    src_own = src_plan is not None and src_plan.chapters is not None
    src_default = src_plan.default_chapter if src_own else (src_tmpl.default_chapter if src_tmpl else None)
    src_lamps = src_plan.unnamed_lamps if src_own else (src_tmpl.unnamed_lamps if src_tmpl else None)
    out: list[DayPlan] = []
    for t in targets:
        if t == source:
            continue
        plan = engine.plan(t) or DayPlan(date=t.isoformat())
        plan.chapters = [c.model_copy(deep=True) for c in chapters]
        plan.chapter_overrides = [o.model_copy() for o in keep]
        plan.extra_chapters = []
        plan.presence = src_presence.model_copy(deep=True) if src_presence else None
        plan.default_chapter, plan.unnamed_lamps = src_default, src_lamps
        plan.occupied = True
        engine.store.put(KIND_PLAN, plan.date, plan.model_dump())
        out.append(plan)
    detail = {"source": source.isoformat(), "targets": [p.date for p in out]}
    engine.activity.log("info", "plan", f"Copied {source.isoformat()} onto {len(out)} day(s)", detail)
    engine.days_ahead.stale()
    engine.wake()
    return out
