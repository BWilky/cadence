"""A botanic garden's palm house and its paths, two storylines, for a morning at the app: what 0.31.0 did, held to its recording (`tape.py`).

Somebody sits at the app from nine until noon and uses every page of it, while the lights go on by themselves. Each answer is on the tape in
full, and so is what a change led to: the store's writes, what the next tick sends and says, Home Assistant's own scenes, what the pages
are told. So the changes are made where they show: a day is reset while a chapter of its own is on, lamps are tried in the middle of a
look and of a fade-off, the days are asked for while a tick waits for Home Assistant, and what was read is asked for again after a change.

What the app refuses is asked for as well, with the status it is to answer, in the `REFUSED` lists: `refused` fails when it does not."""

from datetime import date, datetime, timedelta

from pydantic import BaseModel

from cadence.chapters import strip
from cadence.models import (
    AwayConfig,
    Chapter,
    ChapterDef,
    ChapterMusic,
    ChapterOverride,
    DayPlan,
    LampColour,
    LampGroup,
    LampScene,
    MusicAction,
    MusicChoice,
    NamedCondition,
    PresenceConfig,
    RuleCondition,
    Settings,
    SkyConfig,
    Template,
    TemplateRule,
    TimeoutBand,
)

from .tape import TapedHA, TapedSite, held, play
from .tape_sites import ZONE, at, lamp_scene, look, place, scene, stored, storyline, together

# ------------------------------------------------------------------------------------- the site

TODAY, SUNDAY = "2026-09-22", "2026-10-04"  # (today is a Tuesday)
BENCH, FERN, ORCHID, POTTING = "light.bench_lamp", "light.fern_lamp", "light.orchid_case", "light.potting_lamp"
OLD_CASE = "light.old_case"  # in a group still, though Home Assistant has no such lamp any more
PUMP = "switch.mist_pump"
GATE, ARCH = "light.gate_lamp", "light.arch_lamp"
POND = "light.pond_lamp"
BOOKINGS, STAFF = "calendar.garden_bookings", "calendar.garden_staff"
FROST, PATHS_MOTION, PALM_MOTION = "binary_sensor.frost_warning", "binary_sensor.paths_motion", "binary_sensor.palm_motion"
PLAYER, SPOTIFY, LIGHT = "media_player.palm_house", "media_player.garden_spotify", "sensor.garden_light"


def the_building(ha: TapedHA) -> None:
    """A keypad in the palm house, whose button for a party sets the lamp among the ferns too, and one for the paths; lamps, a pump that
    makes mist, two calendars, a player, and sensors for frost, for light and for people."""
    for button, percent in {"opening": 50, "tour": 80, "quiet": 20, "sale": 100, "night": 5}.items():
        ha.button(f"scene.palm_{button}", f"switch.palm_{button}_led", ["light.palm_ceiling"], percent, keypad="palm")
    ha.button("scene.palm_party", "switch.palm_party_led", ["light.palm_ceiling", FERN], 100, keypad="palm")
    for button, percent in {"open": 60, "closed": 20, "off": 0}.items():
        ha.button(f"scene.paths_{button}", f"switch.paths_{button}_led", ["light.path_posts"], percent, keypad="paths")
    for lamp in (BENCH, FERN, POTTING, GATE, ARCH, POND):
        ha.lamp(lamp, friendly_name=lamp)
    ha.lamp(ORCHID, "on", modes=("color_temp", "hs"), brightness=128, friendly_name="Orchid case")
    ha.set("switch.paths_off_led", "on", friendly_name="switch.paths_off_led")  # (the paths are dark, and their keypad shows it)
    ha.switch(PUMP)
    ha.player(PLAYER)
    for sensor in (FROST, PATHS_MOTION, PALM_MOTION):
        ha.set(sensor, "off", _age_s=7200)
    for calendar in (BOOKINGS, STAFF):
        ha.set(calendar, "off")
    ha.set(LIGHT, "6000", device_class="illuminance", unit_of_measurement="lx")


def the_calendars(site: TapedSite) -> None:
    site.calendar_event(BOOKINGS, "2026-09-24", "School visit: year four")
    timed = {"start": "2026-09-26T10:00:00-07:00", "end": "2026-09-26T15:00:00-07:00"}
    site.calendar_event(BOOKINGS, "2026-09-26", "Plant sale", location="The palm house", description="Bring boxes", **timed)
    site.calendar_event(BOOKINGS, "2026-09-27", "School visit: family day")  # (a Sunday: two rules have it)
    site.calendar_event(BOOKINGS, "2026-09-30", "School visit: year two")
    site.calendar_event(STAFF, "2026-09-30", "Cadence: No school")  # (it is off after all)
    site.calendar_event(STAFF, "2026-10-02", "Cadence: School visit")  # (nobody has booked it)
    site.calendar_event(STAFF, "2026-10-03", "Cadence: Snow")  # (a word that no condition has)
    site.calendar_event(BOOKINGS, "2026-10-08", "Wedding of two gardeners")


def named(condition: str) -> RuleCondition:
    return RuleCondition(kind="named", condition_id=condition)


SCHOOLS = TemplateRule(
    id="schools", name="Schools", template_id="school_day", conditions=[named("school_visit")], set_occupied=True, note="Put the clipboards out"
)
WEDDINGS = TemplateRule(
    id="weddings", name="Weddings", template_id="open_day", conditions=[RuleCondition(calendars=[BOOKINGS], terms=["wedding"])], enabled=False
)
SUNDAYS = TemplateRule(id="sundays", name="Sundays", template_id="quiet_sunday", conditions=[RuleCondition(kind="weekday", weekdays=[6])])
FREEZES = RuleCondition(kind="entity", entity_id=FROST)
FROSTS = TemplateRule(id="frosts", name="Frosts", conditions=[FREEZES])  # (nothing runs then)
COLD_DAYS = TemplateRule(id="cold_days", name="Cold days", conditions=[named("cold")])  # (nobody has saved it)

OPEN_DAY = Template(
    id="open_day",
    name="Open day",
    chapters=[place("opening", at("08:30")), place("tour", at("10:30")), place("quiet_hour", at("11:30")), place("late", at("17:00"))],
    default_chapter="night",
)


def lamps_of(id_: str, name: str, kelvin: int, bench: int, fern: int, orchid: int, mist: int) -> LampScene:
    return lamp_scene(id_, name, kelvin, **{BENCH: bench, FERN: fern, ORCHID: orchid, PUMP: mist})


