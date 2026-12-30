"""A sailing club and its jetty, two storylines, over a day and a half with Away: what 0.31.0 did, held to its recording (`tape.py`).

Everyone is at a regatta. Away is set up on the Settings page, and what it refuses is asked for. Then a period is added by the command from
a card; it is the site's, so both storylines go to their away lights. People come by all the same: each storyline's own sensor brings its
own day's look up at once, and its own quiet time brings the away lights back, over its own minutes. Somebody on their way out asks for the
away lights with the sensors still seeing them. For ten minutes Cadence is switched off, and Away waits. Periods to come are added, joined
and removed, and the one that runs is ended early. The last begins by itself at midnight, in the very tick that brings the clubhouse's switch
back, with somebody on the jetty and a sensor that then falls silent; a day later it ends by itself.

One passage is marked KNOWN: what Cadence says there is not what it should say, and a later fix will change it."""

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
    """The clubhouse's day: Afternoon, brighter with somebody there, and Evening; nothing in the morning. Its away lights: low by day, a
    little more by night. One day was picked by hand."""
    afternoon = [look("club_in_use", "in_use", "In use", motion=True), look("club_afternoon")]
    settings = Settings(
        site_name="Sailing Club",
        default_template_id="club_day",
        sensor_groups=[SensorGroup(id="clubhouse", name="Clubhouse", entities=[HALL, DOOR])],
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
            ChapterDef(id="evening", name="Evening", fade_minutes=4, variants=[look("club_evening")]),
            ChapterDef(id="away_day", name="Nobody by day", fade_minutes=5, variants=[look("club_away_day")]),
            ChapterDef(id="away_night", name="Nobody by night", fade_minutes=5, variants=[look("club_away_night")]),
        ],
        template=[
            Template(id="club_day", name="Club day", chapters=[place("afternoon", at("12:00")), place("evening", at("18:00"))]),
            Template(id="club_away", name="Club away", chapters=[place("away_day", at("07:00")), place("away_night", at("19:00"))]),
        ],
    )
    by_hand = DayPlan(date="2026-09-23", template_id="club_day").model_dump(mode="json")
    return {**documents, "plan": {"2026-09-23": by_hand}, "settings": {"main": settings.model_dump(mode="json")}}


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
            ChapterDef(id="jetty_dusk", name="Jetty at dusk", fade_minutes=3, variants=[look("jetty_dusk")]),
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
        storyline("jetty", "Jetty", Settings(default_template_id="jetty_all_day"), color="#4f8fb0", order=1),
    ],
}
# How each is set up for Away. The clubhouse's lights go back after half an hour's quiet, and from five after a quarter of an hour's. The
# chapters that take over as a period ends, Evening and Jetty at dusk, have fades of another length: the tape shows whose time it was.
CLUB_AWAY = AwayConfig(
    template_id="club_away",
    sensor="group:clubhouse",
    timeouts=[TimeoutBand(start="08:00", minutes=30), TimeoutBand(start="17:00", minutes=15)],
    fade_back_minutes=10,
)
JETTY_AWAY = AwayConfig(template_id="jetty_away", sensor=JETTY, timeouts=[TimeoutBand(start="00:00", minutes=15)], fade_back_minutes=5)


# ------------------------------------------------------------------------------------- the day and a half


async def save_settings(site: TapedSite, storyline: str = "main", **changed) -> None:
    """A Settings page is saved: it sends every setting back as it had it, but for what was changed."""
    await site.ask("GET", f"/api/settings?storyline={storyline}")
    settings = site.tape[-1][2]["body"]
    await site.ask("PUT", f"/api/settings?storyline={storyline}", json={**settings, **changed})


async def command(site: TapedSite, **data) -> None:
    """Anna presses something on a card."""
    await site.event("cadence_command", {"command": "away", **data}, user=ANNA)


