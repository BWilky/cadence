"""A rule that takes, part-way through the morning, a day no rule had.

Such a first decision changes the template at once, with nothing said to the tick: the look goes out because another chapter
is current. When the new template's current chapter has the id of the one that counts as on (a duplicated template keeps the
ids), that is not enough: a chapter only noted in an empty building, one sent before the building emptied, and one that uses
another shared chapter under the same id were taken for the chapter already on, and nothing was sent. Then, and only then,
the tick makes the template change a replaced decision makes, at once."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from cadence.engine.engine import KIND_TEMPLATE
from cadence.models import AwayConfig, Chapter, ChapterStart, Template
from cadence.seed import load_seed
from cadence.services import away_periods, planner

from .conftest import make_engine
from .test_default_chapter import _def
from .test_engine import _freeze
from .test_rejudge import BOOKED, DAY, GUESTS, _at, _booking, _decision, _said, _sent, _site, _stale, _tick
from .test_template_command import _vacant_mode

BOOKING = BOOKED.model_copy(update={"template_id": "group"})
GUESTS_IN = GUESTS.model_copy(update={"template_id": "group"})
QUIET = ("scene", "turn_on", {"entity_id": "scene.day_cloudy"}, None)  # Coffee, as the default has it
BRIGHT = ("scene", "turn_on", {"entity_id": "scene.day_sunny"}, None)  # another shared chapter, under the same id
EVENING = ("scene", "turn_on", {"entity_id": "scene.evening"}, None)


@pytest.fixture
def eng(store, fake_ha, tmp_path):
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    return make_engine(store, fake_ha, tmp_path)


def _template(eng, tid: str, name: str, *, coffee="coffee", evening="evening", coffee_at="06:00", evening_at="18:00") -> None:
    """A template whose two places are called `coffee` and `evening`, whatever shared chapters they use."""
    places = [("coffee", coffee, coffee_at), ("evening", evening, evening_at)]
    chapters = [Chapter(id=i, ref=ref, start=ChapterStart(time=start)) for i, ref, start in places]
    eng.store.put(KIND_TEMPLATE, tid, Template(id=tid, name=name, chapters=chapters).model_dump())


def _two_days(eng, *rules, **group) -> None:
    """The default (Standard day) and the rules' template (Group day) have the same chapter ids, and every look the key `on`."""
    _site(eng, *rules, default="standard_day")
    for cid, scene in (("coffee", "day_cloudy"), ("coffee_group", "day_sunny"), ("evening", "evening_dark"), ("evening_group", "day_sunny")):
        _def(eng, cid, cid, scene)
    _template(eng, "standard_day", "Standard day")
    _template(eng, "group", "Group day", **group)


def _occupied_only(eng) -> None:
    """The rules' template runs only when occupied, as the default does (`_vacant_mode`)."""
    group = eng.store.get(KIND_TEMPLATE, "group")
    group["presence"] = eng.store.get(KIND_TEMPLATE, "standard_day")["presence"]
    eng.store.put(KIND_TEMPLATE, "group", group)


async def _read(eng, hh: int, mm: int = 0, day: date = DAY) -> None:
    """A tick that reads the calendars again."""
    _stale(eng)
    await _tick(eng, day, hh, mm)


def _changes(eng, monkeypatch) -> list[tuple]:
    """The template changes said from here on: (template, when)."""
    said: list[tuple] = []
    say = eng.day_journal.say_template

    def spy(after, when):
        said.append((after.id if after else None, when))
        say(after, when)

    monkeypatch.setattr(eng.day_journal, "say_template", spy)
    return said


# ---------------------------------------------------------------------------------------------------- what is sent


async def test_a_booking_read_in_an_empty_building_lights_the_new_day(eng, fake_ha):
    """The default runs only when occupied: at 08:00 the building is empty and dark, and Coffee is only noted. The booking read
    at 08:15 brings a day that is lit whoever is there, with the very same Coffee."""
    _two_days(eng, BOOKING)
    _vacant_mode(eng, fake_ha)
    await _tick(eng, DAY, 8, 0)
    assert eng.only_occupied.record.state == "empty" and eng.look_on.record["noted"] and eng.look_on.record["chapter_id"] == "coffee"
    _booking(fake_ha, DAY, "Group visit")
    n = len(fake_ha.calls)
    await _read(eng, 8, 15)
    assert _sent(fake_ha, n) == [QUIET]
    assert not eng.look_on.record.get("noted") and eng.look_on.record["chapter_id"] == "coffee"
    assert _said(eng) == ["'Booked' takes 2026-09-22: Group day (calendar: Group visit)"]
    assert [(e["name"], e["when"]) for e in eng.day_journal.record.events if e["type"] == "template"] == [("Group day", "now")]
    await _tick(eng, DAY, 8, 16)
    assert _sent(fake_ha, n) == [QUIET]  # once


