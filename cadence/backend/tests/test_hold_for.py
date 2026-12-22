"""Hold for a set time: how long a hold begun by a change by hand lasts is the chapter's choice, and when the minutes are
up the lights fade back to the chapter's look."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta

import pytest

from cadence.engine import hands, lamp_runner
from cadence.engine.engine import KIND_RUNTIME, KIND_TEMPLATE
from cadence.engine.site import Site
from cadence.migrate import migrate_hold_length
from cadence.models import ChapterDef, ChapterMusic, ManualHold, MusicAction, Settings, Storyline, Variant
from cadence.storylines import scoped

from .conftest import make_engine
from .test_engine import TZ, _configure, _freeze
from .test_lamps_engine import CT
from .test_lamps_presence import START
from .test_lamps_presence import _setup as _lamps_setup
from .test_presence import NINE, SENSOR, _fading, _setup
from .test_template_command import _outcome, _templates, _vacant_mode
from .test_template_waits import _both_occupied_only

SUNNY = "scene.day_sunny"
HALL = [MusicAction(kind="play_playlist", entity_id="media_player.hall", media_content_id="spotify:playlist:A")]
FADE_BACK = ("lutron_scene_fade", "fade_to_scene", None, {"scene": SUNNY, "duration": 1200})  # Daytime's own 20 minutes


def _chapter(engine, chapter_id: str = "daytime_am", **fields) -> None:
    """Change one chapter of the starter day (written out in full on the template, as the tests' engines keep it)."""
    t = engine.store.get(KIND_TEMPLATE, "standard_day")
    for ch in t["chapters"]:
        if ch["id"] == chapter_id:
            ch.update(fields)
    engine.store.put(KIND_TEMPLATE, "standard_day", t)


def _hold_for(engine, minutes: float, template: str = "standard_day") -> None:
    t = engine.store.get(KIND_TEMPLATE, template)
    for ch in t["chapters"]:
        if ch["id"] in ("daytime_am", "daytime_am_o"):
            ch.update(on_hand_change="hold_for", hold_minutes=minutes)
    engine.store.put(KIND_TEMPLATE, template, t)


async def _settle():
    for _ in range(5):
        await asyncio.sleep(0)


async def _by_hand(engine, fake_ha) -> None:
    """Someone turns the look off at a keypad, after it has landed."""
    await fake_ha.fire("switch.led_day_sunny", "on")  # the look's own LED lights as expected
    for k in list(engine.expected_leds):
        engine.expected_leds[k] = (engine.expected_leds[k][0], time.time() - 1)
    await fake_ha.fire("switch.led_day_sunny", "off")


def _logged(engine, text: str) -> list[str]:
    return [e["entry"]["message"] for e in engine.events if e.get("type") == "log" and text in e["entry"]["message"]]


def _touching(fake_ha, entity: str) -> list:
    return [c for c in fake_ha.calls if entity in str(c)]


async def _lit_and_held(engine, fake_ha, minutes: float | None, *, music: bool = False) -> None:
    """Daytime at nine, its look up (and its music, if asked), then changed by hand on a chapter that holds for `minutes`
    (or until the next chapter, with None)."""
    _configure(engine, fake_ha)
    fake_ha.lutron_scenes = {SUNNY: ["light.bar"]}
    if minutes is not None:
        _hold_for(engine, minutes)
    if music:
        _chapter(engine, music=ChapterMusic(plays=HALL).model_dump())
    _freeze(engine, NINE)
    await engine.tick()
    await _settle()
    await _by_hand(engine, fake_ha)
    await engine.tick()
    fake_ha.calls.clear()


# ----------------------------------------------------------------------------- how long a hold lasts
async def test_a_hold_for_chapter_holds_for_its_minutes(engine, fake_ha):
    await _lit_and_held(engine, fake_ha, 30)
    assert engine.hold.active and engine.hold.timed
    assert engine.hold.until == (NINE + timedelta(minutes=30)).isoformat()
    assert engine.store.get(KIND_RUNTIME, "state")["hold"]["timed"] is True  # kept with the hold


async def test_the_building_setting_is_no_longer_read(engine, fake_ha):
    s = engine.settings()
    s.hold_mode, s.hold_timeout_minutes = "timeout", 15  # as the building was set before the chapters chose
    engine.save_settings(s)
    await _lit_and_held(engine, fake_ha, None)  # Daytime is left on "hold"
    assert engine.hold.active and not engine.hold.timed
    assert engine.hold.until == engine.last_status.next_chapter["at"]
    _freeze(engine, NINE + timedelta(minutes=16))
    await engine.tick()
    assert engine.hold.active and fake_ha.calls == []


# ----------------------------------------------------------------------------- when the minutes are up
@pytest.mark.parametrize("settled", [True, False])
async def test_when_the_minutes_are_up_the_look_fades_back(engine, fake_ha, settled):
    await _lit_and_held(engine, fake_ha, 30, music=True)
    if not settled:
        # The chapter's music not settled (as after a template change that kept what played): a look applied as a look
        # change would start it ("once"); the fade back must not.
        engine.applied["music"] = {**engine.applied["music"], "key": None}
        engine._persist_runtime()
    _freeze(engine, NINE + timedelta(minutes=29))
    await engine.tick()
    assert engine.hold.active and fake_ha.calls == []
    _freeze(engine, NINE + timedelta(minutes=31))
    await engine.tick()
    await _settle()
    assert not engine.hold.active
    assert FADE_BACK in fake_ha.calls  # the look's scene, with the chapter's own fade
    assert not [c for c in fake_ha.calls if c[0] == "media_player"]  # the chapter's music is not started again
    assert _logged(engine, "Manual hold timeout elapsed")
    assert [m for m in _logged(engine, "Hold over after 30 minutes: fading back to 'Daytime'")]
    assert engine.applied["chapter_id"] == "daytime_am" and engine.transition and engine.transition["label"] == "Daytime"
    n = len(fake_ha.calls)
    await engine.tick()  # once only
    assert len(fake_ha.calls) == n


async def test_a_timed_hold_still_ends_at_the_next_chapter(engine, fake_ha):
    await _lit_and_held(engine, fake_ha, 600)  # longer than the chapter has left
    assert not engine.hold.timed  # so it is an ordinary hold, which the next chapter ends
    _freeze(engine, datetime(2026, 9, 22, 11, 46, tzinfo=TZ))  # Daytime Meal
    await engine.tick()
    assert not engine.hold.active
    assert _logged(engine, "Manual hold released at chapter change")
    assert not _logged(engine, "Hold over")
    assert engine.applied["chapter_id"] == "meal_lunch"


LUNCH = datetime(2026, 9, 22, 11, 45, tzinfo=TZ)  # the chapter after Daytime


async def _said(engine, fake_ha, minutes: float, monkeypatch) -> None:
    """`_lit_and_held`, and the change judged and said in Activity."""
    monkeypatch.setattr(hands, "SETTLE_S", 0.05)
    await _lit_and_held(engine, fake_ha, minutes)
    await asyncio.sleep(0.15)
    await _settle()


async def test_minutes_that_end_before_the_next_chapter_are_timed(engine, fake_ha, monkeypatch):
    """Daytime has 165 minutes left at nine: a hold for 164 of them ends on its own, and says so."""
    await _said(engine, fake_ha, 164, monkeypatch)
    assert engine.hold.active and engine.hold.timed
    assert engine.hold.until == (LUNCH - timedelta(minutes=1)).isoformat()
    assert _logged(engine, ": holding until 11:44")


@pytest.mark.parametrize("minutes", [165, 600])
async def test_minutes_past_the_next_chapter_are_an_ordinary_hold(engine, fake_ha, minutes, monkeypatch):
    """A hold for the chapter's minutes that would end at or after the next chapter: it ends at the next chapter, says
    so, and is not timed (no fade back; the next chapter applies)."""
    await _said(engine, fake_ha, minutes, monkeypatch)
    assert engine.hold.active and not engine.hold.timed
    assert datetime.fromisoformat(engine.hold.until) == LUNCH
    assert _logged(engine, ": holding until 11:45") and not _logged(engine, "holding until 12:")
    _freeze(engine, LUNCH + timedelta(minutes=1))
    await engine.tick()
    assert not engine.hold.active and engine.applied["chapter_id"] == "meal_lunch"
    assert _logged(engine, "Manual hold released at chapter change") and not _logged(engine, "Hold over")


async def test_nothing_fades_back_into_a_building_fading_off(engine, fake_ha):
    """A chapter that holds for a set time in a day that runs only when occupied: someone changes the look by hand while
    the building is in use, then everyone leaves. The quiet time runs out first; when the minutes are up the building is
    fading off: the hold ends and nothing is sent to it."""
    _setup(engine, fake_ha, NINE, led="off", sensor="on")
    _hold_for(engine, 65)
    await engine.tick()  # in use: the look comes up
    engine.exec.forget_lutron_fades()  # the look's own slow fade has long landed
    await _by_hand(engine, fake_ha)
    await fake_ha.fire(SENSOR, "off")  # and everyone leaves
    await engine.tick()
    assert engine.hold.active and engine.hold.timed and engine.presence.state == "in_use"
    fake_ha.calls.clear()
    _freeze(engine, NINE + timedelta(minutes=61))  # the quiet time (60 min) is over: the fade-off starts
    await engine.tick()
    assert engine.presence.state == "fading_off"
    _freeze(engine, NINE + timedelta(minutes=66))
    await engine.tick()
    await engine.tick()
    assert not engine.hold.active and engine.presence.state == "fading_off"
    assert _touching(fake_ha, SUNNY) == []
    assert not _logged(engine, "Hold over")


async def test_a_lamp_switched_on_in_an_empty_building_gets_no_fade_back(engine, fake_ha, monkeypatch):
    """The building is empty and dark, the look only noted; a lamp switched on at its own switch starts a hold by hand
    (timed, on this chapter). Nobody is ever seen: when the minutes are up the hold ends and nothing is sent."""
    monkeypatch.setattr(lamp_runner, "CHECK_AT", (0.05, 0.10, 0.15))
    monkeypatch.setattr(lamp_runner, "FINAL_LOOK_S", 0.05)
    _lamps_setup(engine, fake_ha, [START])
    _hold_for(engine, 30)
    try:
        await engine.tick()
        assert engine.presence.state == "empty" and engine.presence.led_confirmed and engine.applied["noted"]
        n = len(fake_ha.calls)
        await fake_ha.fire("light.b", "on", **fake_ha.lamps["light.b"], brightness=255, **CT)
        await engine.tick()
        assert engine.hold.active and engine.hold.timed and engine.presence.state == "in_use"
        _freeze(engine, NINE + timedelta(minutes=31))
        await engine.tick()
        await engine.tick()
        await _settle()
        assert not engine.hold.active
        assert [c for c in fake_ha.calls[n:] if SUNNY in str(c) or "light.a" in str(c)] == []
        assert not _logged(engine, "Hold over")
    finally:
        engine.lamps.stop_all()
        await engine.lamps.settle()


async def test_a_template_switch_that_waits_with_a_hold_by_hand_gets_no_fade_back(engine, fake_ha):
    """A light switched on by hand in the empty building on the switch's own tick: the switch waits ("quiet"), the new
    template's look is only noted, the hold is by hand and timed. When the minutes are up nothing is sent."""
    _templates(engine, fake_ha)
    _vacant_mode(engine, fake_ha)
    _both_occupied_only(engine)
    for tid in ("standard_day", "occupied"):
        _hold_for(engine, 30, tid)
    await engine.tick()  # today runs the default, only when occupied: empty, dark
    assert engine.presence.state == "empty" and engine.presence.led_confirmed
    fake_ha.calls.clear()
    fake_ha.set("switch.led_all_off", "off")  # someone switched a light on at the wall, just before the switch
    assert await engine.handle_command({"command": "template", "template_id": "occupied", "fade_minutes": 0})
    assert _outcome(engine) == "quiet" and engine.hold.active and engine.hold.timed and engine.applied["noted"]
    _freeze(engine, NINE + timedelta(minutes=31))
    await engine.tick()
    await engine.tick()
    assert not engine.hold.active and engine.presence.state == "in_use"
    assert [c for c in fake_ha.calls if c[0] in ("scene", "lutron_scene_fade", "media_player")] == []
    assert not _logged(engine, "Hold over")


async def test_a_light_touched_during_the_fade_off_on_the_switchs_tick_gets_no_fade_back(engine, fake_ha):
    """The same with the hold begun by a light changed during the fade-off, on the switch's tick."""
    _templates(engine, fake_ha)
    _vacant_mode(engine, fake_ha)
    _both_occupied_only(engine)
    for tid in ("standard_day", "occupied"):
        _hold_for(engine, 30, tid)
    fake_ha.set("switch.led_all_off", "off")
    fake_ha.lutron_scenes = {"scene.all_off": ["light.bar"]}
    fake_ha.set("light.bar", "on", brightness=200)
    await fake_ha.fire("binary_sensor.motion", "on")
    await engine.tick()
    await fake_ha.fire("binary_sensor.motion", "off")
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.presence.state == "fading_off"
    touched = NINE + timedelta(minutes=65)
    _freeze(engine, touched)
    await fake_ha.emit_event("lutron_scene_fade_released", {"job_id": 1, "entity_id": "light.bar", "reason": "override"})
    _freeze(engine, touched + timedelta(seconds=3))
    assert await engine.handle_command({"command": "template", "template_id": "occupied", "fade_minutes": 0})
    assert _outcome(engine) == "quiet" and engine.hold.timed and engine.applied["noted"]
    fake_ha.calls.clear()
    _freeze(engine, touched + timedelta(minutes=31))
    await engine.tick()
    await engine.tick()
    assert not engine.hold.active
    assert [c for c in fake_ha.calls if c[0] in ("scene", "lutron_scene_fade", "media_player")] == []
    assert not _logged(engine, "Hold over")


async def test_a_light_touched_during_the_fade_off_fades_back_while_the_building_is_in_use(engine, fake_ha):
    """A light changed by hand during the fade-off brings the building back into use, under a hold by hand. The look
    had been on, and the quiet time has not run out when the minutes are up: the lights fade back, as any look would
    be sent to a building in use."""
    await _fading(engine, fake_ha)
    _hold_for(engine, 30)
    t = NINE + timedelta(minutes=65)
    _freeze(engine, t)
    await engine.tick()
    await fake_ha.emit_event("lutron_scene_fade_released", {"job_id": 2, "entity_id": "light.lounge", "reason": "override"})
    await engine.tick()
    _freeze(engine, t + timedelta(seconds=3))
    await engine.tick()
    assert engine.hold.active and engine.hold.timed and engine.presence.state == "in_use"
    assert not engine.applied.get("noted")
    fake_ha.calls.clear()
    _freeze(engine, t + timedelta(minutes=31))
    await engine.tick()
    assert not engine.hold.active and engine.presence.state == "in_use"
    assert FADE_BACK in fake_ha.calls and _logged(engine, "Hold over after 30 minutes")


# ----------------------------------------------------------------------------- restarts and holds from before
async def test_a_timed_hold_survives_a_restart(engine, fake_ha, store, tmp_path):
    await _lit_and_held(engine, fake_ha, 30)
    again = make_engine(store, fake_ha, tmp_path)
    _freeze(again, NINE + timedelta(minutes=10))
    await again.tick()
    assert again.hold.active and again.hold.timed and fake_ha.calls == []
    assert again.hold.until == (NINE + timedelta(minutes=30)).isoformat()
    _freeze(again, NINE + timedelta(minutes=31))
    await again.tick()
    assert not again.hold.active and FADE_BACK in fake_ha.calls


async def test_a_restart_across_the_end_still_fades_back(engine, fake_ha, store, tmp_path):
    """The first tick after a start runs before Home Assistant answers: the hold waits for it, then fades back once."""
    await _lit_and_held(engine, fake_ha, 30)
    fake_ha.connected.clear()
    again = make_engine(store, fake_ha, tmp_path, connect=False)
    _freeze(again, NINE + timedelta(minutes=31))
    await again.tick()
    assert again.hold.active and again.hold.timed and fake_ha.calls == []
    fake_ha.connected.set()
    again._on_connection(True)
    await again.tick()
    await again.tick()
    assert not again.hold.active
    assert fake_ha.calls.count(FADE_BACK) == 1
    assert len([m for m in _logged(again, "Hold over after 30 minutes")]) == 1


async def test_home_assistant_dropping_across_the_end_still_fades_back(engine, fake_ha):
    await _lit_and_held(engine, fake_ha, 30)
    fake_ha.connected.clear()
    engine._on_connection(False)
    _freeze(engine, NINE + timedelta(minutes=31))
    await engine.tick()
    assert engine.hold.active and fake_ha.calls == []
    fake_ha.connected.set()
    engine._on_connection(True)
    _freeze(engine, NINE + timedelta(minutes=33))
    await engine.tick()
    await engine.tick()
    assert not engine.hold.active and fake_ha.calls.count(FADE_BACK) == 1


async def test_a_hold_from_before_the_upgrade_ends_at_the_next_chapter(engine, fake_ha, store, tmp_path):
    _configure(engine, fake_ha)
    _freeze(engine, NINE)
    await engine.tick()
    # A hold the building's "hold for a fixed time" began: its record has an end and no `timed`.
    engine.hold = ManualHold(active=True, since=NINE.isoformat(), until=(NINE + timedelta(minutes=30)).isoformat(), reason="x")
    engine._persist_runtime()
    rt = store.get(KIND_RUNTIME, "state")
    rt["hold"].pop("timed")
    store.put(KIND_RUNTIME, "state", rt)
    fake_ha.calls.clear()
    again = make_engine(store, fake_ha, tmp_path)
    _freeze(again, NINE + timedelta(minutes=31))
    await again.tick()
    assert again.hold.active and not again.hold.timed and fake_ha.calls == []
    _freeze(again, datetime(2026, 9, 22, 11, 46, tzinfo=TZ))
    await again.tick()
    assert not again.hold.active


# ----------------------------------------------------------------------------- the migration
def _doc(id_: str, **kw) -> dict:
    d = ChapterDef(id=id_, name=id_.title(), variants=[Variant(key="default", label="Default", scene_ids=["day_sunny"])], **kw).model_dump()
    if "on_hand_change" not in kw:
        d.pop("on_hand_change")  # stored before chapters chose
        d.pop("hold_minutes")
    return d


def _settings(view, mode: str, minutes) -> None:
    raw = view.get("settings", "main") or Settings().model_dump()
    raw.update(hold_mode=mode, hold_timeout_minutes=minutes)
    view.put("settings", "main", raw)


def test_migration_gives_chapters_the_buildings_minutes(store):
    view = scoped(store)
    _settings(view, "timeout", 45)
    view.put("chapter", "morning", _doc("morning"))
    view.put("chapter", "evening", _doc("evening", on_hand_change="carry_on"))
    chose = view.get("chapter", "evening")
    notes = migrate_hold_length(view)
    assert notes == ["Chapters now hold for 45 minutes after a change by hand, as the building's setting did"]
    morning, evening = view.get("chapter", "morning"), view.get("chapter", "evening")
    assert (morning["on_hand_change"], morning["hold_minutes"]) == ("hold_for", 45)
    assert evening == chose  # chose already: left alone
    assert view.get("settings", "main")["hold_mode"] == "next_chapter"  # done: it acts once
    before = view.list("chapter")
    assert migrate_hold_length(view) == []  # a second run changes nothing
    assert view.list("chapter") == before
    view.put("chapter", "late", _doc("late"))  # written later without the key (a seed imported, a page left open)
    assert migrate_hold_length(view) == []
    assert "on_hand_change" not in view.get("chapter", "late")  # it reads as "hold"


@pytest.mark.parametrize("minutes", [None, 0, -5, "soon"])
def test_migration_takes_sixty_minutes_for_an_odd_setting(store, minutes):
    view = scoped(store)
    raw = Settings(hold_mode="timeout").model_dump()
    raw["hold_timeout_minutes"] = minutes
    store.put("settings", "main", raw)  # as a hand-edited or damaged document might hold it
    view.put("chapter", "morning", _doc("morning"))
    assert migrate_hold_length(view) == ["Chapters now hold for 60 minutes after a change by hand, as the building's setting did"]
    assert view.get("chapter", "morning")["hold_minutes"] == 60


def test_migration_leaves_chapters_alone_when_the_building_held_until_the_next_chapter(store):
    view = scoped(store)
    _settings(view, "next_chapter", 45)
    view.put("chapter", "morning", _doc("morning"))
    assert migrate_hold_length(view) == []
    assert "on_hand_change" not in view.get("chapter", "morning")
    assert migrate_hold_length(scoped(store, "nowhere")) == []  # no settings at all: nothing, and no error


def test_migration_reaches_chapters_not_yet_shared(store, fake_ha, tmp_path):
    """A building that upgrades from before shared chapters: its chapters are still written out in the templates at
    start, and the shared chapters made from them keep the building's minutes."""
    from cadence.config import Options
    from cadence.seed import load_seed

    load_seed(store, "starter")
    template = store.get("template", "standard_day")
    for ch in template["chapters"]:
        ch.pop("ref", None)  # 0.19 and before: written out in full, without the chapter's choice
        ch.pop("on_hand_change", None)
        ch.pop("hold_minutes", None)
    store.put("template", "standard_day", template)
    _settings(scoped(store), "timeout", 20)
    site = Site(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)  # type: ignore[arg-type]
    site.share_chapters()
    assert all(ch.get("ref") for ch in store.get("template", "standard_day")["chapters"])  # shared
    docs = store.list("chapter")
    assert docs and all((d["on_hand_change"], d["hold_minutes"]) == ("hold_for", 20) for d in docs)


async def test_migration_is_per_storyline(store, fake_ha, tmp_path):
    from cadence.config import Options

    main = scoped(store)
    _settings(main, "next_chapter", 60)
    store.put("storyline", "ext", Storyline(id="ext", name="Exterior", settings={"hold_mode": "timeout", "hold_timeout_minutes": 20}).model_dump())
    ext = scoped(store, "ext")
    main.put("chapter", "morning", _doc("morning"))
    ext.put("chapter", "porch", _doc("porch"))
    site = Site(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)  # type: ignore[arg-type]
    site.share_chapters()  # what main.py runs at start
    porch, morning = ext.get("chapter", "porch"), main.get("chapter", "morning")
    assert (porch["on_hand_change"], porch["hold_minutes"]) == ("hold_for", 20)
    assert "on_hand_change" not in morning  # main held until the next chapter
    said = [(e.get("storyline"), e["message"]) for e in store.recent_log()]
    assert ("ext", "Chapters now hold for 20 minutes after a change by hand, as the building's setting did") in said
    assert ext.get("settings", "main")["hold_mode"] == "next_chapter"  # the storyline's own setting
    assert store.get("storyline", "ext")["settings"]["hold_mode"] == "next_chapter"
    assert not any(not s and m.startswith("Chapters now hold") for s, m in said)
