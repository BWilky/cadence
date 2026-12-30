"""A rowing club's house and its jetty, two storylines, over three nights that end when the people have gone: what 0.31.0 did, held to its
recording (`tape.py`).

The club's Evening ends once nobody has been seen in its rooms for 15 minutes, no sooner than 21:00 and at 04:00 at the latest: on
Thursday at 21:00, as early as it may; on Friday after one, with a manual hold in force, and after somebody has come back into the
fade-out; on Saturday at 04:00, with somebody still there. Beneath it is a default, dark but for whoever comes by while it is dark
outside, and Morning takes over at 08:00. The jetty has chapters after midnight, with a default in the gaps between them. In both there
are chapters that wait for a sensor, come early by the light, or keep the next one waiting; and Cadence is started again in two of the
nights.

Cadence looks once a minute here around every end that waits for quiet, and once in fifteen minutes in the hours between: the page Settings
changes it as the script goes (`ticks_every`), since three nights at once a minute would cost too much. A sensor's change starts a tick at
once and the next ones count from it, so 15 minutes after the last people have left there is a tick to the second. Two ends fall between
two ticks on purpose, 01:29:10 and 04:00:00: when they came is not when they were found."""

from datetime import datetime

from cadence.models import (
    ChapterDef,
    ChapterHold,
    ChapterStart,
    DayPlan,
    LampGroup,
    RuleCondition,
    SensorGroup,
    Settings,
    SkyConfig,
    Template,
    TemplateRule,
)

from .tape import TapedHA, TapedSite, held, play
from .tape_sites import ZONE, Sky, at, by_sun, lamp_scene, look, place, scene, stored, storyline, together

CLUB_ROOM, CHANGING_ROOM, STAIRS = "binary_sensor.club_room", "binary_sensor.changing_room", "binary_sensor.stairs"
IN_THE_ROOMS, ANYWHERE = "group:rooms", "group:anywhere"  # the first two of them; all three
BOATS_OUT, GATE = "binary_sensor.boats_out", "binary_sensor.jetty_gate"
FADE = "lutron_scene_fade.fade_to_scene"

# ------------------------------------------------------------------------------------- the site


def the_building(ha: TapedHA) -> None:
    """A keypad with seven buttons for the club's lights, one of which ("low") no look uses, and a lamp; two lamps outside. A sensor in
    each of the two rooms and one on the stairs; a switch that is on while boats are out; a sensor at the gate to the jetty."""
    for button, percent in {"morning": 80, "training": 100, "evening": 60, "low": 30, "night_dark": 0, "night_lit": 15, "watch": 5}.items():
        ha.button(f"scene.club_{button}", f"switch.club_{button}_led", ["light.club_ceiling", "light.club_wall"], percent)
    for lamp in ("light.trophy_lamp", "light.jetty_lamps", "light.rack_lamp"):
        ha.lamp(lamp, friendly_name=lamp)
    ha.set(CLUB_ROOM, "on", _age_s=3600, device_class="motion", friendly_name="Club room")
    ha.set(CHANGING_ROOM, "off", _age_s=3600, device_class="motion", friendly_name="Changing room")
    ha.set(STAIRS, "off", _age_s=3600, device_class="motion", friendly_name="Stairs")
    ha.set(BOATS_OUT, "off", _age_s=7200)
    ha.set(GATE, "off", _age_s=7200, device_class="motion")


def quiet(sensor: str, earliest: str, latest: str) -> ChapterStart:
    """An end once the sensor has seen nobody for fifteen minutes."""
    return ChapterStart(kind="quiet", entity_id=sensor, quiet_minutes=15, earliest=earliest, latest=latest)


def on_day(id_: str, weekday: int, template: str, **more) -> TemplateRule:
    """A rule for one day of the week (0 is a Monday)."""
    return TemplateRule(id=id_, name=id_, template_id=template, conditions=[RuleCondition(kind="weekday", weekdays=[weekday])], **more)


