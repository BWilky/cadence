"""A look that changes because someone has just been seen comes on at once, as the look does for someone who walks into an empty
building: its keypad scene is pressed and its lamps go in one burst. Any other change of look inside a chapter (motion gone, the
light outside, a condition) takes the chapter's fade, and so does a chapter that comes on. Someone has just been seen when motion is on
now and the last tick found nobody; and that is what changes the look when, with nobody seen, it would be another. Nothing is stored
for it."""

from __future__ import annotations

import pytest

from cadence.engine.engine import Engine
from cadence.models import Variant, VariantCondition
from cadence.seed import load_seed
from cadence.services import away_periods
from cadence.store import KIND_RUNTIME

from .conftest import FakeHA, make_engine, quick_lamp_checks
from .test_after_midnight import _scene
from .test_away import SENSOR as VISITORS
from .test_away import _setup as _away_setup
from .test_chapter_ends import _ch, _chapter, _tick, clock
from .test_default_chapter import _def, _grounds, _lamps, _plan, _tmpl
from .test_engine import _configure
from .test_presence import SENSOR
from .test_presence import _setup as _presence_setup
from .test_quiet_end import HALL, LIGHTS, _faded, _pressed, _said, at
from .test_sky_engine import quick

DARK, LIGHT = VariantCondition(light="dark"), VariantCondition(light="light")
RECORD = {"date", "chapter_id", "variant_key", "at", "scenes", "music", "sky"}  # what a look's record holds, as before


def _outside(ha: FakeHA, *, dark: bool) -> None:
    """Night, or a bright day (the light level follows at once: `quick`)."""
    ha.set("sun.sun", "below_horizon" if dark else "above_horizon", elevation=-20.0 if dark else 30.0)
    ha.set("sensor.lux", "0" if dark else "600", device_class="illuminance")


def _hall(ha: FakeHA, state: str) -> None:
    ha.set(HALL, state, _age_s=3600)


@pytest.fixture
async def site(store, fake_ha, tmp_path) -> Engine:
    """20:00 on a dark evening with nobody in the hall: Evening (18:00 to 21:00, over 5 minutes, scene.evening), and beneath it
    Nightlight, which fades over 10 minutes and has two looks: Lit (scene.night_lit) while it is dark and someone is in the hall,
    else Quiet (scene.night_quiet)."""
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    e = make_engine(store, fake_ha, tmp_path)
    _configure(e, fake_ha)
    quick(e)
    for sid in ("night_lit", "night_quiet"):
        _scene(e, fake_ha, sid, sid)
    fake_ha.lutron_scenes = {f"scene.{s}": LIGHTS for s in ("evening", "night_lit", "night_quiet")}
    lit = Variant(key="lit", label="Lit", when=VariantCondition(light="dark", motion=True), scene_ids=["night_lit"])
    looks = [lit, Variant(key="quiet", label="Quiet", scene_ids=["night_quiet"])]
    _def(e, "nightlight", "Nightlight", variants=looks, fade_minutes=10, motion_entity=HALL, motion_hold_minutes=0)
    _tmpl(e, _ch("evening", clock("18:00"), "evening_dark", end=clock("21:00"), fade_minutes=5), default="nightlight")
    _outside(fake_ha, dark=True)
    _hall(fake_ha, "off")
    await _tick(e, at("20:00"))
    return e


async def _nightlight(e: Engine) -> None:
    """Nightlight has come on, and its fade is over."""
    await _tick(e, at("21:00"))
    e.exec.forget_lutron_fades()
    assert await _tick(e, at("21:30")) == [] and _chapter(e) == "default:nightlight" and e.look_on.transition is None


async def _seen_in_the_hall(e: Engine) -> None:
    """Someone comes into the hall at 22:00: Lit is on."""
    await _nightlight(e)
    _hall(e.ha, "on")
    await _tick(e, at("22:00"))
    assert e.look_on.record["variant_key"] == "lit"