async def script(site: TapedSite) -> None:
    the_building(site.ha)
    await site.begin()
    await site.until("14:05:10")
    site.mark("Away is not set up in either storyline: a period is refused. It is set up on the Settings page, the jetty's first")
    await command(site, days=1)
    await save_settings(site, "jetty", away=JETTY_AWAY.model_dump(mode="json"))
    await save_settings(site, away=CLUB_AWAY.model_dump(mode="json"))
    await site.until("14:11")
    await site.fade_finished("scene.club_afternoon")

    await site.until("14:12:10")
    site.mark("all that Away refuses while no period is on, asked by the route")
    await site.ask("POST", "/api/away/end")
    await site.ask("POST", "/api/away/now")
    for start, end in (("2026-09-25", "2026-09-24"), ("2026-09-01", "2026-09-02"), ("2026-09-25", "2027-09-26"), ("soon", "2026-09-24")):
        await site.ask("POST", "/api/away/periods", json={"start": start, "end": end})
    site.mark("and by the command")
    for asked in ({}, {"days": 0}, {"until": "2026-09-01"}, {"action": "dance"}, {"action": "remove", "period_id": "gone"}):
        await command(site, **asked)

    await site.until("14:20")
    site.mark("Anna adds a period from a card: away until tomorrow")
    await command(site, until="2026-09-23", note="Regatta")
    await site.until("14:31")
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
    site.mark("two days in October are added from a card, by their number")
    await command(site, start="2026-10-05", days=2, note="Painting")
    await site.ask("GET", "/api/away")
    painting = site.tape[-1][2]["body"]["periods"][-1]["id"]

    await site.until("15:00:20")
    site.mark("somebody comes into the clubhouse, for five minutes; Home Assistant takes three seconds to press the keypad scene")
    site.answers("scene.turn_on", after=3)
    await site.state(DOOR, "on")
    await site.until("15:00:21")
    site.mark("a command that comes meanwhile waits for the tick: the days in October are removed")
    await command(site, action="remove", period_id=painting)
    await site.until("15:00:40")
    site.answers("scene.turn_on")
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

    await site.until("17:00:10")
    site.mark("the clubhouse's Cadence is switched off for ten minutes: somebody comes in, and nothing is sent")
    await site.ask("POST", "/api/engine/switch", json={"mode": "off"})
    await site.until("17:05:10")
    await site.state(HALL, "on")
    await site.until("17:07:10")
    await site.ask("POST", "/api/away/now")
    await site.until("17:10:10")
    site.mark("it is switched on again with them there: that is a visit, from now")
    await site.ask("POST", "/api/engine/switch", json={"mode": "on"})
    await site.until("17:12:10")
    await site.state(HALL, "off")
    await site.until("17:38")
    await site.fade_finished("scene.club_away_day")

    await site.until("17:50:10")
    site.mark("people come back from the water: over the jetty and into the clubhouse, where Evening starts with them there")
    await site.state(JETTY, "on")
    await site.until("17:52:10")
    await site.state(HALL, "on")
    await site.until("18:05")
    await site.fade_finished("scene.club_evening")
    await site.until("18:20:10")
    site.mark("somebody presses In use at the keypad: a hold")
    await site.press("scene.club_in_use")
    await site.until("18:30:10")
    site.mark("Anna, on the way out, asks for the away lights now; the sensors still see people")
    site.mark("KNOWN, a later fix will change it: Away ends the hold, and it is said to be released at the chapter change")
    await command(site, action="now")
    await site.until("18:34:10")
    await site.state(HALL, "off")
    await site.until("18:38:10")
    site.mark("the last of them leaves the jetty, after longer than it takes to walk out")
    await site.state(JETTY, "off")
    await site.until("18:41")
    await site.fade_finished("scene.club_away_day")
    await site.until("18:45:10")
    site.mark("the away lights are asked for once more, on the clubhouse's page: only the jetty still has a visit, and its lights go")
    await site.ask("POST", "/api/away/now")
    await site.until("19:06")
    await site.fade_finished("scene.club_away_night")

    await site.until("20:30:10")
    site.mark("they are back a day early: the period is ended on the page")
    await site.ask("POST", "/api/away/end")
    await site.until("20:41")
    await site.fade_finished("scene.club_evening")
    await site.until("20:45:10")
    site.mark("and tomorrow is added after all, which has a template picked by hand")
    await site.ask("POST", "/api/away/periods", json={"start": "2026-09-23", "end": "2026-09-23"})
    await site.ask("GET", "/api/away")

    await site.until("23:50:10")
    site.mark("the clubhouse's Cadence is switched off for the rest of today: until midnight, when the period begins")
    await site.event("cadence_command", {"command": "switch", "mode": "off_today"}, user=ANNA)
    await site.until("23:58:10")
    site.mark("and there is somebody on the jetty")
    await site.state(JETTY, "on")
    await site.until("00:05:10")
    site.mark("whose sensor falls silent for twenty minutes")
    await site.state(JETTY, "unavailable")
    await site.until("00:11")
    await site.fade_finished("scene.club_away_night")
    await site.until("00:25:10")
    await site.state(JETTY, "off")

    await site.until("00:50")
    site.mark("nobody comes all day: until just before midnight there is a tick every ten minutes, not every minute")
    await save_settings(site, tick_seconds=600)
    await site.until("07:06")
    await site.fade_finished("scene.club_away_day")
    await site.until("19:12")
    await site.fade_finished("scene.club_away_night")
    await site.until("23:55")
    await save_settings(site, tick_seconds=60)
    await site.until("23:58")
    site.mark("the period is over with the day")
    await site.until("00:11")
    await site.fade_finished("scene.club_evening")
    await site.until("00:12")


