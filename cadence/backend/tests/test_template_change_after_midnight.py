"""A template change that does not apply now never rewrites or forgets the record of a chapter it is not about, and whose look is
on (`Overlays.look_is_on`): a chapter of yesterday's, or a default beneath that is still the day's default after the change. Whoever
makes the change, and whether or not Cadence can send at that moment, that chapter goes on as if nothing had been changed, until
today's first chapter starts. One whose look is not on waits for that chapter.

The site is that of `test_quiet_end.py`: Evening (18:30, scene.evening), with Nightlight beneath (scene.night_quiet over 10
minutes), and somebody in the hall. The 23rd has the same template, until it is given the template Other."""

from __future__ import annotations

import copy
from datetime import date

import pytest

from cadence.engine.engine import Engine
from cadence.engine.reporting.publish import STATUS_ENTITY
from cadence.models import AwayConfig, ChapterMusic, MusicAction, RuleCondition, TemplateRule, Variant, VariantCondition
from cadence.seed import load_seed
from cadence.services import away_periods

from .conftest import FakeHA, make_engine
from .test_after_midnight import _scene, marked
from .test_chapter_ends import _ch, _chapter, _logged, _tick, clock
from .test_default_chapter import _def, _tmpl
from .test_engine import _freeze
from .test_presence import OFF_LED, SENSOR, _block
from .test_presence import _setup as _presence_setup
from .test_publish import _last, _settle
from .test_quiet_end import (
    BOOKINGS,
    DAY,
    QUIET_END,
    YARD,
    _again,
    _faded,
    _music_calls,
    _pressed,
    _quiet_since,
    _said,
    _since,
    _site,
    at,
)
from .test_rejudge import _stale
from .test_sky_engine import quick

DAY2 = "2026-09-23"
UNTIL_FOUR = QUIET_END.model_copy(update={"latest": "04:00"})
CHANGES = ["now", "next_chapter", "a booking"]  # a person's, at once or from the next chapter; or a rule's
OFF, GONE = "Cadence off", "Home Assistant away"  # why nothing can be sent (no booking is read while Home Assistant is away)
SENDS_NOTHING = [(OFF, None), (GONE, None), *((OFF, how) for how in CHANGES), (GONE, "now"), (GONE, "next_chapter")]

BY_THE_SKY = [
    Variant(key="on", label="On", when=VariantCondition(sky=["sunny"]), scene_ids=["evening_dark"]),
    Variant(key="dim", label="Dim", scene_ids=["evening_dim"]),
]


def _playlist(name: str) -> ChapterMusic:
    return ChapterMusic(plays=[MusicAction(kind="play_playlist", entity_id="media_player.hall", media_content_id=f"spotify:playlist:{name}")])


async def _after_midnight(store, ha: FakeHA, tmp_path, *more, first=None, **evening) -> tuple[Engine, FakeHA]:
    """The site at 00:10. `more` and `evening` as `_site` takes them; `first` as `_to_midnight` does."""
    e, ha = await _site(store, ha, tmp_path, *more, **evening)
    await _to_midnight(e, first)
    return e, ha


async def _to_midnight(e: Engine, first=None, *, default: str | None = "nightlight", on: str = "evening") -> None:
    """On to 00:10, where the chapter `on` runs. Today has its template by a rule, and a booking would give it Other, whose first
    chapter is `first` (else Morning, 07:00) and which picks that default."""
    _tmpl(e, first or _ch("morning", clock("07:00")), default=default, tid="other", name="Other")
    s = e.settings()
    s.calendars, s.rule_scan_until = [BOOKINGS], "12:00"
    s.rules = [
        TemplateRule(id="booked", name="Booked", template_id="other", conditions=[RuleCondition(kind="calendar", terms=[], calendars=[BOOKINGS])]),
        TemplateRule(id="every_day", name="Every day", template_id="standard_day"),
    ]
    e.save_settings(s)
    assert await _sent(e, "00:10") == [] and _chapter(e) == on


async def _sent(e: Engine, when: str) -> list:
    """One tick at that time of the 23rd: what it sent."""
    return [c for c in await _tick(e, at(when, day=23)) if c[0] != "calendar"]


async def _stop_sending(e: Engine, why: str) -> None:
    if why == OFF:
        await e.switch.off()
    else:
        e.ha.connected.clear()


async def _send_again(e: Engine, why: str) -> None:
    if why == OFF:
        await e.switch.on()
    else:
        e.ha.connected.set()
        e.on_connection(True)