def the_club() -> dict:
    """The club's day: Morning by the clock; Training when the first boat goes out, which keeps Evening waiting for as long as boats are
    out; Evening at sunset or sooner by the light, until the rooms are quiet. Beneath every day is Nightlight, dark but for whoever comes
    by while it is dark outside, on the stairs too; beneath a Saturday, Night watch."""
    before_evening = [
        place("morning", at("08:00")),
        place(
            "training",
            ChapterStart(kind="sensor", entity_id=BOATS_OUT, earliest="15:00", latest="17:00"),
            hold=ChapterHold(entity_id=BOATS_OUT, latest="22:00"),
            end=quiet(IN_THE_ROOMS, "18:30", "22:00"),
        ),
    ]
    evening = by_sun("sunset", light_lux=60)
    day = [*before_evening, place("evening", evening, end=quiet(IN_THE_ROOMS, "21:00", "04:00"))]
    regatta = [*before_evening, place("evening", evening, end=quiet(IN_THE_ROOMS, "00:30", "04:00"))]
    nightlight = [look("club_night_lit", "lit", "Lit", motion=True, light="dark"), look("club_night_dark", "dark", "Dark")]
    settings = Settings(
        site_name="Rowing Club",
        default_template_id="club_day",
        default_chapter="nightlight",
        rules=[on_day("saturdays", 5, "regatta_day", set_occupied=True)],
        sensor_groups=[
            SensorGroup(id="rooms", name="Rooms", entities=[CLUB_ROOM, CHANGING_ROOM]),
            SensorGroup(id="anywhere", name="Anywhere", entities=[CLUB_ROOM, CHANGING_ROOM, STAIRS]),
        ],
        sky=SkyConfig(lux_entity=Sky.LIGHT),
        tick_seconds=900,
    )
    documents = stored(
        lamp_group=[LampGroup(id="club_lamps", name="Club lamps", entities=["light.trophy_lamp"])],
        lamp_scene=[
            lamp_scene("club_morning", "Morning lamp", 4000, light__trophy_lamp=0),
            lamp_scene("club_training", "Training lamp", 4000, light__trophy_lamp=50),
            lamp_scene("club_evening", "Evening lamp", 2700, light__trophy_lamp=70),
            lamp_scene("club_night_dark", "Lamp off", 2700, light__trophy_lamp=0),
            lamp_scene("club_night_lit", "Lamp at night", 2700, light__trophy_lamp=10),
            lamp_scene("club_watch", "Lamp on watch", 2700, light__trophy_lamp=20),
        ],
        scene=[scene(f"club_{name}", name, button=f"club_{name}") for name in ("morning", "training", "evening", "night_dark", "night_lit", "watch")],
        chapter=[
            ChapterDef(id="morning", name="Morning", fade_minutes=10, variants=[look("club_morning")]),
            ChapterDef(id="training", name="Training", fade_minutes=5, variants=[look("club_training")]),
            ChapterDef(id="evening", name="Evening", fade_minutes=10, variants=[look("club_evening")]),
            ChapterDef(id="nightlight", name="Nightlight", fade_minutes=10, variants=nightlight, motion_entity=ANYWHERE, motion_hold_minutes=3),
            ChapterDef(id="night_watch", name="Night watch", fade_minutes=5, variants=[look("club_watch")]),
        ],
        template=[
            Template(id="club_day", name="Club day", chapters=day),
            Template(id="regatta_day", name="Regatta day", chapters=regatta, default_chapter="night_watch"),
        ],
    )
    return {**documents, "settings": {"main": settings.model_dump(mode="json")}}


