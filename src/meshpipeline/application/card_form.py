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
from typing import Any

logger = logging.getLogger(__name__)

#: the saved-changes log, beside the card record
LOG = "card_changes.json"
MAX_LOG = 60
#: ops one Save may carry
MAX_OPS = 40
OPS = ("set", "add_limit", "remove_limit", "add_local_size", "remove_local_size", "tick_output")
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
    "domain.top": ("Far field", "Above", "domain", "top", "mm", {"gt": 0}),
    "domain.bottom": ("Far field", "Below", "domain", "bottom", "mm", {"gt": 0}),
}
#: the ways a flow can run, as set_flow takes them
_FLOWS = ("+x", "-x", "+y", "-y", "+z", "-z")
#: the per-place keys (a setting of a command that names its places)
_PLACED = ("size.local", "refinement", "refinement.points_per_circle", "refinement.through_thickness", "layers.count",
           "layers.first", "layers.growth", "layers.total")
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
#: the words of a solver file the FEA route writes, by its suffix
FILE_WORDS = {"inp": "Abaqus / CalculiX .inp", "bdf": "Nastran .bdf", "cdb": "Ansys .cdb", "msh": "gmsh .msh",
              "unv": "I-DEAS universal .unv", "k": "LS-DYNA .k", "med": "MED", "cgns": "CGNS"}
_OP_WORDS = {"<=": "≤", ">=": "≥", "<": "<", ">": ">", "==": "=", "~": "about"}
_PLACE_RE = re.compile(r"^[FPE]\d+$")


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
    """The commands that build: a later command of the same kind on the same places replaces the earlier (as
    engineer/session._effective reads them), in the order each was last set."""
    seen: dict[str, dict[str, Any]] = {}
    for c in controls or []:
        if not isinstance(c, dict) or not c.get("op"):
            continue
        key = json.dumps([c.get("op"), c.get("where")], sort_keys=True, default=str)
        seen.pop(key, None)
        seen[key] = c
    return list(seen.values())


def _last(controls: list[dict[str, Any]], op: str, where: Any = None, *, any_where: bool = False) -> dict | None:
    for c in reversed(controls):
        if c.get("op") == op and (any_where or _where_key(c.get("where")) == _where_key(where)):
            return c
    return None


def _group_names(controls: Any) -> dict[str, str]:
    """The user's / Opus's group names: the places' key -> the name (op group)."""
    names: dict[str, str] = {}
    for c in controls or []:
        if isinstance(c, dict) and c.get("op") == "group" and c.get("name"):
            places = [*(c.get("faces") or []), *(c.get("parts") or [])]
            names[_where_key(sorted(str(p) for p in places))] = str(c["name"])
    return names


def place_words(where: Any, names: dict[str, str] | None = None) -> str:
    """Where a setting applies, in the user's terms: the whole part, a group's name, or the places' ids."""
    items = where if isinstance(where, list) else [where] if where else []
    if items == ["all"]:
        return "Whole part"
    if all(isinstance(w, str) for w in items):
        named = (names or {}).get(_where_key(sorted(items)))
        if named:
            return named
        return ", ".join(items)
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


def _limit(metric: str, value: Any, *, removable: bool = True, label: str = "", op: str = "", unit: str = "") -> dict:
    spec = LIMITS.get(metric)
    return {"metric": metric, "label": label or (spec[0] if spec else metric), "op": op or (spec[1] if spec else "<="),
            "value": _clean(value), "unit": unit if unit or not spec else spec[2], "removable": bool(removable)}


def _limit_choice(metric: str) -> dict[str, Any]:
    label, op, unit, rng = LIMITS[metric]
    return {"metric": metric, "label": label, "op": op, "unit": unit, "range": dict(rng)}


# ----------------------------------------------------------------------------------------------- the plan's form
def _engines(purpose: str) -> list[dict[str, Any]]:
    from meshpipeline.engineer import catalog as CAT
    return [_choice(n, str(e.get("name_user_reads") or n)) for n, e in CAT.ENGINES.items()
            if purpose in (e.get("purposes") or [])]


def _limit_metrics(purpose: str, engine: str) -> list[str]:
    """The limits the route measures: on an FEA solid (gmsh) the ones its check measures; on a flow mesh every quality
    limit the commands take; and the count target on both."""
    from meshpipeline.engineer.controls import QUALITY_LIMITS
    if engine == "gmsh":
        from meshpipeline.engineer.routes.gmsh_fea import MEASURED_LIMITS
        quality = [k for k, _w, _most in MEASURED_LIMITS]
    else:
        quality = list(QUALITY_LIMITS)
    return [*[k for k in quality if k in LIMITS], COUNT]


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