async def test_the_same_by_a_sensor_rule(eng, fake_ha):
    _two_days(eng, GUESTS_IN)
    _vacant_mode(eng, fake_ha)
    await _tick(eng, DAY, 8, 0)
    fake_ha.set("input_boolean.guests", "on")
    n = len(fake_ha.calls)
    await _tick(eng, DAY, 9, 0)
    assert _decision(eng) == ["guests", "group", False, {}]
    assert _sent(fake_ha, n) == [QUIET] and not eng.look_on.record.get("noted")


async def _used_then_empty(eng, fake_ha) -> None:
    """Somebody is in for Coffee at 06:05; the building is quiet from 06:10, fades off an hour later and is dark by 08:00."""
    _vacant_mode(eng, fake_ha)
    fake_ha.set("binary_sensor.motion", "on")
    fake_ha.set("switch.led_all_off", "off")
    await _tick(eng, DAY, 6, 5)
    fake_ha.set("binary_sensor.motion", "off")
    for hh, mm in ((6, 10), (7, 20)):
        await _tick(eng, DAY, hh, mm)
    fake_ha.set("switch.led_all_off", "on")
    await _tick(eng, DAY, 8, 0)
    assert eng.only_occupied.record.state == "empty" and eng.look_on.record["chapter_id"] == "coffee" and not eng.look_on.record.get("noted")


async def test_a_building_used_earlier_in_the_chapter_and_empty_again_is_lit(eng, fake_ha):
    """Coffee was sent this morning, so it is not only noted; but everybody left and the building is dark. The booking's day,
    lit whoever is there, brings the same Coffee up."""
    _two_days(eng, BOOKING)
    await _used_then_empty(eng, fake_ha)
    _booking(fake_ha, DAY, "Group visit")
    n = len(fake_ha.calls)
    await _read(eng, 8, 15)
    assert _sent(fake_ha, n) == [QUIET] and eng.only_occupied.record is None
    await _tick(eng, DAY, 8, 16)
    assert _sent(fake_ha, n) == [QUIET]


async def test_lights_switched_on_by_hand_give_way_to_the_new_day(eng, fake_ha):
    """In the empty building somebody switched a light on: Coffee is still only noted, under their hold. The booking's day comes
    in as one with another chapter would: the hold ends and its look is sent."""
    _two_days(eng, BOOKING)
    _vacant_mode(eng, fake_ha)
    await _tick(eng, DAY, 8, 0)
    fake_ha.set("switch.led_all_off", "off")
    await _tick(eng, DAY, 8, 5)
    assert eng.only_occupied.record.state == "in_use" and eng.hold.active and eng.look_on.record["noted"]
    _booking(fake_ha, DAY, "Group visit")
    n = len(fake_ha.calls)
    await _read(eng, 8, 15)
    assert _sent(fake_ha, n) == [QUIET] and not eng.hold.active


async def test_they_give_way_to_a_new_day_that_runs_only_when_occupied_too(eng, fake_ha):
    """Somebody is in, by the light they switched on: the new day's look is for them."""
    _two_days(eng, BOOKING)
    _vacant_mode(eng, fake_ha)
    _occupied_only(eng)
    await _tick(eng, DAY, 8, 0)
    fake_ha.set("switch.led_all_off", "off")
    await _tick(eng, DAY, 8, 5)
    assert eng.only_occupied.record.state == "in_use" and eng.hold.active and eng.look_on.record["noted"]
    _booking(fake_ha, DAY, "Group visit")
    n = len(fake_ha.calls)
    await _read(eng, 8, 15)
    assert _sent(fake_ha, n) == [QUIET] and not eng.hold.active and eng.only_occupied.record.state == "in_use"


