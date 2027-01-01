"""One playlist giving way to the next (`engine/sending/handover.py`), on its own: a speaker on a pretend clock."""

from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from cadence.engine.sending.actions import Executor
from cadence.engine.sending.handover import NOT_ON, Change, Handover
from cadence.models import MusicAction, Settings

from .music_room import SPEAKER, SPOTIFY, ZONE, ZONE_B, Room, playlist

NOON = datetime(2026, 12, 31, 12, 0, tzinfo=ZoneInfo("America/Vancouver"))
RISE = {"kind": "volume_fade", "entity_id": ZONE, "volume": 0.5, "minutes": 0, "from_zero": True}
PAUSE = {"kind": "pause", "entity_id": SPEAKER}


def change(*actions: dict, chapter: str = "evening", **how) -> Change:
    return Change(f"2026-12-31|{chapter}", chapter, [(f"/#{i}", MusicAction(**a)) for i, a in enumerate(actions)], **how)


COFFEE = change(playlist("coffee"))


class Hall(Room):
    def __init__(self, fake_ha, store) -> None:
        super().__init__(fake_ha, NOON)
        self.settings = Settings(music_player=SPEAKER)
        self.said: list[str] = []
        self.results: list[tuple[str, str | None]] = []
        self.store = store
        self.handover = self.new(None)

    def new(self, stored: dict | None) -> Handover:
        """The handover as a start of Cadence makes it."""
        exec = Executor(self.ha, self.store, lambda: False, lambda _: None)
        ask = SimpleNamespace(now=lambda: self.now, settings=lambda: self.settings)
        nothing = lambda *_: None  # noqa: E731
        made = Handover(stored, self.ha, exec, ask, SimpleNamespace(log=lambda *said: self.said.append(said[2]), save=nothing, wake=nothing))
        made.sleep = self.sleep
        return made

    def begin(self, what: Change) -> None:
        self.handover.begin(what, self.result)

    def result(self, where: str, m: MusicAction, error: str | None) -> None:
        self.results.append((m.kind, error))

    async def run(self) -> None:
        """Until nothing is under way any more."""
        for _ in range(3):
            if self.handover.task is not None:
                await asyncio.wait({self.handover.task})  # (a newer change may have ended it)
            await asyncio.gather(*self.handover.exec.tasks())


@pytest.fixture
def hall(fake_ha, store):
    return Hall(fake_ha, store)


# ----------------------------------------------------------------------------- when
async def test_it_waits_fades_changes_and_comes_back(hall):
    hall.plays("old", length=200, at=60, volume=0.32)
    hall.begin(COFFEE)
    await hall.run()
    assert hall.started == [("coffee", 140)]  # as the song ends
    down = [(t, v) for t, v in hall.levels if t < 140]
    assert down[0][0] == 120 and down[-1] == (139, 0) and len(down) == 20  # its last 20 seconds
    assert hall.volume == 0.32 and hall.levels[-1][0] == pytest.approx(165, abs=1)  # 5 s to see that it plays, 20 s up
    assert hall.results == [("spotify_context", None)] and hall.handover.status() is None and hall.handover.stored() is None


async def test_ten_minutes_at_most(hall):
    hall.plays("old", length=1800)
    hall.begin(COFFEE)
    await hall.run()
    assert hall.levels[0][0] == 600 and hall.started == [("coffee", 620)]


async def test_now_does_not_wait(hall):
    hall.plays("old", length=200)
    hall.begin(change(playlist("coffee"), now=True))
    await hall.run()
    assert hall.levels[0][0] == 0 and hall.started == [("coffee", 20)]


async def test_a_song_skipped_while_it_waits(hall):
    hall.plays("old", length=200)
    hall.when(50, lambda: hall.plays("old", length=100))
    hall.begin(COFFEE)
    await hall.run()
    assert hall.started == [("coffee", 150)]


async def test_a_pause_while_it_waits_drops_it(hall):
    hall.plays("old", length=200)
    hall.when(30, hall.pause)
    hall.begin(change(RISE, playlist("coffee")))
    await hall.run()
    assert hall.heard == [] and hall.handover.status() is None and hall.state == "paused"
    assert sum("paused" in s for s in hall.said) == 1


async def test_a_pause_while_it_fades_down_drops_it(hall):
    hall.plays("old", length=200, at=180)
    hall.when(8, hall.pause)
    hall.begin(COFFEE)
    await hall.run()
    assert hall.started == [] and hall.volume == 0.3


