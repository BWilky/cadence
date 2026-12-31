"""Lamp level maths: capabilities, targets, commands, "is it there" and the fade line."""

from cadence.engine.sending.lamps import (
    SWITCH_CAPS,
    LampCaps,
    LampTarget,
    along,
    caps_of,
    command,
    domain_of,
    is_there,
    min_percent_of,
    read_level,
    resolve,
)
from cadence.models import LampColour, LampGroup, LampLevel, LampScene

TW = {"supported_color_modes": ["color_temp"], "min_color_temp_kelvin": 2700, "max_color_temp_kelvin": 5000}
RGB = {"supported_color_modes": ["color_temp", "rgbww"], "min_color_temp_kelvin": 2200, "max_color_temp_kelvin": 6500}


def test_caps():
    assert caps_of({"supported_color_modes": ["onoff"]}) == LampCaps(False, False, False, None, None)
    assert caps_of(TW) == LampCaps(True, True, False, 2700, 5000)
    assert caps_of(RGB).colour and caps_of({}).dim
    assert caps_of({"supported_color_modes": ["brightness"]}) == LampCaps(True, False, False, None, None)
    assert caps_of({"supported_color_modes": ["white"]}).dim
    assert caps_of({"supported_color_modes": ["xy"]}) == LampCaps(True, True, True, None, None, kelvin_as_hs=True)
    assert not caps_of(RGB).kelvin_as_hs and not caps_of(TW).kelvin_as_hs
    assert caps_of({}) == LampCaps(True, False, False, None, None)


def test_read_level():
    on = {"state": "on", "attributes": {"brightness": 102, "color_mode": "color_temp", "color_temp_kelvin": 2700}}
    assert read_level(on) == LampLevel(brightness=40, colour=LampColour(kelvin=2700))
    assert read_level({"state": "off", "attributes": {}}) == LampLevel(brightness=0)
    assert read_level({"state": "on", "attributes": {"brightness": 1}}).brightness == 1
    assert read_level({"state": "on", "attributes": {}}).brightness == 100
    hs = {"state": "on", "attributes": {"brightness": 255, "color_mode": "hs", "hs_color": [30.5, 80.0]}}
    assert read_level(hs) == LampLevel(brightness=100, colour=LampColour(hs=(30.5, 80.0)))
    assert read_level({"state": "on", "attributes": {"brightness": 255, "color_mode": "brightness"}}).colour is None


def test_missing_state_is_unreachable():
    assert read_level(None) is None and read_level({"state": "unavailable", "attributes": {}}) is None
    assert read_level({"state": "unknown", "attributes": {}}) is None
    assert not is_there(None, LampTarget(40, None), caps_of(TW))


def test_resolve_tone_floor_order_and_ungrouped():
    g = [LampGroup(id="g", name="G", entities=["light.a", "light.b"], min_percent=10)]
    one = LampScene(id="1", name="1", tone=LampColour(kelvin=2700), levels={
        "light.a": LampLevel(brightness=3), "light.b": LampLevel(brightness=50, colour=LampColour(kelvin=4000)),
        "light.z": LampLevel(brightness=50)})
    two = LampScene(id="2", name="2", levels={"light.a": LampLevel(brightness=0)})
    assert resolve([one], g) == {"light.a": LampTarget(10, LampColour(kelvin=2700)), "light.b": LampTarget(50, LampColour(kelvin=4000))}
    assert resolve([one, two], g)["light.a"] == LampTarget(0, None)


def test_min_percent_of():
    g = [LampGroup(id="g", name="G", entities=["light.a", "light.b"], min_percent=10),
         LampGroup(id="h", name="H", entities=["light.c"], min_percent=1)]
    assert min_percent_of(g) == {"light.a": 10, "light.b": 10, "light.c": 1}


def test_command_gives_a_lamp_only_what_it_can_do():
    assert command(LampTarget(0, None), caps_of(TW)) == ("turn_off", {})
    assert command(LampTarget(40, LampColour(kelvin=2000)), caps_of(TW)) == ("turn_on", {"brightness_pct": 40, "color_temp_kelvin": 2700})
    assert command(LampTarget(40, LampColour(hs=(30, 80))), caps_of(TW)) == ("turn_on", {"brightness_pct": 40})
    assert command(LampTarget(40, LampColour(hs=(30, 80))), caps_of(RGB))[1]["hs_color"] == [30, 80]
    assert command(LampTarget(40, None), caps_of({"supported_color_modes": ["onoff"]})) == ("turn_on", {})
    assert command(LampTarget(40, LampColour(kelvin=9000)), caps_of(RGB))[1]["color_temp_kelvin"] == 6500
    assert command(LampTarget(40, LampColour(kelvin=3000)), caps_of({"supported_color_modes": ["brightness"]})) == ("turn_on", {"brightness_pct": 40})


