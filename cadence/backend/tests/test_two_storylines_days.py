"""Three days of a building that takes in a second storyline on the first afternoon and lets it go on the third day,
beside the same three days of the same building without it. Whatever the second does, the first sends, posts, says and
stores what it does alone.

The second storyline is lamps and a switch: a default, a chapter in the evening, a chapter after midnight that ends, and
a door light that is left alone once somebody has changed it. The first has keypad scenes and lamps of its own, looks
that follow the sky, a start that waits for a sensor, one that waits for "asleep", and a chapter a sensor holds past
midnight. A rule in each picks the day's template. On the way: a guest at a lamp of each, a press at a wall keypad and a
Resume, a restart of the add-on, and Home Assistant away for an evening's hour and a half.

One clock is moved by hand, half an hour at a time, and what a step begins is let finish before the next, so that the two
runs can be compared step by step however slow the machine is."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from cadence.config import Options
from cadence.engine.by_hand import hands
from cadence.engine.engine import Engine
from cadence.engine.sending import lamp_runner
from cadence.engine.sending.ha_scenes import CONFIG_PREFIX
from cadence.engine.site import Site
from cadence.models import (
    CadenceScene,
    Chapter,
    ChapterDef,
    ChapterHold,
    ChapterStart,
    LampColour,
    LampGroup,
    LampLevel,
    LampScene,
    RuleCondition,
    Template,
    TemplateRule,
    Variant,
    VariantCondition,
)
from cadence.seed import load_seed
from cadence.services import lamp_editing
from cadence.store import Store

from .conftest import FakeHA
from .test_engine import _configure

START = datetime(2026, 9, 22, tzinfo=ZoneInfo("Etc/GMT+7"))  # a fixed clock: no time here depends on the machine's time-zone data
STEP = timedelta(minutes=30)
FIRST = {"sensor.cadence_status", "sensor.cadence_chapter", "sensor.cadence_days", "sensor.cadence_sky"}
SECOND = {e.replace("cadence_", "cadence_exterior_") for e in FIRST}
KEYPADS = ("switch.led_day_sunny", "switch.led_day_cloudy", "switch.led_evening")


class _Home(FakeHA):
    """Home Assistant, which shows a scene for each scene configuration it holds (what Cadence reads to find its own)."""

    async def rest(self, method, path, json=None):
        answer = await super().rest(method, path, json)
        scene = f"scene.{path.rsplit('/', 1)[-1]}"
        if scene.startswith(f"scene.{CONFIG_PREFIX}") and method == "POST":
            self.set(scene, "unknown", id=json["id"])
        elif scene.startswith(f"scene.{CONFIG_PREFIX}") and method == "DELETE":
            self.states.pop(scene, None)
        return answer


class _InTurns:
    """`asyncio` as the lamp runner sees it: a wait is so many turns of the loop, not so many seconds. By the time a look's
    lamps are checked, a lamp that obeys has reported."""

    def __getattr__(self, name: str):
        return getattr(asyncio, name)

    async def sleep(self, delay: float) -> None:
        for _ in range(50):
            await asyncio.sleep(0)


@pytest.fixture
def clock(monkeypatch) -> dict:
    """The one clock of the building: `time.time`, and both of every engine's, one made later as well."""
    clock = {"now": START}
    monkeypatch.setattr(Engine, "now", lambda self: clock["now"].astimezone(self.place.tz()))
    monkeypatch.setattr(Engine, "monotonic", lambda self: clock["now"].timestamp())
    monkeypatch.setattr(time, "time", lambda: clock["now"].timestamp())
    monkeypatch.setattr(lamp_runner, "asyncio", _InTurns())
    monkeypatch.setattr(hands, "SETTLE_S", 0)
    monkeypatch.setattr(hands, "BLIND_S", 0)
    return clock


# ----------------------------------------------------------------------------- the building


def _at(hhmm: str, **more) -> ChapterStart:
    return ChapterStart(kind="clock", time=hhmm, **more)


def _on(scene: str) -> list[Variant]:
    return [Variant(key="on", label="On", scene_ids=[scene])]


def _every_weekday(template: str) -> TemplateRule:
    weekdays = RuleCondition(kind="weekday", weekdays=[0, 1, 2, 3, 4])
    return TemplateRule(id="weekdays", name="Weekdays", template_id=template, conditions=[weekdays], note=f"{template} by its rule")


def _look(eng: Engine, look: str, **levels: int) -> None:
    """A lamp scene of these levels ("light__desk" is light.desk), used by the Cadence scene of the same id."""
    given = {lamp.replace("__", "."): LampLevel(brightness=level) for lamp, level in levels.items()}
    lamp_editing.save_lamp_scene(eng, LampScene(id=look, name=look, tone=LampColour(kelvin=2700), levels=given))
    scene = eng.store.get("scene", look) or CadenceScene(id=look, name=look).model_dump()
    eng.store.put("scene", look, {**scene, "lamp_scene_ids": [look]})


