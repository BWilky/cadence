"""A pottery workshop's lamps and those of its courtyard, two storylines, for a morning: what 0.31.0 did, held to its recording
(`tape.py`).

The workshop's take their looks at once, and one of them over ten minutes. Now and then a lamp does nothing: Cadence looks at it 3, 7 and
15 seconds after it was sent its level, and sends it again. The lamp at the door is changed by hand, and the chapters that follow leave it
alone. A lamp scene and a lamp group are saved, and Home Assistant's own scenes are written with them. In the courtyard a lamp cannot be
reached for a while. In the end the power is cut: the lamps come back full on, and Cadence sends its looks again, to the door as well.

The recorder starts the add-on again at the very moment it stops. So the ticks here are two minutes apart, the most the Settings page
takes, and the stop comes just before one: Cadence was last there almost two minutes ago, and has to be away for more than one."""

import json
from datetime import datetime

from cadence.models import ChapterDef, LampColour, LampGroup, LampLevel, LampScene, Settings, Template

from .tape import TapedHA, TapedSite, held, play
from .tape_sites import ZONE, at, lamp_scene, look, place, scene, stored, storyline, together

# ------------------------------------------------------------------------------------- the site

SHELF, COUNTER, TABLE, WINDOW, DOOR = "light.shelf_lamp", "light.counter_lamp", "light.table_lamp", "light.window_lamp", "light.door_lamp"
LANTERN, TREE, PUMP = "light.lantern", "light.tree_lamp", "switch.pond_pump"
INDOORS = (SHELF, COUNTER, TABLE, WINDOW, DOOR)


def the_building(ha: TapedHA) -> None:
    """The workshop's lamps, tunable white; and in the courtyard a coloured lantern, a lamp that only dims, and a pump."""
    for lamp in INDOORS:
        ha.lamp(lamp, friendly_name=lamp)
    ha.lamp(LANTERN, modes=("color_temp", "hs"), friendly_name=LANTERN)
    ha.lamp(TREE, modes=("brightness",), friendly_name=TREE)
    ha.switch(PUMP)


def workshop_lamps(*more: str) -> LampGroup:
    return LampGroup(id="workshop_lamps", name="Workshop lamps", entities=[SHELF, COUNTER, TABLE, *more])


def the_workshop() -> dict:
    """The workshop's morning: Opening, Throwing with a slow fade, Glazing, and Clearing up."""
    day = [
        place("opening", at("07:00")),
        place("throwing", at("08:00")),
        place("glazing", at("09:00")),
        place("clearing_up", at("10:00"), end=at("12:00")),
    ]
    settings = Settings(
        site_name="Pottery Workshop",
        default_template_id="workshop_day",
        resend_after_minutes=1,
        resend_left_alone=True,
        tick_seconds=120,
    )
    lamps = (SHELF, COUNTER, TABLE, DOOR)
    documents = stored(
        lamp_group=[workshop_lamps(), LampGroup(id="door_lamps", name="Door lamps", entities=[DOOR], leave_alone=True)],
        lamp_scene=[
            lamp_scene("opening", "Opening lamps", 3000, **{**dict.fromkeys(lamps, 40), TABLE: 0}),
            lamp_scene("throwing", "Throwing lamps", 4000, **dict.fromkeys(lamps, 80)),
            lamp_scene("glazing", "Glazing lamps", 3500, **dict.fromkeys(lamps, 60)),
            lamp_scene("clearing_up", "Clearing up lamps", 3000, **dict.fromkeys((SHELF, COUNTER, TABLE), 50)),
        ],
        scene=[scene(id_, id_) for id_ in ("opening", "throwing", "glazing", "clearing_up")],
        chapter=[
            ChapterDef(id="opening", name="Opening", variants=[look("opening")]),
            ChapterDef(id="throwing", name="Throwing", fade_minutes=10, variants=[look("throwing")]),
            ChapterDef(id="glazing", name="Glazing", variants=[look("glazing")]),
            ChapterDef(id="clearing_up", name="Clearing up", variants=[look("clearing_up")]),
        ],
        template=[Template(id="workshop_day", name="Workshop day", chapters=day)],
    )
    return {**documents, "settings": {"main": settings.model_dump(mode="json")}}


def the_courtyard() -> dict:
    """The courtyard's: Early, a coloured look that comes up over five minutes, and Visitors, at once."""
    amber = LampLevel(brightness=50, colour=LampColour(hs=(30, 80)))
    early = LampScene(id="yard_early", name="Early lamps", levels={LANTERN: amber, TREE: LampLevel(brightness=30), PUMP: LampLevel(brightness=0)})
    day = [place("yard_early", at("07:00")), place("yard_visitors", at("08:00"), end=at("12:00"))]
    return stored(
        "courtyard",
        lamp_group=[LampGroup(id="yard_lamps", name="Courtyard lamps", entities=[LANTERN, TREE, PUMP], min_percent=5)],
        lamp_scene=[early, lamp_scene("yard_visitors", "Visitors lamps", 3500, **{LANTERN: 70, TREE: 90, PUMP: 100})],
        scene=[scene("yard_early", "yard_early"), scene("yard_visitors", "yard_visitors")],
        chapter=[
            ChapterDef(id="yard_early", name="Early", fade_minutes=5, variants=[look("yard_early")]),
            ChapterDef(id="yard_visitors", name="Visitors", variants=[look("yard_visitors")]),
        ],
        template=[Template(id="yard_day", name="Courtyard day", chapters=day)],
    )


