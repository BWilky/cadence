"""A sailing club and its jetty, two storylines, over ten hours with Away: what 0.31.0 did, held to its recording (`tape.py`).

Everyone is at a regatta. A period of Away is added by the command from a card; it is the site's, so both storylines go to their away
lights. People come by all the same: each storyline's own sensor brings its own day's look up at once, and its own quiet time brings the
away lights back, over its own minutes. Somebody on their way out asks for the away lights with the sensors still seeing them. Periods to
come are added by the route, joined and removed, the one that runs is ended early, and the last begins by itself at midnight, with
somebody on the jetty and a sensor that then falls silent."""

from datetime import datetime

from cadence.models import AwayConfig, ChapterDef, DayPlan, LampGroup, SensorGroup, Settings, Template, TimeoutBand

from .tape import TapedHA, TapedSite, held, play
from .tape_sites import ZONE, at, by_sun, lamp_scene, look, place, scene, stored, storyline, together

HALL, DOOR = "binary_sensor.club_hall_motion", "binary_sensor.club_front_door"  # who is in the clubhouse (one group)
JETTY = "binary_sensor.jetty_motion"
ANNA = "user_anna"

# ------------------------------------------------------------------------------------- the site


def the_building(ha: TapedHA) -> None:
    """A keypad for the clubhouse's lights and a lamp in its window; two lamps outside, along the jetty and at the boat shed. The
    clubhouse has a motion sensor and a door contact, the jetty a motion sensor of its own."""
    for button, percent in {"afternoon": 40, "in_use": 90, "evening": 60, "away_day": 5, "away_night": 20}.items():
        ha.button(f"scene.club_{button}", f"switch.club_{button}_led", ["light.club_hall", "light.club_bar"], percent)
    for lamp in ("light.window_lamp", "light.jetty_lamps", "light.boat_shed_lamp"):
        ha.lamp(lamp, friendly_name=lamp)
    ha.set(HALL, "off", _age_s=7200, device_class="motion")
    ha.set(DOOR, "off", _age_s=7200, device_class="door")
    ha.set(JETTY, "off", _age_s=7200, device_class="motion")
    ha.set("person.anna", "home", user_id=ANNA, friendly_name="Anna")


def the_clubhouse() -> dict:
    """The clubhouse's day: Afternoon, brighter with somebody there, and Evening. Its away lights: low by day, a little more by night.
    They come back after half an hour's quiet by day and a quarter of an hour's from five, over ten minutes. One day was picked by hand."""
    afternoon = [look("club_in_use", "in_use", "In use", motion=True), look("club_afternoon")]
    settings = Settings(
        site_name="Sailing Club",
        default_template_id="club_day",
        sensor_groups=[SensorGroup(id="clubhouse", name="Clubhouse", entities=[HALL, DOOR])],
        away=AwayConfig(
            template_id="club_away",
            sensor="group:clubhouse",
            timeouts=[TimeoutBand(start="08:00", minutes=30), TimeoutBand(start="17:00", minutes=15)],
            fade_back_minutes=10,
        ),
        tick_seconds=60,
    )
    documents = stored(
        lamp_group=[LampGroup(id="club_lamps", name="Clubhouse lamps", entities=["light.window_lamp"])],
        lamp_scene=[
            lamp_scene("club_afternoon", "Afternoon lamp", 4000, light__window_lamp=0),
            lamp_scene("club_in_use", "Lamp in use", 3500, light__window_lamp=70),
            lamp_scene("club_evening", "Evening lamp", 2700, light__window_lamp=50),
            lamp_scene("club_away_day", "Lamp by day, nobody here", 3000, light__window_lamp=10),
            lamp_scene("club_away_night", "Lamp by night, nobody here", 2700, light__window_lamp=30),
        ],
        scene=[scene(f"club_{name}", name, button=f"club_{name}") for name in ("afternoon", "in_use", "evening", "away_day", "away_night")],
        chapter=[
            ChapterDef(id="afternoon", name="Afternoon", fade_minutes=10, variants=afternoon),
            ChapterDef(id="evening", name="Evening", fade_minutes=10, variants=[look("club_evening")]),
            ChapterDef(id="away_day", name="Nobody by day", fade_minutes=5, variants=[look("club_away_day")]),
            ChapterDef(id="away_night", name="Nobody by night", fade_minutes=5, variants=[look("club_away_night")]),
        ],
        template=[
            Template(id="club_day", name="Club day", chapters=[place("afternoon", at("12:00")), place("evening", at("18:00"))]),
            Template(id="club_away", name="Club away", chapters=[place("away_day", at("07:00")), place("away_night", at("19:00"))]),
        ],
    )
    by_hand = DayPlan(date="2026-09-24", template_id="club_day").model_dump(mode="json")
    return {**documents, "plan": {"2026-09-24": by_hand}, "settings": {"main": settings.model_dump(mode="json")}}


