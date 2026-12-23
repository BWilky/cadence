import json
from datetime import UTC, date, datetime, timedelta
from importlib import resources
from zoneinfo import ZoneInfo

from cadence.engine.schedule import (
    auto_windows_for,
    covering,
    has_ends,
    has_tails,
    hold_end,
    latest_before,
    light_falls,
    light_says,
    light_window,
    next_after,
    next_change,
    next_of_the_night,
    of_the_night,
    resolve_day,
    resolve_end,
    resolve_end_earliest,
    resolve_start,
    rises,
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


# ---- a start marked after midnight (a tail)

NEXT = date(2026, 9, 23)
AFTER = date(2026, 9, 24)


def _marked(**kw) -> ChapterStart:
    return ChapterStart(after_midnight=True, **kw)


def _tails_template() -> Template:
    return Template(
        id="t",
        name="t",
        chapters=[
            Chapter(id="a", name="A", start=ChapterStart(kind="clock", time="06:45")),
            Chapter(id="n", name="N", start=ChapterStart(kind="clock", time="23:30")),
            Chapter(id="t1", name="T1", start=_marked(kind="clock", time="01:00"), end=ChapterStart(kind="clock", time="02:30")),
            Chapter(id="t3", name="T3", start=_marked(kind="clock", time="03:00")),
        ],
    )


def test_a_marked_clock_start_is_the_next_days():
    t = Template(
        id="t",
        name="t",
        chapters=[
            Chapter(id="late", name="L", start=ChapterStart(kind="clock", time="23:30")),
            Chapter(id="m", name="M", start=_marked(kind="clock", time="01:00")),
        ],
    )
    res = resolve_day(DAY, t, None, Settings(), TZ, SUN)
    assert [r.chapter_id for r in res] == ["late", "m"]
    m = res[1]
    assert m.start == "2026-09-23T01:00:00-07:00" and m.nominal == m.start
    assert (m.day, m.tail) == ("2026-09-22", True)
    assert (res[0].day, res[0].tail) == ("2026-09-22", False)
    assert has_tails(res) and not has_tails(res[:1])


def test_a_marked_sunrise_is_tomorrows_sunrise():
    r = _row(_one(_marked(kind="sun", sun_event="sunrise"), None))
    assert datetime.fromisoformat(r.start) == SUN.resolve(NEXT, "sunrise", None, "setting", 0)
    assert r.start.startswith("2026-09-23T") and r.tail


def test_a_marked_sun_start_with_no_crossing_falls_back_on_the_next_day():
    class NoSun:
        def resolve(self, *a):
            return None

    t = _one(_marked(kind="sun", sun_event="sunrise", latest="02:15"), None)
    r = next(iter(resolve_day(DAY, t, None, Settings(), TZ, NoSun())))
    assert r.start == "2026-09-23T02:15:00-07:00"


def test_a_marked_waiting_start_reads_both_times_on_the_next_day():
    r = _row(_one(_marked(kind="asleep", earliest="00:30", latest="05:00"), None))
    assert r.start is None and r.pending_condition and r.tail
    assert r.nominal == "2026-09-23T00:30:00-07:00"
    assert r.latest == "2026-09-23T05:00:00-07:00"


def test_a_tails_end_counts_from_its_own_start():
    start = _marked(kind="clock", time="01:00")
    assert _row(_one(start, ChapterStart(kind="clock", time="00:30"))).end == "2026-09-24T00:30:00-07:00"
    assert _row(_one(start, ChapterStart(kind="clock", time="01:00"))).end == "2026-09-24T01:00:00-07:00"
    assert _row(_one(start, ChapterStart(kind="clock", time="06:00"))).end == "2026-09-23T06:00:00-07:00"
    sunrise = _row(_one(start, ChapterStart(kind="sun", sun_event="sunrise")))
    assert datetime.fromisoformat(sunrise.end) == SUN.resolve(NEXT, "sunrise", None, "setting", 0)
    waiting = _row(_one(start, ChapterStart(kind="asleep", earliest="00:30", latest="07:00")))
    assert waiting.end_pending and waiting.end_latest == "2026-09-24T07:00:00-07:00"


def test_a_tails_hold_counts_from_its_own_start():
    start = datetime(2026, 9, 23, 1, 0, tzinfo=TZ)
    assert hold_end(DAY, start, "06:00", TZ, tail=True) == datetime(2026, 9, 23, 6, 0, tzinfo=TZ)
    assert hold_end(DAY, start, "00:30", TZ, tail=True) == datetime(2026, 9, 24, 0, 30, tzinfo=TZ)
    assert hold_end(DAY, start, "01:00", TZ, tail=True) == datetime(2026, 9, 24, 1, 0, tzinfo=TZ)
    assert hold_end(DAY, start, None, TZ, tail=True) is None
    # an unmarked row is read on the list's day, as before
    evening = datetime(2026, 9, 22, 23, 0, tzinfo=TZ)
    assert hold_end(DAY, evening, "06:00", TZ) == datetime(2026, 9, 23, 6, 0, tzinfo=TZ)
    assert hold_end(DAY, evening, "23:30", TZ) == datetime(2026, 9, 22, 23, 30, tzinfo=TZ)


def _seed_templates() -> list[Template]:
    out = []
    for ref in resources.files("cadence").joinpath("seed_data").iterdir():
        if ref.name.endswith(".json"):
            out += [Template(**t) for t in json.loads(ref.read_text()).get("templates", [])]
    return out


def test_unmarked_rows_resolve_as_before():
    seeds = _seed_templates()
    assert seeds
    for template in seeds:
        for offset in (0, 30, 90, 200):
            day = DAY + timedelta(days=offset)
            res = resolve_day(day, template, None, Settings(), TZ, SUN)
            assert res and not has_tails(res)
            by_id = {c.id: c for c in template.chapters}
            for r in res:
                ch = by_id[r.chapter_id]
                start, nominal = resolve_start(ch.start, day, TZ, SUN)
                assert (r.day, r.tail) == (day.isoformat(), False)
                assert r.start == (start.isoformat() if start else None) and r.nominal == nominal.isoformat()
                if ch.end is not None:
                    end, latest = resolve_end(ch.end, day, start or nominal, TZ, SUN)
                    assert r.end == (end.isoformat() if end else None)
                    assert r.end_latest == (latest.isoformat() if latest else None)
                else:
                    assert r.end is None


def _list_with_tails() -> list:
    return resolve_day(DAY, _tails_template(), None, Settings(), TZ, SUN)


def _at(day: date, hh: int, mm: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=TZ)


def test_of_the_night_is_yesterdays_last_started_row_when_there_are_no_tails():
    for template in _seed_templates() + [tmpl(), _ending_template()]:
        rows = resolve_day(DAY, template, None, Settings(), TZ, SUN)
        expected = [r for r in rows if r.enabled and r.start]
        expected = expected[-1] if expected else None
        for bound in (None, _at(NEXT, 6, 45), _at(NEXT, 0, 5)):
            for minutes in range(0, 24 * 60, 30):
                now = _at(NEXT, 0) + timedelta(minutes=minutes)
                assert of_the_night(rows, now, bound) is expected


def _ending_template() -> Template:
    return Template(
        id="t",
        name="t",
        chapters=[
            Chapter(id="a", name="A", start=ChapterStart(kind="clock", time="08:00")),
            Chapter(id="b", name="B", start=ChapterStart(kind="clock", time="12:00"), end=ChapterStart(kind="clock", time="14:00")),
        ],
    )


def test_of_the_night_walks_the_tails_in_order():
    rows = _list_with_tails()
    ids = [r.chapter_id for r in rows]
    assert ids == ["a", "n", "t1", "t3"]
    walk = lambda now: of_the_night(rows, now, None)  # noqa: E731
    assert walk(_at(NEXT, 0, 30)).chapter_id == "n"
    assert walk(_at(NEXT, 0, 59)).chapter_id == "n"
    assert walk(_at(NEXT, 1, 0)).chapter_id == "t1"
    assert walk(_at(NEXT, 2, 29)).chapter_id == "t1"
    assert walk(_at(NEXT, 2, 30)) is None  # t1 has ended, and "n" does not come back
    assert walk(_at(NEXT, 2, 59)) is None
    assert walk(_at(NEXT, 3, 0)).chapter_id == "t3"
    assert walk(_at(NEXT, 5, 0)).chapter_id == "t3"  # t3 has no end


def test_of_the_night_stops_at_the_bound():
    rows = _list_with_tails()
    bound = _at(NEXT, 2, 0)
    assert of_the_night(rows, _at(NEXT, 3, 30), bound) is None  # t3 never; t1 has ended and "n" does not come back
    assert of_the_night(rows, _at(NEXT, 1, 30), bound).chapter_id == "t1"
    exact = _at(NEXT, 1, 0)  # a tail starting exactly at the bound loses
    assert of_the_night(rows, _at(NEXT, 1, 30), exact).chapter_id == "n"
    assert of_the_night(rows, _at(NEXT, 0, 30), exact).chapter_id == "n"


def test_of_the_night_skips_a_disabled_or_waiting_tail():
    t = _tails_template()
    t.chapters[2].enabled = False
    rows = resolve_day(DAY, t, None, Settings(), TZ, SUN)
    assert of_the_night(rows, _at(NEXT, 1, 30), None).chapter_id == "n"
    t = _one(_marked(kind="asleep", earliest="00:30", latest="05:00"), None)
    assert of_the_night(resolve_day(DAY, t, None, Settings(), TZ, SUN), _at(NEXT, 1, 0), None) is None


def test_next_of_the_night():
    rows = _list_with_tails()
    assert next_of_the_night(rows, _at(NEXT, 0, 10), None).chapter_id == "t1"
    assert next_of_the_night(rows, _at(NEXT, 1, 0), None).chapter_id == "t3"  # a start at `now` has come
    assert next_of_the_night(rows, _at(NEXT, 1, 30), None).chapter_id == "t3"
    assert next_of_the_night(rows, _at(NEXT, 3, 0), None) is None
    assert next_of_the_night(rows, _at(NEXT, 0, 10), _at(NEXT, 1, 0)) is None  # t1 starts at the bound
    assert next_of_the_night(rows, _at(NEXT, 1, 30), _at(NEXT, 4, 0)).chapter_id == "t3"
    assert next_of_the_night(rows, _at(NEXT, 1, 30), _at(NEXT, 3, 0)) is None
    assert next_of_the_night(resolve_day(DAY, tmpl(), None, Settings(), TZ, SUN), _at(NEXT, 0, 10), None) is None


def test_a_marked_clock_start_at_midnight_and_just_before_noon_is_the_next_days():
    for hhmm in ("00:00", "11:59"):
        r = _row(_one(_marked(kind="clock", time=hhmm), None))
        assert r.start == f"2026-09-23T{hhmm}:00-07:00" and r.nominal == r.start
        assert (r.day, r.tail) == ("2026-09-22", True)


def test_a_marked_start_on_a_daylight_saving_change_day_reads_that_days_clock():
    """The day after is a change day in New York (Vancouver's clock no longer falls back): 8 March 2026 springs forward
    (02:00 is 03:00), 1 November 2026 falls back (02:00 is 01:00 again). A marked 01:30 start and its 06:00 end are read on
    that day, each with its own offset; a marked sunrise is that day's sunrise; a hold counts from the start's own date."""
    ny = ZoneInfo("America/New_York")
    sun = Sun(40.7128, -74.0060, "America/New_York")
    t = _one(_marked(kind="clock", time="01:30"), ChapterStart(kind="clock", time="06:00"))
    spring, fall = date(2026, 3, 7), date(2026, 10, 31)
    r = next(iter(resolve_day(spring, t, None, Settings(), ny, sun)))
    assert (r.start, r.end, r.day) == ("2026-03-08T01:30:00-05:00", "2026-03-08T06:00:00-04:00", "2026-03-07")
    assert hold_end(spring, datetime.fromisoformat(r.start), "05:00", ny, tail=True) == datetime(2026, 3, 8, 5, 0, tzinfo=ny)
    r = next(iter(resolve_day(fall, t, None, Settings(), ny, sun)))
    assert (r.start, r.end, r.day) == ("2026-11-01T01:30:00-04:00", "2026-11-01T06:00:00-05:00", "2026-10-31")
    for d in (spring, fall):
        r = next(iter(resolve_day(d, _one(_marked(kind="sun", sun_event="sunrise"), None), None, Settings(), ny, sun)))
        assert datetime.fromisoformat(r.start) == sun.resolve(d + timedelta(days=1), "sunrise", None, "setting", 0)
        assert r.start.startswith((d + timedelta(days=1)).isoformat()) and r.tail


def test_a_marked_rising_sun_angle_is_the_next_mornings():
    start = _marked(kind="sun", sun_event="elevation", elevation=-6, direction="rising", offset_minutes=10)
    r = _row(_one(start, None))
    assert datetime.fromisoformat(r.start) == SUN.resolve(NEXT, "elevation", -6, "rising", 10)
    assert r.start.startswith("2026-09-23T0") and (r.day, r.tail) == ("2026-09-22", True)
    assert datetime.fromisoformat(r.start) < SUN.event(NEXT, "sunrise")  # (on the way up, before the sun is)


def test_a_waiting_ends_earliest_is_resolved_as_its_latest_is():
    """The earliest comes with a hard latest only; one at or before the floor (the chapter's start) is the next day's; a fixed end
    has none."""
    door = {"kind": "sensor", "entity_id": "binary_sensor.door"}
    floor = datetime(2026, 9, 22, 20, 0, tzinfo=TZ)
    wait = ChapterStart(**door, earliest="21:00", latest="23:00")
    assert resolve_end_earliest(wait, DAY, floor, TZ) == datetime(2026, 9, 22, 21, 0, tzinfo=TZ)
    assert resolve_end(wait, DAY, floor, TZ, SUN)[1] == datetime(2026, 9, 22, 23, 0, tzinfo=TZ)
    morning = ChapterStart(**door, earliest="19:00", latest="22:00")  # at or before the start: the next day's, as the latest is
    assert resolve_end_earliest(morning, DAY, floor, TZ) == datetime(2026, 9, 23, 19, 0, tzinfo=TZ)
    assert resolve_end(morning, DAY, floor, TZ, SUN)[1] == datetime(2026, 9, 23, 22, 0, tzinfo=TZ)
    assert resolve_end_earliest(ChapterStart(**door, earliest="21:00"), DAY, floor, TZ) is None  # no hard latest
    assert resolve_end_earliest(ChapterStart(**door, latest="23:00"), DAY, floor, TZ) is None
    assert resolve_end_earliest(ChapterStart(kind="clock", time="22:00"), DAY, floor, TZ) is None


# ---- a start by light ------------------------------------------------------------------------------------------------

WINTER = date(2026, 12, 23)


def _dusk(**kw):
    return ChapterStart(kind="sun", sun_event="dusk", light_lux=40, **kw)


def _on(day, h, m, tz=TZ):
    return datetime(day.year, day.month, day.day, h, m, tzinfo=tz)


def test_the_window_is_three_hours_to_the_sun_time():
    sun_at = _on(WINTER, 16, 48)
    assert light_window(_dusk(), WINTER, sun_at, TZ) == (_on(WINTER, 13, 48), sun_at)


def test_the_three_hours_are_elapsed_time_across_a_clock_change():
    ny = ZoneInfo("America/New_York")
    day = date(2026, 3, 8)  # clocks go forward at 02:00: three elapsed hours before 05:30 is 01:30 (by the wall clock it would be 02:30)
    sun_at = _on(day, 5, 30, ny)
    opens, closes = light_window(ChapterStart(kind="sun", sun_event="sunrise", light_lux=40), day, sun_at, ny)
    assert closes == sun_at
    assert (sun_at.astimezone(UTC) - opens.astimezone(UTC)).total_seconds() == 3 * 3600
    assert opens.isoformat() == "2026-03-08T01:30:00-05:00"


def test_not_before_is_compared_in_elapsed_time_inside_a_clock_change_hour():
    """When the clocks go back, 01:00 to 02:00 comes twice. "Not before" is compared with the three-hour mark and the sun time as
    moments, not as wall-clock readings: 01:45 (the first one, summer time) is before a sun time at 01:30 (the second one,
    winter time), and before a mark at 01:30 (the second)."""
    ny = ZoneInfo("America/New_York")
    day = date(2026, 11, 1)  # clocks go back at 02:00 summer time, to 01:00
    start = ChapterStart(kind="sun", sun_event="sunrise", light_lux=40, light_not_before="01:45")
    sun_at = datetime(2026, 11, 1, 6, 30, tzinfo=UTC).astimezone(ny)  # 01:30, the second one
    assert sun_at.fold == 1
    opens, closes = light_window(start, day, sun_at, ny)  # by the wall clock 01:45 is after 01:30: no stretch at all
    assert closes == sun_at and opens.isoformat() == "2026-11-01T01:45:00-04:00"
    sun_at = datetime(2026, 11, 1, 9, 30, tzinfo=UTC).astimezone(ny)  # 04:30: the three-hour mark is 01:30, the second one
    opens, closes = light_window(start, day, sun_at, ny)  # by the wall clock 01:45 is after the mark: a stretch 3 h 45 min long
    assert (sun_at.astimezone(UTC) - opens.astimezone(UTC)).total_seconds() == 3 * 3600
    assert opens.isoformat() == "2026-11-01T01:30:00-05:00"


def test_not_before_narrows_it_and_can_close_it():
    sun_at = _on(WINTER, 16, 48)
    assert light_window(_dusk(light_not_before="15:00"), WINTER, sun_at, TZ) == (_on(WINTER, 15, 0), sun_at)
    assert light_window(_dusk(light_not_before="12:00"), WINTER, sun_at, TZ) == (_on(WINTER, 13, 48), sun_at)  # before the mark: no change
    assert light_window(_dusk(light_not_before="16:48"), WINTER, sun_at, TZ) is None
    assert light_window(_dusk(light_not_before="17:00"), WINTER, sun_at, TZ) is None
    assert light_window(_dusk(light_not_before="16:47"), WINTER, sun_at, TZ) == (_on(WINTER, 16, 47), sun_at)


def test_not_before_is_read_on_the_sun_time_s_own_date():
    sun_at = _on(date(2026, 12, 24), 7, 55)  # a dawn on the day after the row's own day
    start = ChapterStart(kind="sun", sun_event="dawn", light_lux=200, light_not_before="06:00")
    assert light_window(start, WINTER, sun_at, TZ) == (_on(date(2026, 12, 24), 6, 0), sun_at)


def test_a_not_before_that_is_not_a_time_is_ignored():
    sun_at = _on(WINTER, 16, 48)
    assert light_window(_dusk(light_not_before="soon"), WINTER, sun_at, TZ) == (_on(WINTER, 13, 48), sun_at)


def test_no_light_level_no_window():
    sun_at = _on(WINTER, 16, 48)
    assert light_window(ChapterStart(kind="sun", sun_event="dusk"), WINTER, sun_at, TZ) is None
    assert light_window(ChapterStart(kind="sun", sun_event="dusk", light_not_before="15:00"), WINTER, sun_at, TZ) is None
    assert light_window(ChapterStart(kind="clock", time="16:48", light_lux=40), WINTER, sun_at, TZ) is None


def test_falling_and_rising():
    falling = [
        ChapterStart(kind="sun", sun_event="sunset"),
        ChapterStart(kind="sun", sun_event="dusk"),
        ChapterStart(kind="sun", sun_event="elevation", elevation=-5, direction="setting"),
        ChapterStart(kind="sun", sun_event="elevation", elevation=-5),  # setting is the default direction
    ]
    rising = [
        ChapterStart(kind="sun", sun_event="sunrise"),
        ChapterStart(kind="sun", sun_event="dawn"),
        ChapterStart(kind="sun", sun_event="elevation", elevation=3, direction="rising"),
    ]
    assert all(light_falls(s) and not rises(s) for s in falling)
    assert all(not light_falls(s) and rises(s) for s in rising)


def test_light_says():
    falling = _dusk()
    assert light_says(falling, 39.9) is True
    assert light_says(falling, 40) is False
    assert light_says(falling, 40.1) is False
    assert light_says(falling, None) is False
    rising = ChapterStart(kind="sun", sun_event="sunrise", light_lux=40)
    assert light_says(rising, 40.1) is True
    assert light_says(rising, 40) is False
    assert light_says(rising, 39.9) is False
    assert light_says(rising, None) is False
    assert light_says(ChapterStart(kind="sun", sun_event="dusk"), 0) is False  # no light level


def _light_row(chapters, cid, day=WINTER):
    template = Template(id="t", name="t", chapters=chapters)
    return next(r for r in resolve_day(day, template, None, Settings(), TZ, SUN) if r.chapter_id == cid)


def test_a_light_start_resolves_as_its_sun_start_with_its_window():
    plain = _light_row([Chapter(id="d", name="D", start=ChapterStart(kind="sun", sun_event="dusk", offset_minutes=10))], "d")
    light = _light_row([Chapter(id="d", name="D", start=ChapterStart(kind="sun", sun_event="dusk", offset_minutes=10, light_lux=40))], "d")
    assert light.pending_condition is False
    assert light.light_from == (datetime.fromisoformat(plain.start) - timedelta(hours=3)).isoformat()
    assert light.model_dump() == {**plain.model_dump(), "light_from": light.light_from}
    narrowed = _light_row(
        [Chapter(id="d", name="D", start=ChapterStart(kind="sun", sun_event="dusk", offset_minutes=10, light_lux=40, light_not_before="16:00"))], "d"
    )
    assert narrowed.light_from == _on(WINTER, 16, 0).isoformat()  # this dusk is after 18:00: three hours before it is earlier
    assert narrowed.start == plain.start


def test_rows_without_a_light_level_resolve_as_before():
    old_keys = {
        "chapter_id", "ref", "name", "kind", "start", "nominal", "end", "end_pending", "end_latest", "end_kind", "pending_condition",
        "latest", "fade_minutes", "color", "variants", "forced_variant", "enabled", "note", "source", "music", "music_name", "hold",
        "held_by", "start_entity", "day", "tail",
    }  # what a row without a waiting end dumped before the light keys (end_earliest drops when unset)
    for template in _seed_templates():
        rows = resolve_day(WINTER, template, None, Settings(), TZ, SUN)
        assert rows
        for r in rows:
            assert r.light_from is None
            assert set(r.model_dump()) <= old_keys | {"end_earliest"}
            assert "light_from" not in r.model_dump()
            assert "light_from" not in r.model_dump_json()


def test_a_light_level_on_a_start_that_is_not_by_the_sun_gives_no_window():
    row = _light_row([Chapter(id="c", name="C", start=ChapterStart(kind="clock", time="17:00", light_lux=40))], "c")
    assert row.light_from is None and "light_from" not in row.model_dump()


def test_a_marked_light_start_has_its_window_on_the_next_day():
    start = ChapterStart(kind="sun", sun_event="dawn", after_midnight=True, light_lux=200)
    plain = ChapterStart(kind="sun", sun_event="dawn", after_midnight=True)
    row = _light_row([Chapter(id="w", name="W", start=start)], "w")
    ref = _light_row([Chapter(id="w", name="W", start=plain)], "w")
    assert row.start == ref.start and row.start.startswith("2026-12-24T")  # the dawn of the next day
    assert row.light_from == (datetime.fromisoformat(row.start) - timedelta(hours=3)).isoformat()
    assert row.light_from.startswith("2026-12-24T")
    assert row.model_dump() == {**ref.model_dump(), "light_from": row.light_from}
