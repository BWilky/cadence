"""Turn a Template + DayPlan into concrete chapter start times for one date."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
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


def resolve_end_earliest(end: ChapterStart, day: date, floor: datetime, tz: ZoneInfo) -> datetime | None:
    """The earliest a waiting end can come, resolved as `resolve_end` resolves its hard latest: an earliest at or before `floor`
    is the next day's. Only where there is a hard latest to go with it (None for a fixed end, or a waiting one with no latest)."""
    if end.kind in ("clock", "sun") or not end.earliest or not end.latest:
        return None
    return _day_after(at(day, end.earliest, tz), floor)


LIGHT_WINDOW = timedelta(hours=3)  # how much sooner than its sun time a start by light may come: fixed, not a setting


def rises(start: ChapterStart) -> bool:
    """A start by the sun on the sun's way up: a sunrise, a dawn, or an elevation crossed rising."""
    return start.kind == "sun" and (start.sun_event in ("sunrise", "dawn") or (start.sun_event == "elevation" and start.direction == "rising"))


def light_falls(start: ChapterStart) -> bool:
    """A start by light looks for the outside light falling (sunset, dusk, a sun angle on the way down), not rising."""
    return not rises(start)


def light_says(start: ChapterStart, smoothed: float | None) -> bool:
    """Whether the smoothed light is past the start's number, the way the start looks: below it falling, above it rising."""
    if smoothed is None or start.light_lux is None:
        return False
    return smoothed < start.light_lux if light_falls(start) else smoothed > start.light_lux


def light_window(start: ChapterStart, day: date, sun_at: datetime, tz: ZoneInfo) -> tuple[datetime, datetime] | None:
    """When a start by light may start: from the later of three hours (elapsed) before `sun_at` and `light_not_before` (read on
    `sun_at`'s own date in `tz`), to `sun_at`. None for a start with no light level or not by the sun, and when "not before" is at
    or after the sun time. A "not before" that is not a time is ignored. `day` is the row's own day, which `sun_at` already follows."""
    if start.kind != "sun" or start.light_lux is None:
        return None
    opens = (sun_at.astimezone(UTC) - LIGHT_WINDOW).astimezone(tz)  # elapsed time, so a clock change in between counts
    if start.light_not_before:
        try:
            floor = at(sun_at.astimezone(tz).date(), start.light_not_before, tz)
        except ValueError:
            # Ignored on purpose: a save refuses a "not before" that is not a time, so one can only come from a document saved
            # before that check, and this runs on every tick.
            floor = None
        if floor is not None:
            # Compared as moments (in UTC), not by the wall clock: they differ inside an hour the clocks go back over.
            if floor.astimezone(UTC) >= sun_at.astimezone(UTC):
                return None
            opens = max(opens, floor, key=lambda t: t.astimezone(UTC))
    return opens, sun_at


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
        tail = ch.start.after_midnight
        sday = day + timedelta(days=1) if tail else day  # the date the start falls on: a tail's is the day after its own
        start, nominal = resolve_start(ch.start, sday, tz, sun)
        latest = None
        if start is None and ch.start.latest:
            latest = at(sday, ch.start.latest, tz)
            if latest <= nominal and not tail:
                latest += timedelta(days=1)  # "latest 01:00" after "earliest 21:00" means the next morning
        end_at, end_latest, end_earliest = None, None, None
        if ch.end is not None:
            end_at, end_latest = resolve_end(ch.end, sday, start or nominal, tz, sun)  # counted from the start's own date
            earliest = resolve_end_earliest(ch.end, sday, start or nominal, tz)
            end_earliest = earliest.isoformat() if earliest else None
        window = light_window(ch.start, sday, start, tz) if start is not None else None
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
                end_earliest=end_earliest,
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
                day=day.isoformat(),
                tail=tail,
                light_from=window[0].isoformat() if window else None,
            )
        )
    out.sort(key=lambda r: r.nominal)
    return out


