"""Turn a Template + DayPlan into concrete chapter start times for one date."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from ..models import (
    Chapter,
    ChapterOverride,
    ChapterStart,
    DayPlan,
    ResolvedChapter,
    Settings,
    Template,
    TimeWindow,
)
from .suntimes import Sun


def parse_hhmm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def at(day: date, hhmm: str, tz: ZoneInfo) -> datetime:
    return datetime.combine(day, parse_hhmm(hhmm), tzinfo=tz)


def apply_overrides(chapters: list[Chapter], overrides: list[ChapterOverride]) -> list[tuple[Chapter, str | None]]:
    """Return (chapter with overridden start/enabled, forced_variant) pairs."""
    by_id = {o.chapter_id: o for o in overrides}
    out: list[tuple[Chapter, str | None]] = []
    for ch in chapters:
        o = by_id.get(ch.id)
        if not o:
            out.append((ch, None))
            continue
        c = ch.model_copy(deep=True)
        if o.start is not None:
            c.start = o.start
        if o.enabled is not None:
            c.enabled = o.enabled
        out.append((c, o.variant_key))
    return out


def resolve_start(start: ChapterStart, day: date, tz: ZoneInfo, sun: Sun | None) -> tuple[datetime | None, datetime]:
    """Return (concrete start or None if it waits on a condition, nominal ordering time)."""
    if start.kind == "clock":
        t = at(day, start.time or "00:00", tz)
        return t, t
    if start.kind == "sun":
        t = None
        if sun:
            t = sun.resolve(day, start.sun_event, start.elevation, start.direction, start.offset_minutes)
        if t is None:
            # No sun crossing today (high latitude) — fall back to latest, then earliest, then noon.
            fb = start.latest or start.earliest or "12:00"
            t = at(day, fb, tz)
        return t, t
    # motion / asleep / sensor: armed at `earliest`, guaranteed by the hard start `latest`
    nominal = at(day, start.earliest or start.latest or "00:00", tz)
    return None, nominal


def _day_after(t: datetime, floor: datetime) -> datetime:
    return t + timedelta(days=1) if t <= floor else t


def resolve_end(
    end: ChapterStart, day: date, floor: datetime, tz: ZoneInfo, sun: Sun | None
) -> tuple[datetime | None, datetime | None]:
    """Return (concrete end or None if it waits, the hard latest of a waiting end).

    An end at or before `floor` (the chapter's start, or its nominal time while the start is unknown) is the next day's."""
    if end.kind in ("clock", "sun"):
        t, _ = resolve_start(end, day, tz, sun)
        if t is not None and t <= floor:
            t, _ = resolve_start(end, day + timedelta(days=1), tz, sun)
        return t, None
    earliest = _day_after(at(day, end.earliest, tz), floor) if end.earliest else None
    latest = None
    if end.latest:
        latest = _day_after(at(day, end.latest, tz), floor)
        if earliest is not None and latest <= earliest:
            latest += timedelta(days=1)
    return None, latest


def resolve_day(
    day: date,
    template: Template | None,
    plan: DayPlan | None,
    settings: Settings,
    tz: ZoneInfo,
    sun: Sun | None,
) -> list[ResolvedChapter]:
    detached = plan is not None and plan.chapters is not None
    if detached:
        base = list(plan.chapters or [])
        extras: list[Chapter] = []
    else:
        base = list(template.chapters) if template else []
        extras = list(plan.extra_chapters) if plan else []
    if not base and not extras:
        return []
    extra_ids = {c.id for c in extras}
    pairs = apply_overrides(base + extras, plan.chapter_overrides if plan else [])
    out: list[ResolvedChapter] = []
    for ch, forced in pairs:
        start, nominal = resolve_start(ch.start, day, tz, sun)
        latest = None
        if start is None and ch.start.latest:
            latest = at(day, ch.start.latest, tz)
            if latest <= nominal:
                latest += timedelta(days=1)  # "latest 01:00" after "earliest 21:00" means the next morning
        end_at, end_latest = None, None
        if ch.end is not None:
            end_at, end_latest = resolve_end(ch.end, day, start or nominal, tz, sun)
        out.append(
            ResolvedChapter(
                chapter_id=ch.id,
                ref=ch.ref,
                name=ch.name,
                kind=ch.start.kind,
                start=start.isoformat() if start else None,
                nominal=nominal.isoformat(),
                end=end_at.isoformat() if end_at else None,
                end_pending=ch.end is not None and ch.end.kind not in ("clock", "sun"),
                end_latest=end_latest.isoformat() if end_latest else None,
                end_kind=ch.end.kind if ch.end is not None else None,
                pending_condition=start is None,
                latest=latest.isoformat() if latest else None,
                fade_minutes=ch.fade_minutes,
                color=ch.color,
                variants=[v.model_dump() for v in ch.variants],
                forced_variant=forced,
                enabled=ch.enabled,
                note=ch.note,
                source="own" if detached else ("day" if ch.id in extra_ids else "template"),
                hold=ch.hold.model_dump() if ch.hold else None,
                start_entity=ch.start.entity_id if ch.start.kind == "sensor" else None,
            )
        )
    out.sort(key=lambda r: r.nominal)
    return out


def hold_end(day: date, chapter_start: datetime, latest: str | None, tz: ZoneInfo) -> datetime | None:
    """Hard end of a hold; a time earlier than the chapter's start means the next morning."""
    if not latest:
        return None
    end = at(day, latest, tz)
    if end <= chapter_start:
        end += timedelta(days=1)
    return end


def window_active(windows: list[TimeWindow], now: datetime) -> bool:
    t = now.time()
    for w in windows:
        s, e = parse_hhmm(w.start), parse_hhmm(w.end)
        if s < e:
            if s <= t < e:
                return True
        else:  # wraps midnight (or start == end -> whole day)
            if t >= s or t < e:
                return True
    return False


def auto_windows_for(day: date, settings: Settings, plan: DayPlan | None) -> tuple[str, list[TimeWindow]]:
    """Return (mode, windows) for the date. mode: on | off | windows."""
    if plan and plan.auto == "on":
        return "on", []
    if plan and plan.auto == "off":
        return "off", []
    if plan and plan.auto == "windows":
        return "windows", plan.auto_windows
    wins = settings.auto_schedule.windows.get(str(day.weekday()), [])
    return "windows", wins


def latest_before(chapters: list[ResolvedChapter], now: datetime) -> ResolvedChapter | None:
    cur = None
    for r in chapters:
        if not r.enabled or r.start is None:
            continue
        if datetime.fromisoformat(r.start) <= now:
            cur = r
    return cur


def next_after(chapters: list[ResolvedChapter], now: datetime) -> ResolvedChapter | None:
    # An armed motion/asleep chapter that is waiting for its condition is "next" — it can start any moment.
    for r in chapters:
        if r.enabled and r.pending_condition and datetime.fromisoformat(r.nominal) <= now:
            return r
    for r in chapters:
        if not r.enabled:
            continue
        ref = datetime.fromisoformat(r.start or r.nominal)
        if ref > now:
            return r
    return None


def covering(chapters: list[ResolvedChapter], now: datetime) -> ResolvedChapter | None:
    """The chapter running at `now`: the latest one started, unless it has ended (an ended row never hands back to an earlier one)."""
    cur = latest_before(chapters, now)
    if cur is not None and cur.end is not None and datetime.fromisoformat(cur.end) <= now:
        return None
    return cur


def has_ends(chapters: list[ResolvedChapter]) -> bool:
    return any(r.enabled and (r.end is not None or r.end_pending) for r in chapters)


def next_change(chapters: list[ResolvedChapter], now: datetime) -> tuple[str, str | None] | None:
    """("end", iso) when the covering chapter's fixed end comes before the next start; otherwise None (use `next_after`)."""
    cur = covering(chapters, now)
    if cur is None or cur.end is None:
        return None
    nxt = next_after(chapters, now)
    if nxt is not None and datetime.fromisoformat(nxt.start or nxt.nominal) <= datetime.fromisoformat(cur.end):
        return None
    return ("end", cur.end)


def midnight(day: date, tz: ZoneInfo) -> datetime:
    return datetime.combine(day, time(0, 0), tzinfo=tz)


def add_days(day: date, n: int) -> date:
    return day + timedelta(days=n)
