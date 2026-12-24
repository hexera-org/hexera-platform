# Responsibility: What a flow build made of the sizes and layers asked, as Opus reads it: the wall's cells and the rule that set each finer place, the first layer and the whole stack as measured, each beside what was asked and with the face it is on.
# Boundaries: reads the build's own records (the wall stage's, the layer census in mesh_quality.json); it measures and changes nothing.
# Collaborates with: engines/bodyfit/size_rules.py (the rules read off the wall), engines/layer_census.py (the heights), engineer/routes/hexcore.py, hexcore_internal.py and foam_cfd.py (their facts and rows), engineer/session.py (the build's answer).
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from meshpipeline.engines import count_aim as CA

#: what a rule that sets finer cells is, in words, and what lets its cells go ("" where only another size there does)
RULES = {
    "sharp_edges": ("the finer cells at its sharp edges", "set_automatic_refinement off for sharp_edges"),
    "thin_edges": ("its thin edges, two cells across them", "set_automatic_refinement off for thin"),
    "curvature": ("the cells round its curves", "fewer points per circle, or set_automatic_refinement off for curvature"),
    "short_edges": ("its own edges shorter than the wall cell", "those faces meshed as one"),
    "passages": ("the cells across a narrow passage", ""),
    "whole_cells": ("the whole cells an edge sized by name takes", ""),
    "wall": ("the wall cell", "a coarser wall size"),
    "none": ("no rule was found for it", ""),
}
#: why the first layer is thinner than asked at a place (prism_layers.SHORT_WHY), in words
SHORT = {
    "corner": "the wall turns inward too sharply for the stack",
    "facing": "the wall facing it is too near",
    "beside": "the stack comes down towards a place beside it with less room",
    "top": "the layer tops would crowd or stretch round a corner",
    "lean": "its cells would lean too far",
    "cross": "the layer tops would run into each other",
    "bare": "the stack comes down to a place with no layers",
}
#: what gives the first layer its room at such a place
SHORT_LETS = "fewer layers or a slower growth there, or finer wall cells round it"
#: the same rules where a face or edge was sized by name: they size what is beside it, and grow into it from there
BESIDE = {
    "sharp_edges": "the finer cells at the sharp edges beside it",
    "thin_edges": "the thin edges beside it, two cells across them",
    "curvature": "the cells round the curves beside it",
    "passages": "the cells across the narrow passage beside it",
    "whole_cells": "its own edges take whole cells, and that many of the size asked do not fit",
}
#: a size under this share of the ask is one a reader sees as another size: what holds it there is said
SEEN = 0.95
#: told to whoever plans a flow mesh
BY_NAME = ("a face or edge sized by name is built at that size, finer or coarser than every rule here (round its curve, at its sharp "
           "or thin edges, across a passage), and it grows back to the wall's cells round it. Where the user's own size is coarser "
           "than a rule, build it as asked and say once, in a few words, what it costs (about how many cells are left round the hole)")
#: and which of its cells a size is for
WALL_OR_FLUID = ("a size said for a pipe, a branch or a zone with no more words is for its wall and for the fluid in it: one region over "
                 "that piece (a cylinder along a straight pipe, several along a bend) sizes both, and the checklist line names the same "
                 "region, where both are measured. Only the user's own words split them. 'On the wall' or a face they picked: the faces "
                 "alone, and the cells inside grow from them, larger. 'In the fluid' or 'in the core': the region, with the faces at "
                 "their own size beside it")
#: a build not made again because its mesh would be an earlier one's
SAME = "not built again: "


def _named(at: list[list[float]], scene_npz: Path | None) -> list[str]:
    if scene_npz is None or not at:
        return ["" for _ in at]
    try:
        import numpy as np

        from meshpipeline.engineer.routes.hexcore_spot import _faces_at
        return [f for f, _d in _faces_at(np.asarray(at, float), scene_npz)]
    except Exception:  # noqa: BLE001 - the place is said without its face
        return ["" for _ in at]


