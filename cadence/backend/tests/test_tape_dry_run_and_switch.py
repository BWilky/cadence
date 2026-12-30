"""A library and its courtyard, two storylines, from an afternoon to the next morning, with the dry runs and the switch: what 0.31.0 did,
held to its recording (`tape.py`).

The courtyard is still being tried: it has a dry run of its own, in which somebody presses a button at the wall, and which then ends.
The whole site is put in a dry run over a chapter's start, and taken out of it. In the evening the library's Cadence is switched off in
the middle of a fade and on again after the next chapter has come, while the courtyard goes on. At night each is switched off for the
rest of the day, and comes back by itself: the library with its first chapter in the morning, the courtyard, whose day has none in the
morning, as the day ends."""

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
    for button, percent in {"morning": 30, "afternoon": 50, "teatime": 60, "dusk": 80, "evening": 70, "late": 10}.items():
        ha.button(f"scene.library_{button}", f"switch.library_{button}_led", ["light.reading_room", "light.shelves"], percent, "library")
    for button, percent in {"open": 40, "in_use": 80, "evening": 60, "late": 15}.items():
        ha.button(f"scene.courtyard_{button}", f"switch.courtyard_{button}_led", ["light.courtyard_wall"], percent, "courtyard")
    for lamp in ("light.desk_lamp", "light.bench_lamp"):
        ha.lamp(lamp, friendly_name=lamp)
    ha.player(PLAYER)
    ha.set(COURTYARD, "off", _age_s=7200, device_class="motion")
    ha.set("person.ben", "home", user_id=BEN, friendly_name="Ben")


def the_library() -> dict:
    """The library's day, by the clock: its first chapter is Morning, at half past six. Dusk has a slow fade, a playlist that waits
    five minutes and a volume that rises over ten; Evening a playlist of its own."""
    quiet_music = MusicAction(kind="play_playlist", entity_id=PLAYER, media_content_id="playlist:dusk", delay_seconds=300)
    rising = MusicAction(kind="volume_fade", entity_id=PLAYER, volume=0.3, minutes=10, from_zero=True)
    evening_music = MusicAction(kind="play_playlist", entity_id=PLAYER, media_content_id="playlist:evening")
    chapters = [
        ChapterDef(id="morning", name="Morning", fade_minutes=10, variants=[look("library_morning")]),
        ChapterDef(id="afternoon", name="Afternoon", variants=[look("library_afternoon")]),
        ChapterDef(id="teatime", name="Teatime", variants=[look("library_teatime")]),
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
    starts = {"morning": "06:30", "afternoon": "12:00", "teatime": "15:00", "dusk": "17:00", "evening": "19:00", "late": "22:30"}
    levels = {"morning": 40, "afternoon": 0, "teatime": 20, "dusk": 60, "evening": 80, "late": 5}
    settings = Settings(site_name="Library", default_template_id="library_day", tick_seconds=60)
    documents = stored(
        lamp_group=[LampGroup(id="desk", name="Desk", entities=["light.desk_lamp"])],
        lamp_scene=[lamp_scene(f"library_{name}", f"Desk, {name}", 3000, light__desk_lamp=level) for name, level in levels.items()],
        scene=[scene(f"library_{name}", name, button=f"library_{name}") for name in levels],
        chapter=chapters,
        template=[Template(id="library_day", name="Library day", chapters=[place(name, at(start)) for name, start in starts.items()])],
    )
    return {**documents, "settings": {"main": settings.model_dump(mode="json")}}


def the_courtyard() -> dict:
    """The courtyard's day: Open from noon, brighter with somebody there; Courtyard teatime, the same looks; and its evening and night,
    until the next noon."""
    looks = [look("courtyard_in_use", "in_use", "In use", motion=True), look("courtyard_open")]
    day = [
        place("courtyard_open", at("12:00")),
        place("courtyard_teatime", at("15:00")),
        place("courtyard_evening", at("18:30")),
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
            ChapterDef(id="courtyard_teatime", name="Courtyard teatime", variants=looks, **more),
            ChapterDef(id="courtyard_evening", name="Courtyard evening", fade_minutes=5, variants=[look("courtyard_evening")]),
            ChapterDef(id="courtyard_late", name="Courtyard late", fade_minutes=5, variants=[look("courtyard_late")]),
        ],
        template=[Template(id="courtyard_day", name="Courtyard day", chapters=day)],
    )


SETUP = {
    "start": datetime(2026, 9, 22, 14, 30, tzinfo=ZONE),
    "documents": together(the_library(), the_courtyard()),
    "storylines": [
        storyline("courtyard", "Courtyard", Settings(default_template_id="courtyard_day"), color="#a08a5b", order=1, dry_run=True),
    ],
}


# ------------------------------------------------------------------------------------- the afternoon, the evening and the night


async def whole_site_dry_run(site: TapedSite, on: bool) -> None:
    """The site's dry run is switched on the Settings page, which sends every setting back as it had it."""
    await site.ask("GET", "/api/settings")
    settings = site.tape[-1][2]["body"]
    await site.ask("PUT", "/api/settings", json={**settings, "dry_run": on})


