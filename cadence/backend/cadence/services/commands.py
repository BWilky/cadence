"""The `cadence_command` events a card or an automation fires: read, carried out, and answered on `Engine.last_command`."""

from __future__ import annotations

import asyncio
import logging
import math
from datetime import date
from typing import TYPE_CHECKING, Any

from ..engine.day.template_change import read_fade_minutes
from ..engine.schedule import add_days
from ..storylines import MAIN, storyline_ids
from . import away_periods, conditions, playlists

if TYPE_CHECKING:
    from ..engine.engine import Engine

log = logging.getLogger(__name__)


def _named_storyline(data: dict) -> str:
    """The storyline a `cadence_command` is for: its `storyline` field, `main` when that is missing or empty."""
    return str(data.get("storyline") or "").strip() or MAIN


def heard(engine: Engine, event: dict) -> None:
    """`cadence_command` events: fired by the Lovelace card (through script.cadence_command for
    non-admin accounts) or by any automation. Run off the websocket reader: handlers take the
    engine lock, and a tick holding it may be waiting on a reply that same reader delivers.
    Each engine takes the commands for its own storyline; the primary engine also answers one naming a storyline
    that does not exist, so whoever sent it hears why nothing happened."""
    data = event.get("data") or {}
    named = _named_storyline(data)
    if (
        engine.primary
        and engine.running is not None
        and named in storyline_ids(engine.store.base)
        and named not in engine.running
    ):
        message = f"Storyline '{named}' is not running"  # listed, but the site has no engine for it
        who = (event.get("context") or {}).get("user_id")
        engine.activity.log("warning", "command", message, {"data": data, "user_id": who})
        cmd = str(data.get("command") or "").strip().lower()
        now = engine.now().isoformat()
        engine.last_command = {"command": cmd, "ok": False, "message": message, "at": now, "user_id": who}
        engine.wake()
        return
    if named != engine.storyline and not (engine.primary and named not in storyline_ids(engine.store.base)):
        return  # another storyline's engine takes it
    task = asyncio.create_task(handle(engine, data, event.get("context") or {}))
    engine.command_tasks.add(task)
    task.add_done_callback(engine.command_tasks.discard)


async def handle(engine: Engine, data: dict, context: dict | None = None) -> bool:
    cmd = str(data.get("command") or "").strip().lower()
    who = (context or {}).get("user_id")
    # Called directly, the caller has already chosen this engine: no storyline named means this one. (The event from
    # Home Assistant is routed by `heard`, where none named means main.)
    named = str(data.get("storyline") or "").strip() or engine.storyline
    try:
        if named != engine.storyline:  # never acted on here: only the storyline's own engine acts on it
            ok = False
            known = named in storyline_ids(engine.store.base)
            message = f"Storyline '{named}' has an engine of its own" if known else f"Unknown storyline '{named}'"
            engine.activity.log("warning", "command", message, {"command": cmd, "data": data, "user_id": who})
        else:
            ok, message = await _run(engine, cmd, data, who)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 — whoever asked still gets an answer
        log.exception("command %r failed", cmd)
        engine.activity.log("error", "command", f"Command {cmd!r} failed: {exc}", {"command": cmd, "data": data, "user_id": who})
        ok, message = False, f"Cadence hit an error: {exc}"
    # The event returns nothing to whoever fired it: the outcome is published for a card to show.
    engine.last_command = {"command": cmd, "ok": ok, "message": message, "at": engine.now().isoformat(), "user_id": who}
    engine.wake()
    return ok


async def start_chapter(engine: Engine, data: dict) -> tuple[bool, str]:
    """A chapter started by hand, from a command or from the app's own route."""
    # With `"music": "auto"` the chapter's own music that is on goes on; without it, it is started again. "now" and "after_song" do
    # the same, with a person's answer to when what plays is changed.
    asked = str(data.get("music")).strip().lower()
    music, music_when = "once" if asked in ("auto", "now", "after_song") else "run", asked if asked in ("now", "after_song") else None
    try:
        fade = read_fade_minutes(data) or 0
    except ValueError as exc:
        return False, str(exc)
    look = data.get("variant_key") or data.get("variant") or None
    return await engine.by_request.look(data.get("chapter_id") or None, look, fade_minutes=fade, music=music, music_when=music_when)


async def _run(engine: Engine, cmd: str, data: dict, who: str | None) -> tuple[bool, str]:
    detail = {"command": cmd, "data": data, "user_id": who}
    if cmd == "switch":
        return await engine.switch.use(data.get("mode"), who)
    if cmd in ("resume", "release"):
        engine.look_back.resume("released from Home Assistant")
        return True, "Hold released"
    if cmd == "apply":
        ok, message = await start_chapter(engine, data)
        if not ok:
            engine.activity.log("warning", "command", f"Apply from Home Assistant: {message or 'nothing to apply'}", detail)
        return ok, message or "Nothing to apply"
    if cmd == "schedule":
        return await engine.by_request.back_to_schedule()
    if cmd == "template":
        return await engine.template_change.ask(data, who)
    if cmd == "away":
        return await _away(engine, data, who)
    if cmd == "condition":
        return _condition(engine, data, who)
    if cmd == "playlist":
        given = {k: str(data.get(k) or "").strip() for k in ("chapter_id", "choice", "media_id", "media_title", "media_image")}
        ok, message = await playlists.change_playlist(engine, *given.values(), who)
        if not ok:
            engine.activity.log("warning", "command", f"Playlist command refused: {message}", detail)
        return ok, message
    if cmd == "recompute":
        engine.wake()
        return True, "Recomputed"
    if cmd == "show":
        screens = str(data.get("screens") or "all").lower()
        engine.show_request = {
            "at": engine.now().isoformat(),
            "tab": data.get("tab") or None,
            "screens": screens if screens in ("all", "tablets", "phones") else "all",
        }
        engine.wake()
        return True, "Card shown"
    engine.activity.log("warning", "command", f"Unknown Cadence command {cmd!r}", detail)
    return False, f"Unknown command {cmd!r}"


