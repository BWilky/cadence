"""A library and its courtyard, two storylines, over a night, with the dry runs and the switch: what 0.31.0 did, held to its recording
(`tape.py`).

The courtyard is still being tried: it has a dry run of its own, in which somebody presses a button at the wall, and which then ends; put
in it once more, it keeps the hold that began while it was live. The whole site is put in a dry run over a chapter's start, and taken out
of it. The library's Cadence is switched off in the middle of a fade and on again after the next chapter has come, while the courtyard
goes on. Under a hold it is switched off again, then for the rest of the day; tomorrow's template is changed meanwhile, and it comes back
by itself with the first chapter of that one. The courtyard, whose day has no chapter in the morning, comes back as the day ends.

One passage is marked KNOWN: what Cadence does there is not what it should do, and a later fix will change it."""

from datetime import datetime

from cadence.models import ChapterDef, ChapterMusic, LampGroup, MusicAction, Settings, Template

from .tape import TapedHA, TapedSite, held, play
from .tape_sites import ZONE, at, lamp_scene, look, place, scene, stored, storyline, together

COURTYARD = "binary_sensor.courtyard_motion"
PLAYER = "media_player.reading_room"
BEN = "user_ben"

# ------------------------------------------------------------------------------------- the site


def the_building(ha: TapedHA) -> None:
    """A keypad, a lamp and a player in the reading room; in the courtyard a keypad of its own, a lamp and a motion sensor."""
    for button, percent in {"morning": 30, "daytime": 50, "reading": 60, "dusk": 80, "evening": 70, "late": 10}.items():
        ha.button(f"scene.library_{button}", f"switch.library_{button}_led", ["light.reading_room", "light.shelves"], percent, "library")
    for button, percent in {"open": 40, "in_use": 80, "evening": 60, "late": 15}.items():
        ha.button(f"scene.courtyard_{button}", f"switch.courtyard_{button}_led", ["light.courtyard_wall"], percent, "courtyard")
    for lamp in ("light.desk_lamp", "light.bench_lamp"):
        ha.lamp(lamp, friendly_name=lamp)
    ha.player(PLAYER)
    ha.set(COURTYARD, "off", _age_s=7200, device_class="motion")
    ha.set("person.ben", "home", user_id=BEN, friendly_name="Ben")


def the_library() -> dict:
    """The library's day, by the clock: its first chapter is Morning, at half past six, and on an early day at five. Dusk has a slow fade,
    a playlist that waits five minutes and a volume that rises over ten; Evening a playlist of its own."""
    quiet_music = MusicAction(kind="play_playlist", entity_id=PLAYER, media_content_id="playlist:dusk", delay_seconds=300)
    rising = MusicAction(kind="volume_fade", entity_id=PLAYER, volume=0.3, minutes=10, from_zero=True)
    evening_music = MusicAction(kind="play_playlist", entity_id=PLAYER, media_content_id="playlist:evening")
    chapters = [
        ChapterDef(id="morning", name="Morning", fade_minutes=10, variants=[look("library_morning")]),
        ChapterDef(id="daytime", name="Daytime", variants=[look("library_daytime")]),
        ChapterDef(id="reading", name="Reading hour", variants=[look("library_reading")]),
        ChapterDef(
            id="dusk",
            name="Dusk",
            fade_minutes=10,
            variants=[look("library_dusk")],
            music=ChapterMusic(plays=[quiet_music], setup=[rising]),
        ),
        ChapterDef(id="evening", name="Evening", fade_minutes=10, variants=[look("library_evening")], music=ChapterMusic(plays=[evening_music])),
        ChapterDef(id="late", name="Late", fade_minutes=5, variants=[look("library_late")]),
    ]
    starts = {"morning": "06:30", "daytime": "12:00", "reading": "20:00", "dusk": "20:30", "evening": "21:30", "late": "22:30"}
    levels = {"morning": 40, "daytime": 0, "reading": 20, "dusk": 60, "evening": 80, "late": 5}
    settings = Settings(site_name="Library", default_template_id="library_day", tick_seconds=60)
    documents = stored(
        lamp_group=[LampGroup(id="desk", name="Desk", entities=["light.desk_lamp"])],
        lamp_scene=[lamp_scene(f"library_{name}", f"Desk, {name}", 3000, light__desk_lamp=level) for name, level in levels.items()],
        scene=[scene(f"library_{name}", name, button=f"library_{name}") for name in levels],
        chapter=chapters,
        template=[
            Template(id="library_day", name="Library day", chapters=[place(name, at(start)) for name, start in starts.items()]),
            Template(id="early_day", name="Early day", chapters=[place("morning", at("05:00")), place("daytime", at("12:00"))]),
        ],
    )
    return {**documents, "settings": {"main": settings.model_dump(mode="json")}}


