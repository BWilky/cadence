"""Shape changes to stored settings.

Version 0 → 1: occupancy evidence (calendar keywords, the occupied sensor) used to pick between a
guest-day and a vacant-day template. Those become template rules; the vacant-day template becomes
the default (what runs when no rule matches).

Version 1 → 2: the sky's fixed dark / sunny lux thresholds become an ordered list of light levels with bands.

Version 2 → 3: auto mode is gone: Cadence drives unless it is switched off (`Switch.paused`). What was stored of it is taken out of
the documents of every storyline, not of the settings alone, and said in that storyline's Activity (`_without_auto_mode`).

Every step is safe to run again on a document it has already changed, and never raises for a stored value: a
settings file put back from before an upgrade must not wipe what was set since, nor stop the add-on starting.

Music (not a settings change, so it has no schema version): music actions used to sit in Cadence Scenes, and so in
every look that named the scene. They belong to the chapter now. `migrate_music` moves them; see there.

Shared chapters (no schema version either): chapters used to be written out in full inside each template and day.
They are one list now, which templates and days point into. `migrate_chapters` moves them; see there.

How long a hold lasts (no schema version): it was one setting for the building (`Settings.hold_mode`,
`hold_timeout_minutes`) and is each chapter's now (`on_hand_change: "hold_for"`, `hold_minutes`).
`migrate_hold_length` gives the chapters what the building had; see there.
"""

from __future__ import annotations

import copy
import json
import logging
import math
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from .chapters import KIND_CHAPTER, promote
from .engine.overlays.pause import Paused
from .models import ChapterMusic, HAAction, RuleCondition, Settings, TemplateRule
from .store import Store
from .storylines import StorylineStore, scoped, storyline_ids

log = logging.getLogger(__name__)

KIND_SETTINGS = "settings"
KIND_SCENE = "scene"
KIND_TEMPLATE = "template"
KIND_PLAN = "plan"
KIND_RUNTIME = "runtime"
CURRENT = 3
# Days from this many days before today onward have their chapters shared (by the upgrade, and by a save of the day);
# older days keep the copy they have: they are history, and the Planner shows them as they ran.
SHARE_DAYS_BACK = 2


def migrate_settings(store: Store | StorylineStore, now: datetime | None = None) -> bool:
    """Bring the stored settings up to the current schema, and with them what else that version changed in any storyline. Returns
    True if anything changed. The version is the site's, in its settings document. All of it goes into the store together: an upgrade
    that is stopped half-way has not begun, and what it says is said once."""
    raw = store.get(KIND_SETTINGS, "main")
    if raw is None:
        return False
    version = int(raw.get("schema_version") or 0)
    if version >= CURRENT:
        return False
    if version < 1:
        raw = _v0_to_v1(raw)
    if version < 2:
        raw = _v1_to_v2(raw)
    with store.together():
        if version < 3:
            raw = _v2_to_v3(store, raw, now or datetime.now(UTC))
        raw["schema_version"] = CURRENT
        store.put(KIND_SETTINGS, "main", Settings(**raw).model_dump())
    log.info("settings migrated to schema %s", CURRENT)
    return True


def _v0_to_v1(raw: dict) -> dict:
    out = dict(raw)
    rules = list(out.get("rules") or [])
    default = out.get("default_template_id")
    vacant = out.pop("vacant_template_id", None)
    keywords = [k for k in (out.pop("calendar_keywords", None) or []) if str(k).strip()]
    occupied_entity = out.pop("occupied_entity", None)
    calendars = out.get("calendars") or []
    if calendars or occupied_entity:
        # Days with evidence of guests ran the guest template; everything else ran the vacant one (or nothing).
        if calendars:
            rules.append(
                TemplateRule(
                    id="guests_on_calendar",
                    name="Guests on the calendar",
                    template_id=default,
                    conditions=[RuleCondition(kind="calendar", match="contains", terms=keywords)],
                    set_occupied=True,
                ).model_dump()
            )
        if occupied_entity:
            rules.append(
                TemplateRule(
                    id="occupied_sensor",
                    name="Occupied sensor",
                    template_id=default,
                    conditions=[RuleCondition(kind="entity", entity_id=occupied_entity, state="on")],
                    set_occupied=True,
                ).model_dump()
            )
        out["default_template_id"] = vacant
    out["rules"] = rules
    return out


