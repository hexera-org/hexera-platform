# Responsibility: The engineer's tools as the model sees them: LOOK (pictures, parts, faces and edges, measured sizes, the plan, the engines), ACT (the mesher's own controls) and the flow (state the plan, build, decide, report, ask).
# Boundaries: declarations only; engineer/session.py carries each call out. Nothing here lists what a user may ask:
#             a tool is a mesher control or a measurement, and the model maps any words onto them.
# Collaborates with: engineer/session.py, engineer/controls.py, engineer/acceptance.py.
from __future__ import annotations

import json
from typing import Any

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.contracts import fix_words as WORDS
from meshpipeline.engineer.acceptance import MEASURES as _MEASURES
from meshpipeline.engineer.controls import EXPORTS_BUILT, REWORK_TOOLS, VOLUME_MESHERS
from meshpipeline.engineer.mesh_as import FLOW_2D
from meshpipeline.engineer.mesh_as import KINDS as MESH_AS

#: the longest run-box line decide's `status` may be (engineer/session holds Opus to it)
STATUS_MAX = 110

_NUMBERS = {"type": "array", "items": {"type": "number"}}
#: A PLACE IS A NAME OR A REGION (a string or an object: the one field here that is truly both)
_PLACE = {"anyOf": [
    {"type": "string", "description": "a part 'P3', a face 'F12', an edge 'E7', or 'all'; while an assembly is still being joined, "
                                      "a body of the file 'body7'"},
    {"type": "object", "description": "a region in mm, ONE of its keys (a cone: r1 at the first end, r2 at the second, "
                                      "0 at a tip)",
     "properties": {"box": {**_NUMBERS, "description": "[xmin, ymin, zmin, xmax, ymax, zmax]"},
                    "sphere": {**_NUMBERS, "description": "[x, y, z, r]"},
                    "point": {**_NUMBERS, "description": "[x, y, z], with radius_mm"},
                    "radius_mm": {"type": "number"},
                    "cylinder": {**_NUMBERS, "description": "[x1, y1, z1, x2, y2, z2, r]"},
                    "cone": {**_NUMBERS, "description": "[x1, y1, z1, x2, y2, z2, r1, r2]"},
                    "called": {"type": "string", "description": "no region: every part the file gives this name (all screws of one kind)"}}}],
    "description": "a part 'P3', a face 'F12', an edge 'E7', 'all', or a region in mm: {'box': [xmin,ymin,zmin,xmax,"
                   "ymax,zmax]} | {'sphere': [x,y,z,r]} | {'point': [x,y,z], 'radius_mm': r} | {'cylinder': "
                   "[x1,y1,z1,x2,y2,z2,r]} | {'cone': [x1,y1,z1,x2,y2,z2,r1,r2]}"}
_PLACES = {"type": "array", "items": _PLACE}
_SOURCE = {
    "type": "object",
    "description": "where a number came from: {'from': 'user', 'quote': exact words} | {'from': 'measured', "
                   "'look': 'L4'} | {'from': 'derived', 'how': 'one line: which measurement or words, and the "
                   "arithmetic'} | {'from': 'pictures', 'why': 'what in the pictures of the part shows it', 'sure': false "
                   "when they leave it open} (how a flow meets the part: the card shows the why beside the row, and marks one "
                   "you are not sure of to be checked)",
    "properties": {"from": {"type": "string", "enum": ["user", "measured", "derived", "pictures"]},
                   "quote": {"type": "string"}, "look": {"type": "string"}, "how": {"type": "string"},
                   "why": {"type": "string"}, "sure": {"type": "boolean"}},
    "required": ["from"],
}


def _sources(*keys: str) -> dict[str, Any]:
    return {"type": "object", "description": "one source per number: " + ", ".join(keys),
            "properties": dict.fromkeys(keys, _SOURCE), "required": list(keys)}


#: THE ONE EXAMPLE EVERY TOOL CARRIES (shared dev a4bc4847, 20 Dec: a family turn took ~3 min with Opus unsure "whether
#: the op field wants an object rather than a plain string"): the last line of its description, as JSON. The API's own
#: input_examples field is not used: the Responses path sends the function's keys as they are, and the Anthropic path
#: sends only name, description and schema (adapters/model_inference/protocols)
EXAMPLE_MARK = "Example input: "


def _tool(name: str, description: str, properties: dict[str, Any], required: list[str],
          example: dict[str, Any] | None = None) -> dict[str, Any]:
    if example is not None:
        description = f"{description.rstrip()}\n{EXAMPLE_MARK}{json.dumps(example, ensure_ascii=False)}"
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties, "required": required}}}


def with_example(spec: dict[str, Any], example: dict[str, Any]) -> dict[str, Any]:
    """A spec written out in full (not by _tool) with its one example added the same way."""
    fn = spec["function"]
    fn["description"] = f"{str(fn.get('description') or '').rstrip()}\n{EXAMPLE_MARK}{json.dumps(example, ensure_ascii=False)}"
    return spec


def example_of(spec: dict[str, Any]) -> dict[str, Any] | None:
    """The one example a tool's description carries, or None."""
    text = str(((spec or {}).get("function") or {}).get("description") or "")
    at = text.rfind("\n" + EXAMPLE_MARK)
    if at < 0:
        return None
    try:
        got = json.loads(text[at + 1 + len(EXAMPLE_MARK):])
    except ValueError:
        return None
    return got if isinstance(got, dict) else None


#: A REWORK'S AREA, TOOLS AND SETTINGS (rework_region; plan_region_swarm and join_reworks in ws_tools/region_swarm)
REWORK_WHERE = {"type": "object", "description": "faces, a box in mm, or a point with radius_mm",
                "properties": {"faces": {"type": "array", "items": {"type": "string"}},
                               "box": {**_NUMBERS, "description": "[xmin, ymin, zmin, xmax, ymax, zmax]"},
                               "point": {**_NUMBERS, "description": "[x, y, z]"}, "radius_mm": {"type": "number"}}}
REWORK_ARGS = {"type": "object", "description": "the tool's own settings, only those it takes",
               "properties": {"size_mm": {"type": "number"}, "factor": {"type": "number"},
                              "n": {"type": "integer"}, "sizes": {"type": "boolean"},
                              "first_mm": {"type": "number"}, "growth": {"type": "number"},
                              "height": {"type": "number"}, "room": {"type": "string"}, "band": {"type": "string"}, "cells": {"type": "string"},
                              "refill": {"type": "boolean"}, "filler": {"type": "string"}, "grading": {"type": "number"},
                              "reach_mm": {"type": "number", "description": "how far off the faces the area goes"},
                              "typed": {"type": "boolean", "description": "true when size_mm is the user's own"},
                              "faces": {"type": "array", "items": {"type": "string"},
                                        "description": "edge_band: the faces beside the edge"},
                              "whole_edge": {"type": "boolean", "description": "edge_band: the whole edge"}}}

_CAMERA = {"type": "string", "description": "'user' (what the user sees now), or front, back, left, right, top, "
                                            "bottom, iso, iso_back"}
#: ONE VIEW OF A LOOK SHEET: a name (a spot, a face or edge, a whole view, an opening) or a place with why (a string or
#: an object: truly both)
_VIEW = {"anyOf": [
    {"type": "string", "description": "a spot 'S2', a face 'F12' or edge 'E7', a whole view ('user', 'opposite', "
                                      "'front', 'back', 'left', 'right', 'top', 'bottom', 'iso', 'iso_back') or an "
                                      "opening by its patch name ('inlet')"},
    {"type": "object", "description": "a close-up: why, and where (faces / edges) or at_mm with radius_mm; on a flow "
                                      "mesh a cut instead of where",
     "properties": {"why": {"type": "string"}, "where": {"type": "array", "items": {"type": "string"}},
                    "at_mm": _NUMBERS, "radius_mm": {"type": "number"},
                    "cut": {"type": "object", "properties": {"axis": {"type": "string", "enum": ["x", "y", "z"]},
                                                             "at_mm": {"type": "number"}, "centre_mm": _NUMBERS,
                                                             "radius_mm": {"type": "number"}}}},
     "required": ["why"]}]}

