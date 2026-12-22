"""Where a change to the lights came from: a wall control, or something done through Home Assistant.

`HandWatch` keeps the last seconds of what Home Assistant did (the service calls it heard on the bus, automations and
scripts starting, lights changing, and which calls were Cadence's own) and, asked about a change, judges where it came
from. It knows nothing of Home Assistant, the store or the engine: the engine feeds it, and hands it what it needs to
look things up (which entities are the Lutron system's, what a call's target holds, a user's name). Time is the clock
it is given.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Literal

# How long calls, starts and light changes are kept: longer than the longest wait to put the lights back (the engine's
# STILL_MAX_S, 60) plus SETTLE_S and BEFORE_S, so a change made at its start is still known when it ends (a test holds
# the engine to it).
KEEP_S = 90
BEFORE_S = 5  # a call this long before the change can be its cause
AROUND_S = 3  # a light that changed this long before the LED change, or within SETTLE_S after, is part of it
SETTLE_S = 2  # the engine waits this long before judging
BLIND_S = 10  # after a start or a reconnect Cadence cannot tell
FADE_AFTER_S = 5  # a Lutron fade's lights count as under it this long after it ended or was stopped

MAX_KEPT = 5000  # of each kind, however busy Home Assistant is inside KEEP_S

HAND_EVENTS = ("call_service", "automation_triggered", "script_started")  # the bus events the watch is fed
# Calls in these can change a light. A call in the Lutron Scene Fade integration's names its scene in its data, not as a
# target: any that is not Cadence's own (a look applied, a fade's step) reaches the change.
REACH_DOMAINS = frozenset({"light", "scene", "switch", "button", "homeassistant", "lutron_scene_fade"})
# A call with no target at all reaches every light: any in `light`, and these services of `homeassistant`.
EVERY_LIGHT_SERVICES = frozenset({"turn_on", "turn_off", "toggle"})
READ_ONLY = frozenset({("lutron_scene_fade", "get_scene")})  # asks, changes nothing (every engine asks on every apply)
TARGET_KEYS = ("entity_id", "area_id", "device_id", "label_id")
FADE_STEP_SERVICES = frozenset({"turn_on", "turn_off"})  # how the Lutron Scene Fade integration steps a light or a load
FADE_STEP_DOMAINS = frozenset({"light", "switch"})  # dimmed lights, and switched loads
_UNREAD = (None, "unknown", "unavailable")

Source = Literal["wall", "user", "automation", "script", "home_assistant"]


@dataclass
class HandChange:
    lights: list[tuple[str, str]]  # (entity_id, "off" | "on" | "changed"), in the order they changed
    scene: str | None  # another scene that was pressed, when that is what happened
    source: Source
    by: str | None  # the person's, automation's or script's name
    known: bool  # False: Cadence could not tell, and source is "home_assistant"

    @property
    def through_ha(self) -> bool:
        return self.source != "wall"

    def _from(self, wall: str) -> str:
        if self.source == "wall":
            return wall
        if self.source == "user":
            return f"by {self.by} from Home Assistant" if self.by else "from Home Assistant"
        if self.source == "automation":
            return f"by the automation {self.by}" if self.by else "by an automation"
        if self.source == "script":
            return f"by the script {self.by}" if self.by else "by a script"
        return "from the Cadence app" if self.by == "Cadence" else "from Home Assistant"

    def words(self, name_of: Callable[[str], str], lamps: Iterable[str] = ()) -> str:
        """The change in plain words: the lights by their names, how they changed, and where from. Of a change with no
        Home Assistant call behind it, `lamps` (lights with a switch, remote or app of their own) read "by hand" and the
        rest "at a wall control": "Hall Pots switched off at a wall control and Desk Lamp switched off by hand"."""
        if self.lights:
            own = set(lamps) if self.source == "wall" else set()
            parts = [[(e, k) for e, k in self.lights if e not in own], [(e, k) for e, k in self.lights if e in own]]
            said = {0: "at a wall control", 1: "by hand"}
            order = sorted((i for i in (0, 1) if parts[i]), key=lambda i: self.lights.index(parts[i][0]))
            return " and ".join(self._lights_words(parts[i], name_of, said[i]) for i in order)
        if self.scene:
            return f"The scene {name_of(self.scene)} was pressed {self._from('at a wall keypad')}"
        return look_changed([])

    def _lights_words(self, lights: list[tuple[str, str]], name_of: Callable[[str], str], wall: str) -> str:
        names = [name_of(e) for e, _ in lights]
        kinds = {k for _, k in lights}
        verb = f"switched {kinds.pop()}" if kinds in ({"off"}, {"on"}) else "changed"
        return f"{_joined(names)} {verb} {self._from(wall)}"


def look_changed(scenes: list[str]) -> str:
    """The words for a change whose lights are not known: the look's scenes by name, when it has any."""
    return f"The lights of {_joined(scenes)} were changed by hand" if scenes else "The lights were changed by hand"