async def test_a_building_that_is_fading_off_gets_its_look_back(eng, fake_ha):
    """The same, read while the lights are still on their way down: they are not left part-way."""
    _two_days(eng, BOOKING)
    _vacant_mode(eng, fake_ha)
    fake_ha.lutron_scenes = {"scene.all_off": ["light.bar"]}
    fake_ha.set("switch.led_all_off", "off")
    fake_ha.set("light.bar", "on", brightness=200)
    await fake_ha.fire("binary_sensor.motion", "on")
    await _tick(eng, DAY, 7, 0)
    await fake_ha.fire("binary_sensor.motion", "off")
    await _tick(eng, DAY, 8, 10)
    assert eng.only_occupied.record.state == "fading_off" and not eng.look_on.record.get("noted")
    _booking(fake_ha, DAY, "Group visit")
    n = len(fake_ha.calls)
    await _read(eng, 8, 15)
    assert _sent(fake_ha, n)[-1] == QUIET and eng.only_occupied.record is None


async def test_the_same_id_with_another_chapter_sends_the_new_look(eng, fake_ha):
    """Both days are lit. Under the id `coffee` the rule's template uses another shared chapter, whose look has the same key."""
    _two_days(eng, BOOKING, coffee="coffee_group")
    await _tick(eng, DAY, 8, 0)
    assert _sent(fake_ha, 0) == [QUIET] and eng.look_on.record["variant_key"] == "on"
    _booking(fake_ha, DAY, "Group visit")
    n = len(fake_ha.calls)
    await _read(eng, 8, 15)
    assert _sent(fake_ha, n) == [BRIGHT]
    assert eng.look_on.record["variant_key"] == "on" and eng.look_on.record["scenes"] == ["day_sunny"]


async def test_a_booking_read_on_the_first_tick_after_a_restart_sends_the_new_look(eng, fake_ha, store, tmp_path):
    """Cadence restarted since the last tick: what the day ran is what an undecided day runs, the default."""
    _two_days(eng, BOOKING, coffee="coffee_group")
    await _tick(eng, DAY, 8, 0)
    again = make_engine(store, fake_ha, tmp_path)
    assert again.last_status is None and again.look_on.record["chapter_id"] == "coffee"
    _booking(fake_ha, DAY, "Group visit")
    n = len(fake_ha.calls)
    await _tick(again, DAY, 8, 15)
    assert _decision(again)[:2] == ["booked", "group"] and _sent(fake_ha, n) == [BRIGHT]


async def test_a_day_taken_while_cadence_is_off_comes_up_when_it_is_on_again(eng, fake_ha):
    """Under the same id, another chapter: nothing is sent while Cadence is off, and it is not taken for the one on after."""
    _two_days(eng, BOOKING, coffee="coffee_group")
    await _tick(eng, DAY, 8, 0)
    await eng.switch.off()
    _booking(fake_ha, DAY, "Group visit")
    n = len(fake_ha.calls)
    await _read(eng, 8, 15)
    assert _decision(eng)[:2] == ["booked", "group"] and _sent(fake_ha, n) == []
    await eng.switch.on()
    await _tick(eng, DAY, 8, 30)
    assert _sent(fake_ha, n) == [BRIGHT]


async def test_a_day_taken_while_home_assistant_is_away_comes_up_when_it_is_back(eng, fake_ha):
    """By a sensor as it last read: a calendar cannot be told then."""
    _two_days(eng, GUESTS_IN, coffee="coffee_group")
    await _tick(eng, DAY, 8, 0)
    fake_ha.set("input_boolean.guests", "on")
    fake_ha.connected.clear()
    n = len(fake_ha.calls)
    await _tick(eng, DAY, 8, 15)
    assert _decision(eng)[:2] == ["guests", "group"] and _sent(fake_ha, n) == []
    fake_ha.connected.set()
    await _tick(eng, DAY, 8, 16)
    assert _sent(fake_ha, n) == [BRIGHT]


# ---------------------------------------------------------------------------------------------------- what stays as it was


