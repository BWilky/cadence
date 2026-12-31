"""Lamp groups that are left alone: a lamp in one, once changed by hand, is sent nothing until the night ends."""

import asyncio
import signal
from datetime import datetime, timedelta

import pytest

from cadence.chapters import KIND_CHAPTER
from cadence.engine.by_hand import hands, put_back
from cadence.engine.engine import KIND_LAMP_GROUP, KIND_SCENE, KIND_TEMPLATE
from cadence.engine.sending import lamp_runner
from cadence.engine.sending.lamp_runner import LampRunner
from cadence.engine.sending.lamps import LampTarget
from cadence.models import CadenceScene, Chapter, ChapterDef, ChapterOverride, ChapterStart, LampColour, LampGroup, LampLevel, LampScene
from cadence.services import lamp_editing
from cadence.store import KIND_RUNTIME

from .conftest import make_engine, quick_lamp_checks
from .test_chapter_ends import _ch, _fresh, at, clock
from .test_engine import TZ, _configure, _freeze
from .test_lamps_engine import CT, NINE, _give
from .test_lamps_presence import FADE_S as PRESENCE_FADE_S
from .test_lamps_presence import START as PRESENCE_START
from .test_lamps_presence import _setup as _presence_lamps
from .test_lamps_presence import _step as _presence_step
from .test_presence import OFF_LED, SENSOR

N = "2026-09-22"
ON = {"light.d1": LampTarget(100, None), "switch.d2": LampTarget(100, None), "light.p": LampTarget(100, None)}
OFF = {"light.d1": LampTarget(0, None), "switch.d2": LampTarget(0, None), "light.p": LampTarget(0, None)}


@pytest.fixture(autouse=True)
def _quick_checks(monkeypatch):
    quick_lamp_checks(monkeypatch)


def _runner(fake_ha) -> LampRunner:
    """Door lights light.d1 and switch.d2 in a group that is left alone; light.p in an ordinary one. Told of every
    report, as the engine tells it. A second runner on the same `fake_ha` is a restart: the lamps keep their states."""
    for eid in ("light.d1", "light.p"):
        if eid not in fake_ha.lamps:
            fake_ha.lamp(eid)
    if "switch.d2" not in fake_ha.switches:
        fake_ha.switch("switch.d2")
    groups = [
        LampGroup(id="door", name="Door", entities=["light.d1", "switch.d2"], leave_alone=True),
        LampGroup(id="path", name="Path", entities=["light.p"]),
    ]
    logged: list[dict] = []
    r = LampRunner(
        fake_ha,
        lambda level, message, detail=None: logged.append({"level": level, "message": message, "detail": detail}),
        lambda: r.dry,
        lambda: groups,
        lambda: None,
    )
    r.dry = False  # type: ignore[attr-defined]  # a dry run while True
    r.logged = logged  # type: ignore[attr-defined]
    r.group_list = groups  # type: ignore[attr-defined]
    fake_ha.on_state(r.on_state)
    return r


def _to(fake_ha, eid: str) -> list[tuple]:
    """The calls that named this lamp."""
    return [c for c in fake_ha.calls if eid in c[2]["entity_id"]]


def _said(r: LampRunner, text: str) -> list[str]:
    return [e["message"] for e in r.logged if text in e["message"]]


async def _on(fake_ha, eid: str, brightness: int = 255, **attrs) -> None:
    """Someone switches a light on at its own switch (no call of Cadence's behind it)."""
    await fake_ha.fire(eid, "on", **{**fake_ha.lamps[eid], "brightness": brightness, **attrs})


async def _marked(fake_ha, night: str = N) -> LampRunner:
    """The look of `night` lands, then someone switches light.d1 off at its own switch."""
    r = _runner(fake_ha)
    r.running = True
    r.apply(ON, night=night)
    await r.settle()
    await fake_ha.fire("light.d1", "off")
    assert r.left == {"light.d1": ON["light.d1"]} and "light.d1" in r.by_hand
    return r


async def test_a_door_light_switched_off_is_left_by_the_next_look(fake_ha):
    r = _runner(fake_ha); r.running = True  # noqa: E702
    r.apply(ON, night="2026-09-22"); await r.settle()  # noqa: E702
    await fake_ha.fire("light.d1", "off")                      # no context: at its own switch
    assert "light.d1" in r.left and "light.d1" in r.by_hand
    fake_ha.calls.clear()
    r.apply(ON, night="2026-09-22"); await r.settle()  # noqa: E702
    assert not [c for c in fake_ha.calls if "light.d1" in c[2]["entity_id"]]
    assert fake_ha.state("light.d1") == "off" and "light.d1" in r.left
    assert any("left alone until the night ends" in e["message"] for e in r.logged)


async def test_the_mark_is_said_with_what_was_sent_and_answered_left(fake_ha):
    r = _runner(fake_ha)
    r.judges_by_hand = lambda: True  # a chapter that puts its lights back: the runner still says a door light
    r.apply(ON, night=N)
    await r.settle()
    old, new = fake_ha.set("light.d1", "off")
    assert r.on_state("light.d1", old, new) == "left"
    assert _said(r, "light.d1") == ["light.d1 was changed by hand (Cadence sent 100%, it reports off): left alone until the night ends"]


async def test_an_ordinary_lamp_is_taken_back_by_the_next_look(fake_ha):
    r = _runner(fake_ha)
    r.apply(ON, night=N)
    await r.settle()
    old, new = fake_ha.set("light.p", "off")
    assert r.on_state("light.p", old, new) == "by_hand"
    assert "light.p" in r.by_hand and "light.p" not in r.left
    assert _said(r, "light.p") == ["light.p was changed by hand (Cadence sent 100%, it reports off): left as it is until the next look"]
    fake_ha.calls.clear()
    r.apply(ON, night=N)
    await r.settle()
    assert _to(fake_ha, "light.p") and fake_ha.state("light.p") == "on" and not r.by_hand


async def test_a_look_of_a_later_night_takes_the_door_light_back(fake_ha):
    r = await _marked(fake_ha)
    fake_ha.calls.clear()
    r.apply(ON, night="2026-09-23")
    await r.settle()
    assert _to(fake_ha, "light.d1") and fake_ha.state("light.d1") == "on"
    assert r.left == {} and not r.by_hand and r.night == "2026-09-23"


async def test_a_look_with_no_night_keeps_the_marks(fake_ha):
    r = await _marked(fake_ha)
    fake_ha.calls.clear()
    r.apply(OFF)  # a fade-off's look names no night
    await r.settle()
    assert r.left == {"light.d1": ON["light.d1"]} and "light.d1" in r.by_hand and r.night == N
    assert not _to(fake_ha, "light.d1") and _to(fake_ha, "light.p")


async def test_a_first_night_keeps_marks_made_before_any_night(fake_ha):
    # Marks made under looks that named no night (after an upgrade, say): the night they belong to is not known, so the
    # first look with a night keeps them; the next night's look takes them back.
    r = _runner(fake_ha)
    r.apply(ON)
    await r.settle()
    await fake_ha.fire("light.d1", "off")
    assert "light.d1" in r.left and r.night is None
    fake_ha.calls.clear()
    r.apply(ON, night=N)
    await r.settle()
    assert "light.d1" in r.left and r.night == N and not _to(fake_ha, "light.d1")
    r.apply(ON, night="2026-09-23")
    await r.settle()
    assert r.left == {} and fake_ha.state("light.d1") == "on"


async def test_the_night_only_moves_forwards(fake_ha):
    r = await _marked(fake_ha, night="2026-09-23")
    fake_ha.calls.clear()
    r.apply(ON, night="2026-09-22")  # an earlier night: nothing changes
    await r.settle()
    assert "light.d1" in r.left and r.night == "2026-09-23" and not _to(fake_ha, "light.d1")
    r.apply(ON, night="2026-09-23")  # the later night again: still kept
    await r.settle()
    assert "light.d1" in r.left and r.night == "2026-09-23" and not _to(fake_ha, "light.d1")
    r.apply(ON, night="2026-09-24")
    await r.settle()
    assert r.left == {} and r.night == "2026-09-24" and fake_ha.state("light.d1") == "on"


async def test_a_restart_in_a_dry_run_leaves_no_door_light_for_the_night(fake_ha):
    r = _runner(fake_ha)
    r.apply(ON, night=N)
    await r.settle()
    saved = r.dump()
    r.shutdown()
    fake_ha.set("light.d1", "off")  # away from its level, with no report
    r2 = _runner(fake_ha)
    r2.dry = True
    r2.load(saved)
    r2.resume()
    assert r2.left == {} and not r2.by_hand and not _said(r2, "found changed")


async def test_a_door_light_changed_in_a_dry_run_is_by_hand_until_the_next_look(fake_ha):
    r = _runner(fake_ha)
    r.dry = True
    r.running = True
    r.apply(ON, night=N)  # nothing is sent: the lamps stay off
    await r.settle()
    old, new = fake_ha.set("light.d1", "on", **fake_ha.lamps["light.d1"], brightness=128)
    assert r.on_state("light.d1", old, new) == "by_hand"
    assert r.by_hand == {"light.d1"} and r.left == {}
    assert _said(r, "light.d1") == ["light.d1 was changed by hand (Cadence would have it 100%, it reports 50%): left as it is until the next look"]
    await fake_ha.fire("switch.d2", "unavailable")
    await fake_ha.fire("switch.d2", "on", friendly_name="switch.d2")  # back: as any lamp, its level (only said, dry)
    assert "switch.d2" not in r.left and "switch.d2" not in r.by_hand
    r.apply({"light.p": ON["light.p"]}, night=N)  # the next look, still dry, takes light.d1 back
    await r.settle()
    assert not r.by_hand and r.left == {}
    old, new = fake_ha.set("light.d1", "off")  # a lamp the look gives no level: nobody's business, as before
    assert r.on_state("light.d1", old, new) is None and not r.by_hand and r.left == {}


async def test_a_mark_made_live_survives_a_look_in_a_dry_run(fake_ha):
    r = await _marked(fake_ha)
    r.dry = True
    r.apply(ON, night=N)
    await r.settle()
    assert r.left == {"light.d1": ON["light.d1"]} and "light.d1" in r.by_hand
    r.dry = False
    fake_ha.calls.clear()
    r.apply(ON, night=N)
    await r.settle()
    assert not _to(fake_ha, "light.d1") and fake_ha.state("light.d1") == "off"


async def test_end_night_forgets_the_marks(fake_ha):
    r = await _marked(fake_ha)
    changes: list[int] = []
    r.on_change = lambda: changes.append(1)
    fake_ha.calls.clear()
    r.end_night()
    assert r.left == {} and "light.d1" not in r.by_hand and changes
    assert not fake_ha.calls  # nothing is sent until the next look
    r.apply(ON, night=N)
    await r.settle()
    assert _to(fake_ha, "light.d1") and fake_ha.state("light.d1") == "on"


async def test_a_door_light_switched_back_is_no_longer_left(fake_ha):
    r = await _marked(fake_ha)
    fake_ha.calls.clear()
    await _on(fake_ha, "light.d1")  # back on at 100%, as the look has it
    assert "light.d1" not in r.left and "light.d1" not in r.by_hand
    assert _said(r, "back where") == ["light.d1 is back where Cadence had it: no longer left alone"]
    await r.settle()
    assert not fake_ha.calls  # sent nothing
    await fake_ha.fire("light.d1", "off")  # and a later change marks it again
    assert "light.d1" in r.left


async def test_switched_back_after_the_look_moved_on_stays_left(fake_ha):
    r = await _marked(fake_ha)
    r.apply(OFF, night=N)
    await r.settle()
    await fake_ha.fire("light.d1", "off")
    await _on(fake_ha, "light.d1")  # at the level it was marked at, but the look now has it off
    await fake_ha.fire("light.d1", "off")
    assert r.left == {"light.d1": ON["light.d1"]} and "light.d1" in r.by_hand
    assert not _said(r, "back where")


async def test_a_door_light_at_its_marked_level_again_without_a_change_of_level_stays_left(fake_ha):
    # A report that does not change the lamp's level (its colour only, here) is not someone putting it back.
    warm = LampTarget(100, LampColour(kelvin=2700))
    r = _runner(fake_ha)
    r.apply({"light.d1": warm}, night=N)
    await r.settle()
    await _on(fake_ha, "light.d1", color_mode="color_temp", color_temp_kelvin=4000)
    assert r.left == {"light.d1": warm}
    await _on(fake_ha, "light.d1", color_mode="color_temp", color_temp_kelvin=2700)  # at its target, same level
    assert r.left == {"light.d1": warm}
    await _on(fake_ha, "light.d1", brightness=128, color_mode="color_temp", color_temp_kelvin=2700)
    await _on(fake_ha, "light.d1", brightness=129, color_mode="color_temp", color_temp_kelvin=2700)  # within the tolerance
    assert "light.d1" in r.left
    await _on(fake_ha, "light.d1", color_mode="color_temp", color_temp_kelvin=2700)  # back up to 100%: a change
    assert "light.d1" not in r.left


async def test_a_door_light_with_no_level_kept_is_never_put_back_by_its_report(fake_ha):
    r = _runner(fake_ha)
    r.apply({"light.p": ON["light.p"]}, night=N)
    await r.settle()
    await _on(fake_ha, "light.d1")
    assert r.left == {"light.d1": None}
    r.apply(ON, night=N)
    await r.settle()
    await fake_ha.fire("light.d1", "off")
    await _on(fake_ha, "light.d1")
    assert r.left == {"light.d1": None}


