"""A scout hut that is lit only while somebody is there, and its bicycle shed, two storylines, for a day of people coming and going: what
0.31.0 did, held to its recording (`tape.py`).

The hut is empty and dark at the start. People come in, and it goes dark again once it has been quiet: over ten minutes, in which somebody
comes back half-way, or touches a light. Lights are switched on in the empty hut and off again, the off button is pressed, the sensors drop
out, the add-on is started again in the middle of a fade-off. The shed runs an ordinary day at first; then it is given a template that
runs only when somebody is there, with its lights on and nobody in it.

Two passages show what looks wrong in 0.31.0, each under a mark that says so, for a fix to be seen here: the off button pressed after a
fade-off that somebody stopped, whose lights are put back; and a hold for a set time, begun by a light switched on in the empty hut, that
ends by lighting the whole of it."""

import json
from datetime import datetime

from cadence.models import ChapterDef, ChapterMusic, LampGroup, LampScene, MusicAction, PresenceConfig, SensorGroup, Settings, Template, TimeoutBand

from .tape import TapedHA, TapedSite, held, play
from .tape_sites import ZONE, at, lamp_scene, look, place, scene, stored, storyline, together

# ------------------------------------------------------------------------------------- the site

HALL, SIDE, SIGN = "light.hut_hall", "light.hut_side", "switch.hut_sign"  # the hut's keypad lights, and a load it only switches
TABLE, CORNER = "light.table_lamp", "light.corner_lamp"  # its lamps
NOTICES = "light.notice_board"  # one that is left alone until the night ends, once somebody has changed it
STEPS = "light.steps_lamp"  # and one that is never off: it stays on, low, in the empty hut
DOOR, STAGE = "binary_sensor.hut_door", "binary_sensor.hut_stage"  # who is in the hut, by either of these
STORE = "binary_sensor.hut_store_room"  # keeps the lights on while they are on, and never puts them on
CEILING, BENCH, SHED = "light.shed_ceiling", "light.bench_lamp", "binary_sensor.shed_motion"
PLAYER = "media_player.hut"
BEN = "user_ben"

HUT = {"early": 40, "morning": 70, "midday": 50, "afternoon": 60, "evening": 45, "half": 30, "off": 0}
SHED_BUTTONS = {"early": 20, "work": 50, "work_busy": 80, "visit": 65, "off": 0}


def the_building(ha: TapedHA) -> None:
    """The hut, dark: the light of its off button is lit. The shed, whose lights are its own keypad's. And Ben, who has a phone."""
    for button, percent in HUT.items():
        ha.button(f"scene.hut_{button}", f"switch.hut_{button}_led", [HALL, SIDE, SIGN], percent, "hut")
    for button, percent in SHED_BUTTONS.items():
        ha.button(f"scene.shed_{button}", f"switch.shed_{button}_led", [CEILING], percent, "shed")
    for light, name in {HALL: "Hall", SIDE: "Side room", SIGN: "Sign", CEILING: "Shed ceiling"}.items():
        ha.set(light, "off", friendly_name=name)
    ha.set("switch.hut_off_led", "on")
    for lamp in (TABLE, CORNER, NOTICES, STEPS, BENCH):
        ha.lamp(lamp, friendly_name=lamp)
    for sensor, name in {DOOR: "Door", STAGE: "Stage", STORE: "Store room", SHED: "Shed"}.items():
        ha.set(sensor, "off", _age_s=7200, device_class="motion", friendly_name=name)
    ha.player(PLAYER)
    ha.set("person.ben", "home", user_id=BEN, friendly_name="Ben")


def lamps_of_the_hut(name: str, table: int, corner: int, steps: int = 40) -> LampScene:
    return lamp_scene(f"hut_{name}", f"Hut {name} lamps", 3000, **{TABLE: table, CORNER: corner, NOTICES: corner, STEPS: steps})