def the_courtyard() -> dict:
    """The courtyard's day: Open from noon, brighter with somebody there; Courtyard reading, the same looks; and its evening and night,
    until the next noon."""
    looks = [look("courtyard_in_use", "in_use", "In use", motion=True), look("courtyard_open")]
    day = [
        place("courtyard_open", at("12:00")),
        place("courtyard_reading", at("20:00")),
        place("courtyard_evening", at("21:00")),
        place("courtyard_late", at("23:00")),
    ]
    more = {"motion_entity": COURTYARD, "motion_hold_minutes": 5}
    levels = {"open": 0, "in_use": 60, "evening": 50, "late": 10}
    return stored(
        "courtyard",
        lamp_group=[LampGroup(id="bench", name="Bench", entities=["light.bench_lamp"])],
        lamp_scene=[lamp_scene(f"courtyard_{name}", f"Bench, {name}", 2700, light__bench_lamp=level) for name, level in levels.items()],
        scene=[scene(f"courtyard_{name}", name, button=f"courtyard_{name}") for name in levels],
        chapter=[
            ChapterDef(id="courtyard_open", name="Open", variants=looks, **more),
            ChapterDef(id="courtyard_reading", name="Courtyard reading", variants=looks, **more),
            ChapterDef(id="courtyard_evening", name="Courtyard evening", fade_minutes=5, variants=[look("courtyard_evening")]),
            ChapterDef(id="courtyard_late", name="Courtyard late", fade_minutes=5, variants=[look("courtyard_late")]),
        ],
        template=[Template(id="courtyard_day", name="Courtyard day", chapters=day)],
    )


SETUP = {
    "start": datetime(2026, 9, 22, 19, 30, tzinfo=ZONE),
    "documents": together(the_library(), the_courtyard()),
    "storylines": [
        storyline("courtyard", "Courtyard", Settings(default_template_id="courtyard_day"), color="#a08a5b", order=1, dry_run=True),
    ],
}


# ------------------------------------------------------------------------------------- the evening and the night


async def whole_site_dry_run(site: TapedSite, on: bool) -> None:
    """The site's dry run is switched on the Settings page, which sends every setting back as it had it."""
    await site.ask("GET", "/api/settings")
    settings = site.tape[-1][2]["body"]
    await site.ask("PUT", "/api/settings", json={**settings, "dry_run": on})


async def switch(site: TapedSite, mode: str, storyline: str | None = None) -> None:
    """Ben uses the switch on a card."""
    whose = {"storyline": storyline} if storyline else {}
    await site.event("cadence_command", {"command": "switch", "mode": mode, **whose}, user=BEN)


async def script(site: TapedSite) -> None:
    the_building(site.ha)
    await site.begin()
    await site.until("19:35:20")
    site.mark("somebody presses Evening at the courtyard's keypad: a hold, in the courtyard's own dry run")
    await site.press("scene.courtyard_evening")
    await site.until("19:37:20")
    site.mark("somebody walks through the courtyard; the hold keeps the look for that out")
    await site.state(COURTYARD, "on")
    await site.until("19:40:20")
    site.mark("the courtyard goes live: its own dry run ends, and the hold with it")
    await site.ask("PUT", "/api/storylines/courtyard", json={"dry_run": False})
    await site.ask("GET", "/api/storylines")
    await site.until("19:42:20")
    site.mark("and leaves: the first look the courtyard really sends")
    await site.state(COURTYARD, "off")
    await site.until("19:48:20")
    site.mark("somebody presses Late at the courtyard's keypad: a hold, and nothing of a dry run's. It outlasts one")
    await site.press("scene.courtyard_late")
    await site.until("19:49:20")
    await site.ask("PUT", "/api/storylines/courtyard", json={"dry_run": True})
    await site.until("19:50:20")
    await site.ask("PUT", "/api/storylines/courtyard", json={"dry_run": False})

    await site.until("19:52:20")
    site.mark("the whole site is put in a dry run, over the start of a chapter in each storyline")
    await whole_site_dry_run(site, True)
    await site.until("20:05:20")
    await site.state(COURTYARD, "on")
    await site.until("20:12:20")
    site.mark("and taken out of it")
    await whole_site_dry_run(site, False)
    await site.until("20:15:20")
    site.mark("somebody presses Reading at the library's keypad, the look the dry run only said")
    site.mark("KNOWN, a later fix will change it: the press is taken as Cadence's own, and no hold begins")
    await site.press("scene.library_reading")
    await site.state(COURTYARD, "off")

    await site.until("20:34:20")
    site.mark("the library's Cadence is switched off, in the middle of Dusk's fade")
    await site.fade_goes_on("scene.library_dusk", 0.4)
    await site.ask("POST", "/api/engine/switch", json={"mode": "off"})
    await site.until("21:06")
    await site.fade_finished("scene.courtyard_evening")
    await site.until("21:35:20")
    site.mark("somebody presses Late at the library's keypad while it is off: no hold")
    await site.press("scene.library_late")
    await site.until("21:40:20")
    site.mark("and it is switched on again: Evening began while it was off")
    await site.ask("POST", "/api/engine/switch", json={"mode": "on"})

    await site.until("21:50:20")
    site.mark("somebody presses Late once more: a hold, until Late comes")
    await site.press("scene.library_late")
    await site.until("21:58:20")
    site.mark("the library's Cadence is switched off, and then, by Ben, for the rest of today")
    await site.ask("POST", "/api/engine/switch", json={"mode": "off"})
    await site.until("22:00:20")
    await switch(site, "off_today")
    await site.until("22:10:20")
    site.mark("tomorrow is made an early day: the library is back on at five then, not at half past six")
    await site.ask("POST", "/api/plans/2026-09-23/template", json={"template_id": "early_day"})
    await site.until("22:29")
    site.mark("Late comes while it is off, and ends the hold")
    await site.until("23:06")
    await site.fade_finished("scene.courtyard_late")
    await site.until("23:10:20")
    site.mark("Ben switches the courtyard's off as well: it has no chapter in the morning, so that is until midnight")
    await switch(site, "off_today", "courtyard")
    await site.until("23:20")  # (on the minute, and so are the ticks from here on: both switches are back on at the very time they say)
    site.mark("somebody presses Open at the courtyard's keypad; the look comes back at midnight")
    await site.press("scene.courtyard_open")
    await site.until("05:11")
    await site.fade_finished("scene.library_morning")
    await site.until("05:12")


