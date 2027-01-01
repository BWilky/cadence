"""Mirror the engine status into Home Assistant as four state-only entities.

    sensor.cadence_status   state: running | hold | off | idle
                            attributes: everything the Lovelace card needs to draw the day
    sensor.cadence_chapter  state: the current chapter's name, the default's while it runs (or "none")
    sensor.cadence_days     state: how many of the coming days have a template chosen by hand
                            attributes: the coming four weeks' templates, for giving a day a template from a phone
    sensor.cadence_sky      state: dark | light | unknown, as the looks read the sky
                            attributes: the light level, and the light, the sun and the time when that answer last changed

Dashboards read these like any other entity, so every Home Assistant account can see what
Cadence is doing (guests and non-admin tablets included; the ingress API is admin-only).

Only fields that change at chapter / variant / mode boundaries are published. Raw lux, motion
timestamps and fade progress are left out on purpose: each post with new attributes is a new
row in the recorder, and the engine ticks every few seconds. (The sky entity's lux and sun elevation are those of the moment
its answer changed, for the same reason.)

Each timeline row carries `music`: what the chapter starts and how the zones fade, cut down to
what a phone can show. Today's events, a fade under way and tomorrow's chapters are published too,
for the card's activity timeline. The recorder stores no attributes at all once they pass 16 kB, so
when a day gets close things go in an order (see _TRIMS): when a start by light may begin (`light_from`)
first, then music details, then older events, tomorrow, the music itself and the rest of the events, then
the rows' ends and the default, and last the chapters that start after midnight. Today's chapters are
never trimmed.

The default beneath the day (`beneath` on the status, `beneath: true` on the chapter while it runs) and a row's end
(`end`, `end_pending`) are posted only when there is one: a day with no default and no ends posts exactly what it did
before chapters could end. So is `closing`, until when the running chapter fades out to that default, while it does; and
`paused`, since when and until when Cadence is switched off, while it is (`until` null: until somebody switches it on).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Callable, Iterable
from typing import Any

from ...models import Chapter, EngineStatus, ResolvedChapter, spotify_action
from ...storylines import MAIN
from ..schedule import has_own_end

log = logging.getLogger(__name__)

STATUS_ENTITY = "sensor.cadence_status"
CHAPTER_ENTITY = "sensor.cadence_chapter"
DAYS_ENTITY = "sensor.cadence_days"
SKY_ENTITY = "sensor.cadence_sky"
PLAYLISTS_ENTITY = "sensor.cadence_playlists"
COMMAND_EVENT = "cadence_command"

# The recorder drops a state's attributes once they pass 16384 bytes of JSON; stay clear of it.
MAX_ATTR_BYTES = 14000

# Which keys of a music action are published, by the kinds that use them (see Executor.run_music).
_PLAYS = ("spotify_context", "play_playlist")
_VOLUME = ("volume_fade", "volume_set")
_MUSIC_KEYS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("label", _PLAYS),
    ("image", _PLAYS),
    ("device", ("spotify_context",)),
    ("shuffle", _PLAYS),
    ("volume", _VOLUME),
    ("from_volume", ("volume_fade",)),
    ("from_zero", ("volume_fade",)),
    ("minutes", ("volume_fade",)),
    ("source", ("source",)),
)


def music_summary(actions: list[dict]) -> list[dict]:
    """A chapter's music actions for the timeline: kind and player, plus only the keys that are set and
    that the kind uses. How the action is carried out (service, data, content id, queueing) stays out.
    An action Home Assistant refused when the chapter ran it carries `failed` and its `error`."""
    out = []
    for m in actions:
        kind = m.get("kind")
        row = {"kind": kind, "entity_id": m.get("entity_id")}
        for key, kinds in _MUSIC_KEYS:
            v = m.get(key)
            if key == "volume" and kind in kinds and v is None:
                v = 0  # no level given runs as silence
            if key == "from_zero" and not v or key == "from_volume" and m.get("from_zero"):
                continue  # a fade from zero ignores from_volume
            if kind in kinds and v is not None:
                row[key] = v
        if m.get("failed"):
            row["failed"] = True
            if m.get("error"):
                row["error"] = m["error"]
        out.append(row)
    return out


def _size(attrs: dict) -> int:
    return len(json.dumps(attrs, default=str).encode())


def _rows(attrs: dict) -> list[dict]:
    """The chapter rows a trim works on: today's, and the ones that start after midnight when there are any."""
    return [*attrs["timeline"], *attrs.get("after_midnight", [])]


