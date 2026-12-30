"""A village hall and its garden, two storylines, for a day and a half: what 0.31.0 did, held to its recording (`tape.py`).

The hall's chapters start by the clock and by the sun, one of them early because it is dark; its look follows the sky and whoever is
there. The garden's have a default beneath them, an end in the evening, and a chapter after midnight that ends at sunrise. The
connection to Home Assistant is lost for twenty minutes on the second morning, and somebody comes in just as it is back and slow to
answer."""

from datetime import datetime

from cadence.models import ChapterDef, LampGroup, Settings, SkyConfig, Template

from .tape import TapedHA, TapedSite, held, play
from .tape_sites import ZONE, Sky, at, by_sun, lamp_scene, look, place, scene, stored, storyline, together

# ------------------------------------------------------------------------------------- the site


def the_building(ha: TapedHA) -> None:
    """A keypad with six buttons for the hall's lights, two lamps and a sensor for people; and outside a string of lights, a lamp at
    the gate and a fountain."""
    for button, percent in {"morning": 40, "bright": 20, "dull": 70, "in_use": 100, "evening": 60, "late": 10}.items():
        ha.button(f"scene.hall_{button}", f"switch.hall_{button}_led", ["light.hall_ceiling", "light.hall_stage"], percent)
    for lamp in ("light.reading_lamp", "light.desk_lamp", "light.path_lights", "light.gate_lamp"):
        ha.lamp(lamp, friendly_name=lamp)
    ha.switch("switch.fountain")
    ha.set("binary_sensor.hall_motion", "off", _age_s=7200, device_class="motion")


def the_hall() -> dict:
    """The hall's day: Morning by the clock, Daytime by the sun (its look follows the sky and whoever is there), Evening at sunset or
    sooner by the light, and Late until the next morning. Every look is a keypad scene and a lamp scene."""
    daytime = [
        look("hall_in_use", "in_use", "In use", motion=True),
        look("hall_bright", "bright", "Bright", sky=["sunny"]),
        look("hall_dull", "dull", "Dull"),
    ]
    day = [
        place("morning", at("07:00")),
        place("daytime", by_sun("sunrise", 90)),
        place("evening", by_sun("sunset", light_lux=60)),
        place("late", at("22:30")),
    ]
    settings = Settings(
        site_name="Village Hall",
        default_template_id="ordinary_day",
        sky=SkyConfig(lux_entity=Sky.LIGHT),
        resend_after_minutes=10,
        tick_seconds=60,
    )
    documents = stored(
        lamp_group=[LampGroup(id="hall_lamps", name="Hall lamps", entities=["light.reading_lamp", "light.desk_lamp"])],
        lamp_scene=[
            lamp_scene("hall_morning", "Morning lamps", 3000, light__reading_lamp=40, light__desk_lamp=30),
            lamp_scene("hall_bright", "Bright day lamps", 4000, light__reading_lamp=0, light__desk_lamp=0),
            lamp_scene("hall_dull", "Dull day lamps", 4000, light__reading_lamp=50, light__desk_lamp=20),
            lamp_scene("hall_in_use", "Lamps in use", 3500, light__reading_lamp=80, light__desk_lamp=70),
            lamp_scene("hall_evening", "Evening lamps", 2700, light__reading_lamp=60, light__desk_lamp=0),
            lamp_scene("hall_late", "Late lamps", 2700, light__reading_lamp=5, light__desk_lamp=0),
        ],
        scene=[scene(f"hall_{name}", name, button=f"hall_{name}") for name in ("morning", "bright", "dull", "in_use", "evening", "late")],
        chapter=[
            ChapterDef(id="morning", name="Morning", fade_minutes=10, variants=[look("hall_morning")]),
            ChapterDef(id="daytime", name="Daytime", variants=daytime, motion_entity="binary_sensor.hall_motion", motion_hold_minutes=5),
            ChapterDef(id="evening", name="Evening", fade_minutes=5, variants=[look("hall_evening")]),
            ChapterDef(id="late", name="Late", fade_minutes=10, variants=[look("hall_late")]),
        ],
        template=[Template(id="ordinary_day", name="Ordinary day", chapters=day)],
    )
    return {**documents, "settings": {"main": settings.model_dump(mode="json")}}


def the_garden() -> dict:
    """The garden's: Dusk by the sun; Garden evening by the clock, with an end; Small hours after midnight, until sunrise; and
    beneath them all the lamp at the gate, whenever no chapter runs."""
    day = [
        place("garden_dusk", by_sun("sunset", -10)),
        place("garden_evening", at("21:00"), end=at("23:00")),
        place("garden_small_hours", at("00:30", after_midnight=True), end=by_sun("sunrise")),
    ]
    return stored(
        "garden",
        lamp_group=[LampGroup(id="garden_lamps", name="Garden lamps", entities=["light.path_lights", "light.gate_lamp", "switch.fountain"])],
        lamp_scene=[
            lamp_scene("garden_dusk", "Garden at dusk", 2700, light__path_lights=30, light__gate_lamp=30, switch__fountain=0),
            lamp_scene("garden_evening", "Garden evening", 3000, light__path_lights=80, light__gate_lamp=60, switch__fountain=100),
            lamp_scene("garden_small_hours", "Garden small hours", 2700, light__path_lights=10, light__gate_lamp=20, switch__fountain=0),
            lamp_scene("garden_gate", "Gate only", 2700, light__path_lights=0, light__gate_lamp=15, switch__fountain=0),
        ],
        scene=[scene(id_, id_) for id_ in ("garden_dusk", "garden_evening", "garden_small_hours", "garden_gate")],
        chapter=[
            ChapterDef(id="garden_dusk", name="Dusk", fade_minutes=5, variants=[look("garden_dusk")]),
            ChapterDef(id="garden_evening", name="Garden evening", variants=[look("garden_evening")]),
            ChapterDef(id="garden_small_hours", name="Small hours", fade_minutes=5, variants=[look("garden_small_hours")]),
            ChapterDef(id="garden_gate", name="Gate only", fade_minutes=2, variants=[look("garden_gate")]),
        ],
        template=[Template(id="garden_day", name="Garden day", chapters=day, default_chapter="garden_gate")],
    )