@pytest.mark.parametrize("occupied_only", [False, True], ids=["lit whoever is there", "lit for somebody there"])
async def test_the_same_chapter_already_on_is_not_sent_again(eng, fake_ha, monkeypatch, occupied_only):
    """Both days are lit and use the same shared chapter: its look is on, and a hold on it is not given up. So too when the
    default is lit because somebody is there."""
    _two_days(eng, BOOKING)
    if occupied_only:
        _vacant_mode(eng, fake_ha)
        fake_ha.set("binary_sensor.motion", "on")
    await _tick(eng, DAY, 8, 0)
    assert _sent(fake_ha, 0) == [QUIET]
    eng.hold.begin("The lights were changed by hand")
    _booking(fake_ha, DAY, "Group visit")
    n, changes = len(fake_ha.calls), _changes(eng, monkeypatch)
    await _read(eng, 8, 15)
    assert _decision(eng)[:2] == ["booked", "group"] and eng.last_status.template_id == "group"
    assert _sent(fake_ha, n) == [] and eng.hold.active and changes == []


async def test_a_day_that_also_runs_only_when_occupied_leaves_an_emptied_building_alone(eng, fake_ha, monkeypatch):
    """Both days run only when occupied and use the same Coffee: the building stays dark, and the record of what was sent (its
    music with it) stays, so whoever comes in gets the look as before."""
    _two_days(eng, BOOKING)
    await _used_then_empty(eng, fake_ha)
    _occupied_only(eng)
    _booking(fake_ha, DAY, "Group visit")
    n, changes, was = len(fake_ha.calls), _changes(eng, monkeypatch), dict(eng.look_on.record)
    await _read(eng, 8, 15)
    assert _decision(eng)[:2] == ["booked", "group"] and eng.only_occupied.record.state == "empty"
    assert _sent(fake_ha, n) == [] and changes == [] and eng.look_on.record == was
    fake_ha.set("binary_sensor.motion", "on")
    await _tick(eng, DAY, 8, 20)
    assert _sent(fake_ha, n) == [QUIET]


@pytest.mark.parametrize("step", [True, False], ids=["with the step", "without it"])
@pytest.mark.parametrize("empty", [False, True], ids=["lit", "empty and dark"])
async def test_a_chapter_with_the_id_that_has_not_started_changes_nothing(eng, fake_ha, monkeypatch, empty, step):
    """The rule's Coffee, another chapter, starts at 09:00 only: at 08:15 yesterday's last chapter runs, as on any day before
    its first. It is sent as it was before there was a step for a first decision, and Coffee comes at its time."""
    _two_days(eng, BOOKING, coffee="coffee_group", coffee_at="09:00")
    if empty:
        _vacant_mode(eng, fake_ha)
    if not step:
        monkeypatch.setattr(eng.settling, "_passes_for_the_one_on", lambda *a, **kw: False)
    await _tick(eng, DAY - timedelta(days=1), 18, 30)
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 8, 0)
    assert (eng.look_on.record["date"], eng.look_on.record["chapter_id"], bool(eng.look_on.record.get("noted"))) == (DAY.isoformat(), "coffee", empty)
    _booking(fake_ha, DAY, "Group visit")
    n, changes = len(fake_ha.calls), _changes(eng, monkeypatch)
    await _read(eng, 8, 15)
    assert _decision(eng)[:2] == ["booked", "group"]
    assert _sent(fake_ha, n) == [EVENING] and changes == [] and not eng.look_on.record.get("deferred")
    n = len(fake_ha.calls)
    await _tick(eng, DAY, 9, 0)
    assert _sent(fake_ha, n) == [BRIGHT] and changes == []


async def test_yesterdays_chapter_under_the_id_that_is_on_comes_in_as_before(eng, fake_ha, monkeypatch):
    """The default's Evening is on since 07:00; the rule's day has begun nothing at 08:15, so what runs is yesterday's last
    chapter, which has the same id: it is another day's, and comes in as a chapter does."""
    _two_days(eng, BOOKING, coffee_at="09:00", evening="evening_group")
    _template(eng, "standard_day", "Standard day", evening_at="07:00")
    await _tick(eng, DAY - timedelta(days=1), 18, 30)
    await _tick(eng, DAY, 8, 0)
    assert (eng.look_on.record["date"], eng.look_on.record["chapter_id"]) == (DAY.isoformat(), "evening")
    _booking(fake_ha, DAY, "Group visit")
    n, changes = len(fake_ha.calls), _changes(eng, monkeypatch)
    await _read(eng, 8, 15)
    assert eng.look_on.record["date"] == (DAY - timedelta(days=1)).isoformat() and not eng.look_on.record.get("deferred")
    assert _sent(fake_ha, n) == [EVENING] and changes == []


