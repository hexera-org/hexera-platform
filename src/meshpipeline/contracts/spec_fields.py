# Responsibility: WHAT A MODEL SPEC HOLDS (NOTE-spec1, spec5, spec6): its fields, every kind of requirement the model knows
#   (ACTIONS), and the check of a spec from anywhere - a model's answer, a stored file, an edit - field by field.
# Boundaries: pure over plain data. A value nobody said is None; what is dropped is told in `said`.
# Collaborates with: contracts/model_spec.py (which re-exports it: the spec's shape is described there),
#   contracts/spec_edits.py (the user's edits on top), contracts/spec_card.py (the card's rows).
from __future__ import annotations

import copy
import math
import re
from collections.abc import Iterable, Mapping
from typing import Any

VERSION = 1

TREATMENTS = ("shell", "solid", "solid_hex", "leave_out")
ANALYSES = ("modal", "static", "buckling", "frequency_response", "random", "thermal")
CONNECTION_KINDS = ("bolt", "bonded", "contact")
ELEMENTS = ("CBUSH", "RBE2", "RBE3", "CBAR", "CBEAM", "CELAS", "MPC", "CONTACT")
CONSTRAINT_KINDS = ("spc", "fixed", "pinned", "symmetry")
LOAD_KINDS = ("grav", "force", "pressure", "moment", "temperature")
SHELL_ELEMENTS = ("quads", "triangles")
STATUSES = ("applied", "next_best", "not_possible")
AXES = ("x", "y", "z")

#: a size or thickness is believable from a micron to ten metres
MIN_MM, MAX_MM = 1e-3, 10_000.0
MAX_SAID = 60
MAX_TEXT = 400

MATERIAL_WORDS = {"aluminium": "Aluminium", "steel": "Steel", "stainless_steel": "Stainless steel",
                  "titanium": "Titanium", "copper": "Copper", "cfrp": "Carbon fibre", "plastic": "Plastic"}


def empty() -> dict:
    """A spec nobody has said anything into: every route runs exactly as before (NOTE-9)."""
    return {"version": VERSION, "analysis": [], "bodies": {}, "faces": {}, "shell_elements": None,
            "connections": [], "constraints": [], "loads": [], "options": {}, "said": [], "question": ""}


# #
# THE ACTIONS (NOTE-spec5): every kind of requirement the model knows, in one place - the words that ask for it (the
# reader's hint), the spec field it sets, what reads that field downstream, and how its row and its deck line read.
# A new kind of requirement is one entry here; an entry with a `hint` and an `options.<key>` field needs nothing else:
# the reader reads it, the spec keeps it, the card shows it, the deck writer gets it in model_spec.json.
# #

def _whole(lo: int, hi: int):
    def check(v: Any) -> int | None:
        try:
            x = int(float(v))
        except (TypeError, ValueError):
            return None
        return x if lo <= x <= hi else None
    return check


def _hz(v: Any) -> float | None:
    return _num(v, 1e-3, 1e7)


