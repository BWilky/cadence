"""Exercise HAClient against a tiny fake Home Assistant WebSocket server."""

from __future__ import annotations

import asyncio
import json

import pytest
from aiohttp import web

from cadence.ha.client import HAClient, HAError, context_id

SOCKETS = web.AppKey("sockets", list)
SUBS = web.AppKey("subs", list)
POSTED = web.AppKey("posted", list)


async def _fake_ha(app_calls: list) -> web.Application:
    async def ws_handler(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({"type": "auth_required", "ha_version": "2026.8.2"})
        msg = await ws.receive_json()
        if msg.get("access_token") != "secret":
            await ws.send_json({"type": "auth_invalid", "message": "bad token"})
            await ws.close()
            return ws
        await ws.send_json({"type": "auth_ok", "ha_version": "2026.8.2"})
        request.app[SOCKETS].append(ws)
        async for m in ws:
            if m.type != web.WSMsgType.TEXT:
                break
            data = json.loads(m.data)
            mid, mtype = data["id"], data["type"]
            if mtype == "get_config":
                await ws.send_json(
                    {
                        "id": mid,
                        "type": "result",
                        "success": True,
                        "result": {"time_zone": "America/Vancouver", "latitude": 49.0, "longitude": -123.5},
                    }
                )
            elif mtype == "get_states":
                await ws.send_json(
                    {
                        "id": mid,
                        "type": "result",
                        "success": True,
                        "result": [{"entity_id": "switch.led", "state": "off", "attributes": {"friendly_name": "LED"}}],
                    }
                )
            elif mtype == "subscribe_events":
                request.app[SUBS].append(data["event_type"])
                await ws.send_json({"id": mid, "type": "result", "success": True, "result": None})
            elif mtype == "call_service":
                app_calls.append(data)
                res = {"context": {"id": "ctx"}}
                if data.get("return_response"):
                    res["response"] = {"calendar.x": {"events": []}}
                await ws.send_json({"id": mid, "type": "result", "success": True, "result": res})
            else:
                await ws.send_json({"id": mid, "type": "result", "success": False, "error": {"code": "unknown_command", "message": mtype}})
        return ws

    async def set_state(request: web.Request) -> web.Response:
        if request.headers.get("Authorization") != "Bearer secret":
            return web.json_response({"message": "unauthorized"}, status=401)
        request.app[POSTED].append((request.match_info["entity_id"], await request.json()))
        return web.json_response({}, status=201)

    app = web.Application()
    app[SOCKETS] = []
    app[SUBS] = []
    app[POSTED] = []
    app.router.add_get("/api/websocket", ws_handler)
    app.router.add_post("/api/states/{entity_id}", set_state)
    return app


SCENE_CALLS = web.AppKey("scene_calls", list)


@pytest.fixture
async def rest_server(aiohttp_unused_port):
    """Home Assistant's scene configuration API, recording each call as (method, config id, body)."""

    async def scene_config(request: web.Request) -> web.Response:
        if request.headers.get("Authorization") != "Bearer secret":
            return web.json_response({"message": "unauthorized"}, status=401)
        body = await request.json() if request.can_read_body else None
        request.app[SCENE_CALLS].append((request.method, request.match_info["config_id"], body))
        return web.json_response({"result": "ok"})

    app = web.Application()
    app[SCENE_CALLS] = []
    app.router.add_post("/api/config/scene/config/{config_id}", scene_config)
    app.router.add_delete("/api/config/scene/config/{config_id}", scene_config)
    port = aiohttp_unused_port()
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    yield app, port
    await runner.cleanup()


@pytest.fixture
async def fake_server(aiohttp_unused_port):
    calls: list = []
    app = await _fake_ha(calls)
    port = aiohttp_unused_port()
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", port)
    await site.start()
    yield app, port, calls
    await runner.cleanup()


@pytest.fixture
def aiohttp_unused_port():
    import socket

    def _get() -> int:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    return _get


async def test_client_bootstraps_and_tracks_state(fake_server):
    app, port, calls = fake_server
    client = HAClient(f"ws://127.0.0.1:{port}/api/websocket", "secret")
    seen: list[tuple] = []
    client.on_state(lambda eid, old, new: seen.append((eid, old and old["state"], new and new["state"])))
    conns: list[bool] = []
    client.on_connection(conns.append)
    client.start()
    try:
        await asyncio.wait_for(client.connected.wait(), 5)
        assert client.config["time_zone"] == "America/Vancouver"
        assert client.state("switch.led") == "off"
        assert conns == [True]

        # A state_changed event pushed by "HA" updates the cache and notifies listeners.
        ws = app[SOCKETS][0]
        await ws.send_json(
            {
                "type": "event",
                "event": {
                    "event_type": "state_changed",
                    "data": {
                        "entity_id": "switch.led",
                        "old_state": {"entity_id": "switch.led", "state": "off", "attributes": {}},
                        "new_state": {"entity_id": "switch.led", "state": "on", "attributes": {}},
                    },
                },
            }
        )
        for _ in range(50):
            if seen:
                break
            await asyncio.sleep(0.02)
        assert seen == [("switch.led", "off", "on")]
        assert client.is_on("switch.led") is True

        # Service calls round-trip, including return_response.
        await client.call_service("scene", "turn_on", target={"entity_id": "scene.x"})
        res = await client.call_service(
            "calendar", "get_events", target={"entity_id": ["calendar.x"]}, data={"start_date_time": "a"}, return_response=True
        )
        assert res["response"]["calendar.x"] == {"events": []}
        assert calls[0]["domain"] == "scene" and calls[0]["target"] == {"entity_id": "scene.x"}
        assert calls[1]["return_response"] is True and calls[1]["service_data"] == {"start_date_time": "a"}
    finally:
        await client.stop()


async def test_client_rejects_bad_token(fake_server):
    _, port, _ = fake_server
    client = HAClient(f"ws://127.0.0.1:{port}/api/websocket", "wrong")
    client.start()
    try:
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(client.connected.wait(), 0.8)
    finally:
        await client.stop()


async def test_client_custom_events_and_set_state(fake_server):
    app, port, _ = fake_server
    client = HAClient(f"ws://127.0.0.1:{port}/api/websocket", "secret", f"http://127.0.0.1:{port}/api")
    got: list[dict] = []
    client.on_event("cadence_command", got.append)
    client.start()
    try:
        await asyncio.wait_for(client.connected.wait(), 5)
        assert app[SUBS] == ["state_changed", "cadence_command"]
        ws = app[SOCKETS][0]
        await ws.send_json({"type": "event", "event": {"event_type": "cadence_command", "data": {"command": "resume"}}})
        await ws.send_json({"type": "event", "event": {"event_type": "other_event", "data": {}}})
        for _ in range(50):
            if got:
                break
            await asyncio.sleep(0.02)
        assert [e["data"] for e in got] == [{"command": "resume"}]

        await client.set_state("sensor.cadence_status", "running", {"chapter": {"name": "Daytime"}})
        assert app[POSTED] == [("sensor.cadence_status", {"state": "running", "attributes": {"chapter": {"name": "Daytime"}}})]
        bad = HAClient("ws://unused", "wrong", f"http://127.0.0.1:{port}/api")
        with pytest.raises(Exception, match="401"):
            await bad.set_state("sensor.x", "1")
        await bad.stop()
    finally:
        await client.stop()


async def test_rest_calls_and_their_refusals(rest_server):
    app, port = rest_server
    client = HAClient("ws://unused", "secret", f"http://127.0.0.1:{port}/api")
    bad = HAClient("ws://unused", "wrong", f"http://127.0.0.1:{port}/api")
    try:
        cfg = {"id": "cadence_lamps_x", "name": "Lamps: X", "entities": {}}
        assert await client.rest("POST", "/config/scene/config/cadence_lamps_x", cfg) == {"result": "ok"}
        await client.rest("DELETE", "/config/scene/config/cadence_lamps_x")
        assert app[SCENE_CALLS] == [("POST", "cadence_lamps_x", cfg), ("DELETE", "cadence_lamps_x", None)]
        with pytest.raises(HAError, match="401") as refused:
            await bad.rest("POST", "/config/scene/config/cadence_lamps_x", cfg)
        assert refused.value.status == 401
        with pytest.raises(HAError) as missing:
            await client.rest("GET", "/nothing/here")
        assert missing.value.status == 404
        with pytest.raises(HAError, match="no REST URL"):
            await HAClient("ws://unused", "secret").rest("GET", "/config")
    finally:
        await client.stop()
        await bad.stop()


async def test_a_call_answers_its_context_and_a_command_is_sent_once(fake_server):
    """A service call's answer carries the id of the context Home Assistant gave it (how Cadence knows its own calls
    when it hears them on the bus); `command` sends any other WebSocket command and gives its result."""
    app, port, _ = fake_server
    client = HAClient(f"ws://127.0.0.1:{port}/api/websocket", "secret")
    client.start()
    try:
        await asyncio.wait_for(client.connected.wait(), 5)
        res = await client.call_service("scene", "turn_on", target={"entity_id": "scene.x"})
        assert context_id(res) == "ctx"
        assert context_id(None) is None and context_id({}) is None and context_id({"context": "odd"}) is None
        assert await client.command("get_config") == {"time_zone": "America/Vancouver", "latitude": 49.0, "longitude": -123.5}
        with pytest.raises(HAError, match="unknown_command"):
            await client.command("config/entity_registry/list")
    finally:
        await client.stop()


async def test_a_listener_can_be_taken_off_again_even_while_it_is_being_called():
    """Each registration gives back a function that takes that listener off, and only it. One may go, its own doing or
    another's, in the middle of a round of calls: none of the others is passed over for it."""
    client = HAClient("ws://nowhere", "secret")
    heard: list[str] = []
    offs: dict = {}

    def listener(name: str, *, goes: bool = False):
        def hear(*_args) -> None:
            heard.append(name)
            if goes:
                offs[name]()

        return hear

    async def change() -> None:
        await client._handle_event({"event_type": "state_changed", "data": {"entity_id": "light.a", "new_state": {"state": "on"}}})

    async def event() -> None:
        await client._handle_event({"event_type": "cadence_command", "data": {}})

    for on, fires in ((client.on_state, change), (lambda cb: client.on_event("cadence_command", cb), event)):
        heard.clear()
        for name, goes in (("a", False), ("b", True), ("c", False), ("d", False)):
            offs[name] = on(listener(name, goes=goes))
        await fires()
        await fires()
        assert heard == ["a", "b", "c", "d", "a", "c", "d"]
        offs["b"]()  # off already: nothing
        offs["c"]()
        heard.clear()
        await fires()
        assert heard == ["a", "d"]


async def test_a_connection_listener_can_go_while_the_loss_is_told(fake_server):
    app, port, _ = fake_server
    client = HAClient(f"ws://127.0.0.1:{port}/api/websocket", "secret")
    heard: list[tuple[str, bool]] = []
    offs: dict = {}

    def goes(up: bool) -> None:
        heard.append(("goes", up))
        if not up:
            offs["goes"]()

    offs["goes"] = client.on_connection(goes)
    client.on_connection(lambda up: heard.append(("stays", up)))
    once = client.on_connection(lambda up: heard.append(("never", up)))
    once()
    client.start()
    try:
        await asyncio.wait_for(client.connected.wait(), 5)
        await app[SOCKETS][0].close()
        for _ in range(100):
            if ("stays", False) in heard:
                break
            await asyncio.sleep(0.02)
        assert heard == [("goes", True), ("stays", True), ("goes", False), ("stays", False)]
        assert len(client._conn_listeners) == 1
    finally:
        await client.stop()
