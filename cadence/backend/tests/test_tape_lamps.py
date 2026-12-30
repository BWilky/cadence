"""A pottery workshop's lamps and those of its courtyard, two storylines, for a morning: what 0.31.0 did, held to its recording
(`tape.py`).

The workshop's take their looks at once or over ten minutes. Now and then a lamp does nothing: Cadence looks at it 3, 7 and 15 seconds after
it was sent its level, and sends it again. A lamp cannot be reached for a while, one goes while Cadence waits for it, and once Home
Assistant refuses a call. The lamp at the door is changed by hand, and the chapters that follow leave it alone. A lamp scene and a lamp
group are saved, and Home Assistant's own scenes are written with them.

Later the workshop has keypad scenes too. A button at the wall, and then the switch, stop a fade that is on its way and a lamp's next
looks.

Cadence sends its looks again when it was away for more than ten minutes, and there are three ways to be: Home Assistant is lost; Cadence
starts again at once, but Home Assistant is long in coming; and the power is cut, for both. Only the last sets the lamp at the door
right."""

import json
from datetime import datetime

from cadence.models import ChapterDef, LampColour, LampGroup, LampLevel, LampScene, Settings, Template

from .tape import TapedHA, TapedSite, held, play
from .tape_sites import ZONE, at, lamp_scene, look, place, scene, stored, storyline, together

# ------------------------------------------------------------------------------------- the site

SHELF, COUNTER, TABLE, WINDOW, DOOR = "light.shelf_lamp", "light.counter_lamp", "light.table_lamp", "light.window_lamp", "light.door_lamp"
LANTERN, TREE, PUMP = "light.lantern", "light.tree_lamp", "switch.pond_pump"
INDOORS = (SHELF, COUNTER, TABLE, WINDOW, DOOR)
KILN, BREAK = "scene.workshop_kiln", "scene.workshop_break"


def the_building(ha: TapedHA) -> None:
    """The workshop's lamps, tunable white, and a keypad for its ceiling; in the courtyard a coloured lantern, a lamp that only dims, and
    a pump."""
    for lamp in INDOORS:
        ha.lamp(lamp, friendly_name=lamp)
    ha.lamp(LANTERN, modes=("color_temp", "hs"), friendly_name=LANTERN)
    ha.lamp(TREE, modes=("brightness",), friendly_name=TREE)
    ha.switch(PUMP)
    for button, percent in {"kiln": 30, "bright": 100, "break": 50}.items():
        ha.button(f"scene.workshop_{button}", f"switch.workshop_{button}_led", ["light.workshop_ceiling"], percent)


def workshop_lamps(*more: str) -> LampGroup:
    return LampGroup(id="workshop_lamps", name="Workshop lamps", entities=[SHELF, COUNTER, TABLE, *more])


def the_workshop() -> dict:
    """The workshop's morning: Opening, Throwing with a slow fade, Glazing, and Clearing up, with lamps alone; then Firing, with a slow
    fade, and Sweeping up, each with a keypad scene."""
    day = [
        place("opening", at("07:00")),
        place("throwing", at("08:00")),
        place("glazing", at("09:00")),
        place("clearing_up", at("10:00")),
        place("firing", at("10:30")),
        place("sweeping_up", at("11:00"), end=at("13:00")),
    ]
    settings = Settings(
        site_name="Pottery Workshop",
        default_template_id="workshop_day",
        resend_after_minutes=10,
        resend_left_alone=True,
        tick_seconds=60,
    )
    lamps = (SHELF, COUNTER, TABLE, DOOR)
    documents = stored(
        lamp_group=[workshop_lamps(), LampGroup(id="door_lamps", name="Door lamps", entities=[DOOR], leave_alone=True)],
        lamp_scene=[
            lamp_scene("opening", "Opening lamps", 3000, **{**dict.fromkeys(lamps, 40), TABLE: 0}),
            lamp_scene("throwing", "Throwing lamps", 4000, **dict.fromkeys(lamps, 80)),
            lamp_scene("glazing", "Glazing lamps", 3500, **dict.fromkeys(lamps, 60)),
            lamp_scene("clearing_up", "Clearing up lamps", 3000, **dict.fromkeys((SHELF, COUNTER, TABLE), 50)),
            lamp_scene("firing", "Firing lamps", 2700, **{**dict.fromkeys(lamps, 10), TABLE: 70}),
            lamp_scene("sweeping_up", "Sweeping up lamps", 4500, **{**dict.fromkeys(INDOORS, 90), TABLE: 0}),
        ],
        scene=[
            *(scene(id_, id_) for id_ in ("opening", "throwing", "glazing", "clearing_up")),
            scene("firing", "firing", button="workshop_kiln"),
            scene("sweeping_up", "sweeping_up", button="workshop_bright"),
            scene("break", "Break", button="workshop_break", lamps=False),  # (no chapter's: somebody presses it)
        ],
        chapter=[
            ChapterDef(id="opening", name="Opening", variants=[look("opening")]),
            ChapterDef(id="throwing", name="Throwing", fade_minutes=10, variants=[look("throwing")]),
            ChapterDef(id="glazing", name="Glazing", variants=[look("glazing")]),
            ChapterDef(id="clearing_up", name="Clearing up", variants=[look("clearing_up")]),
            ChapterDef(id="firing", name="Firing", fade_minutes=10, variants=[look("firing")]),
            ChapterDef(id="sweeping_up", name="Sweeping up", variants=[look("sweeping_up")]),
        ],
        template=[Template(id="workshop_day", name="Workshop day", chapters=day)],
    )
    return {**documents, "settings": {"main": settings.model_dump(mode="json")}}


