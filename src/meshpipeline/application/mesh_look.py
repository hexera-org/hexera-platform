# Responsibility: WHAT THE DELIVERED MESH IS AT A PLACE (CHAT-llm13), as plain data: the place index a viewer payload
#   carries, and one lookup on it as the chat model asks it (look_up_mesh: the faces picked, a point, a kind of place,
#   the worst faces by a measure, or the overview). Text moved out of application/mesh_lookup.py unchanged, which
#   imports it back.
# Boundaries: pure - the viewer payload is handed in; no store, no session, no model.
# Collaborates with: application/mesh_lookup.py (delivered_index, at_plan_step, at_mark), agents/intake/plan_reply.py
#   (the lookup after a study build), rust/mesh-look-rs (the port).
"""The delivered mesh's place index and one lookup on it (moved out of mesh_lookup.py, text unchanged)."""
from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from meshpipeline.application.plan_look import OVERVIEW_N, _label, pick_ids

#: what each part of a lookup means, as the chat is told it (the model reads the numbers with these)
MEANS = {
    "edge_mm": "element edge lengths on that face's surface: [smallest, median, largest] in mm - the median is "
               "the element size there, as the FEA checks measure a face",
    "behind_mm": "edge lengths of the volume elements right behind that face: [smallest, median, largest] in mm",
    "tris": "surface elements on that face", "behind": "volume elements touching that face",
    "quality": "each quality measure over the elements at that face: worst and typical (median), the limit the "
               "result holds it to, low=true when smaller is worse, past_limit = how many elements there are past it "
               "(a CFD wall region: the cell behind each wall face; boundary_limit = checkMesh's own skewness bar on "
               "the boundary, beside the engine's limit inside)",
    "measured_size_mm": "the element size there AS BUILT (the median surface edge, measured on the delivered mesh) - "
                        "the size to say for the place",
    "planned": "what the plan aimed for on that face BEFORE the run and by which rule (planned_size_mm, rule, why) - a "
               "target, not the delivered size; say it as planned only beside the measured size",
    "through_wall": "elements through the wall under that face, the checks' own count (the wall's thickness over the "
                    "median size of the wall's faces together, wall_faces)",
    "per_quarter_turn": "elements per quarter turn round that hole, fillet or notch (radius_mm), the checks' own count "
                        "(a quarter turn of the radius over the measured size); elements_around = a full turn by the "
                        "same rule",
    "rim_edges": "element edges counted round each rim of that hole, fillet or notch on the delivered mesh",
    "walls": "each wall the plan measured: its faces together (the wall lies between them), thickness, measured size, "
             "elements through it (the checks' count), and where",
    "walls_short": "the result's own through-the-wall rows on that face that fell short of their count",
    "bands": "bands of the face where its wall thins towards an edge (edge_with, from_edge_mm): thickness, the "
             "element size there and the elements through it",
    "thin_spots": "thin spots of the wall under that face: where (at_mm), how thick, the element size there and the "
                  "elements through it",
    "next_to": "the faces sharing an edge with it and their median element size in mm",
    "centre_mm": "where the face is (area-weighted middle, mm in the delivered mesh's frame)",
    # STAGE 3: shells and bricks, indexed by smooth region of the drawn surface (engines/place_index_polys)
    "elements": "elements of the drawn surface in that region (quads and trias: plate elements on a shell, hexahedron "
                "faces on a solid of hexahedra)",
    "bricks": "the result's own hexahedron rows for the hexahedra carrying that region's faces: per measure the worst, the "
              "limit and its direction (op), past_limit = hexahedra past it (bricks_measured: how many)",
    "thickness_mm": "the shell's plate thickness on that mid-face (the midsurface's own measure)",
    "matched": "a pick on a shell or hex mesh: the region where the picked face is",
    # STAGE 3b: a CFD mesh's walls, indexed by region (engines/place_index_cfd)
    "face_width_mm": "a CFD wall region: the surface faces' width there (square root of each face's area), "
                     "[smallest, median, largest] in mm - the median is the surface cell size there",
    "first_cell_mm": "a CFD wall region: the height of the wall's first cell, layer or not, [p10, median, p90] in mm "
                     "over its faces (measured on the delivered mesh)",
    "first_layer_mm": "a CFD wall region: the first layer's height where the wall has a layer (area median, mm)",
    "layers": "a CFD wall region: the layers counted on the delivered mesh there - asked (the run's count), mean_found, "
              "the share of the area with all asked (area_with_all_asked) and with any (area_with_any), and "
              "area_by_count {layers: share of the area}",
    "y_plus": "a CFD wall region: y+ at the first cell from the run's own viscous length - the share of the area "
              "resolved / buffer / band / over and the median; there is none when the run recorded no viscous length",
    "wall_faces": "a CFD wall region: the mesh's wall faces in it", "patch": "the wall patch the region is on",
}
#: what a pick the index does not hold is said as
NOT_HELD = "the delivered mesh's place index holds no numbers for this pick"
BUILT_NOTE = ("measured on the delivered mesh at the faces the user picked - these are the numbers for that place; "
              "a number said for it must be one of these")