async def _change(e: Engine, ha: FakeHA, how: str, when: str, says: str = "; its first chapter has not started yet") -> list:
    """Today is given the template Other: what was sent. `says`: the end of the answer to a person."""
    n = len(ha.calls)
    if how == "a booking":
        ha.calendar_events.append({"calendar": BOOKINGS, "summary": "Group visit", "start": DAY2, "end": "2026-09-24"})
        _stale(e)
        await _tick(e, at(when, day=23))
        assert e.plan(date(2026, 9, 23)).decision.rule_id == "booked"
    else:
        _freeze(e, at(when, day=23))
        answer = await e.template_change.ask({"template_id": "other", "when": how})
        assert answer == (True, f"Today switched to Other{says}")
    assert e.last_status.template_id == "other"
    return [c for c in ha.calls[n:] if c[0] != "calendar"]


@pytest.mark.parametrize("how", [None, *CHANGES])
async def test_yesterdays_evening_fades_out_as_if_nothing_had_been_changed(store, fake_ha, tmp_path, how):
    """The last people leave at 00:30. A person's change comes before that, a booking is read after it."""
    e, ha = await _after_midnight(store, fake_ha, tmp_path, end=UNTIL_FOUR)
    on = copy.deepcopy(e.look_on.record)
    if how in ("now", "next_chapter"):
        assert await _change(e, ha, how, "00:20") == [] and e.look_on.record == on
    _quiet_since(ha, "00:30", day=23)
    if how == "a booking":
        assert await _change(e, ha, how, "00:38") == [] and e.look_on.record == on
    assert await _sent(e, "00:44") == [] and e.look_on.record == on
    assert _faded(await _sent(e, "00:45")) == [("scene.night_quiet", 600)]
    closing = {"since": at("00:45", day=23).isoformat(), "until": at("00:55", day=23).isoformat()}
    assert e.last_status.closing == e.look_on.record["closing"] == closing and "deferred" not in e.look_on.record
    assert await _sent(e, "00:54") == [] and _chapter(e) == "evening"
    assert _faded(await _sent(e, "00:55")) == [("scene.night_quiet", 600)]
    assert e.remembered.ended == {f"{DAY}|evening": at("00:55", day=23).isoformat()} and _chapter(e) == "default:nightlight"


@pytest.mark.parametrize("how", [None, *CHANGES])
async def test_a_manual_hold_on_yesterdays_evening_stays_until_the_building_is_quiet(store, fake_ha, tmp_path, how):
    e, ha = await _after_midnight(store, fake_ha, tmp_path, end=UNTIL_FOUR)
    e.hold.begin("dimmed at the wall")
    if how:
        assert await _change(e, ha, how, "00:20") == []
    assert await _sent(e, "00:25") == [] and e.hold.active and _logged(e, "Manual hold released") == []
    _quiet_since(ha, "00:30", day=23)
    assert await _sent(e, "00:44") == [] and e.hold.active
    assert _faded(await _sent(e, "00:45")) == [("scene.night_quiet", 600)] and not e.hold.active
    assert _logged(e, "Manual hold released") == ["Manual hold released: the building is quiet"]


@pytest.mark.parametrize("how", [None, *CHANGES])
async def test_yesterdays_evening_still_follows_the_light_outside(store, fake_ha, tmp_path, how):
    """An evening with no end, and a look for a bright sky and one for any other."""
    e, ha = await _after_midnight(store, fake_ha, tmp_path, end=None, variants=BY_THE_SKY)
    quick(e)
    assert await _sent(e, "00:15") == [] and e.look_on.record["variant_key"] == "on"
    if how:
        assert await _change(e, ha, how, "00:20") == []
    ha.set("sensor.lux", "100")
    assert _faded(await _sent(e, "00:25")) == [("scene.evening_dim", 300)]
    assert (e.look_on.record["date"], e.look_on.record["chapter_id"], e.look_on.record["variant_key"]) == (DAY, "evening", "dim")