def _drop_music_key(key: str) -> Callable[[dict], None]:
    def trim(attrs: dict) -> None:
        for row in _rows(attrs):
            row["music"] = [{k: v for k, v in m.items() if k != key} for m in row["music"]]

    return trim


def _keep_newest_events(n: int) -> Callable[[dict], None]:
    def trim(attrs: dict) -> None:
        events = attrs["events"]
        cut = max(0, len(events) - n)
        attrs["events"] = events[cut:]
        attrs["events_dropped"] += cut

    return trim


def _drop_tomorrow(attrs: dict) -> None:
    attrs["tomorrow"] = None


def _drop_music(attrs: dict) -> None:
    for row in _rows(attrs):
        del row["music"]  # as on versions before music was published
        row.pop("music_name", None)


def _drop_ends(attrs: dict) -> None:
    attrs.pop("beneath", None)
    attrs.pop("closing", None)
    for row in _rows(attrs):
        row.pop("end", None)  # as on versions before chapters could end
        row.pop("end_pending", None)


def _drop_light_from(attrs: dict) -> None:
    for row in _rows(attrs):
        row.pop("light_from", None)  # as on versions before a chapter could start by light
    tomorrow = attrs.get("tomorrow")
    if tomorrow:  # (the status's own dict: copied, not changed)
        attrs["tomorrow"] = {**tomorrow, "chapters": [{k: v for k, v in c.items() if k != "light_from"} for c in tomorrow.get("chapters", [])]}


def _drop_after_midnight(attrs: dict) -> None:
    attrs.pop("after_midnight", None)  # as on versions before a chapter could start after midnight


# What goes, in order, while the status is over MAX_ATTR_BYTES. When a start by light may begin (`light_from`, on today's rows,
# the rows after midnight and tomorrow's) goes first of all: no card in a building reads it, and what they draw from `start` is
# true without it (the sun time, the latest it starts). Why a music action failed goes before the
# cover art (that it failed stays), then the older events, tomorrow, the music, and the last of the events.
# The rows' ends and the default beneath go last of all: they belong with today's chapters, but a card can still draw
# the day without them, as cards before them do. The chapters that start after midnight (`after_midnight`, which no card in a building
# reads) go after those, and are trimmed like the rows until then. Today's chapters and the running transition are never trimmed.
_TRIMS: tuple[Callable[[dict], None], ...] = (
    _drop_light_from,
    _drop_music_key("error"),
    _drop_music_key("image"),
    _keep_newest_events(20),
    _drop_tomorrow,
    _drop_music,
    _keep_newest_events(0),
    _drop_ends,
    _drop_after_midnight,
)

# The status entities that were still over MAX_ATTR_BYTES after every trim when last built: warned already.
_over_limit: set[str] = set()


def _warn_if_over(entity_id: str, size: int) -> None:
    """Every trim has run and the status of `entity_id` is still too big for the recorder: say so once for each run of
    such statuses of that entity, not on every tick."""
    if size <= MAX_ATTR_BYTES:
        _over_limit.discard(entity_id)
        return
    if entity_id not in _over_limit:
        _over_limit.add(entity_id)
        log.warning(
            "%s is still %d bytes after every trim, over the %d kept for the recorder: Home Assistant will not record its attributes",
            entity_id,
            size,
            MAX_ATTR_BYTES,
        )