async def test_put_back_never_takes_a_left_lamp(fake_ha):
    r = await _marked(fake_ha)
    await fake_ha.fire("light.p", "off")
    assert r.by_hand == {"light.d1", "light.p"}
    fake_ha.calls.clear()
    assert await r.put_back(["light.d1", "light.p"]) == {"light.p"}
    await r.settle()
    assert not _to(fake_ha, "light.d1") and fake_ha.state("light.d1") == "off"
    assert "light.d1" in r.left and r.by_hand == {"light.d1"}


async def test_restore_leaves_a_left_lamp(fake_ha):
    r = await _marked(fake_ha)
    r.apply(OFF)
    await r.settle()
    fake_ha.calls.clear()
    r.restore({"light.d1": LampLevel(brightness=100), "light.p": LampLevel(brightness=100)}, set())
    await r.settle()
    assert _to(fake_ha, "light.p") and not _to(fake_ha, "light.d1")
    assert fake_ha.state("light.d1") == "off" and "light.d1" in r.left and "light.d1" in r.by_hand


async def test_the_marks_and_the_night_survive_a_restart(fake_ha):
    r = await _marked(fake_ha)
    saved = r.dump()
    assert saved["left"] == {"light.d1": {"brightness": 100, "colour": None}} and saved["night"] == N
    r.shutdown()
    r2 = _runner(fake_ha)
    r2.load(saved)
    assert r2.left == r.left and r2.night == N and "light.d1" in r2.by_hand
    r2.apply(ON, night=N)
    await r2.settle()
    assert fake_ha.state("light.d1") == "off" and "light.d1" in r2.left
    r2.apply(ON, night="2026-09-23")
    await r2.settle()
    assert fake_ha.state("light.d1") == "on" and r2.left == {}


async def test_a_mark_with_no_level_survives_a_restart(fake_ha):
    r = _runner(fake_ha)
    r.apply({"light.p": ON["light.p"]}, night=N)
    await r.settle()
    await _on(fake_ha, "light.d1")
    saved = r.dump()
    assert saved["left"] == {"light.d1": None}
    r.shutdown()
    r2 = _runner(fake_ha)
    r2.load(saved)
    assert r2.left == {"light.d1": None} and "light.d1" in r2.by_hand


async def test_with_no_lamp_left_alone_the_record_is_as_before(fake_ha):
    r = await _marked(fake_ha)
    r.end_night()
    assert set(r.dump()) == {"targets", "by_hand", "fade"}


async def test_a_record_from_before_loads(fake_ha):
    r = _runner(fake_ha)
    r.load({"targets": {"light.p": {"brightness": 100, "colour": None}}, "by_hand": ["light.p"], "fade": None})
    assert r.left == {} and r.night is None and r.by_hand == {"light.p"}
    assert r.targets == {"light.p": LampTarget(100, None)}


async def test_a_record_naming_a_lamp_no_longer_left_alone_loads_without_it(fake_ha):
    r = await _marked(fake_ha)
    saved = r.dump()
    r.shutdown()
    r2 = _runner(fake_ha)
    r2.group_list[0].leave_alone = False
    r2.load(saved)
    assert r2.left == {} and r2.night == N


async def test_a_lamp_whose_group_lost_the_flag_is_taken_back(fake_ha):
    r = await _marked(fake_ha)
    r.group_list[0].leave_alone = False
    fake_ha.calls.clear()
    r.apply(ON, night=N)
    await r.settle()
    assert _to(fake_ha, "light.d1") and fake_ha.state("light.d1") == "on" and r.left == {} and not r.by_hand


async def test_a_left_lamp_is_not_owed_nor_faded(fake_ha):
    now = [1000.0]
    r = await _marked(fake_ha)
    r.clock = lambda: now[0]
    fake_ha.set("light.d1", "unavailable")
    r.apply(ON, night=N)
    await r.settle()
    assert "light.d1" not in r.owed
    fake_ha.set("light.d1", "off")
    fake_ha.set("light.p", "off")
    fake_ha.calls.clear()
    assert r.apply(ON, 120, night=N) is True
    assert "light.d1" not in r.fade.starts and "light.p" in r.fade.starts
    now[0] = 1060.0
    await r.step(now[0])
    now[0] = 1120.0
    await r.step(now[0])  # lands
    await r.settle()
    assert not _to(fake_ha, "light.d1") and fake_ha.state("light.d1") == "off"


async def test_a_door_light_back_as_it_went_gets_its_level(fake_ha):
    r = _runner(fake_ha)
    r.running = True
    r.apply(ON, night=N)
    await r.settle()
    await fake_ha.fire("light.d1", "unavailable")
    r.apply(OFF, night=N)
    await r.settle()
    assert "light.d1" in r.owed
    fake_ha.calls.clear()
    await _on(fake_ha, "light.d1")  # back as it was last seen: on at 100%
    await r.settle()
    assert ("light", "turn_off", {"entity_id": ["light.d1"]}, None) in fake_ha.calls
    assert fake_ha.state("light.d1") == "off" and "light.d1" not in r.left and not r.by_hand and not r.owed


async def test_a_door_light_back_as_it_went_while_the_look_is_not_run_is_neither_sent_nor_marked(fake_ha):
    # Back as it was last seen: nobody changed it, so it is not left alone; with Cadence not running the look (a hold),
    # nothing is sent, as for any lamp, and the next look sends it its level.
    r = _runner(fake_ha)
    r.running = True
    r.apply(ON, night=N)
    await r.settle()
    await fake_ha.fire("light.d1", "unavailable")
    r.running = False
    fake_ha.calls.clear()
    await _on(fake_ha, "light.d1")
    await r.settle()
    assert not fake_ha.calls and "light.d1" not in r.left and "light.d1" not in r.by_hand


async def test_a_door_light_back_changed_is_left(fake_ha):
    r = _runner(fake_ha)
    r.running = True
    r.apply(ON, night=N)
    await r.settle()
    await fake_ha.fire("light.d1", "unavailable")
    fake_ha.calls.clear()
    old, new = fake_ha.set("light.d1", "off")
    assert r.on_state("light.d1", old, new) == "left"
    await r.settle()
    assert not fake_ha.calls and r.left == {"light.d1": ON["light.d1"]} and "light.d1" in r.by_hand
    assert _said(r, "light.d1") == ["light.d1 was changed by hand (Cadence sent 100%, it reports off): left alone until the night ends"]


async def test_a_door_light_back_dimmed_is_left(fake_ha):
    r = _runner(fake_ha)
    r.running = True
    r.apply(ON, night=N)
    await r.settle()
    await fake_ha.fire("light.d1", "unavailable")
    await _on(fake_ha, "light.d1", brightness=128)
    await r.settle()
    assert "light.d1" in r.left and fake_ha.attr("light.d1", "brightness") == 128


async def test_a_door_light_back_where_the_look_has_it_is_not_marked(fake_ha):
    # Changed while away (last seen off), but back at its level: nothing to leave alone, and nothing is sent.
    r = _runner(fake_ha)
    r.running = True
    r.apply(OFF, night=N)
    await r.settle()
    await fake_ha.fire("light.d1", "unavailable")
    r.apply(ON, night=N)
    await r.settle()
    fake_ha.calls.clear()
    await _on(fake_ha, "light.d1")
    await r.settle()
    assert "light.d1" not in r.left and not r.by_hand and "light.d1" not in r.owed and not fake_ha.calls


async def test_a_left_door_light_back_as_it_went_stays_left(fake_ha):
    r = await _marked(fake_ha)
    await fake_ha.fire("light.d1", "unavailable")
    fake_ha.calls.clear()
    await fake_ha.fire("light.d1", "off")  # back as it was: off, as the guest left it
    await r.settle()
    assert not fake_ha.calls and "light.d1" in r.left


async def test_a_door_light_back_with_nothing_remembered_is_left(fake_ha):
    r = _runner(fake_ha)
    r.apply(ON, night=N)
    await r.settle()
    saved = r.dump()
    r.shutdown()
    fake_ha.set("light.d1", "unavailable")
    r2 = _runner(fake_ha)
    r2.load(saved)
    r2.running = True
    r2.resume()
    assert not r2.left  # unreachable: nothing found changed
    fake_ha.calls.clear()
    await fake_ha.fire("light.d1", "off")
    await r2.settle()
    assert r2.left == {"light.d1": ON["light.d1"]} and not fake_ha.calls


async def test_a_door_light_back_just_after_a_restart_gets_no_grace(fake_ha):
    r = _runner(fake_ha)
    r.running = True
    r.apply(OFF, night=N)
    await r.settle()
    r.resume()  # within RESUME_GRACE_S from here
    for eid in ("light.d1", "light.p"):
        await fake_ha.fire(eid, "unavailable")
    fake_ha.calls.clear()
    await _on(fake_ha, "light.d1")
    await _on(fake_ha, "light.p")
    await r.settle()
    assert r.left == {"light.d1": OFF["light.d1"]} and r.by_hand == {"light.d1"}  # light.p: reports what it was
    assert not fake_ha.calls


async def test_a_door_light_found_changed_after_a_restart_is_left(fake_ha):
    r = _runner(fake_ha)
    r.apply(ON, night=N)
    await r.settle()
    saved = r.dump()
    r.shutdown()
    fake_ha.set("light.d1", "off")  # while Cadence was away: no report
    fake_ha.set("light.p", "off")
    r2 = _runner(fake_ha)
    r2.load(saved)
    r2.resume()
    assert r2.left == {"light.d1": ON["light.d1"]} and r2.by_hand == {"light.d1"}  # light.p: taken by the next look
    assert _said(r2, "found changed") == ["light.d1 was found changed after Cadence was away: left alone until the night ends"]
    fake_ha.calls.clear()
    r2.apply(ON, night=N)
    await r2.settle()
    assert not _to(fake_ha, "light.d1") and _to(fake_ha, "light.p") and fake_ha.state("light.d1") == "off"


async def test_resume_remembers_where_a_door_light_was_seen(fake_ha):
    # After a reconnect, the level read from Home Assistant is what a lamp that then drops out is compared with.
    r = _runner(fake_ha)
    r.running = True
    r.apply(ON, night=N)
    await r.settle()
    saved = r.dump()
    r.shutdown()
    r2 = _runner(fake_ha)
    r2.load(saved)
    r2.running = True
    r2.resume()
    assert not r2.left
    fake_ha.set("light.d1", "unavailable")  # (no report: its going is not heard)
    fake_ha.calls.clear()
    await _on(fake_ha, "light.d1")  # back as it was seen at the resume
    await r2.settle()
    assert "light.d1" not in r2.left and _to(fake_ha, "light.d1")


async def test_resume_leaves_a_door_light_that_is_mid_fade(fake_ha):
    # A real restart: a new runner, with nothing seen, takes the saved fade back. The lamp is between its start and its
    # target because the fade put it there, not because someone changed it.
    now = [1000.0]
    r = _runner(fake_ha)
    r.clock = lambda: now[0]
    assert r.apply(ON, 120, night=N) is True
    now[0] = 1060.0
    await r.step(now[0])
    await r.settle()
    assert 0 < fake_ha.attr("light.d1", "brightness") < 255  # between its start and its target
    saved = r.dump()
    r.shutdown()
    r2 = _runner(fake_ha)
    r2.clock = lambda: now[0]
    r2.load(saved)
    assert r2.fade is not None and "light.d1" in r2.fade.starts and not r2._seen
    r2.resume()
    assert r2.left == {} and not r2.by_hand and not _said(r2, "found changed")
    r2.stop_all()
    await r2.settle()


async def test_resume_leaves_a_door_light_its_check_still_waits_on(fake_ha, slow_checks):
    r = _runner(fake_ha)
    fake_ha.deaf = {"light.d1"}
    r.apply(ON, night=N)
    await asyncio.sleep(0.05)  # the burst has gone out; its check still waits on light.d1
    r.resume()  # a reconnect
    assert r.left == {} and not r.by_hand
    fake_ha.deaf = set()
    await r.settle()
    assert fake_ha.state("light.d1") == "on"  # the check re-sent it


async def test_a_door_light_the_look_does_not_name_is_left_once_switched(fake_ha):
    fake_ha.lamp("light.d1", "on", brightness=255)
    r = _runner(fake_ha)
    r.apply({"light.p": ON["light.p"]}, night=N)
    await r.settle()
    await _on(fake_ha, "light.d1", brightness=128)  # a brightness-only change does not mark
    assert not r.left and not r.by_hand
    old, new = fake_ha.set("light.d1", "off")
    assert r.on_state("light.d1", old, new) == "left"
    assert r.left == {"light.d1": None} and "light.d1" in r.by_hand
    assert _said(r, "light.d1") == ["light.d1 was switched off by hand: left alone until the night ends"]
    fake_ha.calls.clear()
    r.apply(ON, night=N)
    await r.settle()
    assert not _to(fake_ha, "light.d1") and fake_ha.state("light.d1") == "off"


async def test_a_door_light_the_look_does_not_name_back_switched_is_left(fake_ha):
    r = _runner(fake_ha)
    r.apply({"light.p": ON["light.p"]}, night=N)
    await r.settle()
    await fake_ha.fire("light.d1", "off")  # seen off (reported again: no change)
    assert not r.left
    await fake_ha.fire("light.d1", "unavailable")
    await _on(fake_ha, "light.d1")
    assert r.left == {"light.d1": None}
    assert _said(r, "light.d1") == ["light.d1 was switched on by hand: left alone until the night ends"]