@pytest.mark.parametrize("cid", ["morning", "evening"])
@pytest.mark.parametrize("how", CHANGES)
async def test_todays_first_chapter_starts_as_one_of_the_new_template(store, fake_ha, tmp_path, how, cid):
    """Also when it has the id of the chapter that runs on from yesterday."""
    first = _ch(cid, clock("07:00"), music=_playlist("B"))
    e, ha = await _after_midnight(store, fake_ha, tmp_path, first=first, end=None, music=_playlist("A"))
    assert await _change(e, ha, how, "00:20") == [] and await _sent(e, "06:59") == [] and "other" not in e.template_runs.by_template
    await _settle()  # (music is started beside the tick)
    ha.calls.clear()
    assert _pressed(await _sent(e, "07:00")) == ["scene.day_sunny"]
    await _settle()
    assert len(_music_calls(ha.calls)) == 1 and _logged(e, "Music for") == ["Music for 'Evening'", f"Music for '{cid.capitalize()}'"]
    assert (e.look_on.record["date"], e.look_on.record["chapter_id"], e.look_on.record["scenes"]) == (DAY2, cid, ["day_sunny"])
    assert (e.look_on.record["music"]["key"], e.look_on.record["music"]["ran"]) == (f"{DAY2}|{cid}", True)
    assert [r["date"] for r in e.template_runs.by_template["other"]] == [DAY2] and await _sent(e, "07:01") == []


@pytest.mark.parametrize("how", CHANGES)
async def test_after_a_restart_the_look_that_is_on_is_watched_again(store, fake_ha, tmp_path, how):
    e, ha = await _after_midnight(store, fake_ha, tmp_path, end=UNTIL_FOUR)
    await _change(e, ha, how, "00:20")
    e = await _again(e, store, ha, tmp_path, "00:30")
    assert await _sent(e, "00:31") == [] and e.look_watch.active_leds == {"switch.led_evening"}
    await ha.fire("switch.led_evening", "off")
    assert e.hold.active and e.hold.reason == "The lights of Evening — Dark were changed by hand"


async def test_a_chapter_after_midnight_goes_on_when_a_rule_replaces_todays_decision(store, fake_ha, tmp_path):
    """Late, marked after midnight, with a fixed end and no other look. What is sent, said and posted is what 0.29.0 did. Only the
    record differs: it stays Late's own, where 0.29.0 wrote one of a look never sent."""
    late = _ch("late", marked(kind="clock", time="00:15"), "evening_dim", end=clock("05:00"), fade_minutes=5)
    e, ha = await _after_midnight(store, fake_ha, tmp_path, late, first=_ch("dusk", clock("18:00")), end=None)
    assert _faded(await _sent(e, "00:15")) == [("scene.evening_dim", 300)] and await _sent(e, "00:21") == []  # (its fade is over)
    await _settle()
    on, said, before = copy.deepcopy(e.look_on.record), len(_said(e)), _last(ha, STATUS_ENTITY)[2]
    assert (on["date"], on["chapter_id"], on["scenes"]) == (DAY, "late", ["evening_dim"])

    assert await _change(e, ha, "a booking", "00:38") == [] and e.look_on.record == on
    await _settle()
    after = _last(ha, STATUS_ENTITY)[2]
    assert {k for k in after if after[k] != before[k]} == {"template", "template_id", "template_reason", "timeline", "events"}
    assert (after["chapter"]["id"], after["carry_over"]["until"]) == ("late", at("05:00", day=23).isoformat())
    assert _logged(e, "now 'Other'") == [f"{DAY2}: now 'Other' (Booked), was 'Ends' (Every day): calendar: Group visit, from the next chapter"]

    assert await _sent(e, "00:42") == await _sent(e, "04:59") == [] and e.look_on.record == on
    assert _faded(await _sent(e, "05:00")) == [("scene.night_quiet", 600)] and await _sent(e, "17:59") == []
    assert _pressed(await _sent(e, "18:00")) == ["scene.day_sunny"]
    assert _said(e)[said:] == ["'Late' ended", "Entering 'Nightlight' · Quiet", "Entering 'Dusk' · On"]


# ------------------------------------------------------------------------------ the change is made while nothing can be sent


SAVED = {OFF: " (saved, Cadence is off)", GONE: " (saved, Home Assistant is not connected)"}


@pytest.mark.parametrize("held", [False, True], ids=["", "a manual hold"])
@pytest.mark.parametrize("why, how", SENDS_NOTHING)
async def test_nothing_of_yesterdays_evening_is_sent_again_when_cadence_can_act_again(store, fake_ha, tmp_path, why, how, held):
    """Not its look, not its music, and a manual hold on it stays. Switching Cadence on brings the look of what is running back, at
    once, and that is the evening's: its record is as it was."""
    e, ha = await _after_midnight(store, fake_ha, tmp_path, end=UNTIL_FOUR, music=_playlist("A"))
    if held:
        e.hold.begin("dimmed at the wall")
    await _settle()
    ha.calls.clear()
    on = copy.deepcopy(e.look_on.record)
    await _stop_sending(e, why)
    await _sent(e, "00:15")
    if how:
        assert await _change(e, ha, how, "00:20", SAVED[why]) == []
    await _send_again(e, why)
    back = why == OFF and not held
    assert _pressed(await _sent(e, "00:40")) == (["scene.evening"] if back else []) and await _sent(e, "00:41") == []
    assert e.look_on.record == ({**on, "at": at("00:40", day=23).isoformat()} if back else on) and e.hold.active is held
    await _settle()
    assert _music_calls(ha.calls) == [] and _logged(e, "Music for") == ["Music for 'Evening'"]