async def test_a_day_already_at_its_next_chapter_comes_in_as_before(eng, fake_ha, monkeypatch):
    """The rule's day has a Coffee too, another one, but is past it at 08:15: the chapter it is in has another id than the one
    on, and comes in as a chapter does, with no template change made of it."""
    _two_days(eng, BOOKING, coffee="coffee_group", evening="evening_group", evening_at="08:10")
    await _tick(eng, DAY, 8, 0)
    _booking(fake_ha, DAY, "Group visit")
    n, changes = len(fake_ha.calls), _changes(eng, monkeypatch)
    await _read(eng, 8, 15)
    assert _sent(fake_ha, n) == [BRIGHT] and eng.look_on.record["chapter_id"] == "evening" and changes == []


async def test_the_first_decision_at_midnight_is_as_before(eng, fake_ha, monkeypatch):
    """Yesterday's evening is on as the day is taken at 00:00. The new day's template has a chapter with its id, another one:
    it has not come yet, and yesterday's stays on until the day's first."""
    _two_days(eng, BOOKING, coffee="coffee_group", evening="evening_group")
    _booking(fake_ha, DAY, "Group visit")
    eve = DAY - timedelta(days=1)
    await _tick(eng, eve, 18, 30)
    await _tick(eng, eve, 23, 59)
    assert _sent(fake_ha, 0) == [EVENING]
    n, changes = len(fake_ha.calls), _changes(eng, monkeypatch)
    await _tick(eng, DAY, 0, 0)
    assert _decision(eng)[:2] == ["booked", "group"] and changes == []
    assert _sent(fake_ha, n) == [] and (eng.look_on.record["date"], eng.look_on.record["chapter_id"]) == (eve.isoformat(), "evening")
    await _tick(eng, DAY, 6, 0)
    assert _sent(fake_ha, n) == [BRIGHT] and changes == []


async def test_a_chapter_that_starts_at_midnight_under_yesterdays_id_is_as_before(eng, fake_ha, monkeypatch):
    """The day taken at 00:00 starts its Evening then, another one than yesterday's, which is on: a new day's chapter is sent
    as a chapter that starts, with no template change made of it."""
    _two_days(eng, BOOKING, evening="evening_group", evening_at="00:00")
    _booking(fake_ha, DAY, "Group visit")
    await _tick(eng, DAY - timedelta(days=1), 18, 30)
    n, changes = len(fake_ha.calls), _changes(eng, monkeypatch)
    await _tick(eng, DAY, 0, 0)
    assert _decision(eng)[:2] == ["booked", "group"] and (eng.look_on.record["date"], eng.look_on.record["chapter_id"]) == (
        DAY.isoformat(), "evening"
    )
    assert _sent(fake_ha, n) == [BRIGHT] and changes == []


async def test_a_reset_that_gives_the_day_back_to_its_rule_changes_nothing(eng, fake_ha, monkeypatch):
    """The Planner's Reset drops the decision and the same rule takes the day on the next tick: the day ran that template all
    along, not the default, so nothing is sent again and a hold stays."""
    _two_days(eng, BOOKING, coffee="coffee_group")
    _booking(fake_ha, DAY, "Group visit")
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 8, 0)
    eng.hold.begin("The lights were changed by hand")
    n, changes = len(fake_ha.calls), _changes(eng, monkeypatch)
    planner.reset_day(eng, DAY)
    await _tick(eng, DAY, 8, 1)
    assert _decision(eng)[:2] == ["booked", "group"] and len(_said(eng)) == 2
    assert _sent(fake_ha, n) == [] and eng.hold.active and changes == []


async def test_a_rule_that_gives_the_default_changes_nothing(eng, fake_ha, monkeypatch):
    """The template the rule brings is the one the day already ran: in an empty building the chapter stays only noted."""
    _two_days(eng, BOOKED.model_copy(update={"set_occupied": None}))  # (Standard day, the default)
    _vacant_mode(eng, fake_ha)
    await _tick(eng, DAY, 8, 0)
    _booking(fake_ha, DAY, "Group visit")
    n, changes = len(fake_ha.calls), _changes(eng, monkeypatch)
    await _read(eng, 8, 15)
    assert _decision(eng)[:2] == ["booked", "standard_day"]
    assert _sent(fake_ha, n) == [] and eng.look_on.record["noted"] and changes == []


