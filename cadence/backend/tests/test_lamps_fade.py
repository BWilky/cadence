"""Slow fades: each lamp follows a straight line from where it was to the look's target, and the fade survives a restart."""

from __future__ import annotations

import asyncio
import logging
import time

import pytest

from cadence.config import Options
from cadence.engine.engine import Engine
from cadence.engine.sending import lamp_runner
from cadence.engine.sending.lamp_runner import LampRunner
from cadence.engine.sending.lamps import LampTarget, read_level
from cadence.models import LampColour
from cadence.seed import load_seed
from cadence.store import KIND_RUNTIME

from .conftest import quick_lamp_checks
from .test_engine import _freeze
from .test_lamps_burst import _runner
from .test_lamps_engine import CT, NINE, _lamps

WARM = LampColour(kelvin=2700)


@pytest.fixture(autouse=True)
def _quick_checks(monkeypatch):
    quick_lamp_checks(monkeypatch)


def _fading(fake_ha, now: list[float]) -> LampRunner:
    """The burst tests' runner on a clock the test moves, told of every lamp's state as the engine tells it."""
    r = _runner(fake_ha)
    r.clock = lambda: now[0]
    fake_ha.on_state(r.on_state)
    return r


async def _step(r: LampRunner, now: list[float], t: float) -> None:
    """Move the clock to `t`, take one pass of the fade there, and let its sends land."""
    now[0] = t
    await r.step(t)
    await r.settle()


async def _done(r: LampRunner) -> None:
    """End a test that leaves a fade running: stop it and let everything under way finish."""
    r.stop_all()
    await r.settle()


def _pct(fake_ha, eid: str) -> int:
    return round(fake_ha.attr(eid, "brightness") / 255 * 100)


def _sent(fake_ha, eid: str) -> list[tuple]:
    return [c for c in fake_ha.calls if c[0] == "light" and eid in c[2]["entity_id"]]


async def test_fade_follows_the_line(fake_ha):
    now = [1000.0]
    r = _fading(fake_ha, now)
    assert r.apply({"light.a": LampTarget(60, LampColour(kelvin=2700))}, 1200) is True
    assert r.fading
    await _step(r, now, 1001.0)
    assert fake_ha.attr("light.a", "brightness") == 26  # on at the floor (10%), first step
    assert fake_ha.attr("light.a", "color_temp_kelvin") == 2700  # at its target tone from the first step
    await _step(r, now, 1600.0)
    assert _pct(fake_ha, "light.a") == 30
    await _step(r, now, 2200.0)
    assert _pct(fake_ha, "light.a") == 60 and r.fade is None
    assert not r.by_hand and not r.logged


async def test_no_lamp_is_commanded_more_often_than_every_five_seconds(fake_ha):
    now = [1000.0]
    r = _fading(fake_ha, now)
    r.apply({"light.a": LampTarget(100, None)}, 60)
    for t in (1030.0, 1031.0, 1032.0, 1033.0):  # the line moves well over a point each second
        await _step(r, now, t)
    assert len(_sent(fake_ha, "light.a")) == 1
    await _step(r, now, 1035.0)
    assert len(_sent(fake_ha, "light.a")) == 2
    assert not r.by_hand
    await _done(r)


async def test_fading_to_off_switches_off_at_the_end(fake_ha):
    fake_ha.lamp("light.a", "on", brightness=102, **CT)  # 40%
    now = [1000.0]
    r = _fading(fake_ha, now)
    assert r.apply({"light.a": LampTarget(0, None)}, 600) is True
    await _step(r, now, 1599.0)
    assert fake_ha.state("light.a") == "on" and fake_ha.attr("light.a", "brightness") == 26  # down at the floor (10%)
    await _step(r, now, 1600.0)
    assert fake_ha.state("light.a") == "off" and r.fade is None
    assert not r.by_hand


async def test_lamps_already_there_start_no_fade(fake_ha):
    fake_ha.lamp("light.a", "on", brightness=102, **CT)  # 40% at 2700 K
    now = [1000.0]
    r = _fading(fake_ha, now)
    assert r.apply({"light.a": LampTarget(40, WARM)}, 1200) is False
    assert r.fade is None and not r.fading
    await r.settle()


async def test_a_lamp_already_there_stays_out_of_the_fade(fake_ha):
    fake_ha.lamp("light.b", "on", brightness=102, **CT)
    now = [1000.0]
    r = _fading(fake_ha, now)
    assert r.apply({"light.a": LampTarget(60, WARM), "light.b": LampTarget(40, WARM)}, 1200) is True
    assert set(r.fade.starts) == {"light.a"}
    await _step(r, now, 1600.0)
    assert not _sent(fake_ha, "light.b") and r.targets["light.b"] == LampTarget(40, WARM)
    await _done(r)