def the_jetty() -> dict:
    """The jetty's: dark by day, Dusk by the sun or the light, and Jetty evening; Small hours and Early boats after midnight; and a default
    beneath (Glow) whenever none runs. The lamp at the boat rack is left as somebody sets it until the night ends.

    On an ordinary day the evening ends when the gate is shut, and Early boats runs from when somebody comes until sunrise. On a Friday the
    evening and Small hours end when nobody passes the gate; Early boats comes by the light, and has no end. Both the evening and Early
    boats then keep what follows waiting while boats are out: Small hours, and Breakfast, the night's last, and the next day's first. A
    Saturday has nothing after midnight, nor had the Wednesday before all this. Each of the two templates has a default of its own."""
    day, dusk = place("jetty_day", at("09:00")), place("jetty_dusk", by_sun("sunset", -10, light_lux=40))
    small_hours = at("00:30", after_midnight=True)
    somebody = ChapterStart(kind="motion", earliest="04:00", latest="05:00", after_midnight=True)
    first_light = by_sun("sunrise", -10, light_lux=15, light_not_before="05:30", after_midnight=True)
    gate_shut = ChapterStart(kind="sensor", entity_id=GATE, to_state="off", earliest="22:00", latest="23:30")
    boats_out = ChapterHold(entity_id=BOATS_OUT, latest="10:30")
    ordinary = [
        day,
        dusk,
        place("jetty_evening", at("21:00"), end=gate_shut),
        place("jetty_small_hours", small_hours, end=at("02:00")),
        place("jetty_early", somebody, end=by_sun("sunrise")),
    ]
    friday = [
        day,
        dusk,
        place("jetty_evening", at("21:00"), hold=boats_out, end=quiet(GATE, "00:15", "03:00")),
        place("jetty_small_hours", small_hours, end=quiet(GATE, "01:30", "03:00")),
        place("jetty_early", first_light, hold=boats_out),
        place("jetty_breakfast", at("08:30", after_midnight=True)),
    ]
    short = [day, dusk, place("jetty_evening", at("21:00"), end=at("23:30"))]
    names = {"day": "Jetty by day", "dusk": "Dusk", "evening": "Jetty evening", "small_hours": "Small hours", "early": "Early boats"}
    names |= {"breakfast": "Breakfast", "glow": "Glow", "bright": "Bright", "low": "Low"}
    levels = {"day": (0, 0), "dusk": (30, 30), "evening": (80, 60), "small_hours": (10, 20), "early": (60, 80)}
    levels |= {"breakfast": (50, 50), "glow": (5, 0), "bright": (40, 10), "low": (10, 10)}
    more = {"dusk": {"fade_minutes": 5}, "bright": {"fade_minutes": 5}, "early": {"motion_entity": GATE, "motion_hold_minutes": 1}}
    documents = stored(
        "jetty",
        lamp_group=[
            LampGroup(id="jetty_lamps", name="Jetty lamps", entities=["light.jetty_lamps"]),
            LampGroup(id="boat_rack", name="Boat rack", entities=["light.rack_lamp"], leave_alone=True),
        ],
        lamp_scene=[
            lamp_scene(f"jetty_{id_}", names[id_], 2700, light__jetty_lamps=jetty, light__rack_lamp=rack) for id_, (jetty, rack) in levels.items()
        ],
        scene=[scene(f"jetty_{id_}", name) for id_, name in names.items()],
        chapter=[ChapterDef(id=f"jetty_{id_}", name=name, variants=[look(f"jetty_{id_}")], **more.get(id_, {})) for id_, name in names.items()],
        template=[
            Template(id="jetty_ordinary", name="Jetty day", chapters=ordinary),
            Template(id="jetty_friday", name="Jetty on a Friday", chapters=friday, default_chapter="jetty_bright"),
            Template(id="jetty_short", name="Jetty, short night", chapters=short, default_chapter="jetty_low"),
        ],
    )
    wednesday = DayPlan(date="2026-09-23", template_id="jetty_short")
    return {**documents, "plan:jetty": {wednesday.date: wednesday.model_dump(mode="json")}}


JETTY = Settings(
    default_template_id="jetty_ordinary",
    default_chapter="jetty_glow",
    rules=[on_day("jetty_fridays", 4, "jetty_friday"), on_day("jetty_saturdays", 5, "jetty_short")],
)
SETUP = {
    "start": datetime(2026, 9, 24, 18, 50, tzinfo=ZONE),
    "documents": together(the_club(), the_jetty()),
    "storylines": [storyline("jetty", "Jetty", JETTY, color="#4f8fb8", order=1)],
}
MORNING = [("00:00", 0), ("06:30", 0), ("07:30", 250), ("09:00", 3500), ("13:00", 9500)]
CLEAR_EVENING = [("18:50", 500), ("19:20", 100), ("20:10", 0), ("24:00", 0)]
LIGHT = {  # what the sensor outside reads: Friday is as good as dark from twenty to four on
    24: [("00:00", 0), *CLEAR_EVENING],
    25: [*MORNING, ("15:20", 5000), ("15:40", 35), ("18:30", 20), ("20:00", 0), ("24:00", 0)],
    26: [*MORNING, *CLEAR_EVENING],
    27: [*MORNING, ("24:00", 0)],
}