async def test_a_person_s_change_on_the_same_tick_comes_in_as_they_asked(eng, fake_ha, monkeypatch):
    """A template chosen by hand is put back to automatic, from the next chapter, on the very tick that reads the booking: the
    rule takes the day, and nothing changes before its next chapter."""
    _two_days(eng, BOOKING, coffee="coffee_group")
    _template(eng, "chosen", "Chosen day")
    await _tick(eng, DAY, 7, 59)
    _freeze(eng, _at(DAY, 8, 0))
    await eng.template_change.ask({"template_id": "chosen"}, source="the app")
    _booking(fake_ha, DAY, "Group visit")
    _stale(eng)
    n, changes = len(fake_ha.calls), _changes(eng, monkeypatch)
    _freeze(eng, _at(DAY, 8, 15))
    await eng.template_change.ask({"template_id": "default", "when": "next_chapter"}, source="the app")
    assert _decision(eng)[:2] == ["booked", "group"]
    assert _sent(fake_ha, n) == [] and eng.look_on.record["deferred"]
    assert [when for _, when in changes] == ["next_chapter"]


async def test_a_day_waiting_for_its_next_chapter_goes_on_waiting(eng, fake_ha, monkeypatch):
    """A template chosen by hand was put back to automatic, from the next chapter; no rule had the day. The booking read a
    quarter of an hour later gives it to a rule: the lights still change at the next chapter, as the person asked."""
    _two_days(eng, BOOKING, coffee="coffee_group")
    _template(eng, "chosen", "Chosen day")
    await _tick(eng, DAY, 7, 59)
    _freeze(eng, _at(DAY, 8, 0))
    await eng.template_change.ask({"template_id": "chosen"}, source="the app")
    _freeze(eng, _at(DAY, 8, 1))
    await eng.template_change.ask({"template_id": "default", "when": "next_chapter"}, source="the app")
    assert _decision(eng) is None and eng.look_on.record["deferred"]
    _booking(fake_ha, DAY, "Group visit")
    n, changes = len(fake_ha.calls), _changes(eng, monkeypatch)
    await _read(eng, 8, 15)
    assert _decision(eng)[:2] == ["booked", "group"] and eng.look_on.record["deferred"]
    assert _sent(fake_ha, n) == [] and changes == []
    await _tick(eng, DAY, 18, 0)
    assert _sent(fake_ha, n) == [EVENING] and not eng.look_on.record.get("deferred")


@pytest.mark.parametrize("restart", [False, True], ids=["running", "just started"])
async def test_the_away_lights_stay_when_a_rule_takes_the_day(eng, fake_ha, store, tmp_path, monkeypatch, restart):
    """On away lights the look that is on is the Away template's, not one of the day's: a day taken meanwhile changes nothing
    and is not said as a template change, though the ids are the same."""
    _two_days(eng, BOOKING, coffee="coffee_group")
    _template(eng, "away", "Away", coffee="coffee_group")
    s = eng.settings()
    s.away = AwayConfig(template_id="away", sensor="binary_sensor.station", timeouts=[{"start": "00:00", "minutes": 15}], fade_back_minutes=0)
    eng.save_settings(s)
    fake_ha.set("binary_sensor.station", "off", 7200)
    _freeze(eng, _at(DAY, 8, 0))
    ok, message = away_periods.away_add(eng, DAY, DAY)
    assert ok, message
    await _tick(eng, DAY, 8, 0)
    assert eng.last_status.template_id == "away" and eng.look_on.record["chapter_id"] == "coffee"
    if restart:
        eng = make_engine(store, fake_ha, tmp_path)
    _booking(fake_ha, DAY, "Group visit")
    n, changes = len(fake_ha.calls), _changes(eng, monkeypatch)
    await _read(eng, 8, 15)
    assert _decision(eng)[:2] == ["booked", "group"] and eng.last_status.template_id == "away"
    assert _sent(fake_ha, n) == [] and changes == []
