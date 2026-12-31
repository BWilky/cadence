"""Storylines that always drive, held to what they did before auto mode was taken out.

Two run for four days each. They have what the three days of `test_as_before.py` have not: defaults beneath the day, chapters marked
after midnight and chapters that end, days given by a rule, by hand and by nothing, a template changed by day and by night, keypads
that answer, a connection lost and back, and a building that runs only when occupied under one template and not under the other.
Then the first of them again, for a day and a half, as the second storyline of a site, added while the site runs; and a day that
three rules want, whose rules set more than the template, with one of them switched on and off by hand. What is recorded, how, and
what the comparison leaves out is said there, and done there (`Run`, `held_to_the_record`)."""

from datetime import datetime, timedelta
from pathlib import Path

from cadence.config import Options
from cadence.engine.engine import KIND_PLAN, KIND_SCENE, KIND_TEMPLATE, Engine
from cadence.engine.site import Site
from cadence.models import (
    CadenceScene,
    Chapter,
    ChapterDef,
    ChapterStart,
    DayPlan,
    NamedCondition,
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
from cadence.services import commands, planner
from cadence.store import Store
from cadence.storylines import KIND_CHAPTER

from .conftest import FakeHA, make_engine
from .test_as_before import Clock, Run, _ch, at, clock, deaf, held_to_the_record
from .test_engine import _configure

MOTION, HALL = "binary_sensor.motion", "binary_sensor.hall"
LAST = at(12, 0, day=26)


# Auto mode as a stored document gives it, so that the line stands when the setting has gone and is read past.
ALWAYS = {"auto_source": "always", "auto_schedule": {}}


def _home(tmp_path: Path, name: str) -> tuple[Store, FakeHA]:
    store = Store(tmp_path / f"{name}.db")
    load_seed(store, "starter")
    ha = FakeHA()
    ha.set("sun.sun", "above_horizon", elevation=30.0)
    ha.set("sensor.lux", "500", device_class="illuminance")
    ha.set(MOTION, "off", _age_s=7200)
    ha.set(HALL, "off", _age_s=7200)
    return store, ha


def _alone(tmp_path: Path, name: str) -> Engine:
    return make_engine(*_home(tmp_path, name), tmp_path)


def _set_up(eng: Engine, scenes: list[str], lights: list[str], **settings) -> None:
    """Give a storyline these settings, and these looks, each one keypad scene that sets the lights and has an LED."""
    s = eng.settings().model_dump()
    s["sky"]["lux_entity"] = "sensor.lux"
    eng.save_settings(Settings(**{**s, **settings}))
    for sid in scenes:
        look = CadenceScene(id=sid, name=sid, ha_scenes=[SceneLink(entity_id=f"scene.{sid}", led_entity=f"switch.led_{sid}")])
        eng.store.put(KIND_SCENE, sid, look.model_dump())
        eng.ha.set(f"switch.led_{sid}", "off")
        eng.ha.lutron_scenes[f"scene.{sid}"] = lights


async def _step(run: Run, **answer) -> None:
    """Tick, let the keypads answer (the LED of a scene that was pressed comes on, those of its storyline's others go off), and
    write the step."""
    await run.tick()
    for scene in [call[2]["entity_id"] for call in run.sent() if call[:2] == ("scene", "turn_on")]:
        pressed = f"switch.led_{scene.removeprefix('scene.')}"
        keypads = next(leds for eng in (run.eng, run.beside) if eng is not None and pressed in (leds := eng.look_watch.every_led()))
        for led in [e for e in run.ha.states if e in keypads]:
            state = "on" if led == pressed else "off"
            if run.ha.state(led) != state:
                await run.ha.fire(led, state)
    run.write(**answer)


# ------------------------------------------------------------------------------------- outside


def _outside(eng: Engine, **settings) -> Engine:
    """Two templates alike but for their looks, each with a default of its own: chapters at dusk, dark and late, and one marked
    after midnight that ends at sunrise. A rule gives Wednesday the one, every other day has the other."""
    rows = ("dusk", "dark", "late", "small_hours", "beneath")
    wednesday = TemplateRule(id="wed", name="Wednesdays", template_id="open", conditions=[RuleCondition(kind="weekday", weekdays=[2])])
    looks = [f"{tid}_{row}" for tid in ("open", "shut") for row in rows]
    _set_up(eng, looks, ["light.path", "light.door"], default_template_id="shut", rules=[wednesday], **settings)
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
    clock = Clock(monkeypatch, when)
    run = Run(clock, _outside(_alone(tmp_path, "outside"), **ALWAYS, resend_after_minutes=10), tmp_path)
    while when <= LAST:
        run.move(when)
        answer = {}
        match when.strftime("%d %H:%M"):
            case "22 15:00":
                run.ha.set("sensor.lux", "20", device_class="illuminance")
            case "23 09:00":
                run.ha.set("sensor.lux", "900", device_class="illuminance")
            case "23 21:00":
                run.eng.hold.begin("The lights were changed by hand")
            case "24 00:30":  # today's template is changed while last night's marked chapter is still to come
                answer["swap"] = await run.eng.template_change.ask({"template_id": "open", "when": "next_chapter"})
            case "24 02:00":  # and that chapter is running
                await run.restart()
            case "24 23:00":
                answer["apply_again"] = await run.eng.by_request.look(None, None)
            case "25 00:20":
                answer["swap"] = await run.eng.template_change.ask({"template_id": "shut", "when": "now"})
            case "25 03:00":
                run.ha.connected.clear()
                run.eng.on_connection(False)
            case "25 03:30":
                run.ha.connected.set()
                run.eng.on_connection(True)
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


def _indoors(eng: Engine) -> Engine:
    """A busy day, which does not ask whether anyone is there, and a quiet one, which runs only when occupied. Both begin and end
    with the same shared chapter, which has a look for motion and one without. No default, and no chapter ends. The first two days
    are given the busy day by hand, a rule gives it to Friday, and Thursday has the quiet one, as every other day."""
    fridays = TemplateRule(id="fri", name="Fridays", template_id="busy", conditions=[RuleCondition(kind="weekday", weekdays=[4])])
    scenes = ["day_bright", "day_dull", "evening", "night_motion", "night_still", "all_off"]
    given = {**ALWAYS, "default_template_id": "quiet", "rules": [fridays], "resend_after_minutes": None}
    _set_up(eng, scenes, ["light.hall", "light.stairs"], **given)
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
    clock = Clock(monkeypatch, when)
    run = Run(clock, _indoors(_alone(tmp_path, "indoors")), tmp_path)
    while when <= LAST:
        run.move(when)
        moment = when.strftime("%d %H:%M")
        for entity, state in SENSED.get(moment, {}).items():
            await run.ha.fire(entity, state)
        match moment:
            case "23 20:00":
                run.eng.hold.begin("The lights were changed by hand")
            case "23 21:00":
                run.eng.look_back.resume("released from the app")
            case "24 02:00":
                await run.restart()
        await _step(run)
        when = _next(when)
    await run.eng.stop()
    held_to_the_record("indoors", run.steps)


# ------------------------------------------------------------------------------------- the second storyline of a site


class SiteRun(Run):
    """The same of a whole site: it is ticked as the add-on ticks it, one storyline after the other, and once there is a second
    storyline what stands of that one is written down beside the first one's."""

    def __init__(self, clock: Clock, store: Store, ha: FakeHA, tmp_path: Path) -> None:
        self.base = store
        super().__init__(clock, self._start(ha, tmp_path), tmp_path)

    def _start(self, ha: FakeHA, tmp_path: Path) -> Engine:
        """Build the site on what is stored, as the add-on does, with Home Assistant there. Returns the first storyline's engine."""
        said: list[dict] = []
        self.site = Site(ha, self.base, Options(dry_run=False, data_dir=tmp_path), said.append)  # type: ignore[arg-type]
        self.site.main.events = said  # type: ignore[attr-defined]  (the whole site's, as an open page hears them)
        self.site.share_chapters()
        for eng in self.site.engines.values():
            eng.on_connection(True)
        self.beside = next((eng for eng in self.site.engines.values() if not eng.primary), None)
        return self.site.main

    async def add(self, name: str) -> None:
        self.beside = self.site.engine((await self.site.add(name)).id)

    async def restart(self) -> None:
        old = self.eng
        await self.site.stop()
        for eng in self.site.engines.values():
            deaf(eng)
        self.eng = self._start(self.ha, self.tmp_path)
        self.eng.events[:0] = old.events[self._said :]
        self._said = 0

    async def one_pass(self) -> None:
        await self.site.tick_all()


async def test_a_second_storyline_of_a_site_and_the_first_beside_it_do_what_they_did(monkeypatch, tmp_path):
    """The first runs the starter's day. The second is added, with what the site gives a new one (auto mode "always" among it: nothing
    here sets it), is given the storyline above while in its own dry run, and goes live. On the way a manual hold on it with a
    restart, from its first evening over midnight and the end at sunrise to the evening of the template that a rule gives."""
    when = at(15, 0)
    clock = Clock(monkeypatch, when)
    store, ha = _home(tmp_path, "beside")
    for led in ("switch.led_day_sunny", "switch.led_day_cloudy", "switch.led_evening"):
        ha.set(led, "off")
    run = SiteRun(clock, store, ha, tmp_path)
    _configure(run.eng, ha)
    while when <= at(21, 0, day=23):
        run.move(when)
        match when.strftime("%d %H:%M"):
            case "22 15:10":
                await run.add("Garden")
            case "22 15:20":
                _outside(run.beside)
                run.site.share_chapters()  # (as a template saved in the app has its chapters shared)
            case "22 15:30":
                await run.site.change("garden", dry_run=False)
            case "22 17:00":
                ha.set("sensor.lux", "20", device_class="illuminance")
            case "22 21:00":
                run.beside.hold.begin("The lights were changed by hand")
            case "22 21:30":  # (the hold is on until the next chapter, at 22:30)
                await run.restart()
            case "23 09:00":
                ha.set("sensor.lux", "900", device_class="illuminance")
        await _step(run)
        when += timedelta(minutes=10)
    await run.site.stop()
    held_to_the_record("beside", run.steps)


# ------------------------------------------------------------------------------------- rules that set more than the template


def _three_rules(eng: Engine) -> None:
    """A Tuesday that three rules want. "Group in" holds only while it is switched on by hand, and makes the day occupied;
    "Tuesdays" makes it not occupied; "Every day" loses to both. Each writes a note. The looks go by whether the day is occupied."""
    group = NamedCondition(id="group_in", name="Group in", by_hand=True)
    tuesday, any_day = (RuleCondition(kind="weekday", weekdays=days) for days in ([1], list(range(7))))
    rules = [
        TemplateRule(
            id="group",
            name="Group in",
            template_id="full",
            conditions=[RuleCondition(kind="named", condition_id="group_in")],
            set_occupied=True,
            note="Breakfast at eight",
        ),
        TemplateRule(id="tuesdays", name="Tuesdays", template_id="spare", conditions=[tuesday], set_occupied=False, note="Quiet day"),
        TemplateRule(id="every_day", name="Every day", template_id="spare", conditions=[any_day], note="As usual"),
    ]
    looks = [f"{chapter}_{who}" for chapter in ("day", "evening") for who in ("some", "none")]
    _set_up(eng, looks, ["light.hall", "light.stairs"], **ALWAYS, default_template_id=None, rules=rules, named_conditions=[group])

    def day(cid: str, hhmm: str) -> Chapter:
        some = Variant(key="some", label="Some", when=VariantCondition(occupied=True), scene_ids=[f"{cid}_some"])
        return _ch(cid, clock(hhmm), variants=[some, Variant(key="none", label="None", scene_ids=[f"{cid}_none"])])

    for tid, starts in (("full", ("07:00", "18:00")), ("spare", ("09:00", "20:00"))):
        chapters = [day("day", starts[0]), day("evening", starts[1])]
        eng.store.put(KIND_TEMPLATE, tid, Template(id=tid, name=tid.capitalize(), chapters=chapters).model_dump())


async def test_a_day_whose_rules_change_and_set_more_than_the_template_goes_as_it_did(monkeypatch, tmp_path):
    when = at(0, 0)
    clock = Clock(monkeypatch, when)
    eng = _alone(tmp_path, "extras")
    _three_rules(eng)
    run = Run(clock, eng, tmp_path)

    async def switch(value: str) -> list:
        ok = await commands.handle(run.eng, {"command": "condition", "id": "group_in", "value": value})
        return [ok, run.eng.last_command["message"]]

    while when <= at(9, 30, day=23):
        run.move(when)
        answer = {}
        match when.strftime("%d %H:%M"):
            case "22 06:00":  # what "Tuesdays" set is taken back, and "Group in" sets its own
                answer["switch"] = await switch("on")
            case "22 10:00":  # the rule that has the day is edited, before "decide by": taken back and set again
                s = run.eng.settings()
                s.rules[0].note = "Breakfast at nine"
                run.eng.save_settings(s)
            case "22 11:00":  # a person says otherwise: that is theirs, whatever rule goes
                planner.set_occupied(run.eng, when.date(), False)
            case "22 13:00":  # after "decide by", by the switch's own effect: "Tuesdays" again
                answer["switch"] = await switch("off")
            case "22 14:00":  # it does not hold either way: nothing changes
                answer["switch"] = await switch("auto")
            case "22 16:00":
                await run.restart()
            case "22 17:00":
                answer["switch"] = await switch("on")
        await _step(run, **answer)
        when += timedelta(minutes=15)
    await run.eng.stop()
    held_to_the_record("extras", run.steps)