def _lux(v: object, default: float) -> float:
    """An old threshold as a positive number of lux; missing, zero, negative or not a number is the default."""
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return default
    try:
        x = float(v)
    except ValueError:
        return default
    return x if math.isfinite(x) and x > 0 else default


def _v1_to_v2(raw: dict) -> dict:
    out = dict(raw)
    sky = dict(out.get("sky") or {})
    dark_lux = _lux(sky.pop("dark_lux", None), 30.0)
    sunny_lux = _lux(sky.pop("sunny_lux", None), 400.0)
    for gone in ("hysteresis_pct", "min_dwell_minutes"):
        sky.pop(gone, None)
    if sky.get("levels"):
        # Levels already there: this ran before, and the document came back marked as version 1 (an older page still
        # open, a settings file put back). They are the owner's, and stay as they are.
        out["sky"] = sky
        return out
    # The old single thresholds become bands around them: the cloudy band spans a third to three times the dark
    # threshold, the sunny band a quarter either side of the sunny one. Bands never overlap.
    c_low, c_high = dark_lux / 3, dark_lux * 3
    s_low, s_high = sunny_lux * 0.75, sunny_lux * 1.25
    if c_high > s_low:
        c_high = s_low
    if c_low >= c_high:
        c_low = c_high / 3
    sky["levels"] = [
        {"key": "dark", "name": "Dark"},
        {"key": "cloudy", "name": "Cloudy", "low": c_low, "high": c_high, "slide": True},
        {"key": "sunny", "name": "Sunny", "low": s_low, "high": s_high},
    ]
    out["sky"] = sky
    return out


def _v2_to_v3(store: Store | StorylineStore, raw: dict, now: datetime) -> dict:
    """Every storyline without auto mode, each through its own view of the store; the first storyline first, because the others' views
    show what its settings hold. They are read from the store: `raw` is written first, and answered as this leaves it."""
    store.put(KIND_SETTINGS, "main", raw)
    base = scoped(store).base
    for sid in storyline_ids(base):
        view = scoped(base, sid)
        for note in _without_auto_mode(view, now):
            view.log("info", "system", note)
            log.info("auto mode (storyline %s): %s", sid, note)
    return store.get(KIND_SETTINGS, "main") or {}


