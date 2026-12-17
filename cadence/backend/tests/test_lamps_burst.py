"""The lamp runner's burst: every lamp's command at once, then the check and re-send."""

import asyncio
import time

import pytest

from cadence.engine import lamp_runner
from cadence.engine.lamp_runner import LampRunner
from cadence.engine.lamps import LampTarget
from cadence.models import LampColour, LampGroup

T = {"light.a": LampTarget(40, LampColour(kelvin=2700)), "light.b": LampTarget(40, LampColour(kelvin=2700)), "light.c": LampTarget(0, None)}


@pytest.fixture(autouse=True)
def _quick_checks(monkeypatch):
    monkeypatch.setattr(lamp_runner, "CHECK_AT", (0.05, 0.10, 0.15))
    monkeypatch.setattr(lamp_runner, "FINAL_LOOK_S", 0.05)


def _runner(fake_ha, dry: bool = False) -> LampRunner:
    for eid in ("light.a", "light.b", "light.c"):
        if eid not in fake_ha.lamps:  # a lamp already set up keeps its state: a second runner is a restart, say
            fake_ha.lamp(eid)
    groups = [LampGroup(id="lounge", name="Lounge", entities=["light.a", "light.b", "light.c"], min_percent=10)]
    logged: list[dict] = []
    changes: list[set[str]] = []  # `owed` each time the runner said something changed
    r = LampRunner(
        fake_ha,
        lambda level, message, detail=None: logged.append({"level": level, "message": message, "detail": detail}),
        lambda: dry,
        lambda: groups,
        lambda: changes.append(set(r.owed)),
    )
    r.logged = logged  # type: ignore[attr-defined]
    r.changes = changes  # type: ignore[attr-defined]
    return r


async def test_burst_groups_equal_commands_and_sends_together(fake_ha):
    r = _runner(fake_ha)
    fake_ha.lamp("light.c", "on", brightness=255)
    r.apply(T)
    await r.settle()
    on = [c for c in fake_ha.calls if c[:2] == ("light", "turn_on")]
    assert len(on) == 1 and sorted(on[0][2]["entity_id"]) == ["light.a", "light.b"]
    assert on[0][3] == {"brightness_pct": 40, "color_temp_kelvin": 2700}
    assert ("light", "turn_off", {"entity_id": ["light.c"]}, None) in fake_ha.calls
    assert fake_ha.state("light.c") == "off" and not r.logged  # all there at the first check: nothing to say


async def test_a_lamp_already_at_its_level_is_still_sent(fake_ha):
    r = _runner(fake_ha)
    fake_ha.lamp("light.a", "on", brightness=102, color_mode="color_temp", color_temp_kelvin=2700)
    r.apply(T)
    await r.settle()
    assert [c[2]["entity_id"] for c in fake_ha.calls if c[:2] == ("light", "turn_on")] == [["light.a", "light.b"]]
    assert ("light", "turn_off", {"entity_id": ["light.c"]}, None) in fake_ha.calls


async def test_a_lamp_that_missed_is_sent_again(fake_ha, slow_checks):
    r = _runner(fake_ha)
    fake_ha.deaf = {"light.b"}
    r.apply(T)
    await asyncio.sleep(0.1)
    fake_ha.deaf = set()  # deaf for the burst, hearing by the first check
    await r.settle()
    resent = [c for c in fake_ha.calls if c[:2] == ("light", "turn_on") and c[2]["entity_id"] == ["light.b"]]
    assert len(resent) == 1
    assert any("1 lamp needed a second send" in e["message"] for e in r.logged)
    assert [e["level"] for e in r.logged] == ["info"]


async def test_a_lamp_that_never_gets_there_is_named_once(fake_ha):
    r = _runner(fake_ha)
    fake_ha.deaf = {"light.b"}
    r.apply(T)
    await r.settle()
    assert len([c for c in fake_ha.calls if c[2] == {"entity_id": ["light.b"]}]) == 3  # three re-sends
    warn = [e for e in r.logged if e["level"] == "warning"]
    assert len(warn) == 1 and "light.b" in warn[0]["message"]
    assert warn[0]["message"] == "1 lamp did not reach its level: light.b"
    assert len(r.logged) == 1  # the one summary line