async def test_a_door_light_the_look_does_not_name_back_as_it_went_is_not_marked(fake_ha):
    r = _runner(fake_ha)
    r.apply({"light.p": ON["light.p"]}, night=N)
    await r.settle()
    await _on(fake_ha, "light.d1", brightness=200)  # (marked: switched on by hand) ...
    r.end_night()  # ... and forgotten, but seen on
    await fake_ha.fire("light.d1", "unavailable")
    await _on(fake_ha, "light.d1", brightness=100)  # on again: a brightness alone is nobody's business
    assert not r.left and not r.by_hand


async def test_a_door_light_the_look_does_not_name_back_with_nothing_remembered_is_left(fake_ha):
    # Not seen since the start: whether it was changed is not known, so it is left as it is.
    r = _runner(fake_ha)
    r.apply({"light.p": ON["light.p"]}, night=N)
    await r.settle()
    fake_ha.set("light.d1", "unavailable")  # (no report)
    await fake_ha.fire("light.d1", "off")
    assert r.left == {"light.d1": None}


async def test_a_switch_door_light_switched_during_a_fade_that_has_not_reached_it_is_left(fake_ha):
    fake_ha.switch("switch.d2", "on")
    fake_ha.lamp("light.d1", "on", brightness=255)
    now = [1000.0]
    r = _runner(fake_ha)
    r.clock = lambda: now[0]
    assert r.apply(OFF, 120, night=N) is True
    ends = r.fade.ends
    now[0] = 1030.0
    await r.step(now[0])
    await r.settle()
    assert fake_ha.state("switch.d2") == "on"  # a switch going off switches when the fade lands
    await fake_ha.fire("switch.d2", "off", friendly_name="switch.d2")
    await fake_ha.fire("switch.d2", "on", friendly_name="switch.d2")
    assert r.left == {"switch.d2": OFF["switch.d2"]} and "switch.d2" in r.fade.dropped
    said = "switch.d2 was changed by hand (Cadence sent on, it reports off): left alone until the night ends"  # where the fade has it
    assert _said(r, "switch.d2") == [said]
    now[0] = ends
    await r.step(now[0])
    await r.settle()
    assert fake_ha.state("switch.d2") == "on" and not [c for c in fake_ha.calls if c[0] == "switch"]


async def test_a_report_of_a_door_light_the_fade_has_not_reached_that_does_not_switch_it_does_not_mark(fake_ha):
    fake_ha.switch("switch.d2", "on")
    now = [1000.0]
    r = _runner(fake_ha)
    r.clock = lambda: now[0]
    assert r.apply(OFF, 120, night=N) is True
    await fake_ha.fire("switch.d2", "on", friendly_name="switch.d2")  # reported again, still on
    assert not r.left and not r.by_hand
    r.stop_all()
    await r.settle()


async def test_a_late_report_of_a_door_light_the_fade_had_reached_before_a_reconnect_does_not_mark_it(fake_ha):
    # After a reconnect the fade sends each lamp afresh; until then a lamp it had already taken on from off reports on
    # against a start of off. Only a report that switches it is someone's doing.
    now = [1000.0]
    r = _runner(fake_ha)
    r.clock = lambda: now[0]
    assert r.apply(ON, 120, night=N) is True
    now[0] = 1060.0
    await r.step(now[0])
    await r.settle()
    assert fake_ha.state("light.d1") == "on"
    r.resume()
    await _on(fake_ha, "light.d1", brightness=140)
    assert not r.left and not r.by_hand
    r.stop_all()
    await r.settle()


async def test_a_door_light_changed_mid_fade_is_left(fake_ha):
    now = [1000.0]
    r = _runner(fake_ha)
    r.clock = lambda: now[0]
    r.judges_by_hand = lambda: True
    assert r.apply(ON, 120, night=N) is True
    now[0] = 1060.0
    await r.step(now[0])
    await r.settle()
    old, new = fake_ha.set("light.d1", "off")
    assert r.on_state("light.d1", old, new) == "left"
    assert r.left == {"light.d1": ON["light.d1"]} and "light.d1" in r.fade.dropped
    assert _said(r, "light.d1") and "left alone until the night ends" in _said(r, "light.d1")[0]
    now[0] = r.fade.ends
    await r.step(now[0])
    await r.settle()
    assert fake_ha.state("light.d1") == "off"


async def test_a_door_light_back_changed_mid_fade_leaves_the_fade(fake_ha):
    now = [1000.0]
    r = _runner(fake_ha)
    r.clock = lambda: now[0]
    r.running = True
    assert r.apply(ON, 120, night=N) is True
    now[0] = 1060.0
    await r.step(now[0])
    await r.settle()
    await fake_ha.fire("light.d1", "unavailable")
    fake_ha.calls.clear()
    await fake_ha.fire("light.d1", "off")  # last seen part-way on
    await r.settle()
    assert "light.d1" in r.left and "light.d1" in r.fade.dropped and not _to(fake_ha, "light.d1")
    now[0] = r.fade.ends
    await r.step(now[0])
    await r.settle()
    assert fake_ha.state("light.d1") == "off"


async def test_a_door_light_back_mid_fade_at_its_target_is_left_where_it_is_unmarked(fake_ha):
    # Changed while away (last seen part-way), but back at its target: not left alone, and not pulled back to the line.
    now = [1000.0]
    r = _runner(fake_ha)
    r.clock = lambda: now[0]
    r.running = True
    assert r.apply(ON, 120, night=N) is True
    now[0] = 1060.0
    await r.step(now[0])
    await r.settle()
    await fake_ha.fire("light.d1", "unavailable")
    fake_ha.calls.clear()
    await _on(fake_ha, "light.d1")  # 100%: the look's target
    now[0] = 1080.0
    await r.step(now[0])
    await r.settle()
    assert "light.d1" not in r.left and not r.by_hand and "light.d1" in r.fade.dropped
    assert not _to(fake_ha, "light.d1") and fake_ha.attr("light.d1", "brightness") == 255
    await fake_ha.fire("light.d1", "off")  # a later change is still someone's
    assert "light.d1" in r.left
    r.stop_all()
    await r.settle()


async def test_an_activated_scene_leaves_its_door_lights_for_the_night(fake_ha):
    r = _runner(fake_ha)
    r.apply(ON, night=N)
    await r.settle()
    r.activated({"light.d1": LampTarget(30, None)})
    assert r.left == {"light.d1": ON["light.d1"]} and "light.d1" in r.by_hand
    r.try_now({"switch.d2": LampTarget(0, None)})
    await r.settle()
    assert "switch.d2" in r.by_hand and "switch.d2" not in r.left
    r.apply(ON, night=N)
    await r.settle()
    assert r.by_hand == {"light.d1"} and fake_ha.state("switch.d2") == "on"


async def test_an_ordinary_lamp_comes_back_as_before(fake_ha, monkeypatch):
    r = _runner(fake_ha)
    r.running = True
    # back against an on target: its level, as a burst of one
    r.apply(ON, night=N)
    await r.settle()
    await fake_ha.fire("light.p", "unavailable")
    await fake_ha.fire("light.p", "off")
    await r.settle()
    assert fake_ha.state("light.p") == "on" and not r.by_hand and len(_to(fake_ha, "light.p")) == 2
    # unreachable at the burst: owed, and sent when it comes back
    fake_ha.set("light.p", "unavailable")
    r.apply(ON, night=N)
    await r.settle()
    assert "light.p" in r.owed
    await fake_ha.fire("light.p", "off")
    await r.settle()
    assert fake_ha.state("light.p") == "on" and "light.p" not in r.owed
    # back on against an off target, long after a start-up: someone asked for that light
    monkeypatch.setattr(lamp_runner, "RESUME_GRACE_S", 0.0)
    r.apply(OFF, night=N)
    await r.settle()
    await fake_ha.fire("light.p", "unavailable")
    n = len(fake_ha.calls)
    await _on(fake_ha, "light.p")
    await r.settle()
    assert fake_ha.state("light.p") == "on" and "light.p" in r.by_hand and "light.p" not in r.left
    assert len(fake_ha.calls) == n
    assert not r._seen.keys() - {"light.d1", "switch.d2"}  # nothing remembered for an ordinary lamp


async def test_a_try_sends_to_a_left_lamp_and_leaves_it_marked(fake_ha):
    r = await _marked(fake_ha)
    fake_ha.calls.clear()
    r.try_now({"light.d1": LampTarget(50, None)})
    await r.settle()
    assert ("light", "turn_on", {"entity_id": ["light.d1"]}, {"brightness_pct": 50}) in fake_ha.calls
    assert "light.d1" in r.left and "light.d1" in r.by_hand
    assert r.preview({"light.d1": LampTarget(70, None)}) == {"light.d1"}
    await r.settle()
    assert ("light", "turn_on", {"entity_id": ["light.d1"]}, {"brightness_pct": 70}) in fake_ha.calls
    assert r.left == {"light.d1": ON["light.d1"]}
    fake_ha.calls.clear()
    r.apply(ON, night=N)
    await r.settle()
    assert not _to(fake_ha, "light.d1")


async def test_a_switch_door_light_is_left_too(fake_ha):
    r = _runner(fake_ha)
    r.apply(ON, night=N)
    await r.settle()
    assert fake_ha.state("switch.d2") == "on"
    old, new = fake_ha.set("switch.d2", "off", friendly_name="switch.d2")
    assert r.on_state("switch.d2", old, new) == "left"
    assert r.left == {"switch.d2": ON["switch.d2"]}
    assert _said(r, "switch.d2") == ["switch.d2 was changed by hand (Cadence sent on, it reports off): left alone until the night ends"]
    fake_ha.calls.clear()
    r.apply(ON, night=N)
    await r.settle()
    assert not _to(fake_ha, "switch.d2") and fake_ha.state("switch.d2") == "off"
    r.apply(ON, night="2026-09-23")
    await r.settle()
    assert ("switch", "turn_on", {"entity_id": ["switch.d2"]}, None) in fake_ha.calls and fake_ha.state("switch.d2") == "on"


async def test_a_site_with_no_left_alone_group_marks_nothing_new(fake_ha):
    r = _runner(fake_ha)
    r.group_list[0].leave_alone = False
    r.running = True
    r.apply(ON, night=N)
    await r.settle()
    old, new = fake_ha.set("light.d1", "off")
    assert r.on_state("light.d1", old, new) == "by_hand"
    fake_ha.set("light.p", "off")
    r.resume()
    assert r.left == {} and r._seen == {} and r.by_hand == {"light.d1"}


# ------------------------------------------------------------------ review, round 1

GOOD = {
    "targets": {"light.d1": {"brightness": 100, "colour": None}, "light.p": {"brightness": 100, "colour": None}},
    "by_hand": ["light.d1", "light.p"],
}
FADE = {"started": 1000.0, "seconds": 120.0, "starts": {"light.p": {"brightness": 0}}}


@pytest.mark.parametrize("bad", [{"light.d1": {"brightness": "x"}}, ["light.d1"], {"light.d1": "oops"}])
async def test_a_damaged_left_record_costs_only_its_own_entries(fake_ha, bad):
    r = _runner(fake_ha)
    r.load({**GOOD, "fade": FADE, "left": bad, "night": N})
    assert r.targets == {"light.d1": LampTarget(100, None), "light.p": LampTarget(100, None)}
    assert r.by_hand == {"light.d1", "light.p"}  # light.d1 was saved changed by hand: so it stays, until the next look
    assert r.left == {} and r.night == N and r.fade is not None and set(r.fade.starts) == {"light.p"}


async def test_a_damaged_left_entry_leaves_the_good_ones(fake_ha):
    r = _runner(fake_ha)
    left = {"light.d1": {"brightness": "x"}, "switch.d2": {"brightness": 100, "colour": None}}
    r.load({**GOOD, "fade": None, "left": left, "night": 20260922})  # and a night that is not a date
    assert r.left == {"switch.d2": LampTarget(100, None)} and r.night is None
    assert r.by_hand == {"light.d1", "light.p", "switch.d2"} and len(r.targets) == 2


async def test_a_preview_through_the_kept_level_does_not_end_a_mark(fake_ha):
    r = await _marked(fake_ha)
    assert r.preview({"light.d1": LampTarget(100, None)}) == {"light.d1"}  # the look's level, as the slider passes it
    await r.settle()
    assert fake_ha.attr("light.d1", "brightness") == 255
    assert r.left == {"light.d1": ON["light.d1"]} and "light.d1" in r.by_hand and not _said(r, "back where")
    r.preview({"light.d1": LampTarget(0, None)})  # and back down
    await r.settle()
    fake_ha.calls.clear()
    r.apply(ON, night=N)
    await r.settle()
    assert not _to(fake_ha, "light.d1") and fake_ha.state("light.d1") == "off"


async def test_a_try_does_not_end_a_mark_even_after_its_check(fake_ha):
    r = await _marked(fake_ha)
    r.try_now({"light.d1": LampTarget(30, None)})
    await r.settle()  # the Try's check has ended
    await _on(fake_ha, "light.d1")  # later, at the kept level: a change of level, outside any check
    assert "light.d1" in r.left and not _said(r, "back where")


async def test_an_activated_scene_does_not_end_a_mark_after_its_check(fake_ha):
    r = _runner(fake_ha)
    r.apply(ON, night=N)
    await r.settle()
    r.activated({"light.d1": LampTarget(30, None)})
    await r.settle()  # its check has sent light.d1 the scene's level, and ended
    assert fake_ha.attr("light.d1", "brightness") == 76
    await _on(fake_ha, "light.d1")
    assert r.left == {"light.d1": ON["light.d1"]} and not _said(r, "back where")