_ICONS = {"running": "mdi:robot-outline", "hold": "mdi:hand-back-left-outline", "off": "mdi:robot-off-outline"}  # by `status_state`


def status_state(st: EngineStatus) -> str:
    if st.paused:
        return "off"
    if st.hold.active:
        return "hold"
    if not st.chapter:
        return "idle"
    return "running"


def entity_ids(storyline: str) -> tuple[str, str]:
    """The status and chapter entities of a storyline: `main` keeps the names it has always had."""
    if storyline == MAIN:
        return STATUS_ENTITY, CHAPTER_ENTITY
    return f"sensor.cadence_{storyline}_status", f"sensor.cadence_{storyline}_chapter"


def days_entity_id(storyline: str) -> str:
    """The days entity of a storyline: `main`'s is sensor.cadence_days."""
    return DAYS_ENTITY if storyline == MAIN else f"sensor.cadence_{storyline}_days"


def sky_entity_id(storyline: str) -> str:
    """The sky entity of a storyline: `main`'s is sensor.cadence_sky."""
    return SKY_ENTITY if storyline == MAIN else f"sensor.cadence_{storyline}_sky"


def build_sky(
    state: str,
    *,
    level: str | None,
    level_key: str | None,
    lux: float | None,
    elevation: float | None,
    source: str,
    since: str,
    storyline: str = MAIN,
    storyline_name: str | None = None,
) -> dict[str, tuple[str, dict]]:
    """{entity_id: (state, attributes)} for the sky. The state is `dark` (the first light level), `light` (any other) or
    `unknown` (no level yet); `source` is `sensor` while the light sensor is followed, else `sun`. `lux`, `elevation` and
    `since` are of the moment that answer last changed (`Posting._sky_entity`)."""
    suffix = "" if storyline == MAIN else f" ({storyline_name or storyline})"
    attrs: dict[str, Any] = {
        "friendly_name": f"Cadence sky{suffix}",
        "icon": {"dark": "mdi:weather-night", "light": "mdi:weather-sunny"}.get(state, "mdi:theme-light-dark"),
        "level": level,
        "level_key": level_key,
        "lux": None if lux is None else round(lux),
        "elevation": None if elevation is None else round(elevation, 1),
        "source": source,
        "since": since,
    }
    return {sky_entity_id(storyline): (state, attrs)}


def build_days(days: list[dict], *, storyline: str = MAIN, storyline_name: str | None = None) -> dict[str, tuple[str, dict]]:
    """{entity_id: (state, attributes)} for the coming days (`DaysAhead.coming`). The state is how many of the days
    published have a template chosen by hand. While the attributes are past MAX_ATTR_BYTES, the names of the conditions
    that hold (`holds`, 0.26.0) go first, a day at a time from the far end; then days are cut from the far end, and
    `dropped` says how many."""
    suffix = "" if storyline == MAIN else f" ({storyline_name or storyline})"
    attrs: dict[str, Any] = {"friendly_name": f"Cadence days{suffix}", "icon": "mdi:calendar-range", "days": list(days), "dropped": 0}
    named = [i for i, d in enumerate(attrs["days"]) if "holds" in d]
    while named and _size(attrs) > MAX_ATTR_BYTES:
        i = named.pop()
        attrs["days"][i] = {k: v for k, v in attrs["days"][i].items() if k != "holds"}  # (a copy: the engine's list is its own)
    while attrs["days"] and _size(attrs) > MAX_ATTR_BYTES:
        attrs["days"].pop()
        attrs["dropped"] += 1
    state = str(sum(1 for d in attrs["days"] if d.get("kind") == "custom"))
    return {days_entity_id(storyline): (state, attrs)}


def playlists_entity_id(storyline: str) -> str:
    return PLAYLISTS_ENTITY if storyline == MAIN else f"sensor.cadence_{storyline}_playlists"


