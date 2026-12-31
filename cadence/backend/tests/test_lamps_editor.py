"""What the editor needs: every lamp's live level, preview and try on the real lamps, grab the live levels, and the
review of what a save changes."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cadence.api.lamps import build_lamp_router
from cadence.engine.sending.lamps import LampCaps, LampTarget, diff, grab
from cadence.models import LampColour, LampGroup, LampLevel, LampScene
from cadence.services import lamp_editing

from .conftest import quick_lamp_checks
from .test_engine import _freeze
from .test_lamps_engine import CT, NINE, _lamps, _sent_to
from .test_lamps_presence import START, _fading

WARM = LampColour(kelvin=2700)


@pytest.fixture(autouse=True)
def _quick_checks(monkeypatch):
    quick_lamp_checks(monkeypatch)


@pytest.fixture(autouse=True)
async def _no_task_left(engine):
    """Whatever a test leaves under way (a lamp fade, a check) is stopped and finished before the loop closes."""
    yield
    engine.lamps.stop_all()
    await engine.lamps.settle()


def _app(engine) -> FastAPI:
    app = FastAPI()
    app.include_router(build_lamp_router(engine))
    return app


def _client(engine) -> TestClient:
    """For routes that send nothing: they may run on the test client's own event loop."""
    return TestClient(_app(engine))


def _aclient(engine) -> httpx.AsyncClient:
    """For routes that send to the lamps: on the test's event loop, so the sends and checks they leave are the test's."""
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=_app(engine)), base_url="http://cadence")


def _pct(fake_ha, eid: str) -> int:
    return round(fake_ha.attr(eid, "brightness") / 255 * 100)


def _dry_run(engine) -> None:
    s = engine.settings()
    s.dry_run = True
    engine.save_settings(s)


LOUNGE = LampGroup(id="lounge", name="Lounge", entities=["light.a", "light.b", "light.c"], min_percent=10)
SAVED = LampScene(
    id="evening",
    name="Evening lamps",
    tone=WARM,
    levels={
        "light.a": LampLevel(brightness=40),
        "light.b": LampLevel(brightness=30),
        "light.c": LampLevel(brightness=20, colour=LampColour(kelvin=3000)),
    },
)


# ----------------------------------------------------------------------------- grab
def test_grab_takes_live_levels_and_keeps_the_unreachable(fake_ha):
    fake_ha.lamp("light.a", "on", brightness=140, **CT)  # 55% at 2700 K
    fake_ha.lamp("light.b", "off")
    fake_ha.lamp("light.c")
    fake_ha.set("light.c", "unavailable")
    got, unreachable = grab(SAVED, [LOUNGE], fake_ha.states)
    assert got.levels["light.a"] == LampLevel(brightness=55)  # matches the tone: follows it
    assert got.levels["light.b"] == LampLevel(brightness=0)
    assert got.levels["light.c"] == SAVED.levels["light.c"] and unreachable == ["light.c"]
    assert (got.id, got.name, got.tone) == (SAVED.id, SAVED.name, SAVED.tone)
    assert SAVED.levels["light.a"] == LampLevel(brightness=40)  # the scene given is left as it was


def test_grab_gives_a_lamp_its_own_colour_when_it_differs_from_the_tone(fake_ha):
    fake_ha.lamp("light.a", "on", brightness=140, color_mode="color_temp", color_temp_kelvin=4000)
    fake_ha.lamp("light.b", "on", brightness=255, modes=("hs",), color_mode="hs", hs_color=[30.0, 80.0])
    fake_ha.lamp("light.c", "on", brightness=255, color_mode="color_temp", color_temp_kelvin=2780)  # within 100 K
    got, unreachable = grab(SAVED, [LOUNGE], fake_ha.states)
    assert got.levels["light.a"] == LampLevel(brightness=55, colour=LampColour(kelvin=4000))
    assert got.levels["light.b"] == LampLevel(brightness=100, colour=LampColour(hs=(30.0, 80.0)))
    assert got.levels["light.c"] == LampLevel(brightness=100)  # near enough the tone: follows it again
    assert unreachable == []