async def test_the_note_of_a_send_goes_with_the_mark(fake_ha):
    r = await _marked(fake_ha)
    r.preview({"light.d1": LampTarget(0, None)})
    await r.settle()
    r.end_night()
    await fake_ha.fire("light.d1", "off")  # marked again, with no send since
    await _on(fake_ha, "light.d1")
    assert "light.d1" not in r.left and len(_said(r, "back where")) == 1
    await fake_ha.fire("light.d1", "off")
    r.preview({"light.d1": LampTarget(0, None)})
    await r.settle()
    r.apply(ON, night="2026-09-23")  # a later night: the marks and the note go
    await r.settle()
    await fake_ha.fire("light.d1", "off")
    await _on(fake_ha, "light.d1")
    assert "light.d1" not in r.left and len(_said(r, "back where")) == 2


async def test_a_door_light_owed_and_back_as_it_went_while_away_gets_its_level_at_the_reconnect(fake_ha):
    r = _runner(fake_ha)
    r.running = True
    r.apply(ON, night=N)
    await r.settle()
    await fake_ha.fire("light.d1", "unavailable")  # last seen on, at 100%
    r.apply(OFF, night=N)
    await r.settle()
    assert "light.d1" in r.owed
    fake_ha.set("light.d1", "on", **fake_ha.lamps["light.d1"], brightness=255)  # back while Home Assistant was away: no report
    fake_ha.calls.clear()
    r.resume()
    await r.settle()
    assert ("light", "turn_off", {"entity_id": ["light.d1"]}, None) in fake_ha.calls and fake_ha.state("light.d1") == "off"
    assert "light.d1" not in r.left and not r.by_hand and not r.owed


async def test_a_door_light_back_as_it_went_while_away_and_the_look_not_run_stays_owed(fake_ha):
    r = _runner(fake_ha)
    r.running = True
    r.apply(ON, night=N)
    await r.settle()
    await fake_ha.fire("light.d1", "unavailable")
    r.apply(OFF, night=N)
    await r.settle()
    fake_ha.set("light.d1", "on", **fake_ha.lamps["light.d1"], brightness=255)
    r.running = False
    fake_ha.calls.clear()
    r.resume()
    await r.settle()
    assert not fake_ha.calls and "light.d1" in r.owed and not r.left and not r.by_hand


async def test_a_door_light_owed_and_back_after_a_restart_is_left(fake_ha):
    r = _runner(fake_ha)
    r.running = True
    r.apply(ON, night=N)
    await r.settle()
    await fake_ha.fire("light.d1", "unavailable")
    r.apply(OFF, night=N)
    await r.settle()
    saved = r.dump()
    r.shutdown()
    fake_ha.set("light.d1", "on", **fake_ha.lamps["light.d1"], brightness=255)
    r2 = _runner(fake_ha)
    r2.load(saved)
    r2.running = True
    fake_ha.calls.clear()
    r2.resume()  # nothing remembered: whether it was changed is not known
    await r2.settle()
    assert r2.left == {"light.d1": OFF["light.d1"]} and not fake_ha.calls


async def test_end_night_with_nothing_left_changes_nothing(fake_ha):
    r = _runner(fake_ha)
    changes: list[int] = []
    r.on_change = lambda: changes.append(1)
    r.end_night()
    assert not changes


async def test_a_night_that_is_not_a_date_is_none(fake_ha):
    for bad in ("later", "2026-9-22", "20260922", "2026-09-22T09:00", "9999-99-99", ""):
        r = _runner(fake_ha)
        r.load({**GOOD, "fade": None, "left": {"switch.d2": {"brightness": 100, "colour": None}}, "night": bad})
        assert r.night is None and r.left == {"switch.d2": LampTarget(100, None)}, bad
    r = _runner(fake_ha)
    r.load({**GOOD, "fade": None, "left": {}, "night": N})
    assert r.night == N


# ----------------------------------------------------------------------------- in the engine
SUNNY_AM, LATER_SAME_DAY = NINE, datetime(2026, 9, 22, 13, 30, tzinfo=TZ)
NEXT_DAY_FIRST = datetime(2026, 9, 23, 0, 30, tzinfo=TZ)


def _door(engine, fake_ha, leave_alone: bool = True) -> None:
    """Group "door" (light.a, left alone) and group "path" (light.b); every scene's lamp scene has both at 40%."""
    _configure(engine, fake_ha)
    for eid in ("light.a", "light.b"):
        fake_ha.lamp(eid)
    lamp_editing.save_lamp_group(engine, LampGroup(id="door", name="Door", entities=["light.a"], leave_alone=leave_alone))
    lamp_editing.save_lamp_group(engine, LampGroup(id="path", name="Path", entities=["light.b"]))
    levels = {"light.a": LampLevel(brightness=40), "light.b": LampLevel(brightness=40)}
    lamp_editing.save_lamp_scene(engine, LampScene(id="evening", name="Evening lamps", tone=LampColour(kelvin=2700), levels=levels))
    for doc in engine.store.list(KIND_SCENE):
        _give(engine, doc["id"], "evening")
    for doc in engine.store.list(KIND_TEMPLATE):
        for ch in doc["chapters"]:
            ch["fade_minutes"] = 0
        engine.store.put(KIND_TEMPLATE, doc["id"], doc)


async def _door_changed(engine, fake_ha) -> None:
    """The look of nine lands, then someone sets light.a to 200 of 255 at its own switch: left alone for the night."""
    _door(engine, fake_ha)
    _freeze(engine, SUNNY_AM)
    await engine.tick()
    await engine.lamps.settle()
    assert fake_ha.attr("light.a", "brightness") == 102 and fake_ha.attr("light.b", "brightness") == 102
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=200, **CT)
    assert set(engine.lamps.left) == {"light.a"}
    fake_ha.calls.clear()


async def _tick_at(engine, when: datetime) -> None:
    _freeze(engine, when)
    await engine.tick()
    await engine.lamps.settle()


def _lamp_calls(fake_ha, eid: str) -> list[tuple]:
    return [c for c in fake_ha.calls if c[0] == "light" and eid in c[2]["entity_id"]]


async def test_the_next_chapter_the_same_day_leaves_the_door_light(engine, fake_ha):
    await _door_changed(engine, fake_ha)
    await _tick_at(engine, LATER_SAME_DAY)
    assert engine.look_on.record["chapter_id"] != "daytime_am"
    assert not _lamp_calls(fake_ha, "light.a") and fake_ha.attr("light.a", "brightness") == 200
    assert set(engine.lamps.left) == {"light.a"}


async def test_the_first_chapter_of_the_next_day_takes_it_back(engine, fake_ha):
    await _door_changed(engine, fake_ha)
    await _tick_at(engine, NEXT_DAY_FIRST)
    assert engine.look_on.record["date"] == "2026-09-23"
    assert _lamp_calls(fake_ha, "light.a") and engine.lamps.left == {}
    assert fake_ha.attr("light.a", "brightness") == 102


async def test_a_look_applied_by_hand_leaves_the_door_light(engine, fake_ha):
    await _door_changed(engine, fake_ha)
    assert await engine.by_request.look("daytime_am", "sunny")
    await engine.lamps.settle()
    assert not _lamp_calls(fake_ha, "light.a") and set(engine.lamps.left) == {"light.a"}
    assert _lamp_calls(fake_ha, "light.b") or fake_ha.attr("light.b", "brightness") == 102


async def test_the_next_look_sends_the_path_light_not_the_door_light(engine, fake_ha):
    await _door_changed(engine, fake_ha)
    await fake_ha.fire("light.b", "on", **fake_ha.lamps["light.b"], brightness=200, **CT)  # an ordinary lamp, changed too
    assert engine.lamps.by_hand == {"light.a", "light.b"} and set(engine.lamps.left) == {"light.a"}
    await _tick_at(engine, LATER_SAME_DAY)
    assert _lamp_calls(fake_ha, "light.b") and not _lamp_calls(fake_ha, "light.a")


async def test_a_put_back_chapter_does_not_put_a_door_light_back(engine, fake_ha, monkeypatch):
    monkeypatch.setattr(hands, "SETTLE_S", 0.03)
    monkeypatch.setattr(hands, "BLIND_S", 0)
    monkeypatch.setattr(put_back, "STILL_S", 0.25)
    monkeypatch.setattr(put_back, "STILL_MAX_S", 3.0)
    _door(engine, fake_ha)
    t = engine.store.get(KIND_TEMPLATE, "standard_day")
    for ch in t["chapters"]:
        if ch["id"] == "daytime_am":
            ch["on_hand_change"] = "put_back"
    engine.store.put(KIND_TEMPLATE, "standard_day", t)
    await _tick_at(engine, SUNNY_AM)
    fake_ha.calls.clear()
    await fake_ha.fire("light.a", "off", **fake_ha.lamps["light.a"])  # at its own switch
    await fake_ha.fire("light.b", "off", **fake_ha.lamps["light.b"])
    assert set(engine.lamps.left) == {"light.a"}
    await asyncio.sleep(0.03 + 0.07 + 0.25 + 0.12)  # judged, still, and put back
    await engine.lamps.settle()
    assert not _lamp_calls(fake_ha, "light.a") and fake_ha.state("light.a") == "off"
    assert _lamp_calls(fake_ha, "light.b") and fake_ha.state("light.b") == "on"  # the path light is put back
    said = [e["message"] for e in engine.store.recent_log()]
    assert any("light.a" in m and "left alone until the night ends" in m for m in said)
    for task in [t for t in engine.put_back.tasks if not t.done()]:
        task.cancel()


async def test_the_live_rows_say_which_lamps_are_left(engine, fake_ha):
    await _door_changed(engine, fake_ha)
    rows = {r["entity_id"]: r for r in lamp_editing.lamps_live(engine)}
    assert (rows["light.a"]["left_alone"], rows["light.a"]["leave_alone"]) == (True, True)
    assert (rows["light.b"]["left_alone"], rows["light.b"]["leave_alone"]) == (False, False)


async def test_a_restart_in_the_night_keeps_the_door_light_left(engine, fake_ha, store, tmp_path):
    await _door_changed(engine, fake_ha)
    second = make_engine(store, fake_ha, tmp_path)
    assert set(second.lamps.left) == {"light.a"} and second.lamps.night == "2026-09-22"
    _freeze(second, LATER_SAME_DAY)
    fake_ha.calls.clear()
    await second.tick()
    await second.lamps.settle()
    assert not _lamp_calls(fake_ha, "light.a") and set(second.lamps.left) == {"light.a"}
    second.lamps.stop_all()
    await second.lamps.settle()


async def test_a_restart_with_no_marks_still_knows_its_night(engine, fake_ha, store, tmp_path):
    _door(engine, fake_ha)
    await _tick_at(engine, SUNNY_AM)
    assert engine.lamps.left == {} and "night" not in (store.get(KIND_RUNTIME, "state") or {}).get("lamps", {})
    second = make_engine(store, fake_ha, tmp_path)
    assert second.lamps.night == second.look_on.record["date"] == "2026-09-22"
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=200, **CT)
    assert set(second.lamps.left) == {"light.a"}
    _freeze(second, LATER_SAME_DAY)
    fake_ha.calls.clear()
    await second.tick()
    await second.lamps.settle()
    assert not _lamp_calls(fake_ha, "light.a")  # a look of that night leaves it
    _freeze(second, NEXT_DAY_FIRST)
    await second.tick()
    await second.lamps.settle()
    assert _lamp_calls(fake_ha, "light.a") and second.lamps.left == {}  # and one of the next takes it
    second.lamps.stop_all()
    await second.lamps.settle()
    engine.lamps.stop_all()


async def test_a_switch_that_joins_a_group_is_watched_at_once(engine, fake_ha):
    _door(engine, fake_ha)
    await _tick_at(engine, SUNNY_AM)
    fake_ha.switch("switch.s")
    assert "switch.s" not in engine.hands._switches
    lamp_editing.save_lamp_group(engine, LampGroup(id="plug", name="Plug", entities=["switch.s"]))
    assert "switch.s" in engine.hands._switches  # without another look
    lamp_editing.delete_lamp_group(engine, "plug")
    assert "switch.s" not in engine.hands._switches


async def test_a_left_lamp_that_is_on_does_not_keep_the_building_from_being_dark(engine, fake_ha):
    now = [1000.0]
    from .test_lamps_presence import _setup  # noqa: PLC0415

    _setup(engine, fake_ha, now, led="off", sensor="on")
    lamp_editing.delete_lamp_group(engine, "lounge")
    lamp_editing.save_lamp_group(engine, LampGroup(id="door", name="Door", entities=["light.a"], leave_alone=True))
    lamp_editing.save_lamp_group(engine, LampGroup(id="path", name="Path", entities=["light.b"]))
    await engine.tick()
    await engine.lamps.settle()
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=200, **CT)  # changed by hand: left
    assert set(engine.lamps.left) == {"light.a"}
    await fake_ha.fire(SENSOR, "off")
    await engine.tick()
    assert engine.only_occupied.off_lamps == {"light.a", "light.b"}  # the off scene has both at 0
    await fake_ha.fire("light.b", "off", **fake_ha.lamps["light.b"])
    await fake_ha.fire(OFF_LED, "on")  # the Lutron side has gone dark; light.a is on, left alone
    assert fake_ha.is_on("light.a") and engine.only_occupied.is_dark(OFF_LED) is True
    engine.lamps.left.clear()  # the same lamp, not left alone: it keeps the building lit
    assert engine.only_occupied.is_dark(OFF_LED) is False
    engine.lamps.stop_all()
    await engine.lamps.settle()