def the_palm_house() -> dict:
    """The palm house's: Opening, a Tour that comes up over ten minutes, puts its lights back and has music of its own for schools, a
    Quiet hour and Late; Night beneath them. A school's day and a Sunday have templates of their own, and a plant sale has a day of its
    own on the 26th."""
    guide = MusicAction(kind="play_playlist", entity_id=PLAYER, label="Garden guide", media_content_id="garden_guide")
    birds = MusicAction(kind="play_playlist", entity_id=PLAYER, label="Birdsong", media_content_id="birdsong")
    tour_music = ChapterMusic(plays=[guide], choices=[MusicChoice(id="school", name="For schools", when=[named("school_visit")], plays=[birds])])
    settings = Settings(
        site_name="Botanic Garden",
        default_template_id="open_day",
        rules=[SCHOOLS, WEDDINGS, SUNDAYS, FROSTS],
        rule_scan_until="11:30",
        calendars=[BOOKINGS, STAFF],
        named_conditions=[
            NamedCondition(
                id="school_visit",
                name="School visit",
                conditions=[RuleCondition(calendars=[BOOKINGS], terms=["school"])],
                on_words=["School visit"],
                off_words=["No school"],
            ),
            NamedCondition(id="members", name="Members' evening", by_hand=True),
            NamedCondition(id="cold", name="Cold weekday", conditions=[RuleCondition(kind="weekday", weekdays=[0, 1, 2, 3, 4]), FREEZES]),
        ],
        sky=SkyConfig(lux_entity=LIGHT),
        tick_seconds=60,
    )
    school = [place("opening", at("08:30")), place("tour", at("09:45")), place("quiet_hour", at("13:00"), end=at("15:00"))]
    looks = ("opening", "tour", "quiet", "sale", "night")
    documents = stored(
        lamp_group=[
            LampGroup(id="benches", name="Bench lamps", entities=[BENCH, FERN, PUMP], min_percent=5),
            LampGroup(id="cases", name="Display cases", entities=[ORCHID, OLD_CASE], leave_alone=True),
        ],
        lamp_scene=[
            lamps_of("opening", "Opening lamps", 3000, 40, 30, 50, 0),
            lamps_of("tour", "Tour lamps", 4000, 70, 80, 90, 100),
            lamps_of("quiet", "Quiet lamps", 2700, 15, 10, 20, 0),
            lamps_of("sale", "Sale lamps", 4500, 100, 100, 60, 0),
            lamps_of("night", "Night lamps", 2700, 0, 5, 0, 0),
            lamps_of("winter", "Winter lamps", 2700, 60, 60, 60, 0),
        ],
        scene=[
            *(scene(name, f"Palm {name}", button=f"palm_{name}") for name in looks),
            scene("party", "Evening party", button="palm_party", lamps=False),
            scene("winter", "Winter evening"),
        ],
        chapter=[
            ChapterDef(id="opening", name="Opening", variants=[look("opening")]),
            ChapterDef(id="tour", name="Tour", fade_minutes=10, variants=[look("tour")], on_hand_change="put_back", music=tour_music),
            ChapterDef(id="quiet_hour", name="Quiet hour", variants=[look("quiet")]),
            ChapterDef(id="late", name="Late", variants=[look("quiet")]),
            ChapterDef(id="sale", name="Plant sale", variants=[look("sale")]),
            ChapterDef(id="night", name="Night", variants=[look("night")]),
            ChapterDef(id="lantern_walk", name="Lantern walk", variants=[look("winter")]),
        ],
        template=[
            OPEN_DAY,
            Template(id="school_day", name="School day", chapters=school),
            Template(
                id="quiet_sunday",
                name="Quiet Sunday",
                chapters=[place("quiet_hour", at("10:00"), end=at("16:00"))],
                default_chapter="night",
                unnamed_lamps="default",
            ),
            Template(id="away_lights", name="Away lights", chapters=[place("night", at("00:00"))]),
            Template(id="lantern_day", name="Lantern day", chapters=[place("late", at("08:00"))]),
        ],
    )
    sale = [place("sale", at("09:00")), place("quiet_hour", at("16:00"), end=at("17:00"))]
    days = [
        DayPlan(date="2026-09-25", template_id="quiet_sunday", notes="The boiler is serviced"),
        DayPlan(date="2026-09-26", chapters=sale, default_chapter="night", occupied=True, notes="Tables in the hall"),
    ]
    return {**documents, "plan": planned(*days), "settings": {"main": settings.model_dump(mode="json")}}


def planned(*days: DayPlan) -> dict:
    """Planned days as the store keeps them, each under its date."""
    return {day.date: stored(plan=[_Dated(day)])["plan"][day.date] for day in days}


class _Dated:
    """A planned day with an `id`, which `stored` goes by: a day has its date for one."""

    def __init__(self, day: DayPlan) -> None:
        self.id, self.model_dump = day.date, day.model_dump


def the_paths() -> dict:
    """The paths' day runs only when somebody is there, and looks otherwise on a day that does not count as occupied. On the 28th people
    watch moths there until long after midnight."""
    presence = PresenceConfig(
        enabled=True, sensor=PATHS_MOTION, timeouts=[TimeoutBand(start="00:00", minutes=10)], off_scene_id="paths_off", fade_off_minutes=5
    )
    small_hours = place("small_hours", at("00:30", after_midnight=True), end=at("02:00"))
    moths = [place("paths_daytime", at("08:00")), place("moth_watch", at("21:00")), small_hours]
    documents = stored(
        "paths",
        lamp_group=[LampGroup(id="path_lamps", name="Path lamps", entities=[GATE, ARCH])],
        lamp_scene=[
            lamp_scene("paths_open", "Paths open lamps", 3500, **{GATE: 70, ARCH: 60}),
            lamp_scene("paths_closed", "Paths closed lamps", 2700, **{GATE: 20, ARCH: 0}),
            lamp_scene("paths_off", "Paths off lamps", 2700, **{GATE: 0, ARCH: 0}),
        ],
        scene=[
            *(scene(f"paths_{name}", f"Paths {name}", button=f"paths_{name}") for name in ("open", "closed", "off")),
            scene("paths_party", "Garden party", button="palm_party", lamps=False),
        ],
        chapter=[
            ChapterDef(id="paths_daytime", name="Daytime", variants=[look("paths_open", "open", "Open", occupied=True), look("paths_closed")]),
            ChapterDef(id="moth_watch", name="Moth watch", variants=[look("paths_closed")]),
            ChapterDef(id="small_hours", name="Small hours", variants=[look("paths_closed")]),
        ],
        template=[Template(id="paths_day", name="Paths day", chapters=[place("paths_daytime", at("08:00"))], presence=presence)],
    )
    return {**documents, "plan:paths": planned(DayPlan(date="2026-09-28", chapters=moths))}


SETUP = {
    "start": datetime(2026, 9, 22, 8, 55, tzinfo=ZONE),
    "documents": together(the_palm_house(), the_paths()),
    "storylines": [storyline("paths", "Garden Paths", Settings(default_template_id="paths_day"), color="#7fb16d", order=1)],
}


# ------------------------------------------------------------------------------------- what the app is asked


async def ask(site: TapedSite, method: str, path: str, json: object = None) -> object:
    """A request that is answered: its answer."""
    await site.ask(method, path, **({} if json is None else {"json": json}))
    answer = site.tape[-1][2]
    assert answer["status"] == 200, answer
    return answer["body"]


async def refused(site: TapedSite, requests: list[tuple]) -> None:
    """Requests the app does not carry out, each with the status it answers."""
    for status, method, path, *body in requests:
        await site.ask(method, path, **({"json": body[0]} if body else {}))
        answer = site.tape[-1][2]
        assert answer["status"] == status, answer


async def days(site: TapedSite, first: str, last: str, storyline: str = "") -> object:
    whose = f"&storyline={storyline}" if storyline else ""
    return await ask(site, "GET", f"/api/days?start={first}&end={last}{whose}")


async def save_settings(site: TapedSite, **changed: object) -> None:
    """The Settings page: it reads what is stored, and saves all of it with what somebody changed."""
    settings = await ask(site, "GET", "/api/settings")
    await ask(site, "PUT", "/api/settings", {**settings, **changed})


def body(document: BaseModel) -> dict:
    """A document as a page sends it: a template or a day with the places of its chapters alone."""
    return strip(document.model_dump(mode="json"))


def rule_from(rule: TemplateRule, first: str, last: str) -> dict:
    return {"rule": body(rule), "start": first, "end": last}


NO_DAY = "2026-13-01"
LONG = [f"{date(2026, 10, 1) + timedelta(days=n)}" for n in range(63)]

