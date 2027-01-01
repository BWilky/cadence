"""The border round `engine.py` while code moves out of it: what the rest of Cadence still takes from the engine's private side
(a list that only shrinks), and what must hold of the code that has moved."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

CADENCE = Path(__file__).parents[1] / "cadence"
ENGINE = CADENCE / "engine" / "engine.py"
BORROWED = Path(__file__).parent / "data" / "engine_borrowed.json"  # [file, name], each until its own move
# These never were in `engine.py`: they only stand in the same folders.
NEVER_THERE = {"hands", "rules", "pause", "quiet", "actions", "lamps", "lamp_runner", "ha_scenes", "journal", "publish", "handover"}
MOVED = [
    path
    for path in (
        *sorted((CADENCE / "services").glob("*.py")),
        *sorted((CADENCE / "engine" / "by_hand").glob("*.py")),
        *sorted((CADENCE / "engine" / "day").glob("*.py")),
        *sorted((CADENCE / "engine" / "timetable").glob("*.py")),
        *sorted((CADENCE / "engine" / "reporting").glob("*.py")),
        *sorted((CADENCE / "engine" / "sending").glob("*.py")),
        *sorted((CADENCE / "engine" / "overlays").glob("*.py")),
        *(
            CADENCE / "engine" / f"{name}.py"
            for name in ("registries", "applied", "ties", "sensors", "place", "daylight", "wakes", "kept", "parts")
        ),
    )
    if path.stem not in NEVER_THERE
]
CLOCKS = {"datetime.now", "datetime.utcnow", "date.today", "time.time", "time.monotonic"}
# What waits, of all that has moved: what waited as a method of the engine, and nothing else.
ASYNC = {
    "media.spotify_search",
    "mirror._running",
    "mirror.mirrored",
    "registries._read",
    "look_watch.learn",
    "calendars.refresh",
    "calendars.fetch",
    "template_change.ask",
    "rule_checks.preview_rule",
    "day_views.day_views",
    "put_back._landing_check",
    "put_back._put_back_when_still",
    "put_back._restore_look",
    "keypad_changes._judge_hand_change",
    "keypad_changes._what_changed",
    "lamp_changes._judge_lamp_change",
    "switch.use",
    "switch.off",
    "switch.on",
    "sender.send",
    "by_request.look",
    "by_request.back_to_schedule",
    "by_request.try_scene",
    "fade_off.start",
    "fade_off.land",
    "fade_off.stop",
    "fade_off.put_back",
    "only_occupied.step",
    "only_occupied._while_in_use",
    "only_occupied._while_fading_off",
    "only_occupied._start_fade_off",
    "only_occupied._someone_back",
    "only_occupied._changed_by_hand",
    "only_occupied.end",
    "overlays.step",
    "lamp_editing.lamp_overlaps",
    "away_periods.away_go",
    "wakes.heard",
    "commands.handle",
    "commands.start_chapter",
    "commands._run",
    "commands._away",
    "playlists.change_playlist",
}


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text())


def _private(name: str) -> bool:
    return name.startswith("_") and not name.startswith("__")


def borrowed_now() -> set[tuple[str, str]]:
    engine = next(n for n in _tree(ENGINE).body if isinstance(n, ast.ClassDef) and n.name == "Engine")
    own = {n.name for n in engine.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and _private(n.name)}
    for n in ast.walk(engine):
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "self" and _private(n.attr):
            own.add(n.attr)
    return {
        (str(path.relative_to(CADENCE)), n.attr)
        for path in CADENCE.rglob("*.py")
        if path != ENGINE
        for n in ast.walk(_tree(path))
        if isinstance(n, ast.Attribute) and n.attr in own and not (isinstance(n.value, ast.Name) and n.value.id == "self")
    }


def moved_functions() -> set[tuple[str, bool]]:
    return {
        (f"{path.stem}.{n.name}", isinstance(n, ast.AsyncFunctionDef))
        for path in MOVED
        for owner in (_tree(path), *(n for n in _tree(path).body if isinstance(n, ast.ClassDef)))
        for n in owner.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


def test_what_is_borrowed_from_the_engine_only_shrinks():
    assert borrowed_now() == set(map(tuple, json.loads(BORROWED.read_text())))  # (one no longer used leaves the list)


def test_no_new_module_reads_a_clock():
    reads = {(path.name, ast.unparse(n)) for path in MOVED for n in ast.walk(_tree(path)) if isinstance(n, ast.Attribute)}
    assert {(name, read) for name, read in reads if any(read.endswith(clock) for clock in CLOCKS)} == set()


def test_nothing_moved_has_become_async():
    assert {name for name, waits in moved_functions() if waits} == ASYNC


def test_the_add_on_imports_in_a_fresh_process(tmp_path):
    env = {**os.environ, "CADENCE_DATA_DIR": str(tmp_path)}
    subprocess.run([sys.executable, "-c", "import cadence.main"], check=True, cwd=CADENCE.parent, env=env)
