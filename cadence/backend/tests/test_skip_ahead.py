"""Skip ahead: a chapter of today started early stays on, and what it jumps over does not run that day. The early start is
remembered beside the starts of the chapters that wait, and applied where a day's rows are made (`DayRows.rows_of`)."""

from __future__ import annotations

from datetime import datetime

from cadence.engine.schedule import still_to_come
from cadence.models import ChapterHold, ChapterStart

from .test_after_midnight import _scene, _sent
from .test_chapter_ends import _asleep, _ch, _chapter, _template, _tick, at, clock
from .test_engine import _configure

HALL = "binary_sensor.hall"
WHILE_HALL = ChapterHold(entity_id=HALL, while_state="on")
NIGHTLIGHT = ChapterStart(kind="asleep", earliest="21:00", latest="23:55")


def _on(name: str) -> tuple:
    return ("scene", "turn_on", {"entity_id": f"scene.{name}"}, None)


def _day(engine, fake_ha, *extra, **fields) -> None:
    """Morning 07:00, Lunch 11:45, Afternoon 13:15, Dinner 17:00 and Evening 18:30, each with a keypad scene of its own name.
    `fields`: more of one of them, by its id."""
    _configure(engine, fake_ha)
    starts = {"morning": "07:00", "lunch": "11:45", "afternoon": "13:15", "dinner": "17:00", "evening": "18:30"}
    for name in (*starts, "nightlight", "late"):
        _scene(engine, fake_ha, name, name)
    fake_ha.set(HALL, "off")
    _template(engine, *(_ch(cid, clock(t), cid, **fields.get(cid, {})) for cid, t in starts.items()), *extra)


def _early(engine, chapter_id: str, when: datetime) -> None:
    engine.remembered.early[engine.rows.key(when.date(), chapter_id)] = when.isoformat()


# ----------------------------------------------------------------------------------------------- an early start holds


async def test_the_clock_passes_what_was_skipped(engine, fake_ha):
    _day(engine, fake_ha)
    await _tick(engine, at(16, 40))
    _early(engine, "evening", at(16, 41))
    assert _sent(await _tick(engine, at(16, 41))) == [_on("evening")]
    assert _sent(await _tick(engine, at(17, 0))) == []  # Dinner was jumped over
    assert _sent(await _tick(engine, at(18, 30))) == []  # its own time
    assert _chapter(engine) == "evening"


async def test_the_chapter_after_it_starts_on_time(engine, fake_ha):
    _day(engine, fake_ha)
    await _tick(engine, at(11, 19))
    _early(engine, "lunch", at(11, 20))
    assert _sent(await _tick(engine, at(11, 20))) == [_on("lunch")]
    assert engine.last_status.next_chapter["id"] == "afternoon"
    assert _sent(await _tick(engine, at(13, 14))) == []
    assert _sent(await _tick(engine, at(13, 15))) == [_on("afternoon")]


async def test_a_skipped_chapter_is_not_next(engine, fake_ha):
    _day(engine, fake_ha, _ch("late", clock("21:00"), "late"))
    _early(engine, "evening", at(16, 41))
    await _tick(engine, at(16, 42))
    assert engine.last_status.next_chapter["id"] == "late"
    assert [r.chapter_id for r in engine.last_status.timeline if not r.enabled] == ["dinner"]


async def test_a_waiting_chapter_started_early(engine, fake_ha):
    """The sensor it waits for says so later: nothing more happens."""
    _day(engine, fake_ha, _ch("nightlight", NIGHTLIGHT, "nightlight"))
    _asleep(engine)
    fake_ha.set("binary_sensor.asleep", "off")
    await _tick(engine, at(19, 59))
    _early(engine, "nightlight", at(20, 0))
    assert _sent(await _tick(engine, at(20, 0))) == [_on("nightlight")]
    fake_ha.set("binary_sensor.asleep", "on")
    assert _sent(await _tick(engine, at(21, 30))) == [] and _sent(await _tick(engine, at(23, 56))) == []
    assert _chapter(engine) == "nightlight"


async def test_a_hold_does_not_keep_an_early_chapter_back(engine, fake_ha):
    _day(engine, fake_ha, lunch={"hold": WHILE_HALL})
    fake_ha.set(HALL, "on")
    await _tick(engine, at(13, 20))
    assert _chapter(engine) == "lunch" and engine.chapter_holds.active is not None
    _early(engine, "afternoon", at(13, 21))
    assert _sent(await _tick(engine, at(13, 21))) == [_on("afternoon")]
    assert engine.chapter_holds.active is None and _sent(await _tick(engine, at(13, 40))) == []


async def test_a_jumped_chapters_hold_holds_nothing(engine, fake_ha):
    _day(engine, fake_ha, _ch("late", clock("21:00"), "late"), dinner={"hold": WHILE_HALL})
    fake_ha.set(HALL, "on")
    await _tick(engine, at(16, 40))
    _early(engine, "evening", at(16, 41))
    await _tick(engine, at(16, 41))
    assert _sent(await _tick(engine, at(17, 1))) == [] and _chapter(engine) == "evening"
    assert _sent(await _tick(engine, at(21, 1))) == [_on("late")]


async def test_its_own_end_still_comes(engine, fake_ha):
    _day(engine, fake_ha, evening={"end": clock("22:00")})
    await _tick(engine, at(17, 29))
    _early(engine, "evening", at(17, 30))
    await _tick(engine, at(21, 59))
    assert _chapter(engine) == "evening"
    await _tick(engine, at(22, 1))
    assert _chapter(engine) is None


async def test_still_to_come(engine, fake_ha):
    _day(engine, fake_ha)

    def left(when: datetime) -> list[str]:
        return [r.chapter_id for r in still_to_come(engine.rows.resolve(when.date(), engine.settings(), live=True)[2], when)]

    await _tick(engine, at(16, 40))
    assert left(at(16, 40)) == ["dinner", "evening"]
    assert left(at(6, 0)) == ["morning", "lunch", "afternoon", "dinner", "evening"]
    _early(engine, "evening", at(16, 41))
    assert left(at(16, 41)) == []


async def test_early_starts_are_kept_only_while_there_are_any(engine, fake_ha):
    """A site on which nobody skips saves the record it always has; the day after next they are forgotten."""
    _day(engine, fake_ha)
    await _tick(engine, at(16, 40))
    assert engine.remembered.stored()[-1] is None
    _early(engine, "evening", at(16, 41))
    engine.remembered.prune(at(9, day=23).date())
    assert engine.remembered.stored()[-1] == {"2026-09-22|evening": at(16, 41).isoformat()}
    engine.remembered.prune(at(9, day=24).date())
    assert engine.remembered.stored()[-1] is None