#: a turn after a run whose message carries no pick and no mark
NO_PLACE = ("no face, body or mark came with this message: nothing on the model was picked with it, so the app does "
            "not know which place words like 'here' or 'this face' mean; a whole-mesh figure is not the number for "
            "a place")


def index_of(viewer: Mapping | None) -> dict | None:
    """The place index a viewer payload carries (application/viewer_payload: inside its `surface`, as the engine's
    viewer hook put it), or None (a run before CHAT-llm13, a shell, a flow mesh, an index that failed)."""
    if not isinstance(viewer, Mapping):
        return None
    surface = viewer.get("surface")
    got = surface.get("place_index") if isinstance(surface, Mapping) else None
    if got is None:
        got = viewer.get("place_index")
    if not (isinstance(got, Mapping) and isinstance(got.get("faces"), Mapping)):
        return None
    out = dict(got)
    # CHAT-N6: the walls the user's typed size held under 2 through (the result's own record, engines/fea_results
    # through_wall.held) - so the wall figures are said as their size held, never as a target missed
    fea = surface.get("fea") if isinstance(surface, Mapping) else None
    tw = fea.get("through_wall") if isinstance(fea, Mapping) else None
    held = tw.get("held") if isinstance(tw, Mapping) else None
    if isinstance(held, Mapping) and held.get("size_mm") and "through_wall_held" not in out:
        out["through_wall_held"] = dict(held)
    return out


_NUM = re.compile(r"(\d+)$")


def _nearest_name(faces: Mapping, pid: str) -> str:
    """The face the index holds whose name is nearest the pick's (same part, nearest face number), or ""."""
    head, _, tail = pid.rpartition("_")
    m = _NUM.search(tail)
    if not m:
        return ""
    want = int(m.group(1))
    same = [str(n) for n in faces if str(n).rpartition("_")[0] == head and _NUM.search(str(n))]
    if not same:
        return ""
    return min(same, key=lambda n: abs(int(_NUM.search(n).group(1)) - want))  # type: ignore[union-attr]


#: the index kinds grouped by region rather than CAD face (engines/place_index_polys)
POLY_KINDS = ("shell", "brick", "polymesh")
#: a pick is on a region when the region's box is within this share of the mesh's size of where the picked face is
SIG_REACH = 0.05
MATCHED = ("the delivered mesh groups its surface by region, not by CAD face: this is the region where the picked face "
           "is (matched by its centre and area)")