def hold_end(day: date, chapter_start: datetime, latest: str | None, tz: ZoneInfo, *, tail: bool = False) -> datetime | None:
    """Hard end of a hold; a time earlier than the chapter's start means the next morning.

    A tail's start is already on the day after its own `day`, so its hold counts from the start's own date."""
    if not latest:
        return None
    end = at(chapter_start.date() if tail else day, latest, tz)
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


def has_tails(chapters: list[ResolvedChapter]) -> bool:
    return any(r.tail for r in chapters)


def of_the_night(yrows: list[ResolvedChapter], now: datetime, bound: datetime | None) -> ResolvedChapter | None:
    """The row of yesterday's list running at `now`, which is after that day's midnight; `bound` is today's first own start (None = unknown).

    With no tail in the list it is the last enabled row that has a start, whatever `now` is: the ends of a carried row are judged elsewhere.
    A tail counts once its start has come and only before `bound`; the last such row wins, and once it has ended nothing is running (an ended
    row never hands back to an earlier one)."""
    cur = None
    for r in yrows:
        if not r.enabled or not r.start:
            continue
        if r.tail:
            start = datetime.fromisoformat(r.start)
            if start > now or (bound is not None and start >= bound):
                continue
        cur = r
    if cur is not None and cur.tail and cur.end is not None and datetime.fromisoformat(cur.end) <= now:
        return None
    return cur


def next_of_the_night(yrows: list[ResolvedChapter], now: datetime, bound: datetime | None) -> ResolvedChapter | None:
    """Yesterday's next tail still to come (its start after `now`) before `bound`."""
    for r in yrows:
        if not r.tail or not r.enabled:
            continue
        ref = datetime.fromisoformat(r.start or r.nominal)
        if ref > now and (bound is None or ref < bound):
            return r
    return None


def has_own_end(r: ResolvedChapter) -> bool:
    """Whether the chapter ends by itself, at a time or once what its end waits for comes, and not only when another starts."""
    return r.end is not None or r.end_pending


def ends_by(r: ResolvedChapter) -> str | None:
    """When the chapter ends by itself, as far as is known: its end, or, while that still waits, the latest time it comes at (ISO)."""
    return r.end if r.end is not None else r.end_latest


def carried_until(row: ResolvedChapter, first_today: datetime | None) -> datetime | None:
    """Until when `row`, carried over from the day before, runs: its own end (`ends_by`) or `first_today`, whichever comes first.
    `first_today` is when another takes over from it: the day's first chapter, or in a night its next row marked after midnight,
    read as the caller reads the day (None: none known). None: neither is known."""
    stop = ends_by(row)
    return min((x for x in (datetime.fromisoformat(stop) if stop else None, first_today) if x is not None), default=None)


def has_ends(chapters: list[ResolvedChapter]) -> bool:
    return any(r.enabled and has_own_end(r) for r in chapters)


def runs_on_into(rows: list[ResolvedChapter], last: ResolvedChapter, *, runs_default: bool) -> bool:
    """Whether `last`, the chapter the day before ended on, runs on into the day whose rows are `rows`: `last` has an end of its
    own, or the day has a chapter of its own to take over from it (a row that is no tail). With neither it would run for ever.

    On a day that has a default (`runs_default`) only a row switched on is such a chapter: with none, the default runs all
    day. On one that has none a row switched off is one too: into a template whose rows are all switched off a chapter with
    no end is carried, all day, as in 0.29.0."""
    return has_own_end(last) or any(not r.tail and (r.enabled or not runs_default) for r in rows)


def lets_run(tail: ResolvedChapter, rows: list[ResolvedChapter]) -> bool:
    """Whether the day whose rows are `rows` lets a row of the day before that starts after midnight (a tail) run, as far
    as can be told ahead: it starts before that day's first own start known now (a tie goes to the new day), or, when the
    day has no chapter of its own switched on, it has an end (a tail with none is not carried into such a day)."""
    own = [r for r in rows if r.enabled and not r.tail]
    if not own:
        return has_own_end(tail)
    first = min((datetime.fromisoformat(r.start) for r in own if r.start), default=None)
    return first is None or datetime.fromisoformat(tail.start or tail.nominal) < first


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