def the_courtyard() -> dict:
    """The courtyard's: Early, a coloured look that comes up over five minutes; Visitors, at once; and Watering, over ten minutes."""
    amber = LampLevel(brightness=50, colour=LampColour(hs=(30, 80)))
    early = LampScene(id="yard_early", name="Early lamps", levels={LANTERN: amber, TREE: LampLevel(brightness=30), PUMP: LampLevel(brightness=0)})
    visitors = lamp_scene("yard_visitors", "Visitors lamps", 3500, **{LANTERN: 70, TREE: 90, PUMP: 100})
    watering = lamp_scene("yard_watering", "Watering lamps", 2700, **{LANTERN: 20, TREE: 40, PUMP: 100})
    day = [place("yard_early", at("07:00")), place("yard_visitors", at("08:00")), place("yard_watering", at("11:00"), end=at("13:00"))]
    return stored(
        "courtyard",
        lamp_group=[LampGroup(id="yard_lamps", name="Courtyard lamps", entities=[LANTERN, TREE, PUMP], min_percent=5)],
        lamp_scene=[early, visitors, watering],
        scene=[scene(id_, id_) for id_ in ("yard_early", "yard_visitors", "yard_watering")],
        chapter=[
            ChapterDef(id="yard_early", name="Early", fade_minutes=5, variants=[look("yard_early")]),
            ChapterDef(id="yard_visitors", name="Visitors", variants=[look("yard_visitors")]),
            ChapterDef(id="yard_watering", name="Watering", fade_minutes=10, variants=[look("yard_watering")]),
        ],
        template=[Template(id="yard_day", name="Courtyard day", chapters=day)],
    )


SETUP = {
    "start": datetime(2026, 9, 22, 6, 58, tzinfo=ZONE),
    "documents": together(the_workshop(), the_courtyard()),
    "storylines": [
        storyline("courtyard", "Courtyard", Settings(default_template_id="yard_day", resend_after_minutes=10), color="#7fb16d", order=1),
    ],
}


# ------------------------------------------------------------------------------------- the morning


async def hears_only(site: TapedSite, lamp: str, hhmm: str, second: int) -> None:
    """After a chapter's start the lamp does nothing it is sent, but for what reaches it in this one second. (A call takes half a
    second to get there.)"""
    site.mark(f"{lamp} will do nothing but what reaches it {second} to {second + 1} seconds after {hhmm}")
    site.deaf(lamp)
    await site.until(f"{hhmm}:{second:02}")
    site.deaf(lamp, False)
    await site.until(f"{hhmm}:{second + 1:02}")
    site.deaf(lamp)
    await site.until(f"{hhmm}:30")
    site.deaf(lamp, False)


async def save_clearing_up(site: TapedSite, levels: dict[str, int]) -> None:
    lamps = lamp_scene("clearing_up", "Clearing up lamps", 2700, **levels)
    await site.ask("PUT", "/api/lamp-scenes/clearing_up", json=lamps.model_dump(mode="json"))


async def command(site: TapedSite, command: str, **more) -> None:
    """Somebody asks something of Cadence, from a card."""
    await site.event("cadence_command", {"command": command, **more}, user="somebody")