@pytest.mark.parametrize("fading", [False, True], ids=["not yet", "in mid-fade"])
@pytest.mark.parametrize("why, how", SENDS_NOTHING)
async def test_a_quiet_evening_of_yesterdays_still_fades_out_when_cadence_can_act_again(store, fake_ha, tmp_path, why, how, fading):
    """Nothing can be sent from 00:37 to 00:40. The last people left at 00:24, so the fade-out begins at 00:40; or at 00:20, and it
    has been under way since 00:35, and ends when it was due. Switching Cadence off stops it: then it begins again at 00:40."""
    e, ha = await _after_midnight(store, fake_ha, tmp_path, end=UNTIL_FOUR)
    _quiet_since(ha, "00:20" if fading else "00:24", day=23)
    assert _faded(await _sent(e, "00:35")) == ([("scene.night_quiet", 600)] if fading else [])
    on = copy.deepcopy(e.look_on.record)
    await _stop_sending(e, why)
    await _sent(e, "00:37")
    if how:
        if why == OFF:
            on.pop("closing", None)
        assert await _change(e, ha, how, "00:38", SAVED[why]) == [] and e.look_on.record == on
    await _send_again(e, why)
    goes_on = fading and why != OFF
    assert _faded(await _sent(e, "00:40")) == ([] if goes_on else [("scene.night_quiet", 600)])
    over = "00:45" if goes_on else "00:50"
    assert e.look_on.record["closing"]["until"] == at(over, day=23).isoformat() and await _sent(e, "00:44") == []
    assert _faded(await _sent(e, over)) == [("scene.night_quiet", 600)]
    assert e.remembered.ended == {f"{DAY}|evening": at(over, day=23).isoformat()} and _chapter(e) == "default:nightlight"


@pytest.mark.parametrize("why", [OFF, GONE])
async def test_a_chapter_of_todays_comes_up_when_cadence_can_act_again_as_before(store, fake_ha, tmp_path, why):
    """By day the change is about the chapter that is on: the new template's Evening, though it has the old one's id."""
    e, ha = await _site(store, fake_ha, tmp_path)
    _tmpl(e, _ch("evening", clock("18:30"), "evening_dim"), default="nightlight", tid="other", name="Other")
    _freeze(e, at("21:00"))
    await _stop_sending(e, why)
    assert await e.template_change.ask({"template_id": "other"}) == (True, f"Today switched to Other{SAVED[why]}")
    assert ha.calls == [] and e.look_on.record is None
    await _send_again(e, why)
    assert _pressed(await _tick(e, at("21:10"))) == ["scene.evening_dim"] and e.look_on.record["scenes"] == ["evening_dim"]


async def test_a_move_of_aways_is_about_yesterdays_chapter_too(store, fake_ha, tmp_path):
    """The away period ends at 00:00 while Home Assistant is away. The Away template is a duplicate of the day's, with a look of its
    own, so its Evening has the same id: the look that is on is still not the day's, which comes up when Cadence can act again."""
    e, ha = await _site(store, fake_ha, tmp_path, end=None)
    _tmpl(e, _ch("evening", clock("18:30"), "evening_dim"), default="nightlight", tid="away", name="Away")
    ha.set(YARD, "off")
    s = e.settings()
    s.away = AwayConfig(template_id="away", sensor=YARD, timeouts=[{"start": "00:00", "minutes": 15}], fade_back_minutes=10)
    e.save_settings(s)
    assert away_periods.away_add(e, DAY, DAY)[0]
    assert _faded(await _tick(e, at("20:10"))) == [("scene.evening_dim", 600)]
    e.exec.forget_lutron_fades()
    await _stop_sending(e, GONE)
    assert await _sent(e, "00:05") == [] and e.away_mode.record is None
    await _send_again(e, GONE)
    assert _faded(await _sent(e, "00:10")) == [("scene.evening", 300)]
    assert (e.look_on.record["date"], e.look_on.record["chapter_id"], e.look_on.record["scenes"]) == (DAY, "evening", ["evening_dark"])