def plan_form(s: dict[str, Any], *, purpose: str, facts: Any = None) -> dict[str, Any]:
    """THE PLAN'S FORM, from Opus's record as it stands (`s`: engineer/session's s): what it is for, the mesher, the
    element type and order, the sizes, refinement, layers, the limits, the files. Only what the record has (and, on the
    gmsh FEA route, the element type / order / volume mesher the route builds when none is set, the
    route's own answer: `facts`, the part's scene facts, name the mesher this kind of part gets)."""
    purpose = "cfd" if str(purpose or "").startswith("cfd") else "fea"
    engine = str(s.get("engine") or "")
    ctl = effective(s.get("controls"))
    names = _group_names(s.get("controls"))
    settings: list[dict[str, Any]] = [_setting("mesher", engine, editable=True, allowed=_engines(purpose))]
    form: dict[str, Any] = {"version": 1, "goal": {"analysis": purpose, "text": str(s.get("card_plan") or "").strip()},
                            "settings": settings, "limits": [], "limit_choices": [], "add_local_size": False,
                            "variables": [], "outputs": []}
    if engine == "shell":
        # (the shell route takes the user's words, not commands: nothing else on it is set from the card)
        return form
    el = _last(ctl, "elements", any_where=True) or {}
    if engine == "gmsh":
        from meshpipeline.engineer.routes.gmsh_fea import (
            DEFAULT_ORDER,
            ELEMENT_KINDS,
            VOLUME_MESHERS,
            default_mesher,
        )
        vm = _last(ctl, "volume_mesher", any_where=True) or {}
        settings.append(_setting("volume_mesher", str(vm.get("algorithm") or default_mesher(facts)), editable=True,
                                 allowed=[_choice(k, {"hxt": "HXT"}.get(k, k.capitalize())) for k in VOLUME_MESHERS]))
        kind = str(el.get("kind") or ELEMENT_KINDS[0])
        settings.append(_setting("elements.kind", kind, editable=True,
                                 allowed=[_choice(k, k.replace("_", " ").capitalize()) for k in ELEMENT_KINDS]))
        settings.append(_setting("elements.order", int(_num(el.get("order")) or DEFAULT_ORDER), editable=True,
                                 allowed=[_choice(1, "Linear"), _choice(2, "Quadratic")]))
    elif el.get("kind"):
        # (a flow mesh's cell shapes come with its engine: said, not changed here)
        settings.append(_setting("elements.kind", str(el["kind"]), editable=False))
    for c in ctl:
        op, where = c.get("op"), c.get("where")
        if op == "size" and _num(c.get("size_mm")) is not None:
            if where == ["all"]:
                settings.append(_setting("size.base", _num(c["size_mm"]), editable=True))
            else:
                settings.append(_setting("size.local", _num(c["size_mm"]), editable=True, where=where,
                                         place=place_words(where, names), removable=True))
        elif op == "growth" and _num(c.get("rate")) is not None:
            settings.append(_setting("growth", _num(c["rate"]), editable=True))
        elif op == "auto_refinement" and isinstance(c.get("on"), bool):
            w = where or ["all"]
            settings.append(_setting("refinement", c["on"], editable=True, where=w, place=place_words(w, names),
                                     allowed=[_choice(True, "On"), _choice(False, "Off")]))
            for key, field in (("refinement.points_per_circle", "points_per_circle"),
                               ("refinement.through_thickness", "elements_through_thickness")):
                if _num(c.get(field)) is not None:
                    settings.append(_setting(key, int(_num(c[field]) or 0), editable=True, where=w,
                                             place=place_words(w, names)))
        elif op == "layers" and _num(c.get("count")) is not None:
            for key in ("layers.count", "layers.first", "layers.growth", "layers.total"):
                field = SETTINGS[key][3]
                v = _num(c.get(field))
                if v is not None:
                    settings.append(_setting(key, int(v) if key == "layers.count" else v, editable=True, where=where,
                                             place=place_words(where, names)))
        elif op == "flow" and c.get("direction") in _FLOWS:
            settings.append(_setting("flow.direction", c["direction"], editable=True,
                                     allowed=[_choice(d, d.replace("-", "−")) for d in _FLOWS]))
        elif op == "ground" and c.get("up"):
            settings.append(_setting("ground", bool(c.get("on", True)), editable=True,
                                     allowed=[_choice(True, "Yes"), _choice(False, "No")]))
        elif op == "domain":
            for key in [k for k in SETTINGS if k.startswith("domain.")]:
                v = _num(c.get(SETTINGS[key][3]))
                if v is not None:
                    settings.append(_setting(key, v, editable=True,
                                             unit="body lengths" if c.get("unit") == "lengths" else "mm"))
    metrics = _limit_metrics(purpose, engine)
    ql = _last(ctl, "quality_limits", any_where=True) or {}
    limits = form["limits"]
    for k in LIMITS:
        if k != COUNT and _num(ql.get(k)) is not None:
            limits.append(_limit(k, _num(ql[k])))
    ct = _last(ctl, "count_target", any_where=True) or {}
    if _num(ct.get("elements")) is not None:
        limits.append(_limit(COUNT, int(_num(ct["elements"]) or 0)))
    have = {lim["metric"] for lim in limits}
    form["limit_choices"] = [_limit_choice(m) for m in metrics if m not in have]
    form["add_local_size"] = True
    form["outputs"] = _outputs(engine, ctl)
    return finish(form)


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
def study_form(study: dict[str, Any], *, points: int | None = None) -> dict[str, Any]:
    """A STUDY'S FORM, from its record: its aim, its limits (field, op, value), what it varies (from, to; count: the
    first round's builds, when it has them)."""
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
                          "count": int(points) if points else None, "unit": unit, "editable": False})
    return finish({"version": 1, "goal": goal, "settings": [], "limits": limits, "limit_choices": [],
                   "add_local_size": False, "variables": variables, "outputs": []})


