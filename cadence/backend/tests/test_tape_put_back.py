"""A museum's gallery and its shop, two storylines, for a day on which people keep changing the lights: what 0.31.0 did, held to its
recording (`tape.py`).

Most of their chapters put the lights back. The gallery's others beside them carry on, hold, and hold for twenty minutes. Somebody changes
the lights at the wall, a lamp at its own switch, or either from a tablet; an automation and a script do too. Lights are changed again
while Cadence waits for them to be still, and during a slow fade; a hold begins in the wait, or the connection drops, or the add-on
stops. One keypad has lost its power, so that a look never lands, and a switch in the shop is put back ten times.

Three passages show what looks wrong in 0.31.0, each under a mark that says so, for a fix to be seen here: a button pressed at the wall
while Home Assistant is slow to answer Cadence, two looks sent close together (in Tours, and in the shop at
14:00), and a button pressed at the wall after a dry run."""

from datetime import datetime

from cadence.models import ChapterDef, ChapterMusic, ChapterStart, LampGroup, MusicAction, SceneLink, Settings, Template

from .tape import TapedHA, TapedSite, held, play
from .tape_sites import ZONE, at, lamp_scene, look, place, scene, stored, storyline, together

# ------------------------------------------------------------------------------------- the site

LONG, ALCOVE, STAIRS, PASSAGE = "light.long_gallery", "light.alcove", "light.stairs", "light.passage"  # the gallery's keypad lights
CASE, DESK, GLOBE = "light.case_lamp", "light.desk_lamp", "switch.globe"  # its lamps
PORCH = "light.porch_lamp"  # and one that is left alone until the night ends, once somebody has changed it
COUNTER, SIGN, TILL = "light.shop_counter", "switch.shop_sign", "light.till_lamp"  # the shop's: a keypad light, a load it switches, a lamp
VISITORS, CUSTOMERS, GATE = "binary_sensor.gallery_motion", "binary_sensor.shop_motion", "binary_sensor.gate"
PLAYER = "media_player.gallery"
ANN = "user_ann"

GALLERY = {"opening": 60, "tours": 30, "tours_busy": 90, "talk": 40, "midday": 50, "midday_busy": 80, "lecture": 25, "workshops": 70}
GALLERY |= {"reception": 65, "tidying": 75, "closing": 20, "evening": 45, "film": 25, "night": 20, "cleaning": 100}
SHOP = {"open": 70, "browsing": 85, "lunch": 35, "afternoon": 55, "afternoon_busy": 75}
LAMPS = {  # the case lamp's level, the desk lamp's and the globe's, in each look of the gallery's
    "opening": (50, 0, 100),
    "tours": (30, 20, 0),
    "tours_busy": (60, 20, 0),
    "talk": (20, 60, 0),
    "midday": (40, 40, 0),
    "midday_busy": (70, 40, 0),
    "lecture": (10, 80, 0),
    "workshops": (80, 80, 100),
    "reception": (45, 0, 100),
    "tidying": (90, 90, 100),
    "closing": (15, 25, 0),
    "evening": (35, 35, 100),
}


def the_building(ha: TapedHA) -> None:
    """The gallery's keypad and the shop's, their lamps, a sensor for people in each, a player, and Ann, who has a tablet. Reception has a
    button on the keypad by the stairs as well, whose light Cadence goes by; that keypad is without power, so the light never comes on."""
    for button, percent in GALLERY.items():
        ha.button(f"scene.gallery_{button}", f"switch.gallery_{button}_led", [LONG, ALCOVE, STAIRS, PASSAGE], percent, "gallery")
    for button, percent in SHOP.items():
        ha.button(f"scene.shop_{button}", f"switch.shop_{button}_led", [COUNTER, SIGN], percent, "shop")
    names = {LONG: "Long gallery", ALCOVE: "Alcove", STAIRS: "Stairs", PASSAGE: "Passage", COUNTER: "Shop counter", SIGN: "Shop sign"}
    for light, name in names.items():
        ha.set(light, "off", friendly_name=name)
    ha.set("switch.stairs_reception_led", "off")
    for entry in ha.registry_entities:  # (Home Assistant has the scenes of a keypad under the keypad's own device)
        if entry["entity_id"].startswith("scene.gallery_"):
            entry["device_id"] = "gallery_keypad"
    ha.registry_devices.append({"id": "gallery_keypad", "area_id": None})
    for lamp in (CASE, DESK, PORCH, TILL):
        ha.lamp(lamp, friendly_name=lamp)
    ha.switch(GLOBE)
    ha.set(VISITORS, "off", _age_s=7200, device_class="motion")
    ha.set(CUSTOMERS, "off", _age_s=7200, device_class="motion")
    ha.set(GATE, "on", _age_s=7200, device_class="door")
    ha.player(PLAYER)
    ha.set("person.ann", "home", user_id=ANN, friendly_name="Ann")


