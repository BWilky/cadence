"""Music belongs to the chapter.

A chapter's music runs once, when the chapter comes on. Its looks carry lights and lamps only, so a change of look
never touches what plays. A chapter may hold music choices: other music for the days that pass their conditions.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from cadence.api.routes import build_router
from cadence.engine.engine import KIND_PLAN, KIND_SCENE, KIND_TEMPLATE
from cadence.engine.reporting.publish import STATUS_ENTITY
from cadence.migrate import migrate_music
from cadence.models import ChapterMusic, MusicChoice, Template
from cadence.seed import load_seed
from cadence.services import commands, conditions, day_views, planner
from cadence.store import KIND_RUNTIME

from . import test_named_looks as nl
from .conftest import make_engine
from .test_engine import TZ, _configure, _freeze
from .test_publish import _give_music, _last, _settle

ZONE = "media_player.zone_a"
COFFEE = {"kind": "spotify_context", "entity_id": "media_player.spotify", "label": "Coffee", "media_content_id": "spotify:playlist:coffee"}
CHRISTMAS = {"kind": "spotify_context", "entity_id": "media_player.spotify", "label": "Christmas", "media_content_id": "spotify:playlist:xmas"}
FADE_UP = {"kind": "volume_fade", "entity_id": ZONE, "volume": 0.3, "minutes": 0, "from_zero": True}
LOUDER = {"kind": "volume_set", "entity_id": ZONE, "volume": 0.6}
PLAY = ("spotifyplus", "player_media_play_context")
DECEMBER = {"kind": "date_range", "start": "12-01", "end": "12-26"}


def _started(fake_ha) -> list[str]:
    """The playlists started, in order."""
    return [c[3]["context_uri"].rsplit(":", 1)[-1] for c in fake_ha.calls if c[:2] == PLAY]


def _volumes(fake_ha) -> list[float]:
    return [c[3]["volume_level"] for c in fake_ha.calls if c[:2] == ("media_player", "volume_set") and c[2] == {"entity_id": ZONE}]


def _media(fake_ha) -> list:
    return [c for c in fake_ha.calls if c[0] in ("media_player", "spotifyplus")]


async def _tick(engine):
    await engine.tick()
    await _settle()


@pytest.fixture
async def daytime(engine, fake_ha):
    """A sunny morning with the sky followed at once, and music on the morning's Daytime chapter."""
    _configure(engine, fake_ha)
    s = engine.settings()
    s.sky.smooth_minutes = 0
    s.sky.min_stay_minutes = 0
    engine.save_settings(s)
    _give_music(engine, "daytime_am", [FADE_UP, COFFEE])
    yield engine
    engine.exec.cancel_all_fades()