def family_form(pay: dict[str, Any]) -> dict[str, Any]:
    """A FAMILY'S FORM, from its proposal (version_service.propose_family's payload): the size from the coarse to the
    fine mesh (or, with no size set, every size's scale), and how many meshes."""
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
    return finish({"version": 1, "goal": {"text": str(pay.get("set") or pay.get("name") or "")}, "settings": [],
                   "limits": [], "limit_choices": [], "add_local_size": False, "variables": variables, "outputs": []})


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
    if name == "tick_output":
        return f"output:{op.get('format')}"
    return ""


def edit_form(form: dict[str, Any], ops: Any, *, kind: str) -> tuple[dict[str, Any], list[str], list[dict[str, Any]]]:
    """A SAVE, CHECKED ROW BY ROW: (the form with it - its saved values now these -, what changed in plain words, the
    ops as checked - their values as the form took them). EditError when the Save as a whole can't be taken (no form,
    nothing in it, a card that is not a plan); RowErrors with every row whose value can't work, each in a few words;
    nothing is changed then."""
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
    said: list[str] = []
    norm: list[dict[str, Any]] = []
    bad: list[dict[str, Any]] = []
    for i, raw in enumerate(ops):
        try:
            op = copy.deepcopy(_check_op(raw))
            name = op["op"]
            said.append({"set": _set, "add_limit": _add_limit, "remove_limit": _remove_limit,
                         "add_local_size": _add_local, "remove_local_size": _remove_local,
                         "tick_output": _tick}[name](new, op))
            norm.append(op)
        except EditError as exc:
            bad.append({"op": i, "id": _op_row_id(raw), "why": str(exc)})
    if bad:
        raise RowErrors(bad)
    return finish(new), said, norm


def _set(form: dict[str, Any], op: dict[str, Any]) -> str:
    key, where = str(op.get("key") or ""), op.get("where")
    if key not in SETTINGS:
        raise EditError("That setting is not on the card.")
    row = _row_of(form, key, where)
    if row is None:
        raise EditError("That setting is not on the card.")
    if not row.get("editable"):
        raise EditError(f"{row['label']} can't be changed on the card.")
    what = row["label"] + (f" on {row['place']}" if row.get("place") and row.get("place") != "Whole part" else "")
    v = _value(row, op.get("value"), what)
    op["value"] = v
    if key in _PLACED:
        op["where"] = list(row.get("where") or [])
    was = row.get("value")
    row["value"] = v
    return f"{what}: {_choice_label(row, was)} → {_choice_label(row, v)}"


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
    spec = _limit_spec(form, metric)
    if spec is None:
        raise EditError("That limit is not one this card offers.")
    rng = spec.get("range") or (LIMITS[metric][3] if metric in LIMITS else {})
    v = _in_range(rng, op.get("value"), spec["label"])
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
    form["limit_choices"] = [c for c in form.get("limit_choices") or [] if c.get("metric") != metric]
    return f"Added limit: {words}"


def _remove_limit(form: dict[str, Any], op: dict[str, Any]) -> str:
    metric = str(op.get("metric") or "")
    lim = next((x for x in form.get("limits") or [] if x.get("metric") == metric), None)
    if lim is None:
        raise EditError("That limit is not on the card.")
    if not lim.get("removable", True):
        raise EditError(f"{lim['label']} can't be taken off the card.")
    form["limits"] = [x for x in form["limits"] if x is not lim]
    if metric in LIMITS:
        form.setdefault("limit_choices", []).append(_limit_choice(metric))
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