# --------------------------------------------------------------------- the default is on, and is still the day's default after it


BY_MOTION = [
    Variant(key="motion", label="Motion", when=VariantCondition(motion=True), scene_ids=["evening_dim"]),
    Variant(key="quiet", label="Quiet", scene_ids=["night_quiet"]),
]
FROM_MORNING = "; it takes over at its next chapter, Morning, at 07:00"
WAITS = ["next_chapter", "a booking"]  # the changes that wait while a default runs (one "now" sends the default's look)
WHOSE = pytest.mark.parametrize("whose", ["the storyline's", "each template's"])


async def _under_nightlight(
    store, ha: FakeHA, tmp_path, whose: str = "the storyline's", *, other: str | None = None, booked: bool = False, looks=BY_MOTION
) -> tuple[Engine, FakeHA]:
    """The site at 00:10. Evening ended at 23:00 and Nightlight has been on since, over 5 minutes: the storyline's default beneath
    every day, or what each template picks (`other`: what Other picks instead). It has a look for somebody in the yard, where nobody
    is, or `looks`. `booked`: a booking has given today Other."""
    ha.set(YARD, "off", _age_s=7200)
    own = "nightlight" if whose == "each template's" else None
    night = {"variants": looks, "fade_minutes": 5, "motion_entity": YARD, "motion_hold_minutes": 1, "reevaluate": True}
    e, ha = await _site(store, ha, tmp_path, end=clock("23:00"), default=own, night=night)
    s = e.settings()
    s.default_chapter = None if own else "nightlight"
    e.save_settings(s)
    assert _faded(await _tick(e, at("23:00"))) == [("scene.night_quiet", 300)]
    if booked:
        ha.calendar_events.append({"calendar": BOOKINGS, "summary": "Group visit", "start": DAY2, "end": "2026-09-24"})
    await _to_midnight(e, default=other or own, on="default:nightlight")
    assert e.last_status.template_id == ("other" if booked else "standard_day")
    await _settle()
    return e, ha


async def _somebody_comes(e: Engine, ha: FakeHA) -> None:
    """At 02:00, into the yard: they get Nightlight's look for that at once."""
    assert await _sent(e, "01:59") == []
    ha.set(YARD, "on")
    calls = await _sent(e, "02:00")
    assert _pressed(calls) == ["scene.evening_dim"] and _faded(calls) == [] and e.look_on.record["variant_key"] == "motion"


@WHOSE
@pytest.mark.parametrize("how", WAITS)
async def test_a_default_that_stays_the_days_default_goes_on(store, fake_ha, tmp_path, how, whose):
    """The change is not about it: its record stays, and somebody who walks in at 02:00 gets its look for that. A record that said
    its look was never sent kept them in the dark until 07:00."""
    e, ha = await _under_nightlight(store, fake_ha, tmp_path, whose)
    on = copy.deepcopy(e.look_on.record)
    assert (on["chapter_id"], on["variant_key"]) == ("default:nightlight", "quiet")
    assert await _change(e, ha, how, "00:20", FROM_MORNING) == [] and _chapter(e) == "default:nightlight" and e.look_on.record == on
    await _somebody_comes(e, ha)
    assert _pressed(await _sent(e, "07:00")) == ["scene.day_sunny"] and _chapter(e) == "morning"


async def test_a_booking_cancelled_at_night_leaves_the_storylines_default_on(store, fake_ha, tmp_path):
    e, ha = await _under_nightlight(store, fake_ha, tmp_path, booked=True)
    on = copy.deepcopy(e.look_on.record)
    ha.calendar_events.clear()
    _stale(e)
    assert await _sent(e, "00:20") == [] and e.last_status.template_id == "standard_day" and e.look_on.record == on
    assert _logged(e, "now 'Ends'") == [f"{DAY2}: now 'Ends' (Every day), was 'Other' (Booked): every day, from the next chapter"]
    await _somebody_comes(e, ha)


