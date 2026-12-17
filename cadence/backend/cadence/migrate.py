"""Shape changes to stored settings.

Version 0 → 1: occupancy evidence (calendar keywords, the occupied sensor) used to pick between a
guest-day and a vacant-day template. Those become template rules; the vacant-day template becomes
the default (what runs when no rule matches).

Version 1 → 2: the sky's fixed dark / sunny lux thresholds become an ordered list of light levels with bands.

Every step is safe to run again on a document it has already changed, and never raises for a stored value: a
settings file put back from before an upgrade must not wipe what was set since, nor stop the add-on starting.
"""

from __future__ import annotations

import logging
import math

from .models import RuleCondition, Settings, TemplateRule
from .store import Store

log = logging.getLogger(__name__)

KIND_SETTINGS = "settings"
CURRENT = 2


def migrate_settings(store: Store) -> bool:
    """Bring the stored settings document up to the current schema. Returns True if anything changed."""
    raw = store.get(KIND_SETTINGS, "main")
    if raw is None:
        return False
    version = int(raw.get("schema_version") or 0)
    if version >= CURRENT:
        return False
    if version < 1:
        raw = _v0_to_v1(raw)
    if version < 2:
        raw = _v1_to_v2(raw)
    raw["schema_version"] = CURRENT
    store.put(KIND_SETTINGS, "main", Settings(**raw).model_dump())
    log.info("settings migrated to schema %s", CURRENT)
    return True


def _v0_to_v1(raw: dict) -> dict:
    out = dict(raw)
    rules = list(out.get("rules") or [])
    default = out.get("default_template_id")
    vacant = out.pop("vacant_template_id", None)
    keywords = [k for k in (out.pop("calendar_keywords", None) or []) if str(k).strip()]
    occupied_entity = out.pop("occupied_entity", None)
    calendars = out.get("calendars") or []
    if calendars or occupied_entity:
        # Days with evidence of guests ran the guest template; everything else ran the vacant one (or nothing).
        if calendars:
            rules.append(
                TemplateRule(
                    id="guests_on_calendar",
                    name="Guests on the calendar",
                    template_id=default,
                    conditions=[RuleCondition(kind="calendar", match="contains", terms=keywords)],
                    set_occupied=True,
                ).model_dump()
            )
        if occupied_entity:
            rules.append(
                TemplateRule(
                    id="occupied_sensor",
                    name="Occupied sensor",
                    template_id=default,
                    conditions=[RuleCondition(kind="entity", entity_id=occupied_entity, state="on")],
                    set_occupied=True,
                ).model_dump()
            )
        out["default_template_id"] = vacant
    out["rules"] = rules
    return out


def _lux(v: object, default: float) -> float:
    """An old threshold as a positive number of lux; missing, zero, negative or not a number is the default."""
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return default
    try:
        x = float(v)
    except ValueError:
        return default
    return x if math.isfinite(x) and x > 0 else default


def _v1_to_v2(raw: dict) -> dict:
    out = dict(raw)
    sky = dict(out.get("sky") or {})
    dark_lux = _lux(sky.pop("dark_lux", None), 30.0)
    sunny_lux = _lux(sky.pop("sunny_lux", None), 400.0)
    for gone in ("hysteresis_pct", "min_dwell_minutes"):
        sky.pop(gone, None)
    if sky.get("levels"):
        # Levels already there: this ran before, and the document came back marked as version 1 (an older page still
        # open, a settings file put back). They are the owner's, and stay as they are.
        out["sky"] = sky
        return out
    # The old single thresholds become bands around them: the cloudy band spans a third to three times the dark
    # threshold, the sunny band a quarter either side of the sunny one. Bands never overlap.
    c_low, c_high = dark_lux / 3, dark_lux * 3
    s_low, s_high = sunny_lux * 0.75, sunny_lux * 1.25
    if c_high > s_low:
        c_high = s_low
    if c_low >= c_high:
        c_low = c_high / 3
    sky["levels"] = [
        {"key": "dark", "name": "Dark"},
        {"key": "cloudy", "name": "Cloudy", "low": c_low, "high": c_high, "slide": True},
        {"key": "sunny", "name": "Sunny", "low": s_low, "high": s_high},
    ]
    out["sky"] = sky
    return out