def the_gallery() -> dict:
    """The gallery's day. Tours and Midday have a look for when somebody is there; Talk, Lecture, Workshops, Tidying and Closing come up
    slowly; Evening ends when the gate is closed."""
    rising = MusicAction(kind="volume_fade", entity_id=PLAYER, volume=0.3, minutes=10, from_zero=True)
    people = {"motion_entity": VISITORS, "motion_hold_minutes": 1}
    puts_back = {"on_hand_change": "put_back"}
    chapters = [
        ChapterDef(id="opening", name="Opening", variants=[look("opening")], leave_on=True, **puts_back),
        ChapterDef(id="tours", name="Tours", variants=[look("tours_busy", "busy", "Busy", motion=True), look("tours")], **people, **puts_back),
        ChapterDef(id="talk", name="Talk", fade_minutes=10, variants=[look("talk")], **puts_back),
        ChapterDef(
            id="midday",
            name="Midday",
            variants=[look("midday_busy", "busy", "Busy", motion=True), look("midday")],
            on_hand_change="carry_on",
            **people,
        ),
        ChapterDef(id="lecture", name="Lecture", fade_minutes=10, variants=[look("lecture")], music=ChapterMusic(setup=[rising])),
        ChapterDef(id="workshops", name="Workshops", fade_minutes=5, variants=[look("workshops")], on_hand_change="hold_for", hold_minutes=20),
        ChapterDef(id="reception", name="Reception", variants=[look("reception")], **puts_back),
        ChapterDef(id="tidying", name="Tidying", fade_minutes=5, variants=[look("tidying")], **puts_back),
        ChapterDef(id="closing", name="Closing", fade_minutes=10, variants=[look("closing")], **puts_back),
        ChapterDef(id="evening", name="Evening", variants=[look("evening")], **puts_back),
    ]
    starts = ("08:40", "09:40", "10:20", "11:00", "11:30", "12:30", "13:16", "13:50", "14:00", "14:40")
    closed = ChapterStart(kind="sensor", entity_id=GATE, to_state="off")
    day = [place(ch.id, at(start), end=closed if ch.id == "evening" else None) for ch, start in zip(chapters, starts, strict=True)]
    scenes = [scene(name, name.replace("_", " ").capitalize(), button=f"gallery_{name}", lamps=name in LAMPS) for name in GALLERY]
    by_the_stairs = SceneLink(entity_id="scene.gallery_reception", led_entity="switch.stairs_reception_led", transition=2)
    next(sc for sc in scenes if sc.id == "reception").ha_scenes = [by_the_stairs]
    settings = Settings(site_name="Museum", default_template_id="gallery_day", tick_seconds=60)
    documents = stored(
        lamp_group=[
            LampGroup(id="gallery_lamps", name="Gallery lamps", entities=[CASE, DESK, GLOBE]),
            LampGroup(id="porch", name="Porch", entities=[PORCH], leave_alone=True),
        ],
        lamp_scene=[
            lamp_scene(name, f"{name.replace('_', ' ').capitalize()} lamps", 3000, **{CASE: case, DESK: desk, GLOBE: globe, PORCH: 30})
            for name, (case, desk, globe) in LAMPS.items()
        ],
        scene=scenes,
        chapter=chapters,
        template=[Template(id="gallery_day", name="Gallery day", chapters=day)],
    )
    return {**documents, "settings": {"main": settings.model_dump(mode="json")}}


def the_shop() -> dict:
    """The shop's: Shop open and Lunch put their lights back; Shop afternoon holds, and has an end. The first and the last are brighter with
    customers there."""
    open_looks = [look("shop_browsing", "browsing", "Browsing", motion=True), look("shop_open")]
    afternoon_looks = [look("shop_afternoon_busy", "busy", "Busy", motion=True), look("shop_afternoon")]
    customers = {"motion_entity": CUSTOMERS, "motion_hold_minutes": 1}
    day = [place("shop_open", at("08:40")), place("shop_lunch", at("12:00")), place("shop_afternoon", at("14:00"), end=at("14:50"))]
    levels = {"open": 40, "browsing": 60, "lunch": 0, "afternoon": 50, "afternoon_busy": 70}
    return stored(
        "shop",
        lamp_group=[LampGroup(id="till", name="Till", entities=[TILL])],
        lamp_scene=[lamp_scene(f"shop_{name}", f"Till, {name.replace('_', ' ')}", 3500, **{TILL: level}) for name, level in levels.items()],
        scene=[scene(f"shop_{name}", f"Shop {name.replace('_', ' ')}", button=f"shop_{name}") for name in SHOP],
        chapter=[
            ChapterDef(id="shop_open", name="Shop open", variants=open_looks, on_hand_change="put_back", **customers),
            ChapterDef(id="shop_lunch", name="Lunch", variants=[look("shop_lunch")], on_hand_change="put_back"),
            ChapterDef(id="shop_afternoon", name="Shop afternoon", variants=afternoon_looks, **customers),
        ],
        template=[Template(id="shop_day", name="Shop day", chapters=day)],
    )


SETUP = {
    "start": datetime(2026, 9, 22, 8, 38, tzinfo=ZONE),
    "documents": together(the_gallery(), the_shop()),
    "storylines": [storyline("shop", "Shop", Settings(default_template_id="shop_day"), color="#7fb16d", order=1)],
}


# ------------------------------------------------------------------------------------- what people do


def level(percent: int) -> dict:
    """The state of a light at so many percent, for `TapedSite.state`."""
    return {"state": "on", "brightness": round(percent * 255 / 100)} if percent else {"state": "off"}


async def goes_out(site: TapedSite, button: str) -> None:
    """The light of a keypad button goes out, as it does when the lights are no longer where its scene has them."""
    await site.state(f"switch.{button}_led", "off")


async def at_the_wall(site: TapedSite, button: str, **lights: int) -> None:
    """Lights changed at a wall control ("alcove" is light.alcove), while the look of this keypad button is on."""
    for light, percent in lights.items():
        await site.state(f"light.{light}", **level(percent))
    await goes_out(site, button)