# ------------------------------------------------------------------------------------- the three nights


async def ticks_every(site: TapedSite, seconds: int) -> None:
    """How often Cadence looks is changed, on the page Settings: it reads them and saves them whole."""
    await site.ask("GET", "/api/settings")
    await site.ask("PUT", "/api/settings", json={**site.tape[-1][2]["body"], "tick_seconds": seconds})


async def faded(site: TapedSite, button: str) -> None:
    """The slow fade to the scene of one of the club's buttons is over."""
    await site.fade_finished(f"scene.club_{button}")


async def faded_out(site: TapedSite, button: str, since: str, then: str) -> None:
    """The fade-out is over at `since`. The default beneath sends the same look once more as it takes over, before `then`, and that finds
    the lights at their level."""
    await site.until(since)
    await faded(site, button)
    site.ha.lutron_at_level.add(f"scene.club_{button}")
    await site.until(then)
    site.ha.lutron_at_level.clear()


async def thursday_night(site: TapedSite, sky: Sky) -> None:
    """The last people leave before nine: Evening ends as early as it may."""
    await sky.until("18:55", 24)
    await faded(site, "training")
    await sky.until("19:30", 24)
    await faded(site, "evening")
    await sky.until("20:34", 24)
    site.mark("the last people leave before nine, by the jetty")
    await site.state(CHANGING_ROOM, "on")
    await site.state(CLUB_ROOM, "off")
    await site.state(GATE, "on")
    await site.until("20:34:40")
    await site.state(CHANGING_ROOM, "off")
    await sky.until("20:50", 24)
    await ticks_every(site, 60)
    await faded_out(site, "night_dark", "21:09:50", "21:12")
    await ticks_every(site, 900)
    await sky.until("21:40", 24)
    site.mark("somebody turns the lamp at the boat rack up")
    await site.state("light.rack_lamp", "on", brightness=255)
    await sky.until("22:41:10", 24)
    site.mark("the gate to the jetty is shut")
    await site.state(GATE, "off")
    await sky.until("01:20:15", 25)
    site.mark("somebody comes by in the dark")
    await site.state(STAIRS, "on")
    await ticks_every(site, 60)
    await sky.until("01:21:40", 25)
    await site.state(STAIRS, "off")
    await site.until("01:24:30")
    site.mark("Home Assistant takes four seconds to begin the fade back, and somebody comes and goes in the two between")
    site.answers(FADE, after=4)
    await site.until("01:24:41")
    await site.state(STAIRS, "on")
    await site.until("01:24:43")
    await site.state(STAIRS, "off")
    await site.until("01:25")
    site.answers(FADE)
    await site.until("01:28")
    await ticks_every(site, 900)
    await sky.until("01:39", 25)
    await faded(site, "night_dark")
    await sky.until("03:00:20", 25)
    site.mark("Cadence is started again")
    await site.restart()
    await site.until("03:00:25")
    await site.connection(True)
    await sky.until("04:20:30", 25)
    site.mark("somebody opens the gate")
    await site.state(GATE, "on")
    await sky.until("07:15:20", 25)
    site.mark("somebody comes by in daylight, and again shortly before Morning")
    await site.state(STAIRS, "on")
    await site.until("07:16:10")
    await site.state(STAIRS, "off")
    await sky.until("07:45:20", 25)
    await site.state(STAIRS, "on")
    await site.until("07:46:10")
    await site.state(STAIRS, "off")
    await sky.until("08:11", 25)
    await faded(site, "morning")


