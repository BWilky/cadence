"""An arts centre's foyer and its terrace, two storylines, for a morning of music: what 0.31.0 did, held to its recording (`tape.py`).

In the foyer the first look sends its keypad scene, its lamp and its music, and a player that is slow to answer holds up nothing else;
the volume comes up over ten minutes. The next chapter's playlist waits two minutes. A choir's booking, put in the calendar during the
morning, picks the music of the chapter after that; a chapter then stops it, with its volume still on the way up. On the terrace Home
Assistant refuses a playlist, and later answers late, when the chapter has been started once more; people sit down there, which changes the
look and not the music.

Twice a button is pressed at the wall, and once Cadence is switched off, while a volume is on its way or music waits.

Music that waits is dropped only by the switch. It starts all the same when somebody has started its chapter again (then twice), when the
lights are held, and when the next chapter has begun. That is a fault of 0.31.0, kept here as it was; the script and the evidence say
`WAITS` where it shows, for whoever mends it."""

from datetime import datetime

from cadence.models import ChapterDef, ChapterMusic, LampGroup, MusicAction, MusicChoice, NamedCondition, RuleCondition, Settings, Template

from .tape import TapedHA, TapedSite, held, play
from .tape_sites import ZONE, at, lamp_scene, look, place, scene, stored, storyline, together

# ------------------------------------------------------------------------------------- the site

FOYER, TERRACE, SPOTIFY = "media_player.foyer", "media_player.terrace", "media_player.spotify"
BOOKINGS, SEATS, DESK = "calendar.bookings", "binary_sensor.terrace_seats", "light.ticket_desk"
WAITS = "a known fault of 0.31.0, music that waits goes on waiting: "


def the_building(ha: TapedHA) -> None:
    """A keypad for each of the two places, a player in each, and the account that plays; a lamp on the ticket desk, and a sensor for
    people on the terrace."""
    for button, percent in {"open": 70, "dim": 20}.items():
        ha.button(f"scene.foyer_{button}", f"switch.foyer_{button}_led", ["light.foyer_ceiling"], percent, keypad="foyer")
    for button, percent in {"open": 50, "seated": 90}.items():
        ha.button(f"scene.terrace_{button}", f"switch.terrace_{button}_led", ["light.terrace_wall"], percent, keypad="terrace")
    ha.player(FOYER, volume=0.45)
    ha.player(TERRACE, volume=0.25)
    ha.lamp(DESK, friendly_name=DESK)
    ha.set(SPOTIFY, "idle")
    ha.set(BOOKINGS, "off")
    ha.set(SEATS, "off", _age_s=7200, device_class="occupancy")


def spotify(playlist: str, **more) -> MusicAction:
    return MusicAction(kind="spotify_context", entity_id=SPOTIFY, label=playlist, media_content_id=f"spotify:playlist:{playlist}", **more)


def on(player: str, kind: str, **more) -> MusicAction:
    return MusicAction(kind=kind, entity_id=player, **more)


def for_a_group(**more) -> MusicChoice:
    """Other music for a chapter while a choir is booked."""
    return MusicChoice(id="group", name="Group music", when=[RuleCondition(kind="named", condition_id="group_in")], **more)