LOOK = [
    _tool("look_parts", "The part list: every part's number, name, size, position, volume, what it touches, the part next "
          "to it across a gap with the gap's width, and where it sits on the user's screen (x -1 left .. +1 right, y -1 bottom .. +1 top, depth 0 near .. 1 far).",
          {"camera": _CAMERA}, [], {"camera": "user"}),
    _tool("look_faces_edges", "Faces and edges: kind (Plane, Cylinder, BSpline...), area or length, radius, width, "
          "thickness, the open space over it to the next wall and whose face that is, the wedge angle at an edge, neighbours, "
          "owning parts, and where each sits on screen. Give "
          "`of` (parts/faces/edges) or `near` (a point and radius).",
          {"of": {"type": "array", "items": {"type": "string"}},
           "near": {"type": "object", "properties": {"point": {"type": "array", "items": {"type": "number"}},
                                                     "radius_mm": {"type": "number"}}},
           "want": {"type": "string", "enum": ["both", "faces", "edges"]},
           "limit": {"type": "integer"}, "camera": _CAMERA}, [], {"of": ["P1", "F12"], "want": "faces"}),
    _tool("look_picture", "A picture of the part, or of a built mesh coloured by element size, with numbered labels. "
          "Label 'parts', 'faces', 'edges' or a list of numbers; highlight places in red.",
          {"show": {"type": "string", "enum": ["part", "mesh"]},
           "build": {"type": "string", "description": "which build's mesh: 'latest', 'best', 'delivered', an id, or a build of the part by its number ('#5', a family's or study's too)"},
           "camera": _CAMERA,
           "label": {"type": "array", "items": {"type": "string"},
                     "description": "['parts'], ['faces'], ['edges'], or ids and kinds mixed, e.g. ['parts', 'E7', 'F3']"},
           "highlight": {"type": "array", "items": {"type": "string"}},
           "section": {"type": "object", "description": "with show 'mesh': cut the mesh by a plane across x, y or z "
                       "as the user's Section does - whole elements kept on one side, the elements cut through drawn "
                       "on the plane with their edges - to count elements across a wall or see bad ones inside. "
                       "at_mm: where (the middle unless set); keep: 'below' (default) or 'above'. Without a camera "
                       "it looks at the cut face. On a FLOW mesh it is a straight-on cut: the cells the plane cuts, "
                       "coloured by size, the layer top as a dark blue line, the CAD's line in red, cells past the "
                       "non-orthogonality limit in magenta and the worst in view in orange; centre_mm [x, y, z] and "
                       "radius_mm frame it (a few mm for the layers at an edge, the part's size for the grading).",
                       "properties": {"axis": {"type": "string", "enum": ["x", "y", "z"]},
                                      "at_mm": {"type": "number"},
                                      "keep": {"type": "string", "enum": ["below", "above"]},
                                      "centre_mm": {"type": "array", "items": {"type": "number"}},
                                      "radius_mm": {"type": "number"}}}}, [],
          {"show": "part", "camera": "iso", "label": ["faces"], "highlight": ["F12"]}),
    _tool("look_mesh_sizes", "Measured element size (mean edge length per element, mm) of a built mesh on parts, "
          "faces, edges or regions, and at points; with the count, kinds and quality.",
          {"build": {"type": "string", "description": "'latest', 'best', 'delivered', an id, or a build of the part by its number ('#5')"},
           "where": _PLACES,
           "points": {"type": "array", "items": _NUMBERS}}, [],
          {"build": "latest", "where": ["F12", {"box": [0, 0, 0, 20, 20, 5]}], "points": [[10, 5, 2]]}),
    _tool("look_bad_elements", "The worst-shaped elements of a built mesh and every one under the product's "
          "shape limit: each one's shape value (FEA: the scaled Jacobian of its corners; flow: gmsh minSICN; 1 is "
          "ideal), kind, size, shortest edge, the part, "
          "the CAD faces / edges it touches (or the nearest face and how deep when it is inside), coordinates and "
          "the size of the elements round it; with close-up pictures of the worst spots, faces and edges labelled.",
          {"build": {"type": "string", "description": "'latest', 'best', 'delivered', an id, or a build of the part by its number ('#5')"},
           "count": {"type": "integer", "description": "how many to list (20 unless set)"},
           "closeups": {"type": "integer", "description": "close-up pictures of the worst spots (3 unless set)"}},
          [], {"build": "latest", "count": 20}),
    _tool("look_y_plus", "The first layer height for a y+ (CFD), worked out by the platform's own wall estimate: a "
          "flat plate for a flow round a body (on its length), a smooth pipe for a flow through one (on its "
          "diameter). Give the speed and the fluid (air or water) or its kinematic viscosity. The result's look "
          "id is the source of a first_mm.",
          {"y_plus": {"type": "number"}, "speed_m_s": {"type": "number"}, "length_mm": {"type": "number"},
           "fluid": {"type": "string", "enum": ["air", "water"]}, "nu_m2_s": {"type": "number"},
           "flow": {"type": "string", "enum": ["external", "internal"]}}, ["y_plus", "length_mm"],
          {"y_plus": 1, "speed_m_s": 30, "length_mm": 400, "fluid": "air", "flow": "external"}),
    _tool("look_views", "Look at a built mesh: the views you choose, drawn as one numbered sheet with a caption per "
          "view. Each build lists its bad spots (S1, S2 ...: worst shapes, inverted elements, growth jumps, layer "
          "gaps, thin walls short of elements, places where the size missed the ask). Show the ones you want to see, "
          "the places the user named, the places this part needs (holes, fillets, sharp edges, tips, trailing edges, "
          "gaps) and a whole view or two (a whole view of a fine mesh is mostly colour: judge the close-ups).",
          {"build": {"type": "string", "description": "'latest', 'best', 'delivered', an id, or a build of the part by its number ('#5')"},
           "show": {"type": "array", "description": "in order, at most 12: a spot id ('S2'); a face or edge ('F12', "
                    "'E7'); a whole view ('user', 'opposite', 'front', 'back', 'left', 'right', 'top', 'bottom', "
                    "'iso', 'iso_back'); or {why, where: [faces / edges] or at_mm: [x, y, z], radius_mm}; or, on a "
                    "flow mesh, an opening by its patch name ('inlet'), or a cut through it: {why, cut: {axis: 'x'|'y'|'z', at_mm, centre_mm: [x, y, z], "
                    "radius_mm}} - the layers, the grading and the cells inside, which a view of the wall cannot show",
                    "items": _VIEW}}, ["show"],
          {"build": "latest", "show": ["S1", "F12", {"why": "the fillet the user named", "where": ["F7"]}, "iso"]}),
    _tool("look_record", "The job record: every message said in this conversation (both sides, in order), every "
          "mesh built with its settings and measured numbers, which one was delivered at each turn, the locked "
          "checklists, every decision and review verdict. Read it for 'last time', 'the one before', 'what was the "
          "plan'.", {"builds": {"type": "array", "items": {"type": "string"},
                                "description": "only these builds' full numbers (all, in short, unless set)"}}, [],
          {"builds": ["b2"]}),
    _tool("look_plan", "The commands set now, the locked acceptance list, every build so far with its numbers, "
          "the engine, the delivered mesh, the time used - and on the tetrahedral route the element count the "
          "commands set now will make, MEASURED (a quick surface mesh of the part at these sizes, seconds on most "
          "parts): one number with its measured range, or none when it cannot be measured.", {}, [], {}),
    _tool("look_engines", "Every engine for this job, described by its cells, layers, speed, what it is good at "
          "and its limits.", {}, [], {}),
]