ACTIONS: dict[str, dict[str, Any]] = {
    # the built-in kinds: the reader's own branches read them (agents/intake/model_spec_reader.rules_read)
    "treatment": {"field": "bodies.<id>.treatment", "target": "body", "hint": None,
                  "hook": "engines/body_treatment.run (shell route), fea_driver.mesh_as_of (route choice)"},
    "material": {"field": "bodies.<id>.material", "target": "body", "hint": None, "hook": "deck writer: MAT1"},
    "thickness": {"field": "bodies.<id>.thickness_mm", "target": "body", "hint": None,
                  "hook": "engines/body_treatment.apply_thickness (shell wall)"},
    "element_order": {"field": "bodies.<id>.element_order", "target": "body", "hint": None,
                      "hook": "engines/body_treatment (said as the next best where not built)"},
    "size": {"field": "bodies.<id>.size_mm | faces.<id>.size_mm", "target": "body | face", "hint": None,
             "hook": "engines/fea_driver.spec_sizes (FEA part sizes)"},
    "shell_elements": {"field": "shell_elements", "target": "model", "hint": None,
                       "hook": "pipeline_run -> fea_shell_elements (shell mesher)"},
    "connections": {"field": "connections", "target": "model", "hint": None, "hook": "deck writer: CBUSH / RBE2 / MPC"},
    "constraints": {"field": "constraints", "target": "feature | body | face", "hint": None,
                    "hook": "deck writer: SPC (+ RBE2 to a centre node)"},
    "loads": {"field": "loads", "target": "model", "hint": None, "hook": "deck writer: GRAV / FORCE + subcases"},
    "analysis": {"field": "analysis", "target": "model", "hint": None, "hook": "deck writer: SOL + case control"},
    # kinds read generically from their hint (one entry each, nothing else to wire)
    "modes": {"field": "options.modes", "target": "model",
              "hint": r"\b(?:first|lowest)\s+(\d{1,4})\s+(?:eigen)?(?:modes?|frequencies)\b|\b(\d{1,4})\s+(?:eigen)?modes\b",
              "check": _whole(1, 10_000), "hook": "deck writer: EIGRL ND",
              "row": lambda v: f"First {v} modes", "deck": lambda v: f"EIGRL: the first {v} modes",
              "said": lambda v: f"first {v} modes"},
    "freq_max_hz": {"field": "options.freq_max_hz", "target": "model",
                    "hint": r"\b(?:up to|below|under|to|max(?:imum)?(?: of)?)\s*(\d+(?:\.\d+)?)\s*hz\b",
                    "check": _hz, "hook": "deck writer: EIGRL V2",
                    "row": lambda v: f"Modes up to {v:g} Hz", "deck": lambda v: f"EIGRL: modes up to {v:g} Hz",
                    "said": lambda v: f"modes up to {v:g} Hz"},
    # mesh asks (NOTE-spec6): the run's mesh requirements take them where the notes' own reading left them unset
    # (engines/mesh_requirements.with_spec, called by engines/meshing_standard.decide_and_base on every route)
    "global_size_mm": {"field": "options.global_size_mm", "target": "model",
                       "hint": r"\b(?:mesh|element)\s+size\b[^.;\d]{0,40}?(\d+(?:\.\d+)?)\s*mm\b|(\d+(?:\.\d+)?)\s*mm\b"
                               r"[^.;\d]{0,24}\b(?:elsewhere|everywhere|overall|globally)\b|\b(?:elsewhere|everywhere|"
                               r"overall|globally)\b[^.;\d]{0,24}?(\d+(?:\.\d+)?)\s*mm\b"
                               # NOTE-46: "5 mm on the whole part", "the entire model at 3 mm" (never "this whole part":
                               # with a pick, that is the picked body's size - NOTE-43)
                               r"|(\d+(?:\.\d+)?)\s*mm\b[^.;\d]{0,24}\b(?:the|all of the)\s+(?:whole|entire)\s+"
                               r"(?:part|model|mesh|assembly|thing)\b|\b(?:the|all of the)\s+(?:whole|entire)\s+"
                               r"(?:part|model|mesh|assembly|thing)\b[^.;\d]{0,24}?(\d+(?:\.\d+)?)\s*mm\b",
                       "check": lambda v: _num(v), "hook": "engines/mesh_requirements.with_spec -> sizes.global_mm",
                       "row": lambda v: f"Elements about {v:g} mm", "deck": lambda v: f"mesh: elements about {v:g} mm",
                       "said": lambda v: f"elements about {v:g} mm"},
    "wall_elements": {"field": "options.wall_elements", "target": "model",
                      "hint": r"(\d{1,2})\s+(?:\w+\s+)?elements?\s+(?:through|across)\s+(?:the\s+|each\s+|every\s+|its\s+)?"
                              r"(?:\w+\s+)?(?:walls?|thickness)\b",
                      "check": _whole(1, 20), "hook": "engines/mesh_requirements.with_spec -> control wall_elements",
                      "row": lambda v: f"At least {v} elements through the thickness",
                      "deck": lambda v: f"mesh: at least {v} elements through each wall",
                      "said": lambda v: f"at least {v} elements through the thickness"},
    "elements_across": {"field": "options.elements_across", "target": "feature",
                        "hint": r"(\d{1,2})\s+(?:\w+\s+)?elements?\s+across\s+(?:the\s+|each\s+|every\s+)?"
                                r"(?!(?:\w+\s+)?(?:walls?|thickness)\b)",
                        "check": _whole(1, 50), "hook": "model_spec.json only (no mesher lane for one feature yet)",
                        "row": lambda v: f"At least {v} elements across the named feature",
                        "deck": lambda v: f"mesh: at least {v} elements across the named feature (asked)",
                        "said": lambda v: f"at least {v} elements across (kept; no per-feature count in the mesher yet)"},
    "cells_across": {"field": "options.cells_across", "target": "model",
                     "hint": r"(\d{1,3})\s+cells?\s+across\b",
                     "check": _whole(4, 200), "hook": "engines/mesh_requirements.with_spec -> control cells_across",
                     "row": lambda v: f"{v} cells across the passage", "deck": lambda v: f"mesh: {v} cells across",
                     "said": lambda v: f"{v} cells across the passage"},
    "layers": {"field": "options.layers", "target": "model",
               "hint": r"(\d{1,2})\s+(?:boundary|prism|inflation)[- ]?layers?\b|\b(?:boundary|prism|inflation)[- ]?"
                       r"layers?\s*[:=]?\s*(\d{1,2})\b(?!\s*(?:\.\d|mm|um|µm))",
               "check": _whole(1, 60), "hook": "engines/mesh_requirements.with_spec -> layers.count",
               "row": lambda v: f"{v} boundary layers", "deck": lambda v: f"mesh: {v} boundary layers",
               "said": lambda v: f"{v} boundary layers"},
    "first_layer_mm": {"field": "options.first_layer_mm", "target": "model",
                       "hint": r"\bfirst\s+(?:cell|layer)(?:\s+(?:height|thickness))?\s*(?:of|=|:|at)?\s*(?:around|about|"
                               r"~|approx\.?|roughly)?\s*(\d+(?:\.\d+)?)\s*mm\b",
                       "check": lambda v: _num(v, 1e-5, 100.0),
                       "hook": "engines/mesh_requirements.with_spec -> layers.first_mm",
                       "row": lambda v: f"First layer {v:g} mm", "deck": lambda v: f"mesh: first layer {v:g} mm",
                       "said": lambda v: f"first layer {v:g} mm"},
}
#: the generic kinds: option key -> its action
OPTION_ACTIONS = {a["field"].split(".", 1)[1]: (k, a) for k, a in ACTIONS.items()
                  if str(a.get("field", "")).startswith("options.")}