def the_hut() -> dict:
    """The hut's day runs only while somebody is there. Morning holds after a change by hand, Midday puts its lights back, Afternoon holds
    for a quarter of an hour. Beside it a day of its own for when it is let, lit whoever is there."""
    only_when_occupied = PresenceConfig(
        enabled=True,
        sensor="group:hut_people",
        keep_awake=STORE,
        timeouts=[TimeoutBand(start="06:00", minutes=20), TimeoutBand(start="12:00", minutes=10), TimeoutBand(start="14:00", minutes=20)],
        off_scene_id="hut_off",
        fade_off_minutes=10,
    )
    playlist = MusicAction(kind="play_playlist", entity_id=PLAYER, media_content_id="playlist:morning")
    day = [place("hut_early", at("07:00")), place("hut_morning", at("09:00")), place("hut_midday", at("12:00")), place("hut_afternoon", at("14:00"))]
    let = [place("hut_midday", at("12:00")), place("hut_evening", at("18:00"))]
    settings = Settings(
        site_name="Scout Hut",
        default_template_id="hut_day",
        sensor_groups=[SensorGroup(id="hut_people", name="People in the hut", entities=[DOOR, STAGE])],
        tick_seconds=60,
    )
    documents = stored(
        lamp_group=[
            LampGroup(id="hut_lamps", name="Hut lamps", entities=[TABLE, CORNER, STEPS]),
            LampGroup(id="notices", name="Notice board", entities=[NOTICES], leave_alone=True),
        ],
        lamp_scene=[
            lamps_of_the_hut("early", 20, 20),
            lamps_of_the_hut("morning", 80, 60),
            lamps_of_the_hut("midday", 50, 40),
            lamps_of_the_hut("afternoon", 70, 70),
            lamps_of_the_hut("evening", 30, 30),
            lamps_of_the_hut("off", 0, 0, steps=10),
        ],
        scene=[scene(f"hut_{name}", f"Hut {name}", button=f"hut_{name}", lamps=name != "half") for name in HUT],
        chapter=[
            ChapterDef(id="hut_early", name="Early", variants=[look("hut_early")]),
            ChapterDef(id="hut_morning", name="Morning", fade_minutes=10, variants=[look("hut_morning")], music=ChapterMusic(plays=[playlist])),
            ChapterDef(id="hut_midday", name="Midday", variants=[look("hut_midday")], on_hand_change="put_back"),
            ChapterDef(
                id="hut_afternoon",
                name="Afternoon",
                fade_minutes=5,
                variants=[look("hut_afternoon")],
                on_hand_change="hold_for",
                hold_minutes=15,
            ),
            ChapterDef(id="hut_evening", name="Evening", variants=[look("hut_evening")]),
        ],
        template=[
            Template(id="hut_day", name="Hut day", chapters=day, presence=only_when_occupied),
            Template(id="hut_let", name="Hut let", chapters=let),
        ],
    )
    return {**documents, "settings": {"main": settings.model_dump(mode="json")}}


def the_shed() -> dict:
    """The shed's ordinary day, brighter with somebody there; and one that runs only while somebody is, and goes dark at once."""
    looks = [look("shed_work_busy", "busy", "Busy", motion=True), look("shed_work")]
    only_when_occupied = PresenceConfig(
        enabled=True, sensor=SHED, timeouts=[TimeoutBand(start="00:00", minutes=10)], off_scene_id="shed_off", fade_off_minutes=0
    )
    levels = {"early": 0, "work": 30, "work_busy": 60, "visit": 50, "off": 0}
    return stored(
        "shed",
        lamp_group=[LampGroup(id="bench", name="Bench", entities=[BENCH])],
        lamp_scene=[lamp_scene(f"shed_{name}", f"Bench, {name}", 3500, **{BENCH: level}) for name, level in levels.items()],
        scene=[scene(f"shed_{name}", f"Shed {name.replace('_', ' ')}", button=f"shed_{name}") for name in SHED_BUTTONS],
        chapter=[
            ChapterDef(id="shed_early", name="Shed early", variants=[look("shed_early")]),
            ChapterDef(id="shed_work", name="Shed work", fade_minutes=5, variants=looks, motion_entity=SHED, motion_hold_minutes=5),
            ChapterDef(id="shed_visit", name="Shed visit", variants=[look("shed_visit")]),
        ],
        template=[
            Template(id="shed_day", name="Shed day", chapters=[place("shed_early", at("07:00")), place("shed_work", at("09:30"))]),
            Template(id="shed_used", name="Shed when used", chapters=[place("shed_visit", at("07:00"))], presence=only_when_occupied),
        ],
    )


SETUP = {
    "start": datetime(2026, 9, 22, 8, 50, tzinfo=ZONE),
    "documents": together(the_hut(), the_shed()),
    "storylines": [storyline("shed", "Bicycle shed", Settings(default_template_id="shed_day"), color="#a08a5b", order=1)],
}


# ------------------------------------------------------------------------------------- what people do