async def test_a_lamp_changed_by_hand_leaves_the_fade(fake_ha):
    now = [1000.0]
    r = _fading(fake_ha, now)
    r.apply({"light.a": LampTarget(60, WARM), "light.b": LampTarget(60, WARM)}, 1200)
    await _step(r, now, 1300.0)
    assert _pct(fake_ha, "light.a") == 15 and _pct(fake_ha, "light.b") == 15
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=255, **CT)
    assert r.fade.dropped == {"light.a"} and "light.a" in r.by_hand
    assert r.changes  # saved
    await _step(r, now, 1600.0)
    assert fake_ha.attr("light.a", "brightness") == 255 and _pct(fake_ha, "light.b") == 30
    await _done(r)


async def test_a_lamp_changed_by_hand_in_a_fade_is_said_once(fake_ha):
    now = [1000.0]
    r = _fading(fake_ha, now)
    r.apply({"light.a": LampTarget(60, WARM)}, 1200)
    await _step(r, now, 1300.0)  # 15%
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=255, **CT)
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=200, **CT)
    said = [(e["level"], e["message"]) for e in r.logged if "changed by hand" in e["message"]]
    message = "light.a was changed by hand (Cadence sent 15% at 2700 K, it reports 100% at 2700 K): left as it is until the next look"
    assert said == [("info", message)]
    sent = {"service": "light.turn_on", "data": {"brightness_pct": 15, "color_temp_kelvin": 2700}}
    reported = {"brightness": 100, "colour": {"kelvin": 2700, "hs": None}}
    assert [e["detail"] for e in r.logged] == [{"entity_id": "light.a", "sent": sent, "reported": reported}]
    await _done(r)


async def test_a_late_echo_of_the_previous_step_is_not_by_hand(fake_ha):
    now = [1000.0]
    r = _fading(fake_ha, now)
    r.apply({"light.a": LampTarget(60, WARM)}, 1200)
    await _step(r, now, 1300.0)  # 15%
    await _step(r, now, 1600.0)  # 30%
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=38, **CT)  # 15%, late
    assert r.by_hand == set()
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=77, **CT)  # 30%, the last
    assert r.by_hand == set()
    await _done(r)


async def test_a_report_before_the_first_step_is_not_by_hand(fake_ha):
    fake_ha.lamp("light.a", "on", brightness=102, **CT)
    now = [1000.0]
    r = _fading(fake_ha, now)
    r.apply({"light.a": LampTarget(60, WARM)}, 1200)
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=255, **CT)  # nothing sent to it yet
    assert r.by_hand == set() and r.fade.dropped == set()
    await _done(r)


async def test_a_lamp_that_comes_back_mid_fade_joins_at_the_line(fake_ha):
    now = [1000.0]
    r = _fading(fake_ha, now)
    fake_ha.set("light.a", "unavailable")
    assert r.apply({"light.a": LampTarget(60, WARM), "light.b": LampTarget(60, WARM)}, 1200) is True
    assert r.owed == {"light.a"} and not r.running  # joins whatever `running` says: the next pass would send it anyway
    now[0] = 1600.0
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=255, **CT)
    await r.settle()
    assert _pct(fake_ha, "light.a") == 30
    assert not r.owed and not r.by_hand
    await _step(r, now, 1700.0)  # and follows the fade from there
    assert _pct(fake_ha, "light.a") == 35
    await _done(r)


async def test_an_unreachable_lamp_is_skipped(fake_ha):
    now = [1000.0]
    r = _fading(fake_ha, now)
    r.apply({"light.a": LampTarget(60, WARM), "light.b": LampTarget(60, WARM)}, 1200)
    await _step(r, now, 1300.0)
    await fake_ha.fire("light.a", "unavailable")
    n = len(_sent(fake_ha, "light.a"))
    await _step(r, now, 1600.0)
    assert len(_sent(fake_ha, "light.a")) == n and _pct(fake_ha, "light.b") == 30
    assert not r.by_hand
    await _done(r)


async def test_reconnect_resumes_the_fade(fake_ha):
    fake_ha.lamp("light.b", "on", brightness=102, **CT)  # light.b fades down from 40%
    now = [1000.0]
    r = _fading(fake_ha, now)
    r.apply({"light.a": LampTarget(60, WARM), "light.b": LampTarget(0, WARM)}, 1200)
    await _step(r, now, 1300.0)
    dumped = r.dump()
    assert dumped["fade"]["started"] == 1000.0 and dumped["fade"]["seconds"] == 1200
    assert set(dumped["fade"]["starts"]) == {"light.a", "light.b"}
    await _done(r)  # Cadence stops
    half_way = 1600.0
    r2 = _fading(fake_ha, now)
    r2.load(dumped)
    now[0] = half_way
    r2.resume()
    for eid in ("light.a", "light.b"):  # Home Assistant restarts: every lamp drops off and comes back at its last level
        last = dict(fake_ha.states[eid]["attributes"])
        await fake_ha.fire(eid, "unavailable")
        await fake_ha.fire(eid, "on", **last)
    await r2.step(half_way)
    await r2.settle()
    assert r2.by_hand == set() and r2.fade is not None
    assert _pct(fake_ha, "light.a") == 30  # where the line is, not the target
    assert _pct(fake_ha, "light.b") == 20
    await _done(r2)