def read_options(ask: str) -> list[tuple[str, Any, str]]:
    """The generic kinds one ask states: (option key, value, words for its said row) each (NOTE-spec5)."""
    out = []
    low = str(ask or "").lower()
    for key, (_name, a) in OPTION_ACTIONS.items():
        m = re.search(a["hint"], low) if a.get("hint") else None
        if not m:
            continue
        raw = next((g for g in m.groups() if g is not None), None)
        v = a["check"](raw)
        if v is not None:
            out.append((key, v, a["said"](v)))
    return out


def _options(raw: Any) -> dict:
    if not isinstance(raw, Mapping):
        return {}
    out = {}
    for k, v in raw.items():
        got = OPTION_ACTIONS.get(str(k))
        if got is not None and got[1]["check"](v) is not None:
            out[str(k)] = got[1]["check"](v)
    return out


# #
# checking a spec from anywhere (a model's answer, a stored file, an edit)
# #

def _num(v: Any, lo: float = MIN_MM, hi: float = MAX_MM) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return round(x, 6) if math.isfinite(x) and lo <= x <= hi else None


def _text(v: Any, n: int = MAX_TEXT) -> str:
    return " ".join(str(v or "").split())[:n]


def _pick(v: Any, allowed: Iterable[str]) -> str | None:
    t = str(v or "").strip().lower().replace(" ", "_").replace("-", "_")
    return t if t in allowed else None


_MATERIAL_ALIASES = {"aluminum": "aluminium", "al": "aluminium", "alu": "aluminium", "steel": "steel",
                     "stainless": "stainless_steel", "titanium": "titanium", "ti": "titanium", "copper": "copper",
                     "carbon_fibre": "cfrp", "carbon_fiber": "cfrp", "cfrp": "cfrp", "plastic": "plastic"}


def material_of(v: Any) -> str | None:
    """A material as the spec keeps it: one of MATERIAL_WORDS' keys, an alloy kept as its family ("Al 7075" ->
    aluminium), or the user's own short word when it is none of those; None for nothing."""
    t = _text(v, 60).lower()
    if not t:
        return None
    k = t.replace(" ", "_").replace("-", "_")
    if k in MATERIAL_WORDS:
        return k
    for word, kept in _MATERIAL_ALIASES.items():
        if re.search(rf"(?<![a-z]){re.escape(word.replace('_', ' '))}(?![a-z])", t.replace("_", " ")):
            return kept
    if re.search(r"\b(?:20|50|60|70)\d\d\b", t):          # 2024, 6061, 7075: aluminium alloys
        return "aluminium"
    return t