def _joined(names: list[str]) -> str:
    if len(names) > 3:
        return f"{names[0]}, {names[1]} and {len(names) - 2} more"
    if len(names) > 1:
        return f"{', '.join(names[:-1])} and {names[-1]}"
    return names[0]


@dataclass
class _Call:
    at: float
    domain: str
    service: str
    target: dict  # only the target keys the call named, as Home Assistant gave them
    id: str | None
    parent_id: str | None
    user_id: str | None


@dataclass
class _Start:
    at: float
    kind: Literal["automation", "script"]
    name: str | None
    id: str | None


@dataclass
class _Change:
    at: float
    entity_id: str
    old: str
    new: str
    context_id: str | None


# The context ids of the calls Cadence made, shared by every watch in the process (each storyline's engine has its own
# watch, and one storyline's sends are not someone else's to another): context id -> (when, deliberate, a fade's step).
# Kept, like the rest, for KEEP_S by the clock of the watch that drops old things.
_OWN: dict[str, tuple[float, bool, bool]] = {}  # context id -> (when, deliberate, a fade's step)


def forget_own() -> None:
    """Forget every call noted as Cadence's own (tests start afresh)."""
    _OWN.clear()


def _note_own(context_id: str, at: float, deliberate: bool, step: bool = False) -> None:
    _OWN.pop(context_id, None)
    _OWN[context_id] = (at, deliberate, step)
    while len(_OWN) > MAX_KEPT:
        del _OWN[next(iter(_OWN))]


def _context(event_or_state: dict | None) -> dict:
    ctx = (event_or_state or {}).get("context")
    return ctx if isinstance(ctx, dict) else {}


