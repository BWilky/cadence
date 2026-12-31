"""What a rule writes on a day's plan and takes back, and whether a plan holds anything at all."""

from __future__ import annotations

from ...models import DayPlan, TemplateRule


def apply_extras(plan: DayPlan, rule: TemplateRule) -> dict:
    """The rule's extras, on what the day has not set itself; returns what was set, for `TemplateDecision.set`."""
    done: dict = {}
    if rule.set_occupied is not None and plan.occupied is None:
        plan.occupied = done["occupied"] = rule.set_occupied
    if rule.note.strip() and rule.note.strip() not in plan.notes:
        plan.notes = (plan.notes + "\n" if plan.notes else "") + rule.note.strip()
        done["note"] = rule.note.strip()
    return done


def take_back(plan: DayPlan, done: dict) -> None:
    """Undo what `apply_extras` set (`done`), only where the day still holds it: a rule sets a field only while it
    is at its default (occupancy automatic, the note not there), so taking back puts the default again. A field a person
    changed since (another value, the note reworded or removed) is theirs: left alone."""
    if "occupied" in done and plan.occupied == done["occupied"]:
        plan.occupied = None
    if done.get("note"):
        plan.notes = without_line(plan.notes, done["note"])


def without_line(notes: str, line: str) -> str:
    """A day's notes without `line`, where it stands as a line of its own (as a rule's note is added); else as they are."""
    if notes == line:
        return ""
    if notes.endswith("\n" + line):
        return notes[: -len(line) - 1]
    if notes.startswith(line + "\n"):
        return notes[len(line) + 1 :]
    if f"\n{line}\n" in notes:
        return notes.replace(f"\n{line}\n", "\n", 1)
    return notes


def is_empty(p: DayPlan) -> bool:
    return (
        p.chapters is None
        and not p.template_id
        and not p.chapter_overrides
        and not p.extra_chapters
        and p.occupied is None
        and not p.notes
        and p.decision is None
    )