@pytest.mark.parametrize("held", [False, True], ids=["", "a manual hold"])
@pytest.mark.parametrize("why, how", [(OFF, "now"), (OFF, "a booking"), (GONE, "next_chapter")])
async def test_nothing_of_that_default_is_sent_again_when_cadence_can_act_again(store, fake_ha, tmp_path, why, how, held):
    """But for the look of what is running, which switching Cadence on brings back at once: that default's own."""
    e, ha = await _under_nightlight(store, fake_ha, tmp_path)
    if held:
        e.hold.begin("dimmed at the wall")
    on = copy.deepcopy(e.look_on.record)
    await _stop_sending(e, why)
    await _sent(e, "00:15")
    assert await _change(e, ha, how, "00:20", SAVED[why]) == []
    await _send_again(e, why)
    back = why == OFF and not held
    assert _pressed(await _sent(e, "00:40")) == (["scene.night_quiet"] if back else []) and await _sent(e, "00:41") == []
    assert e.look_on.record == ({**on, "at": at("00:40", day=23).isoformat()} if back else on) and e.hold.active is held


@pytest.mark.parametrize("why", [None, OFF])
async def test_a_default_that_the_change_replaces_with_another_waits_as_before(store, fake_ha, tmp_path, why):
    """Other picks a default of its own, whose look is not on: it waits for the next chapter; when nothing can be sent at the
    change, it comes up once Cadence can act."""
    e, ha = await _under_nightlight(store, fake_ha, tmp_path, other="owl")
    _def(e, "owl", "Owl", variants=[BY_MOTION[0], Variant(key="owl", label="Owl", scene_ids=["day_cloudy"])], motion_entity=YARD, reevaluate=True)
    if why:
        await _stop_sending(e, why)
    assert await _change(e, ha, "next_chapter", "00:20", SAVED[why] if why else FROM_MORNING) == [] and _chapter(e) == "default:owl"
    if why:
        assert e.look_on.record is None
        await _send_again(e, why)
        assert _pressed(await _sent(e, "00:21")) == ["scene.day_cloudy"]
        return
    assert (e.look_on.record["chapter_id"], e.look_on.record["scenes"], e.look_on.record["deferred"]) == ("default:owl", [], True)
    ha.set(YARD, "on")
    assert await _sent(e, "02:00") == await _sent(e, "06:59") == []
    assert _pressed(await _sent(e, "07:00")) == ["scene.day_sunny"]


async def test_a_default_with_one_look_sends_says_and_posts_what_it_did(store, fake_ha, tmp_path):
    """Two templates that pick the same default, with one look. Only the record differs: it stays the default's own, where 0.29.0
    wrote one of a look never sent."""
    e, ha = await _under_nightlight(store, fake_ha, tmp_path, "each template's", looks=BY_MOTION[1:])
    on, said, before = copy.deepcopy(e.look_on.record), len(_said(e)), _last(ha, STATUS_ENTITY)[2]
    assert (on["date"], on["chapter_id"], on["scenes"]) == (DAY, "default:nightlight", ["night_quiet"])

    assert await _change(e, ha, "a booking", "00:38") == [] and e.look_on.record == on
    await _settle()
    after = _last(ha, STATUS_ENTITY)[2]
    assert {k for k in after if after[k] != before[k]} == {"template", "template_id", "template_reason", "timeline", "next", "events"}
    assert _logged(e, "now 'Other'") == [f"{DAY2}: now 'Other' (Booked), was 'Ends' (Every day): calendar: Group visit, from the next chapter"]

    ha.set(YARD, "on")
    assert await _sent(e, "02:00") == await _sent(e, "06:59") == [] and e.look_on.record == on
    assert _pressed(await _sent(e, "07:00")) == ["scene.day_sunny"] and _said(e)[said:] == ["Entering 'Morning' · On"]


async def test_a_move_of_aways_is_not_about_the_storylines_default(store, fake_ha, tmp_path):
    """The away period ends at 00:00 while Home Assistant is away. Unlike a chapter with the same id in two templates, a default is
    the same shared chapter in both, so its look is the one that is on and is not sent again."""
    e, ha = await _site(store, fake_ha, tmp_path, end=clock("23:00"), default=None, night={"fade_minutes": 5})
    _tmpl(e, _ch("evening", clock("18:30"), "evening_dim", end=clock("23:00")), default=None, tid="away", name="Away")
    ha.set(YARD, "off")
    s = e.settings()
    s.default_chapter = "nightlight"
    s.away = AwayConfig(template_id="away", sensor=YARD, timeouts=[{"start": "00:00", "minutes": 15}], fade_back_minutes=10)
    e.save_settings(s)
    assert away_periods.away_add(e, DAY, DAY)[0]
    await _tick(e, at("20:10"))
    assert _faded(await _tick(e, at("23:00"))) == [("scene.night_quiet", 300)] and e.away_mode.record is not None
    on = copy.deepcopy(e.look_on.record)
    await _stop_sending(e, GONE)
    assert await _sent(e, "00:05") == [] and e.away_mode.record is None
    await _send_again(e, GONE)
    assert await _sent(e, "00:10") == [] and _chapter(e) == "default:nightlight" and e.look_on.record == on


