# Responsibility: THE CARD AS A FORM (brief item 5; Areen's feedback 2, 21 Dec: "Save, then Proceed"): the part's one live
#   card as a structured form - goal, settings, limits, variables, outputs - derived from the plan as it really is, with
#   the values as saved; the user's edits are local to the page until Save, which checks every row (a value that can't
#   work is said on its own row), writes the same card at its next revision, and keeps what changed for Opus.
# Owns: the form's derivation (Opus's record, a study's record, a family's proposal), the edit ops and their per-row
#   checks, the saved-changes log beside the card, taking a saved change into Opus's record (commands whose source is the
#   card) and the words Opus reads of it on its NEXT turn.
# Boundaries: a Save adds nothing to the chat: no message is stored, no Opus turn is started, nothing is pushed into the
#   chat - only the card's own push (card_rule.push_changed). The card record and its revisions are card_rule's; the press
#   is card_press's (only Proceed starts a mesh, and it builds the latest saved revision). Nothing here invents a value:
#   a setting the plan does not have is not on the form; a route default is shown only where the route's constant says
#   it. A family's or study's range is shown, not edited here: only Opus can change those plans (they are measured and
#   sized when proposed), so Proceed could not build an edited range exactly.
# Collaborates with: application/card_rule.py (the record, put_up form=), application/card_press.py (save_card),
#   application/engineer_chat.py (_plan_card derives the form; _talk takes saved changes), engines/fea_engineer.py (the
#   build takes them before it builds), engineer/ws_tools/card_saved.py (the next turn's context), engineer/controls.py
#   (FROM_CARD), contracts/workspace.CardForm (the shape).
"""THE CARD AS A FORM.

The form (contracts/workspace.CardForm) is derived where the plan is: Opus's record (plan_form, at every turn's end, with
the card's own put_up), a study (study_form) or a family (family_form). Every row has an `id`, and `saved` maps each id to
its value as saved at the form's `revision`, so the page can tell what differs from the saved card. A Save is a list of
ops (the page's diff against the saved values):

    {"op": "set", "key": "size.base", "value": 2.0}                 a setting (key + where name it)
    {"op": "set", "key": "layers.count", "where": ["all"], "value": 5}
    {"op": "add_limit", "metric": "min_quality", "value": 0.2}       adds a limit, or changes the one there
    {"op": "remove_limit", "metric": "max_aspect_ratio"}
    {"op": "add_local_size", "where": ["F12", "F13"], "value": 0.5}  a size on faces / parts / edges
    {"op": "remove_local_size", "where": ["F12", "F13"]}
    {"op": "tick_output", "format": "unv", "ticked": true}

A saved change goes into Opus's record as commands (source from card) at the next turn or build that reads the record
(take); the next turn reads what was saved, as context.
"""
from __future__ import annotations

import copy
import json
import logging
import math
import re
import time
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from meshpipeline.application import card_details as DETAILS
from meshpipeline.engineer import bodies as BODIES
from meshpipeline.engineer import record as REC

logger = logging.getLogger(__name__)

#: the saved-changes log, beside the card record
LOG = "card_changes.json"
MAX_LOG = 60
#: the rows changed on the page and not saved yet, beside it
HAND, MAX_HAND = "card_in_hand.json", 40
#: ops one Save may carry
MAX_OPS = 40
OPS = ("set", "add_limit", "remove_limit", "add_local_size", "remove_local_size", "set_detail", "remove_detail", "tick_output")
#: what Opus is told of the user's Saves, kept in its record until its next turn reads it
SAID = "card_saved"


class EditError(ValueError):
    """An edit the card does not take, in plain words for the user."""


class RowErrors(ValueError):
    """A Save with values that can't work: one entry per row - its `id` (the form's row id, or the new row's), the op's
    place in the Save (`op`) and `why`, a few plain words."""

    def __init__(self, rows: list[dict[str, Any]]):
        super().__init__("; ".join(str(r.get("why")) for r in rows))
        self.rows = rows