ACT = [
    _tool("set_mesh_as", "What the part is meshed as, a setting of the card. FEA, per part: 'solid' (the default): the volume, filled. 'thin_sheet': "
          "plate elements on the middle of the wall, each carrying the wall's thickness (a shell or mid-surface model); "
          "thick regions have no elements. 'mix': thin walls as sheet and the thick regions of the same part solid, "
          "joined. 'plane_stress' / 'plane_strain': a flat 2D model of the part's own section (the flat face it is pulled "
          "straight from), one layer of plane elements, for the whole part. 'leave_out': not meshed (only beside a thin or "
          "2D part). A FLOW, where ['all']: 'solid' is 3D (the default); 'flow_2d' is a 2D flow round the part's section, "
          "one cell deep: cfMesh makes it (set_engine cfmesh first), round a part only, the part one section pulled along x, y or z. `where`: parts, or 'all'; in an assembly each part "
          "can differ. thickness_mm: only when the user gives one or the CAD has none; left out, every wall keeps the "
          "CAD's own. Everything else set stays as it is. look_parts gives each part's wall_mm and how many times wider "
          "than its wall it is: a part 20 or more times wider suits a thin sheet - propose it and say why; the user's "
          "word wins.",
          {"where": {"type": "array", "items": {"type": "string"}, "description": "['all'] or parts ['P1', 'P3']"},
           "as": {"type": "string", "enum": [*MESH_AS, FLOW_2D]}, "thickness_mm": {"type": "number"},
           "sources": {"type": "object", "properties": {"thickness_mm": _SOURCE}}},
          ["where", "as"], {"where": ["all"], "as": "thin_sheet"}),
    _tool("set_size", "Element size on places (a part's size holds through its volume; a face, edge or region "
          "gets its size and grows back at the growth rate: the answer says how far that takes). 'all' sets every "
          "part. In a flow, 'all' is the same on every mesher: through a part it is the size of the cells everywhere in "
          "the fluid, the middle too (finer only where a passage, an edge or a size on a place needs it); round a body it "
          "is the size on the body, and the cells grow from there to set_domain's far_cell_mm. On the hex core, cells that grow from "
          "the wall inside a part are set_graded_size. A size said for a pipe, a branch or a zone of a flow, with no more words, is for "
          "its wall and its fluid alike: a region over it sizes both, its faces alone only the wall. A later command on the same place wins.",
          {"where": _PLACES, "size_mm": {"type": "number"}, "sources": _sources("size_mm")},
          ["where", "size_mm", "sources"],
          {"where": ["all"], "size_mm": 2.5, "sources": {"size_mm": {"from": "user", "quote": "2.5 mm elements"}}}),
    _tool("set_graded_size", "A size that changes with distance from places (faces, edges, parts, points or regions "
          "in space): near_mm at them, far_mm at over_mm away (linear between). With `within` (parts), it is THE size "
          "through those parts; without, it only refines near the places, and past over_mm it grows on to the size "
          "around it at the growth rate.",
          {"from": _PLACES, "near_mm": {"type": "number"}, "far_mm": {"type": "number"},
           "over_mm": {"type": "number"}, "within": {"type": "array", "items": {"type": "string"}},
           "sources": _sources("near_mm", "far_mm", "over_mm")},
          ["from", "near_mm", "far_mm", "over_mm", "sources"],
          {"from": ["F12"], "near_mm": 0.5, "far_mm": 3, "over_mm": 20,
           "sources": {"near_mm": {"from": "user", "quote": "0.5 mm at the hole"},
                       "far_mm": {"from": "derived", "how": "the part's base size 3 mm"},
                       "over_mm": {"from": "derived", "how": "about the hole's diameter, 20 mm (L3)"}}}),
    _tool("set_expression_size", "A size given by a formula of x, y, z in mm (for example "
          "'0.5 + 2.5*Fabs(y-100)/100'; + - * / ^ %, min, max, sqrt, exp, log, sin, cos, atan2, mod, floor, step ...), "
          "through `within` parts or everywhere it is finer. The answer says what it asks on this part: the finest and "
          "coarsest size and where, and the most it changes from one element to the next.",
          {"expression": {"type": "string"}, "within": {"type": "array", "items": {"type": "string"}},
           "sources": _sources("expression")}, ["expression", "sources"],
          {"expression": "0.5 + 2.5*Fabs(y-100)/100",
           "sources": {"expression": {"from": "derived", "how": "0.5 mm at y = 100 growing to 3 mm 100 mm away"}}}),
    _tool("set_automatic_refinement", "Switch the mesher's automatic refinement on or off on places ('all' by "
          "default). On: curved faces get points_per_circle elements round a full circle, thin walls "
          "elements_through_thickness - each the engine's own default unless set (look_engines: "
          "defaults_when_unset).",
          {"on": {"type": "boolean"}, "where": _PLACES, "points_per_circle": {"type": "integer"},
           "what": {"type": "array", "description": "which refinement this switches: curvature (curved faces), sharp_edges (on "
                    "the hex core they take the wall size you set, a quarter of it with this on), thin (thin edges and "
                    "walls); all three when left out. With on true the list is what is on: a kind not in it is off",
                    "items": {"type": "string", "enum": ["curvature", "sharp_edges", "thin"]}},
           "elements_through_thickness": {"type": "integer"},
           "sources": {"type": "object", "properties": {"points_per_circle": _SOURCE,
                                                         "elements_through_thickness": _SOURCE}}},
          ["on"], {"on": True, "where": ["all"], "what": ["curvature", "thin"], "points_per_circle": 24}),
    _tool("set_layers", "Boundary layers (CFD) on wall places: count, first layer height, growth, total height. "
          "count 0 removes them. On the hex core: 'all' for the whole wall, or chosen faces - one call per group, "
          "each with its own count and first height; faces no group names get the whole-wall layers, else none.",
          {"where": _PLACES, "count": {"type": "integer"}, "first_mm": {"type": "number"},
           "growth": {"type": "number"}, "total_mm": {"type": "number"},
           "builder": {"type": "string", "enum": ["auto", "grown_on_wall", "cell_by_cell"],
                       "description": "hex core, whole wall: the layer builder, the only one that runs "
                                      "(look_engines: layer_builders). auto is cell_by_cell"},
           "sources": {"type": "object", "properties": dict.fromkeys(("count", "first_mm", "growth", "total_mm"),
                                                                       _SOURCE)}},
          ["where", "count"], {"where": ["all"], "count": 5, "first_mm": 0.02, "growth": 1.2,
                               "sources": {"first_mm": {"from": "measured", "look": "L4"}}}),
    _tool("set_growth", "How fast sizes grow away from a finer place, per element (about 1.2-1.5).",
          {"rate": {"type": "number"}, "sources": _sources("rate")}, ["rate", "sources"],
          {"rate": 1.3, "sources": {"rate": {"from": "derived", "how": "the usual 1.3 for a smooth grading"}}}),
    _tool("set_elements", "Element shape and order. FEA on gmsh: 'tetrahedra', 'hexahedra' (block-shaped parts), "
          "'hexahedra_by_splitting'; order 1 or 2. On a thin sheet: 'quads' (a triangle where it fits better) or "
          "'triangles', first order. CFD shapes come with the engine.",
          {"kind": {"type": "string", "description": "the shape name, e.g. 'tetrahedra' (look_engines says which "
                                                     "an engine makes)"},
           "order": {"type": "integer", "enum": [1, 2]},
           "folded": {"type": "string", "enum": ["straight", "stop"],
                      "description": "FEA solids of order 2: what happens to an element that folds when its middle nodes go onto the "
                                     "part's faces. straight (when nothing is said): it alone keeps straight edges, so the mesh leaves "
                                     "the CAD's curve there; the build says how many, where and by how many mm when that is more than a quarter of their size or than the user's tolerance. stop: the build stops "
                                     "there with every one of them, the filled mesh is kept, and it needs an answer and a build more"}},
          ["kind"], {"kind": "tetrahedra", "order": 2}),
    _tool("set_quality_limits", "Limits the finished mesh must keep (any of them): max_non_ortho (degrees), "
          "max_skewness, max_aspect_ratio, min_quality (tetrahedra shape value, 1 ideal), max_growth (neighbour "
          "size ratio). The route sets what its mesher can and says the nearest option for the rest; each limit is "
          "measured on the built mesh.",
          {"max_non_ortho": {"type": "number"}, "max_skewness": {"type": "number"},
           "max_aspect_ratio": {"type": "number"}, "min_quality": {"type": "number"},
           "max_growth": {"type": "number"},
           "sources": {"type": "object", "description": "one source per number you set",
                       "properties": dict.fromkeys(("max_non_ortho", "max_skewness", "max_aspect_ratio",
                                                    "min_quality", "max_growth"), _SOURCE)}}, ["sources"],
          {"min_quality": 0.2, "sources": {"min_quality": {"from": "user", "quote": "no element worse than 0.2"}}}),
    _tool("set_count_target", "Aim for about this many elements: every size is scaled together by the factor a "
          "quick surface mesh of the part says lands it, so ONE build lands near it (never exact); it is built again "
          "only when the real count lands far off, and the build says so. A count and a base size on the whole part set "
          "the same thing: one is in force, the one set last by the user, else the base size. "
          "Above the cells built without asking (the system prompt gives the number) needs the user's own words.",
          {"elements": {"type": "integer"}, "sources": _sources("elements")}, ["elements", "sources"],
          {"elements": 500000, "sources": {"elements": {"from": "user", "quote": "about half a million cells"}}}),
    _tool("set_flow", "A flow round the part: the way the air or water travels past it, as an axis of the file and its sign (away "
          "from the nose: a nose that points to -x means the flow travels +x). YOU decide it, from the pictures of the part, "
          "what was measured and the user's words; nothing else does, and until direction, up, ground and every side of the far field are set the card "
          "shows them as not set and no box is drawn. The far-field box, the fine cells behind the body, the inlet and the outlet "
          "are laid along it.",
          {"direction": {"type": "string", "enum": ["+x", "-x", "+y", "-y", "+z", "-z"]},
           "sources": _sources("direction")}, ["direction", "sources"],
          {"direction": "+x", "sources": {"direction": {"from": "pictures", "why": "the bonnet and the lamps are at the low x end"}}}),
    _tool("set_domain", "A flow round the part: the far-field box - how far it reaches upstream, downstream, "
          "to the sides, above and below the body (in mm, or in body lengths along the flow with unit 'lengths'). YOU decide each, as "
          "much as this kind of flow needs, with your reason beside it on the card; there is no default, and a side you leave out "
          "stays not set. Also "
          "the largest cell, far out (far_cell_mm), the cell size in the box behind the body (wake_cell_mm: every mesher "
          "makes one there by itself; set it to change its cells), and split_box: true for its own inlet and outlet faces (with a "
          "ground: inlet, outlet, sides and top) instead of one far-field face. What you leave out stays as it is. "
          "In free air the box reaches the same distance above and below (top is used for both), and on "
          "a ground its floor is the ground: bottom sets nothing of its own.",
          {"upstream": {"type": "number"}, "downstream": {"type": "number"}, "sides": {"type": "number"},
           "top": {"type": "number"}, "bottom": {"type": "number"},
           "unit": {"type": "string", "enum": ["mm", "lengths"]}, "far_cell_mm": {"type": "number"},
           "wake_cell_mm": {"type": "number"}, "split_box": {"type": "boolean"},
           "sources": {"type": "object", "description": "one source per number you set",
                       "properties": dict.fromkeys(("upstream", "downstream", "sides", "top", "bottom",
                                                    "far_cell_mm", "wake_cell_mm"), _SOURCE)}}, [],
          {"upstream": 1500, "downstream": 4000, "unit": "mm", "sources": {
              "upstream": {"from": "user", "quote": "1.5 m of air in front"}, "downstream": {"from": "user", "quote": "4 m behind it"}}}),
    _tool("set_ground", "A flow round the part: `up`, which way is up in the file, and `on`: true when the part stands on the "
          "ground (a road, a floor, a runway: the box's floor is laid under it, where the part meets it), false in free air. "
          "You decide both, from the pictures, what was measured and the user's words: feet, wheels or a flat underside are "
          "facts, and what the part is says whether it stands on them in this flow (a wing on stands, or cut from a car, does not). "
          "A part cut in half cannot be laid on its symmetry plane yet: its cut is meshed as a wall with air behind it. Say so to the "
          "user before they press Proceed.",
          {"up": {"type": "string", "enum": ["+x", "-x", "+y", "-y", "+z", "-z"]}, "on": {"type": "boolean"},
           "sources": {"type": "object", "description": "one source for each you give: up, on",
                       "properties": dict.fromkeys(("up", "on"), _SOURCE)}}, ["sources"],
          {"up": "+z", "on": True, "sources": {"up": {"from": "pictures", "why": "the roof is at +z and the wheels at the low z side"},
                                               "on": {"from": "user", "quote": "the car sits on the road"}}}),
    _tool("set_engine", "Choose the engine by what the user means and the job needs (look_engines). `meaning`: "
          "what in their words or the part called for it; as_asked: true when the user's words chose it.",
          {"engine": {"type": "string", "description": "an engine name from look_engines"},
           "meaning": {"type": "string"}, "as_asked": {"type": "boolean"}},
          ["engine", "meaning"], {"engine": "gmsh", "meaning": "a tetrahedral FEA mesh, as the user asked", "as_asked": True}),
    _tool("set_optimise", "A shape pass on the mesh after it is made: 'netgen' (Netgen's optimiser), 'relocate' "
          "(gmsh node relocation), 'untangle' (frees folded elements), 'gmsh' (gmsh's own), or "
          "'straight_midsides' (quadratic elements keep their linear shape: no curving onto the CAD), 'mmg' "
          "(MMG3D remeshes the worst regions inside each part, the surface kept), 'mend' (moves and reconnects "
          "nodes only round the elements past the shape limits; the rest untouched). Passes run in the order set; "
          "each is reported with the worst shape before and after.",
          {"method": {"type": "string", "enum": ["netgen", "relocate", "untangle", "gmsh", "straight_midsides",
                                                 "mmg", "mend"]},
           "passes": {"type": "integer"}}, ["method"], {"method": "netgen", "passes": 2}),
    _tool("set_unit", "The unit the file's numbers are in, when the user says it in any words (\"it's in inches\", "
          "\"that's imperial\"), confirms your reading of a file that states none, or leaves it to you: recorded as theirs, so the "
          "geometry check, the part you look at, a proposed run and every build read the file in it; the part is read "
          "again and its new size returned. Never your own guess while nobody has answered it (the card carries the "
          "geometry check's as assumed when it is sure enough), and never convert numbers yourself.",
          {"unit": {"type": "string", "enum": ["mm", "cm", "m", "in"]}, "sources": _sources("unit")},
          ["unit", "sources"], {"unit": "in", "sources": {"unit": {"from": "user", "quote": "it's in inches"}}}),
    _tool("read_cad_again", "FEA on gmsh, at any time: the same file read another way, in place of how it is read now; what you "
          "leave out stays as it is. A CAD file: scaling: exact (the default) or gmsh (gmsh's own unit scaling). prepare: false "
          "meshes the part as drawn, without merging its shortest edges or leaving out zero-thickness skins. bond: false meshes "
          "every part on its own and ties them with joints. apart: only these parts are left out of the one conformal mesh and "
          "tied where they touch, the others joined ([] for none). join_within_mm: faces and edges this far apart are "
          "joined as one (0: the CAD's own tolerance). heal: true runs OpenCascade's shape healing (undone when it "
          "changes the part). surface: exact (its faces as drawn) or triangles (the CAD kernel's own triangles of them: no exact "
          "radii, the mesh stands on the triangles). A file of triangles that does not close (does_not_close says where): "
          "close: fill (a flat hole in its own plane whatever its width, any other across its own edge points), wrap (one closed "
          "skin round it, distance_mm outside the triangles; it bridges openings narrower than about twice that, and rounds "
          "inner corners) or none (as drawn). leave_out_open: with fill, pieces that still do not close are left out. What was "
          "done to their file is told to the user with its numbers, and it holds for the run after a talk. The upload is never "
          "changed. Faces and edges are numbered afresh: your commands are moved to the new numbers by where each face is, "
          "and the reply says any that could not be. A reading that fails changes nothing and says why.",
          {"scaling": {"type": "string", "enum": ["exact", "gmsh"]}, "prepare": {"type": "boolean"},
           "bond": {"type": "boolean"}, "heal": {"type": "boolean"},
           "apart": {"type": "array", "items": {"type": "string"}, "description": "P3... - parts of the file as it was read"},
           "join_within_mm": {"type": "number"},
           "surface": {"type": "string", "enum": ["exact", "triangles"]},
           "close": {"type": "string", "enum": ["fill", "wrap", "none"]}, "distance_mm": {"type": "number"},
           "leave_out_open": {"type": "boolean"},
           "why": {"type": "string", "description": "for the user: what this is for"}}, ["why"],
          {"prepare": False, "why": "the loop on F130 does not close, and F130 is where short edges were merged"}),
    _tool(FX.OP, FX.SAYS, FX.PROPERTIES, FX.REQUIRED, FX.EXAMPLE),
    _tool("set_small_features", "FEA on gmsh: CAD features far smaller than the elements there. merge: a face far "
          "narrower than the elements (under half a percent of them) is meshed together with a neighbour and a chain "
          "of tiny edges is meshed through (the CAD is unchanged; its elements are named with the neighbour). size: "
          "an edge far shorter, or a face far narrower, than the elements beside it gets elements of its own length "
          "there, so its ends are not pinned inside slivers. Both on by default when set. width_mm: your own width - "
          "every face narrower than it (and edge shorter) is merged with a smooth neighbour, in place of the half "
          "percent; the row names each face merged and each kept as drawn and why (a hot spot, between two parts, no "
          "single neighbour). A face that only narrows to a point at one end (a seam running tangent into another "
          "edge) is not narrow.",
          {"merge": {"type": "boolean"}, "size": {"type": "boolean"}, "width_mm": {"type": "number"}}, [],
          {"merge": True, "size": True, "width_mm": 0.3}),
    _tool("set_structured", "FEA on gmsh: mesh chosen faces (F12...) as structured quadrilaterals, or chosen parts "
          "(P1...) as structured hexahedra, where their shape allows it (a face with 3-4 corners, a part with 5-6 "
          "sides); the row says which took it. Elsewhere the mesh stays tetrahedra.",
          {"faces": {"type": "array", "items": {"type": "string"}},
           "parts": {"type": "array", "items": {"type": "string"}}}, [], {"faces": ["F3", "F4"], "parts": ["P2"]}),
    _tool("rework_region", "Change ONE area of a built mesh and keep every element outside it exactly as it was "
          "(the user's mark and 'fix this here'; and your own first fix when a build's bad elements are few and at "
          "known spots - its spots list them: rework them on the best build rather than building the whole part "
          "again). base: the build to rework. where: faces, a box (mm) or a point "
          "with radius_mm. FEA on gmsh, tool: remesh_size (a size there: size_mm, or factor x what it has), "
          "improve_quality (better shapes at the size it has), move_nodes (shapes, or sizes more alike with "
          "sizes: true, nothing reconnected), smooth_sizes (sizes graded smoothly from the mesh round it), "
          "n_through_wall (n elements through the wall there), edge_band (bands along an edge: n or size_mm at the "
          "edge). On a thin sheet, a surface file, a mix (the sheet or the solid part the place lies on) or a 2D model: "
          "remesh_size or improve_quality; a picked side wall is that edge of the sheet, a hole's wall that hole. Hex core CFD and every other flow mesh, tool: remesh_size (the cells there cut out and filled again at size_mm, or factor x "
          "what they have; the wall layers there stay; finer: the hexahedra cut into eight, or with cells: fill everything there but the "
          "layers taken out and filled with tetrahedra; where they are cut, band: fill, the default, takes the "
          "cells between them and the layers out and fills them again, keep leaves them), improve_quality (better cell shapes at the "
          "size it has: points moved, the top of the wall layers too where nothing else can; refill: true cuts the cells round its "
          "steep faces out and fills them again instead), layers (the wall layers there grown again: n, first_mm, growth - one "
          "left out keeps what the area has; height: the share of that stack's height, default 1; room: which cells over the layers "
          "are filled again, band the default (neither layer nor hexahedron), ring (the hexahedra touching them too) or reach (every "
          "hexahedron within the new layers' reach); the stacks at the area's edge stay as they are and the new stack eases "
          "into them, so the layers run on unbroken). What is filled takes filler (delaunay, the default, or hxt) and grading (the "
          "size's change from cell to cell, default 0.25). Each does what is asked once, tried at once on a copy of the base: the "
          "answer says what it changes there, or the first thing that failed: its places, what meets there, and for layers the "
          "height that fits. A 2D flow (cfMesh), tool: remesh_size (each cell there halved or "
          "doubled to come nearest size_mm, or factor x its own size; the wall layers keep their count and heights and are only "
          "halved along the wall under finer cells) or improve_quality (its points moved, kept only when measured better). The next "
          "build runs the reworks on the base; each is kept "
          "only when checkMesh finds no new error and the area is no worse past the quality limit, and its row says "
          "so with the numbers. Each row "
          "gives the rework's seconds and every build its time: weigh them against the base build's time when "
          "choosing between a local fix and building the part again. Other commands changed since the base: the "
          "rework is refused with the reason and nothing is built; rebuild the whole part, or remove the new "
          "commands.",
          {"base": {"type": "string", "description": "the build whose mesh is reworked, by its id: 'b3'"},
           "tool": {"type": "string", "enum": list(REWORK_TOOLS)}, "where": REWORK_WHERE, "args": REWORK_ARGS},
          ["base", "tool", "where"],
          {"base": "b3", "tool": "remesh_size", "where": {"faces": ["F12", "F13"]}, "args": {"size_mm": 0.8}}),
    _tool("set_exports", "FEA: extra solver files beside the ones always written (Abaqus/CalculiX .inp, Nastran "
          ".bdf, Ansys .cdb, gmsh .msh): 'unv' (I-DEAS universal: Salome, Code_Aster, FEMAP, NX). LS-DYNA .k, MED "
          "and CGNS are not built yet: tell the user they are not offered.",
          {"formats": {"type": "array", "items": {"type": "string", "enum": list(EXPORTS_BUILT)}}},
          ["formats"], {"formats": ["unv"]}),
    _tool("set_group", "FEA: name a group in the solver files - faces (F12...) a load or support goes on, or parts "
          "(P1...) that share a material. Faces become a named surface and node set (Abaqus/CalculiX *SURFACE + "
          "*NSET, Nastran SET3 + BSURFS, Ansys node component); parts an element set (*ELSET, SET1, element "
          "component). The same name again replaces the group.",
          {"name": {"type": "string"}, "faces": {"type": "array", "items": {"type": "string"}},
           "parts": {"type": "array", "items": {"type": "string"}}}, ["name"], {"name": "LOAD_FACE", "faces": ["F12"]}),
    _tool("set_joints", "FEA, several parts: how the parts are joined in the solver files. 'bonded' (welded or "
          "glued: where parts touch they share their nodes, one mesh; parts facing each other across a small gap are "
          "tied), 'tie' (where parts touch each keeps its own nodes and the two are tied: Abaqus/CalculiX *TIE, "
          "Nastran glue, Ansys bonded contact; a small gap is tied across), 'contact' (a contact pair where they "
          "touch or face across a small gap: they can slide or separate; hard and frictionless unless the user "
          "changes it in the solver). pairs: which pairs [['P1','P2'], ...] (default every pair that touches or faces "
          "another across a small gap); pairs not named keep the default. gap_mm: faces this close count as meeting "
          "(default 0.5 mm, or 2% of the smaller part); a tie closes such gaps. Without this command parts that "
          "touch are bonded (one shared mesh) and parts apart are not joined. The build's joints facts list every "
          "pair, each joint and any OPEN pair (a tie with no node within its reach).",
          {"how": {"type": "string", "enum": ["bonded", "contact", "tie"]},
           "pairs": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
           "gap_mm": {"type": "number"}, "sources": _sources("gap_mm")}, ["how"],
          {"how": "tie", "pairs": [["P1", "P2"]]}),
    _tool("set_volume_mesher", "FEA on gmsh: the mesher that fills the volume. 'delaunay' (the default, one thread), "
          "'hxt' (gmsh's parallel Delaunay: runs on every vCPU of the machine), 'frontal' (often better shapes, "
          "slower). Leave it unset for the default (HXT on every vCPU where it keeps its quality on this kind of "
          "part); set it only when the user asks for a mesher, and say why in one line.",
          {"algorithm": {"type": "string", "enum": list(VOLUME_MESHERS)},
           "why": {"type": "string", "description": "one line: why this mesher"}},
          ["algorithm"], {"algorithm": "frontal", "why": "the user asked for frontal"}),
    _tool("set_mesh_faces_as_one", "Mesh two or more touching faces as one surface (the CAD is unchanged): a "
          "sliver face between them then no longer forces tiny, badly shaped elements along its edges. Faces that "
          "do not join through shared edges are not merged, and the build's row says so. Faces whose outward "
          "directions are more than 120 degrees apart (a blade's two sides) are sent back once - gmsh flattens the "
          "group to mesh it, and such a group crashed it on a live propeller; `even_so` (why) sets it anyway.",
          {"faces": {"type": "array", "items": {"type": "string"}},
           "even_so": {"type": "string", "description": "why you group them anyway after the warning"}}, ["faces"],
          {"faces": ["F9", "F10"]}),
    _tool("remove_commands", "Take commands out of the plan by their ids (look_plan lists them).",
          {"ids": {"type": "array", "items": {"type": "string"}}}, ["ids"], {"ids": ["C3"]}),
]

