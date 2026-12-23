# Responsibility: THE QUESTION THE NOTES' READER ASKS: its prompt (SYSTEM), its tool (`tool`), what the model is shown
#   (`messages_for`), the key a reading is kept and replayed by (`_key`), and the answer as the tool call carries it
#   (`_args_of`); and the same question about a team's meshing standard (`messages`, `key_of`, `kept_reading`).
# Owns: nothing new. Moved here unchanged from engines/mesh_requirements.py and engines/meshing_standard.py, which
#   import it back (the standard's three calls name these directly instead of through `MR.`).
# Boundaries: no model, no store, no settings: the model is asked by the modules that import this one; with `vision`
#   `messages_for` reads the user's pictures (contracts/user_pictures), the one call here that is not pure.
# Collaborates with: contracts/mesh_controls (the controls' prompt lines and keys), contracts/user_notes (the notes
#   block); rust/notes-question-rs ports it.
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping

from meshpipeline.contracts import mesh_controls as _MC

TOOL = "mesh_requirements"

#: the most of the user's words one reading is shown (a pasted criteria sheet fits many times over; an attached
#: spec's text is part of them, NOTE-16 - past this the notes are cut with a told line)
MAX_CHARS = 24000

#: millimetres per unit the user may state
UNITS_MM = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4, "um": 1e-3}
SIZE_UNITS = (*UNITS_MM, "x_global", "none")
SIZES = ("global", "min_edge", "max_edge", "growth", "thickness", "near_wall")
KINDS = ("quads_only", "triangles_only", "max_triangle_percent", "linear", "quadratic", "free_mesh", "no_washers",
         "structured", "features_strict", "features_low", "features_medium", "features_high")

SHAPES = ("quad", "tria", "tet", "cell", "any")
OTHER_KINDS = ("mesh", "elsewhere", "not_mesh")
#: NOTE-10: the flow (CFD) fields - a cell count, the boundary layers, and sizes in a named place
COUNTS = ("target", "ceiling", "floor")
LAYERS = ("count", "first_height", "total_thickness", "growth", "y_plus")
LOCAL = ("size", "finer", "coarser")
#: the flow's own numbers a y+ needs (context, never a requirement): metres per second per speed unit
PHYSICS = ("velocity", "length", "kinematic_viscosity", "reynolds", "air", "water")
SPEEDS = {"m/s": 1.0, "km/h": 1 / 3.6, "mph": 0.44704, "kn": 0.514444, "ft/s": 0.3048}

#: THE DECLARED MEASURES: name -> (the directions it can be limited in, (lowest, highest) sane target, unit shown,
#: plain name). A direction outside these is a contradiction (an aspect ratio "over 5" is no quality limit).
MEASURES: dict[str, tuple[tuple[str, ...], tuple[float, float], str, str]] = {
    "aspect_ratio": (("max",), (1.0, 1000.0), "", "aspect ratio"),
    "warpage": (("max",), (0.0, 180.0), "°", "warpage"),
    "jacobian": (("min",), (0.0, 1.0), "", "Jacobian"),
    "skew": (("max", "min"), (0.0, 90.0), "°", "skew"),
    "taper": (("max",), (0.0, 1.0), "", "taper"),
    "min_angle": (("min",), (0.0, 180.0), "°", "smallest corner angle"),
    "max_angle": (("max",), (0.0, 180.0), "°", "largest corner angle"),
    "non_orthogonality": (("max",), (0.0, 90.0), "°", "non-orthogonality"),
    "skewness": (("max",), (0.0, 100.0), "", "skewness"),
    # NOTE-10: the flow measures checkMesh and the CFD meshers hold
    "determinant": (("min",), (0.0, 1.0), "", "determinant"),
    "min_volume": (("min",), (0.0, 1.0), " m³", "cell volume"),
    "orthogonal_quality": (("min",), (0.0, 1.0), "", "orthogonal quality"),
}

