from __future__ import annotations

import asyncio
import copy
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from cadence.config import Options
from cadence.engine.by_hand import hands
from cadence.engine.engine import Engine
from cadence.engine.sending import lamp_runner
from cadence.engine.timetable.timetable import Timetable
from cadence.ha.client import HAError
from cadence.seed import load_seed
from cadence.store import Store


def _listen(listeners: list, cb):
    listeners.append(cb)

    def off() -> None:
        if cb in listeners:
            listeners.remove(cb)

    return off


# What a saved document or an answer has gained since the recordings were made, each with its first value: with that value it says
# nothing, and a recording is held without it. Any other value is a difference as ever.
CAME_SINCE = {"music_player": None, "music_fade_seconds": 20, "music_now": False}
POSTED_SINCE = ("sensor.cadence_playlists",)  # entities the recordings know nothing of: what is posted to them is left out


def without_what_came_since(thing):
    if isinstance(thing, dict):
        return {k: without_what_came_since(v) for k, v in thing.items() if not (k in CAME_SINCE and v == CAME_SINCE[k])}
    return [without_what_came_since(v) for v in thing] if isinstance(thing, (list, tuple)) else thing


class FakeHA:
    """Stands in for HAClient: a states dict plus a record of service calls."""

    def __init__(self, states: dict | None = None) -> None:
        self.states = states or {}
        self.config = {"time_zone": "America/Vancouver", "latitude": 49.0, "longitude": -123.5, "elevation": 20}
        self.connected = asyncio.Event()
        self.connected.set()
        self.calls: list[tuple] = []
        self.calendar_events: list[dict] = []  # served by calendar.get_events: {calendar, summary, start, end}
        self.unanswered_calendars: set[str] = set()  # calendars calendar.get_events leaves out of its answer
        # Lutron Scene Fade stand-in: keypad scene -> the lights it programs. Empty = integration not installed.
        self.lutron_scenes: dict[str, list[str]] = {}
        self.lutron_at_level: set[str] = set()  # scenes whose lights are already there: nothing to fade
        self.queries: list[tuple] = []  # read-only response calls, kept apart from `calls`
        # (domain, service) -> the error Home Assistant answers with, or a function of (target, data) giving
        # the error or None (it may be async, to answer late)
        self.failing: dict[tuple[str, str], object] = {}
        # Lamps added with lamp() obey light.turn_on / light.turn_off; any other light only records the call.
        self.lamps: dict[str, dict] = {}  # lamp -> what it can do (supported_color_modes, kelvin range)
        self.switches: set[str] = set()  # switches added with switch() obey switch.turn_on / switch.turn_off
        self.deaf: set[str] = set()  # lamps that ignore commands (the call still succeeds)
        self.hang: dict[str, float] = {}  # lamp -> seconds before it changes; a call returns after its slowest lamp
        self.rest_calls: list[tuple] = []  # REST calls: (method, path, json)
        self.rest_refused: int | None = None  # the HTTP status every REST call is refused with; None = answered
        self.scene_configs: dict[str, dict] = {}  # REST path -> the scene configuration posted there
        self.made: dict[str, tuple[str, dict]] = {}  # the entities `set_state` made, as last posted: (state, attributes)
        self._job_ids = 0
        # Every call gets a context of its own, as in Home Assistant: its id is in the answer, and on the states of the
        # lamps that obey it. call_contexts: (the call as in `calls`, or in `queries`, its context id), in order.
        self.call_contexts: list[tuple[tuple, str]] = []
        self._context_ids = 0
        # Home Assistant's entity and device registries, as `command` answers them (empty: nothing registered).
        self.registry_entities: list[dict] = []  # {entity_id, platform, area_id, device_id, labels}
        self.registry_devices: list[dict] = []  # {id, area_id}
        self.commands: list[str] = []  # the WebSocket commands sent with `command`
        self._listeners = []
        self._conn = []

    # As the client: each returns the function that takes the listener off again, and they are called over a copy.
    def on_state(self, cb):
        return _listen(self._listeners, cb)

    def on_connection(self, cb):
        return _listen(self._conn, cb)

    def on_event(self, event_type, cb):
        self._events = getattr(self, "_events", {})
        return _listen(self._events.setdefault(event_type, []), cb)

    async def set_state(self, entity_id, state, attributes=None):
        self.posted = getattr(self, "posted", [])
        self.posted.append((entity_id, state, attributes or {}))
        self.made[entity_id] = (state, attributes or {})

    async def rest(self, method, path, json=None):
        """Home Assistant's REST API, as far as its scene configuration: a configuration posted is kept, and a GET
        answers it (404 for one it was never given); a DELETE of one it was never given is answered as Home Assistant
        does, 400 "Resource not found". And the DELETE of a state (`/states/<entity>`): an entity posted with `set_state`
        goes from `made`; one it does not have is a 404."""
        self.rest_calls.append((method, path, json))
        if self.rest_refused is not None:
            raise HAError(f"{method} {path}: HTTP {self.rest_refused}", status=self.rest_refused)
        if method == "DELETE" and path.startswith("/states/"):
            if self.made.pop(path.removeprefix("/states/"), None) is None:
                raise HAError(f"{method} {path}: HTTP 404 Entity not found.", status=404)
            return {"message": "Entity removed."}
        if method == "GET":
            if path not in self.scene_configs:
                raise HAError(f"{method} {path}: HTTP 404 Resource not found", status=404)
            return copy.deepcopy(self.scene_configs[path])
        if method == "POST":
            self.scene_configs[path] = json
        elif method == "DELETE" and self.scene_configs.pop(path, None) is None:
            raise HAError(f"{method} {path}: HTTP 400 Resource not found", status=400)
        return {"result": "ok"}

    def context(self, user_id=None, parent_id=None) -> dict:
        """A new context, as Home Assistant gives each call and each change no call made."""
        self._context_ids += 1
        return {"id": f"ctx{self._context_ids}", "parent_id": parent_id, "user_id": user_id}

    async def command(self, msg_type, **kwargs):
        """A one-shot WebSocket command: the entity and device registries."""
        self.commands.append(msg_type)
        if msg_type == "config/entity_registry/list":
            return copy.deepcopy(self.registry_entities)
        if msg_type == "config/device_registry/list":
            return copy.deepcopy(self.registry_devices)
        raise HAError(f"unknown_command: {msg_type}")

    async def call_service(self, domain, service, *, target=None, data=None, return_response=False):
        """Answers as Home Assistant does, with the call's own context (`{"context": {"id": ...}}`), and keeps the id. Calls
        made together (a lamp burst's) each answer their own."""
        given: dict = {}
        res = await self._call_service(domain, service, target, data, return_response, given)
        return {**res, "context": {"id": given["id"], "parent_id": None, "user_id": None}}

    async def _call_service(self, domain, service, target, data, return_response, given):
        refusal = self.failing.get((domain, service))
        if callable(refusal):
            refusal = refusal(target, data)
            if asyncio.iscoroutine(refusal):
                refusal = await refusal
        if refusal:
            raise RuntimeError(refusal)
        ctx = self.context()
        given["id"] = ctx["id"]
        self.call_contexts.append(((domain, service, target, data), ctx["id"]))
        if domain == "lutron_scene_fade":
            scene = (data or {}).get("scene")
            if service in ("get_scene", "fade_to_scene") and scene not in self.lutron_scenes:
                raise RuntimeError(f"service_validation_error: {scene} is not a Lutron keypad scene")
            if service == "get_scene":
                self.queries.append((domain, service, target, data))
                loads = [{"entity_id": e, "level": 50.0, "kind": "GOTO_LEVEL", "used": True} for e in self.lutron_scenes[scene]]
                return {"response": {"label": scene, "loads": loads}}
            self.calls.append((domain, service, target, data))
            if service == "fade_to_scene":
                if scene in self.lutron_at_level:
                    return {"response": {"scene": scene, "commands": 0, "outputs": [], "job_id": None}}
                self._job_ids += 1
                outputs = [{"entity_id": e, "steps": 10} for e in self.lutron_scenes[scene]]
                return {"response": {"scene": scene, "commands": 10 * len(outputs), "outputs": outputs, "job_id": self._job_ids}}
            return {"response": {}} if return_response else {}
        self.calls.append((domain, service, target, data))
        if domain in ("light", "switch") and service in ("turn_on", "turn_off"):
            await self._obey(domain, service, target, data, ctx)
        if return_response:
            if domain == "calendar" and service == "get_events":
                # As Home Assistant answers: every calendar asked for, with its events (none: an empty list), except one
                # that is unavailable or in `unanswered_calendars`, which is left out; with none left, the call fails.
                asked = (target or {}).get("entity_id") or []
                asked = [asked] if isinstance(asked, str) else list(asked)
                # Unlike Home Assistant, a calendar the fake has no state for is answered (with its events, or none): tests
                # set up calendars without giving them a state. Home Assistant leaves out a calendar it does not know.
                silent = {c for c in asked if c in self.unanswered_calendars or self.state(c) == "unavailable"}
                if asked and silent == set(asked):
                    raise RuntimeError("Service call requested response data but did not match any entities")
                lo, hi = data["start_date_time"][:10], data["end_date_time"][:10]
                resp: dict = {}
                for ev in self.calendar_events:
                    if ev["calendar"] in asked and ev["calendar"] not in silent and ev["start"][:10] < hi and ev["end"][:10] >= lo:
                        resp.setdefault(ev["calendar"], {"events": []})["events"].append(ev)
                for c in asked:
                    if c not in silent:
                        resp.setdefault(c, {"events": []})
                return {"response": resp}
            return {"response": {}}
        return {}

    def lamp(self, eid, state="off", modes=("color_temp",), **attrs):
        """A lamp that obeys light commands: tunable white from 2700 to 5000 K unless told otherwise."""
        self.lamps[eid] = {"supported_color_modes": list(modes), "min_color_temp_kelvin": 2700, "max_color_temp_kelvin": 5000}
        return self.set(eid, state, **{**self.lamps[eid], **attrs})

    def switch(self, eid, state="off"):
        """A switch that obeys switch commands: on or off, with nothing else to report."""
        self.switches.add(eid)
        return self.set(eid, state, friendly_name=eid)

    async def _obey(self, domain, service, target, data, context=None):
        """Each targeted lamp of that domain takes the command after its own `hang` delay; returns once the slowest has."""
        ids = (target or {}).get("entity_id") or []
        ids = [ids] if isinstance(ids, str) else ids

        async def one(eid):
            delay = self.hang.get(eid, 0.0)
            if delay:
                await asyncio.sleep(delay)
            if eid in self.deaf or self.state(eid) in (None, "unavailable", "unknown"):
                return
            if eid in self.switches:
                await self.fire(eid, "on" if service == "turn_on" else "off", context=context, friendly_name=eid)
                return
            state, attrs = self._lamp_after(eid, service, data or {})
            await self.fire(eid, state, context=context, **attrs)

        own = self.switches if domain == "switch" else self.lamps.keys()
        await asyncio.gather(*(one(e) for e in ids if e in own))

    def _lamp_after(self, eid, service, data):
        """A lamp's state and attributes once it has obeyed `light.<service>` with `data`."""
        caps = self.lamps[eid]
        if service == "turn_off":
            return "off", {**caps, "brightness": None, "color_mode": None}
        attrs = {**caps, **(self.states[eid].get("attributes") or {})} if self.state(eid) == "on" else dict(caps)
        if "brightness_pct" in data:
            attrs["brightness"] = round(data["brightness_pct"] * 255 / 100)
        elif attrs.get("brightness") is None:
            attrs["brightness"] = 255
        if "color_temp_kelvin" in data and "color_temp" not in caps["supported_color_modes"]:
            # A colour lamp without the color_temp mode: Home Assistant sends it the kelvin as a colour, and it reports
            # that colour (worked out from the kelvin; the numbers do not matter here).
            attrs.update(color_mode="hs", hs_color=[30.0, 60.0], color_temp_kelvin=None)
        elif "color_temp_kelvin" in data:
            attrs.update(color_mode="color_temp", color_temp_kelvin=data["color_temp_kelvin"], hs_color=None)
        elif "hs_color" in data:
            attrs.update(color_mode="hs", hs_color=list(data["hs_color"]), color_temp_kelvin=None)
        return "on", attrs

    async def emit_event(self, event_type: str, data: dict) -> None:
        """Deliver a Home Assistant bus event to whoever subscribed with on_event."""
        for cb in list(getattr(self, "_events", {}).get(event_type, [])):
            res = cb({"event_type": event_type, "data": data})
            if asyncio.iscoroutine(res):
                await res

    def add_event(self, calendar: str, day: str, summary: str, **extra) -> None:
        """An all-day event on one day (end is exclusive, as Home Assistant returns it)."""
        from datetime import date, timedelta

        end = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
        self.calendar_events.append({"calendar": calendar, "summary": summary, "start": day, "end": end, **extra})

    # mirror HAClient helpers
    def state(self, eid):
        s = self.states.get(eid)
        return s.get("state") if s else None

    def attr(self, eid, name, default=None):
        s = self.states.get(eid)
        return (s.get("attributes") or {}).get(name, default) if s else default

    def is_on(self, eid):
        st = self.state(eid)
        if st is None or st in ("unknown", "unavailable"):
            return None
        return st == "on"

    def numeric(self, eid):
        try:
            return float(self.state(eid))
        except (TypeError, ValueError):
            return None

    def entities(self, domain=None):
        return [
            {"entity_id": k, "state": v.get("state"), "name": k, "attributes": v.get("attributes") or {}}
            for k, v in self.states.items()
            if not domain or k.startswith(domain + ".")
        ]

    def set(self, eid, state, _age_s: float = 0, **attrs):
        old = self.states.get(eid)
        ts = (datetime.now(UTC) - timedelta(seconds=_age_s)).isoformat()
        new = {"entity_id": eid, "state": state, "attributes": attrs, "last_changed": ts, "last_updated": ts}
        self.states[eid] = new
        return old, new

    async def fade_step(self, job_id: int, eid: str, state: str = "on", **attrs) -> None:
        """One step of a Lutron Scene Fade job, as the integration sends it: `light.turn_on` (or `turn_off`) on one
        light, in the job's own context (one for the whole job, with no user and no parent), heard on the bus as a
        `call_service` event; then the light's change, carrying that context."""
        context = {"id": f"fadejob{job_id}", "user_id": None, "parent_id": None}
        service = "turn_off" if state == "off" else "turn_on"
        data = {"domain": "light", "service": service, "service_data": {"entity_id": eid}}
        event = {"event_type": "call_service", "data": data, "context": context}
        for cb in list(getattr(self, "_events", {}).get("call_service", [])):
            res = cb(event)
            if asyncio.iscoroutine(res):
                await res
        await self.fire(eid, state, context=dict(context), **attrs)

    async def fire(self, eid, state, context=None, **attrs):
        """A change Home Assistant reports, carrying `context` ({id, user_id, parent_id}): a call's, or with none given
        a fresh one, as for a change no call made (a wall control)."""
        old, new = self.set(eid, state, **attrs)
        new["context"] = context or self.context()
        for cb in list(self._listeners):
            res = cb(eid, old, new)
            if asyncio.iscoroutine(res):
                await res


