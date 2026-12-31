"""A little theatre and its front steps, two storylines, for an afternoon and an evening in which the add-on is stopped and started
fourteen times: what 0.31.0 did, held to its recording (`tape.py`).

A hold begun at the wall is kept over the first restart, whose first tick comes before Home Assistant has answered, and Resume ends it.
The next two take away what lives in memory alone: a lamp that was to be looked at again, the buttons of the look that is on, and a change
at the wall that was being judged. The fourth comes ten minutes into a slow fade of both storylines: the lamps go on where they were, but
Home Assistant's own fade is nobody's any more, and the music is not taken up again. The fifth finds the theatre switched off, with a
chapter still to pass. The sixth is in the middle of twenty-five minutes without a connection, the seventh just after them, while a look
still waits for its keypad; and the eighth comes as Cadence is about to put back what somebody has changed.

Late in the evening it is about what the first tick after a start goes by, before Home Assistant answers: a chapter that its sensor has
begun, one that was held back and let go, one that began while the add-on was stopped, another template that waits for its next chapter,
and Resume pressed in those few seconds. The last restart shows a fault of 0.31.0, kept here as it was (the script says `FAULT`, for
whoever mends it): that tick does not know the doors yet, takes them for closed, and lets go of the chapter they hold back."""

import json
from datetime import datetime, timedelta

from cadence.models import ChapterDef, ChapterHold, ChapterMusic, ChapterStart, LampGroup, MusicAction, Settings, Template

from .tape import TapedHA, TapedSite, held, play
from .tape_sites import ZONE, at, lamp_scene, look, place, scene, stored, storyline, together

FOYER = "media_player.foyer"
BOX_OFFICE, TREADS, DOOR = "light.box_office_lamp", "light.tread_lights", "light.door_lamp"
STAGE, STALLS, CANOPY = "light.stage", "light.stalls", "light.canopy"
AUDITORIUM = "binary_sensor.auditorium_doors"
STAGE_BUTTONS = {"rehearsal": 60, "cleaning": 100, "doors": 80, "curtain_up": 10, "interval": 50}  # each with the level of its lights
MAY = "user_may"  # the stage manager
FAULT = "a fault of 0.31.0: "

# ------------------------------------------------------------------------------------- the site


def the_building(ha: TapedHA) -> None:
    """A keypad on the stage and one at the front doors; a lamp in the box office, a player in the foyer, and a contact on the doors
    between them; on the steps the lights in the treads, and a lamp at the door that whoever locks up can turn down."""
    for button, percent in STAGE_BUTTONS.items():
        ha.button(f"scene.stage_{button}", f"switch.stage_{button}_led", [STAGE, STALLS], percent, keypad="stage")
    for button, percent in {"day": 10, "dusk": 70, "late": 30}.items():
        ha.button(f"scene.steps_{button}", f"switch.steps_{button}_led", [CANOPY], percent, keypad="steps")
    for lamp in (BOX_OFFICE, TREADS, DOOR):
        ha.lamp(lamp, friendly_name=lamp)
    ha.player(FOYER, volume=0.1)
    ha.set(AUDITORIUM, "off", _age_s=7200, device_class="door")
    ha.set("person.may", "home", user_id=MAY, friendly_name="May")