def _rule_words(what: str, *, named: bool = False) -> tuple[str, str]:
    """A rule that sets cells, and what lets them go; `named`: on a face or edge sized by name."""
    rule, lets = RULES.get(what) or (f"the size {what.partition(':')[2]} asked beside it", "a coarser size there")
    if named and what in BESIDE:
        rule, lets = BESIDE[what], "" if what == "whole_cells" else (f"{lets}, or " if lets else "") + "a size on the faces beside it"
    return rule, lets


def _by_words(by: list[dict[str, Any]], *, named: bool = False) -> str:
    said = []
    for b in by:
        rule, lets = _rule_words(str(b.get("what") or "none"), named=named)
        least = f", {CA.mm(b['least_mm'])} mm at the finest" if b["least_mm"] < 0.95 * b["built_mm"] else ""
        said.append(f"{CA.mm(b['built_mm'])} mm on {b['area_pct']:g}% of it{least}"
                    + (f" ({b['on']})" if b.get("on") else "") + f": {rule}" + (f" ({lets} lets them go)" if lets else ""))
    return "; ".join(said)


def wall_sizes(case: Path, scene_npz: Path | None) -> dict[str, Any] | None:
    """The wall's cells as built and where a rule made them finer than the wall cell, each place on its face."""
    for name in ("bodyfit_surface.json", "bodyfit_isurface.json"):
        try:
            got = json.loads((case / name).read_text(encoding="utf-8")).get("sizes")
        except (OSError, ValueError):
            continue
        if isinstance(got, dict):
            by = [dict(b) for b in got.get("by") or []]
            for b, f in zip(by, _named([b["at_mm"] for b in by], scene_npz), strict=True):
                b.update({"on": f} if f else {})
            return {**got, "by": by}
    return None


def _told(got: dict[str, Any]) -> list[dict[str, Any]]:
    """The finer places worth words: every one a rule made, and a place without a rule only where it is a real share of the
    wall (gmsh's own spread leaves a few such cells on any wall; the figures keep them)."""
    return [b for b in got.get("by") or [] if b.get("what") != "none" or b["area_pct"] >= 1.0]


def rules_onto(facts: dict[str, Any], arrays: dict[str, Any], case: Path) -> None:
    """The size each place of the wall was wanted at and the rule that wanted it (size_rules.KEPT), as the mesh's facts keep
    them: what a size asked of the wall is measured without (engineer/asked_places)."""
    import numpy as np

    from meshpipeline.engines.bodyfit.size_rules import KEPT
    try:
        with np.load(case / KEPT) as got:
            names = [str(n) for n in got["names"]]
            arrays.update(RC=got["C"], RW=got["want"], RI=got["rule"])
    except (OSError, ValueError, KeyError):
        return
    facts["wall_rules"] = ["" if n in ("wall", "none") else RULES[n][0] if n in RULES else
                           f"the size {n.partition(':')[2]} asked beside it" for n in names]


def _where_asked(size: dict[str, Any], facts: dict[str, Any], arrays: dict[str, Any] | None) -> dict[str, Any]:
    """The wall's built size measured where it was asked, by area - the one number the checklist's line reads too
    (mesh_facts.size_where_asked), so a row and a line never say two sizes for one ask."""
    if arrays is None or not size.get("asked_mm"):
        return size
    from meshpipeline.engineer.asked_places import words
    from meshpipeline.engineer.mesh_facts import MeshFacts
    got = MeshFacts({**facts, "cfd": facts.get("cfd") or {}}, arrays).size_where_asked(["all"], float(size["asked_mm"]))
    return size if got is None else {**size, "built_mm": round(got["mm"], 4), "everywhere_mm": round(got["mm_everywhere"], 4),
                                     **({"measured": said} if (said := words(got)) else {})}


def wall_words(got: dict[str, Any]) -> str:
    said, by = f" - built {CA.mm(got['built_mm'])} mm in the middle" + (f" ({got['measured']})" if got.get("measured") else ""), _told(got)
    return said + (f"; finer than asked on {got['finer_pct']:g}% of the wall: {_by_words(by)}" if by else "")