REFUSED_DAYS = [
    (400, "GET", f"/api/days?start={TODAY}&end={NO_DAY}"),
    (400, "GET", f"/api/days?start={TODAY}&end=2026-09-21"),
    (400, "GET", f"/api/days?start={TODAY}&end=2026-11-24"),
    (400, "POST", "/api/templates/preview", {"template": body(OPEN_DAY), "day": NO_DAY}),
    (400, "PUT", f"/api/plans/{TODAY}", body(DayPlan(date="2026-09-23"))),
    (400, "PUT", f"/api/plans/{TODAY}", body(DayPlan(date=TODAY, chapters=[place("no_such_chapter", at("10:00"))]))),
    (400, "POST", f"/api/plans/{NO_DAY}/detach"),
    (400, "POST", f"/api/plans/{NO_DAY}/reset"),
    (400, "POST", f"/api/plans/{NO_DAY}/occupied", {"occupied": True}),
    (422, "POST", f"/api/plans/{TODAY}/occupied", {"occupied": "perhaps"}),
    (400, "POST", "/api/plans/copy", {"source": NO_DAY, "targets": [TODAY]}),
    (400, "POST", "/api/plans/copy", {"source": "2026-09-26", "targets": [TODAY, NO_DAY]}),
    (400, "POST", "/api/plans/copy", {"source": "2026-09-26", "targets": LONG}),
    (400, "POST", f"/api/plans/{NO_DAY}/template", {"template_id": "school_day"}),
    (400, "POST", "/api/plans/2026-10-06/template", {"template_id": "no_such_template"}),
    (400, "POST", "/api/plans/2026-09-26/template", {"template_id": "open_day"}),
    (422, "POST", "/api/plans/2026-10-06/template", {}),
]
REFUSED_RULES = [
    (400, "POST", "/api/rules/preview", rule_from(SCHOOLS, NO_DAY, "2026-10-01")),
    (400, "POST", "/api/rules/preview", rule_from(SCHOOLS, "2026-10-01", "2026-09-30")),
    (400, "POST", "/api/rules/preview", rule_from(SCHOOLS, "2026-10-01", "2027-10-03")),
    (400, "POST", "/api/rules/try-event", {"title": "School visit", "calendar": "calendar.somewhere_else"}),
    (400, "POST", "/api/rules/try-event", {"title": "School visit", "date": NO_DAY}),
]
REFUSED_SWITCHES = [
    (400, "GET", f"/api/conditions/by-hand?from={NO_DAY}"),
    (400, "GET", "/api/conditions/by-hand?days=0"),
    (404, "PUT", "/api/conditions/no_such_condition/by-hand", {"date": TODAY, "value": True}),
    (422, "PUT", "/api/conditions/members/by-hand", {"date": TODAY}),
    (422, "PUT", "/api/conditions/members/by-hand", {"date": TODAY, "value": "on"}),
    (400, "PUT", "/api/conditions/members/by-hand", {"date": NO_DAY, "value": True}),
    (400, "PUT", "/api/conditions/members/by-hand", {"date": "2026-09-14", "value": True}),
]
REFUSED_LAMPS = [
    (400, "PUT", "/api/lamp-groups/benches", body(LampGroup(id="cases", name="Display cases"))),
    (400, "PUT", "/api/lamp-groups/shelves", body(LampGroup(id="shelves", name="Shelves", entities=[POTTING, BENCH]))),
    (400, "PUT", "/api/lamp-groups/shelves", body(LampGroup(id="shelves", name="Shelves", entities=[GATE]))),
    (400, "PUT", "/api/lamp-groups/shelves?storyline=paths", body(LampGroup(id="shelves", name="Shelves", entities=[ORCHID]))),
    (400, "PUT", "/api/lamp-groups/shelves", body(LampGroup(id="shelves", name="Shelves", entities=["switch.paths_off_led"]))),
    (409, "PUT", "/api/lamp-groups/path_lamps", body(LampGroup(id="path_lamps", name="Path lamps"))),
    (422, "PUT", "/api/lamp-groups/shelves", {"id": "shelves", "name": "Shelves", "entities": [PLAYER]}),
    (400, "PUT", "/api/lamp-scenes/tour", body(LampScene(id="quiet", name="Quiet lamps"))),
    (409, "PUT", "/api/lamp-scenes/paths_open", body(LampScene(id="paths_open", name="Paths open lamps"))),
    (409, "DELETE", "/api/lamp-scenes/tour"),
    (400, "POST", "/api/lamps/preview", {"levels": {BENCH: {"brightness": 20}, "light.palm_ceiling": {"brightness": 50}, GATE: {"brightness": 50}}}),
    (422, "POST", "/api/lamps/preview", {"levels": {BENCH: {"brightness": 101}}}),
    (400, "POST", "/api/lamp-scenes/try", body(lamp_scene("draft", "Autumn colours", 3000, **{BENCH: 20, "light.palm_ceiling": 50}))),
]
REFUSED_PAGES = [
    (400, "PUT", "/api/scenes/tour", body(scene("quiet", "Palm quiet"))),
    (400, "PUT", "/api/scenes/new_look", body(scene("new_look", "New look"))),
    (409, "DELETE", "/api/scenes/tour"),
    (404, "POST", "/api/scenes/no_such_scene/test"),
    (400, "PUT", "/api/templates/open_day", body(Template(id="school_day", name="School day"))),
    (400, "PUT", "/api/templates/twice", body(Template(id="twice", name="Twice", chapters=[place("tour", at("10:00")), place("tour", at("11:00"))]))),
    (409, "DELETE", "/api/templates/open_day"),
    (409, "DELETE", "/api/templates/school_day"),
    (409, "DELETE", "/api/templates/away_lights"),
    (400, "PUT", "/api/chapters/tour", body(ChapterDef(id="late", name="Late"))),
    (400, "PUT", "/api/chapters/new_chapter", body(ChapterDef(id="new_chapter", name=" "))),
    (409, "DELETE", "/api/chapters/night"),
    (400, "POST", "/api/engine/apply", {"chapter_id": "no_such_chapter"}),
    (400, "POST", "/api/engine/switch", {"mode": "perhaps"}),
    (404, "GET", "/api/ha/state/light.nowhere"),
    (404, "GET", "/api/status?storyline=nowhere"),
]
REFUSED_AWAY = [
    (400, "POST", "/api/away/periods", {"start": "soon", "end": "2026-10-12"}),
    (400, "POST", "/api/away/periods", {"start": "2026-10-12", "end": "2026-10-10"}),
    (400, "POST", "/api/away/periods", {"start": "2026-09-20", "end": "2026-09-21"}),
    (400, "POST", "/api/away/periods", {"start": "2026-10-10", "end": "2027-10-11"}),
    (404, "DELETE", "/api/away/periods/no_such_period"),
]
REFUSED_STORYLINES = [
    (400, "POST", "/api/storylines", {"name": "  "}),
    (400, "POST", "/api/storylines", {"name": "garden paths"}),
    (400, "POST", "/api/storylines", {"name": "Lily Pond", "color": "blue"}),
    (404, "PUT", "/api/storylines/lily_pond", {"name": "Lily Pool"}),
    (404, "GET", "/api/storylines/lily_pond/contents"),
    (404, "DELETE", "/api/storylines/lily_pond"),
    (400, "PUT", "/api/storylines/main", {"color": "#336699"}),
    (400, "PUT", "/api/storylines/main", {"dry_run": True}),
    (400, "GET", "/api/storylines/main/contents"),
    (400, "DELETE", "/api/storylines/main"),
]


# ------------------------------------------------------------------------------------- the morning


async def before_home_assistant(site: TapedSite) -> None:
    site.mark("Cadence has started and Home Assistant has not answered yet; a page is open already")
    for page in ("health", "status", "sky/reading", "rules/coming", "lamps/live", "spotify/devices"):
        await ask(site, "GET", f"/api/{page}")
    await days(site, TODAY, "2026-09-24")


async def the_pages(site: TapedSite) -> None:
    site.mark("every page is opened")
    whole_site = ("health", "storylines", "seeds", "ha/entities?domain=light&search=LAMP", f"ha/state/{ORCHID}", "log?limit=5")
    for page in whole_site:
        await ask(site, "GET", f"/api/{page}")
    own = ("status", "settings", "scenes", "templates", "chapters", "template-runs", "template-outlook", "lamp-groups", "lamp-scenes", "lamps/live")
    for page in own:
        await ask(site, "GET", f"/api/{page}")
        await ask(site, "GET", f"/api/{page}?storyline=paths")
    await ask(site, "GET", "/api/log?limit=5&only=true&storyline=paths")
    await ask(site, "GET", "/api/sky/reading")
    await ask(site, "GET", f"/api/plans/{TODAY}")
    await ask(site, "GET", "/api/plans/2026-09-25")


