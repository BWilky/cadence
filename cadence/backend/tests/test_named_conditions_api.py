"""Named conditions on the web API: the site's list is stored, checked on saving, kept across a save from a page loaded
before the update, and guarded while a rule, a look or a music choice uses one. Nothing here judges a condition."""

from __future__ import annotations

import copy
from datetime import timedelta

from cadence.engine.day.rules import DayFacts, eval_condition
from cadence.models import RuleCondition

from .test_storylines_api import _site_client

GROUP = {"id": "group_in", "name": "Group in", "description": "", "conditions": [{"kind": "calendar", "terms": ["group"]}], "by_hand": False}
WEDDING = {"id": "wedding", "name": "Wedding", "conditions": [], "by_hand": True}
EXTERIOR = {"storyline": "exterior"}


def _named(cid: str, negate: bool = False) -> dict:
    return {"kind": "named", "condition_id": cid, "negate": negate}


def _rule(rid: str, name: str, *conditions: dict) -> dict:
    return {"id": rid, "name": name, "enabled": True, "template_id": None, "conditions": list(conditions)}


def _look(key: str, label: str, *conditions: dict, old_page: bool = False) -> dict:
    when = {"sky": None} if old_page else {"conditions": list(conditions)}
    return {"key": key, "label": label, "when": when, "scene_ids": [], "note": ""}


def _choice(cid: str, name: str, *conditions: dict) -> dict:
    return {"id": cid, "name": name, "when": list(conditions), "plays": [], "setup": []}


def _chapter(cid: str, name: str, looks: list[dict], choices: list[dict] | None = None) -> dict:
    return {"id": cid, "name": name, "variants": looks, "music": {"plays": [], "setup": [], "choices": choices or []}}


def _save(c, listed: list[dict] | None = None, rules: list[dict] | None = None, calendars: list[str] | None = None, **params):
    """A settings save as today's page makes it: the stored settings, with only what is given laid over them."""
    body = c.get("/api/settings", params=params).json()
    if listed is not None:
        body["named_conditions"] = listed
    if rules is not None:
        body["rules"] = rules
    if calendars is not None:
        body["calendars"] = calendars
    return c.put("/api/settings", json=body, params=params)


def _stored_list(c) -> list[dict]:
    return c.get("/api/settings").json()["named_conditions"]


def _detail(r) -> str:
    return r.json()["detail"]


# ----------------------------------------------------------------------------- stored, and what a save refuses