def build_playlists(
    chapters: Iterable[Chapter], today: list[ResolvedChapter], *, storyline: str = MAIN, storyline_name: str | None = None
) -> dict[str, tuple[str, dict]]:
    """{entity_id: (state, attributes)} for what the shared chapters play from Spotify, for a card that changes it (the `playlist`
    command). `chapters` are the places that use them, each chapter listed once; `today` is today's rows. A chapter's `lines` are its own
    playlist (`choice` empty) and that of each music choice with one of its own. Past MAX_ATTR_BYTES the covers go."""
    suffix = "" if storyline == MAIN else f" ({storyline_name or storyline})"
    listed: dict[str, dict] = {}
    for ch in chapters:
        if not ch.ref or ch.ref in listed or not ch.music:
            continue
        rows = [r for r in today if r.ref == ch.ref and r.enabled]
        # where each action sits starts with the choice it is of (`ChapterMusic.actions`)
        plays = {str(m.get("ref")).split("/")[0] for r in rows for m in r.music if m.get("kind") == "spotify_context"}
        own = [("", "", ch.music.plays), *((c.id, c.name.strip() or "Other music", c.plays) for c in ch.music.choices if not c.inherit_plays)]
        lines = [
            {"choice": choice, "name": name, "label": m.label, "image": m.image, "entity_id": m.entity_id, "today": choice in plays}
            for choice, name, actions in own
            if (m := spotify_action(actions))
        ]
        if lines:
            listed[ch.ref] = {"id": ch.ref, "name": ch.name, "color": ch.color, "rows": [r.chapter_id for r in rows], "lines": lines}
    attrs: dict[str, Any] = {"friendly_name": f"Cadence playlists{suffix}", "icon": "mdi:playlist-music", "chapters": list(listed.values())}
    if _size(attrs) > MAX_ATTR_BYTES:
        for c in attrs["chapters"]:
            for line in c["lines"]:
                line["image"] = None
    return {playlists_entity_id(storyline): (str(len(listed)), attrs)}


def _row(r: Any) -> dict[str, Any]:
    """A chapter's row on the status entity (`timeline`, and `after_midnight` with its own day added)."""
    return {
        "id": r.chapter_id,
        "name": r.name,
        "color": r.color,
        "kind": r.kind,
        "start": r.start,
        "nominal": r.nominal,
        "pending": r.pending_condition,
        "latest": r.latest,
        # Only for a chapter with an end: when it ends (None while an end that waits has not come). A row with no end is
        # posted as it always was.
        **({"end": r.end, "end_pending": r.end_pending} if has_own_end(r) else {}),
        # Only for a start by light: when its window opens. `start` stays the sun time, the latest it starts, until it starts
        # (then the time it started, which a card told apart from `light_from` by the clock).
        **({"light_from": r.light_from} if r.light_from else {}),
        "enabled": r.enabled,
        "fade": r.fade_minutes,
        "held_by": r.held_by,
        "forced": r.forced_variant,
        "variants": [{"key": v.get("key"), "label": v.get("label")} for v in r.variants],
        "music": music_summary(r.music),
        # Only when a music condition applies on the day ("Christmas"): the chapter's own music has no name.
        **({"music_name": r.music_name} if r.music_name else {}),
        **({"music_new": True} if r.music_new else {}),  # only when it would change what plays now
    }