async def script(site: TapedSite) -> None:
    the_building(site.ha)
    site.answers("light.turn_on", after=0.5)
    await site.begin()
    await hears_only(site, SHELF, "07:00", 3)
    await site.until("07:02")
    site.mark("somebody turns the lantern up while it comes up")
    await site.state(LANTERN, "on", brightness=255)

    await site.until("07:30")
    site.mark("somebody dims the lamp at the door and turns up the one on the counter; the tree lamp loses its power")
    await site.state(DOOR, "on", brightness=26)
    await site.state(COUNTER, "on", brightness=255)
    await site.state(TREE, "unavailable")
    await site.until("07:40")
    site.mark("the lamp scene of Clearing up is saved, with the door and a lamp in the window; then that lamp is put in the workshop's group")
    clearing_up = dict.fromkeys(INDOORS, 20)
    await save_clearing_up(site, clearing_up)
    await site.ask("PUT", "/api/lamp-groups/workshop_lamps", json=workshop_lamps(WINDOW).model_dump(mode="json"))
    await site.until("07:50")
    site.mark("the lantern will do nothing at all when Visitors starts")
    site.deaf(LANTERN)
    await site.until("08:20")
    site.mark("it does as it is told again, and the tree lamp has its power back")
    site.deaf(LANTERN, False)
    await site.state(TREE, "on", brightness=255)
    await site.until("08:50")
    await hears_only(site, COUNTER, "09:00", 7)

    await site.until("09:20")
    site.mark("Home Assistant is lost for a quarter of an hour; meanwhile the table lamp is switched off, and the shelf lamp cannot be reached")
    await site.connection(False)
    await site.until("09:30")
    await site.state(TABLE, "off")
    await site.state(SHELF, "unavailable")
    await site.state(LANTERN, "on", brightness=255)
    site.deaf(LANTERN)
    await site.until("09:35")
    await site.connection(True)
    await site.until("09:35:05")
    site.mark("the lantern has done nothing it was sent, and is gone before Cadence looks again")
    await site.state(LANTERN, "unavailable")
    site.deaf(LANTERN, False)
    await site.until("09:45")
    site.mark("the shelf lamp and the lantern are back")
    await site.state(SHELF, "on", brightness=255)
    await site.state(LANTERN, "on", brightness=255)

    await site.until("09:50")
    site.mark("the lamp in the window is turned down in the lamp scene of Clearing up")
    await save_clearing_up(site, {**clearing_up, WINDOW: 10})
    await hears_only(site, TABLE, "10:00", 15)
    await site.until("10:15")
    site.mark("Home Assistant is lost again, and Cadence starts again at once; Home Assistant is back twelve minutes later")
    await site.connection(False)
    await site.restart()
    await site.until("10:27")
    await site.connection(True)
    await site.until("10:28")
    await site.ask("GET", "/api/lamps/live")

    await site.until("10:33")
    site.mark("somebody presses a button at the wall while Firing comes up")
    await site.fade_goes_on(KILN, 0.3)
    await site.press(BREAK)
    await site.until("10:34")
    site.mark("somebody lets Cadence go on; the counter lamp does nothing, and five seconds later the button is pressed again")
    site.deaf(COUNTER)
    await site.until("10:35")
    await command(site, "resume")
    await site.until("10:35:05")
    await site.press(BREAK)
    await site.until("10:40")
    site.mark("Cadence goes on, and the counter lamp does as it is told")
    site.deaf(COUNTER, False)
    await command(site, "resume")

    await site.until("10:59")
    site.mark("Home Assistant refuses to switch a light on, for the first two seconds of Sweeping up")
    site.answers("light.turn_on", after=0.5, refusing="The lamps' hub did not answer")
    await site.until("11:00:02")
    site.answers("light.turn_on", after=0.5)
    await site.until("11:04")
    site.mark("Cadence is switched off in the courtyard while Watering comes up; somebody switches the lamp in the window off")
    await command(site, "switch", mode="off", storyline="courtyard")
    await site.state(WINDOW, "off")
    await site.until("11:05")
    site.mark("somebody starts Sweeping up again; that lamp does nothing, and five seconds later Cadence is switched off in the workshop too")
    site.deaf(WINDOW)
    await command(site, "apply", chapter_id="sweeping_up")
    await site.until("11:05:05")
    await command(site, "switch", mode="off")
    await site.until("11:08")
    site.mark("Cadence is switched on again in both, and the lamp does as it is told")
    site.deaf(WINDOW, False)
    await command(site, "switch", mode="on")
    await command(site, "switch", mode="on", storyline="courtyard")

    await site.until("11:15:40")  # (between two ticks: Cadence was away from the last one on)
    site.mark("the power is cut; it is back at 11:35, with every lamp full on but the tree lamp, which is gone")
    await site.stop_addon()
    await site.until("11:35")
    for lamp in (*INDOORS, LANTERN):
        await site.state(lamp, "on", brightness=255)
    await site.state(TREE, "unavailable")
    await site.until("11:40")
    site.mark("Cadence is there again, and two minutes later Home Assistant")
    await site.start_addon()
    await site.until("11:42")
    await site.connection(True)
    await site.until("11:43")


def sent(percent: int, kelvin: int, *lamps: str) -> tuple[str, str]:
    """One call that sends these lamps, and no other, a level."""
    entities = json.dumps(sorted(lamps))
    level = f'"brightness_pct": {percent}, "color_temp_kelvin": {kelvin}'
    return ("call", f'{level}}}, "return_response": false, "service": "light.turn_on", "target": {{"entity_id": {entities}}}')