async def away_is_set_up(site: TapedSite) -> None:
    site.mark("Away is asked for before it is set up, then set up on the Settings page; holidays are put in, from both storylines")
    await ask(site, "GET", "/api/away")
    holiday = {"start": "2026-10-10", "end": "2026-10-12", "note": "Autumn holiday"}
    await refused(site, [(400, "POST", "/api/away/periods", holiday)])
    away = AwayConfig(template_id="away_lights", sensor=PALM_MOTION, timeouts=[TimeoutBand(start="00:00", minutes=10)], fade_back_minutes=2)
    await save_settings(site, away=body(away))
    await ask(site, "POST", "/api/away/periods", holiday)
    await ask(site, "GET", "/api/away?storyline=paths")
    await ask(site, "POST", "/api/away/periods?storyline=paths", {"start": "2026-10-13", "end": "2026-10-13", "note": "New gravel"})
    await ask(site, "POST", "/api/away/periods", {"start": "2026-10-15", "end": "2026-10-15"})
    gone = site.tape[-1][2]["body"]["periods"][-1]["id"]
    await site.until("09:02:20")
    await ask(site, "DELETE", f"/api/away/periods/{gone}")
    await refused(site, REFUSED_AWAY)


async def the_weeks_ahead(site: TapedSite) -> None:
    site.mark("the Planner is opened, four weeks of it, in both storylines")
    await days(site, "2026-09-21", "2026-10-18")
    await days(site, "2026-09-21", "2026-10-18", "paths")
    site.mark("a template is changed in the editor, and drawn there before it is saved")
    draft = OPEN_DAY.model_copy(update={"chapters": [*OPEN_DAY.chapters[:2], place("sale", at("14:00"), end=at("15:30"))]})
    await ask(site, "POST", "/api/templates/preview", {"template": body(draft), "day": "2026-09-24"})
    await ask(site, "POST", "/api/templates/preview", {"template": body(draft.model_copy(update={"default_chapter": None}))})
    await refused(site, REFUSED_DAYS)


async def the_rules(site: TapedSite) -> None:
    site.mark("the rules are checked: the days one would take, what they make of an event, and what they made of the calendars")
    for rule in (SCHOOLS, FROSTS, SUNDAYS, COLD_DAYS):
        await ask(site, "POST", "/api/rules/preview", rule_from(rule, TODAY, "2026-10-08"))
    for event in (
        {"title": "School visit: year one"},
        {"title": "School visit: year one", "calendar": STAFF, "date": "2026-09-27"},
        {"title": "cadence: school visit", "calendar": STAFF},
        {"title": "Wedding", "location": "The palm house", "description": "At noon", "all_day": False},
    ):
        await ask(site, "POST", "/api/rules/try-event", event)
    await ask(site, "GET", "/api/rules/coming")
    site.mark("and those of the paths, which have none")
    await ask(site, "POST", "/api/rules/try-event?storyline=paths", {"title": "Cadence: No school"})
    await ask(site, "GET", "/api/rules/coming?storyline=paths")
    await refused(site, REFUSED_RULES)


async def a_booking(site: TapedSite) -> None:
    site.mark("a school books the 1st of October: the coming matches have it once the calendars have been read again, for the Planner here")
    site.calendar_event(BOOKINGS, "2026-10-01", "School visit: year six")
    await ask(site, "GET", "/api/rules/coming")
    await days(site, "2026-09-30", "2026-10-02")
    await ask(site, "GET", "/api/rules/coming")
    site.mark("somebody switches the condition off for that day, twice, and back; and another one on for tomorrow")
    for value in (False, False):
        await ask(site, "PUT", "/api/conditions/school_visit/by-hand", {"date": "2026-10-01", "value": value})
    await days(site, "2026-10-01", "2026-10-01")
    await ask(site, "GET", "/api/rules/coming")
    await ask(site, "POST", "/api/rules/preview", rule_from(SCHOOLS, "2026-09-30", "2026-10-02"))
    await site.until("09:12:20")
    await ask(site, "PUT", "/api/conditions/members/by-hand?storyline=paths", {"date": "2026-09-23", "value": True})
    await ask(site, "GET", "/api/conditions/by-hand?from=2026-09-20&days=99")
    await ask(site, "PUT", "/api/conditions/school_visit/by-hand", {"date": "2026-10-01", "value": None})
    await ask(site, "GET", "/api/conditions/by-hand?from=2026-09-23&days=20&storyline=paths")
    await ask(site, "GET", "/api/conditions/by-hand")
    await refused(site, REFUSED_SWITCHES)

    await site.until("09:14:20")
    site.mark("the staff's calendar does not answer for two minutes")
    site.calendar_answers(STAFF, False)
    await days(site, "2026-09-30", "2026-10-02")
    await ask(site, "GET", "/api/rules/coming")
    await ask(site, "POST", "/api/rules/preview", rule_from(SCHOOLS, "2026-09-30", "2026-10-02"))
    await site.until("09:16:20")
    site.calendar_answers(STAFF, True)
    await days(site, "2026-09-30", "2026-10-02")


async def a_day_of_its_own(site: TapedSite) -> None:
    await site.until("09:24:20")
    site.mark("today gets chapters of its own, twice asked for, and its Quiet hour is put at half past nine")
    own = await ask(site, "POST", f"/api/plans/{TODAY}/detach")
    await ask(site, "POST", f"/api/plans/{TODAY}/detach")
    next(chapter for chapter in own["chapters"] if chapter["id"] == "quiet_hour")["start"]["time"] = "09:30"
    await ask(site, "PUT", f"/api/plans/{TODAY}", strip(own))
    await days(site, TODAY, TODAY)

    await site.until("09:34:20")
    site.mark("Quiet hour is on; today is put back on its template, and Home Assistant takes four seconds to press the scene of Opening")
    site.answers("scene.turn_on", after=4)
    await ask(site, "POST", f"/api/plans/{TODAY}/reset")
    await site.until("09:34:21")
    site.mark("a page asks for the days while the tick waits for that, and somebody makes the 4th of October a day that is not occupied")
    site.answers("calendar.get_events", after=1)
    await days(site, TODAY, "2026-09-23")
    site.answers("calendar.get_events")
    await ask(site, "POST", f"/api/plans/{SUNDAY}/occupied", {"occupied": False})
    await site.until("09:34:30")
    await days(site, TODAY, TODAY)
    site.answers("scene.turn_on")

    await site.until("09:38:20")
    site.mark("the day of the plant sale is copied onto today and two others: its look comes up; and then all of it is taken back")
    await ask(site, "POST", "/api/plans/copy", {"source": "2026-09-26", "targets": [TODAY, "2026-09-25", "2026-09-26", "2026-10-06"]})
    await days(site, "2026-09-25", "2026-09-26")
    await site.until("09:40:20")
    await ask(site, "POST", f"/api/plans/{TODAY}/reset")
    await ask(site, "POST", f"/api/plans/{TODAY}/occupied", {"occupied": None})
    await ask(site, "POST", "/api/plans/2026-09-25/reset")
    await ask(site, "DELETE", "/api/plans/2026-10-06")
    await ask(site, "DELETE", "/api/plans/2026-10-06")
    await ask(site, "POST", "/api/plans/2026-10-06/reset")

    await site.until("09:42:20")
    site.mark("the day that is not occupied gets chapters of its own, and so it is; then it is left to itself again")
    await ask(site, "POST", f"/api/plans/{SUNDAY}/detach")
    await days(site, SUNDAY, SUNDAY)
    await ask(site, "POST", f"/api/plans/{SUNDAY}/reset")
    for occupied in (None, True):
        await ask(site, "POST", f"/api/plans/{SUNDAY}/occupied", {"occupied": occupied})
    site.mark("a day with changes to its template's chapters gets them as chapters of its own, and is copied; so is a day of the paths")
    changes = [
        ChapterOverride(chapter_id="opening", variant_key="on"),
        ChapterOverride(chapter_id="tour", start=at("11:15"), variant_key="on"),
        ChapterOverride(chapter_id="quiet_hour", enabled=False),
        ChapterOverride(chapter_id="lantern_walk", variant_key="on"),  # (of a template the day had before)
    ]
    changed_day = DayPlan(date="2026-10-07", chapter_overrides=changes, extra_chapters=[place("sale", at("14:00"))])
    await ask(site, "PUT", "/api/plans/2026-10-07", body(changed_day))
    await ask(site, "POST", "/api/plans/copy", {"source": "2026-10-07", "targets": ["2026-10-09"]})
    await ask(site, "POST", "/api/plans/2026-10-07/detach")
    await ask(site, "POST", "/api/plans/2026-09-30/detach?storyline=paths")
    for source, target in (("2026-09-30", "2026-10-02"), ("2026-10-01", "2026-10-03")):  # (chapters of its own, and a template's)
        await ask(site, "POST", "/api/plans/copy?storyline=paths", {"source": source, "targets": [target]})
    site.mark("the 5th of October is given another template, and back")
    await ask(site, "POST", "/api/plans/2026-10-05/template", {"template_id": "school_day"})
    await ask(site, "POST", "/api/plans/2026-10-05/template", {"template_id": None})


