# Responsibility: THE DELIVERED MESH'S BLOCK, AS DATA (split out of application/run_context.py, text unchanged): the
#   block one delivered run is told to the chat as (build, with its parts: measured_of, asks_of, reviewer_of,
#   revision_of, left_out_of), the budget it is kept within (compact) and the one-line summary kept of it (summary_of);
#   and the data wrapper block_of.
# Owns: the block's shape and its budget.
# Boundaries: pure - no store, no job row, no clock; it reads only what it is given. application/run_context imports
#   these names back (and keeps the session's runs log and the reads), so every caller keeps its address.
"""The delivered run's block for the chat (see application/run_context.for_chat)."""
from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

logger = logging.getLogger(__name__)

#: the budget: list items kept per list, characters per string, levels kept, earlier runs kept
LIST_MAX, TEXT_MAX, DEPTH_MAX, EARLIER_MAX = 8, 240, 4, 4

FROM_MEASURED = "measured on the delivered mesh"
FROM_ASKS = "what the user asked, and what the run measured for each"
#: WHO LOOKED AT THE MESH names the reviewer block (application R5 / reviewer_render R1, lead decision 2): Opus's own
#: review only when Opus built and reviewed it; the older automatic reviewer's verdict on a kept route as that; and a
#: mesh nobody reviewed as not reviewed - its block then holds only the checks' concerns and the measured limits
FROM_REVIEWER = "Opus's own review of this mesh, with the automatic checks' concerns and the measured limits it missed"
FROM_OLDER_REVIEWER = ("the automatic visual reviewer's verdict and notes on this mesh (an older route - not Opus's "
                       "review), with the automatic checks' concerns and the measured limits it missed")
FROM_NOT_REVIEWED = ("NOBODY REVIEWED THIS MESH (not_reviewed says why): only the automatic checks' concerns and the "
                     "measured limits it missed - never say it was reviewed")
FROM_CHECKS = ("the automatic checks' concerns and the measured limits this mesh missed - no review of it is on "
               "record")
#: CHAT-N3 (dev, 12 Dec): "what changed on that face?" got "Before: about 1.77 mm, After: about 0.90 mm, Delivered
#: measured size: about 0.91 mm" - three sizes for two meshes, the first a different measure than the 1.85 mm the same
#: chat had said for that face. One measure (the median surface edge on the face), one before and one after.
FROM_REVISION = ("measured before and after, at the places the user marked: the median surface edge there, the same "
                 "measure as measured_size_mm at a picked place - say ONE before and ONE after for a place, never a "
                 "third size beside them (the plan's target, or the same mesh's size again)")
FROM_TOLD = "what the user was told when the run ended"
FROM_LOG = "a summary kept from each earlier run in this conversation"


#: what the budget cut (left out of the block; an ask's None - "met differently" - is kept)
_CUT = object()


def _empty(v: Any) -> bool:
    return v is _CUT or (isinstance(v, (str, list, dict)) and not v)