def the_jetty() -> dict:
    """The jetty's day: off until dusk, then lit. Away, the boat shed's lamp alone, from dusk. It has no keypad."""
    lamps = {
        "jetty_day": (0, 0),
        "jetty_dusk": (70, 40),
        "jetty_away_day": (0, 5),
        "jetty_away_dusk": (0, 30),
    }
    return stored(
        "jetty",
        lamp_group=[LampGroup(id="jetty_lamps", name="Jetty lamps", entities=["light.jetty_lamps", "light.boat_shed_lamp"])],
        lamp_scene=[lamp_scene(id_, id_, 3000, light__jetty_lamps=jetty, light__boat_shed_lamp=shed) for id_, (jetty, shed) in lamps.items()],
        scene=[scene(id_, id_) for id_ in lamps],
        chapter=[
            ChapterDef(id="jetty_day", name="Jetty by day", variants=[look("jetty_day")]),
            ChapterDef(id="jetty_dusk", name="Jetty at dusk", fade_minutes=5, variants=[look("jetty_dusk")]),
            ChapterDef(id="jetty_away_day", name="Jetty empty", variants=[look("jetty_away_day")]),
            ChapterDef(id="jetty_away_dusk", name="Jetty empty at dusk", fade_minutes=5, variants=[look("jetty_away_dusk")]),
        ],
        template=[
            Template(id="jetty_all_day", name="Jetty day", chapters=[place("jetty_day", at("06:00")), place("jetty_dusk", by_sun("sunset", -90))]),
            Template(id="jetty_away", name="Jetty away", chapters=[place("jetty_away_day", at("06:00")), place("jetty_away_dusk", by_sun("sunset"))]),
        ],
    )


SETUP = {
    "start": datetime(2026, 9, 22, 14, 0, tzinfo=ZONE),
    "documents": together(the_clubhouse(), the_jetty()),
    "storylines": [
        storyline(
            "jetty",
            "Jetty",
            Settings(
                default_template_id="jetty_all_day",
                away=AwayConfig(template_id="jetty_away", sensor=JETTY, timeouts=[TimeoutBand(start="00:00", minutes=15)], fade_back_minutes=5),
            ),
            color="#4f8fb0",
            order=1,
        ),
    ],
}


# ------------------------------------------------------------------------------------- the ten hours


async def script(site: TapedSite) -> None:
    the_building(site.ha)
    await site.begin()
    await site.until("14:09")
    await site.fade_finished("scene.club_afternoon")
    await site.until("14:20")
    site.mark("Anna adds a period from a card: away until tomorrow")
    await site.event("cadence_command", {"command": "away", "until": "2026-09-23", "note": "Regatta"}, user=ANNA)
    await site.until("14:30")
    await site.fade_finished("scene.club_away_day")

    await site.until("14:40:10")
    site.mark("the weekend is added on the page, and the day after it on the jetty's page: they are joined")
    await site.ask("POST", "/api/away/periods", json={"start": "2026-09-26", "end": "2026-09-27", "note": "Work party"})
    first = site.tape[-1][2]["body"]["periods"][-1]["id"]
    await site.ask("POST", "/api/away/periods?storyline=jetty", json={"start": "2026-09-28", "end": "2026-09-28", "note": "New planks"})
    joined = site.tape[-1][2]["body"]["periods"][-1]["id"]
    site.mark("a page that still shows the first of the two asks to remove it; then the joined one is removed")
    await site.ask("DELETE", f"/api/away/periods/{first}")
    await site.ask("DELETE", f"/api/away/periods/{joined}")

    await site.until("15:00:20")
    site.mark("somebody comes into the clubhouse, for five minutes")
    await site.state(DOOR, "on")
    await site.until("15:00:40")
    await site.state(HALL, "on")
    await site.state(DOOR, "off")
    await site.until("15:05:20")
    await site.state(HALL, "off")
    await site.until("15:40:20")
    site.mark("the clubhouse has been quiet for half an hour, and is half-way back to its away lights as somebody comes in again")
    await site.fade_goes_on("scene.club_away_day", 0.5)
    await site.state(HALL, "on")
    await site.until("15:41:20")
    await site.state(HALL, "off")
    await site.until("16:23")
    await site.fade_finished("scene.club_away_day")

    await site.until("17:50:10")
    site.mark("people come back from the water: over the jetty and into the clubhouse, where Evening starts with them there")
    await site.state(JETTY, "on")
    await site.until("17:52:10")
    await site.state(HALL, "on")
    await site.until("18:10")
    await site.fade_finished("scene.club_evening")
    await site.until("18:20:10")
    site.mark("somebody presses In use at the keypad: a hold")
    await site.press("scene.club_in_use")
    await site.until("18:30:10")
    site.mark("Anna, on the way out, asks for the away lights now; the sensors still see people")
    await site.event("cadence_command", {"command": "away", "action": "now"}, user=ANNA)
    await site.until("18:34:10")
    await site.state(HALL, "off")
    await site.until("18:38:10")
    site.mark("the last of them leaves the jetty, after longer than it takes to walk out")
    await site.state(JETTY, "off")
    await site.until("18:41")
    await site.fade_finished("scene.club_away_day")
    await site.until("19:06")
    await site.fade_finished("scene.club_away_night")

    await site.until("20:30:10")
    site.mark("they are back a day early: the period is ended on the page, and one for tomorrow and the day after is added")
    await site.ask("POST", "/api/away/end")
    await site.until("20:41")
    await site.fade_finished("scene.club_evening")
    await site.until("20:45:10")
    await site.ask("POST", "/api/away/periods", json={"start": "2026-09-23", "end": "2026-09-24"})
    await site.ask("GET", "/api/away")
    await site.until("23:58:10")
    site.mark("somebody is on the jetty as the period begins, at midnight")
    await site.state(JETTY, "on")
    await site.until("00:05:10")
    site.mark("and its sensor falls silent for twenty minutes")
    await site.state(JETTY, "unavailable")
    await site.until("00:11")
    await site.fade_finished("scene.club_away_night")
    await site.until("00:25:10")
    await site.state(JETTY, "off")
    await site.until("00:50")


