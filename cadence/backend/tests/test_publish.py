"""sensor.cadence_status / sensor.cadence_chapter and the cadence_command event."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime

from cadence.engine.publish import CHAPTER_ENTITY, STATUS_ENTITY, build_entities

from .test_engine import TZ, _configure, _freeze


async def _settle():
    # The publisher posts from a background task.
    for _ in range(5):
        await asyncio.sleep(0)


def _last(fake_ha, eid):
    return next(p for p in reversed(fake_ha.posted) if p[0] == eid)


async def test_status_entities_published(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    await _settle()
    _, state, attrs = _last(fake_ha, STATUS_ENTITY)
    assert state == "auto"
    assert attrs["auto_active"] is True
    assert attrs["chapter"]["name"] == "Daytime"
    assert attrs["variant"]["key"] == "sunny"
    assert attrs["next"]["name"]
    assert attrs["timeline"] and {"id", "name", "start", "variants"} <= set(attrs["timeline"][0])
    assert attrs["auto_mode"] == "windows" and attrs["auto_windows"] == [{"start": "00:00", "end": "00:00"}]
    json.dumps(attrs)  # must be JSON-serialisable for the REST API
    assert len(json.dumps(attrs)) < 16000  # recorder skips attributes over 16 kB
    _, chapter, _ = _last(fake_ha, CHAPTER_ENTITY)
    assert chapter == "Daytime"


async def test_unchanged_status_is_not_reposted(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    await _settle()
    n = len(fake_ha.posted)
    fake_ha.set("sensor.lux", "520")  # lux wobble inside the same sky state
    _freeze(engine, datetime(2026, 9, 22, 9, 1, tzinfo=TZ))
    await engine.tick()
    await _settle()
    assert len(fake_ha.posted) == n
    # A reconnect forgets what was posted, so the entities come back after a Home Assistant restart.
    engine._on_connection(True)
    await engine.tick()
    await _settle()
    assert len(fake_ha.posted) == n + 3


async def test_auto_command_turns_auto_off_and_back(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    assert await engine.handle_command({"command": "auto", "mode": "off"})
    await engine.tick()
    await _settle()
    _, state, attrs = _last(fake_ha, STATUS_ENTITY)
    assert state == "off" and attrs["auto_override"] == "off"
    assert await engine.handle_command({"command": "auto", "mode": "schedule"})
    await engine.tick()
    await _settle()
    assert _last(fake_ha, STATUS_ENTITY)[1] == "auto"
    assert not await engine.handle_command({"command": "auto", "mode": "sideways"})


async def test_apply_resume_and_show_commands(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    engine.hold.active = True
    assert await engine.handle_command({"command": "resume"})
    assert not engine.hold.active
    first = engine.last_status.timeline[0]
    assert await engine.handle_command({"command": "apply", "chapter_id": first.chapter_id})
    assert engine.applied["chapter_id"] == first.chapter_id
    assert await engine.handle_command({"command": "show", "tab": "today", "screens": "tablets"})
    await engine.tick()
    await _settle()
    show = _last(fake_ha, STATUS_ENTITY)[2]["show"]
    assert show["tab"] == "today" and show["screens"] == "tablets" and show["at"]
    assert not await engine.handle_command({"command": "dance"})


async def test_command_event_runs_off_the_reader(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    for cb in fake_ha._events["cadence_command"]:
        cb({"event_type": "cadence_command", "data": {"command": "auto", "mode": "on"}, "context": {"user_id": "abc"}})
    await _settle()
    assert engine.auto_override == "on"


# ---------------------------------------------------------------- chapter music on the timeline

SUNNY_MUSIC = [
    {"kind": "volume_fade", "entity_id": "media_player.zone_a", "volume": 0.4, "from_zero": True, "minutes": 20, "delay_seconds": 3},
    {"kind": "volume_fade", "entity_id": "media_player.zone_b", "volume": 0, "from_volume": 0.2, "minutes": 5, "shuffle": True, "label": "stray"},
    {"kind": "volume_set", "entity_id": "media_player.zone_c", "volume": 0.3},
    {
        "kind": "spotify_context",
        "entity_id": "media_player.spotify",
        "label": "Morning Mix",
        "image": "https://example.com/cover.jpg",
        "device": "Zone A",
        "shuffle": True,
        "media_content_id": "spotify:playlist:abc",
        "enqueue": "replace",
    },
    {"kind": "source", "entity_id": "media_player.zone_a", "source": "Aux"},
    {"kind": "service", "entity_id": "media_player.spotify", "service": "media_player.media_next_track", "data": {"x": 1}},
    {"kind": "mute", "entity_id": "media_player.zone_d", "volume": 0.9},
]
# As it runs: the set-up (zones, fades, inputs) first, then what plays.
SUNNY_PUBLISHED = [
    {"kind": "volume_fade", "entity_id": "media_player.zone_a", "volume": 0.4, "from_zero": True, "minutes": 20},
    {"kind": "volume_fade", "entity_id": "media_player.zone_b", "volume": 0, "from_volume": 0.2, "minutes": 5},
    {"kind": "volume_set", "entity_id": "media_player.zone_c", "volume": 0.3},
    {"kind": "source", "entity_id": "media_player.zone_a", "source": "Aux"},
    {"kind": "service", "entity_id": "media_player.spotify"},
    {"kind": "mute", "entity_id": "media_player.zone_d"},
    {
        "kind": "spotify_context",
        "entity_id": "media_player.spotify",
        "label": "Morning Mix",
        "image": "https://example.com/cover.jpg",
        "device": "Zone A",
        "shuffle": True,
    },
]
CLOUDY_MUSIC = [
    {"kind": "play_playlist", "entity_id": "media_player.spotify", "label": "Grey Day", "media_content_id": "spotify:playlist:xyz", "shuffle": False}
]
CLOUDY_PUBLISHED = [{"kind": "play_playlist", "entity_id": "media_player.spotify", "label": "Grey Day", "shuffle": False}]


def _give_music(engine, chapter_id, music, choices=(), template_id="standard_day"):
    """Give a chapter of a template its music: the actions, each put in the half its kind belongs to."""
    from cadence.engine.engine import KIND_TEMPLATE
    from cadence.models import ChapterMusic, Template

    t = Template(**engine.store.get(KIND_TEMPLATE, template_id))
    ch = next(c for c in t.chapters if c.id == chapter_id)
    ch.music = ChapterMusic(plays=music, choices=list(choices))
    engine.store.put(KIND_TEMPLATE, template_id, t.model_dump())


async def _timeline(engine, fake_ha):
    await engine.tick()
    await _settle()
    _, _, attrs = _last(fake_ha, STATUS_ENTITY)
    return {r["id"]: r for r in attrs["timeline"]}, attrs


async def test_timeline_rows_carry_the_chapters_music(engine, fake_ha):
    _configure(engine, fake_ha)
    _give_music(engine, "daytime_am", SUNNY_MUSIC)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))  # Daytime, sunny
    rows, attrs = await _timeline(engine, fake_ha)
    # In the order the actions run, with only the keys a phone can use.
    assert rows["daytime_am"]["music"] == SUNNY_PUBLISHED
    json.dumps(attrs)
    # A chapter without music says so with an empty list, on every row.
    assert rows["coffee"]["music"] == [] and rows["evening"]["music"] == []
    assert all("music" in r for r in rows.values())
    assert all("music_name" not in r for r in rows.values())  # only a music condition that applies is named


async def test_running_chapters_music_is_the_same_whatever_the_look(engine, fake_ha):
    _configure(engine, fake_ha)
    s = engine.settings()
    s.sky.smooth_minutes = 0
    s.sky.min_stay_minutes = 0
    engine.save_settings(s)
    _give_music(engine, "daytime_am", SUNNY_MUSIC)
    _give_music(engine, "daytime_pm", CLOUDY_MUSIC)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    rows, _ = await _timeline(engine, fake_ha)
    assert engine.applied["variant_key"] == "sunny"
    assert rows["daytime_am"]["music"] == SUNNY_PUBLISHED
    assert rows["daytime_pm"]["music"] == CLOUDY_PUBLISHED  # a later chapter: its own music
    fake_ha.set("sensor.lux", "100")
    _freeze(engine, datetime(2026, 9, 22, 9, 20, tzinfo=TZ))
    rows, _ = await _timeline(engine, fake_ha)
    assert engine.applied["variant_key"] == "cloudy"
    assert rows["daytime_am"]["music"] == SUNNY_PUBLISHED  # another look, the same music


async def test_running_chapters_music_before_anything_is_applied(engine, fake_ha):
    _configure(engine, fake_ha, auto_always=False)
    s = engine.settings()
    s.auto_schedule.windows = {str(d): [] for d in range(7)}  # auto mode off all day
    engine.save_settings(s)
    _give_music(engine, "daytime_am", SUNNY_MUSIC)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    rows, attrs = await _timeline(engine, fake_ha)
    assert attrs["auto_active"] is False and engine.applied is None
    assert rows["daytime_am"]["music"] == SUNNY_PUBLISHED  # nothing applied: the music Cadence would run


async def test_detached_days_own_chapters_publish_their_music(engine, fake_ha):
    from cadence.engine.engine import KIND_PLAN
    from cadence.models import Chapter, ChapterMusic, ChapterStart, Variant

    _configure(engine, fake_ha)
    day = datetime(2026, 9, 22).date()
    plan = engine.detach_day(day)
    plan.chapters.append(
        Chapter(
            id="only_today",
            name="Only today",
            start=ChapterStart(kind="clock", time="08:45"),
            variants=[Variant(key="on", label="On", scene_ids=["day_sunny"])],
            music=ChapterMusic(plays=CLOUDY_MUSIC),
        )
    )
    engine.store.put(KIND_PLAN, "2026-09-22", plan.model_dump())
    _freeze(engine, datetime(2026, 9, 22, 8, 40, tzinfo=TZ))
    rows, attrs = await _timeline(engine, fake_ha)
    assert attrs["day_detached"] is True
    assert rows["only_today"]["music"] == CLOUDY_PUBLISHED  # a chapter that exists on this day only, not yet running
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    rows, _ = await _timeline(engine, fake_ha)
    assert rows["only_today"]["music"] == CLOUDY_PUBLISHED  # and while it runs


async def test_music_never_pushes_the_status_past_what_the_recorder_keeps(engine, fake_ha):
    _configure(engine, fake_ha)
    art = "https://example.com/" + "a" * 400
    many = [{"kind": "spotify_context", "entity_id": f"media_player.spotify_{i}", "label": f"Playlist {i}", "image": art} for i in range(12)]
    _give_music(engine, "daytime_am", many)
    _give_music(engine, "daytime_pm", many)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    rows, attrs = await _timeline(engine, fake_ha)
    assert len(json.dumps(attrs)) < 16000
    # Cover art goes first; what plays is still named.
    assert [m["label"] for m in rows["daytime_am"]["music"]] == [f"Playlist {i}" for i in range(12)]
    assert all("image" not in m for r in rows.values() for m in r["music"])
    # Still too big: the rows go back to how they were before music was published.
    huge = [{"kind": "volume_set", "entity_id": f"media_player.zone_{i}_{'z' * 60}", "volume": 0.5} for i in range(60)]
    for cid in ("daytime_am", "daytime_pm", "evening"):
        _give_music(engine, cid, huge)
    rows, attrs = await _timeline(engine, fake_ha)
    assert len(json.dumps(attrs)) < 16000
    assert all("music" not in r for r in rows.values())
    assert rows["daytime_am"]["name"] == "Daytime"


async def test_empty_buildings_running_row_is_the_music_it_would_run(engine, fake_ha):
    from .test_presence import _setup

    _setup(engine, fake_ha)  # run only when occupied, nobody there, 09:00
    _give_music(engine, "daytime_am", SUNNY_MUSIC)
    rows, _ = await _timeline(engine, fake_ha)
    assert engine.presence.state == "empty" and engine.applied["scenes"] == []  # noted as current, not applied
    assert rows["daytime_am"]["music"] == SUNNY_PUBLISHED
    assert not [c for c in fake_ha.calls if c[0] in ("media_player", "spotifyplus")]  # and nothing was started


async def test_running_row_while_a_template_change_waits_for_the_next_chapter(engine, fake_ha):
    _configure(engine, fake_ha)
    _give_music(engine, "daytime_am", SUNNY_MUSIC)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    assert await engine.handle_command({"command": "template", "template_id": "standard_day", "when": "next_chapter"})
    assert engine.applied["deferred"] and engine.applied["variant_key"] == "sunny"
    _freeze(engine, datetime(2026, 9, 22, 9, 20, tzinfo=TZ))
    rows, attrs = await _timeline(engine, fake_ha)
    assert engine.applied["deferred"]
    assert rows["daytime_am"]["music"] == SUNNY_PUBLISHED


def test_music_summary_follows_what_each_kind_does():
    from cadence.engine.publish import music_summary
    from cadence.models import MusicAction

    def one(**m):
        return music_summary([MusicAction(**m).model_dump(exclude_none=True)])[0]

    # Setting a level is not a fade: leftovers from a row that used to be one stay out.
    assert one(kind="volume_set", entity_id="media_player.z", volume=0.3, minutes=10, from_zero=True, from_volume=0.2) == {
        "kind": "volume_set",
        "entity_id": "media_player.z",
        "volume": 0.3,
    }
    # A fade or level with no volume runs to silence, so it says so.
    assert one(kind="volume_fade", entity_id="media_player.z", minutes=10) == {
        "kind": "volume_fade",
        "entity_id": "media_player.z",
        "volume": 0,
        "minutes": 10,
    }
    assert one(kind="volume_set", entity_id="media_player.z")["volume"] == 0
    # A fade from zero ignores from_volume.
    assert "from_volume" not in one(kind="volume_fade", entity_id="media_player.z", volume=0.4, from_zero=True, from_volume=0.2)
    assert one(kind="volume_fade", entity_id="media_player.z", volume=0.4, from_volume=0.2)["from_volume"] == 0.2


async def test_waiting_chapters_row_says_when_it_starts_at_the_latest(engine, fake_ha):
    _configure(engine, fake_ha)
    fake_ha.set("sun.sun", "below_horizon", elevation=-20.0)
    _freeze(engine, datetime(2026, 9, 22, 22, 0, tzinfo=TZ))  # Nightlight is armed, nobody says the building is asleep
    rows, attrs = await _timeline(engine, fake_ha)
    night = next(r for r in rows.values() if r["kind"] == "asleep")
    assert night["pending"] is True
    assert night["latest"] == "2026-09-23T01:00:00-07:00"
    assert rows["coffee"]["latest"] is None
    json.dumps(attrs)


def _heavy_tomorrow_status(events: int):
    """A status that only tomorrow's many chapters push past the limit: few events, a little music."""
    from cadence.models import EngineStatus, ManualHold, ResolvedChapter

    chapters = [
        {
            "id": f"chapter_{i}",
            "name": f"Kitchen {i}",
            "color": "#e8b45a",
            "kind": "clock",
            "nominal": "2026-09-23T06:46:00-07:00",
            "latest": None,
            "fade": 20,
        }
        for i in range(120)
    ]
    music = [{"kind": "play_playlist", "entity_id": "media_player.lobby", "label": "Morning", "image": "https://example.com/a.png"}]
    return EngineStatus(
        ha_connected=True,
        dry_run=False,
        now="2026-09-22T09:00:00-07:00",
        timezone="America/Vancouver",
        auto_active=True,
        auto_reason="always",
        date="2026-09-22",
        template_id="standard_day",
        template_name="Standard day",
        chapter=None,
        variant=None,
        next_chapter=None,
        sky={},
        motion={},
        asleep=None,
        occupied=True,
        hold=ManualHold(),
        sun={},
        timeline=[
            ResolvedChapter(chapter_id="lobby", name="Lobby", kind="clock", start=None, nominal="2026-09-22T07:00:00-07:00", music=music),
            ResolvedChapter(chapter_id="hall", name="Hall", kind="clock", start=None, nominal="2026-09-22T12:00:00-07:00", music=music),
        ],
        events=[{"t": f"2026-09-22T08:{i:02d}:00-07:00", "type": "state", "band": "lit"} for i in range(events)],
        events_dropped=3,
        transition={"since": "2026-09-22T08:50:00-07:00", "until": "2026-09-22T09:10:00-07:00", "what": "chapter", "label": "Lobby"},
        tomorrow={
            "date": "2026-09-23",
            "template": "Standard day",
            "template_id": "standard_day",
            "template_kind": "default",
            "pending": False,
            "away": False,
            "chapters": chapters,
        },
    )


