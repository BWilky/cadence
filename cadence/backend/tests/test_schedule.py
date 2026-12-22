from datetime import date, datetime
from zoneinfo import ZoneInfo

from cadence.engine.schedule import (
    auto_windows_for,
    covering,
    has_ends,
    latest_before,
    next_after,
    next_change,
    resolve_day,
    window_active,
)
from cadence.engine.suntimes import Sun
from cadence.models import Chapter, ChapterOverride, ChapterStart, DayPlan, Settings, Template, TimeWindow, Variant, WeeklySchedule

TZ = ZoneInfo("America/Vancouver")
SUN = Sun(49.4078, -123.4509, "America/Vancouver")
DAY = date(2026, 9, 22)


def tmpl():
    return Template(
        id="t",
        name="t",
        chapters=[
            Chapter(id="a", name="A", start=ChapterStart(kind="clock", time="06:45"), variants=[Variant(key="x", label="x")]),
            Chapter(id="b", name="B", start=ChapterStart(kind="sun", sun_event="elevation", elevation=-5, direction="setting", latest="21:30")),
            Chapter(id="c", name="C", start=ChapterStart(kind="asleep", earliest="21:00", latest="01:00")),
            Chapter(id="d", name="D", start=ChapterStart(kind="sun", sun_event="sunset", offset_minutes=20)),
        ],
    )


def test_resolve_orders_and_computes_sun():
    res = resolve_day(DAY, tmpl(), None, Settings(), TZ, SUN)
    ids = [r.chapter_id for r in res]
    assert ids[0] == "a"
    b = next(r for r in res if r.chapter_id == "b")
    d = next(r for r in res if r.chapter_id == "d")
    c = next(r for r in res if r.chapter_id == "c")
    assert b.start is not None and d.start is not None
    sunset = SUN.event(DAY, "sunset")
    assert datetime.fromisoformat(b.start) > sunset  # -5° is after sunset
    assert abs((datetime.fromisoformat(d.start) - sunset).total_seconds() - 1200) < 1
    assert c.start is None and c.pending_condition
    assert c.nominal.endswith("21:00:00-07:00")


def test_overrides_change_start_and_force_variant():
    plan = DayPlan(
        date=DAY.isoformat(), chapter_overrides=[ChapterOverride(chapter_id="a", start=ChapterStart(kind="clock", time="08:00"), variant_key="x")]
    )
    res = resolve_day(DAY, tmpl(), plan, Settings(), TZ, SUN)
    a = next(r for r in res if r.chapter_id == "a")
    assert a.start.endswith("08:00:00-07:00")
    assert a.forced_variant == "x"


def test_latest_before_and_next_after():
    res = resolve_day(DAY, tmpl(), None, Settings(), TZ, SUN)
    now = datetime(2026, 9, 22, 12, 0, tzinfo=TZ)
    assert latest_before(res, now).chapter_id == "a"
    nxt = next_after(res, now)
    assert nxt.chapter_id == "d"  # sunset+20 comes before -5°
    early = datetime(2026, 9, 22, 3, 0, tzinfo=TZ)
    assert latest_before(res, early) is None


def test_window_active_wraps_midnight():
    w = [TimeWindow(start="22:00", end="02:00")]
    assert window_active(w, datetime(2026, 9, 22, 23, 0, tzinfo=TZ))
    assert window_active(w, datetime(2026, 9, 22, 1, 0, tzinfo=TZ))
    assert not window_active(w, datetime(2026, 9, 22, 12, 0, tzinfo=TZ))


def test_auto_windows_plan_override():
    s = Settings(auto_schedule=WeeklySchedule(windows={"1": [TimeWindow(start="06:00", end="22:00")]}))
    assert auto_windows_for(DAY, s, None) == ("windows", s.auto_schedule.windows["1"])  # 2026-09-22 is a Tuesday
    assert auto_windows_for(DAY, s, DayPlan(date=DAY.isoformat(), auto="off"))[0] == "off"
    m, w = auto_windows_for(DAY, s, DayPlan(date=DAY.isoformat(), auto="windows", auto_windows=[TimeWindow(start="09:00", end="10:00")]))
    assert m == "windows" and w[0].start == "09:00"