# ----------------------------------------------------------------------------------------------- what the rule is not about


@pytest.mark.parametrize("how", ["now", "next_chapter"])
async def test_an_evening_of_yesterdays_that_only_the_change_brings_back_waits(store, fake_ha, tmp_path, how):
    """Today's old template has a chapter from 00:00, which is on. The new one has none yet, so yesterday's Evening counts as current
    again. Its look is not on and nobody asked for it: nothing is sent until today's first chapter."""
    e, ha = await _after_midnight(store, fake_ha, tmp_path, end=None)
    _tmpl(e, _ch("small", clock("00:00")), _ch("evening", clock("18:30"), "evening_dark"), default="nightlight")
    await _sent(e, "00:12")
    assert _chapter(e) == "small" and (e.look_on.record["date"], e.look_on.record["chapter_id"]) == (DAY2, "small")
    assert await _change(e, ha, how, "00:20") == [] and _chapter(e) == "evening"
    assert (e.look_on.record["date"], e.look_on.record["chapter_id"], e.look_on.record["scenes"], e.look_on.record["deferred"]) == (
        DAY, "evening", [], True
    )
    assert await _sent(e, "00:21") == await _sent(e, "06:59") == []
    assert _pressed(await _sent(e, "07:00")) == ["scene.day_sunny"] and e.look_on.record["chapter_id"] == "morning"


async def _only_when_occupied(store, ha: FakeHA, tmp_path, *, came: bool, left: bool = True) -> Engine:
    """A building at 00:10 whose template runs only when occupied, which Other does not. It was empty and dark as Evening came on, by
    the sky. Somebody came in at 20:01, or nobody all evening; whoever came was last seen at 20:30, or is still there."""
    load_seed(store, "starter")
    ha.config["time_zone"] = "Etc/GMT+7"
    e = make_engine(store, ha, tmp_path)
    _presence_setup(e, ha, at("18:30"))
    _scene(e, ha, "evening_dim", "evening_dim")
    _tmpl(e, _ch("evening", clock("18:30"), variants=BY_THE_SKY), default=None, presence=_block())
    quick(e)
    assert _pressed(await _tick(e, at("18:30"))) == [] and e.only_occupied.record.state == "empty" and e.look_on.record["noted"]
    if came:
        ha.set(SENSOR, "on")
        assert _pressed(await _tick(e, at("20:01"))) == ["scene.evening"] and "noted" not in e.look_on.record
        ha.set(OFF_LED, "off")
    if came and left:
        _since(ha, SENSOR, "off", "20:30")
        for when, state in (("20:30", "in_use"), ("21:30", "fading_off"), ("21:45", "empty")):  # quiet for an hour, 10 minutes to fade off
            await _tick(e, at(when))
            assert e.only_occupied.record.state == state, when
        ha.set(OFF_LED, "on")
    await _to_midnight(e)
    return e


@pytest.mark.parametrize("came", [False, True], ids=["nobody all evening", "somebody until 20:30"])
@pytest.mark.parametrize("how", CHANGES)
async def test_an_empty_building_stays_dark_until_todays_first_chapter(store, fake_ha, tmp_path, how, came):
    """Yesterday's Evening is the chapter running, and `applied` is its record, but its look is not on: it was only noted, or was
    sent and "run only when occupied" has taken it off since. The change ends that mode, on the very tick that asks. So the chapter
    waits, as in 0.29.0: a new light level sends nothing into the dark building."""
    e, ha = await _only_when_occupied(store, fake_ha, tmp_path, came=came), fake_ha
    assert e.only_occupied.record.state == "empty" and (e.look_on.record["chapter_id"], bool(e.look_on.record.get("noted"))) == ("evening", not came)
    assert await _change(e, ha, how, "00:20") == [] and e.only_occupied.record is None and _chapter(e) == "evening"
    assert (e.look_on.record["date"], e.look_on.record["chapter_id"], e.look_on.record["scenes"], e.look_on.record["deferred"]) == (
        DAY, "evening", [], True
    )
    ha.set("sensor.lux", "100")
    for when in ("00:25", "03:00", "06:59"):
        assert await _sent(e, when) == [], when
    assert _pressed(await _sent(e, "07:00")) == ["scene.day_sunny"]