def size_words(m: dict[str, Any]) -> str:
    """One asked place's built size (a row of the wall stage's marks) against its ask, with the rule that kept it finer."""
    from meshpipeline.engines.bodyfit.size_rules import SIZE_TOLERANCE
    try:
        got, want = float(m["built_mm"]), float(m["target_mm"])
    except (KeyError, TypeError, ValueError):
        return ""
    if want <= 0 or abs(got - want) <= SIZE_TOLERANCE * want:
        # (a size a little under the ask: what holds it there, so that whoever asked can hear it - 5 mm on a 6 mm hole is 4.0)
        why = _rule_words(str(m.get("held_by") or ""), named=True)[0] if 0 < got < SEEN * want and m.get("held_by") else ""
        return f" (built {CA.mm(got)} mm{': ' + why if why else ''})"
    if got > want:
        return f" - built {CA.mm(got)} mm there, coarser than the {CA.mm(want)} mm asked"
    by = m.get("finer_by") or []
    return f" - built {CA.mm(got)} mm there, finer than asked: " + (_by_words(by, named=True) if by else RULES["none"][0])


def over_the_rule(faces: list[str], scene: dict[str, Any], mm: float, points: int) -> str:
    """A SIZE THE USER ASKED IS THE ONE BUILT, also where our own cells round a curve would be finer: which faces, what the rule
    would have taken, and what the size asked leaves round them; "" where the rule asks nothing finer."""
    radius = {str(f.get("id")): float(f["radius_mm"]) for f in scene.get("faces") or []
              if f.get("radius_mm") and str(f.get("kind")) != "Plane"} if points > 0 else {}
    of: dict[float, list[str]] = {}
    for f in faces:
        if f in radius and 2.0 * math.pi * radius[f] / points < mm:
            of.setdefault(round(radius[f], 3), []).append(f)
    return "".join(f"; {', '.join(fs[:12])}{' …' if len(fs) > 12 else ''} as asked, over the hex core's own "
                   f"{CA.mm(2.0 * math.pi * r / points)} mm: about {max(2.0 * math.pi * r / mm, 3.0):.0f} cells round a full circle, not {points}"
                   for r, fs in sorted(of.items()))


def _builder(case: Path, q: dict[str, Any]) -> dict[str, Any]:
    try:
        rec = json.loads((case / f"bodyfit_{(q.get('bodyfit') or {}).get('route')}.json").read_text(encoding="utf-8"))
        return rec if isinstance(rec, dict) else {}
    except (OSError, ValueError):
        return {}


def thinner_first(case: Path, q: dict[str, Any], scene_npz: Path | None) -> dict[str, Any] | None:
    """Where the first layer is thinner than asked and why, as the column builder recorded it: {wall_pct, by: [{why,
    wall_pct, built_mm, least_mm, at_mm, on}], lets_it_stand}. None where the builder kept no such record."""
    got = _builder(case, q).get("first_short")
    if not isinstance(got, dict):
        return None
    # (a stack that comes down to nothing is the wall with no layer, told as that: cover; under 0.05% there is nothing to tell)
    kept = [b for b in got.get("by") or [] if str(b.get("why")) != "bare" and float(b["wall_share"]) >= 0.0005]
    if not kept and got.get("by"):
        return None
    by = [{"why": SHORT.get(str(b.get("why")), "its room"), "wall_pct": round(100.0 * float(b["wall_share"]), 1),
           "built_mm": b["first_mm"], "least_mm": b["least_mm"], "at_mm": b["at_mm"]} for b in kept]
    for b, f in zip(by, _named([b["at_mm"] for b in by], scene_npz), strict=True):
        b.update({"on": f} if f else {})
    whole = sum(float(b["wall_share"]) for b in kept) if kept else float(got.get("wall_share") or 0.0)
    return {"wall_pct": round(100.0 * whole, 1), "by": by,
            **({"lets_it_stand": SHORT_LETS} if by else {})}


