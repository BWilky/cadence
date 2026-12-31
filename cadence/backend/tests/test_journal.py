"""The day journal: typed events with a band state, capped and de-duplicated."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from cadence.engine.reporting.journal import MAX_EVENTS, Journal

T = datetime(2026, 9, 22, 9, 0, 5, 123456, tzinfo=ZoneInfo("America/Vancouver"))


def test_add_then_settle_stamps_the_band():
    j = Journal.load(None)
    j.roll("2026-09-22")
    e = j.add(T, "lights_on", cause="Lobby Occupancy", by_hand=None)
    assert e == {"t": "2026-09-22T09:00:05-07:00", "type": "lights_on", "cause": "Lobby Occupancy"}
    assert j.published() == []  # not settled yet
    assert j.settle(T, "lit") is True
    assert j.published() == [{**e, "band": "lit"}]


def test_settle_adds_a_state_event_only_when_the_band_moved():
    j = Journal.load(None)
    j.roll("2026-09-22")
    assert j.settle(T, "empty") is True  # first of the day
    assert j.settle(T + timedelta(minutes=1), "empty") is False
    assert j.settle(T + timedelta(minutes=2), "lit") is True
    assert [(e["type"], e["band"]) for e in j.published()] == [("state", "empty"), ("state", "lit")]
    assert j.settle(T + timedelta(minutes=3), "lit", force=True) is True  # a restart


def test_same_event_within_a_minute_is_not_repeated():
    j = Journal.load(None)
    j.roll("2026-09-22")
    assert j.add(T, "sensor", which="presence", down=True)
    assert j.add(T + timedelta(seconds=30), "sensor", which="presence", down=True) is None
    assert j.add(T + timedelta(seconds=30), "sensor", which="presence", down=False)
    assert j.add(T + timedelta(seconds=91), "sensor", which="presence", down=False)


def test_cap_drops_the_oldest_and_counts_them():
    j = Journal.load(None)
    j.roll("2026-09-22")
    for i in range(MAX_EVENTS + 5):
        j.add(T + timedelta(minutes=2 * i), "variant", to=str(i))
    j.settle(T, "lit")
    assert len(j.published()) == MAX_EVENTS and j.dropped == 5 and j.published()[0]["to"] == "5"


def test_roll_empties_events_and_keeps_marks_and_dump_round_trips():
    j = Journal.load(None)
    j.roll("2026-09-22")
    j.add(T, "state")
    j.settle(T, "hold")
    j.marks["chapter"] = "2026-09-22|daytime"
    k = Journal.load(j.dump())
    assert k.dump() == j.dump() and k.roll("2026-09-22") is False
    assert k.roll("2026-09-23") is True and k.events == [] and k.dropped == 0
    assert k.marks == {"band": "hold", "chapter": "2026-09-22|daytime"}


GOOD = {"t": "2026-09-22T08:00:00-07:00", "type": "state", "band": "lit"}


@pytest.mark.parametrize(
    ("raw", "date"),
    [
        (["not", "a", "dict"], ""),
        ("a string", ""),
        (42, ""),
        ({"date": "2026-09-22", "events": None, "dropped": None, "marks": None}, "2026-09-22"),
        ({"date": None, "events": "nope", "dropped": "many", "marks": ["x"]}, ""),
        ({"date": 20260922, "events": {"t": 1}, "dropped": -3, "marks": 7}, ""),
    ],
)
def test_an_unreadable_stored_journal_loads_as_an_empty_one(raw, date, caplog):
    with caplog.at_level(logging.WARNING):
        j = Journal.load(raw)
    assert (j.date, j.events, j.dropped, j.marks) == (date, [], 0, {})
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


def test_unreadable_events_are_dropped_and_the_rest_kept(caplog):
    raw = {
        "date": "2026-09-22",
        "events": [
            GOOD,
            {"type": "variant", "to": "x"},  # no time
            {"t": "garbage", "type": "variant", "to": "x", "band": "lit"},  # a time that is not one
            {"t": "2026-09-22T08:00:00", "type": "variant", "band": "lit"},  # no zone: cannot be compared with the rest
            {"t": "2026-09-22T08:00:00-07:00", "to": "x", "band": "lit"},  # no type
            {"t": "2026-09-22T08:00:00-07:00", "type": 3, "band": "lit"},  # a type that is not a name
            {"t": "2026-09-22T08:00:00-07:00", "type": "state", "band": None},  # a band that is not one
            "not an event",
            None,
        ],
        "dropped": 2,
        "marks": {"band": "lit", "day": "2026-09-22"},
    }
    with caplog.at_level(logging.WARNING):
        j = Journal.load(raw)
    assert j.events == [GOOD] and (j.date, j.dropped, j.marks) == ("2026-09-22", 2, {"band": "lit", "day": "2026-09-22"})
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1
    # What is left works: a new event compares against the kept ones without raising.
    assert j.add(T, "state") is not None and j.settle(T, "lit") is True


def test_a_good_stored_journal_loads_without_a_warning(caplog):
    raw = {"date": "2026-09-22", "events": [GOOD], "dropped": 1, "marks": {"band": "lit"}}
    with caplog.at_level(logging.WARNING):
        assert Journal.load(raw).dump() == raw
        assert Journal.load(None).dump() == {"date": "", "events": [], "dropped": 0, "marks": {}}
    assert not caplog.records