EVIDENCE = [
    # The second storyline's own dry run ends, and with it the hold that somebody's press began in it. The look that changed under that
    # hold is the dry run's last; nothing is sent then, and the next look is.
    ("put", '"dry_hold": "2026-09-22T19:35:20-07:00"'),
    ("log", "light.courtyard_wall switched on at a wall control: holding until 20:00"),
    ("log", "Manual hold released: it began in the dry run, which is over"),
    ("log", "Variant change → 'Open' · In use"),
    ("log", ": dry run off"),
    ("call", '"target": {"entity_id": "scene.courtyard_open"}'),
    # A hold that began while it was live outlasts a dry run: it ends with its chapter.
    ("log", "light.courtyard_wall changed at a wall control: holding until 20:00"),
    ("log", ": dry run on"),
    ("put", '"t": "2026-09-22T20:00:20-07:00", "type": "hold_released", "why": "chapter"'),
    # The site's dry run, on and off on the Settings page: the library's chapter comes on and sends nothing; the next one does.
    ("put", '"dry_run": true, "hold_mode"'),
    ("log", "DRY RUN — would call scene.turn_on {'entity_id': 'scene.library_reading'}"),
    ("log", "DRY RUN — would call scene.turn_on {'entity_id': 'scene.courtyard_in_use'}"),
    ("call", '"data": {"duration": 600, "scene": "scene.library_dusk"}'),
    # KNOWN, a later fix will change it: a press at the wall that is taken as Cadence's own.
    ("log", "switch.library_reading_led now on as expected"),
    # The switch, off and on by the route. Off stops what is under way: the fade of the lights, and the volume's.
    ("http", '"message": "Cadence is off for Library"'),
    ("call", '"service": "lutron_scene_fade.stop"'),
    ("log", "fade cancelled media_player.reading_room"),
    ("http", '"message": "Cadence is on for Library"'),
    # A chapter passes while it is off, and is remembered: it comes on as Cadence does, with its music.
    ("put", '"band": "off", "id": "evening", "name": "Evening", "t": "2026-09-22T21:30:00-07:00"'),
    ("log", "Entering 'Evening' · On"),
    ("call", '"media_content_id": "playlist:evening"'),
    # A hold, and Cadence switched off under it: the next chapter ends the hold all the same.
    ("log", "light.reading_room and light.shelves changed at a wall control: holding until 22:30"),
    ("put", '"t": "2026-09-22T22:30:20-07:00", "type": "hold_released", "why": "chapter"'),
    ("put", '"band": "off", "id": "late", "name": "Late"'),
    # Off for the rest of today by the event, counted from then though it was off already; and until when is judged anew once tomorrow has
    # another template. The courtyard goes on meanwhile.
    ("post", '"message": "Cadence is off for Library until 06:30"'),
    ("put", '"pause": {"since": "2026-09-22T22:00:20-07:00", "today": true}'),
    ("post", '"paused": {"since": "2026-09-22T22:00:20-07:00", "until": "2026-09-23T05:00:00-07:00"}'),
    ("log", "Entering 'Courtyard late' · On"),
    # Back by itself at the next morning's first fixed chapter.
    ("put", '"off": false, "t": "2026-09-23T05:00:00-07:00", "type": "pause"'),
    ("log", "Entering 'Morning' · On"),
    # The second storyline has a switch of its own. With no such chapter it is back as the day ends, and so is its look.
    ("post", '"message": "Cadence is off for Courtyard until 00:00"'),
    ("log", "Resumed: back to 'Courtyard late' · On"),
]


async def test_dry_run_and_switch_is_as_on_0_31(tmp_path, monkeypatch):
    tape = await play("dry_run_and_switch", script, SETUP, tmp_path=tmp_path, monkeypatch=monkeypatch)
    held("dry_run_and_switch", tape, EVIDENCE)