def _sig_mm(pick: Any) -> tuple[list[float], float] | None:
    """Where a picked face is (its centre, mm) and its area (mm2), from the signature the pick carries (metres)."""
    sig = pick.get("sig") if isinstance(pick, Mapping) else None
    try:
        c = [float(v) * 1e3 for v in sig["centroid_m"]][:3]  # type: ignore[index]
        a = float(sig.get("area_m2") or 0.0) * 1e6  # type: ignore[union-attr]
        return (c, a) if len(c) == 3 else None
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def _at_sig(index: Mapping, pick: Any) -> tuple[str, bool]:
    """The region of a shell or brick index (engines/place_index_polys) where a picked CAD face is: (name, on it).
    A shell's mid-face named by the picked face (shell.json's pairs) is it exactly; else the region whose box holds the
    picked face's centre, the nearest centre and the closest area winning. ("", False) with nothing to match by."""
    faces = index.get("faces") or {}
    pid = str(pick.get("id") or "") if isinstance(pick, Mapping) else str(pick or "")
    for mid, row in (index.get("mid_faces") or {}).items():
        if pid in (row.get("faces") or ()) and mid in faces:
            return str(mid), True
    got = _sig_mm(pick)
    if not got or not faces:
        return "", False
    c, area = got
    boxes = [f.get("box_mm") for f in faces.values() if len(f.get("box_mm") or ()) == 2]
    if not boxes:
        return "", False
    lo = [min(b[0][i] for b in boxes) for i in range(3)]
    hi = [max(b[1][i] for b in boxes) for i in range(3)]
    diag = max(math.dist(lo, hi), 1e-9)
    best, best_score, best_gap = "", math.inf, math.inf
    for name, f in faces.items():
        gap = _box_gap(f, c)
        cen = f.get("centre_mm") or c
        score = math.dist(cen, c) / diag + gap / diag
        if area > 0 and float(f.get("area_mm2") or 0) > 0:
            score += 0.5 * abs(math.log(float(f["area_mm2"]) / area))
        if score < best_score:
            best, best_score, best_gap = str(name), score, gap
    return best, best_gap <= SIG_REACH * diag