async def called(site: TapedSite, service: str, context: dict, **target: str) -> None:
    """Somebody or something other than Cadence calls a service of Home Assistant."""
    domain, name = service.split(".")
    await site.event("call_service", {"domain": domain, "service": name, "service_data": target}, context=context)


async def on_the_tablet(site: TapedSite, light: str, percent: int, **target: str) -> None:
    """Ann sets one light on her tablet, by its name or by `target`."""
    doing = site.context(ANN)
    await called(site, "light.turn_on" if percent else "light.turn_off", doing, **(target or {"entity_id": light}))
    await site.state(light, context=doing, **level(percent))


async def resume(site: TapedSite, storyline: str = "main") -> None:
    site.mark("Ann presses Resume")
    await site.event("cadence_command", {"command": "resume", "storyline": storyline}, user=ANN)


async def let_go(site: TapedSite, scene_id: str, light: str) -> None:
    """The Lutron Scene Fade integration says it has let go of a light that somebody changed during its fade."""
    data = {"job_id": site.ha.fades[scene_id], "entity_id": light, "reason": "override", "scene": scene_id}
    await site.event("lutron_scene_fade_released", data)


async def fades_on(site: TapedSite, button: str, part: float, was: str | None = None) -> None:
    """The slow fade to a button's scene goes on; the light of the button whose look was on (`was`) goes out as the lights leave it."""
    await site.fade_goes_on(f"scene.{button}", part)
    if was:
        await goes_out(site, was)


async def fade_step(site: TapedSite, scene_id: str, light: str, percent: int) -> None:
    """One step of the Lutron fade to a keypad scene, on one light: what `fade_goes_on` does to all of them, for a fade that has let go of
    another."""
    job = {"id": f"fadejob{site.ha.fades[scene_id]}", "user_id": None, "parent_id": None}
    await called(site, "light.turn_on", job, entity_id=light)
    await site.state(light, context=job, **level(percent))


# ------------------------------------------------------------------------------------- the day, chapter by chapter


async def opening(site: TapedSite) -> None:
    await site.until("08:45:00")
    site.mark(
        "Home Assistant takes five seconds to press a keypad scene. The stairs go off at the wall; just before they would be put back a "
        "customer comes into the shop, whose look is sent first, and meanwhile the alcove goes off as well"
    )
    site.answers("scene.turn_on", after=5)
    await at_the_wall(site, "gallery_opening", stairs=0)
    await site.until("08:45:08")
    await site.state(CUSTOMERS, "on")
    await site.until("08:45:12")
    await site.state(ALCOVE, "off")
    await site.until("08:45:24")
    site.mark(
        "THIS LOOKS WRONG: somebody presses Talk at the wall while Cadence is still waiting for the answer to its own press. It does not know "
        "that one for its own until the answer comes, so it takes it for somebody's in Home Assistant, and holds"
    )
    await site.press("scene.gallery_talk")
    await site.until("08:46:00")
    site.answers("scene.turn_on")
    await site.state(CUSTOMERS, "off")
    await site.until("08:48:20")
    await resume(site)
    await site.until("08:50:20")
    await resume(site)  # (with no hold: nothing is sent)
    await site.until("09:05:18")
    site.mark("customers come into the shop; two seconds later somebody switches the long gallery off at the wall")
    await site.state(CUSTOMERS, "on")
    await site.until("09:05:20")
    await at_the_wall(site, "gallery_opening", long_gallery=0)
    await site.until("09:08:00")
    await site.state(CUSTOMERS, "off")
    await site.until("09:10:20")
    site.mark("somebody dims the lamp by the case, at its own switch")
    await site.state(CASE, **level(25))
    await site.until("09:14:20")
    site.mark("somebody switches on the lamp on the desk, which this look has off; off again, on and off at once, and on")
    await site.state(DESK, **level(70))
    await site.until("09:16:20")
    await site.state(DESK, "off")
    await site.until("09:16:50")
    await site.state(DESK, **level(70))
    await site.until("09:16:51")
    await site.state(DESK, "off")
    await site.until("09:17:20")
    await site.state(DESK, **level(70))
    await site.until("09:20:20")
    site.mark("the long gallery is dimmed at the wall, six seconds later the alcove goes off there, and then the globe at its own switch")
    await at_the_wall(site, "gallery_opening", long_gallery=35)
    await site.until("09:20:24")
    site.mark("meanwhile somebody switches the shop's sign off at the wall")
    await site.state(SIGN, "off", brightness=None)
    await goes_out(site, "shop_open")
    await site.until("09:20:26")
    await site.state(ALCOVE, "off")
    await site.until("09:20:29")
    await site.state(GLOBE, "off")
    await site.until("09:24:20")
    site.mark("the stairs go off at the wall, and nine seconds later the globe at its own switch: Cadence works out who that was first")
    await at_the_wall(site, "gallery_opening", stairs=0)
    await site.until("09:24:29")
    await site.state(GLOBE, "off")
    await site.until("09:27:20")
    site.mark("somebody dims the lamp in the porch, which is left alone then")
    await site.state(PORCH, **level(80))
    await site.until("09:31:20")
    site.mark("somebody plays with the dimmer on the stairs for a minute and more")
    await at_the_wall(site, "gallery_opening", stairs=50)
    for n, second in enumerate(range(27, 77, 7), 1):
        await site.until(f"09:{31 + second // 60}:{second % 60:02}")
        await site.state(STAIRS, **level(50 - 5 * n))
    await site.until("09:32:23")  # (three seconds after Cadence has put the look back)
    await at_the_wall(site, "gallery_opening", stairs=5)
    await site.until("09:35:20")
    site.mark("Ann dims the alcove on her tablet, by the label its corner of the gallery has: it is left as she set it, until the next chapter")
    await on_the_tablet(site, ALCOVE, 10, label_id="corners")
    await goes_out(site, "gallery_opening")