#: NOTE-14: HOW STRICT A LIMIT IS, as the user's words say it - "hard" (a gate: the mesher gives structure up before it
#: breaks it) or "flexible" (a target: it may go outside it where that keeps what the analyst wants more, and the
#: result tells how many elements are outside and by how much, never "not met"). Unstated: STRICT_DEFAULT
STRICTNESS = ("hard", "flexible")
#: what a strictness sentence may be about: one limit (a size field, a quality measure, the count) or a group of them
STRICT_GROUPS = ("minimums", "maximums", "sizes", "quality", "angles", "counts", "all")
#: the requirement rows a strictness can be on: the sizes that bound the elements, every quality limit, the counts
STRICT_SIZES = ("global", "min_edge", "max_edge", "near_wall")
#: the angle measures ("the angle limits are hard")
STRICT_ANGLES = ("min_angle", "max_angle", "skew", "warpage")
_STRICT_TARGETS = (*STRICT_SIZES, *MEASURES, "count", *STRICT_GROUPS)
#: STD-5: the kinds of mesh words can speak to (a saved standard is applied by them, engines/meshing_standard.merge)
MESH_KINDS = ("shell", "solid", "cfd", "any")


# #
# what the model is shown
# #

SYSTEM = """You read an engineer's notes about a mesh they are ordering and pick out the MESH REQUIREMENTS in them, by calling
mesh_requirements once. You only copy what they wrote into the declared fields: never invent, guess, convert or
round a number, and never add a requirement they did not write. Every entry carries a `quote`: the user's own
words for it, copied exactly (one line or phrase, as short as holds the whole requirement and all its numbers).

- stated_unit: the length unit the notes give ONCE FOR ALL their numbers ("all dimensions in inches", "units: mm"),
  else "none".
- sizes: element (or CFD cell) sizes for the WHOLE mesh.
  global = the element or cell size they want everywhere ("Global Mesh Size = 10 mm", "keep elements around 5 mm",
  "mesh at 0.2 in", "element size 3", "base cell size 20 mm", "background cells 50 mm", "cells around 5 mm",
  "Nominal element size = 5 mm", "target element size 8 mm", "average element size 4 mm").
  min_edge = the shortest element edge / smallest element or cell size allowed ("min cell size 0.5 mm"); max_edge =
  the longest / largest allowed ("max cell size 100 mm", "no cell bigger than 0.1 m", "far-field cells max 0.5 m":
  the cells far from the body are the largest). A RANGE of sizes for the whole mesh ("element size 1-2 mm", "2 to
  5 mm elements", "elements between 1 and 3 mm") is TWO entries from the same quote: min_edge the low end and
  max_edge the high end - never one global size.
  near_wall = the cell or element size AT THE WALLS / on the body's surface, for the whole mesh ("surface cells 2 mm",
  "wall cell size 1 mm", "2 mm cells on the surface"). A first LAYER height is a layer, not this.
  growth = how fast cell or element sizes may grow from one to the next through the volume ("growth rate 1.2", "cell
  size ratio at most 1.3"): unit "none". A percent is the ratio 1 + percent / 100 ("grow by no more than 25% from
  one to the next" -> 1.25). A growth or expansion ratio of the prism LAYERS is a layer, not this.
  thickness = a wall or shell thickness they state for the part ("2 mm sheet", "thickness = 1.5 mm").
  value and unit exactly as written: the unit beside the number (mm, cm, m, in for inches or ", um for microns);
  "x_global" when the number is a multiple of the global size ("0.5 x Global Size", "half the global size" -> 0.5,
  "1.5 times the element size"); "none" when no unit is written beside it. A fraction is its value ("3/8 inch" ->
  0.375, in).
  A size for ONE part, surface or region ("3 mm on the bracket", "2 mm at the holes", "finer near the weld", "refine
  around the wing to 2 mm") is NOT a size here: it is a local entry. A total element or cell COUNT is a count.
- counts: a total cell or element count. target ("about 5 million cells", "around 500k elements"), ceiling ("max 8
  million cells", "under 2M cells", "no more than 300k elements"), floor ("at least 1 million cells"). value is the
  whole number as written: "8 million" -> 8000000, "500k" -> 500000, "2.5M" -> 2500000, "1e6" -> 1000000.
- layers: the boundary layers at the walls (prism, inflation or wall layers; CFD). count ("5 prism layers" -> 5, "no
  boundary layers" -> 0); first_height ("first layer 0.02 mm", "first cell height 1e-5 m", "wall spacing 10 um"),
  value and unit as written; total_thickness (the whole stack: "layers 3 mm thick in total"); growth (how much each
  layer grows over the one under it: "layer growth 1.2", "expansion ratio 1.15", "inflation rate 1.2", "each layer
  20% thicker" -> 1.2 - unit "none"); y_plus (the y+ they aim at: "y+ around 1" -> 1, "y+ < 5" -> 5, "y+ 30-100" -> 30, the low end of a
  range) - unit "none".
- local: a size or a refinement in ONE named place, each with `where` = the place in the user's words ("the wing",
  "the inlet", "the bracket", "the holes", "the wake", "the gap between the wheels and the floor"). what: size (a
  size given: "refine around the wing to 2 mm" -> where "the wing", value 2, mm; "wake cells 10 mm" -> where "the
  wake"), finer ("finer near the inlet", "refine the wake"; value 0, unit "none"), coarser ("coarser at the outlet";
  value 0, unit "none"). The walls, the surface or the body as a whole are not one place: a size there is near_wall;
  the far field is max_edge. A number of refinement LEVELS ("4 levels at the surface") is no size: a control.
- physics: the flow's numbers, ONLY as written, so a y+ can be turned into a first layer height. velocity ("air at
  30 m/s", "60 mph", "120 km/h"; unit m/s, km/h, mph, kn, ft/s), length (the reference length: "chord 0.5 m", "car
  length 4.2 m"; a length unit), kinematic_viscosity ("nu = 1.5e-5 m2/s"; unit m2/s), reynolds ("Re = 3e6"; unit
  none), air / water (the fluid is named; value 0, unit none). The physics lines are "not_mesh" too: list them under
  other as well.
- element_kind: quads_only ("no triangles", "quad mesh only", "all quads"; also quads PREFERRED: "mostly quads",
  "quad-dominant", "use triangles where they fit better"), triangles_only ("tria mesh", "triangles only" - never words
  that only allow some triangles), max_triangle_percent ("at most 5% trias" -> value 5), linear ("first order", "linear elements", "tet4"),
  quadratic ("second order", "tet10", "mid-side nodes"), free_mesh ("free mesh", "paved mesh", "no mapped mesh",
  "unstructured quads"), no_washers ("no washers", "no rings round the holes"), structured ("washers round holes",
  "mapped mesh", "structured quads", "rings of quads round bolt holes"). The DETAIL AT FEATURES of a shell (fillets,
  bends, holes, slots, edges): features_strict ("strict", "keep every element inside the min and max length, even at
  features", "no smaller elements at holes"), features_low ("slightly finer at holes and bends", "a little more detail
  at features"), features_medium ("finer at holes and edges", "finer at fillets", "more detail at features"),
  features_high ("much finer at holes and fillets", "fine detail at every feature", "capture fillets and holes
  closely"). value 0 unless it is max_triangle_percent.
  "shell", "solid", "mid-surface" (what to mesh the part AS) is "elsewhere". A solver's element name at the head of
  a quality line ("QUAD4: skew angle > 30", "CTRIA3 min angle 20") only names the elements the limit is for (its
  shape): it asks for no element kind or order.
- limits: element QUALITY limits. measure: aspect_ratio; warpage (warp angle, degrees); jacobian (0 to 1); skew
  (degrees); taper; min_angle and max_angle (corner angles, degrees); non_orthogonality (degrees, CFD cells:
  "non-ortho under 65", "maxNonOrtho 70"); skewness (CFD cells: "max skewness 4"); determinant (CFD cell
  determinant, 0 to 1: "min determinant 0.001"); min_volume (the smallest CFD cell volume, in cubic metres: "min
  volume 1e-15"); orthogonal_quality (Fluent's orthogonal quality, 0 to 1: "orthogonal quality above 0.1").
  shape: quad, tria, tet or cell when the line names one ("Quad Max. Angle", "tria min angle", "tets", "cells"),
  else any. direction: "max" when the value must stay UNDER the target (<, at most, below, no more than),
  "min" when it must stay OVER it (>, at least, above, no less than) - as the user wrote it, even if it looks wrong.
  target: the limit. Many criteria sheets allow a few elements past the target up to an outer limit: "Warpage < 15°
  (1% between 15° and 30° is acceptable)" -> target 15, allowed_percent 1, outer 30, has_outer true. "5% of elements
  may exceed it" with no outer limit -> allowed_percent 5, has_outer false, outer 0. No allowance written ->
  allowed_percent 0, has_outer false, outer 0.
  A limit on element LENGTH ("Min. Element Length > 0.5 x Global Size") is a size (min_edge / max_edge), not a limit.
- other: every other thing they wrote, one entry per line, sentence or clause, never left out. kind "mesh": about
  the mesh but fitting no field above or control below (chordal deviation, elements across a flange, a named
  solver's own check, a quality measure not in the list, a
  preference like "quads preferred" or "hex-dominant", a vague wish like "good quality mesh" or "resolve the
  boundary layer well").
  "elsewhere": ONLY shell or solid (what to mesh the part as). "not_mesh": loads, supports, materials, the
  analysis, the flow's physics (velocity, fluid, Reynolds number, turbulence model, wall functions, inlet and outlet
  conditions), the solver or file format the mesh is for ("mesh for Fluent", "OpenFOAM format": the export is chosen
  at download), the units or numbering of the files ("write it in mm", "node ids from 100001"), a time or cost limit,
  what to do with their files or data ("delete my CAD after"), greetings, thanks, "use your defaults", headings, a yes or a verdict on what was proposed ("looks
  good", "the rest is right", "yes that's right"), anything that asks nothing of the mesh.
- strictness: how strict the user says a limit is, one entry per sentence or clause that says it. strictness "flexible"
  when the words make it a target they can live without in places ("we're flexible around the minimum of 5 mm",
  "roughly", "where possible", "ok to go below in places", "not a hard minimum", "prefer", "aim for", "these are
  guidelines"); "hard" when they make it a gate ("must", "never", "no element under", "strictly", "hard limit", "at all
  costs"). target: what it is about - ONE limit (global, min_edge, max_edge, near_wall, a quality measure from the
  limits list, or count), or a group: minimums (every lower bound), maximums (every upper bound), sizes, quality
  (every quality limit), angles, counts, all (everything the notes limit). The quote is the user's own words for it,
  with its number when they gave one. Only how strict a limit is: "flexible hose", "hard anodised", "a hard material"
  are no strictness. "Around", "about" or "aim for" on a value of theirs makes that value flexible: give its own
  limit as the target. The quote is the user's own words - never the lines around their notes. The same sentence may also give
  the limit itself: list it in its own field too. A later sentence refines an earlier one: list both, in the order
  written.
- applies_to: which kinds of mesh the words speak to - shell, solid, cfd, or any. whole: the list as a whole (a
  structural quality list - warpage, quad and tria angles, Jacobian, element lengths - is shell and solid, its global
  size too; one of cells, y+, prism layers, non-orthogonality is cfd; a note of one or two asks is any). lines: only
  the lines that speak to other kinds than the whole list does ("export in mm", "at most 2 million cells or elements"
  -> any), each with its quote.
When the notes give the SAME thing twice ("5 layers. Actually 10 layers."), list BOTH entries, in the order written:
the LATEST one is kept (the user changed their mind).
A number the user names as the one being REPLACED ("3 prism layers instead of 8", "3 layers, not 8", "2 mm rather
than 5 mm") is not a request: list only the value they ask for (3, 3, 2).
An empty note, or one with no mesh requirement: empty lists (other still lists what was written)."""
#: NOTE-13: the controls the registry declares, one line each, generated from contracts/mesh_controls
SYSTEM += ("\n- controls: a setting from this list, each with its key, the user's number (`value`, 0 for a choice) or "
           "choice (`choice`, \"\" for a number), the unit written beside it, `where` (\"\" for the whole mesh - also "
           "when the words only name what the setting is about: \"through each wall\", \"across the pipe\", "
           "\"everywhere\"; else the ONE place in the user's words, \"the left flange\"), `strict` (true only when "
           "they say it must hold) and the quote:\n"
           + _MC.prompt_lines())