def the_foyer() -> dict:
    """The foyer's morning. Opening and Midday have other music for a day with a group in, which the calendar says. Quiet hour stops what
    plays; Matinee brings it back, the playlist five minutes after the volume; and Talk brings the volume to a level of its own."""
    opening = ChapterMusic(
        setup=[on(FOYER, "unmute"), on(FOYER, "volume_fade", volume=0.3, minutes=10, from_zero=True)],
        plays=[spotify("early_birds", shuffle=True, device="Foyer")],
        choices=[for_a_group(plays=[spotify("welcome_all")])],
    )
    workshops = ChapterMusic(
        plays=[on(FOYER, "play_playlist", label="Workshop hum", media_content_id="workshop_hum", enqueue="replace", delay_seconds=120)]
    )
    midday = ChapterMusic(
        plays=[spotify("quiet_piano")],
        choices=[for_a_group(plays=[spotify("choir_classics")], inherit_setup=False, setup=[on(FOYER, "volume_fade", volume=0.6, minutes=40)])],
    )
    quiet_hour = ChapterMusic(setup=[on(FOYER, "volume_set", volume=0.1)], plays=[on(FOYER, "stop")])
    matinee = ChapterMusic(setup=[on(FOYER, "volume_fade", volume=0.4, minutes=10)], plays=[spotify("matinee_songs", delay_seconds=300)])
    talk = ChapterMusic(setup=[on(FOYER, "volume_fade", volume=0.25, minutes=2)])
    settings = Settings(
        site_name="Arts Centre",
        default_template_id="foyer_day",
        calendars=[BOOKINGS],
        named_conditions=[NamedCondition(id="group_in", name="Group in", conditions=[RuleCondition(calendars=[BOOKINGS], terms=["choir"])])],
        spotify_entity=SPOTIFY,
        tick_seconds=75,  # (every fifth minute, when chapters start; and between two ticks when music that waits is due: it waits for none)
    )
    day = [
        place("opening", at("08:00")),
        place("workshops", at("09:00")),
        place("midday", at("10:00")),
        place("quiet_hour", at("10:30")),
        place("matinee", at("10:45")),
        place("talk", at("11:00"), end=at("12:00")),
    ]
    documents = stored(
        lamp_group=[LampGroup(id="foyer_lamps", name="Foyer lamps", entities=[DESK])],
        lamp_scene=[
            lamp_scene("foyer_opening", "Foyer opening lamps", 4000, **{DESK: 80}),
            lamp_scene("foyer_open", "Foyer open lamps", 3000, **{DESK: 60}),
            lamp_scene("foyer_dim", "Foyer dim lamps", 2700, **{DESK: 15}),
        ],
        scene=[scene(f"foyer_{name}", name, button=f"foyer_{button}") for name, button in (("opening", "open"), ("open", "open"), ("dim", "dim"))],
        chapter=[
            ChapterDef(id="opening", name="Opening", variants=[look("foyer_opening")], music=opening),
            ChapterDef(id="workshops", name="Workshops", variants=[look("foyer_open")], music=workshops),
            ChapterDef(id="midday", name="Midday", variants=[look("foyer_open")], music=midday),
            ChapterDef(id="quiet_hour", name="Quiet hour", variants=[look("foyer_dim")], music=quiet_hour),
            ChapterDef(id="matinee", name="Matinee", variants=[look("foyer_open")], music=matinee),
            ChapterDef(id="talk", name="Talk", variants=[look("foyer_dim")], music=talk),
        ],
        template=[Template(id="foyer_day", name="Foyer day", chapters=day)],
    )
    return {**documents, "settings": {"main": settings.model_dump(mode="json")}}


def the_terrace() -> dict:
    """The terrace's: Breakfast, with a playlist on its own player; Reading, which pauses that and brings the volume down; Elevenses, whose
    playlist waits eight minutes; and Terrace closed, which comes before those are over, and stops what plays."""
    breakfast = ChapterMusic(
        setup=[on(TERRACE, "source", source="Garden speakers")],
        plays=[on(TERRACE, "play_playlist", label="Breakfast jazz", media_content_id="breakfast_jazz", shuffle=True)],
    )
    reading = ChapterMusic(setup=[on(TERRACE, "volume_fade", volume=0.05, minutes=5)], plays=[on(TERRACE, "pause")])
    elevenses = ChapterMusic(
        setup=[on(TERRACE, "volume_fade", volume=0.5, minutes=1)],
        plays=[on(TERRACE, "play_playlist", label="Elevenses", media_content_id="elevenses", delay_seconds=480)],
    )
    closed = ChapterMusic(plays=[on(TERRACE, "stop")])
    day = [
        place("terrace_breakfast", at("08:15")),
        place("terrace_reading", at("09:30")),
        place("terrace_elevenses", at("09:50")),
        place("terrace_closed", at("09:55"), end=at("12:00")),
    ]
    return stored(
        "terrace",
        scene=[scene(f"terrace_{name}", name, button=f"terrace_{name}", lamps=False) for name in ("open", "seated")],
        chapter=[
            ChapterDef(
                id="terrace_breakfast",
                name="Breakfast",
                variants=[look("terrace_seated", "seated", "Seated", motion=True), look("terrace_open")],
                motion_entity=SEATS,
                music=breakfast,
            ),
            ChapterDef(id="terrace_reading", name="Reading", variants=[look("terrace_open")], music=reading),
            ChapterDef(id="terrace_elevenses", name="Elevenses", variants=[look("terrace_open")], music=elevenses),
            ChapterDef(id="terrace_closed", name="Terrace closed", variants=[look("terrace_open")], music=closed),
        ],
        template=[Template(id="terrace_day", name="Terrace day", chapters=day)],
    )