async def a_day_a_rule_takes(site: TapedSite) -> None:
    await site.until("09:46:20")
    site.mark("a school is at the door: somebody switches the condition on for today, and its rule takes the day")
    await ask(site, "PUT", "/api/conditions/school_visit/by-hand", {"date": TODAY, "value": True})
    await days(site, TODAY, TODAY)
    await site.until("09:48:20")
    site.mark("today is put back on its template: the rule takes it again")
    await ask(site, "POST", f"/api/plans/{TODAY}/reset")
    await ask(site, "GET", f"/api/plans/{TODAY}")
    await site.until("09:52:20")
    site.mark("the school was for tomorrow: the condition goes by its own rules again")
    await ask(site, "PUT", "/api/conditions/school_visit/by-hand", {"date": TODAY, "value": None})
    await days(site, TODAY, TODAY)
    await site.until("09:53:20")
    site.mark("the look of the school's Tour would stay until the next chapter: somebody starts Opening")
    await ask(site, "POST", "/api/engine/apply", {"chapter_id": "opening"})


async def the_empty_paths(site: TapedSite) -> None:
    await site.until("10:00:20")
    site.mark("somebody walks along the paths")
    await site.state(PATHS_MOTION, "on")
    await site.until("10:02:20")
    site.mark("today is made a day that does not count as occupied there, which has another look; then left to itself again")
    await ask(site, "POST", f"/api/plans/{TODAY}/occupied?storyline=paths", {"occupied": False})
    await days(site, TODAY, TODAY, "paths")
    await site.until("10:04:20")
    await ask(site, "POST", f"/api/plans/{TODAY}/occupied?storyline=paths", {"occupied": None})
    await site.until("10:05:20")
    await site.state(PATHS_MOTION, "off")
    await site.until("10:17:20")
    site.mark("the paths fade off; somebody moves a slider in the lamps' editor, and the fade-off stops")
    await ask(site, "POST", "/api/lamps/preview?storyline=paths", {"levels": {ARCH: {"brightness": 45}}})
    await site.until("10:29:20")
    site.mark("they fade off again; somebody presses Try it")
    await ask(site, "POST", "/api/lamp-scenes/try?storyline=paths", body(lamp_scene("paths_draft", "Lanterns", 3000, **{GATE: 35})))


async def the_lamp_editor(site: TapedSite) -> None:
    await site.until("10:33:20")
    site.mark("the lamps' editor is opened while Tour comes up; sliders are moved, one of them for a lamp that is not there")
    await ask(site, "GET", "/api/lamps/live")
    green = {"brightness": 30, "colour": {"hs": [120, 60]}}
    levels = {BENCH: {"brightness": 3}, ORCHID: green, PUMP: {"brightness": 0}, OLD_CASE: {"brightness": 50}}
    await ask(site, "POST", "/api/lamps/preview", {"levels": levels})
    await ask(site, "POST", "/api/lamps/preview", {"levels": {BENCH: {"brightness": 60}}})
    await ask(site, "POST", "/api/lamps/preview", {"levels": {OLD_CASE: {"brightness": 50}}})
    await site.until("10:36:20")
    site.mark("somebody dims the orchid case, which is left alone then")
    await site.state(ORCHID, "on", brightness=51)
    await ask(site, "GET", "/api/lamps/live")

    await site.until("10:40:20")
    await site.fade_finished("scene.palm_tour")
    await site.until("10:42:20")
    site.mark("Tour is up; somebody presses Try it, and the lamp among the ferns does nothing for the first five seconds")
    autumn = lamp_scene("autumn", "Autumn colours", 3000, **{BENCH: 55, FERN: 45})
    site.deaf(FERN)
    await ask(site, "POST", "/api/lamp-scenes/try", body(autumn))
    await ask(site, "POST", "/api/lamp-scenes/try", body(lamp_scene("autumn", "Autumn colours", 3000)))
    await site.until("10:42:25")
    site.deaf(FERN, False)
    await site.until("10:42:40")
    await refused(site, REFUSED_LAMPS)
    await site.until("10:44:20")
    site.mark("somebody leaves the editor, and applies the chapter again: the look has its lamps back")
    await ask(site, "POST", "/api/engine/apply", {})
    await ask(site, "GET", "/api/lamps/live")

    await site.until("10:46:20")
    site.mark("lamp scenes are taken from the lamps as they are, held against what is stored, and saved, one of them twice")
    tour = lamps_of("tour", "Tour lamps", 4000, 70, 80, 90, 100)
    grabbed = (await ask(site, "POST", "/api/lamp-scenes/grab", body(tour)))["scene"]
    await ask(site, "POST", "/api/lamp-scenes/diff", grabbed)
    await ask(site, "POST", "/api/lamp-scenes/diff", {**body(tour), "tone": {"kelvin": 2200}})  # (warmer than a lamp can be)
    await ask(site, "POST", "/api/lamp-scenes/grab", body(LampScene(id="autumn", name="Autumn colours", tone=LampColour(kelvin=4000))))
    await ask(site, "POST", "/api/lamp-scenes/diff", body(autumn))
    for lamps in (grabbed, grabbed, body(autumn)):
        await ask(site, "PUT", f"/api/lamp-scenes/{lamps['id']}", lamps)


async def the_lamp_groups(site: TapedSite) -> None:
    await site.until("10:48:20")
    site.mark("the lamp on the potting table joins the benches, which go no lower than a quarter from now on; Tour is on")
    benches = LampGroup(id="benches", name="Bench lamps", entities=[BENCH, FERN, PUMP, POTTING], min_percent=25)
    await ask(site, "PUT", "/api/lamp-groups/benches", body(benches))
    await ask(site, "GET", "/api/lamps/live")
    old_page = {"id": "cases", "name": "Orchid cases", "entities": [ORCHID, OLD_CASE]}  # (from before lamps could be left alone)
    await ask(site, "PUT", "/api/lamp-groups/cases", old_page)
    await site.until("10:50:20")
    site.mark("the benches' group is deleted, and made again; then somebody switches the pump off, and Tour puts it back")
    await ask(site, "DELETE", "/api/lamp-groups/benches")
    await ask(site, "DELETE", "/api/lamp-groups/benches")
    await ask(site, "GET", "/api/lamps/live")
    await ask(site, "PUT", "/api/lamp-groups/benches", body(benches))
    await site.until("10:52")
    await site.state(PUMP, "off")

    await site.until("10:54:20")
    site.mark("a lamp scene is taken out of its scene and deleted, twice; and one of the paths' is not the palm house's to delete")
    await ask(site, "PUT", "/api/scenes/winter", body(scene("winter", "Winter evening", lamps=False)))
    await ask(site, "DELETE", "/api/lamp-scenes/winter")
    await ask(site, "DELETE", "/api/lamp-scenes/winter")
    await ask(site, "DELETE", "/api/lamp-scenes/paths_open")
    site.mark("which lamps does a keypad scene set as well? And when the integration that knows does not answer?")
    await ask(site, "GET", "/api/lamp-groups/overlaps")
    await ask(site, "GET", "/api/lamp-groups/overlaps?storyline=paths")
    site.answers("lutron_scene_fade.get_scene", refusing="Unknown error")
    await ask(site, "GET", "/api/lamp-groups/overlaps")
    site.answers("lutron_scene_fade.get_scene")