def _the_first(site: Site, ha: FakeHA) -> None:
    eng = site.main
    _configure(eng, ha)
    s = eng.settings()
    s.asleep_entity = "binary_sensor.asleep"
    s.default_template_id = None
    s.rules = [_every_weekday("standard_day")]
    eng.save_settings(s)
    lamp_editing.save_lamp_group(eng, LampGroup(id="hall", name="Hall", entities=["light.hall", "switch.sign"]))
    lamp_editing.save_lamp_group(eng, LampGroup(id="desks", name="Desks", entities=["light.desk"], leave_alone=True))
    _look(eng, "day_sunny", light__hall=0, light__desk=0, switch__sign=100)
    _look(eng, "day_cloudy", light__hall=40, light__desk=30, switch__sign=100)
    _look(eng, "evening_dark", light__hall=60, light__desk=20, switch__sign=0)
    by_sky = [
        Variant(key="sunny", label="Sunny", when=VariantCondition(sky=["sunny"]), scene_ids=["day_sunny"]),
        Variant(key="cloudy", label="Cloudy", scene_ids=["day_cloudy"]),
    ]
    occupied = ChapterStart(kind="sensor", entity_id="binary_sensor.occupied", earliest="08:00", latest="09:30")
    asleep = ChapterStart(kind="asleep", earliest="21:00", latest="01:00")
    in_the_lounge = ChapterHold(entity_id="binary_sensor.lounge", latest="01:30")
    chapters = [
        Chapter(id="morning", name="Morning", start=_at("07:00"), variants=by_sky),
        Chapter(id="coffee", name="Coffee", start=occupied, variants=_on("day_cloudy")),
        Chapter(id="day", name="Day", start=_at("10:00"), variants=by_sky, motion_entity="binary_sensor.motion"),
        Chapter(id="evening", name="Evening", start=_at("18:00"), variants=_on("evening_dark"), hold=in_the_lounge),
        Chapter(id="late", name="Late", start=asleep, variants=_on("day_cloudy")),
    ]
    eng.store.put("template", "standard_day", Template(id="standard_day", name="Standard day", chapters=chapters).model_dump())
    site.share_chapters()


def _the_second(site: Site) -> None:
    """What a person makes in the storyline just added: its lamps, its looks, its default, its day."""
    eng = site.engine("exterior")
    lamp_editing.save_lamp_group(eng, LampGroup(id="x_path", name="Path", entities=["light.x_path", "switch.x_sign"]))
    lamp_editing.save_lamp_group(eng, LampGroup(id="x_door", name="Front door", entities=["light.x_door"], leave_alone=True))
    _look(eng, "x_evening", light__x_path=60, light__x_door=60, switch__x_sign=100)
    _look(eng, "x_late", light__x_path=20, light__x_door=20, switch__x_sign=100)
    _look(eng, "x_low", light__x_door=5)
    eng.store.put("chapter", "x_low", ChapterDef(id="x_low", name="Low", variants=_on("x_low")).model_dump())
    chapters = [
        Chapter(id="evening", name="Evening", start=_at("18:00"), variants=_on("x_evening")),
        Chapter(id="late", name="Late", start=_at("00:30", after_midnight=True), end=_at("02:00"), variants=_on("x_late")),
    ]
    eng.store.put("template", "x_day", Template(id="x_day", name="Outside", chapters=chapters, default_chapter="x_low").model_dump())
    site.share_chapters()
    s = eng.settings()
    s.default_template_id = "x_day"  # today's: a rule no longer takes today in the afternoon
    s.rules = [_every_weekday("x_day")]
    eng.save_settings(s)


def _home() -> _Home:
    ha = _Home()
    ha.config["time_zone"] = str(START.tzinfo)
    ha.set("sun.sun", "above_horizon", elevation=30.0)
    ha.set("sensor.lux", "500", device_class="illuminance")
    for sensor in ("motion", "asleep", "lounge", "occupied"):
        ha.set(f"binary_sensor.{sensor}", "off", _age_s=3600)
    for led in KEYPADS:
        ha.set(led, "off")
    for lamp in ("light.hall", "light.desk", "light.x_path", "light.x_door"):
        ha.lamp(lamp)
    for switch in ("switch.sign", "switch.x_sign"):
        ha.switch(switch)
    return ha


# ----------------------------------------------------------------------------- the three days


def _outside(call: tuple) -> bool:
    """Whether a call is for the second storyline's lamps: everything of its own has a name that begins with x_."""
    return ".x_" in json.dumps(call)