async def friday(site: TapedSite, sky: Sky) -> None:
    """Boats are out on a dark afternoon: dark enough for Evening long before the first one goes."""
    await sky.until("16:45:30", 25)
    site.mark("the first boat goes out")
    await site.state(CLUB_ROOM, "on")
    await site.state(BOATS_OUT, "on")
    await sky.until("16:51", 25)
    await faded(site, "training")
    await sky.until("18:05:30", 25)
    site.mark("the boats are in")
    await site.state(BOATS_OUT, "off")
    await sky.until("18:16", 25)
    await faded(site, "evening")


async def friday_night(site: TapedSite, sky: Sky) -> None:
    """People stay until one, and a boat is out until later."""
    await sky.until("22:40", 25)
    site.mark("somebody dims the lights at the wall; a boat goes out, and the gate is shut behind it")
    await site.press("scene.club_low")
    await site.state(BOATS_OUT, "on")
    await site.until("22:41")
    await site.state(GATE, "off")
    await sky.until("00:05", 26)
    site.mark("somebody passes the gate")
    await site.state(GATE, "on")
    await site.until("00:21:10")
    await site.state(GATE, "off")
    await site.until("00:36:10")
    await ticks_every(site, 60)
    await site.until("00:50:20")
    site.mark("the last people leave")
    await site.state(CLUB_ROOM, "off")
    await site.until("01:07:40")
    site.mark("somebody comes back as the lights go down, and leaves")
    await site.fade_goes_on("scene.club_watch", 0.5)
    await site.state(CLUB_ROOM, "on")
    await site.until("01:09:10")
    await site.state(CLUB_ROOM, "off")
    await site.until("01:12:10")
    site.mark("the boat is in")
    await site.state(GATE, "on")
    await site.state(BOATS_OUT, "off")
    await site.until("01:26:30")
    site.mark("Cadence is started again, half-way through the fade-out")
    await site.restart()
    await site.until("01:26:40")
    await site.connection(True)
    await faded_out(site, "watch", "01:29:05", "01:31")
    await ticks_every(site, 900)
    await site.until("01:41:10")
    await site.state(GATE, "off")
    await site.until("01:56:10")
    await ticks_every(site, 60)
    await site.until("02:02")
    await ticks_every(site, 900)
    await sky.until("06:20", 26)
    await site.state(BOATS_OUT, "on")
    await sky.until("08:11", 26)
    await faded(site, "morning")


async def saturday(site: TapedSite, sky: Sky) -> None:
    """Boats are out from first light, and again over sunset, when nobody is in."""
    await sky.until("09:41:10", 26)
    site.mark("the boats are in")
    await site.state(BOATS_OUT, "off")
    await sky.until("17:06", 26)
    await faded(site, "training")
    await sky.until("17:40", 26)
    await site.state(BOATS_OUT, "on")
    await site.state(CLUB_ROOM, "on")
    await sky.until("19:03", 26)
    site.mark("everybody is out on the water")
    await site.state(CLUB_ROOM, "off")
    await ticks_every(site, 60)
    await sky.until("19:22:55", 26)
    await faded(site, "watch")
    await sky.until("19:24", 26)
    await ticks_every(site, 900)
    await sky.until("19:34", 26)
    await faded(site, "evening")
    await sky.until("19:50", 26)
    site.mark("and back")
    await site.state(BOATS_OUT, "off")
    await site.state(CLUB_ROOM, "on")


async def saturday_night(site: TapedSite, sky: Sky) -> None:
    """Somebody is still there at four."""
    await sky.until("02:10", 27)
    site.mark("somebody dims the lights at the wall")
    await site.press("scene.club_low")
    await sky.until("03:55:20", 27)
    await ticks_every(site, 60)
    await site.until("04:01")
    await ticks_every(site, 900)
    await sky.until("04:11", 27)
    await faded(site, "night_lit")
    await sky.until("04:18", 27)
    await ticks_every(site, 60)
    await sky.until("04:20:30", 27)
    site.mark("and leaves")
    await site.state(CLUB_ROOM, "off")
    await sky.until("04:24", 27)
    await ticks_every(site, 900)
    await sky.until("04:34", 27)
    await faded(site, "night_dark")
    await sky.until("08:02", 27)