SETUP = {
    "start": datetime(2026, 9, 22, 7, 55, tzinfo=ZONE),
    "documents": together(the_foyer(), the_terrace()),
    "storylines": [storyline("terrace", "Terrace", Settings(default_template_id="terrace_day"), color="#d9a441", order=1)],
}


# ------------------------------------------------------------------------------------- the morning


async def command(site: TapedSite, command: str, **more) -> None:
    """Somebody asks something of Cadence, from a card."""
    await site.event("cadence_command", {"command": command, **more}, user="somebody")


async def script(site: TapedSite) -> None:
    the_building(site.ha)
    await site.begin()
    await site.until("07:59")
    site.mark("the foyer's player takes two seconds to answer when it is unmuted")
    site.answers("media_player.volume_mute", after=2)

    await site.until("08:14")
    site.mark("Home Assistant refuses to play a playlist on a player")
    site.answers("media_player.play_media", refusing="Playlist breakfast_jazz was not found")
    await site.until("08:20")
    site.mark("somebody starts the terrace's chapter again: this time the refusal takes a minute and a half")
    site.answers("media_player.play_media", after=90, refusing="Playlist breakfast_jazz took too long")
    await command(site, "apply", storyline="terrace", chapter_id="terrace_breakfast")
    await site.until("08:21:15")
    site.mark("and once more, before that has come: Home Assistant plays it")
    site.answers("media_player.play_media")
    await command(site, "apply", storyline="terrace", chapter_id="terrace_breakfast")

    await site.until("08:30")
    site.mark("people sit down on the terrace, and stay for a while")
    await site.state(SEATS, "on")
    await site.until("08:40")
    await site.state(SEATS, "off")
    site.mark("a choir is booked for today")
    site.calendar_event(BOOKINGS, "2026-09-22", "Choir visit")

    await site.until("09:01:15")
    site.mark(f"{WAITS}somebody starts Workshops again while its playlist waits")
    await command(site, "apply", chapter_id="workshops")
    await site.until("09:02:28")  # (a press is judged two seconds later, and the ticks go on from there: chapters still start on time)
    site.mark(f"{WAITS}the playlist has started, and waits a second time; somebody presses a button at the wall, and the lights are held")
    await site.press("scene.foyer_dim")
    await site.until("09:10")
    site.mark("somebody lets Cadence go on")
    await command(site, "resume")

    await site.until("09:32:28")
    site.mark("somebody presses a button on the terrace while the volume comes down")
    await site.press("scene.terrace_seated")
    await site.until("09:54")
    site.mark(f"{WAITS}the terrace closes while the playlist of Elevenses waits")

    await site.until("10:10")
    site.mark("the foyer's player refuses a step of the volume")
    site.answers("media_player.volume_set", refusing="The player is busy")
    await site.until("10:11")
    site.answers("media_player.volume_set")
    await site.until("10:29:30")
    site.mark("and takes two seconds to answer when Quiet hour sets it")
    site.answers("media_player.volume_set", after=2)
    await site.until("10:31")
    site.answers("media_player.volume_set")

    await site.until("10:47:30")
    site.mark("Cadence is switched off in the foyer, while the volume comes up and the playlist of Matinee waits")
    await command(site, "switch", mode="off")
    await site.until("10:56:15")
    site.mark("and switched on again")
    await command(site, "switch", mode="on")
    await site.until("11:03")


