"""A music action Home Assistant refuses is marked on its chapter's row of sensor.cadence_status."""

from __future__ import annotations

import asyncio
from datetime import datetime

from cadence.config import Options
from cadence.engine.engine import Engine
from cadence.engine.reporting.publish import STATUS_ENTITY, music_summary
from cadence.services import commands

from .test_engine import TZ, _configure, _freeze
from .test_publish import _give_music, _last, _settle

PLAYLIST = {
    "kind": "spotify_context",
    "entity_id": "media_player.spotify",
    "label": "Morning Mix",
    "media_content_id": "spotify:playlist:abc",
    "device": "Zone A",
}
ZONE = {"kind": "volume_set", "entity_id": "media_player.zone_a", "volume": 0.4}
REFUSED = 'service_validation_error: SAM1005E - The "SpotifyConnectUsername" configuration option was not supplied'
PLAY = ("spotifyplus", "player_media_play_context")


async def _rows(engine, fake_ha):
    """Let the music run (it is started in the background), then read the timeline as published."""
    await engine.tick()
    for _ in range(3):
        await _settle()
    await engine.tick()
    await _settle()
    _, _, attrs = _last(fake_ha, STATUS_ENTITY)
    return {r["id"]: r for r in attrs["timeline"]}


async def test_a_refused_music_action_is_marked_on_its_chapters_row(engine, fake_ha):
    _configure(engine, fake_ha)
    _give_music(engine, "daytime_am", [ZONE, PLAYLIST])
    _give_music(engine, "daytime_pm", [ZONE, PLAYLIST])  # the afternoon: the same music
    fake_ha.failing[PLAY] = REFUSED
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))  # Daytime: runs the morning chapter's music
    rows = await _rows(engine, fake_ha)
    zone, playlist = rows["daytime_am"]["music"]
    assert playlist["failed"] is True and "SpotifyConnectUsername" in playlist["error"]
    assert "failed" not in zone and "error" not in zone  # the action that worked says nothing
    # Only the chapter that ran it: the afternoon plays the same thing later and has not tried yet.
    assert len(rows["daytime_pm"]["music"]) == 2 and all("failed" not in m for m in rows["daytime_pm"]["music"])


async def test_an_action_that_works_leaves_another_ones_mark_alone(engine, fake_ha):
    _configure(engine, fake_ha)
    _give_music(engine, "daytime_am", [PLAYLIST, ZONE])
    fake_ha.failing[PLAY] = REFUSED
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    rows = await _rows(engine, fake_ha)
    zone, playlist = rows["daytime_am"]["music"]  # the set-up runs first, then what plays
    assert playlist["failed"] is True and "failed" not in zone


async def test_a_playlist_that_started_is_not_marked_for_a_refused_shuffle(engine, fake_ha):
    _configure(engine, fake_ha)
    _give_music(engine, "daytime_am", [{"kind": "play_playlist", "entity_id": "media_player.sonos", "media_content_id": "x", "shuffle": True}])
    fake_ha.failing[("media_player", "shuffle_set")] = "does not support this service"
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    rows = await _rows(engine, fake_ha)
    assert ("media_player", "play_media") in [c[:2] for c in fake_ha.calls]  # it was still started, as before
    assert "failed" not in rows["daytime_am"]["music"][0]


async def test_two_actions_on_one_player_are_marked_apart(engine, fake_ha):
    _configure(engine, fake_ha)
    quiet = {"kind": "volume_set", "entity_id": "media_player.zone_a", "volume": 0.0}
    _give_music(engine, "daytime_am", [quiet, ZONE])  # zone_a to 0, then to 0.4
    fake_ha.failing[("media_player", "volume_set")] = lambda target, data: "zone busy" if data["volume_level"] == 0.4 else None
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    rows = await _rows(engine, fake_ha)
    first, second = rows["daytime_am"]["music"]
    assert "failed" not in first and second["failed"] is True


async def test_a_slow_refusal_does_not_overwrite_a_later_try_that_worked(engine, fake_ha):
    _configure(engine, fake_ha)
    _give_music(engine, "daytime_am", [PLAYLIST])
    give_up = asyncio.Event()
    tries = []

    async def first_try_hangs_then_fails(target, data):
        tries.append(data)
        if len(tries) == 1:
            await give_up.wait()
            return REFUSED
        return None

    fake_ha.failing[PLAY] = first_try_hangs_then_fails
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    await _settle()
    assert await commands.handle(engine, {"command": "apply", "chapter_id": "daytime_am"})  # the second try works at once
    await _settle()
    give_up.set()  # only now does the first one come back with its refusal
    rows = await _rows(engine, fake_ha)
    assert len(tries) == 2 and "failed" not in rows["daytime_am"]["music"][0]


async def test_a_dry_run_does_not_clear_a_real_mark(engine, fake_ha):
    _configure(engine, fake_ha)
    _give_music(engine, "daytime_am", [PLAYLIST])
    fake_ha.failing[PLAY] = REFUSED
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await _rows(engine, fake_ha)
    engine.opts.dry_run = True
    assert engine.is_dry_run()
    assert await commands.handle(engine, {"command": "apply", "chapter_id": "daytime_am"})  # nothing is sent
    rows = await _rows(engine, fake_ha)
    assert rows["daytime_am"]["music"][0]["failed"] is True