def test_grab_gives_a_lamp_without_a_live_colour_none(fake_ha):
    fake_ha.lamp("light.a", "on", brightness=140, color_mode="brightness")  # running an effect: brightness only
    fake_ha.lamp("light.b", "on", modes=("onoff",), color_mode="onoff")  # a plain bulb
    fake_ha.lamp("light.c", "on", brightness=255, color_mode="color_temp", color_temp_kelvin=4000)
    hs_tone = SAVED.model_copy(update={"tone": LampColour(hs=(30.0, 80.0))})
    got, _ = grab(hs_tone, [LOUNGE], fake_ha.states)
    assert got.levels["light.a"] == LampLevel(brightness=55)
    assert got.levels["light.b"] == LampLevel(brightness=100)
    assert got.levels["light.c"] == LampLevel(brightness=100, colour=LampColour(kelvin=4000))  # a white is not the colour


def test_grab_of_a_new_scene_takes_every_lamp_in_the_groups(fake_ha):
    hall = LampGroup(id="hall", name="Hall", entities=["light.d"])
    for eid in ("light.a", "light.b", "light.d"):
        fake_ha.lamp(eid, "on", brightness=102, **CT)
    fake_ha.set("light.c", "unavailable")
    new = LampScene(id="new", name="New lamps", tone=WARM)
    got, unreachable = grab(new, [LOUNGE, hall], fake_ha.states)
    assert list(got.levels) == ["light.a", "light.b", "light.d"]  # in group order; light.c has no level to keep
    assert all(level == LampLevel(brightness=40) for level in got.levels.values())
    assert unreachable == ["light.c"]


def test_grab_of_a_scene_takes_only_the_lamps_it_owns(fake_ha):
    for eid in ("light.a", "light.b", "light.c"):
        fake_ha.lamp(eid, "on", brightness=102, **CT)
    owns_a = LampScene(id="one", name="One lamp", tone=WARM, levels={"light.a": LampLevel(brightness=20), "light.gone": LampLevel(brightness=50)})
    got, unreachable = grab(owns_a, [LOUNGE], fake_ha.states)
    assert got.levels == {"light.a": LampLevel(brightness=40), "light.gone": LampLevel(brightness=50)}  # one in no group is kept as it is
    assert unreachable == []


def test_grab_compares_the_tone_as_the_lamp_would_be_sent_it(fake_ha):
    fake_ha.lamp("light.a", "on", brightness=102, **CT)  # 2700 K: as warm as it goes
    fake_ha.lamp("light.b", "on", brightness=102, color_mode="color_temp", color_temp_kelvin=3000)
    fake_ha.lamp("light.c", "off")
    very_warm = SAVED.model_copy(update={"tone": LampColour(kelvin=2200)})
    got, _ = grab(very_warm, [LOUNGE], fake_ha.states)
    assert got.levels["light.a"] == LampLevel(brightness=40)  # follows the scene: 2200 K is sent to it as 2700 K
    assert got.levels["light.b"] == LampLevel(brightness=40, colour=LampColour(kelvin=3000))


def test_grab_raises_a_level_under_the_floor(fake_ha):
    fake_ha.lamp("light.a", "on", brightness=10, **CT)  # 4% in a group whose lamps dim to 10
    fake_ha.lamp("light.b", "off")
    fake_ha.lamp("light.c", "on", brightness=26, **CT)  # 10%
    got, _ = grab(SAVED, [LOUNGE], fake_ha.states)
    assert got.levels["light.a"].brightness == 10
    assert got.levels["light.b"].brightness == 0 and got.levels["light.c"].brightness == 10


# ----------------------------------------------------------------------------- diff
GROUPS = [
    LampGroup(id="lounge", name="Lounge lamps", entities=["light.a", "light.b", "light.c", "light.d"], min_percent=10),
    LampGroup(id="dining", name="Dining lamps", entities=["light.e", "light.f"]),
]
NAMES = {"light.a": "Bookshelf left", "light.b": "Floor lamp", "light.c": "Reading lamp", "light.d": "Bookshelf right", "light.e": "Sideboard"}