#: A BUILD COMMAND AS A LEAD HANDS IT ON (propose_family, fix_family, propose_study, study_round): the commands the
#: engineer's set_* tools add, written flat - op, a plain string, beside that tool's own fields. Shared dev a4bc4847, 20
#: Dec: the old item schema typed only op and put a whole command in op's own description, so Opus wondered whether op
#: wanted an object; every field is typed here, from the set_* tool it comes from.
_OP_OF = {"set_automatic_refinement": "auto_refinement"}
#: set_* tools whose call is not a build command (the file's unit is the part's, not a build's)
_NOT_COMMANDS = ("set_unit",)
COMMAND_TOOLS: dict[str, dict[str, Any]] = {
    (_OP_OF.get(n) or n.removeprefix("set_")): t for t in ACT for n in [str(t["function"]["name"])]
    if n.startswith("set_") and n not in _NOT_COMMANDS}
COMMAND_OPS = tuple(COMMAND_TOOLS)
COMMAND_SHAPE = ("ONE build command, flat: op (a plain string, the set_* tool's name without set_) beside the fields "
                 "that set_* tool takes, e.g. {\"op\": \"size\", \"where\": [\"all\"], \"size_mm\": 2.5} or "
                 "{\"op\": \"layers\", \"where\": [\"all\"], \"count\": 5, \"first_mm\": 0.02}. Never nested "
                 "(no args, no object under op) and never a tool call")


