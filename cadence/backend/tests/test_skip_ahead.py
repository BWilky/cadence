"""Skip ahead: a chapter of today started early stays on, and what it jumps over does not run that day. The early start is
remembered beside the starts of the chapters that wait, and applied where a day's rows are made (`DayRows.rows_of`)."""

from __future__ import annotations

from datetime import datetime

from cadence.engine.schedule import still_to_come
from cadence.models import ChapterHold, ChapterMusic, ChapterStart, MusicAction, Variant, VariantCondition
from cadence.services import commands, planner

from .conftest import make_engine
from .test_after_midnight import _scene, _sent
from .test_chapter_ends import _asleep, _ch, _chapter, _journal, _logged, _template, _tick, at, clock
from .test_engine import _configure, _freeze
from .test_presence import _setup as _presence_setup
from .test_publish import _last, _settle
from .test_shared_chapters_api import _app_client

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


# ----------------------------------------------------------------------------------------------- the press


def _fade(name: str, seconds: int) -> tuple:
    return ("lutron_scene_fade", "fade_to_scene", None, {"scene": f"scene.{name}", "duration": seconds})


def _music(calls: list) -> list:
    return [c for c in calls if c[0] == "media_player"]


def _plays(player: str) -> dict:
    return {"music": ChapterMusic(plays=[MusicAction(kind="play", entity_id=player)])}


async def _at_dinner_time(engine, fake_ha, *extra, **fields) -> None:
    """Afternoon runs, at 16:40; Evening's keypad scene can be faded. The clock then stands at 16:41, between two ticks."""
    _day(engine, fake_ha, *extra, **fields)
    fake_ha.lutron_scenes["scene.evening"] = ["light.hall"]
    await _tick(engine, at(16, 40))
    await _settle()
    fake_ha.calls.clear()
    _freeze(engine, at(16, 41))


async def _skip(engine, minutes: float = 0, chapter_id: str = "evening") -> tuple[bool, str]:
    """What the cards send for a skip, and for "Now" during its fade."""
    answer = await engine.by_request.look(chapter_id, None, fade_minutes=minutes, music="once")
    await _settle()
    return answer


async def test_skip_with_a_fade(engine, fake_ha):
    await _at_dinner_time(engine, fake_ha)
    assert await _skip(engine, 5) == (True, "Evening started early, fading over 5 min")
    assert _sent(fake_ha.calls) == [_fade("evening", 300)]
    st = engine.last_status
    assert st.chapter["id"] == "evening" and st.chapter["by"] == "hand"
    assert st.transition["what"] == "chapter" and st.transition["label"] == "Evening" and st.transition["until"][11:16] == "16:46"
    assert _last(fake_ha, "sensor.cadence_status")[2]["chapter"]["by"] == "hand"
    assert _journal(engine, "chapter")[-1]["by"] == "hand" and _logged(engine, "Started early: 'Evening' · On")
    assert _sent(await _tick(engine, at(17, 0))) == []


async def test_now_during_the_fade(engine, fake_ha):
    """The slow fade stops where it is and the keypad scene is pressed; the music goes on."""
    await _at_dinner_time(engine, fake_ha, evening=_plays("media_player.hall"))
    await _skip(engine, 5)
    assert len(_music(fake_ha.calls)) == 1
    fake_ha.calls.clear()
    _freeze(engine, at(16, 43))
    assert await _skip(engine) == (True, "Applied")
    assert fake_ha.calls == [("lutron_scene_fade", "stop", None, {"entity_id": ["light.hall"]}), _on("evening")]
    assert engine.last_status.transition is None and engine.last_status.chapter["by"] == "hand"


async def test_a_second_press_leaves_the_music(engine, fake_ha):
    """A phone and a wall tablet both ask, and both are answered."""
    await _at_dinner_time(engine, fake_ha, evening=_plays("media_player.hall"))
    assert (await _skip(engine, 5))[0] and (await _skip(engine, 5))[0]
    assert len(_music(fake_ha.calls)) == 1