SETUP = {
    "start": datetime(2026, 9, 22, 6, 58, tzinfo=ZONE),
    "documents": together(the_workshop(), the_courtyard()),
    "storylines": [
        storyline("courtyard", "Courtyard", Settings(default_template_id="yard_day", resend_after_minutes=1), color="#7fb16d", order=1),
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


async def script(site: TapedSite) -> None:
    the_building(site.ha)
    site.answers("light.turn_on", after=0.5)
    await site.begin()
    await hears_only(site, SHELF, "07:00", 3)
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
    await site.until("09:50")
    site.mark("the lamp in the window is turned down in that lamp scene")
    await save_clearing_up(site, {**clearing_up, WINDOW: 10})
    await hears_only(site, TABLE, "10:00", 15)
    await site.ask("GET", "/api/lamps/live")
    await site.until("10:05:50")
    site.mark("the power is cut; Home Assistant is there a minute after Cadence, with every lamp full on but the tree lamp, which is gone")
    await site.restart()
    await site.until("10:07")
    for lamp in (*INDOORS, LANTERN):
        await site.state(lamp, "on", brightness=255)
    await site.state(TREE, "unavailable")
    await site.connection(True)
    await site.until("10:10")


def sent(percent: int, kelvin: int, *lamps: str) -> tuple[str, str]:
    """One call that sends these lamps, and no other, a level."""
    entities = json.dumps(sorted(lamps))
    level = f'"brightness_pct": {percent}, "color_temp_kelvin": {kelvin}'
    return ("call", f'{level}}}, "return_response": false, "service": "light.turn_on", "target": {{"entity_id": {entities}}}')


def said_at(hhmmss: str) -> tuple[str, str]:
    """A line of Activity of that very second (no tick falls on one)."""
    return ("log", f'"ts": {datetime.fromisoformat(f"2026-09-22T{hhmmss}").replace(tzinfo=ZONE).timestamp()}')


AT_20_PERCENT = '{"brightness": 51, "color_mode": "color_temp", "color_temp_kelvin": 2700, "state": "on"}'

EVIDENCE = [
    # The lamps take a look at once; and one over ten minutes, step by step, until all of them are there.
    sent(40, 3000, COUNTER, DOOR, SHELF),
    sent(41, 4000, TABLE),
    sent(80, 4000, COUNTER, SHELF, TABLE),
    # A lamp that did not do it is sent to again. One that hears only what is sent after 3 seconds is seen there after 7; one that
    # hears only what is sent after 7, after 15; one that hears only what is sent after 15, in the last look, 3 seconds later.
    ("log", "1 lamp needed a second send"),
    said_at("07:00:07"),
    said_at("09:00:15"),
    said_at("10:00:18"),
    # One that does nothing at all is named; one that could not be reached is sent its look once it is back.
    ("log", "1 lamp did not reach its level: light.lantern"),
    ("call", '{"data": {"brightness_pct": 90}, "return_response": false, "service": "light.turn_on", "target": {"entity_id": ["light.tree_lamp"]}}'),
    # A lamp changed by hand is left alone by the next chapters, which name it; another one is not.
    ("log", "light.door_lamp was changed by hand (Cadence sent 40% at 3000 K, it reports 10% at 3000 K): left alone until the night ends"),
    ("log", "light.counter_lamp was changed by hand (Cadence sent 40% at 3000 K, it reports 100% at 3000 K): left as it is until the next look"),
    sent(60, 3500, COUNTER, SHELF, TABLE),
    ("http", '"leave_alone": true, "left_alone": true, "level": {"brightness": 10,'),
    # After the stop both looks are sent again, and the lamp left alone is set right.
    ("log", "Back after 3 minutes: 'Clearing up'"),
    ("log", "Back after 3 minutes: 'Visitors'"),
    ("log", "Back after 3 minutes: the lights left alone are set right too"),
    sent(20, 2700, COUNTER, DOOR, SHELF, TABLE),
    # Home Assistant's own scene of a lamp scene is written when that one is saved, and again when a lamp in it joins a group. (Each as
    # it was only then: the first is without the lamp in the window, the second has it brighter than it is in the end.)
    ("rest", f'"{TABLE}": {AT_20_PERCENT}}}, "id": "cadence_lamps_clearing_up", "name": "Lamps: Clearing up lamps"}}, "method": "POST"'),
    ("rest", f'"{WINDOW}": {AT_20_PERCENT}}}, "id": "cadence_lamps_clearing_up", "name": "Lamps: Clearing up lamps"}}, "method": "POST"'),
]


async def test_lamps_are_as_on_0_31(tmp_path, monkeypatch):
    tape = await play("lamps", script, SETUP, tmp_path=tmp_path, monkeypatch=monkeypatch)
    held("lamps", tape, EVIDENCE)