def test_the_list_round_trips(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    assert _stored_list(c) == []  # ships empty
    r = _save(c, [GROUP, WEDDING])
    assert r.status_code == 200
    got = _stored_list(c)
    assert [n["id"] for n in got] == ["group_in", "wedding"]
    assert got[0]["conditions"][0]["terms"] == ["group"] and got[1]["by_hand"] is True and got[1]["description"] == ""
    assert store.get("settings", "main")["named_conditions"] == got


def test_the_list_is_the_sites_whichever_storyline_saves_it(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    assert _save(c, [GROUP], **EXTERIOR).status_code == 200
    assert [n["id"] for n in _stored_list(c)] == ["group_in"]
    assert [n["id"] for n in c.get("/api/settings", params=EXTERIOR).json()["named_conditions"]] == ["group_in"]


def test_each_refusal_on_saving_the_list(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    cases = [
        ([GROUP, {**WEDDING, "id": "group_in"}], "two conditions share an id: group_in"),
        ([{**GROUP, "id": ""}], "a condition needs an id"),
        ([{**GROUP, "id": "Has Space"}], 'condition id "Has Space" must be 1 to 64 lower-case letters, digits or underscores'),
        ([{**GROUP, "name": "  "}], "a condition needs a name"),
        ([{**GROUP, "conditions": []}], '"Group in" needs at least one condition, or to be set by hand only'),
        ([{**GROUP, "conditions": [_named("wedding")]}], '"Group in" cannot use another named condition'),
    ]
    for listed, why in cases:
        r = _save(c, listed)
        assert r.status_code == 400 and _detail(r) == why, why
    assert _stored_list(c) == []
    assert _save(c, [{**WEDDING, "conditions": []}]).status_code == 200  # by hand only may have none


def test_a_save_without_the_list_keeps_it(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    _save(c, [GROUP, WEDDING])
    body = c.get("/api/settings").json()
    del body["named_conditions"]  # a page loaded before the update
    body["site_name"] = "Changed"
    assert c.put("/api/settings", json=body).status_code == 200
    assert [n["id"] for n in _stored_list(c)] == ["group_in", "wedding"]
    assert c.get("/api/settings").json()["site_name"] == "Changed"
    # and a list sent empty clears it
    assert _save(c, []).status_code == 200 and _stored_list(c) == []


def test_a_rename_keeps_the_id_and_a_changed_id_is_a_removal(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    _save(c, [GROUP], rules=[_rule("r1", "Group day", _named("group_in"))])
    assert _save(c, [{**GROUP, "name": "Group arriving"}]).status_code == 200
    assert _stored_list(c)[0]["id"] == "group_in"
    r = _save(c, [{**GROUP, "id": "groups"}])
    assert r.status_code == 409 and _detail(r) == 'condition "Group arriving" is used by rule(s): Group day'


# ----------------------------------------------------------------------------- the words a calendar event switches it by


def _words(c) -> dict[str, tuple[list[str], list[str]]]:
    return {n["id"]: (n["on_words"], n["off_words"]) for n in _stored_list(c)}


def test_the_words_round_trip_trimmed(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    r = _save(c, [{**GROUP, "on_words": [" Occupied ", "", "occupied"], "off_words": ["Nobody  in"]}, WEDDING])
    assert r.status_code == 200
    assert r.json()["named_conditions"][0]["on_words"] == ["Occupied"]
    assert _words(c) == {"group_in": (["Occupied"], ["Nobody in"]), "wedding": ([], [])}
    stored = store.get("settings", "main")["named_conditions"][0]
    assert (stored["on_words"], stored["off_words"]) == (["Occupied"], ["Nobody in"])


def test_a_word_in_both_lists_is_refused(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    both = {**GROUP, "on_words": ["Camp", "Occupied"], "off_words": ["Vacant", " occupied"]}
    r = _save(c, [both])
    assert r.status_code == 400 and _detail(r) == '"Group in": "Occupied" is in both lists'
    assert _stored_list(c) == []
    # two conditions may share a word: one event then switches both
    shared = [{**GROUP, "on_words": ["Occupied"]}, {**WEDDING, "off_words": ["Occupied"]}]
    assert _save(c, shared).status_code == 200


def test_a_stored_word_in_both_lists_still_loads_and_saves(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    settings = store.get("settings", "main")
    settings["named_conditions"] = [{**GROUP, "on_words": ["Occupied"], "off_words": ["occupied"]}]  # a hand edit
    store.put("settings", "main", settings)
    assert _words(c) == {"group_in": (["Occupied"], ["occupied"])}
    assert _save(c).status_code == 200
    # once the condition is changed it is looked at
    r = _save(c, [{**_stored_list(c)[0], "name": "Group"}])
    assert r.status_code == 400 and _detail(r) == '"Group": "Occupied" is in both lists'


def test_a_page_from_before_the_words_keeps_them(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    assert _save(c, [{**GROUP, "on_words": ["Occupied"], "off_words": ["Vacant"]}, WEDDING]).status_code == 200
    kept = {"group_in": (["Occupied"], ["Vacant"]), "wedding": ([], [])}
    # neither key, in another order and with another name: kept by id
    r = _save(c, [WEDDING, {**GROUP, "name": "Group arriving"}])
    assert r.status_code == 200 and r.json()["named_conditions"][1]["on_words"] == ["Occupied"]
    assert _words(c) == kept and _stored_list(c)[1]["name"] == "Group arriving"
    # a condition that is new keeps nothing
    assert _save(c, [GROUP, WEDDING, {**WEDDING, "id": "other", "name": "Other"}]).status_code == 200
    assert _words(c) == {**kept, "other": ([], [])}
    # one list sent: the other is kept
    assert _save(c, [{**GROUP, "on_words": ["Camp"]}, WEDDING]).status_code == 200
    assert _words(c)["group_in"] == (["Camp"], ["Vacant"])
    # what is kept is checked with what is sent
    r = _save(c, [{**GROUP, "on_words": ["Vacant"]}, WEDDING])
    assert r.status_code == 400 and _detail(r) == '"Group in": "Vacant" is in both lists'
    # sent empty, they go
    assert _save(c, [{**GROUP, "on_words": [], "off_words": []}, WEDDING]).status_code == 200
    assert _words(c) == {"group_in": ([], []), "wedding": ([], [])}


# ----------------------------------------------------------------------------- a reference must name a condition


def test_a_rule_naming_a_missing_condition_is_refused(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    r = _save(c, [GROUP], rules=[_rule("r1", "Group day", _named("nothing"))])
    assert r.status_code == 400 and _detail(r) == 'rule "Group day" uses a condition that does not exist: nothing'
    r = _save(c, [GROUP], rules=[_rule("r1", "Group day", {"kind": "named"})])
    assert r.status_code == 400 and "(none chosen)" in _detail(r)
    assert _save(c, [GROUP], rules=[_rule("r1", "Group day", _named("group_in", negate=True))]).status_code == 200
    # the same save may add the condition and the rule that uses it
    both = [_rule("r1", "Group day", _named("group_in")), _rule("r2", "Wedding", _named("wedding"))]
    assert _save(c, [GROUP, WEDDING], rules=both).status_code == 200


def test_a_second_storylines_rule_is_checked_and_stored_apart(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    r = _save(c, [GROUP], rules=[_rule("x1", "Lights up", _named("nothing"))], **EXTERIOR)
    assert r.status_code == 400 and _detail(r) == 'rule "Lights up" uses a condition that does not exist: nothing'
    assert _save(c, [GROUP], rules=[_rule("x1", "Lights up", _named("group_in"))], **EXTERIOR).status_code == 200
    assert c.get("/api/settings", params=EXTERIOR).json()["rules"][0]["conditions"][0]["condition_id"] == "group_in"
    assert c.get("/api/settings").json()["rules"] == []


def test_a_look_and_a_music_choice_naming_a_missing_condition_are_refused(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    _save(c, [GROUP])
    r = c.put("/api/chapters/c1", json=_chapter("c1", "Evening", [_look("default", "Default"), _look("group", "Group", _named("nothing"))]))
    assert r.status_code == 400 and _detail(r) == 'look "Group" of chapter "Evening" uses a condition that does not exist: nothing'
    r = c.put("/api/chapters/c1", json=_chapter("c1", "Evening", [_look("default", "Default")], [_choice("xmas", "Christmas", _named("nothing"))]))
    assert r.status_code == 400 and _detail(r) == 'music choice "Christmas" of chapter "Evening" uses a condition that does not exist: nothing'
    assert store.get("chapter", "c1") is None
    looks = [_look("default", "Default"), _look("group", "Group", _named("group_in"))]
    ok = _chapter("c1", "Evening", looks, [_choice("xmas", "Christmas", _named("group_in"))])
    assert c.put("/api/chapters/c1", json=ok).status_code == 200


def _inline_template(looks: list[dict]) -> dict:
    ch = {**_chapter("am", "Daytime", looks), "start": {"kind": "clock", "time": "08:00"}}
    return {"id": "t1", "name": "Quiet day", "chapters": [ch]}


def test_a_templates_and_a_days_own_chapter_are_checked_too(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    r = c.put("/api/templates/t1", json=_inline_template([_look("default", "Default", _named("nothing"))]))
    assert r.status_code == 400 and _detail(r) == 'look "Default" of chapter "Daytime" uses a condition that does not exist: nothing'
    assert store.get("template", "t1") is None
    day = (site.main.now().date() + timedelta(days=3)).isoformat()
    plan = {"date": day, "chapters": _inline_template([_look("default", "Default", _named("nothing"))])["chapters"]}
    r = c.put(f"/api/plans/{day}", json=plan)
    assert r.status_code == 400 and "uses a condition that does not exist: nothing" in _detail(r)
    plan["chapters"] = []
    plan["extra_chapters"] = _inline_template([_look("default", "Default", _named("nothing"))])["chapters"]
    assert c.put(f"/api/plans/{day}", json=plan).status_code == 400
    _save(c, [GROUP])
    plan["extra_chapters"] = _inline_template([_look("default", "Default", _named("group_in"))])["chapters"]
    assert c.put(f"/api/plans/{day}", json=plan).status_code == 200


def test_a_stored_reference_to_a_removed_condition_still_loads_and_saves(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    # what a removal left behind (or a hand edit): a rule, a look and a music choice naming a condition that is not there
    settings = store.get("settings", "main")
    settings["rules"] = [_rule("r1", "Group day", _named("gone"))]
    store.put("settings", "main", settings)
    chapter = _chapter("c1", "Evening", [_look("default", "Default", _named("gone"))], [_choice("xmas", "Christmas", _named("gone"))])
    store.put("chapter", "c1", chapter)
    assert c.get("/api/settings").json()["rules"][0]["conditions"][0]["condition_id"] == "gone"
    assert c.get("/api/chapters").json()[0]["variants"][0]["when"]["conditions"][0]["condition_id"] == "gone"
    # saved unchanged, they pass
    assert _save(c).status_code == 200
    assert c.get("/api/settings").json()["rules"][0]["conditions"][0]["condition_id"] == "gone"
    body = c.get("/api/chapters").json()[0]
    assert c.put("/api/chapters/c1", json={**body, "fade_minutes": 5}).status_code == 200
    # a new or changed one does not
    r = _save(c, rules=[_rule("r1", "Group day", _named("gone")), _rule("r2", "Other", _named("gone"))])
    assert r.status_code == 400 and 'rule "Other"' in _detail(r)
    r = _save(c, rules=[_rule("r1", "Group day", _named("also_gone"))])
    assert r.status_code == 400
    body["variants"][0]["when"]["conditions"][0]["condition_id"] = "also_gone"
    assert c.put("/api/chapters/c1", json=body).status_code == 400
    body["variants"][0]["when"]["conditions"][0]["condition_id"] = "gone"
    body["variants"].append(_look("night", "Night", _named("gone")))  # the same missing one in another look is new there
    assert c.put("/api/chapters/c1", json=body).status_code == 400


# ----------------------------------------------------------------------------- a page loaded before the update


def test_a_chapter_save_without_a_looks_conditions_keeps_them(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    _save(c, [GROUP, WEDDING])
    looks = [_look("default", "Default"), _look("group", "Group", _named("group_in")), _look("wed", "Wedding", _named("wedding", negate=True))]
    assert c.put("/api/chapters/c1", json=_chapter("c1", "Evening", looks)).status_code == 200

    def conditions(body_looks):
        r = c.put("/api/chapters/c1", json=_chapter("c1", "Evening", body_looks))
        assert r.status_code == 200, r.text
        return {v["key"]: v["when"]["conditions"] for v in r.json()["variants"]}

    old = [_look(k, k, old_page=True) for k in ("default", "group", "wed")]
    kept = conditions(old)
    assert kept["default"] == [] and kept["group"][0]["condition_id"] == "group_in"
    assert kept["wed"][0]["condition_id"] == "wedding" and kept["wed"][0]["negate"] is True
    assert [v["when"]["conditions"] for v in c.get("/api/chapters").json()[0]["variants"]][1][0]["condition_id"] == "group_in"
    # a look with no `when` at all is the same page
    nowhen = [{k: v for k, v in x.items() if k != "when"} for x in old]
    assert conditions(nowhen)["group"][0]["condition_id"] == "group_in"
    # sent empty, it clears
    assert conditions([_look("default", "Default"), _look("group", "Group"), _look("wed", "Wedding")]) == {"default": [], "group": [], "wed": []}


def test_a_new_look_and_a_look_with_another_key_keep_nothing(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    _save(c, [GROUP])
    c.put("/api/chapters/c1", json=_chapter("c1", "Evening", [_look("default", "Default"), _look("group", "Group", _named("group_in"))]))
    r = c.put("/api/chapters/c1", json=_chapter("c1", "Evening", [_look("default", "Default", old_page=True), _look("grp", "Group", old_page=True)]))
    assert r.status_code == 200
    assert [v["when"]["conditions"] for v in r.json()["variants"]] == [[], []]
    r = c.put("/api/chapters/c2", json=_chapter("c2", "Morning", [_look("group", "Group", old_page=True)]))  # a chapter new to the list
    assert r.json()["variants"][0]["when"]["conditions"] == []


def test_a_template_and_a_day_from_an_old_page_keep_a_looks_conditions(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    _save(c, [GROUP])
    # a template storing its chapter in full, as before chapters were shared
    store.put("template", "t1", _inline_template([_look("default", "Default"), _look("group", "Group", _named("group_in"))]))
    page = c.get("/api/templates").json()
    page = next(t for t in page if t["id"] == "t1")
    for ch in page["chapters"]:
        for v in ch["variants"]:
            v["when"].pop("conditions")  # a page that never knew of them
    assert c.put("/api/templates/t1", json=page).status_code == 200
    saved = next(t for t in c.get("/api/templates").json() if t["id"] == "t1")
    assert saved["chapters"][0]["variants"][1]["when"]["conditions"][0]["condition_id"] == "group_in"
    # and a day that uses a shared chapter must not be refused as stale, nor lose them
    shared = saved["chapters"][0]
    day = (site.main.now().date() + timedelta(days=2)).isoformat()
    plan = {"date": day, "chapters": [{**shared, "id": "d1"}]}
    assert c.put(f"/api/plans/{day}", json=plan).status_code == 200
    placed = c.get(f"/api/plans/{day}").json()["chapters"][0]
    assert placed["ref"]
    old = copy.deepcopy(placed)
    for v in old["variants"]:
        v["when"].pop("conditions")
    assert c.put(f"/api/plans/{day}", json={"date": day, "chapters": [old]}).status_code == 200
    assert c.get(f"/api/plans/{day}").json()["chapters"][0]["variants"][1]["when"]["conditions"][0]["condition_id"] == "group_in"


# ----------------------------------------------------------------------------- in use


def test_a_condition_used_by_a_rule_of_the_main_storyline_cannot_be_removed(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    ruled = [_rule("r1", "Group day", _named("group_in")), _rule("r2", "Group night", _named("group_in", True))]
    _save(c, [GROUP, WEDDING], rules=ruled)
    r = _save(c, [WEDDING])
    assert r.status_code == 409 and _detail(r) == 'condition "Group in" is used by rule(s): Group day, Group night'
    assert [n["id"] for n in _stored_list(c)] == ["group_in", "wedding"]
    assert _save(c, [GROUP], rules=ruled).status_code == 200
    # taking the rules and the condition away in one save is fine
    assert _save(c, [], rules=[]).status_code == 200


def test_a_condition_used_by_a_second_storylines_rule_cannot_be_removed(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    _save(c, [GROUP, WEDDING])
    assert _save(c, rules=[_rule("x1", "Lights up", _named("wedding"))], **EXTERIOR).status_code == 200
    r = _save(c, [GROUP])  # saved through the main storyline: the exterior's rules still count
    assert r.status_code == 409 and _detail(r) == 'condition "Wedding" is used by rule(s): Lights up (Exterior)'
    assert _save(c, [GROUP], **EXTERIOR).status_code == 409  # and through the exterior itself, its own rules still count
    assert _save(c, [GROUP], rules=[], **EXTERIOR).status_code == 200  # dropped in the same save


def test_a_condition_used_by_a_look_or_a_music_choice_cannot_be_removed(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    _save(c, [GROUP, WEDDING])
    c.put("/api/chapters/c1", json=_chapter("c1", "Evening", [_look("default", "Default"), _look("group", "Group", _named("group_in"))]))
    c.put("/api/chapters/c2", json=_chapter("c2", "Morning", [_look("default", "Default")], [_choice("xmas", "Christmas", _named("group_in"))]))
    r = _save(c, [WEDDING])
    assert r.status_code == 409
    assert _detail(r) == 'condition "Group in" is used by look(s): Evening: Group; music: Morning: Christmas'
    c.put("/api/chapters/c1", json=_chapter("c1", "Evening", [_look("default", "Default"), _look("group", "Group")]))
    assert _detail(_save(c, [WEDDING])) == 'condition "Group in" is used by music: Morning: Christmas'
    c.put("/api/chapters/c2", json=_chapter("c2", "Morning", [_look("default", "Default")]))
    assert _save(c, [WEDDING]).status_code == 200


def test_a_condition_used_in_a_second_storylines_chapter_is_named_with_it(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    _save(c, [GROUP])
    r = c.put("/api/chapters/x1", json=_chapter("x1", "Porch", [_look("default", "Default", _named("group_in"))]), params=EXTERIOR)
    assert r.status_code == 200
    r = _save(c, [])
    assert r.status_code == 409 and _detail(r) == 'condition "Group in" is used by look(s): Porch: Default (Exterior)'


def test_a_condition_used_in_a_templates_or_days_own_chapter_cannot_be_removed(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    _save(c, [GROUP, WEDDING])
    store.put("template", "t1", _inline_template([_look("default", "Default", _named("group_in"))]))
    r = _save(c, [WEDDING])
    assert r.status_code == 409 and _detail(r) == 'condition "Group in" is used by look(s): Daytime: Default in template Quiet day'
    store.delete("template", "t1")
    day = (site.main.now().date() + timedelta(days=4)).isoformat()
    store.put("plan", day, {"date": day, "chapters": _inline_template([_look("default", "Default", _named("group_in"))])["chapters"]})
    assert _detail(_save(c, [WEDDING])) == f'condition "Group in" is used by look(s): Daytime: Default on {day}'
    extra = _inline_template([_look("default", "Default", _named("group_in"))])["chapters"]
    store.put("plan", day, {"date": day, "chapters": [], "extra_chapters": extra})
    assert _save(c, [WEDDING]).status_code == 409
    store.delete("plan", day)
    assert _save(c, [WEDDING]).status_code == 200


def test_a_second_storylines_template_chapter_counts(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    _save(c, [GROUP])
    store.put("template", "xt", {**_inline_template([_look("default", "Default", _named("group_in"))]), "id": "xt", "storyline_id": "exterior"})
    r = _save(c, [])
    assert r.status_code == 409 and "Daytime: Default in template Quiet day (Exterior)" in _detail(r)


def test_removing_a_calendar_a_condition_reads_is_refused(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    read = {**GROUP, "conditions": [{"kind": "calendar", "calendars": ["calendar.house"], "terms": ["group"]}]}
    anyone = {**WEDDING, "id": "any", "name": "Anything", "by_hand": False, "conditions": [{"kind": "calendar"}]}
    assert _save(c, [read, anyone], calendars=["calendar.house", "calendar.team"]).status_code == 200
    r = _save(c, calendars=["calendar.team"])
    assert r.status_code == 409 and _detail(r) == 'calendar "calendar.house" is read by condition(s): Group in'
    assert len(c.get("/api/settings").json()["calendars"]) == 2
    assert _save(c, calendars=["calendar.house"]).status_code == 200  # "Anything" reads all of them: it does not block
    assert _save(c, [anyone], calendars=[]).status_code == 200  # the reader is dropped in the same save


# ----------------------------------------------------------------------------- nothing is judged yet


def test_a_named_condition_cannot_be_judged_yet():
    from datetime import date

    for negate in (False, True):
        cond = RuleCondition(kind="named", condition_id="group_in", negate=negate)
        assert eval_condition(cond, DayFacts(date(2026, 6, 1), [], lambda ref: "on", lambda ref: 1.0))[0] is None
        assert eval_condition(cond, DayFacts(date(2026, 6, 1), None))[0] is None