async def test_lamps_that_never_get_there_are_named_together(fake_ha):
    r = _runner(fake_ha)
    fake_ha.deaf = {"light.a", "light.b"}
    r.apply(T)
    await r.settle()
    assert [e["message"] for e in r.logged] == ["2 lamps did not reach their level: light.a, light.b"]


async def test_a_lamp_that_takes_the_last_resend_is_not_named(fake_ha, slow_checks):
    r = _runner(fake_ha)
    fake_ha.deaf = {"light.b"}
    r.apply(T)
    await asyncio.sleep(0.5)  # past the second re-send, before the third
    fake_ha.deaf = set()
    await r.settle()
    assert len([c for c in fake_ha.calls if c[2] == {"entity_id": ["light.b"]}]) == 3  # three re-sends; the last one landed
    assert fake_ha.state("light.b") == "on"
    assert [(e["level"], e["message"]) for e in r.logged] == [("info", "1 lamp needed a second send")]


async def test_a_lamp_unreachable_at_the_last_look_is_owed_not_named(fake_ha, slow_checks):
    r = _runner(fake_ha)
    fake_ha.deaf = {"light.b"}
    r.apply(T)
    await asyncio.sleep(0.7)  # after the third re-send, before the last look
    fake_ha.set("light.b", "unavailable")
    await r.settle()
    assert r.owed == {"light.b"}
    assert [(e["level"], e["message"]) for e in r.logged] == [("info", "1 lamp needed a second send")]


async def test_a_colour_lamp_without_the_tone_mode_takes_a_tone_in_one_send(fake_ha):
    fake_ha.lamp("light.a", modes=("hs",))  # Home Assistant shows the kelvin it is sent as a colour
    r = _runner(fake_ha)
    r.apply({"light.a": LampTarget(40, LampColour(kelvin=2700))})
    await r.settle()
    assert fake_ha.attr("light.a", "brightness") == 102 and fake_ha.attr("light.a", "color_mode") == "hs"
    assert len([c for c in fake_ha.calls if c[:2] == ("light", "turn_on")]) == 1  # no re-send
    assert not r.logged


async def test_lamps_set_by_a_try_or_a_preview_are_not_said_to_be_changed_by_hand(fake_ha):
    r = _runner(fake_ha)
    fake_ha.on_state(r.on_state)
    r.apply(T)
    await r.settle()
    r.try_now({"light.a": LampTarget(80, None)})  # the user's own doing: said by what they pressed, if anything
    r.preview({"light.b": LampTarget(10, None)})
    await r.settle()
    assert r.by_hand == {"light.a", "light.b"} and not [e for e in r.logged if "changed by hand" in e["message"]]


async def test_unreachable_lamp_is_owed_not_resent(fake_ha):
    r = _runner(fake_ha)
    fake_ha.set("light.b", "unavailable")
    r.apply(T)
    await r.settle()
    assert not [c for c in fake_ha.calls if c[2] == {"entity_id": ["light.b"]}]
    assert "light.b" in r.owed
    assert fake_ha.state("light.a") == "on" and not r.logged


async def test_a_lamp_that_drops_off_during_the_check_is_owed(fake_ha, slow_checks):
    r = _runner(fake_ha)
    fake_ha.deaf = {"light.b"}
    r.apply(T)
    await asyncio.sleep(0.1)
    fake_ha.set("light.b", "unavailable")
    await r.settle()
    assert not [c for c in fake_ha.calls if c[2] == {"entity_id": ["light.b"]}]
    assert r.owed == {"light.b"}


async def test_a_lamp_found_unreachable_is_reported_at_once(fake_ha, slow_checks):
    r = _runner(fake_ha)
    fake_ha.deaf = {"light.a", "light.b"}
    r.apply(T)
    await asyncio.sleep(0.1)
    fake_ha.set("light.b", "unavailable")
    await asyncio.sleep(0.2)  # past the first check; light.a still has rounds to go
    assert {"light.b"} in r.changes
    r.stop()
    await r.settle()


