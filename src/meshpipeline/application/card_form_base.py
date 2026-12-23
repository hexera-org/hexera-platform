# Responsibility: WHAT CAN BE SET ON THE CARD AND HOW A ROW IS NAMED AND SAID (split out of application/card_form_edit.py,
#   text unchanged): the settings the card has (SETTINGS), a row's id and places, a value in the card's words, the
#   commands that build, and the mesher a form has set with what it carries out (engineer/settable).
# Owns: SETTINGS, the per-place keys, a row's id (setting_id) and the few readings every part of the card shares.
# Boundaries: pure - no store, no session, no clock. application/card_form_edit.py (the form and its edits) and
#   application/card_details.py (the closed lines) read these; card_form_edit imports them back, so every caller and
#   test reads them where it did.
"""WHAT CAN BE SET ON THE CARD (see application/card_form_edit.py for the form and its edits)."""
from __future__ import annotations

import json
import math
from typing import Any

# ------------------------------------------------------------------------------------------------- what can be set
#: key -> (stage, label, the record's op, its field, unit, range). "mesher" is the record's engine, not a command.
SETTINGS: dict[str, tuple[str, str, str, str, str, dict[str, Any] | None]] = {
    # (the part's own: kept by the part check's stage, never commands - application/card_part)
    "part.unit": ("Part", "Unit", "", "", "", None),
    "part.file": ("Part", "File", "", "", "", None),
    "part.flow": ("Part", "Flow", "", "", "", None),
    "part.reference": ("Part", "Reference length", "", "", "mm", {"gt": 0}),
    "part.opening": ("Openings", "Opening", "", "", "", None),
    "mesher": ("Mesher", "Mesher", "", "", "", None),
    "volume_mesher": ("Mesher", "Volume mesher", "volume_mesher", "algorithm", "", None),
    "elements.kind": ("Elements", "Element type", "elements", "kind", "", None),
    "elements.order": ("Elements", "Order", "elements", "order", "", None),
    "size.base": ("Sizes", "Base size", "size", "size_mm", "mm", {"gt": 0}),
    "size.local": ("Sizes", "Local size", "size", "size_mm", "mm", {"gt": 0}),
    "growth": ("Sizes", "Growth", "growth", "rate", "", {"gt": 1}),
    "refinement": ("Sizes", "Automatic refinement", "auto_refinement", "on", "", None),
    "refinement.points_per_circle": ("Sizes", "Elements round a circle", "auto_refinement", "points_per_circle", "",
                                     {"min": 1, "whole": True}),
    "refinement.through_thickness": ("Sizes", "Elements through thin walls", "auto_refinement",
                                     "elements_through_thickness", "", {"min": 1, "whole": True}),
    "layers.count": ("Layers", "Layers", "layers", "count", "", {"min": 0, "whole": True}),
    "layers.first": ("Layers", "First layer", "layers", "first_mm", "mm", {"gt": 0}),
    "layers.growth": ("Layers", "Layer growth", "layers", "growth", "", {"gt": 1}),
    "layers.total": ("Layers", "Total height", "layers", "total_mm", "mm", {"gt": 0}),
    "flow.direction": ("Flow", "Direction", "flow", "direction", "", None),
    "ground": ("Flow", "On the ground", "ground", "on", "", None),
    # (in the command's own unit: mm, or body lengths along the flow)
    "domain.upstream": ("Far field", "Ahead", "domain", "upstream", "mm", {"gt": 0}),
    "domain.downstream": ("Far field", "Behind", "domain", "downstream", "mm", {"gt": 0}),
    "domain.sides": ("Far field", "Sides", "domain", "sides", "mm", {"gt": 0}),
    "domain.top": ("Far field", "Above and below", "domain", "top", "mm", {"gt": 0}),
}

#: the per-place keys (a setting of a command that names its places)
_PLACED = ("part.opening", "size.local", "refinement", "refinement.points_per_circle", "refinement.through_thickness",
           "layers.count", "layers.first", "layers.growth", "layers.total")

BASE = "size.base"

#: a place that is the whole part, in words
WHOLE = "Whole part"


def _num(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _clean(x: Any) -> Any:
    """A number as the form shows it: a whole float as an int."""
    if isinstance(x, float) and x.is_integer() and abs(x) < 1e15:
        return int(x)
    return x


def _where_key(where: Any) -> str:
    return json.dumps(where, sort_keys=True, default=str)


def effective(controls: Any) -> list[dict[str, Any]]:
    """The commands that build: a later command of the same kind on the same places replaces the earlier, in the order
    each was last set (engineer/controls.latest: what a build is given too)."""
    from meshpipeline.engineer.controls import latest
    return latest(controls)


def place_words(where: Any, names: dict[str, str] | None = None) -> str:
    """Where a setting applies, in the user's terms: the whole part, a group's name, or the places' ids."""
    items = where if isinstance(where, list) else [where] if where else []
    if items == ["all"]:
        return WHOLE
    if all(isinstance(w, str) for w in items):
        named = (names or {}).get(_where_key(sorted(items)))
        if named:
            return named
        return ", ".join(items)
    return "A region" if len(items) == 1 else f"{len(items)} regions"


def _mesher(form: dict[str, Any]) -> tuple[str, str, Any]:
    """(the mesher set, its name as the user reads it, what it carries out: engineer/settable)."""
    from meshpipeline.engineer import settable as ST
    row = _row_of(form, "mesher", None) or {}
    engine = str(row.get("value") or "")
    return engine, _choice_label(row, engine), ST.of(engine, str((form.get("goal") or {}).get("flow") or ""))


def setting_id(key: str, where: Any = None) -> str:
    """A settings row's id: its key, and for a setting on places, the places ("size.local@F12,F13")."""
    if key not in _PLACED or where is None:
        return key
    items = where if isinstance(where, list) else [where]
    return key + "@" + ",".join(w if isinstance(w, str) else json.dumps(w, sort_keys=True) for w in items)


def _said_value(v: Any, unit: str = "") -> str:
    if isinstance(v, bool):
        return "on" if v else "off"
    if isinstance(v, (int, float)):
        txt = f"{v:,}" if isinstance(v, int) and abs(v) >= 10000 else f"{v:g}"
        return f"{txt} {unit}".strip()
    return f"{v} {unit}".strip()


def _choice_label(row: dict[str, Any], v: Any) -> str:
    for c in row.get("allowed") or []:
        if c.get("value") == v and type(c.get("value")) is type(v):
            return str(c.get("label"))
    return _said_value(v, str(row.get("unit") or ""))


def _row_of(form: dict[str, Any], key: str, where: Any) -> dict[str, Any] | None:
    for r in form.get("settings") or []:
        if r.get("key") == key and (key not in _PLACED or _where_key(r.get("where")) == _where_key(where)):
            return r
    return None



def _mesher_data(form: dict[str, Any]) -> tuple[str, str, dict[str, Any] | None]:
    """_mesher() with what the mesher carries out as plain data (each set sorted), for a caller that is not Python."""
    engine, name, table = _mesher(form)
    return engine, name, None if table is None else {
        "rows": sorted(table.rows), "sizes": sorted(table.sizes), "whole": sorted(table.whole),
        "limits": {k: dict(v) for k, v in table.limits.items()}, "details": sorted(table.details), "count": table.count,
        "stack": table.stack}


__all__ = ["BASE", "SETTINGS", "WHOLE", "_PLACED", "_choice_label", "_clean", "_mesher_data", "_num", "_row_of", "_said_value", "_where_key", "effective", "place_words", "setting_id"]
