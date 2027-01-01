"""What a change made by hand does is each chapter's choice: the setting and where it lives."""

from __future__ import annotations

import pytest

from cadence.chapters import PLACE_FIELDS, SHARED_FIELDS, promote
from cadence.models import Chapter, ChapterDef, Template, Variant, hand_mode
from cadence.storylines import scoped

LOOK = {"key": "default", "label": "Default", "when": {}, "scene_ids": ["day_sunny"], "note": ""}


def _def(id_: str = "c1", name: str = "Morning", **kw) -> dict:
    return ChapterDef(id=id_, name=name, variants=[Variant(**LOOK)], **kw).model_dump()


def _inline(id_: str, name: str, **kw) -> dict:
    return {"id": id_, "name": name, "start": {"kind": "clock", "time": "08:00"}, "variants": [LOOK], **kw}


def test_a_chapter_carries_the_choice(store):
    view = scoped(store)
    view.put("chapter", "c1", _def(on_hand_change="put_back"))
    place = {"id": "a", "ref": "c1", "enabled": True, "start": {"kind": "clock", "time": "08:00"}, "hold": None, "end": None}
    place["music_now"] = False
    view.put("template", "t1", {"id": "t1", "name": "Day", "chapters": [place]})
    assert "on_hand_change" in SHARED_FIELDS and "on_hand_change" not in PLACE_FIELDS
    assert set(store.get("template", "t1")["chapters"][0]) == set(PLACE_FIELDS)
    assert Template(**view.get("template", "t1")).chapters[0].on_hand_change == "put_back"


@pytest.mark.parametrize("value", ["hold", "carry_on", "put_back"])
def test_hand_mode_is_the_chapters(value):
    assert hand_mode(Chapter(id="a", on_hand_change=value)) == value
    assert hand_mode(None) == "hold"


def test_promote_treats_a_missing_choice_as_hold(store):
    view = scoped(store)
    view.put("chapter", "c1", _def())
    stored = view.get("chapter", "c1")
    stored.pop("on_hand_change", None)  # stored before the field existed
    view.put("chapter", "c1", stored)
    doc = {"id": "t1", "name": "Day", "chapters": [_inline("am", "Morning")]}
    promote(view, doc, "Day")
    assert doc["chapters"][0]["ref"] == "c1"
    doc2 = {"id": "t2", "name": "Two", "chapters": [_inline("am", "Morning", on_hand_change="hold")]}
    promote(view, doc2, "Two")
    assert doc2["chapters"][0]["ref"] == "c1"
    assert len(view.list("chapter")) == 1