@pytest.fixture(autouse=True)
def _cadence_calls_forgotten():
    """The calls noted as Cadence's own are shared by every engine in the process: each test starts with none."""
    hands.forget_own()
    yield
    hands.forget_own()


def _holds_a_mark(store) -> bool:
    """Whether a stored template or day plan of any storyline holds a start marked "after midnight"."""
    base = getattr(store, "base", store)
    row = base._conn.execute(
        "SELECT 1 FROM docs WHERE (kind IN ('template', 'plan') OR kind LIKE 'template:%' OR kind LIKE 'plan:%')"
        " AND body LIKE '%\"after_midnight\": true%' LIMIT 1"
    ).fetchone()
    return row is not None


@pytest.fixture(autouse=True)
def _the_night_only_with_a_mark(monkeypatch):
    """The tick's step for the night (`Timetable._the_night`) is entered only when a stored template or day plan marks a start
    "after midnight": the promise that a template with no mark runs as 0.23.0 did, checked on every test. Entering it
    otherwise fails the test (at its teardown). It reads the store only when the step is entered, and changes nothing."""
    unmarked: list = []
    step = Timetable._the_night

    def guarded(self, *args, **kwargs):
        if not _holds_a_mark(self.defaults.store):
            unmarked.append(args[0].day)
        return step(self, *args, **kwargs)

    monkeypatch.setattr(Timetable, "_the_night", guarded)
    yield
    if unmarked:
        pytest.fail(f"the night's step was entered with no start marked after midnight in the store (days {unmarked})")