def _documents(store: Store) -> tuple[dict[str, dict], list[str]]:
    """Every stored document that is not the second storyline's, and the names of those that are."""
    rows = store._conn.execute("SELECT kind, id, body FROM docs ORDER BY kind, id").fetchall()
    docs = {f"{r['kind']}/{r['id']}": json.loads(r["body"]) for r in rows}
    theirs = [key for key, doc in docs.items() if doc.get("storyline_id") == "exterior" or ":exterior/" in key or key == "storyline/exterior"]
    return {key: doc for key, doc in docs.items() if key not in theirs}, theirs


async def _finished(site: Site) -> None:
    """Wait for all that was begun: sends and their checks, a change by hand being judged, posts, mirrored scenes."""
    while begun := [t for eng in site.engines.values() for t in (*eng._under_way(), eng.publisher._task) if t is not None and not t.done()]:
        _, late = await asyncio.wait(begun, timeout=20)
        assert not late, f"never finished: {late}"


async def _keypads_answer(site: Site, ha: FakeHA) -> None:
    """The light of the keypad button whose scene was pressed comes on, and the others go off."""
    for led, (wanted, _) in list(site.main.look_watch.expected_leds.items()):
        if ha.state(led) != wanted:
            await ha.fire(led, wanted)


async def _three_days(tmp_path, clock: dict, *, second: bool) -> tuple[list[dict], list[dict]]:
    """The three days, with the second storyline or without it: what each step brought, and Activity from first to last."""
    hands.forget_own()
    clock["now"] = START
    store = Store(tmp_path / ("two.db" if second else "one.db"))
    load_seed(store, "starter")
    ha = _home()
    ha.posted = []

    def build() -> Site:
        site = Site(ha, store, Options(dry_run=False, data_dir=tmp_path), lambda message: None)  # type: ignore[arg-type]
        site.share_chapters()
        return site

    def home_assistant(there: bool) -> None:
        (ha.connected.set if there else ha.connected.clear)()
        for told in list(ha._conn):
            told(there)

    async def tick() -> None:
        await site.tick_all()
        await _finished(site)
        await _keypads_answer(site, ha)
        await _finished(site)

    site = build()
    _the_first(site, ha)
    home_assistant(True)
    steps: list[dict] = []
    while clock["now"] < START + timedelta(days=3):
        at = f"{(clock['now'] - START).days + 1} {clock['now']:%H:%M}"
        sent, posted = len(ha.calls), len(ha.posted)
        match at:
            # What the building's sensors see.
            case "1 08:30" | "2 08:00":
                await ha.fire("binary_sensor.occupied", "on")
            case "1 09:30" | "2 09:30":
                await ha.fire("binary_sensor.occupied", "off")
            case "1 11:00":
                await ha.fire("sensor.lux", "100", device_class="illuminance")
                await ha.fire("binary_sensor.motion", "on")
            case "1 14:00":
                await ha.fire("sensor.lux", "600", device_class="illuminance")
                await ha.fire("binary_sensor.motion", "off")
            case "1 20:00" | "2 21:00":
                await ha.fire("binary_sensor.lounge", "on")
            case "1 22:00" | "2 23:00":
                await ha.fire("binary_sensor.asleep", "on")
            case "2 01:00" | "2 23:30":
                await ha.fire("binary_sensor.lounge", "off")
            case "2 06:30" | "3 06:30":
                await ha.fire("binary_sensor.asleep", "off")
            # People.
            case "1 21:00":  # a guest switches two lights off: the desk's, and the one at the front door
                await ha.fire("light.desk", "off", **ha.lamps["light.desk"])
                await ha.fire("light.x_door", "off", **ha.lamps["light.x_door"])
            case "2 13:00":  # Evening is pressed at a wall keypad
                await ha.fire("switch.led_evening", "on")
                await ha.fire("switch.led_day_sunny", "off")
            case "2 15:00":  # a card's Resume, which names no storyline
                await ha.emit_event("cadence_command", {"command": "resume"})
            # The add-on and Home Assistant.
            case "2 03:00":  # the add-on is updated: the default is on outside, last night's last chapter inside
                await tick()
                await site.stop()
                for heard in (ha._listeners, ha._conn, *ha._events.values()):
                    heard.clear()
                ha.connected.clear()
                site = build()
                await site.tick_all()  # the first tick comes before Home Assistant has answered
                home_assistant(True)
            case "2 18:30":
                await tick()
                home_assistant(False)
            case "2 20:00":
                home_assistant(True)
            # The second storyline comes, goes live, and is removed.
            case "1 15:00" if second:
                await site.add("Exterior")
                _the_second(site)
            case "1 16:30" if second:
                await site.change("exterior", dry_run=False)
            case "3 12:00" if second:
                await site.remove("exterior")
        await _finished(site)
        await tick()
        first, (stored, theirs) = site.main, _documents(store)
        step = {
            "at": at,
            "sent": [call for call in ha.calls[sent:] if not _outside(call)],
            "posted": [post for post in ha.posted[posted:] if post[0] in FIRST],
            "status": first.last_status.model_dump(),
            "applied": first.look_on.record,
            "hold": first.hold.record.model_dump(),
            "journal": first.day_journal.record.dump(),
            "stored": stored,
            "mirrored": {path: scene for path, scene in ha.scene_configs.items() if "_x_" not in path},
        }
        outside = {
            "calls": [call for call in ha.calls[sent:] if _outside(call)],
            "posted": sorted({post[0] for post in ha.posted[posted:]} - FIRST),
            "there": sorted(ha.made),
            "stored": theirs,
            "mirrored": [path for path in ha.scene_configs if "_x_" in path],
        }
        steps.append(json.loads(json.dumps({**step, "outside": outside}, default=str)))
        clock["now"] += STEP
    said = [{key: value for key, value in line.items() if key != "seq"} for line in reversed(store.recent_log(100_000))]
    await site.stop()
    store.close()
    return steps, said


