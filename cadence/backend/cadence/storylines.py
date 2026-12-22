"""A per-storyline view of the document store.

Each storyline (a building's day of chapters) gets a ``StorylineStore`` that shows only its own
documents. For ``main`` the view is the plain store's documents under the same keys, with no ``storyline_id`` added.

Every view, ``main``'s included, also joins shared chapters into templates and plans when they are read, and strips
them out when they are written (``chapters.py``): a reader sees whole chapters, the store holds only the places.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from .chapters import KIND_CHAPTER, has_refs, join, strip
from .models import STORYLINE_FIELDS, ChapterDef, Storyline
from .store import Store

MAIN = "main"
KIND_STORYLINE = "storyline"

_TAGGED = {"scene", "template", "lamp_group", "lamp_scene", KIND_CHAPTER}  # documents carrying a storyline_id
_KEYED = {"plan", "runtime"}  # documents kept under a kind of their own per storyline
_JOINED = {"template", "plan"}  # documents whose chapters may use shared chapters


class StorylineConflict(Exception):
    """An id is already held by another storyline's document."""

    def __init__(self, kind: str, id_: str, owner: str) -> None:
        super().__init__(f"{kind} {id_!r} belongs to storyline {owner!r}")
        self.kind = kind
        self.id = id_
        self.owner = owner


def _owner(doc: dict) -> str:
    return doc.get("storyline_id") or MAIN


class StorylineStore:
    """The ``Store`` methods, seen from one storyline."""

    def __init__(self, base: Store, storyline: str) -> None:
        self.base = base
        self.storyline = storyline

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

    def put(self, kind: str, id_: str, body: dict) -> None:
        if kind == "settings" and id_ == "main" and self.storyline != MAIN:
            self._put_settings(body)
            return
        if kind in _JOINED:
            body = strip(body)  # a place that uses a shared chapter is stored as the place alone
        if kind in _TAGGED:
            existing = self.base.get(kind, id_)
            if existing is not None and not self._mine(existing):
                raise StorylineConflict(kind, id_, _owner(existing))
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
        if kind in _TAGGED:
            existing = self.base.get(kind, id_)
            if existing is not None and not self._mine(existing):
                return False
        return self.base.delete(self._kind(kind), id_)

    # ------------------------------------------------------------------ log
    def log(self, level: str, kind: str, message: str, detail: Any = None) -> dict:
        if self.storyline == MAIN:
            return self.base.log(level, kind, message, detail)
        return self.base.log(level, kind, message, detail, storyline=self.storyline)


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


def storyline_ids(base: Store) -> list[str]:
    """``main`` first, then the valid stored storylines by (order, id): each once, and only a document stored under its
    own id."""
    found, _ = _read_storylines(base)
    found.sort(key=lambda s: (s.order, s.id))
    return [MAIN] + [s.id for s in found]


def unused_storyline_documents(base: Store) -> dict[str, str]:
    """Each storyline document that is not run, by the key it is stored under, with why in a few words."""
    return _read_storylines(base)[1]