def _together(rows: Sequence[Mapping]) -> dict:
    """Several faces as one place (a body, or several picks): counts summed, the extremes of their sizes and quality."""
    out: dict[str, Any] = {"faces": len(rows),
                           "tris": sum(int(r.get("tris") or r.get("elements") or 0) for r in rows)}
    edges = [r["edge_mm"] for r in rows if len(r.get("edge_mm") or ()) == 3]
    if edges:
        out["edge_mm_range"] = [min(e[0] for e in edges), max(e[2] for e in edges)]
        out["median_edge_mm_by_face"] = sorted(e[1] for e in edges)[:: max(1, len(edges) // 8)][:8]
    worst: dict[str, dict] = {}
    for r in rows:
        for k, q in (r.get("quality") or {}).items():
            low = bool(q.get("low"))
            have = worst.get(k)
            if have is None or (q["worst"] < have["worst"] if low else q["worst"] > have["worst"]):
                worst[k] = {**q, "past_limit": 0}
        for k, q in (r.get("quality") or {}).items():
            worst[k]["past_limit"] = int(worst[k].get("past_limit", 0)) + int(q.get("past_limit") or 0)
    for q in worst.values():
        q.pop("typical", None)
    if worst:
        out["worst_quality"] = worst
    tw = [r["through_wall"] for r in rows if r.get("through_wall") is not None]
    if tw:
        out["thinnest_through_wall"] = min(tw)
    return out


def built_at(index: Mapping | None, picks: Iterable[Any] | None) -> dict:
    """The delivered mesh at the picked places: {"faces": {id: numbers}, "bodies": {id: together}, "not_held": [...]}.
    {} when nothing was picked or there is no index."""
    ids = pick_ids(picks)
    if not ids or not index:
        return {}
    faces = index.get("faces") or {}
    labels = _label(picks)
    out: dict[str, Any] = {"what_this_is": BUILT_NOTE}
    got: dict[str, dict] = {}
    bodies: dict[str, dict] = {}
    missing: list[dict] = []
    for pid in ids:
        if pid in faces:
            got[pid] = {**({"label": labels[pid]} if pid in labels else {}), **dict(faces[pid])}
            continue
        mine = [dict(faces[n]) for n in faces if str(n).startswith(pid + "_")]
        if mine:
            bodies[pid] = {**({"label": labels[pid]} if pid in labels else {}), **_together(mine)}
            continue
        pick = next((p for p in picks or () if isinstance(p, Mapping) and str(p.get("id") or "") == pid), pid)
        region, on = _at_sig(index, pick) if index.get("kind") in POLY_KINDS else ("", False)
        if region and on:
            # STAGE 3: a shell or brick mesh is indexed by region - the region where the picked face is
            got[pid] = {**({"label": labels[pid]} if pid in labels else {}), **dict(faces[region]),
                        "matched": {"region": region, "how": MATCHED}}
            continue
        near = region or _nearest_name(faces, pid)
        missing.append({"pick": labels.get(pid) or pid, "why": NOT_HELD,
                        **({"nearest_held": near, "nearest_numbers": dict(faces[near])} if near else {})})
    if got:
        out["faces"] = got
        if len(got) > 1:
            out["picked_faces_together"] = _together(list(got.values()))
    if bodies:
        out["bodies"] = bodies
    if missing:
        out["not_held"] = missing
    out["means"] = MEANS
    return out


#: said with the whole mesh's through-the-wall figure when no row of the index is that wall
WALL_NOT_PLACED = ("place not held: no wall in this index carries this figure - say the figure and say plainly that "
                   "where that wall is is not known here (\"place not held\"); never name a face or a place for it")

def _wall_words(faces: Sequence[Any]) -> str:
    """A wall of the index said by its faces: between two or more, under one."""
    names = [str(f) for f in faces]
    if len(names) >= 2:
        return "the wall between " + " and ".join(names)
    return f"the wall under {names[0]}" if names else "a wall"


#: CHAT-N6: how a wall the user's typed size held is told after the run
WALL_HELD_BUILT_NOTE = ("the user typed this size and it was HELD on the thin walls as they asked (their size, not "
                        "the rules' size): fewer than 2 elements through them is what their size gives, not a target this run "
                        "missed. Say their size was held and the measured count it gives there; never call 2 a target, "
                        "the aim or a miss. planned_through_wall is the plan's figure at the plan's thinnest spot - say "
                        "it only as planned.")


def held_said(held: Mapping) -> dict:
    """CHAT-N6: the walls the user's typed size held, as the chat is told them after the run. Pure."""
    out = {"your_size_mm": held.get("size_mm"), "walls_held": held.get("walls"),
           **({"planned_through_wall": held["through"], "planned_at_wall_mm": held.get("thickness_mm")}
              if held.get("through") else {}),
           "what_this_is": WALL_HELD_BUILT_NOTE}
    return {k: v for k, v in out.items() if v not in (None, "", [])}


def overview(index: Mapping | None, n: int = OVERVIEW_N) -> dict:
    """With no pick: the thinnest walls (count through them, where) and the worst faces by each quality measure.
    {} with no index."""
    if not index:
        return {}
    faces = index.get("faces") or {}
    if index.get("walls"):
        # the checks' own walls: the wall lies between its faces, said together with its count (one row, one place)
        walls = [{"faces": w.get("faces"), "through_wall": w["through_wall"], "wall_mm": w.get("thickness_mm"),
                  "size_mm": w.get("measured_size_mm"), "at_mm": w.get("at_mm"),
                  "where": _wall_words(w.get("faces") or ())}
                 for w in index["walls"]]
    else:
        walls = [{"face": str(k), "through_wall": v["through_wall"], "wall_mm": v.get("wall_mm"),
                  "size_mm": (v.get("edge_mm") or [None, None])[1], "at_mm": v.get("centre_mm"),
                  "where": f"the wall under {k}"}
                 for k, v in faces.items() if v.get("through_wall") is not None]
    walls += [{"face": str(k), "through_wall": s["through_wall"], "wall_mm": s.get("thickness_mm"),
               "size_mm": s.get("size_mm"), "at_mm": s.get("at_mm"), "where": f"a thin spot on {k}"}
              for k, v in faces.items() for s in v.get("thin_spots") or ()]
    walls += [{"face": str(k), "through_wall": b["through_wall"], "wall_mm": b.get("thickness_mm"),
               "size_mm": b.get("size_mm"), "at_mm": b.get("at_mm"),
               "where": f"a band of {k} along its edge with {b.get('edge_with')}, "
                        f"{(b.get('from_edge_mm') or [0, 0])[0]}-{(b.get('from_edge_mm') or [0, 0])[1]} mm from it"}
              for k, v in faces.items() for b in v.get("bands") or ()]
    walls.sort(key=lambda w: w["through_wall"])
    out: dict[str, Any] = {}
    if walls:
        out["thinnest_walls"] = walls[:n]
    short = [{"face": str(k), **w} for k, v in faces.items() for w in v.get("walls_short") or ()]
    if short:
        out["walls_short_of_their_count"] = sorted(short, key=lambda w: w.get("elements") or 0)[:n]
    if index.get("through_wall"):
        whole = dict(index["through_wall"])
        least = whole.get("min")
        # CHAT-llm13 (dev, 11 Dec, db73348c: "0.86 elements through the wall" said with no place): the checks' OWN row
        # for the figure - it is that number, on its face (a thin spot, a band) - else the index's wall between its
        # faces, else the checks' wall row on its face
        own = [w for w in short if isinstance(least, (int, float)) and isinstance(w.get("elements"), (int, float))
               and abs(float(w["elements"]) - least) <= 0.015]
        there = [w for w in walls if isinstance(least, (int, float)) and abs(float(w["through_wall"]) - least) <= 0.015]
        if own and (own[0].get("spot") or own[0].get("band") or not there):
            # a thin spot or a band is the checks' own place; a wall the index also holds is said between its faces
            w = own[0]
            kind = ("a thin spot on " if w.get("spot") else
                    "a band along an edge of " if w.get("band") else "the wall at ")
            whole["where"] = f"{kind}{w['face']}" + (
                f", {w['from_edge_mm'][0]}-{w['from_edge_mm'][1]} mm from the edge" if w.get("from_edge_mm") else "")
            whole["face"] = w["face"]
            whole["wall_mm"] = w.get("thickness_mm")
            whole["at_mm"] = (faces.get(w["face"]) or {}).get("centre_mm")
        elif there:
            # the result's figure WITH its place, in the same row: where in words with the face named, the wall's own
            # thickness and the size there (dev, 11 Dec, 61b1cb74: "a thin spot on the face" with no face was said as
            # "the thinnest wall", no place)
            w = there[0]
            whole["where"] = w["where"]
            for key, val in (("face", w.get("face")), ("faces", w.get("faces")), ("wall_mm", w.get("wall_mm")),
                             ("size_mm", w.get("size_mm")), ("at_mm", w.get("at_mm"))):
                if val not in (None, "", [], ()):
                    whole[key] = val
        else:
            whole["where"] = WALL_NOT_PLACED
        held = index.get("through_wall_held")
        if isinstance(held, Mapping) and held.get("size_mm"):
            # CHAT-N6: the user's own size held on the walls - the rule's 2 is not this run's target
            whole.pop("needed", None)
            whole["your_size_held"] = held_said(held)
        out["through_wall_whole_mesh"] = whole
    held = index.get("through_wall_held")
    if isinstance(held, Mapping) and held.get("size_mm") and out.get("walls_short_of_their_count"):
        # the walls under 2 through ARE the walls their size held: never listed as short of a count this run aimed at
        out["walls_under_2_at_your_size"] = [{k: v for k, v in w.items() if k not in ("needed", "ok")}
                                             for w in out.pop("walls_short_of_their_count")]
    worst: dict[str, list[dict]] = {}
    keys = {k for v in faces.values() for k in (v.get("quality") or {})}
    for key in sorted(keys):
        rows = [(str(f), v["quality"][key]) for f, v in faces.items() if key in (v.get("quality") or {})]
        low = bool(rows[0][1].get("low")) if rows else False
        rows.sort(key=lambda fq: fq[1]["worst"], reverse=not low)
        worst[key] = [{"face": f, "worst": q["worst"], "typical": q["typical"], "limit": q["limit"],
                       "past_limit": q["past_limit"]} for f, q in rows[:n]]
    if worst:
        out["worst_faces_by_measure"] = worst
    if index.get("bricks"):
        # STAGE 3: the result's own brick rows for the whole mesh, and the regions holding each worst brick
        out["bricks_whole_mesh"] = dict(index["bricks"])
        by: dict[str, list[dict]] = {}
        for key, whole in index["bricks"].items():
            rows = [(str(f), v["bricks"][key]) for f, v in faces.items() if key in (v.get("bricks") or {})]
            rows.sort(key=lambda fq: fq[1]["worst"], reverse=whole.get("op") != ">=")
            by[key] = [{"region": f, "worst": q["worst"], "past_limit": q["past_limit"]} for f, q in rows[:n]]
        out["worst_regions_by_brick_measure"] = by
    if index.get("kind") == "polymesh":
        # STAGE 3b: a CFD mesh's wall regions - where the layers are fewest and the first cell tallest
        regs = [(str(k), v) for k, v in faces.items() if isinstance(v, Mapping)]
        lay = [(k, v) for k, v in regs if isinstance((v.get("layers") or {}).get("mean_found"), (int, float))]
        if lay:
            lay.sort(key=lambda kv: kv[1]["layers"]["mean_found"])
            out["fewest_layers"] = [{"region": k, "centre_mm": v.get("centre_mm"), **v["layers"]} for k, v in lay[:n]]
        tall = [(k, v) for k, v in regs if len(v.get("first_cell_mm") or ()) == 3]
        if tall:
            tall.sort(key=lambda kv: kv[1]["first_cell_mm"][1], reverse=True)
            out["tallest_first_cell"] = [{"region": k, "centre_mm": v.get("centre_mm"),
                                          "first_cell_mm": v["first_cell_mm"]} for k, v in tall[:n]]
            meds = sorted(v["first_cell_mm"][1] for _k, v in tall)
            out["first_cell_over_the_wall_mm"] = [meds[0], meds[len(meds) // 2], meds[-1]]
        for key in ("layers_asked", "layers_not_measured", "y_plus_not_held", "y_plus_from"):
            if index.get(key) not in (None, ""):
                out[key] = index[key]
    if index.get("mid_faces"):
        out["plate_thickness_by_mid_face"] = {k: v.get("thickness_mm") for k, v in index["mid_faces"].items()}
    if out:
        out["what_this_is"] = ("measured on the delivered mesh, place by place (no face was picked): the thinnest "
                               "walls and the worst faces; a pick gives any face's own numbers")
    return out


def _box_gap(row: Mapping, at: Sequence[float]) -> float:
    """How far a point is from a face's box (0 inside it), in mm; inf with no box."""
    box = row.get("box_mm")
    if not box or len(box) != 2:
        return float("inf")
    d = [max(lo - x, 0.0, x - hi) for x, lo, hi in zip(at, box[0], box[1], strict=False)]
    return sum(v * v for v in d) ** 0.5


def near_point(index: Mapping | None, at_mm: Sequence[float], radius_mm: float, n: int = 4) -> dict:
    """The faces at a point (a mark, a hot spot, a place the user named by where it is): every face whose extent comes
    within `radius_mm` of it, nearest first, with its numbers, and the thin spots and bands within reach. {} with no
    index; said as not held when nothing is there, with the nearest face."""
    if not index or not at_mm or len(at_mm) < 3:
        return {}
    faces = index.get("faces") or {}
    at = [float(v) for v in at_mm[:3]]
    r = max(float(radius_mm or 0.0), 0.0)

    def centre_gap(row: Mapping) -> float:
        c = row.get("centre_mm") or [float("inf")] * 3
        return sum((float(a) - float(b)) ** 2 for a, b in zip(at, c, strict=False)) ** 0.5

    ranked = sorted(((str(k), v) for k, v in faces.items()), key=lambda kv: (_box_gap(kv[1], at), centre_gap(kv[1])))
    there = [(k, v) for k, v in ranked if _box_gap(v, at) <= r]
    out: dict[str, Any] = {"at_mm": [round(v, 3) for v in at], "radius_mm": round(r, 3)}
    if not there:
        if ranked:
            k, v = ranked[0]
            out.update(not_held="no face of the delivered mesh comes within that distance of the point",
                       nearest_held=k, nearest_gap_mm=round(_box_gap(v, at), 3), nearest_numbers=dict(v))
        return out
    out["faces_there"] = {k: dict(v) for k, v in there[:n]}
    if len(there) > n:
        out["more_faces_there"] = len(there) - n
    walls = [{"face": k, **w} for k, v in there for w in (*(v.get("thin_spots") or ()), *(v.get("bands") or ()))
             if w.get("at_mm") and sum((float(a) - float(b)) ** 2 for a, b in zip(at, w["at_mm"], strict=False))
             ** 0.5 <= max(r, 1e-9) * 3]
    if walls:
        out["thin_walls_there"] = sorted(walls, key=lambda w: w["through_wall"])[:n]
    out["what_this_is"] = ("measured on the delivered mesh at that point: the faces there (each face's own numbers, "
                           "not the point's alone)")
    return out


def by_kind(index: Mapping | None, kind: str, n: int = 6) -> dict:
    """The faces the plan made a `kind` of place (the holes, the fillets, the thin walls...), with their numbers -
    smallest median size first. {} when the index holds none of that kind."""
    kind = str(kind or "").strip().lower().rstrip("s")
    kind = {"thin_wall": "wall", "thin_spot": "wall_spot", "spot": "wall_spot", "band": "taper", "hole_wall": "hole",
            "flange": "part"}.get(kind, kind)
    faces = (index.get("faces") or {}) if index else {}
    rounds = [r for r in (index or {}).get("round_places") or () if r.get("kind") == kind]
    if rounds:
        # the checks' own round places: each hole with its faces together, measured size, counts and rim edges
        rounds = sorted(rounds, key=lambda r: r.get("per_quarter_turn") or 0)
        return {"kind": kind, "places": rounds[:n], "how_many": len(rounds),
                "what_this_is": f"measured on the delivered mesh: each {kind} the plan made, its faces together "
                                f"(measured_size_mm is as built; planned_size_mm is the plan's target before the run)"}
    got = [(str(k), v) for k, v in faces.items() if any(z.get("kind") == kind for z in v.get("planned") or ())]
    if not got and index and index.get("kind") in POLY_KINDS and kind in ("hole", "bore", "fillet", "round"):
        # STAGE 3: a shell or brick mesh has no plan zones by face - its round regions are its bores and fillets
        got = [(str(k), v) for k, v in faces.items() if v.get("radius_mm")]
    if not got:
        return {}
    got.sort(key=lambda kv: (kv[1].get("edge_mm") or [0, 0])[1])
    return {"kind": kind, "faces": {k: dict(v) for k, v in got[:n]}, "how_many": len(got),
            "what_this_is": f"measured on the delivered mesh: the faces the plan made a {kind} of place"}


def worst_by(index: Mapping | None, measure: str, n: int = 3) -> dict:
    """The `n` worst faces by one quality measure (or every measure when it is not one the index holds)."""
    seen = overview(index, n=n).get("worst_faces_by_measure") or {}
    key = str(measure or "").strip().lower().replace(" ", "_")
    if key in seen:
        return {"measure": key, "worst_faces": seen[key]}
    return {"worst_faces_by_measure": seen} if seen else {}


def look(index: Mapping | None, where: Mapping | None) -> dict:
    """ONE LOOKUP, as the chat model asks it (the look_up_mesh tool): `where` holds any of faces (ids such as Face_12,
    Part_3_Face_2, or a body Part_3), point_mm + radius_mm, kind (hole, fillet, wall, thin spot...), worst_by (a
    quality measure), or nothing (the overview). Every answer is the index's own numbers. Never raises."""
    try:
        w = dict(where or {})
        if not index:
            return {"not_held": NO_INDEX}
        n = max(1, min(int(w.get("n") or OVERVIEW_N), 12))
        out: dict[str, Any] = {}
        faces = [str(f).strip().replace(" ", "_") for f in (w.get("faces") or ()) if str(f).strip()]
        if faces:
            out["at_faces"] = built_at(index, faces)
        if w.get("point_mm"):
            out["at_point"] = near_point(index, list(w["point_mm"]), float(w.get("radius_mm") or 2.0), n=n)
        if w.get("kind"):
            out["by_kind"] = by_kind(index, str(w["kind"]), n=n) or {
                "not_held": f"the plan made no {w['kind']} of place on this part"}
        if w.get("worst_by"):
            out["worst"] = worst_by(index, str(w["worst_by"]), n=n)
        if not out:
            out["overview"] = overview(index, n=n)
        return out
    except Exception as exc:  # noqa: BLE001 - a lookup that fails is said, never a guess
        return {"not_held": f"the lookup failed ({type(exc).__name__})"}


#: what a lookup on a mesh with no place index is told
NO_INDEX = ("this delivered mesh carries no place-by-place numbers (its run came before them, its index could not be "
            "built, or its kind is not indexed yet): only the whole-mesh figures are held - say so, and give the "
            "nearest figure held")


__all__ = ["BUILT_NOTE", "MATCHED", "MEANS", "NO_INDEX", "NO_PLACE", "NOT_HELD", "POLY_KINDS", "SIG_REACH", "WALL_HELD_BUILT_NOTE", "WALL_NOT_PLACED", "built_at", "by_kind", "held_said", "index_of", "look", "near_point", "overview", "worst_by"]