@pytest.mark.parametrize("bad", ["later", ""])
async def test_a_stored_look_date_that_is_not_a_date_seeds_no_night(engine, fake_ha, store, tmp_path, bad):
    await _door_changed(engine, fake_ha)
    rt = store.get(KIND_RUNTIME, "state")
    rt["applied"]["date"] = bad
    rt["lamps"] = {**{k: v for k, v in rt["lamps"].items() if k not in ("left", "night")}, "by_hand": []}  # as saved with no mark
    store.put(KIND_RUNTIME, "state", rt)
    second = make_engine(store, fake_ha, tmp_path)
    assert second.lamps.night is None
    await fake_ha.fire("light.a", "off")
    assert set(second.lamps.left) == {"light.a"}
    await _tick_at(second, LATER_SAME_DAY)  # the first look with a night keeps the marks and gives the runner its night
    assert set(second.lamps.left) == {"light.a"} and second.lamps.night == "2026-09-22"
    fake_ha.calls.clear()
    await _tick_at(second, NEXT_DAY_FIRST)
    assert _lamp_calls(fake_ha, "light.a") and second.lamps.left == {}  # a look of a later night still ends the marks
    second.lamps.stop_all()
    await second.lamps.settle()
    engine.lamps.stop_all()


async def test_a_look_applied_by_hand_after_midnight_does_not_end_last_nights_marks(engine, fake_ha):
    await _door_changed(engine, fake_ha)
    await _tick_at(engine, datetime(2026, 9, 22, 23, 50, tzinfo=TZ))
    await fake_ha.fire("light.a", "off")  # marked on day D, switched off
    fake_ha.calls.clear()
    _freeze(engine, datetime(2026, 9, 23, 6, 0, tzinfo=TZ) - timedelta(hours=5))  # 01:00 on D+1
    assert await engine.by_request.look("breakfast", None)  # a chapter of D+1 that starts at 07:30
    await engine.lamps.settle()
    assert engine.look_on.record["date"] == "2026-09-23"
    assert not _lamp_calls(fake_ha, "light.a")
    assert set(engine.lamps.left) == {"light.a"} and engine.lamps.night == "2026-09-22"
    await _tick_at(engine, datetime(2026, 9, 23, 6, 50, tzinfo=TZ))  # the first chapter of D+1 (06:46) starts on the schedule
    assert engine.lamps.left == {} and _lamp_calls(fake_ha, "light.a")


# ------------------------------------------------------------------ chapters marked after midnight: the night runs on
def _late(hhmm: str, scene: str = "nightlight_quiet", **fields) -> Chapter:
    """Late, marked after midnight: it starts at `hhmm` on the day after its template's date, and is that night's."""
    return _ch("late", ChapterStart(kind="clock", time=hhmm, after_midnight=True), scene, **fields)


def _night_door(engine, fake_ha, *rows: Chapter, default: str | None = None) -> None:
    """The door light of `_door` (light.a, left alone once changed; light.b not; every look has both at 40 %). The day's
    template: Morning at 08:00 (after sunrise on the 23rd, 07:02) and `rows`; `default` names an empty default."""
    from .test_default_chapter import _tmpl  # noqa: PLC0415  (that module imports this one)

    _door(engine, fake_ha)
    if default:
        engine.store.put(KIND_CHAPTER, default, ChapterDef(id=default, name=default.capitalize(), variants=[]).model_dump())
    _tmpl(engine, _ch("morning", clock("08:00")), *rows, default=default)


async def _guest_at(engine, fake_ha, when: datetime) -> None:
    """At `when` a guest sets the door light to 200 of 255 at its own switch: it is left alone until the night ends."""
    _freeze(engine, when)
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=200, **CT)
    assert set(engine.lamps.left) == {"light.a"}


async def test_a_door_light_stays_left_through_the_tail(engine, fake_ha):
    """A guest changes the door light at 20:30. Overnight (23:30) and Late, marked after midnight at 01:00, are the same
    night: neither sends it anything (Late's look names it, and is dated by its own day). The new date's Morning takes it."""
    _night_door(engine, fake_ha, _ch("dusk", clock("17:00"), "evening_dark"), _ch("overnight", clock("23:30"), "day_cloudy"), _late("01:00"))
    await _tick_at(engine, at(20, 0))
    await _guest_at(engine, fake_ha, at(20, 30))
    fake_ha.calls.clear()
    for when in (at(23, 35), at(0, 30, day=23), at(1, 0, day=23), at(1, 30, day=23), at(7, 59, day=23)):
        await _tick_at(engine, when)
        assert not _lamp_calls(fake_ha, "light.a")
    assert (engine.look_on.record["chapter_id"], engine.look_on.record["date"]) == ("late", N) and engine.lamps.night == N
    assert "light.a" in engine.lamps.targets and fake_ha.attr("light.a", "brightness") == 200  # named, and left
    await _tick_at(engine, at(8, 0, day=23))
    assert engine.look_on.record["chapter_id"] == "morning" and engine.lamps.left == {}
    assert _lamp_calls(fake_ha, "light.a") and fake_ha.attr("light.a", "brightness") == 102


async def test_a_door_light_stays_left_through_a_gap_the_default_fills(engine, fake_ha):
    """Dusk ends at 23:00; the empty default fills the gap until Late, marked after midnight at 01:00, which ends at sunrise.
    A guest changed the door light at 20:30: the default taking over at 23:00 sends the path light off and the door light
    nothing, and so do the default past midnight and Late; the default after sunrise, after the night's last chapter, ends
    the night and switches the door light off too."""
    sunrise = ChapterStart(kind="sun", sun_event="sunrise")
    _night_door(engine, fake_ha, _ch("dusk", clock("17:00"), "evening_dark", end=clock("23:00")), _late("01:00", end=sunrise), default="dark")
    await _tick_at(engine, at(20, 0))
    await _guest_at(engine, fake_ha, at(20, 30))
    fake_ha.calls.clear()
    await _tick_at(engine, at(23, 5))
    assert engine.last_status.chapter["id"] == "default:dark"
    assert fake_ha.state("light.b") == "off" and set(engine.lamps.left) == {"light.a"}
    for when in (at(23, 5), at(0, 30, day=23), at(1, 0, day=23), at(1, 30, day=23), at(7, 0, day=23)):
        await _tick_at(engine, when)
        assert not _lamp_calls(fake_ha, "light.a")
    assert engine.look_on.record["chapter_id"] == "late" and fake_ha.attr("light.b", "brightness") == 102  # Late's look, but not to the door
    await _tick_at(engine, at(7, 5, day=23))
    assert engine.last_status.chapter["id"] == "default:dark" and engine.lamps.left == {}
    assert _lamp_calls(fake_ha, "light.a") and fake_ha.state("light.a") == "off"


async def test_the_default_after_the_nights_last_chapter_ends_the_night(engine, fake_ha):
    """Overnight (23:30), then Late (marked, 01:00 to 03:00) and Owl (marked, 04:00 to 05:00), with the empty default
    between and after them. A guest changes the door light at 23:45: the default between Late and Owl (a chapter of the
    night still to come) and Owl send it nothing; the default after Owl, the night's last chapter, ends the night and
    switches it off. A change made after that belongs to the next night: the new date's Morning takes it."""
    _night_door(
        engine,
        fake_ha,
        _ch("overnight", clock("23:30"), "day_cloudy"),
        _late("01:00", end=clock("03:00")),
        _ch("owl", ChapterStart(kind="clock", time="04:00", after_midnight=True), "evening_dark", end=clock("05:00")),
        default="dark",
    )
    await _tick_at(engine, at(23, 35))
    await _guest_at(engine, fake_ha, at(23, 45))
    fake_ha.calls.clear()
    for when, chapter in ((at(1, 0, day=23), "late"), (at(3, 5, day=23), "default:dark"), (at(4, 0, day=23), "owl")):
        await _tick_at(engine, when)
        assert engine.last_status.chapter["id"] == chapter and not _lamp_calls(fake_ha, "light.a")
    assert set(engine.lamps.left) == {"light.a"} and fake_ha.attr("light.a", "brightness") == 200
    await _tick_at(engine, at(5, 5, day=23))
    assert engine.last_status.chapter["id"] == "default:dark" and engine.lamps.left == {}
    assert _lamp_calls(fake_ha, "light.a") and fake_ha.state("light.a") == "off"
    await _guest_at(engine, fake_ha, at(6, 0, day=23))
    await _tick_at(engine, at(8, 0, day=23))
    assert engine.look_on.record["chapter_id"] == "morning" and engine.lamps.left == {}
    assert fake_ha.attr("light.a", "brightness") == 102


async def test_the_same_default_on_both_days_still_ends_the_night_after_its_last_chapter(engine, fake_ha):
    """Both days pick the same default, Night (its look has the door light at 40 %). Dusk ends at 23:00, Night fills the
    gap until Late (marked after midnight, 01:00 to 03:00), then Night again after Late. A guest changed the door light at
    20:30: Night in the gap, dated by its day, sends it nothing, nor does Late; Night after Late, the night's last chapter,
    is the new date's, dated by it: the night ends and the door light is sent Night's 40 % then, and not before."""
    from .test_default_chapter import _def, _tmpl  # noqa: PLC0415  (that module imports this one)

    _door(engine, fake_ha)
    _def(engine)  # Night: scene.day_cloudy, whose lamps have light.a and light.b at 40 %
    _tmpl(engine, _ch("morning", clock("08:00")), _ch("dusk", clock("17:00"), "evening_dark", end=clock("23:00")), _late("01:00", end=clock("03:00")))
    await _tick_at(engine, at(20, 0))
    await _guest_at(engine, fake_ha, at(20, 30))
    fake_ha.calls.clear()
    for when, chapter, dated in (
        (at(23, 5), "default:night", N),
        (at(0, 30, day=23), "default:night", N),
        (at(1, 0, day=23), "late", N),
        (at(2, 59, day=23), "late", N),
    ):
        await _tick_at(engine, when)
        assert (engine.last_status.chapter["id"], engine.look_on.record["date"]) == (chapter, dated)
        assert not _lamp_calls(fake_ha, "light.a") and set(engine.lamps.left) == {"light.a"}
    assert fake_ha.attr("light.a", "brightness") == 200
    await _tick_at(engine, at(3, 5, day=23))
    assert engine.last_status.chapter["id"] == "default:night" and engine.look_on.record["date"] == "2026-09-23"
    assert engine.lamps.left == {} and _lamp_calls(fake_ha, "light.a") and fake_ha.attr("light.a", "brightness") == 102
    assert engine.last_status.next_chapter["id"] == "morning"


async def test_a_gap_between_the_days_own_chapters_on_a_night_with_a_tail_ends_no_night(engine, fake_ha):
    """Evening ends at 21:00; Overnight runs 22:00 to 00:30; Late, marked after midnight, runs 01:00 to sunrise; both days
    pick Night (its look has the door light at 40 %). A guest changed the door light at 20:30. The default taking over at
    21:00 (a chapter of the night still to come), Overnight starting under it (a chapter of the same day), the night's
    default after Overnight and Late send the door light nothing; the default after sunrise, the night's last chapter,
    ends the night and sends it Night's 40 %."""
    from .test_default_chapter import _def, _tmpl  # noqa: PLC0415  (that module imports this one)

    _door(engine, fake_ha)
    _def(engine)
    sunrise = ChapterStart(kind="sun", sun_event="sunrise")
    _tmpl(
        engine,
        _ch("morning", clock("08:00")),
        _ch("evening", clock("17:00"), "evening_dark", end=clock("21:00")),
        _ch("overnight", clock("22:00"), "day_cloudy", end=clock("00:30")),
        _late("01:00", end=sunrise),
    )
    await _tick_at(engine, at(20, 0))
    await _guest_at(engine, fake_ha, at(20, 30))
    fake_ha.calls.clear()
    for when, chapter in (
        (at(21, 5), "default:night"),
        (at(22, 0), "overnight"),
        (at(0, 35, day=23), "default:night"),
        (at(1, 0, day=23), "late"),
        (at(6, 59, day=23), "late"),
    ):
        await _tick_at(engine, when)
        assert (engine.last_status.chapter["id"], engine.look_on.record["date"]) == (chapter, N)
        assert not _lamp_calls(fake_ha, "light.a") and set(engine.lamps.left) == {"light.a"}
    await _tick_at(engine, at(7, 5, day=23))
    assert engine.last_status.chapter["id"] == "default:night" and engine.look_on.record["date"] == "2026-09-23"
    assert engine.lamps.left == {} and fake_ha.attr("light.a", "brightness") == 102