@pytest.mark.parametrize("how", CHANGES)
async def test_a_look_never_sent_is_not_on_in_a_building_in_use_either(store, fake_ha, tmp_path, how):
    """Somebody switched a light on by hand in the empty building: it is in use, under their hold, and Evening is still only noted."""
    e, ha = await _only_when_occupied(store, fake_ha, tmp_path, came=False), fake_ha
    ha.set(OFF_LED, "off")
    assert await _sent(e, "00:15") == [] and e.only_occupied.record.state == "in_use" and e.hold.active and e.look_on.record["noted"]
    assert await _change(e, ha, how, "00:20") == [] and e.look_on.record["deferred"] and e.hold.active
    e.hold.release()
    ha.set("sensor.lux", "100")
    assert await _sent(e, "00:25") == await _sent(e, "06:59") == []
    assert _pressed(await _sent(e, "07:00")) == ["scene.day_sunny"]


@pytest.mark.parametrize("how", CHANGES)
async def test_an_evening_on_in_a_building_in_use_goes_on(store, fake_ha, tmp_path, how):
    """The same with somebody still there: the look is on, so its record stays and it follows the light outside."""
    e, ha = await _only_when_occupied(store, fake_ha, tmp_path, came=True, left=False), fake_ha
    on = copy.deepcopy(e.look_on.record)
    assert e.only_occupied.record.state == "in_use" and on["scenes"] == ["evening_dark"]
    assert await _change(e, ha, how, "00:20") == [] and e.only_occupied.record is None and e.look_on.record == on
    ha.set("sensor.lux", "100")
    assert _pressed(await _sent(e, "00:25")) == ["scene.evening_dim"]


@pytest.mark.parametrize("why", [None, OFF, GONE])
async def test_a_second_change_while_an_evening_waits_is_as_the_first(store, fake_ha, tmp_path, why):
    """An evening that the first change brought back waits, and its look is still not on. Another change leaves it waiting; one made
    while nothing can be sent forgets the record, and Evening comes up when Cadence can act again."""
    e, ha = await _after_midnight(store, fake_ha, tmp_path, end=None)
    _tmpl(e, _ch("small", clock("00:00")), _ch("evening", clock("18:30"), "evening_dark"), default="nightlight")
    _tmpl(e, _ch("breakfast", clock("06:00")), default="nightlight", tid="third", name="Third")
    await _sent(e, "00:12")
    await _change(e, ha, "now", "00:20")
    assert e.look_on.record["deferred"] and _chapter(e) == "evening"
    if why:
        await _stop_sending(e, why)
    _freeze(e, at("00:30", day=23))
    n = len(ha.calls)
    assert (await e.template_change.ask({"template_id": "third"}))[0] and ha.calls[n:] == []
    assert e.look_on.record is None if why else e.look_on.record["deferred"]
    if why:
        await _send_again(e, why)
    assert _pressed(await _sent(e, "00:40")) == (["scene.evening"] if why else [])
    assert await _sent(e, "05:59") == [] and _pressed(await _sent(e, "06:00")) == ["scene.day_sunny"]


async def test_a_chapter_of_todays_waits_for_the_next_one_as_before(store, fake_ha, tmp_path):
    """The other side of the rule. By day a change "from the next chapter" is about the chapter that is on: the new template's
    counts as current, and the record says that its look was never sent."""
    e, ha = await _site(store, fake_ha, tmp_path)
    music = e.look_on.record["music"]
    other = _ch("evening", clock("18:30"), "evening_dim", end=QUIET_END), _ch("late", clock("22:30"))
    _tmpl(e, *other, default="nightlight", tid="other", name="Other")
    _freeze(e, at("21:00"))
    answer = await e.template_change.ask({"template_id": "other", "when": "next_chapter"})
    assert answer == (True, "Today switched to Other; it takes over at its next chapter, Late, at 22:30") and ha.calls == []
    waits = {"date": DAY, "chapter_id": "evening", "variant_key": "on", "at": at("21:00").isoformat(), "scenes": [], "music": music, "deferred": True}
    assert e.look_on.record == waits and await _tick(e, at("22:29")) == [] and e.look_on.record == waits
    assert _pressed(await _tick(e, at("22:30"))) == ["scene.day_sunny"] and _chapter(e) == "late" and "deferred" not in e.look_on.record
