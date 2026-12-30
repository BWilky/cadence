"""An arts centre's foyer and its terrace, two storylines, for a morning of music: what 0.31.0 did, held to its recording (`tape.py`).

In the foyer a playlist starts with the first chapter while its volume comes up over ten minutes; the next chapter's waits two minutes;
a choir's booking, put in the calendar during the morning, picks the music of the chapter after that; and the last chapter stops it, with
its volume still on the way up. On the terrace Home Assistant refuses a playlist, and takes it when the chapter is started again; people
sit down there, which changes the look and not the music; the next chapter pauses it and brings the volume down."""

from datetime import datetime

from cadence.models import ChapterDef, ChapterMusic, MusicAction, MusicChoice, NamedCondition, RuleCondition, Settings, Template

from .tape import TapedHA, TapedSite, held, play
from .tape_sites import ZONE, at, look, place, scene, stored, storyline, together

# ------------------------------------------------------------------------------------- the site

FOYER, TERRACE, SPOTIFY = "media_player.foyer", "media_player.terrace", "media_player.spotify"
BOOKINGS, SEATS = "calendar.bookings", "binary_sensor.terrace_seats"


def the_building(ha: TapedHA) -> None:
    """A keypad for each of the two places, a player in each, the account that plays, and a sensor for people on the terrace."""
    for button, percent in {"open": 70, "closing": 20}.items():
        ha.button(f"scene.foyer_{button}", f"switch.foyer_{button}_led", ["light.foyer_ceiling"], percent, keypad="foyer")
    for button, percent in {"open": 50, "seated": 90}.items():
        ha.button(f"scene.terrace_{button}", f"switch.terrace_{button}_led", ["light.terrace_wall"], percent, keypad="terrace")
    ha.player(FOYER, volume=0.45)
    ha.player(TERRACE, volume=0.25)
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
    """The foyer's morning. Its first chapter and Midday have other music for a day with a group in, which the calendar says."""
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
    closing = ChapterMusic(setup=[on(FOYER, "volume_set", volume=0.1)], plays=[on(FOYER, "stop")])
    settings = Settings(
        site_name="Arts Centre",
        default_template_id="foyer_day",
        calendars=[BOOKINGS],
        named_conditions=[NamedCondition(id="group_in", name="Group in", conditions=[RuleCondition(calendars=[BOOKINGS], terms=["choir"])])],
        spotify_entity=SPOTIFY,
        tick_seconds=75,  # (every fifth minute, when chapters start; and not at 09:02, when the music that waits does)
    )
    day = [
        place("opening", at("08:00")),
        place("workshops", at("09:00")),
        place("midday", at("10:00")),
        place("closing", at("10:30"), end=at("11:00")),
    ]
    documents = stored(
        scene=[scene(f"foyer_{name}", name, button=f"foyer_{name}", lamps=False) for name in ("open", "closing")],
        chapter=[
            ChapterDef(id="opening", name="Opening", variants=[look("foyer_open")], music=opening),
            ChapterDef(id="workshops", name="Workshops", variants=[look("foyer_open")], music=workshops),
            ChapterDef(id="midday", name="Midday", variants=[look("foyer_open")], music=midday),
            ChapterDef(id="closing", name="Closing", variants=[look("foyer_closing")], music=closing),
        ],
        template=[Template(id="foyer_day", name="Foyer day", chapters=day)],
    )
    return {**documents, "settings": {"main": settings.model_dump(mode="json")}}


def the_terrace() -> dict:
    """The terrace's: Breakfast, with a playlist on its own player, and Reading, which pauses that and brings the volume down."""
    breakfast = ChapterMusic(
        setup=[on(TERRACE, "source", source="Garden speakers")],
        plays=[on(TERRACE, "play_playlist", label="Breakfast jazz", media_content_id="breakfast_jazz", shuffle=True)],
    )
    reading = ChapterMusic(setup=[on(TERRACE, "volume_fade", volume=0.05, minutes=5)], plays=[on(TERRACE, "pause")])
    day = [place("terrace_breakfast", at("08:15")), place("terrace_reading", at("09:30"), end=at("11:00"))]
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
        ],
        template=[Template(id="terrace_day", name="Terrace day", chapters=day)],
    )


SETUP = {
    "start": datetime(2026, 9, 22, 7, 55, tzinfo=ZONE),
    "documents": together(the_foyer(), the_terrace()),
    "storylines": [storyline("terrace", "Terrace", Settings(default_template_id="terrace_day"), color="#d9a441", order=1)],
}


# ------------------------------------------------------------------------------------- the morning


async def script(site: TapedSite) -> None:
    the_building(site.ha)
    await site.begin()
    await site.until("08:14")
    site.mark("Home Assistant refuses to play a playlist on a player")
    site.answers("media_player.play_media", refusing="Playlist breakfast_jazz was not found")
    await site.until("08:20")
    site.mark("it plays them again, and somebody starts the terrace's chapter once more")
    site.answers("media_player.play_media")
    await site.event("cadence_command", {"command": "apply", "storyline": "terrace", "chapter_id": "terrace_breakfast"}, user="somebody")
    await site.until("08:30")
    site.mark("people sit down on the terrace, and stay for a while")
    await site.state(SEATS, "on")
    await site.until("08:40")
    await site.state(SEATS, "off")
    site.mark("a choir is booked for today")
    site.calendar_event(BOOKINGS, "2026-09-22", "Choir visit")
    await site.until("10:42")


EVIDENCE = [
    # A chapter starts a playlist, and its volume comes up over ten minutes, to the end: it is there when Midday's fade begins.
    ("log", "Music for 'Opening'"),
    ("call", '"context_uri": "spotify:playlist:early_birds"'),
    ("log", "fade media_player.foyer 0.00 → 0.30 over 10 min (30 steps)"),
    ("log", "fade complete media_player.foyer at 0.30"),
    ("log", "fade media_player.foyer 0.30 → 0.60 over 40 min (30 steps)"),
    # One waits two minutes: Activity has a line of 09:02 exactly, when no tick falls.
    ("call", '"media_content_id": "workshop_hum"'),
    ("log", f'"ts": {datetime(2026, 9, 22, 9, 2, tzinfo=ZONE).timestamp()}'),
    # Home Assistant refuses one, and the chapter's row says so.
    ("refused", '"error": "Playlist breakfast_jazz was not found"'),
    ("post", '"error": "Playlist breakfast_jazz was not found", "failed": true'),
    # A change of look starts no music (Activity would say so).
    ("log", "Variant change → 'Breakfast' · Seated"),
    # The calendar picks the music of the chapter that starts after the booking was put in it.
    ("log", "Music for 'Midday' · Group music"),
    ("call", '"context_uri": "spotify:playlist:choir_classics"'),
    # A chapter change stops what plays, and the volume on its way (left alone, it would have arrived before the end of the tape).
    ("call", '"service": "media_player.media_stop"'),
    ("log", "fade cancelled media_player.foyer"),
    ("call", '"service": "media_player.media_pause"'),
]


async def test_music_is_as_on_0_31(tmp_path, monkeypatch):
    tape = await play("music", script, SETUP, tmp_path=tmp_path, monkeypatch=monkeypatch)
    held("music", tape, EVIDENCE)
