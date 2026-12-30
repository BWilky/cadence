"""The sites the tapes are played on (`tape.py`): what each has stored before it starts, and what stands in the building.

Each scenario has a function here of the tape's own name, which `play` calls: it answers what `TapedSite` is given (`start`, `documents`
and `storylines`). What Home Assistant has, the scenario's script puts there before the site begins. Every name is made up."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from cadence.chapters import strip
from cadence.models import (
    STORYLINE_FIELDS,
    CadenceScene,
    Chapter,
    ChapterDef,
    ChapterStart,
    LampColour,
    LampGroup,
    LampLevel,
    LampScene,
    SceneLink,
    Settings,
    SkyConfig,
    Storyline,
    Template,
    Variant,
    VariantCondition,
)

ZONE = ZoneInfo("Etc/GMT+7")  # a fixed offset: no time here depends on the machine's time-zone data


# ------------------------------------------------------------------------------------- documents, as the store keeps them


def at(hhmm: str, **more) -> ChapterStart:
    return ChapterStart(kind="clock", time=hhmm, **more)


def by_sun(event: str, offset: int = 0, **more) -> ChapterStart:
    return ChapterStart(kind="sun", sun_event=event, offset_minutes=offset, **more)


def look(scene: str, key: str = "on", label: str = "On", **when) -> Variant:
    """One of a chapter's looks: a Cadence scene, and when it is the one (`VariantCondition`; nothing: always)."""
    return Variant(key=key, label=label, when=VariantCondition(**when), scene_ids=[scene])


def place(chapter: str, start: ChapterStart, **more) -> Chapter:
    """A shared chapter's place on a template."""
    return Chapter(id=chapter, ref=chapter, start=start, **more)


def lamp_scene(id_: str, name: str, kelvin: int, **levels: int) -> LampScene:
    """A lamp scene of these levels ("light__desk" is light.desk)."""
    given = {lamp.replace("__", "."): LampLevel(brightness=level) for lamp, level in levels.items()}
    return LampScene(id=id_, name=name, tone=LampColour(kelvin=kelvin), levels=given)


def stored(storyline: str = "main", **kinds: list[BaseModel]) -> dict[str, dict[str, dict]]:
    """A storyline's documents as the store keeps them, `{kind: {id: body}}`: another storyline's than the first say whose they are,
    and a template keeps only the places of its chapters."""
    whose = {} if storyline == "main" else {"storyline_id": storyline}
    return {kind: {doc.id: {**strip(doc.model_dump(mode="json")), **whose} for doc in docs} for kind, docs in kinds.items()}


def together(*sets: dict[str, dict[str, dict]]) -> dict[str, dict[str, dict]]:
    """Several storylines' documents in one store."""
    all_of_them: dict[str, dict[str, dict]] = {}
    for documents in sets:
        for kind, docs in documents.items():
            all_of_them.setdefault(kind, {}).update(docs)
    return all_of_them


def storyline(id_: str, name: str, settings: Settings, **more) -> dict:
    """A storyline's own document, with the settings a storyline keeps for itself."""
    own = settings.model_dump(mode="json", include=set(STORYLINE_FIELDS))
    return Storyline(id=id_, name=name, settings=own, **more).model_dump(mode="json")


# ------------------------------------------------------------------------------------- the sky over the building

SUN = [("00:00", -41), ("05:30", -15), ("07:00", 0), ("10:00", 27), ("13:10", 41), ("16:20", 27), ("19:10", 0), ("20:50", -15), ("24:00", -41)]
SUN_TOP = "13:10"