def build_entities(
    st: EngineStatus,
    *,
    version: str,
    show: dict | None = None,
    templates: list[dict] | None = None,
    day_detached: bool = False,
    last_command: dict | None = None,
    storyline: str = MAIN,
    storyline_name: str | None = None,
) -> dict[str, tuple[str, dict[str, Any]]]:
    """{entity_id: (state, attributes)} for the current status. Another storyline than `main` gets entities of its
    own, named for it."""
    status_entity, chapter_entity = entity_ids(storyline)
    suffix = "" if storyline == MAIN else f" ({storyline_name or storyline})"
    ch = st.chapter or None
    nxt = st.next_chapter or None
    timeline = [_row(r) for r in st.timeline]
    # Today's rows that start after midnight: the cards in buildings draw `timeline` as one day, so they are kept apart, with
    # the day each belongs to. Posted only when there are any.
    after_midnight = [{**_row(r), "day": r.day} for r in st.after_midnight]
    state = status_state(st)
    attrs: dict[str, Any] = {
        "friendly_name": f"Cadence{suffix}",
        "icon": _ICONS.get(state, "mdi:movie-open-play"),
        "version": version,
        "date": st.date,
        "timezone": st.timezone,
        "dry_run": st.dry_run,
        "ha_connected": st.ha_connected,
        **({"paused": st.paused} if st.paused else {}),  # only while Cadence is switched off
        "template": st.template_name,
        "template_kind": st.template_kind,
        "template_reason": st.template_reason,
        # `by` ("hand") only for a chapter a person started before its time.
        "chapter": {**{k: ch.get(k) for k in ("id", "name", "color", "start", "kind")}, **({"by": ch["by"]} if "by" in ch else {})} if ch else None,
        "variant": st.variant,
        "scenes": [sc.get("name") for sc in st.scenes],
        # `pending` is always true or false: the default after a fixed end, or at midnight, carries no `pending_condition`.
        "next": ({"id": nxt.get("id"), "name": nxt.get("name"), "at": nxt.get("at"), "pending": bool(nxt.get("pending_condition"))} if nxt else None),
        "hold": st.hold.model_dump(),
        "chapter_hold": (
            {"chapter": st.chapter_hold.get("chapter_id"), "label": st.chapter_hold.get("label"), "until": st.chapter_hold.get("until")}
            if st.chapter_hold
            else None
        ),
        # (the template it is from is on the status alone: what is posted of a carry-over is as it always was)
        "carry_over": st.carry_over.model_dump(exclude={"template", "template_id"}) if st.carry_over else None,
        # The default beneath the day ({id, name, color}), only when the day's template picks one that can be read.
        **({"beneath": st.beneath} if st.beneath else {}),
        # Until when the chapter fades out to it, only while it does.
        **({"closing": {"until": st.closing["until"]}} if st.closing else {}),
        "sky": (st.sky or {}).get("state"),
        # Only the two facts that change rarely. The smoothed lux and the reading move every tick and stay out.
        "sky_mode": (st.sky or {}).get("mode"),
        "sky_sensor": (st.sky or {}).get("sensor"),
        "weather": (st.sky or {}).get("weather"),
        "motion": (st.motion or {}).get("active"),
        # Run only when occupied. Without last_activity: it moves every tick while someone is there.
        "presence": {k: v for k, v in st.presence.items() if k != "last_activity"} if st.presence else None,
        # Away mode: whether it is set up, the queue of periods and where the running one stands.
        "away": st.away,
        "occupied": st.occupied,
        "occupied_reason": st.occupied_reason,
        "asleep": st.asleep,
        "sunrise": (st.sun or {}).get("sunrise"),
        "sunset": (st.sun or {}).get("sunset"),
        "timeline": timeline,
        # Only when today has a chapter that starts after midnight (tomorrow), apart from `timeline`: see above.
        **({"after_midnight": after_midnight} if after_midnight else {}),
        "show": show,
        # For choosing today's template from a phone (the `template` command) and showing how it went.
        "template_id": None if day_detached else st.template_id,
        "templates": templates or [],
        "day_detached": day_detached,
        "last_command": last_command,
        # The activity timeline: today's events, how many the caps removed, a fade under way, and tomorrow.
        # The light sensor's dropouts stay out: the phone view shows every `sensor` event that is not Away's as the
        # presence sensors. The journal and the Activity page keep them, and `sky_sensor` says "offline".
        "events": [e for e in st.events if not (e.get("type") == "sensor" and e.get("which") == "sky")],
        "events_dropped": st.events_dropped,
        "transition": st.transition,
        # {state: waiting or changing, chapter, until}, only while a change of music is under way.
        **({"music_change": st.music_change} if st.music_change else {}),
        "tomorrow": st.tomorrow,
    }
    size = _size(attrs)
    for trim in _TRIMS:
        if size <= MAX_ATTR_BYTES:
            break
        trim(attrs)
        size = _size(attrs)
    _warn_if_over(status_entity, size)
    chapter_attrs: dict[str, Any] = {
        "friendly_name": f"Cadence chapter{suffix}",
        "icon": "mdi:book-open-page-variant-outline",
        "chapter_id": ch.get("id") if ch else None,
        "color": ch.get("color") if ch else None,
        "since": ch.get("start") if ch else None,
        "variant": (st.variant or {}).get("label"),
        "next": nxt.get("name") if nxt else None,
        "next_at": nxt.get("at") if nxt else None,
        "template": st.template_name,
        "template_id": None if day_detached else st.template_id,
        **({"beneath": True} if ch and ch.get("beneath") else {}),  # only while the default is the chapter
    }
    return {
        status_entity: (state, attrs),
        chapter_entity: ((ch.get("name") or "none") if ch else "none", chapter_attrs),
    }


