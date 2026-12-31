"""Lamp groups and lamp scenes saved and deleted, and what the lamp editor asks: live levels, preview, try, grab and diff."""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING

from pydantic import ValidationError

from ..engine.sending.lamps import LampCaps, LampTarget, caps_for, diff, grab, read_level, resolve
from ..models import LampGroup, LampLevel, LampScene, SceneLink
from ..store import KIND_LAMP_GROUP, KIND_LAMP_SCENE, KIND_SCENE
from ..storylines import _owner, scoped, storyline_ids, storyline_title

if TYPE_CHECKING:
    from ..engine.engine import Engine


def _readable_links(scene: dict) -> list[SceneLink]:
    """The keypad scene links of a stored Cadence Scene. A stored link that cannot be read is left out: it names nothing."""
    out: list[SceneLink] = []
    for raw in scene.get("ha_scenes") or []:
        try:
            out.append(SceneLink(**raw))
        except (ValidationError, TypeError):
            continue
    return out


def save_lamp_group(engine: Engine, g: LampGroup) -> LampGroup:
    # Raw, with the key each is stored under: a stored group need not be readable, nor carry its id or a name.
    stored = [(key, doc) for key, doc in engine.store.base.keyed(KIND_LAMP_GROUP) if isinstance(doc, dict)]
    for sid in storyline_ids(engine.store.base):  # a lamp is in one group on the whole site, whichever storyline holds it
        mine = sid == engine.storyline
        for key, doc in stored:
            held = doc.get("entities")
            if _owner(doc) != sid or (mine and key == g.id) or not isinstance(held, list):
                continue
            for lamp in g.entities:
                if lamp in held:
                    name = doc.get("name") or key  # a group with no name: by its key
                    raise ValueError(f"{lamp} is already in {name}" + ("" if mine else f" ({storyline_title(engine.store.base, sid)})"))
    keypad = {
        link.led_entity: scene.get("name") or scene.get("id")
        for sid in storyline_ids(engine.store.base)
        for scene in scoped(engine.store.base, sid).list(KIND_SCENE)
        for link in _readable_links(scene)
        if link.led_entity
    }
    for lamp in g.entities:
        if lamp.startswith("switch.") and lamp in keypad:
            raise ValueError(f"{lamp} is the keypad light of {keypad[lamp]}: it cannot be a lamp")
    engine.store.put(KIND_LAMP_GROUP, g.id, g.model_dump())
    engine.mirror.all()  # a lamp joining or leaving, or a new floor, changes what they hold
    engine.look_watch.watch_again(engine.look_watch.lights or ())  # a switch that joined is watched at once, not from the next look
    engine.wake()
    return g


async def lamp_overlaps(engine: Engine) -> dict[str, list[dict]]:
    """For each lamp in this storyline's groups that a keypad scene also sets: the Cadence Scenes, in every storyline,
    whose links press such a scene. One question per distinct keypad scene, none when there is no lamp to ask about,
    and a scene that cannot be read names nothing."""
    mine = {lamp for g in engine.lamp_groups() for lamp in g.entities}
    if not mine:
        return {}
    pressed: dict[str, list[dict]] = {}  # keypad scene entity -> the Cadence Scenes whose links press it
    for sid in storyline_ids(engine.store.base):
        title = storyline_title(engine.store.base, sid)
        for scene in scoped(engine.store.base, sid).list(KIND_SCENE):
            for link in _readable_links(scene):
                who = {"scene": scene.get("name") or scene.get("id"), "storyline": title, "own": sid == engine.storyline}
                if who not in pressed.setdefault(link.entity_id, []):
                    pressed[link.entity_id].append(who)
    out: dict[str, list[dict]] = {}
    for entity_id, who in pressed.items():
        try:
            lights = await engine.exec.lutron_scene_lights(entity_id)
        except Exception:  # noqa: BLE001
            continue
        for lamp in dict.fromkeys(lights):
            if lamp in mine:
                out.setdefault(lamp, []).extend(w for w in who if w not in out.get(lamp, []))
    return out


def delete_lamp_group(engine: Engine, group_id: str) -> bool:
    deleted = engine.store.delete(KIND_LAMP_GROUP, group_id)
    engine.mirror.all()
    engine.look_watch.watch_again(engine.look_watch.lights or ())
    engine.wake()
    return deleted


def save_lamp_scene(engine: Engine, s: LampScene) -> LampScene:
    engine.store.put(KIND_LAMP_SCENE, s.id, s.model_dump())
    engine.mirror.one(s.id, s.name)
    engine.wake()
    return s


def delete_lamp_scene(engine: Engine, scene_id: str) -> bool:
    used = [d["name"] for d in engine.store.list(KIND_SCENE) if scene_id in d.get("lamp_scene_ids", [])]
    if used:
        raise LookupError(f"used by scene(s): {', '.join(used)}")
    gone = engine.lamp_scenes().get(scene_id)
    deleted = engine.store.delete(KIND_LAMP_SCENE, scene_id)
    engine.mirror.one(scene_id, gone.name if gone else scene_id)
    engine.wake()
    return deleted