def slower_growth(case: Path, q: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any] | None:
    """Where the layers grow more slowly than asked, so the last is no taller than the first cell outside: {wall_pct, growth_there,
    why, as_asked_there, building_again}. The mesher does it by itself: a part was once built a second time only to
    set the slower growth by hand. None where they grow as asked."""
    built = _builder(case, q)
    low = 100.0 * float(built.get("wall_share_lowered_flat_top") or 0.0)
    if low < 1.0:
        return None
    n, g, first = int(plan.get("layers") or 0), float(plan.get("layer_growth") or 1.0), float(plan.get("first_m") or 0.0)
    last = f" ({first * 1e3 * g ** (n - 1):.3g} mm)" if n > 0 and first > 0 and not plan.get("layer_groups") else ""
    there = _growth_to(float(built.get("lowered_flat_top_to") or 0.0), n, g) if not plan.get("layer_groups") else None
    return {"wall_pct": round(low, 1), **({"growth_there": there, "growth_asked": g} if there else {}),
            "why": f"the last layer{last} would stand taller than the first cell outside it on the wall's smaller cells",
            "as_asked_there": "the first layer's height and the number of layers",
            "building_again": "the mesher has done this itself: setting a slower growth by hand gains nothing and is no reason to build "
                              "again (a thinner first layer, fewer layers or larger wall cells let the growth asked stand)"}


def _growth_to(share: float, n: int, g: float) -> float | None:
    """The growth of n layers that stand this share of their height at growth `g`, the first one kept."""
    if n < 2 or g <= 1.0 or not 0.0 < share < 1.0:
        return None
    from meshpipeline.engines.bodyfit.plan import stack_height
    want, lo, hi = share * stack_height(1.0, g, n), 1.0, g
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        lo, hi = (mid, hi) if stack_height(1.0, mid, n) < want else (lo, mid)
    return round(hi, 3)


def _cover(wall: dict[str, Any], scene_npz: Path | None) -> dict[str, Any]:
    """A wall's three shares (they add up to all of it) and the places with fewer layers or none, the largest first."""
    out: dict[str, Any] = {f"wall_with_{k}_pct": wall[f] for k, f in (("every_layer", "every_pct"), ("fewer_layers", "fewer_pct"),
                                                                     ("no_layer", "none_pct"))}
    if wall["runs_out_pct"]:
        out["no_layer_where_a_stack_runs_out_pct"] = wall["runs_out_pct"]         # (part of the share with no layer)
    for key, src in (("fewer_layers_at", "fewer_at"), ("no_layer_at", "none_at")):
        at = [[round(float(v) * 1e3, 3) for v in p["at_m"]] for p in wall.get(src) or []]
        if at:
            out[key] = [{"at_mm": a, "wall_pct": p["wall_pct"], **({"layers": p["layers"]} if src == "fewer_at" else {}),
                         **({"on": f} if f else {})}
                        for a, p, f in zip(at, wall[src], _named(at, scene_npz), strict=True)]
    return out


def cover(q: dict[str, Any], own: str, scene_npz: Path | None) -> dict[str, Any]:
    """THE WALL BY THE LAYERS THAT STAND ON IT (engines/layer_walls), and every other wall in the mesh the same way under
    `other_walls` - the ground the part stands on. {} where nothing was counted. `own`: the part's wall patch."""
    from meshpipeline.engines import layer_walls as LW
    walls = q.get(LW.KEY) or {}
    mine = q.get("layer_group_walls") or walls.get(own) or {}
    out = _cover(mine, scene_npz) if mine else {}
    if out and q.get("layer_group_walls"):
        out = {"shares_of": "the faces that were given layers", **out}
    rest = {n: {k: v for k, v in _cover(w, None).items() if not k.endswith("_at")} for n, w in walls.items() if n != own}
    return {**out, **({"other_walls": rest} if rest else {})}