async def test_a_look_that_changes_because_someone_is_seen_comes_on_at_once(site):
    await _nightlight(site)
    assert site.look_on.record["variant_key"] == "quiet"
    _hall(site.ha, "on")
    calls = await _tick(site, at("22:00"))
    assert _pressed(calls) == ["scene.night_lit"] and _faded(calls) == [] and site.look_on.transition is None
    assert set(site.look_on.record) == RECORD and site.look_on.record["variant_key"] == "lit"
    assert _said(site)[-1] == "Variant change → 'Nightlight' · Lit"  # (said as any change of look is)
    assert await _tick(site, at("22:01")) == []


async def test_its_lamps_go_in_one_burst(site, monkeypatch):
    quick_lamp_checks(monkeypatch)
    _grounds(site, site.ha)
    _lamps(site, "bright", "night_lit", {"light.b": 40})
    await _nightlight(site)
    await site.lamps.settle()
    _hall(site.ha, "on")
    await _tick(site, at("22:00"))
    await site.lamps.settle()
    assert site.lamps.fade is None and site.ha.attr("light.b", "brightness") == 102


async def test_it_fades_off_at_the_chapters_pace_when_motion_stops(site):
    await _seen_in_the_hall(site)
    _hall(site.ha, "off")
    calls = await _tick(site, at("22:20"))
    assert _faded(calls) == [("scene.night_quiet", 600)] and _pressed(calls) == []
    assert set(site.look_on.record) == RECORD and site.look_on.record["variant_key"] == "quiet"
    _hall(site.ha, "on")  # and someone seen again, in the middle of that fade: at once
    calls = await _tick(site, at("22:25"))
    assert _pressed(calls) == ["scene.night_lit"] and _faded(calls) == [] and site.look_on.transition is None


async def test_when_it_gets_light_outside_the_lit_look_fades_off_with_someone_there(site):
    await _seen_in_the_hall(site)
    _outside(site.ha, dark=False)
    calls = await _tick(site, at("22:20"))
    assert _faded(calls) == [("scene.night_quiet", 600)] and _pressed(calls) == []


@pytest.mark.parametrize("came", ["before Nightlight", "while it was light"])
async def test_when_it_gets_dark_with_someone_already_there_the_lit_look_fades_in(site, came):
    """What brings Lit on is the dark, whenever they came: in the light Quiet is the look, with somebody there or nobody."""
    _outside(site.ha, dark=False)
    if came == "before Nightlight":
        _hall(site.ha, "on")
    await _nightlight(site)
    _hall(site.ha, "on")
    assert await _tick(site, at("21:40")) == [] and site.look_on.record["variant_key"] == "quiet"
    _outside(site.ha, dark=True)
    calls = await _tick(site, at("22:40"))
    assert _faded(calls) == [("scene.night_lit", 600)] and _pressed(calls) == []


async def test_whoever_walks_in_in_the_dark_gets_it_at_once_though_others_left_in_the_light(site):
    _outside(site.ha, dark=False)
    _hall(site.ha, "on")
    await _nightlight(site)
    _hall(site.ha, "off")
    assert await _tick(site, at("21:40")) == []  # they leave: it is light, and Quiet stays
    _outside(site.ha, dark=True)
    assert await _tick(site, at("22:40")) == [] and site.look_on.record["variant_key"] == "quiet"
    _hall(site.ha, "on")
    calls = await _tick(site, at("23:00"))
    assert _pressed(calls) == ["scene.night_lit"] and _faded(calls) == []


async def test_a_look_applied_by_hand_with_someone_there_goes_back_at_the_chapters_pace(site):
    await _seen_in_the_hall(site)
    assert await site.by_request.look(None, "quiet")
    calls = await _tick(site, at("22:01"))
    assert _faded(calls) == [("scene.night_lit", 600)] and _pressed(calls) == []


async def test_entering_a_chapter_with_someone_there_takes_the_chapters_fade(site):
    _hall(site.ha, "on")  # (seen on the very tick Nightlight comes on)
    calls = await _tick(site, at("21:00"))
    assert _faded(calls) == [("scene.night_lit", 600)] and _pressed(calls) == [] and _chapter(site) == "default:nightlight"
    assert site.look_on.transition["what"] == "chapter"