EVIDENCE = [
    # A period is added by the command: it runs at once, and is Anna's.
    ("put", '"created_by": "user_anna", "end": "2026-09-23"'),
    ("log", "Away is on until Sep 23"),
    # One is added by the route, for later; another that touches it, from the second storyline's page, is joined with it.
    ("http", '"message": "Away from Sep 26 to Sep 27"'),
    ("put", '"note": "New planks; Work party", "start": "2026-09-26"'),
    # The away lights: over ten minutes as the period begins, and on through the Away template's own chapters.
    ("log", "Away → 'Nobody by day' · On"),
    ("log", "Entering 'Nobody by night' · On"),
    # A visit: the day's own look at once, and the day's own chapter as it comes.
    ("log", "Someone is here (binary_sensor.club_front_door) → 'Afternoon' · In use"),
    ("call", '"target": {"entity_id": "scene.club_in_use"}'),
    ("log", "Entering 'Evening' · On"),
    # The fade back once it has been quiet, and somebody who comes in half-way through it.
    ("log", "Quiet for 30 min → back to the away lights over 10 min"),
    ("page", '"state": "returning"'),
    ("call", '"service": "lutron_scene_fade.stop"'),
    # "Go to away lights now": over the sensors that still see people, but not for longer than it takes to walk out.
    ("log", "Going to the away lights now, as asked"),
    ("post", '"message": "Going to the away lights over 10 min"'),
    ("log", "Someone is here (binary_sensor.jetty_motion) → 'Jetty at dusk' · On"),
    # A period ended early, by the route: both storylines go back to their own day.
    ("log", "Away ended early"),
    ("log", "Away ended → 'Evening' · On"),
    # One removed; asked for one that is gone, the route says so.
    ("log", "Away period Sep 26 to Sep 28 removed"),
    ("http", '"detail": "No such away period"'),
    # The second storyline follows the first's period, with its own template, its own sensor and its own times.
    ("log", "Away → 'Jetty empty' · On"),
    ("log", "Quiet for 15 min → back to the away lights over 5 min"),
    ("log", "Away ended → 'Jetty at dusk' · On"),
    # The period added by the route for tomorrow begins by itself: at once where nobody is, later where somebody is.
    ("http", '"message": "Away from Sep 23 to Sep 24. 1 day in it has a hand-picked template or chapters'),
    ("log", "Away until Sep 24 → away lights"),
    ("log", "Away until Sep 24: someone is here (binary_sensor.jetty_motion); the away lights come up once it has been quiet"),
    ("log", "The Away sensor is back"),
]


async def test_away_is_as_on_0_31(tmp_path, monkeypatch):
    tape = await play("away", script, SETUP, tmp_path=tmp_path, monkeypatch=monkeypatch)
    held("away", tape, EVIDENCE)