def the_theatre() -> dict:
    """The theatre's day: Rehearsal; Doors, over half an hour, with the volume in the foyer over twenty minutes and a playlist after a
    quarter of an hour; Curtain up, at once, which puts its lights back; Interval, when the doors to the foyer open, and for as long as
    they stay open; Second half, with the look of the first; and Clearing up, with that of the rehearsal. Another template has a talk
    after the show, which goes on while the doors are open, and Locking up. No chapter has the look for cleaning, which is on the keypad."""
    doors_open = ChapterStart(kind="sensor", entity_id=AUDITORIUM, earliest="21:30", latest="22:00")
    talk_after = [
        place("curtain_up", at("19:30")),
        place("talk", at("22:20"), hold=ChapterHold(entity_id=AUDITORIUM, latest="23:30")),
        place("locking_up", at("22:30")),
    ]
    doors = ChapterMusic(
        setup=[MusicAction(kind="volume_fade", entity_id=FOYER, volume=0.3, minutes=20)],
        plays=[MusicAction(kind="play_playlist", entity_id=FOYER, label="Overtures", media_content_id="overtures", delay_seconds=900)],
    )
    settings = Settings(site_name="Little Theatre", default_template_id="theatre_day", resend_after_minutes=10, tick_seconds=60)
    documents = stored(
        lamp_group=[LampGroup(id="theatre_lamps", name="Theatre lamps", entities=[BOX_OFFICE])],
        lamp_scene=[
            lamp_scene("rehearsal", "Rehearsal lamp", 4000, **{BOX_OFFICE: 20}),
            lamp_scene("doors", "Doors lamp", 3000, **{BOX_OFFICE: 80}),
            lamp_scene("curtain_up", "Curtain up lamp", 2700, **{BOX_OFFICE: 10}),
            lamp_scene("interval", "Interval lamp", 3000, **{BOX_OFFICE: 60}),
        ],
        scene=[
            scene("rehearsal", "Rehearsal look", button="stage_rehearsal"),
            scene("doors", "Doors look", button="stage_doors"),
            scene("curtain_up", "Curtain up look", button="stage_curtain_up"),
            scene("interval", "Interval look", button="stage_interval"),
            scene("cleaning", "Cleaning look", button="stage_cleaning", lamps=False),
        ],
        chapter=[
            ChapterDef(id="rehearsal", name="Rehearsal", variants=[look("rehearsal")]),
            ChapterDef(id="doors", name="Doors", fade_minutes=30, variants=[look("doors")], music=doors),
            ChapterDef(id="curtain_up", name="Curtain up", variants=[look("curtain_up")], on_hand_change="put_back"),
            ChapterDef(id="interval", name="Interval", fade_minutes=5, variants=[look("interval")]),
            ChapterDef(id="second_half", name="Second half", variants=[look("curtain_up")]),
            ChapterDef(id="clearing_up", name="Clearing up", variants=[look("rehearsal")]),
            ChapterDef(id="talk", name="Talk", variants=[look("interval")]),
            ChapterDef(id="locking_up", name="Locking up", variants=[look("doors")]),
        ],
        template=[
            Template(
                id="theatre_day",
                name="Theatre day",
                chapters=[
                    place("rehearsal", at("14:00")),
                    place("doors", at("18:00")),
                    place("curtain_up", at("19:30")),
                    place("interval", doors_open, hold=ChapterHold(entity_id=AUDITORIUM, latest="22:00")),
                    place("second_half", at("21:50")),
                    place("clearing_up", at("22:05")),
                ],
            ),
            Template(id="talk_after", name="Talk after the show", chapters=talk_after),
        ],
    )
    return {**documents, "settings": {"main": settings.model_dump(mode="json")}}


def the_steps() -> dict:
    """The steps': by day, Dusk over half an hour, and Late over an hour. The lamp at the door is left alone once somebody has changed it."""
    levels = {"steps_day": (0, 0), "steps_dusk": (60, 50), "steps_late": (20, 30)}
    names = {"steps_day": "Look by day", "steps_dusk": "Dusk look", "steps_late": "Late look"}
    return stored(
        "steps",
        lamp_group=[
            LampGroup(id="step_lamps", name="Step lamps", entities=[TREADS]),
            LampGroup(id="door_lamps", name="Door lamps", entities=[DOOR], leave_alone=True),
        ],
        lamp_scene=[lamp_scene(id_, names[id_], 2700, **{TREADS: treads, DOOR: door}) for id_, (treads, door) in levels.items()],
        scene=[scene(id_, name, button=id_) for id_, name in names.items()],
        chapter=[
            ChapterDef(id="steps_day", name="Steps by day", variants=[look("steps_day")]),
            ChapterDef(id="steps_dusk", name="Dusk", fade_minutes=30, variants=[look("steps_dusk")]),
            ChapterDef(id="steps_late", name="Late", fade_minutes=60, variants=[look("steps_late")]),
        ],
        template=[
            Template(
                id="steps_all_day",
                name="Steps",
                chapters=[place("steps_day", at("08:00")), place("steps_dusk", at("18:00")), place("steps_late", at("20:20"))],
            )
        ],
    )