def tool() -> dict:
    q = {"type": "string", "description": "the user's own words for this entry, copied exactly"}
    return {"type": "function", "function": {
        "name": TOOL,
        "description": "The mesh requirements written in the user's notes, each with the quote it was read from.",
        "parameters": {
            "type": "object", "additionalProperties": False,
            "required": ["stated_unit", "sizes", "counts", "layers", "local", "physics", "element_kind", "limits",
                         "other", "controls", "strictness", "applies_to"],
            "properties": {
                "stated_unit": {"type": "string", "enum": [*UNITS_MM, "none"]},
                "sizes": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False, "required": ["what", "value", "unit", "quote"],
                    "properties": {"what": {"type": "string", "enum": list(SIZES)}, "value": {"type": "number"},
                                   "unit": {"type": "string", "enum": list(SIZE_UNITS)}, "quote": q}}},
                "counts": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False, "required": ["what", "value", "quote"],
                    "properties": {"what": {"type": "string", "enum": list(COUNTS)}, "value": {"type": "number"},
                                   "quote": q}}},
                "layers": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False, "required": ["what", "value", "unit", "quote"],
                    "properties": {"what": {"type": "string", "enum": list(LAYERS)}, "value": {"type": "number"},
                                   "unit": {"type": "string", "enum": [*UNITS_MM, "none"]}, "quote": q}}},
                "physics": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False, "required": ["what", "value", "unit", "quote"],
                    "properties": {"what": {"type": "string", "enum": list(PHYSICS)}, "value": {"type": "number"},
                                   "unit": {"type": "string", "enum": [*UNITS_MM, *SPEEDS, "m2/s", "none"]},
                                   "quote": q}}},
                "local": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False,
                    "required": ["where", "what", "value", "unit", "quote"],
                    "properties": {"where": {"type": "string"}, "what": {"type": "string", "enum": list(LOCAL)},
                                   "value": {"type": "number"},
                                   "unit": {"type": "string", "enum": [*UNITS_MM, "none"]}, "quote": q}}},
                "element_kind": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False, "required": ["what", "value", "quote"],
                    "properties": {"what": {"type": "string", "enum": list(KINDS)}, "value": {"type": "number"},
                                   "quote": q}}},
                "limits": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False,
                    "required": ["measure", "shape", "direction", "target", "allowed_percent", "outer", "has_outer",
                                 "quote"],
                    "properties": {"measure": {"type": "string", "enum": list(MEASURES)},
                                   "shape": {"type": "string", "enum": list(SHAPES)},
                                   "direction": {"type": "string", "enum": ["max", "min"]},
                                   "target": {"type": "number"}, "allowed_percent": {"type": "number"},
                                   "outer": {"type": "number"}, "has_outer": {"type": "boolean"}, "quote": q}}},
                "other": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False, "required": ["quote", "kind"],
                    "properties": {"quote": q, "kind": {"type": "string", "enum": list(OTHER_KINDS)}}}},
                # NOTE-13: ONE generic output for every control the registry declares (contracts/mesh_controls)
                "controls": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False,
                    "required": ["key", "value", "choice", "unit", "where", "strict", "quote"],
                    "properties": {"key": {"type": "string", "enum": [c.key for c in _MC.read_by_reader()]},
                                   "value": {"type": "number"},
                                   "choice": {"type": "string", "enum": sorted({"", *(x for c in _MC.read_by_reader()
                                                                                       for x in c.choices)})},
                                   "unit": {"type": "string", "enum": [*UNITS_MM, "none"]},
                                   "where": {"type": "string"}, "strict": {"type": "boolean"}, "quote": q}}},
                # NOTE-14: how strict a limit, a group of them or all of them is, in the user's words
                "strictness": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False,
                    "required": ["target", "strictness", "quote"],
                    "properties": {"target": {"type": "string", "enum": list(_STRICT_TARGETS)},
                                   "strictness": {"type": "string", "enum": list(STRICTNESS)}, "quote": q}}},
                # STD-5: which kinds of mesh a saved standard (and each line that differs from it) speaks to
                "applies_to": {
                    "type": "object", "additionalProperties": False, "required": ["whole", "lines"],
                    "properties": {
                        "whole": {"type": "array", "items": {"type": "string", "enum": list(MESH_KINDS)}},
                        "lines": {"type": "array", "items": {
                            "type": "object", "additionalProperties": False, "required": ["kinds", "quote"],
                            "properties": {"kinds": {"type": "array",
                                                     "items": {"type": "string", "enum": list(MESH_KINDS)}},
                                           "quote": q}}}}},
            }}}}