def _body(raw: Any) -> dict:
    r = raw if isinstance(raw, Mapping) else {}
    order = r.get("element_order")
    try:
        order = int(order) if order is not None else None
    except (TypeError, ValueError):
        order = None
    return {"name": _text(r.get("name"), 120), "treatment": _pick(r.get("treatment"), TREATMENTS),
            "thickness_mm": _num(r.get("thickness_mm")), "material": material_of(r.get("material")),
            "element_order": order if order in (1, 2) else None, "size_mm": _num(r.get("size_mm"))}


def _axes(v: Any) -> list[str]:
    if isinstance(v, str):
        v = re.findall(r"[xyz]", v.lower())
    return [a for a in AXES if a in {str(x).strip().lower() for x in (v or [])}]


def _at(v: Any) -> str | list[str]:
    if isinstance(v, (list, tuple)):
        return [_text(x, 80) for x in v if _text(x, 80)][:200]
    return _text(v, 160) or "holes"


def _connection(raw: Any, bodies: set[str] | None) -> dict | None:
    if not isinstance(raw, Mapping):
        return None
    kind = _pick(raw.get("kind"), CONNECTION_KINDS)
    between = [str(b) for b in raw.get("between") or [] if str(b)]
    if bodies is not None:
        between = [b for b in between if b in bodies]
    if not kind or len(between) < 2:
        return None
    el = str(raw.get("element") or "").strip().upper() or None
    stiff = raw.get("stiffness")
    return {"kind": kind, "between": between[:2], "at": _at(raw.get("at")),
            "element": el if el in ELEMENTS else ("CBUSH" if kind == "bolt" else None),
            "stiffness": dict(stiff) if isinstance(stiff, Mapping) and stiff else None}


def _dofs(v: Any) -> str:
    d = "".join(sorted({c for c in str(v if v is not None else "123456") if c in "123456"}))
    return d or "123456"


def _constraint(raw: Any) -> dict | None:
    if not isinstance(raw, Mapping):
        return None
    kind = _pick(raw.get("kind"), CONSTRAINT_KINDS) or "spc"
    at = _text(raw.get("at"), 200)
    if not at:
        return None
    via = _pick(raw.get("via"), ("rbe2", "rbe3"))
    return {"kind": kind, "at": at, "dofs": _dofs(raw.get("dofs")), "via": via}


def _load(raw: Any) -> dict | None:
    if not isinstance(raw, Mapping):
        return None
    kind = _pick(raw.get("kind"), LOAD_KINDS)
    if not kind:
        return None
    out: dict[str, Any] = {"kind": kind}
    if kind == "grav":
        out.update(g=_num(raw.get("g", 1.0), 1e-6, 1e4) or 1.0, axes=_axes(raw.get("axes")) or list(AXES),
                   separate_subcases=bool(raw.get("separate_subcases", True)))
    else:
        for k in ("value", "at", "direction", "unit"):
            if raw.get(k) not in (None, ""):
                out[k] = raw[k] if not isinstance(raw[k], str) else _text(raw[k], 120)
    return out


def _said(raw: Any) -> dict | None:
    if not isinstance(raw, Mapping):
        return None
    text = _text(raw.get("text"))
    if not text:
        return None
    status = _pick(raw.get("status"), STATUSES) or "applied"
    return {"text": text, "applied_as": _text(raw.get("applied_as")), "status": status, "why": _text(raw.get("why"))}