SETUP = {
    "start": datetime(2026, 9, 22, 15, 0, tzinfo=ZONE),
    "documents": together(the_theatre(), the_steps()),
    "storylines": [
        storyline(
            "steps",
            "Front steps",
            Settings(default_template_id="steps_all_day", resend_after_minutes=10, resend_left_alone=True),
            color="#b0894f",
            order=1,
        ),
    ],
}


# ------------------------------------------------------------------------------------- the afternoon and the evening


async def resume(site: TapedSite) -> None:
    await site.event("cadence_command", {"command": "resume"}, user=MAY)


async def restart_at(site: TapedSite, hhmmss: str) -> None:
    """The add-on is started again at that time. Its first tick comes at once, and Home Assistant answers six seconds later."""
    await site.until(hhmmss)
    await site.restart()
    await answers_after(site, 6)


async def answers_after(site: TapedSite, seconds: int) -> None:
    await site.until(f"{site.clock.now() + timedelta(seconds=seconds):%H:%M:%S}")
    await site.connection(True)


async def script(site: TapedSite) -> None:
    the_building(site.ha)
    await site.begin()

    await site.until("15:20")
    site.mark("somebody presses Cleaning on the stage: a hold")
    await site.press("scene.stage_cleaning")
    await site.until("15:30")
    site.mark("and turns up the lamp in the box office")
    await site.state(BOX_OFFICE, "on", brightness=255)
    await site.until("15:50:10")
    site.mark("Doors is pressed: the hold stays as it was, and a tick is woken; twenty seconds later the add-on is started again")
    await site.press("scene.stage_doors")
    await restart_at(site, "15:50:30")

    await site.until("16:30:28")
    site.mark("May resumes from a card; the lamp in the box office does nothing it is sent, and Cadence is to look at it three seconds later")
    site.deaf(BOX_OFFICE)
    await resume(site)
    await site.until("16:30:30")
    site.mark("the add-on is stopped for forty seconds; meanwhile the lamp at the door is turned up")
    await site.stop_addon()
    site.deaf(BOX_OFFICE, False)
    await site.until("16:30:50")
    await site.state(DOOR, "on", brightness=204, color_mode="color_temp", color_temp_kelvin=2700)
    await site.until("16:31:10")
    await site.start_addon()
    await answers_after(site, 6)
    await site.until("16:31:21")
    site.mark("five seconds after the connection somebody presses Late at the front doors")
    await site.press("scene.steps_late")
    await site.until("16:35")
    await site.ask("GET", "/api/lamps/live")
    await site.until("16:40")
    site.mark("the lights over the stalls are switched off at the wall, and the light of Rehearsal's button goes out")
    await site.state(STALLS, "off")
    await site.state("switch.stage_rehearsal_led", "off")
    await site.until("16:45")
    await resume(site)

    await site.until("16:50")
    site.mark("Cleaning is pressed once more, and a second later, before Cadence has said whose doing it was, the add-on is started again")
    await site.press("scene.stage_cleaning")
    await restart_at(site, "16:50:01")

    await site.until("18:02")
    site.mark("the lights have left the levels of Cleaning and of Late, and the light of each button goes out")
    await site.state("switch.stage_cleaning_led", "off")
    await site.state("switch.steps_late_led", "off")
    await site.until("18:10")
    site.mark("ten minutes into the slow fades, Home Assistant's have brought the lights a third of the way")
    await site.fade_goes_on("scene.stage_doors", 0.3)
    await site.fade_goes_on("scene.steps_dusk", 0.3)
    site.mark("the add-on is started again; those fades go on without it")
    await restart_at(site, "18:10:20")
    await site.until("18:10:50")
    await site.fade_goes_on("scene.stage_doors", 0.1)
    await site.until("18:10:52")
    site.mark("somebody presses Cleaning, two seconds after a step of the fade that Cadence no longer knows as its own")
    await site.press("scene.stage_cleaning")
    await site.until("18:30")
    await site.fade_finished("scene.steps_dusk")
    await site.until("18:35")
    await resume(site)

    await site.until("19:00")
    site.mark("the theatre is switched off for the rest of today; the add-on is started again, and Curtain up passes")
    await site.ask("POST", "/api/engine/switch", json={"mode": "off_today"})
    await restart_at(site, "19:20:30")
    await site.until("19:45")
    site.mark("May switches it on")
    await site.event("cadence_command", {"command": "switch", "mode": "on"}, user=MAY)

    await site.until("20:30")
    site.mark("the connection is lost, ten minutes into Late on the steps; the add-on is stopped for a minute meanwhile")
    await site.connection(False)
    await site.until("20:40:30")
    await site.stop_addon()
    await site.until("20:41:30")
    await site.start_addon()
    await site.until("20:55")
    site.mark("it is back; Home Assistant has started again, and knows nothing yet of the keypad on the stage")
    for button in STAGE_BUTTONS:
        await site.state(f"switch.stage_{button}_led", "unavailable")
    await site.connection(True)
    site.mark("the add-on is started again while the theatre's look still waits for its keypad")
    await restart_at(site, "20:55:20")
    await site.until("20:55:40")
    for button in STAGE_BUTTONS:
        await site.state(f"switch.stage_{button}_led", "on" if button == "curtain_up" else "off")
    await site.until("21:00")
    await site.ask("GET", "/api/lamps/live?storyline=steps")
    await site.until("21:20")
    await site.fade_finished("scene.steps_late")

    await site.until("21:25")
    site.mark("the stalls are switched off at the wall, then the lamp in the box office; the add-on is started again before it has put them back")
    await site.state(STALLS, "off")
    await site.state("switch.stage_curtain_up_led", "off")
    await site.until("21:25:05")
    await site.state(BOX_OFFICE, "off")
    await restart_at(site, "21:25:06")

    await site.until("21:35")
    site.mark("the doors to the foyer are opened: Interval begins, over five minutes")
    await site.state(AUDITORIUM, "on")
    await site.until("21:37:34")
    site.mark("the connection is lost for two seconds, with no restart, between two steps of the lamp's fade: the step is sent again")
    site.mark("the keypad's fade is nobody's from here on, and its end presses no button")
    await site.connection(False)
    await answers_after(site, 2)
    await site.until("21:40")
    await site.fade_finished("scene.stage_interval")
    site.mark("the add-on is started again: Interval has begun, and has begun when it did")
    await restart_at(site, "21:43:30")
    await site.until("21:56")
    site.mark("Second half was due six minutes ago, and the open doors held it back. They are closed; then the add-on is started again")
    await site.state(AUDITORIUM, "off")
    await restart_at(site, "21:58:30")

    await site.until("22:04:30")
    site.mark("the add-on is stopped for two minutes, in which Clearing up begins")
    await site.stop_addon()
    await site.until("22:06:30")
    await site.start_addon()
    await answers_after(site, 10)

    await site.until("22:10")
    site.mark("May asks for the talk after the show, from its next chapter; the add-on is started again before that has come")
    await site.event("cadence_command", {"command": "template", "template_id": "talk_after", "when": "next_chapter"}, user=MAY)
    await restart_at(site, "22:12:30")
    await site.until("22:14")
    site.mark("the stalls are switched off at the wall, and the light of the button goes out: nobody watches the look that is on")
    await site.state(STALLS, "off")
    await site.state("switch.stage_rehearsal_led", "off")

    await site.until("22:25")
    site.mark("Cleaning is pressed: a hold. The add-on is started again, and Resume is pressed on the page before Home Assistant answers")
    await site.press("scene.stage_cleaning")
    await site.until("22:26:30")
    await site.restart()
    await site.until("22:26:33")
    await site.ask("POST", "/api/engine/hold/release")
    await answers_after(site, 3)

    await site.until("22:28")
    site.mark(FAULT + "the doors are opened, and hold Locking up back; the add-on is started again, and it comes on, with the doors still open")
    await site.state(AUDITORIUM, "on")
    await restart_at(site, "22:32:30")
    await site.until("22:34")


