# Responsibility: The acceptance list - each thing the user asked for with its tolerance, plus the quality limits - locked BEFORE the build, measured on every build, and the rule that keeps the best mesh so far.
# Boundaries: code measures each line the way the engineer wrote it and says whether the number is inside the
#             tolerance; the checker (another model) gives the pass/fail. Nobody changes a locked list after seeing a result.
# Collaborates with: engineer/tools.py (state_plan writes it), engineer/mesh_facts.py (the numbers), engineer/checker.py, engineer/session.py.
"""HOW A LINE IS MEASURED (the engineer picks one per line; these are what code can measure, not kinds of request):

    element_size   {"where": [places], "stat": "median|mean|min|max|p10|p90"}  -> mm: the middle (or mean) size (engines/cell_size)
                   by volume in a body, a region or the "fluid", by area on a face or the "wall", by length on an edge; on a flow mesh a region is its cells and
                   the wall in it, both held to the bar; with a target, measured where that size was
                   asked: the places inside where a finer size was asked or needed are left out (engineer/asked_places)
    size_ratio     {"where": [places], "to": [places], "stat": ...}             -> where / to
    size_at        {"point": [x, y, z]}                                          -> mm near that point
    spread         {"where": [places]}                                           -> p90 / p10 of the sizes there
    element_count  {}                                                            -> elements
    layer_count    {"where": [places]}                                           -> layers on that wall
    layer_coverage {"where": [places]}                                           -> % of their area with a layer (CFD)
    first_layer    {}                                                            -> mm, the wall's first layer (CFD), middle value
    layer_stack    {}                                                            -> mm, the wall's whole stack (CFD), middle value
    layer_growth   {}                                                            -> how many times thicker each layer is than the one under it (CFD),
                   from the first layer, the stack and the number of layers as built
    min_quality    {"kind": optional "tetrahedra|hexahedra|prisms|pyramids"}    -> the facts' shape figure, worst element
                   (of that kind): FEA the corner scaled Jacobian (#1130; minSICN on non-tets), CFD gmsh minSICN
    inverted       {}                                                            -> inverted elements
    max_non_ortho  {}                                                            -> OpenFOAM checkMesh, degrees (CFD)
    max_skewness   {}                                                            -> OpenFOAM checkMesh (CFD)
    kind_share     {"kind": "hexahedra|tetrahedra|prisms|pyramids"}              -> % of the elements
    growth         {"stat": "max|p99"}                                           -> size ratio of two neighbours
    volume_off     {}                                                            -> % the mesh's volume is off the CAD's
    gap_to_cad     {"stat": "max|p95"}                                           -> mm the boundary sits off the CAD
    engine         {}                                                            -> the engine that built it
    by_eye         {"look_for": "..."}                                           -> no number: the checker looks

A line's bar is one of: target with tolerance_pct (or tolerance_abs); at_most; at_least; equals.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from meshpipeline.engineer.asked_by import ENGINEER, OWN_KINDS, PLAN, source_of

MEASURES = ("element_size", "size_ratio", "size_at", "spread", "element_count", "layer_count", "layer_coverage",
            "first_layer", "layer_stack", "layer_growth", "min_quality",
            "inverted", "max_non_ortho", "max_skewness", "kind_share", "element_order", "engine", "growth",
            "volume_off", "gap_to_cad", "by_eye", "max_aspect", "max_jacobian_ratio", "min_dihedral", "max_dihedral",
            "through_wall", "shape_faults")

#: THE KIND AS ASKED, read as the mesh's own kind names (gmsh_facts._KIND) and, when the name says it, an order (live
#: run 4, 16 Dec: a "tet10" line read 0% of a quadratic tet mesh and its miss reached the user as a checker bug)
_KIND_WORDS = {"tet": "tetrahedra", "tets": "tetrahedra", "tetra": "tetrahedra", "tetrahedron": "tetrahedra",
               "tetrahedral": "tetrahedra", "hex": "hexahedra", "hexes": "hexahedra", "hexahedron": "hexahedra",
               "hexahedral": "hexahedra", "brick": "hexahedra", "bricks": "hexahedra", "prism": "prisms",
               "wedge": "prisms", "wedges": "prisms", "pyramid": "pyramids", "quad": "quads", "quadrilateral": "quads",
               "quadrilaterals": "quads", "tri": "triangles", "tris": "triangles", "triangle": "triangles", "triangular": "triangles"}
_ORDER_WORDS = {"tet4": ("tetrahedra", 1), "tet10": ("tetrahedra", 2), "c3d4": ("tetrahedra", 1),
                "c3d10": ("tetrahedra", 2), "hex8": ("hexahedra", 1), "hex20": ("hexahedra", 2),
                "c3d8": ("hexahedra", 1), "c3d20": ("hexahedra", 2), "hex27": ("hexahedra", 2)}


def kind_asked(kind: Any) -> tuple[str, int | None]:
    """(the mesh's kind name, the order the name asks or None) for a kind as the engineer wrote it: "tet10",
    "C3D10", "quadratic tetrahedra", "linear tets", "tetrahedra"."""
    words = str(kind or "").strip().lower().replace("-", " ").replace("_", " ").split()
    order = None
    rest = []
    for w in words:
        if w in ("quadratic", "second", "order", "2nd", "10", "10node", "parabolic"):
            order = 2 if w != "order" else order
        elif w in ("linear", "first", "1st", "4", "4node"):
            order = 1
        elif w in ("node", "noded", "element", "elements"):
            continue
        else:
            rest.append(w)
    name = " ".join(rest)
    if name.replace(" ", "") in _ORDER_WORDS:
        k, o = _ORDER_WORDS[name.replace(" ", "")]
        return k, o
    return _KIND_WORDS.get(name, name), order


#: a flow mesh's two places of its own: the faces of its wall, and its cells (engineer/mesh_facts.pools)
FLOW_PLACES = ("wall", "fluid")


#: the sizes a finer mesh than an own target is no miss of
_SIZES = ("element_size", "size_at")


def own_target(line: dict[str, Any]) -> bool:
    """Whether a line is the engineer's own working target: nobody asked for it, it is not on the card, and it is not the
    product's floor. It can be a reason to build again; a delivered mesh is never short of it (a
    good mesh went out "with concerns" for cells finer than Opus itself had aimed at). `source` is what code found
    when the list was set (engineer/asked_by): it stands over the kind the line was given."""
    if line.get("source"):
        return line["source"] == ENGINEER
    return line.get("kind") in OWN_KINDS and not line.get("product_floor")


def own_bar(line: dict[str, Any]) -> bool:
    """Whether the words of an asked line are the user's and its number the engineer's ("hexahedra inside": at least
    50%): it is judged by the words, and its number is only told (a part filled with hexahedra
    went out as "not met", for a share nobody had asked)."""
    return line.get("kind") not in OWN_KINDS and str(line.get("bar_is") or "") == "yours"


def check_line(line: dict[str, Any], exists, *, flow: bool = False) -> str:
    m = line.get("measure") or {}
    what = m.get("what")
    if what not in MEASURES:
        return f"{line.get('id')}: measure.what is one of {', '.join(MEASURES)}"
    if what in ("element_size", "size_ratio", "spread") and not m.get("where"):
        return f"{line.get('id')}: measure.where names no place; name the parts, faces, edges or regions"
    if what == "size_ratio" and not m.get("to"):
        return f"{line.get('id')}: measure.to names no place to compare with"
    if what == "size_at" and not isinstance(m.get("point"), list):
        return f"{line.get('id')}: measure.point is [x, y, z] in mm"
    for key in ("where", "to"):
        for r in m.get(key) or []:
            if flow and str(r) == "all" and what in ("element_size", "size_ratio", "spread"):
                # (a size asked of the fluid was measured on the wall alone, and met, over cells twice as big)
                return (f"{line.get('id')}: a flow mesh is a wall and the fluid inside it: say 'wall' (its faces), 'fluid' (its "
                        "cells) or a region")
            if not isinstance(r, dict) and not (flow and str(r) in FLOW_PLACES) and not exists(str(r)):
                return f"{line.get('id')}: {r!r} is not in this model"
    if what == "by_eye":
        return "" if str(m.get("look_for") or "").strip() else f"{line.get('id')}: say what to look for"
    bars = [k for k in ("target", "at_most", "at_least", "equals") if line.get(k) is not None]
    if len(bars) != 1:
        return f"{line.get('id')}: give exactly one of target (+ tolerance), at_most, at_least, equals"
    if line.get("target") is not None and line.get("tolerance_pct") is None and line.get("tolerance_abs") is None:
        return f"{line.get('id')}: a target needs tolerance_pct or tolerance_abs (sizes are about +-10-20%)"
    if not str(line.get("says") or "").strip():
        return f"{line.get('id')}: write the line in plain words in 'says'"
    return ""


def corrected(lines: list[dict[str, Any]], changes: Any, exists, *, flow: bool = False
              ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """THE ENGINEER'S OWN LIST, PUT RIGHT AT ANY TIME (a line for the layers' growth was written to measure the height
    of the whole stack; Opus and its review both saw that the line was wrong, nothing could take it back, and a true message became
    "1 of the things you asked for was not met"). Each change is {id, line: the whole line anew | drop: true, why}. Returns the list
    after them, what changed ({id, was, now, why}), and why a change was not taken. The product's own floor is no line of the engineer's."""
    by = {str(ln["id"]): ln for ln in lines}
    done: list[dict[str, Any]] = []
    wrong: list[str] = []
    for c in changes if isinstance(changes, list) else []:
        lid = str((c or {}).get("id") or "") if isinstance(c, dict) else ""
        was, new = by.get(lid), c.get("line") if isinstance(c, dict) else None
        if was is None:
            wrong.append(f"{lid or 'a change with no id'}: no such line; the list has {', '.join(by)}")
        elif was.get("product_floor"):
            wrong.append(f"{lid}: the product's own check, not a line of yours")
        elif not str(c.get("why") or "").strip():
            wrong.append(f"{lid}: say why the line was wrong")
        elif c.get("drop"):
            done.append({"id": lid, "was": was, "now": None, "why": str(c["why"])})
        elif not isinstance(new, dict):
            wrong.append(f"{lid}: give the whole line anew (line), or drop: true")
        elif problem := check_line({**new, "id": lid}, exists, flow=flow):
            wrong.append(problem)
        else:
            done.append({"id": lid, "was": was, "now": {k: v for k, v in {**new, "id": lid}.items() if k not in ("product_floor", "source")}, "why": str(c["why"])})
    if not done and not wrong:
        wrong = ["give the changes: [{id, line or drop, why}]"]
    if wrong:
        return lines, [], wrong
    now = {d["id"]: d["now"] for d in done}
    kept = [now.get(str(ln["id"]), ln) for ln in lines]
    return [ln for ln in kept if ln is not None], done, []


def digest(lines: list[dict[str, Any]]) -> str:
    """The list as the engineer wrote it (without the source code found for each line)."""
    return hashlib.sha256(json.dumps([{k: v for k, v in ln.items() if k != "source"} for ln in lines], sort_keys=True).encode()).hexdigest()[:16]


def sourced(lines: list[dict[str, Any]], *, said: list[str], plan: list[Any]) -> tuple[list[dict[str, Any]], str]:
    """(the lines, each with where it comes from as code finds it, a word on those of the plan's that the user neither said nor set)."""
    out = [{**{k: v for k, v in ln.items() if k != "source"}, "source": source_of(ln, said=said, plan=plan)} for ln in lines]
    yours = [str(ln.get("id")) for ln in out if ln["source"] == PLAN]
    return out, (f"{', '.join(yours)}: chosen by you, not said or set by the user, so a miss there is told as your plan's, never as "
                 "something they asked for. Where it does carry out words of theirs, put those words, copied exactly, in the line's "
                 "`quote` with correct_checklist") if yours else ""


#: a size line's stat -> the figure asked_places.measured gives for it (any other is the build's own facts')
_STATS = {"median": "mm", "mean": "mean", "p10": "p10", "p90": "p90"}


def size_there(line: dict[str, Any], mesh) -> dict[str, Any] | None:
    """An asked size as measured (asked_places.measured): with a target, where that size was asked; held to a bar (at most,
    at least), over all of the place."""
    m = line.get("measure") or {}
    if m.get("what") != "element_size" or (m.get("stat") or "median") not in _STATS:
        return None
    target = line.get("target")
    at, asked, stat = m.get("where") or [], float(target) if target is not None else 0.0, _STATS[m.get("stat") or "median"]
    if not getattr(mesh, "wall", False):
        return mesh.size_where_asked(at, asked)
    got = mesh.sides_where_asked(at, asked)
    if len(got) < 2:
        return got[0] if got else None
    # (the cells and the wall of one place: one size was asked of both, and the line is met when both are)
    worst = max(got, key=lambda g: (miss(line, g[stat]), g["count"]))
    return {**worst, "sides": {g["of"]: g[stat] for g in got}}


def measured_where(line: dict[str, Any], mesh) -> str:
    """What stands beside a size line's number: a place's two sizes where one is not true of it, what was left out and why; "" when nothing."""
    from meshpipeline.engineer.asked_places import words
    return words(size_there(line, mesh))


def measured_two(line: dict[str, Any], mesh) -> str:
    """A size line's two numbers as they are said, where its place has two ("1.31 mm round it, 2.86 mm along it"); "" where it has one."""
    from meshpipeline.engineer.asked_places import both
    m = line.get("measure") or {}
    if m.get("what") == "size_at":
        return both((mesh.at_points([m.get("point")]) or [None])[0])
    return both(size_there(line, mesh)) if (m.get("stat") or "median") == "median" else ""


def _held_to(line: dict[str, Any], got: dict[str, Any]) -> float:
    """The number a size line is judged by where its place has two (engines/cell_ways.held): the one round a place that turns, the one
    along an edge; else the one further outside the bar, so it is met when both are."""
    from meshpipeline.engines.cell_ways import held
    return max(held(got["two_ways"]), key=lambda v: miss(line, v)) if got.get("two_ways") else got["mm"]


def measure(line: dict[str, Any], mesh, engine: str) -> Any:
    """The number this line is judged by, on one built mesh (None when it cannot be measured there)."""
    m = line.get("measure") or {}
    what = m.get("what")
    stat = m.get("stat") or "median"

    def size(places: list[Any]) -> float | None:
        if stat in _STATS:
            got = size_there(line, mesh) if what == "element_size" else mesh.size_where_asked(places)
            if got:
                v = _held_to(line, got) if what == "element_size" and stat == "median" else got[_STATS[stat]]
                return float(f"{v:.4g}")
        vals = []
        weights = []
        for r in places or []:
            got = mesh.size_of(r)
            if got.get("count"):
                vals.append(float(got.get(stat, got.get("median"))))
                weights.append(float(got["count"]))
        if not vals:
            return None
        if stat == "min":
            return min(vals)
        if stat == "max":
            return max(vals)
        return sum(v * w for v, w in zip(vals, weights, strict=True)) / sum(weights)

    if what == "element_size":
        return size(m.get("where") or [])
    if what == "size_ratio":
        a, b = size(m.get("where") or []), size(m.get("to") or [])
        return a / b if a and b else None
    if what == "size_at":
        got = mesh.at_points([m.get("point")])
        return _held_to(line, {**got[0], "mm": got[0].get("size_mm")}) if got else None
    if what == "spread":
        vals = [mesh.size_of(r) for r in m.get("where") or ["all"]]
        p10 = min((v["p10"] for v in vals if v.get("count")), default=None)
        p90 = max((v["p90"] for v in vals if v.get("count")), default=None)
        return p90 / p10 if p10 and p90 else None
    if what == "element_count":
        return mesh.facts.get("elements")
    if what == "layer_count":
        layers = mesh.facts.get("layers") or {}
        got = [layers.get(str(r)) for r in m.get("where") or ["all"]]
        # (a face nobody counted is not measured: the whole wall's number is not its own)
        return None if None in got else min(got)
    if what == "layer_coverage":
        cover = mesh.facts.get("layer_cover") or {}
        where = [str(r) for r in m.get("where") or ["all"]]
        if any(r == "all" or r in (mesh.facts.get("parts") or {}) for r in where):
            # (the whole wall, as the layer census measured it: live fan, 22 Dec: "layers cover most of the wall" read not
            # measured over a wall measured at 100%)
            none = ((mesh.facts.get("cfd") or {}).get("layer_shares") or {}).get("none_pct")
            return round(100.0 - float(none), 2) if none is not None else None
        got = [cover.get(r) for r in where]
        got = [g for g in got if g is not None]
        return min(got) if got else None
    if what == "min_quality":
        quality = mesh.facts.get("quality") or {}
        if m.get("kind"):
            return (quality.get("min_by_kind") or {}).get(str(m["kind"]))
        return quality.get("min")
    if what == "inverted":
        return (mesh.facts.get("quality") or {}).get("inverted")
    if what in ("max_non_ortho", "max_skewness"):
        return (mesh.facts.get("quality") or {}).get(what)
    if what in ("max_aspect", "max_jacobian_ratio", "min_dihedral", "max_dihedral"):
        # the solvers' own shape measures on the tetrahedra (gmsh_facts.shape_measures); a flow mesh's longest cell is checkMesh's
        got = (mesh.facts.get("shape") or {}).get(what)
        return (mesh.facts.get("quality") or {}).get("max_aspect_ratio") if got is None and what == "max_aspect" else got
    if what == "through_wall":
        # about how many elements lie through each thin wall: the thinnest count over the faces named (or all)
        walls = mesh.facts.get("through_wall") or {}
        got = [walls[str(r)] for r in m.get("where") or walls if str(r) in walls]
        return min(got) if got else None
    if what == "kind_share":
        kinds = mesh.facts.get("kinds") or {}
        total = sum(kinds.values()) or 1
        kind, order = kind_asked(m.get("kind"))
        if order is not None and mesh.facts.get("order") is not None and int(mesh.facts["order"]) != order:
            return 0.0             # (quadratic tets asked of a linear mesh: none of its elements are those)
        return round(100.0 * kinds.get(kind, 0) / total, 2)
    if what in ("first_layer", "layer_stack"):
        row = (mesh.facts.get("wall_layers") or {}).get("first_layer_mm" if what == "first_layer" else "whole_stack_mm") or {}
        return row.get("built")
    if what == "layer_growth":
        return layer_growth(mesh.facts)
    if what == "element_order":
        # 1 linear (tet4), 2 quadratic (tet10): the order the mesh was built at
        order = mesh.facts.get("order")
        return int(order) if order is not None else None
    if what == "engine":
        return engine
    if what == "growth":
        # how fast the size changes between neighbours (elements sharing a face): a messy transition reads here
        g = mesh.facts.get("growth") or {}
        return g.get("p99" if m.get("stat") == "p99" else "max")
    if what == "volume_off":
        # how far the mesh's volume is off the CAD part's, either way: a thin section or an edge not followed
        off = (mesh.facts.get("volume") or {}).get("off_pct")
        return abs(float(off)) if off is not None else None
    if what == "shape_faults":
        # places where the mesh is not the CAD's shape by more than its elements' size explains (engineer/cad_gap)
        got = mesh.facts.get("shape_faults")
        return len(got) if got is not None else None
    if what == "gap_to_cad":
        # how far the boundary sits off the CAD surface, mm (engineer/cad_gap): the largest, or 95% of its area within
        gap = mesh.facts.get("gap_to_cad") or {}
        return gap.get("p95_mm" if m.get("stat") == "p95" else "max_mm")
    return None


def layer_growth(facts: dict[str, Any]) -> float | None:
    """The one growth that takes the first layer to the whole stack over the layers there are, each as built; None with no layers."""
    row = facts.get("wall_layers") or {}
    first, stack = ((row.get(k) or {}).get("built") for k in ("first_layer_mm", "whole_stack_mm"))
    n = (facts.get("layers") or {}).get("all")
    if not first or not stack or not n or int(n) < 2 or float(stack) <= float(first):
        return None
    n, times = int(n), float(stack) / float(first)
    lo, hi = 0.0, times                           # (the stack over the first layer is 1 + g + ... + g^(n-1): it only rises with g)
    for _ in range(80):
        g = (lo + hi) / 2.0
        lo, hi = (g, hi) if sum(g ** k for k in range(n)) < times else (lo, g)
    return round((lo + hi) / 2.0, 4)


#: what a measure's number is in
_UNITS = {**dict.fromkeys(("element_size", "size_at", "gap_to_cad", "first_layer", "layer_stack"), " mm"),
          **dict.fromkeys(("layer_coverage", "kind_share", "volume_off"), "%"),
          **dict.fromkeys(("max_non_ortho", "min_dihedral", "max_dihedral"), " degrees")}


def number_words(line: dict[str, Any], v: Any, two: str = "") -> str:
    """A line's number as it is said: its figures and its unit ("1.57 mm"); `two`: its two, where its place has two (measured_two);
    "not measured" when nothing measured it."""
    if two and v is not None:
        return two
    if v is None:
        return "not measured"
    if isinstance(v, bool) or not isinstance(v, int | float):
        return str(v)
    text = f"{v:,}" if isinstance(v, int) else f"{v:,.0f}" if abs(v) >= 1000 else f"{v:.3g}"
    return text + _UNITS.get(str((line.get("measure") or {}).get("what")), "")


def bar_words(line: dict[str, Any]) -> str:
    """What a line asked for, as it is said: "about 6.25 mm", "at most 70 degrees", "5"; "" for one judged by eye."""
    for key, word in (("target", "about "), ("at_most", "at most "), ("at_least", "at least "), ("equals", "")):
        if line.get(key) is not None:
            return word + number_words(line, line[key])
    return ""


def gap_tolerance(lines: list[dict[str, Any]]) -> tuple[float, str] | None:
    """The gap to the CAD a checklist line allows (mm, its id), when one holds the gap's largest to a bar: its
    at_most, or target plus its tolerance. The user's own tolerance is then the bar for the gap's bad spots, never
    the share of the element size (engineer/cad_gap)."""
    for ln in lines or []:
        m = ln.get("measure") or {}
        if m.get("what") != "gap_to_cad" or m.get("stat") == "p95":
            continue
        try:
            if ln.get("at_most") is not None:
                return float(ln["at_most"]), str(ln.get("id"))
            if ln.get("target") is not None:
                t = float(ln["target"])
                tol = float(ln.get("tolerance_abs") if ln.get("tolerance_abs") is not None
                            else t * float(ln.get("tolerance_pct") or 0.0) / 100.0)
                return t + tol, str(ln.get("id"))
        except (TypeError, ValueError):
            continue
    return None


def within(line: dict[str, Any], value: Any) -> bool | None:
    """Is the measured number inside the line's bar? None when there is no number to judge, or the number is no judge (own_bar)."""
    if (line.get("measure") or {}).get("what") == "by_eye" or value is None or own_bar(line):
        return None
    if line.get("equals") is not None:
        # a count measured as 5.0 meets "equals 5": numbers are compared as numbers, a word (an engine) as a word
        try:
            return abs(float(value) - float(line["equals"])) <= 1e-9 * max(1.0, abs(float(line["equals"])))
        except (TypeError, ValueError):
            return str(value) == str(line["equals"])
    v = float(value)
    if line.get("at_most") is not None:
        return v <= float(line["at_most"])
    if line.get("at_least") is not None:
        return v >= float(line["at_least"])
    t = float(line["target"])
    tol = abs(t) * float(line["tolerance_pct"]) / 100.0 if line.get("tolerance_pct") is not None \
        else float(line.get("tolerance_abs") or 0.0)
    if own_target(line) and (line.get("measure") or {}).get("what") in _SIZES:
        return v <= t + tol
    return abs(v - t) <= tol


def miss(line: dict[str, Any], value: Any) -> float:
    """How far outside its bar a line is, as a share (0 = inside). A line with no number counts 0 here; the checker's
    verdict carries it."""
    ok = within(line, value)
    if ok is None or ok:
        return 0.0
    if line.get("equals") is not None:
        return 1.0
    v = float(value)
    for key, worse in (("at_most", v - float(line.get("at_most") or 0)), ("at_least", float(line.get("at_least") or 0) - v)):
        if line.get(key) is not None:
            return max(0.0, worse) / max(abs(float(line[key])), 1e-12)
    t = float(line["target"])
    tol = abs(t) * float(line["tolerance_pct"]) / 100.0 if line.get("tolerance_pct") is not None \
        else float(line.get("tolerance_abs") or 0.0)
    return max(0.0, abs(v - t) - tol) / max(abs(t), 1e-12)


def scores(lines: list[dict[str, Any]], measured: dict[str, Any], verdicts: dict[str, bool] | None) -> dict[str, float]:
    """Per line: how far off (0 = met). A checker fail on a line with no number counts as 1."""
    out = {}
    for ln in lines:
        lid = ln["id"]
        out[lid] = miss(ln, measured.get(lid))
        if verdicts and verdicts.get(lid) is False and out[lid] == 0.0 and within(ln, measured.get(lid)) is None:
            out[lid] = 1.0
    return out


def nearer_the_ask(lines: list[dict[str, Any]], new: dict[str, Any], best: dict[str, Any],
                   margin: float = 0.02) -> bool:
    """Between two builds that both meet every line: is the new one nearer what the user ASKED (the summed share
    each asked line with a target is off its target, by more than `margin`)? Live run 3, 15 Dec: the approved plan
    was 2x coarser; the first build came out 1.5x, inside a wide bar; the rebuild made for the plan came out 2x - and
    the first stayed "best" because neither failed a line, so the user got the mesh that broke the plan."""
    def off(measured: dict[str, Any]) -> float | None:
        total, n = 0.0, 0
        for ln in lines:
            if ln.get("kind") != "asked" or ln.get("target") is None:
                continue
            v = measured.get(ln["id"])
            if not isinstance(v, (int, float)):
                return None
            total += abs(float(v) - float(ln["target"])) / max(abs(float(ln["target"])), 1e-12)
            n += 1
        return total if n else None
    a, b = off(new), off(best)
    return a is not None and b is not None and a < b - margin


def better(new: dict[str, float], best: dict[str, float], eps: float = 0.02) -> bool:
    """The rebuild replaces the best mesh only if it is better on a line the best one failed and no worse anywhere."""
    failed = [k for k, v in best.items() if v > 0]
    gains = any(new.get(k, 0.0) < best[k] - 1e-9 for k in failed)
    worse = any(new.get(k, 0.0) > best.get(k, 0.0) + eps for k in new)
    return gains and not worse
