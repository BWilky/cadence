"""Two storylines that always drive, four days each, held to what they did before auto mode was taken out.

They have what the three days of `test_as_before.py` have not: defaults beneath the day, chapters marked after midnight and
chapters that end, days given by a rule, by hand and by nothing, a template changed by day and by night, keypads that answer, a
connection lost and back, and a building that runs only when occupied under one template and not under the other. What is recorded,
how, and what the comparison leaves out is said there, and done there (`Run`, `held_to_the_record`)."""

from datetime import datetime, timedelta
from pathlib import Path

from cadence.engine.engine import KIND_PLAN, KIND_SCENE, KIND_TEMPLATE, Engine
from cadence.models import (
    CadenceScene,
    Chapter,
    ChapterDef,
    ChapterStart,
    DayPlan,
    PresenceConfig,
    RuleCondition,
    SceneLink,
    Settings,
    Template,
    TemplateRule,
    Variant,
    VariantCondition,
)
from cadence.seed import load_seed
from cadence.store import Store
from cadence.storylines import KIND_CHAPTER

from .conftest import FakeHA, make_engine
from .test_as_before import Clock, Run, _ch, at, clock, held_to_the_record

MOTION, HALL = "binary_sensor.motion", "binary_sensor.hall"
LAST = at(12, 0, day=26)


def _site(tmp_path: Path, name: str, scenes: list[str], lights: list[str], **settings) -> Engine:
    """A building with these looks, each one keypad scene that sets the lights and has an LED, and these settings. Auto mode is
    given as a stored document gives it, so that the line stands when the setting has gone and is read past."""
    store = Store(tmp_path / f"{name}.db")
    load_seed(store, "starter")
    ha = FakeHA()
    ha.set("sun.sun", "above_horizon", elevation=30.0)
    ha.set("sensor.lux", "500", device_class="illuminance")
    ha.set(MOTION, "off", _age_s=7200)
    ha.set(HALL, "off", _age_s=7200)
    eng = make_engine(store, ha, tmp_path)
    s = eng.settings().model_dump()
    s["sky"]["lux_entity"] = "sensor.lux"
    eng.save_settings(Settings(**{**s, "auto_source": "always", "auto_schedule": {}, **settings}))
    for sid in scenes:
        look = CadenceScene(id=sid, name=sid, ha_scenes=[SceneLink(entity_id=f"scene.{sid}", led_entity=f"switch.led_{sid}")])
        store.put(KIND_SCENE, sid, look.model_dump())
        ha.set(f"switch.led_{sid}", "off")
        ha.lutron_scenes[f"scene.{sid}"] = lights
    return eng


async def _step(run: Run, **answer) -> None:
    """Tick, let the keypads answer (the LED of a scene that was pressed comes on, the others go off), and write the step."""
    await run.tick()
    for scene in [call[2]["entity_id"] for call in run.sent() if call[:2] == ("scene", "turn_on")]:
        for led in [e for e in run.ha.states if e.startswith("switch.led_")]:
            state = "on" if led == f"switch.led_{scene.removeprefix('scene.')}" else "off"
            if run.ha.state(led) != state:
                await run.ha.fire(led, state)
    run.write(**answer)


# ------------------------------------------------------------------------------------- outside