def messages_for(state: Mapping, *, route: str = "", vision: bool = False) -> list[dict]:
    """What the model is shown, as plain data in a fixed order (the decision cache keys the round by it). With
    `vision` (the route sees pictures), the user's own pictures follow the words, each after a line naming its
    note (contracts/user_pictures; blocking - the store); without, the request is exactly as before."""
    from meshpipeline.contracts.user_notes import own_notes, prompt_block

    s = state or {}
    notes = own_notes(s.get("user_notes") or [])
    shown = {"mesh_for": route,
             "user_notes": prompt_block(notes, consumer="mesh_requirements", limit=MAX_CHARS)}
    text = json.dumps(shown, sort_keys=True, separators=(",", ":"))
    pictures: list[dict] = []
    if vision:
        from meshpipeline.contracts.user_pictures import content_parts
        pictures = content_parts(notes, s.get("session_id"))
    return [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": [{"type": "text", "text": text}, *pictures] if pictures else text}]


def _args_of(rr) -> str | None:
    for c in getattr(rr, "tool_calls", ()) or ():
        if getattr(c, "name", "") == TOOL:
            return str(getattr(c, "arguments", "") or "")
    return None


def _choice(t: dict) -> dict:
    return {"type": "function", "function": {"name": t["function"]["name"]}}


def _key(messages: list[dict], t: dict) -> str:
    return hashlib.sha256(json.dumps({"m": messages, "t": t}, sort_keys=True).encode()).hexdigest()[:16]


#: the source the standard's text is shown to the model under (contracts/user_notes.SOURCE_SETTINGS)
SOURCE = "settings"


def _state(text: str, user_id: str = "") -> dict:
    return {"user_notes": [{"text": str(text), "source": SOURCE}], "user_id": str(user_id or "")}


def messages(text: str) -> list[dict]:
    """The question the reader asks about the standard: the notes' own, with the standard as the one note and no
    route (STD-1: the same question at save time and on every route, so one reading serves them all)."""
    return messages_for(_state(text), route="")


def key_of(text: str) -> str:
    """The key of the question about these words (what a kept reading is matched by)."""
    return _key(messages(text), tool())


def kept_reading(std: Mapping | None, text: str | None = None) -> str | None:
    """The answer kept with the standard when it is the answer to THIS question (same words, same prompt and tool),
    else None (the run reads it again)."""
    reading = (std or {}).get("reading")
    t = str(text if text is not None else (std or {}).get("text") or "").strip()
    if not t or not isinstance(reading, Mapping) or not isinstance(reading.get("arguments"), str):
        return None
    return str(reading["arguments"]) if str(reading.get("key") or "") == key_of(t) else None


def answer_of(calls: list[dict[str, str]]) -> str | None:
    """`_args_of` of a round whose tool calls are given as {"name", "arguments"} mappings (pure, for the ports)."""
    from types import SimpleNamespace

    return _args_of(SimpleNamespace(tool_calls=[SimpleNamespace(**c) for c in calls]))


__all__ = ["MAX_CHARS", "SOURCE", "SYSTEM", "TOOL", "_choice", "_key", "answer_of", "kept_reading", "key_of",
           "messages", "tool"]