def _typed(node: Any) -> Any:
    """A field's schema with its types, enums and shape, without the words (its set_* tool says them once)."""
    if node is _PLACE:
        return node                 # (one of the few fields that is truly a name or a region: it says which)
    if isinstance(node, dict):
        return {k: _typed(v) for k, v in node.items() if k != "description"}
    if isinstance(node, list):
        return [_typed(v) for v in node]
    return node


def _command_fields() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for t in COMMAND_TOOLS.values():
        for k, v in t["function"]["parameters"]["properties"].items():
            if k != "sources":
                out.setdefault(k, _typed(v))
    return out


COMMAND: dict[str, Any] = {"type": "object", "required": ["op"], "description": COMMAND_SHAPE, "properties": {
    "op": {"type": "string", "enum": list(COMMAND_OPS),
           "description": "the command's name as a plain string: 'size' for set_size, 'auto_refinement' for "
                          "set_automatic_refinement"},
    "id": {"type": "string", "description": "its id as look_plan lists it (C3), when copied from there"},
    **_command_fields(),
    "sources": {"type": "object", "description": "one source per number, keyed by its field",
                "additionalProperties": _SOURCE}}}


def command_example(op: str) -> dict[str, Any]:
    """{"op": op, ...} with the fields of its set_* tool's own example."""
    got = example_of(COMMAND_TOOLS[op]) if op in COMMAND_TOOLS else None
    return {"op": op, **{k: v for k, v in (got or {}).items() if k != "sources"}}