async def test_music_is_the_new_chapters(engine, fake_ha):
    await _at_dinner_time(engine, fake_ha, _ch("late", clock("21:00"), "late"), evening=_plays("media_player.hall"))
    await _skip(engine)
    assert [c[2] for c in _music(fake_ha.calls)] == [{"entity_id": "media_player.hall"}]
    fake_ha.calls.clear()
    await _skip(engine, chapter_id="late")  # it says nothing of music
    assert _sent(fake_ha.calls) == [_on("late")] and _music(fake_ha.calls) == []


async def test_an_early_start_outlives_a_restart(engine, fake_ha, tmp_path):
    await _at_dinner_time(engine, fake_ha)
    await _skip(engine, 5)
    again = make_engine(engine.store, fake_ha, tmp_path)
    assert _sent(await _tick(again, at(16, 43))) == [] and _chapter(again) == "evening"
    assert _sent(await _tick(again, at(18, 30))) == [] and again.last_status.chapter["by"] == "hand"


async def test_now_after_a_change_by_hand(engine, fake_ha):
    await _at_dinner_time(engine, fake_ha)
    await _skip(engine, 5)
    await fake_ha.fire("switch.led_morning", "on")  # someone presses another keypad scene
    assert engine.hold.active
    await _settle()
    fake_ha.calls.clear()
    await _skip(engine)
    assert not engine.hold.active and _sent(fake_ha.calls) == [_on("evening")]


async def test_a_hold_does_not_stop_a_skip(engine, fake_ha):
    await _at_dinner_time(engine, fake_ha)
    await fake_ha.fire("switch.led_morning", "on")
    assert engine.hold.active
    await _skip(engine)
    assert not engine.hold.active and _on("evening") in fake_ha.calls


async def test_the_look_is_the_ticks(engine, fake_ha):
    """An occupied day gets the look for one, at once and only that one."""
    looks = [
        Variant(key="in", label="Occupied", when=VariantCondition(occupied=True), scene_ids=["evening"]),
        Variant(key="out", label="Vacant", scene_ids=["late"]),
    ]
    await _at_dinner_time(engine, fake_ha, evening={"variants": looks})
    planner.set_occupied(engine, at(16, 41).date(), True)
    await _skip(engine)
    assert _sent(fake_ha.calls) == [_on("evening")]
    assert _sent(await _tick(engine, at(16, 42))) == [] and engine.last_status.variant["key"] == "in"


async def test_a_past_chapter_is_refused(engine, fake_ha):
    await _at_dinner_time(engine, fake_ha)
    assert await _skip(engine, chapter_id="morning") == (False, "'Morning' is not one of today's chapters still to come")
    assert await _skip(engine, chapter_id="none_such") == (False, "")
    assert fake_ha.calls == [] and engine.remembered.early == {}


async def test_a_jumped_chapter_is_refused(engine, fake_ha):
    await _at_dinner_time(engine, fake_ha)
    await _skip(engine)
    assert not (await _skip(engine, chapter_id="dinner"))[0] and _chapter(engine) == "evening"


async def test_a_look_picked_for_a_later_chapter_starts_it(engine, fake_ha):
    looks = [
        Variant(key="low", label="Low", when=VariantCondition(asleep=True), scene_ids=["late"]),
        Variant(key="on", label="On", scene_ids=["evening"]),
    ]
    await _at_dinner_time(engine, fake_ha, evening={"variants": looks, "reevaluate": False})
    assert await engine.by_request.look("evening", "low") == (True, "Evening started early")
    assert _sent(fake_ha.calls) == [_on("late")]
    assert _sent(await _tick(engine, at(17, 0))) == [] and _chapter(engine) == "evening"


async def test_an_empty_building_counts_as_in_use(engine, fake_ha):
    _presence_setup(engine, fake_ha)
    await _tick(engine, at(9, 0))
    await _tick(engine, at(11, 0))
    assert engine.only_occupied.record.state == "empty"
    fake_ha.calls.clear()
    _freeze(engine, at(11, 1))
    assert (await _skip(engine, chapter_id="daytime_pm"))[0]
    assert engine.only_occupied.record.state == "in_use" and _sent(fake_ha.calls) == [_on("day_sunny")]