# ------------------------------------------------------------------------------------------------- what can be set
#: key -> (stage, label, the record's op, its field, unit, range). "mesher" is the record's engine, not a command.
SETTINGS: dict[str, tuple[str, str, str, str, str, dict[str, Any] | None]] = {
    # (the part's own: kept by the part check's stage, never commands - application/card_part)
    "part.unit": ("Part", "Unit", "", "", "", None),
    "part.file": ("Part", "File", "", "", "", None),
    "part.flow": ("Part", "Flow", "", "", "", None),
    "part.reference": ("Part", "Reference length", "", "", "mm", {"gt": 0}),
    "part.up": ("Part", "Up", "", "", "", None),
    "part.air": ("Part", "Air box", "", "", "", None),
    "part.holes": ("Openings", "Plate holes", "", "", "", None),
    "part.opening": ("Openings", "Opening", "", "", "", None),
    "part.gaps": ("Openings", "Close gaps up to", "", "", "mm", {"min": 0}),
    "mesher": ("Mesher", "Mesher", "", "", "", None),
    "mesh_as": ("Mesher", "Mesh as", "mesh_as", "as", "", None),
    "mesh_as.thickness": ("Mesher", "Sheet thickness", "mesh_as", "thickness_mm", "mm", {"gt": 0}),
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
#: the ways a flow can run, as set_flow takes them
_FLOWS = ("+x", "-x", "+y", "-y", "+z", "-z")
#: the per-place keys (a setting of a command that names its places)
_PLACED = ("part.opening", "mesh_as", "mesh_as.thickness", "size.local", "refinement", "refinement.points_per_circle", "refinement.through_thickness",
           "layers.count", "layers.first", "layers.growth", "layers.total")
#: a limit's metric -> (label, operator, unit, range). The quality ones are engineer/controls.QUALITY_LIMITS (each kept
#: within what its check takes); "elements" is the count target (aimed at, never exact: "~").
LIMITS: dict[str, tuple[str, str, str, dict[str, Any]]] = {
    "min_quality": ("Min element shape", ">=", "", {"gt": 0, "max": 1}),
    # (an aspect ratio is 1 at best, in gmsh and in checkMesh alike: a limit under 1 is one no mesh can keep)
    "max_aspect_ratio": ("Max aspect ratio", "<=", "", {"min": 1}),
    "max_growth": ("Max size ratio", "<=", "", {"gt": 1}),
    "max_skewness": ("Max skewness", "<=", "", {"gt": 0}),
    "max_non_ortho": ("Max non-orthogonality", "<=", "°", {"gt": 0, "lt": 90}),
    "elements": ("Elements", "~", "", {"min": 1, "whole": True}),
}
COUNT = "elements"
BASE = "size.base"
#: what the base size is round a body: its cells grow away from it to the far field's own largest (in a part it is the
#: size of every cell not asked finer, as in a solid)
ON_THE_BODY = "Size on the body"
#: a place that is the whole part, in words
WHOLE = "Whole part"
#: the two heights a stack of layers can be given by: the one set last is the one built
_HEIGHTS = {"layers.first": "layers.total", "layers.total": "layers.first"}
#: the words of a solver file the FEA route writes, by its suffix
FILE_WORDS = {"inp": "Abaqus / CalculiX .inp", "bdf": "Nastran .bdf", "cdb": "Ansys .cdb", "msh": "gmsh .msh",
              "unv": "I-DEAS universal .unv", "k": "LS-DYNA .k", "med": "MED", "cgns": "CGNS"}
_OP_WORDS = {"<=": "≤", ">=": "≥", "<": "<", ">": ">", "==": "=", "~": "about"}
_PLACE_RE = re.compile(r"^[FPE]\d+$")


def _nth(key: str) -> int:
    """Where a row stands on the card: in SETTINGS' order, one it does not have last."""
    return next((i for i, k in enumerate(SETTINGS) if k == key), len(SETTINGS))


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


def _last(controls: list[dict[str, Any]], op: str, where: Any = None, *, any_where: bool = False) -> dict | None:
    for c in reversed(controls):
        if c.get("op") == op and (any_where or _where_key(c.get("where")) == _where_key(where)):
            return c
    return None


def why_of(c: Mapping[str, Any], field: str) -> dict[str, Any]:
    """WHY OPUS SET THIS OF HOW THE FLOW MEETS THE PART (Areen, 23 Dec: it looks at the part and sets everything, and the card says
    from what): {"why": its own line, "check": the pictures left it open}, for the row; {} for one the user gave, or on a
    line without a reason of Opus's."""
    from meshpipeline.engineer.controls import FROM_PICTURES
    src = (c.get("sources") or {}).get(field) or {}
    if src.get("from") not in (FROM_PICTURES, "derived"):
        return {}
    said = " ".join(str(src.get("why") or src.get("how") or "").split())
    return {**({"why": said[0].upper() + said[1:]} if said else {}), **({"check": True} if src.get("sure") is False else {})}


def group_names(controls: Any) -> dict[str, str]:
    """The user's / Opus's group names: the places' key -> the name (op group)."""
    names: dict[str, str] = {}
    for c in controls or []:
        if isinstance(c, dict) and c.get("op") == "group" and c.get("name"):
            places = [*(c.get("faces") or []), *(c.get("parts") or [])]
            names[_where_key(sorted(str(p) for p in places))] = str(c["name"])
    return names


def place_words(where: Any, names: dict[str, str] | None = None, said: Mapping[str, str] | None = None) -> str:
    """Where a setting applies, in the user's terms: the whole part, a group's name, what a place is called (`said`), or its id."""
    items = where if isinstance(where, list) else [where] if where else []
    if items == ["all"]:
        return WHOLE
    if all(isinstance(w, str) for w in items):
        named = (names or {}).get(_where_key(sorted(items)))
        if named:
            return named
        return ", ".join((said or {}).get(w, w) for w in items)
    return "A region" if len(items) == 1 else f"{len(items)} regions"


def _choice(value: Any, label: str) -> dict[str, Any]:
    return {"value": value, "label": label}


def _setting(key: str, value: Any, *, editable: bool, allowed: list[dict] | None = None, where: Any = None,
             place: str = "", removable: bool = False, unit: str | None = None) -> dict[str, Any]:
    stage, label, _op, _field, own_unit, rng = SETTINGS[key]
    unit = own_unit if unit is None else unit
    row: dict[str, Any] = {"stage": stage, "key": key, "label": label, "value": _clean(value), "unit": unit,
                           "editable": bool(editable)}
    if allowed is not None:
        row["allowed"] = allowed
    if rng is not None and allowed is None:
        row["range"] = dict(rng)
    if where is not None:
        row["where"] = list(where)
        row["place"] = place
    if removable:
        row["removable"] = True
    return row


def base_label(form: dict[str, Any]) -> str:
    """The base size's name on this card: round a body it is the size on the body alone."""
    goal = form.get("goal") or {}
    return ON_THE_BODY if goal.get("analysis") == "cfd" and goal.get("flow") == "external" else SETTINGS[BASE][1]


def _limit(metric: str, value: Any, *, removable: bool = True, label: str = "", op: str = "", unit: str = "") -> dict:
    spec = LIMITS.get(metric)
    return {"metric": metric, "label": label or (spec[0] if spec else metric), "op": op or (spec[1] if spec else "<="),
            "value": _clean(value), "unit": unit if unit or not spec else spec[2], "removable": bool(removable)}


def _limit_choice(metric: str) -> dict[str, Any]:
    label, op, unit, rng = LIMITS[metric]
    return {"metric": metric, "label": label, "op": op, "unit": unit, "range": dict(rng)}


# ------------------------------------------------------------------------------------- the plan's line agrees
def _set_numbers(controls: Any) -> dict[str, float]:
    """Every number the commands set that has a row or a limit on the card, by its command, places and field."""
    fields = {(op, field) for _s, _l, op, field, _u, rng in SETTINGS.values() if op and rng}
    fields |= {("quality_limits", k) for k in LIMITS} | {("count_target", "elements")}
    out = {}
    for c in effective(controls):
        for op, field in fields:
            if c.get("op") == op and _num(c.get(field)) is not None:
                out[json.dumps([op, c.get("where"), field], sort_keys=True, default=str)] = float(_num(c[field]) or 0)
    return out


def _gone(text: str, was: dict[str, float], now: dict[str, float]) -> list[float]:
    """The numbers the text says that were set then and are set nowhere now."""
    from meshpipeline.engineer import numbers as NUM
    said = list(NUM.values(text))
    left = [v for k, v in was.items() if now.get(k) != v and v not in now.values()]
    return [v for v in dict.fromkeys(left) if any(math.isclose(v, x, rel_tol=1e-6) for x in said)]


def plan_line_off(text: str, controls: Any, was: Any, since: Any = ()) -> str:
    """WHAT THE PLAN'S LINE STILL SAYS THAT THE COMMANDS DO NOT, in words; "" when they agree. The line is Opus's text,
    written beside its commands (`was`: as they were then), and no code reads its words: only a number that was set when
    it was written and is set nowhere now, or a choice the user changed on the card after it (`since`: those Saves, in
    words, and what is set otherwise about the part - 22 Dec, two openings changed on the part and the line above them
    still named the old ones), makes an older
    line say one mesh while another is built."""
    if not str(text or "").strip():
        return ""
    gone = _gone(str(text), _set_numbers(was), _set_numbers(controls)) if was is not None else []
    return "; ".join([*(f"{_clean(v)} is not set any more" for v in gone), *(f"changed since: {w}" for w in since or ())])


def numbers_not_set(text: str, form: dict[str, Any], part: dict[str, Any] | None = None) -> list[str]:
    """THE NUMBERS A PLAN'S LINE SAYS THAT ITS CARD DOES NOT (a wall size was in the line, among no command and
    not on the card; the mesh had another there, and the run ended short of a thing nobody had set).
    The card is every row, limit and closed line of `form`, and the part's and the far field's own (`part`); a length
    counts in the unit the line gives it in."""
    from meshpipeline.application import card_part as CARD
    from meshpipeline.engineer import numbers as NUM
    form = with_live(form, CARD.live_rows(None, form, part))
    on: list[float] = []
    for r in [*(form.get("settings") or []), *DETAILS.rows(form), *(form.get("limits") or [])]:
        got = [*NUM.values(r.get("value"))]
        on += [*got, *NUM.values(r.get("place")), *NUM.values(r.get("lengths_mm"))]
        if r.get("unit") == "mm" or r.get("lengths_mm"):
            on += [v * k for v in (*got, *NUM.values(r.get("lengths_mm"))) for k in (1e-3, 0.1, 1e3)]
    on += [v for d in form.get("details") or [] for i in d["items"] for v in NUM.values(i.get("place"))]
    return list(dict.fromkeys(NUM.unknown(str(text or ""), on)))


def plan_line(s: dict[str, Any]) -> str:
    """The plan's line as the card may show it: Opus's words, or "" when its commands say otherwise (the rows say what is
    built)."""
    text = str(s.get("card_plan") or "").strip()
    return "" if plan_line_off(text, s.get("controls"), s.get("card_plan_controls"), s.get("card_plan_since")) else text


#: the card's row that is Opus's own line about the plan; every other thing on the card is a row of its form
PLAN_LINE = "Plan"
#: the rows that say what makes the mesh, not what the mesh is
ENGINES = ("mesher", "volume_mesher")


def without_line(row: dict[str, Any]) -> dict[str, Any]:
    """The card without Opus's line about it: what the line may speak of has changed, and the rows say the plan."""
    form = row.get("form")
    return {**row, "rows": [r for r in row.get("rows") or [] if not r or r[0] != PLAN_LINE],
            "form": {**form, "goal": {**(form.get("goal") or {}), "text": ""}} if form else form}


def said_rows(form: dict[str, Any] | None) -> list[list[str]]:
    """THE FORM IN WORDS, a [label, value] row each: every setting with its place, the limits, the closed lines and the
    files. What Opus is told the card says, and what the conversation keeps of a card that was started."""
    form = form or {}
    out = [[f"{r.get('label')}, {r['place']}" if r.get("place") and r["place"] != WHOLE else str(r.get("label")),
            _choice_label(r, r.get("value")) + (f" ({r['assumed']})" if r.get("assumed") else "")]
           for r in form.get("settings") or [] if r.get("value") not in (None, "")]
    out += [[str(x.get("label")), f"{_OP_WORDS.get(str(x.get('op')), x.get('op'))} {_said_value(x.get('value'), str(x.get('unit') or ''))}"]
            for x in form.get("limits") or []]
    out += [[str(d.get("label")), str(d.get("says"))] for d in form.get("details") or []]
    files = [str(o.get("label")) for o in form.get("outputs") or [] if o.get("ticked")]
    return [*out, *([["Files", ", ".join(files)]] if files else [])]


def told_rows(row: dict[str, Any] | None, session_id: str = "") -> list[list[Any]]:
    """THE CARD AS ITS PAGE DRAWS IT, a [label, value, by_user] row each: Opus's line while it stands, then every row, the
    part's own and a flow's direction, ground and far field among them (application/card_part.live_rows); of a card that was
    started, what it said when its Proceed was pressed. `by_user`: the user set that value on the card and it still stands.
    What Opus is told of the card in any turn, a build's too, is this. Never raises: the kept rows then."""
    from meshpipeline.application import card_part as CARD
    if not row:
        return []
    form = row.get("form") or {}
    own = [[str(r[0]), str(r[1])] for r in row.get("rows") or [] if isinstance(r, list | tuple) and len(r) >= 2]
    record = [list(r) for r in (row.get("record") or {}).get("rows") or [] if len(r) >= 2]
    if not form.get("settings"):
        return [[a, b, False] for a, b, *_ in record or own]
    mine: set[str] = set()
    try:
        part = row.get("part") if row.get("kind") == "plan" else CARD.part_of(str(session_id)) if session_id else None
        shown = with_live(form, CARD.live_rows(None, form, part))
        mine = _set_by_user(shown, session_id)
        if row.get("kind") in ("study", "family"):
            from meshpipeline.application import card_builds as BUILDS
            shown = BUILDS.page(form, CARD.live_rows(None, form, part))
        form = shown
    except Exception:  # noqa: BLE001 - the rows as they are kept, without the ones read beside them
        logger.warning("card form: the card's rows were not read as drawn - session=%s", session_id, exc_info=True)
    return [[a, b, a in mine] for a, b, *_ in record or [*own, *said_rows(form)]]


def _set_by_user(form: dict[str, Any], session_id: str) -> set[str]:
    """The labels of the rows whose value is the one the user's own Save gave them (the saved log): one Opus set anew since
    is Opus's."""
    last: dict[str, Any] = {}
    for change in _log(session_id) if session_id else []:
        for op in change.get("ops") or []:
            at = f"limit:{op['metric']}" if op.get("metric") else setting_id(str(op["key"]), op.get("where")) if op.get("key") else ""
            if at:
                last[at] = op.get("value")

    def stands(r: dict[str, Any]) -> bool:
        said, now = last.get(str(r.get("id"))), r.get("value")
        a, b = _num(said), _num(now)
        return str(said) == str(now) if a is None or b is None else a == b
    rows = [r for r in form.get("settings") or [] if r.get("id") in last and stands(r)]
    limits = [x for x in form.get("limits") or [] if x.get("id") in last and stands(x)]
    return {r[0] for r in said_rows({"settings": rows, "limits": limits})}


def record_of(row: dict[str, Any], form: dict[str, Any] | None) -> dict[str, Any] | None:
    """WHAT A CARD SAID WHEN ITS PROCEED WAS PRESSED, kept with it: Opus's line while it still holds (a Save takes it
    off), then the form in words as it was on screen (`form`: with the rows read live). `short`: its one line, closed.
    None for a card whose rows are not a form's."""
    from meshpipeline.application.card_details import row_words
    if form is None or not form.get("settings"):
        return None
    line = [r for r in row.get("rows") or [] if r and r[0] == PLAN_LINE]
    # (what it is made of and how fine; which mesher makes it is in the rows)
    own = [r for r in form["settings"] if not str(r.get("key")).startswith("part.") and r.get("key") not in ENGINES and not r.get("assumed")]
    return {"rows": [*line, *said_rows(form)],
            "short": line[0][1] if line else ", ".join(w for w in map(row_words, own[:6]) if w)}


# ----------------------------------------------------------------------------------------------- the plan's form
def _engines(purpose: str, flow: str = "") -> list[dict[str, Any]]:
    """The meshers that make this mesh: of a flow, those that build it (engineer/settable: a passage mesher has no far
    field)."""
    from meshpipeline.engineer import catalog as CAT
    from meshpipeline.engineer import settable as ST
    return [_choice(n, str(e.get("name_user_reads") or n)) for n, e in CAT.ENGINES.items()
            if purpose in (e.get("purposes") or []) and (purpose != "cfd" or not flow or (n, flow) in ST.MESHERS)]


def _outputs(engine: str, controls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The files the build writes: the FEA route's decks and mesh always, an extra solver file when ticked; a flow mesh's
    downloads. None known for any other route."""
    from pathlib import Path
    if engine == "gmsh":
        from meshpipeline.engineer.controls import EXPORT_FORMATS, EXPORTS_BUILT
        from meshpipeline.engines.bucket_files import DECKS, FEA_MESH
        fixed = [Path(f).suffix.lstrip(".") for f in (*DECKS, FEA_MESH)]
        fixed = [f for f in dict.fromkeys(fixed) if f not in EXPORT_FORMATS]
        ex = _last(controls, "exports", any_where=True) or {}
        ticked = {str(f).lower() for f in ex.get("formats") or []}
        return ([{"format": f, "label": FILE_WORDS.get(f, f".{f}"), "ticked": True, "editable": False} for f in fixed]
                + [{"format": f, "label": FILE_WORDS.get(f, f".{f}"), "ticked": f in ticked, "editable": True}
                   for f in EXPORTS_BUILT])
    from meshpipeline.engines import cfd_exports as CX
    if engine in CX.ENGINES:
        left = set((_last(controls, "exports", any_where=True) or {}).get("leave_out") or [])
        return [{"format": key, "label": label.split(" - ")[0], "ticked": key not in left, "editable": True}
                for key, _file, label in CX.EXPORT_ARTIFACTS]
    return []


def options(key: str, purpose: str, flow: str = "") -> list[dict[str, Any]]:
    """What a setting with a choice may be ([] for one that takes a number): `purpose` "fea" or "cfd", and a flow's way."""
    from meshpipeline.engineer import mesh_as as MA
    from meshpipeline.engineer.routes.gmsh_fea import ELEMENT_KINDS, VOLUME_MESHERS
    return {"mesh_as": lambda: [_choice(k, v) for k, v in (MA.KINDS if purpose == "fea" else MA.FLOW_KINDS).items()],
            "mesher": lambda: _engines(purpose, flow),
            "volume_mesher": lambda: [_choice(k, {"hxt": "HXT"}.get(k, k.capitalize())) for k in VOLUME_MESHERS],
            # (a solid's and a sheet's: _as_meshed leaves the ones that what the part is meshed as has)
            "elements.kind": lambda: [_choice(k, k.replace("_", " ").capitalize()) for k in (*ELEMENT_KINDS, *MA.SHEET_ELEMENTS)],
            "elements.order": lambda: [_choice(1, "Linear"), _choice(2, "Quadratic")],
            "refinement": lambda: [_choice(True, "On"), _choice(False, "Off")],
            "flow.direction": lambda: [_choice(d, d.replace("-", "\u2212")) for d in _FLOWS],
            "ground": lambda: [_choice(True, "Yes"), _choice(False, "No")]}.get(key, list)()


def _gmsh_rows(ctl: list[dict[str, Any]], facts: Any) -> list[dict[str, Any]]:
    """What the FEA solid route builds with when nothing is set too: its volume mesher, element type and order (the
    route's own answers)."""
    from meshpipeline.engineer.routes.gmsh_fea import DEFAULT_ORDER, ELEMENT_KINDS, default_mesher
    vm, el = (_last(ctl, op, any_where=True) or {} for op in ("volume_mesher", "elements"))
    return [{**_setting("volume_mesher", str(vm.get("algorithm") or default_mesher(facts)), editable=True,
                        allowed=options("volume_mesher", "fea")), **({} if vm.get("algorithm") else {"unset": True})},
            _setting("elements.kind", str(el.get("kind") or ELEMENT_KINDS[0]), editable=True,
                     allowed=options("elements.kind", "fea")),
            _setting("elements.order", int(_num(el.get("order")) or DEFAULT_ORDER), editable=True,
                     allowed=options("elements.order", "fea"))]


def _wall(facts: Any, part: str) -> float | None:
    """A part's own wall, mm, when all of its walls are one thickness (the scene's measured faces); None when they differ
    or none was measured."""
    rows = [f for f in (facts.get("faces") or [] if isinstance(facts, dict) else [])
            if _num(f.get("thickness_mm")) and (part == "all" or part in (f.get("parts") or []))]
    if not rows:
        return None
    rows.sort(key=lambda f: float(f["thickness_mm"]))
    area = [float(f.get("area_mm2") or 0.0) for f in rows]
    half, at = sum(area) / 2, 0.0
    mid = float(rows[-1]["thickness_mm"])
    for f, a in zip(rows, area, strict=True):
        at += a
        if at >= half:
            mid = float(f["thickness_mm"])
            break
    near = sum(a for f, a in zip(rows, area, strict=True) if abs(float(f["thickness_mm"]) - mid) <= 0.05 * mid)
    return float(f"{mid:.4g}") if near >= 0.8 * sum(area) else None


def _mesh_as_rows(ctl: list[dict[str, Any]], facts: Any, place: Any) -> list[dict[str, Any]]:
    """WHAT THE PART IS MESHED AS (engineer/mesh_as): the whole part's row, one for every part set by itself, and the
    sheet's thickness beside each that is a sheet - the one set, else the CAD's own wall."""
    from meshpipeline.engineer import mesh_as as MA
    mine = [c for c in ctl if c.get("op") == "mesh_as"]
    if not any(c.get("where") == ["all"] for c in mine):
        mine = [{"op": "mesh_as", "where": ["all"], "as": MA.SOLID}, *mine]
    rows = []
    for c in mine:
        where = list(c.get("where") or ["all"])
        rows.append(_setting("mesh_as", str(c.get("as") or MA.SOLID), editable=True, where=where, place=place(where),
                             allowed=options("mesh_as", "fea")))
        given = _num(c.get("thickness_mm"))
        wall = given or (_wall(facts, where[0]) if len(where) == 1 else None)
        if wall is not None:
            rows.append({**_setting("mesh_as.thickness", wall, editable=True, where=where, place=place(where)),
                         **({} if given else {"unset": True})})
    return rows


#: what a row keeps for the card's own use: `unset` - nobody set it, it says what is built with nothing set
ROW_KEPT = ("set_value", "shown_for", "unset")


def _within(row: dict[str, Any], allowed: Any) -> None:
    """The row's value among those this kind of mesh has: the one set comes back with a kind that has it (nothing else on
    the card changes when "Mesh as" does)."""
    if "set_value" in row and row["value"] == row.get("shown_for"):
        row["value"] = row["set_value"]
    row.pop("set_value", None)
    row.pop("shown_for", None)
    if row["value"] not in allowed:
        row["set_value"], row["shown_for"], row["value"] = row["value"], next(iter(allowed)), next(iter(allowed))


def _as_meshed(rows: list[dict[str, Any]], held: list[dict[str, Any]]) -> None:
    """The rows that follow what the part is meshed as, put right in place: a thickness beside a solid goes to `held`; an
    all-sheet part has no volume mesher and its elements are quads or triangles, first order."""
    from meshpipeline.engineer import mesh_as as MA
    from meshpipeline.engineer.routes.gmsh_fea import ELEMENT_KINDS
    kinds = {_where_key(r.get("where")): r["value"] for r in rows if r["key"] == "mesh_as"}
    if not kinds:
        return
    flat = set(kinds.values()) <= {MA.SHEET, MA.LEAVE_OUT, *MA.PLANE}
    for r in list(rows):
        if r["key"] == "mesh_as" and r.get("where") == ["all"]:
            r["allowed"] = [k for k in r["allowed"] if k["value"] != MA.LEAVE_OUT]
        elif (r["key"] == "mesh_as.thickness" and kinds.get(_where_key(r.get("where"))) not in (*MA.THIN, *MA.PLANE)) \
                or (r["key"] == "volume_mesher" and flat):
            rows.remove(r)
            held.append(r)
        elif r["key"] == "elements.kind":
            allowed = MA.SHEET_ELEMENTS if flat else ELEMENT_KINDS
            r["allowed"] = [_choice(k, k.replace("_", " ").capitalize()) for k in allowed]
            _within(r, allowed)
        elif r["key"] == "elements.order":
            linear = flat and not set(kinds.values()) & set(MA.PLANE)
            r["allowed"] = [_choice(1, "Linear")] + ([] if linear else [_choice(2, "Quadratic")])
            _within(r, [1] if linear else [1, 2])


def plan_form(s: dict[str, Any], *, purpose: str, facts: Any = None, flow: str = "") -> dict[str, Any]:
    """THE PLAN'S FORM, from Opus's record as it stands (`s`: engineer/session's s): what it is for, the mesher, the
    element type and order, the sizes, refinement, layers, the limits, the files. Only what the record has (and, on the
    gmsh FEA route, the element type / order / volume mesher the route builds when none is set, the
    route's own answer: `facts`, the part's scene facts, name the mesher this kind of part gets), and of that only what
    the mesher carries out (_fit). `flow`: round the part or through it."""
    from meshpipeline.engineer.controls import one_size
    purpose = "cfd" if str(purpose or "").startswith("cfd") else "fea"
    engine = str(s.get("engine") or "")
    ctl = effective(one_size(list(s.get("controls") or []))[0])
    names = {**(s.get("names") or {}), **group_names(s.get("controls"))}
    parts = {str(p.get("id")) for p in (facts.get("parts") or [] if isinstance(facts, dict) else []) if isinstance(p, dict)}
    # (before an assembly is joined its bodies have ids nobody but Opus reads)
    bodies = BODIES.said_all(facts["parts"]) if BODIES.as_drawn(facts) else {}

    def place(where: Any) -> str:
        whole = parts and isinstance(where, list) and parts <= {w for w in where if isinstance(w, str)}
        return WHOLE if whole else place_words(where, names, bodies)
    settings: list[dict[str, Any]] = [_setting("mesher", engine, editable=True, allowed=_engines(purpose, flow))]
    goal = {"analysis": purpose, "text": plan_line(s), **({"flow": flow} if purpose == "cfd" and flow else {})}
    form: dict[str, Any] = {"version": 1, "goal": goal, "settings": settings, "limits": [], "limit_choices": [],
                            "add_local_size": False, "variables": [], "outputs": []}
    el = _last(ctl, "elements", any_where=True) or {}
    if purpose == "fea":
        settings += _mesh_as_rows(ctl, facts, place)
        settings += _gmsh_rows(ctl, facts)
    elif el.get("kind"):
        # (a flow mesh's cell shapes come with its engine: said where they are asked for, not changed here)
        settings.append(_setting("elements.kind", str(el["kind"]), editable=False))
    if purpose == "cfd":
        from meshpipeline.engineer.mesh_as import SOLID
        flat = _last(ctl, "mesh_as", any_where=True) or {}
        settings.append(_setting("mesh_as", str(flat.get("as") or SOLID), editable=True, where=["all"], place=place(["all"]),
                                 allowed=options("mesh_as", "cfd")))
        if _num(flat.get("thickness_mm")):
            settings.append(_setting("mesh_as.thickness", _num(flat["thickness_mm"]), editable=True, where=["all"], place=place(["all"])))
    if purpose != "fea":
        # (set all the same: named as not used, `_fit`. Flow cells are linear)
        vm = _last(ctl, "volume_mesher", any_where=True) or {}
        for key, v in (("volume_mesher", vm.get("algorithm")), ("elements.order", int(_num(el.get("order")) or 1))):
            if v and v != 1:
                settings.append(_setting(key, v, editable=True, allowed=options(key, "fea")))
    for c in ctl:
        op, where = c.get("op"), c.get("where")
        if op == "size" and _num(c.get("size_mm")) is not None:
            if where == ["all"]:
                settings.append({**_setting(BASE, _num(c["size_mm"]), editable=True), "label": base_label(form)})
            else:
                settings.append(_setting("size.local", _num(c["size_mm"]), editable=True, where=where,
                                         place=place(where), removable=True))
        elif op == "growth" and _num(c.get("rate")) is not None:
            settings.append(_setting("growth", _num(c["rate"]), editable=True))
        elif op == "auto_refinement" and isinstance(c.get("on"), bool):
            w = where or ["all"]
            settings.append(_setting("refinement", c["on"], editable=True, where=w, place=place(w),
                                     allowed=options("refinement", purpose)))
            for key, field in (("refinement.points_per_circle", "points_per_circle"),
                               ("refinement.through_thickness", "elements_through_thickness")):
                if _num(c.get(field)) is not None:
                    settings.append(_setting(key, int(_num(c[field]) or 0), editable=True, where=w, place=place(w)))
        elif op == "layers":
            for key in ("layers.count", "layers.first", "layers.growth", "layers.total"):
                v = _num(c.get(SETTINGS[key][3]))
                if v is not None:
                    settings.append(_setting(key, int(v) if key == "layers.count" else v, editable=True, where=where,
                                             place=place(where)))
        elif op == "flow" and c.get("direction") in _FLOWS:
            settings.append({**_setting("flow.direction", c["direction"], editable=True,
                                        allowed=options("flow.direction", purpose)), **why_of(c, "direction")})
        elif op == "ground" and isinstance(c.get("on", True), bool):
            settings.append({**_setting("ground", c.get("on", True), editable=True, allowed=options("ground", purpose)),
                             **why_of(c, "on")})
        elif op == "domain":
            # (every box here reaches the same distance above and below, `top` before `bottom`, and a ground is the
            # box's floor: one row)
            above = c.get("top") if _num(c.get("top")) is not None else c.get("bottom")
            for key in [k for k in SETTINGS if k.startswith("domain.")]:
                v = _num(above if key == "domain.top" else c.get(SETTINGS[key][3]))
                if v is not None:
                    field = SETTINGS[key][3]
                    settings.append({**_setting(key, v, editable=True, unit="body lengths" if c.get("unit") == "lengths" else "mm"),
                                     **why_of(c, field if c.get(field) is not None else "bottom")})
    ql = _last(ctl, "quality_limits", any_where=True) or {}
    form["limits"] = [_limit(k, _num(ql[k])) for k in LIMITS if k != COUNT and _num(ql.get(k)) is not None]
    ct = _last(ctl, "count_target", any_where=True) or {}
    if _num(ct.get("elements")) is not None:
        form["limits"].append(_limit(COUNT, int(_num(ct["elements"]) or 0)))
    form["outputs"] = _outputs(engine, ctl)
    form["places"] = {_where_key(r["where"]): r["place"] for r in settings if r.get("where")}
    return with_commands(form, s, facts)


def with_facts(form: dict[str, Any], s: dict[str, Any], *, purpose: str, facts: Any, flow: str = "") -> dict[str, Any] | None:
    """THE WAITING PLAN WITH MORE OF ITS PART MEASURED (the plan was made on the part's basics): the same form with what comes
    from the part's facts as they are now - a thin part's own wall, the mesher a build takes when none is set, which parts
    meet. None when nothing of it changed, or when the record sets anything otherwise than this card does: what somebody
    set is never touched here."""
    def is_set(f: dict[str, Any]) -> list[Any]:
        return [[(r["key"], _where_key(r.get("where")), r["value"]) for r in f.get("settings") or [] if not r.get("unset")],
                [(lim["metric"], lim["value"]) for lim in f.get("limits") or []], f.get("commands"),
                [(o["format"], o.get("ticked")) for o in f.get("outputs") or []]]
    # (as the card is kept: application/card_rule._write)
    new = json.loads(json.dumps(plan_form(s, purpose=purpose, facts=facts, flow=flow), default=str))
    new["goal"] = form.get("goal") or new["goal"]
    return new if new != form and is_set(new) == is_set(form) else None


def with_commands(form: dict[str, Any], s: dict[str, Any], facts: Any) -> dict[str, Any]:
    """The form with everything else the plan's record holds (application/card_details); the ground's way up is the part's
    row (card_part.ground_up)."""
    ctl = effective(list(s.get("controls") or []))
    return _fit({**form, "commands": [copy.deepcopy(c) for c in ctl if DETAILS.shown(c) or c.get("op") == "ground"],
                 "about": DETAILS.about(facts, {**(s.get("names") or {}), **group_names(s.get("controls"))})})


# --------------------------------------------------------------------------- the rows of the mesher chosen
#: kept on the card's record for a change of mesher, never sent to the page (page_form)
KEPT = ("other", "places", "order", "earlier", "commands", "about", "varies")
#: what a card from an older version said that nothing takes now (application/card_older)
NOT_USED_NOW = "Not used any more: {what}."
#: how the ground names the far field's one distance up and down
ABOVE, ABOVE_AND_BELOW = "Above", "Above and below"


def page_form(form: dict[str, Any]) -> dict[str, Any]:
    """The form as the page is sent it (contracts/workspace.CardForm)."""
    out = {k: v for k, v in form.items() if k not in KEPT}
    # (what a row had before "Mesh as" changed is the card's own memory: _within)
    def sent(rows: Any) -> list[dict[str, Any]]:
        return [{k: v for k, v in r.items() if k not in ROW_KEPT} for r in rows or []]
    out["settings"] = sent(form.get("settings"))
    if form.get("details"):         # (a study's and a family's builds say the same rows inside their lines)
        out["details"] = [{**d, "items": [{**i, "rows": sent(i["rows"])} for i in d["items"]]} for d in form["details"]]
    return out


def _mesher(form: dict[str, Any]) -> tuple[str, str, Any]:
    """(the mesher set, its name as the user reads it, what it carries out: engineer/settable)."""
    from meshpipeline.engineer import settable as ST
    row = _row_of(form, "mesher", None) or {}
    engine = str(row.get("value") or "")
    table = ST.of(engine, str((form.get("goal") or {}).get("flow") or ""))
    if table is not None and "mesh_as.thickness" in table.rows:
        rows = [*form["settings"], *((form.get("other") or {}).get("settings") or [])]
        table = ST.meshed_as(table, (str(r["value"]) for r in rows if r["key"] == "mesh_as"))
    return engine, _choice_label(row, engine), table


def _kind_of(row: dict[str, Any], places: dict[str, str]) -> str:
    from meshpipeline.engineer import settable as ST
    where = row.get("where")
    if where is None or where == ["all"] or places.get(_where_key(where)) == WHOLE:
        return ST.WALL
    return ST.REGION if any(isinstance(w, dict) for w in where) else ST.FACES


def _limit_range(form: dict[str, Any], metric: str) -> dict[str, Any]:
    """What a limit may be on the mesher set."""
    table = _mesher(form)[2]
    return {**LIMITS[metric][3], **(dict(table.limits.get(metric) or {}) if table is not None else {})}


def _not_used(row: dict[str, Any], rows: list[dict[str, Any]], table: Any, places: dict[str, str]) -> bool:
    """Whether the mesher does nothing with this row, set beside `rows`."""
    key = row["key"]
    if key not in table.rows:
        return key not in table.stays
    op = SETTINGS[key][2]
    if key not in _PLACED:
        return False
    if not table.takes_place(op, _kind_of(row, places)):
        return True
    if key in ("layers.first", "layers.total") and key != table.stack \
            and any(r["key"] == table.stack and r.get("where") == row.get("where") for r in rows):
        return True
    # (one made on the whole wall whatever place it names: the last one set is the one there)
    return op in table.whole and [r for r in rows if SETTINGS[r["key"]][2] == op][-1].get("where") != row.get("where")


def _fit(form: dict[str, Any]) -> dict[str, Any]:
    """THE FORM WITH THE ROWS THE MESHER SET ON IT CARRIES OUT, and no other (engineer/settable: one table, tested
    against each route's own command code). What it does nothing with is kept aside (`other`), so it comes back with a
    mesher that uses it, and is named in `left_out`. Its limits, the limits it can take, its files follow too."""
    engine, name, table = _mesher(form)
    held = form.get("other") or {}
    places = form.get("places") or {}
    mine = [r for r in form["settings"] if r["key"] == "mesher" or r["key"].startswith("part.")]
    rows = [*(r for r in form["settings"] if r not in mine), *(held.get("settings") or [])]
    limits = [*form["limits"], *(held.get("limits") or [])]
    if table is not None and "volume_mesher" in table.rows and not any(r["key"] == "volume_mesher" for r in rows):
        rows += _gmsh_rows([], None)
    if engine == "gmsh" and not any(r["key"] == "mesh_as" for r in rows):
        rows += _mesh_as_rows([], None, lambda where: places.get(_where_key(where)) or place_words(where))
    # (the order the commands were set in, kept beside the rows: each layer command's rows stay together, and the last
    # one set is the one made on the whole wall)
    at = form["order"] = list(dict.fromkeys([*(form.get("order") or []), *(setting_id(r["key"], r.get("where")) for r in rows)]))
    rows.sort(key=lambda r: (_nth("layers.count" if r["key"].startswith("layers.") else r["key"]),
                             at.index(setting_id(r["key"], r.get("where")))))
    out = [r for r in rows if table is None or _not_used(r, rows, table, places)]
    kept = [r for r in rows if r not in out]
    # (a flow is 3D unless it was set 2D: nothing is left out on a mesher that makes 3D alone)
    # (nor is what nobody set: it only says what would be built)
    beside: list[dict[str, Any]] = []
    if engine == "gmsh":
        _as_meshed(kept, beside)
    aside = [r for r in (*out, *beside) if r.get("unset") or r["key"].startswith("mesh_as") and r["value"] in ("solid", None)]
    out = [r for r in (*out, *beside) if r not in aside]
    for r in kept:
        if r.get("where") is not None:
            r["place"] = WHOLE if SETTINGS[r["key"]][2] in table.whole \
                else places.get(_where_key(r["where"])) or r.get("place") or ""
        if r["key"] == "domain.top":
            ground = next((g["value"] for g in kept if g["key"] == "ground"), False)
            r["label"] = ABOVE if ground else r["label"] if r["label"] == ABOVE else ABOVE_AND_BELOW

    def keeps(lim: dict[str, Any]) -> bool:
        if table is None or (lim["metric"] != COUNT and lim["metric"] not in table.limits):
            return False
        most = _limit_range(form, lim["metric"]).get("max")
        return table.count if lim["metric"] == COUNT else most is None or float(lim["value"]) <= float(most)
    form["settings"] = [*mine, *kept]
    form["limits"] = [lim for lim in limits if keeps(lim)]
    gone = [lim for lim in limits if not keeps(lim)]
    form["other"] = {"settings": [*out, *aside], "limits": gone}
    form["details"], unused = DETAILS.lines(form.get("commands") or [], form.get("about"), table)
    form["left_out"] = " ".join(x for x in (_left_out(name, table, out, gone, places, unused), NOT_USED_NOW.format(
        what=", ".join(form["earlier"])) if form.get("earlier") else "") if x)
    form["add_local_size"] = table is not None and "size.local" in table.rows and _faces_sized(table)
    form["limit_choices"] = _choices(form, table)
    offered = _outputs(engine, []) if table is not None else []
    if not form["outputs"] or not offered:
        form["outputs"] = offered
    return finish(form)


def _faces_sized(table: Any) -> bool:
    from meshpipeline.engineer import settable as ST
    return ST.FACES in table.sizes


def _left_out(name: str, table: Any, rows: list[dict[str, Any]], limits: list[dict[str, Any]],
              places: dict[str, str], unused: list[str]) -> str:
    """What was set that this mesher does nothing with, in one line; "" with nothing."""
    if table is None:
        return f"{name[:1].upper()}{name[1:]} takes your words from the chat, not settings." if rows or limits or unused else ""
    said = []
    for r in rows:
        if not r.get("editable"):
            continue
        spot = places.get(_where_key(r.get("where"))) if r.get("where") else ""
        said.append(r["label"] + (f" on {spot}" if spot and spot != WHOLE else ""))
    said += [*unused, *(f"{lim['label']} {_said_value(lim['value'], lim.get('unit') or '')}" for lim in limits)]
    return f"{name[:1].upper()}{name[1:]} does not use: {', '.join(dict.fromkeys(said))}." if said else ""


def _choices(form: dict[str, Any], table: Any) -> list[dict[str, Any]]:
    """What + Add limit offers: the limits the mesher keeps, and of a count and a base size the one not in force."""
    if table is None:
        return []
    have = {lim["metric"] for lim in form["limits"]}
    metrics = [m for m in LIMITS if m in table.limits or (m == COUNT and table.count)]
    out = [{**_limit_choice(m), "range": _limit_range(form, m)} for m in metrics if m not in have]
    if _row_of(form, BASE, None) is None:
        _stage, _label, _op, _field, unit, rng = SETTINGS[BASE]
        out.append({"metric": BASE, "label": base_label(form), "op": "==", "unit": unit, "range": dict(rng or {})})
    return out


def with_live(form: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The form with the rows read as the card is drawn (application/card_part.live_rows): the part's first, and the
    flow's and the far field's in their own order with the plan's. A row with no value is what is read beside the plan's
    own row of that key (its label, the lengths behind its number)."""
    if not rows:
        return form
    beside = {r["key"]: r for r in rows if "value" not in r}
    rows = [r for r in rows if "value" in r]
    mine = [*({**r, **beside.get(r["key"], {})} for r in form.get("settings") or []),
            *(r for r in rows if not r["key"].startswith("part."))]
    last = [r for r in mine if r["key"].startswith(("flow.", "ground", "domain."))]
    settings = [*(r for r in rows if r["key"].startswith("part.")), *_in_order([r for r in mine if r not in last]),
                *sorted(last, key=lambda r: _nth(r["key"]))]
    # (a base size the card shows is not one more to add)
    offered = [c for c in form.get("limit_choices") or [] if c["metric"] != BASE or not any(r["key"] == BASE for r in rows)]
    return finish({**form, "limit_choices": offered, "settings": copy.deepcopy(settings)})


def _in_order(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The plan's rows with the ones read beside them: each stack of layers together, its count first."""
    stacks = list(dict.fromkeys(_where_key(r.get("where")) for r in rows if r["key"].startswith("layers.")))
    return sorted(rows, key=lambda r: (_nth("layers.count"), stacks.index(_where_key(r.get("where"))), _nth(r["key"]))
                  if r["key"].startswith("layers.") else (_nth(r["key"]), 0, 0))


def _without_live(form: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The form as kept on the card: the rows read live go, but a default the user changed is the plan's now."""
    read = {setting_id(r["key"], r.get("where")): (r["value"], bool(r.get("assumed"))) for r in rows if "value" in r}
    return finish({**form, "settings": [r for r in form["settings"] if not r["key"].startswith("part.")
                                        and read.get(r["id"], ()) != (r.get("value"), bool(r.get("assumed")))]})


def setting_id(key: str, where: Any = None) -> str:
    """A settings row's id: its key, and for a setting on places, the places ("size.local@F12,F13")."""
    if key not in _PLACED or where is None:
        return key
    items = where if isinstance(where, list) else [where]
    return key + "@" + ",".join(w if isinstance(w, str) else json.dumps(w, sort_keys=True) for w in items)


def finish(form: dict[str, Any]) -> dict[str, Any]:
    """Every row's id, and `saved`: each row's value as saved (a limit's value, a file's tick, a range's ends), so the
    page lights Save on any difference and dims it when the old value is put back."""
    saved: dict[str, Any] = {}
    for r in form.get("settings") or []:
        r["id"] = setting_id(r["key"], r.get("where"))
        saved[r["id"]] = r.get("value")
    saved.update({i["id"]: True for d in form.get("details") or [] for i in d["items"]})
    saved.update({r["id"]: r.get("value") for r in DETAILS.rows(form)})
    for lim in form.get("limits") or []:
        lim["id"] = f"limit:{lim['metric']}"
        saved[lim["id"]] = lim.get("value")
    for o in form.get("outputs") or []:
        o["id"] = f"output:{o['format']}"
        saved[o["id"]] = bool(o.get("ticked"))
    for v in form.get("variables") or []:
        v["id"] = f"var:{v['name']}"
        saved[v["id"]] = [v.get("from"), v.get("to"), v.get("count")]
    form["saved"] = saved
    return form


# ------------------------------------------------------------------------------------- a study's and a family's
def study_form(study: dict[str, Any], *, points: Sequence[dict[str, Any]] = (), of: dict[str, Any] | None = None) -> dict[str, Any]:
    """A STUDY'S FORM, from its record: its aim, its limits (field, op, value), what it varies (from, to; count: the
    first round's builds, when it has them), and what every build of that round uses (`points`: their briefs, `of`:
    card_builds.plan_of)."""
    from meshpipeline.application import card_builds as BUILDS
    from meshpipeline.application import study_lead as LEAD
    aim = study.get("aim") or None
    goal: dict[str, Any] = {"text": str(study.get("name") or "")}
    if isinstance(aim, dict) and aim.get("field"):
        goal["aim"] = {"field": str(aim["field"]), "better": "low" if str(aim.get("better")) == "low" else "high",
                       **({"tolerance": aim["tolerance"]} if _num(aim.get("tolerance")) is not None else {})}
    limits = []
    for lim in study.get("limits") or []:
        if isinstance(lim, dict) and lim.get("field") and _num(lim.get("value")) is not None \
                and lim.get("op") in ("<=", ">=", "<", ">", "=="):
            label, unit = LEAD.label(str(lim["field"]))
            limits.append(_limit(str(lim["field"]), _num(lim["value"]), label=label, op=str(lim["op"]), unit=unit,
                                 removable=False))
    variables = []
    for v in study.get("vary") or []:
        lo, hi = _num((v or {}).get("from")), _num((v or {}).get("to"))
        if not isinstance(v, dict) or not v.get("field") or lo is None or hi is None:
            continue
        label, unit = LEAD.label(str(v["field"]))
        variables.append({"name": str(v["field"]), "label": label, "from": _clean(lo), "to": _clean(hi),
                          "count": len(points) or None, "unit": unit, "editable": False})
    form = finish({"version": 1, "goal": goal, "settings": [], "limits": limits, "limit_choices": [],
                   "add_local_size": False, "variables": variables, "outputs": []})
    return BUILDS.with_builds(form, [(f"Mesh {n}", p.get("commands") or []) for n, p in enumerate(points, 1)], of)


def family_form(pay: dict[str, Any], *, builds: Sequence[tuple[str, Any]] = (), of: dict[str, Any] | None = None) -> dict[str, Any]:
    """A FAMILY'S FORM, from its proposal (version_service.propose_family's payload): the size from the coarse to the
    fine mesh (or, with no size set, every size's scale), how many meshes, and what each is built with (`builds`: a level's
    name and its commands, `of`: card_builds.plan_of)."""
    from meshpipeline.application import card_builds as BUILDS
    plan = [m for m in pay.get("plan") or [] if isinstance(m, dict) and _num(m.get("scale")) is not None]
    variables = []
    if plan:
        lo, hi = float(plan[0]["scale"]), float(plan[-1]["scale"])
        size = _num(pay.get("size_mm")) if pay.get("base_build") is None else None
        if size:
            variables.append({"name": "size_mm", "label": "Size", "from": round(size * lo, 6),
                              "to": round(size * hi, 6), "count": len(plan), "unit": "mm", "editable": False})
        else:
            variables.append({"name": "scale", "label": "Every size ×", "from": round(lo, 6), "to": round(hi, 6),
                              "count": len(plan), "unit": "", "editable": False})
    return BUILDS.with_builds(finish({
        "version": 1, "goal": {"text": str(pay.get("set") or pay.get("name") or "")}, "settings": [], "limits": [],
        "limit_choices": [], "add_local_size": False, "variables": variables, "outputs": []}), builds, of)


# ------------------------------------------------------------------------------------------------ the edit ops
def _value(row: dict[str, Any], v: Any, what: str) -> Any:
    """`v` as the row takes it, or EditError."""
    allowed = row.get("allowed")
    if allowed is not None:
        for c in allowed:
            cv = c.get("value")
            if isinstance(cv, bool) or isinstance(v, bool):
                if isinstance(cv, bool) and isinstance(v, bool) and cv is v:
                    return cv
            elif isinstance(cv, (int, float)) and _num(v) is not None and float(cv) == float(v):
                return cv
            elif cv == v:
                return cv
        raise EditError(f"{what} is one of: " + ", ".join(str(c.get("label")) for c in allowed) + ".")
    return _in_range(row.get("range") or {}, v, what)


def _in_range(rng: dict[str, Any], v: Any, what: str) -> Any:
    n = _num(v)
    if n is None:
        raise EditError(f"{what} needs a number.")
    if rng.get("whole") and n != int(n):
        raise EditError(f"{what} is a whole number.")
    if rng.get("gt") is not None and not n > float(rng["gt"]):
        raise EditError(f"{what} must be above {_clean(float(rng['gt']))}.")
    if rng.get("min") is not None and n < float(rng["min"]):
        raise EditError(f"{what} must be at least {_clean(float(rng['min']))}.")
    if rng.get("lt") is not None and not n < float(rng["lt"]):
        raise EditError(f"{what} must be below {_clean(float(rng['lt']))}.")
    if rng.get("max") is not None and n > float(rng["max"]):
        raise EditError(f"{what} must be at most {_clean(float(rng['max']))}.")
    return int(n) if rng.get("whole") else _clean(n)


def _places(where: Any) -> list[str]:
    if not isinstance(where, list) or not where or len(where) > 200 \
            or not all(isinstance(w, str) and _PLACE_RE.match(w) for w in where):
        raise EditError("Pick the faces, parts or edges the size goes on.")
    return list(dict.fromkeys(where))


def _said_value(v: Any, unit: str = "") -> str:
    if v is None:
        return "automatic"
    if isinstance(v, bool):
        return "on" if v else "off"
    if isinstance(v, (int, float)):
        txt = f"{v:,}" if isinstance(v, int) and abs(v) >= 10000 else f"{v:g}"
        return f"{txt} {unit}".strip()
    return f"{v} {unit}".strip()


def said_label(row: Mapping[str, Any]) -> str:
    return str(row.get("label") or row.get("key"))


def said_value(row: dict[str, Any]) -> str:
    """A row's value in the card's own words, with what is behind it: "Yes", "5 body lengths"; one not set yet says so."""
    v = row.get("value")
    return "not set: the card asks the user" if v in ("", None) else _choice_label(row, v) + (
        f" ({row['assumed']})" if row.get("assumed") else "")


def same(a: Any, b: Any) -> bool:
    """Whether a row's value is this one, as a number or as a word."""
    x, y = _num(a), _num(b)
    return math.isclose(x, y, rel_tol=1e-6) if x is not None and y is not None else a == b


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


def _check_op(op: Any) -> dict[str, Any]:
    if not isinstance(op, dict) or op.get("op") not in OPS:
        raise EditError("That change is not one the card takes.")
    return op


def _op_row_id(op: Any) -> str:
    """The id of the row an op is about, as finish() names it (for a refusal said on its own row)."""
    if not isinstance(op, dict):
        return ""
    name = op.get("op")
    if name == "set":
        return setting_id(str(op.get("key") or ""), op.get("where"))
    if name in ("add_local_size", "remove_local_size"):
        return setting_id("size.local", op.get("where"))
    if name in ("add_limit", "remove_limit"):
        return f"limit:{op.get('metric')}"
    if name in ("set_detail", "remove_detail"):
        return str(op.get("id") or "")
    if name == "tick_output":
        return f"output:{op.get('format')}"
    return ""


def edit_form(form: dict[str, Any], ops: Any, *, kind: str,
              part: dict[str, Any] | None = None) -> tuple[dict[str, Any], list[str], list[dict[str, Any]]]:
    """A SAVE, CHECKED ROW BY ROW: (the form with it - its saved values now these -, what changed in plain words, the
    ops as checked - their values as the form took them). EditError when the Save as a whole can't be taken (no form,
    nothing in it, a card that is not a plan); RowErrors with every row whose value can't work, each in a few words;
    nothing is changed then. `part`: the part's own size, for the values it cannot have (_impossible). A change of the
    mesher changes the rows (_fit) and says which of them no longer apply."""
    if not isinstance(form, dict) or not form:
        raise EditError("This card has nothing to change on it.")
    if kind != "plan":
        # (a family's or study's plan is sized when Opus proposes it: Proceed could not build an edited range exactly)
        raise EditError("This card is changed through Opus: say in the chat what to change.")
    if not isinstance(ops, list) or not ops:
        raise EditError("Nothing was changed.")
    if len(ops) > MAX_OPS:
        raise EditError(f"Change at most {MAX_OPS} things at once.")
    new = copy.deepcopy(form)
    done: dict[int, tuple[str, dict[str, Any]]] = {}
    bad: list[dict[str, Any]] = []
    ids = [_op_row_id(raw) for raw in ops]
    # (the mesher last: a value is checked against the rows the user saw)
    for i, raw in sorted(enumerate(ops), key=lambda x: (
            isinstance(x[1], dict) and x[1].get("key") == "mesher",
            not isinstance(x[1], dict) or x[1].get("key") != "mesh_as" or x[1].get("where") != ["all"])):
        try:
            op = copy.deepcopy(_check_op(raw))
            words = {"set": _set, "add_limit": _add_limit, "remove_limit": _remove_limit,
                     "add_local_size": _add_local, "remove_local_size": _remove_local,
                     "set_detail": _set_detail, "remove_detail": _remove_detail, "tick_output": _tick}[op["op"]](new, op)
            done[i] = (words, op)
        except EditError as exc:
            bad.append({"op": i, "id": ids[i], "why": str(exc)})
    sets = {k: [i for i, (_w, op) in done.items() if op["op"] in ("set", "add_limit") and k in (op.get("key"),
                                                                                               op.get("metric"))]
            for k in (BASE, COUNT)}
    if sets[BASE] and sets[COUNT]:
        bad += [{"op": i, "id": ids[i], "why": ONE_SIZE} for i in (sets[BASE][-1], sets[COUNT][-1])]
    # (a count or a base size: the one just set is in force, and the other goes)
    for key, other in ((BASE, COUNT), (COUNT, BASE)):
        if sets[key]:
            i, gone = sets[key][-1], _take_off(new, other)
            done[i] = (done[i][0] + (f" (instead of the {gone})" if gone else ""), done[i][1])
    # (and of a stack's first layer and its whole height)
    for i, op in [(i, op) for i, (_w, op) in done.items() if op["op"] == "set" and op["key"] in _HEIGHTS]:
        other = _HEIGHTS[op["key"]]
        if not any(o["op"] == "set" and o["key"] == other and o.get("where") == op["where"] for _w, o in done.values()):
            op["instead"], gone = True, _take_off(new, other, op["where"])
            done[i] = (done[i][0] + (f" (instead of the {gone})" if gone else ""), op)
    bad += _impossible(new, {setting_id(str(op.get("key")), op.get("where")) if op["op"] == "set" else ids[i]: i
                             for i, (_w, op) in done.items()}, ids, part or {})
    if bad:
        raise RowErrors(sorted(bad, key=lambda r: r["op"]))
    # (what nobody set is worked out again for the card as it is now)
    new = _fit({**new, "settings": [r for r in new["settings"] if not r.get("assumed")]})
    for i, (words, op) in done.items():
        if op.get("key") == "mesher" and new["left_out"]:
            done[i] = (f"{words}. {new['left_out']}", op)
    said, norm = [done[i][0] for i in sorted(done)], [done[i][1] for i in sorted(done)]
    goal = new.get("goal") or {}
    was, now = (({r["id"]: float(r["value"]) for r in [*(f.get("settings") or []), *(f.get("limits") or []), *DETAILS.rows(f)]
                  if r.get("id") and not r.get("assumed") and not isinstance(r.get("value"), bool) and _num(r.get("value")) is not None})
                for f in (form, new))
    if goal.get("text") and (_gone(str(goal["text"]), was, now) or any(map(DETAILS.in_words, norm))):
        goal["text"] = ""          # (it may say what the user just changed: the rows say the plan)
    return new, said, norm


#: a Save that sets both
ONE_SIZE = "Set the base size or the element count, not both: they set the same thing."


def _take_off(form: dict[str, Any], what: str, where: Any = None) -> str:
    """The base size (BASE), the count (COUNT) or one height of a stack (`where`) off the form, in words; "" when nobody had
    set it."""
    def it(r: dict[str, Any]) -> bool:
        return r["key"] == what and (where is None or r.get("where") == where)
    held = [r for r in form["settings"] if it(r) and not r.get("assumed")] + [lim for lim in form["limits"] if lim["metric"] == what]
    form["settings"] = [r for r in form["settings"] if not it(r)]
    form["limits"] = [lim for lim in form["limits"] if lim["metric"] != what]
    aside = form.get("other") or {}
    if aside.get("settings"):
        form["other"] = {**aside, "settings": [r for r in aside["settings"] if not it(r)]}
    return " ".join(f"{r['label'].lower()} of {_said_value(r['value'], r.get('unit') or '')}" for r in held)


def _length(v: float) -> str:
    return f"{_clean(float(f'{v:.4g}')):,} mm"


def _stack_height(first: float, n: int, growth: float) -> float:
    try:
        return first * n if abs(growth - 1.0) < 1e-9 else first * (growth ** n - 1.0) / (growth - 1.0)
    except OverflowError:
        return math.inf


def _impossible(form: dict[str, Any], set_now: dict[str, int], ids: list[str], part: dict[str, Any]) -> list[dict]:
    """THE VALUES NO MESH OF THIS PART CAN HAVE, each said on a row this Save set: a size as big as the part, layers
    taller than the cells they stand on or than the room there is, more cells than the biggest machine holds. `part`:
    {"size_mm": [x, y, z], "opening_mm": the narrowest inlet or outlet}; what is not known is not checked, nor is a size the
    mesher picks by itself (it follows what was set)."""
    from meshpipeline.contracts.mesh_machine import ceiling_cells
    form = {**form, "settings": [r for r in form["settings"] if r.get("value") is not None and not (
        r.get("assumed") and r["key"] in (BASE, *_HEIGHTS))]}
    out: list[dict[str, Any]] = []
    long = max((float(v) for v in part.get("size_mm") or []), default=0.0)
    flow = (form.get("goal") or {}).get("analysis") == "cfd"

    def say(rows: list[dict[str, Any] | None], why: str) -> None:
        for r in rows:
            i = set_now.get(setting_id(r["key"], r.get("where"))) if r is not None else None
            if i is not None:
                if not any(b["op"] == i for b in out):
                    out.append({"op": i, "id": ids[i], "why": why})
                return
    base = _row_of(form, BASE, None)
    for r in form["settings"]:
        if r["key"] in (BASE, "size.local") and long and float(r["value"]) >= long:
            say([r], f"The part is {_length(long)} long. The size must be smaller than that.")
        elif r["key"] == BASE and long and flow and long / float(r["value"]) > ceiling_cells():
            say([r], f"That is more cells than the biggest machine holds on a part {_length(long)} long.")
    count = next((lim for lim in form["limits"] if lim["metric"] == COUNT), None)
    if count is not None and flow and float(count["value"]) > ceiling_cells() and f"limit:{COUNT}" in set_now:
        i = set_now[f"limit:{COUNT}"]
        out.append({"op": i, "id": ids[i], "why": f"The biggest machine holds about {round(ceiling_cells(), -6):,} cells."})
    for where in {_where_key(r.get("where")): r.get("where") for r in form["settings"]
                  if r["key"] == "layers.count"}.values():
        n, first, growth, total = (_row_of(form, f"layers.{k}", where) for k in ("count", "first", "growth", "total"))
        many = int(n["value"]) if n else 0
        tall = first or total
        if not many or tall is None:
            continue
        g = float(growth["value"]) if growth else 1.0
        one = float(tall["value"]) / (1.0 if first else _stack_height(1.0, many, g))
        high = _stack_height(one, many, g)
        cell = _row_of(form, "size.local", where) or base
        if cell is not None and one > float(cell["value"]):
            say([tall, cell, n, growth], f"The first layer would be {_length(one)} high on cells of "
                f"{_length(float(cell['value']))}. Make it thinner than the cells.")
            continue
        room = float(part.get("opening_mm") or 0.0) / 2.0
        if room and high >= room:
            say([first or total, n, growth], f"The layers would be {_length(high)} high together, and the narrowest "
                f"opening is {_length(2.0 * room)} wide. They must fit in half of it.")
        elif long and high >= long:
            say([first or total, n, growth], "The layers would be " + (_length(high) if math.isfinite(high) else "far")
                + f"{'' if math.isfinite(high) else ' too'} high together, on a part {_length(long)} long.")
    return out


def _set(form: dict[str, Any], op: dict[str, Any]) -> str:
    key, where = str(op.get("key") or ""), op.get("where")
    if key not in SETTINGS:
        raise EditError("That setting is not on the card.")
    row = _row_of(form, key, where)
    if row is None:
        raise EditError("That setting is not on the card.")
    if not row.get("editable"):
        raise EditError(f"{row['label']} can't be changed on the card.")
    what = row["label"] + (f" on {row['place']}" if row.get("place") and row.get("place") != WHOLE else "")
    v = _value(row, op.get("value"), what)
    op["value"] = v
    if key.startswith("domain."):
        op["unit"] = row.get("unit")
    if key in _PLACED:
        op["where"] = list(row.get("where") or [])
        # (its command is the last one set of its kind now)
        mine = [setting_id(k, op["where"]) for k in SETTINGS if SETTINGS[k][2] and SETTINGS[k][2] == SETTINGS[key][2]]
        at = form.get("order") or []
        form["order"] = [*(i for i in at if i not in mine), *(i for i in at if i in mine)]
    was = row.get("value")
    row["value"] = v
    for k in ("unset", "assumed", "why", "check"):             # (it is the user's now)
        row.pop(k, None)
    count = _row_of(form, "layers.count", op.get("where")) if key.startswith("layers.") else None
    if count is not None and count.pop("assumed", None):
        # (a stack the mesher had made by itself is set now: as many layers as the card showed)
        op["count"] = count["value"]
    if key == "part.up":
        # (which way is up stands with the ground: until Opus's next turn takes the Save, the card's own copy of it has it)
        grounds: list[dict[str, Any]] = [c for c in form.get("commands") or [] if c.get("op") == "ground"]
        if not grounds:
            grounds = [{"op": "ground", "on": next((r["value"] for r in form["settings"] if r["key"] == "ground"
                                                    and isinstance(r["value"], bool)), None)}]
            form["commands"] = [*(form.get("commands") or []), *grounds]
        for c in grounds:
            c["up"] = v
            (c.get("sources") or {}).pop("up", None)
    if key == "mesh_as" and op["where"] == ["all"]:
        # (said of the whole part: what was set part by part goes, as in the commands: actions)
        form["settings"] = [r for r in form["settings"] if not r["key"].startswith("mesh_as") or r.get("where") == ["all"]]
    return f"{what}: {_choice_label(row, was)} → {_choice_label(row, v)}"


def _set_detail(form: dict[str, Any], op: dict[str, Any]) -> str:
    """A row inside one of the card's closed lines (application/card_details); "" is the mesher's own answer."""
    found = DETAILS.target(form, str(op.get("id") or ""))
    line, item, row = found or (None, None, None)
    if line is None or item is None or row is None:
        raise EditError("That setting is not on the card.")
    if not row.get("editable"):
        raise EditError(f"{row['label']} can't be changed on the card.")
    kind, field = str(row["key"]).split(".", 1)
    what = f"{line['label']}{' on ' + item['place'] if item['place'] else ''}, {row['label'].lower()}"
    v, was = op.get("value"), row.get("value")
    if row.get("allowed") is None and str(v if v is not None else "").strip() == "":
        if field in DETAILS.required(kind):
            raise EditError(f"{row['label']} needs a {'number' if row.get('range') else 'value'}.")
        v = ""
    elif row.get("allowed") is None and row.get("range") is None:
        v = str(v).strip()
    else:
        v = _value(row, v, row["label"])
    of = DETAILS.named(form, item, kind)
    member = str(row["id"]).rsplit(".", 1)[-1] if DETAILS.member(row) else ""
    if member and not v and not any(r["value"] for r in item["rows"] if r["key"] == row["key"] and r is not row):
        raise EditError("Keep at least one of these.")
    op.clear()
    op.update({"op": "set_detail", "of": of, "field": field, "value": v, **({"member": member} if member else {})})
    _changed(form, op, item)
    row["value"] = v
    return f"{what}: {_choice_label(row, was) if was not in (None, '') else 'automatic'} → " \
           f"{_choice_label(row, v) if v != '' else 'automatic'}"


def _remove_detail(form: dict[str, Any], op: dict[str, Any]) -> str:
    line, item, _row = DETAILS.target(form, str(op.get("id") or "")) or (None, None, None)
    if line is None or item is None or not item.get("removable"):
        raise EditError("That is not on the card.")
    of = DETAILS.named(form, item, line["id"])
    op.clear()
    op.update({"op": "remove_detail", "of": of})
    _changed(form, op, item)
    return f"Removed {line['label'].lower()}{' on ' + item['place'] if item['place'] else ''}"


def _changed(form: dict[str, Any], op: dict[str, Any], item: dict[str, Any]) -> None:
    """The edit on the form's own commands, as a run makes it on the record's (card_details.change, both times)."""
    gone, come = DETAILS.change(form.get("commands") or [], op, {})
    form["commands"] = [*(c for c in form.get("commands") or [] if not any(c is g for g in gone)), *come]
    DETAILS.moved(item, str(op["of"].get("op")), come)


def _limit_spec(form: dict[str, Any], metric: str) -> dict[str, Any] | None:
    for lim in form.get("limits") or []:
        if lim.get("metric") == metric:
            return lim
    for ch in form.get("limit_choices") or []:
        if ch.get("metric") == metric:
            return ch
    return None


def _add_limit(form: dict[str, Any], op: dict[str, Any]) -> str:
    metric = str(op.get("metric") or "")
    if metric == BASE:
        return _add_base(form, op)
    spec = _limit_spec(form, metric)
    if spec is None:
        raise EditError("That limit is not one this card offers.")
    v = _in_range(_limit_range(form, metric) if metric in LIMITS else spec.get("range") or {}, op.get("value"), spec["label"])
    op["value"] = v
    words = f"{spec['label']} {_OP_WORDS.get(spec['op'], spec['op'])} {_said_value(v, spec.get('unit') or '')}"
    for lim in form["limits"]:
        if lim.get("metric") == metric:
            was = lim["value"]
            lim["value"] = v
            return f"Limit {spec['label']}: {_said_value(was, spec.get('unit') or '')} → " \
                   f"{_said_value(v, spec.get('unit') or '')}"
    form["limits"].append({"metric": metric, "label": spec["label"], "op": spec["op"], "value": v,
                           "unit": spec.get("unit") or "", "removable": True})
    return f"Added limit: {words}"


def _add_base(form: dict[str, Any], op: dict[str, Any]) -> str:
    """A base size where there was none (a count was in force, or neither): the op is the row's own from here on."""
    if not any(c.get("metric") == BASE for c in form.get("limit_choices") or []):
        raise EditError("That limit is not one this card offers.")
    v = _in_range(SETTINGS[BASE][5] or {}, op.get("value"), base_label(form))
    op.clear()
    op.update({"op": "set", "key": BASE, "value": v})
    form["settings"].append({**_setting(BASE, v, editable=True), "label": base_label(form)})
    return f"Added {base_label(form).lower()}: {_said_value(v, 'mm')}"


def _remove_limit(form: dict[str, Any], op: dict[str, Any]) -> str:
    metric = str(op.get("metric") or "")
    lim = next((x for x in form.get("limits") or [] if x.get("metric") == metric), None)
    if lim is None:
        raise EditError("That limit is not on the card.")
    if not lim.get("removable", True):
        raise EditError(f"{lim['label']} can't be taken off the card.")
    form["limits"] = [x for x in form["limits"] if x is not lim]
    return f"Removed limit: {lim['label']}"


def _add_local(form: dict[str, Any], op: dict[str, Any]) -> str:
    if not form.get("add_local_size"):
        raise EditError("Local sizes can't be added on this card.")
    where = _places(op.get("where"))
    v = _in_range(SETTINGS["size.local"][5] or {}, op.get("value"), "The size")
    op["where"], op["value"] = where, v
    row = _row_of(form, "size.local", where)
    if row is not None:
        was, row["value"] = row["value"], v
        return f"Local size on {row['place']}: {_said_value(was, 'mm')} → {_said_value(v, 'mm')}"
    place = place_words(where)
    form.setdefault("places", {})[_where_key(where)] = place
    form["settings"].append(_setting("size.local", v, editable=True, where=where, place=place, removable=True))
    return f"Added local size: {place} {_said_value(v, 'mm')}"


def _remove_local(form: dict[str, Any], op: dict[str, Any]) -> str:
    row = _row_of(form, "size.local", op.get("where"))
    if row is None or not row.get("removable"):
        raise EditError("That local size is not on the card.")
    form["settings"] = [r for r in form["settings"] if r is not row]
    op["where"] = list(row.get("where") or [])
    return f"Removed local size on {row['place']}"


def _tick(form: dict[str, Any], op: dict[str, Any]) -> str:
    fmt = str(op.get("format") or "")
    out = next((o for o in form.get("outputs") or [] if o.get("format") == fmt), None)
    if out is None or not out.get("editable"):
        raise EditError("That file can't be changed on the card.")
    if not isinstance(op.get("ticked"), bool):
        raise EditError("Tick the file or untick it.")
    out["ticked"] = op["ticked"]
    return f"{out['label']}: {'written' if op['ticked'] else 'not written'}"


# --------------------------------------------------------------------------------------------- the saved log
def _log(session_id: str) -> list[dict[str, Any]]:
    from meshpipeline.application import card_rule as CR
    got = CR._read(str(session_id), LOG) or {}
    return [c for c in got.get("changes") or [] if isinstance(c, dict) and c.get("id")]


def in_hand(session_id: str) -> list[dict[str, Any]]:
    """THE ROWS THE USER HAS CHANGED ON THE PAGE AND NOT SAVED ([{"key", "label", "value", "where" for a row of its own place}]), as the page last said: theirs, so
    Opus leaves them and says so (engineer/flow_setup.held)."""
    from meshpipeline.application import card_rule as CR
    got = CR._read(str(session_id), HAND) if session_id else None
    return [r for r in (got or {}).get("rows") or [] if isinstance(r, dict) and r.get("key")]


def hold_in_hand(session_id: str, rows: Any) -> None:
    """Keep them; written only when they changed. Never raises."""
    from meshpipeline.application import card_rule as CR
    kept = [{"key": str(r["key"])[:60], "label": str(r.get("label") or "")[:60],
             **({"where": [str(w)[:60] for w in r["where"][:MAX_HAND]]} if isinstance(r.get("where"), list) and r["where"] else {}),
             "value": v if isinstance(v := r.get("value"), (int, float, bool)) else str(v)[:60]}
            for r in (rows if isinstance(rows, list) else [])[:MAX_HAND] if isinstance(r, dict) and r.get("key")]
    try:
        if kept != in_hand(session_id):
            CR._write(str(session_id), {"rows": kept}, HAND)
    except Exception:  # noqa: BLE001 - the page says it again with its next change
        logger.warning("card form: the rows in the user's hand were not kept - session=%s", session_id, exc_info=True)


def _write_log(session_id: str, changes: list[dict[str, Any]]) -> bool:
    from meshpipeline.application import card_rule as CR
    return CR._write(str(session_id), {"changes": changes[-MAX_LOG:]}, LOG)


def changes(session_id: str) -> list[dict[str, Any]]:
    """Every Save kept for this part, oldest first."""
    return _log(session_id)


def untaken(session_id: str, s: dict[str, Any]) -> bool:
    """Whether a Save is kept that this record has not taken yet (saved after the turn began): the card shows it, and
    the record's plan must not be put over it - the next turn or build takes it."""
    have = s.get("card_changes") or {}
    return any(c["id"] not in have for c in _log(session_id))


def save(session_id: str, card_id: str, revision: int, ops: Any, *,
         live: list[dict[str, Any]] | None = None, part: dict[str, Any] | None = None,
         holds: dict[str, Any] | None = None) -> tuple[str, dict | None, dict | None, Any]:
    """THE USER SAVED THE CARD, on the revision they saw (the caller holds the session's row lock): every row checked,
    the form taken at the card's next revision (the same card), what changed kept for Opus's next turn, the page told
    by the card's own push. (card_rule's OK / OLD / NONE / BUSY, or "refused", the card as it stands, the Save, the
    plain reason - a string, or the rows' list). Starts nothing, stores no chat message and asks Opus nothing. `live`:
    the rows drawn beside the plan's own (application/card_part.live_rows); the part's are kept on its record, so only
    what was changed is logged of them here, and the new revision holds the part as it is now (`holds`: card_part.part_of)."""
    from meshpipeline.application import card_rule as CR
    sid = str(session_id)
    row = CR.front(sid)
    if row is None or row.get("state") == CR.WITHDRAWN:
        return CR.NONE, None, None, ""
    if str(row.get("id")) != str(card_id) or int(row.get("revision") or 0) != int(revision or 0):
        return CR.OLD, row, None, ""
    if row.get("state") == CR.STARTING:
        return CR.BUSY, row, None, ""
    if row.get("state") != CR.WAITING:
        return CR.AGAIN, row, None, ""      # (this very card was started: it has not changed)
    try:
        form, said, ops = edit_form(with_live(row.get("form") or {}, live or []), ops, kind=str(row.get("kind")),
                                    part=part)
        form = _without_live(form, live or [])
    except RowErrors as exc:
        return "refused", row, None, exc.rows
    except EditError as exc:
        return "refused", row, None, str(exc)
    from meshpipeline.application.card_part import up_of
    # (the ground lies under the body: which way is up goes with it)
    up = up_of(form, ((holds or row.get("part")) or {}).get("stage") or {})
    ops = [{**op, "up": up} if up and op.get("key") == "ground" else op for op in ops]
    now = time.time()
    change = {"id": f"cs_{uuid.uuid4().hex[:12]}", "card_id": str(row["id"]), "kind": row.get("kind"),
              "from_revision": int(row.get("revision") or 1), "revision": int(row.get("revision") or 1) + 1,
              "title": str(row.get("title") or ""), "at": now, "ops": ops, "said": said}
    # (the record has not taken it yet: the next plan Opus's turn puts up is always written - card_rule.put_up)
    # (Opus's line was written about the values as they were: from here on the rows say it alone)
    new = {**without_line({**row, "form": form}), "revision": change["revision"], "at": now, "finger": f"{CR.SAVED}{change['id']}",
           **({"part": holds} if holds else {})}
    if not _write_log(sid, [*_log(sid), change]) or not CR._write(sid, new):
        return "refused", row, None, NOT_KEPT
    hold_in_hand(sid, [])
    CR.push_changed(sid)
    logger.info("card form: card %s saved by the user as revision %s (%s) - session=%s", new["id"], new["revision"],
                change["id"], sid)
    return CR.OK, new, change, ""


# ----------------------------------------------------------------------------------------- what Opus is told
NOT_KEPT = "The card could not be saved just now. Nothing changed. Save again."
SAVED_TOLD = ("THE USER SAVED THE CARD (nobody typed this: they changed “{title}” on the card and pressed Save; it is "
              "revision {revision} now). What changed: {said}. It is set in your commands (source from card), and what is "
              "about the part itself on the part check's stage: keep it "
              "and build on it unless the user takes it back; do not answer it unless it matters to what they ask now.")


def _told(change: dict[str, Any], title: str, got: dict[str, Any]) -> str:
    line = SAVED_TOLD.format(title=title or "the card", revision=change.get("revision"),
                             said="; ".join(change.get("said") or []) or "nothing")
    if got.get("refused"):
        line += (" Your commands refused some of it, so the card goes back to the plan for those (say why in one line "
                 "when you answer): " + "; ".join(got["refused"]))
    return line


def next_turn_words(session: Any) -> str:
    """WHAT OPUS READS OF THE USER'S SAVES, on its next turn only (the turn_context hook, engineer/ws_tools/card_saved):
    the lines kept since its last turn, then cleared. "" with none."""
    s = getattr(session, "s", None)
    if not isinstance(s, dict):
        return ""
    lines = [str(x) for x in s.pop(SAID, None) or [] if str(x).strip()]
    return "\n".join(lines)


# ------------------------------------------------------------------------------------- taken into the record
def _src(change_id: str) -> dict[str, str]:
    from meshpipeline.engineer.controls import FROM_CARD
    return {"from": FROM_CARD, "change": change_id}


def _base(controls: list[dict[str, Any]], op: str, where: Any, *, any_where: bool = False) -> dict[str, Any]:
    got = _last(controls, op, where, any_where=any_where)
    c = {k: copy.deepcopy(v) for k, v in (got or {}).items() if k not in ("id", "warnings", "note")}
    c["op"] = op
    c["sources"] = dict(c.get("sources") or {})
    return c


def actions(s: dict[str, Any], op: dict[str, Any], change_id: str) -> list[tuple[str, Any]]:
    """ONE EDIT AS RECORD ACTIONS on Opus's commands: ("add", command) - a command that replaces the one on the same
    places, the fields not changed kept with their own sources; ("remove", (op, where | None)); ("engine", name)."""
    ctl = effective(s.get("controls"))
    src = _src(change_id)
    name = op.get("op")
    if name == "set":
        key = str(op.get("key"))
        if key == "mesher":
            return [("engine", str(op.get("value")))]
        from meshpipeline.application.card_older import ROWS_WERE
        if key in ROWS_WERE:                 # (saved on an older card: its row is another one's now)
            key, field = ROWS_WERE[key], SETTINGS[ROWS_WERE[key]][3]
            if (_last(ctl, SETTINGS[key][2], any_where=True) or {}).get(field) is not None:
                return []                    # (that one is what is built, and the card says so)
        if key == "part.up":                # (which way is up stands with the ground, set or not: one place)
            c = _base(ctl, "ground", None, any_where=True)
            if _last(ctl, "ground", any_where=True) is None:
                c["on"] = None
            return [("add", {**c, "up": op.get("value"), "sources": {**c["sources"], "up": src}})]
        if key.startswith("part.") or key not in SETTINGS:
            return []                       # (the part check's stage has it already; a setting there is no more)
        _stage, _label, cop, field, _unit, rng = SETTINGS[key]
        where = ["all"] if key == "size.base" else op.get("where") if key in _PLACED else None
        c = _base(ctl, cop, where, any_where=where is None)
        if where is not None:
            c["where"] = where
        if cop == "domain" and op.get("unit"):
            c["unit"] = "mm" if op["unit"] == "mm" else "lengths"        # (as its row was shown)
        if cop == "ground" and not c.get("up") and op.get("up"):
            c["up"], c["sources"]["up"] = str(op["up"]), src
        if key == "domain.top":
            c.pop("bottom", None)            # (one distance: the row's)
            c["sources"].pop("bottom", None)
        if cop == "elements" and not c.get("kind"):
            from meshpipeline.engineer.routes.gmsh_fea import ELEMENT_KINDS
            c["kind"] = ELEMENT_KINDS[0]
        v = op.get("value")
        n = _num(v)
        c[field] = int(n) if rng and rng.get("whole") and n is not None else v
        if rng is not None or key in ("flow.direction", "ground"):
            c["sources"][field] = src
        if cop == "mesh_as":
            c.setdefault("as", "solid")
        if cop == "layers" and c.get("count") is None and op.get("count") is not None:
            c["count"], c["sources"]["count"] = int(op["count"]), src
        if key in _HEIGHTS and op.get("instead"):
            c.pop(SETTINGS[_HEIGHTS[key]][3], None)
            c["sources"].pop(SETTINGS[_HEIGHTS[key]][3], None)
        if not c["sources"]:
            c.pop("sources")
        whole = key == "mesh_as" and where == ["all"]
        return [*([("remove", (cop, None))] if whole else []), ("add", c)]
    if name == "add_local_size":
        return [("add", {"op": "size", "where": list(op["where"]), "size_mm": op["value"],
                         "sources": {"size_mm": src}})]
    if name == "remove_local_size":
        return [("remove", ("size", list(op["where"])))]
    if name in ("add_limit", "remove_limit"):
        metric = str(op.get("metric"))
        if metric not in LIMITS:
            return []
        if metric == COUNT:
            if name == "remove_limit":
                return [("remove", ("count_target", None))]
            return [("add", {"op": "count_target", "elements": int(op["value"]), "sources": {"elements": src}})]
        from meshpipeline.engineer.controls import QUALITY_LIMITS
        c = _base(ctl, "quality_limits", None, any_where=True)
        if name == "add_limit":
            c[metric], c["sources"][metric] = op["value"], src
        else:
            c.pop(metric, None)
            c["sources"].pop(metric, None)
            if not any(c.get(k) is not None for k in QUALITY_LIMITS):
                return [("remove", ("quality_limits", None))]
        return [("add", c)]
    if name in ("set_detail", "remove_detail"):
        return [("change", DETAILS.change(s.get("controls") or [], op, src))]
    if name == "tick_output":
        ex = _last(ctl, "exports", None, any_where=True) or {}
        formats = [str(f).lower() for f in ex.get("formats") or []]
        fmt = str(op.get("format"))
        from meshpipeline.engines.cfd_exports import EXPORT_ARTIFACTS
        flow = [k for k, _f, _l in EXPORT_ARTIFACTS]
        if fmt in flow:                    # (a flow mesh's downloads are all made unless left out)
            out = set(ex.get("leave_out") or []) - {fmt} | (set() if op.get("ticked") else {fmt})
            return ([("add", {"op": "exports", "leave_out": [k for k in flow if k in out]})] if out
                    else [("remove", ("exports", None))])
        formats = [f for f in formats if f != fmt] + ([fmt] if op.get("ticked") else [])
        if not formats:
            return [("remove", ("exports", None))]
        return [("add", {"op": "exports", "formats": formats})]
    return []


def _remove(s: dict[str, Any], op: str, where: Any) -> None:
    s["controls"] = [c for c in s.get("controls") or [] if not (
        c.get("op") == op and (where is None or _where_key(c.get("where")) == _where_key(where)))]


def _engine(session: Any, name: str) -> str:
    """The mesher set on the card: "" when taken, else why not."""
    from meshpipeline.engineer import catalog as CAT
    ok, why = CAT.check_choice(name, str(session.purpose), CAT.connected(session.routes))
    if not ok:
        return why
    session.s["engine"], session.s["engine_as_asked"], session.s["proposed_engine"] = name, True, None
    return ""


def _swap(session: Any, gone: list[Any], come: list[dict[str, Any]]) -> str:
    """The commands of one line changed in the record: "" when taken, else why not, with the record as it was."""
    s, was = session.s, list(session.s.get("controls") or [])
    s["controls"] = [c for c in was if not any(c is g for g in gone)]
    for c in come:
        got = session._add(c)
        if isinstance(got, dict) and got.get("refused"):
            s["controls"] = was
            why = got["refused"]
            return "; ".join(why) if isinstance(why, list) else str(why)
    return ""


def _renamed(op: dict[str, Any], renamed: dict[str, Any] | None) -> dict[str, Any]:
    """The op with the places the part's new reading renamed (engines/fea_engineer: REC.match_ids); a body of an assembly that was not
    joined yet is several parts now (engineer/bodies)."""
    return {**op, **{k: REC.rename(op[k], renamed) for k in ("where", "of") if renamed and op.get(k)}}


def take(session: Any, session_id: str, *, renamed: dict[str, Any] | None = None, for_next_turn: bool = True) -> list[str]:
    """THE CARD'S SAVES INTO OPUS'S RECORD: every Save not taken yet, in order, as commands whose source is
    the card (each checked as Opus's own are: places exist, values a mesher takes). Run before a talk turn and before a
    build, so Proceed builds what the card shows. Each change is taken once (s["card_changes"]); a command the record
    refuses is said. What Opus is told of them, as lines ([] with nothing new) - kept in the record for its next turn's
    context (`for_next_turn`; a build tells them in its own facts). Never raises: a Save that could not be taken is
    taken by the next turn. `renamed`: face / edge ids the build's own reading of the part renamed."""
    out: list[str] = []
    try:
        log = _log(str(session_id))
    except Exception:  # noqa: BLE001
        logger.warning("card form: the card's changes were not read - session=%s", session_id, exc_info=True)
        return out
    s = session.s
    have = s.setdefault("card_changes", {})
    todo = [c for c in log if c["id"] not in have]
    if not todo:
        return out
    t_before = getattr(session, "t", None)
    session.t = {"warnings": []}
    try:
        for ch in todo:
            before = copy.deepcopy(s.get("controls") or [])
            # (`words`: how many of the user's messages there were by then - only later ones stand over what they saved)
            have[ch["id"]] = {"at": time.time(), "set": [], "refused": [], "words": len(s.get("said") or [])}
            try:
                for op in ch.get("ops") or []:
                    for act, arg in actions(s, _renamed(op, renamed), ch["id"]):
                        if act == "engine":
                            why = _engine(session, arg)
                            have[ch["id"]]["set" if not why else "refused"].append(f"mesher {arg}" + (
                                f": {why}" if why else ""))
                        elif act == "remove":
                            _remove(s, *arg)
                            have[ch["id"]]["set"].append(f"removed {arg[0]}")
                        elif act == "change":
                            why = _swap(session, *arg)
                            have[ch["id"]]["refused" if why else "set"].append(f"{(op.get('of') or {}).get('op')}{why and ': ' + why}")
                        else:
                            got = session._add(arg)
                            if isinstance(got, dict) and got.get("refused"):
                                why = got["refused"]
                                have[ch["id"]]["refused"].append(
                                    f"{arg.get('op')}: " + ("; ".join(why) if isinstance(why, list) else str(why)))
                            else:
                                have[ch["id"]]["set"].append(f"{(got or {}).get('set', '')} {arg.get('op')}".strip())
            except Exception:  # noqa: BLE001 - not taken: the next turn takes it
                s["controls"] = before
                have.pop(ch["id"], None)
                logger.warning("card form: change %s was not taken - session=%s", ch["id"], session_id, exc_info=True)
                continue
            got = have[ch["id"]]
            if any(map(DETAILS.in_words, ch.get("ops") or [])):
                s["card_plan_since"] = [*(s.get("card_plan_since") or []), *map(str, ch.get("said") or [])]
            out.append(_told(ch, str(ch.get("title") or ""), got))
            logger.info("card form: change %s taken into the record (%s) - session=%s", ch["id"], got, session_id)
    finally:
        session.t = t_before if t_before is not None else {}
    if out and for_next_turn:
        s[SAID] = [*(s.get(SAID) or []), *out]
    return out


__all__ = ["ABOVE", "ABOVE_AND_BELOW", "BASE", "COUNT", "EditError", "LIMITS", "LOG", "OPS", "RowErrors", "SAID", "SETTINGS", "actions", "changes",
           "edit_form", "effective", "family_form", "finish", "next_turn_words", "options", "page_form", "place_words", "plan_form", "plan_line",
           "plan_line_off", "save", "setting_id", "study_form", "take", "untaken", "with_commands", "with_live"]