def _without_auto_mode(store: StorylineStore, now: datetime) -> list[str]:
    """Take everything of auto mode out of one storyline's documents (`store` is its view): out of the settings and their rules, the
    planned days, the runtime record and the journal; a document with nothing of it is not written. Returns what to tell the owner:
    what was there and is gone, and whatever will now run that did not. "Off today" in force becomes the switch, off for the rest of
    today, from `now` on."""
    state = store.get(KIND_RUNTIME, "state")
    state = state if isinstance(state, dict) else {}
    now = _in_the_building(now, state)
    today = now.date().isoformat()
    notes: list[str] = []

    def put(kind: str, key: str, doc: dict, was: dict) -> None:
        if doc != was:
            store.put(kind, key, doc)

    settings = store.get(KIND_SETTINGS, "main") or {}
    was = copy.deepcopy(settings)
    source, hours, entity = settings.pop("auto_source", None), settings.pop("auto_schedule", None), settings.pop("auto_entity", None)
    windows = hours.get("windows") if isinstance(hours, dict) else None
    days = sum(1 for of_the_day in windows.values() if of_the_day) if isinstance(windows, dict) else 0
    entity = entity if isinstance(entity, str) else ""
    had = [f"hours on {days} day{'' if days == 1 else 's'}"] if days else []
    if entity:
        had.append(f"the switch {entity}")
    if had:
        notes.append(
            f"Auto mode is gone: Cadence now drives all day. Removed here: {', '.join(had)}. "
            "Cadence has one switch now: on, off, or off for the rest of today."
        )
    # What the source went by: with none of that it never came on by itself, whatever else was set ("either", the default, went by both).
    # Whether it was on all the same is not known here: a day, a rule or a person could switch it on, and so could the modes that ask
    # whether anyone is there.
    went_by = {"always": True, "schedule": days, "entity": entity}.get(str(source), days or entity)
    if not went_by:
        notes.append(
            "Auto mode had nothing to go by here, so by itself it never switched this storyline on. Cadence now drives its lights all day."
        )
    rules = [rule for rule in _entries(settings.get("rules")) if rule.pop("auto", "default") != "default"]
    put(KIND_SETTINGS, "main", settings, was)

    chose: list[str] = []
    for day, plan in store.stored_plans():
        if not isinstance(plan, dict):
            continue
        was = copy.deepcopy(plan)
        choice, _ = plan.pop("auto", "default"), plan.pop("auto_windows", None)
        decision = plan.get("decision")
        if isinstance(decision, dict) and isinstance(decision.get("set"), dict):
            decision["set"].pop("auto", None)
        put(KIND_PLAN, day, plan, was)
        if choice != "default" and day >= today:
            chose.append(day)
    if chose:
        notes.append(f"These days lose their own auto mode choice and will run: {', '.join(chose)}")
    if rules:
        notes.append(f"These rules no longer switch auto mode: {', '.join(str(rule.get('name') or rule.get('id')) for rule in rules)}")

    was = copy.deepcopy(state)
    override, day = state.pop("auto_override", None), state.pop("auto_override_date", None)
    if override == "off" and day == today:
        state["pause"] = Paused(since=now, today=True).stored()
    put(KIND_RUNTIME, "state", state, was)
    journal = store.get(KIND_RUNTIME, "journal")
    if isinstance(journal, dict):
        was = copy.deepcopy(journal)
        if isinstance(journal.get("events"), list):
            journal["events"] = [e for e in journal["events"] if not (isinstance(e, dict) and e.get("type") == "auto")]
        if isinstance(journal.get("marks"), dict):
            journal["marks"].pop("auto", None)
        put(KIND_RUNTIME, "journal", journal, was)
    return notes


def _in_the_building(now: datetime, state: dict) -> datetime:
    """`now` by the building's clock, as the runtime record has its place; as it was given when that says none."""
    try:
        return now.astimezone(ZoneInfo(state["place"]["time_zone"]))
    except Exception:  # noqa: BLE001 — nothing saved yet, or not what was saved
        return now


def _entries(stored: object) -> list[dict]:
    """The documents in a stored list, whatever else is in it, or none."""
    return [entry for entry in stored if isinstance(entry, dict)] if isinstance(stored, list) else []


# ----------------------------------------------------------------------------- music: from the looks to the chapter


