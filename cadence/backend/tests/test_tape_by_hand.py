"""A picture gallery and its sculpture yard, two storylines, for a day in which people keep asking for something else: what 0.31.0 did,
held to its recording (`tape.py`).

Whatever can be asked for by hand is asked for on a page (a route) and from a card (the `cadence_command` event, by Ben): the look that is
on once more, a chapter and a look by name, another template for today, at once and from the next chapter. Resume is asked for on the page,
and a scene is tried from its editor. Periods of Away are for later: what counts here is what the one who asks for them is told.

Three things in it are faults of 0.31.0, kept here as they were; the script says `FAULT` where each shows, for whoever mends it. A chapter
started by hand is gone again at once, unless it is one that waits for something. So is a look picked by hand while its chapter goes by the
sky; and when the look that took its place has come up, Cadence takes that for somebody's change and holds it. And a scene tried while a
look is still coming up stays on, with no hold that Resume could end."""

import json
from datetime import datetime

from cadence.models import AwayConfig, ChapterDef, ChapterMusic, ChapterStart, LampGroup, MusicAction, Settings, Template, TimeoutBand

from .tape import TapedHA, TapedSite, held, play
from .tape_sites import ZONE, at, lamp_scene, look, place, scene, stored, storyline, together

PLAYER, DESK = "media_player.gallery", "light.desk_lamp"
SPOTS, PATH = "light.yard_spots", "light.yard_path"
TOUR_DOOR, HALL = "binary_sensor.tour_door", "binary_sensor.gallery_motion"
BEN = "user_ben"
TODAY = "2026-09-22"
FAULT = "a fault of 0.31.0: "

# ------------------------------------------------------------------------------------- the site

LOOKS = {"soft": ("Soft look", 40), "bright": ("Bright look", 90), "tour": ("Tour look", 60), "film": ("Film look", 10)}
LOOKS |= {"guests": ("Guests look", 70), "speeches": ("Speeches look", 20), "talk": ("Talk look", 30)}


def the_building(ha: TapedHA) -> None:
    """A keypad for the lights of two rooms, a lamp on the desk, a player, a door that tours begin at, and a motion sensor; two lamps in
    the yard."""
    for button, (_, percent) in LOOKS.items():
        ha.button(f"scene.gallery_{button}", f"switch.gallery_{button}_led", ["light.east_room", "light.west_room"], percent)
    for lamp in (DESK, SPOTS, PATH):
        ha.lamp(lamp, friendly_name=lamp)
    ha.player(PLAYER, volume=0.3)
    ha.set(TOUR_DOOR, "off", _age_s=7200, device_class="door")
    ha.set(HALL, "off", _age_s=7200, device_class="motion")
    ha.set("sun.sun", "above_horizon", elevation=30, rising=True)
    ha.set("person.ben", "home", user_id=BEN, friendly_name="Ben")


def plays(playlist: str) -> ChapterMusic:
    return ChapterMusic(plays=[MusicAction(kind="play_playlist", entity_id=PLAYER, label=playlist, media_content_id=playlist)])