async def _away(engine: Engine, data: dict, who: str | None) -> tuple[bool, str]:
    """The `away` command. action: add (the default; start, and end / until / days), remove (period_id),
    end (the period running now) or now (go to the away lights at once)."""

    def given(key: str) -> Any:
        v = data.get(key)  # the Home Assistant script sends '' for every field left blank
        return None if v is None or (isinstance(v, str) and not v.strip()) else v

    detail = {"command": "away", "data": data, "user_id": who}

    def refuse(message: str) -> tuple[bool, str]:
        engine.activity.log("warning", "command", f"Away command refused: {message}", detail)
        return False, message

    action = str(given("action") or "add").strip().lower()
    async with engine.lock:
        if engine.removed:  # its storyline went while this waited: the periods are the site's, and are left alone
            return False, "This storyline was removed"
        today = engine.now().date()
        if action == "add":
            start, end = today, None
            try:
                if given("start") is not None:
                    start = date.fromisoformat(str(given("start")).strip()[:10])
                last = given("end") if given("end") is not None else given("until")
                if last is not None:
                    end = date.fromisoformat(str(last).strip()[:10])
            except ValueError:
                return refuse("Start and end must be dates, YYYY-MM-DD")
            if end is None and given("days") is not None:
                try:
                    days = float(given("days"))
                except (TypeError, ValueError):
                    days = 0
                if not math.isfinite(days) or days < 1:
                    return refuse(f"Days must be 1 or more, not {data.get('days')!r}")
                end = add_days(start, math.ceil(days) - 1)
            if end is None:
                return refuse("Away needs an end date: send end, until or days")
            ok, message = away_periods.away_add(engine, start, end, str(given("note") or ""), who)
        elif action == "remove":
            ok, message = away_periods.away_remove(engine, str(given("period_id") or given("id") or "").strip())
        elif action in ("end", "off", "cancel"):
            ok, message = away_periods.away_end(engine)
        elif action in ("now", "go"):
            ok, message = await away_periods.away_go(engine)
        else:
            return refuse(f"Unknown away action {action!r}")
        if not ok:
            return refuse(message)
        await engine.tick()
        return True, message


def _condition(engine: Engine, data: dict, who: str | None) -> tuple[bool, str]:
    """The `condition` command: `id`, or the condition's `name` (matched exactly, and refused when two conditions share it)
    when no id is given; `date`, YYYY-MM-DD, today in the building's zone when not given (refused while that zone is not
    known yet); `value`: on, off, or auto (back to its own rules). A script's `on` and `off` written without quotes reach
    here as true and false, and are taken as on and off."""

    def given(key: str) -> Any:
        v = data.get(key)  # the Home Assistant script sends '' for every field left blank
        return None if v is None or (isinstance(v, str) and not v.strip()) else v

    detail = {"command": "condition", "data": data, "user_id": who}

    def refuse(message: str) -> tuple[bool, str]:
        engine.activity.log("warning", "command", f"Condition command refused: {message}", detail)
        return False, message

    if given("id") is not None:
        cid = str(given("id")).strip()
    elif given("name") is not None:
        name = str(given("name"))
        ids = [n.id for n in engine.settings().named_conditions if n.name == name]
        if not ids:
            return refuse(f"Unknown condition '{name}'")
        if len(ids) > 1:
            return refuse(f"Two conditions are called '{name}': send the id of the one you mean")
        cid = ids[0]
    else:
        return refuse("Send the condition's id or name")
    raw = given("value")
    values = {"on": True, "off": False, "auto": None}
    if isinstance(raw, bool):
        value = raw
    elif isinstance(raw, str) and raw.strip().lower() in values:
        value = values[raw.strip().lower()]
    elif raw is None:
        return refuse("value is missing: send on, off or auto")
    else:
        return refuse(f"value must be on, off or auto, not {raw!r}")
    if given("date") is not None:
        try:
            day = date.fromisoformat(str(given("date")).strip())
        except ValueError:
            return refuse(f"date must be YYYY-MM-DD, not {data.get('date')!r}")
    elif not engine.place.known():
        return refuse("The building's place is not known yet, so today cannot be told: send a date")
    else:
        day = engine.now().date()
    ok, message = conditions.switch_condition(engine, cid, day, value, who)
    return (True, message) if ok else refuse(message)
