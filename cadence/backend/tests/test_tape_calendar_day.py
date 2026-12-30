"""A market hall and the square before it, two storylines whose days a calendar decides, from a Tuesday morning to the Thursday morning:
what 0.31.0 did, held to its recording (`tape.py`).

The hall may be given another day until 12:00 ("decide by"), the square until 09:00. Tuesday is not booked until somebody books it at
09:22: in time for the hall, too late for the square. Wednesday is booked from the start, and its rule is edited twice. Thursday begins
while the calendar of bookings does not answer. A condition is switched by an event's title ("Cadence: Market"), another by hand
("Stocktaking").

Cadence ticks once in five minutes here, not once in fifteen seconds: two nights would cost too much otherwise. Each storyline reads the
calendars for itself, as it ticks, once what it read last is fifteen minutes old, and at midnight; whoever goes through the hall's door
wakes a tick between two others."""

from datetime import datetime

from cadence.models import ChapterDef, LampGroup, NamedCondition, RuleCondition, Settings, Template, TemplateRule

from .tape import TapedHA, TapedSite, held, play
from .tape_sites import ZONE, at, lamp_scene, look, place, scene, stored, storyline, together

BOOKINGS, NOTICES = "calendar.hall_bookings", "calendar.town_notices"
DOOR = "binary_sensor.hall_door"
READ = "calendar.get_events"

# ------------------------------------------------------------------------------------- the site


def the_building(ha: TapedHA) -> None:
    """A keypad with eight buttons for the hall's lights and a sensor at its door; two lamps on the square."""
    looks = {"morning": 30, "quiet": 20, "booked": 90, "market": 100, "stock": 70, "evening": 50, "evening_market": 60, "evening_in_use": 80}
    for button, percent in looks.items():
        ha.button(f"scene.hall_{button}", f"switch.hall_{button}_led", ["light.hall_roof", "light.hall_stalls"], percent)
    for lamp in ("light.square_east", "light.square_west"):
        ha.lamp(lamp, friendly_name=lamp)
    ha.set(DOOR, "off", _age_s=7200, device_class="motion")


def booked() -> RuleCondition:
    """Any event on the calendar of bookings."""
    return RuleCondition(kind="calendar", calendars=[BOOKINGS])


def when(condition: str) -> RuleCondition:
    return RuleCondition(kind="named", condition_id=condition)


def the_hall() -> dict:
    """The hall's: five templates, told apart by when their chapters start, and the rules that choose among them. All end in the same
    Evening, whose look goes by who is there, then by whether the market is on."""
    morning = place("morning", at("07:30"))
    templates = {
        "quiet_day": ("Quiet day", place("quiet", at("09:00")), place("evening", at("18:00"))),
        "booked_day": ("Booked day", place("booked", at("11:00")), place("evening", at("19:00"))),
        "long_day": ("Long day", place("booked", at("09:00")), place("evening", at("20:00"))),
        "market_day": ("Market day", place("market", at("10:00")), place("evening", at("19:00"))),
        "stock_day": ("Stocktaking day", place("stock", at("15:00")), place("evening", at("18:00"))),
    }
    rules = [
        TemplateRule(id="stock", name="Stocktaking", template_id="stock_day", conditions=[when("stocktaking")]),
        TemplateRule(id="market", name="Market", template_id="market_day", conditions=[when("market_on")]),
        TemplateRule(id="booked", name="Booked", template_id="booked_day", conditions=[booked()], set_occupied=True, note="Group in"),
        TemplateRule(
            id="weekdays",
            name="Weekdays",
            template_id="quiet_day",
            conditions=[RuleCondition(kind="weekday", weekdays=[0, 1, 2, 3, 4])],
            set_occupied=False,
            note="Quiet day",
        ),
    ]
    saturday = RuleCondition(kind="weekday", weekdays=[5])
    settings = Settings(
        site_name="Market Hall",
        default_template_id="quiet_day",
        rules=rules,
        rule_scan_until="12:00",
        calendars=[BOOKINGS, NOTICES],
        named_conditions=[
            NamedCondition(id="market_on", name="Market on", conditions=[saturday], on_words=["Market"], off_words=["No market"]),
            NamedCondition(id="stocktaking", name="Stocktaking", by_hand=True),
        ],
        motion_entity=DOOR,
        tick_seconds=300,
    )
    evening = [
        look("hall_evening_in_use", "in_use", "In use", motion=True),
        look("hall_evening_market", "market", "Market on", conditions=[when("market_on")]),
        look("hall_evening"),
    ]
    one_look = {"morning": "Morning", "quiet": "Quiet", "booked": "Booked", "market": "Market", "stock": "Stocktaking"}
    documents = stored(
        scene=[
            scene(f"hall_{name}", name, button=f"hall_{name}", lamps=False) for name in (*one_look, "evening", "evening_market", "evening_in_use")
        ],
        chapter=[
            *(ChapterDef(id=id_, name=name, variants=[look(f"hall_{id_}")]) for id_, name in one_look.items()),
            ChapterDef(id="evening", name="Evening", variants=evening),
        ],
        template=[Template(id=id_, name=name, chapters=[morning, *places]) for id_, (name, *places) in templates.items()],
    )
    return {**documents, "settings": {"main": settings.model_dump(mode="json")}}