async def tours(site: TapedSite) -> None:
    await site.until("09:40:00")
    site.mark("Home Assistant takes three seconds to press a keypad scene from now on")
    site.answers("scene.turn_on", after=3)
    await site.until("09:40:23")
    site.mark(
        "THIS LOOKS WRONG: a visitor comes a second after Tours began. Its two looks go out close together, so the light of the first one's "
        "button comes on and goes out again, and Cadence takes that for a change at the wall"
    )
    await site.state(VISITORS, "on")
    await site.until("09:41:20")
    site.answers("scene.turn_on")
    await site.until("09:42:20")
    await site.state(VISITORS, "off")
    await site.until("09:44:20")
    site.mark("Ann sets the lamp on the desk on her tablet")
    await on_the_tablet(site, DESK, 80)
    await site.until("09:45:20")
    site.mark("somebody switches the lamp by the case off and the globe on; four seconds later Ann sets the lamp, and the globe alone is put back")
    await site.state(CASE, "off")
    await site.state(GLOBE, "on")
    await site.until("09:45:24")
    await on_the_tablet(site, CASE, 80)
    await site.until("09:47:20")
    site.mark("somebody switches the stairs off at the wall, and a visitor comes a second later, while Cadence works out who that was")
    await at_the_wall(site, "gallery_tours", stairs=0)
    await site.until("09:47:21")
    await site.state(VISITORS, "on")
    await site.until("09:49:20")
    await site.state(VISITORS, "off")
    await site.until("09:53:20")
    site.mark("the same, and a visitor comes five seconds later, while Cadence waits for the lights to be still")
    await at_the_wall(site, "gallery_tours", stairs=0)
    await site.until("09:53:25")
    await site.state(VISITORS, "on")
    await site.until("09:55:20")
    await site.state(VISITORS, "off")
    await site.until("09:58:20")
    site.mark("somebody switches the long gallery off at the wall; four seconds later Ann dims the alcove on her tablet")
    await at_the_wall(site, "gallery_tours", long_gallery=0)
    await site.until("09:58:24")
    await on_the_tablet(site, ALCOVE, 60)
    await site.until("09:59:20")
    await resume(site)
    await site.until("10:01:20")
    site.mark("the same, but four seconds later an automation presses the cleaning lights")
    await at_the_wall(site, "gallery_tours", long_gallery=0)
    await site.until("10:01:21")
    await site.state(CASE, **level(75))
    await site.until("10:01:24")
    doing = site.context()
    await site.event("automation_triggered", {"name": "Window cleaners", "entity_id": "automation.window_cleaners"}, context=doing)
    await called(site, "scene.turn_on", doing, entity_id="scene.gallery_cleaning")
    await site.press("scene.gallery_cleaning")
    await site.until("10:01:28")
    await resume(site)
    await site.until("10:04:20")
    site.mark("Ann presses a scene of the shop's on her tablet, puts the kettle on, the counter and some music; then the stairs go off at the wall")
    await called(site, "scene.turn_on", site.context(ANN), entity_id="scene.shop_open")
    await site.until("10:04:23")
    await called(site, "switch.turn_on", site.context(ANN), entity_id="switch.kettle")
    await called(site, "light.turn_on", site.context(ANN), entity_id=COUNTER)
    await called(site, "media_player.media_play", site.context(ANN), entity_id=PLAYER)
    await site.until("10:04:26")
    await at_the_wall(site, "gallery_tours", stairs=0)
    await site.until("10:07:20")
    site.mark("Ann presses the cleaning lights on her tablet, and they come on five seconds later")
    await called(site, "scene.turn_on", site.context(ANN), entity_id="scene.gallery_cleaning")
    await site.until("10:07:25")
    await site.press("scene.gallery_cleaning")
    await site.until("10:09:20")
    await resume(site)
    await site.until("10:11:20")
    site.mark("the stairs go off at the wall, a visitor comes five seconds later, and then the alcove goes off: that is another look's")
    await at_the_wall(site, "gallery_tours", stairs=0)
    await site.until("10:11:25")
    await site.state(VISITORS, "on")
    await site.until("10:11:27")
    await at_the_wall(site, "gallery_tours_busy", alcove=0)
    await site.until("10:12:20")
    await site.state(VISITORS, "off")
    await site.until("10:15:20")
    site.mark("Home Assistant takes four seconds to say which lights a scene has; the stairs go off a second after a look has gone out")
    site.answers("lutron_scene_fade.get_scene", after=4)
    await site.state(VISITORS, "on")
    await site.until("10:15:21")
    await at_the_wall(site, "gallery_tours_busy", stairs=0)
    await site.until("10:16:20")
    site.answers("lutron_scene_fade.get_scene")
    await site.state(VISITORS, "off")
    await site.until("10:19:59")
    site.mark("Ann dims the alcove a second before the next chapter; a customer comes into the shop as that begins")
    await on_the_tablet(site, ALCOVE, 10)
    await goes_out(site, "gallery_tours")
    await site.until("10:20:00")
    await site.state(CUSTOMERS, "on")