def level(percent: int) -> dict:
    """The state of a light at so many percent, for `TapedSite.state`."""
    return {"state": "on", "brightness": round(percent * 255 / 100)} if percent else {"state": "off"}


async def comes(site: TapedSite, sensor: str, hhmmss: str, leaves: str | None = None) -> None:
    """A sensor sees somebody, and no longer sees anybody at `leaves`."""
    await site.until(hhmmss)
    await site.state(sensor, "on")
    if leaves:
        await site.until(leaves)
        await site.state(sensor, "off")


async def at_the_wall(site: TapedSite, button: str, **lights: int) -> None:
    """Lights changed at a wall control, while the lights of the hut are where this keypad button has them: its own goes out."""
    for light, percent in lights.items():
        await site.state(f"light.{light}", **level(percent))
    await site.state(f"switch.hut_{button}_led", "off")


async def switch_the_side_room(site: TapedSite, percent: int) -> None:
    """Somebody switches the side room at its wall control in the dark hut, on or off again: the light of the off button follows."""
    await site.state(SIDE, **level(percent))
    await site.state("switch.hut_off_led", "off" if percent else "on")


async def half_faded(site: TapedSite, hhmmss: str, was: str) -> None:
    """The lights are half-way down the fade-off, and the light of the button whose look was on is out."""
    await site.until(hhmmss)
    await site.fade_goes_on("scene.hut_off", 0.5)
    await site.state(f"switch.hut_{was}_led", "off")


async def template(site: TapedSite, template_id: str, when: str, storyline: str = "main") -> None:
    """Ben picks another template for today on his phone."""
    data = {"command": "template", "template_id": template_id, "when": when, "storyline": storyline}
    await site.event("cadence_command", data, user=BEN)


# ------------------------------------------------------------------------------------- the day, chapter by chapter


async def morning(site: TapedSite) -> None:
    site.mark("the hut is empty and dark; at 09:00 Morning starts. Somebody is in the store room for a minute, which lights nothing")
    await comes(site, STORE, "09:12:20", leaves="09:13:20")
    await site.until("09:15:20")
    site.mark("somebody walks in, and out again two minutes later")
    await comes(site, DOOR, "09:15:20", leaves="09:17:20")
    await site.until("09:30:00")
    site.mark(
        "the shed's next chapter begins, and Home Assistant takes four seconds to begin its fade. While Cadence waits for that, somebody "
        "passes the hut's stage, and somebody the shed: each is seen for a second, between two ticks"
    )
    site.answers("lutron_scene_fade.fade_to_scene", after=4)
    await comes(site, STAGE, "09:30:21", leaves="09:30:22")
    await comes(site, SHED, "09:30:22", leaves="09:30:23")
    await site.until("09:31:20")
    site.answers("lutron_scene_fade.fade_to_scene")
    await site.until("09:41:20")
    await site.fade_finished("scene.shed_work")
    await half_faded(site, "09:55:20", "morning")
    site.mark("somebody is back, half-way through the fade-off")
    await comes(site, DOOR, "09:55:40", leaves="09:57:20")
    await site.until("10:00:20")
    site.mark("somebody presses Half at the wall, switches the side room off and dims the lamp on the table: Morning holds")
    await site.press("scene.hut_half")
    await site.until("10:00:40")
    await at_the_wall(site, "half", hut_side=0)
    await site.state(TABLE, **level(25))
    await half_faded(site, "10:21:20", "half")
    site.mark("somebody is in the store room, half-way through the fade-off: the lights are back as they were set by hand")
    await comes(site, STORE, "10:22:20", leaves="10:23:20")
    await half_faded(site, "10:48:20", "half")
    await site.until("10:53:21")
    await site.fade_finished("scene.hut_off")
    await site.until("11:05:20")
    site.mark("somebody switches the side room on in the empty hut, and off again; then the lamp in the corner")
    await switch_the_side_room(site, 60)
    await site.until("11:08:20")
    await switch_the_side_room(site, 0)
    await site.until("11:12:20")
    await site.state(CORNER, **level(80))
    await site.until("11:14:20")
    await site.state(CORNER, "off")
    await site.until("11:20:20")
    site.mark("Ben gives the shed the template that runs only when it is used. Its lights are on, and nobody is there; then somebody comes")
    await template(site, "shed_used", "now", storyline="shed")
    await comes(site, SHED, "11:26:20", leaves="11:28:20")