def test_diff_lists_each_lamp_once_with_its_change():
    saved = LampScene(
        id="evening",
        name="Evening lamps",
        tone=WARM,
        levels={
            "light.a": LampLevel(brightness=40),
            "light.b": LampLevel(brightness=0),
            "light.c": LampLevel(brightness=20, colour=LampColour(kelvin=3000)),
            "light.d": LampLevel(brightness=50),
            "light.f": LampLevel(brightness=30),
        },
    )
    draft = saved.model_copy(
        update={
            "levels": {
                "light.a": LampLevel(brightness=55),
                "light.b": LampLevel(brightness=30),
                "light.c": LampLevel(brightness=20),  # follows the tone now: 3000 K -> 2700 K
                "light.d": LampLevel(brightness=50),
                "light.e": LampLevel(brightness=60),
            }
        }
    )
    d = diff(saved, draft, GROUPS, NAMES)
    assert [c["entity_id"] for c in d["changes"]] == ["light.a", "light.b", "light.c", "light.d", "light.e", "light.f"]
    by = {c["entity_id"]: c for c in d["changes"]}
    assert by["light.a"]["kind"] == "changed" and by["light.a"]["summary"] == "▲ 15"
    assert by["light.b"]["summary"] == "▲ on" and by["light.c"]["summary"] == "warmer 300 K"
    assert by["light.d"]["kind"] == "same" and by["light.e"]["kind"] == "added" and by["light.f"]["kind"] == "removed"
    assert d["changed"] == 5 and d["total"] == 6
    assert by["light.a"]["name"] == "Bookshelf left" and by["light.a"]["group_name"] == "Lounge lamps"
    assert by["light.f"]["name"] == "light.f"  # no name given: its entity id
    assert by["light.a"]["before"] == LampLevel(brightness=40) and by["light.a"]["after"] == LampLevel(brightness=55)
    assert by["light.e"]["before"] is None and by["light.f"]["after"] is None
    assert by["light.d"]["summary"] == "" and by["light.e"]["summary"] == "▲ on"
    assert d["tone"] is None


def test_diff_joins_a_level_and_a_colour_change():
    saved = LampScene(
        id="evening",
        name="Evening lamps",
        tone=WARM,
        levels={"light.a": LampLevel(brightness=40), "light.b": LampLevel(brightness=40), "light.c": LampLevel(brightness=40)},
    )
    draft = saved.model_copy(
        update={
            "levels": {
                "light.a": LampLevel(brightness=20, colour=LampColour(kelvin=3000)),
                "light.b": LampLevel(brightness=40, colour=LampColour(hs=(30.0, 80.0))),
                "light.c": LampLevel(brightness=0, colour=LampColour(kelvin=4000)),  # going off: its colour is no change
            }
        }
    )
    by = {c["entity_id"]: c for c in diff(saved, draft, GROUPS, NAMES)["changes"]}
    assert by["light.a"]["summary"] == "▼ 20 · cooler 300 K"
    assert by["light.b"]["summary"] == "colour"
    assert by["light.c"]["summary"] == "▼ off"


def test_diff_against_nothing_is_all_added():
    draft = LampScene(id="new", name="New lamps", tone=WARM, levels={"light.e": LampLevel(brightness=0), "light.a": LampLevel(brightness=40)})
    d = diff(None, draft, GROUPS, NAMES)
    assert [(c["entity_id"], c["kind"], c["summary"]) for c in d["changes"]] == [("light.a", "added", "▲ on"), ("light.e", "added", "▼ off")]
    assert d["changed"] == 2 and d["total"] == 2
    assert d["tone"] == {"before": None, "after": WARM}


TUNABLE = LampCaps(dim=True, tone=True, colour=False, min_kelvin=2700, max_kelvin=5000)
DIM_ONLY = LampCaps(dim=True, tone=False, colour=False, min_kelvin=None, max_kelvin=None)