def test_trimming_order():
    from cadence.engine.publish import MAX_ATTR_BYTES, build_entities

    def attrs_of(st):
        return build_entities(st, version="0", auto_mode="windows", auto_windows=[], auto_source="always")[STATUS_ENTITY][1]

    # Over the limit by tomorrow alone: cover art goes, then tomorrow; today's events and music stay.
    st = _heavy_tomorrow_status(events=12)
    assert len(json.dumps(attrs_of(st.model_copy(update={"tomorrow": None})))) < MAX_ATTR_BYTES  # tomorrow alone tips it over
    attrs = attrs_of(st)
    assert len(json.dumps(attrs)) <= MAX_ATTR_BYTES
    assert attrs["tomorrow"] is None
    assert attrs["events"] == st.events and attrs["events_dropped"] == 3  # intact
    assert [r["music"] for r in attrs["timeline"]] == [[{"kind": "play_playlist", "entity_id": "media_player.lobby", "label": "Morning"}]] * 2
    assert attrs["transition"] == st.transition  # never trimmed
    # More than twenty events: the newest twenty are kept before tomorrow goes, and the rest are counted as dropped.
    st = _heavy_tomorrow_status(events=30)
    attrs = attrs_of(st)
    assert attrs["tomorrow"] is None and all(r["music"] for r in attrs["timeline"])
    assert attrs["events"] == st.events[-20:] and attrs["events_dropped"] == 3 + 10
    assert len(st.events) == 30 and st.events_dropped == 3  # publishing leaves the status alone