def said_at(hhmmss: str) -> tuple[str, str]:
    """A line of Activity of that very second."""
    return ("log", f'"ts": {datetime.fromisoformat(f"2026-09-22T{hhmmss}").replace(tzinfo=ZONE).timestamp()}')


AT_20_PERCENT = '{"brightness": 51, "color_mode": "color_temp", "color_temp_kelvin": 2700, "state": "on"}'

EVIDENCE = [
    # The lamps take a look at once; and one over ten minutes, step by step, until all of them are there but the one at the door.
    sent(40, 3000, COUNTER, DOOR, SHELF),
    sent(41, 4000, TABLE),
    sent(80, 4000, COUNTER, SHELF, TABLE),
    # One that somebody turns up on the way leaves the fade.
    ("log", "light.lantern was changed by hand (Cadence sent 20% at hue 30°, saturation 80%, it reports 100% at hue 30°, saturation 80%)"),
    # A lamp that did not do it is sent to again. One that hears only what is sent after 3 seconds is seen there after 7; one that
    # hears only what is sent after 7, after 15; one that hears only what is sent after 15, in the last look, 3 seconds later.
    ("log", "1 lamp needed a second send"),
    said_at("07:00:07"),
    said_at("09:00:15"),
    said_at("10:00:18"),
    # One that does nothing at all is named.
    ("log", "1 lamp did not reach its level: light.lantern"),
    # A lamp changed by hand is left alone by the next chapters, which name it (Throwing's call, above); another one is not.
    ("log", "light.door_lamp was changed by hand (Cadence sent 40% at 3000 K, it reports 10% at 3000 K): left alone until the night ends"),
    ("log", "light.counter_lamp was changed by hand (Cadence sent 40% at 3000 K, it reports 100% at 3000 K): left as it is until the next look"),
    # Home Assistant's own scene of a lamp scene is written when that one is saved, and again when a lamp in it joins a group. (Each as
    # it was only then: the first is without the lamp in the window, the second has it brighter than it is in the end.)
    ("rest", f'"{TABLE}": {AT_20_PERCENT}}}, "id": "cadence_lamps_clearing_up", "name": "Lamps: Clearing up lamps"}}, "method": "POST"'),
    ("rest", f'"{WINDOW}": {AT_20_PERCENT}}}, "id": "cadence_lamps_clearing_up", "name": "Lamps: Clearing up lamps"}}, "method": "POST"'),
    # Home Assistant was lost: both looks are sent again, without the lamp at the door; and to the shelf lamp once it can be reached.
    ("log", "Back after 15 minutes: 'Glazing'"),
    ("log", "Back after 15 minutes: 'Visitors'"),
    sent(60, 3500, COUNTER, TABLE),
    sent(60, 3500, SHELF),
    # Cadence started again at once and Home Assistant came later: the same, and the lamp at the door is as somebody left it.
    ("log", "Back after 12 minutes: 'Clearing up'"),
    ("log", "Back after 12 minutes: 'Visitors'"),
    ("http", '"leave_alone": true, "left_alone": true, "level": {"brightness": 10,'),
    # A button at the wall stops the fades of a look, the lamps' and the keypad scene's; and, the second time, the looks at a lamp.
    ("call", '"service": "lutron_scene_fade.stop"'),
    ("log", "light.workshop_ceiling changed at a wall control: holding until 11:00"),
    said_at("10:33:02"),
    said_at("10:35:07"),
    # Home Assistant refuses a call: its lamps are sent to again, and Activity has why.
    ("refused", '"service": "light.turn_on", "target": {"entity_id": ["light.counter_lamp", "light.shelf_lamp", "light.window_lamp"]}'),
    ("log", """"errors": {"light.counter_lamp": "The lamps' hub did not answer", "light.shelf_lamp": "The lamps' hub did not answer","""),
    # The switch stops them too: in the courtyard a fade, in the workshop the looks at a lamp.
    ("log", "Cadence switched off"),
    said_at("11:05:05"),
    ("log", "Resumed: back to 'Watering'"),
    ("log", "Resumed: back to 'Sweeping up'"),
    # After the power cut both looks are sent again, and the lamp at the door is set right.
    ("log", "Back after 27 minutes: 'Sweeping up'"),
    ("log", "Back after 27 minutes: 'Watering'"),
    ("log", "Back after 27 minutes: the lights left alone are set right too"),
    sent(90, 4500, COUNTER, DOOR, SHELF, WINDOW),
]


async def test_lamps_are_as_on_0_31(tmp_path, monkeypatch):
    tape = await play("lamps", script, SETUP, tmp_path=tmp_path, monkeypatch=monkeypatch)
    held("lamps", tape, EVIDENCE)
