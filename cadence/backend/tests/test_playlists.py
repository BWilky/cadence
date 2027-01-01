"""What a chapter plays from Spotify, listed for a card (`sensor.cadence_playlists`) and changed from one (the `playlist` command)."""

from __future__ import annotations

from datetime import datetime

import pytest

from cadence.engine.engine import KIND_TEMPLATE
from cadence.engine.reporting.publish import MAX_ATTR_BYTES, PLAYLISTS_ENTITY, _size, build_playlists
from cadence.models import Chapter, ChapterMusic, MusicAction, MusicChoice
from cadence.services import commands

from .test_chapter_music import CHRISTMAS, COFFEE, DECEMBER, FADE_UP, _media, _started
from .test_engine import TZ, _configure, _freeze
from .test_publish import _last, _settle
from .test_shared_chapters import _def, _place

JAZZ = "spotify:playlist:37i9dQZF1DXjazz"
COVER = "https://i.scdn.co/image/jazz"
JUNE, DECEMBER_10 = (datetime(2026, m, d, 9, 0, tzinfo=TZ) for m, d in ((6, 10), (12, 10)))
SHUFFLED = {**COFFEE, "shuffle": True, "device": "Bar", "image": "https://i.scdn.co/image/coffee"}


@pytest.fixture
async def bar(engine, fake_ha):
    """Coffee twice a day on the template that runs, with a playlist of its own for December; Dinner on another template alone."""
    _configure(engine, fake_ha)
    choices = [
        MusicChoice(id="xmas", name="Christmas", when=[DECEMBER], plays=[CHRISTMAS]),
        MusicChoice(id="loud", name="Louder", when=[{**DECEMBER, "start": "07-01", "end": "07-02"}], inherit_plays=True, inherit_setup=False),
    ]
    put = engine.store.put
    put("chapter", "coffee", _def("coffee", "Coffee", color="#e8b45a", music=ChapterMusic(plays=[SHUFFLED], setup=[FADE_UP], choices=choices)))
    put("chapter", "dinner", _def("dinner", "Dinner", music=ChapterMusic(plays=[COFFEE])))
    put("chapter", "quiet", _def("quiet", "Quiet"))
    places = [_place("morning", "coffee"), _place("noon", "quiet", "12:00"), _place("later", "coffee", "15:00")]
    put(KIND_TEMPLATE, "standard_day", {"id": "standard_day", "name": "Standard day", "chapters": places})
    put(KIND_TEMPLATE, "guests", {"id": "guests", "name": "Guests", "chapters": [_place("morning", "dinner")]})
    yield engine
    engine.exec.cancel_all_fades()


async def _listed(engine, fake_ha, now) -> dict[str, dict]:
    _freeze(engine, now)
    await engine.tick()
    await _settle()
    return {c["id"]: c for c in _last(fake_ha, PLAYLISTS_ENTITY)[2]["chapters"]}


async def _change(engine, **kw) -> tuple[bool, str]:
    data = {"command": "playlist", "chapter_id": "coffee", "choice": "", "media_id": JAZZ, "media_title": "Jazz", "media_image": COVER, **kw}
    ok = await commands.handle(engine, data)
    return ok, engine.last_command["message"]


async def test_the_sensor_lists_each_chapter_once(bar, fake_ha):
    listed = await _listed(bar, fake_ha, JUNE)
    assert set(listed) == {"coffee", "dinner"}  # not the one that plays nothing
    assert _last(fake_ha, PLAYLISTS_ENTITY)[1] == "2"
    coffee = listed["coffee"]
    assert (coffee["name"], coffee["color"], coffee["rows"]) == ("Coffee", "#e8b45a", ["morning", "later"])
    usual = {"choice": "", "name": "", "label": "Coffee", "image": SHUFFLED["image"], "entity_id": "media_player.spotify", "today": True}
    xmas = {**usual, "choice": "xmas", "name": "Christmas", "label": "Christmas", "image": None, "today": False}
    assert coffee["lines"] == [usual, xmas]  # "Louder" plays what the chapter plays: no line of its own


async def test_the_line_that_plays_today_is_marked(bar, fake_ha):
    listed = await _listed(bar, fake_ha, DECEMBER_10)
    assert [(line["choice"], line["today"]) for line in listed["coffee"]["lines"]] == [("", False), ("xmas", True)]