def migrate_music(store: Store) -> list[str]:
    """Move music from the Cadence Scenes of a chapter's looks onto the chapter. Returns what to tell the owner.

    A chapter saved before chapters had music has no `music` key at all; one saved since always has it (it may be
    null). Only the first kind is touched, so this is safe on every start, and a template put back from before the
    upgrade is moved again. For that reason the old `music` list is left on the stored scenes: it is ignored when a
    scene is read and goes when the scene is next saved.

    A chapter whose looks all carried the same music gets that music. Where the looks differed, the music of the look
    that did the most is kept (between equals, the default look's) and a note says so.

    A scene that "run only when occupied" presses to switch the building off may have carried music too (a pause, a
    mute). It keeps doing that: those actions become the scene's extra service calls, once."""
    notes: list[str] = []
    try:
        scenes = {d["id"]: d for d in store.list(KIND_SCENE) if isinstance(d, dict) and d.get("id")}
    except Exception:  # noqa: BLE001 — a stored value must never stop the add-on starting
        log.exception("music was not moved to the chapters: the scenes could not be read")
        return notes
    off_scenes: set[str] = set()
    for kind in (KIND_TEMPLATE, KIND_PLAN):
        for raw in store.list(kind):
            try:
                doc_id = raw.get("id") if kind == KIND_TEMPLATE else raw.get("date")
                if not doc_id:
                    continue
                presence = raw.get("presence") or {}
                if isinstance(presence, dict) and presence.get("off_scene_id"):
                    off_scenes.add(presence["off_scene_id"])
                where = f"template '{raw.get('name') or doc_id}'" if kind == KIND_TEMPLATE else f"the day {doc_id}"
                changed = False
                for key in ("chapters", "extra_chapters"):
                    for ch in raw.get(key) or []:
                        if isinstance(ch, dict) and lift_chapter_music(ch, scenes, notes, where):
                            changed = True
                if changed:
                    store.put(kind, doc_id, raw)
            except Exception:  # noqa: BLE001
                log.exception("music was not moved to the chapters of a stored %s", kind)
    for sid in sorted(off_scenes):
        try:
            raw = scenes.get(sid)
            if not raw or raw.get("music_as_extra") or not raw.get("music"):
                continue
            extras = [e for e in (_as_extra(m) for m in raw["music"]) if e]
            raw["extra_actions"] = [*(raw.get("extra_actions") or []), *extras]
            raw["music_as_extra"] = True
            store.put(KIND_SCENE, sid, raw)
            name = raw.get("name") or sid
            notes.append(f"Scene '{name}' switches the building off: its {len(extras)} music action(s) are now extra service calls on the scene")
        except Exception:  # noqa: BLE001
            log.exception("the music of off scene %s was not kept", sid)
    for note in notes:
        log.info("music: %s", note)
    return notes


def lift_chapter_music(ch: dict, scenes: dict[str, dict], notes: list[str] | None = None, where: str = "") -> bool:
    """Give a chapter saved before chapters had music the music of its looks. True when the chapter was changed."""
    if ch.get("ref") or "music" in ch:  # a use of a shared chapter: the music, if any, is the shared chapter's
        return False
    ch.pop("music_only_on_entry", None)
    per_look: list[tuple[dict, list[dict]]] = []
    for v in ch.get("variants") or []:
        if not isinstance(v, dict):
            continue
        actions = [m for sid in v.get("scene_ids") or [] for m in (scenes.get(sid) or {}).get("music") or [] if isinstance(m, dict)]
        per_look.append((v, actions))
    with_music = [(v, a) for v, a in per_look if a]
    ch["music"] = None
    if not with_music:
        return True
    # A scene that held nothing but music has nothing left to do in a look: it is taken out of the chapter's looks.
    # The scene itself stays, for the owner to delete.
    for v, _ in per_look:
        ids = v.get("scene_ids") or []
        emptied = [sid for sid in ids if _only_music(scenes.get(sid))]
        if emptied:
            v["scene_ids"] = [sid for sid in ids if sid not in emptied]
            for sid in emptied:
                name = scenes[sid].get("name") or sid
                note = f"Scene '{name}' held only music, which its chapters now carry: it was taken out of their looks and can be deleted"
                if notes is not None and note not in notes:
                    notes.append(note)
    # Where the looks differed, the one that did the most is kept (the evening look that also started the playlist,
    # the night look that muted the zones); between equals, the default look.
    default = next((x for x in per_look if not any(val not in (None, []) for val in (x[0].get("when") or {}).values())), per_look[0])
    look, actions = max(with_music, key=lambda x: (len(x[1]), x is default))
    try:
        ch["music"] = ChapterMusic(plays=actions).model_dump()  # the model puts each action in the half its kind belongs to
    except Exception:  # noqa: BLE001 — an odd stored action: the chapter keeps its lights and loses that music
        log.exception("the music of chapter %s could not be read", ch.get("id"))
        if notes is not None:
            notes.append(f"Chapter '{ch.get('name') or ch.get('id')}' in {where}: its music could not be read and was left out")
        return True
    signatures = {_signature(a) for _, a in per_look}
    if notes is not None and len(signatures) > 1:
        notes.append(
            f"Chapter '{ch.get('name') or ch.get('id')}' in {where}: its looks had different music. "
            f"The chapter keeps the music of '{look.get('label') or look.get('key')}'; music no longer changes with the look"
        )
    return True