def cover_words(got: dict[str, Any], asked: int = 0) -> str:
    if got.get("wall_with_every_layer_pct") is None:
        return ""
    where = lambda rows: ", ".join((f"{r['on']} " if r.get("on") else "")          # noqa: E731
                                   + "near ({:g}, {:g}, {:g}) mm".format(*r["at_mm"]) for r in rows or [])
    every = f"{'all ' + str(asked) if asked else 'every one of the'} layers"
    said = [f"{every} on {got['wall_with_every_layer_pct']:g}% of the wall"]
    for key, places, what in (("wall_with_fewer_layers_pct", "fewer_layers_at", "fewer"), ("wall_with_no_layer_pct", "no_layer_at", "none")):
        if got.get(key):
            at = where(got.get(places))
            said.append(f"{what} on {got[key]:g}%" + (f" ({at})" if at else ""))
    if out := got.get("no_layer_where_a_stack_runs_out_pct"):
        said[-1] += f", on {out:g}% of the wall because the stack beside it runs out to nothing there"
    for name, w in (got.get("other_walls") or {}).items():
        none, all_of = w["wall_with_no_layer_pct"], w["wall_with_every_layer_pct"]
        said.append(f"no layers on the {name}" if none >= 100.0 else
                    f"on the {name} every layer on {all_of:g}%, fewer on {w['wall_with_fewer_layers_pct']:g}% and none on {none:g}%")
    return "; ".join(said)


def built_box(reach_m: dict[str, float], ruler_m: float | None) -> dict[str, Any]:
    """The air's box as the facts hold it: how far it lies from the body on each side, and the body length its margins are kept in."""
    return {"box_reach_mm": {k: float(f"{float(v) * 1e3:.5g}") for k, v in reach_m.items()},
            **({"body_length_mm": float(f"{float(ruler_m) * 1e3:.5g}")} if ruler_m else {})} if reach_m else {}