def clean(raw: Any, *, bodies: Iterable[str] | None = None, faces: Iterable[str] | None = None) -> dict:
    """A spec checked field by field: unknown keys and values outside their lists go; a size is a believable length;
    `bodies` / `faces` (the ids the geometry has, when known) keep only rows about real bodies and faces - each one
    dropped for that reason is told in `said` (NOTE-spec2), never silently. Never raises."""
    r = raw if isinstance(raw, Mapping) else {}
    known_b = set(bodies) if bodies is not None else None
    known_f = set(faces) if faces is not None else None
    out = empty()
    dropped: list[str] = []
    out["analysis"] = [a for a in ANALYSES if a in {_pick(x, ANALYSES) for x in r.get("analysis") or []}]
    for bid, b in (r.get("bodies") or {}).items() if isinstance(r.get("bodies"), Mapping) else ():
        if known_b is not None and str(bid) not in known_b:
            dropped.append(str(bid))
            continue
        out["bodies"][str(bid)] = _body(b)
    for fid, f in (r.get("faces") or {}).items() if isinstance(r.get("faces"), Mapping) else ():
        if known_f is not None and str(fid) not in known_f:
            dropped.append(str(fid))
            continue
        size = _num((f or {}).get("size_mm")) if isinstance(f, Mapping) else None
        role = _text((f or {}).get("role"), 80) if isinstance(f, Mapping) else ""
        if size is not None or role:
            out["faces"][str(fid)] = {"size_mm": size, "role": role}
    out["shell_elements"] = _pick(r.get("shell_elements"), SHELL_ELEMENTS)
    out["connections"] = [c for c in (_connection(x, known_b) for x in r.get("connections") or []) if c][:500]
    out["constraints"] = [c for c in (_constraint(x) for x in r.get("constraints") or []) if c][:50]
    out["loads"] = [c for c in (_load(x) for x in r.get("loads") or []) if c][:50]
    out["options"] = _options(r.get("options"))
    out["said"] = [s for s in (_said(x) for x in r.get("said") or []) if s][:MAX_SAID]
    if dropped:
        out["said"].append({"text": ", ".join(dropped[:8]), "applied_as": "", "status": "not_possible",
                            "why": "not a body or face of this model"})
    out["question"] = _text(r.get("question"), 240)
    brief = brief_rows(r.get("brief"))
    if brief:
        out["brief"] = brief
    places = _places(r.get("places"))
    if places:
        out["places"] = places
    if r.get("by") in ("rules", "model"):
        out["by"] = r["by"]
    why = _text(r.get("by_why"))
    if why:
        out["by_why"] = why             # why the model's reading did not come through (in full), in plain words
    return out


# #
# THE BRIEF (NOTE-spec6): what the user told us about their part, as open rows the model picked out - never forced into
# the typed fields. A row MAY carry settings (`set`, each a path the panel may set); the typed fields the routes act on
# are folded from those, the stressed rows last so they win. A row with no setting is still a row: noted (a fact that
# changes no mesh setting but matters to the user) or not possible yet (with why).
# #

BRIEF_KINDS = ("model", "part", "feature", "face", "general")


WEIGHTS = ("stressed", "stated", "passing")
BRIEF_STATUSES = ("applied", "next_best", "not_possible", "noted")
MAX_BRIEF = 80

EDITABLE_BODY = {"treatment": TREATMENTS, "material": None, "thickness_mm": float, "element_order": (1, 2),
                 "size_mm": float}


def edit_ok(path: str, value: Any) -> bool:
    """Whether one setting is one the panel (and a brief row) may set: its path names a field and its value is one
    that field takes. Pure."""
    p = _path(path)
    if not p:
        return False
    if p[0] == "bodies" and len(p) == 3 and p[2] in EDITABLE_BODY:
        allowed = EDITABLE_BODY[p[2]]
        if value is None:
            return True
        if allowed is float:
            return _num(value) is not None
        if allowed is None:
            return bool(str(value).strip())
        return isinstance(allowed, tuple) and value in allowed
    if p[0] == "faces" and len(p) in (2, 3):
        return True
    if p[0] in ("analysis", "loads", "connections", "constraints") and len(p) <= 3:
        return True
    if p[0] == "options" and len(p) == 2 and p[1] in OPTION_ACTIONS:
        return value is None or OPTION_ACTIONS[p[1]][1]["check"](value) is not None
    if p[0] == "brief" and len(p) == 2:
        return value is None
    return p[0] == "shell_elements" and len(p) == 1 and value in (None, *SHELL_ELEMENTS)


#: NOTE-37: why a row only part of whose settings were kept is the next best, never "applied"
PART_SET_WHY = "only part of it is a setting the model takes - the rest is kept with your notes"