# ----------------------------------------------------------------------------- shared chapters


def migrate_chapters(store: Store | StorylineStore, today: date | None = None) -> list[str]:
    """Turn the chapters written out in templates and in coming days into shared chapters. Returns what to tell the
    owner. `store` is an engine's store view: each storyline has its own list of chapters.

    Every template is moved, then every day from `SHARE_DAYS_BACK` days before `today` onward; older days keep the
    copy they have (they are history, and the Planner shows them as they ran). `chapters.promote` does the work: equal chapters
    become one, and two different chapters with one name both stay, the later renamed. The places keep their ids, so
    the chapter that is running stays the running one and the building sees nothing.

    A chapter that has been moved has a `ref`, so a second run finds nothing to do, and a template put back from
    before the upgrade is moved again, onto the chapters it had. One document's trouble is logged and never stops the
    others, nor the add-on starting."""
    lo = ((today or date.today()) - timedelta(days=SHARE_DAYS_BACK)).isoformat()
    notes: list[str] = []
    moved = False
    for kind in (KIND_TEMPLATE, KIND_PLAN):
        try:
            docs = store.list(kind) if kind == KIND_TEMPLATE else store.list_range(kind, lo, "9999-12-31")
        except Exception:  # noqa: BLE001 — a stored value must never stop the add-on starting
            log.exception("chapters were not shared: the stored %ss could not be read", kind)
            continue
        for raw in docs:
            try:
                doc_id = raw.get("id") if kind == KIND_TEMPLATE else raw.get("date")
                if not doc_id:
                    continue
                source = str(raw.get("name") or doc_id) if kind == KIND_TEMPLATE else str(doc_id)
                before = copy.deepcopy(raw)
                notes.extend(promote(store, raw, source))
                if raw != before:
                    store.put(kind, doc_id, raw)
                    moved = True
            except Exception:  # noqa: BLE001
                log.exception("the chapters of a stored %s were not shared", kind)
    if moved:
        try:
            notes.insert(0, f"Chapters are now shared: {len(store.list(KIND_CHAPTER))} in the list")
        except Exception:  # noqa: BLE001
            log.exception("the shared chapters could not be counted")
    for note in notes:
        log.info("chapters: %s", note)
    return notes


# ----------------------------------------------------------------------------- how long a hold lasts: from the building to the chapter


