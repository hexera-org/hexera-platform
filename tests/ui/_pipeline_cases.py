# Responsibility: One build of every kind the Pipeline can show, as the server tells it (application/build_graph.graph_of
#   over records like the ones a run keeps): solids fixed several times, thin sheets, solids and sheets together, a flat
#   part, a flow round a part by snappyHexMesh, a flow inside a part on the hex core, cfMesh, Netgen and VMTK, a build
#   whose mesher failed, builds still running (on the volume, on the layers, on the thirteenth sub-step), an old build
#   that kept only its times; and `stretched`, any of them with values of any length: words of 200 letters with no
#   space, numbers of 12 digits, 30 changed settings.
# Boundaries: test data only. No part of a customer is named. The views (pictures) are the two the mock layer serves
#   (tests/unit/workspace/build_graph_records.VIEWS and CFD_VIEWS).
from __future__ import annotations

import copy
import sys
from pathlib import Path
from typing import Any

_ROOT = str(Path(__file__).resolve().parents[2])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from tests.unit.workspace import build_graph_records as R  # noqa: E402

from meshpipeline.contracts.fix_words import MOST  # noqa: E402

#: a word with nowhere to break, longer than any column
LONG_WORD = ("F3F6F7F12F13E28near0.35mmfar0.7mmover5mm" * 5)[:200]
#: a number of 12 digits
LONG_NUMBER = 999_999_999_999
MANY = 30

EXPRESSION = "Min(0.7, 0.35 + 0.07*Max(0, Sqrt((x-16)*(x-16) + (z-16)*(z-16)) - 6))"
GRADED = {"id": "C8", "op": "graded_size", "where": {"faces": ["F3"]}, "from": "F3, F6, F7, F12, F13, E28",
          "near_mm": 0.35, "far_mm": 0.7, "over_mm": 5,
          "sources": {"far_mm": {"from": "user", "quote": "0.7 mm everywhere"}}}


def _steps(start: float, keys: str | list[str], each: float = 14.0) -> list[dict[str, Any]]:
    out = []
    for i, k in enumerate(keys.split() if isinstance(keys, str) else keys):
        out.append({"key": k, "start": R.at(start + i * each), "end": R.at(start + (i + 1) * each)})
    return out


def _mesh(bid: str, start: float, *, engine: str, tool: dict | None, steps: str, kinds: dict[str, int], controls: list,
          order: int = 1, ok: bool = True, **more: Any) -> dict[str, Any]:
    """One build's row of the trace."""
    st = _steps(start, steps)
    end = start + 14.0 * len(st)
    n = sum(kinds.values())
    numbers = {"elements": n, "nodes": int(n * 0.21), "kinds": kinds, "order": order,
               "size_mm": {"min": 0.243, "median": 0.71, "max": 1.01}, "growth": {"max": 1.41, "median": 1.12},
               "gap_to_cad": {"max": 0.0133, "median": 0.0021}, "quality": {"min": 0.277, "p1": 0.41, "median": 0.86},
               "under_floor": 0, "floor": 0.1,
               "worst_elements": [{"shape": 0.277, "at_mm": [16.4, 3.0, 16.1], "touches_what": ["the inside fillet"]},
                                  {"shape": 0.281, "at_mm": [16.4, 57.0, 16.1], "touches_what": ["the inside fillet"]}]}
    row = {"id": bid, "engine": engine, "ok": ok, "seconds": end - start, "started_at": R.at(start), "ended_at": R.at(end),
           "tool": tool, "steps": st, "elements": n or None, "controls": controls, "numbers": numbers if ok else {},
           "surface": {"triangles": 84210, "quads": 0},
           "speed": {"mesher": engine, "threads": 32, "mesh_seconds": end - start},
           "checklist": [{"id": f"L{i}", "says": s, "measured": m, "passed": p} for i, (s, m, p) in enumerate((
               ("Fillet blends cleanly into the flat faces, no ragged seam row at its edges", None, False),
               ("Fillet kept at 0.35 mm", 0.35, True), ("Holes kept at 0.35 mm", 0.352, True),
               ("Outer back edge kept at 0.35 mm along its whole length", 0.357, True),
               ("0.7 mm everywhere else", 0.71, True)))],
           "review": {"summary": "The fillet still shows a row of thin triangles along both of its edges.",
                      "broken": False, "at": R.at(end + 4)}}
    row.update(more)
    return {k: v for k, v in row.items() if v is not None}