def test_the_rows_ends_and_the_default_go_last():
    """They belong with today's chapters: kept while anything else can go, and dropped only after the last of the events,
    leaving the rows as cards before ends knew them, and the status under the limit."""
    from cadence.engine.publish import MAX_ATTR_BYTES
    from cadence.models import ResolvedChapter

    def attrs_of(st):
        return build_entities(st, version="0", auto_mode="windows", auto_windows=[], auto_source="always")[STATUS_ENTITY][1]

    beneath = {"id": "night", "name": "Night", "color": "#223344"}
    st = _heavy_tomorrow_status(events=30)
    st.beneath = beneath
    for r in st.timeline:
        r.end = "2026-09-22T10:00:00-07:00"
    attrs = attrs_of(st)
    assert attrs["tomorrow"] is None and len(json.dumps(attrs)) <= MAX_ATTR_BYTES  # tomorrow went
    assert attrs["beneath"] == beneath and all((r["end"], r["end_pending"]) == (st.timeline[0].end, False) for r in attrs["timeline"])
    rows = [
        ResolvedChapter(chapter_id=f"hall_{i}", name=f"Hall {i}", kind="clock", start=None, nominal="2026-09-22T07:00:00-07:00", end_pending=True)
        for i in range(50)  # over the limit with their ends and the music, under it without
    ]
    attrs = attrs_of(st.model_copy(update={"timeline": rows}))
    assert attrs["events"] == [] and "beneath" not in attrs  # everything else went first
    assert len(attrs["timeline"]) == 50 and not any("end" in r or "end_pending" in r for r in attrs["timeline"])
    assert len(json.dumps(attrs)) <= MAX_ATTR_BYTES  # and it is under the limit once they have gone