async def midday(site: TapedSite) -> None:
    await site.until("12:03:20")
    site.mark("Midday began in the empty hut. The side room is switched on; Resume then brings no look, since none was sent; and it goes off again")
    await switch_the_side_room(site, 60)
    await site.until("12:05:20")
    await site.event("cadence_command", {"command": "resume"}, user=BEN)
    await site.until("12:06:20")
    await switch_the_side_room(site, 0)
    await site.until("12:10:20")
    site.mark("somebody walks in by the stage")
    await comes(site, STAGE, "12:10:20", leaves="12:11:20")
    await half_faded(site, "12:24:20", "midday")
    await site.until("12:25:20")
    site.mark("somebody turns the side room up in the middle of the fade-off, and a second later two lamps: those three stay")
    await site.state(SIDE, **level(90))
    released = {"job_id": site.ha.fades["scene.hut_off"], "entity_id": SIDE, "reason": "override", "scene": "scene.hut_off"}
    await site.event("lutron_scene_fade_released", released)
    await site.until("12:25:21")
    await site.state(CORNER, **level(100))
    await site.state(NOTICES, **level(100))
    await comes(site, SHED, "12:25:21.5", leaves="12:26:20")
    await site.until("12:28:20")
    site.mark("Ben presses Resume")
    await site.event("cadence_command", {"command": "resume"}, user=BEN)
    await comes(site, DOOR, "12:30:20")
    await site.until("12:32:20")
    site.mark("somebody presses Half at the wall, and Midday puts its lights back")
    await site.press("scene.hut_half")
    await site.until("12:34:20")
    site.mark(
        "THIS LOOKS WRONG: they press Off at the wall, which is how people leave and is to stand. But the fade-off that they stopped still "
        "expects that button's light, so Cadence takes it for its own and puts the lights back"
    )
    await site.press("scene.hut_off")
    await site.until("12:35:20")
    site.mark("they press it again, and it stands; with the lamps off as well and nobody seen the hut is empty")
    await site.press("scene.hut_off")
    await site.until("12:35:30")
    await site.state(TABLE, "off")
    await site.state(CORNER, "off")
    await site.until("12:35:40")
    await site.state(DOOR, "off")
    await comes(site, DOOR, "12:40:20")
    await site.until("12:41:20")
    site.mark("both sensors drop out for twenty-four minutes")
    await site.state(DOOR, "unavailable")
    await site.state(STAGE, "unavailable")
    await comes(site, SHED, "13:00:20", leaves="13:02:20")
    await site.until("13:03:20")
    site.mark("in the shed somebody presses Work at the wall, a while after they were seen there")
    await site.press("scene.shed_work")
    await site.until("13:05:20")
    await site.state(DOOR, "off")
    await site.state(STAGE, "off")
    await half_faded(site, "13:18:10", "midday")
    site.mark("the add-on is started again in the middle of the fade-off; Home Assistant answers half a minute later, and then somebody comes")
    await site.restart()
    await site.until("13:18:40")
    await site.connection(True)
    await comes(site, DOOR, "13:20:20", leaves="13:21:20")
    await half_faded(site, "13:34:20", "midday")
    await site.until("13:35:20")
    site.mark("Ben turns on Home Assistant's own scene of the midday lamps in the middle of the fade-off")
    doing = site.context(BEN)
    lamps = "scene.cadence_lamps_hut_midday"
    await site.event("call_service", {"domain": "scene", "service": "turn_on", "service_data": {"entity_id": lamps}}, context=doing)
    await site.state(lamps, site.clock.now().isoformat(), context=doing)
    for lamp, percent in ((TABLE, 50), (CORNER, 40), (NOTICES, 40), (STEPS, 40)):
        await site.state(lamp, context=doing, **level(percent))
    await comes(site, DOOR, "13:40:20")


