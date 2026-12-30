"""A village hall and its garden, two storylines, for a day and a half: what 0.31.0 did, held to its recording (`tape.py`).

The hall's chapters start by the clock and by the sun, one of them early because it is dark; its look follows the sky and whoever is
there. The garden's have a default beneath them, an end in the evening, and a chapter after midnight that ends at sunrise. The
connection to Home Assistant is lost for twenty minutes in the evening."""

from .tape import TapedSite, held, play, shown
from .tape_sites import Sky, village_hall

LIGHT = {  # what the sensor outside reads: a dull hour or two after noon, and a storm in the late afternoon of the first day
    22: [
        ("00:00", 0),
        ("06:30", 0),
        ("07:30", 200),
        ("09:00", 3000),
        ("12:50", 9000),
        ("13:10", 150),
        ("14:40", 180),
        ("15:00", 6000),
        ("16:50", 4000),
        ("17:10", 45),
        ("18:30", 25),
        ("20:00", 0),
        ("24:00", 0),
    ],
    23: [("00:00", 0), ("06:30", 0), ("07:30", 250), ("09:00", 3500), ("13:00", 9500), ("17:00", 3000), ("20:00", 0), ("24:00", 0)],
}


async def script(site: TapedSite) -> None:
    sky = Sky(site, LIGHT)
    village_hall(site.ha)
    await sky.report()
    await site.begin()
    await site.until("05:10")
    await site.fade_finished("scene.hall_late")
    await sky.until("07:10", 22)
    await site.fade_finished("scene.hall_morning")
    await sky.until("10:20", 22)
    await site.until("10:20:30")
    site.mark("someone comes into the hall, between two ticks")
    await site.state("binary_sensor.hall_motion", "on")
    await site.until("10:24:10")
    site.mark("and leaves")
    await site.state("binary_sensor.hall_motion", "off")
    await sky.until("17:23", 22)
    await site.fade_finished("scene.hall_evening")
    await sky.until("20:10", 22)
    site.mark("the connection is lost for twenty minutes")
    await site.connection(False)
    await site.until("20:30")
    await site.connection(True)
    await site.until("20:35")
    await site.fade_finished("scene.hall_evening")
    await sky.until("22:40", 22)
    await site.fade_finished("scene.hall_late")
    await sky.until("07:10", 23)
    await site.fade_finished("scene.hall_morning")
    await sky.until("17:00", 23)


EVIDENCE = [
    # The site's own loop ticks once a minute, also when nothing happens; and a sensor's change wakes it between two ticks.
    ("log", "Cadence engine starting"),
    ("page", '"now": "2026-09-23T03:33:00-07:00"'),
    ("page", '"now": "2026-09-22T10:20:30-07:00"'),
    ("log", "Variant change → 'Daytime' · In use"),
    # Chapters start by the clock and by the sun, in the hall and in the garden.
    ("log", "Entering 'Morning'"),
    ("log", "Entering 'Daytime'"),
    ("log", "Entering 'Garden evening'"),
    ("log", "Entering 'Dusk'"),
    ("call", "fade_to_scene"),
    # One starts by light, before its sun time.
    ("log", "'Evening' started by light: 45 lx (the sun time was 19:11)"),
    # The garden's default takes over when its evening ends; the night goes on past midnight, until sunrise.
    ("log", "'Garden evening' ended"),
    ("put", '"name": "Gate only", "t": "2026-09-22T23:00:00-07:00"'),
    ("put", '"name": "Small hours", "t": "2026-09-23T00:30:00-07:00"'),
    ("log", "'Small hours' ended"),
    # The connection is lost for twenty minutes, and both looks are sent again.
    ("log", "Lost connection to Home Assistant"),
    ("log", "Connected to"),
    ("log", "Back after 20 minutes: 'Evening'"),
    ("log", "Back after 20 minutes: 'Dusk'"),
    # A page is told each storyline's status.
    ("page", '"type": "status"'),
    ("page", '"storyline": "garden", "type": "status"'),
]


async def test_day_and_night_is_as_on_0_31(tmp_path, monkeypatch):
    tape = await play("day_and_night", script, tmp_path=tmp_path, monkeypatch=monkeypatch)
    shown(tape, EVIDENCE)
    held("day_and_night", tape)
