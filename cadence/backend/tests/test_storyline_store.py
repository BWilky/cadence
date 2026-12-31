import importlib
import pkgutil
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from cadence.models import STORYLINE_FIELDS, Settings, Storyline
from cadence.storylines import StorylineConflict, scoped, storyline_ids, unused_storyline_documents


def _two(store):
    store.put("storyline", "exterior", {"id": "exterior", "name": "Exterior"})
    return scoped(store), scoped(store, "exterior")


def test_main_view_is_the_plain_store(store):
    main = scoped(store)
    main.put("template", "t1", {"id": "t1", "name": "Day"})
    main.put("plan", "2026-12-17", {"date": "2026-12-17"})
    main.put("runtime", "state", {"applied": None})
    assert store.get("template", "t1") == {"id": "t1", "name": "Day"}  # no new key
    assert store.get("plan", "2026-12-17") == {"date": "2026-12-17"}
    assert store.get("runtime", "state") == {"applied": None}
    assert scoped(main) is main


def test_tagged_documents_belong_to_one_storyline(store):
    main, ext = _two(store)
    main.put("template", "t1", {"id": "t1", "name": "Day"})
    ext.put("template", "x1", {"id": "x1", "name": "Night"})
    assert store.get("template", "x1")["storyline_id"] == "exterior"
    assert [d["id"] for d in main.list("template")] == ["t1"]
    assert [d["id"] for d in ext.list("template")] == ["x1"]
    assert main.get("template", "x1") is None and ext.get("template", "t1") is None
    assert main.delete("template", "x1") is False and store.get("template", "x1") is not None


def test_an_id_held_by_another_storyline_is_refused(store):
    main, ext = _two(store)
    main.put("scene", "evening", {"id": "evening", "name": "Evening"})
    with pytest.raises(StorylineConflict) as err:
        ext.put("scene", "evening", {"id": "evening", "name": "Mine"})
    assert err.value.owner == "main"
    assert store.get("scene", "evening")["name"] == "Evening"
    ext.put("scene", "dusk", {"id": "dusk", "name": "Dusk"})
    with pytest.raises(StorylineConflict):
        main.put("scene", "dusk", {"id": "dusk", "name": "Stolen"})


def test_plans_and_runtime_are_kept_apart(store):
    main, ext = _two(store)
    main.put("plan", "2026-12-17", {"date": "2026-12-17", "notes": "main"})
    ext.put("plan", "2026-12-17", {"date": "2026-12-17", "notes": "ext"})
    ext.put("runtime", "state", {"applied": {"chapter_id": "dusk"}})
    assert main.get("plan", "2026-12-17")["notes"] == "main"
    assert ext.get("plan", "2026-12-17")["notes"] == "ext"
    assert [d["notes"] for d in main.list_range("plan", "2026-12-01", "2026-12-31")] == ["main"]
    assert [d["notes"] for d in ext.list_range("plan", "2026-12-01", "2026-12-31")] == ["ext"]
    assert [d["notes"] for d in main.list("plan")] == ["main"]
    assert main.get("runtime", "state") is None


def test_settings_are_one_flat_view_per_storyline(store):
    main, ext = _two(store)
    s = Settings(default_template_id="t1", site_name="Barn", hold_timeout_minutes=45)
    main.put("settings", "main", s.model_dump())
    seen = Settings(**ext.get("settings", "main"))
    assert seen.site_name == "Barn"  # the site's
    assert seen.default_template_id is None and seen.hold_timeout_minutes == 60  # its own: defaults, not main's
    seen.default_template_id, seen.site_name = "x1", "Example Hall"
    ext.put("settings", "main", seen.model_dump())
    back = Settings(**main.get("settings", "main"))
    assert back.default_template_id == "t1" and back.hold_timeout_minutes == 45  # main's kept
    assert back.site_name == "Example Hall"  # a site field written from either view
    assert Settings(**ext.get("settings", "main")).default_template_id == "x1"
    assert set(store.get("storyline", "exterior")["settings"]) <= set(STORYLINE_FIELDS)


def test_the_log_says_which_storyline_wrote_a_line(store):
    main, ext = _two(store)
    assert "storyline" not in main.log("info", "system", "hello")
    assert ext.log("info", "system", "hi")["storyline"] == "exterior"
    newest, older = store.recent_log(2)
    assert newest["storyline"] == "exterior" and "storyline" not in older


