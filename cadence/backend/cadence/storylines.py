"""A per-storyline view of the document store.

Each storyline (a building's day of chapters) gets a ``StorylineStore`` that shows only its own
documents. For ``main`` the view is the plain store's documents under the same keys, with no ``storyline_id`` added.

Every view, ``main``'s included, also joins shared chapters into templates and plans when they are read, and strips
them out when they are written (``chapters.py``): a reader sees whole chapters, the store holds only the places.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Any

from pydantic import ValidationError

from .chapters import KIND_CHAPTER, has_refs, join, strip
from .models import STORYLINE_FIELDS, ChapterDef, Settings, Storyline
from .store import Store

MAIN = "main"
KIND_STORYLINE = "storyline"
_ID_MAX = 32  # the longest id `models.STORYLINE_ID` takes

_TAGGED = {"scene", "template", "lamp_group", "lamp_scene", KIND_CHAPTER}  # documents carrying a storyline_id
_KEYED = {"plan", "runtime"}  # documents kept under a kind of their own per storyline
_JOINED = {"template", "plan"}  # documents whose chapters may use shared chapters


class StorylineConflict(Exception):
    """An id is already held by another storyline's document: `owner`, called `owner_name`."""

    def __init__(self, kind: str, id_: str, owner: str, owner_name: str) -> None:
        super().__init__(f"{kind} {id_!r} belongs to storyline {owner!r}")
        self.kind = kind
        self.id = id_
        self.owner = owner
        self.owner_name = owner_name


def _owner(doc: dict) -> str:
    return doc.get("storyline_id") or MAIN


class StorylineStore:
    """The ``Store`` methods, seen from one storyline."""

    def __init__(self, base: Store, storyline: str) -> None:
        self.base = base
        self.storyline = storyline
        self._closed = False

    def close(self) -> None:
        """The storyline was removed: from here on this view writes nothing and says nothing, whatever still holds it. A
        `put`, a `delete` or a `log` is passed over without an error. (The store itself stays open: it is the site's.)"""
        self._closed = True

    def __getattr__(self, name: str) -> Any:
        if name == "keyed":  # documents with their keys are read by `storylines.py` from the plain store, unfiltered
            raise AttributeError(name)
        return getattr(self.base, name)

    # ------------------------------------------------------------------ helpers
    def _kind(self, kind: str) -> str:
        if kind in _KEYED and self.storyline != MAIN:
            return f"{kind}:{self.storyline}"
        return kind

    def _mine(self, doc: dict) -> bool:
        return _owner(doc) == self.storyline

    def _joined(self, docs: list[dict]) -> list[dict]:
        """Templates or plans with their shared chapters filled in. The chapters are read only when one is used."""
        if not any(has_refs(d) for d in docs):
            return docs
        defs = self.chapter_defs()
        return [join(d, defs) if has_refs(d) else d for d in docs]

    def chapter_defs(self) -> dict[str, dict]:
        """This storyline's shared chapters by id, as ``chapters.join`` takes them. A stored chapter that does not read
        as a ``ChapterDef`` is left out, so a place that uses it reads as a missing chapter rather than making every
        template that uses it fail to load."""
        defs: dict[str, dict] = {}
        for d in self.list(KIND_CHAPTER):
            try:
                defs[ChapterDef(**d).id] = d
            except (ValidationError, TypeError):
                continue
        return defs

    def _own_settings(self) -> dict:
        doc = self.base.get(KIND_STORYLINE, self.storyline)
        return dict(doc.get("settings") or {}) if doc else {}

    # ------------------------------------------------------------------ documents
    def get(self, kind: str, id_: str) -> dict | None:
        if kind == "settings" and id_ == "main" and self.storyline != MAIN:
            shared = self.base.get("settings", "main")
            own = self._own_settings()
            if shared is None and not own:
                return None
            merged = {k: v for k, v in (shared or {}).items() if k not in STORYLINE_FIELDS}
            merged.update(own)
            return merged
        doc = self.base.get(self._kind(kind), id_)
        if doc is not None and kind in _TAGGED and not self._mine(doc):
            return None
        if doc is not None and kind in _JOINED:
            return self._joined([doc])[0]
        return doc

    def list(self, kind: str) -> list[dict]:
        docs = self.base.list(self._kind(kind))
        docs = [d for d in docs if self._mine(d)] if kind in _TAGGED else docs
        return self._joined(docs) if kind in _JOINED else docs

    def list_range(self, kind: str, lo: str, hi: str) -> list[dict]:
        docs = self.base.list_range(self._kind(kind), lo, hi)
        docs = [d for d in docs if self._mine(d)] if kind in _TAGGED else docs
        return self._joined(docs) if kind in _JOINED else docs

    def stored_plans(self) -> list[tuple[str, dict]]:
        """This storyline's planned days as they are stored, each with its key (the date it is for): shared chapters not filled in."""
        return self.base.keyed(self._kind("plan"))

    def put(self, kind: str, id_: str, body: dict) -> None:
        if self._closed:
            return
        if kind == "settings" and id_ == "main" and self.storyline != MAIN:
            self._put_settings(body)
            return
        if kind in _JOINED:
            body = strip(body)  # a place that uses a shared chapter is stored as the place alone
        if kind in _TAGGED:
            existing = self.base.get(kind, id_)
            if existing is not None and not self._mine(existing):
                owner = _owner(existing)
                raise StorylineConflict(kind, id_, owner, storyline_title(self.base, owner))
            if self.storyline != MAIN:
                body = {**body, "storyline_id": self.storyline}
        self.base.put(self._kind(kind), id_, body)

    def _put_settings(self, body: dict) -> None:
        own = {k: v for k, v in body.items() if k in STORYLINE_FIELDS}
        site = {k: v for k, v in body.items() if k not in STORYLINE_FIELDS}
        stored = self.base.get("settings", "main") or {}
        keep = {k: v for k, v in stored.items() if k in STORYLINE_FIELDS}
        self.base.put("settings", "main", {**site, **keep})
        doc = self.base.get(KIND_STORYLINE, self.storyline) or {"id": self.storyline, "name": self.storyline}
        doc.setdefault("name", self.storyline)
        doc["settings"] = own
        self.base.put(KIND_STORYLINE, self.storyline, doc)

    def delete(self, kind: str, id_: str) -> bool:
        if self._closed:
            return False
        if kind in _TAGGED:
            existing = self.base.get(kind, id_)
            if existing is not None and not self._mine(existing):
                return False
        return self.base.delete(self._kind(kind), id_)

    # ------------------------------------------------------------------ log
    def log(self, level: str, kind: str, message: str, detail: Any = None) -> dict:
        if self._closed:
            return {}
        if self.storyline == MAIN:
            return self.base.log(level, kind, message, detail)
        return self.base.log(level, kind, message, detail, storyline=self.storyline)