async def the_lamps_in_a_dry_run(site: TapedSite) -> None:
    await site.until("10:58:20")
    site.mark("the site's dry run is on for two minutes: a slider, twice, Try it, a scene's test and the chapter again send nothing")
    await save_settings(site, dry_run=True)
    for percent in (20, 30):
        await ask(site, "POST", "/api/lamps/preview", {"levels": {BENCH: {"brightness": percent}}})
    await ask(site, "POST", "/api/lamp-scenes/try", body(lamp_scene("draft", "Dawn", 2700, **{BENCH: 10})))
    await ask(site, "POST", "/api/scenes/party/test")
    await ask(site, "POST", "/api/engine/apply", {"chapter_id": "tour"})
    await site.until("11:00:20")
    await save_settings(site, dry_run=False)
    await site.until("11:02:20")
    site.mark("a scene is tested in earnest; a script of Home Assistant's turns on the scene of the sale's lamps; then the hold is released")
    await ask(site, "POST", "/api/scenes/party/test")
    await site.until("11:03:20")
    await site.state("scene.cadence_lamps_sale", "2026-09-22T11:03:20-07:00")
    await site.until("11:04:20")
    await ask(site, "POST", "/api/engine/hold/release")


async def the_other_pages(site: TapedSite) -> None:
    await site.until("11:10:20")
    site.mark("Cadence is switched off, and on again")
    await ask(site, "POST", "/api/engine/switch", {"mode": "off"})
    await ask(site, "POST", "/api/engine/switch", {"mode": "on"})
    site.mark("today runs the Lantern day for two minutes; then its template goes, with the chapter and the scene it was for")
    await ask(site, "POST", f"/api/plans/{TODAY}/template", {"template_id": "lantern_day"})
    await site.until("11:12:20")
    await ask(site, "POST", f"/api/plans/{TODAY}/template", {"template_id": None})
    for gone in ("templates/lantern_day", "templates/lantern_day", "chapters/lantern_walk", "chapters/lantern_walk", "scenes/winter"):
        await ask(site, "DELETE", f"/api/{gone}")

    await site.until("11:14:20")
    site.mark("a scene, a chapter and a template are made; the template has a Tour of its own, written out, beside the one there is")
    await ask(site, "PUT", "/api/scenes/dusk", body(scene("dusk", "Palm dusk", button="palm_night", lamps=False)))
    await ask(site, "PUT", "/api/chapters/dusk", body(ChapterDef(id="dusk", name="Dusk", variants=[look("dusk")])))
    own_tour = Chapter(id="tour", name="Tour", start=at("15:00"), variants=[look("dusk")])
    evening = Template(id="evening_day", name="Evening day", chapters=[own_tour, place("dusk", at("18:00"))])
    await ask(site, "PUT", "/api/templates/evening_day", body(evening))
    await ask(site, "PUT", "/api/chapters/late", body(ChapterDef(id="late", name="Late opening", color="#445566", variants=[look("quiet")])))
    await days(site, "2026-09-23", "2026-09-23")
    await ask(site, "POST", "/api/engine/recompute")
    await refused(site, REFUSED_PAGES)

    await site.until("11:16:20")
    site.mark("the Settings page takes out what is used, and what is not")
    stored_settings = await ask(site, "GET", "/api/settings")
    conditions, sky = stored_settings["named_conditions"], stored_settings["sky"]
    nameless, another = {**conditions[1], "id": "nameless", "name": ""}, {**conditions[1], "id": "members_too"}
    stray = {**stored_settings["rules"][0], "id": "stray", "conditions": [body(named("no_such_condition"))]}
    for status, changed in (
        (409, {"named_conditions": conditions[1:]}),
        (409, {"calendars": [STAFF]}),
        (400, {"named_conditions": [*conditions, nameless]}),
        (400, {"named_conditions": [*conditions, conditions[1]]}),
        (400, {"rules": [stray]}),
        (400, {"default_chapter": "no_such_chapter"}),
        (422, {"resend_after_minutes": 0}),
    ):
        await refused(site, [(status, "PUT", "/api/settings", {**stored_settings, **changed})])
    without_a_sensor = {**sky, "lux_entity": None, "no_sensor_level": "sunny"}
    from_an_old_page = {"schema_version": 2}
    await save_settings(site, named_conditions=[*conditions, another], default_chapter="night", sky=without_a_sensor, **from_an_old_page)
    await ask(site, "GET", "/api/sky/reading")
    site.mark("a template that names no default is drawn once more: it has the storyline's beneath it now")
    await ask(site, "POST", "/api/templates/preview", {"template": body(evening), "day": "2026-09-23"})


async def after_decide_by(site: TapedSite) -> None:
    await site.until("11:35:20")
    site.mark("a school books today, too late: the day stays as it is, and the Planner says what the calendar gives it now")
    site.calendar_event(BOOKINGS, TODAY, "School visit: year three")
    await days(site, TODAY, TODAY)
    await site.until("11:37:20")
    await days(site, TODAY, TODAY)


async def away(site: TapedSite) -> None:
    await site.until("11:40:20")
    site.mark("everybody goes home for the day: Away from now on")
    await ask(site, "POST", "/api/away/periods", {"start": TODAY, "end": TODAY, "note": "Staff outing"})
    await days(site, TODAY, TODAY)
    await ask(site, "POST", "/api/away/now")
    await site.until("11:45:20")
    site.mark("somebody is back for a coat, and goes again")
    await site.state(PALM_MOTION, "on")
    await ask(site, "GET", "/api/away")
    await site.until("11:47:20")
    await ask(site, "POST", "/api/away/now?storyline=paths")
    await site.state(PALM_MOTION, "off")
    await site.until("11:52:20")
    site.mark("the outing is over early; asked again, there is nothing to end, nor to go to")
    for asked in ("end", "end", "now"):
        await ask(site, "POST", f"/api/away/{asked}")


async def a_third_storyline(site: TapedSite) -> None:
    await site.until("11:56:20")
    site.mark("a storyline is added for the pond, in a dry run of its own, and given a day")
    pond = "?storyline=lily_pond"
    await ask(site, "POST", "/api/storylines", {"name": " Lily Pond ", "color": "#336699"})
    await ask(site, "GET", "/api/storylines")
    await ask(site, "GET", f"/api/status{pond}")
    await ask(site, "GET", f"/api/lamp-groups/overlaps{pond}")
    glow = lamp_scene("pond_glow", "Pond glow", 2700, **{POND: 45})
    chapter = ChapterDef(id="pond_glow", name="Pond glow", variants=[look("pond_glow")])
    day = Template(id="pond_day", name="Pond day", chapters=[place("pond_glow", at("08:00"))])
    await ask(site, "PUT", f"/api/lamp-groups/pond_lamps{pond}", body(LampGroup(id="pond_lamps", name="Pond lamps", entities=[POND])))
    await ask(site, "PUT", f"/api/lamp-scenes/pond_glow{pond}", body(glow))
    await ask(site, "PUT", f"/api/scenes/pond_glow{pond}", body(scene("pond_glow", "Pond glow")))
    await ask(site, "PUT", f"/api/chapters/pond_glow{pond}", body(chapter))
    await ask(site, "PUT", f"/api/templates/pond_day{pond}", body(day))
    its_own = await ask(site, "GET", f"/api/settings{pond}")
    await ask(site, "PUT", f"/api/settings{pond}", {**its_own, "default_template_id": "pond_day"})

    await site.until("11:58:20")
    site.mark("it is renamed, given another colour and none, and made live; its chapter is applied: now the lamp in the pond is sent its level")
    for changed in ({"name": "Lily Pool"}, {"color": "#7fb1d6"}, {"color": ""}, {"dry_run": False}, {"dry_run": False}):
        await ask(site, "PUT", "/api/storylines/lily_pond", changed)
    await ask(site, "POST", f"/api/engine/apply{pond}", {})
    await ask(site, "GET", "/api/storylines/lily_pond/contents")
    await site.until("12:00:20")
    site.mark("it is removed, with all it holds; and the first storyline is given another name")
    await ask(site, "DELETE", "/api/storylines/lily_pond")
    await ask(site, "GET", "/api/storylines")
    await refused(site, REFUSED_STORYLINES)
    await ask(site, "PUT", "/api/storylines/main", {"name": "Botanic Gardens"})