def the_square() -> dict:
    """The square's: three templates, and looks of its two lamps."""
    early = place("square_early", at("06:30"))
    return stored(
        "square",
        lamp_group=[LampGroup(id="square_lamps", name="Square lamps", entities=["light.square_east", "light.square_west"])],
        lamp_scene=[
            lamp_scene("square_early", "Early", 3000, light__square_east=20, light__square_west=20),
            lamp_scene("square_open", "Open", 4000, light__square_east=60, light__square_west=0),
            lamp_scene("square_stalls", "Stalls", 4000, light__square_east=100, light__square_west=100),
            lamp_scene("square_night", "Night", 2700, light__square_east=10, light__square_west=10),
        ],
        scene=[scene(id_, id_) for id_ in ("square_early", "square_open", "square_stalls", "square_night")],
        chapter=[
            ChapterDef(id="square_early", name="Early", variants=[look("square_early")]),
            ChapterDef(id="square_open", name="Open", variants=[look("square_open")]),
            ChapterDef(id="square_stalls", name="Stalls", variants=[look("square_stalls")]),
            ChapterDef(id="square_night", name="Night", variants=[look("square_night")]),
        ],
        template=[
            Template(id="square_plain", name="Plain square", chapters=[early, place("square_night", at("19:00"))]),
            Template(
                id="square_booked", name="Booked square", chapters=[early, place("square_open", at("09:30")), place("square_night", at("20:00"))]
            ),
            Template(
                id="square_market", name="Market square", chapters=[early, place("square_stalls", at("08:30")), place("square_night", at("21:00"))]
            ),
        ],
    )


SQUARE = Settings(
    default_template_id="square_plain",
    rules=[
        TemplateRule(id="square_market", name="Market outside", template_id="square_market", conditions=[when("market_on")]),
        TemplateRule(id="square_booked", name="Booked outside", template_id="square_booked", conditions=[booked()]),
    ],
    rule_scan_until="09:00",
)
SETUP = {
    "start": datetime(2026, 9, 22, 8, 50, tzinfo=ZONE),
    "documents": together(the_hall(), the_square()),
    "storylines": [storyline("square", "Square", SQUARE, color="#c78a3b", order=1)],
}


# ------------------------------------------------------------------------------------- the three days


async def the_week(site: TapedSite, storyline: str) -> None:
    """The Planner is opened on this week."""
    await site.ask("GET", "/api/days", params={"start": "2026-09-21", "end": "2026-09-27", "storyline": storyline})


async def the_rule_booked_gives(site: TapedSite, template: str) -> None:
    """The rule "Booked" is edited in the app, which reads the settings and saves them whole."""
    await site.ask("GET", "/api/settings")
    settings = site.tape[-1][2]["body"]
    rules = [{**rule, "template_id": template} if rule["id"] == "booked" else rule for rule in settings["rules"]]
    await site.ask("PUT", "/api/settings", json={**settings, "rules": rules})


async def stocktaking(site: TapedSite, day: str, value: bool) -> None:
    await site.ask("PUT", "/api/conditions/stocktaking/by-hand", json={"date": day, "value": value})


