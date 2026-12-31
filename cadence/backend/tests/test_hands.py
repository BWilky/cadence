"""Where a change to the lights came from: `HandWatch` alone on a fake clock, then fed by the engine."""

from __future__ import annotations

import asyncio
from datetime import datetime
from itertools import count
from zoneinfo import ZoneInfo

from cadence.engine.by_hand import hands
from cadence.engine.by_hand.hands import AROUND_S, BEFORE_S, BLIND_S, FADE_AFTER_S, KEEP_S, HandChange, HandWatch
from cadence.engine.engine import KIND_SCENE
from cadence.models import CadenceScene, SceneLink

TZ = ZoneInfo("America/Vancouver")

HALL, PORCH, DESK = "light.hall_pots", "light.porch_pendant", "light.desk_lamp"
ALL_OFF = "scene.all_off"  # a Lutron keypad scene
NAMES = {HALL: "Hall Pots", PORCH: "Porch Pendant", DESK: "Desk Lamp", ALL_OFF: "All Off"}
LUTRON = {HALL, PORCH, ALL_OFF}
AREAS = {"hall": {HALL, PORCH}}
USERS = {"u-sam": "Sam"}
_ids = count(1)


class Clock:
    def __init__(self, t: float = 1000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def ctx(cid: str | None = None, *, user: str | None = None, parent: str | None = None) -> dict:
    return {"id": cid or f"fresh{next(_ids)}", "user_id": user, "parent_id": parent}


def call(domain: str, service: str, cid: str, *, user: str | None = None, parent: str | None = None, **service_data) -> dict:
    """A `call_service` event as Home Assistant fires it: the call's target merged into its data."""
    return {
        "event_type": "call_service",
        "data": {"domain": domain, "service": service, "service_data": service_data},
        "context": ctx(cid, user=user, parent=parent),
    }


def started(kind: str, name: str, cid: str, *, parent: str | None = None) -> dict:
    etype = "automation_triggered" if kind == "automation" else "script_started"
    return {"event_type": etype, "data": {"name": name, "entity_id": f"{kind}.{name.lower().replace(' ', '_')}"}, "context": ctx(cid, parent=parent)}


def st(state: str, cid: str | None = None, brightness: int | None = None) -> dict:
    attrs = {"brightness": brightness} if brightness is not None else {}
    return {"state": state, "attributes": attrs, "context": ctx(cid)}


def expand(target: dict) -> set[str]:
    out: set[str] = set()
    for key, found in (("entity_id", lambda v: {v}), ("area_id", lambda v: AREAS.get(v, set()))):
        val = target.get(key) or []
        for v in [val] if isinstance(val, str) else val:
            out |= found(v)
    return out


def watch() -> tuple[HandWatch, Clock]:
    clock = Clock(1000.0)
    w = HandWatch(clock)
    w.connected()
    clock.t = 1100.0  # long past the blind time
    return w, clock


def judge(w: HandWatch, lights, at: float, *, pressed: str | None = None, lutron=LUTRON) -> HandChange:
    return w.judge(lights, at, pressed=pressed, lutron=lambda e: e in lutron, expand=expand, user_name=USERS.get)


def change(w: HandWatch, clock: Clock, at: float, eid: str, old: str, new: str, cid: str | None = None, **kw) -> None:
    clock.t = at
    w.note_state(eid, st(old), st(new, cid, **kw))


# ---------------------------------------------------------------------------------------------- the watch alone
def test_a_wall_control():
    w, clock = watch()
    change(w, clock, 1100.0, HALL, "on", "off")
    change(w, clock, 1100.4, PORCH, "on", "off")
    got = judge(w, [HALL, PORCH, DESK], 1101.0)
    assert got.source == "wall" and got.known and got.by is None and not got.through_ha
    assert got.lights == [(HALL, "off"), (PORCH, "off")]
    assert got.scene is None


def test_a_light_switched_from_a_dashboard():
    w, clock = watch()
    clock.t = 1100.0
    w.note_call(call("light", "turn_off", "c1", user="u-sam", entity_id=DESK))  # names another light: the context tells
    change(w, clock, 1100.2, HALL, "on", "off", "c1")
    got = judge(w, [HALL, PORCH], 1100.5)
    assert (got.source, got.by, got.known) == ("user", "Sam", True)
    assert got.lights == [(HALL, "off")]
    assert got.through_ha
    # A user Home Assistant does not name: through Home Assistant all the same.
    w, clock = watch()
    w.note_call(call("light", "turn_on", "c2", user="u-unknown", entity_id=HALL))
    change(w, clock, 1100.3, HALL, "on", "on", "c2", brightness=40)
    got = judge(w, [HALL], 1100.5)
    assert (got.source, got.by, got.known) == ("home_assistant", None, True)
    assert got.lights == [(HALL, "changed")]


def test_a_scene_pressed_through_home_assistant():
    w, clock = watch()
    w.note_call(call("scene", "turn_on", "c3", user="u-sam", entity_id=ALL_OFF))
    change(w, clock, 1100.8, HALL, "on", "off")  # changed on the Lutron side: no call's context on the lights
    change(w, clock, 1100.9, PORCH, "on", "off")
    got = judge(w, [HALL, PORCH], 1101.0)
    assert (got.source, got.by) == ("user", "Sam")
    assert got.lights == [(HALL, "off"), (PORCH, "off")]
    # The same press of a scene that is not the Lutron system's does not reach these lights: a wall control.
    w, clock = watch()
    w.note_call(call("scene", "turn_on", "c4", user="u-sam", entity_id=ALL_OFF))
    change(w, clock, 1100.8, HALL, "on", "off")
    assert judge(w, [HALL], 1101.0, lutron=set()).source == "wall"
    # A call in a domain that does not reach lights (a notification naming a Lutron light) is not a cause.
    w, clock = watch()
    w.note_call(call("notify", "send", "c5", user="u-sam", entity_id=HALL))
    change(w, clock, 1100.8, HALL, "on", "off")
    assert judge(w, [HALL], 1101.0).source == "wall"
    # A call with no target at all reaches nothing.
    w, clock = watch()
    w.note_call(call("scene", "turn_on", "c6", user="u-sam"))
    change(w, clock, 1100.8, HALL, "on", "off")
    assert judge(w, [HALL], 1101.0).source == "wall"


def test_a_light_call_reaches_only_the_lights_it_names():
    kitchen = "light.kitchen"  # another room's Lutron light, not of the look
    lutron = LUTRON | {kitchen}

    def judged(w: HandWatch) -> HandChange:
        return w.judge([HALL, PORCH], 1101.0, pressed=None, lutron=lambda e: e in lutron, expand=expand, user_name=USERS.get)

    def since_(w: HandWatch) -> HandChange | None:
        return w.through_ha_since([HALL, PORCH], 1098.0, lutron=lambda e: e in lutron, expand=expand, user_name=USERS.get)

    # Sam turns on another room's Lutron light; two seconds later Hall Pots is switched off at a wall control.
    w, clock = watch()
    clock.t = 1099.0
    w.note_call(call("light", "turn_on", "k1", user="u-sam", entity_id=kitchen))
    change(w, clock, 1101.0, HALL, "on", "off")
    assert judged(w).source == "wall" and since_(w) is None
    # The same, but Sam presses a Lutron keypad scene: it changes lights with no context on them, so it may be the cause.
    w, clock = watch()
    clock.t = 1099.0
    w.note_call(call("scene", "turn_on", "k2", user="u-sam", entity_id=ALL_OFF))
    change(w, clock, 1101.0, HALL, "on", "off")
    assert (judged(w).source, judged(w).by) == ("user", "Sam")
    got = since_(w)
    assert got is not None and got.by == "Sam"
    # A light call that names a changed light (its context not on the change, as a Lutron light may report it).
    w, clock = watch()
    clock.t = 1099.0
    w.note_call(call("light", "turn_off", "k3", user="u-sam", entity_id=[kitchen, HALL]))
    change(w, clock, 1101.0, HALL, "on", "off")
    assert (judged(w).source, judged(w).by) == ("user", "Sam")
    got = since_(w)
    assert got is not None and got.by == "Sam"


def test_a_call_to_every_light():
    # The literal "all" reaches every light, whatever the domain that can change one.
    for domain in ("light", "homeassistant", "switch"):
        w, clock = watch()
        w.note_call(call(domain, "turn_off", f"all-{domain}", entity_id="all"))
        change(w, clock, 1100.5, DESK, "on", "off")
        got = judge(w, [DESK], 1101.0, lutron=set())
        assert (got.source, got.known, got.lights) == ("home_assistant", True, [(DESK, "off")]), domain
    # A light or homeassistant call with no target at all reaches every light too.
    for domain in ("light", "homeassistant"):
        w, clock = watch()
        w.note_call(call(domain, "turn_off", f"none-{domain}", user="u-sam"))
        change(w, clock, 1100.5, DESK, "on", "off")
        assert (judge(w, [DESK], 1101.0, lutron=set()).source, judge(w, [DESK], 1101.0, lutron=set()).by) == ("user", "Sam")
    # Only homeassistant's turn_on, turn_off and toggle: not a reload or a check of the configuration.
    for service, source in (("toggle", "home_assistant"), ("turn_on", "home_assistant"), ("reload_all", "wall"), ("check_config", "wall")):
        w, clock = watch()
        w.note_call(call("homeassistant", service, f"ha-{service}"))
        change(w, clock, 1100.5, DESK, "on", "off")
        assert judge(w, [DESK], 1101.0, lutron=set()).source == source, service
    # (A scene call with no target still reaches nothing: test_a_scene_pressed_through_home_assistant.)


def test_a_lutron_scene_fade_call_reaches_the_change():
    # Someone's fade through the integration names its scene in its data, not as a target.
    w, clock = watch()
    w.note_call(call("lutron_scene_fade", "fade_to_scene", "f1", user="u-sam", scene=ALL_OFF, duration=60))
    change(w, clock, 1100.5, HALL, "on", "off")
    got = judge(w, [HALL], 1101.0, lutron=set())
    assert (got.source, got.by) == ("user", "Sam")
    # Asking which lights a scene sets changes nothing (another storyline's engine asks on every apply): never a cause.
    w, clock = watch()
    w.note_call(call("lutron_scene_fade", "get_scene", "f3", user="u-sam", scene=ALL_OFF))
    change(w, clock, 1100.5, HALL, "on", "off")
    assert judge(w, [HALL], 1101.0, lutron=set()).source == "wall"
    # Cadence's own, applying a look: not a cause.
    w, clock = watch()
    w.note_call(call("lutron_scene_fade", "fade_to_scene", "f2", scene=ALL_OFF, duration=60))
    w.note_own("f2", False)
    change(w, clock, 1100.5, HALL, "on", "off")
    assert judge(w, [HALL], 1101.0, lutron=set()).source == "wall"


def test_a_looks_switches_are_watched():
    fan = "switch.hall_fan"
    w, clock = watch()
    change(w, clock, 1100.0, fan, "on", "off")  # not watched: not kept
    assert w.last_change([fan]) is None
    w.watch({fan, HALL})
    change(w, clock, 1100.1, "switch.other", "on", "off")
    change(w, clock, 1100.2, fan, "off", "on")
    assert w.last_change(["switch.other"]) is None and w.last_change([fan]) == 1100.2
    assert judge(w, [fan, HALL], 1100.5).lights == [(fan, "on")]
    w.watch(set())  # another look: its switches only
    change(w, clock, 1100.3, fan, "on", "off")
    assert w.last_change([fan]) == 1100.2


def test_an_area_call():
    w, clock = watch()
    w.note_call(call("light", "turn_on", "c7", area_id=["hall"]))
    change(w, clock, 1100.5, PORCH, "off", "on")  # its own context is a fresh one
    got = judge(w, [PORCH], 1101.0, lutron=set())
    assert (got.source, got.by, got.known) == ("home_assistant", None, True)
    assert got.lights == [(PORCH, "on")]
    # An area that does not hold the light, and nothing of the Lutron system: a wall control.
    w, clock = watch()
    w.note_call(call("light", "turn_on", "c8", area_id="kitchen"))
    change(w, clock, 1100.5, PORCH, "off", "on")
    assert judge(w, [PORCH], 1101.0, lutron=set()).source == "wall"


def test_an_automation_is_named():
    w, clock = watch()
    clock.t = 1099.0
    w.note_started(started("automation", "Evening Routine", "a1"))
    clock.t = 1100.0
    w.note_call(call("light", "turn_on", "a1", entity_id=PORCH))
    change(w, clock, 1100.3, PORCH, "off", "on", "a1")
    got = judge(w, [PORCH], 1100.5)
    assert (got.source, got.by) == ("automation", "Evening Routine")
    # By the parent of the call's context: a script that calls the light.
    w, clock = watch()
    clock.t = 1099.0
    w.note_started(started("script", "Kiosk", "s1"))
    clock.t = 1100.0
    w.note_call(call("homeassistant", "turn_off", "s2", parent="s1", entity_id=[PORCH, HALL]))
    change(w, clock, 1100.3, HALL, "on", "off")
    got = judge(w, [HALL], 1100.5)
    assert (got.source, got.by) == ("script", "Kiosk")


def test_cadences_own_look_is_not_a_cause():
    w, clock = watch()
    w.note_call(call("scene", "turn_on", "k1", entity_id=ALL_OFF))
    w.note_own("k1", False)
    change(w, clock, 1100.5, HALL, "on", "off", "k1")
    got = judge(w, [HALL], 1101.0)
    assert got.source == "wall" and got.known


def test_a_deliberate_cadence_call_is_through_home_assistant():
    w, clock = watch()
    w.note_call(call("scene", "turn_on", "k2", user="u-sam", entity_id=ALL_OFF))  # Cadence's user: not a person's
    w.note_own("k2", True)
    w.note_own(None, True)  # a call Home Assistant answered without a context: nothing to note
    change(w, clock, 1100.5, HALL, "on", "off")
    got = judge(w, [HALL], 1101.0)
    assert (got.source, got.by, got.known) == ("home_assistant", "Cadence", True)
    assert got.words(NAMES.__getitem__) == "Hall Pots switched off from the Cadence app"


def test_an_old_call_is_not_the_cause():
    w, clock = watch()
    clock.t = 1100.0 - BEFORE_S - 1  # 6 seconds before the change
    w.note_call(call("light", "turn_off", "c9", user="u-sam", entity_id=HALL))
    change(w, clock, 1100.0, HALL, "on", "off")
    assert judge(w, [HALL], 1100.0).source == "wall"
    w, clock = watch()
    clock.t = 1100.0 - BEFORE_S  # 5 seconds before: still the cause
    w.note_call(call("light", "turn_off", "c10", user="u-sam", entity_id=HALL))
    change(w, clock, 1100.0, HALL, "on", "off")
    assert judge(w, [HALL], 1100.0).source == "user"
    # A call after the change is not its cause either.
    w, clock = watch()
    change(w, clock, 1100.0, HALL, "on", "off")
    clock.t = 1100.5
    w.note_call(call("light", "turn_off", "c11", user="u-sam", entity_id=HALL))
    assert judge(w, [HALL], 1100.2).source == "wall"
    # A light that changed outside the few seconds around the change is not part of it.
    w, clock = watch()
    change(w, clock, 1100.0 - AROUND_S - 1, HALL, "on", "off")
    change(w, clock, 1100.0, PORCH, "on", "off")
    assert judge(w, [HALL, PORCH], 1100.0).lights == [(PORCH, "off")]


def test_unknown_is_through_home_assistant():
    unknown = ("home_assistant", False, [], None)

    def said(got: HandChange) -> tuple:
        return (got.source, got.known, got.lights, got.by)

    # Just connected: Cadence cannot have seen the calls before.
    clock = Clock(1000.0)
    w = HandWatch(clock)
    w.connected()
    change(w, clock, 1000.0 + BLIND_S - 1, HALL, "on", "off")
    got = judge(w, [HALL], clock.t)
    assert said(got) == unknown and got.through_ha
    assert got.words(NAMES.__getitem__) == "The lights were changed by hand"
    # The look's lights are not known.
    w, clock = watch()
    change(w, clock, 1100.0, HALL, "on", "off")
    assert said(judge(w, None, 1100.5)) == unknown
    assert said(judge(w, [], 1100.5)) == unknown
    # Nothing changed that Cadence can see, and nothing pressed.
    w, clock = watch()
    assert said(judge(w, [HALL, PORCH], 1100.5)) == unknown
    # Another scene pressed, nothing changed: a wall keypad.
    got = judge(w, [HALL], 1100.5, pressed=ALL_OFF)
    assert (got.source, got.known, got.scene, got.lights) == ("wall", True, ALL_OFF, [])
    assert got.words(NAMES.__getitem__) == "The scene All Off was pressed at a wall keypad"
    # The same pressed through Home Assistant, the look's lights not known.
    w.note_call(call("scene", "turn_on", "c12", user="u-sam", entity_id=ALL_OFF))
    got = judge(w, None, 1100.5, pressed=ALL_OFF)
    assert (got.source, got.by, got.scene) == ("user", "Sam", ALL_OFF)
    assert got.words(NAMES.__getitem__) == "The scene All Off was pressed by Sam from Home Assistant"


def test_several_candidates_the_latest():
    w, clock = watch()
    clock.t = 1097.0
    w.note_call(call("light", "turn_off", "c13", user="u-sam", entity_id=HALL))
    clock.t = 1098.0
    w.note_started(started("automation", "Evening Routine", "a2"))
    clock.t = 1099.0
    w.note_call(call("light", "turn_off", "a2", entity_id=PORCH))
    change(w, clock, 1099.5, HALL, "on", "off")
    change(w, clock, 1099.6, PORCH, "on", "off")
    got = judge(w, [HALL, PORCH], 1100.0)
    assert (got.source, got.by) == ("automation", "Evening Routine")
    # The other way round: the person's call is the later one.
    w, clock = watch()
    clock.t = 1097.0
    w.note_started(started("automation", "Evening Routine", "a3"))
    w.note_call(call("light", "turn_off", "a3", entity_id=PORCH))
    clock.t = 1099.0
    w.note_call(call("light", "turn_off", "c14", user="u-sam", entity_id=HALL))
    change(w, clock, 1099.5, HALL, "on", "off")
    assert (judge(w, [HALL, PORCH], 1100.0).source, judge(w, [HALL, PORCH], 1100.0).by) == ("user", "Sam")


def test_words():
    name = NAMES.__getitem__
    more = {f"light.l{i}": f"Light {i}" for i in range(1, 7)}

    def said(lights, source="wall", by=None, scene=None, known=True, names=name) -> str:
        return HandChange(lights=lights, scene=scene, source=source, by=by, known=known).words(names)

    two_off = [(HALL, "off"), (PORCH, "off")]
    assert said(two_off) == "Hall Pots and Porch Pendant switched off at a wall control"
    assert said([(HALL, "changed")], "user", "Sam") == "Hall Pots changed by Sam from Home Assistant"
    assert said([(PORCH, "on")], "automation", "Evening Routine") == "Porch Pendant switched on by the automation Evening Routine"
    assert said([(PORCH, "on")], "script", "Kiosk") == "Porch Pendant switched on by the script Kiosk"
    assert said(two_off, "home_assistant") == "Hall Pots and Porch Pendant switched off from Home Assistant"
    assert said(two_off, "home_assistant", "Cadence") == "Hall Pots and Porch Pendant switched off from the Cadence app"
    assert said([], scene=ALL_OFF) == "The scene All Off was pressed at a wall keypad"
    assert said([], "user", "Sam", scene=ALL_OFF) == "The scene All Off was pressed by Sam from Home Assistant"
    assert said([], "automation", "Evening Routine", scene=ALL_OFF) == "The scene All Off was pressed by the automation Evening Routine"
    assert said([], "home_assistant", scene=ALL_OFF) == "The scene All Off was pressed from Home Assistant"
    assert said([], "home_assistant", known=False) == "The lights were changed by hand"
    # Lights win over the scene; mixed changes are "changed".
    assert said([(HALL, "off"), (DESK, "on")], scene=ALL_OFF) == "Hall Pots and Desk Lamp changed at a wall control"
    three = [(HALL, "on"), (PORCH, "on"), (DESK, "on")]
    assert said(three) == "Hall Pots, Porch Pendant and Desk Lamp switched on at a wall control"
    six = [(e, "off") for e in more]
    assert said(six, names=more.__getitem__) == "Light 1, Light 2 and 4 more switched off at a wall control"
    four = [(e, "off") for e in list(more)[:4]]
    assert said(four, names=more.__getitem__) == "Light 1, Light 2 and 2 more switched off at a wall control"
    # A name missing: the source still reads.
    assert said([(HALL, "off")], "automation") == "Hall Pots switched off by an automation"
    assert said([(HALL, "off")], "script") == "Hall Pots switched off by a script"
    # Only a wall control is not through Home Assistant.
    assert not HandChange([], None, "wall", None, True).through_ha
    assert all(HandChange([], None, s, None, True).through_ha for s in ("user", "automation", "script", "home_assistant"))


def test_old_entries_are_dropped():
    w, clock = watch()
    for i in range(50):
        clock.t = 1100.0 + i * 0.01
        w.note_call(call("light", "turn_off", f"old{i}", user="u-sam", entity_id=HALL))
        w.note_own(f"own{i}", False)
        w.note_started(started("script", "Kiosk", f"s-old{i}"))
        change(w, clock, clock.t, HALL, "on", "off")
    assert w.last_change([HALL]) is not None
    clock.t = 1100.0 + KEEP_S + 1
    w.note_call(call("light", "turn_on", "new", entity_id=PORCH))
    change(w, clock, clock.t, PORCH, "off", "on")
    assert w.last_change([HALL]) is None
    assert w.last_change([PORCH, HALL]) == clock.t
    assert len(w._calls) == 1 and len(w._changes) == 1 and not w._starts and not hands._OWN
    # A flood inside the kept time is bounded too.
    for i in range(20000):
        w.note_call(call("media_player", "volume_set", f"f{i}", entity_id="media_player.x"))
        w.note_own(f"fo{i}", False)
    assert len(w._calls) <= 5000 and len(hands._OWN) <= 5000


def test_a_light_change_that_is_not_one():
    w, clock = watch()
    clock.t = 1100.0
    w.note_state(HALL, st("on", brightness=100), st("on", brightness=100))  # an attribute other than the level
    w.note_state(HALL, st("unavailable"), st("off"))  # back from being unreachable
    w.note_state(HALL, None, st("on"))  # a new light
    w.note_state(HALL, st("off", brightness=None), st("off"))
    assert w.last_change([HALL]) is None
    assert judge(w, [HALL], 1100.5).known is False
    # Off, on, off again within the moment: it was on before and is off now.
    change(w, clock, 1100.1, HALL, "on", "off")
    change(w, clock, 1100.2, HALL, "off", "on")
    change(w, clock, 1100.3, HALL, "on", "off")
    assert judge(w, [HALL], 1100.5).lights == [(HALL, "off")]


def since(w: HandWatch, lights, at: float) -> HandChange | None:
    return w.through_ha_since(lights, at, lutron=lambda e: e in LUTRON, expand=expand, user_name=USERS.get)


def test_through_home_assistant_since():
    w, clock = watch()
    change(w, clock, 1100.0, HALL, "on", "off")  # the wall change a wait began with
    assert since(w, [HALL, PORCH], 1100.0) is None  # nothing after it
    change(w, clock, 1101.0, HALL, "off", "on")  # more at the wall
    assert since(w, [HALL, PORCH], 1100.0) is None
    clock.t = 1102.0
    w.note_own("look1", False)  # Cadence applying a look: not through Home Assistant by anyone
    w.note_call(call("scene", "turn_on", "look1", entity_id=ALL_OFF))
    change(w, clock, 1102.2, PORCH, "on", "off", cid="look1")
    assert since(w, [HALL, PORCH], 1100.0) is None
    clock.t = 1103.0
    w.note_call(call("light", "turn_off", "d1", user="u-sam", entity_id=PORCH))  # Sam, on a dashboard
    change(w, clock, 1103.1, PORCH, "off", "on", cid="d1")
    change(w, clock, 1103.3, DESK, "on", "off", cid="d1")  # not a look light
    got = since(w, [HALL, PORCH], 1100.0)
    assert got is not None and got.through_ha and got.by == "Sam" and got.source == "user"
    assert got.lights == [(PORCH, "on")]
    assert since(w, [HALL, PORCH], 1103.1) is None  # only what came after
    assert since(w, None, 1100.0) is None  # the look's lights not known: nothing to tell


def test_at_a_wall_since():
    """The look's lights changed at a wall control after a wait's first change: not before it, not through Home
    Assistant, not a light outside the look."""
    w, clock = watch()

    def wall(lights, at: float) -> list[tuple[str, str]]:
        return w.at_wall_since(lights, at, lutron=lambda e: e in LUTRON, expand=expand)

    change(w, clock, 1100.0, HALL, "on", "off")  # the wall change a wait began with
    assert wall([HALL, PORCH], 1100.0) == []
    change(w, clock, 1101.0, PORCH, "on", "off")  # and Porch Pendant at the wall
    change(w, clock, 1101.5, PORCH, "off", "on")
    change(w, clock, 1102.0, DESK, "on", "off")  # not a look light
    assert wall([HALL, PORCH], 1100.0) == [(PORCH, "changed")]
    clock.t = 1103.0
    w.note_call(call("light", "turn_off", "d1", user="u-sam", entity_id=HALL))  # Sam, on a dashboard
    change(w, clock, 1103.1, HALL, "off", "on", cid="d1")
    assert wall([HALL, PORCH], 1100.0) == [(PORCH, "changed")]
    assert wall([HALL, PORCH], 1101.5) == []
    assert wall(None, 1100.0) == []


def test_a_tablets_scene_press_since():
    w, clock = watch()
    clock.t = 1103.0
    w.note_call(call("scene", "turn_on", "t1", entity_id=ALL_OFF))  # a Lutron scene: its lights carry no context
    change(w, clock, 1103.5, PORCH, "on", "off")
    got = since(w, [HALL, PORCH], 1100.0)
    assert got is not None and got.through_ha and got.by is None
    assert since(w, [HALL, PORCH], 1100.0) == since(w, [HALL, PORCH], 1100.0)
    clock.t = 1110.0
    change(w, clock, 1110.0, HALL, "on", "off")  # long after the press: a wall change
    assert since(w, [HALL], 1100.0) is None


def step(w: HandWatch, clock: Clock, at: float, eid: str, job: str = "job1", old: str = "on", new: str = "on", level: int = 120) -> None:
    """A step of a Lutron Scene Fade job: `light.turn_on` in the job's own context (no user, no parent), then the light's
    change carrying it."""
    clock.t = at
    w.note_call(call("light", "turn_on" if new == "on" else "turn_off", job, entity_id=eid))
    clock.t = at + 0.05
    w.note_state(eid, st(old, brightness=100), st(new, job, brightness=level))


def test_a_cadence_fades_steps_are_its_own():
    w, clock = watch()
    w.fading([HALL, PORCH])
    step(w, clock, 1100.0, PORCH)
    change(w, clock, 1101.0, HALL, "on", "off")  # a wall control, while the fade steps on
    step(w, clock, 1101.5, PORCH, level=130)
    got = judge(w, [HALL, PORCH], 1101.2)
    assert got.source == "wall" and got.lights == [(HALL, "off")]  # the steps are neither a cause nor a change
    assert since(w, [HALL, PORCH], 1099.0) is None
    assert w.last_change([PORCH]) is None and w.last_change([HALL, PORCH]) == 1101.0


def test_a_call_elsewhere_is_not_blamed_on_a_step():
    w, clock = watch()
    w.fading([HALL, PORCH])
    change(w, clock, 1100.0, HALL, "on", "off")  # the wall change a wait began with
    step(w, clock, 1101.0, PORCH, level=130)
    clock.t = 1102.0
    # Sam, on a tablet, presses a Lutron scene of another room: a call that reaches any change not left out.
    w.note_call(call("scene", "turn_on", "tab-s", user="u-sam", entity_id="scene.study_bright"))
    step(w, clock, 1103.0, PORCH, level=135)  # the fade's next step, a second later
    lutron = LUTRON | {"scene.study_bright"}
    got = w.through_ha_since([HALL, PORCH], 1100.0, lutron=lambda e: e in lutron, expand=expand, user_name=USERS.get)
    assert got is None


def test_a_switched_loads_steps_are_its_own():
    fan = "switch.hall_fan"
    w, clock = watch()
    w.watch([fan])
    w.fading([HALL, fan])
    clock.t = 1101.0
    w.note_call(call("switch", "turn_on", "job7", entity_id=fan))
    clock.t = 1101.05
    w.note_state(fan, st("off"), st("on", "job7"))
    assert since(w, [HALL, fan], 1100.0) is None and w.last_change([fan]) is None
    w2, clock2 = watch()
    w2.watch([fan])
    w2.fading([HALL])  # a load no fade steps: the same call is through Home Assistant
    clock2.t = 1101.0
    w2.note_call(call("switch", "turn_on", "auto7", entity_id=fan))
    clock2.t = 1101.05
    w2.note_state(fan, st("off"), st("on", "auto7"))
    assert since(w2, [HALL, fan], 1100.0) is not None


def test_a_step_heard_before_the_fade_was_told_is_its_own():
    w, clock = watch()
    step(w, clock, 1100.0, PORCH)  # the integration's first step can come before its answer
    clock.t = 1100.2
    w.fading([HALL, PORCH])
    assert since(w, [HALL, PORCH], 1099.0) is None


def test_what_is_not_a_cadence_fades_step():
    w, clock = watch()
    w.fading([HALL])
    # An automation's call with no user and no parent, on a light no Cadence fade is stepping.
    w.note_call(call("light", "turn_on", "auto1", entity_id=PORCH))
    change(w, clock, 1100.1, PORCH, "off", "on", "auto1")
    got = since(w, [HALL, PORCH], 1099.0)
    assert got is not None and got.through_ha and got.lights == [(PORCH, "on")]
    # Someone's call on a light the fade is stepping.
    w2, clock2 = watch()
    w2.fading([HALL])
    w2.note_call(call("light", "turn_off", "d1", user="u-sam", entity_id=HALL))
    change(w2, clock2, 1100.1, HALL, "on", "off", "d1")
    got = since(w2, [HALL], 1099.0)
    assert got is not None and got.by == "Sam"
    # An automation that triggered, and calls with no user and no parent on a light the fade is stepping.
    w3, clock3 = watch()
    w3.fading([HALL])
    w3.note_started(started("automation", "Evening Dim", "a1"))
    w3.note_call(call("light", "turn_on", "a1", entity_id=HALL))
    change(w3, clock3, 1100.1, HALL, "on", "on", "a1", brightness=40)
    got = since(w3, [HALL], 1099.0)
    assert got is not None and (got.source, got.by) == ("automation", "Evening Dim")
    # A call that names a light no fade steps, as well as one it does.
    w4, clock4 = watch()
    w4.fading([HALL])
    w4.note_call(call("light", "turn_off", "b1", entity_id=[HALL, DESK]))
    change(w4, clock4, 1100.1, HALL, "on", "off", "b1")
    assert since(w4, [HALL], 1099.0) is not None


def test_a_fades_lights_count_a_little_after_it_ends():
    w, clock = watch()
    w.fading([HALL])
    clock.t = 1100.0
    w.fading([])  # stopped, or landed
    step(w, clock, 1100.0 + FADE_AFTER_S - 1, HALL, job="late")  # a step already on its way
    assert since(w, [HALL], 1099.0) is None
    step(w, clock, 1100.0 + FADE_AFTER_S + 1, HALL, job="later")
    assert since(w, [HALL], 1099.0) is not None


def test_a_light_let_go_of_is_out_of_the_fade_at_once():
    w, clock = watch()
    w.fading([HALL, PORCH])
    step(w, clock, 1100.0, PORCH)
    clock.t = 1101.0
    w.let_go(PORCH)  # the integration let go of it; the job goes on with Hall Pots
    w.fading([HALL])
    step(w, clock, 1101.5, PORCH, level=125)  # a step already on its way: the job's context says whose it is
    assert since(w, [HALL, PORCH], 1099.0) is None
    clock.t = 1102.0  # well inside FADE_AFTER_S: a call with no user and no parent on it is no longer the fade's
    w.note_call(call("light", "turn_on", "auto9", entity_id=PORCH))
    change(w, clock, 1102.05, PORCH, "on", "on", "auto9", brightness=90)
    step(w, clock, 1102.5, HALL, job="job2")  # while a light the fade still steps is the fade's, in any context
    got = since(w, [HALL, PORCH], 1099.0)
    assert got is not None and got.lights == [(PORCH, "changed")] and (got.source, got.by) == ("home_assistant", None)
    # A light two jobs step, let go of by one, is still under the other.
    w2, clock2 = watch()
    w2.fading([HALL])
    w2.let_go(HALL)
    w2.fading([HALL])
    step(w2, clock2, 1100.5, HALL, job="job3")
    assert since(w2, [HALL], 1099.0) is None


def test_a_call_made_in_answer_to_cadences_own_is_its_own():
    w, clock = watch()
    w.note_own("look9", False)
    w.note_call(call("light", "turn_on", "child1", parent="look9", entity_id=HALL))
    change(w, clock, 1100.1, HALL, "off", "on", "child1")
    assert since(w, [HALL], 1099.0) is None


def test_storylines_share_what_is_cadences_own():
    a, clock = watch()
    clock.t = 1000.0
    b = HandWatch(clock)  # another storyline's watch, on the same bus
    b.connected()
    clock.t = 1100.0
    a.fading([PORCH])  # storyline A's fade steps Porch Pendant, a light of B's look as well
    for w in (a, b):
        w.note_call(call("light", "turn_on", "jobA", entity_id=PORCH))
    for w in (a, b):
        w.note_state(PORCH, st("on", brightness=100), st("on", "jobA", brightness=120))
    a.note_own("sendA", False)  # and A sends its look
    b.note_call(call("scene", "turn_on", "sendA", entity_id=ALL_OFF))
    change(b, clock, 1100.5, HALL, "on", "off", "sendA")
    assert since(b, [HALL, PORCH], 1099.0) is None
    clock.t = 1101.0
    got = b.judge([HALL, PORCH], 1101.0, pressed=None, lutron=lambda e: e in LUTRON, expand=expand, user_name=USERS.get)
    assert got.source == "wall"


def test_blind_since():
    w, clock = watch()
    assert not w.blind_since(1050.0)
    clock.t = 1200.0
    w.connected()
    assert w.blind_since(1100.0) and not w.blind_since(1200.0)


# ---------------------------------------------------------------------------------------------- fed by the engine
def _configure(engine) -> None:
    s = engine.settings()
    s.sky.lux_entity = "sensor.lux"
    s.motion_entity = "binary_sensor.motion"
    engine.save_settings(s)
    for sid, scene, led in [
        ("day_sunny", "scene.day_sunny", "switch.led_day_sunny"),
        ("day_cloudy", "scene.day_cloudy", "switch.led_day_cloudy"),
        ("evening_dark", "scene.evening", "switch.led_evening"),
    ]:
        sc = CadenceScene(**engine.store.get(KIND_SCENE, sid))
        sc.ha_scenes = [SceneLink(entity_id=scene, led_entity=led)]
        engine.store.put(KIND_SCENE, sid, sc.model_dump())


async def _hear(fake_ha, event: dict) -> None:
    """A bus event with its context, as Home Assistant delivers it (emit_event gives none)."""
    for cb in getattr(fake_ha, "_events", {}).get(event["event_type"], []):
        res = cb(event)
        if asyncio.iscoroutine(res):
            await res


def _context_of(fake_ha, wanted: tuple) -> str:
    return [cid for done, cid in fake_ha.call_contexts if done == wanted][-1]


async def test_the_engine_feeds_the_watch(engine, fake_ha):
    _configure(engine)
    clock = Clock(1000.0)
    engine.hands.clock = clock
    engine.hands.connected()
    clock.t = 1100.0
    engine.now = lambda: datetime(2026, 9, 22, 9, 0, tzinfo=TZ)  # type: ignore[method-assign]
    fake_ha.set(HALL, "on", brightness=200)

    def judged() -> HandChange:
        return engine.hands.judge(
            [HALL], clock.t, pressed=None, lutron=engine.registries.lutron, expand=engine.registries.expand, user_name=engine.registries.user_name
        )

    # A look applied: its call is Cadence's own, not a cause.
    await engine.tick()
    look = ("scene", "turn_on", {"entity_id": "scene.day_sunny"}, None)
    assert look in fake_ha.calls
    cid = _context_of(fake_ha, look)
    await _hear(fake_ha, call("scene", "turn_on", cid, user="u-cadence", entity_id="scene.day_sunny"))
    await fake_ha.fire(HALL, "off", context=ctx(cid, user="u-cadence"))
    got = judged()
    assert (got.source, got.lights) == ("wall", [(HALL, "off")])

    # The Scenes page's Test: a deliberate call, through Home Assistant from the Cadence app.
    clock.t = 1200.0
    await engine.by_request.try_scene(CadenceScene(**engine.store.get(KIND_SCENE, "day_cloudy")))
    pressed = ("scene", "turn_on", {"entity_id": "scene.day_cloudy"}, None)
    cid = _context_of(fake_ha, pressed)
    await _hear(fake_ha, call("scene", "turn_on", cid, user="u-cadence", entity_id="scene.day_cloudy"))
    await fake_ha.fire(HALL, "on", context=ctx(cid, user="u-cadence"), brightness=90)
    got = judged()
    assert (got.source, got.by, got.lights) == ("home_assistant", "Cadence", [(HALL, "on")])
    assert engine.exec.on_call is not None

    # Someone's call heard on the bus, and a light state change, reach the watch.
    clock.t = 1300.0
    fake_ha.set("person.sam", "home", user_id="u-sam", friendly_name="Sam")
    await _hear(fake_ha, call("light", "turn_off", "dash1", user="u-sam", entity_id=HALL))
    await fake_ha.fire(HALL, "off", context=ctx("dash1", user="u-sam"))
    assert engine.hands.last_change([HALL]) == 1300.0
    got = judged()
    assert (got.source, got.by) == ("user", "Sam")
    # An automation starting reaches it too.
    clock.t = 1400.0
    await _hear(fake_ha, started("automation", "Evening Routine", "auto1"))
    await _hear(fake_ha, call("light", "turn_on", "auto1", entity_id=HALL))
    await fake_ha.fire(HALL, "on", context=ctx("auto1"), brightness=50)
    assert (judged().source, judged().by) == ("automation", "Evening Routine")


async def test_the_engine_reads_the_registries(engine, fake_ha):
    fake_ha.registry_entities = [
        {"entity_id": HALL, "platform": "lutron", "area_id": None, "device_id": "dev-hall", "labels": []},
        {"entity_id": PORCH, "platform": "lutron_caseta", "area_id": "porch", "device_id": "dev-porch", "labels": ["outside"]},
        {"entity_id": ALL_OFF, "platform": "lutron", "area_id": None, "device_id": None, "labels": []},
        {"entity_id": DESK, "platform": "wiz", "area_id": None, "device_id": "dev-desk", "labels": ["outside"]},
    ]
    fake_ha.registry_devices = [{"id": "dev-hall", "area_id": "hall"}, {"id": "dev-porch", "area_id": "hall"}, {"id": "dev-desk", "area_id": None}]
    fake_ha.set("person.sam", "home", user_id="u-sam", friendly_name="Sam")
    fake_ha.set("person.nobody", "away", friendly_name="Nobody")
    engine.on_connection(True)
    for _ in range(5):
        await asyncio.sleep(0)
    assert engine.registries.lutron(HALL) and engine.registries.lutron(PORCH) and engine.registries.lutron(ALL_OFF)
    assert not engine.registries.lutron(DESK) and not engine.registries.lutron("light.unknown")
    # An area holds the entities in it, and those of its devices that have no area of their own.
    assert engine.registries.expand({"area_id": "hall"}) == {HALL}
    assert engine.registries.expand({"area_id": ["porch"], "entity_id": "light.other"}) == {PORCH, "light.other"}
    assert engine.registries.expand({"device_id": "dev-desk"}) == {DESK}
    assert engine.registries.expand({"label_id": "outside"}) == {PORCH, DESK}
    assert engine.registries.expand({}) == set()
    assert engine.registries.user_name("u-sam") == "Sam"
    assert engine.registries.user_name("u-other") is None


async def test_registries_that_cannot_be_read(engine, fake_ha):
    async def refused(msg_type, **kwargs):
        raise RuntimeError("unauthorized")

    fake_ha.command = refused
    for _ in range(2):
        engine.on_connection(True)
        for _ in range(5):
            await asyncio.sleep(0)
    assert not engine.registries.lutron(HALL)
    assert engine.registries.expand({"entity_id": [HALL], "area_id": "hall"}) == {HALL}
    said = [e for e in engine.events if e.get("type") == "log" and "device lists" in e["entry"]["message"]]
    assert len(said) == 1
    # Read again at the next connection, where it works.
    del fake_ha.command
    fake_ha.registry_entities = [{"entity_id": HALL, "platform": "lutron", "area_id": "hall", "device_id": None, "labels": []}]
    engine.on_connection(True)
    for _ in range(5):
        await asyncio.sleep(0)
    assert engine.registries.lutron(HALL)
    assert engine.registries.expand({"area_id": "hall"}) == {HALL}


async def _scene_pressed_then_lights_change(engine, fake_ha) -> HandChange:
    """Someone's `scene.turn_on` through Home Assistant, then 2 seconds later the look's light goes off with a context
    no call made (the Lutron side changed it)."""
    clock = Clock(1000.0)
    engine.hands.clock = clock
    engine.hands.connected()
    fake_ha.set(HALL, "on", brightness=200)
    clock.t = 1100.0
    await _hear(fake_ha, call("scene", "turn_on", "tab1", entity_id="scene.reading_nook"))
    clock.t = 1102.0
    await fake_ha.fire(HALL, "off")
    return engine.hands.judge(
        [HALL], 1102.0, pressed=None, lutron=engine.registries.lutron, expand=engine.registries.expand, user_name=engine.registries.user_name
    )


async def test_unread_registries_lean_through_home_assistant(engine, fake_ha):
    async def refused(msg_type, **kwargs):
        raise RuntimeError("unauthorized")

    fake_ha.command = refused
    engine.on_connection(True)
    for _ in range(5):
        await asyncio.sleep(0)
    # Any scene, switch or button counts as the Lutron system's; nothing else does.
    assert engine.registries.lutron("scene.reading_nook") and engine.registries.lutron("switch.fan") and engine.registries.lutron("button.doorbell")
    assert not engine.registries.lutron(HALL) and not engine.registries.lutron("media_player.x")
    got = await _scene_pressed_then_lights_change(engine, fake_ha)
    assert (got.source, got.known, got.lights) == ("home_assistant", True, [(HALL, "off")])
    assert got.through_ha
    said = [e["entry"]["message"] for e in engine.events if e.get("type") == "log" and "device lists" in e["entry"]["message"]]
    assert said == [
        "Home Assistant's device lists could not be read (unauthorized): any scene, switch or button pressed through Home "
        "Assistant will count as the cause of a light change"
    ]


async def test_not_yet_read_registries_lean_the_same_way(engine, fake_ha):
    # Connected, the lists not read yet (the read has not run): the same leaning.
    engine.registries._entities = {"scene.reading_nook": {"entity_id": "scene.reading_nook", "platform": "homeassistant"}}
    engine.on_connection(True)  # a reconnect: what was read before no longer counts until read again
    assert engine.registries.lutron("scene.reading_nook")
    for _ in range(5):
        await asyncio.sleep(0)
    assert not engine.registries.lutron("scene.reading_nook")  # read now: FakeHA registers nothing


async def test_read_registries_a_scene_not_lutrons_is_a_wall_control(engine, fake_ha):
    fake_ha.registry_entities = [
        {"entity_id": "scene.reading_nook", "platform": "homeassistant", "area_id": None, "device_id": None, "labels": []},
        {"entity_id": HALL, "platform": "lutron", "area_id": None, "device_id": None, "labels": []},
    ]
    engine.on_connection(True)
    for _ in range(5):
        await asyncio.sleep(0)
    assert not engine.registries.lutron("scene.reading_nook") and engine.registries.lutron(HALL)
    got = await _scene_pressed_then_lights_change(engine, fake_ha)
    assert (got.source, got.known, got.lights) == ("wall", True, [(HALL, "off")])