async def test_not_on_today_has_no_rows(bar, fake_ha):
    dinner = (await _listed(bar, fake_ha, JUNE))["dinner"]
    assert dinner["rows"] == [] and [line["today"] for line in dinner["lines"]] == [False]


async def test_no_sensor_until_a_chapter_has_a_playlist(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, JUNE)
    await engine.tick()
    await _settle()
    assert PLAYLISTS_ENTITY not in {p[0] for p in fake_ha.posted}


async def test_the_last_playlist_taken_out_empties_it(bar, fake_ha):
    await _listed(bar, fake_ha, JUNE)
    for cid in ("coffee", "dinner"):
        bar.store.put("chapter", cid, {**bar.store.get("chapter", cid), "music": None})
    assert await _listed(bar, fake_ha, JUNE.replace(minute=1)) == {}


@pytest.mark.parametrize("choice", ["", "xmas"])
async def test_a_save_changes_that_line_alone(bar, fake_ha, choice):
    before = bar.store.get("chapter", "coffee")
    ok, message = await _change(bar, choice=choice)
    assert ok and message == f"Coffee{' · Christmas' if choice else ''} plays Jazz from the next time it starts"
    of = before["music"]["choices"][0] if choice else before["music"]
    of["plays"][0].update(media_content_id=JAZZ, media_content_type="playlist", label="Jazz", image=COVER)
    assert bar.store.get("chapter", "coffee") == before
    lines = (await _listed(bar, fake_ha, JUNE))["coffee"]["lines"]
    assert [line["label"] for line in lines] == (["Coffee", "Jazz"] if choice else ["Jazz", "Christmas"])


async def test_an_album(bar):
    assert (await _change(bar, media_id="spotify:album:6nZrH3AKZK", media_image="http://plain.example/x.jpg"))[0]
    action = bar.store.get("chapter", "coffee")["music"]["plays"][0]
    assert (action["media_content_id"], action["media_content_type"], action["image"]) == ("spotify:album:6nZrH3AKZK", "album", None)


async def test_a_save_while_it_runs_sends_nothing(bar, fake_ha):
    await _listed(bar, fake_ha, JUNE)
    assert _started(fake_ha) == ["coffee"]
    before = len(_media(fake_ha))
    assert (await _change(bar))[0]
    for minute in (1, 2):
        await _listed(bar, fake_ha, JUNE.replace(minute=minute))
    assert len(_media(fake_ha)) == before
    await _listed(bar, fake_ha, JUNE.replace(hour=15, minute=1))
    assert _started(fake_ha) == ["coffee", "37i9dQZF1DXjazz"]  # its next start
    shuffled = [c[3] for c in fake_ha.calls if c[1] == "player_media_play_context"][-1]
    assert shuffled["shuffle"] is True and shuffled["device_id"] == "Bar"


@pytest.mark.parametrize(
    ("kw", "said"),
    [
        ({"chapter_id": "gone"}, "Unknown chapter 'gone'"),
        ({"choice": "gone"}, "Coffee no longer has that variation"),
        ({"choice": "loud"}, "Coffee no longer has that variation"),
        ({"chapter_id": "quiet"}, "Quiet has no playlist to change"),
        ({"chapter_id": "quiet", "choice": "xmas"}, "Quiet no longer has that variation"),
        *(({"media_id": bad}, "Choose a Spotify playlist or album") for bad in ("spotify:track:x", "https://open.spotify.com/playlist/x", "", None)),
    ],
)
async def test_what_it_refuses(bar, kw, said):
    before = bar.store.list("chapter")
    assert await _change(bar, **kw) == (False, said)
    assert bar.store.list("chapter") == before


def test_past_the_limit_the_covers_go():
    play = MusicAction(kind="spotify_context", entity_id="media_player.spotify", label="A playlist", image="https://i.scdn.co/image/" + "a" * 150)
    places = [Chapter(id=f"c{i}", ref=f"c{i}", name=f"Chapter {i}", music=ChapterMusic(plays=[play])) for i in range(50)]
    state, attrs = build_playlists(places, [], storyline="exterior", storyline_name="Exterior")["sensor.cadence_exterior_playlists"]
    assert state == "50" and _size(attrs) <= MAX_ATTR_BYTES and attrs["friendly_name"] == "Cadence playlists (Exterior)"
    assert all(line["image"] is None and line["label"] for c in attrs["chapters"] for line in c["lines"])