async def talk(site: TapedSite) -> None:
    await site.until("10:21:20")
    await site.state(CUSTOMERS, "off")
    await site.until("10:22:20")
    await fades_on(site, "gallery_talk", 0.3, "gallery_tours")
    await site.until("10:23:20")
    site.mark("in the middle of Talk's slow fade somebody switches the alcove off at the wall; the fade goes on for the others")
    await site.state(ALCOVE, "off")
    await let_go(site, "scene.gallery_talk", ALCOVE)
    await site.until("10:23:26")
    await fade_step(site, "scene.gallery_talk", LONG, 68)
    await site.until("10:25:20")
    site.mark("somebody dims the lamp by the case at its own switch, in the middle of its fade")
    await site.state(CASE, **level(1))
    await site.until("10:25:31")
    site.mark("the lamp says a little late how far it had come on its way back")
    calls = reversed(site.ha.call_contexts)
    own = next(context for (domain, _, target, _), context in calls if domain == "light" and CASE in target["entity_id"])
    await site.state(CASE, context={"id": own, "parent_id": None, "user_id": None}, **level(12))
    await site.until("10:27:20")
    await site.fade_goes_on("scene.gallery_talk", 0.5)
    await site.until("10:30:20")
    await site.fade_finished("scene.gallery_talk")
    await site.until("10:32:20")
    site.mark("somebody pulls the plug of the lamp on the desk, and puts it back in a minute later")
    await site.state(DESK, "off")
    await site.until("10:32:24")
    await site.state(DESK, "unavailable")
    await site.until("10:33:20")
    await site.state(DESK, **level(100))
    await site.until("10:34:20")
    site.mark("the stairs go off at the wall, and four seconds later somebody presses Opening there")
    await at_the_wall(site, "gallery_talk", stairs=0)
    await site.until("10:34:24")
    await site.press("scene.gallery_opening")
    await site.until("10:36:20")
    site.mark("somebody switches the stairs off at the wall; the connection is lost for three seconds, and comes back before they are put back")
    await at_the_wall(site, "gallery_talk", stairs=0)
    await site.until("10:36:24")
    await site.connection(False)
    await site.until("10:36:27")
    await site.connection(True)
    await site.until("10:36:34")
    site.mark("somebody presses Opening at the wall and dims the lamp on the desk, so soon after that Cadence cannot tell who did")
    await site.press("scene.gallery_opening")
    await site.state(DESK, **level(30))
    await site.until("10:45:20")
    site.mark("somebody switches the globe on during that hold")
    await site.state(GLOBE, "on")


async def midday(site: TapedSite) -> None:
    await site.until("11:05:20")
    site.mark("Midday carries on. The stairs and the alcove go off at the wall, one after the other, and the button's light goes out late")
    await site.state(STAIRS, "off")
    await site.until("11:05:21")
    await site.state(ALCOVE, "off")
    await site.until("11:05:24")
    await goes_out(site, "gallery_midday")
    await site.until("11:07:20")
    await site.state(DESK, **level(5))
    await site.until("11:10:20")
    site.mark("a visitor comes: the look for that replaces the change")
    await site.state(VISITORS, "on")
    await site.until("11:12:20")
    await site.state(VISITORS, "off")
    await site.until("11:16:20")
    site.mark("somebody presses Opening at the wall")
    await site.press("scene.gallery_opening")
    await site.until("11:20:20")
    await site.press("scene.gallery_midday")
    await site.until("11:22:20")
    site.mark("the light of the button goes out first, and the stairs a second later")
    await goes_out(site, "gallery_midday")
    await site.until("11:22:21")
    await site.state(STAIRS, "off")