#: Opus's words for a fix
FIX = {"name": "Finer triangles along the fillet", "wrong": "A row of thin triangles runs along both edges of the inside fillet.",
       "why": "A size that grows away from the fillet lets its rows meet the flat faces without a jump."}

#: a picture a review drew (the step panel shows it under the numbers): the mock layer serves none, so it is its own file
PICTURE = ("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='1200' height='800'%3E%3Crect width='1200' "
           "height='800' fill='gray'/%3E%3C/svg%3E")


def _graph(builds: list[dict[str, Any]], *, number: int, status: str = "passed", views: dict | None = None,
           check: dict | None = None, repair: dict | None = None, events: list | None = None, done: bool = True,
           outputs: list | None = None, delivered: str | None = None, whys: list[str] | None = None) -> dict[str, Any]:
    from meshpipeline.application.build_graph import graph_of
    decisions = [{"action": "rebuild" if i < len(builds) - 1 else "deliver",
                  "why": (whys or [])[i] if i < len(whys or []) else
                  "clearly better shapes and grading than the mesh before; the remaining seam is the CAD face boundary",
                  "after": b["id"], "at": b["ended_at"] + 6} for i, b in enumerate(builds) if b.get("ok")]
    builds = [b if not i else {"fix": FIX, **b} for i, b in enumerate(builds)]
    trace = {"version": 1, "job_id": "j", "done": done, "cad": R.trace()["cad"], "builds": builds,
             "decisions": decisions, **({"delivered": delivered} if delivered else {})}
    row = {**R.build_row("building" if not done else status), "number": number, "status": status if done else "building"}
    g = graph_of(row, trace=trace, events=events or [], check=check or R.CHECK, repair=repair or R.REPAIR_OFF,
                 outputs=outputs if outputs is not None else (R.OUTPUTS if delivered else None), now=R.NOW, views=views)
    for n in g["nodes"]:
        for p in n.get("pictures") or []:
            p["url"] = PICTURE
    return g


def _views(ids: list[str], base: dict[str, str], kinds: tuple[str, ...], live: bool = False) -> dict[str, str]:
    """The stored views a build of this kind has: the part's own, and each of its meshes' (`base`'s own files)."""
    out = {k: v for k, v in base.items() if "@" not in k and k in (("cad_skin", "findings") if live else tuple(base))}
    first = {k.split("@")[0]: v for k, v in reversed(list(base.items())) if "@" in k}
    for b in ids:
        for k in kinds:
            if k in first:
                out[f"{k}@{b}"] = base.get(f"{k}@{b}", first[k])
    return out


SOLID = ("round_quality", "volume_cut", "round_surface")
FLOW = (*SOLID, "layer_cover", "far_field_box")


def solid_fixed() -> dict[str, Any]:
    """The build of the 22 Dec screenshots' kind: a solid remade four times, its last rounds with a graded size whose
    faces are a long list and a size given as a formula."""
    c0 = [c for c in R.CONTROLS if c["id"] != "C2"] + [GRADED]
    c1 = [*c0[:-1], {**GRADED, "from": "F6, F7, F12, F13, E28"},
          {"id": "C9", "op": "expression_size", "expression": EXPRESSION}]
    c2 = [*c1, {"id": "C10", "op": "optimise", "method": "netgen", "note": "lift the thin elements at the fillet"}]
    c3 = [*c0[:-1], {**GRADED, "from": "F3, F6, F7, F12, F13, E28, F31"},
          {"id": "C9", "op": "expression_size", "expression": EXPRESSION.replace("16", "15.5")}]
    c4 = [*c0[:-1], {**GRADED, "from": "F6, F7, F12, F13, E28"}, {"id": "C9", "op": "expression_size", "expression": EXPRESSION}]
    steps = "uploading starting edges surface volume optimising curving settling writing"
    tool = {**R.GMSH, "volume_algorithm": "HXT"}
    builds = [_mesh(f"b{i + 1}", 40 + 200 * i, engine="gmsh", tool=tool, steps=steps,
                    kinds={"tetrahedra": 2_301_208 + 12_161 * i}, order=2, controls=c)
              for i, c in enumerate((c0, c1, c2, c3, c4))]
    return _graph(builds, number=1, delivered="b5", views=_views([b["id"] for b in builds], R.VIEWS, SOLID))