async def test_running_out_of_songs_is_not_a_pause(hall):
    hall.plays("old", length=200, at=150, songs=1)
    hall.settings.music_fade_seconds = 0
    hall.begin(COFFEE)
    await hall.run()
    assert [name for name, _ in hall.started] == ["coffee"]


async def test_nothing_playing_starts_at_once_and_comes_up(hall):
    hall.begin(COFFEE)
    await hall.run()
    assert hall.levels[0] == (0, 0) and hall.started == [("coffee", 0)] and hall.volume == 0.3 and len(hall.levels) == 21


# ----------------------------------------------------------------------------- whether
async def test_the_same_playlist_plays_on(hall):
    hall.plays("coffee")
    hall.zone(ZONE, 0.2)
    hall.begin(change(RISE, playlist("coffee")))
    assert not hall.handover.would_change(COFFEE.actions)
    await hall.run()
    assert hall.started == [] and hall.levels == [] and hall.zones() == [0.5]


async def test_the_same_playlist_starts_again_when_asked_to(hall):
    hall.plays("coffee", length=200)
    hall.begin(change(playlist("coffee"), even_if_on=True))
    await hall.run()
    assert hall.started == [("coffee", 200)]


async def test_would_change(hall):
    assert not hall.handover.would_change(COFFEE.actions)  # nothing plays
    hall.plays("old")
    assert hall.handover.would_change(COFFEE.actions) and hall.handover.would_change(change(PAUSE).actions)
    assert not hall.handover.would_change(change(RISE).actions)
    hall.settings.music_player = None
    assert not hall.handover.would_change(COFFEE.actions)


async def test_a_playlist_just_started_counts_before_spotify_says_so(hall):
    hall.plays("old", length=200)
    hall.begin(change(playlist("coffee"), now=True))
    await hall.run()
    hall._write(SPOTIFY, "playing", {"media_content_id": "spotify:playlist:old"})
    hall.ha.states[SPOTIFY]["last_updated"] = NOON.isoformat()  # what it last said is from before
    assert not hall.handover.would_change(COFFEE.actions)
    assert hall.handover.would_change(change(playlist("old")).actions)


# ----------------------------------------------------------------------------- what the speaker does not say
async def test_a_fade_of_zero_waits_and_cuts(hall):
    hall.settings.music_fade_seconds = 0
    hall.plays("old", length=200, at=60)
    hall.begin(COFFEE)
    await hall.run()
    assert hall.levels == [] and hall.started == [("coffee", 139)]


async def test_no_length_means_no_wait(hall):
    hall.plays("old", length=None)
    hall.begin(COFFEE)
    await hall.run()
    assert hall.started == [("coffee", 20)]


async def test_a_title_that_changed_stands_in_for_the_position(hall):
    hall.reports_position = False
    hall.plays("old", length=200, at=150)
    hall.begin(COFFEE)
    await hall.run()
    assert hall.started == [("coffee", 250)]  # where the first song is nobody knows: the one after it began at 50


async def test_a_speaker_that_is_gone(hall):
    hall.gone()
    hall.begin(COFFEE)
    await asyncio.sleep(0)
    hall.state = "unavailable"
    await hall.run()
    assert hall.started == [("coffee", 0)] and hall.levels == []


# ----------------------------------------------------------------------------- how loud
async def test_it_comes_back_to_the_level_it_found(hall):
    hall.plays("old", length=200, volume=0.9)
    hall.when(100, lambda: hall.turn(0.2))  # the Speak button, in the wait
    hall.begin(COFFEE)
    await hall.run()
    assert hall.volume == 0.2 and max(v for _, v in hall.levels) == 0.2


@pytest.mark.parametrize("when", [10, 23, 30])  # down, silent, up
async def test_someone_changes_the_volume_during_the_fade(hall, when):
    hall.plays("old", length=200, volume=0.9)
    hall.when(when, lambda: hall.turn(0.7))
    hall.begin(change(playlist("coffee"), now=True))
    await hall.run()
    assert hall.volume == 0.7 and hall.started == [("coffee", 20)]
    assert not [t for t, _ in hall.levels if t > when]