def test_is_there_tolerances():
    c = caps_of(TW)
    t = LampTarget(40, LampColour(kelvin=2700))
    assert is_there(LampLevel(brightness=42, colour=LampColour(kelvin=2790)), t, c)
    assert not is_there(LampLevel(brightness=43, colour=LampColour(kelvin=2700)), t, c)
    assert not is_there(LampLevel(brightness=40, colour=LampColour(kelvin=2900)), t, c)
    assert not is_there(LampLevel(brightness=0), t, c)
    hs = LampTarget(40, LampColour(hs=(355, 80)))
    assert is_there(LampLevel(brightness=40, colour=LampColour(hs=(3, 75))), hs, caps_of(RGB))   # hue wraps
    assert is_there(LampLevel(brightness=40, colour=LampColour(kelvin=4000)), hs, c)             # TW lamp: colour not asked of it
    assert not is_there(LampLevel(brightness=40, colour=LampColour(hs=(30, 80))), hs, caps_of(RGB))
    assert not is_there(LampLevel(brightness=40, colour=LampColour(hs=(355, 60))), hs, caps_of(RGB))


def test_a_colour_lamp_without_the_tone_mode_is_there_for_a_tone_by_its_brightness():
    # Home Assistant shows a kelvin as a colour on a lamp without the color_temp mode: that colour is not compared
    hs_only = caps_of({"supported_color_modes": ["hs"]})
    warm = LampTarget(40, LampColour(kelvin=2700))
    shown = LampColour(hs=(28.0, 65.0))
    assert is_there(LampLevel(brightness=40, colour=shown), warm, hs_only)
    assert not is_there(LampLevel(brightness=60, colour=shown), warm, hs_only)  # brightness and on/off still decide
    assert not is_there(LampLevel(brightness=0), warm, hs_only)
    # a lamp with the color_temp mode showing a colour where a tone was asked has not arrived
    assert not is_there(LampLevel(brightness=40, colour=shown), warm, caps_of(RGB))


def test_is_there_off_and_clamped_kelvin():
    c = caps_of(TW)
    assert is_there(LampLevel(brightness=0), LampTarget(0, None), c)
    assert not is_there(LampLevel(brightness=5), LampTarget(0, None), c)
    # asked for 2000 K, the lamp can only do 2700 K: that is "there"
    assert is_there(LampLevel(brightness=40, colour=LampColour(kelvin=2700)), LampTarget(40, LampColour(kelvin=2000)), c)
    # an on/off lamp is there when it is on, whatever the brightness asked
    assert is_there(LampLevel(brightness=100), LampTarget(40, None), caps_of({"supported_color_modes": ["onoff"]}))


def test_along():
    off, t = LampLevel(brightness=0), LampTarget(60, LampColour(kelvin=2700))
    assert along(off, t, 0.0, 10).brightness == 0
    assert along(off, t, 0.01, 10) == LampTarget(10, LampColour(kelvin=2700))
    assert along(off, t, 0.5, 10).brightness == 30 and along(off, t, 1.0, 10) == t
    warm = LampLevel(brightness=50, colour=LampColour(kelvin=2700))
    assert along(warm, LampTarget(50, LampColour(kelvin=4700)), 0.5, 1).colour == LampColour(kelvin=3700)
    assert along(LampLevel(brightness=50, colour=LampColour(hs=(350, 50))), LampTarget(50, LampColour(hs=(10, 50))), 0.5, 1).colour.hs[0] in (0, 360)
    down = along(LampLevel(brightness=40), LampTarget(0, None), 0.99, 10)
    assert down.brightness == 10          # holds at the floor until the end, then off
    assert along(LampLevel(brightness=40), LampTarget(0, None), 1.0, 10) == LampTarget(0, None)
    assert along(LampLevel(brightness=0), LampTarget(0, None), 0.5, 10).brightness == 0


def test_along_colour_kinds():
    start = LampLevel(brightness=50, colour=LampColour(kelvin=2700))
    target = LampTarget(50, LampColour(hs=(100, 40)))
    assert along(start, target, 0.3, 1).colour == LampColour(hs=(100, 40))     # different kinds: target's from the first step
    assert along(LampLevel(brightness=50), target, 0.3, 1).colour == LampColour(hs=(100, 40))
    assert along(start, LampTarget(50, None), 0.3, 1).colour is None            # nothing asked: leave it
    mid = along(LampLevel(brightness=50, colour=LampColour(hs=(10, 20))), LampTarget(50, LampColour(hs=(350, 60))), 0.5, 1).colour
    assert mid.hs[1] == 40 and mid.hs[0] in (0, 360)


def test_a_switch_is_on_at_any_level_above_nothing_and_off_at_nothing():
    assert domain_of("switch.s") == "switch" and domain_of("light.a") == "light"
    on, off = LampLevel(brightness=100, colour=None), LampLevel(brightness=0)
    assert read_level({"state": "on", "attributes": {}}) == on and read_level({"state": "off", "attributes": {}}) == off
    assert is_there(on, LampTarget(30, LampColour(kelvin=2700)), SWITCH_CAPS)  # any level above 0 is on
    assert not is_there(off, LampTarget(30, None), SWITCH_CAPS) and not is_there(on, LampTarget(0, None), SWITCH_CAPS)
    assert is_there(off, LampTarget(0, None), SWITCH_CAPS)
    # a fade up switches on at its first step, one down switches off only when it lands
    assert command(along(off, LampTarget(100, None), 0.01, 1), SWITCH_CAPS) == ("turn_on", {})
    assert command(along(on, LampTarget(0, None), 0.99, 1), SWITCH_CAPS) == ("turn_on", {})
    assert command(along(on, LampTarget(0, None), 1.0, 1), SWITCH_CAPS) == ("turn_off", {})