@pytest.mark.parametrize("new_date", ["the same default", "another default"])
async def test_a_tail_switched_off_in_the_gap_ends_the_night_then(engine, fake_ha, new_date):
    """Dusk ends at 23:00; Night fills the gap before Late (marked, 01:00, to sunrise). A guest changed the door light at
    20:30. At 00:20 the day is told to skip Late: from the next tick (00:30) none of the night is to come, so the new
    date's default (Night again, or Glow) takes over from then, dated by the new date, the night ends and the door light is
    sent the default's level. Not before: nothing is sent to it at 23:05 or 00:15."""
    from .test_default_chapter import _def, _plan, _tmpl  # noqa: PLC0415  (that module imports this one)

    _door(engine, fake_ha)
    _def(engine)
    _def(engine, "glow", "Glow", "evening_dark")
    sunrise = ChapterStart(kind="sun", sun_event="sunrise")
    _tmpl(engine, _ch("morning", clock("08:00")), _ch("dusk", clock("17:00"), "evening_dark", end=clock("23:00")), _late("01:00", end=sunrise))
    if new_date == "another default":
        _tmpl(engine, _ch("morning", clock("08:00")), tid="other", name="Other", default="glow")
        _plan(engine, "2026-09-23", template_id="other")
    await _tick_at(engine, at(20, 0))
    await _guest_at(engine, fake_ha, at(20, 30))
    fake_ha.calls.clear()
    for when in (at(23, 5), at(0, 15, day=23)):
        await _tick_at(engine, when)
        assert (engine.last_status.chapter["id"], engine.look_on.record["date"], engine.last_status.next_chapter["id"]) == (
            "default:night", N, "late"
        )
        assert not _lamp_calls(fake_ha, "light.a")
    _plan(engine, N, chapter_overrides=[ChapterOverride(chapter_id="late", enabled=False)])
    took = "default:night" if new_date == "the same default" else "default:glow"
    for when in (at(0, 30, day=23), at(1, 0, day=23), at(3, 0, day=23)):
        await _tick_at(engine, when)
        st = engine.last_status
        assert (st.chapter["id"], st.chapter["start"], engine.look_on.record["date"]) == (took, at(0, 30, day=23).isoformat(), "2026-09-23")
        assert st.next_chapter["id"] == "morning" and engine.lamps.left == {}
    assert len(_lamp_calls(fake_ha, "light.a")) == 1 and fake_ha.attr("light.a", "brightness") == 102


def _dusk_to_dawn(engine, late: ChapterStart, tid: str = "standard_day", default: str = "night") -> None:
    """The day's template (unless `tid` names another), every day: Dusk 17:00 to 21:00 (its first chapter), Overnight
    22:00 to 00:30, and Late from `late` to sunrise; the default is Night (scene.day_cloudy: the door light at 40 %)."""
    from .test_default_chapter import _def, _tmpl  # noqa: PLC0415  (that module imports this one)

    _def(engine)
    _def(engine, "glow", "Glow", "evening_dark")
    _tmpl(
        engine,
        _ch("dusk", clock("17:00"), "evening_dark", end=clock("21:00")),
        _ch("overnight", clock("22:00"), "day_cloudy", end=clock("00:30")),
        _ch("late", late, "nightlight_quiet", end=ChapterStart(kind="sun", sun_event="sunrise")),
        tid=tid,
        name=tid,
        default=default,
    )


async def _against_the_twin(tmp_path, build, script) -> list:
    """`script` run on two engines of their own: one on the template `build(engine, marked=True)` sets up, one on its twin
    with nothing marked (Late at 23:45 the same evening). Each step is (time, "tick" | "guest"); returns, for each, what
    each engine's door light then is: [(time, marked, twin)]."""
    out = []
    sides = []
    for marked in (True, False):
        e, h, _ = _fresh(tmp_path, "marked" if marked else "twin")
        _door(e, h)
        build(e, marked)
        sides.append((e, h))
    for when, step in script:
        seen = []
        for e, h in sides:
            if step == "guest":
                await _guest_at(e, h, when)
            elif callable(step):
                step(e)
            else:
                await _tick_at(e, when)
            seen.append(h.attr("light.a", "brightness") if h.state("light.a") == "on" else h.state("light.a"))
        out.append((f"{when:%d %H:%M}", step if isinstance(step, str) else "change", *seen))
    for e, _ in sides:
        await e.stop()
    return out


MARKED_LATE = ChapterStart(kind="clock", time="01:00", after_midnight=True)


@pytest.mark.parametrize("restart", [None, "16:00", "21:30", "00:30"])
async def test_a_days_night_begins_at_its_first_chapter(engine, fake_ha, store, tmp_path, restart):
    """Dusk (17:00) is the day's first chapter; Late is marked after midnight. A guest changes the door light at 15:00,
    under the default that has run since midnight: Dusk starting at 17:00 takes it back (the night begins), as on the same
    template with nothing marked. A guest changes it again at 20:30: it is left through the 21:00 gap, Overnight, the
    gap after it, past midnight and Late, and the default after sunrise takes it back. The same with a restart at 16:00,
    21:30 or 00:30: when the day's first chapter started is read from the lists and the clock."""
    eng = engine
    _door(eng, fake_ha)
    _dusk_to_dawn(eng, ChapterStart(kind="clock", time="01:00", after_midnight=True))
    # The same template with nothing marked (Late at 23:45 the same evening), for the afternoon.
    twin, ha, _ = _fresh(tmp_path, "twin")
    _door(twin, ha)
    _dusk_to_dawn(twin, clock("23:45"))
    for e, h in ((eng, fake_ha), (twin, ha)):
        await _tick_at(e, at(12, 0))
        assert e.last_status.chapter["id"] == "default:night"
        await _guest_at(e, h, at(15, 0))
        if e is eng and restart == "16:00":
            await eng.stop()
            e = eng = make_engine(store, fake_ha, tmp_path)
        await _tick_at(e, at(16, 0))
        assert h.attr("light.a", "brightness") == 200
        await _tick_at(e, at(17, 0))
        assert e.last_status.chapter["id"] == "dusk" and e.lamps.left == {} and h.attr("light.a", "brightness") == 102
    await twin.stop()
    await _guest_at(eng, fake_ha, at(20, 30))
    fake_ha.calls.clear()
    for when, chapter in (
        (at(21, 5), "default:night"),
        (at(21, 30), "default:night"),
        (at(22, 0), "overnight"),
        (at(0, 30, day=23), "default:night"),
        (at(0, 35, day=23), "default:night"),
        (at(1, 0, day=23), "late"),
        (at(6, 59, day=23), "late"),
    ):
        if restart and f"{when:%H:%M}" == restart:
            await eng.stop()
            eng = make_engine(store, fake_ha, tmp_path)
        await _tick_at(eng, when)
        assert (eng.last_status.chapter["id"], eng.look_on.record["date"]) == (chapter, N)
        assert not _lamp_calls(fake_ha, "light.a") and fake_ha.attr("light.a", "brightness") == 200
    await _tick_at(eng, at(7, 5, day=23))
    assert eng.last_status.chapter["id"] == "default:night" and eng.look_on.record["date"] == "2026-09-23"
    assert eng.lamps.left == {} and fake_ha.attr("light.a", "brightness") == 102
    await eng.stop()


async def test_a_lamp_changed_by_day_after_the_first_chapter_stays_left_until_the_night_ends(engine, fake_ha):
    """Morning (06:00 to 09:00) is the day's first chapter, then Dusk at 17:00, and Late, marked after midnight, 01:00 to
    05:00; the default is Night. The day's night begins at Morning: a guest's change to the door light at 10:00, under
    the default after Morning, is left through Dusk, past midnight and Late, until the default after Late's end (the
    night's last chapter) at 05:00. (With nothing marked, the default at 09:00 and Dusk at 17:00 would each end the
    night: known and accepted.)"""
    from .test_default_chapter import _def, _tmpl  # noqa: PLC0415  (that module imports this one)

    _door(engine, fake_ha)
    _def(engine)
    _tmpl(
        engine,
        _ch("morning", clock("06:00"), "day_sunny", end=clock("09:00")),
        _ch("dusk", clock("17:00"), "evening_dark"),
        _late("01:00", end=clock("05:00")),
    )
    await _tick_at(engine, at(6, 30))
    await _tick_at(engine, at(9, 5))
    assert engine.last_status.chapter["id"] == "default:night"
    await _guest_at(engine, fake_ha, at(10, 0))
    fake_ha.calls.clear()
    for when, chapter in ((at(12, 0), "default:night"), (at(17, 0), "dusk"), (at(1, 0, day=23), "late"), (at(4, 59, day=23), "late")):
        await _tick_at(engine, when)
        assert engine.last_status.chapter["id"] == chapter
        assert not _lamp_calls(fake_ha, "light.a") and set(engine.lamps.left) == {"light.a"}
    await _tick_at(engine, at(5, 5, day=23))
    assert engine.last_status.chapter["id"] == "default:night" and engine.look_on.record["date"] == "2026-09-23"
    assert engine.lamps.left == {} and fake_ha.attr("light.a", "brightness") == 102


async def test_a_day_after_a_marked_night_with_none_marked_of_its_own_runs_as_unmarked(tmp_path):
    """The 22nd's template marks Late after midnight; the 23rd's marks nothing (Morning 07:30 to 09:00, Dusk 17:00 to
    21:00, Late at 23:45). A door light changed at 10:00 on the 23rd, under the default after Morning, is taken back by
    Dusk at 17:00: no chapter of the 23rd is still to come after midnight, so Dusk starting under the default ends the
    night, as on the twin where neither day marks anything."""
    from .test_default_chapter import _plan, _tmpl  # noqa: PLC0415  (that module imports this one)

    def build(engine, marked):
        _dusk_to_dawn(engine, MARKED_LATE if marked else clock("23:45"), tid="event")
        _tmpl(
            engine,
            _ch("morning", clock("07:30"), "day_sunny", end=clock("09:00")),
            _ch("dusk", clock("17:00"), "evening_dark", end=clock("21:00")),
            _ch("late", clock("23:45"), "nightlight_quiet", end=ChapterStart(kind="sun", sun_event="sunrise")),
            tid="plain",
            name="Plain",
        )
        _plan(engine, N, template_id="event")
        for d in ("2026-09-23", "2026-09-24"):
            _plan(engine, d, template_id="plain")

    seen = await _against_the_twin(
        tmp_path,
        build,
        [(at(20, 0), "tick"), (at(1, 0, day=23), "tick"), (at(7, 10, day=23), "tick"), (at(7, 30, day=23), "tick"), (at(9, 5, day=23), "tick"),
         (at(10, 0, day=23), "guest"), (at(12, 0, day=23), "tick"), (at(16, 59, day=23), "tick"), (at(17, 0, day=23), "tick")],
    )  # fmt: skip
    assert seen[-3:] == [("23 12:00", "tick", 200, 200), ("23 16:59", "tick", 200, 200), ("23 17:00", "tick", 102, 102)]


async def test_a_day_whose_chapter_after_midnight_is_switched_off_runs_as_unmarked(tmp_path):
    """The template marks Late after midnight, but the day's plan switches Late off. A door light changed at 21:30, in the
    gap after Dusk, is taken back by Overnight at 22:00: nothing after midnight is still to come, so a chapter starting
    under the default ends the night, as on the twin with nothing marked."""
    from .test_default_chapter import _plan  # noqa: PLC0415  (that module imports this one)

    def build(engine, marked):
        _dusk_to_dawn(engine, MARKED_LATE if marked else clock("23:45"))
        _plan(engine, N, chapter_overrides=[ChapterOverride(chapter_id="late", enabled=False)])

    script = [(at(16, 0), "tick"), (at(17, 0), "tick"), (at(21, 5), "tick"), (at(21, 30), "guest"), (at(21, 35), "tick"), (at(22, 0), "tick")]
    seen = await _against_the_twin(tmp_path, build, script)
    assert seen[-3:] == [("22 21:30", "guest", 200, 200), ("22 21:35", "tick", 200, 200), ("22 22:00", "tick", 102, 102)]


async def test_a_day_with_only_a_chapter_after_midnight_ends_its_night_only_after_it(engine, fake_ha):
    """The day's template holds only Late, marked after midnight (01:00 to sunrise), and picks Night; the other days run
    Morning at 08:00 and Dusk at 17:00. The day has no first chapter for its night to begin at, and a start marked after
    midnight never ends a night: a door light changed at 10:00, and again at 20:30, is sent nothing all day, nor by Late,
    until the default after sunrise (the new date's) takes it back."""
    from .test_default_chapter import _def, _plan, _tmpl  # noqa: PLC0415  (that module imports this one)

    _door(engine, fake_ha)
    _def(engine)
    _tmpl(engine, _late("01:00", end=ChapterStart(kind="sun", sun_event="sunrise")), tid="tails", name="Tails")
    _tmpl(engine, _ch("morning", clock("08:00")), _ch("dusk", clock("17:00"), "evening_dark"))
    _plan(engine, N, template_id="tails")
    await _tick_at(engine, at(9, 0))
    assert engine.last_status.chapter["id"] == "default:night"
    await _guest_at(engine, fake_ha, at(10, 0))
    fake_ha.calls.clear()
    for when in (at(12, 0), at(17, 0), at(20, 0)):
        await _tick_at(engine, when)
        assert engine.last_status.chapter["id"] == "default:night" and not _lamp_calls(fake_ha, "light.a")
    await _guest_at(engine, fake_ha, at(20, 30))
    night = ((at(23, 50), "default:night"), (at(0, 30, day=23), "default:night"), (at(1, 0, day=23), "late"), (at(6, 59, day=23), "late"))
    for when, chapter in night:
        await _tick_at(engine, when)
        assert engine.last_status.chapter["id"] == chapter
        assert not _lamp_calls(fake_ha, "light.a") and set(engine.lamps.left) == {"light.a"}
    await _tick_at(engine, at(7, 5, day=23))
    assert engine.last_status.chapter["id"] == "default:night" and engine.look_on.record["date"] == "2026-09-23"
    assert engine.lamps.left == {} and fake_ha.attr("light.a", "brightness") == 102