def the_gallery() -> dict:
    """The gallery's two days. An open day: Morning, whose look is picked once; the tour, when its door opens or at 14:00; Afternoon, whose
    look follows the sky. A private view: Setting up, Guests, with the same music as the tour, and Speeches."""
    door_opens = ChapterStart(kind="sensor", entity_id=TOUR_DOOR, earliest="11:00", latest="14:00")
    by_the_sky = [look("bright", "bright", "Bright", sky=["sunny"]), look("soft", "soft", "Soft")]
    the_tour = [look("film", "film", "For the film"), look("tour")]  # (with no condition on either, the last is the one)
    settings = Settings(
        site_name="Picture Gallery",
        default_template_id="open_day",
        away=AwayConfig(template_id="closed", sensor=HALL, timeouts=[TimeoutBand(start="00:00", minutes=30)]),
        tick_seconds=60,
    )
    documents = stored(
        lamp_group=[LampGroup(id="gallery_lamps", name="Gallery lamps", entities=[DESK])],
        lamp_scene=[lamp_scene(id_, f"{name}, desk", 3000, **{DESK: percent}) for id_, (name, percent) in LOOKS.items()],
        scene=[scene(id_, name, button=f"gallery_{id_}") for id_, (name, _) in LOOKS.items()],
        chapter=[
            ChapterDef(id="morning", name="Morning", fade_minutes=10, variants=by_the_sky, reevaluate=False, music=plays("strings")),
            ChapterDef(id="tour", name="Tour", variants=the_tour, reevaluate=False, music=plays("quartet")),
            ChapterDef(id="afternoon", name="Afternoon", fade_minutes=5, variants=by_the_sky),
            ChapterDef(id="setting_up", name="Setting up", variants=[look("bright")]),
            ChapterDef(id="guests", name="Guests", fade_minutes=10, variants=[look("guests")], music=plays("quartet")),
            ChapterDef(id="speeches", name="Speeches", variants=[look("speeches")]),
        ],
        template=[
            Template(
                id="open_day",
                name="Open day",
                chapters=[
                    place("morning", at("09:00")),
                    place("tour", door_opens),
                    place("afternoon", at("15:00")),
                ],
            ),
            Template(
                id="private_view",
                name="Private view",
                chapters=[place("setting_up", at("08:00")), place("guests", at("12:30")), place("speeches", at("14:30"))],
            ),
            Template(id="closed", name="Closed", chapters=[place("speeches", at("08:00"))]),
        ],
    )
    return {**documents, "settings": {"main": settings.model_dump(mode="json")}}


def the_yard() -> dict:
    """The yard's two days: an ordinary one, Open and Closing; and a fair, Stalls and Lanterns."""
    levels = {"yard_open": (0, 20), "yard_closing": (10, 50), "yard_stalls": (80, 60), "yard_lanterns": (30, 30)}
    names = {"yard_open": "Yard open", "yard_closing": "Yard closing", "yard_stalls": "Stalls", "yard_lanterns": "Lanterns"}
    return stored(
        "yard",
        lamp_group=[LampGroup(id="yard_lamps", name="Yard lamps", entities=[SPOTS, PATH])],
        lamp_scene=[lamp_scene(id_, names[id_], 3000, **{SPOTS: spots, PATH: path}) for id_, (spots, path) in levels.items()],
        scene=[scene(id_, name) for id_, name in names.items()],
        chapter=[ChapterDef(id=id_, name=name, fade_minutes=5, variants=[look(id_)]) for id_, name in names.items()],
        template=[
            Template(id="yard_day", name="Yard day", chapters=[place("yard_open", at("08:00")), place("yard_closing", at("16:00"))]),
            Template(id="yard_fair", name="Yard fair", chapters=[place("yard_stalls", at("09:00")), place("yard_lanterns", at("13:30"))]),
        ],
    )


SETUP = {
    "start": datetime(2026, 9, 22, 10, 0, tzinfo=ZONE),
    "documents": together(the_gallery(), the_yard()),
    "storylines": [storyline("yard", "Sculpture yard", Settings(default_template_id="yard_day"), color="#7fa08c", order=1)],
}


# ------------------------------------------------------------------------------------- the day


async def ben_asks(site: TapedSite, command: str, **more) -> None:
    """Ben asks for something from a card."""
    await site.event("cadence_command", {"command": command, **more}, user=BEN)


async def closes_later(site: TapedSite) -> None:
    """On the Planner's page the yard's last chapter is moved from 16:00 to 17:00, for today."""
    moved = {"chapter_id": "yard_closing", "start": {"kind": "clock", "time": "17:00"}}
    await site.ask("PUT", f"/api/plans/{TODAY}?storyline=yard", json={"date": TODAY, "chapter_overrides": [moved]})