SETUP = {
    "start": datetime(2026, 9, 22, 5, 0, tzinfo=ZONE),
    "documents": together(the_hall(), the_garden()),
    "storylines": [
        storyline("garden", "Garden", Settings(default_template_id="garden_day", resend_after_minutes=10), color="#7fb16d", order=1),
    ],
}
LIGHT = {  # what the sensor outside reads: a dull hour or two after noon, and a storm in the late afternoon of the first day
    22: [
        ("00:00", 0),
        ("06:30", 0),
        ("07:30", 200),
        ("09:00", 3000),
        ("12:50", 9000),
        ("13:10", 150),
        ("14:40", 180),
        ("15:00", 6000),
        ("16:50", 4000),
        ("17:10", 45),
        ("18:30", 25),
        ("20:00", 0),
        ("24:00", 0),
    ],
    23: [("00:00", 0), ("06:30", 0), ("07:30", 250), ("09:00", 3500), ("13:00", 9500), ("17:00", 3000), ("20:00", 0), ("24:00", 0)],
}


# ------------------------------------------------------------------------------------- the day and a half


async def script(site: TapedSite) -> None:
    sky = Sky(site, LIGHT)
    the_building(site.ha)
    await sky.report()
    await site.begin()
    await site.until("05:10")
    await site.fade_finished("scene.hall_late")
    await sky.until("07:10", 22)
    await site.fade_finished("scene.hall_morning")
    await sky.until("10:20", 22)
    await site.until("10:20:30")
    site.mark("somebody comes into the hall, between two ticks")
    await site.state("binary_sensor.hall_motion", "on")
    await site.until("10:24:10")
    site.mark("and leaves")
    await site.state("binary_sensor.hall_motion", "off")
    await sky.until("17:23", 22)
    await site.fade_finished("scene.hall_evening")
    await sky.until("22:40", 22)
    await site.fade_finished("scene.hall_late")
    await sky.until("07:10", 23)
    await site.fade_finished("scene.hall_morning")
    await sky.until("11:00", 23)
    site.mark("the connection is lost for twenty minutes")
    await site.connection(False)
    await site.until("11:20")
    site.mark("Home Assistant is back, but takes three seconds to press a keypad scene; somebody comes in while the tick waits for that")
    site.answers("scene.turn_on", after=3)
    await site.connection(True)
    await site.until("11:20:01")
    await site.state("binary_sensor.hall_motion", "on")
    await site.until("11:22")
    site.answers("scene.turn_on")
    await site.state("binary_sensor.hall_motion", "off")
    await sky.until("17:00", 23)


EVIDENCE = [
    # The site's own loop ticks once a minute, also when nothing happens; and a sensor's change wakes it between two ticks.
    ("log", "Cadence engine starting"),
    ("page", '"now": "2026-09-23T03:33:00-07:00"'),
    ("page", '"now": "2026-09-22T10:20:30-07:00"'),
    # Chapters start by the clock and by the sun, in the hall and in the garden.
    ("log", "Entering 'Morning'"),
    ("log", "Entering 'Daytime'"),
    ("log", "Entering 'Garden evening'"),
    ("log", "Entering 'Dusk'"),
    ("call", "fade_to_scene"),
    # One starts by light, before its sun time.
    ("log", "'Evening' started by light: 45 lx (the sun time was 19:11)"),
    # The garden's default takes over when its evening ends; the night goes on past midnight, until sunrise.
    ("log", "'Garden evening' ended"),
    ("put", '"name": "Gate only", "t": "2026-09-22T23:00:00-07:00"'),
    ("put", '"name": "Small hours", "t": "2026-09-23T00:30:00-07:00"'),
    ("log", "'Small hours' ended"),
    # The connection is lost for twenty minutes, and both looks are sent again.
    ("log", "Lost connection to Home Assistant"),
    ("log", "Back after 20 minutes: 'Daytime'"),
    ("log", "Back after 20 minutes: 'Gate only'"),
    # A sensor that changes while a tick waits for Home Assistant starts the next one as soon as that is over.
    ("put", '"from": "Bright", "t": "2026-09-23T11:20:03-07:00", "to": "In use"'),
    # A page is told each storyline's status.
    ("page", '"type": "status"'),
    ("page", '"storyline": "garden", "type": "status"'),
]


async def test_day_and_night_is_as_on_0_31(tmp_path, monkeypatch):
    tape = await play("day_and_night", script, SETUP, tmp_path=tmp_path, monkeypatch=monkeypatch)
    held("day_and_night", tape, EVIDENCE)