def said_at(hhmmss: str) -> tuple[str, str]:
    """A line of Activity of that very second."""
    return ("log", f'"ts": {datetime.fromisoformat(f"2026-09-22T{hhmmss}").replace(tzinfo=ZONE).timestamp()}')


EVIDENCE = [
    # The first look sends its keypad scene, its lamp and its music, though the foyer's player takes two seconds over its first call.
    ("log", "Entering 'Opening'"),
    ("call", '"brightness_pct": 80, "color_temp_kelvin": 4000'),
    said_at("08:00:02"),
    # A chapter starts a playlist, and its volume comes up over ten minutes, to the end: it is there when Midday's fade begins.
    ("log", '"message": "Music for \'Opening\'"'),
    ("call", '"context_uri": "spotify:playlist:early_birds"'),
    ("log", "fade media_player.foyer 0.00 → 0.30 over 10 min (30 steps)"),
    ("log", "fade complete media_player.foyer at 0.30"),
    ("log", "fade media_player.foyer 0.30 → 0.60 over 40 min (30 steps)"),
    # Home Assistant refuses one, and the chapter's row says so. A later refusal comes when the chapter's music has been started again.
    ("refused", '"error": "Playlist breakfast_jazz was not found"'),
    ("post", '"error": "Playlist breakfast_jazz was not found", "failed": true'),
    ("refused", '"error": "Playlist breakfast_jazz took too long"'),
    said_at("08:21:30"),
    # A change of look starts no music (Activity would say so).
    ("log", "Variant change → 'Breakfast' · Seated"),
    # One waits two minutes: nothing else is said at 09:02. (WAITS) Its chapter started again, it comes a second time, the lights being held.
    ("call", '"media_content_id": "workshop_hum"'),
    said_at("09:02:00"),
    ("log", "light.foyer_ceiling changed at a wall control: holding until 10:00"),
    said_at("09:03:15"),
    ("log", "Resumed: back to 'Workshops'"),
    # A hold stops the volume where it is: the next chapter's fade begins there, with steps of three seconds.
    ("log", "light.terrace_wall changed at a wall control: holding until 09:50"),
    ("log", "fade cancelled media_player.terrace"),
    ("log", "fade media_player.terrace 0.16 → 0.50 over 1 min (20 steps)"),
    # (WAITS) The terrace is closed, and what plays is stopped; then the playlist that waited comes.
    ("log", "Entering 'Terrace closed'"),
    ("call", '"media_content_id": "elevenses"'),
    said_at("09:58:00"),
    # The calendar picks the music of the chapter that starts after the booking was put in it.
    ("log", "Music for 'Midday' · Group music"),
    ("call", '"context_uri": "spotify:playlist:choir_classics"'),
    # A step of the volume that is refused does not end the fade.
    ("refused", '"error": "The player is busy"'),
    ("call", f'"volume_level": 0.45}}, "return_response": false, "service": "media_player.volume_set", "target": {{"entity_id": "{FOYER}"}}'),
    # A chapter change stops what plays, and the volume on its way: Matinee's begins at what Quiet hour set.
    ("call", f'"service": "media_player.media_stop", "target": {{"entity_id": "{FOYER}"}}'),
    ("call", '"service": "media_player.media_pause"'),
    ("log", "fade media_player.foyer 0.10 → 0.40 over 10 min (30 steps)"),
    # Switched off, the volume stays where it is. (That Matinee's playlist never comes, only the comparison can say.)
    ("log", "Cadence switched off"),
    ("log", "Resumed: back to 'Matinee'"),
    ("log", "fade media_player.foyer 0.17 → 0.25 over 2 min (7 steps)"),
]


async def test_music_is_as_on_0_31(tmp_path, monkeypatch):
    tape = await play("music", script, SETUP, tmp_path=tmp_path, monkeypatch=monkeypatch)
    held("music", tape, EVIDENCE)