async def afternoon(site: TapedSite) -> None:
    await site.until("14:06:20")
    await site.fade_finished("scene.hut_afternoon")
    await site.until("14:10:20")
    site.mark("somebody presses Half at the wall and leaves: Afternoon holds for a quarter of an hour")
    await site.press("scene.hut_half")
    await site.until("14:12:20")
    await site.state(DOOR, "off")
    await comes(site, SHED, "14:15:20", leaves="14:16:20")
    await site.until("14:17:20")
    site.mark("Ben gives the shed its ordinary day back, and then the other again; somebody presses Early there, and is seen after that")
    await template(site, "shed_day", "now", storyline="shed")
    await site.until("14:18:20")
    await template(site, "shed_used", "now", storyline="shed")
    await site.until("14:19:20")
    await site.press("scene.shed_early")
    await comes(site, SHED, "14:20:20", leaves="14:21:20")
    await site.until("14:31:20")
    await site.fade_finished("scene.hut_afternoon")
    await half_faded(site, "14:37:20", "afternoon")
    await site.until("14:40:20")
    site.mark("the lamp in the corner does nothing it is sent as the fade-off ends, and somebody switches it off a little later")
    site.deaf(CORNER)
    await site.until("14:43:20")
    await site.fade_finished("scene.hut_off")
    await site.until("14:47:20")
    site.deaf(CORNER, False)
    await site.state(CORNER, "off")
    await site.until("14:50:20")
    site.mark(
        "THIS LOOKS WRONG: somebody switches the side room on in the empty hut and is never seen. That hold is for a quarter of an hour "
        "too, and as it ends the whole look comes up, with nobody there"
    )
    await switch_the_side_room(site, 60)
    await half_faded(site, "15:15:20", "afternoon")
    await site.until("15:21:10")
    await site.fade_finished("scene.hut_off")


async def left_on(site: TapedSite) -> None:
    await comes(site, DOOR, "15:26:20", leaves="15:27:20")
    await site.until("15:28:20")
    site.mark("Cadence is switched off, and on again: it finds lights on, with nobody there. Somebody is in the store room for five minutes")
    await site.ask("POST", "/api/engine/switch", json={"mode": "off"})
    await site.until("15:30:20")
    await site.ask("POST", "/api/engine/switch", json={"mode": "on"})
    await comes(site, STORE, "15:33:20", leaves="15:38:20")
    await site.until("15:40:20")
    site.mark("somebody presses Off at the wall, which leaves the lamps on; those lose their power for half a minute")
    await site.press("scene.hut_off")
    await site.until("15:41:20")
    for lamp in (TABLE, CORNER, NOTICES):
        await site.state(lamp, "unavailable")
    await site.until("15:41:50")
    for lamp in (TABLE, CORNER, NOTICES):
        await site.state(lamp, "on")
    await site.until("15:43:20")
    await site.press("scene.hut_half")
    await site.until("15:46:20")
    site.mark("in the shed the template is changed over and back with somebody there: with the lights on, and then with everything off")
    await site.state(SHED, "on")
    for minute, template_id in ((47, "shed_day"), (48, "shed_used"), (49, "shed_day")):
        await site.until(f"15:{minute}:20")
        await template(site, template_id, "now", storyline="shed")
    await site.until("15:50:20")
    await site.press("scene.shed_off")
    await site.state(BENCH, "off")
    await site.until("15:51:20")
    await template(site, "shed_used", "now", storyline="shed")
    await site.until("15:52:20")
    await site.state(SHED, "off")
    await half_faded(site, "16:03:20", "half")
    await site.until("16:04:20")
    site.mark("Ben gives the hut the day on which it is let, from the next chapter: the lights do not stay half-way")
    await template(site, "hut_let", "next_chapter")
    await site.until("16:07:20")


async def script(site: TapedSite) -> None:
    the_building(site.ha)
    await site.begin()
    for part in (morning, midday, afternoon, left_on):
        await part(site)


def said(message: str) -> tuple[str, str]:
    """A line of Activity, to the letter."""
    return ("log", f'"message": "{message}"')


def noted(hhmmss: str, **more: object) -> tuple[str, str]:
    """An event of that very second in the day journal, as the store keeps it: its time and what follows it there."""
    what = {"t": f"2026-09-22T{hhmmss}-07:00", **more}
    return ("put", ", ".join(f"{json.dumps(key)}: {json.dumps(value)}" for key, value in what.items()))


def seen_at(hhmmss: str) -> tuple[str, str]:
    """A status told to the pages in that very second."""
    return ("page", f'"now": "2026-09-22T{hhmmss}-07:00"')