async def the_cards(site: TapedSite) -> None:
    await site.until("12:03:20")
    site.mark("the same is asked from cards, which send commands; some that Cadence does not know, or cannot carry out")
    members = {"command": "condition", "name": "School visit"}
    for command in (
        {"command": "recompute", "storyline": "paths"},
        {"command": "recompute", "storyline": "nowhere"},
        {"command": "show", "tab": "lights", "screens": "phones"},
        {"command": "show", "screens": "walls"},
        {"command": "dance"},
        {"command": "apply", "chapter_id": "no_such_chapter"},
        {"command": "condition"},
        {"command": "condition", "id": "no_such_condition", "value": "on"},
        {"command": "condition", "name": "No such condition", "value": "on"},
        {"command": "condition", "name": "Members' evening", "value": "on"},  # (there are two)
        members,
        {**members, "value": "perhaps"},
        {**members, "value": "on", "date": "soon"},
        {**members, "value": "off", "date": "2026-10-01"},
        {**members, "value": "auto", "date": "2026-10-01"},
        {"command": "condition", "id": "members", "value": True},
        {"command": "condition", "id": "members_too", "value": "on"},
    ):
        await site.event("cadence_command", command, user="somebody")
    site.mark("one of the two conditions with one name is taken out in the Settings: it is not among those switched by hand any more")
    await ask(site, "GET", "/api/conditions/by-hand")
    conditions = (await ask(site, "GET", "/api/settings"))["named_conditions"]
    await save_settings(site, named_conditions=[condition for condition in conditions if condition["id"] != "members_too"])
    await ask(site, "GET", "/api/conditions/by-hand")


async def the_music_search(site: TapedSite) -> None:
    await site.until("12:05:20")
    site.mark("music is looked for before there is a player for it, and then with one that is found, and one that is chosen")
    await refused(site, [(400, "GET", "/api/spotify/search?q=birds")])
    await site.state(SPOTIFY, "idle", sp_user_id="gardener", source_list=["Palm house", "Shop"])
    await ask(site, "GET", "/api/spotify/devices")
    for asked in ("q=%20birds%20&limit=99", "q=birds&type=album&limit=0", "q=birds&type=artist"):
        await ask(site, "GET", f"/api/spotify/search?{asked}")
    await refused(site, [(400, "GET", "/api/spotify/search?q=birds&type=track"), (422, "GET", "/api/spotify/search?q=")])
    site.answers("spotifyplus.search_playlists", refusing="The account has been signed out")
    await refused(site, [(400, "GET", "/api/spotify/search?q=birds")])
    await save_settings(site, spotify_entity=PLAYER)
    await ask(site, "GET", "/api/spotify/devices")


async def home_assistants_scenes(site: TapedSite) -> None:
    await site.until("12:07:20")
    site.mark("Home Assistant cannot write its scenes: a lamp scene and a group are saved all the same")
    quiet = body(lamps_of("quiet", "Quiet lamps", 2700, 25, 25, 20, 0))
    site.ha.rest_refused = 500
    await ask(site, "PUT", "/api/lamp-scenes/quiet", quiet)
    await ask(site, "PUT", "/api/lamp-groups/path_lamps?storyline=paths", body(LampGroup(id="path_lamps", name="Path lamps", entities=[GATE, ARCH])))
    await site.until("12:09:20")
    site.mark("then it does not let Cadence write them: they are made with a service, which takes eight seconds, longer than the page waits")
    site.ha.rest_refused = 403
    site.answers("scene.create", after=8)
    await ask(site, "PUT", "/api/lamp-scenes/quiet", {**quiet, "name": "Quiet hour lamps"})
    site.mark("another is saved before that one is made: it waits for its turn")
    await ask(site, "PUT", "/api/lamp-scenes/spare", body(lamps_of("spare", "Spare lamps", 3000, 50, 50, 50, 0)))
    await site.until("12:10:20")
    site.answers("scene.create")
    await site.state("scene.cadence_lamps_spare", "unknown")
    await ask(site, "DELETE", "/api/lamp-scenes/spare")


async def the_starter(site: TapedSite) -> None:
    await site.until("12:12:20")
    site.mark("the starter's set-up is imported, beside what there is")
    asked = {"name": "starter"}
    await refused(site, [(404, "POST", "/api/seeds/import", {"name": "no_such_seed"}), (400, "POST", "/api/seeds/import?storyline=paths", asked)])
    await ask(site, "POST", "/api/seeds/import", asked)


async def script(site: TapedSite) -> None:
    the_building(site.ha)
    the_calendars(site)
    await site.begin(connected=False)
    await before_home_assistant(site)
    await site.until("08:55:30")
    await site.connection(True)
    await site.until("08:57:20")
    await the_pages(site)
    await site.until("09:00:20")
    await away_is_set_up(site)
    await site.until("09:05:20")
    await the_weeks_ahead(site)
    await site.until("09:07:20")
    await the_rules(site)
    await site.until("09:10:20")
    await a_booking(site)
    await a_day_of_its_own(site)
    await a_day_a_rule_takes(site)
    await the_empty_paths(site)
    await the_lamp_editor(site)
    await the_lamp_groups(site)
    await the_lamps_in_a_dry_run(site)
    await the_other_pages(site)
    await after_decide_by(site)
    await away(site)
    await a_third_storyline(site)
    await the_cards(site)
    await the_music_search(site)
    await home_assistants_scenes(site)
    await the_starter(site)
    await site.until("12:15")


def said_at(hhmmss: str) -> tuple[str, str]:
    """A line of Activity of that very second."""
    return ("log", f'"ts": {datetime.fromisoformat(f"{TODAY}T{hhmmss}").replace(tzinfo=ZONE).timestamp()}')


def answered(method: str, path: str, status: int = 200) -> tuple[str, str]:
    return ("http", f'"method": "{method}", "path": "/api/{path}", "status": {status}')


