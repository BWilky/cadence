"""What an open page hears of the storylines: the statuses it is sent when it connects, and the word that the list changed."""

from __future__ import annotations

import asyncio
import importlib
import json
import sys
import time

import anyio
import pytest
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient

import cadence
from cadence.api import ws
from cadence.config import Options
from cadence.engine.site import Site
from cadence.seed import load_seed

from .conftest import FakeHA


class _Building(FakeHA):
    """The fake with what the server itself asks of the client: a start and a stop."""

    def start(self) -> None:
        for cb in list(self._conn):
            cb(True)

    async def stop(self) -> None:
        self.connected.clear()


@pytest.fixture
def server(tmp_path, monkeypatch):
    """The add-on's own server (`cadence.main`), over a scratch folder, with the fake in place of Home Assistant."""
    for name in ("SUPERVISOR_TOKEN", "HA_URL", "HA_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CADENCE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CADENCE_DEV_NO_AUTH", "1")
    monkeypatch.setattr("cadence.ha.client.HAClient", lambda *a: _home())
    sys.modules.pop("cadence.main", None)
    module = importlib.import_module("cadence.main")
    yield module
    module.store.close()
    sys.modules.pop("cadence.main", None)
    del cadence.main


def _home() -> _Building:
    fake = _Building()
    fake.config["time_zone"] = "Etc/GMT+7"
    return fake


def _sent(sock, wanted, limit: float = 20) -> list[dict]:
    """What the server sends up to the first message that is `wanted`, that one last; a TimeoutError when it has not come in
    `limit` seconds. (The test client's own `receive_json` waits for ever.)"""
    end, got = time.monotonic() + limit, []

    async def receive() -> dict:
        with anyio.fail_after(max(0, end - time.monotonic())):
            return await sock._send_rx.receive()

    while not got or not wanted(got[-1]):
        got.append(json.loads(sock.portal.call(receive)["text"]))
    return got


def _first_messages(sock) -> list[dict]:
    """Everything the server sends before it answers a ping."""
    sock.send_json({"type": "ping"})
    return _sent(sock, lambda m: m == {"type": "pong"})[:-1]


def _heard(sock, wanted) -> dict:
    """The next message that is `wanted`."""
    return _sent(sock, wanted)[-1]


def _site_page(store, fake_ha, tmp_path, *others: str) -> tuple[Site, TestClient, list[dict]]:
    """A site, a server of nothing but its live feed (no pass runs unless the test runs one), and every message told."""
    load_seed(store, "starter")
    for n, sid in enumerate(others):
        store.put("storyline", sid, {"id": sid, "name": sid.title(), "order": n})
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    told: list[dict] = []
    site = Site(fake_ha, store, Options(dry_run=True, data_dir=tmp_path), told.append)  # type: ignore[arg-type]
    for eng in site.engines.values():
        eng._on_connection(True)
    app = FastAPI()

    @app.websocket("/api/ws")
    async def live(sock: WebSocket) -> None:
        await ws.serve(sock, ws.Broadcaster(), lambda: ws.first_messages(site))

    return site, TestClient(app), told


async def test_a_page_of_one_storyline_is_sent_its_status_as_before(store, fake_ha, tmp_path):
    site, c, _ = _site_page(store, fake_ha, tmp_path)
    with c.websocket_connect("/api/ws") as sock:
        assert _first_messages(sock) == []  # nothing before the first pass
    await site.tick_all()
    with c.websocket_connect("/api/ws") as sock:
        assert _first_messages(sock) == [{"type": "status", "status": site.main.last_status.model_dump()}]


async def test_a_page_is_sent_every_storylines_status_the_firsts_first(store, fake_ha, tmp_path):
    site, c, _ = _site_page(store, fake_ha, tmp_path, "exterior", "chapel")
    await site.tick_all()
    site.engine("chapel").last_status = None  # one that has not looked at the building yet has none to send
    with c.websocket_connect("/api/ws") as sock:
        assert _first_messages(sock) == [
            {"type": "status", "status": site.main.last_status.model_dump()},
            {"type": "status", "status": site.engine("exterior").last_status.model_dump(), "storyline": "exterior"},
        ]
    await site.remove("exterior")
    with c.websocket_connect("/api/ws") as sock:
        assert _first_messages(sock) == [{"type": "status", "status": site.main.last_status.model_dump()}]


async def test_the_first_messages_are_as_the_later_ones(store, fake_ha, tmp_path):
    site, _, told = _site_page(store, fake_ha, tmp_path, "exterior")
    await site.tick_all()
    assert ws.first_messages(site) == [m for m in told if m["type"] == "status"]


async def test_nothing_told_while_a_page_connects_is_missed():
    feed, sent = ws.Broadcaster(), []

    class Page:
        async def accept(self) -> None: ...

        async def send_json(self, message: dict) -> None:
            sent.append(message)

        async def receive_json(self) -> dict:
            return await asyncio.Future()  # it says nothing

    def first() -> list[dict]:
        feed.emit({"type": "storylines"})  # the list changes just as the page is told where things stand
        return [{"type": "status", "status": {}}]

    page = asyncio.create_task(ws.serve(Page(), feed, first))  # type: ignore[arg-type]
    await asyncio.sleep(0.05)
    page.cancel()
    await asyncio.gather(page, return_exceptions=True)
    assert sent == [{"type": "status", "status": {}}, {"type": "storylines"}] and feed.clients == 0


def test_open_pages_hear_a_storyline_come_and_go(server):
    """The whole way through the add-on's server, with its loop running."""
    with TestClient(server.app) as c, c.websocket_connect("/api/ws") as sock:
        added = c.post("/api/storylines", json={"name": "Exterior"})
        assert added.status_code == 200 and added.json()["dry_run"] is True
        assert _heard(sock, lambda m: m["type"] == "storylines") == {"type": "storylines"}
        assert _heard(sock, lambda m: m.get("storyline") == "exterior" and m["type"] == "status")["status"]["dry_run"] is True
        with c.websocket_connect("/api/ws") as another:  # a page opened now is told of both at once
            assert [m.get("storyline") for m in _first_messages(another) if m["type"] == "status"][:2] == [None, "exterior"]
        assert c.delete("/api/storylines/exterior").json() == {"deleted": True}
        assert _heard(sock, lambda m: m["type"] == "storylines") == {"type": "storylines"}
        assert [s["id"] for s in c.get("/api/storylines").json()] == ["main"]
        assert c.get("/api/days", params={"start": "2027-01-04", "end": "2027-01-04", "storyline": "exterior"}).status_code == 404