async def lecture(site: TapedSite) -> None:
    await site.until("11:34:20")
    site.mark("Lecture holds. Somebody presses Opening at the wall in the middle of its slow fade")
    await fades_on(site, "gallery_lecture", 0.4)
    await site.press("scene.gallery_opening")
    await site.until("11:36:20")
    site.mark("and Talk a little later; then the lamp by the case loses its power, and has it back")
    await site.press("scene.gallery_talk")
    await site.until("11:37:20")
    await site.state(CASE, "unavailable")
    await site.until("11:38:20")
    await site.state(CASE, **level(100))
    await site.until("11:40:20")
    await resume(site)
    await site.until("11:45:20")
    site.mark("somebody presses the cleaning lights at the wall, Ann presses Resume a second later, and somebody Opening at once after that")
    await site.press("scene.gallery_cleaning")
    await site.until("11:45:21")
    await resume(site)
    await site.until("11:45:21.5")
    await site.press("scene.gallery_opening")
    await site.until("11:50:20")
    await resume(site)
    await site.until("11:55:20")
    site.mark("an automation switches the stairs off, and later a script the long gallery")
    doing = site.context()
    await site.event("automation_triggered", {"name": "Sun on the stairs", "entity_id": "automation.sun_on_the_stairs"}, context=doing)
    await called(site, "light.turn_off", doing, entity_id=STAIRS)
    await site.state(STAIRS, "off", context=doing)
    await goes_out(site, "gallery_lecture")
    await site.until("11:58:20")
    await resume(site)
    await site.until("11:59:55")
    site.mark("the shop's sign goes off at the wall, five seconds before its next chapter; a visitor comes as that begins")
    await site.state(SIGN, "off", brightness=None)
    await goes_out(site, "shop_open")
    await site.until("12:00:00")
    await site.state(VISITORS, "on")
    await site.until("12:01:20")
    await site.state(VISITORS, "off")
    await site.until("12:02:20")
    running = site.context()
    await site.event("script_started", {"name": "Slides", "entity_id": "script.slides"}, context=running)
    doing = site.ha.context(parent_id=running["id"])
    await called(site, "light.turn_off", doing, entity_id=LONG)
    await site.state(LONG, "off", context=doing)
    await goes_out(site, "gallery_lecture")
    await site.until("12:05:20")
    await resume(site)
    await site.until("12:07:20")
    site.mark("somebody presses Film at the wall, whose lights are where Lecture has them")
    await site.press("scene.gallery_film")
    await site.until("12:09:20")
    await resume(site)
    await site.until("12:10:20")
    site.mark("somebody switches on the lamp by the shop's till, which Lunch has off")
    await site.state(TILL, **level(60))
    await site.until("12:12:20")
    site.mark("something that gives no name presses the cleaning lights through Home Assistant, by the keypad they are on")
    await called(site, "scene.turn_on", site.context(), device_id="gallery_keypad")
    await site.until("12:12:21")
    await site.press("scene.gallery_cleaning")
    await site.until("12:14:20")
    await resume(site)
    await site.until("12:17:20")
    site.mark("an automation has the lights fade by itself")
    doing = site.context()
    await site.event("automation_triggered", {"name": "Closing time", "entity_id": "automation.closing_time"}, context=doing)
    await called(site, "lutron_scene_fade.fade_to_scene", doing, scene="scene.gallery_closing")
    await site.until("12:17:21")
    await site.state(STAIRS, **level(24))
    await goes_out(site, "gallery_lecture")
    await site.until("12:19:20")
    await resume(site)
    await site.until("12:29:59")
    site.mark("somebody presses Opening at the wall, a second before the next chapter; a visitor comes as that begins")
    await site.press("scene.gallery_opening")
    await site.until("12:30:00")
    await site.state(VISITORS, "on")


async def workshops(site: TapedSite) -> None:
    await site.until("12:31:20")
    await site.state(VISITORS, "off")
    await site.until("12:36:20")
    await site.fade_finished("scene.gallery_workshops")
    await site.until("12:41:20")
    site.mark("Workshops holds for twenty minutes: the alcove goes off at the wall")
    await at_the_wall(site, "gallery_workshops", alcove=0)
    site.mark("in the shop somebody switches the counter off at the wall, and again every three and a half minutes, ten times in all")
    for n in range(10):
        minutes = 42 * 60 + 40 + n * 210
        if n == 7:
            await site.until("13:06:40")
            await site.fade_finished("scene.gallery_workshops")
        await site.until(f"{12 + minutes // 3600}:{minutes // 60 % 60:02}:{minutes % 60:02}")
        await at_the_wall(site, "shop_lunch", shop_counter=0)


async def reception(site: TapedSite) -> None:
    await site.until("13:17:20")
    site.mark("the light of Reception's button never comes on. Somebody presses Opening at the wall, and a minute later Ann the cleaning lights")
    await site.press("scene.gallery_opening")
    await site.until("13:18:20")
    await called(site, "scene.turn_on", site.context(ANN), entity_id="scene.gallery_cleaning")
    await site.press("scene.gallery_cleaning")
    await site.until("13:20:20")
    await resume(site)
    await site.until("13:25:20")
    site.mark("somebody presses Opening at the wall, two minutes later Talk, and then dims a lamp")
    await site.press("scene.gallery_opening")
    await site.until("13:27:22")
    await site.press("scene.gallery_talk")
    await site.until("13:28:20")
    await site.state(CASE, **level(80))
    await site.until("13:34:20")
    await resume(site)
    await site.until("13:35:20")
    site.mark("the lamp once more: it has been put back too often, and stays, but nothing is held")
    await site.state(CASE, **level(80))
    await site.until("13:37:50")
    site.mark("ten minutes after those somebody presses Opening once more, and nobody touches a keypad after that; only a lamp is dimmed again")
    await site.press("scene.gallery_opening")
    await site.until("13:39:52")
    await site.state(DESK, **level(20))


async def tidying(site: TapedSite) -> None:
    await site.until("13:52:20")
    site.mark("in the middle of Tidying's slow fade the alcove goes off at the wall; something that gives no name sets it three seconds later")
    await fades_on(site, "gallery_tidying", 0.4)
    await site.state(ALCOVE, "off")
    await let_go(site, "scene.gallery_tidying", ALCOVE)
    await site.until("13:52:23")
    doing = site.context()
    await called(site, "light.turn_on", doing, entity_id=ALCOVE)
    await site.state(ALCOVE, context=doing, **level(30))


async def dry_run(site: TapedSite, on: bool) -> None:
    await site.ask("GET", "/api/settings")
    settings = site.tape[-1][2]["body"]
    await site.ask("PUT", "/api/settings", json={**settings, "dry_run": on})