def test_the_status_entity_names_a_fade_out_only_while_there_is_one():
    """Only until when: the pages ask Cadence for the rest. It goes with the rows' ends when the status is too big."""
    from cadence.models import ResolvedChapter

    def attrs_of(st):
        return build_entities(st, version="0", auto_mode="windows", auto_windows=[], auto_source="always")[STATUS_ENTITY][1]

    st = _heavy_tomorrow_status(events=3).model_copy(update={"tomorrow": None})
    assert "closing" not in attrs_of(st) and "closing" not in st.model_dump()
    fading = {"since": "2026-09-22T21:55:00-07:00", "until": "2026-09-22T22:05:00-07:00"}
    st.closing = fading
    assert attrs_of(st)["closing"] == {"until": fading["until"]} and st.model_dump()["closing"] == fading
    rows = [
        ResolvedChapter(chapter_id=f"hall_{i}", name=f"Hall {i}", kind="clock", start=None, nominal="2026-09-22T07:00:00-07:00", end_pending=True)
        for i in range(50)  # over the limit with their ends, under it without
    ]
    attrs = attrs_of(st.model_copy(update={"timeline": rows}))
    assert "closing" not in attrs and not any("end_pending" in r for r in attrs["timeline"])


def test_small_status_publishes_everything():
    from cadence.engine.publish import build_entities

    st = _heavy_tomorrow_status(events=30)
    st.tomorrow["chapters"] = st.tomorrow["chapters"][:3]
    attrs = build_entities(st, version="0", auto_mode="windows", auto_windows=[], auto_source="always")[STATUS_ENTITY][1]
    assert attrs["events"] == st.events and attrs["events_dropped"] == 3
    assert attrs["tomorrow"] == st.tomorrow and attrs["transition"] == st.transition
    assert attrs["timeline"][0]["music"][0]["image"] == "https://example.com/a.png"