@pytest.mark.parametrize("late", [2, 5, 11, 25])
async def test_a_level_said_late_is_nobodys_hand(hall, late):
    hall.plays("old", length=200, at=60, volume=0.32)
    hall.reports_late = late
    hall.begin(COFFEE)
    await hall.run()
    assert hall.real == 0.32 and hall.handover.stored() is None


async def test_a_hand_is_known_though_the_speaker_says_it_late(hall):
    hall.plays("old", length=200, volume=0.9)
    hall.reports_late = 5
    hall.when(10, lambda: hall.turn(0.1))  # lower than anything sent yet
    hall.when(10, lambda: setattr(hall, "refused", {"volume_set"}))  # (and the fade does not talk over it meanwhile)
    hall.begin(change(playlist("coffee"), now=True))
    await hall.run()
    assert hall.real == 0.1 and hall.handover.level is None


async def test_now_while_it_is_silent_does_not_fade_silence(hall):
    hall.plays("old", length=200)
    hall.when(22, lambda: hall.begin(change(playlist("other"), now=True)))
    hall.begin(change(playlist("coffee"), now=True))
    await hall.run()
    assert hall.started == [("coffee", 20), ("other", 22)] and hall.volume == 0.3


async def test_a_playlist_spotify_has_paused_is_not_on(hall):
    hall.plays("coffee")
    hall._write(SPOTIFY, "paused", {"sp_context_uri": "spotify:playlist:coffee"})  # somebody's own music, from elsewhere
    assert hall.handover.would_change(COFFEE.actions)


async def test_a_zone_at_its_level_is_left_alone(hall):
    hall.plays("old")
    hall.zone(ZONE, 0.5)
    hall.zone(ZONE_B, 0.1)
    hall.begin(change(RISE, {**RISE, "entity_id": ZONE_B}, playlist("coffee"), now=True))
    await hall.run()
    assert hall.zones() == [] and hall.zones(ZONE_B) == [0.5]  # from where it is: no jump to zero


async def test_a_zone_rises_from_zero_in_the_morning(hall):
    hall.zone(ZONE, 0.5)
    hall.begin(change(RISE, playlist("coffee")))
    await hall.run()
    assert hall.zones() == [0, 0.5]


async def test_the_chapters_own_level_for_the_speaker(hall):
    hall.plays("old", volume=0.9)
    hall.begin(change({"kind": "volume_set", "entity_id": SPEAKER, "volume": 0.5}, playlist("coffee"), now=True))
    await hall.run()
    assert hall.volume == 0.5 and max(v for t, v in hall.levels if t >= 20) == 0.5


# ----------------------------------------------------------------------------- whether it came on
async def test_music_that_does_not_stay_on_is_started_once_more(hall):
    hall.stops_after = [0.4]
    hall.begin(COFFEE)
    await hall.run()
    assert [n for n, _ in hall.started] == ["coffee", "coffee"] and hall.state == "playing"
    assert hall.results == [("spotify_context", None)] and hall.volume == 0.3


async def test_music_that_never_starts_is_said(hall):
    hall.stops_after = [0.4, 0.4]
    hall.begin(COFFEE)
    await hall.run()
    assert len(hall.started) == 2 and hall.results == [("spotify_context", NOT_ON)] and hall.volume == 0.3


async def test_a_refusal_is_said_in_home_assistants_words(hall):
    hall.plays("old")
    hall.refused = {"player_media_play_context"}
    hall.begin(change(playlist("coffee"), now=True))
    await hall.run()
    assert hall.results == [("spotify_context", "player_media_play_context refused")] and hall.volume == 0.3


async def test_a_chapter_that_stops_the_music(hall):
    hall.plays("old", length=200, volume=0.4)
    hall.begin(change(PAUSE))
    await hall.run()
    assert [(t, v) for t, what, v in hall.heard if what == "stop"] == [(200, "media_pause")]
    assert hall.volume == 0.4 and hall.levels[-1][0] == 200 and hall.state == "paused"


# ----------------------------------------------------------------------------- the settings
@pytest.mark.parametrize("seconds, fits", [(0, True), (5, True), (60, True), (4, False), (-1, False), (61, False)])
def test_the_fade_is_none_or_five_seconds_and_more(seconds, fits):
    if fits:
        assert Settings(music_fade_seconds=seconds).music_fade_seconds == seconds
    else:
        with pytest.raises(ValidationError):
            Settings(music_fade_seconds=seconds)


def test_the_settings_to_begin_with():
    assert Settings().music_player is None and Settings().music_fade_seconds == 20