async def script(site: TapedSite) -> None:
    sky = Sky(site, LIGHT)
    the_building(site.ha)
    await sky.report()
    await site.begin()
    await thursday_night(site, sky)
    await friday(site, sky)
    await friday_night(site, sky)
    await saturday(site, sky)
    await saturday_night(site, sky)


EVIDENCE = [
    # Thursday: the building has been quiet since 20:34, and the lights begin to fade at 21:00, as early as they may.
    ("log", "'Evening' has been quiet for 15 min: fading to 'Nightlight' · Dark"),
    ("put", '"closing": {"since": "2026-09-24T21:00:00-07:00", "until": "2026-09-24T21:10:00-07:00"}, "date": "2026-09-24"'),
    ("call", '"data": {"duration": 600, "scene": "scene.club_night_dark"}'),
    # When the fade is over Evening has ended, and the default beneath takes over; it is one run over midnight, of Thursday's.
    ("log", "'Evening' ended: the building stayed quiet"),
    ("put", '"ended": {"2026-09-24|evening": "2026-09-24T21:10:00-07:00"}'),
    ("put", '"name": "Nightlight", "t": "2026-09-24T21:10:00-07:00"'),
    ("put", '"at": "2026-09-25T01:20:15-07:00", "chapter_id": "default:nightlight", "date": "2026-09-24"'),
    # Somebody comes by in the dark and gets a light at once, which goes over the default's own fade three minutes after they have gone.
    ("put", '"from": "Dark", "t": "2026-09-25T01:20:15-07:00", "to": "Lit"'),
    ("put", '"from": "Lit", "t": "2026-09-25T01:24:40-07:00", "to": "Dark"'),
    # So does somebody who has come and gone between two ticks.
    ("put", '"from": "Dark", "t": "2026-09-25T01:24:44-07:00", "to": "Lit"'),
    # In daylight nobody gets one: somebody is seen, and the dark look stays. (But in the half-hour before Morning somebody does: the
    # look then keeps the light level it was chosen with, in the night.)
    ("page", '"variant_key": "dark"}, "motion": {"active": true, "entity": "group:anywhere", "last_on": "2026-09-25T07:15:20-07:00"}'),
    ("put", '"from": "Dark", "t": "2026-09-25T07:45:20-07:00", "to": "Lit"'),
    # Morning takes over at its fixed time, whatever the night was.
    ("put", '"name": "Morning", "t": "2026-09-25T08:00:00-07:00"'),
    ("put", '"name": "Morning", "t": "2026-09-26T08:00:00-07:00"'),
    ("put", '"name": "Morning", "t": "2026-09-27T08:00:00-07:00"'),
    # Friday: a boat keeps Evening waiting until 18:05, when it comes at once, an hour before sunset, by the light.
    ("log", "'Training' triggered by binary_sensor.boats_out → on"),
    ("log", "'Evening' started by light: 23 lx (the sun time was 19:04)"),
    ("put", '"released": {"2026-09-25|training": "2026-09-25T18:05:30-07:00"}'),
    # People stay past midnight. The hold somebody began at the wall ends as the lights begin to fade, to the new day's own default.
    ("log", "changed at a wall control: holding until the chapter ends"),
    ("log", "Manual hold released: the building is quiet"),
    ("log", "'Evening' has been quiet for 15 min: fading to 'Night watch' · On"),
    ("put", '"closing": {"since": "2026-09-26T01:05:20-07:00", "until": "2026-09-26T01:10:20-07:00"}, "date": "2026-09-25"'),
    # Somebody is seen during it, and the look is back at once; the 15 minutes count again from when they leave.
    ("log", "Someone is here (Club room): back to 'Evening' · On"),
    ("put", '"cause": "Club room", "t": "2026-09-26T01:07:40-07:00", "type": "lights_on"'),
    ("call", '"target": {"entity_id": "scene.club_evening"}'),
    ("put", '"closing": {"since": "2026-09-26T01:24:10-07:00", "until": "2026-09-26T01:29:10-07:00"}, "date": "2026-09-25"'),
    # Cadence is started again in the middle of that: Evening ends all the same when it was due, and is written down as Friday's.
    ("put", '"ended": {"2026-09-25|evening": "2026-09-26T01:29:10-07:00"}'),
    ("put", '"name": "Night watch", "t": "2026-09-26T01:29:40-07:00"'),
    # Saturday: Training keeps Evening waiting over sunset, until its own end when everybody is on the water; Evening starts with it.
    ("log", "'Training' has been quiet for 15 min: fading to 'Night watch' · On"),
    ("log", "'Training' hold ended with the chapter"),
    ("put", '"name": "Evening", "t": "2026-09-26T19:23:00-07:00"'),
    # Somebody is still there at 04:00. Evening ends, the hold goes with it, and Nightlight comes on lit, until they leave.
    ("log", "'Evening' ended at its latest time"),
    ("put", '"ended": {"2026-09-26|evening": "2026-09-27T04:00:00-07:00"'),
    ("log", "Manual hold released at chapter change"),
    ("log", "Entering 'Nightlight' · Lit"),
    ("put", '"from": "Lit", "t": "2026-09-27T04:23:30-07:00", "to": "Dark"'),
    # The jetty on Thursday: its evening ends when the gate is shut, the default runs over midnight and in the gaps, a chapter after
    # midnight begins when somebody comes, and ends at sunrise, and then it is Friday's default.
    ("log", "'Jetty evening' ended by binary_sensor.jetty_gate → off"),
    ("put", '"name": "Small hours", "t": "2026-09-25T00:30:00-07:00"'),
    ("put", '"name": "Glow", "t": "2026-09-25T02:00:00-07:00"'),
    ("log", "'Early boats' triggered by motion"),
    ("log", "'Early boats' ended"),
    ("put", '"name": "Bright", "t": "2026-09-25T07:10:00-07:00"'),
    # That is when the night ends for the lamp somebody turned up at 21:40: it goes down with the rest, from where it was.
    ("log", "light.rack_lamp was changed by hand (Cadence sent 60% at 2700 K, it reports 100% at 2700 K): left alone until the night ends"),
    ("put", '"light.rack_lamp": {"brightness": 100, "colour": {"hs": null, "kelvin": 2700}}}}, "targets": {"light.jetty_lamps": {"brightness": 40'),
    # On Friday its evening keeps Small hours waiting, and lets it go at its own end; the lights fade to the night's own default, which is
    # Friday's still, after midnight. Early boats, by the first light, keeps Breakfast waiting, and the next day's first chapter until the
    # boats are in; then it is too late for Breakfast.
    ("log", "'Jetty evening' has been quiet for 15 min: fading to 'Bright' · On"),
    ("log", "'Jetty evening' hold ended with the chapter"),
    ("put", '"name": "Small hours", "t": "2026-09-26T00:41:10-07:00"'),
    ("log", "'Small hours' has been quiet for 15 min: fading to 'Bright' · On"),
    ("put", '"name": "Bright", "t": "2026-09-26T02:01:10-07:00"'),
    ("log", "'Early boats' started by light: 21 lx (the sun time was 06:56)"),
    ("page", '{"at": "2026-09-26T08:30:00-07:00", "id": "jetty_breakfast", "kind": "clock", "name": "Breakfast", "pending_condition": true}'),
    ("put", '"name": "Jetty by day", "t": "2026-09-26T09:41:10-07:00"'),
    # On Saturday another default is beneath, and Sunday's takes over from it at midnight.
    ("put", '"name": "Low", "t": "2026-09-26T23:30:00-07:00"'),
    ("put", '"name": "Glow", "t": "2026-09-27T00:00:00-07:00"'),
]


async def test_quiet_end_is_as_on_0_31(tmp_path, monkeypatch):
    tape = await play("quiet_end", script, SETUP, tmp_path=tmp_path, monkeypatch=monkeypatch)
    held("quiet_end", tape, EVIDENCE)
