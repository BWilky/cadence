"""The music handover on whole days: every chapter's music goes through it, and nothing else of the day waits for it."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pytest

from cadence.engine.engine import KIND_TEMPLATE
from cadence.engine.reporting.publish import STATUS_ENTITY
from cadence.models import ChapterMusic, Template
from cadence.seed import load_seed
from cadence.services import commands

from .conftest import make_engine
from .music_room import SPEAKER, ZONE, Room, playlist
from .test_chapter_ends import _ch, _template, at, clock
from .test_engine import _configure, _freeze
from .test_publish import _last, _settle
from .test_shared_chapters_api import _app_client
from .test_skip_ahead import _day


def music(name: str, *more: dict) -> ChapterMusic:
    return ChapterMusic(plays=[playlist(name)], setup=list(more))


class Day(Room):
    """The building at 16:55, on Afternoon and its music: Dinner at 17:00 and Evening at 18:30 each have their own."""

    def __init__(self, fake_ha, store, tmp_path, **fields) -> None:
        super().__init__(fake_ha, at(16, 55))
        self.store, self.path = store, tmp_path
        self.waits: list[tuple[datetime, asyncio.Future]] = []
        load_seed(store, "starter")
        self.engine = self._started()
        fields = {"afternoon": {"music": music("calm")}, "dinner": {"music": music("dinner")}, "evening": {"music": music("late")}} | fields
        _day(self.engine, fake_ha, **fields)
        s = self.engine.settings()
        s.music_player = SPEAKER
        self.engine.save_settings(s)
        self.plays("calm", length=200, at=0, volume=0.4)

    def _started(self):
        engine = make_engine(self.store, self.ha, self.path)
        engine.now = lambda: self.now
        engine.monotonic = engine.clock = lambda: self.now.timestamp()
        engine.chapter_music.handover.sleep = self.sleep
        return engine

    async def sleep(self, seconds: float) -> None:
        if seconds > 0:
            due = asyncio.get_running_loop().create_future()
            self.waits.append((self.now + timedelta(seconds=seconds), due))
            await due

    async def until(self, h: int, m: int, s: int = 0) -> None:
        """Second for second, with a tick each fifteen."""
        while self.now < at(h, m) + timedelta(seconds=s):
            await self.passes(1)
            for when, due in list(self.waits):
                if when <= self.now:
                    self.waits.remove((when, due))
                    if not due.done():
                        due.set_result(None)
            await self.turns()
            if self.now.second % 15 == 0:
                await self.tick()

    async def tick(self) -> None:
        await self.engine.tick()
        await self.turns()

    async def turns(self) -> None:
        for _ in range(4):
            await _settle()

    async def press(self, **command) -> None:
        assert await commands.handle(self.engine, {"command": "apply", **command}), self.engine.last_command
        await self.turns()

    async def restart(self) -> None:
        await self.engine.stop()
        await self.turns()
        self.waits.clear()
        self.engine = self._started()
        await self.tick()

    @property
    def names(self) -> list[str]:
        return [name for name, _ in self.started]

    def moment(self, name: str) -> datetime:
        """When a playlist was started."""
        return self.zero + timedelta(seconds=next(t for n, t in self.started if n == name))

    @property
    def status(self) -> dict:
        return _last(self.ha, STATUS_ENTITY)[2]

    def scene_at(self, name: str) -> bool:
        return ("scene", "turn_on", {"entity_id": f"scene.{name}"}, None) in self.ha.calls


@pytest.fixture
async def day(fake_ha, store, tmp_path):
    made = Day(fake_ha, store, tmp_path)
    await made.tick()
    assert made.heard == []  # Afternoon's own playlist is on already
    yield made
    await made.engine.stop()


# ----------------------------------------------------------------------------- the schedule
async def test_the_lights_do_not_wait(day):
    await day.until(17, 0)
    assert day.scene_at("dinner") and day.names == []
    await day.until(17, 3)
    assert day.moment("dinner") == at(17, 1) + timedelta(seconds=40) and day.volume == 0.4  # the second song of 200 s


async def test_the_tick_box_changes_it_at_once(fake_ha, store, tmp_path):
    day = Day(fake_ha, store, tmp_path, dinner={"music": music("dinner"), "music_now": True})
    await day.tick()
    await day.until(17, 1)
    assert day.moment("dinner") == at(17, 0) + timedelta(seconds=20)


async def test_the_newest_change_wins(day):
    await day.until(17, 0, 30)
    await day.press(chapter_id="evening", music="auto")
    await day.until(17, 10)
    assert day.names == ["late"]


async def test_a_chapter_without_music_leaves_the_wait_alone(fake_ha, store, tmp_path):
    day = Day(fake_ha, store, tmp_path, evening={"music": None})
    await day.tick()
    await day.until(17, 0, 30)
    await day.press(chapter_id="evening", music="auto")
    await day.until(17, 10)
    assert day.names == ["dinner"]


async def test_a_chapter_that_only_sets_the_zones_leaves_the_wait_alone(fake_ha, store, tmp_path):
    only = ChapterMusic(setup=[{"kind": "volume_set", "entity_id": ZONE, "volume": 0.2}])
    loud = {"kind": "volume_set", "entity_id": ZONE, "volume": 0.6}
    day = Day(fake_ha, store, tmp_path, dinner={"music": music("dinner", loud)}, evening={"music": only})
    await day.tick()
    await day.until(17, 0, 30)
    await day.press(chapter_id="evening", music="auto")
    await day.until(17, 10)
    assert day.names == ["dinner"] and day.zones() == [0.2]


async def test_a_light_changed_by_hand_leaves_the_fade(day):
    await day.until(17, 1, 30)  # in the middle of the fade down
    day.engine.sender.stop_fades()
    await day.until(17, 3)
    assert day.names == ["dinner"] and day.volume == 0.4


# ----------------------------------------------------------------------------- a person
async def test_a_persons_answer_beats_the_tick_box(fake_ha, store, tmp_path):
    day = Day(fake_ha, store, tmp_path, evening={"music": music("late"), "music_now": True})
    await day.tick()
    await day.press(chapter_id="evening", music="after_song")
    await day.until(16, 59)
    assert day.moment("late") == at(16, 58) + timedelta(seconds=20)


async def test_a_person_wants_it_now(day):
    await day.press(chapter_id="evening", music="now")
    await day.until(16, 56)
    assert day.moment("late") == at(16, 55) + timedelta(seconds=20)


async def test_back_to_the_playlist_that_is_on(day):
    await day.press(chapter_id="evening", music="auto")
    await day.until(16, 56)
    assert day.status["music_change"]["state"] == "waiting"
    assert await commands.handle(day.engine, {"command": "schedule"})
    await day.turns()
    await day.until(16, 59, 59)
    assert day.names == [] and day.levels == [] and "music_change" not in day.status


@pytest.mark.parametrize("command", [{"command": "schedule"}, {"command": "template", "template_id": "quiet"}])
async def test_what_an_early_start_still_waits_for_goes_with_it(fake_ha, store, tmp_path, command):
    day = Day(fake_ha, store, tmp_path, afternoon={"music": None}, dinner={"music": None})
    await day.tick()
    quiet = Template(id="quiet", name="Quiet", chapters=[_ch("calm", clock("07:00"), "dinner")])
    day.engine.store.put(KIND_TEMPLATE, "quiet", quiet.model_dump())
    await day.press(chapter_id="evening", music="after_song")
    await day.until(16, 56)
    assert day.status["music_change"]["state"] == "waiting"
    assert await commands.handle(day.engine, command)
    await day.turns()
    await day.until(17, 10)
    assert day.names == [] and day.volume == 0.4 and "music_change" not in day.status
    if command["command"] == "schedule":
        await day.until(18, 35)
        assert day.names == ["late"]  # at its own time it comes


async def test_the_running_chapter_started_again_leaves_its_playlist(day):
    await day.press()
    await day.until(16, 59)
    assert day.names == []


async def test_restart_in_a_template_change_restarts(day):
    assert await commands.handle(day.engine, {"command": "template", "template_id": "", "music": "restart"})
    await day.until(16, 59)
    assert day.names == ["calm"]


async def test_now_in_a_template_change(day):
    other = Template(id="second", name="Second", chapters=[_ch("other", clock("07:00"), "late", music=music("other"))])
    day.engine.store.put(KIND_TEMPLATE, "second", other.model_dump())
    assert await commands.handle(day.engine, {"command": "template", "template_id": "second", "music": "now"})
    await day.turns()
    await day.until(16, 56)
    assert day.moment("other") == at(16, 55) + timedelta(seconds=20)


# ----------------------------------------------------------------------------- what comes between
async def test_a_restart_goes_on_waiting(day):
    await day.until(17, 0, 40)
    await day.restart()
    await day.until(17, 10)
    assert day.names == ["dinner"] and day.moment("dinner") == at(17, 1) + timedelta(seconds=40) and day.volume == 0.4


DURING = {"down": (17, 1, 30), "changing": (17, 1, 42), "up": (17, 1, 52)}


@pytest.mark.parametrize("when", DURING)
@pytest.mark.parametrize("what", ["restart", "refused", "paused", "switched off", "second change", "Home Assistant away"])
async def test_the_level_always_comes_back(day, what, when):
    await day.until(*DURING[when])
    assert day.volume < 0.4
    if what == "restart":
        await day.restart()
    elif what == "refused":
        day.refused = {"volume_set"}
        await day.until(17, 3)
        day.refused = set()
    elif what == "paused":
        day.pause()
    elif what == "switched off":
        await day.engine.switch.off()
        await day.turns()
        assert day.volume == 0.4  # at once
    elif what == "second change":
        await day.press(chapter_id="evening", music="auto")
    else:
        day.ha.connected.clear()
        await day.until(17, 2, 30)
        day.ha.connected.set()
    await day.until(17, 12)
    assert day.volume == 0.4 and day.engine.chapter_music.handover.stored() is None
    assert len(day.names) == len(set(day.names)) or what in ("paused", "restart")


async def test_switched_off_while_it_waits(day):
    await day.until(17, 0, 30)
    await day.engine.switch.off()
    await day.until(17, 12)
    assert day.names == [] and day.levels == []


# ----------------------------------------------------------------------------- what is said and kept
async def test_the_status_says_it_waits(day):
    await day.tick()
    new = {r["id"]: r.get("music_new") for r in day.status["timeline"]}
    assert new["evening"] is True and new["dinner"] is True and new["afternoon"] is None and new["lunch"] is None
    await day.until(17, 0, 1)
    assert day.status["music_change"] == {"state": "waiting", "chapter": "dinner", "until": "2026-09-22T17:01:40-07:00"}
    await day.until(17, 1, 30)
    assert day.status["music_change"] == {"state": "changing", "chapter": "dinner"}
    await day.until(17, 3)
    assert "music_change" not in day.status


async def test_with_no_player_music_starts_as_before(day):
    s = day.engine.settings()
    s.music_player = None
    day.engine.save_settings(s)
    await day.until(17, 0, 1)
    assert day.moment("dinner") == at(17, 0) and day.levels == []
    assert not any("music_new" in r for r in day.status["timeline"]) and "handover" not in day.engine.store.get("runtime", "state")


async def test_an_old_page_keeps_the_tick_box(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, at(9, 0))
    _template(engine, _ch("dinner", clock("17:00"), "dinner", music_now=True))
    client = _app_client(engine)
    doc = next(t for t in (await client.get("/api/templates")).json() if t["id"] == "standard_day")
    assert doc["chapters"][0]["music_now"] is True
    del doc["chapters"][0]["music_now"]
    answer = await client.put("/api/templates/standard_day", json=doc)
    assert answer.status_code == 200, answer.text
    assert engine.templates()["standard_day"].chapters[0].music_now is True
    doc = answer.json()
    doc["chapters"][0]["music_now"] = False
    assert (await client.put("/api/templates/standard_day", json=doc)).status_code == 200
    assert engine.templates()["standard_day"].chapters[0].music_now is False