async def script(site: TapedSite) -> None:
    the_building(site.ha)
    await site.begin()
    await site.until("10:10")
    await site.fade_finished("scene.gallery_soft")

    await site.until("10:15")
    site.mark("the look that is on, once more: on the page; and from a card, after somebody has pressed Film at the wall")
    await site.ask("POST", "/api/engine/apply", json={})
    await site.until("10:20")
    await site.press("scene.gallery_film")
    await site.until("10:21")
    await ben_asks(site, "apply")
    await site.until("10:25")
    site.mark("the other look of the chapter that is on, by name: on the page")
    await site.ask("POST", "/api/engine/apply", json={"chapter_id": "morning", "variant_key": "bright"})
    await site.until("10:30")
    site.mark(FAULT + "a chapter still to come, by name: on the page. Morning is back within the second, with the look and the music it began with")
    await site.ask("POST", "/api/engine/apply", json={"chapter_id": "afternoon", "variant_key": "soft"})
    await site.until("10:35")
    site.mark("a chapter that is not in the day: on the page and from a card")
    await site.ask("POST", "/api/engine/apply", json={"chapter_id": "guests"})
    await ben_asks(site, "apply", chapter_id="guests")
    await site.until("10:40")
    site.mark("the tour, before its door has opened, with the look for the film: from a card. It has begun, and stays")
    await ben_asks(site, "apply", chapter_id="tour", variant="film")

    await site.until("10:50")
    site.mark("Away for later: from a card, and a page reads it; then on the page, which is told at once how it went")
    await ben_asks(site, "away", start="2026-10-03", days=2, note="Rehanging")
    await site.ask("GET", "/api/away")
    await site.ask("POST", "/api/away/periods", json={"start": "2026-10-10", "end": "2026-10-11"})
    await site.ask("POST", "/api/away/periods", json={"start": "2026-10-20", "end": "2026-10-19"})
    await site.ask("POST", "/api/away/end")
    await ben_asks(site, "away", start="2026-10-20")

    await site.until("11:15")
    site.mark("another template for today, from the next chapter: on the page")
    await site.ask("POST", f"/api/plans/{TODAY}/template", json={"template_id": "private_view", "when": "next_chapter"})
    await site.until("11:25")
    site.mark("the yard is to close an hour later today; and then the fair is chosen, with no word of when, which is now: from a card")
    await closes_later(site)
    await ben_asks(site, "template", storyline="yard", template_id="yard_fair")
    await site.until("11:45")
    site.mark("the yard's own day again, from the next chapter: on the page. It closes when it always does")
    await site.ask("POST", f"/api/plans/{TODAY}/template?storyline=yard", json={"template_id": "default", "when": "next_chapter"})
    await site.until("11:50")
    site.mark("Thursday is given to the fair, and has its chapters written out for itself; another template then has to be told to replace them")
    await site.ask("POST", "/api/plans/2026-09-24/template?storyline=yard", json={"template_id": "yard_fair"})
    await site.ask("POST", "/api/plans/2026-09-24/detach?storyline=yard")
    await site.ask("POST", "/api/plans/2026-09-24/template?storyline=yard", json={"template_id": "yard_day"})
    await site.ask("POST", "/api/plans/2026-09-24/template?storyline=yard", json={"template_id": "yard_day", "replace_own": True})

    await site.until("12:35")
    site.mark(FAULT + "the Talk look is tried from its editor while Guests is still coming up. It stays, and Resume finds no hold")
    await site.ask("POST", "/api/scenes/talk/test")
    await site.until("12:37")
    await site.ask("POST", "/api/engine/hold/release")
    await site.until("12:38")
    await site.ask("POST", "/api/engine/apply", json={})
    await site.until("12:45")
    site.mark("it is tried once more, with Guests up: a hold, which Resume on the page ends; and a scene of the yard's, which has lamps alone")
    await site.ask("POST", "/api/scenes/talk/test")
    await site.until("12:50")
    await site.ask("POST", "/api/engine/hold/release")
    await site.until("12:55")
    await site.ask("POST", "/api/scenes/yard_lanterns/test?storyline=yard")

    await site.until("13:00")
    site.mark("the open day again, now, at once, and its music from the beginning: on the page. The tour is still the chapter that has begun")
    today = {"template_id": "open_day", "when": "now", "fade_minutes": 0, "music": "restart"}
    await site.ask("POST", f"/api/plans/{TODAY}/template", json=today)
    await site.until("13:10")
    site.mark("the private view, by its name, now, over five minutes: from a card. Its music is what plays already, and plays on")
    await ben_asks(site, "template", template_id="Private View", when="now", fade_minutes="5")
    await site.until("13:15")
    await site.fade_finished("scene.gallery_guests")
    await site.until("13:20")
    site.mark("the day is given back to its rules, from the next chapter: from a card")
    await ben_asks(site, "template", template_id="", when="next_chapter")
    await site.until("13:25")
    site.mark("what there is not: a template, a word for when, a scene; and a storyline, from a card and on the page")
    await ben_asks(site, "template", template_id="Jumble sale")
    await site.ask("POST", f"/api/plans/{TODAY}/template", json={"template_id": "open_day", "when": "later"})
    await site.ask("POST", "/api/scenes/tombola/test")
    await ben_asks(site, "resume", storyline="cellar")
    await site.ask("POST", "/api/engine/hold/release?storyline=cellar")
    await site.until("13:35")
    site.mark("from a card, what changes no light: a card is to be shown, everything is to be worked out again, and a word nobody knows")
    await ben_asks(site, "show", tab="now", screens="tablets")
    await ben_asks(site, "recompute")
    await ben_asks(site, "dance")

    await site.until("14:00")
    site.mark("the yard is to close an hour later after all, which stays so when the template it has already is chosen again")
    await closes_later(site)
    await site.until("14:05")
    site.mark("Home Assistant takes three seconds to press a scene, and Ben asks for the tour's look: what is asked meanwhile waits for that")
    site.answers("scene.turn_on", after=3)
    await ben_asks(site, "apply")
    await site.until("14:05:01")
    await ben_asks(site, "template", storyline="yard", template_id="yard_day")
    await site.until("14:05:02")
    await site.ask("POST", "/api/away/periods", json={"start": "2026-11-02", "end": "2026-11-02"})
    site.answers("scene.turn_on")

    await site.until("15:05")
    await site.fade_finished("scene.gallery_soft")
    await site.until("15:10")
    site.mark(FAULT + "the other look of a chapter that goes by the sky, by name: on the page. The sky's look is sent again within the second")
    await site.ask("POST", "/api/engine/apply", json={"chapter_id": "afternoon", "variant_key": "bright"})
    await site.until("15:15")
    site.mark(FAULT + "that look has come up, so the light of the other one's button goes out: a hold until tomorrow, though nobody changed a thing")
    await site.fade_finished("scene.gallery_soft")
    await site.until("15:20")
    site.mark("the yard's look once more: on the page")
    await site.ask("POST", "/api/engine/apply?storyline=yard", json={})
    await site.until("15:21")
    site.mark(FAULT + "the yard's next chapter, by name: from a card. Of lamps alone, nothing is sent before the look that was on is back")
    await ben_asks(site, "apply", storyline="yard", chapter_id="yard_closing")
    await site.until("15:30")