async def test_a_lamp_back_just_after_a_resume_is_not_by_hand(fake_ha):
    now = [1000.0]
    r = _fading(fake_ha, now)
    r.load({"targets": {"light.c": {"brightness": 0, "colour": None}}, "by_hand": []})
    r.resume()
    await fake_ha.fire("light.c", "unavailable")
    await fake_ha.fire("light.c", "on", **fake_ha.lamps["light.c"], brightness=255)
    assert r.by_hand == set()  # it says what it was before the reconnect: nobody's doing
    now[0] = 1031.0
    await fake_ha.fire("light.c", "unavailable")
    await fake_ha.fire("light.c", "on", **fake_ha.lamps["light.c"], brightness=255)
    assert r.by_hand == {"light.c"}  # later, back on against an off target: someone switched it on
    await r.settle()


async def test_a_fade_that_ended_while_stopped_lands_once(fake_ha):
    now = [5000.0]
    r2 = _fading(fake_ha, now)
    r2.load(
        {
            "targets": {"light.a": {"brightness": 60, "colour": {"kelvin": 2700}}},
            "by_hand": [],
            "fade": {"started": 1000.0, "seconds": 1200, "starts": {"light.a": {"brightness": 0}}},
        }
    )
    assert r2.fading
    r2.resume()
    await r2.settle()
    assert r2.fade is not None and not _sent(fake_ha, "light.a")  # it waits for the tick, which may bring a new look
    r2.ensure_stepping()  # the engine's tick
    await r2.settle()
    assert _pct(fake_ha, "light.a") == 60 and r2.fade is None
    assert len(_sent(fake_ha, "light.a")) == 1


async def test_a_fade_whose_end_passes_while_home_assistant_is_away_lands_when_it_is_back(fake_ha):
    now = [1000.0]
    r = _fading(fake_ha, now)
    r.apply({"light.a": LampTarget(60, WARM)}, 1200)
    await _step(r, now, 1900.0)
    assert _pct(fake_ha, "light.a") == 45
    # The connection drops: calls fail, and the lamps' last states stay as they were (none goes unavailable).
    fake_ha.connected.clear()
    fake_ha.failing[("light", "turn_on")] = "not connected"
    await _step(r, now, 2201.0)  # a pass after the fade's end
    r.ensure_stepping()  # the engine's ticks go on meanwhile
    await r.settle()
    assert r.fade is not None and not r.logged  # nothing landed into the void, nothing named
    fake_ha.connected.set()
    del fake_ha.failing[("light", "turn_on")]
    now[0] = 2230.0
    r.resume()  # Home Assistant is back; no lamp reports, since none went unavailable
    await r.settle()
    assert r.fade is not None and _pct(fake_ha, "light.a") == 45  # landed by the tick, after any new look
    r.ensure_stepping()  # the engine's tick
    await r.settle()
    assert _pct(fake_ha, "light.a") == 60 and r.fade is None and not r.logged


async def test_a_fade_sends_nothing_while_home_assistant_is_away_and_carries_on_when_it_is_back(fake_ha):
    now = [1000.0]
    r = _fading(fake_ha, now)
    r.apply({"light.a": LampTarget(60, WARM)}, 1200)
    await _step(r, now, 1900.0)
    n = len(_sent(fake_ha, "light.a"))
    fake_ha.connected.clear()
    await _step(r, now, 2000.0)  # the line has moved on to 50%
    r.ensure_stepping()  # a tick
    await r.settle()
    assert len(_sent(fake_ha, "light.a")) == n and _pct(fake_ha, "light.a") == 45 and r.fade is not None
    fake_ha.connected.set()
    r.resume()
    await _step(r, now, 2000.0)
    assert _pct(fake_ha, "light.a") == 50  # from where the line is now
    await _done(r)


async def test_a_fade_resumed_with_no_loop_running_steps_once_one_is(fake_ha):
    now = [1600.0]
    r = _fading(fake_ha, now)
    r.load(
        {
            "targets": {"light.a": {"brightness": 60, "colour": {"kelvin": 2700}}},
            "by_hand": [],
            "fade": {"started": 1000.0, "seconds": 1200, "starts": {"light.a": {"brightness": 0}}},
        }
    )
    await asyncio.to_thread(r.resume)  # as the engine does at start-up, before its event loop runs
    await r.settle()
    assert not _sent(fake_ha, "light.a")
    r.ensure_stepping()  # the engine's tick
    await asyncio.sleep(0.01)  # the first pass
    await r.settle()
    assert _pct(fake_ha, "light.a") == 30
    await _done(r)


