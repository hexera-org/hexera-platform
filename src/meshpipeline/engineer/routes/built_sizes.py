# Responsibility: What a flow build made of the sizes and layers asked, as Opus reads it: the wall's cells and the rule that set each finer place, the first layer and the whole stack as measured, each beside what was asked and with the face it is on.
# Boundaries: reads the build's own records (the wall stage's, the layer census in mesh_quality.json); it measures and changes nothing.
# Collaborates with: engines/bodyfit/size_rules.py (the rules read off the wall), engines/layer_census.py (the heights), engineer/routes/hexcore.py, hexcore_internal.py and foam_cfd.py (their facts and rows), engineer/session.py (the build's answer).
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

#: what a rule that sets finer cells is, in words, and what lets its cells go ("" where only another size there does)
RULES = {
    "sharp_edges": ("the finer cells at its sharp edges", "set_automatic_refinement off for sharp_edges"),
    "thin_edges": ("its thin edges, two cells across them", "set_automatic_refinement off for thin"),
    "curvature": ("the cells round its curves", "fewer points per circle, or set_automatic_refinement off for curvature"),
    "short_edges": ("its own edges shorter than the wall cell", "those faces meshed as one"),
    "passages": ("the cells across a narrow passage", ""),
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


def _by_words(by: list[dict[str, Any]]) -> str:
    said = []
    for b in by:
        what = str(b.get("what") or "none")
        rule, lets = RULES.get(what) or (f"the size {what.partition(':')[2]} asked beside it", "a coarser size there")
        least = f", {b['least_mm']:.3g} mm at the finest" if b["least_mm"] < 0.95 * b["built_mm"] else ""
        said.append(f"{b['built_mm']:.3g} mm on {b['area_pct']:g}% of it{least}"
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
    (mesh_facts.size_where_asked), so a row and a line never say two sizes for one ask (live fan, 22 Dec: 1.57 mm)."""
    if arrays is None or not size.get("asked_mm"):
        return size
    from meshpipeline.engineer.asked_places import words
    from meshpipeline.engineer.mesh_facts import MeshFacts
    got = MeshFacts({**facts, "cfd": facts.get("cfd") or {}}, arrays).size_where_asked(["all"], float(size["asked_mm"]))
    return size if got is None else {**size, "built_mm": round(got["mm"], 4), "everywhere_mm": round(got["mm_everywhere"], 4),
                                     **({"measured": said} if (said := words(got)) else {})}


def wall_words(got: dict[str, Any]) -> str:
    said, by = f" - built {got['built_mm']:.3g} mm in the middle" + (f" ({got['measured']})" if got.get("measured") else ""), _told(got)
    return said + (f"; finer than asked on {got['finer_pct']:g}% of the wall: {_by_words(by)}" if by else "")


def size_words(m: dict[str, Any]) -> str:
    """One asked place's built size (a row of the wall stage's marks) against its ask, with the rule that kept it finer."""
    from meshpipeline.engines.bodyfit.size_rules import SIZE_TOLERANCE
    try:
        got, want = float(m["built_mm"]), float(m["target_mm"])
    except (KeyError, TypeError, ValueError):
        return ""
    if want <= 0 or abs(got - want) <= SIZE_TOLERANCE * want:
        return f" (built {got:.3g} mm)"
    if got > want:
        return f" - built {got:.3g} mm there, coarser than the {want:g} mm asked"
    by = m.get("finer_by") or []
    return f" - built {got:.3g} mm there, finer than asked: " + (_by_words(by) if by else RULES["none"][0])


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
    by = [{"why": SHORT.get(str(b.get("why")), "its room"), "wall_pct": round(100.0 * float(b["wall_share"]), 1),
           "built_mm": b["first_mm"], "least_mm": b["least_mm"], "at_mm": b["at_mm"]} for b in got.get("by") or []]
    for b, f in zip(by, _named([b["at_mm"] for b in by], scene_npz), strict=True):
        b.update({"on": f} if f else {})
    return {"wall_pct": round(100.0 * float(got.get("wall_share") or 0.0), 1), "by": by,
            **({"lets_it_stand": SHORT_LETS} if by else {})}


def slower_growth(case: Path, q: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any] | None:
    """Where the layers grow more slowly than asked, so the last is no taller than the first cell outside: {wall_pct,
    why}. The first layer and the count are the ones asked there. None where they grow as asked."""
    rec = _builder(case, q)
    nodes, low = int(rec.get("nodes_on_the_wall") or 0), int(rec.get("nodes_lowered_flat_top") or 0)
    if not nodes or 100.0 * low / nodes < 1.0:
        return None
    n, g, first = int(plan.get("layers") or 0), float(plan.get("layer_growth") or 1.0), float(plan.get("first_m") or 0.0)
    last = f" ({first * 1e3 * g ** (n - 1):.3g} mm)" if n > 0 and first > 0 and not plan.get("layer_groups") else ""
    return {"wall_pct": round(100.0 * low / nodes, 1),
            "why": f"the last layer{last} would stand taller than the first cell outside it on the wall's smaller cells"}


def layers(q: dict[str, Any], plan: dict[str, Any], scene_npz: Path | None) -> dict[str, Any] | None:
    """The first layer and the whole stack as measured on the built wall (layer_census), beside the plan's. None when the
    census measured none."""
    mid = q.get("layer_first_layer_m")
    if not isinstance(mid, (int, float)):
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
        out[key] = row
    for key, src in (("wall_with_every_layer_pct", "layer_area_full_pct"), ("wall_with_a_layer_pct", "layer_area_any_pct")):
        if q.get(src) is not None:
            out[key] = q[src]
    return out


def layer_words(got: dict[str, Any]) -> str:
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
    slow, thin = got.get("slower_growth"), got.get("thinner_first") or {}
    low = (f"; the layers grow more slowly on {slow['wall_pct']:g}% of the wall, because {slow['why']}" if slow else "")
    if thin.get("by"):
        low += (f"; the first layer is thinner than asked on {thin['wall_pct']:g}% of the wall: " + "; ".join(
            f"{b['wall_pct']:g}% because {b['why']}, {b['built_mm']:.3g} mm in the middle and {b['least_mm']:.3g} at the "
            f"thinnest" + (f" ({b['on']})" if b.get("on") else "") for b in thin["by"]) + f" ({thin['lets_it_stand']} lets it stand)")
    return " - built, measured: " + "; ".join(said) + low if said else ""


def onto(facts: dict[str, Any], applied: list[dict[str, Any]], *, case: Path, q: dict[str, Any], plan: dict[str, Any],
         controls: list[dict[str, Any]], scene_npz: Path | None, arrays: dict[str, Any] | None = None) -> None:
    """What was built onto the facts (wall_layers, wall_sizes) and onto the rows of the commands that asked for it.
    `arrays`: the mesh's own, which the wall's rules go with."""
    by_id = {r.get("id"): r for r in applied if r.get("done")}
    lay, size = layers(q, plan, scene_npz), wall_sizes(case, scene_npz)
    if arrays is not None:
        rules_onto(facts, arrays, case)
        size = _where_asked(size, facts, arrays) if size else size
    if lay:
        if thin := thinner_first(case, q, scene_npz):
            lay["thinner_first"] = thin
        if slow := slower_growth(case, q, plan):
            lay["slower_growth"] = slow
        facts["wall_layers"] = lay
        for r in by_id.values():
            if r.get("op") == "layers" and not plan.get("layer_groups") and "built, measured" not in str(r.get("note")):
                r["note"] = str(r.get("note") or "") + layer_words(lay)
    if size:
        facts["wall_sizes"] = size
        near = [c for c in controls if c.get("op") in ("size", "graded_size", "count_target")
                and (c.get("op") == "count_target" or "all" in [str(w) for w in c.get("where") or c.get("from") or []])]
        row = by_id.get(near[-1].get("id")) if near else None
        if row is not None and " in the middle" not in str(row.get("note")):
            row["note"] = str(row.get("note") or "") + wall_words(size)


def count_told(applied: list[dict[str, Any]], controls: list[dict[str, Any]], built: Any, *, flow: bool) -> None:
    """THE COUNT ASKED AGAINST THE COUNT BUILT, onto its row, whichever mesher built it (engineer/session calls it on every
    build): asked and built, and done only inside the platform's one count rule (engines/count_aim.met). A mesher says its
    row done when it has written its case, and a case may not reach the count. Its own words on the count follow."""
    from meshpipeline.engines import count_aim as CA
    c = next((c for c in reversed(controls) if c.get("op") == "count_target" and c.get("elements")), None)
    row = next((r for r in reversed(applied) if c is not None and r.get("op") == "count_target"
                and r.get("id") == c.get("id")), None)
    if c is None or row is None or not row.get("done") or not built:
        return
    asked, n, what = int(float(c["elements"])), int(built), "cells" if flow else "elements"
    met = CA.met(n, asked, CA.quote_of(c))
    moves = "" if met else f"a {'finer' if n < asked else 'coarser'} size on the whole {'wall' if flow else 'part'} moves it"
    row.update(done=met, asked={what: asked}, built={what: n},
               note="; ".join(w for w in (CA.said(asked, n, what), moves, str(row.get("note") or "")) if w))


def same_words(again: dict[str, Any], case: Path, scene_npz: Path | None) -> str:
    """A rebuild stopped at its wall because it came out as an earlier build's, with the rules that do set the sizes."""
    was = again.get("build")
    got = wall_sizes(case, scene_npz) or {}
    return (SAME + f"the wall came out as {was}'s ({again.get('triangles'):,} triangles against "
            f"{again.get('triangles_before'):,}, no face's cells moved) and nothing else asked differs, so the mesh would be "
            f"{was}'s. What you changed sets no size here"
            + (f"; the cells finer than the {got['asked_mm']:g} mm wall cell are: {_by_words(by)}" if (by := _told(got)) else
               f"; the wall's cells are the {got['asked_mm']:g} mm asked" if got.get("asked_mm") else "")
            + f". Change what sets the size you want moved, or go on with {was}")


__all__ = ["RULES", "SAME", "count_told", "layer_words", "layers", "onto", "rules_onto", "same_words", "size_words", "wall_sizes", "wall_words"]