EVIDENCE = [
    # Empty at the start: nothing is sent, not for the chapter that starts either, nor for somebody in the store room.
    said("Run only when occupied: empty, lights off"),
    ("put", '"band": "empty", "id": "hut_morning", "name": "Morning", "t": "2026-09-22T09:00:00-07:00"'),
    seen_at("09:12:20"),
    # Somebody walks in: the look at once, with the chapter's music.
    said("In use (Door) → 'Morning' · On"),
    ("call", '"service": "media_player.play_media"'),
    # A visit that begins and ends between two ticks counts all the same: for the quiet time, which would have been over at 09:37, and
    # for the shed's look for when somebody is there.
    ("put", '"last_activity": "2026-09-22T09:30:22-07:00"'),
    noted("09:51:20", type="fading_off"),
    ("put", '"from": "On", "t": "2026-09-22T09:30:24-07:00", "to": "Busy"'),
    # Quiet: the fade-off. To its end, the hut is empty and the hold is over.
    said("Quiet for 20 min → fading off over 10 min"),
    ("call", '"data": {"duration": 600, "scene": "scene.hut_off"}'),
    said("Empty · lights off"),
    said("Manual hold released: the building is empty"),
    noted("10:54:20", type="empty"),
    # Somebody back half-way through it: the look; or, by the store room, the lights as they had been set by hand.
    (
        "call",
        '{"entity_id": ["light.hut_hall", "light.hut_side", "switch.hut_sign"]}, "return_response": false, "service": "lutron_scene_fade.stop"',
    ),
    ("put", '"cause": "Door", "t": "2026-09-22T09:55:40-07:00", "type": "lights_on"'),
    said("In use (Store room) → lights back as they were set by hand"),
    ("call", '{"data": {"brightness": 76, "transition": 2}'),
    # A return by hand: a light and two lamps touched in the middle of it, and the lamps' own scene in Home Assistant.
    said("In use (a light was changed by hand) → fade-off stopped, the other lights are back as they were"),
    (
        "call",
        '"data": {"brightness": 128, "transition": 2}, "return_response": false, "service": "light.turn_on", "target": {"entity_id": ['
        + f'"{HALL}"]',
    ),
    said("3 lights changed by hand during the fade-off: holding until 14:00"),
    said("'Hut midday lamps' was activated in Home Assistant: its lamps stay as it set them until the next look"),
    said("4 lights changed by hand during the fade-off: holding until 14:00"),
    # A light switched on in the empty hut, a lamp too, and switched off again.
    said("In use (a light was switched on by hand)"),
    said("Lights switched on in the empty building: holding until 12:00"),
    said("Everything was switched off by hand"),
    said("Side room switched off at a wall control: left as set"),
    seen_at("11:12:20"),
    # Lights found on when it starts: with a template change, after which the first person seen gets the look unless somebody has touched
    # a keypad; and as Cadence is switched on.
    said("Run only when occupied: lights are on with nobody on the sensors; they get the usual timeout"),
    said("Lights were on when run only when occupied started: holding until 07:00"),
    said("In use (Shed) → 'Shed visit' · On"),
    ("put", '"cause": "Shed", "t": "2026-09-22T11:26:20-07:00", "type": "lights_on"'),
    said("Run only when occupied stopped: Cadence is off"),
    noted("15:30:20", type="hold", until="2026-09-23T07:00:00-07:00"),
    # No fade-off while the sensors are out, nor over a restart in the middle of one without its being known; no fade at all in the shed.
    said("The presence sensor is unavailable; lights will not fade off until it is back"),
    noted("13:15:20", type="fading_off"),
    ("put", '"cause": "Door", "t": "2026-09-22T13:20:20-07:00", "type": "lights_on"'),
    said("Quiet for 10 min → lights off"),
    # Midday puts its lights back; the off button stands, and with the lamps off too the hut is empty.
    said("Hall, Side room and Sign changed at a wall control: put back"),
    said("Hall, Side room and Sign switched off at a wall control: holding until 14:00"),
    ("put", '"by_hand": true, "t": "2026-09-22T12:35:40-07:00", "type": "empty"'),
    # A template change from the next chapter does not leave the lights half-way.
    said("Run only when occupied stopped: the day no longer runs only when occupied"),
    # The two passages that look wrong.
    said("Hall, Side room and Sign switched off at a wall control: put back"),
    said("Lights switched on in the empty building: holding until 15:05"),
    ("put", '"t": "2026-09-22T15:05:20-07:00", "type": "hold_released", "why": "timeout"'),
    said("Hold over after 15 minutes: fading back to 'Afternoon' · On"),
]


async def test_occupied_only_is_as_on_0_31(tmp_path, monkeypatch):
    tape = await play("occupied_only", script, SETUP, tmp_path=tmp_path, monkeypatch=monkeypatch)
    held("occupied_only", tape, EVIDENCE)