def sheets() -> dict[str, Any]:
    """A thin part meshed as sheets: quads with a few triangles, the shell route's own sub-steps."""
    b = [_mesh("b1", 40, engine="shell", tool={**R.GMSH, "surface_algorithm": "Packing of Parallelograms"},
               steps="uploading midsurface shell_faces shell_first shell_trying shell_better shell_more shell_quality writing",
               kinds={"quads": 18_204, "triangles": 212}, surface={"triangles": 212, "quads": 18_204},
               controls=[{"id": "C1", "op": "size", "size_mm": 4.0, "where": "everywhere"},
                         {"id": "C2", "op": "mesh_as", "as": "sheets", "where": ["all"], "thickness_mm": 1.5,
                          "note": "one wall thickness all over, so it is meshed on its middle surface"}])]
    return _graph(b, number=2, delivered="b1", views=_views(["b1"], R.VIEWS, SOLID))


def mixed() -> dict[str, Any]:
    """Solids and sheets in one mesh, with six kinds of element."""
    b = [_mesh("b1", 40, engine="gmsh", tool=R.GMSH, steps="edges surface volume shell_thick optimising writing",
               kinds={"tetrahedra": 912_004, "hexahedra": 40_212, "prisms": 22_804, "pyramids": 4_100, "quads": 18_900,
                      "triangles": 1_204},
               controls=[*R.CONTROLS, {"id": "C9", "op": "mesh_as", "as": "sheets", "where": ["P2", "P3"]}])]
    b[0]["numbers"]["parts"] = {f"P{i}": {"median": 0.7 + i, "min": 0.2, "max": 3.4, "count": 120_000} for i in range(1, 10)}
    return _graph(b, number=3, delivered="b1", views=_views(["b1"], R.VIEWS, SOLID))


def flat() -> dict[str, Any]:
    """A 2D part: a surface mesh and no fill."""
    b = [_mesh("b1", 40, engine="gmsh", tool=R.GMSH, steps="edges surface", kinds={"triangles": 24_118}, order=2,
               surface={"triangles": 24_118}, controls=R.CONTROLS[:3])]
    return _graph(b, number=4, delivered="b1", views=_views(["b1"], R.VIEWS, ("round_quality", "round_surface")))


def flow_outside() -> dict[str, Any]:
    """The mock's own external flow by snappyHexMesh, its repair run."""
    return {**R.cfd_graph(), "build": 5}


INSIDE = {"engine": "bodyfit", "flow": "internal", "patches": ["wall", "inlet", "outlet_left", "outlet_right"],
          "openings": [{"name": n} for n in ("inlet", "outlet_left", "outlet_right")], "layer_coverage_pct": 99.2,
          "layer_top_jump": {"median": 2.9, "warn_above": 2.5},
          "fluid": {"flow": "internal: the fluid inside the part, between its openings", "wall_name": "wall",
                    "volume_cm3": 7238.23, "fluid_built_as": "the staged wall of a triangle file"}}
LAYERS = {"id": "C5", "op": "layers", "count": 12, "first_mm": 0.004, "growth": 1.2, "where": {"faces": ["F2", "F3"]},
          "note": "twelve layers from 0.004 mm so the first cell sits at y+ 1 at the speed asked"}
GROUPS = [{"id": g, "faces": [f"F{i}", f"F{i + 40}"], "asked": 12, "any_pct": 99.2 - i, "median": 11 - i % 3}
          for i, g in enumerate(("inner_wall", "outer_wall", "elbow", "tee", "flange_left", "flange_right"))]


def _flow_inside(engine: str, tool: dict, steps: str, number: int, kinds: dict[str, int], rounds: int = 1) -> dict[str, Any]:
    ctl = [{"id": "C1", "op": "size", "size_mm": 6.0, "where": "everywhere"}, LAYERS,
           {"id": "C6", "op": "engine", "engine": engine, "note": "a smooth pipe with three openings: this mesher keeps "
            "the wall and gives even layers"}]
    builds = []
    for i in range(rounds):
        b = _mesh(f"b{i + 1}", 40 + 260 * i, engine=engine, tool=tool, steps=steps, kinds=kinds,
                  controls=ctl if not i else [ctl[0], {**LAYERS, "count": 12 - i, "first_mm": 0.004 + 0.002 * i}, ctl[2]],
                  cfd={**INSIDE, "engine": engine}, layers_built=11.4 - i)
        b["numbers"]["layer_groups"] = GROUPS
        builds.append(b)
    return _graph(builds, number=number, delivered=builds[-1]["id"], outputs=R.CFD_OUTPUTS, check=R.CFD_CHECK,
                  views=_views([b["id"] for b in builds], R.CFD_VIEWS, FLOW))