async def closing(site: TapedSite) -> None:
    await site.until("14:00:00")
    site.answers("scene.turn_on", after=3)
    await site.until("14:00:31")
    site.mark(
        "THIS LOOKS WRONG: as with the visitor to Tours, but in the shop, whose afternoon holds. A customer comes a second after it began, and "
        "with nobody at the wall the shop is held until the chapter ends"
    )
    await site.state(CUSTOMERS, "on")
    await site.until("14:01:20")
    site.answers("scene.turn_on")
    await site.until("14:02:20")
    await site.state(CUSTOMERS, "off")
    await site.until("14:03:20")
    site.mark("in the middle of Closing's slow fade Ann dims the alcove on her tablet")
    await fades_on(site, "gallery_closing", 0.3, "gallery_reception")
    await on_the_tablet(site, ALCOVE, 5)
    await let_go(site, "scene.gallery_closing", ALCOVE)
    await site.until("14:05:20")
    await resume(site)
    await site.until("14:12:20")
    site.mark("the add-on is started again; Home Assistant answers twenty seconds later. After that the stairs go off at the wall")
    await site.restart()
    await site.until("14:12:40")
    await site.connection(True)
    await site.until("14:14:20")
    await at_the_wall(site, "gallery_closing", stairs=0)
    await site.until("14:16:20")
    await resume(site, "shop")
    await site.until("14:18:20")
    site.mark(
        "the alcove goes off at the wall, then a lamp, and in the shop somebody presses Lunch; the add-on is started again before any "
        "of it is put back or judged"
    )
    await at_the_wall(site, "gallery_closing", alcove=0)
    await site.until("14:18:23")
    await site.state(DESK, **level(90))
    await site.press("scene.shop_lunch")
    await site.until("14:18:24")
    await site.restart(connected=True)
    await site.until("14:22:20")
    site.mark("somebody presses Closing at the wall, the button of the look that is on")
    await site.press("scene.gallery_closing")
    await site.until("14:26:20")
    site.mark("the alcove goes off at the wall, and the connection is lost for longer than the lights have to be still")
    await at_the_wall(site, "gallery_closing", alcove=0)
    await site.until("14:26:24")
    await site.connection(False)
    await site.until("14:27:00")
    await site.connection(True)
    await site.until("14:29:20")
    site.mark("somebody presses the cleaning lights; and later dims a lamp, and presses Night nine seconds after that, whose lights are Closing's")
    await site.press("scene.gallery_cleaning")
    await site.until("14:31:20")
    await site.state(CASE, **level(80))
    await site.until("14:31:29")
    await site.press("scene.gallery_night")
    await site.until("14:35:20")
    site.mark("the whole site is put in a dry run; the stairs go off at the wall")
    await dry_run(site, True)
    await site.until("14:36:20")
    await at_the_wall(site, "gallery_closing", stairs=0)
    await site.state(CASE, "off")
    await site.until("14:38:20")
    await site.press("scene.gallery_opening")


async def evening(site: TapedSite) -> None:
    await site.until("14:45:20")
    site.mark("Evening began in the dry run, which is over now")
    await dry_run(site, False)
    await site.until("14:47:20")
    await resume(site, "shop")
    await site.until("14:50:05")
    site.mark("in the shop somebody presses Lunch just after its afternoon has ended, before a tick has seen that")
    await site.press("scene.shop_lunch")
    await site.until("14:51:20")
    site.mark("THIS LOOKS WRONG: somebody presses Evening at the wall, and Cadence takes that for its own look of the dry run coming on")
    await site.press("scene.gallery_evening")
    await site.until("14:54:20")
    site.mark("the stairs go off and the lamp on the desk is turned down; Home Assistant refuses to press the scene that would put the stairs back")
    site.answers("scene.turn_on", refusing="the bridge does not answer")
    await at_the_wall(site, "gallery_evening", stairs=0)
    await site.state(DESK, **level(10))
    await site.until("14:55:20")
    site.answers("scene.turn_on")
    await site.press("scene.gallery_cleaning")
    await site.until("14:57:20")
    site.mark("the stairs once more, and Cadence is switched off a second later")
    await at_the_wall(site, "gallery_evening", stairs=0)
    await site.until("14:57:21")
    await site.ask("POST", "/api/engine/switch", json={"mode": "off"})
    await site.until("14:59:20")
    await site.ask("POST", "/api/engine/switch", json={"mode": "on"})
    await site.until("15:01:20")
    site.mark("somebody dims the lamp by the case, and Home Assistant refuses to send it anything")
    site.answers("light.turn_on", refusing="the lamp does not answer")
    await site.state(CASE, **level(80))
    await site.until("15:02:20")
    site.answers("light.turn_on")
    await site.until("15:04:20")
    site.mark("Ann tries the scene of the cleaning lights from the app; and later the gate is closed, which ends the evening")
    await site.ask("POST", "/api/scenes/cleaning/test")
    await site.until("15:07:20")
    await site.state(GATE, "off")
    await site.until("15:09")


async def script(site: TapedSite) -> None:
    the_building(site.ha)
    await site.begin()
    for chapter in (opening, tours, talk, midday, lecture, workshops, reception, tidying, closing, evening):
        await chapter(site)


def said(message: str) -> tuple[str, str]:
    """A line of Activity, to the letter."""
    return ("log", f'"message": "{message}"')


def said_at(hhmmss: str) -> tuple[str, str]:
    """A line of Activity of that very second."""
    return ("log", f'"ts": {datetime.fromisoformat(f"2026-09-22T{hhmmss}").replace(tzinfo=ZONE).timestamp()}')