def compact(value: Any, depth: int = 0) -> Any:
    """`value` within the budget: lists cut to LIST_MAX, strings to TEXT_MAX, no deeper than DEPTH_MAX, numbers
    rounded, big arrays (a heat map's values) left out. Pure."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, float):
        return round(value, 4)
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return value if len(value) <= TEXT_MAX else value[:TEXT_MAX - 1] + "…"
    if depth >= DEPTH_MAX:
        return _CUT
    if isinstance(value, Mapping):
        out = {}
        for k, v in value.items():
            if isinstance(v, (list, tuple)) and len(v) > 64 and all(isinstance(x, (int, float)) for x in v[:64]):
                continue                          # per-face arrays: the pictures and the summaries say it
            got = compact(v, depth + 1)
            if not _empty(got):
                out[str(k)] = got
        return out
    if isinstance(value, (list, tuple)):
        items = [compact(v, depth + 1) for v in list(value)[:LIST_MAX]]
        items = [v for v in items if not _empty(v) and v is not None]
        if len(value) > LIST_MAX:
            items.append(f"(and {len(value) - LIST_MAX} more)")
        return items
    return compact(str(value), depth)


def _map(v: Any) -> dict:
    return dict(v) if isinstance(v, Mapping) else {}


def _get(m: Any, *path: str) -> Any:
    for p in path:
        if not isinstance(m, Mapping):
            return None
        m = m.get(p)
    return m


#: what is kept of each quality measure: its name, unit, limit, worst value, how many elements are past the limit
WORST_KEYS = ("label", "unit", "limit", "min", "max", "low", "n_over", "n_faces", "from")
#: the worst elements kept (the worst first, at most this many in all)
WORST_MAX = 8
_TO_MM = {"m": 1000.0, "mm": 1.0, "cm": 10.0, "in": 25.4}


def worst_places(spots: Any, units: Any = None) -> list[dict]:
    """CHAT-llm12: the worst elements the delivered mesh's quality fields list - each measure, its value and the
    element's centre in mm (from the mesh's own unit; as the mesh holds it when that is not known) - at most WORST_MAX, in the order the fields hold them (the worst
    of each measure first). [] when there are none. Pure."""
    if not isinstance(spots, (list, tuple)):
        return []
    k = _TO_MM.get(str(units).lower()) if units else None     # an unknown unit: the place as the mesh holds it
    out = []
    for h in spots:
        if not isinstance(h, Mapping) or h.get("metric") is None:
            continue
        row: dict[str, Any] = {"measure": str(h["metric"]), "value": h.get("value")}
        xyz = [h.get(c) for c in ("x", "y", "z")]
        nums = [float(c) for c in xyz if isinstance(c, (int, float))]
        if len(nums) == 3:
            row["at_mm" if k else "at"] = [round(c * (k or 1.0), 2) for c in nums]
        if h.get("patch"):
            row["on"] = str(h["patch"])
        out.append(row)
        if len(out) >= WORST_MAX:
            break
    return out


#: the faces kept for each measure's worst (the worst first)
WORST_FACES = 3


def _values(b64: Any) -> list[float]:
    import array
    import base64
    import math
    try:
        a = array.array("f")
        a.frombytes(base64.b64decode(str(b64)))
        if array.array("f").itemsize != 4:
            return []
        import sys
        if sys.byteorder != "little":
            a.byteswap()
        return [float(v) for v in a if math.isfinite(v)]
    except Exception:  # noqa: BLE001 - no values: no face for it
        return []


def worst_faces(fields: Mapping | None) -> list[dict]:
    """CHAT-llm12: WHERE EACH MEASURE IS WORST, BY FACE. The quality fields hold each CAD face's elements' values
    (`patches`: face -> "<measure>_b64", the element behind each surface triangle); the worst of each measure is on the
    face holding its worst value - so "where is the mesh worst?" has a place even when no element is past its limit
    (no hot spots: dev job 4bf3e81c, 11 Dec). Each measure: its name, the worst value, and the faces with the worst
    values (the worst first, at most WORST_FACES). [] when the fields hold no per-face values. Pure."""
    f = dict(fields or {})
    metrics = _map(f.get("metrics"))
    patches = _map(f.get("patches"))
    out = []
    for key, m in metrics.items():
        if not isinstance(m, Mapping):
            continue
        low = bool(m.get("low"))
        per_face = []
        for face, arrays in patches.items():
            vals = _values(_map(arrays).get(f"{key}_b64"))
            if vals:
                per_face.append((min(vals) if low else max(vals), str(face)))
        if not per_face:
            continue
        per_face.sort(key=lambda fv: fv[0], reverse=not low)
        top = per_face[:WORST_FACES]
        out.append({"measure": str(m.get("label") or key), "worst": round(top[0][0], 4),
                    "limit": m.get("limit"), "past_the_limit": m.get("n_over"),
                    # (flat words: the context budget keeps no deeper)
                    "worst_on_faces": [f"{face.replace('_', ' ')}: {round(v, 4):g}" for v, face in top]})
    return out


def measured_of(viewer: Mapping | None) -> dict:
    """What the delivered mesh measured, from its viewer payload. Pure."""
    v = dict(viewer or {})
    out: dict[str, Any] = {}
    q = _map(v.get("quality"))
    if q.get("cell_count"):
        out["elements_or_cells"] = q["cell_count"]
    if isinstance(q.get("criteria"), (list, tuple)) or isinstance(q.get("rows"), (list, tuple)):
        out["quality_checks"] = q.get("criteria") or q.get("rows")
    surface = _map(v.get("surface"))
    if isinstance(surface.get("quality"), Mapping):
        out["element_types"] = surface["quality"]
    fea = _map(surface.get("fea"))
    for src, dst in (("check", "checks"), ("through_wall", "through_the_wall"), ("hot_spots", "hot_spots"),
                     ("target", "sizes_aimed_at"), ("part_sizes", "sizes_by_part"), ("merged_faces", "merged_faces"),
                     ("skins_left_out", "skins_left_out")):
        if fea.get(src) not in (None, "", [], {}):
            out[dst] = fea[src]
    if isinstance(out.get("checks"), Mapping) and isinstance(out["checks"].get("rows"), (list, tuple)):
        # (a row's places are the screen's, for its jump to them; the chat has the worst elements below)
        out["checks"] = {**out["checks"], "rows": [{k: x for k, x in r.items() if k != "places"}
                                                    if isinstance(r, Mapping) else r for r in out["checks"]["rows"]]}
    fields = _map(surface.get("quality_fields"))
    # CHAT-llm12: THE WORST OF THE MESH, AND WHERE. The quality fields hold each measure under "metrics" (its worst value,
    # its limit, how many elements are past it) and the worst elements themselves under "hotspots" (the measure, the
    # value and the element's centre) - the measures were read one level too high, so "where is the mesh worst?" had
    # nothing to answer from (dev, 11 Dec)
    metrics = {k: {kk: vv for kk, vv in m.items() if kk in WORST_KEYS}
               for k, m in _map(fields.get("metrics")).items() if isinstance(m, Mapping)}
    if any(metrics.values()):
        out["worst_by_measure"] = {k: m for k, m in metrics.items() if m}
    # RESULT-4: the same counts the result screen's histograms show - within and past each limit, of how many
    from meshpipeline.render.quality_spread import counts_for_chat
    spread = counts_for_chat(fields)
    if spread:
        out["spread_by_measure"] = spread
    worst = worst_places(fields.get("hotspots"), _map(v.get("quality")).get("mesh_units")
                         or surface.get("mesh_units"))
    if worst:
        out["worst_elements"] = worst
    faces = worst_faces(fields)
    if faces:
        out["worst_by_face"] = faces
    # RESULT-9: the wall layers as the result panel says them - the run's figure in its own words, and the wall faces
    # counted with none and with fewer than asked, out of how many
    lay = _map(fields.get("layers"))
    f = _map(lay.get("faces"))
    if f:
        out["wall_layers"] = compact({"said": lay.get("coverage_words"), "asked": lay.get("asked"),
                                      "wall_faces": int(sum(int(f.get(k) or 0) for k in ("none", "fewer", "all"))),
                                      "with_none": int(f.get("none") or 0), "with_fewer": int(f.get("fewer") or 0)})
    for key in ("layers", "layer_coverage_pct", "per_patch_layers", "wrap"):
        if v.get(key) not in (None, "", [], {}):
            out[key] = v[key]
    return compact(out)


def asks_of(viewer: Mapping | None) -> list:
    """What the user asked and what each became (met / met differently / not met, with the measured value). Pure."""
    rows = _get(viewer, "asked", "rows") or _get(viewer, "surface", "fea", "check", "rows") or []
    keep = ("asked", "delivered", "met", "applied", "from", "flexible", "measured", "target_mm", "label", "words",
            "where", "limit", "ok")
    return compact([{k: r[k] for k in keep if k in r} for r in rows if isinstance(r, Mapping)])


def reviewer_of(viewer: Mapping | None, final_result: Mapping | None) -> dict:
    """The AI reviewer's own verdict and notes on this mesh. Pure."""
    out: dict[str, Any] = {}
    review = _get(viewer, "review")
    if isinstance(review, Mapping):
        for k in ("verdict", "reasoning", "patch_checks", "axis_findings"):
            if review.get(k) not in (None, "", [], {}):
                out[k] = review[k]
    try:
        from meshpipeline.application import final_result as FR
        fr = dict(final_result or {})
        for name, fn in (("notes", "review_notes_of"), ("concerns", "review_concerns_of")):
            got = getattr(FR, fn, None)
            said = got(fr) if callable(got) else None
            if said:
                out[name] = said
    except Exception as exc:  # noqa: BLE001 - the viewer's copy alone
        logger.info("run context: no reviewer notes from the result (%s)", type(exc).__name__)
    return compact(out)