async def test_a_change_of_look_with_nobody_seen_is_as_before_and_stores_no_new_key(site):
    """By the light outside, on a chapter with a motion sensor (the building's own) and nobody on it."""
    dim = Variant(key="dim", label="Dim", when=DARK, scene_ids=["night_quiet"])
    evening = _ch("evening", clock("18:00"), variants=[dim, Variant(key="on", label="On", scene_ids=["evening_dark"])], fade_minutes=5)
    _tmpl(site, evening, default="nightlight")
    calls = await _tick(site, at("20:30"))
    assert _faded(calls) == [("scene.night_quiet", 300)]
    _outside(site.ha, dark=False)
    calls = await _tick(site, at("20:40"))
    assert _faded(calls) == [("scene.evening", 300)] and _pressed(calls) == [] and site.look_on.transition["what"] == "variant"
    assert set(site.look_on.record) == RECORD == set(site.store.get(KIND_RUNTIME, "state")["applied"])


async def test_a_cloud_with_people_there_changes_the_look_at_the_chapters_pace(site):
    """A day chapter begun before anyone was in, on the building's own motion sensor, with a look for a hall in use."""
    used = Variant(key="used", label="Used", when=VariantCondition(sky=["cloudy"], motion=True), scene_ids=["night_lit"])
    _tmpl(site, _ch("day", clock("08:00"), variants=[used, Variant(key="on", label="On", scene_ids=["evening_dark"])], fade_minutes=5))
    _outside(site.ha, dark=False)
    await _tick(site, at("08:00", 23))
    site.ha.set("binary_sensor.motion", "on")
    for hhmm in ("09:00", "10:00"):
        assert await _tick(site, at(hhmm, 23)) == [] and site.look_on.record["variant_key"] == "on", hhmm
    site.ha.set("sensor.lux", "150", device_class="illuminance")
    calls = await _tick(site, at("10:20", 23))
    assert _faded(calls) == [("scene.night_lit", 300)] and _pressed(calls) == []


@pytest.mark.parametrize("came", ["at 20:30", "as it gets dark"])
async def test_looks_that_do_not_depend_on_motion_never_change_at_once(site, came):
    """Whoever comes, and when, also on the very tick the light changes: with nobody seen it would be the same look."""
    dim = Variant(key="dim", label="Dim", when=DARK, scene_ids=["night_quiet"])
    looks = [dim, Variant(key="on", label="On", when=LIGHT, scene_ids=["evening_dark"])]
    _tmpl(site, _ch("evening", clock("18:00"), variants=looks, fade_minutes=5, motion_entity=HALL, motion_hold_minutes=0), default="nightlight")
    _outside(site.ha, dark=False)
    await _tick(site, at("20:20"))
    if came == "at 20:30":
        _hall(site.ha, "on")
    assert await _tick(site, at("20:30")) == [] and site.look_on.record["variant_key"] == "on"
    _hall(site.ha, "on")
    _outside(site.ha, dark=True)
    calls = await _tick(site, at("20:40"))
    assert _faded(calls) == [("scene.night_quiet", 300)] and _pressed(calls) == []


# ------------------------------------------------------------------------------------- when the last tick could not tell


@pytest.mark.parametrize("answers", ["from the first tick", "after the first tick"])
async def test_someone_found_by_the_first_tick_that_can_tell_is_faded_to_at_the_chapters_pace(site, store, fake_ha, tmp_path, answers):
    """After a restart. Known, and accepted: nothing is stored of who was there, so whoever that tick finds is not known to have just
    come. (In the add-on the first tick runs before Home Assistant answers.) Once a tick has found nobody, whoever comes next gets the
    look at once."""
    await _nightlight(site)
    await site.stop()
    _hall(fake_ha, "on")
    late = answers == "after the first tick"
    if late:
        fake_ha.connected.clear()
    again = make_engine(store, fake_ha, tmp_path, connect=not late)
    if late:
        assert await _tick(again, at("22:09")) == []
        fake_ha.connected.set()
        again.on_connection(True)
    calls = await _tick(again, at("22:10"))
    assert _faded(calls) == [("scene.night_lit", 600)] and _pressed(calls) == []
    _hall(fake_ha, "off")
    assert _faded(await _tick(again, at("22:30"))) == [("scene.night_quiet", 600)]
    _hall(fake_ha, "on")
    calls = await _tick(again, at("22:50"))
    assert _pressed(calls) == ["scene.night_lit"] and _faded(calls) == []