# ----------------------------------------------------------------------------- once, when the chapter comes on
async def test_the_chapters_music_starts_when_the_chapter_comes_on(daytime, fake_ha):
    _freeze(daytime, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await _tick(daytime)
    assert _started(fake_ha) == ["coffee"]
    assert _volumes(fake_ha)[0] == 0.0 and _volumes(fake_ha)[-1] == 0.3  # the zone comes in from silence
    await _tick(daytime)
    assert _started(fake_ha) == ["coffee"]  # another tick starts nothing


async def test_a_change_of_look_does_not_touch_the_music(daytime, fake_ha):
    _freeze(daytime, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await _tick(daytime)
    before = len(_media(fake_ha))
    fake_ha.set("sensor.lux", "100")
    _freeze(daytime, datetime(2026, 9, 22, 9, 20, tzinfo=TZ))
    await _tick(daytime)
    assert daytime.look_on.record["variant_key"] == "cloudy"  # the look did change, inside the same chapter
    assert ("scene", "turn_on", {"entity_id": "scene.day_cloudy"}, None) in fake_ha.calls
    assert len(_media(fake_ha)) == before  # not a volume, not a playlist: nothing


async def test_the_next_chapter_starts_its_own_music_and_one_without_leaves_it(daytime, fake_ha):
    _give_music(daytime, "daytime_pm", [CHRISTMAS])
    _freeze(daytime, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await _tick(daytime)
    _freeze(daytime, datetime(2026, 9, 22, 12, 0, tzinfo=TZ))  # Lunch: no music of its own
    await _tick(daytime)
    assert _started(fake_ha) == ["coffee"]
    assert daytime.look_on.record["chapter_id"] == "meal_lunch" and daytime.look_on.record["music"]["ran"] is False
    _freeze(daytime, datetime(2026, 9, 22, 13, 30, tzinfo=TZ))  # the afternoon: its own
    await _tick(daytime)
    assert _started(fake_ha) == ["coffee", "xmas"]


async def test_a_restart_does_not_start_the_music_again(daytime, store, fake_ha, tmp_path):
    _freeze(daytime, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await _tick(daytime)
    again = make_engine(store, fake_ha, tmp_path)
    _freeze(again, datetime(2026, 9, 22, 9, 5, tzinfo=TZ))
    await _tick(again)
    assert _started(fake_ha) == ["coffee"]


async def test_a_look_applied_before_chapters_had_music_counts_as_its_music_started(daytime, store, fake_ha, tmp_path):
    _freeze(daytime, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await _tick(daytime)
    rt = store.get(KIND_RUNTIME, "state")
    del rt["applied"]["music"]
    rt["applied"]["music_scenes"] = ["day_sunny"]  # as 0.12 and earlier remembered it
    store.put(KIND_RUNTIME, "state", rt)
    again = make_engine(store, fake_ha, tmp_path)  # the upgrade
    _freeze(again, datetime(2026, 9, 22, 9, 5, tzinfo=TZ))
    await _tick(again)
    assert await commands.handle(again, {"command": "apply", "chapter_id": "daytime_am", "variant_key": "cloudy"})
    await _settle()
    assert _started(fake_ha) == ["coffee"]  # the upgrade itself does not start the playlist again


# ----------------------------------------------------------------------------- by hand
async def test_picking_a_look_by_hand_leaves_the_music_and_starting_the_chapter_runs_it(daytime, fake_ha):
    _freeze(daytime, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await _tick(daytime)
    assert await commands.handle(daytime, {"command": "apply", "chapter_id": "daytime_am", "variant_key": "cloudy"})
    await _settle()
    assert daytime.look_on.record["variant_key"] == "cloudy" and _started(fake_ha) == ["coffee"]
    assert await commands.handle(daytime, {"command": "apply", "chapter_id": "daytime_am"})  # "start this chapter now"
    await _settle()
    assert _started(fake_ha) == ["coffee", "coffee"]


async def test_a_look_of_another_chapter_picked_by_hand_brings_that_chapters_music(daytime, fake_ha):
    _give_music(daytime, "daytime_pm", [CHRISTMAS])
    _freeze(daytime, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await _tick(daytime)
    assert await commands.handle(daytime, {"command": "apply", "chapter_id": "daytime_pm", "variant_key": "cloudy"})
    await _settle()
    assert _started(fake_ha) == ["coffee", "xmas"]


# ----------------------------------------------------------------------------- an empty building
async def test_music_waits_for_someone_and_starts_once(engine, fake_ha):
    from .test_presence import SENSOR, _setup

    _setup(engine, fake_ha)  # run only when occupied, nobody there, 09:00
    _give_music(engine, "daytime_am", [COFFEE])
    await _tick(engine)
    assert engine.only_occupied.record.state == "empty" and _started(fake_ha) == []
    await fake_ha.fire(SENSOR, "on")
    await _tick(engine)
    assert engine.only_occupied.record.state == "in_use" and _started(fake_ha) == ["coffee"]  # the lights and the music together
    # They leave, the building goes dark, they come back in the same chapter: the lights return, the music was never stopped.
    engine.only_occupied.empty(engine.now(), None)
    await fake_ha.fire(SENSOR, "off")
    await _tick(engine)
    assert engine.only_occupied.record.state == "empty"
    await fake_ha.fire(SENSOR, "on")
    await _tick(engine)
    assert engine.only_occupied.record.state == "in_use" and _started(fake_ha) == ["coffee"]


# ----------------------------------------------------------------------------- music choices
def _christmas(**over) -> dict:
    return {"id": "xmas", "name": "Christmas", "when": [DECEMBER], "plays": [CHRISTMAS], **over}


async def test_a_music_choice_is_used_on_the_days_that_pass_its_conditions(daytime, fake_ha):
    _give_music(daytime, "daytime_am", [FADE_UP, COFFEE], choices=[_christmas()])
    _freeze(daytime, datetime(2026, 12, 20, 9, 0, tzinfo=TZ))
    await _tick(daytime)
    assert _started(fake_ha) == ["xmas"]
    assert _volumes(fake_ha)[-1] == 0.3  # the chapter's own zones and fades: it inherits them
    assert daytime.look_on.record["music"]["choice"] == "xmas"


async def test_outside_its_dates_the_chapters_own_music_plays(daytime, fake_ha):
    _give_music(daytime, "daytime_am", [FADE_UP, COFFEE], choices=[_christmas()])
    _freeze(daytime, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await _tick(daytime)
    assert _started(fake_ha) == ["coffee"] and daytime.look_on.record["music"]["choice"] is None


async def test_a_choice_can_set_its_own_zones_and_fades(daytime, fake_ha):
    _give_music(daytime, "daytime_am", [FADE_UP, COFFEE], choices=[_christmas(inherit_setup=False, setup=[LOUDER])])
    _freeze(daytime, datetime(2026, 12, 20, 9, 0, tzinfo=TZ))
    await _tick(daytime)
    assert _started(fake_ha) == ["xmas"] and _volumes(fake_ha) == [0.6]  # its own, not the chapter's fade from zero


async def test_a_choice_can_keep_what_plays_and_change_only_the_set_up(daytime, fake_ha):
    quiet_sunday = {"id": "sun", "name": "Sundays", "when": [{"kind": "weekday", "weekdays": [6]}], "inherit_plays": True}
    _give_music(daytime, "daytime_am", [FADE_UP, COFFEE], choices=[{**quiet_sunday, "inherit_setup": False, "setup": [LOUDER]}])
    _freeze(daytime, datetime(2026, 9, 27, 9, 0, tzinfo=TZ))  # a Sunday
    await _tick(daytime)
    assert _started(fake_ha) == ["coffee"] and _volumes(fake_ha) == [0.6]


async def test_the_first_choice_that_matches_wins(daytime, fake_ha):
    eve = {"id": "eve", "name": "Christmas Eve", "when": [{"kind": "date_range", "start": "12-24", "end": "12-24"}], "plays": [COFFEE]}
    _give_music(daytime, "daytime_am", [], choices=[eve, _christmas()])
    _freeze(daytime, datetime(2026, 12, 24, 9, 0, tzinfo=TZ))
    await _tick(daytime)
    assert _started(fake_ha) == ["coffee"]


async def test_every_condition_of_a_choice_must_hold(daytime, fake_ha):
    weekends = _christmas(when=[DECEMBER, {"kind": "weekday", "weekdays": [5, 6]}])
    _give_music(daytime, "daytime_am", [COFFEE], choices=[weekends])
    _freeze(daytime, datetime(2026, 12, 21, 9, 0, tzinfo=TZ))  # a Monday in December
    await _tick(daytime)
    assert _started(fake_ha) == ["coffee"]


async def test_a_choice_on_a_sensor_is_judged_once_when_the_chapter_comes_on(daytime, fake_ha):
    party = {"id": "party", "name": "Party", "when": [{"kind": "entity", "entity_id": "input_boolean.party", "state": "on"}], "plays": [CHRISTMAS]}
    _give_music(daytime, "daytime_am", [COFFEE], choices=[party])
    fake_ha.set("input_boolean.party", "on")
    _freeze(daytime, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await _tick(daytime)
    assert _started(fake_ha) == ["xmas"]
    fake_ha.set("input_boolean.party", "off")  # the switch goes off while the chapter runs
    _freeze(daytime, datetime(2026, 9, 22, 9, 30, tzinfo=TZ))
    await _tick(daytime)
    assert _started(fake_ha) == ["xmas"]  # the music does not change mid-chapter
    _, _, attrs = _last(fake_ha, STATUS_ENTITY)
    row = next(r for r in attrs["timeline"] if r["id"] == "daytime_am")
    assert row["music"][0]["label"] == "Christmas" and row["music_name"] == "Party"  # and the row shows what was started


async def test_the_timeline_names_the_music_choice_a_day_gets(daytime, fake_ha):
    _give_music(daytime, "daytime_pm", [COFFEE], choices=[_christmas()])
    _freeze(daytime, datetime(2026, 12, 20, 9, 0, tzinfo=TZ))
    await _tick(daytime)
    _, _, attrs = _last(fake_ha, STATUS_ENTITY)
    rows = {r["id"]: r for r in attrs["timeline"]}
    assert rows["daytime_pm"]["music_name"] == "Christmas" and rows["daytime_pm"]["music"][0]["label"] == "Christmas"
    assert "music_name" not in rows["daytime_am"]
    views = await day_views.day_views(daytime, datetime(2026, 9, 22).date(), datetime(2026, 9, 22).date())  # the planner, another day
    row = next(c for c in views[0].chapters if c.chapter_id == "daytime_pm")
    assert row.music_name is None and row.music[0]["label"] == "Coffee"


# ----------------------------------------------------------------------------- the model
def test_each_action_goes_in_the_half_its_kind_belongs_to():
    m = ChapterMusic(plays=[FADE_UP, COFFEE], setup=[{"kind": "pause", "entity_id": "media_player.spotify"}, LOUDER])
    assert [a.kind for a in m.setup] == ["volume_set", "volume_fade"] and [a.kind for a in m.plays] == ["pause", "spotify_context"]
    assert [ref for ref, _ in m.actions(None)] == ["/setup#0", "/setup#1", "/plays#0", "/plays#1"]
    choice = MusicChoice(id="x", plays=[CHRISTMAS])
    assert [ref for ref, _ in m.actions(choice)] == ["/setup#0", "/setup#1", "x/plays#0"]


def test_two_choices_cannot_share_an_id():
    with pytest.raises(ValidationError):
        ChapterMusic(choices=[{"id": "a"}, {"id": "a"}])


# ----------------------------------------------------------------------------- music saved inside looks (before 0.13)
OLD_FADE = {"kind": "volume_fade", "entity_id": ZONE, "volume": 0.3, "minutes": 20}
OLD_PLAY = {"kind": "spotify_context", "entity_id": "media_player.spotify", "media_content_id": "spotify:playlist:coffee", "label": "Coffee"}


def _as_saved_before(store, scene_music: dict[str, list[dict]]):
    """Put the store back the way 0.12 left it: music inside Cadence Scenes, chapters with a look-change switch."""
    for sid, music in scene_music.items():
        sc = store.get(KIND_SCENE, sid)
        sc["music"] = music
        store.put(KIND_SCENE, sid, sc)
    t = store.get(KIND_TEMPLATE, "standard_day")
    for c in t["chapters"]:
        c.pop("music", None)
        c["music_only_on_entry"] = True
    store.put(KIND_TEMPLATE, "standard_day", t)


def _chapter(store, cid, template_id="standard_day"):
    return next(c for c in Template(**store.get(KIND_TEMPLATE, template_id)).chapters if c.id == cid)


async def test_music_in_every_look_becomes_the_chapters_music(engine, store, fake_ha, tmp_path):
    _configure(engine, fake_ha)
    _as_saved_before(store, {"day_sunny": [OLD_FADE, OLD_PLAY], "day_cloudy": [OLD_FADE, OLD_PLAY]})
    upgraded = make_engine(store, fake_ha, tmp_path)
    am = _chapter(store, "daytime_am")
    assert [m.kind for m in am.music.setup] == ["volume_fade"] and [m.label for m in am.music.plays] == ["Coffee"]
    assert _chapter(store, "coffee").music is None  # a chapter whose looks had none
    assert "music_only_on_entry" not in store.get(KIND_TEMPLATE, "standard_day")["chapters"][3]
    assert not [e for e in upgraded.events if e.get("type") == "log" and e["entry"]["kind"] == "music"]  # nothing to tell
    _freeze(upgraded, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await _tick(upgraded)
    assert _started(fake_ha) == ["coffee"]
    upgraded.exec.cancel_all_fades()


async def test_looks_with_different_music_keep_the_fullest_and_say_so(engine, store, fake_ha, tmp_path):
    _configure(engine, fake_ha)
    _as_saved_before(store, {"day_sunny": [OLD_FADE, OLD_PLAY], "day_cloudy": [OLD_FADE]})  # cloudy is the default look
    upgraded = make_engine(store, fake_ha, tmp_path)
    am = _chapter(store, "daytime_am")
    assert [m.label for m in am.music.plays] == ["Coffee"]  # the look that also started the playlist
    told = [e["entry"]["message"] for e in upgraded.events if e.get("type") == "log" and e["entry"]["kind"] == "music"]
    assert any("Daytime" in m and "different music" in m and "'Sunny'" in m for m in told)


async def test_a_scene_that_held_only_music_leaves_the_looks(engine, store, fake_ha, tmp_path):
    _configure(engine, fake_ha)
    store.put(KIND_SCENE, "music_am", {"id": "music_am", "name": "Morning music", "music": [OLD_FADE, OLD_PLAY]})
    t = store.get(KIND_TEMPLATE, "standard_day")
    for c in t["chapters"]:
        c.pop("music", None)
        if c["id"] == "daytime_am":
            for v in c["variants"]:
                v["scene_ids"].append("music_am")  # the same music scene in every look, as the building had it
    store.put(KIND_TEMPLATE, "standard_day", t)
    upgraded = make_engine(store, fake_ha, tmp_path)
    am = _chapter(store, "daytime_am")
    assert [m.label for m in am.music.plays] == ["Coffee"] and len(am.music.setup) == 1
    assert [v.scene_ids for v in am.variants] == [["day_sunny"], ["day_cloudy"]]
    told = [e["entry"]["message"] for e in upgraded.events if e.get("type") == "log" and e["entry"]["kind"] == "music"]
    assert len(told) == 1 and "Morning music" in told[0] and "can be deleted" in told[0]
    assert "music_am" in upgraded.scenes()  # the scene itself is the owner's to delete


def test_a_default_look_is_the_last_resort_wherever_it_sits(engine):
    from cadence.models import Chapter, Variant

    looks = [Variant(key="default", label="Default"), Variant(key="dark", label="Dark", when={"light": "dark"})]
    ch = Chapter(id="c", name="C", variants=looks)
    assert engine.choices.look(ch, None, {"light": False}).key == "dark"  # the default listed first does not shadow it
    assert engine.choices.look(ch, None, {"light": True}).key == "default"
    assert engine.choices.look(ch, "default", {"light": False}).key == "default"  # a look forced for the day still wins


async def test_the_move_happens_once_and_leaves_later_edits_alone(engine, store, fake_ha, tmp_path):
    _configure(engine, fake_ha)
    _as_saved_before(store, {"day_sunny": [OLD_PLAY], "day_cloudy": [OLD_PLAY]})
    make_engine(store, fake_ha, tmp_path)
    t = Template(**store.get(KIND_TEMPLATE, "standard_day"))
    next(c for c in t.chapters if c.id == "daytime_am").music = None  # the owner takes the music off the chapter
    store.put(KIND_TEMPLATE, "standard_day", t.model_dump())
    assert migrate_music(store) == []
    make_engine(store, fake_ha, tmp_path)
    assert _chapter(store, "daytime_am").music is None  # the scene still holds its old list; it is not moved again


async def test_a_days_own_chapters_are_moved_too(engine, store, fake_ha, tmp_path):
    _configure(engine, fake_ha)
    plan = planner.detach_day(engine, datetime(2026, 9, 22).date()).model_dump()
    for c in plan["chapters"]:
        c.pop("music", None)
    store.put(KIND_PLAN, "2026-09-22", plan)
    _as_saved_before(store, {"day_sunny": [OLD_PLAY], "day_cloudy": [OLD_PLAY]})
    make_engine(store, fake_ha, tmp_path)
    own = next(c for c in store.get(KIND_PLAN, "2026-09-22")["chapters"] if c["id"] == "daytime_am")
    assert own["music"]["plays"][0]["label"] == "Coffee"


async def test_an_off_scene_keeps_stopping_the_music(engine, store, fake_ha, tmp_path):
    from .test_presence import _setup

    _setup(engine, fake_ha)
    off = store.get(KIND_SCENE, "all_off")
    off["music"] = [{"kind": "pause", "entity_id": "media_player.spotify"}, {"kind": "mute", "entity_id": ZONE}]
    store.put(KIND_SCENE, "all_off", off)
    t = store.get(KIND_TEMPLATE, "standard_day")
    for c in t["chapters"]:
        c.pop("music", None)
    store.put(KIND_TEMPLATE, "standard_day", t)
    upgraded = make_engine(store, fake_ha, tmp_path)
    extras = upgraded.scenes()["all_off"].extra_actions
    assert [(e.domain, e.service) for e in extras] == [("media_player", "media_pause"), ("media_player", "volume_mute")]
    make_engine(store, fake_ha, tmp_path)  # a second start does not add them again
    assert len(upgraded.scenes()["all_off"].extra_actions) == 2


def test_an_odd_stored_action_does_not_stop_the_start(engine, store, fake_ha, tmp_path):
    _as_saved_before(store, {"day_sunny": [{"kind": "no_such_kind", "entity_id": "x"}], "day_cloudy": "nonsense"})
    make_engine(store, fake_ha, tmp_path)
    assert _chapter(store, "daytime_am").music is None


def test_music_written_on_a_chapter_is_read_back_and_needs_no_migration(store):
    # Set-up only: the packaged example of a particular site is no longer shipped, so a starter chapter is given the
    # music such an example held (one playlist, four zones unmuted and faded), written the way chapters hold it.
    load_seed(store, "starter", replace=True)
    zones = [f"media_player.zone_{n}" for n in "abcd"]
    template = store.get(KIND_TEMPLATE, "standard_day")
    next(c for c in template["chapters"] if c["id"] == "coffee")["music"] = {
        "plays": [{"kind": "spotify_context", "entity_id": "media_player.player", "media_content_id": "spotify:playlist:x", "shuffle": True}],
        "setup": [{"kind": "unmute", "entity_id": z} for z in zones]
        + [{"kind": "volume_fade", "entity_id": z, "volume": 0.08, "minutes": 20.0} for z in zones],
    }
    store.put(KIND_TEMPLATE, "standard_day", template)
    assert all("music" not in s for s in store.list(KIND_SCENE))
    coffee = _chapter(store, "coffee")
    assert [m.kind for m in coffee.music.plays] == ["spotify_context"] and len(coffee.music.setup) == 8
    assert migrate_music(store) == []


# ----------------------------------------------------------------------------- saving
def _client(engine) -> TestClient:
    app = FastAPI()
    app.include_router(build_router(engine))
    return TestClient(app)


def test_a_page_from_before_chapters_had_music_cannot_wipe_it(engine, store, fake_ha):
    _give_music(engine, "daytime_am", [COFFEE])
    body = store.get(KIND_TEMPLATE, "standard_day")
    for c in body["chapters"]:
        del c["music"]  # as a page loaded before the upgrade sends it
    body["name"] = "Renamed"
    assert _client(engine).put("/api/templates/standard_day", json=body).status_code == 200
    assert store.get(KIND_TEMPLATE, "standard_day")["name"] == "Renamed"
    assert _chapter(engine.store, "daytime_am").music.plays[0].label == "Coffee"


def test_todays_page_can_take_a_chapters_music_away(engine, store, fake_ha):
    _give_music(engine, "daytime_am", [COFFEE])
    body = store.get(KIND_TEMPLATE, "standard_day")
    next(c for c in body["chapters"] if c["id"] == "daytime_am")["music"] = None
    assert _client(engine).put("/api/templates/standard_day", json=body).status_code == 200
    assert _chapter(store, "daytime_am").music is None


# ----------------------------------------------------------------------------- a music choice by a named condition
# (rule 10 of 0.26.0) Judged once, when the chapter's music is due, for the chapter's own day, with what is switched by
# hand for that day and the calendars as read; one that cannot be told is passed over, and the chapter's own music plays.
# Nothing judges it again while the chapter runs: not the calendar answering, not a switch by hand.
def _group_music() -> ChapterMusic:
    return ChapterMusic(plays=[COFFEE], choices=[MusicChoice(id="group", name="Group music", when=[nl._named("group_in")], plays=[CHRISTMAS])])


@pytest.fixture
def hall(store, fake_ha, tmp_path):
    """Every day: Hall from 00:00 and Noon from 12:00, each with its music and the choice "Group music" (Group in: any
    event on the north calendar). The building's zone is fixed."""
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    eng = make_engine(store, fake_ha, tmp_path)
    nl._site(eng, nl._chapter("hall", "Hall", "00:00", music=_group_music()), nl._chapter("noon", "Noon", "12:00", music=_group_music()))
    yield eng
    eng.exec.cancel_all_fades()


def _music_lines(engine) -> list[str]:
    return [e["entry"]["message"] for e in engine.events if e.get("type") == "log" and e["entry"]["kind"] == "music"]


async def test_a_music_choice_by_a_named_condition_that_holds(hall, fake_ha):
    nl._booking(fake_ha, nl.DAY, "Choir visit")
    await nl._tick(hall, nl.DAY, 9)
    assert _started(fake_ha) == ["xmas"] and hall.look_on.record["music"]["choice"] == "group"
    assert _music_lines(hall) == ["Music for 'Hall' · Group music"]


async def test_a_music_choice_by_a_named_condition_that_does_not_hold(hall, fake_ha):
    nl._booking(fake_ha, nl.NEXT, "Choir visit")
    await nl._tick(hall, nl.DAY, 9)
    assert _started(fake_ha) == ["coffee"] and hall.look_on.record["music"]["choice"] is None
    assert _music_lines(hall) == ["Music for 'Hall'"]


async def test_a_music_choice_that_cannot_be_told_is_passed_over_and_not_judged_again(hall, fake_ha):
    """The north calendar is not answered when Hall comes on: its own music. The calendar answers a minute later: nothing
    changes while Hall runs. Noon's music is judged at Noon's start, with the calendar read."""
    nl._booking(fake_ha, nl.DAY, "Choir visit")
    fake_ha.unanswered_calendars = {nl.NORTH}
    await nl._tick(hall, nl.DAY, 9)
    assert _started(fake_ha) == ["coffee"]
    fake_ha.unanswered_calendars = set()
    for mm in (1, 2, 30):
        await nl._tick(hall, nl.DAY, 10, mm)
    assert nl._reads(fake_ha) >= 2 and _started(fake_ha) == ["coffee"]
    await nl._tick(hall, nl.DAY, 12)
    assert _started(fake_ha) == ["coffee", "xmas"] and hall.look_on.record["music"]["choice"] == "group"


async def test_a_switch_by_hand_mid_chapter_leaves_the_music_until_the_next_start(hall, fake_ha):
    await nl._tick(hall, nl.DAY, 9)
    assert conditions.switch_condition(hall, "group_in", nl.DAY, True)[0]
    for mm in (1, 30):
        await nl._tick(hall, nl.DAY, 10, mm)
    assert _started(fake_ha) == ["coffee"]
    await nl._tick(hall, nl.DAY, 12)
    assert _started(fake_ha) == ["coffee", "xmas"]


@pytest.mark.parametrize("booked", ["own_day", "next_date"])
async def test_a_chapter_marked_after_midnight_judges_its_music_for_its_own_day(store, fake_ha, tmp_path, booked):
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    eng = make_engine(store, fake_ha, tmp_path)
    late = nl._chapter("late", "Late", "01:00", after_midnight=True, music=_group_music())
    nl._site(eng, nl._chapter("morning", "Morning", "07:00"), nl._chapter("evening", "Evening", "18:00"), late)
    nl._booking(fake_ha, nl.DAY if booked == "own_day" else nl.NEXT, "Choir visit")
    await nl._tick(eng, nl.DAY, 23)
    await nl._tick(eng, nl.NEXT, 1, 30)
    assert eng.look_on.record["chapter_id"] == "late" and eng.look_on.record["music"]["key"] == f"{nl.DAY.isoformat()}|late"
    assert _started(fake_ha) == (["xmas"] if booked == "own_day" else ["coffee"])
    eng.exec.cancel_all_fades()


async def test_the_planner_names_a_day_ahead_s_music_by_its_named_condition(hall, fake_ha):
    """The Planner's days ahead: a booking read ahead, and a switch by hand for a date ahead, each give that day the
    choice; a day with neither does not get it."""
    later = [nl.DAY + timedelta(days=n) for n in (2, 3, 4)]
    nl._booking(fake_ha, later[0], "Choir visit")
    await nl._tick(hall, nl.DAY, 9)
    assert conditions.switch_condition(hall, "group_in", later[1], True)[0]
    views = await day_views.day_views(hall, later[0], later[2])
    names = [next(c for c in v.chapters if c.chapter_id == "hall").music_name for v in views]
    assert names == ["Group music", "Group music", None]