def test_diff_reports_a_changed_tone():
    saved = LampScene(
        id="evening",
        name="Evening lamps",
        tone=WARM,
        levels={
            "light.a": LampLevel(brightness=40),  # follows the tone: it changes on the lamp
            "light.b": LampLevel(brightness=0),  # off before and after
            "light.c": LampLevel(brightness=40, colour=LampColour(kelvin=4000)),  # its own colour
            "light.d": LampLevel(brightness=40),  # cannot do tone at all
            "light.e": LampLevel(brightness=40),  # what it can do is not known: judged on the tones as stored
        },
    )
    draft = saved.model_copy(update={"tone": LampColour(kelvin=3000)})
    d = diff(saved, draft, GROUPS, NAMES, caps={"light.a": TUNABLE, "light.c": TUNABLE, "light.d": DIM_ONLY})
    assert d["tone"] == {"before": WARM, "after": LampColour(kelvin=3000)}
    by = {c["entity_id"]: c for c in d["changes"]}
    assert (by["light.a"]["kind"], by["light.a"]["summary"]) == ("tone", "cooler 300 K")
    assert by["light.a"]["before"] == by["light.a"]["after"] == LampLevel(brightness=40)  # the stored levels
    assert (by["light.e"]["kind"], by["light.e"]["summary"]) == ("tone", "cooler 300 K")
    assert all((by[e]["kind"], by[e]["summary"]) == ("same", "") for e in ("light.b", "light.c", "light.d"))
    assert d["changed"] == 2 and d["total"] == 5


def test_diff_judges_a_tone_as_the_lamp_would_be_sent_it():
    saved = LampScene(id="evening", name="Evening lamps", tone=LampColour(kelvin=2200), levels={"light.a": LampLevel(brightness=40)})
    warmer = saved.model_copy(update={"tone": LampColour(kelvin=2500)})  # both below the lamp's 2700 K: no change on it
    d = diff(saved, warmer, GROUPS, NAMES, caps={"light.a": TUNABLE})
    assert (d["changes"][0]["kind"], d["changes"][0]["summary"]) == ("same", "") and d["changed"] == 0
    assert d["tone"] == {"before": LampColour(kelvin=2200), "after": LampColour(kelvin=2500)}
    cooler = saved.model_copy(update={"tone": LampColour(kelvin=3000)})
    assert diff(saved, cooler, GROUPS, NAMES, caps={"light.a": TUNABLE})["changes"][0]["summary"] == "cooler 300 K"  # from 2700
    coloured = saved.model_copy(update={"tone": LampColour(hs=(30.0, 80.0))})
    assert diff(saved, coloured, GROUPS, NAMES)["changes"][0]["summary"] == "colour"
    assert diff(saved, coloured, GROUPS, NAMES, caps={"light.a": TUNABLE})["changes"][0]["kind"] == "same"  # keeps its own


def test_diff_a_changed_lamp_that_looks_the_same_has_no_summary():
    saved = LampScene(
        id="evening",
        name="Evening lamps",
        tone=WARM,
        levels={"light.a": LampLevel(brightness=0, colour=LampColour(kelvin=4000)), "light.b": LampLevel(brightness=40, colour=WARM)},
    )
    draft = saved.model_copy(update={"levels": {"light.a": LampLevel(brightness=0), "light.b": LampLevel(brightness=40)}})
    d = diff(saved, draft, GROUPS, NAMES)
    assert [(c["kind"], c["summary"]) for c in d["changes"]] == [("changed", ""), ("changed", "")]  # stored levels did change
    assert d["changed"] == 2


def test_diff_lists_a_lamp_in_no_group_after_the_groups():
    saved = LampScene(id="evening", name="Evening lamps", levels={"light.gone": LampLevel(brightness=40), "light.a": LampLevel(brightness=40)})
    draft = saved.model_copy(update={"levels": {"light.a": LampLevel(brightness=40)}})  # the editor's remove button
    d = diff(saved, draft, GROUPS, NAMES)
    assert [(c["entity_id"], c["group_name"], c["kind"]) for c in d["changes"]] == [
        ("light.a", "Lounge lamps", "same"),
        ("light.gone", None, "removed"),
    ]