def _outside(tmp_path: Path) -> Engine:
    """Two templates alike but for their looks, each with a default of its own: chapters at dusk, dark and late, and one marked
    after midnight that ends at sunrise. A rule gives Wednesday the one, every other day has the other."""
    rows = ("dusk", "dark", "late", "small_hours", "beneath")
    wednesday = TemplateRule(id="wed", name="Wednesdays", template_id="open", conditions=[RuleCondition(kind="weekday", weekdays=[2])])
    eng = _site(
        tmp_path,
        "outside",
        [f"{tid}_{row}" for tid in ("open", "shut") for row in rows],
        ["light.path", "light.door"],
        default_template_id="shut",
        rules=[wednesday],
        resend_after_minutes=10,
    )
    for tid in ("open", "shut"):
        chapters = [
            _ch("dusk", ChapterStart(kind="sun", sun_event="sunset", offset_minutes=-20), f"{tid}_dusk", fade_minutes=10),
            _ch("dark", ChapterStart(kind="sun", sun_event="dusk"), f"{tid}_dark", fade_minutes=5),
            _ch("late", clock("22:30"), f"{tid}_late", fade_minutes=5),
            _ch(
                "small_hours",
                ChapterStart(kind="clock", time="01:00", after_midnight=True),
                f"{tid}_small_hours",
                fade_minutes=5,
                end=ChapterStart(kind="sun", sun_event="sunrise"),
            ),
        ]
        look = [Variant(key="on", label="On", scene_ids=[f"{tid}_beneath"])]
        beneath = ChapterDef(id=f"{tid}_beneath", name=f"Beneath {tid}", variants=look, fade_minutes=5)
        eng.store.put(KIND_CHAPTER, beneath.id, beneath.model_dump())
        eng.store.put(KIND_TEMPLATE, tid, Template(id=tid, name=tid.capitalize(), chapters=chapters, default_chapter=beneath.id).model_dump())
    return eng


async def test_a_storyline_outside_with_a_default_beneath_it_does_what_it_did(monkeypatch, tmp_path):
    when = at(12, 0)
    run = Run(Clock(monkeypatch, when), _outside(tmp_path), tmp_path)
    while when <= LAST:
        run.move(when)
        answer = {}
        match when.strftime("%d %H:%M"):
            case "22 15:00":
                run.ha.set("sensor.lux", "20", device_class="illuminance")
            case "23 09:00":
                run.ha.set("sensor.lux", "900", device_class="illuminance")
            case "23 21:00":
                run.eng._begin_hold("The lights were changed by hand")
            case "24 00:30":  # today's template is changed while last night's marked chapter is still to come
                answer["swap"] = await run.eng.swap_template({"template_id": "open", "when": "next_chapter"})
            case "24 02:00":  # and that chapter is running
                await run.restart()
            case "24 23:00":
                answer["apply_again"] = await run.eng.manual_apply(None, None)
            case "25 00:20":
                answer["swap"] = await run.eng.swap_template({"template_id": "shut", "when": "now"})
            case "25 03:00":
                run.ha.connected.clear()
                run.eng._on_connection(False)
            case "25 03:30":
                run.ha.connected.set()
                run.eng._on_connection(True)
        await _step(run, **answer)
        when += timedelta(minutes=5)
    await run.eng.stop()
    held_to_the_record("outside", run.steps)


# ------------------------------------------------------------------------------------- indoors


SENSED = {
    "22 13:00": {"sensor.lux": "20"},
    "22 20:00": {MOTION: "on"},
    "22 20:30": {MOTION: "off"},
    "22 22:40": {MOTION: "on"},
    "22 22:44": {MOTION: "off"},
    "22 23:10": {MOTION: "on"},
    "22 23:11": {MOTION: "off"},
    "22 23:40": {MOTION: "on"},
    "22 23:50": {MOTION: "off"},
    "23 06:10": {MOTION: "on"},
    "23 06:12": {MOTION: "off"},
    "23 09:00": {"sensor.lux": "900"},
    "23 22:35": {MOTION: "on"},
    "23 22:50": {MOTION: "off"},
    "24 10:00": {HALL: "on"},
    "24 12:00": {HALL: "off"},
    "24 21:30": {HALL: "on", MOTION: "on"},
    "24 21:40": {HALL: "off", MOTION: "off"},
    "25 06:30": {MOTION: "on"},
    "25 06:31": {MOTION: "off"},
    "25 22:45": {MOTION: "on"},
    "25 22:46": {MOTION: "off"},
}
STARTS = ("00:00", "07:00", "08:00", "18:30", "21:00", "22:30")  # the chapters' of both templates