# ----------------------------------------------------------------------------- the site's own documents

KIND_BY_HAND = "by_hand"  # the named conditions switched by hand, one document for the site (id `main`)
BY_HAND_KEPT_DAYS = 7  # a switch for a date further back than this is refused, and dropped at the next write


class SwitchedByHand:
    """The site's named conditions switched on or off by hand, by date: `{date: {condition id: True | False}}`, one
    document in the site's own store, outside every storyline's view (as the away periods are). An entry put back to "from
    its own rules" is removed, and a date with nothing left with it.

    The site keeps one and gives it to every storyline's engine, as it gives them one lock: a change made through one is
    seen by all on their next tick, with no store read. It is read from the store the first time it is asked for, and kept
    in memory; it is written whole on each change, when dates more than `BY_HAND_KEPT_DAYS` before today and conditions
    that no longer exist are dropped. `say` writes Activity's line in the site's main log; `heard` are called after each
    change (each engine works out its coming days again)."""

    def __init__(self, store: Store, say: Callable[..., Any]) -> None:
        self._store = store
        self.say = say
        self.heard: list[Callable[[], Any]] = []
        self._doc: dict[str, dict[str, bool]] | None = None

    def _read(self) -> dict[str, dict[str, bool]]:
        if self._doc is None:
            raw = self._store.get(KIND_BY_HAND, "main") or {}
            self._doc = {
                d: {k: v for k, v in ids.items() if isinstance(v, bool)}
                for d, ids in (raw.items() if isinstance(raw, dict) else [])
                if isinstance(d, str) and isinstance(ids, dict)
            }
        return self._doc

    def on(self, day: str) -> dict[str, bool]:
        """What is switched by hand for `day` (YYYY-MM-DD), removed conditions included: the caller leaves those out."""
        return dict(self._read().get(day, {}))

    def between(self, first: str, last: str) -> dict[str, dict[str, bool]]:
        """The switches of the dates from `first` to `last`, both included, by date."""
        return {d: dict(ids) for d, ids in sorted(self._read().items()) if first <= d <= last and ids}

    def switch(self, day: str, condition_id: str, value: bool | None, *, oldest: str, known: set[str]) -> bool:
        """Switch `condition_id` on (True) or off (False) for `day`, or put it back to its own rules (None). Returns
        whether that changed anything; only then is the document written, without the dates before `oldest` and the
        conditions not in `known`."""
        doc = self._read()
        if doc.get(day, {}).get(condition_id) == value:
            return False
        kept = {d: {k: v for k, v in ids.items() if k in known} for d, ids in doc.items() if d >= oldest}
        ids = kept.setdefault(day, {})
        if value is None:
            ids.pop(condition_id, None)
        else:
            ids[condition_id] = value
        new = {d: ids for d, ids in kept.items() if ids}
        self._store.put(KIND_BY_HAND, "main", new)
        self._doc = new
        for heard in list(self.heard):
            heard()
        return True