async def test_bad_saved_plan_is_dropped(fake_ha, caplog):
    for raw in (
        {"fade": {"started": "x"}},
        {"fade": {"started": 1, "seconds": 600, "starts": {"light.gone": {"brightness": 5}}}},
        {"targets": 7},
        "junk",
    ):
        caplog.clear()
        r = _runner(fake_ha)
        with caplog.at_level(logging.WARNING, logger=lamp_runner.__name__):
            r.load(raw)
            r.resume()
            await r.settle()
        assert r.fade is None
        assert len([rec for rec in caplog.records if rec.levelno == logging.WARNING]) <= 1, raw


async def test_a_bad_saved_plan_costs_only_the_fade(fake_ha, caplog):
    r = _runner(fake_ha)
    with caplog.at_level(logging.WARNING, logger=lamp_runner.__name__):
        r.load(
            {
                "targets": {"light.a": {"brightness": 60, "colour": {"kelvin": 2700}}},
                "by_hand": ["light.a"],
                "fade": {"started": 1000.0, "seconds": "x", "starts": {"light.a": {"brightness": 0}}},
            }
        )
    assert r.fade is None
    assert r.targets == {"light.a": LampTarget(60, WARM)} and r.by_hand == {"light.a"}
    assert [rec.getMessage() for rec in caplog.records] == ["the stored lamp fade could not be read; it is not carried on"]


async def test_a_hold_ends_the_fade_where_it_is(fake_ha):
    now = [1000.0]
    r = _fading(fake_ha, now)
    r.apply({"light.a": LampTarget(60, WARM)}, 1200)
    await _step(r, now, 1600.0)
    r.changes.clear()
    r.stop()
    await r.settle()
    assert r.fade is None and not r.fading and r.changes  # saved
    assert _pct(fake_ha, "light.a") == 30


async def test_a_restore_takes_its_lamps_from_a_try_still_checking_them(fake_ha, slow_checks):
    for eid in ("light.a", "light.b"):
        fake_ha.lamp(eid, "on", brightness=102, **CT)  # 40%
    now = [1000.0]
    r = _fading(fake_ha, now)
    before = {e: read_level(fake_ha.states[e]) for e in ("light.a", "light.b")}
    r.apply({"light.a": LampTarget(0, None), "light.b": LampTarget(0, None)}, 600)  # the fade-off
    r.try_now({"light.a": LampTarget(100, None), "light.b": LampTarget(0, None)})  # a Try: light.a up, light.b off
    await asyncio.sleep(0.1)  # sent; the Try's first check is still to come
    assert fake_ha.state("light.b") == "off"
    seen: list[str] = []
    fake_ha.on_state(lambda e, old, new: seen.append(new["state"]) if e == "light.b" else None)
    r.restore(before, {"light.a"})  # light.a was changed by hand: the others go back as they were
    await r.settle()
    assert seen == ["on"] and fake_ha.attr("light.b", "brightness") == 102  # put back once, not fought over
    assert not r.logged


async def test_a_new_look_ends_the_fade(fake_ha):
    now = [1000.0]
    r = _fading(fake_ha, now)
    r.apply({"light.a": LampTarget(60, WARM)}, 1200)
    await _step(r, now, 1600.0)
    assert r.apply({"light.a": LampTarget(0, None)}) is False
    await r.settle()
    assert r.fade is None and fake_ha.state("light.a") == "off"


async def test_dry_run_starts_no_fade_and_says_so_once(fake_ha):
    r = _runner(fake_ha, dry=True)
    assert r.apply({"light.a": LampTarget(60, WARM), "light.b": LampTarget(60, WARM)}, 1200) is False
    await r.settle()
    assert r.fade is None and not [c for c in fake_ha.calls if c[0] == "light"]
    assert [e["message"] for e in r.logged] == ["DRY RUN — would fade 2 lamps over 20 min"]


async def test_a_tone_step_waits_for_100_kelvin(fake_ha):
    fake_ha.lamp("light.a", "on", brightness=102, **CT)  # 40% at 2700 K
    now = [1000.0]
    r = _fading(fake_ha, now)
    assert r.apply({"light.a": LampTarget(40, LampColour(kelvin=3700))}, 1000) is True  # 1 K a second, brightness held
    await _step(r, now, 1099.0)  # 99 K along
    assert not _sent(fake_ha, "light.a")
    await _step(r, now, 1100.0)  # 100 K along
    assert len(_sent(fake_ha, "light.a")) == 1 and fake_ha.attr("light.a", "color_temp_kelvin") == 2800
    await _done(r)