# What the second storyline's looks send, in one go each.
_WARM = {"color_temp_kelvin": 2700}
EVENING = [
    ["light", "turn_on", {"entity_id": ["light.x_door", "light.x_path"]}, {"brightness_pct": 60, **_WARM}],
    ["switch", "turn_on", {"entity_id": ["switch.x_sign"]}, None],
]
LATE = [
    ["light", "turn_on", {"entity_id": ["light.x_door", "light.x_path"]}, {"brightness_pct": 20, **_WARM}],
    ["switch", "turn_on", {"entity_id": ["switch.x_sign"]}, None],
]
LATE_BUT_THE_DOOR = [["light", "turn_on", {"entity_id": ["light.x_path"]}, {"brightness_pct": 20, **_WARM}], LATE[1]]
LOW = [  # the default: every lamp it does not name is switched off
    ["light", "turn_on", {"entity_id": ["light.x_door"]}, {"brightness_pct": 5, **_WARM}],
    ["light", "turn_off", {"entity_id": ["light.x_path"]}, None],
    ["switch", "turn_off", {"entity_id": ["switch.x_sign"]}, None],
]


async def test_a_storyline_that_comes_and_goes_leaves_the_first_as_it_was(tmp_path, clock):
    alone, said_alone = await _three_days(tmp_path, clock, second=False)
    beside, said = await _three_days(tmp_path, clock, second=True)

    # The first storyline: every step of the three days, and every line of Activity.
    for one, other in zip(alone, beside, strict=True):
        for what in one.keys() - {"outside"}:
            assert other[what] == one[what], f"{what} at {one['at']}"
    about_storylines = [line["message"] for line in said if line["message"].startswith('Storyline "')]
    assert [line for line in said if "storyline" not in line and line["message"] not in about_storylines] == said_alone
    assert sum(bool(step["sent"]) for step in alone) > 10 and len(alone[-1]["mirrored"]) == 3  # (there was something to compare)

    # The second: what it sent, and when. Nothing while it was in dry run, nothing as it went live, nothing as it went.
    assert {step["at"]: step["outside"]["calls"] for step in beside if step["outside"]["calls"]} == {
        "1 18:00": EVENING,
        "2 00:30": LATE_BUT_THE_DOOR,  # the guest's
        "2 02:00": LOW,  # the night is over: the door's light too
        "2 18:00": EVENING,
        "2 20:00": EVENING,  # Home Assistant is back: a new storyline sends its look again
        "3 00:30": LATE,
        "3 02:00": LOW,
    }
    for what in ("there", "stored", "mirrored"):  # its entities, its documents, its scenes in Home Assistant
        lived = [step["at"] for step in beside if set(step["outside"][what]) - FIRST]
        assert (lived[0], lived[-1]) == ("1 15:00", "3 11:30"), what
    assert {entity for step in beside for entity in step["outside"]["posted"]} == SECOND
    assert about_storylines == [
        'Storyline "Exterior" added (dry run)',
        'Storyline "Exterior": dry run off',
        'Storyline "Exterior" removed, with 1 template, 3 chapters, 3 scenes, 2 lamp groups, 3 lamp scenes, 2 planned days',
    ]
    assert "Back after 90 minutes: 'Evening' · On" in [line["message"] for line in said if line.get("storyline") == "exterior"]
    assert not any(line["message"].startswith("Back after") for line in said_alone)
