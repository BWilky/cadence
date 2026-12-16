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


def _same_colour(a: LampColour, b: LampColour) -> bool:
    """Near enough to be the same tone or colour: kelvin within 100, or hue within 10 degrees and saturation 10 points."""
    if a.kelvin is not None and b.kelvin is not None:
        return abs(a.kelvin - b.kelvin) <= KELVIN_TOLERANCE
    if a.hs is not None and b.hs is not None:
        return _hue_gap(a.hs[0], b.hs[0]) <= HUE_TOLERANCE and abs(a.hs[1] - b.hs[1]) <= SATURATION_TOLERANCE
    return False  # a white and a colour


def grab(scene: LampScene, groups: list[LampGroup], states: dict) -> tuple[LampScene, list[str]]:
    """The scene with each lamp's live level: the lamps it owns, or, for a scene with no levels yet, every lamp in the
    groups. A live brightness between 1 and the group's `min_percent` is raised to it. A lamp whose live tone or colour
    matches the scene's tone follows it (`colour` None); one that differs keeps its own; one with no live colour (an
    effect, a plain bulb) gives its brightness only. A lamp that cannot be read keeps its saved level (none, if it had
    none) and is named in the list returned. A lamp in no group is left as it is: the editor offers to remove it."""
    floors = min_percent_of(groups)
    lamps = list(scene.levels) if scene.levels else [e for group in groups for e in group.entities]
    levels: dict[str, LampLevel] = {}
    unreachable: list[str] = []
    for entity in lamps:
        saved = scene.levels.get(entity)
        if entity not in floors:
            if saved is not None:
                levels[entity] = saved
            continue
        live = read_level(states.get(entity))
        if live is None:
            unreachable.append(entity)
            if saved is not None:
                levels[entity] = saved
            continue
        brightness = max(live.brightness, floors[entity]) if live.brightness > 0 else 0
        colour = live.colour
        if colour is not None and scene.tone is not None and _same_colour(colour, scene.tone):
            colour = None
        levels[entity] = LampLevel(brightness=brightness, colour=colour)
    return scene.model_copy(update={"levels": levels}), unreachable


def _summary(before: LampLevel | None, before_tone: LampColour | None, after: LampLevel | None, after_tone: LampColour | None) -> str:
    """The review's short text for one lamp: how its brightness moves, then its tone or colour (while it stays on)."""
    was, now = before.brightness if before else 0, after.brightness if after else 0
    parts: list[str] = []
    if was == 0 and now > 0:
        parts.append("▲ on")
    elif was > 0 and now == 0:
        parts.append("▼ off")
    elif now != was:
        parts.append(f"▲ {now - was}" if now > was else f"▼ {was - now}")
    if before and after and was > 0 and now > 0:
        old, new = before.colour or before_tone, after.colour or after_tone
        if old != new:
            if old is not None and new is not None and old.kelvin is not None and new.kelvin is not None:
                parts.append(f"warmer {old.kelvin - new.kelvin} K" if new.kelvin < old.kelvin else f"cooler {new.kelvin - old.kelvin} K")
            else:
                parts.append("colour")
    return " · ".join(parts)


def diff(saved: LampScene | None, draft: LampScene, groups: list[LampGroup], names: dict[str, str]) -> dict:
    """What saving `draft` over `saved` (None: a new lamp scene) changes, one row per lamp either holds: the grouped
    lamps in group order, then any in no group. Levels are compared as stored. A lamp leaving the scene is "removed"
    with no summary: it is left as it is from then on. `tone` is given only when the scene's tone changes."""
    before_levels = saved.levels if saved else {}
    before_tone = saved.tone if saved else None
    grouped = [(e, group.name) for group in groups for e in group.entities]
    in_group = {e for e, _ in grouped}
    loose = sorted((before_levels.keys() | draft.levels.keys()) - in_group)
    changes: list[dict] = []
    for entity, group_name in [*grouped, *((e, None) for e in loose)]:
        before, after = before_levels.get(entity), draft.levels.get(entity)
        if before is None and after is None:
            continue
        if before is None:
            kind = "added"
        elif after is None:
            kind = "removed"
        else:
            kind = "same" if before == after else "changed"
        summary = ""
        if kind == "added":
            summary = "▲ on" if after and after.brightness > 0 else "▼ off"
        elif kind == "changed":
            # Stored differently but alike on the lamp (its own colour equal to the tone, or an off lamp's colour):
            # the change is to its colour setting.
            summary = _summary(before, before_tone, after, draft.tone) or "colour"
        changes.append(
            {
                "entity_id": entity,
                "name": names.get(entity, entity),
                "group_name": group_name,
                "before": before,
                "after": after,
                "kind": kind,
                "summary": summary,
            }
        )
    return {
        "changes": changes,
        "changed": sum(1 for c in changes if c["kind"] != "same"),
        "total": len(changes),
        "tone": {"before": before_tone, "after": draft.tone} if before_tone != draft.tone else None,
    }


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