async def test_a_listener_that_breaks_does_not_break_the_music(engine, fake_ha, caplog):
    from cadence.models import MusicAction

    def broken(*_):
        raise RuntimeError("listener broke")

    await engine.exec._reported_music(MusicAction(**ZONE), broken)  # must not raise
    assert ("media_player", "volume_set") in [c[:2] for c in fake_ha.calls]
    assert "listener broke" in caplog.text


async def test_errors_are_dropped_before_cover_art_near_the_recorders_limit(engine, fake_ha):
    import json

    from cadence.engine.reporting.publish import MAX_ATTR_BYTES

    _configure(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))

    async def published(pad):
        art = "https://example.com/" + "a" * pad
        _give_music(engine, "daytime_am", [{**PLAYLIST, "media_content_id": f"spotify:playlist:{i}", "image": art} for i in range(8)])
        rows = await _rows(engine, fake_ha)
        return rows, len(json.dumps(_last(fake_ha, STATUS_ENTITY)[2]))

    _, small = await published(0)
    # Cover art that leaves the status just under the limit, with room for the events the refusal journals.
    pad = (MAX_ATTR_BYTES - 1200 - small) // 8
    rows, size = await published(pad)
    assert MAX_ATTR_BYTES - 1500 < size < MAX_ATTR_BYTES and all("image" in m for m in rows["daytime_am"]["music"])
    fake_ha.failing[PLAY] = "x" * 400  # eight refusals with long errors push it over
    assert await commands.handle(engine, {"command": "apply", "chapter_id": "daytime_am"})
    rows, size = await published(pad)
    music = rows["daytime_am"]["music"]
    assert size < MAX_ATTR_BYTES
    assert all(m["failed"] is True and "error" not in m for m in music)  # the reason goes first
    assert all("image" in m for m in music)  # the covers stay


async def test_the_mark_goes_when_the_action_works_on_a_later_try(engine, fake_ha):
    _configure(engine, fake_ha)
    _give_music(engine, "daytime_am", [PLAYLIST])
    fake_ha.failing[PLAY] = REFUSED
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    rows = await _rows(engine, fake_ha)
    assert rows["daytime_am"]["music"][0]["failed"] is True
    del fake_ha.failing[PLAY]
    assert await commands.handle(engine, {"command": "apply", "chapter_id": "daytime_am"})
    rows = await _rows(engine, fake_ha)
    assert "failed" not in rows["daytime_am"]["music"][0]


async def test_the_mark_survives_a_restart(engine, fake_ha, store, tmp_path):
    _configure(engine, fake_ha)
    _give_music(engine, "daytime_am", [PLAYLIST])
    fake_ha.failing[PLAY] = REFUSED
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await _rows(engine, fake_ha)
    again = Engine(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)  # type: ignore[arg-type]
    again.on_connection(True)
    _freeze(again, datetime(2026, 9, 22, 9, 5, tzinfo=TZ))
    del fake_ha.failing[PLAY]  # the chapter is already applied: nothing is run again
    rows = await _rows(again, fake_ha)
    assert rows["daytime_am"]["music"][0]["failed"] is True


async def test_yesterdays_marks_are_not_shown_today(engine, fake_ha):
    _configure(engine, fake_ha)
    _give_music(engine, "daytime_am", [PLAYLIST])
    fake_ha.failing[PLAY] = REFUSED
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await _rows(engine, fake_ha)
    del fake_ha.failing[PLAY]
    _freeze(engine, datetime(2026, 9, 23, 9, 0, tzinfo=TZ))
    rows = await _rows(engine, fake_ha)
    assert "failed" not in rows["daytime_am"]["music"][0]
    _freeze(engine, datetime(2026, 9, 25, 9, 0, tzinfo=TZ))
    await _rows(engine, fake_ha)
    assert not any(k.startswith("2026-09-22") for k in engine.chapter_music.failed)  # and they are not kept for ever


async def test_a_long_error_is_cut_short(engine, fake_ha):
    _configure(engine, fake_ha)
    _give_music(engine, "daytime_am", [PLAYLIST])
    fake_ha.failing[PLAY] = "x" * 5000
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    rows = await _rows(engine, fake_ha)
    assert len(rows["daytime_am"]["music"][0]["error"]) <= 200


async def test_a_failed_action_started_after_a_delay_is_marked_too(engine, fake_ha):
    _configure(engine, fake_ha)
    _give_music(engine, "daytime_am", [{**PLAYLIST, "delay_seconds": 0.01}])
    fake_ha.failing[PLAY] = REFUSED
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    await asyncio.sleep(0.05)
    rows = await _rows(engine, fake_ha)
    assert rows["daytime_am"]["music"][0]["failed"] is True


def test_music_summary_passes_the_mark_through():
    done = music_summary([{**PLAYLIST, "failed": True, "error": "no"}, {**ZONE, "failed": False, "error": None}])
    assert done[0]["failed"] is True and done[0]["error"] == "no"
    assert "failed" not in done[1] and "error" not in done[1]