def test_day_only_chapters_are_resolved_and_tagged():
    from cadence.models import ChapterOverride as CO

    extra = Chapter(id="x", name="Extra", start=ChapterStart(kind="clock", time="15:00"))
    plan = DayPlan(date=DAY.isoformat(), extra_chapters=[extra], chapter_overrides=[CO(chapter_id="x", variant_key=None, enabled=True)])
    res = resolve_day(DAY, tmpl(), plan, Settings(), TZ, SUN)
    x = next(r for r in res if r.chapter_id == "x")
    assert x.source == "day" and x.start.endswith("15:00:00-07:00")
    assert all(r.source == "template" for r in res if r.chapter_id != "x")
    # a plan with only day chapters and no template still resolves
    assert [r.chapter_id for r in resolve_day(DAY, None, plan, Settings(), TZ, SUN)] == ["x"]


def test_conditional_chapters_resolve_their_hard_start():
    t = tmpl()
    t.chapters.append(Chapter(id="e", name="E", start=ChapterStart(kind="asleep", earliest="20:00", latest="21:30")))
    t.chapters.append(Chapter(id="f", name="F", start=ChapterStart(kind="motion", earliest="05:00")))
    res = {r.chapter_id: r for r in resolve_day(DAY, t, None, Settings(), TZ, SUN)}
    # "latest 01:00" after "earliest 21:00" is the next morning, not 20 hours before the chapter is armed.
    assert res["c"].latest == "2026-09-23T01:00:00-07:00"
    assert res["e"].latest == "2026-09-22T21:30:00-07:00"
    # No hard start: the chapter waits for its condition for as long as it takes.
    assert res["f"].latest is None
    # A clock or sun chapter has a start, not a deadline (b's `latest` is only its no-sun fallback).
    assert res["a"].latest is None and res["b"].latest is None


def _one(start: ChapterStart, end: ChapterStart | None, cid: str = "x") -> Template:
    return Template(id="t", name="t", chapters=[Chapter(id=cid, name=cid, start=start, end=end)])


def _row(template: Template, cid: str = "x"):
    return next(r for r in resolve_day(DAY, template, None, Settings(), TZ, SUN) if r.chapter_id == cid)


def test_a_clock_end_after_the_start_is_the_same_day():
    r = _row(_one(ChapterStart(kind="clock", time="18:30"), ChapterStart(kind="clock", time="22:00")))
    assert r.end == "2026-09-22T22:00:00-07:00"
    assert (r.end_kind, r.end_pending, r.end_latest) == ("clock", False, None)


def test_a_clock_end_at_or_before_the_start_is_the_next_day():
    r = _row(_one(ChapterStart(kind="clock", time="23:30"), ChapterStart(kind="clock", time="02:00")))
    assert r.end == "2026-09-23T02:00:00-07:00"
    same = _row(_one(ChapterStart(kind="clock", time="23:30"), ChapterStart(kind="clock", time="23:30")))
    assert same.end == "2026-09-23T23:30:00-07:00"


def test_a_sunrise_end_on_an_evening_chapter_is_tomorrows_sunrise():
    r = _row(_one(ChapterStart(kind="clock", time="18:30"), ChapterStart(kind="sun", sun_event="sunrise")))
    tomorrow = SUN.resolve(date(2026, 9, 23), "sunrise", None, "setting", 0)
    assert datetime.fromisoformat(r.end) == tomorrow
    assert datetime.fromisoformat(r.end) > datetime(2026, 9, 23, 0, 0, tzinfo=TZ)
    # a sunset end on the same chapter is tonight's, after the start
    s = _row(_one(ChapterStart(kind="clock", time="12:00"), ChapterStart(kind="sun", sun_event="sunset")))
    assert datetime.fromisoformat(s.end) == SUN.event(DAY, "sunset")