def _indoors(tmp_path: Path) -> Engine:
    """A busy day, which does not ask whether anyone is there, and a quiet one, which runs only when occupied. Both begin and end
    with the same shared chapter, which has a look for motion and one without. No default, and no chapter ends. The first two days
    are given the busy day by hand, a rule gives it to Friday, and Thursday has the quiet one, as every other day."""
    fridays = TemplateRule(id="fri", name="Fridays", template_id="busy", conditions=[RuleCondition(kind="weekday", weekdays=[4])])
    eng = _site(
        tmp_path,
        "indoors",
        ["day_bright", "day_dull", "evening", "night_motion", "night_still", "all_off"],
        ["light.hall", "light.stairs"],
        default_template_id="quiet",
        rules=[fridays],
        resend_after_minutes=None,
    )
    looks = [
        Variant(key="motion", label="Motion", when=VariantCondition(motion=True), scene_ids=["night_motion"]),
        Variant(key="still", label="Still", scene_ids=["night_still"]),
    ]
    night = ChapterDef(id="night", name="Night", variants=looks, fade_minutes=5, motion_entity=MOTION)
    eng.store.put(KIND_CHAPTER, night.id, night.model_dump())
    sky = [
        Variant(key="bright", label="Bright", when=VariantCondition(light="light"), scene_ids=["day_bright"]),
        Variant(key="dull", label="Dull", scene_ids=["day_dull"]),
    ]
    busy = [
        Chapter(id="night_early", ref="night", start=clock("00:00")),
        _ch("day", clock("07:00"), variants=sky, fade_minutes=10),
        _ch("evening", clock("18:30"), "evening", fade_minutes=10),
        Chapter(id="night_late", ref="night", start=clock("22:30")),
    ]
    quiet = [
        Chapter(id="night_early", ref="night", start=clock("00:00")),
        _ch("day", clock("08:00"), "day_dull", fade_minutes=5),
        Chapter(id="night_late", ref="night", start=clock("21:00")),
    ]
    presence = PresenceConfig(enabled=True, sensor=HALL, off_scene_id="all_off", timeouts=[{"start": "00:00", "minutes": 20}], fade_off_minutes=5)
    eng.store.put(KIND_TEMPLATE, "busy", Template(id="busy", name="Busy", chapters=busy).model_dump())
    eng.store.put(KIND_TEMPLATE, "quiet", Template(id="quiet", name="Quiet", chapters=quiet, presence=presence).model_dump())
    for day in ("2026-09-22", "2026-09-23"):
        eng.store.put(KIND_PLAN, day, DayPlan(date=day, template_id="busy").model_dump())
    return eng


def _next(when: datetime) -> datetime:
    """The next minute for half an hour after a sensor changed or a chapter could start, where a fade, a motion hold or the quiet
    time runs; else the next full five minutes, so that no start is stepped over."""
    for back in range(30):
        moment = (when - timedelta(minutes=back)).strftime("%d %H:%M")
        if moment in SENSED or moment[3:] in STARTS:
            return when + timedelta(minutes=1)
    return when + timedelta(minutes=5 - when.minute % 5)


async def test_a_storyline_indoors_that_runs_when_occupied_on_some_days_does_what_it_did(monkeypatch, tmp_path):
    when = at(12, 0)
    run = Run(Clock(monkeypatch, when), _indoors(tmp_path), tmp_path)
    while when <= LAST:
        run.move(when)
        moment = when.strftime("%d %H:%M")
        for entity, state in SENSED.get(moment, {}).items():
            await run.ha.fire(entity, state)
        match moment:
            case "23 20:00":
                run.eng._begin_hold("The lights were changed by hand")
            case "23 21:00":
                run.eng.resume_hold("released from the app")
            case "24 02:00":
                await run.restart()
        await _step(run)
        when = _next(when)
    await run.eng.stop()
    held_to_the_record("indoors", run.steps)