def migrate_hold_length(store: Store | StorylineStore, today: date | None = None) -> list[str]:
    """Give the chapters of `store`'s storyline (an engine's view) how long the building's hold lasted. Returns what to
    tell the owner.

    Only when the storyline's settings say "hold for a fixed time" (`hold_mode == "timeout"`): every chapter with no
    `on_hand_change` key gets `"hold_for"` and the building's minutes (`hold_timeout_minutes`, 60 when it is missing or
    not a positive number). That is every stored chapter document, and every chapter still written out in full in a
    template or in a day from `SHARE_DAYS_BACK` days ago onward, so a building that upgrades from before shared chapters
    keeps its minutes on the chapters `migrate_chapters` then makes of them. A chapter that has the key chose already.
    Then the storyline's stored `hold_mode` is written back as "next_chapter" (through `store`, so a storyline's own
    setting is the one changed): a second run finds nothing to do. Never raises."""
    try:
        raw = store.get(KIND_SETTINGS, "main") or {}
        if not isinstance(raw, dict) or raw.get("hold_mode") != "timeout":
            return []
        minutes = _minutes(raw.get("hold_timeout_minutes"))
    except Exception:  # noqa: BLE001 — a stored value must never stop the add-on starting
        log.exception("the hold's length was not moved to the chapters: the settings could not be read")
        return []

    def give(ch: object) -> bool:
        if not isinstance(ch, dict) or ch.get("ref") or "on_hand_change" in ch:
            return False
        ch["on_hand_change"], ch["hold_minutes"] = "hold_for", minutes
        return True

    changed = False
    try:
        for doc in store.list(KIND_CHAPTER):
            try:
                if isinstance(doc, dict) and doc.get("id") and give(doc):
                    store.put(KIND_CHAPTER, doc["id"], doc)
                    changed = True
            except Exception:  # noqa: BLE001
                log.exception("a stored chapter was not given the hold's length")
    except Exception:  # noqa: BLE001
        log.exception("the hold's length was not moved to the chapters: they could not be read")
    lo = ((today or date.today()) - timedelta(days=SHARE_DAYS_BACK)).isoformat()
    for kind in (KIND_TEMPLATE, KIND_PLAN):
        try:
            docs = store.list(kind) if kind == KIND_TEMPLATE else store.list_range(kind, lo, "9999-12-31")
        except Exception:  # noqa: BLE001
            log.exception("the hold's length was not moved to the chapters of the stored %ss", kind)
            continue
        for doc in docs:
            try:
                doc_id = doc.get("id") if kind == KIND_TEMPLATE else doc.get("date")
                if not doc_id:
                    continue
                hits = [give(ch) for key in ("chapters", "extra_chapters") if isinstance(doc.get(key), list) for ch in doc[key]]
                if any(hits):
                    store.put(kind, doc_id, doc)
                    changed = True
            except Exception:  # noqa: BLE001
                log.exception("the chapters of a stored %s were not given the hold's length", kind)
    # Done: the storyline's own stored setting says "until the next chapter" from now on, so this acts once, and a
    # chapter written later without the key (a seed imported, a page left open) stays as it is.
    try:
        store.put(KIND_SETTINGS, "main", {**raw, "hold_mode": "next_chapter"})
    except Exception:  # noqa: BLE001
        log.exception("the building's hold setting could not be marked as moved")
    if not changed:
        return []
    note = f"Chapters now hold for {minutes:g} minutes after a change by hand, as the building's setting did"
    log.info("hold: %s", note)
    return [note]


def _minutes(v: object) -> float:
    """The building's hold minutes as a positive number; missing, zero, negative or not a number is 60."""
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return 60
    try:
        x = float(v)
    except ValueError:
        return 60
    return x if math.isfinite(x) and x > 0 else 60


def _only_music(scene: dict | None) -> bool:
    return bool(scene and scene.get("music") and not (scene.get("ha_scenes") or scene.get("lamp_scene_ids") or scene.get("extra_actions")))


def _signature(actions: list[dict]) -> str:
    return json.dumps([{k: v for k, v in m.items() if k not in ("label", "image")} for m in actions], sort_keys=True, default=str)


def _as_extra(m: dict) -> dict | None:
    """A music action as a plain service call, for a scene that switches the building off. A fade becomes a jump to
    its level: an extra service call is one call."""
    kind, eid = m.get("kind"), m.get("entity_id")
    if not kind or not eid:
        return None
    target = {"entity_id": eid}
    label = f"Music: {str(kind).replace('_', ' ')}"
    simple = {"play": "media_play", "pause": "media_pause", "stop": "media_stop"}
    if kind in simple:
        act = HAAction(domain="media_player", service=simple[kind], target=target, label=label)
    elif kind in ("mute", "unmute"):
        act = HAAction(domain="media_player", service="volume_mute", target=target, data={"is_volume_muted": kind == "mute"}, label=label)
    elif kind in ("volume_set", "volume_fade"):
        level = {"volume_level": m.get("volume") or 0.0}
        act = HAAction(domain="media_player", service="volume_set", target=target, data=level, label="Music: volume")
    elif kind == "source":
        act = HAAction(domain="media_player", service="select_source", target=target, data={"source": m.get("source")}, label=label)
    elif kind == "service" and m.get("service") and "." in str(m["service"]):
        domain, _, service = str(m["service"]).partition(".")
        act = HAAction(domain=domain, service=service, target=target, data=m.get("data"), label=m.get("label") or label)
    else:
        return None  # starting a playlist is not something a scene that switches the building off did
    return act.model_dump()