def test_a_status_still_over_the_limit_after_every_trim_is_logged_once_per_run(caplog, monkeypatch):
    from cadence.engine import publish
    from cadence.models import ResolvedChapter

    monkeypatch.setattr(publish, "_over_limit", set())

    def attrs_of(st):
        return publish.build_entities(st, version="0", auto_mode="windows", auto_windows=[], auto_source="always")[STATUS_ENTITY][1]

    def warnings():
        return [r for r in caplog.records if r.levelno == logging.WARNING and "over" in r.getMessage()]

    small = _heavy_tomorrow_status(events=3)
    huge = small.model_copy(
        update={
            "timeline": [
                ResolvedChapter(chapter_id=f"hall_{i}", name=f"Hall {i} " + "x" * 80, kind="clock", start=None, nominal="2026-09-22T07:00:00-07:00")
                for i in range(200)
            ]
        }
    )
    with caplog.at_level(logging.WARNING, logger="cadence.engine.publish"):
        attrs = attrs_of(huge)
        assert len(json.dumps(attrs)) > publish.MAX_ATTR_BYTES and len(attrs["timeline"]) == 200  # today's chapters stay
        attrs_of(huge)
        assert len(warnings()) == 1  # once for the run, not every tick
        assert str(len(json.dumps(attrs))) in warnings()[0].getMessage()  # it names the size
        attrs_of(small)  # back under the limit
        attrs_of(huge)
        assert len(warnings()) == 2  # a new run is logged again