class _LetsTheLoopCatchUp:
    """`asyncio` as the lamp runner has it in `quick_lamp_checks`: after a wait everything that is ready to run gets its turns."""

    TURNS = 50  # more than a call to the fake, its lamps' changes and what hears of them take

    def __getattr__(self, name: str):
        return getattr(asyncio, name)

    async def sleep(self, delay: float) -> None:
        await asyncio.sleep(delay)
        for _ in range(self.TURNS):
            await asyncio.sleep(0)


def quick_lamp_checks(monkeypatch, at: tuple[float, ...] = (0.05, 0.10, 0.15), final: float = 0.05) -> None:
    """The check that follows a lamp burst looks after hundredths of a second, not after seconds; and, whatever the machine's
    speed, only once what was sent before has been answered. The times alone are not enough: every write to the store is done
    in the loop, so on a slow disk two or three looks were due together, and a lamp was sent to again before it had been
    asked the first time. (In the add-on the looks are seconds apart.)"""
    monkeypatch.setattr(lamp_runner, "CHECK_AT", at)
    monkeypatch.setattr(lamp_runner, "FINAL_LOOK_S", final)
    monkeypatch.setattr(lamp_runner, "asyncio", _LetsTheLoopCatchUp())


@pytest.fixture
def slow_checks(monkeypatch):
    """Wider gaps, for a test that must act between two moments of a check whatever the machine's speed."""
    quick_lamp_checks(monkeypatch, (0.2, 0.4, 0.6), 0.2)