async def test_started_early_while_cadence_is_off(engine, fake_ha):
    """Its look goes out once, as any look by hand does then; switched on again, it is the chapter that runs."""
    await _at_dinner_time(engine, fake_ha)
    await engine.switch.use("off")
    fake_ha.calls.clear()
    await _skip(engine)
    assert _sent(fake_ha.calls) == [_on("evening")]
    await engine.switch.use("on")
    await _tick(engine, at(17, 5))
    assert _chapter(engine) == "evening"


# ----------------------------------------------------------------------------------------------- back to schedule


async def test_back_to_schedule(engine, fake_ha):
    await _at_dinner_time(engine, fake_ha)
    fake_ha.lutron_scenes["scene.afternoon"] = ["light.hall"]
    await _skip(engine)
    fake_ha.calls.clear()
    _freeze(engine, at(16, 45))
    assert await engine.by_request.back_to_schedule() == (True, "Back to schedule")
    assert _sent(fake_ha.calls) == [_on("afternoon")]  # at once
    assert _chapter(engine) == "afternoon" and "by" not in engine.last_status.chapter
    assert await engine.by_request.back_to_schedule() == (False, "Nothing was started early today")
    assert _sent(await _tick(engine, at(17, 0))) == [_on("dinner")]


async def test_a_template_change_at_once_ends_it(engine, fake_ha):
    await _at_dinner_time(engine, fake_ha)
    await _skip(engine)
    change = {"command": "template", "template_id": "standard_day"}
    assert await commands.handle(engine, {**change, "when": "next_chapter"})
    assert _chapter(engine) == "evening"
    assert await commands.handle(engine, {**change, "when": "now"})
    assert _chapter(engine) == "afternoon" and engine.remembered.early == {}


async def test_the_commands(engine, fake_ha):
    await _at_dinner_time(engine, fake_ha, evening=_plays("media_player.hall"))
    apply = {"command": "apply", "chapter_id": "evening", "variant_key": "", "music": "auto"}
    for bad in ("abc", "-1"):
        assert not await commands.handle(engine, {**apply, "fade_minutes": bad})
        assert engine.last_command["message"] == f"fade_minutes must be a number of minutes, not {bad!r}"
    assert await commands.handle(engine, {**apply, "fade_minutes": "5"})
    assert engine.last_command["message"] == "Evening started early, fading over 5 min"
    assert await commands.handle(engine, {**apply, "fade_minutes": ""})  # at once
    await _settle()
    assert _sent(fake_ha.calls) == [_fade("evening", 300), _on("evening")] and len(_music(fake_ha.calls)) == 1
    assert await commands.handle(engine, {"command": "schedule"})
    assert engine.last_command["message"] == "Back to schedule" and _chapter(engine) == "afternoon"


async def test_the_app_s_own_route(engine, fake_ha):
    """What the pop-up sends where Home Assistant has no status."""
    await _at_dinner_time(engine, fake_ha, evening=_plays("media_player.hall"))
    body = {"chapter_id": "evening", "music": "auto"}
    async with _app_client(engine) as c:
        assert (await c.post("/api/engine/apply", json={**body, "fade_minutes": -1})).status_code == 400
        for fade in (5, 0):
            assert (await c.post("/api/engine/apply", json={**body, "fade_minutes": fade})).status_code == 200
    await _settle()
    assert _sent(fake_ha.calls) == [_fade("evening", 300), _on("evening")] and len(_music(fake_ha.calls)) == 1


async def test_after_midnight_there_is_no_schedule_to_go_back_to(engine, fake_ha):
    """The day's last chapter, started early, runs on into the next day: the cards offer Back to schedule by this word."""
    await _at_dinner_time(engine, fake_ha)
    await _skip(engine)
    assert engine.last_status.chapter["by"] == "hand"
    await _tick(engine, at(0, 30, day=23))
    assert engine.last_status.carried and "by" not in engine.last_status.chapter
    assert await engine.by_request.back_to_schedule() == (False, "Nothing was started early today")