async def test_a_colour_step_waits_for_5_degrees_of_hue(fake_ha):
    fake_ha.lamp("light.a", "on", modes=("hs",), brightness=102, color_mode="hs", hs_color=[0.0, 100.0])
    now = [1000.0]
    r = _fading(fake_ha, now)
    assert r.apply({"light.a": LampTarget(40, LampColour(hs=(100.0, 100.0)))}, 1000) is True  # 0.1 degree a second
    await _step(r, now, 1049.0)  # 4.9 degrees along
    assert not _sent(fake_ha, "light.a")
    await _step(r, now, 1050.0)  # 5 degrees along
    assert len(_sent(fake_ha, "light.a")) == 1 and fake_ha.attr("light.a", "hs_color") == [5.0, 100.0]
    await _done(r)


async def test_a_colour_lamp_without_the_tone_mode_follows_a_tone_fade(fake_ha):
    # Home Assistant shows the fade's kelvin as a colour on this lamp: that is not someone's doing
    fake_ha.lamp("light.a", "on", modes=("hs",), brightness=26, color_mode="hs", hs_color=[200.0, 40.0])  # 10%
    now = [1000.0]
    r = _fading(fake_ha, now)
    assert r.apply({"light.a": LampTarget(80, WARM)}, 600) is True
    for t in (1060.0, 1120.0, 1180.0):
        await _step(r, now, t)
    assert _pct(fake_ha, "light.a") == 31 and fake_ha.attr("light.a", "color_mode") == "hs"
    assert not r.by_hand and r.fade.dropped == set()
    await _step(r, now, 1601.0)
    assert _pct(fake_ha, "light.a") == 80 and r.fade is None
    assert not r.by_hand and not r.logged  # landed and checked: nothing re-sent, nothing named


def _dry(r: LampRunner) -> list[bool]:
    """Let the test switch dry run on and off: set `[0]` of the list returned."""
    dry = [False]
    r.is_dry_run = lambda: dry[0]
    return dry


def _dry_lines(r: LampRunner) -> list[str]:
    return [e["message"] for e in r.logged if e["message"].startswith("DRY RUN")]


async def test_dry_run_switched_on_mid_fade_sends_nothing_more(fake_ha):
    now = [1000.0]
    r = _fading(fake_ha, now)
    dry = _dry(r)
    r.apply({"light.a": LampTarget(60, WARM)}, 1200)
    await _step(r, now, 1300.0)
    n = len(_sent(fake_ha, "light.a"))
    dry[0] = True
    for t in (1600.0, 1700.0, 1800.0):
        await _step(r, now, t)
    assert len(_sent(fake_ha, "light.a")) == n and _pct(fake_ha, "light.a") == 15
    assert r.fade is not None  # the plan stays: the line moves on with the clock
    assert _dry_lines(r) == ["DRY RUN — would carry on fading 1 lamp (10 min left)"]
    await _done(r)


async def test_dry_run_switched_off_again_the_lamp_joins_at_the_line(fake_ha):
    now = [1000.0]
    r = _fading(fake_ha, now)
    dry = _dry(r)
    r.apply({"light.a": LampTarget(60, WARM)}, 1200)
    await _step(r, now, 1300.0)
    dry[0] = True
    await _step(r, now, 1600.0)
    await _step(r, now, 1797.0)
    dry[0] = False
    await _step(r, now, 1800.0)  # 3 s after the last dry pass: nothing was sent then, so nothing holds it back
    assert _pct(fake_ha, "light.a") == 40
    assert len(_dry_lines(r)) == 1
    await _done(r)


async def test_a_fade_that_ends_in_a_dry_run_lands_when_it_is_over(fake_ha):
    now = [1000.0]
    r = _fading(fake_ha, now)
    dry = _dry(r)
    r.apply({"light.a": LampTarget(60, WARM)}, 1200)
    await _step(r, now, 1300.0)
    dry[0] = True
    await _step(r, now, 2300.0)  # past the end
    assert r.fade is not None and _pct(fake_ha, "light.a") == 15
    dry[0] = False
    await _step(r, now, 2301.0)
    assert r.fade is None and _pct(fake_ha, "light.a") == 60


async def test_a_saved_plan_resumed_in_a_dry_run_sends_nothing(fake_ha):
    now = [1600.0]
    r = _fading(fake_ha, now)
    dry = _dry(r)
    dry[0] = True
    r.load(
        {
            "targets": {"light.a": {"brightness": 60, "colour": {"kelvin": 2700}}, "light.b": {"brightness": 60, "colour": {"kelvin": 2700}}},
            "by_hand": [],
            "fade": {"started": 1000.0, "seconds": 1200, "starts": {"light.a": {"brightness": 0}, "light.b": {"brightness": 0}}},
        }
    )
    r.resume()
    await _step(r, now, 1600.0)
    await fake_ha.fire("light.b", "unavailable")
    await fake_ha.fire("light.b", "on", **fake_ha.lamps["light.b"], brightness=255, **CT)  # comes back: nothing sent either
    await _step(r, now, 1700.0)
    assert not [c for c in fake_ha.calls if c[0] == "light"]
    assert r.fade is not None and not r.by_hand
    assert _dry_lines(r) == ["DRY RUN — would carry on fading 2 lamps (10 min left)"]
    await _done(r)