def first_tick(now: str, name: str, start: str) -> tuple[str, str]:
    """The status of the tick at the very second of a start: which chapter comes next, so that the one before it is the one running.
    (No other tick falls on these seconds.)"""
    to_come = {"at": f"2026-09-{start}-07:00", "id": name.lower().replace(" ", "_"), "kind": "clock", "name": name, "pending_condition": False}
    return ("page", f'"next_chapter": {json.dumps(to_come)}, "now": "2026-09-22T{now}-07:00"')


def applied(chapter: str, hhmmss: str) -> tuple[str, str]:
    """The record of the look that is on: this chapter's, sent at that very time."""
    return ("put", f'"applied": {{"at": "2026-09-22T{hhmmss}-07:00", "chapter_id": "{chapter}"')


def in_turn(*events: str) -> tuple[str, str]:
    """Entries of the day's journal, one right after the other: nothing else was noted between them."""
    return ("put", "}, ".join(events))


def noted(hhmmss: str) -> str:
    """What the journal says at the connection after a start: how the lights are, and nothing else."""
    return f'{{"band": "lit", "t": "2026-09-22T{hhmmss}-07:00", "type": "state"'


PRESSED = "light.stage and light.stalls changed at a wall control"
HELD = f'"hand_change": {{"at": "2026-09-22T15:20:00-07:00", "outcome": "hold", "text": "{PRESSED}"}}, "hold": {{"active": true'
EVIDENCE = [
    # A hold begun at the wall; a restart half an hour later, whose first tick comes before Home Assistant has answered; the hold is
    # kept, and it is what Resume ends.
    ("log", f"{PRESSED}: holding until 18:00"),
    ("page", f'"ha_connected": false, {HELD}'),
    ("put", '{"band": "hold", "t": "2026-09-22T15:50:36-07:00", "type": "state"}'),
    ("put", '"t": "2026-09-22T16:30:28-07:00", "type": "hold_released", "why": "resume"}'),
    ("log", "Resumed: back to 'Rehearsal' · On"),
    # As it stops, the add-on writes when it was last there: the tick that the press woke, twenty seconds before (no tick wrote that).
    ("put", '{"body": {"at": "2026-09-22T22:50:10+00:00"}, "id": "alive", "kind": "runtime"}'),
    # What a restart loses. The lamp that was to be looked at again is as it was; a change just after the connection is nobody's; a
    # change that was being judged is a hold with no more said of it; and the steps of Cadence's own fade are taken for somebody's.
    ("http", '"level": {"brightness": 100, "colour": {"hs": null, "kelvin": 4000}}, "min_percent": 1, "name": "light.box_office_lamp"'),
    ("log", "The lights of Look by day were changed by hand: holding until 18:00"),
    ("log", "The lights of Rehearsal look were changed by hand: holding until 18:00"),
    ("log", "light.stage and light.stalls changed from Home Assistant: holding until 19:30"),
    # And what it takes up again: the buttons of the look that is on, so that a light switched off is noticed; and a lamp that was
    # changed while the add-on was stopped.
    ("py", "watching the keypad LEDs of the look that is on: ['switch.stage_rehearsal_led']"),
    ("log", "light.stalls switched off at a wall control: holding until 18:00"),
    ("log", "light.door_lamp was found changed after Cadence was away: left alone until the night ends"),
    # What was changed by hand, and was to be put back once the lights were still, is not: that is said as the add-on stops.
    ("log", "light.stalls switched off at a wall control: not put back, Cadence stopped"),
    ("log", "box office lamp was changed by hand: not put back, Cadence stopped"),
    # A restart with slow fades under way: the lamp goes on from its place on the line at the very second of the connection (at no other
    # second is it 3656 K); the volume stops where it is.
    ("call", '"brightness_pct": 41, "color_temp_kelvin": 3656'),
    ("log", "fade cancelled media_player.foyer"),
    # A restart while the theatre is switched off, which it still is; a chapter that starts then sends nothing until somebody switches
    # it on.
    ("page", '"now": "2026-09-22T19:20:30-07:00", "occupied": true, "occupied_reason": "template", "paused": {"since": "2026-09-22T19:00:00-07:00"'),
    ("put", '"id": "curtain_up", "name": "Curtain up", "t": "2026-09-22T19:30:36-07:00", "type": "chapter"'),
    applied("curtain_up", "19:45:00"),
    # The connection is lost, and the add-on started again before it is back: both looks are sent again, the theatre's once its keypad is
    # known, forty seconds later, though the add-on was started once more meanwhile, and the one on the steps over what is left of its
    # fade; and since the add-on itself was stopped for a minute only, the lamp at the door is left alone all the same.
    ("log", "Lost connection to Home Assistant"),
    ("put", '{"at": "2026-09-23T03:30:00+00:00", "up": "2026-09-23T03:41:30+00:00"}'),
    ("log", "Back after 25 minutes: 'Curtain up' · On"),
    applied("curtain_up", "20:55:40"),
    ("log", "Back after 25 minutes: 'Late' · On"),
    ("call", '{"duration": 1500, "scene": "scene.steps_late"}'),
    ("http", '"left_alone": true, "level": {"brightness": 80, "colour": {"hs": null, "kelvin": 2700}}, "min_percent": 1, "name": "light.door_lamp"'),
    # A chapter that its sensor has begun is still that chapter at the first tick after a restart, and does not begin again with the
    # connection: the journal has one beginning, the restart, and then the end of its hold.
    ("log", "'Interval' triggered by binary_sensor.auditorium_doors → on"),
    first_tick("21:43:30", "Second half", "22T21:50:00"),
    in_turn(
        '"name": "Interval", "t": "2026-09-22T21:35:00-07:00", "type": "chapter"',
        noted("21:43:36"),
        '{"band": "lit", "name": "Interval", "t": "2026-09-22T21:56:00-07:00", "type": "chapter_hold_released"',
    ),
    # So is one that was held back by the open doors, and let go as they were closed: the time of that is still kept at the last restart.
    ("page", '"chapter_hold": {"chapter": "Interval", "chapter_id": "interval", "entity_id": "binary_sensor.auditorium_doors"'),
    ("log", "'Interval' hold released (binary_sensor.auditorium_doors off)"),
    first_tick("21:58:30", "Clearing up", "22T22:05:00"),
    ("put", '"released": {"2026-09-22|interval": "2026-09-22T21:56:00-07:00", "2026-09-22|talk": "2026-09-22T22:32:30-07:00"}'),
    # A chapter begun while the add-on was stopped: the first tick knows of it and sends nothing; its look goes out with the connection.
    first_tick("22:06:30", "Rehearsal", "23T14:00:00"),
    applied("clearing_up", "22:06:40"),
    # A template chosen from the next chapter still waits for it after a restart, and it comes. The look that is on until then is not
    # watched: between the restart and that chapter the journal has nothing of the stalls that were switched off.
    ("log", "2026-09-22 switched to 'Talk after the show' from Home Assistant"),
    first_tick("22:12:30", "Talk", "22T22:20:00"),
    in_turn(noted("22:12:36"), '{"band": "lit", "id": "talk", "name": "Talk", "t": "2026-09-22T22:20:00-07:00", "type": "chapter"'),
    applied("talk", "22:20:00"),
    # Resume before Home Assistant has answered: the hold ends there and then, the look comes with the connection.
    ("log", "Manual hold released from the panel"),
    ("log", "Resumed: back to 'Talk' · On"),
    applied("talk", "22:26:36"),
    # The fault: a chapter held back by open doors is let go by a restart.
    ("log", "'Talk' hold released (binary_sensor.auditorium_doors None)"),
    applied("locking_up", "22:32:36"),
]


async def test_restarts_are_as_on_0_31(tmp_path, monkeypatch):
    tape = await play("restarts", script, SETUP, tmp_path=tmp_path, monkeypatch=monkeypatch)
    held("restarts", tape, EVIDENCE)