# ----------------------------------------------------------------------------- live levels
async def test_live_lists_a_vanished_lamp_as_unreachable(engine, fake_ha):
    _lamps(engine, fake_ha)  # light.a and light.b in Lounge; the look takes light.a to 40% at 2700 K
    fake_ha.lamp("light.a", "on", brightness=140, friendly_name="Bookshelf left", **CT)
    lamp_editing.save_lamp_group(engine, LampGroup(id="hall", name="Hall", entities=["light.gone"]))  # a lamp with no state
    _freeze(engine, NINE)
    await engine.tick()
    await engine.lamps.settle()
    async with _aclient(engine) as c:
        rows = (await c.get("/api/lamps/live")).json()
    assert [r["entity_id"] for r in rows] == ["light.gone", "light.a", "light.b"]  # in group order
    row = next(r for r in rows if r["entity_id"] == "light.gone")
    assert row["reachable"] is False and row["level"] is None
    assert row["name"] == "light.gone" and row["group_name"] == "Hall" and row["min_percent"] == 1
    assert row["can"] == {"dim": False, "tone": False, "colour": False, "min_kelvin": None, "max_kelvin": None, "kelvin_as_hs": False}
    assert row["target"] is None and row["by_hand"] is False
    a = next(r for r in rows if r["entity_id"] == "light.a")
    assert a["name"] == "Bookshelf left" and a["group_id"] == "lounge" and a["min_percent"] == 10
    assert a["reachable"] is True and a["level"] == {"brightness": 40, "colour": {"kelvin": 2700, "hs": None}}
    assert a["can"] == {"dim": True, "tone": True, "colour": False, "min_kelvin": 2700, "max_kelvin": 5000, "kelvin_as_hs": False}
    assert a["target"] == {"brightness": 40, "colour": {"kelvin": 2700, "hs": None}}
    b = next(r for r in rows if r["entity_id"] == "light.b")
    assert b["level"] == {"brightness": 0, "colour": None} and b["target"]["brightness"] == 0


async def test_live_says_which_lamps_are_changed_by_hand(engine, fake_ha):
    _lamps(engine, fake_ha)
    fake_ha.set("light.b", "unavailable")
    lamp_editing.lamp_preview(engine, {"light.a": LampLevel(brightness=80)})
    await engine.lamps.settle()
    by = {r["entity_id"]: r for r in lamp_editing.lamps_live(engine)}
    assert by["light.a"]["by_hand"] is True and by["light.a"]["level"] == LampLevel(brightness=80)
    assert by["light.b"]["reachable"] is False and by["light.b"]["level"] is None and by["light.b"]["can"]["dim"]


# ----------------------------------------------------------------------------- preview
async def test_preview_takes_a_lamp_out_of_the_fade(engine, fake_ha):
    now = [START]
    _lamps(engine, fake_ha, fade=20)
    fake_ha.lamp("light.b", "on", brightness=255, **CT)  # light.b fades to off, light.a up to 40%
    engine.lamps.clock = lambda: now[0]
    _freeze(engine, NINE)
    await engine.tick()
    assert set(engine.lamps.fade.starts) == {"light.a", "light.b"}
    lamp_editing.lamp_preview(engine, {"light.a": LampLevel(brightness=80)})
    await engine.lamps.settle()
    assert "light.a" in engine.lamps.by_hand and "light.a" in engine.lamps.fade.dropped
    assert _pct(fake_ha, "light.a") == 80 and engine.lamps.fading  # the rest carry on
    assert engine.lamps.targets["light.a"] == LampTarget(40, WARM)  # the look's targets are not the preview's
    now[0] = START + 600
    await engine.lamps.step(now[0])
    await engine.lamps.settle()
    assert _pct(fake_ha, "light.a") == 80
    assert _pct(fake_ha, "light.b") == 50  # half way down its line
    assert not [e for e in engine.store.recent_log() if "preview" in e["message"].lower()]  # previews stay out of the log