def by_cad_face(case: Path, q: dict[str, Any], walls: list[str], owner: Any, scene: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The layers each CAD face of the wall got, by its area, from the one count on the mesh (engines/layer_walls.by_face):
    {face: {"layers": their mean, "of": asked, "fewer_pct", "none_pct", "area", "each": {how many: the share of the face that
    has them, %}}}; {} when they were not counted. `owner`: the CAD face of each of the wall's mesh faces, patch after patch
    (routes/hexcore._wall_facts)."""
    import numpy as np

    from meshpipeline.engines import layer_walls as LW
    counted, want = LW.by_face(case, walls), int(q.get("layers_requested") or 0)
    if counted is None or want <= 0 or len(counted[0]) != len(owner):
        return {}
    n, area = np.minimum(counted[0], want), counted[1]
    got = {}
    for f in scene["faces"]:
        k = owner == int(str(f["id"])[1:])
        a = float(area[k].sum())
        if a > 0:
            share = lambda on, k=k, a=a: round(100.0 * float(area[k][on].sum()) / a, 1)      # noqa: E731
            got[f["id"]] = {"layers": round(float((n[k] * area[k]).sum()) / a, 2), "of": want, "area": a,
                            "fewer_pct": share((n[k] > 0) & (n[k] < want)), "none_pct": share(n[k] <= 0),
                            "each": {int(v): share(n[k] == v) for v in np.unique(n[k])}}
    return got


def layers_onto(facts: dict[str, Any], built: float, got: dict[str, dict[str, Any]], scene: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The wall's own number of layers (`built`) into the facts, and each part's and CAD face's own beside it (`got`: by_cad_face,
    handed back). The wall's number is nobody else's: a face that was not counted has none here. (22 Dec: every face of a hex core
    mesh was told the middle of the whole wall, a face with no layers too.)"""
    own = facts["layers"] = {"all": built}
    if len(scene["parts"]) == 1:
        own[scene["parts"][0]["id"]] = built
    for p in scene["parts"]:
        its = [got[f] for f in (facts.get("part_faces") or {}).get(p["id"]) or [] if f in got]
        if its:
            own[p["id"]] = round(sum(g["layers"] * g["area"] for g in its) / sum(g["area"] for g in its), 2)
    if got:
        own.update({f: g["layers"] for f, g in got.items()})
        facts["layer_cover"] = {f: round(100.0 - g["none_pct"], 1) for f, g in got.items()}
        facts["layer_shares"] = {f: g["each"] for f, g in got.items()}
    return got


def layers(q: dict[str, Any], plan: dict[str, Any], scene_npz: Path | None, own: str = "") -> dict[str, Any] | None:
    """The first layer, the growth and the whole stack as measured on the built wall (layer_census), beside the plan's, and
    the wall by the layers that stand on it. None when none were counted."""
    from meshpipeline.engines import layer_walls as LW
    if not q.get(LW.KEY):
        return None
    mm = lambda v: float(f"{float(v) * 1e3:.4g}")      # noqa: E731
    one = not plan.get("layer_groups")                 # (layers on chosen faces: each group's row has its own)
    out: dict[str, Any] = {}
    for key, asked, name in (("first_layer_mm", plan.get("first_m"), "layer_first_layer"),
                             ("whole_stack_mm", (q.get("layer_built") or {}).get("stack_planned_m"), "layer_stack")):
        got = q.get(f"{name}_m")
        if not isinstance(got, (int, float)):
            continue
        row: dict[str, Any] = {"built": mm(got)}
        if one and isinstance(asked, (int, float)) and asked > 0:
            row = {"asked": mm(asked), **row, "built_over_asked": round(float(got) / float(asked), 2)}
        if isinstance(q.get(f"{name}_p10_m"), (int, float)) and isinstance(q.get(f"{name}_p90_m"), (int, float)):
            row["most_of_the_wall"] = [mm(q[f"{name}_p10_m"]), mm(q[f"{name}_p90_m"])]
        if isinstance(q.get(f"{name}_least_m"), (int, float)):
            row["thinnest"] = mm(q[f"{name}_least_m"])
            at = [[round(float(v) * 1e3, 3) for v in q.get(f"{name}_least_at_m") or []]]
            if len(at[0]) == 3:
                on = _named(at, scene_npz)[0]
                row.update(thinnest_at_mm=at[0], **({"thinnest_on": on} if on else {}))
        lower = (q.get("layer_built") or {}).get("stack_lower_pct")
        if name == "layer_stack" and "asked" in row and isinstance(lower, (int, float)):
            row["lower_than_asked_pct"] = float(lower)          # (of the whole wall, a bare one counted)
        out[key] = row
    if one and isinstance(q.get("layer_growth"), (int, float)):
        out["growth"] = round(float(q["layer_growth"]), 3)
    return {**out, **cover(q, own or str(plan.get("wall_name") or "wall"), scene_npz)}


def layer_words(got: dict[str, Any], asked: int = 0) -> str:
    said = []
    for key, what in (("first_layer_mm", "first layer"), ("whole_stack_mm", "whole stack")):
        r = got.get(key)
        if r:
            most = r.get("most_of_the_wall")
            said.append(f"{what} {r['built']:g} mm in the middle of the wall"
                        + (f" where {r['asked']:g} was asked" if r.get("asked") else "")
                        + (f", {most[0]:g} to {most[1]:g} on most of it" if most else "")
                        + (f", {r['thinnest']:g} at the thinnest" + (f" ({r['thinnest_on']})" if r.get("thinnest_on") else "")
                           if r.get("thinnest") is not None else ""))
    if got.get("growth"):
        said.append(f"each layer {got['growth']:g} times the one below")
    if cov := cover_words(got, asked):
        said.append(cov)
    slow, thin = got.get("slower_growth"), got.get("thinner_first") or {}
    low = (f"; the layers grow more slowly on {slow['wall_pct']:g}% of the wall"
           + (f" (about {slow['growth_there']:g} times for the {slow['growth_asked']:g} asked)" if slow.get("growth_there") else "")
           + f", because {slow['why']}; {slow['as_asked_there']} are as asked there, and {slow['building_again']}" if slow else "")
    if thin.get("by"):
        low += (f"; the first layer is thinner than asked on {thin['wall_pct']:g}% of the wall: " + "; ".join(
            f"{b['wall_pct']:g}% because {b['why']}, {b['built_mm']:.3g} mm in the middle and {b['least_mm']:.3g} at the "
            f"thinnest" + (f" ({b['on']})" if b.get("on") else "") for b in thin["by"]) + f" ({thin['lets_it_stand']} lets it stand)")
    return " - built, measured: " + "; ".join(said) + low if said else ""


def _as_asked(row: dict[str, Any], q: dict[str, Any]) -> None:
    """A layers row that carries its ask, brought to the layers on the finished mesh: done only when it is what was asked -
    every layer on the whole wall, and the stack as high (SEEN)."""
    ask, high = row["asked"], q.get("layer_stack_m")
    row["built"] = {"layers": q["layers_mean"], **({"height_mm": float(f"{high * 1e3:.3g}")} if high else {})}
    if q["layer_area_full_pct"] < 100.0 or (ask.get("height_mm") and row["built"].get("height_mm", 0.0) < SEEN * ask["height_mm"]):
        row["done"] = False


def onto(facts: dict[str, Any], applied: list[dict[str, Any]], *, case: Path, q: dict[str, Any], plan: dict[str, Any],
         controls: list[dict[str, Any]], scene_npz: Path | None, arrays: dict[str, Any] | None = None) -> None:
    """What was built onto the facts (wall_layers, wall_sizes) and onto the rows of the commands that asked for it.
    `arrays`: the mesh's own, which the wall's rules go with."""
    by_id = {r.get("id"): r for r in applied if r.get("done")}
    lay, size = layers(q, plan, scene_npz), wall_sizes(case, scene_npz)
    for r in (r for r in applied if r.get("op") == "layers" and r.get("asked") and r.get("done")):
        if lay:
            _as_asked(r, q)
        elif q.get("layer_census_note"):
            r["note"] = f"{r.get('note') or ''} - not counted on the finished mesh: {q['layer_census_note']}"
    if arrays is not None:
        rules_onto(facts, arrays, case)
        size = _where_asked(size, facts, arrays) if size else size
    if lay:
        if thin := thinner_first(case, q, scene_npz):
            lay["thinner_first"] = thin
        if slow := slower_growth(case, q, plan):
            lay["slower_growth"] = slow
        facts["wall_layers"] = lay
        # (a row the mesher built short of its ask too: these words say what is there)
        for r in (r for r in applied if r.get("done") or r.get("built")):
            if r.get("op") == "layers" and not plan.get("layer_groups") and "built, measured" not in str(r.get("note")):
                r["note"] = str(r.get("note") or "") + layer_words(lay, int(plan.get("layers") or 0))
    if size:
        facts["wall_sizes"] = size
        near = [c for c in controls if c.get("op") in ("size", "graded_size", "count_target")
                and (c.get("op") == "count_target" or "all" in [str(w) for w in c.get("where") or c.get("from") or []])]
        row = by_id.get(near[-1].get("id")) if near else None
        if row is not None and " in the middle" not in str(row.get("note")):
            row["note"] = str(row.get("note") or "") + wall_words(size)


def same_words(again: dict[str, Any], case: Path, scene_npz: Path | None) -> str:
    """A rebuild stopped at its wall because it came out as an earlier build's, with the rules that do set the sizes."""
    was = again.get("build")
    got = wall_sizes(case, scene_npz) or {}
    return (SAME + f"the wall came out as {was}'s ({again.get('triangles'):,} triangles against "
            f"{again.get('triangles_before'):,}, no face's cells moved) and nothing else asked differs, so the mesh would be "
            f"{was}'s. What you changed sets no size here"
            + (f"; the cells finer than the {CA.mm(got['asked_mm'])} mm wall cell are: {_by_words(by)}" if (by := _told(got)) else
               f"; the wall's cells are the {CA.mm(got['asked_mm'])} mm asked" if got.get("asked_mm") else "")
            + f". Change what sets the size you want moved, or go on with {was}")


__all__ = ["RULES", "SAME", "layer_words", "layers", "onto", "over_the_rule", "rules_onto", "same_words", "size_words",
           "wall_sizes", "wall_words"]