# ---------------------------------------------------------------------- the lamp editor
def _lamp_name(engine: Engine, entity_id: str) -> str:
    return ((engine.ha.states.get(entity_id) or {}).get("attributes") or {}).get("friendly_name") or entity_id


def lamps_live(engine: Engine) -> list[dict]:
    """Every lamp in every group, in group order: what it is doing now, what it can do, the look's target for it and
    whether it was changed by hand. A lamp with no state at all cannot be reached and can do nothing."""
    rows: list[dict] = []
    for group in engine.lamp_groups():
        for entity in group.entities:
            state = engine.ha.states.get(entity)
            level = read_level(state)
            caps = caps_for(entity, state.get("attributes") or {}) if state else LampCaps(False, False, False, None, None)
            target = engine.lamps.targets.get(entity)
            rows.append(
                {
                    "entity_id": entity,
                    "name": _lamp_name(engine, entity),
                    "group_id": group.id,
                    "group_name": group.name,
                    "min_percent": group.min_percent,
                    "reachable": level is not None,
                    "level": level,
                    "can": asdict(caps),
                    "target": {"brightness": target.brightness, "colour": target.colour} if target else None,
                    "by_hand": entity in engine.lamps.by_hand,
                    "left_alone": entity in engine.lamps.left,
                    "leave_alone": group.leave_alone,
                }
            )
    return rows


def _editor_targets(engine: Engine, scene: LampScene) -> dict[str, LampTarget]:
    """The editor's levels resolved as a look's are; a level for a lamp in no group is refused (ValueError)."""
    groups = engine.lamp_groups()
    grouped = {e for group in groups for e in group.entities}
    if stray := sorted(scene.levels.keys() - grouped):
        raise ValueError(f"not in a lamp group: {', '.join(stray)}")
    return resolve([scene], groups)


def lamp_preview(engine: Engine, levels: dict[str, LampLevel]) -> None:
    """Send these levels to the lamps now, with no check (the editor's sliders); they count as changed by hand.
    Returns at once. A lamp in no group is refused (ValueError) and nothing is sent."""
    targets = _editor_targets(engine, LampScene(id="preview", name="Preview", levels=levels))
    try:
        with engine.exec.deliberate():  # someone's press: what it sends is theirs, not a look Cadence applied
            sent = engine.lamps.preview(targets)  # none in a dry run, nor any it could not reach
    except Exception as exc:  # noqa: BLE001 — a broken preview is said, never raised to the editor
        engine.look_lamps.broke(exc)
        return
    engine.lamp_changes.handed_over({e: t for e, t in targets.items() if e in sent})


def lamp_try(engine: Engine, scene: LampScene) -> None:
    """Send a lamp scene as the editor holds it, saved or not, as a burst with its check (Try it); its lamps count as
    changed by hand. Returns at once. A level for a lamp in no group is refused (ValueError) and nothing is sent."""
    targets = _editor_targets(engine, scene)
    if not targets:
        return
    said = f"Try: sending '{scene.name}' to its lamps"
    engine.activity.log("info", "scene", said, {"lamp_scene_id": scene.id, "lamps": sorted(targets), "dry_run": engine.is_dry_run()})
    try:
        with engine.exec.deliberate():  # as above
            engine.lamps.try_now(targets)
    except Exception as exc:  # noqa: BLE001 — as above
        engine.look_lamps.broke(exc)
        return
    if not engine.is_dry_run():
        engine.lamp_changes.handed_over(targets)


def lamp_grab(engine: Engine, scene: LampScene) -> dict:
    """The lamp scene with every lamp's live level (see `grab`), and the lamps that could not be read."""
    got, unreachable = grab(scene, engine.lamp_groups(), engine.ha.states)
    return {"scene": got, "unreachable": unreachable}


def lamp_diff(engine: Engine, scene: LampScene) -> dict:
    """What saving this lamp scene would change against the stored one with its id (see `diff`), each lamp's colours
    judged by what it can do where Home Assistant says (a lamp it says nothing of is judged on the colours as stored)."""
    groups = engine.lamp_groups()
    saved = engine.lamp_scenes().get(scene.id)
    lamps = {e for group in groups for e in group.entities} | scene.levels.keys() | (saved.levels.keys() if saved else set())
    attrs = {e: (engine.ha.states.get(e) or {}).get("attributes") or {} for e in lamps}
    caps = {e: caps_for(e, a) for e, a in attrs.items() if e.startswith("switch.") or a.get("supported_color_modes")}  # where Home Assistant says
    return diff(saved, scene, groups, {e: _lamp_name(engine, e) for e in lamps}, caps=caps)
