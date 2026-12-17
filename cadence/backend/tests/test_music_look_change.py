"""What a look change inside a chapter does to music that is already playing.

A chapter set to start and stop music only when it is entered (the default) must leave the music alone
when its look changes with the sky: no second start of the playlist, and no zone dropped back to
silence by a fade from zero. Plain volume changes still follow the look.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from cadence.engine.engine import KIND_TEMPLATE
from cadence.models import Template

from .test_engine import TZ, _configure, _freeze
from .test_publish import _give_music, _settle

ZONE = "media_player.zone_a"
PLAYLIST = {
    "kind": "spotify_context",
    "entity_id": "media_player.spotify",
    "label": "Morning Mix",
    "media_content_id": "spotify:playlist:abc",
}
FADE_UP = {"kind": "volume_fade", "entity_id": ZONE, "volume": 0.3, "minutes": 20, "from_zero": True}
PLAIN_FADE = {"kind": "volume_fade", "entity_id": ZONE, "volume": 0.5, "minutes": 20}
SET_VOLUME = {"kind": "volume_set", "entity_id": ZONE, "volume": 0.5}
PLAY = ("spotifyplus", "player_media_play_context")


def _starts(fake_ha):
    return [c for c in fake_ha.calls if c[:2] == PLAY]


def _volumes(fake_ha):
    """Every volume sent to the zone, in order."""
    return [c[3]["volume_level"] for c in fake_ha.calls if c[:2] == ("media_player", "volume_set") and c[2] == {"entity_id": ZONE}]


@pytest.fixture
async def daytime(engine, fake_ha):
    """Daytime at 09:00 under a sunny sky, with the tracker set to follow the sensor at once."""
    _configure(engine, fake_ha)
    s = engine.settings()
    s.sky.smooth_minutes = 0
    s.sky.min_stay_minutes = 0
    engine.save_settings(s)
    yield engine
    engine.exec.cancel_all_fades()


async def _enter_sunny_then_turn_cloudy(engine, fake_ha):
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    await _settle()
    assert engine.last_status.variant["key"] == "sunny"
    entered = len(fake_ha.calls)
    fake_ha.set("sensor.lux", "100")
    _freeze(engine, datetime(2026, 9, 22, 9, 20, tzinfo=TZ))
    await engine.tick()
    await _settle()
    assert engine.last_status.variant["key"] == "cloudy"  # the look did change, inside the same chapter
    assert engine.applied["chapter_id"] == "daytime_am"
    return entered


def _restart_music_on_look_changes(engine):
    doc = engine.store.get(KIND_TEMPLATE, engine.settings().default_template_id)
    tmpl = Template(**doc)
    for c in tmpl.chapters:
        c.music_only_on_entry = False
    engine.store.put(KIND_TEMPLATE, tmpl.id, tmpl.model_dump())


async def test_a_look_change_does_not_start_the_spotify_playlist_again(daytime, fake_ha):
    _give_music(daytime, "day_sunny", [PLAYLIST])
    _give_music(daytime, "day_cloudy", [PLAYLIST])
    await _enter_sunny_then_turn_cloudy(daytime, fake_ha)
    assert len(_starts(fake_ha)) == 1  # entering the chapter, and not again


async def test_a_look_change_does_not_drop_a_zone_to_silence_again(daytime, fake_ha):
    _give_music(daytime, "day_sunny", [FADE_UP])
    _give_music(daytime, "day_cloudy", [FADE_UP])
    await _enter_sunny_then_turn_cloudy(daytime, fake_ha)
    assert _volumes(fake_ha) == [0.0]  # the jump to zero on entering, and not again


async def test_a_look_change_leaves_the_fade_up_from_entering_running(daytime, fake_ha):
    _give_music(daytime, "day_sunny", [FADE_UP])
    _give_music(daytime, "day_cloudy", [FADE_UP])
    _freeze(daytime, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await daytime.tick()
    await _settle()
    fade = daytime.exec._fades[ZONE]
    fake_ha.set("sensor.lux", "100")
    _freeze(daytime, datetime(2026, 9, 22, 9, 20, tzinfo=TZ))
    await daytime.tick()
    await _settle()
    assert daytime.last_status.variant["key"] == "cloudy"
    assert daytime.exec._fades[ZONE] is fade and not fade.done()


async def test_a_plain_fade_still_follows_the_look(daytime, fake_ha):
    _give_music(daytime, "day_sunny", [FADE_UP])
    _give_music(daytime, "day_cloudy", [PLAIN_FADE])
    await _enter_sunny_then_turn_cloudy(daytime, fake_ha)
    assert ZONE in daytime.exec.active_fades
    assert any("fade media_player.zone_a" in e["message"] and "→ 0.50" in e["message"] for e in daytime.store.recent_log())


async def test_set_volume_still_follows_the_look(daytime, fake_ha):
    _give_music(daytime, "day_sunny", [FADE_UP])
    _give_music(daytime, "day_cloudy", [SET_VOLUME])
    await _enter_sunny_then_turn_cloudy(daytime, fake_ha)
    assert _volumes(fake_ha) == [0.0, 0.5]


async def test_a_chapter_set_to_restart_music_runs_all_of_it_on_a_look_change(daytime, fake_ha):
    _restart_music_on_look_changes(daytime)
    _give_music(daytime, "day_sunny", [PLAYLIST, FADE_UP])
    _give_music(daytime, "day_cloudy", [PLAYLIST, FADE_UP])
    await _enter_sunny_then_turn_cloudy(daytime, fake_ha)
    assert len(_starts(fake_ha)) == 2
    assert _volumes(fake_ha) == [0.0, 0.0]


async def test_entering_the_next_chapter_starts_the_music_again(daytime, fake_ha):
    _give_music(daytime, "day_sunny", [PLAYLIST, FADE_UP])
    _freeze(daytime, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await daytime.tick()
    await _settle()
    _freeze(daytime, datetime(2026, 9, 22, 13, 30, tzinfo=TZ))  # the afternoon chapter, the same sunny look
    await daytime.tick()
    await _settle()
    assert daytime.applied["chapter_id"] == "daytime_pm"
    assert len(_starts(fake_ha)) == 2
    assert _volumes(fake_ha) == [0.0, 0.0]