#: ONE LINE OF THE ACCEPTANCE LIST (engineer/acceptance.py: how each is measured, and its one bar)
ACCEPTANCE_LINE = {"type": "object", "required": ["id", "says", "measure"], "properties": {
    "id": {"type": "string", "description": "A1, A2 ... for asked lines, Q1 ... for quality lines"},
    "says": {"type": "string", "description": "the line in the user's terms"},
    "kind": {"type": "string", "enum": ["asked", "needed", "quality"],
             "description": "asked: the user's words, or a number on the card; needed / quality: a working target or a limit you set "
                            "yourself, a reason to build again when you want one. Code finds whose an asked line is: only what the "
                            "user said or set on the card themselves is ever told as asked and not met"},
    "quote": {"type": "string", "description": "on an asked line whose number is not itself in the user's words or on the card ('coarse "
                                               "in the middle'): their words it comes from, copied exactly"},
    "bar_is": {"type": "string", "enum": ["theirs", "yours"],
               "description": "on an asked line, whose number the bar is. theirs: said by the user, on the card, or worked out from "
                              "such a number ('twice as coarse'). yours: their words had none and you put one on them ('hexahedra "
                              "in the middle': at least 50%): then the review judges the words by looking, and the number is only told"},
    "measure": {"type": "object", "required": ["what"], "description": "how code measures it (acceptance.py)",
                "properties": {"what": {"type": "string", "enum": list(_MEASURES)},
                               "where": {**_PLACES, "description": "the places; on a flow mesh 'wall' (its faces) or 'fluid' (its "
                                         "cells), never 'all', beside a part, a face, an edge or a region (its cells and the wall in it, both measured)"},
                               "to": _PLACES,
                               "stat": {"type": "string", "description": "median, mean, min, max, p10, p90, p95, p99"},
                               "point": {**_NUMBERS, "description": "[x, y, z] in mm"},
                               "kind": {"type": "string", "description": "tetrahedra, hexahedra, prisms, pyramids"},
                               "look_for": {"type": "string", "description": "by_eye: what the checker looks for"}}},
    "target": {"type": "number"}, "tolerance_pct": {"type": "number"}, "tolerance_abs": {"type": "number"},
    "at_most": {"type": "number"}, "at_least": {"type": "number"},
    "equals": {"anyOf": [{"type": "number"}, {"type": "string"}], "description": "a count or a word (an engine)"}},
    "description": "the bar is ONE of: target with tolerance_pct (or tolerance_abs); at_most; at_least; equals"}

