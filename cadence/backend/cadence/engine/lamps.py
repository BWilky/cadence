"""Lamp level maths: what a lamp can do, what a scene asks of it, and how far along a fade it is.

Pure functions, no I/O. A lamp is any `light.` entity; levels are percentages, colours are either
a kelvin or a hue and saturation.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..models import LampColour, LampGroup, LampLevel, LampScene

_COLOUR_MODES = {"hs", "rgb", "rgbw", "rgbww", "xy"}
_DIM_MODES = {"brightness", "white", "color_temp"} | _COLOUR_MODES

# "There" tolerances: how close a lamp's reading must be to count as having arrived.
BRIGHTNESS_TOLERANCE = 2
KELVIN_TOLERANCE = 100
HUE_TOLERANCE = 10
SATURATION_TOLERANCE = 10


@dataclass(frozen=True)
class LampCaps:
    dim: bool
    tone: bool
    colour: bool
    min_kelvin: int | None
    max_kelvin: int | None


@dataclass(frozen=True)
class LampTarget:
    brightness: int
    colour: LampColour | None  # resolved; None = leave the colour alone


def caps_of(attrs: dict) -> LampCaps:
    """What a light can do, from its `supported_color_modes` and kelvin range."""
    modes = set(attrs.get("supported_color_modes") or [])
    colour = bool(modes & _COLOUR_MODES)
    tone = "color_temp" in modes or colour
    dim = bool(modes & _DIM_MODES) or not modes
    return LampCaps(
        dim=dim,
        tone=tone,
        colour=colour,
        min_kelvin=attrs.get("min_color_temp_kelvin"),
        max_kelvin=attrs.get("max_color_temp_kelvin"),
    )


def read_level(state: dict | None) -> LampLevel | None:
    """A lamp's live level from its state object; None when it cannot be reached."""
    if not state or state.get("state") in (None, "unavailable", "unknown"):
        return None
    if state["state"] == "off":
        return LampLevel(brightness=0)
    attrs = state.get("attributes") or {}
    raw = attrs.get("brightness")
    brightness = 100 if raw is None else min(100, max(1, round(raw / 255 * 100)))
    mode = attrs.get("color_mode")
    colour: LampColour | None = None
    if mode == "color_temp" and attrs.get("color_temp_kelvin") is not None:
        colour = LampColour(kelvin=min(10000, max(1000, round(attrs["color_temp_kelvin"]))))
    elif mode in _COLOUR_MODES and attrs.get("hs_color") is not None:
        hue, sat = attrs["hs_color"]
        colour = LampColour(hs=(min(360.0, max(0.0, float(hue))), min(100.0, max(0.0, float(sat)))))
    return LampLevel(brightness=brightness, colour=colour)


def min_percent_of(groups: list[LampGroup]) -> dict[str, int]:
    """Each lamp's lowest on level: its group's `min_percent` (the highest, if it is in several)."""
    floors: dict[str, int] = {}
    for group in groups:
        for entity in group.entities:
            floors[entity] = max(floors.get(entity, 1), group.min_percent)
    return floors


def resolve(scenes: list[LampScene], groups: list[LampGroup]) -> dict[str, LampTarget]:
    """The target of every grouped lamp the scenes mention; later scenes win."""
    floors = min_percent_of(groups)
    targets: dict[str, LampTarget] = {}
    for scene in scenes:
        for entity, level in scene.levels.items():
            floor = floors.get(entity)
            if floor is None:
                continue
            brightness = level.brightness
            if 0 < brightness < floor:
                brightness = floor
            targets[entity] = LampTarget(brightness, level.colour or scene.tone)
    return targets


def _kelvin_for(colour: LampColour, caps: LampCaps) -> int | None:
    """The kelvin to ask of this lamp, clamped to its range; None if the lamp cannot do tone."""
    if colour.kelvin is None or not (caps.tone or caps.colour):
        return None
    kelvin = colour.kelvin
    if caps.min_kelvin is not None:
        kelvin = max(kelvin, caps.min_kelvin)
    if caps.max_kelvin is not None:
        kelvin = min(kelvin, caps.max_kelvin)
    return kelvin


def command(target: LampTarget, caps: LampCaps) -> tuple[str, dict]:
    """The light service and data that send this lamp to the target; anything it cannot do is left out."""
    if target.brightness <= 0:
        return "turn_off", {}
    data: dict = {}
    if caps.dim:
        data["brightness_pct"] = target.brightness
    colour = target.colour
    if colour is not None:
        kelvin = _kelvin_for(colour, caps)
        if kelvin is not None:
            data["color_temp_kelvin"] = kelvin
        elif colour.hs is not None and caps.colour:
            data["hs_color"] = [colour.hs[0], colour.hs[1]]
    return "turn_on", data


def _hue_gap(a: float, b: float) -> float:
    gap = abs(a - b) % 360
    return min(gap, 360 - gap)


def is_there(live: LampLevel | None, target: LampTarget, caps: LampCaps) -> bool:
    """Has the lamp arrived? Compares only what `command` would send to it."""
    if live is None:
        return False
    if target.brightness <= 0:
        return live.brightness == 0
    if live.brightness == 0:
        return False
    if caps.dim and abs(live.brightness - target.brightness) > BRIGHTNESS_TOLERANCE:
        return False
    colour = target.colour
    if colour is None:
        return True
    kelvin = _kelvin_for(colour, caps)
    if kelvin is not None:
        return live.colour is not None and live.colour.kelvin is not None and abs(live.colour.kelvin - kelvin) <= KELVIN_TOLERANCE
    if colour.hs is not None and caps.colour:
        if live.colour is None or live.colour.hs is None:
            return False
        return (
            _hue_gap(live.colour.hs[0], colour.hs[0]) <= HUE_TOLERANCE
            and abs(live.colour.hs[1] - colour.hs[1]) <= SATURATION_TOLERANCE
        )
    return True


def _colour_along(start: LampColour | None, target: LampColour | None, fraction: float) -> LampColour | None:
    if target is None:
        return None
    if start is None:
        return target
    if start.kelvin is not None and target.kelvin is not None:
        return LampColour(kelvin=round(start.kelvin + (target.kelvin - start.kelvin) * fraction))
    if start.hs is not None and target.hs is not None:
        swing = (target.hs[0] - start.hs[0] + 180) % 360 - 180  # the short way round
        hue = round((start.hs[0] + swing * fraction) % 360, 1)
        sat = round(start.hs[1] + (target.hs[1] - start.hs[1]) * fraction, 1)
        return LampColour(hs=(hue, sat))
    return target  # a different kind of colour at each end: the target's from the first step


def along(start: LampLevel, target: LampTarget, fraction: float, min_percent: int) -> LampTarget:
    """Where a fade is at `fraction` (0 to 1) of the way from `start` to `target`."""
    if fraction <= 0:
        return LampTarget(start.brightness, start.colour)
    if fraction >= 1:
        return target
    brightness = round(start.brightness + (target.brightness - start.brightness) * fraction)
    if (start.brightness > 0 or target.brightness > 0) and brightness < min_percent:
        brightness = min_percent
    return LampTarget(brightness, _colour_along(start.colour, target.colour, fraction))