# ---------------------------------------------------------------------- in the engine


async def test_chapter_fade_moves_the_lamps_and_sets_transition(engine, fake_ha):
    _lamps(engine, fake_ha, fade=20)
    _freeze(engine, NINE)
    await engine.tick()
    assert engine.lamps.fading and engine.look_on.transition["what"] == "chapter"  # no Lutron fade is needed for it
    assert not engine.exec.lutron_fades
    assert engine.store.get(KIND_RUNTIME, "state")["lamps"]["fade"]["seconds"] == 1200
    await asyncio.sleep(0.01)  # the fade's first pass, in the background
    await engine.lamps.settle()
    assert _pct(fake_ha, "light.a") == 10  # on at the floor
    await _done(engine.lamps)


async def test_a_hold_stops_the_lamp_fade(engine, fake_ha):
    _lamps(engine, fake_ha, fade=20)
    _freeze(engine, NINE)
    await engine.tick()
    assert engine.lamps.fading
    engine.hold.begin("test")
    assert not engine.lamps.fading
    assert engine.store.get(KIND_RUNTIME, "state")["lamps"]["fade"] is None
    await engine.lamps.settle()


async def test_the_lamp_fade_survives_a_restart(engine, fake_ha, store, tmp_path):
    _lamps(engine, fake_ha, fade=20)
    _freeze(engine, NINE)
    await engine.tick()
    await engine.stop()  # the add-on stops
    await engine.lamps.settle()
    engine.on_connection(False)  # then its websocket closes
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=255, **CT)  # and a lamp reports on the way out
    saved = engine.store.get(KIND_RUNTIME, "state")["lamps"]
    assert saved["fade"] is not None and saved["fade"]["seconds"] == 1200 and saved["by_hand"] == []
    second = Engine(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)  # type: ignore[arg-type]
    second.on_connection(True)
    assert second.lamps.fading and second.lamps.fade.seconds == 1200
    assert second.lamps.by_hand == set() and second.lamps.fade.dropped == set()
    await _done(second.lamps)


async def test_a_reconnect_keeps_the_transition_of_a_lamp_fade(engine, fake_ha):
    _lamps(engine, fake_ha, fade=20)
    _freeze(engine, NINE)
    await engine.tick()
    assert engine.look_on.transition["what"] == "chapter"
    engine.on_connection(False)
    engine.on_connection(True)
    assert engine.lamps.fading and engine.look_on.transition["what"] == "chapter"
    await _done(engine.lamps)


async def test_a_lamp_error_never_stops_the_tick(engine, fake_ha, monkeypatch, caplog):
    def broken():
        raise RuntimeError("lamp stepping broke")

    _lamps(engine, fake_ha)
    _freeze(engine, NINE)
    monkeypatch.setattr(engine.lamps, "ensure_stepping", broken)
    with caplog.at_level(logging.WARNING):
        await engine.tick()
    assert engine.last_status is not None and engine.look_on.record["chapter_id"] == "daytime_am"
    assert any(rec.getMessage() == "the lamp fade could not be carried on" for rec in caplog.records)
    await engine.lamps.settle()


@pytest.fixture
def restarted_mid_fade(store):
    """What a Cadence stopped half-way through a 20-minute lamp fade saved: the look applied, the fade's plan."""
    store.put(
        KIND_RUNTIME,
        "state",
        {
            "applied": {"date": "2026-09-22", "chapter_id": "daytime_am", "variant_key": "sunny", "at": NINE.isoformat()},
            "lamps": {
                "targets": {"light.a": {"brightness": 40, "colour": {"kelvin": 2700}}, "light.b": {"brightness": 0, "colour": {"kelvin": 2700}}},
                "by_hand": [],
                "fade": {"started": time.time() - 600, "seconds": 1200, "starts": {"light.a": {"brightness": 0}}},
            },
        },
    )


async def test_the_tick_carries_on_a_fade_resumed_at_start_up(restarted_mid_fade, engine, fake_ha):
    # The engine fixture connects from plain code, with no event loop running: the fade waits for the first tick.
    assert engine.lamps.fading
    _lamps(engine, fake_ha, fade=20)
    _freeze(engine, NINE)
    await engine.tick()
    assert not [c for c in fake_ha.calls if c[0] == "scene"]  # the look was applied before the restart
    await asyncio.sleep(0.01)  # the fade's first pass
    await engine.lamps.settle()
    assert _pct(fake_ha, "light.a") == 20  # half-way along its line
    await _done(engine.lamps)