def applied(chapter: str, hhmm: str) -> tuple[str, str]:
    """The record of the look that is on: this chapter's, sent at that very time."""
    return ("put", f'"applied": {{"at": "{TODAY}T{hhmm}:00-07:00", "chapter_id": "{chapter}"')


def told(hhmm: str, command: str, message: str, ok: bool = True) -> tuple[str, str]:
    """What a card reads on the status entity after Ben's command of that time."""
    said = json.dumps({"command": command, "message": message, "ok": ok, "user_id": BEN})
    return ("post", f'"last_command": {{"at": "{TODAY}T{hhmm}:00-07:00", {said[1:]}')


CLOSING = '"id": "yard_closing", "kind": "clock", "name": "Yard closing", "pending_condition": false}'
EVIDENCE = [
    # Re-apply, with nothing named: by route and by command, which also ends a hold.
    applied("morning", "10:15"),
    applied("morning", "10:21"),
    told("10:21", "apply", "Applied"),
    ("log", "Manual hold released by manual apply"),
    # With a chapter and a look named: by route the other look of the chapter that is on; by command a chapter that waits, which has begun
    # with that. A chapter that is not of the day is refused, by both.
    ("log", "Manual apply 'Morning' · Bright"),
    ("log", "Manual apply 'Tour' · For the film"),
    ("put", f'"triggered": {{"{TODAY}|tour": "{TODAY}T10:40:00-07:00"}}'),
    ("http", '"detail": "nothing to apply (no template or chapter)"'),
    told("10:35", "apply", "Nothing to apply", ok=False),
    # What does not stay: a chapter still to come, and a look the sky does not pick, which leaves a hold behind.
    ("log", "Manual apply 'Afternoon' · Soft"),
    applied("morning", "10:30"),
    ("log", "Manual apply 'Afternoon' · Bright"),
    ("log", "Variant change → 'Afternoon' · Soft"),
    ("log", "The lights of Soft look were changed by hand: holding until 09:00"),
    # Another template from the next chapter: by route, whose answer names that chapter, and it comes; and by event.
    ("http", '"message": "Today switched to Private view; it takes over at its next chapter, Guests, at 12:30", "ok": true'),
    applied("guests", "12:30"),
    told("13:20", "template", "Today switched to Open day; it takes over at its next chapter, Afternoon, at 15:00"),
    ("log", "Entering 'Afternoon' · Soft"),
    # Now: by route, and by event, in both storylines; the music that plays already is left alone by the second.
    ("log", "Template change → 'Tour' · On"),
    ("log", f"{TODAY} switched to 'Open day' from the app"),
    ("log", "Template change → 'Stalls' · On"),
    told("11:25", "template", "Today switched to Yard fair"),
    ("log", "Template change → 'Guests' · On"),
    ("call", '{"duration": 300, "scene": "scene.gallery_guests"}'),
    ("log", f"{TODAY} switched to 'Yard day' from Home Assistant (unchanged template, re-applied)"),
    # What was changed of today for a chapter goes when the new template has no such chapter, and stays when it has. A day with chapters of
    # its own is not given another template unless that is said.
    ("http", '"message": "Today switched to Yard day; it takes over at its next chapter, Yard closing, at 16:00", "ok": true, "plan": null'),
    ("page", f'"at": "{TODAY}T17:00:00-07:00", {CLOSING}, "now": "{TODAY}T14:06:03-07:00"'),
    ("http", '"detail": "2026-09-24 runs its own chapters; send replace_own to drop them"'),
    ("http", '"message": "2026-09-24 set to Yard day", "ok": true'),
    ("http", '"detail": "when must be now or next_chapter, not \'later\'"'),
    told("13:25", "resume", "Unknown storyline 'cellar'", ok=False),
    # A scene tried from its editor: somebody's doing, so a hold; and Resume by the route ends it.
    ("log", "Test: firing 'Talk look'"),
    ("log", "light.east_room and light.west_room changed from the Cadence app: holding until 14:30"),
    ("log", "Manual hold released from the panel"),
    ("log", "Resumed: back to 'Guests' · On"),
    # The away command's own answer, read through the route that gave it: as it went, and as it was refused.
    told("10:50", "away", "Away from Oct 3 to Oct 4"),
    ("http", '"message": "Away from Oct 10 to Oct 11", "ok": true'),
    ("http", '"detail": "The end date is before the start date"'),
    ("http", '"message": "Away mode is not on", "ok": false'),
    # Asked while another's look is being sent, it waits until that has been.
    ("put", f'"created_at": "{TODAY}T14:05:03-07:00"'),
]


async def test_by_hand_is_as_on_0_31(tmp_path, monkeypatch):
    tape = await play("by_hand", script, SETUP, tmp_path=tmp_path, monkeypatch=monkeypatch)
    held("by_hand", tape, EVIDENCE)