async def tuesday(site: TapedSite) -> None:
    await site.until("09:22")
    site.mark("a booking for today: before the hall's 'decide by', after the square's")
    site.calendar_event(BOOKINGS, "2026-09-22", "Flower club", start="2026-09-22T14:00:00-07:00", end="2026-09-22T17:00:00-07:00")
    await site.until("09:23")
    await the_week(site, "main")
    await site.until("09:34")
    site.mark("somebody goes in and out of the hall: a tick fourteen minutes after the tick that read last, and one fifteen minutes after it")
    await site.state(DOOR, "on")
    await site.until("09:35")
    await site.state(DOOR, "off")
    await site.until("09:36")
    await the_week(site, "square")
    await site.until("13:10")
    site.mark("'Cadence: Market' for today, after both have decided")
    site.calendar_event(NOTICES, "2026-09-22", "Cadence: Market")
    await site.until("14:20")
    site.mark("'Stocktaking' is switched on by hand for today, after 'decide by'")
    await stocktaking(site, "2026-09-22", True)


async def wednesday(site: TapedSite) -> None:
    await site.until("07:20", 23)
    await the_week(site, "main")
    await the_week(site, "square")
    await site.until("08:10")
    site.mark("the rule 'Booked' is edited while the day is open: it now gives 'Long day'")
    await the_rule_booked_gives(site, "long_day")
    await site.until("13:10")
    site.mark("and edited back, now that the day is fixed")
    await the_rule_booked_gives(site, "booked_day")


async def the_night_without_bookings(site: TapedSite) -> None:
    await site.until("23:40", 23)
    site.mark("the calendar of bookings stops answering, over midnight")
    site.calendar_answers(BOOKINGS, False)
    await site.until("00:20:20", 24)
    site.mark("somebody goes in and out of the hall: ticks less than a minute after the tick that asked last, and one a minute after it")
    await site.state(DOOR, "on")
    await site.until("00:20:59")
    await site.state(DOOR, "off")
    await site.until("00:21")
    await site.state(DOOR, "on")
    await site.until("00:25")
    await site.state(DOOR, "off")
    await site.until("00:48")
    site.mark("the calendar answers again, but takes four seconds; somebody comes in while the tick waits for it")
    site.calendar_answers(BOOKINGS, True)
    site.answers(READ, after=4)
    await site.until("00:50:01")
    await site.state(DOOR, "on")
    await site.until("00:54")
    site.answers(READ)
    await site.until("00:55")
    await site.state(DOOR, "off")


async def thursday(site: TapedSite) -> None:
    await site.until("07:18", 24)
    site.mark("Home Assistant refuses to read any calendar; somebody comes in meanwhile")
    site.answers(READ, refusing="the calendars are not loaded")
    await site.until("07:21")
    await the_week(site, "main")
    await the_week(site, "square")
    await site.until("07:25:30")
    await site.state(DOOR, "on")
    await site.until("07:30")
    await site.state(DOOR, "off")
    await site.until("07:33")
    site.mark("and reads them again")
    site.answers(READ)
    await site.until("08:12")
    site.mark("'Cadence: Market' for today, while both days are open")
    site.calendar_event(NOTICES, "2026-09-24", "Cadence: Market")
    await site.until("09:20")
    site.mark("'Stocktaking' is switched on by hand for today, before 'decide by', and off again")
    await site.event("cadence_command", {"command": "condition", "name": "Stocktaking", "value": "on"}, user="warden")
    await site.until("09:40")
    await stocktaking(site, "2026-09-24", False)
    await site.until("10:05")


async def script(site: TapedSite) -> None:
    the_building(site.ha)
    site.calendar_event(BOOKINGS, "2026-09-23", "Choir rehearsal")
    site.calendar_event(BOOKINGS, "2026-09-24", "Youth theatre")
    await site.begin()
    await tuesday(site)
    await wednesday(site)
    await the_night_without_bookings(site)
    await thursday(site)


