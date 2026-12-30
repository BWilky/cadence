"""What the tapes' sites are made of (`tape.py`): builders for the documents a store holds, and the sky over a building.

A scenario's own site is in its own test file. Every name in it is made up."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from cadence.chapters import strip
from cadence.models import (
    STORYLINE_FIELDS,
    CadenceScene,
    Chapter,
    ChapterStart,
    LampColour,
    LampLevel,
    LampScene,
    SceneLink,
    Settings,
    Storyline,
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


def scene(id_: str, name: str, *, button: str | None = None, lamps: bool = True) -> CadenceScene:
    """A Cadence scene: the keypad button that sets it (`scene.<button>`, with the LED `switch.<button>_led`), and with `lamps` the lamp
    scene of its own id."""
    links = [SceneLink(entity_id=f"scene.{button}", led_entity=f"switch.{button}_led")] if button else []
    return CadenceScene(id=id_, name=name, ha_scenes=links, lamp_scene_ids=[id_] if lamps else [])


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
        now, end = self.site.clock.now(), self.site.clock.next(hhmm, day)
        report = now.replace(minute=now.minute // 10 * 10, second=0, microsecond=0)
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