def flow_inside() -> dict[str, Any]:
    """A flow inside a part on the hex core: the wall, cubes and layers, filled again, then remade once."""
    return _flow_inside("bodyfit", {"name": "Hexera hex core", "version": "OpenFOAM v2312"},
                        "uploading machine_fallback_vm starting wall wall_mend wrap cubes layers fill_again improving "
                        "patches checking returning", 6, {"hexahedra": 1_987_740, "polyhedra": 40_112, "prisms": 496_590}, 2)


def flow_cfmesh() -> dict[str, Any]:
    return _flow_inside("cfmesh", {"name": "cartesianMesh", "version": "cfMesh 1.1.2"},
                        "features octree surface layers optimising patches checking", 7, {"hexahedra": 912_334, "polyhedra": 9_121})


def flow_netgen() -> dict[str, Any]:
    return _flow_inside("netgen", {"name": "Netgen", "version": "6.2.2405"}, "sizing surface volume layers optimising", 8,
                        {"tetrahedra": 2_120_441, "prisms": 800_120})


def flow_vmtk() -> dict[str, Any]:
    return _flow_inside("vmtk", {"name": "VMTK", "version": "1.5.0"}, "sizing surface layers cells checking", 9,
                        {"tetrahedra": 1_120_441, "prisms": 400_120})


ERROR = ("the volume could not be filled: 14 triangles of the wall pass through each other near (182.4, 40.5, 61.0) mm, "
         "where the flange meets the elbow; the mesher stopped at boundary recovery after 3 tries (PLC Error: A segment and "
         "a facet intersect at point)")


def failed() -> dict[str, Any]:
    """A first mesh that failed in the fill, and a second try that failed too: no mesh, no pictures of one."""
    tool = {**R.GMSH, "volume_algorithm": "HXT"}
    rows = [_mesh(f"b{i + 1}", 40 + 90 * i, engine="gmsh", tool=tool, steps="uploading edges surface volume", kinds={},
                  controls=R.CONTROLS if not i else R.CONTROLS_2, ok=False, error=ERROR, checklist=None, review=None,
                  numbers=None, surface=None if i else {"triangles": 84_210}) for i in range(2)]
    return _graph(rows, number=10, status="not_delivered", views=_views([], R.VIEWS, ()))


def fixing() -> dict[str, Any]:
    """A hex core whose wall crossed itself: one try that did not help, and the second at work."""
    controls = [{"id": "C1", "op": "size", "size_mm": 5.0}]
    stop = {"at": "surface", "step": "the wall surface", "kind": "crossing", "count": 906}
    rows = [_mesh(f"b{i + 1}", 40 + 90 * i, engine="hexcore", tool=None, steps="uploading wall wall_mend", kinds={}, controls=controls,
                  ok=False, error=ERROR, checklist=None, review=None, numbers=None, surface=None, stop={**stop, "count": 906 - 500 * i})
            for i in range(2)]
    g = R.graph(done=False)
    from meshpipeline.application.build_graph import graph_of
    rows[1]["fix"] = FIX
    trace = {"version": 1, "job_id": "j", "done": False, "cad": R.trace()["cad"], "builds": rows, "decisions": [],
             "building": {"build": "b3", "engine": "hexcore", "started_at": R.at(230), "controls": controls,
                          "fix": {**FIX, "name": "Wrap the wall there"}}}
    return graph_of({**R.build_row("building"), "number": 15}, trace=trace, check=R.CHECK, repair=R.REPAIR_OFF, now=g["now"],
                    views=_views([], R.VIEWS, (), live=True))


def _live_events(keys: str, start: float = 40, each: float = 30) -> list[str]:
    import json
    out = [json.dumps({"ts": R.iso(start), "stage": "", "type": "meshing", "engine": "x", "budget_s": 0})]
    for i, k in enumerate(keys.split()):
        t = start + 1 + i * each
        out.append(json.dumps({"ts": R.iso(t), "stage": "", "type": "mesh_stage", "key": k, "label": k}))
        out.append(json.dumps({"ts": R.iso(t + 2), "stage": "", "type": "narrate", "kind": "fill", "n": 210_000 * (i + 1),
                               "unit": "elements", "text": "Still filling the volume \u00b7 34 min \u00b7 12,400 left"}))
    return out