async def test_a_change_of_default_before_the_days_first_chapter_ends_the_night_as_unmarked(tmp_path):
    """Before the day's first chapter (Dusk at 17:00) the night has not begun, though Late is marked after midnight: a
    door light changed at 09:00 under Night is taken back at 10:00 when the day is moved to a template whose default is
    Glow (a change of default), as on the twin with nothing marked."""
    from .test_default_chapter import _plan  # noqa: PLC0415  (that module imports this one)

    def build(engine, marked):
        late = MARKED_LATE if marked else clock("23:45")
        _dusk_to_dawn(engine, late)
        _dusk_to_dawn(engine, late, tid="other", default="glow")

    seen = await _against_the_twin(
        tmp_path,
        build,
        [(at(8, 0), "tick"), (at(9, 0), "guest"), (at(9, 30), "tick"), (at(9, 45), lambda e: _plan(e, N, template_id="other")), (at(10, 0), "tick")],
    )
    assert seen[-3:] == [("22 09:30", "tick", 200, 200), ("22 09:45", "change", 200, 200), ("22 10:00", "tick", 102, 102)]


# ------------------------------------------------------------------ final review: a change after a Try, a Test or a preview
def _later(r: LampRunner) -> list[float]:
    """Give the runner a clock the test moves."""
    now = [1000.0]
    r.clock = lambda: now[0]
    return now


async def _tried(fake_ha, press: str) -> tuple[LampRunner, list[float]]:
    """The look of N lands; then a Try (or a preview) sends light.d1 50%, and is done with it."""
    r = _runner(fake_ha)
    now = _later(r)
    r.running = True
    r.apply(ON, night=N)
    await r.settle()
    if press == "try":
        r.try_now({"light.d1": LampTarget(50, None)})
    else:
        assert r.preview({"light.d1": LampTarget(50, None)}) == {"light.d1"}
    await r.settle()  # the Try's check has ended
    assert fake_ha.attr("light.d1", "brightness") == 128
    assert "light.d1" in r.by_hand and "light.d1" not in r.left
    return r, now


@pytest.mark.parametrize("press", ["try", "preview"])
async def test_a_change_after_a_try_or_a_preview_leaves_the_door_light_for_the_night(fake_ha, press):
    r, now = await _tried(fake_ha, press)
    now[0] += lamp_runner.HANDED_SETTLE_S + 1
    old, new = fake_ha.set("light.d1", "off")  # a guest, at its own switch
    assert r.on_state("light.d1", old, new) == "left"
    assert r.left == {"light.d1": ON["light.d1"]} and "light.d1" in r.by_hand
    assert _said(r, "light.d1") == ["light.d1 was changed by hand (Cadence sent 50%, it reports off): left alone until the night ends"]
    fake_ha.calls.clear()
    r.apply(ON, night=N)  # the next look of the same night
    await r.settle()
    assert not _to(fake_ha, "light.d1") and fake_ha.state("light.d1") == "off" and "light.d1" in r.left


async def test_a_door_light_left_after_a_try_is_as_any_lamp_left(fake_ha):
    # Marked by a change after the press, it is let go as any lamp left alone is: put back where Cadence had it.
    r, now = await _tried(fake_ha, "try")
    now[0] += lamp_runner.HANDED_SETTLE_S + 1
    await fake_ha.fire("light.d1", "off")
    assert r.left == {"light.d1": ON["light.d1"]}
    await _on(fake_ha, "light.d1")  # back at 100%, where the look has it
    assert "light.d1" not in r.left and "light.d1" not in r.by_hand and _said(r, "back where")


async def test_a_change_after_a_try_while_its_check_still_waits_is_the_checks(fake_ha, slow_checks):
    r = _runner(fake_ha)
    now = _later(r)
    r.apply(ON, night=N)
    await r.settle()
    fake_ha.deaf = {"light.d1"}  # misses the Try's send: its check waits on it
    r.try_now({"light.d1": LampTarget(50, None)})
    await asyncio.sleep(0.05)
    now[0] += lamp_runner.HANDED_SETTLE_S + 1
    await fake_ha.fire("light.d1", "off")
    assert "light.d1" not in r.left
    fake_ha.deaf = set()
    await r.settle()


async def test_a_change_after_a_try_in_a_dry_run_is_until_the_next_look_only(fake_ha):
    r, now = await _tried(fake_ha, "try")
    r.dry = True
    now[0] += lamp_runner.HANDED_SETTLE_S + 1
    await fake_ha.fire("light.d1", "off")
    assert "light.d1" not in r.left and "light.d1" in r.by_hand


async def test_a_previews_own_late_reports_inside_the_settle_time_mark_nothing(fake_ha):
    r, now = await _tried(fake_ha, "preview")
    r.preview({"light.d1": LampTarget(80, None)})  # the slider moves on
    await r.settle()
    now[0] += lamp_runner.HANDED_SETTLE_S - 1
    await _on(fake_ha, "light.d1", brightness=128)  # the 50% preview's report, late and out of order
    await _on(fake_ha, "light.d1", brightness=204)
    assert "light.d1" not in r.left and not _said(r, "light.d1")


async def test_a_report_at_the_level_a_press_sent_marks_nothing_however_late(fake_ha):
    r, now = await _tried(fake_ha, "preview")
    fake_ha.set("light.d1", "off")  # (no report)
    now[0] += 3600
    await _on(fake_ha, "light.d1", brightness=128)  # 50%: what the preview sent
    assert "light.d1" not in r.left and not _said(r, "light.d1")


async def test_a_door_light_marked_in_a_dry_run_is_left_once_changed_after_it(fake_ha):
    r = _runner(fake_ha)
    r.running = True
    r.dry = True
    r.apply(ON, night=N)  # nothing is sent: the lamps stay off
    await r.settle()
    old, new = fake_ha.set("light.d1", "on", **fake_ha.lamps["light.d1"], brightness=128)
    assert r.on_state("light.d1", old, new) == "by_hand" and r.left == {}
    r.dry = False
    old, new = fake_ha.set("light.d1", "off")
    assert r.on_state("light.d1", old, new) == "left"
    assert r.left == {"light.d1": ON["light.d1"]}
    assert _said(r, "light.d1")[-1] == "light.d1 was changed by hand (Cadence sent 100%, it reports off): left alone until the night ends"
    fake_ha.calls.clear()
    r.apply(ON, night=N)
    await r.settle()
    assert not _to(fake_ha, "light.d1") and fake_ha.state("light.d1") == "off"


async def test_a_report_with_no_change_of_level_after_a_try_marks_nothing(fake_ha):
    r, now = await _tried(fake_ha, "try")
    await _on(fake_ha, "light.d1", brightness=204)  # 80%, inside the settle time: taken as the press's own
    now[0] += lamp_runner.HANDED_SETTLE_S + 1
    await _on(fake_ha, "light.d1", brightness=206, color_mode="color_temp", color_temp_kelvin=4000)  # its tone only
    assert "light.d1" not in r.left


async def test_a_tried_door_light_back_from_unreachable_is_compared_with_where_it_was_seen(fake_ha):
    # A report with no level before it (back from unreachable) is compared with where the lamp was last seen: as it
    # went, nobody changed it; switched since, it is left for the night. (Leaning towards leaving it as someone set it.)
    r, now = await _tried(fake_ha, "try")
    await _on(fake_ha, "light.d1", brightness=204)  # 80%, inside the settle time: taken as the press's own
    now[0] += lamp_runner.HANDED_SETTLE_S + 1
    await fake_ha.fire("light.d1", "unavailable")
    await _on(fake_ha, "light.d1", brightness=204)  # back as it went
    assert "light.d1" not in r.left
    await fake_ha.fire("light.d1", "unavailable")
    await fake_ha.fire("light.d1", "off")  # back switched off
    assert r.left == {"light.d1": ON["light.d1"]}


async def test_the_note_of_a_press_goes_with_the_next_look(fake_ha):
    # Taken back by the next look, a door light later marked by its own report is as any other: put back where Cadence
    # had it, it is let go.
    r, now = await _tried(fake_ha, "try")
    r.apply(ON, night=N)
    await r.settle()
    assert "light.d1" not in r.by_hand and fake_ha.attr("light.d1", "brightness") == 255
    await fake_ha.fire("light.d1", "off")
    assert "light.d1" in r.left
    await _on(fake_ha, "light.d1")
    assert "light.d1" not in r.left and _said(r, "back where")


@pytest.mark.parametrize("how", ["restore", "put_back"])
async def test_the_note_of_a_press_goes_when_the_lamp_is_the_looks_again(fake_ha, how):
    r, now = await _tried(fake_ha, "try")
    if how == "restore":
        r.restore({"light.d1": LampLevel(brightness=100)}, set())
    else:
        assert await r.put_back(["light.d1"]) == {"light.d1"}
    await r.settle()
    assert "light.d1" not in r.by_hand and fake_ha.attr("light.d1", "brightness") == 255
    await fake_ha.fire("light.d1", "off")  # marked by its own report, as any lamp is
    assert r.left == {"light.d1": ON["light.d1"]}
    await _on(fake_ha, "light.d1")  # and put back where Cadence had it: let go
    assert "light.d1" not in r.left


async def test_the_note_of_a_press_goes_when_the_lamp_stops_being_left_alone(fake_ha):
    r, now = await _tried(fake_ha, "preview")
    r.group_list[0].leave_alone = False
    await fake_ha.fire("light.d1", "off")  # reported while its group is not left alone
    r.group_list[0].leave_alone = True
    now[0] += 3600
    await _on(fake_ha, "light.d1", brightness=128)  # at the level the preview sent, but its note is gone
    assert "light.d1" in r.left


async def test_an_ordinary_lamp_after_a_try_is_as_before(fake_ha):
    r = _runner(fake_ha)
    now = _later(r)
    r.apply(ON, night=N)
    await r.settle()
    r.try_now({"light.p": LampTarget(50, None)})
    await r.settle()
    now[0] += lamp_runner.HANDED_SETTLE_S + 1
    old, new = fake_ha.set("light.p", "off")
    assert r.on_state("light.p", old, new) is None
    assert r.left == {} and r.by_hand == {"light.p"} and not _said(r, "light.p") and not r._pressed
    r.apply(ON, night=N)
    await r.settle()
    assert fake_ha.state("light.p") == "on" and not r.by_hand


async def test_in_a_dry_run_nothing_is_said_to_have_been_sent(fake_ha):
    """The line says where Cadence would have the lamp; live again, what it sent."""
    r = _runner(fake_ha)
    r.dry = True
    r.apply(OFF, night=N)
    await r.settle()
    fake_ha.set("switch.d2", "off")
    await fake_ha.fire("switch.d2", "on")
    assert _said(r, "switch.d2") == ["switch.d2 was changed by hand (Cadence would have it off, it reports on): left as it is until the next look"]
    r.dry = False
    r.apply(OFF, night=N)
    await r.settle()
    await fake_ha.fire("light.d1", "on", **fake_ha.lamps["light.d1"], brightness=128)
    assert _said(r, "light.d1") == ["light.d1 was changed by hand (Cadence sent off, it reports 50%): left alone until the night ends"]


async def test_a_switch_door_light_is_said_on_or_off(fake_ha):
    r = _runner(fake_ha)
    r.apply(OFF, night=N)
    await r.settle()
    old, new = fake_ha.set("switch.d2", "on", friendly_name="switch.d2")
    assert r.on_state("switch.d2", old, new) == "left"
    assert _said(r, "switch.d2") == ["switch.d2 was changed by hand (Cadence sent off, it reports on): left alone until the night ends"]


async def test_a_change_after_a_scene_test_leaves_the_door_light_for_the_night(engine, fake_ha):
    _door(engine, fake_ha)
    await _tick_at(engine, SUNNY_AM)
    now = _later(engine.lamps)
    await engine.by_request.try_scene(CadenceScene(**engine.store.get(KIND_SCENE, "day_cloudy")))
    await engine.lamps.settle()  # the Test's check has ended
    assert "light.a" in engine.lamps.by_hand and "light.a" not in engine.lamps.left
    now[0] += lamp_runner.HANDED_SETTLE_S + 1
    await fake_ha.fire("light.a", "off")  # a guest, at its own switch
    assert set(engine.lamps.left) == {"light.a"}
    fake_ha.calls.clear()
    await _tick_at(engine, LATER_SAME_DAY)
    assert engine.look_on.record["chapter_id"] != "daytime_am"
    assert not _lamp_calls(fake_ha, "light.a") and fake_ha.state("light.a") == "off" and set(engine.lamps.left) == {"light.a"}
    assert _lamp_calls(fake_ha, "light.b")  # the path light is the look's again
    said = [e["message"] for e in engine.store.recent_log()]
    assert any(m.startswith("light.a was changed by hand") and m.endswith("left alone until the night ends") for m in said)
    engine.lamps.stop_all()
    await engine.lamps.settle()


# ------------------------------------------------------------------ final review: a lamp group that cannot be read
async def test_a_lamp_group_that_cannot_be_read_never_stops_a_look(engine, fake_ha):
    _configure(engine, fake_ha)
    engine.store.put(KIND_LAMP_GROUP, "bad", {"id": "bad", "name": "Bad", "entities": ["sensor.not_a_lamp"]})
    _freeze(engine, SUNNY_AM)
    await engine.tick()
    await engine.tick()
    press = ("scene", "turn_on", {"entity_id": "scene.day_sunny"}, None)
    assert fake_ha.calls.count(press) == 1
    assert engine.look_on.record["chapter_id"] == "daytime_am"
    assert [e for e in engine.store.recent_log() if e["message"].startswith("Lamps not sent their levels")]  # said, as before
    await engine.lamps.settle()