EVIDENCE = [
    # The light of a keypad button that changes at a moment of its own wakes a tick. (Nothing else happens in that second.)
    ("page", '"now": "2026-09-22T09:05:20-07:00"'),
    # A keypad light changed at the wall is put back once the lights have been still for ten seconds; so is a lamp.
    said("Long gallery switched off at a wall control: put back"),
    said_at("09:05:30"),
    ("call", '"target": {"entity_id": "scene.gallery_opening"}'),
    said("case lamp changed by hand: put back"),
    said_at("09:10:30"),
    # What is changed meanwhile is put back with it, ten seconds after the last of it, and a minute after the first at the latest.
    said("Long gallery and Alcove changed at a wall control and switch.globe switched off by hand: put back"),
    said_at("09:20:39"),
    said("Stairs and Alcove switched off at a wall control: put back"),
    said("Stairs switched off at a wall control and switch.globe switched off by hand: put back"),
    said_at("09:32:20"),
    # A lamp switched on that the look has off is left on, on the chapter that says so, and put back on another.
    said("desk lamp switched on by hand: left on"),
    said("till lamp switched on by hand: put back"),
    # A change through Home Assistant, by a user, is left as set, and a hold begins, which ends as the next chapter starts. A lamp
    # begins none.
    said("Alcove changed by Ann from Home Assistant: left as set, holding until 09:40"),
    said("Manual hold released at chapter change"),
    said("desk lamp changed by Ann from Home Assistant: left as set"),
    said("switch.globe switched on by hand: put back"),
    # It counts while Cadence waits as well; so does a hold for something else, another look, another chapter and a lost connection.
    said("Alcove changed by Ann from Home Assistant: left as set, holding until 10:20"),
    said("Long gallery switched off at a wall control and case lamp changed by hand: not put back, a hold began"),
    said("Stairs switched off at a wall control: not put back, the look changed"),
    said("Shop sign switched off at a wall control: not put back, the chapter changed"),
    said("Stairs switched off at a wall control: not put back, Home Assistant reconnected"),
    said("Alcove switched off at a wall control: not put back, Home Assistant is not connected"),
    said("The lights of Talk were changed by hand: left as set, holding until 11:00"),
    said("Alcove changed by Ann from Home Assistant: left as set"),
    # In the middle of a slow fade the fade is put back, for the time it had left.
    ("call", '"data": {"duration": 390, "scene": "scene.gallery_talk"}'),
    said("Alcove switched on from Home Assistant: left as set, holding until 14:00"),
    # The chapter that carries on holds nothing, and its next look replaces the change.
    said("Alcove switched off at a wall control: carrying on"),
    said("Variant change → 'Midday' · Busy"),
    # The chapter that holds: at once, whatever is under way stops; and it says who did it.
    ("put", '"reason": "The lights of Lecture were changed by hand", "since": "2026-09-22T11:34:20-07:00"'),
    said("fade cancelled media_player.gallery"),
    said("Long gallery, Alcove and 2 more changed at a wall control: holding until 12:30"),
    said("Stairs switched off by the automation Sun on the stairs: holding until 12:30"),
    said("Long gallery switched off by the script Slides: holding until 12:30"),
    said("The scene Film was pressed at a wall keypad: holding until 12:30"),
    said("Long gallery, Alcove and 2 more changed from Home Assistant: holding until 12:30"),
    said("Stairs changed by the automation Closing time: holding until 12:30"),
    said("Long gallery, Alcove and 2 more changed at a wall control: the hold had already ended"),
    # The one that holds for twenty minutes.
    said("Alcove switched off at a wall control: holding until 13:01"),
    said("Hold over after 20 minutes: fading back to 'Workshops' · On"),
    # Cadence stops putting back what keeps being changed: ten times in a chapter, or three in ten minutes, also when nobody touches
    # anything and the look never lands. A lamp is then left, with no hold.
    said("Shop counter switched off at a wall control: keeps being changed, so Cadence has stopped putting it back: holding until 14:00"),
    said(
        "Long gallery, Alcove and 2 more changed at a wall control: keeps being changed, so Cadence has stopped putting it back: holding until 13:50"
    ),
    said("desk lamp switched on by hand and Long gallery, Alcove and 2 more changed at a wall control: put back"),
    said_at("13:44:20"),
    said("case lamp changed by hand: keeps being changed, so Cadence has stopped putting it back"),
    # A stop drops what waits, and says the hold that began just before.
    said("Alcove switched off at a wall control: not put back, Cadence stopped"),
    said("desk lamp was changed by hand: not put back, Cadence stopped"),
    said("The lights of Shop afternoon were changed by hand: holding until 14:50"),
    # A dry run, a refusal, the switch, and a scene tried from the app.
    said("Stairs switched off at a wall control and case lamp switched off by hand: would be put back (dry run)"),
    said("desk lamp changed by hand: put back; Stairs switched off at a wall control: could not be put back"),
    said("Stairs switched off at a wall control: not put back, Cadence is off"),
    said("Long gallery, Alcove and 2 more changed from the Cadence app: left as set, holding until the chapter ends"),
    # The three passages that look wrong: somebody was at the wall and not in Home Assistant, nobody was at the wall, and somebody was.
    said("Long gallery, Alcove and 2 more changed from Home Assistant: left as set, holding until 09:40"),
    said("Long gallery, Alcove and 2 more changed at a wall control: put back"),
    said_at("09:40:41"),
    said("Shop counter switched on at a wall control: holding until 14:50"),
    said("switch.gallery_evening_led now on as expected"),
    said_at("14:51:20"),
]


async def test_put_back_is_as_on_0_31(tmp_path, monkeypatch):
    tape = await play("put_back", script, SETUP, tmp_path=tmp_path, monkeypatch=monkeypatch)
    held("put_back", tape, EVIDENCE)