@pytest.fixture
def store(tmp_path: Path) -> Store:
    s = Store(tmp_path / "t.db")
    yield s
    s.close()


@pytest.fixture
def fake_ha() -> FakeHA:
    ha = FakeHA()
    ha.set("sun.sun", "above_horizon", elevation=30.0)
    ha.set("sensor.lux", "500", device_class="illuminance")
    ha.set("binary_sensor.motion", "off", _age_s=3600)
    ha.set("switch.led_day_sunny", "off")
    ha.set("switch.led_day_cloudy", "off")
    ha.set("switch.led_evening", "off")
    return ha


def make_engine(store: Store, fake_ha: FakeHA, tmp_path: Path, *, connect: bool = True) -> Engine:
    """An engine on `store`, connected: what the `engine` fixture gives, and a restart when called again.
    With `connect=False` Home Assistant has not answered yet, as at a real start-up."""
    opts = Options(dry_run=False, data_dir=tmp_path)
    events: list[dict] = []
    eng = Engine(fake_ha, store, opts, events.append)  # type: ignore[arg-type]
    eng.events = events  # type: ignore[attr-defined]
    if connect:
        eng.on_connection(True)
    return eng


@pytest.fixture
def engine(store: Store, fake_ha: FakeHA, tmp_path: Path) -> Engine:
    load_seed(store, "starter")
    return make_engine(store, fake_ha, tmp_path)


async def press(engine: Engine, chapter_id: str | None, variant_key: str | None) -> bool:
    """A look applied by hand, as the app's button does it: whether it was."""
    return (await engine.by_request.look(chapter_id, variant_key))[0]