async def test_preview_sends_together_and_resolves_like_a_look(engine, fake_ha):
    _lamps(engine, fake_ha)  # Lounge dims to 10
    fake_ha.lamp("light.c", modes=("onoff",))
    lamp_editing.save_lamp_group(engine, LampGroup(id="hall", name="Hall", entities=["light.c"]))
    async with _aclient(engine) as c:
        body = {
            "levels": {
                "light.a": {"brightness": 4, "colour": {"kelvin": 2700}},
                "light.b": {"brightness": 10, "colour": {"kelvin": 2700}},
                "light.c": {"brightness": 40},
            }
        }
        r = await c.post("/api/lamps/preview", json=body)
    assert r.status_code == 200
    await engine.lamps.settle()
    assert _sent_to(fake_ha, "light.a", "light.b") == [
        ("light", "turn_on", {"entity_id": ["light.a", "light.b"]}, {"brightness_pct": 10, "color_temp_kelvin": 2700})
    ]
    assert _sent_to(fake_ha, "light.c") == [("light", "turn_on", {"entity_id": ["light.c"]}, None)]  # on/off only: nothing more to say
    assert engine.lamps.by_hand == {"light.a", "light.b", "light.c"}


async def test_preview_skips_an_unreachable_lamp(engine, fake_ha):
    _lamps(engine, fake_ha)
    fake_ha.set("light.a", "unavailable")
    lamp_editing.lamp_preview(engine, {"light.a": LampLevel(brightness=80), "light.b": LampLevel(brightness=60)})
    await engine.lamps.settle()
    assert not _sent_to(fake_ha, "light.a") and engine.lamps.by_hand == {"light.b"}
    assert not engine.lamps.owed


async def test_a_repeated_preview_saves_nothing_more(engine, fake_ha):
    _lamps(engine, fake_ha)
    changes: list[int] = []
    engine.lamps.on_change = lambda: changes.append(1)
    lamp_editing.lamp_preview(engine, {"light.a": LampLevel(brightness=60)})
    assert changes == [1]
    lamp_editing.lamp_preview(engine, {"light.a": LampLevel(brightness=70)})  # the slider moves on
    await engine.lamps.settle()
    assert changes == [1] and _pct(fake_ha, "light.a") == 70
    lamp_editing.lamp_preview(engine, {"light.a": LampLevel(brightness=70), "light.b": LampLevel(brightness=50)})  # a lamp newly by hand
    await engine.lamps.settle()
    assert changes == [1, 1]


async def test_a_hold_does_not_stop_a_preview(engine, fake_ha):
    _lamps(engine, fake_ha)
    fake_ha.hang = {"light.a": 0.1}
    lamp_editing.lamp_preview(engine, {"light.a": LampLevel(brightness=80)})
    engine.hold.begin("test")
    await engine.lamps.settle()
    assert _pct(fake_ha, "light.a") == 80


async def test_a_preview_takes_a_lamp_from_a_try_still_checking_it(engine, fake_ha, slow_checks):
    _lamps(engine, fake_ha)
    fake_ha.deaf = {"light.a"}
    lamp_editing.lamp_try(engine, LampScene(id="draft", name="Draft", levels={"light.a": LampLevel(brightness=70)}))
    await asyncio.sleep(0.05)  # the try's burst has gone out (and missed); its first check is still to come
    fake_ha.deaf = set()
    lamp_editing.lamp_preview(engine, {"light.a": LampLevel(brightness=30)})
    await engine.lamps.settle()
    assert _pct(fake_ha, "light.a") == 30  # not pulled back to the try's level
    assert len([c for c in _sent_to(fake_ha, "light.a") if c[3] == {"brightness_pct": 70}]) == 1
    assert not [e for e in engine.store.recent_log() if "did not reach" in e["message"]]


async def test_preview_refuses_a_lamp_in_no_group(engine, fake_ha):
    _lamps(engine, fake_ha)
    fake_ha.lamp("light.stray")
    async with _aclient(engine) as c:
        r = await c.post("/api/lamps/preview", json={"levels": {"light.a": {"brightness": 50}, "light.stray": {"brightness": 50}}})
        assert r.status_code == 400 and "light.stray" in r.json()["detail"] and "light.a" not in r.json()["detail"]
        draft = {"id": "draft", "name": "Draft", "levels": {"light.stray": {"brightness": 50}}}
        r = await c.post("/api/lamp-scenes/try", json=draft)
        assert r.status_code == 400 and "light.stray" in r.json()["detail"]
        assert (await c.post("/api/lamps/preview", json={"levels": {"light.a": {"brightness": 200}}})).status_code == 422
        assert (await c.post("/api/lamps/preview", json={"levels": []})).status_code == 422
    await engine.lamps.settle()
    assert not [c for c in fake_ha.calls if c[0] == "light"] and not engine.lamps.by_hand