def reviewed_by(viewer: Mapping | None, final_result: Mapping | None) -> str:
    """Who looked at the delivered mesh, from its own record: "nobody" (the result's not-reviewed line - a safety mesh
    Opus never looked at, a mesh on Opus's run another mesher built), "opus" (the result's lead is Opus's own report),
    "reviewer" (the older automatic visual reviewer's verdict in the viewer payload - kept routes), else "" (no review
    on record). Pure; never raises."""
    try:
        from meshpipeline.application import final_result as FR
        fr = dict(final_result or {})
        measured = next((c for c in fr.get("requirement_caveats") or []
                         if isinstance(c, Mapping) and c.get("kind") == FR.MEASURED_VERDICT), None)
        if (measured or {}).get(FR.NOT_REVIEWED) or FR.review_outcome_of(fr) == "delivered_not_reviewed":
            return "nobody"
        if fr.get("lead_by") == "mesh_engineer":
            return "opus"
    except Exception as exc:  # noqa: BLE001 - unknown is never said as reviewed
        logger.info("run context: who reviewed was not read (%s)", type(exc).__name__)
        return ""
    review = _get(viewer, "review")
    return "reviewer" if isinstance(review, Mapping) and review.get("verdict") else ""


def not_reviewed_of(final_result: Mapping | None) -> str:
    """The result's plain not-reviewed line, "" when there is none. Pure; never raises."""
    try:
        from meshpipeline.application import final_result as FR
        for c in dict(final_result or {}).get("requirement_caveats") or []:
            if isinstance(c, Mapping) and c.get("kind") == FR.MEASURED_VERDICT and c.get(FR.NOT_REVIEWED):
                return str(c[FR.NOT_REVIEWED])
    except Exception:  # noqa: BLE001
        pass
    return ""