def save(session_id: str, card_id: str, revision: int, ops: Any) -> tuple[str, dict | None, dict | None, Any]:
    """THE USER SAVED THE CARD, on the revision they saw (the caller holds the session's row lock): every row checked,
    the form taken at the card's next revision (the same card), what changed kept for Opus's next turn, the page told
    by the card's own push. (card_rule's OK / OLD / NONE / BUSY, or "refused", the card as it stands, the Save, the
    plain reason - a string, or the rows' list). Starts nothing, stores no chat message and asks Opus nothing."""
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
        return CR.OLD, row, None, ""
    try:
        form, said, ops = edit_form(row.get("form") or {}, ops, kind=str(row.get("kind")))
    except RowErrors as exc:
        return "refused", row, None, exc.rows
    except EditError as exc:
        return "refused", row, None, str(exc)
    now = time.time()
    change = {"id": f"cs_{uuid.uuid4().hex[:12]}", "card_id": str(row["id"]), "kind": row.get("kind"),
              "from_revision": int(row.get("revision") or 1), "revision": int(row.get("revision") or 1) + 1,
              "title": str(row.get("title") or ""), "at": now, "ops": ops, "said": said}
    # (the record has not taken it yet: the next plan Opus's turn puts up is always written - card_rule.put_up)
    new = {**row, "revision": change["revision"], "at": now, "form": form, "finger": f"saved:{change['id']}"}
    if not _write_log(sid, [*_log(sid), change]):
        return CR.BUSY, row, None, ""
    if not CR._write(sid, new):
        return CR.BUSY, row, None, ""
    CR.push_changed(sid)
    logger.info("card form: card %s saved by the user as revision %s (%s) - session=%s", new["id"], new["revision"],
                change["id"], sid)
    return CR.OK, new, change, ""


# ----------------------------------------------------------------------------------------- what Opus is told
SAVED_TOLD = ("THE USER SAVED THE CARD (nobody typed this: they changed “{title}” on the card and pressed Save; it is "
              "revision {revision} now). What changed: {said}. It is set in your commands (source from card): keep it "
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
        _stage, _label, cop, field, _unit, rng = SETTINGS[key]
        where = ["all"] if key == "size.base" else op.get("where") if key in _PLACED else None
        c = _base(ctl, cop, where, any_where=where is None)
        if where is not None:
            c["where"] = where
        if cop == "elements" and not c.get("kind"):
            from meshpipeline.engineer.routes.gmsh_fea import ELEMENT_KINDS
            c["kind"] = ELEMENT_KINDS[0]
        v = op.get("value")
        n = _num(v)
        c[field] = int(n) if rng and rng.get("whole") and n is not None else v
        if rng is not None or key == "flow.direction":
            c["sources"][field] = src
        if not c["sources"]:
            c.pop("sources")
        return [("add", c)]
    if name == "add_local_size":
        return [("add", {"op": "size", "where": list(op["where"]), "size_mm": op["value"],
                         "sources": {"size_mm": src}})]
    if name == "remove_local_size":
        return [("remove", ("size", list(op["where"])))]
    if name in ("add_limit", "remove_limit"):
        metric = str(op.get("metric"))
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


def _renamed(op: dict[str, Any], renamed: dict[str, str] | None) -> dict[str, Any]:
    """The op with the places the part's new reading renamed (engines/fea_engineer: REC.match_ids)."""
    if not renamed or not isinstance(op.get("where"), list):
        return op
    return {**op, "where": [renamed.get(w, w) if isinstance(w, str) else w for w in op["where"]]}


def take(session: Any, session_id: str, *, renamed: dict[str, str] | None = None, for_next_turn: bool = True) -> list[str]:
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
            have[ch["id"]] = {"at": time.time(), "set": [], "refused": []}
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
            out.append(_told(ch, str(ch.get("title") or ""), got))
            logger.info("card form: change %s taken into the record (%s) - session=%s", ch["id"], got, session_id)
    finally:
        session.t = t_before if t_before is not None else {}
    if out and for_next_turn:
        s[SAID] = [*(s.get(SAID) or []), *out]
    return out


__all__ = ["COUNT", "EditError", "LIMITS", "LOG", "OPS", "RowErrors", "SAID", "SETTINGS", "actions", "changes",
           "edit_form", "effective", "family_form", "finish", "next_turn_words", "place_words", "plan_form", "save",
           "setting_id", "study_form", "take", "untaken"]