async def test_a_sensor_that_answers_again_with_someone_there_changes_the_look_at_the_chapters_pace(site):
    await _nightlight(site)
    _hall(site.ha, "unavailable")
    assert await _tick(site, at("22:00")) == [] and site.last_status.motion["active"] is None
    _hall(site.ha, "on")
    calls = await _tick(site, at("22:10"))
    assert _faded(calls) == [("scene.night_lit", 600)] and _pressed(calls) == []


async def test_after_a_restart_whoever_comes_once_a_tick_has_found_nobody_gets_it_at_once(site, store, fake_ha, tmp_path):
    await _nightlight(site)
    await site.stop()
    again = make_engine(store, fake_ha, tmp_path)
    assert await _tick(again, at("22:00")) == []
    _hall(fake_ha, "on")
    calls = await _tick(again, at("22:01"))
    assert _pressed(calls) == ["scene.night_lit"] and _faded(calls) == []


async def test_the_tick_does_not_read_who_was_there_from_the_status(site):
    """The status is what the tick says, for the pages and the entities: with none there, whoever comes gets the look at once."""
    await _nightlight(site)
    site.last_status = None
    _hall(site.ha, "on")
    calls = await _tick(site, at("22:00"))
    assert _pressed(calls) == ["scene.night_lit"] and _faded(calls) == []


async def test_whoever_comes_on_a_tick_that_breaks_while_sending_gets_the_look_at_once_on_the_next(site, monkeypatch):
    """The look did not go out, so they have still just come: a sighting is remembered once the tick has sent what it sends."""

    async def breaks(*args, **kwargs):
        raise RuntimeError("the look could not be sent")

    await _nightlight(site)
    _hall(site.ha, "on")
    with monkeypatch.context() as broken:
        broken.setattr(site.sender, "send", breaks)
        with pytest.raises(RuntimeError, match="could not be sent"):
            await _tick(site, at("22:00"))
    assert site.look_on.record["variant_key"] == "quiet"
    calls = await _tick(site, at("22:01"))
    assert _pressed(calls) == ["scene.night_lit"] and _faded(calls) == [] and site.look_on.transition is None


@pytest.mark.parametrize("why", ["a manual hold", "Cadence is off"])
async def test_whoever_comes_while_nothing_can_be_sent_gets_the_look_at_the_chapters_pace_when_it_can(site, why):
    """Known, and accepted: on a tick that sends nothing (here under a manual hold) they are seen all the same, and on the next they
    have not just come. Not when Cadence is switched on: that brings the look at once, whoever is there."""
    await _nightlight(site)
    if why == "a manual hold":
        site.hold.begin("Held from the app")
    else:
        await site.switch.off()
    _hall(site.ha, "on")
    assert await _tick(site, at("22:00")) == [] and site.look_on.record["variant_key"] == "quiet"
    if why == "a manual hold":
        site.hold.release("released by the test")
    else:
        await site.switch.on()
    calls = await _tick(site, at("22:01"))
    paced = [("scene.night_lit", 600)], []
    assert (_faded(calls), _pressed(calls)) == (paced if why == "a manual hold" else ([], ["scene.night_lit"]))


async def test_after_a_restart_someone_who_is_there_already_changes_nothing(site, store, fake_ha, tmp_path):
    await _seen_in_the_hall(site)
    await site.stop()
    again = make_engine(store, fake_ha, tmp_path)
    assert await _tick(again, at("22:10")) == []
    _outside(fake_ha, dark=False)
    assert _faded(await _tick(again, at("22:20"))) == [("scene.night_quiet", 600)]


# ----------------------------------------------------------------- where motion is the building in use, or someone visiting


def _by_the_light(e: Engine, ha: FakeHA, **template) -> None:
    """The day is one chapter from 08:00 (over 10 minutes) with a look for the dark (scene.day_cloudy) and one for the light
    (scene.day_sunny)."""
    quick(e)
    looks = [Variant(key="dim", label="Dim", when=DARK, scene_ids=["day_cloudy"]), Variant(key="on", label="On", scene_ids=["day_sunny"])]
    _tmpl(e, _ch("day", clock("08:00"), variants=looks, fade_minutes=10), default=None, **template)
    ha.lutron_scenes = {f"scene.{s}": LIGHTS for s in ("day_sunny", "day_cloudy")}