_REVIEW_LABEL = {"opus": FROM_REVIEWER, "reviewer": FROM_OLDER_REVIEWER, "nobody": FROM_NOT_REVIEWED}


def revision_of(final_result: Mapping | None) -> list:
    """A revision's measured before and after at the marked places (final_result.mark_results). Pure."""
    return compact([r for r in (dict(final_result or {}).get("mark_results") or []) if isinstance(r, Mapping)])


def summary_of(block: Mapping) -> dict:
    """The one-line summary kept for a run, for the turns after a later one. Pure."""
    m = block.get("measured") or {}
    asks = block.get("asks") or []
    met = [a for a in asks if isinstance(a, Mapping) and a.get("met") is True]
    out = {"status": block.get("status"), "engine": block.get("engine"),
           "elements_or_cells": m.get("elements_or_cells"), "sizes_aimed_at": m.get("sizes_aimed_at"),
           "asks_met": f"{len(met)} of {len([a for a in asks if isinstance(a, Mapping)])}" if asks else None,
           "hot_spots": len(m.get("hot_spots") or []) or None, "ended_at": block.get("ended_at")}
    return {k: v for k, v in out.items() if v not in (None, "", [], {})}



#: LOOSE-1: where the left-out fact comes from, as the chat is told it
FROM_LEFT_OUT = ("the result record: the part check counted the faces in no solid beside the solids and their share "
                 "of the model's surface area; the solid mesh was built from the solids only, so those faces are not in "
                 "it - never say they were meshed, refined or kept")


def left_out_of(final_result: Mapping | None) -> dict:
    """LOOSE-1: what the delivered solid mesh left out of the model (application/loose_surface.left_out_caveat), as
    facts for the chat: the faces in no solid, their share of the model's surface area, the solids meshed, and the
    way out. {} when nothing was left out."""
    for c in (final_result or {}).get("requirement_caveats") or ():
        if isinstance(c, Mapping) and c.get("rule") == "LOOSE-1":
            share = c.get("area_share")
            return {"faces_in_no_solid": c.get("loose_faces"), "solids_meshed": c.get("solids"),
                    "share_of_surface_area_left_out": (f"{100.0 * float(share):.1f}%"
                                                       if isinstance(share, (int, float)) else None),
                    "passed": c.get("kind") != "gate_concern", "said_on_the_result": c.get("words")}
    return {}


def build(*, status: str, engine: str, viewer: Mapping | None, final_result: Mapping | None,
          told: str = "") -> dict:
    """The block for one delivered run, each part with where it came from. Pure."""
    out: dict[str, Any] = {"status": status, "engine": engine}
    measured = measured_of(viewer)
    if measured:
        out["measured"] = measured
    asks = asks_of(viewer)
    if asks:
        out["asks"] = asks
    reviewer = reviewer_of(viewer, final_result)
    by = reviewed_by(viewer, final_result)
    if by == "nobody":
        # (a verdict is never handed on for a mesh nobody reviewed; the line says why)
        reviewer = {k: v for k, v in reviewer.items() if k not in ("verdict", "reasoning")}
        reviewer["not_reviewed"] = compact(not_reviewed_of(final_result) or "This mesh was not reviewed.")
    if reviewer:
        out["reviewer"] = reviewer
    revision = revision_of(final_result)
    if revision:
        out["revision_before_after"] = revision
    if told:
        out["told_when_it_ended"] = compact(told)
    left = left_out_of(final_result)
    if left:
        out["left_out_of_the_mesh"] = left
    out["where_each_part_came_from"] = {k: v for k, v in (
        ("measured", FROM_MEASURED), ("asks", FROM_ASKS), ("reviewer", _REVIEW_LABEL.get(by, FROM_CHECKS)),
        ("revision_before_after", FROM_REVISION), ("told_when_it_ended", FROM_TOLD),
        ("left_out_of_the_mesh", FROM_LEFT_OUT), ("earlier_runs", FROM_LOG)) if k in out or k == "earlier_runs"}
    return out



def block_of(status: str, final_result: Any, viewer: Any) -> dict:
    """for_chat's block of a delivered run whose job reads `status` (its status's value) and `final_result` (the
    column; None when empty), its viewer payload as json.loads read it (None when none was stored): build, with the
    engine run_facts.of_final_result names. Raises where for_chat's own `except` answers {}."""
    from meshpipeline.application.run_facts import of_final_result

    fr = final_result or {}
    engine = of_final_result(fr).get("engine", "")
    return build(status=status, engine=engine, viewer=viewer, final_result=fr)


__all__ = ["block_of", "summary_of"]