def storyline_title(base: Store, sid: str) -> str:
    """What a storyline is called, by its id: the site's name for ``main``, the id for one with no document."""
    if sid == MAIN:
        return (base.get("settings", "main") or {}).get("site_name", Settings().site_name)
    return (base.get(KIND_STORYLINE, sid) or {}).get("name") or sid


def scoped(store: Store | StorylineStore, storyline: str = MAIN) -> StorylineStore:
    """The view of ``store`` for one storyline (``store`` itself if it already is that view)."""
    if isinstance(store, StorylineStore):
        if store.storyline == storyline:
            return store
        store = store.base
    return StorylineStore(store, storyline)


def _why_invalid(exc: ValidationError) -> str:
    """A pydantic error said in a few plain words, on one line."""
    said: list[str] = []
    for err in exc.errors():
        field = ".".join(str(part) for part in err["loc"]) or "document"
        if err["type"] == "missing":
            said.append(f"it has no {field}")
        elif field == "id" and err["type"] == "string_pattern_mismatch":
            said.append("its id must be 1 to 32 lower-case letters, digits or underscores")
        else:
            said.append(f"its {field} is not valid ({err['msg']})")
    return "; ".join(said)


def _read_storylines(base: Store) -> tuple[list[Storyline], dict[str, str]]:
    """The stored storylines that are used, and every other storyline document's key with why it is not."""
    used: list[Storyline] = []
    unused: dict[str, str] = {}
    for key, doc in base.keyed(KIND_STORYLINE):
        try:
            s = Storyline(**doc)
        except ValidationError as exc:
            unused[key] = _why_invalid(exc)
            continue
        except TypeError:
            unused[key] = "it is not a JSON object"
            continue
        if s.id == MAIN:
            unused[key] = "'main' is the site's own storyline and is not set up by a document"
        elif s.id != key:
            unused[key] = f"its id is {s.id!r} but it is stored under {key!r}"
        else:
            used.append(s)
    return used, unused


def stored_storylines(base: Store) -> list[Storyline]:
    """The valid stored storylines by (order, id): each once, and only a document stored under its own id. ``main`` is not
    among them: it has no document."""
    found, _ = _read_storylines(base)
    return sorted(found, key=lambda s: (s.order, s.id))


def storyline_ids(base: Store) -> list[str]:
    """``main`` first, then the valid stored storylines by (order, id)."""
    return [MAIN] + [s.id for s in stored_storylines(base)]


def unused_storyline_documents(base: Store) -> dict[str, str]:
    """Each storyline document that is not run, by the key it is stored under, with why in a few words."""
    return _read_storylines(base)[1]


def ids_in_use(base: Store) -> set[str]:
    """The storyline ids a new one cannot have: each that a storyline document is kept under, whether or not it is run, and
    each that any other document still says it is of (its `storyline_id`, or its kind's `:<id>`)."""
    used: set[str] = set()
    for kind in base.kinds():
        used.add(kind.partition(":")[2])
        for key, doc in base.keyed(kind):
            if kind == KIND_STORYLINE:
                used.add(key)
            elif isinstance(doc, dict):
                used.add(str(doc.get("storyline_id") or ""))
    return used - {""}


def new_storyline_id(name: str, taken: Iterable[str]) -> str:
    """The id a new storyline gets from its name: its letters a to z and digits, in lower case, with an underscore for
    whatever stands between them, at most 32 long (a name with none of them gives ``storyline``). Never ``main`` nor one of
    `taken`: one in use gets ``_2``, ``_3``, and so on."""
    base = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:_ID_MAX].rstrip("_") or "storyline"
    used = {MAIN, *taken}
    sid, n = base, 1
    while sid in used:
        n += 1
        tail = f"_{n}"
        sid = base[: _ID_MAX - len(tail)].rstrip("_") + tail
    return sid


def forget_storyline(base: Store, sid: str) -> None:
    """Delete a storyline and every document of its own, together or not at all. The site's documents, another storyline's
    and the activity log are left."""
    base.forget_storyline(sid, _TAGGED, _KEYED)