def _brief_row(raw: Any, k: int) -> dict | None:
    if not isinstance(raw, Mapping):
        return None
    point, quote = _text(raw.get("point"), 200), _text(raw.get("quote"), MAX_TEXT)
    if not point or not quote:
        return None                 # a row says what and where it came from, or it is no row
    about: Mapping = raw["about"] if isinstance(raw.get("about"), Mapping) else {}
    kind = _pick(about.get("kind"), BRIEF_KINDS) or "model"
    ids = [str(i) for i in about.get("ids") or [] if str(i).strip()][:40] if kind in ("part", "feature", "face") else []
    sets = [{"path": str(s["path"]), "value": copy.deepcopy(s.get("value"))}
            for s in raw.get("set") or [] if isinstance(s, Mapping) and s.get("path")
            and edit_ok(str(s["path"]), s.get("value")) and not str(s["path"]).startswith("brief")][:20]
    status = _pick(raw.get("status"), BRIEF_STATUSES) or "noted"
    why = _text(raw.get("why"))
    asked = [s for s in raw.get("set") or [] if isinstance(s, Mapping) and s.get("path")]
    if status == "applied" and sets and len(sets) < len(asked):
        # NOTE-37: a row some of whose settings are not ones the model takes is never said as applied whole
        status, why = "next_best", why or PART_SET_WHY
    return {"id": _text(raw.get("id"), 12) or f"B{k + 1}", "about": {"kind": kind, "ids": ids,
                                                                     "name": _text(about.get("name"), 120)},
            "point": point, "weight": _pick(raw.get("weight"), WEIGHTS) or "stated", "quote": quote,
            "source": _text(raw.get("source"), 120), "status": status, "why": why,
            "set": sets if status in ("applied", "next_best") else [],
            # NOTE-54: a place's finer or size ask the notes reading carries out on the run (cad/part_words, the
            # owner of sizes at areas) - applied with no setting of the spec's own
            **({"carried": CARRIED_BY_NOTES} if raw.get("carried") == CARRIED_BY_NOTES and kind == "feature" and ids
               else {})}


#: NOTE-54: a brief row whose ask the notes reading carries out on the run
CARRIED_BY_NOTES = "notes"


def brief_rows(raw: Any) -> list[dict]:
    """The brief's rows checked: each says what (point) and where it came from (quote) or it goes; settings only of
    paths the panel may set; ids kept unique."""
    out: list[dict] = []
    seen: set[str] = set()
    for k, r in enumerate(raw or [] if isinstance(raw, (list, tuple)) else []):
        row = _brief_row(r, k)
        if row is None:
            continue
        if row["id"] in seen:
            n = len(seen) + k + 1
            while f"B{n}" in seen:
                n += 1
            row["id"] = f"B{n}"
        seen.add(row["id"])
        out.append(row)
        if len(out) >= MAX_BRIEF:
            break
    return out


#: what a place (a hole group the constraints and connections point at) keeps, for the deck writer
PLACE_KEYS = ("name", "part", "count", "diameter_mm", "ring", "ring_diameter_mm", "centre_mm", "centres_mm", "faces")


def _places(raw: Any) -> dict:
    """`places`: hole group id -> its plain name, the body it is in, how many, their diameter, whether they stand on
    a circle (and its diameter), their centres (mm) and CAD faces - so a deck writer finds the bolts without the check."""
    if not isinstance(raw, Mapping):
        return {}
    out = {}
    for k, v in list(raw.items())[:200]:
        if isinstance(v, Mapping):
            out[str(k)] = {key: copy.deepcopy(v[key]) for key in PLACE_KEYS if key in v}
    return out


# #
# the user's edits on the panel (NOTE-spec3)
# #

def _path(path: str) -> list[str]:
    return [p for p in str(path or "").split(".") if p != ""]


__all__ = ["VERSION", "TREATMENTS", "ANALYSES", "CONNECTION_KINDS", "ELEMENTS", "CONSTRAINT_KINDS", "LOAD_KINDS",
           "SHELL_ELEMENTS", "STATUSES", "AXES", "MIN_MM", "MAX_MM", "MAX_SAID", "MAX_TEXT", "MATERIAL_WORDS",
           "empty", "ACTIONS", "OPTION_ACTIONS", "read_options", "material_of", "clean", "BRIEF_KINDS", "WEIGHTS",
           "BRIEF_STATUSES", "MAX_BRIEF", "EDITABLE_BODY", "edit_ok", "PART_SET_WHY", "CARRIED_BY_NOTES",
           "brief_rows", "PLACE_KEYS"]