class Sky:
    """The light sensor and the sun, going on while the script goes from one time to the next: the sensor reports every ten minutes
    when its reading is another, the sun every thirty. `light` has each day's readings, by the day of the month, as `(HH:MM, lux)`:
    between two of them the light changes evenly."""

    LIGHT, SUN = "sensor.outdoor_light", "sun.sun"

    def __init__(self, site, light: dict[int, list[tuple[str, float]]]) -> None:
        self.site = site
        self.light = light
        self._last = ""  # what the sensor said last

    async def until(self, hhmm: str, day: int) -> None:
        now = self.site.clock.now()
        report = now.replace(minute=now.minute // 10 * 10, second=0, microsecond=0)
        end = now.replace(day=day, hour=int(hhmm[:2]), minute=int(hhmm[3:5]), second=0, microsecond=0)
        while (report := report + timedelta(minutes=10)) <= end:
            await self.site.until(f"{report:%H:%M}", report.day)
            await self.report()
        await self.site.until(hhmm, day)

    async def report(self) -> None:
        """What the two say at the time it is."""
        now = self.site.clock.now()
        lux = str(round(_on_the_line(self.light[now.day], now)))
        if lux != self._last:
            self._last = lux
            await self.site.state(self.LIGHT, lux, device_class="illuminance", unit_of_measurement="lx")
        if now.minute % 30 == 0:
            elevation = round(_on_the_line(SUN, now), 1)
            above = "above_horizon" if elevation > 0 else "below_horizon"
            await self.site.state(self.SUN, above, elevation=elevation, rising=f"{now:%H:%M}" < SUN_TOP)


def _on_the_line(points: list[tuple[str, float]], now: datetime) -> float:
    """The value at a time of the day, between the two points around it."""
    minutes = [(int(hhmm[:2]) * 60 + int(hhmm[3:]), value) for hhmm, value in points]
    is_now = now.hour * 60 + now.minute
    (a, before), (b, after) = next(pair for pair in zip(minutes, minutes[1:], strict=False) if pair[0][0] <= is_now < pair[1][0])
    return before + (after - before) * (is_now - a) / (b - a)


# ------------------------------------------------------------------------------------- the village hall, and its garden

HALL_LIGHTS = ["light.hall_ceiling", "light.hall_stage"]
HALL_LOOKS = ("hall_morning", "hall_bright", "hall_dull", "hall_in_use", "hall_evening", "hall_late")  # each a keypad button


def village_hall(ha) -> None:
    """What stands in the hall and its garden: keypad scenes that set the hall's lights, two lamps, a sensor for people; and outside a
    string of lights, a lamp at the gate and a fountain."""
    for button in HALL_LOOKS:
        ha.set(f"switch.{button}_led", "off", friendly_name=f"{button} LED")
        ha.lutron_scenes[f"scene.{button}"] = HALL_LIGHTS
    for light in HALL_LIGHTS:
        ha.set(light, "off", friendly_name=light)
    for lamp in ("light.reading_lamp", "light.desk_lamp", "light.path_lights", "light.gate_lamp"):
        ha.lamp(lamp, friendly_name=lamp)
    ha.switch("switch.fountain")
    ha.set("binary_sensor.hall_motion", "off", _age_s=7200, device_class="motion")


def _hall_documents(settings: Settings) -> dict:
    """The hall's day: Morning by the clock, Daytime by the sun (its look follows the sky and whoever is there), Evening at sunset or
    sooner by the light, and Late until the next morning. Every look is a keypad scene and a lamp scene."""
    lamps = [
        lamp_scene("hall_morning", "Morning lamps", 3000, light__reading_lamp=40, light__desk_lamp=30),
        lamp_scene("hall_bright", "Bright day lamps", 4000, light__reading_lamp=0, light__desk_lamp=0),
        lamp_scene("hall_dull", "Dull day lamps", 4000, light__reading_lamp=50, light__desk_lamp=20),
        lamp_scene("hall_in_use", "Lamps in use", 3500, light__reading_lamp=80, light__desk_lamp=70),
        lamp_scene("hall_evening", "Evening lamps", 2700, light__reading_lamp=60, light__desk_lamp=0),
        lamp_scene("hall_late", "Late lamps", 2700, light__reading_lamp=5, light__desk_lamp=0),
    ]
    scenes = [
        CadenceScene(
            id=lamp.id,
            name=lamp.id.removeprefix("hall_").replace("_", " ").capitalize(),
            ha_scenes=[SceneLink(entity_id=f"scene.{lamp.id}", led_entity=f"switch.{lamp.id}_led")],
            lamp_scene_ids=[lamp.id],
        )
        for lamp in lamps
    ]
    daytime = [
        look("hall_in_use", "in_use", "In use", motion=True),
        look("hall_bright", "bright", "Bright", sky=["sunny"]),
        look("hall_dull", "dull", "Dull"),
    ]
    chapters = [
        ChapterDef(id="morning", name="Morning", fade_minutes=10, variants=[look("hall_morning")]),
        ChapterDef(id="daytime", name="Daytime", variants=daytime, motion_entity="binary_sensor.hall_motion", motion_hold_minutes=5),
        ChapterDef(id="evening", name="Evening", fade_minutes=5, variants=[look("hall_evening")]),
        ChapterDef(id="late", name="Late", fade_minutes=10, variants=[look("hall_late")]),
    ]
    day = [
        place("morning", at("07:00")),
        place("daytime", by_sun("sunrise", 90)),
        place("evening", by_sun("sunset", light_lux=60)),
        place("late", at("22:30")),
    ]
    documents = stored(
        lamp_group=[LampGroup(id="hall_lamps", name="Hall lamps", entities=["light.reading_lamp", "light.desk_lamp"])],
        lamp_scene=lamps,
        scene=scenes,
        chapter=chapters,
        template=[Template(id="ordinary_day", name="Ordinary day", chapters=day)],
    )
    return {**documents, "settings": {"main": settings.model_dump(mode="json")}}


def _garden_documents() -> dict:
    """The garden's: Dusk by the sun; Garden evening by the clock, with an end; Small hours after midnight, until sunrise; and
    beneath them all the lamp at the gate, whenever no chapter runs."""
    lamps = [
        lamp_scene("garden_dusk", "Garden at dusk", 2700, light__path_lights=30, light__gate_lamp=30, switch__fountain=0),
        lamp_scene("garden_evening", "Garden evening", 3000, light__path_lights=80, light__gate_lamp=60, switch__fountain=100),
        lamp_scene("garden_small_hours", "Garden small hours", 2700, light__path_lights=10, light__gate_lamp=20, switch__fountain=0),
        lamp_scene("garden_gate", "Gate only", 2700, light__path_lights=0, light__gate_lamp=15, switch__fountain=0),
    ]
    chapters = [
        ChapterDef(id="garden_dusk", name="Dusk", fade_minutes=5, variants=[look("garden_dusk")]),
        ChapterDef(id="garden_evening", name="Garden evening", variants=[look("garden_evening")]),
        ChapterDef(id="garden_small_hours", name="Small hours", fade_minutes=5, variants=[look("garden_small_hours")]),
        ChapterDef(id="garden_gate", name="Gate only", fade_minutes=2, variants=[look("garden_gate")]),
    ]
    day = [
        place("garden_dusk", by_sun("sunset", -10)),
        place("garden_evening", at("21:00"), end=at("23:00")),
        place("garden_small_hours", at("00:30", after_midnight=True), end=by_sun("sunrise")),
    ]
    return stored(
        "garden",
        lamp_group=[LampGroup(id="garden_lamps", name="Garden lamps", entities=["light.path_lights", "light.gate_lamp", "switch.fountain"])],
        lamp_scene=lamps,
        scene=[CadenceScene(id=lamp.id, name=lamp.name, lamp_scene_ids=[lamp.id]) for lamp in lamps],
        chapter=chapters,
        template=[Template(id="garden_day", name="Garden day", chapters=day, default_chapter="garden_gate")],
    )


def day_and_night() -> dict:
    hall = Settings(
        site_name="Village Hall",
        default_template_id="ordinary_day",
        sky=SkyConfig(lux_entity="sensor.outdoor_light"),
        resend_after_minutes=10,
        tick_seconds=60,
    )
    garden = Settings(default_template_id="garden_day", resend_after_minutes=10)
    return {
        "start": datetime(2026, 9, 22, 5, 0, tzinfo=ZONE),
        "documents": together(_hall_documents(hall), _garden_documents()),
        "storylines": [storyline("garden", "Garden", garden, color="#7fb16d", order=1)],
    }