async def test_a_saved_fade_is_resumed_although_the_groups_cannot_be_read(fake_ha):
    now = [1000.0]
    r = _runner(fake_ha)
    r.clock = lambda: now[0]
    assert r.apply(ON, 120, night=N) is True
    saved = r.dump()
    r.shutdown()
    r2 = _runner(fake_ha)
    r2.clock = lambda: now[0]
    r2.load(saved)
    groups, broken = r2.groups, [True]

    def unreadable():
        if broken[0]:
            raise ValueError("a lamp group holds lights and switches only")
        return groups()

    r2.groups = unreadable
    now[0] = 1060.0
    r2.resume()
    assert r2.fade is not None and r2._stepper is not None and not r2._stepper.done()
    broken[0] = False
    await r2.step(now[0])
    await r2.settle()
    assert 0 < fake_ha.attr("light.d1", "brightness") < 255  # carried on along its line
    r2.stop_all()
    await r2.settle()


# ------------------------------------------------------------------ final review: the engine's part in lamps left alone
def _door_building(engine, fake_ha, now: list[float]) -> None:
    """test_lamps_presence's building (run only when occupied, someone there at nine), with light.a a door light (left
    alone) and light.b on the path: the look takes light.a to 40%, the off scene both to 0."""
    _presence_lamps(engine, fake_ha, now, led="off", sensor="on")
    lamp_editing.delete_lamp_group(engine, "lounge")
    lamp_editing.save_lamp_group(engine, LampGroup(id="door", name="Door", entities=["light.a"], min_percent=10, leave_alone=True))
    lamp_editing.save_lamp_group(engine, LampGroup(id="path", name="Path", entities=["light.b"], min_percent=10))


async def test_a_door_light_changed_during_the_fade_off_stops_it_as_any_lamp_does(engine, fake_ha):
    now = [PRESENCE_START]
    _door_building(engine, fake_ha, now)
    await engine.tick()
    await engine.lamps.settle()
    await fake_ha.fire(SENSOR, "off")
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off" and "light.a" in engine.lamps.fade.starts
    await _presence_step(engine, now, PRESENCE_START + 300)  # light.a has been sent a step of the fade
    t = NINE + timedelta(minutes=66)
    _freeze(engine, t)
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=200, **CT)  # a guest, at its own switch
    assert set(engine.lamps.left) == {"light.a"} and engine.only_occupied.record.touched == ["light.a"]
    _freeze(engine, t + timedelta(seconds=3))
    await engine.tick()
    await engine.lamps.settle()
    assert engine.only_occupied.record.state == "in_use" and engine.hold.active
    assert fake_ha.attr("light.a", "brightness") == 200 and set(engine.lamps.left) == {"light.a"}
    engine.lamps.stop_all()
    await engine.lamps.settle()


async def test_a_door_light_changed_on_a_put_back_chapter_is_never_judged(engine, fake_ha, monkeypatch):
    monkeypatch.setattr(hands, "SETTLE_S", 0.03)
    monkeypatch.setattr(hands, "BLIND_S", 0)
    monkeypatch.setattr(put_back, "STILL_S", 0.25)
    _door(engine, fake_ha)
    t = engine.store.get(KIND_TEMPLATE, "standard_day")
    for ch in t["chapters"]:
        if ch["id"] == "daytime_am":
            ch["on_hand_change"] = "put_back"
    engine.store.put(KIND_TEMPLATE, "standard_day", t)
    await _tick_at(engine, SUNNY_AM)
    assert engine.lamp_changes.puts_back()
    await fake_ha.fire("light.a", "off", **fake_ha.lamps["light.a"])  # at its own switch
    assert set(engine.lamps.left) == {"light.a"}
    assert not engine.lamp_changes.judging  # no judging task
    await asyncio.sleep(0.03 + 0.1)  # past the time a judging would have taken
    assert engine.put_back.wait is None and engine.put_back.wait_task is None  # and no wait
    assert not engine.hold.active
    engine.lamps.stop_all()
    await engine.lamps.settle()


async def test_a_marked_door_light_is_sent_nothing_by_the_fade_off_the_off_scene_or_the_return(engine, fake_ha):
    now = [PRESENCE_START]
    _door_building(engine, fake_ha, now)
    await engine.tick()
    await engine.lamps.settle()
    assert fake_ha.attr("light.a", "brightness") == 102
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=200, **CT)  # a guest, at its own switch
    assert set(engine.lamps.left) == {"light.a"}
    await fake_ha.fire(SENSOR, "off")
    fake_ha.calls.clear()
    _freeze(engine, NINE + timedelta(minutes=61))  # quiet past the timeout: the fade-off
    await engine.tick()
    await engine.lamps.settle()
    assert engine.only_occupied.record.state == "fading_off"
    assert engine.lamps.fade is None or "light.a" not in engine.lamps.fade.starts
    await _presence_step(engine, now, PRESENCE_START + PRESENCE_FADE_S + 1)
    _freeze(engine, NINE + timedelta(minutes=72))  # past its end: the off scene
    await engine.tick()
    await engine.lamps.settle()
    assert engine.only_occupied.record.state == "empty"
    await fake_ha.fire(OFF_LED, "on")  # the Lutron side has gone dark; light.a is still on, left alone
    for minutes in (73, 74):
        _freeze(engine, NINE + timedelta(minutes=minutes))
        await engine.tick()
    building = engine.only_occupied
    assert building.record.state == "empty" and building.record.led_confirmed and building.is_dark(OFF_LED) is True
    assert not engine.hold.active
    _freeze(engine, NINE + timedelta(minutes=80))
    await fake_ha.fire(SENSOR, "on")  # someone walks back in: the look returns
    await engine.tick()
    await engine.lamps.settle()
    assert engine.only_occupied.record.state == "in_use"
    assert not _lamp_calls(fake_ha, "light.a") and fake_ha.attr("light.a", "brightness") == 200
    assert set(engine.lamps.left) == {"light.a"}
    engine.lamps.stop_all()
    await engine.lamps.settle()


# ------------------------------------------------------------------ final review: saving beside a stored group with no name
async def test_a_stored_group_with_no_name_is_named_by_its_key_not_an_error(engine, fake_ha):
    engine.store.put(KIND_LAMP_GROUP, "old", {"id": "old", "entities": ["light.x"]})
    engine.store.put(KIND_LAMP_GROUP, "odd", {"entities": ["light.y"]})
    with pytest.raises(ValueError, match="light.x is already in old"):
        lamp_editing.save_lamp_group(engine, LampGroup(id="new", name="New", entities=["light.x"]))
    lamp_editing.save_lamp_group(engine, LampGroup(id="new", name="New", entities=["light.z"]))
    assert engine.store.get(KIND_LAMP_GROUP, "new")["entities"] == ["light.z"]


# ------------------------------------------------------------------ what 0.22.0 left: a change during an outage after a press
async def _cut_off(fake_ha, r: LampRunner, eid: str, state: str | None, **attrs) -> None:
    """The connection to Home Assistant is lost; meanwhile `eid` is set to `state` (no report is heard); it comes back
    and the runner resumes, as at a reconnect."""
    fake_ha.connected.clear()
    if state is not None:
        fake_ha.set(eid, state, **attrs)
    fake_ha.connected.set()
    r.resume()


@pytest.mark.parametrize("press", ["try", "preview"])
async def test_a_change_during_an_outage_after_a_try_is_found(fake_ha, press):
    r, now = await _tried(fake_ha, press)  # light.d1 at 50%, marked by hand until the next look only, with a note
    now[0] += lamp_runner.HANDED_SETTLE_S + 1
    await _cut_off(fake_ha, r, "light.d1", "off")  # a guest switches it off while Cadence cannot hear
    assert r.left == {"light.d1": ON["light.d1"]} and "light.d1" in r.by_hand
    assert "light.d1" not in r._pressed  # the note goes with the mark: from now on it is as any lamp left alone
    assert _said(r, "found changed") == ["light.d1 was found changed after Cadence was away: left alone until the night ends"]
    fake_ha.calls.clear()
    r.apply(ON, night=N)  # the next look of the same night
    await r.settle()
    assert not _to(fake_ha, "light.d1") and fake_ha.state("light.d1") == "off" and "light.d1" in r.left


async def test_an_outage_after_a_try_with_nothing_changed_marks_nothing(fake_ha):
    r, now = await _tried(fake_ha, "try")
    now[0] += lamp_runner.HANDED_SETTLE_S + 1
    await _cut_off(fake_ha, r, "light.d1", None)  # nothing changed meanwhile
    assert r.left == {} and "light.d1" in r.by_hand and "light.d1" in r._pressed and not _said(r, "found changed")
    await _on(fake_ha, "light.d1", brightness=204)  # 80%, heard, past the settle time and not what the press sent
    assert r.left == {"light.d1": ON["light.d1"]}  # marked as before the outage: the note was kept


async def test_an_outage_after_a_try_with_the_lamp_at_the_level_the_press_sent_marks_nothing(fake_ha):
    # The lamp was last seen at 80% (taken as the press's own, inside the settle time); during the outage it is at 50%,
    # the level the press sent (its late report, say): the press's own, as when heard.
    r, now = await _tried(fake_ha, "try")
    await _on(fake_ha, "light.d1", brightness=204)
    now[0] += lamp_runner.HANDED_SETTLE_S + 1
    await _cut_off(fake_ha, r, "light.d1", "on", **fake_ha.lamps["light.d1"], brightness=128)
    assert r.left == {} and "light.d1" in r.by_hand and not _said(r, "found changed")


async def test_a_change_during_an_outage_to_the_looks_level_after_a_try_is_found(fake_ha):
    # Two readings: a lamp found at the look's level is not marked when nothing pressed it (`_found_changed` skips it), but
    # after a press someone set it there, and a change heard live would mark it (`_handed_report`). The one that leaves it
    # as someone set it is taken: marked, so a later look of the same night with another level does not move it.
    r, now = await _tried(fake_ha, "try")
    now[0] += lamp_runner.HANDED_SETTLE_S + 1
    await _cut_off(fake_ha, r, "light.d1", "on", **fake_ha.lamps["light.d1"], brightness=255)  # 100%: the look's level
    assert r.left == {"light.d1": ON["light.d1"]}
    fake_ha.calls.clear()
    r.apply({**ON, "light.d1": LampTarget(30, None)}, night=N)
    await r.settle()
    assert not _to(fake_ha, "light.d1") and fake_ha.attr("light.d1", "brightness") == 255


async def test_a_change_during_an_outage_soon_after_a_press_is_found(fake_ha):
    # Two readings: the 20 seconds after a press in which a heard report is the press's own (a slider's previews report
    # late and out of order) could be applied at the reconnect too. It is not: Home Assistant's state at the reconnect is
    # where the lamp is now, and away from both where it was seen and what the press sent, someone set it there.
    r, now = await _tried(fake_ha, "preview")
    now[0] += lamp_runner.HANDED_SETTLE_S - 5
    await _cut_off(fake_ha, r, "light.d1", "off")
    assert r.left == {"light.d1": ON["light.d1"]}


async def test_a_restart_after_a_try_knows_nothing_and_marks_nothing(fake_ha):
    # After a restart the press is forgotten (`_pressed` is not saved) and nothing has been seen: whether the lamp was
    # changed is not known, so it stays marked by hand until the next look, as it was.
    r, now = await _tried(fake_ha, "try")
    saved = r.dump()
    r.shutdown()
    fake_ha.set("light.d1", "off")  # while Cadence was away: no report
    r2 = _runner(fake_ha)
    r2.load(saved)
    r2.resume()
    assert r2.left == {} and "light.d1" in r2.by_hand and not _said(r2, "found changed")


async def test_an_outage_after_a_try_leaves_an_ordinary_lamp_as_before(fake_ha):
    r = _runner(fake_ha)
    r.running = True
    r.apply(ON, night=N)
    await r.settle()
    r.try_now({"light.p": LampTarget(50, None)})
    await r.settle()
    assert "light.p" in r.by_hand and "light.p" not in r._pressed
    await _cut_off(fake_ha, r, "light.p", "off")
    assert r.left == {} and r.by_hand == {"light.p"} and not _said(r, "found changed")


async def test_settle_returns_when_a_finished_tasks_callback_is_still_queued(fake_ha):
    # The state the review saw after `activated`, when a re-send finished as its check ended: a task in `_tasks` that is
    # done, with its done-callback (which takes it out of `_tasks`) still queued. `asyncio.gather` of tasks all done
    # completes at once (Python 3.12 and later), so without a yield `settle` would spin and never let that callback run.
    # Built here directly, not through a check's timing: a re-send is spawned as a check spawns one, and `settle` is
    # called the moment it is seen done, before the loop has run the callback. An alarm turns the spin (which no
    # `wait_for` can interrupt: the loop never gets control back) into a failure rather than a hung test.
    r = _runner(fake_ha)
    resend = r._spawn(r._send({"light.d1": ("turn_on", {"brightness_pct": 50})}, {}), True)
    while not resend.done():  # each pass lets the loop run once; the callback is queued when the re-send ends
        await asyncio.sleep(0)
    assert resend in r._tasks  # done, and its callback not yet run

    def spun(*_):
        raise TimeoutError("settle spun without letting the event loop run")

    was = signal.signal(signal.SIGALRM, spun)
    signal.setitimer(signal.ITIMER_REAL, 3)
    try:
        await asyncio.wait_for(r.settle(), 2)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, was)
    assert not r._tasks