class Publisher:
    """Posts entity states to Home Assistant, skipping posts that would change nothing."""

    def __init__(self, ha: Any) -> None:
        self.ha = ha
        self._last: dict[str, tuple[str, dict]] = {}
        self._want: dict[str, tuple[str, dict]] = {}
        self._task: asyncio.Task | None = None
        self._removed = False  # its entities were taken out of Home Assistant: nothing is posted again

    def reset(self) -> None:
        """Forget what was posted (Home Assistant restarted or the connection dropped)."""
        self._last.clear()

    def update(self, entities: dict[str, tuple[str, dict]]) -> None:
        if self._removed:
            return
        self._want.update(entities)
        if any(self._last.get(k) != v for k, v in self._want.items()) and (self._task is None or self._task.done()):
            self._task = asyncio.create_task(self._flush(), name="cadence-publish")

    async def _flush(self) -> None:
        # Loop until what we want has been posted: updates arriving mid-flush are picked up here.
        for _ in range(5):
            todo = {k: v for k, v in self._want.items() if self._last.get(k) != v}
            if not todo:
                return
            for eid, (state, attrs) in todo.items():
                try:
                    await self.ha.set_state(eid, state, attrs)
                    self._last[eid] = (state, attrs)
                except Exception as exc:  # noqa: BLE001 — never let publishing break the engine
                    log.warning("could not publish %s: %s", eid, exc)
                    return

    def close(self) -> None:
        """Post nothing from here on, and stop a post under way: the storyline these entities tell of was removed."""
        self._removed = True
        if self._task and not self._task.done():
            self._task.cancel()

    async def _stop_posting(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task

    async def remove(self) -> None:
        """Take every entity posted (or about to be: a post under way may have arrived) out of Home Assistant, and post
        nothing from here on: the storyline they told of was removed. One that Home Assistant does not have, or will not
        remove, is passed over: such an entity is gone at Home Assistant's next restart anyway."""
        self.close()
        if self._task and not self._task.done():
            await asyncio.wait([self._task])

        async def take_out(eid: str) -> None:
            try:
                await asyncio.wait_for(self.ha.rest("DELETE", f"/states/{eid}"), 3)
            except Exception as exc:  # noqa: BLE001 — as above
                log.debug("could not remove %s: %s", eid, exc)

        await asyncio.gather(*(take_out(eid) for eid in self._want))
        self._want.clear()
        self._last.clear()

    async def mark_unavailable(self) -> None:
        await self._stop_posting()
        for eid, (_, attrs) in list(self._last.items()):
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.ha.set_state(eid, "unavailable", {k: attrs.get(k) for k in ("friendly_name", "icon")}), 3)
        self._last.clear()