async def test_status_says_the_skys_mode_and_sensor_but_not_the_readings(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    await _settle()
    _, _, attrs = _last(fake_ha, STATUS_ENTITY)
    assert attrs["sky"] == "sunny" and attrs["sky_mode"] == "day" and attrs["sky_sensor"] == "live"
    assert "smoothed" not in attrs and "lux" not in attrs
    n = len(fake_ha.posted)
    fake_ha.set("sensor.lux", "530")  # only the reading moved
    _freeze(engine, datetime(2026, 9, 22, 9, 1, tzinfo=TZ))
    await engine.tick()
    await _settle()
    assert len(fake_ha.posted) == n


async def test_status_publishes_while_the_sky_is_held_for_want_of_home_assistant(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    st = engine.last_status
    st.sky = {**st.sky, "sensor": "unknown", "mode": None, "held": True}
    attrs = build_entities(st, version="t", auto_mode="windows", auto_windows=[], auto_source="always")[STATUS_ENTITY][1]
    assert attrs["sky_mode"] is None and attrs["sky_sensor"] == "unknown"
    json.dumps(attrs)


def test_light_sensor_dropouts_stay_out_of_the_published_events():
    """The phone view would show them as the presence sensors; the journal keeps them."""
    st = _heavy_tomorrow_status(events=2)
    st.tomorrow = None
    st.events = [
        *st.events,
        {"t": "2026-09-22T08:30:00-07:00", "type": "sensor", "which": "sky", "down": True},
        {"t": "2026-09-22T08:31:00-07:00", "type": "sensor", "which": "presence", "down": True},
        {"t": "2026-09-22T08:32:00-07:00", "type": "sensor", "which": "away", "down": True},
    ]
    attrs = build_entities(st, version="t", auto_mode="windows", auto_windows=[], auto_source="always")[STATUS_ENTITY][1]
    assert [e.get("which") for e in attrs["events"]] == [None, None, "presence", "away"]
    assert attrs["events_dropped"] == 3 and len(st.events) == 5  # not counted as dropped; the status is left alone


def test_the_size_warning_names_its_own_entity(caplog, monkeypatch):
    from cadence.engine import publish

    monkeypatch.setattr(publish, "_over_limit", set())
    over = publish.MAX_ATTR_BYTES + 1
    with caplog.at_level(logging.WARNING, logger="cadence.engine.publish"):
        publish._warn_if_over("sensor.cadence_exterior_status", over)
        publish._warn_if_over("sensor.cadence_exterior_status", over)  # a second call says nothing
        said = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(said) == 1 and "sensor.cadence_exterior_status" in said[0].getMessage()
        publish._warn_if_over(STATUS_ENTITY, over)  # main's entity still warns once, though the other has
        said = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(said) == 2 and STATUS_ENTITY in said[1].getMessage()
        publish._warn_if_over(STATUS_ENTITY, over)
        publish._warn_if_over("sensor.cadence_exterior_status", 10)  # back under: a new run for it only
        publish._warn_if_over("sensor.cadence_exterior_status", over)
        publish._warn_if_over(STATUS_ENTITY, over)
        assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 3


# ---------------------------------------------------------------- chapters that start after midnight

TIMELINE_ROW_KEYS = (
    ("id", "name", "color", "kind", "start", "nominal", "pending", "latest") + ("enabled", "fade", "held_by", "forced", "variants", "music")
)
STATUS_KEYS_0_23 = (
    "friendly_name icon version date timezone dry_run ha_connected auto_active auto_reason auto_override auto_mode auto_source auto_entity "
    "auto_windows template template_kind template_reason chapter variant scenes next hold chapter_hold carry_over sky sky_mode sky_sensor weather "
    "motion presence away occupied occupied_reason asleep sunrise sunset timeline show template_id templates day_detached last_command events "
    "events_dropped transition tomorrow"
).split()
CHAPTER_KEYS_0_23 = ("friendly_name", "icon", "chapter_id", "color", "since", "variant", "next", "next_at", "auto_active", "template", "template_id")


def _with_ends(keys: tuple, row: dict, after: str = "latest") -> tuple:
    """A row's keys: those of every row, and `end` and `end_pending` after `after` on one that has an end."""
    i = keys.index(after) + 1
    return (*keys[:i], "end", "end_pending", *keys[i:]) if "end" in row else keys


async def test_a_one_storyline_site_with_no_mark_publishes_as_before(engine, fake_ha):
    """With nothing marked after midnight, through a day, the carry-over at midnight (a chapter of yesterday's that ends at
    02:00) and the morning, the status entity and the chapter entity carry exactly the keys 0.23.0 posted, in its order, and
    the status as the pages receive it has no key of the new kind: nothing is added to a row, the carry-over, tomorrow or the status."""
    from cadence.models import ChapterStart

    from .test_chapter_ends import _ch
    from .test_default_chapter import _tmpl

    _configure(engine, fake_ha)
    _tmpl(
        engine,
        _ch("morning", ChapterStart(kind="clock", time="07:00")),
        _ch("overnight", ChapterStart(kind="clock", time="23:30"), "day_cloudy", end=ChapterStart(kind="clock", time="02:00")),
        default=None,
    )
    carried = False
    for when in (datetime(2026, 9, 22, 9, 0, tzinfo=TZ), datetime(2026, 9, 23, 0, 30, tzinfo=TZ), datetime(2026, 9, 23, 8, 0, tzinfo=TZ)):
        _freeze(engine, when)
        await engine.tick()
        await _settle()
        attrs = _last(fake_ha, STATUS_ENTITY)[2]
        assert tuple(attrs) == tuple(STATUS_KEYS_0_23)
        assert all(tuple(r) == _with_ends(TIMELINE_ROW_KEYS, r) for r in attrs["timeline"])
        assert tuple(attrs["tomorrow"]) == ("date", "template", "template_id", "template_kind", "pending", "away", "chapters")
        tomorrow_keys = ("id", "name", "color", "kind", "nominal", "latest", "fade")
        assert all(tuple(r) == _with_ends(tomorrow_keys, r, "fade") for r in attrs["tomorrow"]["chapters"])
        assert tuple(_last(fake_ha, CHAPTER_ENTITY)[2]) == CHAPTER_KEYS_0_23
        if attrs["carry_over"]:
            carried = True
            assert tuple(attrs["carry_over"]) == ("chapter_id", "name", "color", "until")
        dump = engine.last_status.model_dump()
        assert "after_midnight" not in dump and all("end_earliest" not in r for r in dump["timeline"] + dump["tomorrow"]["chapters"])
    assert carried


async def test_tails_are_published_apart_from_the_timeline(engine, fake_ha):
    """Today's rows marked after midnight go under `after_midnight`, each as `timeline`'s rows with its own day, and are on
    neither `timeline` nor tomorrow's chapters; the other keys are those of a day with none. The carry-over of a chapter that
    began after midnight says when (`since`); the installed cards ignore it."""
    from cadence.models import ChapterStart

    from .test_chapter_ends import _ch
    from .test_default_chapter import _tmpl

    _configure(engine, fake_ha)
    _tmpl(
        engine,
        _ch("morning", ChapterStart(kind="clock", time="07:00")),
        _ch("overnight", ChapterStart(kind="clock", time="23:30"), "day_cloudy"),
        _ch("late", ChapterStart(kind="clock", time="01:00", after_midnight=True), "day_cloudy", fade_minutes=10),
        default=None,
    )
    _freeze(engine, datetime(2026, 9, 22, 23, 45, tzinfo=TZ))
    await engine.tick()
    await _settle()
    attrs = _last(fake_ha, STATUS_ENTITY)[2]
    assert [r["id"] for r in attrs["timeline"]] == ["morning", "overnight"]
    assert [r["id"] for r in attrs["tomorrow"]["chapters"]] == ["morning", "overnight"]
    i = STATUS_KEYS_0_23.index("timeline") + 1
    assert tuple(attrs) == (*STATUS_KEYS_0_23[:i], "after_midnight", *STATUS_KEYS_0_23[i:])
    (late,) = attrs["after_midnight"]
    assert tuple(late) == (*TIMELINE_ROW_KEYS, "day") and all(tuple(r) == TIMELINE_ROW_KEYS for r in attrs["timeline"])
    assert (late["id"], late["day"], late["start"], late["nominal"], late["fade"]) == (
        "late",
        "2026-09-22",
        "2026-09-23T01:00:00-07:00",
        "2026-09-23T01:00:00-07:00",
        10,
    )
    assert tuple(_last(fake_ha, CHAPTER_ENTITY)[2]) == CHAPTER_KEYS_0_23
    _freeze(engine, datetime(2026, 9, 23, 2, 0, tzinfo=TZ))
    await engine.tick()
    await _settle()
    attrs = _last(fake_ha, STATUS_ENTITY)[2]
    assert attrs["chapter"]["id"] == "late"
    assert attrs["carry_over"] == {
        "chapter_id": "late",
        "name": "Late",
        "color": None,
        "until": "2026-09-23T07:00:00-07:00",
        "since": "2026-09-23T01:00:00-07:00",
    }
    assert [(r["id"], r["day"]) for r in attrs["after_midnight"]] == [("late", "2026-09-23")]


def _tails_status(tails: int, ends: bool = True):
    """The heavy status of the trim tests with a beneath, ends on today's rows and `tails` rows of today that start after midnight."""
    from cadence.models import ResolvedChapter

    st = _heavy_tomorrow_status(events=30)
    st.beneath = {"id": "night", "name": "Night", "color": "#223344"}
    for r in st.timeline:
        r.end = "2026-09-22T10:00:00-07:00"
    st.after_midnight = [
        ResolvedChapter(
            chapter_id=f"late_{i}",
            name=f"Late {i} " + "x" * 120,
            kind="clock",
            start="2026-09-23T01:00:00-07:00",
            nominal="2026-09-23T01:00:00-07:00",
            end="2026-09-23T03:00:00-07:00" if ends else None,
            day="2026-09-22",
            tail=True,
        )
        for i in range(tails)
    ]
    return st


def test_the_tails_go_last_in_the_trim():
    """Everything else goes first, the rows' ends and the default beneath included; only then are the rows that start after
    midnight dropped. At the limit: one row fewer and they stay (with no ends, no default and no events, under the limit);
    one more and they go, leaving today's rows whole. The status is left alone."""
    from cadence.engine.publish import _TRIMS, MAX_ATTR_BYTES, _drop_after_midnight, _drop_ends

    def attrs_of(st):
        return build_entities(st, version="0", auto_mode="windows", auto_windows=[], auto_source="always")[STATUS_ENTITY][1]

    assert _TRIMS[-2:] == (_drop_ends, _drop_after_midnight)  # after the ends, and the last
    small = attrs_of(_tails_status(2))
    assert len(json.dumps(small)) <= MAX_ATTR_BYTES and len(small["after_midnight"]) == 2
    assert small["events"] == _heavy_tomorrow_status(30).events[-20:] and small["tomorrow"] is None  # (the early steps ran)
    assert small["beneath"]["id"] == "night" and all("end" in r for r in [*small["timeline"], *small["after_midnight"]])  # (the ends stayed)
    first_dropped = next(n for n in range(2, 400) if "after_midnight" not in attrs_of(_tails_status(n)))
    kept = attrs_of(_tails_status(first_dropped - 1))
    assert len(kept["after_midnight"]) == first_dropped - 1 and len(json.dumps(kept)) <= MAX_ATTR_BYTES
    assert kept["events"] == [] and "beneath" not in kept and not any("end" in r for r in [*kept["timeline"], *kept["after_midnight"]])
    st = _tails_status(first_dropped)
    gone = attrs_of(st)
    assert "after_midnight" not in gone and len(json.dumps(gone)) <= MAX_ATTR_BYTES
    assert [r["id"] for r in gone["timeline"]] == ["lobby", "hall"] and "beneath" not in gone
    assert len(st.after_midnight) == first_dropped  # (publishing leaves the status alone)


# ---------------------------------------------------------------- a start by light

def test_light_from_goes_with_the_other_optional_keys_in_the_trim():
    """`light_from` (when a start by light may begin) is on today's rows, the rows after midnight and tomorrow's, and is the
    first thing the trim takes: no card in a building reads it. A status that is over the limit only because of it loses it and
    nothing else (tomorrow, the music's cover art, the events, the ends all stay); one that is over by more loses it too, and the rest
    in the usual order; one under the limit keeps it."""
    from cadence.engine.publish import MAX_ATTR_BYTES, build_entities
    from cadence.models import ResolvedChapter

    def attrs_of(st):
        return build_entities(st, version="0", auto_mode="windows", auto_windows=[], auto_source="always")[STATUS_ENTITY][1]

    window = "2026-09-22T16:43:20-07:00"

    def status(n: int, light: bool = True):
        """The heavy status with `n` of tomorrow's rows, today's two rows and a row after midnight, each by light when `light`."""
        st = _heavy_tomorrow_status(events=12)
        st.tomorrow["chapters"] = [{**c, **({"light_from": window} if light else {})} for c in st.tomorrow["chapters"][:n]]
        for r in st.timeline:
            r.light_from = window if light else None
        st.after_midnight = [
            ResolvedChapter(
                chapter_id="late", name="Late", kind="sun", start=None, nominal="2026-09-23T06:30:00-07:00", tail=True, day="2026-09-22",
                light_from=window if light else None,
            )
        ]
        return st

    def size(st) -> int:
        return len(json.dumps(_untrimmed(st)))

    # How many of tomorrow's rows tip it over only with `light_from`: it fits without the key, and does not with it.
    n = next(n for n in range(1, 121) if size(status(n, light=False)) <= MAX_ATTR_BYTES < size(status(n)))
    st = status(n)
    attrs = attrs_of(st)
    assert len(json.dumps(attrs)) <= MAX_ATTR_BYTES
    rows = [*attrs["timeline"], *attrs["after_midnight"], *attrs["tomorrow"]["chapters"]]
    assert len(rows) == 2 + 1 + n and not any("light_from" in r for r in rows)  # (the key went from all three places)
    assert attrs["events"] == st.events and attrs["events_dropped"] == 3
    assert all(r["music"] and r["music"][0]["image"] == "https://example.com/a.png" for r in attrs["timeline"])
    assert st.tomorrow["chapters"][0]["light_from"] == window and st.timeline[0].light_from == window  # (publishing leaves the status alone)

    # Over by more: it goes too, then the usual order (tomorrow before the events).
    attrs = attrs_of(status(120))
    assert attrs["tomorrow"] is None and not any("light_from" in r for r in [*attrs["timeline"], *attrs["after_midnight"]])

    # Under the limit: kept, in the place `_row` puts it (after `latest`, before `enabled`), on each of the three kinds of row.
    small = status(3)
    small.events = small.events[:3]
    attrs = attrs_of(small)
    assert [r["light_from"] for r in attrs["timeline"]] == [window] * 2 and attrs["after_midnight"][0]["light_from"] == window
    assert [c["light_from"] for c in attrs["tomorrow"]["chapters"]] == [window] * 3
    assert all(list(r)[list(r).index("latest") + 1] == "light_from" for r in [*attrs["timeline"], *attrs["after_midnight"]])


def _untrimmed(st) -> dict:
    """The attributes `build_entities` would post if no trim ran."""
    from cadence.engine import publish

    saved = publish._TRIMS
    publish._TRIMS = ()
    try:
        return publish.build_entities(st, version="0", auto_mode="windows", auto_windows=[], auto_source="always")[STATUS_ENTITY][1]
    finally:
        publish._TRIMS = saved


# ----------------------------------------------------------------------------- the days entity's `holds` (0.26.0)


def _coming(n: int = 28, holds: list[str] | None = None) -> list[dict]:
    days = []
    for i in range(n):
        d = {"date": f"2026-10-{i + 1:02d}", "template": "Standard day", "template_id": "standard_day", "kind": "default"}
        d |= {"pending": False, "away": False}
        if holds is not None:
            d["holds"] = list(holds)
        days.append(d)
    return days


def test_the_days_entity_posts_holds_as_given_when_it_fits():
    from cadence.engine.publish import DAYS_ENTITY, build_days

    days = _coming(3)
    days[1]["holds"] = ["Group in", "Wedding"]
    state, attrs = build_days(days)[DAYS_ENTITY]
    assert attrs["days"] == days and attrs["dropped"] == 0 and state == "0"
    assert list(attrs["days"][1]) == ["date", "template", "template_id", "kind", "pending", "away", "holds"]


def test_a_long_list_of_names_goes_before_any_day_and_keeps_the_days_entity_under_the_limit():
    """Twenty-eight days, each naming many long conditions: the names go first, from the far end, until the entity is
    under the limit; every day stays, with every key it had before 0.26.0. The days given are not changed."""
    from cadence.engine.publish import DAYS_ENTITY, MAX_ATTR_BYTES, _size, build_days

    names = [f"A condition with a rather long name, number {i}" for i in range(12)]
    days = _coming(28, names)
    assert _size({"days": days}) > MAX_ATTR_BYTES  # over the limit with the names
    _, attrs = build_days(days)[DAYS_ENTITY]
    assert _size(attrs) <= MAX_ATTR_BYTES and attrs["dropped"] == 0 and len(attrs["days"]) == 28
    kept = [("holds" in d) for d in attrs["days"]]
    assert kept[0] and not kept[-1] and kept == sorted(kept, reverse=True)  # the near days keep theirs
    assert all(d["holds"] == names for d in attrs["days"] if "holds" in d)
    assert [{k: v for k, v in d.items() if k != "holds"} for d in attrs["days"]] == _coming(28)
    assert all(d["holds"] == names for d in days)  # (the engine's list is left alone)


def test_once_the_names_are_gone_the_days_are_cut_as_before():
    """Days too big even without the names: the names go, then days from the far end, exactly as without them."""
    from cadence.engine.publish import DAYS_ENTITY, build_days

    def heavy(holds):
        days = _coming(28, holds)
        for d in days:
            d["template"] = "x" * 600
        return days

    _, with_names = build_days(heavy(["Group in"]))[DAYS_ENTITY]
    _, without = build_days(heavy(None))[DAYS_ENTITY]
    assert with_names == without and without["dropped"] > 0