async def test_in_a_building_that_runs_only_when_occupied_only_walking_in_is_at_once(engine, fake_ha):
    """There "motion" is the building in use. Nothing is sent while it is empty, whatever the light does; whoever walks in gets
    the look at once, as before; and while it is in use the light outside changes the look at the chapter's pace."""
    _presence_setup(engine, fake_ha, led="on", sensor="off")
    _by_the_light(engine, fake_ha, presence=engine.templates()["standard_day"].presence)
    assert await _tick(engine, at("09:00")) == [] and engine.only_occupied.record.state == "empty"
    _outside(fake_ha, dark=True)
    assert await _tick(engine, at("09:20")) == [] and engine.look_on.record["noted"] is True
    fake_ha.set(SENSOR, "on")
    calls = await _tick(engine, at("09:30"))
    assert _pressed(calls) == ["scene.day_cloudy"] and _faded(calls) == []
    _outside(fake_ha, dark=False)
    calls = await _tick(engine, at("09:50"))
    assert _faded(calls) == [("scene.day_sunny", 600)] and _pressed(calls) == [] and engine.only_occupied.record.state == "in_use"


async def test_during_a_visit_the_light_outside_changes_the_look_at_the_chapters_pace(engine, fake_ha):
    """In an away period "motion" is someone visiting: the visit's own look comes up as Away brings it."""
    _away_setup(engine, fake_ha)
    _by_the_light(engine, fake_ha)
    await _tick(engine, at("09:00"))
    assert engine.away_mode.record.state == "away"
    fake_ha.set(VISITORS, "on")
    assert _pressed(await _tick(engine, at("09:10"))) == ["scene.day_sunny"]
    assert engine.away_mode.record.state == "visit"
    _outside(fake_ha, dark=True)
    calls = await _tick(engine, at("09:30"))
    assert _faded(calls) == [("scene.day_cloudy", 600)] and _pressed(calls) == [] and engine.away_mode.record.state == "visit"


async def test_a_look_only_counted_as_on_changes_at_the_chapters_pace_after_a_resume(engine, fake_ha):
    """Run only when occupied starts on lights that are on with nobody on the sensors: in use, under a hold, and the chapter's look
    is counted as on without being sent. After a Resume the light outside changes it at the chapter's pace: nobody was just seen."""
    _presence_setup(engine, fake_ha, led="off", sensor="off")
    _by_the_light(engine, fake_ha, presence=engine.templates()["standard_day"].presence)
    assert await _tick(engine, at("09:00")) == [] and engine.only_occupied.record.state == "in_use" and engine.hold.active
    engine.look_back.resume("released from the app")
    assert await _tick(engine, at("09:10")) == [] and engine.look_on.record["noted"] is True
    _outside(fake_ha, dark=True)
    calls = await _tick(engine, at("09:20"))
    assert _faded(calls) == [("scene.day_cloudy", 600)] and _pressed(calls) == []


def _by_motion(e: Engine, ha: FakeHA, **template) -> None:
    """The day is one chapter from 08:00 (over 10 minutes) with a look by motion (scene.day_sunny), else scene.day_cloudy."""
    lit = Variant(key="lit", label="Lit", when=VariantCondition(motion=True), scene_ids=["day_sunny"])
    looks = [lit, Variant(key="quiet", label="Quiet", scene_ids=["day_cloudy"])]
    _tmpl(e, _ch("day", clock("08:00"), variants=looks, fade_minutes=10, motion_hold_minutes=0), default=None, **template)
    ha.lutron_scenes = {f"scene.{s}": LIGHTS for s in ("day_sunny", "day_cloudy")}


async def test_a_look_applied_by_hand_in_an_empty_building_goes_back_at_the_chapters_pace(engine, fake_ha):
    """It brings the building into use, with nobody seen."""
    _presence_setup(engine, fake_ha, led="on", sensor="off")
    _by_motion(engine, fake_ha, presence=engine.templates()["standard_day"].presence)
    await _tick(engine, at("09:00"))
    assert engine.only_occupied.record.state == "empty" and await engine.by_request.look(None, "quiet")
    calls = await _tick(engine, at("09:01"))
    assert _faded(calls) == [("scene.day_sunny", 600)] and _pressed(calls) == [] and engine.only_occupied.record.state == "in_use"