def test_a_log_table_from_0_13_gains_the_column(tmp_path):
    import sqlite3

    from cadence.store import Store

    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE log (seq INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, level TEXT NOT NULL, "
        "kind TEXT NOT NULL, message TEXT NOT NULL, detail TEXT)"
    )
    conn.execute("INSERT INTO log(ts,level,kind,message) VALUES(1,'info','system','old')")
    conn.commit()
    conn.close()
    s = Store(db)
    Store(db).close()  # opening twice must not fail
    assert s.recent_log(1)[0]["message"] == "old"
    assert s.log("info", "system", "new", None, "exterior")["storyline"] == "exterior"


def test_storyline_ids_leave_out_what_does_not_validate(store):
    store.put("storyline", "exterior", {"id": "exterior", "name": "Exterior", "order": 2})
    store.put("storyline", "cabins", {"id": "cabins", "name": "Cabins", "order": 1})
    store.put("storyline", "Bad Id", {"id": "Bad Id", "name": "x"})
    store.put("storyline", "main", {"id": "main", "name": "x"})
    store.put("storyline", "broken", {"nope": 1})
    assert storyline_ids(store) == ["main", "cabins", "exterior"]


def test_a_storyline_runs_only_under_its_own_key(store):
    store.put("storyline", "foo", {"id": "bar", "name": "Bar"})
    assert storyline_ids(store) == ["main"]
    store.put("storyline", "bar", {"id": "bar", "name": "Bar"})  # two documents that would both be 'bar'
    assert storyline_ids(store) == ["main", "bar"]


def test_each_unused_storyline_document_is_named_with_why(store):
    store.put("storyline", "exterior", {"id": "exterior", "name": "Exterior"})
    store.put("storyline", "Bad Id", {"id": "Bad Id", "name": "x"})
    store.put("storyline", "noname", {"id": "noname"})
    store.put("storyline", "foo", {"id": "bar", "name": "Bar"})
    store.put("storyline", "main", {"id": "main", "name": "x"})
    unused = unused_storyline_documents(store)
    assert set(unused) == {"Bad Id", "noname", "foo", "main"}
    assert "lower-case" in unused["Bad Id"]
    assert "name" in unused["noname"]
    assert "'bar'" in unused["foo"] and "'foo'" in unused["foo"]
    assert "main" in unused["main"]
    assert all("\n" not in why for why in unused.values())


def test_storyline_keeps_only_its_own_settings_fields():
    s = Storyline(id="exterior", name="Exterior", settings={"hold_mode": "timeout", "site_name": "x"})
    assert s.settings == {"hold_mode": "timeout"}
    assert set(STORYLINE_FIELDS) < set(Settings.model_fields)
    with pytest.raises(ValidationError):
        Storyline(id="Bad Id", name="x")


def test_the_app_and_the_server_agree_on_what_is_a_storylines_own():
    """The Settings page says whose each setting is ("Whole site", or the storyline's name) by a list of its own."""
    source = (Path(__file__).parents[2] / "frontend" / "src" / "settingsSave.ts").read_text(encoding="utf-8")
    written = re.search(r"^const STORYLINE_FIELDS\b[^=]*= \[(.*?)\];", source, re.DOTALL | re.MULTILINE)
    assert written, "STORYLINE_FIELDS is no longer written out in settingsSave.ts"
    assert sorted(re.findall(r'"(\w+)"', written[1])) == sorted(STORYLINE_FIELDS)


def test_keyed_is_not_reachable_through_a_view(store):
    main, ext = _two(store)
    for view in (main, ext):
        with pytest.raises(AttributeError):
            view.keyed("storyline")
    assert store.keyed("storyline")  # the plain store keeps it


# Kinds the engine stores that every storyline shares, on purpose: the site's one settings document (its own fields
# are read through `STORYLINE_FIELDS`), the away periods (the site's), and the storyline documents themselves.
SHARED = {"settings", "away", "storyline"}


def test_every_kind_the_engine_stores_is_placed():
    from cadence import engine, storylines

    modules = [importlib.import_module(m.name) for m in pkgutil.walk_packages(engine.__path__, "cadence.engine.")]
    assert {"cadence.engine.engine", "cadence.engine.day.defaults"} <= {m.__name__ for m in modules}
    used = {value for m in modules for name, value in vars(m).items() if name.startswith("KIND_") and isinstance(value, str)}
    assert used, "the engine names no stored kinds: this test no longer reads them"
    placed = storylines._TAGGED | storylines._KEYED | SHARED
    assert used <= placed, f"stored kinds that no storyline set or SHARED list places: {sorted(used - placed)}"