# ----------------------------------------------------------------------------- try
async def test_try_sends_an_unsaved_scene_and_checks_it(engine, fake_ha, slow_checks):
    _lamps(engine, fake_ha)
    fake_ha.deaf = {"light.a"}
    draft = {"id": "draft", "name": "Draft lamps", "tone": {"kelvin": 3000}, "levels": {"light.a": {"brightness": 70}, "light.b": {"brightness": 4}}}
    async with _aclient(engine) as c:
        r = await c.post("/api/lamp-scenes/try", json=draft)
    assert r.status_code == 200
    await asyncio.sleep(0.05)  # the burst has gone out and missed light.a; the first check is still to come
    fake_ha.deaf = set()
    await engine.lamps.settle()
    assert _pct(fake_ha, "light.a") == 70 and fake_ha.attr("light.a", "color_temp_kelvin") == 3000  # with the scene's tone
    assert _pct(fake_ha, "light.b") == 10  # raised to the group's floor
    assert len(_sent_to(fake_ha, "light.a")) == 2  # the burst, and the check's re-send
    assert engine.lamps.by_hand == {"light.a", "light.b"} and engine.lamps.targets == {}
    assert "draft" not in engine.lamp_scenes()  # tried, not saved
    assert any(e["message"] == "Try: sending 'Draft lamps' to its lamps" for e in engine.store.recent_log())


async def test_a_second_try_takes_the_lamps_from_the_first(engine, fake_ha, slow_checks):
    _lamps(engine, fake_ha)
    fake_ha.deaf = {"light.a"}
    lamp_editing.lamp_try(engine, LampScene(id="draft", name="Draft", levels={"light.a": LampLevel(brightness=70)}))
    await asyncio.sleep(0.05)
    fake_ha.deaf = set()
    lamp_editing.lamp_try(engine, LampScene(id="draft", name="Draft", levels={"light.a": LampLevel(brightness=30)}))
    await engine.lamps.settle()
    assert _pct(fake_ha, "light.a") == 30
    assert len([c for c in _sent_to(fake_ha, "light.a") if c[3] == {"brightness_pct": 70}]) == 1  # never re-sent
    assert not [e for e in engine.store.recent_log() if "did not reach" in e["message"]]


async def test_preview_and_try_send_nothing_in_a_dry_run(engine, fake_ha):
    _lamps(engine, fake_ha)
    _dry_run(engine)
    changes: list[int] = []
    engine.lamps.on_change = lambda: changes.append(1)
    async with _aclient(engine) as c:
        for pct in (20, 30, 40):  # a slider moving
            assert (await c.post("/api/lamps/preview", json={"levels": {"light.a": {"brightness": pct}}})).status_code == 200
        draft = {"id": "draft", "name": "Draft", "levels": {"light.a": {"brightness": 70}}}
        assert (await c.post("/api/lamp-scenes/try", json=draft)).status_code == 200
    await engine.lamps.settle()
    assert not [c for c in fake_ha.calls if c[0] == "light"]
    assert not engine.lamps.by_hand and not changes
    said = [e["message"] for e in engine.store.recent_log() if e["message"].startswith("DRY RUN")]
    assert said.count("DRY RUN — would preview 1 lamp") == 1  # once, not once per slider movement
    assert "DRY RUN — would send 1 lamp their levels" in said