EVIDENCE = [
    # A calendar rule takes a day as it starts, in the hall and on the square; the rule beneath it takes a day that is not booked.
    ("log", "'Booked' takes 2026-09-23: Booked day (calendar: Choir rehearsal)"),
    ("log", "'Booked outside' takes 2026-09-23: Booked square (calendar: Choir rehearsal)"),
    ("put", '"at": "2026-09-23T00:00:00-07:00"'),
    ("log", "'Weekdays' takes 2026-09-22: Quiet day (Tuesday)"),
    # A booking read before "decide by" replaces the day, by the first tick after the Planner's own read, from the next chapter.
    ("log", "2026-09-22: now 'Booked day' (Booked), was 'Quiet day' (Weekdays): calendar: Flower club, from the next chapter"),
    ("put", '"at": "2026-09-22T09:25:00-07:00"'),
    ("put", '"name": "Booked", "t": "2026-09-22T11:00:00-07:00"'),
    # Read after "decide by" it is only said, in Activity and in the Planner.
    ("log", "2026-09-22: the calendar and the rules now give 'Booked square' (Booked outside); today stays as decided"),
    ("http", '"calendar_says": "the calendar and the rules now give \'Booked square\' (Booked outside); today stays as decided"'),
    # One calendar does not answer: the day that starts meanwhile is as last known, until it answers, late.
    ("log", 'The calendar \\"calendar.hall_bookings\\" could not be read'),
    ("log", "'Booked' takes 2026-09-24: Booked day (calendar: Youth theatre), as last known: the calendar could not be read"),
    ("page", '"now": "2026-09-24T00:20:20-07:00"'),
    ("log", 'The calendar \\"calendar.hall_bookings\\" is being read again'),
    ("put", '"from": "On", "t": "2026-09-24T00:50:04-07:00", "to": "In use"'),
    # Every calendar is refused, for a page and for a tick, and they are read again.
    ("refused", '"error": "the calendars are not loaded"'),
    ("log", "The calendars could not be read: the calendars are not loaded"),
    ("log", "The calendars are being read again"),
    # A condition picked by a calendar: before "decide by" it gives the day, after it is only said.
    ("log", "2026-09-24: now 'Market day' (Market), was 'Booked day' (Booked): switched on by the calendar: Cadence: Market, from the next chapter"),
    ("log", "2026-09-24: now 'Market square' (Market outside), was 'Booked square' (Booked outside): switched on by the calendar"),
    ("put", '"name": "Stalls", "t": "2026-09-24T08:30:00-07:00"'),
    ("log", "2026-09-22: the calendar and the rules now give 'Market day' (Market); today stays as decided"),
    # A look goes by the same condition, also on that fixed day.
    ("log", "Entering 'Evening' · Market on"),
    # One switched by hand gives the day before "decide by", and after it too; switched off, the day goes back.
    ("log", "2026-09-24: now 'Stocktaking day' (Stocktaking), was 'Market day' (Market): switched on by hand, from the next chapter"),
    ("log", "2026-09-24: now 'Market day' (Market), was 'Stocktaking day' (Stocktaking): switched on by the calendar: Cadence: Market"),
    ("put", '"name": "Market", "t": "2026-09-24T10:00:00-07:00"'),
    ("log", "2026-09-22: now 'Stocktaking day' (Stocktaking), was 'Booked day' (Booked): switched on by hand, from the next chapter"),
    ("put", '"name": "Stocktaking", "t": "2026-09-22T15:00:00-07:00"'),
    # A rule edited: the open day follows it, a fixed one says so.
    ("log", "2026-09-23: now 'Long day' (Booked), was 'Booked day' (Booked): calendar: Choir rehearsal, from the next chapter"),
    ("put", '"name": "Booked", "t": "2026-09-23T09:00:00-07:00"'),
    ("log", "2026-09-23: the calendar and the rules now give 'Booked day' (Booked); today stays as decided"),
    # The Planner is answered each morning, with the day as it was decided then.
    ("http", '"at": "2026-09-22T08:50:00-07:00"'),
    ("http", '"at": "2026-09-23T00:00:00-07:00", "matched": ["booked", "weekdays"]'),
    ("http", '"at": "2026-09-24T00:00:00-07:00"'),
]


async def test_calendar_day_is_as_on_0_31(tmp_path, monkeypatch):
    tape = await play("calendar_day", script, SETUP, tmp_path=tmp_path, monkeypatch=monkeypatch)
    held("calendar_day", tape, EVIDENCE)