REFUSED = '"body": {"detail": "%s"}, "method": "POST", "path": "/api/away/periods", "status": 400'
EVIDENCE = [
    # Away is refused while neither storyline is set up for it; a Settings page sets each up.
    ("post", '"message": "Away mode is not set up yet (no Away template is chosen). Set it up in Cadence under Settings → Away mode.", "ok": false'),
    ("put", '"away": {"fade_back_minutes": 5.0, "sensor": "binary_sensor.jetty_motion", "template_id": "jetty_away"'),
    ("put", '"away": {"fade_back_minutes": 10.0, "sensor": "group:clubhouse", "template_id": "club_away"'),
    # What it refuses, in its own words, by the route: in the answer, and as what the last command came to.
    ("http", '"message": "Away mode is not on", "ok": false'),
    ("http", REFUSED % "The end date is before the start date"),
    ("http", REFUSED % "That period is already in the past"),
    ("http", REFUSED % "That is too long: a period can be at most 366 days"),
    ("http", REFUSED % "Start and end must be dates, YYYY-MM-DD"),
    ("post", '"message": "Away mode is not on", "ok": false, "user_id": null'),
    # And by the command.
    ("post", '"message": "Away needs an end date: send end, until or days", "ok": false, "user_id": "user_anna"'),
    ("post", '"message": "Days must be 1 or more, not 0", "ok": false, "user_id": "user_anna"'),
    ("post", '"message": "The end date is before the start date", "ok": false, "user_id": "user_anna"'),
    ("post", '"message": "Unknown away action \'dance\'", "ok": false, "user_id": "user_anna"'),
    ("post", '"message": "No such away period", "ok": false, "user_id": "user_anna"'),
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
    # One removed, by the route; asked for one that is gone, the route says so. Another by the command, which waits for the tick under way:
    # it came at 15:00:21, while Home Assistant was slow.
    ("log", "Away period Sep 26 to Sep 28 removed"),
    ("http", '"body": {"detail": "No such away period"}, "method": "DELETE"'),
    ("post", '"at": "2026-09-22T15:00:23-07:00", "command": "away", "message": "Away period Oct 5 to Oct 6 removed", "ok": true'),
    # Away waits while Cadence is off: a visit begins as it is on again, not when somebody came in.
    ("http", '"message": "Already on the away lights", "normal_template": "Club day"'),
    ("put", '"since": "2026-09-22T17:10:10-07:00", "state": "visit"'),
    ("log", "Quiet for 15 min → back to the away lights over 10 min"),
    # "Go to away lights now": over the sensors that still see people, but not for longer than it takes to walk out.
    ("log", "Going to the away lights now, as asked"),
    ("post", '"message": "Going to the away lights over 10 min"'),
    ("put", '"since": "2026-09-22T18:35:10-07:00", "state": "visit"'),
    # KNOWN, a later fix will change it: these words are not Away's, though Away ended the hold.
    ("log", "Manual hold released at chapter change"),
    # Asked in a storyline with no visit it reaches the one that has, in that one's minutes.
    ("http", '"message": "Going to the away lights over 5 min"'),
    # A period ended early, by the route: both storylines go back to their own day.
    ("log", "Away ended early"),
    ("log", "Away ended → 'Evening' · On"),
    # The second storyline follows the first's period, with its own template, its own sensor and its own times.
    ("log", "Away → 'Jetty empty' · On"),
    ("log", "Someone is here (binary_sensor.jetty_motion) → 'Jetty at dusk' · On"),
    ("log", "Quiet for 15 min → back to the away lights over 5 min"),
    ("log", "Away ended → 'Jetty at dusk' · On"),
    # A period for tomorrow begins by itself: later where somebody is, and where Cadence comes back on in the same tick, at once. (Were
    # Away asked before the switch, Evening's look would go out first.)
    ("http", '"message": "Away from Sep 23 to Sep 23. 1 day in it has a hand-picked template or chapters'),
    ("log", "Cadence switched off until 00:00"),
    ("log", "Away → 'Nobody by night' · On"),
    ("log", "Away until Sep 23: someone is here (binary_sensor.jetty_motion); the away lights come up once it has been quiet"),
    ("log", "The Away sensor is back"),
    # And ends by itself at the next midnight: it is taken out of the store (it is the fifth that was made).
    ("delete", '"id": "0000000500", "kind": "away", "there": true'),
    ("put", '"t": "2026-09-24T00:00:00-07:00", "type": "away", "what": "ended"'),
]


async def test_away_is_as_on_0_31(tmp_path, monkeypatch):
    tape = await play("away", script, SETUP, tmp_path=tmp_path, monkeypatch=monkeypatch)
    held("away", tape, EVIDENCE)