async def test_a_dry_run_preview_is_said_again_after_a_minute(engine, fake_ha):
    _lamps(engine, fake_ha)
    _dry_run(engine)
    now = [START]
    engine.lamps.clock = lambda: now[0]
    lamp_editing.lamp_preview(engine, {"light.a": LampLevel(brightness=20)})
    now[0] += 30
    lamp_editing.lamp_preview(engine, {"light.a": LampLevel(brightness=30)})
    now[0] += 31
    lamp_editing.lamp_preview(engine, {"light.a": LampLevel(brightness=40)})
    said = [e for e in engine.store.recent_log() if e["message"] == "DRY RUN — would preview 1 lamp"]
    assert len(said) == 2


# ----------------------------------------------------------------------------- the fade-off
async def test_preview_or_try_turning_a_lamp_on_during_the_fade_off_stops_it(engine, fake_ha):
    now = [START]
    await _fading(engine, fake_ha, now)
    lamp_editing.lamp_preview(engine, {"light.a": LampLevel(brightness=0)})  # off: nothing someone would turn up for
    await engine.lamps.settle()
    assert engine.only_occupied.record.touched == [] and "light.a" in engine.lamps.by_hand
    lamp_editing.lamp_preview(engine, {"light.b": LampLevel(brightness=60)})
    assert engine.only_occupied.record.touched == ["light.b"]
    lamp_editing.lamp_try(engine, LampScene(id="draft", name="Draft", levels={"light.a": LampLevel(brightness=50)}))
    assert engine.only_occupied.record.touched == ["light.b", "light.a"]
    _freeze(engine, NINE + timedelta(minutes=61, seconds=3))
    await engine.tick()
    await engine.lamps.settle()
    assert engine.only_occupied.record.state == "in_use"
    assert _pct(fake_ha, "light.a") == 50 and _pct(fake_ha, "light.b") == 60  # they stay as the editor set them


async def test_a_preview_that_reaches_no_lamp_touches_nothing_in_the_fade_off(engine, fake_ha):
    now = [START]
    await _fading(engine, fake_ha, now)
    lamp_editing.lamp_preview(engine, {"light.b": LampLevel(brightness=0)})  # previewed off: by hand, nothing touched
    await engine.lamps.settle()
    assert "light.b" in engine.lamps.by_hand and engine.only_occupied.record.touched == []
    fake_ha.set("light.b", "unavailable")  # then it drops off the network
    lamp_editing.lamp_preview(engine, {"light.b": LampLevel(brightness=60)})  # not sent: nothing someone would turn up for
    await engine.lamps.settle()
    assert engine.only_occupied.record.touched == [] and engine.only_occupied.record.state == "fading_off"


# ----------------------------------------------------------------------------- grab and diff routes
def test_grab_and_diff_routes(engine, fake_ha):
    _lamps(engine, fake_ha)  # the stored "evening": light.a 40% and light.b off, at 2700 K
    fake_ha.lamp("light.a", "on", brightness=140, friendly_name="Bookshelf left", **CT)
    fake_ha.lamp("light.b", "on", brightness=77, color_mode="color_temp", color_temp_kelvin=3000)
    c = _client(engine)
    evening = engine.lamp_scenes()["evening"].model_dump()
    got = c.post("/api/lamp-scenes/grab", json=evening).json()
    assert got["unreachable"] == []
    assert got["scene"]["levels"] == {
        "light.a": {"brightness": 55, "colour": None},
        "light.b": {"brightness": 30, "colour": {"kelvin": 3000, "hs": None}},
    }
    d = c.post("/api/lamp-scenes/diff", json=got["scene"]).json()
    assert [(x["name"], x["summary"]) for x in d["changes"]] == [("Bookshelf left", "▲ 15"), ("light.b", "▲ on")]
    assert d["changes"][0]["before"] == {"brightness": 40, "colour": None} and d["changed"] == 2 and d["total"] == 2
    assert d["tone"] is None
    new = c.post("/api/lamp-scenes/diff", json={"id": "unsaved", "name": "Unsaved", "levels": {"light.a": {"brightness": 40}}}).json()
    assert new["changes"][0]["kind"] == "added"
    assert c.post("/api/lamp-scenes/grab", json={"id": "Not A Slug", "name": "x"}).status_code == 422
    assert not [x for x in fake_ha.calls if x[0] == "light"]