def _ended_while_stopped(store, applied_on: str, target: int) -> None:
    """What a Cadence stopped in the last minutes of a 20-minute lamp fade saved (light.a fading up from off to
    `target`, the look applied on `applied_on`); the fade has ended since."""
    load_seed(store, "starter")
    store.put(
        KIND_RUNTIME,
        "state",
        {
            "applied": {"date": applied_on, "chapter_id": "daytime_am", "variant_key": "sunny", "at": NINE.isoformat()},
            "lamps": {
                "targets": {"light.a": {"brightness": target, "colour": {"kelvin": 2700}}, "light.b": {"brightness": 0, "colour": {"kelvin": 2700}}},
                "by_hand": [],
                "fade": {"started": time.time() - 1500, "seconds": 1200, "starts": {"light.a": {"brightness": 0}}},
            },
        },
    )


async def _first_tick_before_the_connection(engine, fake_ha) -> None:
    """As at a real start-up: the first tick runs before the websocket is up, with no states read yet. Then Home
    Assistant answers. (With no sensors the sky is read as it was last: sunny here, so the variant stays.)"""
    engine.daylight.sky.load({"level": "sunny"})  # as restored from the runtime saved before the stop
    states, fake_ha.states = fake_ha.states, {}
    fake_ha.connected.clear()
    await engine.tick()
    fake_ha.states = states
    fake_ha.connected.set()


async def test_a_fade_that_ended_while_stopped_lands_once_home_assistant_answers(store, fake_ha, tmp_path):
    _ended_while_stopped(store, "2026-09-22", 40)  # the look of today's chapter: nothing new to apply
    engine = Engine(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)  # type: ignore[arg-type]
    _lamps(engine, fake_ha, fade=20)
    fake_ha.lamp("light.a", "on", brightness=77, **CT)  # 30%: where the fade had it when Cadence stopped
    _freeze(engine, NINE)
    await _first_tick_before_the_connection(engine, fake_ha)
    assert engine.lamps.fading and engine.store.get(KIND_RUNTIME, "state")["lamps"]["fade"] is not None
    engine.on_connection(True)
    await asyncio.sleep(0.01)
    await engine.tick()
    await engine.lamps.settle()
    assert _pct(fake_ha, "light.a") == 40 and not engine.lamps.fading
    assert len(_sent(fake_ha, "light.a")) == 1  # landed once
    assert engine.store.get(KIND_RUNTIME, "state")["lamps"]["fade"] is None


@pytest.mark.parametrize("tick_first", [False, True], ids=["connected_first", "tick_first"])
async def test_a_new_look_at_start_up_supersedes_a_fade_that_ended_while_stopped(store, fake_ha, tmp_path, tick_first):
    _ended_while_stopped(store, "2026-09-21", 80)  # yesterday's look: today's chapter is applied at the first tick
    engine = Engine(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)  # type: ignore[arg-type]
    _lamps(engine, fake_ha)  # today's look: light.a to 40%, as a burst
    fake_ha.lamp("light.a", "on", brightness=153, **CT)  # 60%: where the old fade had it
    _freeze(engine, NINE)
    if tick_first:
        await _first_tick_before_the_connection(engine, fake_ha)
    engine.on_connection(True)
    await asyncio.sleep(0.01)  # the engine wakes for its tick a moment after the connection is up
    await engine.tick()
    await engine.lamps.settle()
    assert _pct(fake_ha, "light.a") == 40 and not engine.lamps.fading
    assert [c[3] for c in _sent(fake_ha, "light.a")] == [{"brightness_pct": 40, "color_temp_kelvin": 2700}]  # never the old 80%
    assert engine.store.get(KIND_RUNTIME, "state")["lamps"]["fade"] is None


async def test_a_lamp_error_never_stops_the_rest_of_a_state_change(engine, fake_ha, monkeypatch, caplog):
    _lamps(engine, fake_ha)

    def broken(*_args):
        raise RuntimeError("lamp state broke")

    monkeypatch.setattr(engine.lamps, "on_state", broken)
    s = engine.settings()
    s.motion_entity = "light.a"  # watched as well: the rest of the state change must still run
    engine.save_settings(s)
    with caplog.at_level(logging.WARNING):
        await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=255, **CT)
    assert "light.a" in engine.sensors.motion_last_on  # the rest of the state change ran
    assert any(rec.levelno == logging.WARNING and "lamp" in rec.getMessage() for rec in caplog.records)


