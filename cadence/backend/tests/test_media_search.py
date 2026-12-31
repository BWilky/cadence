"""The Spotify search and its routes, as the web pages ask them."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cadence.api.routes import build_router

PLAYER = "media_player.garden_spotify"
BIRDS = {
    "uri": "spotify:album:birds",
    "name": "Birdsong",
    "artists": [{"name": "The Wrens"}, {"name": "The Larks"}],
    "release_date": "2019-04-01",
    "images": [{"url": "large.jpg"}, {"url": "small.jpg"}],
}
HOUR = {
    "uri": "spotify:playlist:hour",
    "name": "Quiet hour",
    "owner": {"display_name": "The garden"},
    "tracks": {"total": 12},
    "images": [{"url": "only.jpg"}],
}
WRENS = {"uri": "spotify:artist:wrens", "name": "The Wrens", "genres": ["folk", "choral", "field", "drone"], "followers": {"total": 40}}


@pytest.fixture
def asked(engine, fake_ha, monkeypatch):
    """The questions put to Home Assistant; `asked.answer` is what it says, an exception included."""

    class Asked(list):
        answer: object = {"response": {"result": {"items": [BIRDS, None, {"name": "No address"}]}}}

    asked = Asked()

    async def call_service(domain, service, **given):
        asked.append((domain, service, given))
        if isinstance(asked.answer, Exception):
            raise asked.answer
        return asked.answer

    monkeypatch.setattr(fake_ha, "call_service", call_service)
    return asked


@pytest.fixture
def client(engine) -> TestClient:
    app = FastAPI()
    app.include_router(build_router(engine))
    return TestClient(app)


def test_with_no_spotify_player_the_search_is_refused(client, asked):
    r = client.get("/api/spotify/search?q=birds")
    assert (r.status_code, r.json()) == (400, {"detail": "no SpotifyPlus media_player configured (Settings → System → Connections)"})
    assert client.get("/api/spotify/devices").json() == {"entity": None, "devices": []}
    assert asked == []


def test_the_search_asks_the_player_and_gives_its_answer(client, asked, fake_ha):
    fake_ha.states[PLAYER] = {"state": "idle", "attributes": {"sp_user_id": "garden", "source_list": ["Palm house"]}}
    r = client.get("/api/spotify/search?q= birds &type=album&limit=80")
    found = {
        "uri": "spotify:album:birds",
        "name": "Birdsong",
        "type": "album",
        "subtitle": "The Wrens, The Larks",
        "extra": "2019",
        "image": "small.jpg",
        "image_large": "large.jpg",
    }
    assert (r.status_code, r.json()) == (200, {"entity": PLAYER, "items": [found]})
    data = {"entity_id": PLAYER, "criteria": "birds", "limit_total": 50}
    assert asked == [("spotifyplus", "search_albums", {"data": data, "return_response": True})]
    assert client.get("/api/spotify/devices").json() == {"entity": PLAYER, "devices": ["Palm house"]}

    asked.answer = {"response": {"result": {"items": [HOUR]}}}
    [hour] = client.get("/api/spotify/search?q=quiet").json()["items"]  # (a playlist, when no type is given)
    assert (hour["type"], hour["subtitle"], hour["extra"]) == ("playlist", "The garden", "12 tracks")
    assert (hour["image"], hour["image_large"]) == ("only.jpg", "only.jpg")
    asked.answer = {"response": {"result": {"items": [WRENS]}}}
    [wrens] = client.get("/api/spotify/search?q=wrens&type=artist").json()["items"]
    assert (wrens["type"], wrens["subtitle"], wrens["extra"]) == ("artist", "folk, choral, field", "40 followers")
    assert (wrens["image"], wrens["image_large"]) == (None, None)
    assert [service for _, service, _ in asked[1:]] == ["search_playlists", "search_artists"]


def test_home_assistant_refusing_the_search_is_said(client, asked, engine):
    s = engine.settings()
    s.spotify_entity = PLAYER
    engine.save_settings(s)
    asked.answer = OSError("signed out")
    r = client.get("/api/spotify/search?q=birds")
    assert (r.status_code, r.json()) == (502, {"detail": "Spotify search failed: signed out"})
    assert client.get("/api/spotify/search?q=birds&type=track").json() == {"detail": "type must be playlist, album or artist"}