async def test_a_new_look_forgets_what_the_last_one_owed(fake_ha):
    r = _runner(fake_ha)
    fake_ha.set("light.b", "unavailable")
    r.by_hand.add("light.a")
    assert r.apply(T) is False
    assert r.owed == {"light.b"} and not r.by_hand and r.targets == T
    fake_ha.lamp("light.b")
    r.apply(T)
    assert not r.owed
    await r.settle()


async def test_dry_run_sends_nothing_and_says_so_once(fake_ha):
    r = _runner(fake_ha, dry=True)
    r.apply(T)
    await r.settle()
    assert not [c for c in fake_ha.calls if c[0] == "light"]
    dry = [e for e in r.logged if e["message"].startswith("DRY RUN")]
    assert len(dry) == 1
    assert dry[0]["detail"]["commands"] == [
        {"service": "light.turn_on", "entity_id": ["light.a", "light.b"], "data": {"brightness_pct": 40, "color_temp_kelvin": 2700}},
        {"service": "light.turn_off", "entity_id": ["light.c"], "data": {}},
    ]


async def test_different_payloads_are_different_calls(fake_ha):
    r = _runner(fake_ha)
    r.apply({"light.a": LampTarget(40, LampColour(kelvin=2700)), "light.b": LampTarget(40, LampColour(kelvin=4000))})
    await r.settle()
    on = sorted((c[2]["entity_id"], c[3]["color_temp_kelvin"]) for c in fake_ha.calls if c[:2] == ("light", "turn_on"))
    assert on == [(["light.a"], 2700), (["light.b"], 4000)]
    assert not r.logged


async def test_a_dead_lamp_never_blocks_the_tick(fake_ha):
    r = _runner(fake_ha)
    fake_ha.hang = {"light.a": 10.0}
    t0 = time.monotonic()
    r.apply(T)
    assert time.monotonic() - t0 < 0.05  # apply returned without waiting
    await asyncio.sleep(0.02)
    assert fake_ha.state("light.b") == "on"  # the others were not held up
    r.stop()
    await r.settle()


async def test_the_checks_run_on_time_while_a_call_hangs(fake_ha, slow_checks):
    r = _runner(fake_ha)
    fake_ha.hang = {"light.a": 10.0}
    fake_ha.deaf = {"light.b"}
    r.apply(T)
    await asyncio.sleep(0.1)
    fake_ha.deaf = set()
    await asyncio.sleep(0.2)  # past the first check, long before the hanging call returns
    assert fake_ha.state("light.b") == "on"
    sent_b = [c for c in fake_ha.calls if c[:2] == ("light", "turn_on") and "light.b" in c[2]["entity_id"]]
    assert len(sent_b) == 2  # the burst, and the re-send at the first check (with light.a, still not there)
    r.stop()
    await r.settle()


async def test_a_failing_call_touches_only_its_own_lamps(fake_ha):
    r = _runner(fake_ha)
    fake_ha.lamp("light.c", "on", brightness=255)
    fake_ha.failing[("light", "turn_off")] = "light.c did not answer"
    r.apply(T)
    await r.settle()
    assert fake_ha.state("light.a") == "on" and fake_ha.state("light.b") == "on"
    warn = [e for e in r.logged if e["level"] == "warning"]
    assert len(warn) == 1 and warn[0]["message"] == "1 lamp did not reach its level: light.c"
    assert warn[0]["detail"]["errors"] == {"light.c": "light.c did not answer"}


async def test_a_new_look_stops_the_last_ones_checks(fake_ha, slow_checks):
    r = _runner(fake_ha)
    fake_ha.deaf = {"light.b"}
    r.apply(T)
    await asyncio.sleep(0.1)
    r.apply({"light.a": LampTarget(0, None)})
    await r.settle()
    assert not [c for c in fake_ha.calls if c[2] == {"entity_id": ["light.b"]}]
    assert fake_ha.state("light.a") == "off" and not r.logged