def test_a_waiting_end_is_pending_with_its_latest():
    r = _row(_one(ChapterStart(kind="clock", time="18:30"), ChapterStart(kind="asleep", earliest="21:00", latest="01:00")))
    assert r.end is None and r.end_pending and r.end_kind == "asleep"
    assert r.end_latest == "2026-09-23T01:00:00-07:00"
    # earliest at or before the start is the next day's too, and latest stays after it
    w = _row(_one(ChapterStart(kind="clock", time="18:30"), ChapterStart(kind="motion", earliest="06:00", latest="07:00")))
    assert w.end_latest == "2026-09-23T07:00:00-07:00"
    # no latest: it waits as long as it takes
    n = _row(_one(ChapterStart(kind="clock", time="18:30"), ChapterStart(kind="sensor", entity_id="binary_sensor.x", earliest="20:00")))
    assert n.end_pending and n.end is None and n.end_latest is None and n.end_kind == "sensor"


def test_a_waiting_start_has_its_end_worked_out_against_its_nominal_time():
    r = _row(_one(ChapterStart(kind="asleep", earliest="21:00", latest="01:00"), ChapterStart(kind="clock", time="20:00")))
    assert r.start is None and r.end == "2026-09-23T20:00:00-07:00"


def test_a_row_with_no_end_resolves_as_before():
    res = resolve_day(DAY, tmpl(), None, Settings(), TZ, SUN)
    for r in res:
        assert (r.end, r.end_pending, r.end_latest, r.end_kind) == (None, False, None, None)
    assert not has_ends(res)
    for hour in range(0, 24, 2):
        now = datetime(2026, 9, 22, hour, 15, tzinfo=TZ)
        assert covering(res, now) is latest_before(res, now)
        assert next_change(res, now) is None


def _ending() -> list:
    t = Template(
        id="t",
        name="t",
        chapters=[
            Chapter(id="a", name="A", start=ChapterStart(kind="clock", time="08:00")),
            Chapter(id="b", name="B", start=ChapterStart(kind="clock", time="12:00"), end=ChapterStart(kind="clock", time="14:00")),
            Chapter(id="c", name="C", start=ChapterStart(kind="clock", time="18:00")),
        ],
    )
    return resolve_day(DAY, t, None, Settings(), TZ, SUN)


def test_covering_is_none_once_the_row_has_ended():
    res = _ending()
    assert has_ends(res)
    assert covering(res, datetime(2026, 9, 22, 13, 59, tzinfo=TZ)).chapter_id == "b"
    assert covering(res, datetime(2026, 9, 22, 14, 0, tzinfo=TZ)) is None
    assert covering(res, datetime(2026, 9, 22, 16, 0, tzinfo=TZ)) is None  # "a" does not come back
    assert covering(res, datetime(2026, 9, 22, 10, 0, tzinfo=TZ)).chapter_id == "a"


def test_covering_is_the_next_row_once_it_starts():
    res = _ending()
    assert covering(res, datetime(2026, 9, 22, 18, 0, tzinfo=TZ)).chapter_id == "c"
    # a start beats an end: b's end after c's start does not hide c
    t = Template(
        id="t",
        name="t",
        chapters=[
            Chapter(id="b", name="B", start=ChapterStart(kind="clock", time="12:00"), end=ChapterStart(kind="clock", time="20:00")),
            Chapter(id="c", name="C", start=ChapterStart(kind="clock", time="18:00")),
        ],
    )
    over = resolve_day(DAY, t, None, Settings(), TZ, SUN)
    assert covering(over, datetime(2026, 9, 22, 19, 0, tzinfo=TZ)).chapter_id == "c"


def test_next_change_names_the_end_only_when_it_comes_first():
    res = _ending()
    assert next_change(res, datetime(2026, 9, 22, 13, 0, tzinfo=TZ)) == ("end", "2026-09-22T14:00:00-07:00")
    assert next_change(res, datetime(2026, 9, 22, 10, 0, tzinfo=TZ)) is None  # "a" has no end
    assert next_change(res, datetime(2026, 9, 22, 15, 0, tzinfo=TZ)) is None  # nothing covers
    t = Template(
        id="t",
        name="t",
        chapters=[
            Chapter(id="b", name="B", start=ChapterStart(kind="clock", time="12:00"), end=ChapterStart(kind="clock", time="20:00")),
            Chapter(id="c", name="C", start=ChapterStart(kind="clock", time="18:00")),
        ],
    )
    later = resolve_day(DAY, t, None, Settings(), TZ, SUN)
    assert next_change(later, datetime(2026, 9, 22, 13, 0, tzinfo=TZ)) is None  # c starts first