EVIDENCE = [
    # The day views, four weeks of them, in both storylines: a day that two rules have, one of Away, and one that begins with the night of
    # the day before, which runs on past midnight.
    answered("GET", "days?start=2026-09-21&end=2026-10-18"),
    answered("GET", "days?start=2026-09-21&end=2026-10-18&storyline=paths"),
    ("http", '"conflicts": [{"rule_id": "sundays", "rule_name": "Sundays", "template_id": "quiet_sunday", "template_name": "Quiet Sunday"'),
    ("http", '{"away": true, "beneath": {"color": null, "id": "night", "name": "Night"}, "carry_over": {"chapter_id": "late", "color": null'),
    ("http", '"carry_over": {"chapter_id": "moth_watch", "color": null, "name": "Moth watch", "until": "2026-09-29T00:30:00-07:00"}'),
    # They are asked for while a tick waits for Home Assistant, whose answer comes two seconds later; and once "decide by" is past, when
    # today says what the calendar gives it now.
    answered("GET", f"days?start={TODAY}&end=2026-09-23"),
    said_at("09:34:24"),
    ("http", """"calendar_says": "the calendar and the rules now give 'School day' (Schools); today stays as decided\""""),
    # A template is drawn, with the default it names beneath it, and one with the storyline's.
    ("http", '{"body": {"beneath": {"color": null, "id": "night", "name": "Night"}, "chapters": [{"chapter_id": "opening"'),
    ("http", '{"body": {"beneath": {"color": null, "id": "night", "name": "Night"}, "chapters": [{"chapter_id": "tour"'),
    # A rule is previewed, and one that reads a sensor through a named condition. An event is tried, which a rule has; and a calendar pick.
    ("http", '{"body": {"live": false, "matches": [{"date": "2026-09-24", "day_of": false, "why": "calendar: School visit: year four"}'),
    ("http", '{"date": "2026-09-25", "day_of": true, "why": "binary_sensor.frost_warning is on"}, {"date": "2026-09-28"'),
    ("http", '"counts": true, "enabled": true, "id": "schools", "name": "Schools", "template": "School day", "why": "calendar: School visit: year one"'),  # noqa: E501
    ("http", '"pick": {"switches": [{"id": "school_visit", "name": "School visit", "on": true}], "word": "School visit"}, "rules": [{"answer": "holds"'),  # noqa: E501
    # The coming matches have a booking once the days have been read, and what a calendar said last while it does not answer.
    ("http", '"date": "2026-10-01", "takes": true, "title": "School visit: year six"'),
    ("http", '"as_last_known": true, "calendar": "calendar.garden_staff", "date": "2026-09-30"'),
    # A condition is switched by hand, by the route, and back.
    ("log", '"condition": "school_visit", "date": "2026-10-01", "user_id": null, "value": false'),
    ("log", '"condition": "school_visit", "date": "2026-10-01", "user_id": null, "value": null'),
    # A day gets chapters of its own, and one of them starts. It is reset while that one is on, and Opening is back.
    ("log", "2026-09-22 now runs its own chapters"),
    ("put", '"name": "Quiet hour", "t": "2026-09-22T09:30:20-07:00"'),
    ("put", '"name": "Opening", "t": "2026-09-22T09:34:20-07:00"'),
    # A day is copied onto today: its look comes up.
    ("log", '"targets": ["2026-09-22", "2026-09-25", "2026-10-06"]'),
    ("log", "Entering 'Plant sale'"),
    # A day that a rule has taken is reset: it is taken again, and what the rule set is still known to be the rule's.
    ("put", '"at": "2026-09-22T09:48:20-07:00", "matched": ["schools"], "rule_id": "schools", "rule_name": "Schools", "set": {"note": "Put the'),
    # Today is made a day that does not count as occupied, on the paths, whose look changes; and is left to itself again.
    ("log", "2026-09-22 occupancy: forced off"),
    ("log", "Variant change → 'Daytime' · On"),
    ("log", "Variant change → 'Daytime' · Open"),
    # A slider moved in the lamps' editor stops a fade-off, and so does Try it. In the look, a lamp goes no lower than its group's floor.
    ("log", "1 light changed by hand during the fade-off: holding until 08:00"),
    said_at("10:17:22.200000"),
    said_at("10:29:22.200000"),
    ("call", '"data": {"brightness_pct": 5}, "return_response": false, "service": "light.turn_on", "target": {"entity_id": ["light.bench_lamp"]}'),
    # The live list has a lamp that somebody dimmed as left alone. A scene is tried, and a lamp that did nothing is sent to again.
    ("http", '"left_alone": true, "level": {"brightness": 20, "colour": {"hs": [120.0, 60.0], "kelvin": null}}'),
    ("log", "Try: sending 'Autumn colours' to its lamps"),
    ("log", "1 lamp needed a second send"),
    # The editor is left, and the look has its lamps back.
    ("log", "Manual apply 'Tour'"),
    # A lamp scene is taken from the lamps, one of which cannot be read; and held against the one that is stored, a tone as the lamp has it.
    ("http", '"unreachable": ["light.old_case"]'),
    ("http", '"summary": "▼ 70 · colour"'),
    ("http", '"summary": "warmer 1300 K"'),
    # A lamp scene is saved, and Home Assistant's written; a group, and all of them that have its lamps, with its new floor. It is deleted.
    ("rest", '"id": "cadence_lamps_autumn", "name": "Lamps: Autumn colours"}, "method": "POST"'),
    ("rest", '"brightness": 64, "color_mode": "color_temp", "color_temp_kelvin": 2700, "state": "on"}, "light.orchid_case": {"state": "off"}'),
    ("delete", '"id": "benches", "kind": "lamp_group", "there": true'),
    ("rest", '"json": {"entities": {}, "id": "cadence_lamps_autumn"'),
    # Made again, its pump is watched at once: switched off by hand, it is put back.
    ("log", "switch.mist_pump switched off by hand: put back"),
    # A lamp scene that a look uses is not deleted; one that no look uses is, and Home Assistant's with it.
    ("http", '"detail": "used by scene(s): Palm tour"'),
    ("rest", '"method": "DELETE", "path": "/config/scene/config/cadence_lamps_winter"'),
    # A keypad scene sets one of the lamps too, and another storyline's scene presses it.
    ("http", '{"own": false, "scene": "Garden party", "storyline": "Garden Paths"}'),
    # In a dry run nothing is sent.
    ("log", "DRY RUN — would preview 1 lamp"),
    ("log", '"dry_run": true, "lamp_scene_id": "draft"'),
    # Home Assistant does not write its scenes, and then does so too late for the page: the lamp scenes are saved all the same.
    ("log", "Lamp scene Quiet lamps could not be kept in step with Home Assistant"),
    ("log", "Home Assistant's lamp scenes are still being written; they carry on in the background"),
    ("call", '"service": "scene.delete", "target": {"entity_id": "scene.cadence_lamps_spare"}'),
    # Music is looked for: with no player for it, with one that is found, and Home Assistant refuses.
    ("http", '"detail": "no SpotifyPlus media_player configured (Settings → System → Connections)"'),
    ("query", '"criteria": "birds", "entity_id": "media_player.garden_spotify", "limit_total": 50'),
    ("http", '"detail": "The account has been signed out"'),
    # The settings are saved, with a default for the storyline.
    ("put", '"default_chapter": "night", "default_template_id": "open_day"'),
    # Away: asked for before it is set up; a period removed; "now"; one ended.
    ("http", "Away mode is not set up yet (no Away template is chosen)"),
    ("log", "Away period Oct 15 to Oct 15 removed"),
    ("log", "Going to the away lights now, as asked"),
    ("log", "Away ended early"),
    # A storyline is added, in a dry run; renamed; made live, and its lamp is sent its level; and removed, with what Home Assistant has of it.
    ("log", 'Storyline \\"Lily Pond\\" added (dry run)'),
    ("log", '"detail": {"commands": [{"data": {"brightness_pct": 45'),
    ("log", 'Storyline \\"Lily Pond\\" renamed to \\"Lily Pool\\"'),
    ("log", 'Storyline \\"Lily Pool\\": dry run off'),
    ("call", '"target": {"entity_id": ["light.pond_lamp"]}'),
    ("log", 'Storyline \\"Lily Pool\\" removed, with 1 template, 1 chapter, 1 scene, 1 lamp group, 1 lamp scene'),
    ("rest", '"method": "DELETE", "path": "/states/sensor.cadence_lily_pond_status"'),
    ("rest", '"method": "DELETE", "path": "/config/scene/config/cadence_lamps_pond_glow"'),
    ("page", '{"type": "storylines"}'),
    # A command from a card is refused in words, which the status has.
    ("post", '"message": "Two conditions are called \'Members\' evening\': send the id of the one you mean", "ok": false, "user_id": "somebody"'),
    # The starter's set-up is imported.
    ("log", "Chapters are now shared: 17 in the list"),
]

NOT_KEPT_IN_STEP = "could not be kept in step with Home Assistant"  # (Activity's line of level ERROR, which this scenario brings about)


async def test_app_answers_is_as_on_0_31(tmp_path, monkeypatch):
    tape = await play("app_answers", script, SETUP, tmp_path=tmp_path, monkeypatch=monkeypatch, expects_errors=[NOT_KEPT_IN_STEP])
    held("app_answers", tape, EVIDENCE)