async def script(site: TapedSite) -> None:
    the_building(site.ha)
    await site.begin()
    await site.until("14:35:20")
    site.mark("somebody presses Evening at the courtyard's keypad: a hold, in the courtyard's own dry run")
    await site.press("scene.courtyard_evening")
    await site.until("14:37:20")
    site.mark("somebody walks through the courtyard; the hold keeps the look for that out")
    await site.state(COURTYARD, "on")
    await site.until("14:40:20")
    site.mark("the courtyard goes live: its own dry run ends, and the hold with it")
    await site.ask("PUT", "/api/storylines/courtyard", json={"dry_run": False})
    await site.ask("GET", "/api/storylines")
    await site.until("14:42:20")
    site.mark("and leaves: the first look the courtyard really sends")
    await site.state(COURTYARD, "off")

    await site.until("14:50:20")
    site.mark("the whole site is put in a dry run, over the start of a chapter in each storyline")
    await whole_site_dry_run(site, True)
    await site.until("15:05:20")
    await site.state(COURTYARD, "on")
    await site.until("15:15:20")
    site.mark("and taken out of it")
    await whole_site_dry_run(site, False)
    await site.until("15:20:20")
    await site.state(COURTYARD, "off")

    await site.until("17:04:20")
    site.mark("the library's Cadence is switched off, in the middle of Dusk's fade")
    await site.fade_goes_on("scene.library_dusk", 0.4)
    await site.ask("POST", "/api/engine/switch", json={"mode": "off"})
    await site.until("18:36")
    await site.fade_finished("scene.courtyard_evening")
    await site.until("19:20:20")
    site.mark("somebody presses Late at the reading room's keypad while it is off: no hold")
    await site.press("scene.library_late")
    await site.until("19:40:20")
    site.mark("and it is switched on again: Evening began while it was off")
    await site.ask("POST", "/api/engine/switch", json={"mode": "on"})

    await site.until("22:00:20")
    site.mark("Ben switches the library's Cadence off for the rest of today")
    await site.event("cadence_command", {"command": "switch", "mode": "off_today"}, user=BEN)
    await site.until("23:06")
    await site.fade_finished("scene.courtyard_late")
    await site.until("23:10:20")
    site.mark("and then the courtyard's, which has no chapter in the morning: that is until midnight")
    await site.event("cadence_command", {"command": "switch", "mode": "off_today", "storyline": "courtyard"}, user=BEN)
    await site.until("23:20")  # (on the minute, and so are the ticks from here on: both switches are back on at the very time they say)
    site.mark("somebody presses Open at the courtyard's keypad; the look comes back at midnight")
    await site.press("scene.courtyard_open")
    await site.until("06:41", 23)
    await site.fade_finished("scene.library_morning")
    await site.until("06:45", 23)


EVIDENCE = [
    # The second storyline's own dry run ends, and with it the hold that somebody's press began in it. The look that changed under that
    # hold is the dry run's last; nothing is sent then, and the next look is.
    ("put", '"dry_hold": "2026-09-22T14:35:20-07:00"'),
    ("log", "light.courtyard_wall switched on at a wall control: holding until 15:00"),
    ("log", "Manual hold released: it began in the dry run, which is over"),
    ("log", "Variant change → 'Open' · In use"),
    ("log", ": dry run off"),
    ("call", '"target": {"entity_id": "scene.courtyard_open"}'),
    # The site's dry run, on and off on the Settings page: the library's chapter comes on and sends nothing; the next one does.
    ("put", '"dry_run": true'),
    ("log", "DRY RUN — would call scene.turn_on {'entity_id': 'scene.library_teatime'}"),
    ("log", "DRY RUN — would call scene.turn_on {'entity_id': 'scene.courtyard_in_use'}"),
    ("call", '"data": {"duration": 600, "scene": "scene.library_dusk"}'),
    # The switch, off and on by the route. Off stops what is under way: the fade of the lights, and the volume's.
    ("http", '"message": "Cadence is off for Library"'),
    ("call", '"service": "lutron_scene_fade.stop"'),
    ("log", "fade cancelled media_player.reading_room"),
    ("http", '"message": "Cadence is on for Library"'),
    # A chapter passes while it is off, and is remembered: it comes on as Cadence does, with its music.
    ("put", '"band": "off", "id": "evening", "name": "Evening", "t": "2026-09-22T19:00:00-07:00"'),
    ("log", "Entering 'Evening' · On"),
    ("call", '"media_content_id": "playlist:evening"'),
    # Off for the rest of today by the event, over another chapter and midnight, while the courtyard goes on.
    ("log", "Cadence switched off until 06:30"),
    ("post", '"message": "Cadence is off for Library until 06:30"'),
    ("put", '"band": "off", "id": "late", "name": "Late"'),
    ("log", "Entering 'Courtyard late' · On"),
    # Back by itself at the next morning's first fixed chapter.
    ("put", '"off": false, "t": "2026-09-23T06:30:00-07:00", "type": "pause"'),
    ("log", "Entering 'Morning' · On"),
    # The second storyline has a switch of its own. With no such chapter it is back as the day ends, and so is its look.
    ("post", '"message": "Cadence is off for Courtyard until 00:00"'),
    ("log", "Resumed: back to 'Courtyard late' · On"),
]


async def test_dry_run_and_switch_is_as_on_0_31(tmp_path, monkeypatch):
    tape = await play("dry_run_and_switch", script, SETUP, tmp_path=tmp_path, monkeypatch=monkeypatch)
    held("dry_run_and_switch", tape, EVIDENCE)