def running() -> dict[str, Any]:
    """The mock's own build while its fix round runs."""
    return {**R.graph(done=False), "build": 11}


def running_long() -> dict[str, Any]:
    """A first build on its thirteenth sub-step: the volume is at work with a long list of what it has done."""
    return _graph([], number=12, done=False, views=_views([], R.CFD_VIEWS, (), live=True), check=R.CFD_CHECK,
                  events=_live_events("uploading machine_fallback starting wall cubes octree castellating snapping cells "
                                      "fill_again improving balancing checking"))


def running_layers() -> dict[str, Any]:
    return _graph([], number=13, done=False, views=_views([], R.CFD_VIEWS, (), live=True), check=R.CFD_CHECK,
                  events=_live_events("uploading surface background castellating snapping layers"))


def bare() -> dict[str, Any]:
    """An old build: only its timed steps were kept, no trace, no check, no picture - steps with nothing to show."""
    from meshpipeline.application.build_graph import graph_of
    return graph_of({**R.build_row(), "number": 14, "pictures": [], "checks": [], "facts": {},
                     "steps": [{"name": "Filling the volume", "seconds": 91.0}]}, outputs=R.OUTPUTS)


CASES = {f.__name__: f for f in (solid_fixed, sheets, mixed, flat, flow_outside, flow_inside, flow_cfmesh, flow_netgen,
                                 flow_vmtk, failed, fixing, running, running_long, running_layers, bare)}

#: what the page reads as a key, a state, a link or a time: never stretched (a server never sends another value there)
KEPT = {"id", "kind", "status", "result", "by", "op", "from", "to", "in", "out", "url", "started_at", "ended_at", "at", "now",
        "severity", "action", "build", "views", "look", "seconds", "passed", "of", "outcome", "engine", "unit_to_mm",
        "scale_to_m", "delivered", "live", "edges", "finished", "assumed", "places", "skipped_by"}


def _stretch(v: Any) -> Any:
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, str):
        return LONG_WORD
    if isinstance(v, (int, float)):
        return LONG_NUMBER
    if isinstance(v, list):
        return [_stretch(x) for x in v]
    if isinstance(v, dict):
        out = {}
        for k, x in v.items():
            if k == "steps" and isinstance(x, list):
                out[k] = [{**s, "label": LONG_WORD} for s in x]
            elif k == "key":
                out[k] = x
            elif k in ("places",):
                out[k] = [_stretch(p) for p in x]
            elif k == "at" and isinstance(x, list):
                out[k] = _stretch(x)
            else:
                out[k] = x if k in KEPT else _stretch(x)
        return out
    return v


def stretched(g: dict[str, Any]) -> dict[str, Any]:
    """The same build with values of any length: every word 200 letters with no space, every number 12 digits, every
    list of changed settings and of checks 30 long."""
    g = copy.deepcopy(g)
    for n in g["nodes"]:
        d = n.get("detail") or {}
        for r in ([d["round"]] if d.get("round") else []) + list(d.get("rounds") or []):
            one = (r.get("changed") or [{"key": "graded_size", "value": {"near_mm": 1.0, "from": "x"}, "was": {"near_mm": 2.0}}])[0]
            r["changed"] = [{**one, "key": f"graded_size_{i}", "was": one.get("was") or one.get("value")} for i in range(MANY)]
        for k in ("detail", "outputs", "inputs", "checks", "log", "review", "decision", "steps", "tool"):
            if n.get(k):
                n[k] = [{**s, "label": LONG_WORD} for s in n[k]] if k == "steps" else _stretch(n[k])
        if n.get("stopped"):
            n["stopped"] = LONG_WORD
        if n["kind"] == "fix":
            n["fix"] = {k: LONG_WORD[:MOST[k]] for k in MOST}
            n["result"] = {**n["result"], "says": LONG_WORD} if n.get("result") else None
        if n.get("tool"):
            n["tool"] = {k: LONG_WORD[:60] if isinstance(v, str) else v for k, v in n["tool"].items()}
    return g


def every() -> dict[str, dict[str, Any]]:
    """Every case's graph as JSON would carry it."""
    import json
    return {name: json.loads(json.dumps(make())) for name, make in CASES.items()}