class HandWatch:
    """The last KEEP_S seconds of Home Assistant's calls, starts and light changes, and the judge of a change."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self.clock = clock
        self._connected_at: float | None = None
        self._calls: deque[_Call] = deque(maxlen=MAX_KEPT)
        self._starts: deque[_Start] = deque(maxlen=MAX_KEPT)
        self._changes: deque[_Change] = deque(maxlen=MAX_KEPT)
        self._fading: dict[str, float | None] = {}  # light under a Lutron fade Cadence started -> until (None: running)
        self._switches: frozenset[str] = frozenset()  # the switched loads of the look that is on, noted like lights

    # ------------------------------------------------------------------ fed
    def connected(self) -> None:
        """A start or a reconnect: what Home Assistant did just before is not known."""
        self._connected_at = self.clock()

    def note_own(self, context_id: str | None, deliberate: bool) -> None:
        """A call Cadence made: a look (not deliberate) or someone's press in the app (deliberate)."""
        now = self._drop_old()
        if context_id:
            _note_own(context_id, now, deliberate)

    def fading(self, lights: Iterable[str]) -> None:
        """The lights under the Lutron Scene Fade jobs Cadence started, until told otherwise (each call replaces the
        last; a light no longer told counts for `FADE_AFTER_S` more, unless `let_go` said it was let go of). The
        integration steps each with `light.turn_on` or `turn_off` (a switched load with `switch.`) in a context of the
        job's own, with no user and no parent: such a call, on these lights only, is Cadence's own (`_fade_step`), and so
        is every other in that context. A step heard just before is noted now."""
        now = self._drop_old()
        new = set(lights)
        for e, until in list(self._fading.items()):
            if e not in new and until is None:
                self._fading[e] = now + FADE_AFTER_S
        for e in new:
            self._fading[e] = None
        for c in self._calls:
            if c.at >= now - BEFORE_S and self._fade_step(c, now):
                _note_own(c.id, now, False, step=True)  # type: ignore[arg-type]

    def let_go(self, entity_id: str) -> None:
        """A light a job let go of while it runs (the integration released it): out of the fade at once, with none of the
        `FADE_AFTER_S` a job's end leaves. A step of the job already on its way carries the job's context, noted as
        Cadence's own from its earlier steps. Tell `fading` afterwards: a light another job still steps stays under it."""
        self._fading.pop(entity_id, None)

    def note_call(self, event: dict) -> None:
        """A `call_service` event: `data` is {domain, service, service_data} with the target merged into the data."""
        now = self._drop_old()
        data = event.get("data") or {}
        sdata = data.get("service_data") or {}
        target = {k: sdata[k] for k in TARGET_KEYS if isinstance(sdata, dict) and sdata.get(k)}
        ctx = _context(event)
        c = _Call(now, str(data.get("domain") or ""), str(data.get("service") or ""), target, ctx.get("id"), ctx.get("parent_id"), ctx.get("user_id"))
        self._calls.append(c)
        if self._fade_step(c, now):
            _note_own(c.id, now, False, step=True)  # type: ignore[arg-type]

    def _fade_step(self, c: _Call, now: float) -> bool:
        """Whether `c` is a step of a Lutron fade Cadence started: `light.turn_on` or `turn_off` (`switch.` for a switched
        load), by no user, with no parent, not an automation's or a script's, naming only lights under such a fade."""
        if not c.id or c.user_id or c.parent_id or c.domain not in FADE_STEP_DOMAINS or c.service not in FADE_STEP_SERVICES:
            return False
        if set(c.target) != {"entity_id"} or any(s.id == c.id for s in self._starts):
            return False
        named = c.target["entity_id"]
        named = [named] if isinstance(named, str) else named
        return bool(named) and all(isinstance(e, str) and self._under_fade(e, now) for e in named)

    def _under_fade(self, entity_id: str, now: float) -> bool:
        if entity_id not in self._fading:
            return False
        until = self._fading[entity_id]
        return until is None or now <= until

    def note_started(self, event: dict) -> None:
        """`automation_triggered` or `script_started`: `data` is {name, entity_id}."""
        now = self._drop_old()
        data = event.get("data") or {}
        kind: Literal["automation", "script"] = "automation" if event.get("event_type") == "automation_triggered" else "script"
        self._starts.append(_Start(now, kind, data.get("name") or data.get("entity_id"), _context(event).get("id")))

    def watch(self, entities: Iterable[str]) -> None:
        """The lights of the look that is on: its `switch.` entities (a keypad scene can set switched loads) are noted
        from now on like lights. Each call replaces the last."""
        self._switches = frozenset(e for e in entities if e.startswith("switch."))

    def note_state(self, entity_id: str, old: dict | None, new: dict | None) -> None:
        """A light's state change, or a watched switch's. Kept when it went on or off, or its level moved while on; not
        when it went to or came back from being unreachable."""
        if entity_id.startswith("switch.") and entity_id not in self._switches:
            return
        now = self._drop_old()
        was, is_ = (old or {}).get("state"), (new or {}).get("state")
        if was in _UNREAD or is_ in _UNREAD:
            return
        if was == is_ and not (is_ == "on" and _level(old) != _level(new)):
            return
        self._changes.append(_Change(now, entity_id, str(was), str(is_), _context(new).get("id")))

    def _drop_old(self) -> float:
        now = self.clock()
        edge = now - KEEP_S
        for kept in (self._calls, self._starts, self._changes):
            while kept and kept[0].at < edge:
                kept.popleft()
        while _OWN:
            first = next(iter(_OWN))
            if _OWN[first][0] >= edge:
                break
            del _OWN[first]
        for e, until in list(self._fading.items()):
            if until is not None and until < now:
                del self._fading[e]
        return now

    @staticmethod
    def _own_of(context_id: str | None, parent_id: str | None = None) -> tuple[float, bool, bool] | None:
        """Whether a call (or a change) in this context was Cadence's own: its own id, or its parent's (a call made in
        answer to one of Cadence's own)."""
        return (_OWN.get(context_id) if context_id else None) or (_OWN.get(parent_id) if parent_id else None)

    # ------------------------------------------------------------------ asked
    def last_change(self, lights: Iterable[str]) -> float | None:
        """When any of `lights` last changed, among what is kept; not counting the steps of a Lutron fade Cadence
        started, which carry the fade's context."""
        wanted = set(lights)
        return max((c.at for c in self._changes if c.entity_id in wanted and not self._a_fade_step(c)), default=None)

    def own_change(self, entity_id: str, at: float) -> bool:
        """Whether the latest change of `entity_id` kept up to `at` (and no more than `AROUND_S` before it) carries the
        context of one of Cadence's own calls that was not deliberate (a look's send, a fade's step): a late report of
        Cadence's own, nobody's doing."""
        for c in reversed(self._changes):
            if c.entity_id == entity_id and c.at <= at:
                own = self._own_of(c.context_id) if at - c.at <= AROUND_S else None
                return own is not None and not own[1]
        return False

    def _a_fade_step(self, c: _Change) -> bool:
        own = self._own_of(c.context_id)
        return own is not None and own[2]

    def judge(
        self,
        lights: Iterable[str] | None,
        at: float,
        *,
        pressed: str | None,
        lutron: Callable[[str], bool],
        expand: Callable[[dict], set[str]],
        user_name: Callable[[str], str | None],
    ) -> HandChange:
        """Where a change seen at `at` came from. `lights` are the look's lights (None: not known), `pressed` another
        scene whose keypad lit."""
        unknown = HandChange(lights=[], scene=None, source="home_assistant", by=None, known=False)
        look = list(lights or [])
        if (self._connected_at is not None and at - self._connected_at < BLIND_S) or (not look and not pressed):
            return unknown
        # The lights of the change, each from where it was before it first changed to where it is after its last change;
        # not the steps of a Lutron fade Cadence started.
        mine = set(look)
        first: dict[str, _Change] = {}
        last: dict[str, _Change] = {}
        contexts: set[str] = set()
        for c in self._changes:
            if c.entity_id in mine and at - AROUND_S <= c.at <= at + SETTLE_S and not self._a_fade_step(c):
                first.setdefault(c.entity_id, c)
                last[c.entity_id] = c
                if c.context_id:
                    contexts.add(c.context_id)
        changed = [(e, _kind(first[e].old, last[e].new)) for e in sorted(first, key=lambda e: first[e].at)]
        cause = self._cause(at, set(first), contexts, lutron, expand)
        if cause is None:
            if changed or pressed:
                return HandChange(lights=changed, scene=pressed, source="wall", by=None, known=True)
            return unknown
        source, by = self._who(cause, user_name)
        return HandChange(lights=changed, scene=pressed, source=source, by=by, known=True)

    def through_ha_since(
        self,
        lights: Iterable[str] | None,
        since: float,
        *,
        lutron: Callable[[str], bool],
        expand: Callable[[dict], set[str]],
        user_name: Callable[[str], str | None],
    ) -> HandChange | None:
        """A change to any of `lights` after `since` that came through Home Assistant, by the rules of `judge`: a call in
        the `BEFORE_S` before it, not Cadence's own (a look applied, a fade's step), that reached it; the changes made by
        a Cadence fade's steps are not looked at (a scene, switch, button or `homeassistant` call to anything of the Lutron
        system, or a call to the fade integration, reaches any change; a `light` call only the lights it names). The
        first such call, as a `HandChange` with the lights it changed; None when every change of theirs kept is a wall
        control's (or none is kept)."""
        look = set(lights or [])
        found: _Call | None = None
        seen: dict[str, list[_Change]] = {}
        for c in self._changes:
            if c.entity_id not in look or c.at <= since or self._a_fade_step(c):
                continue  # (a step's change would take a call to the Lutron system nearby, other than a `light` call, for its cause)
            cause = self._cause(c.at, {c.entity_id}, {c.context_id} if c.context_id else set(), lutron, expand)
            if cause is None or (found is not None and cause is not found):
                continue
            found = cause
            seen.setdefault(c.entity_id, []).append(c)
        if found is None:
            return None
        source, by = self._who(found, user_name)
        changed = [(e, _kind(cs[0].old, cs[-1].new)) for e, cs in seen.items()]
        return HandChange(lights=changed, scene=None, source=source, by=by, known=True)

    def at_wall_since(
        self, lights: Iterable[str] | None, since: float, *, lutron: Callable[[str], bool], expand: Callable[[dict], set[str]]
    ) -> list[tuple[str, str]]:
        """The changes of `lights` kept after `since` with no call through Home Assistant behind them (by the rules of
        `judge`), as a `HandChange`'s lights: each from where it was before its first such change to where it is after
        its last, in the order they first changed. Not the changes made by a Cadence fade's steps."""
        look = set(lights or [])
        first: dict[str, _Change] = {}
        last: dict[str, _Change] = {}
        for c in self._changes:
            if c.entity_id not in look or c.at <= since or self._a_fade_step(c):
                continue
            if self._cause(c.at, {c.entity_id}, {c.context_id} if c.context_id else set(), lutron, expand) is not None:
                continue
            first.setdefault(c.entity_id, c)
            last[c.entity_id] = c
        return [(e, _kind(first[e].old, last[e].new)) for e in sorted(first, key=lambda e: first[e].at)]

    def blind_since(self, since: float) -> bool:
        """Whether Home Assistant was (re)connected after `since`: what it did in between is not known."""
        return self._connected_at is not None and self._connected_at > since

    def _cause(
        self, at: float, changed: set[str], contexts: set[str], lutron: Callable[[str], bool], expand: Callable[[dict], set[str]]
    ) -> _Call | None:
        """The latest call heard in the `BEFORE_S` up to `at` that reached the change (the lights `changed`, carrying
        `contexts`) and was not Cadence's own and not deliberate (a look applied, a fade's step)."""
        cause: _Call | None = None
        for c in self._calls:
            if not at - BEFORE_S <= c.at <= at:
                continue
            own = self._own_of(c.id, c.parent_id)
            if own is not None and not own[1]:
                continue  # Cadence applying a look, or a step of its own fade
            if self._reaches(c, changed, contexts, lutron, expand):
                cause = c
        return cause

    @staticmethod
    def _reaches(c: _Call, changed: set[str], contexts: set[str], lutron: Callable[[str], bool], expand: Callable[[dict], set[str]]) -> bool:
        if (c.domain, c.service) in READ_ONLY:
            return False
        if c.id and c.id in contexts:
            return True  # a changed light carries the call's context: the call changed it
        if c.domain not in REACH_DOMAINS:
            return False
        if c.domain == "lutron_scene_fade":
            return True  # the Lutron system's own fades, named by their scene in the call's data
        if not c.target:  # no target at all: every light, for a light call or homeassistant's turn_on, turn_off, toggle
            return c.domain == "light" or (c.domain == "homeassistant" and c.service in EVERY_LIGHT_SERVICES)
        named = c.target.get("entity_id")
        if named == "all" or (isinstance(named, list) and "all" in named):
            return True  # every entity: every light, and everything of the Lutron system
        reached = expand(c.target)
        if reached & changed:
            return True
        # A press that changes lights on the Lutron side without leaving its context on them (a keypad scene, button or
        # LED) reaches any change. A `light` call names the lights it changes, and they carry its context: it reaches
        # only those (above).
        return c.domain != "light" and any(lutron(e) for e in reached)

    def _who(self, c: _Call, user_name: Callable[[str], str | None]) -> tuple[Source, str | None]:
        own = self._own_of(c.id, c.parent_id)
        if own is not None and own[1]:
            return "home_assistant", "Cadence"  # someone's press in the app (Cadence's user is no person's)
        if c.user_id:
            name = user_name(c.user_id)
            if name:
                return "user", name
        ids = {i for i in (c.id, c.parent_id) if i}
        start = next((s for s in reversed(self._starts) if s.id in ids), None)
        if start:
            return start.kind, start.name
        return "home_assistant", None


def _level(state: dict | None) -> object:
    return ((state or {}).get("attributes") or {}).get("brightness")


def _kind(old: str, new: str) -> str:
    if old == "on" and new == "off":
        return "off"
    if old == "off" and new == "on":
        return "on"
    return "changed"
