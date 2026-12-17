import asyncio

import pytest

from cadence.config import Options
from cadence.engine.site import Site, UnknownStoryline
from cadence.seed import load_seed


def _site(store, fake_ha, tmp_path) -> Site:
    load_seed(store, "starter")
    site = Site(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)  # type: ignore[arg-type]
    for eng in site.engines.values():
        eng._on_connection(True)
    return site


def _leave_out_cabins(monkeypatch) -> None:
    from cadence.engine import site as site_mod

    real = site_mod.Engine

    def picky(ha, st, opts, emit, storyline="main", **kw):
        if storyline == "cabins":
            raise ValueError("stored settings do not validate")
        return real(ha, st, opts, emit, storyline, **kw)

    monkeypatch.setattr(site_mod, "Engine", picky)


def test_a_site_with_no_storyline_documents_has_only_main(store, fake_ha, tmp_path):
    site = _site(store, fake_ha, tmp_path)
    assert list(site.engines) == ["main"] and site.main is site.engine() and site.skipped == {}
    assert [s.id for s in site.storylines()] == ["main"]
    with pytest.raises(UnknownStoryline):
        site.engine("exterior")


def test_engines_are_built_in_order_and_share_the_lock(store, fake_ha, tmp_path):
    store.put("storyline", "exterior", {"id": "exterior", "name": "Exterior", "order": 2})
    store.put("storyline", "cabins", {"id": "cabins", "name": "Cabins", "order": 1})
    site = _site(store, fake_ha, tmp_path)
    assert list(site.engines) == ["main", "cabins", "exterior"]
    assert len({id(e._lock) for e in site.engines.values()}) == 1
    assert len({id(e._wake) for e in site.engines.values()}) == 1
    assert [s.name for s in site.storylines()][1:] == ["Cabins", "Exterior"]


async def test_one_storyline_failing_does_not_stop_another(store, fake_ha, tmp_path):
    store.put("storyline", "exterior", {"id": "exterior", "name": "Exterior"})
    site = _site(store, fake_ha, tmp_path)
    ticked: list[str] = []

    async def boom() -> None:
        raise RuntimeError("no")

    async def fine() -> None:
        ticked.append("main")

    site.engine("exterior").tick = boom  # type: ignore[method-assign]
    site.main.tick = fine  # type: ignore[method-assign]
    site.engines = {"exterior": site.engine("exterior"), "main": site.main}  # the failing one first
    await site.tick_all()
    assert ticked == ["main"]


def test_a_storyline_that_cannot_be_built_is_left_out(store, fake_ha, tmp_path, monkeypatch):
    store.put("storyline", "exterior", {"id": "exterior", "name": "Exterior"})
    store.put("storyline", "cabins", {"id": "cabins", "name": "Cabins"})
    _leave_out_cabins(monkeypatch)
    site = _site(store, fake_ha, tmp_path)
    assert list(site.engines) == ["main", "exterior"]
    assert "do not validate" in site.skipped["cabins"]
    assert any("cabins" in row["message"] and row["level"] == "error" for row in store.recent_log(20))


def test_a_storyline_document_not_used_is_said(store, fake_ha, tmp_path):
    store.put("storyline", "exterior", {"id": "exterior", "name": "Exterior"})
    store.put("storyline", "Bad Id", {"id": "Bad Id", "name": "x"})
    store.put("storyline", "foo", {"id": "bar", "name": "Bar"})
    site = _site(store, fake_ha, tmp_path)
    assert list(site.engines) == ["main", "exterior"]
    assert set(site.skipped) == {"Bad Id", "foo"}
    errors = [row["message"] for row in store.recent_log(50) if row["level"] == "error"]
    for key in ("Bad Id", "foo"):
        said = [m for m in errors if m.startswith(f"Storyline document '{key}' was not used: ")]
        assert len(said) == 1 and "\n" not in said[0]


async def test_start_and_stop_run_and_end_the_loop(store, fake_ha, tmp_path):
    store.put("storyline", "exterior", {"id": "exterior", "name": "Exterior"})
    site = _site(store, fake_ha, tmp_path)
    site.start()
    await asyncio.sleep(0.1)
    assert site.main.last_status is not None and site.engine("exterior").last_status is not None
    assert site.main._task is None  # the engines' own loops are not started
    await site.stop()
    gone = {eid for eid, state, _ in fake_ha.posted if state == "unavailable"}
    assert {"sensor.cadence_status", "sensor.cadence_exterior_status"} <= gone


async def test_one_engine_failing_to_stop_does_not_keep_another_running(store, fake_ha, tmp_path):
    store.put("storyline", "exterior", {"id": "exterior", "name": "Exterior"})
    site = _site(store, fake_ha, tmp_path)
    site.start()
    await asyncio.sleep(0.1)
    assert site.engine("exterior").last_status is not None  # both have ticked

    async def boom() -> None:
        raise RuntimeError("no")

    site.main.stop = boom  # type: ignore[method-assign]
    await site.stop()  # main, first, fails: exterior is still stopped
    gone = {eid for eid, state, _ in fake_ha.posted if state == "unavailable"}
    assert "sensor.cadence_exterior_status" in gone


async def test_any_engines_wake_starts_the_next_pass(store, fake_ha, tmp_path):
    store.put("storyline", "exterior", {"id": "exterior", "name": "Exterior"})
    site = _site(store, fake_ha, tmp_path)
    passes = 0

    async def counted() -> None:
        nonlocal passes
        passes += 1

    site.tick_all = counted  # type: ignore[method-assign]
    site.start()
    await asyncio.sleep(0.05)
    assert passes == 1
    site.engine("exterior").wake()
    await asyncio.sleep(0.05)
    assert passes == 2  # well inside the 5-second floor
    await site.stop()


async def test_a_command_for_a_storyline_left_out_is_answered_by_main(store, fake_ha, tmp_path, monkeypatch):
    store.put("storyline", "exterior", {"id": "exterior", "name": "Exterior"})
    store.put("storyline", "cabins", {"id": "cabins", "name": "Cabins"})
    _leave_out_cabins(monkeypatch)
    site = _site(store, fake_ha, tmp_path)
    await fake_ha.emit_event("cadence_command", {"command": "auto", "mode": "off", "storyline": "cabins"})
    tasks = [t for e in site.engines.values() for t in e._command_tasks]
    await asyncio.gather(*tasks)
    assert site.main.last_command["ok"] is False
    assert site.main.last_command["message"] == "Storyline 'cabins' is not running"
    assert all(e.auto_override == "none" for e in site.engines.values())