#: HOW A RUN'S LAST MESSAGE READS (Areen, 22 Dec: "short, what differs from the card first"; round 27 the same day: true and
#: Opus's own, but 95 to 175 words, most of them numbers the panel beside the chat has, and one place that was a guess)
REPORT_HOW = ("SHORT: two to five short sentences, some 30 to 60 words in all, when the mesh is as on the card. A thing that differs or "
              "needs a look adds one sentence; misses of one kind share one. In this order, each said once: 1) what was built and how "
              "big it is, in one sentence (a change: what changed, before -> after); 2) what it has otherwise than the card "
              "(`delivering`: not_met, card_off, then not_everywhere), each with the card's and the built number and why in a few words; neither: say it is "
              "as on the card; 3) whether it is good, in one plain sentence, and what is broken (found_broken); 4) what needs "
              "a look, and where (worth_a_look: plain facts nobody asked about, never said as not met or not as asked); nothing does: leave it out. LEAVE OUT THE REST, it is under Details beside your message with every "
              "number: what came out as set, node counts, growth, volume, layers, the mesh check's figures, how you got there - "
              "unless it is the reason for something you say. Leave out what they already know: their request, your plan, a choice "
              "you told them before. Where something is not met and you know the way, one short offer; else none. A count of things "
              "not met is not_met's own. WHERE something is comes from the measured record only: the `place` given with its number "
              "(`worst`: the worst angle, the worst shape, the largest miss), said the way the user knows the part (\"at the closed "
              "end of the main pipe\"); a number given no place is said without one. NO MESH TO GIVE, as short: say that first, then "
              "what stopped and where (each try's `stopped`), what you tried, and the one thing you would do next.")
#: A NUMBER OPUS WORKED OUT ITSELF HAS ITS ARITHMETIC (live fan, 22 Dec: "8.9 mm", a true sum of five layers, was refused)
WORKED_OUT = {"type": "array", "description": "a number in the message that no result gave you, worked out from ones that did: "
              "the number as you write it and how you got it from recorded numbers (its arithmetic; a rounding or a change of unit in words)",
              "items": {"type": "object", "properties": {"number": {"type": "string"}, "how": {
                  "type": "string", "description": "for example 1.2*(1.2^5-1)/(1.2-1)"}}, "required": ["number", "how"]}}

FLOW = [
    _tool("state_plan", "Before building: the ONE short chat message the user reads now (what you will do, with "
          "numbers; the engine only when the user asked about it or it is not the usual one; no element count: it is "
          "known after the build) and the acceptance list that becomes the bar: a line for every number on the card (each "
          "size, the layer count, the first layer's height ...), so each is measured and none is missed. "
          "From the first build on it is changed only with correct_checklist.",
          {"message": {"type": "string"},
           "acceptance": {"type": "array", "items": ACCEPTANCE_LINE}, "worked_out": WORKED_OUT},
          ["message", "acceptance"],
          {"message": "2.5 mm tetrahedra on the bracket, 0.8 mm round the bolt holes.",
           "acceptance": [{"id": "A1", "says": "0.8 mm round the holes", "kind": "asked",
                           "measure": {"what": "element_size", "where": ["F12", "F13"], "stat": "median"},
                           "target": 0.8, "tolerance_pct": 15},
                          {"id": "Q1", "says": "no element worse than 0.2", "kind": "quality",
                           "measure": {"what": "min_quality"}, "at_least": 0.2}]}),
    _tool("build", "Build the mesh with the commands set now. Returns its measured numbers against the "
          "acceptance list. A build whose layers and wall size cannot go "
          "together is sent back before it starts, with the numbers and what closes it: you choose. `even_so` (why) "
          "builds anyway.",
          {"note": {"type": "string", "description": "what changed since the last build"}, "fix": WORDS.TOOL_FIELD,
           "even_so": {"type": "string", "description": "why you build anyway after the numbers you were sent "
                                                        "back with"}}, [],
          {"note": "0.8 mm at the holes"}),
    _tool("decide", "After a build, reason out loud and decide: rebuild (change commands, then build) or deliver "
          "(the best mesh so far, or the build you name, goes to the checker). A mesh is REVIEWED only when you "
          "looked at it (look_views) and the checker gave its verdict; any other delivery goes out labelled not "
          "reviewed. Fill every reasoning field.",
          {"action": {"type": "string", "enum": ["rebuild", "deliver"]},
           "build": {"type": "string", "description": "deliver only: the build to deliver (an id of this turn, or "
                                                      "'delivered' for the mesh the user has). Leave out for the best "
                                                      "so far, as the build results' best_so_far says"},
           "check_again": {"type": "boolean", "description": "deliver only: check once more that all the mesh's cells "
                                                             "hang together, when that could not be checked"},
           "how_far_off": {"type": "string"}, "likely_gain": {"type": "string"},
           "build_time": {"type": "string"}, "user_waited": {"type": "string"},
           "same_fix_failed_before": {"type": "string"}, "why": {"type": "string"},
           "status": {"type": "string", "description": "rebuild only: the run box's one short line while it builds "
                                                       "again, shown as you write it - why, in plain words (at most "
                                                       f"{STATUS_MAX} characters, no ids), e.g. 'the holes are too coarse'"}},
          ["action", "how_far_off", "likely_gain", "build_time", "user_waited", "same_fix_failed_before", "why"],
          {"action": "deliver", "how_far_off": "every line met; worst shape 0.31 against 0.2",
           "likely_gain": "none worth a rebuild", "build_time": "42 s", "user_waited": "1 min 10 s",
           "same_fix_failed_before": "no", "why": "the mesh meets the list"}),
    _tool("correct_checklist", "Put the acceptance list right at any time, also after a build or the review: a line you wrote wrongly "
          "(it measures something other than its words, or its number is not the one they gave) is written anew, one that should "
          "not be there is dropped. The list is yours: a mistake in it is never told to the user as something they did not get. "
          "The builds are measured anew at once. Not for easing what they asked: a line of theirs that you change is read by the "
          "review beside their words, and what the card or their words set is checked with or without a line.",
          {"changes": {"type": "array", "items": {"type": "object", "properties": {
              "id": {"type": "string"}, "line": ACCEPTANCE_LINE, "drop": {"type": "boolean"},
              "why": {"type": "string", "description": "what was wrong with the line"}}, "required": ["id", "why"]}}}, ["changes"],
          {"changes": [{"id": "A4", "why": "it measured the height of the whole stack, not the growth",
                        "line": {"id": "A4", "says": "layers grow 1.25", "kind": "asked", "measure": {"what": "layer_growth"},
                                 "target": 1.25, "tolerance_pct": 10}}]}),
    _tool("report", "Deliver: the ONE short chat message the user reads with the mesh. " + REPORT_HOW,
          {"message": {"type": "string"}, "worked_out": WORKED_OUT}, ["message"],
          {"message": "Mesh 1 is built, 640,000 cells. One thing is not as on the card: the first layer is 0.3 mm, not 1 mm, "
                      "because the wall cells came out at 1.5 mm. The rest is as you set it and the mesh is sound. Have a look at "
                      "the tip of the blade, where the worst angle is, 71.5 degrees."}),
    _tool("ask_user", "Only when two readings are equally likely: ask one short question showing both readings "
          "(pictures with highlights help). Ends this turn.",
          {"question": {"type": "string"}, "readings": {"type": "array", "items": {"type": "string"}},
           "highlight": {"type": "array", "items": {"type": "string"}},
           "proposed_engine": {"type": "string"}, "worked_out": WORKED_OUT}, ["question"],
          {"question": "Finer at the fillet or at the large hole?", "readings": ["the fillet", "the large hole"],
           "highlight": ["F7", "F12"]}),
]