async def test_only_a_light_is_looked_for_among_the_lamps(engine, fake_ha, monkeypatch):
    _lamps(engine, fake_ha)
    asked: list[str] = []
    watched = engine.lamps.watched
    monkeypatch.setattr(engine.lamps, "watched", lambda: asked.append("watched") or watched())
    await fake_ha.fire("sensor.lux", "400", device_class="illuminance")
    await fake_ha.fire("binary_sensor.motion", "on")
    await fake_ha.fire("scene.welcome", "2026-12-16T12:00:00+00:00")
    assert asked == []  # every other state change in Home Assistant passes the lamps by
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=255, **CT)
    assert asked == ["watched"]


# ----------------------------------------------------------------------------- the look sent again during its own fade
async def _again(r: LampRunner, now: list[float], t: float, targets: dict) -> None:
    """The look of the fade under way is sent again at `t`, over what is left of the fade's 1200 seconds from 1000."""
    now[0] = t
    assert r.apply_again(targets, 2200.0 - t) is True
    await r.settle()


async def test_a_look_sent_again_leaves_each_lamp_on_its_line(fake_ha):
    """light.a has missed its steps, light.b cannot be reached, and a lamp that was at its level when the fade began
    has gone off meanwhile: the first two go on from their place on the line, the third comes up over what is left."""
    now = [1000.0]
    r = _fading(fake_ha, now)
    fake_ha.lamp("light.there", "on", brightness=153, **CT)
    targets = {e: LampTarget(60, WARM) for e in ("light.a", "light.b", "light.there")}
    r.apply(targets, 1200)
    assert set(r.fade.starts) == {"light.a", "light.b"}
    fake_ha.set("light.b", "unavailable")
    fake_ha.set("light.there", "off", **fake_ha.lamps["light.there"])
    await _again(r, now, 1600.0, targets)
    assert _pct(fake_ha, "light.a") == 30 and r.fade.ends == 2200.0
    assert _sent(fake_ha, "light.there") == [] and r.owed == {"light.b"}
    await fake_ha.fire("light.b", "off", **fake_ha.lamps["light.b"])  # back: it joins at the line, not at the end
    await r.settle()
    assert _pct(fake_ha, "light.b") == 30
    await _step(r, now, 1900.0)
    assert [_pct(fake_ha, e) for e in ("light.a", "light.b", "light.there")] == [45, 45, 30]
    await _step(r, now, 2200.0)
    assert [_pct(fake_ha, e) for e in targets] == [60, 60, 60] and r.fade is None


async def test_a_look_sent_again_when_none_of_its_lamps_can_be_reached_still_fades(fake_ha):
    """Just after a power cut: the lamps come back one by one, each at its place on the line, those going off too."""
    now = [1000.0]
    r = _fading(fake_ha, now)
    fake_ha.lamp("light.out", "on", brightness=255, **CT)
    targets = {"light.a": LampTarget(60, WARM), "light.out": LampTarget(0, None)}
    r.apply(targets, 1200)
    for eid in targets:
        fake_ha.set(eid, "unavailable")
    await _again(r, now, 1600.0, targets)
    assert set(r.fade.starts) == {"light.a", "light.out"}
    await fake_ha.fire("light.a", "off", **fake_ha.lamps["light.a"])
    await fake_ha.fire("light.out", "on", **{**fake_ha.lamps["light.out"], "brightness": 255, **CT})
    await r.settle()
    assert (_pct(fake_ha, "light.a"), _pct(fake_ha, "light.out")) == (30, 50) and not r.by_hand
    await _done(r)


async def test_a_lamp_changed_just_after_its_look_was_sent_again_is_someones(fake_ha):
    now = [1000.0]
    r = _fading(fake_ha, now)
    targets = {"light.a": LampTarget(60, WARM)}
    r.apply(targets, 1200)
    await _again(r, now, 1600.0, targets)  # it is sent its place on the line
    await fake_ha.fire("light.a", "on", **{**fake_ha.lamps["light.a"], "brightness": 255, **CT})
    assert r.by_hand == {"light.a"}
    await _done(r)


async def test_a_look_sent_again_takes_back_a_lamp_changed_by_hand(fake_ha):
    """As any look does: from where it is now, over what is left."""
    now = [1000.0]
    r = _fading(fake_ha, now)
    targets = {"light.a": LampTarget(60, WARM), "light.b": LampTarget(60, WARM)}
    r.apply(targets, 1200)
    await _step(r, now, 1300.0)
    await fake_ha.fire("light.a", "on", **{**fake_ha.lamps["light.a"], "brightness": 255, **CT})
    assert r.by_hand == {"light.a"}
    await _again(r, now, 1600.0, targets)
    assert not r.by_hand and _pct(fake_ha, "light.a") == 100  # nothing sent to it yet
    await _step(r, now, 1900.0)
    assert (_pct(fake_ha, "light.a"), _pct(fake_ha, "light.b")) == (80, 45)
    await _done(r)