async def test_run_only_when_occupied_starting_with_someone_there_is_as_before(engine, fake_ha):
    """On lights that are on: in use at once, and the look for that comes on at the chapter's pace."""
    _presence_setup(engine, fake_ha, led="off", sensor="off")
    presence = engine.templates()["standard_day"].presence
    _by_motion(engine, fake_ha)
    await _tick(engine, at("09:00"))
    fake_ha.set(SENSOR, "on")
    _by_motion(engine, fake_ha, presence=presence)
    calls = await _tick(engine, at("09:10"))
    assert _faded(calls) == [("scene.day_sunny", 600)] and _pressed(calls) == [] and engine.only_occupied.record.state == "in_use"


async def test_run_only_when_occupied_stopping_with_someone_there_changes_the_look_at_the_chapters_pace(engine, fake_ha):
    """Until then nobody asked the chapter's own sensor: "empty" was the mode's answer, and says nothing of who was there."""
    _presence_setup(engine, fake_ha, led="on", sensor="off")
    fake_ha.set(VISITORS, "off", _age_s=7200)
    presence = engine.templates()["standard_day"].presence.model_copy(update={"sensor": VISITORS})
    _by_motion(engine, fake_ha, presence=presence)
    await _tick(engine, at("09:00"))
    fake_ha.set(SENSOR, "on")  # the chapter's sensor, which the mode does not go by
    assert await _tick(engine, at("09:10")) == [] and engine.only_occupied.record.state == "empty"
    assert engine.look_on.record["variant_key"] == "quiet"
    _by_motion(engine, fake_ha)
    calls = await _tick(engine, at("09:20"))
    assert _faded(calls) == [("scene.day_sunny", 600)] and _pressed(calls) == [] and engine.only_occupied.record is None


async def test_an_away_period_ending_with_someone_there_changes_the_look_at_the_chapters_pace(site):
    """An end that brings no change of template of its own: at midnight, into a day that runs only when occupied, under yesterday's
    last chapter, which has the id of the Away template's (a duplicate) and runs on to its own end."""
    _away_setup(site, site.ha, period=None)
    _presence_setup(site, site.ha, led="on", sensor="off", lutron=False)
    presence = site.templates()["standard_day"].presence
    lit = Variant(key="lit", label="Lit", when=VariantCondition(motion=True), scene_ids=["night_lit"])
    quiet = Variant(key="quiet", label="Quiet", scene_ids=["night_quiet"])
    late = _ch("late", clock("18:00"), variants=[lit, quiet], end=clock("02:00"), fade_minutes=5)
    _tmpl(site, late, default=None, tid="late_day", name="Late")
    _tmpl(site, late.model_copy(update={"variants": [quiet]}), default=None, tid="away", name="Away")
    _tmpl(site, _ch("day", clock("08:00")), default=None, presence=presence)
    _plan(site, "2026-09-22", template_id="late_day")
    assert away_periods.away_add(site, "2026-09-22", "2026-09-22")[0]
    await _tick(site, at("23:00"))
    assert site.away_mode.record.state == "away" and (site.look_on.record["chapter_id"], site.look_on.record["variant_key"]) == ("late", "quiet")
    site.ha.set(SENSOR, "on")
    assert await _tick(site, at("23:59")) == []
    calls = await _tick(site, at("00:01", 23))
    assert site.away_mode.record is None and site.only_occupied.record is None and _chapter(site) == "late"
    assert _faded(calls) == [("scene.night_lit", 300)] and _pressed(calls) == []


async def test_an_away_period_starting_with_someone_there_is_as_before(engine, fake_ha):
    _away_setup(engine, fake_ha, period=None)
    _by_motion(engine, fake_ha)
    await _tick(engine, at("09:00"))
    fake_ha.set(VISITORS, "on")
    assert away_periods.away_add(engine, "2026-09-22", "2026-09-24")[0]
    calls = await _tick(engine, at("09:10"))
    assert _faded(calls) == [("scene.day_sunny", 600)] and _pressed(calls) == [] and engine.away_mode.record.state == "visit"