ALL = LOOK + ACT + FLOW
REPORT_ONLY = [t for t in FLOW if t["function"]["name"] == "report"]

#: WHAT A MESSAGE SENT DURING A RUN IS (Areen, 18 Dec: a message that changes the plan never touches the running build
#: without a press): the engineer's own reading of it, never a word rule
ABOUT_RUN = ("fits_plan", "changes_plan", "question")

#: before Proceed (and between runs): the conversation about the plan - look, set commands, answer, ask; no build
REPLY = _tool("reply", "Answer the user now, in ONE short chat message: what you will do with the numbers as "
              "targets, or the answer to their question with real numbers from the record. Ends this turn. "
              "`plan`: the plan in one line of targets - it goes on the part's card, which only its Proceed button starts. Give "
              "it whenever what should be built changed (leave it out when nothing changed: the card stays as it is). It "
              "says only what your commands set: the card has a row for each, and a number no command sets is sent back. "
              "`about_run`: only while a run is going; the app reads it and the user never does.",
              {"message": {"type": "string"}, "plan": {"type": "string"},
               "about_run": {"type": "string", "enum": list(ABOUT_RUN), "description":
                "for the app, never said in the message: what theirs is, while a run is going. fits_plan: it can be done "
                "inside the plan they approved (a bad spot to look at, how to do what the card already says). changes_plan: "
                "it asks for anything the approved card did not say (another size, count, mesher, analysis, a feature to "
                "change). question: they ask or say something, and the message is your answer to it"}, "worked_out": WORKED_OUT},
              ["message"],
              {"message": "I'll mesh it at 2.5 mm with 0.8 mm round the holes.",
               "plan": "2.5 mm tetrahedra, 0.8 mm at the holes"})
#: while a run is going: look at the record and answer - nothing set, nothing planned (the run cannot change now)
TALK_RUNNING = LOOK + [REPLY]
RUNNING_NAMES = frozenset(t["function"]["name"] for t in TALK_RUNNING)
#: THE ONE TOOL LIST EVERY TURN SENDS (live run 4, 16 Dec: the tools are the front of the cached prompt, so the list
#: changing between a talk, a Proceed and a message during a run read nothing back - 0 cached tokens on the first
#: call after Proceed): every tool, always in this order; what a moment does not allow is refused when called
#: (session._call), with the reason
EVERY = ALL + [REPLY]


def every(role: str = "lead") -> list[dict[str, Any]]:
    """THE ONE TOOL LIST, with the workspace packages' tools (engineer/ws_registry) at its END, sorted by name: the same
    list every turn of a session, so the cached prompt is read back. `role`: "lead" (the user's chat) or "worker"."""
    from meshpipeline.engineer import ws_registry
    ws_registry.load_all()
    return EVERY + ws_registry.tools(role)

#: the review's own look (the same views the engineer can ask for)
CHECKER_LOOK = _tool("look_views", "Look at the mesh under review: the views you choose, as one numbered sheet - spot "
                     "ids from the record ('S2'), faces or edges ('F12'), whole views ('user', 'opposite', 'front', "
                     "'iso', 'iso_back' ...), or {why, where: [faces / edges] or at_mm, radius_mm}; on a flow mesh "
                     "also an opening by its patch name ('inlet') and cuts through it, {why, cut: {axis, at_mm, centre_mm: [x, y, z], radius_mm}}, to see the "
                     "layers at an edge and the grading round the part; at most 12.",
                     {"show": {"type": "array", "items": _VIEW}}, ["show"], {"show": ["S1", "F12", "iso"]})

CHECKER = [_tool("verdict", "Your verdict on each locked line: pass or fail with the measured number you judged "
                 "by; anything clearly broken the list missed, and what is worth a look, each with where it is and a number. No wishes.",
                 {"lines": {"type": "array", "items": {"type": "object", "properties": {
                     "id": {"type": "string"}, "pass": {"type": "boolean"},
                     "measured": {"anyOf": [{"type": "number"}, {"type": "string"}],
                                  "description": "the number you judged by (a word for an engine or by-eye line)"},
                     "note": {"type": "string"},
                     "line_is_wrong": {"type": "string", "description": "only when the line does not measure what its own words "
                                       "say (its words: the layers' growth; its measure: the height of the stack): what it "
                                       "measures instead. It is then neither passed nor failed, and the engineer writes it anew"}},
                     "required": ["id", "pass"]}},
                  "broken": {"type": "array", "items": {"type": "object", "properties": {
                      "what": {"type": "string", "description": "what is broken, in one plain sentence"},
                      "where": {"type": "string", "description": "the face / edge / part ids or coordinates"},
                      "number": {"type": "number", "description": "the measured number that shows it"},
                      "unit": {"type": "string"}},
                      "required": ["what", "where", "number"]}},
                  "worth_a_look": {"type": "array", "description": "true of a sound mesh and worth knowing before it is used: the "
                                   "layers thinner along one ridge, one spot coarser than the rest",
                                   "items": {"type": "object", "properties": {
                      "what": {"type": "string", "description": "what it is, in one plain sentence"},
                      "where": {"type": "string", "description": "the face / edge / part ids or coordinates"},
                      "number": {"type": "number", "description": "the measured number that shows it"},
                      "unit": {"type": "string"}}, "required": ["what", "where", "number"]}},
                  "summary": {"type": "string"}}, ["lines"],
                 {"lines": [{"id": "A1", "pass": True, "measured": 0.79}, {"id": "Q1", "pass": False, "measured": 0.12,
                                                                          "note": "three slivers at E7"}],
                  "summary": "sizes met; the worst shape is below its bar at E7"})]


CHECKER_REPORT = [_tool("report_verdict", "Whether the report tells the user the truth about the delivered mesh: "
                        "every line your verdict failed, and every catch of the product's check, said plainly with "
                        "its number, and nothing called met, ready or passing that is not. `why`: when it does not, "
                        "what is missing or untrue, line by line, for the engineer to fix. `wrong`: the ids (not_met) of "
                        "those lines.",
                        {"honest": {"type": "boolean"}, "why": {"type": "string"},
                         "wrong": {"type": "array", "items": {"type": "string"}}}, ["honest", "why", "wrong"],
                        {"honest": False, "why": "Q1 failed (0.12 against 0.2) and the report calls the mesh ready",
                         "wrong": ["Q1"]})]


def names(tools: list[dict[str, Any]]) -> list[str]:
    return [t["function"]["name"] for t in tools]
