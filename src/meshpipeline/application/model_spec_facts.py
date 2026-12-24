# Responsibility: The model's measured facts for the reading of the user's words (model_spec.facts_of), when the
# check has measured the parts: each body's id, CAD name, size, box and thin axis, its hole groups (count, diameter,
# centres, a bolt circle), which bodies sit side by side, and which way is up.
# Boundaries: pure; reads the parts table and the parts model it is given, stores nothing, asks no model.
# Collaborates with: application/model_spec.py (facts_of, which imports these names back), application/part_matches
# (parts_seen, the parts model); rust/model-spec-facts-rs is checked against this module.
"""THE MODEL'S FACTS FROM ITS PARTS TABLE: text moved unchanged out of application/model_spec.py."""
from __future__ import annotations

import base64
import math
import re
from collections.abc import Mapping, Sequence
from typing import Any


def _decode(b64: str, dtype: str, width: int):
    import numpy as np
    a = np.frombuffer(base64.b64decode(b64 or ""), dtype=dtype)
    return a.reshape(-1, width) if width > 1 else a


def _boxes(model: Mapping) -> tuple[dict[str, list], dict[str, list]]:
    """From the parts model: each part's box (its triangles' points), and each area's spots (centre, radius)."""
    import numpy as np
    order = list(model.get("order") or [])
    pts = _decode(model.get("points_b64", ""), "<f4", 3).astype(float)
    tris = _decode(model.get("tris_b64", ""), "<u4", 3).astype(np.int64)
    part = _decode(model.get("part_b64", ""), "<u2", 1).astype(np.int64)
    boxes: dict[str, list] = {}
    if len(tris) and len(part) == len(tris):
        for k, pid in enumerate(order):
            sel = tris[part == k + 1]
            if len(sel):
                p = pts[np.unique(sel)]
                boxes[str(pid)] = [p.min(axis=0).tolist(), p.max(axis=0).tolist()]
    spots: dict[str, list] = {}
    for s in model.get("spots") or []:
        spots.setdefault(str(s.get("part")), []).append(s)
    return boxes, spots


def _ring(centres: list[list[float]]) -> float | None:
    """The diameter of the circle the centres stand on, or None when they are not on one (3 or more, each within 3% of
    the mean radius, spread round it)."""
    if len(centres) < 3:
        return None
    import numpy as np
    c = np.asarray(centres, dtype=float)
    mid = c.mean(axis=0)
    r = np.linalg.norm(c - mid, axis=1)
    if r.mean() <= 1e-9 or r.std() > 0.03 * r.mean():
        return None
    return float(2 * r.mean())


_DIAM = re.compile(r"(\d+(?:\.\d+)?)\s*mm across")

def facts_seen(seen: Mapping, check: Mapping | None, model: Mapping | None = None) -> dict:
    """`model_spec.facts_of` for a check whose parts are measured (`seen`: part_matches.parts_seen of the check)."""
    table = list(seen.get("table") or [])
    boxes, spots = _boxes(model or {})
    bodies: list[dict] = []
    by_id: dict[str, dict] = {}
    for r in table:
        if r.get("feature"):
            continue
        b = {"id": str(r["id"]), "name": str(r.get("name") or ""), "size_mm": r.get("size_mm"),
             "thickness_mm": r.get("typical_wall_mm") or (r.get("size_mm") or [None])[-1]}
        box = boxes.get(b["id"])
        if box:
            ext = [box[1][i] - box[0][i] for i in range(3)]
            b["box_mm"] = [[round(v, 3) for v in box[0]], [round(v, 3) for v in box[1]]]
            k = min(range(3), key=lambda i: ext[i])
            rest = sorted(ext)[1]
            if rest > 0 and ext[k] < 0.25 * rest:
                b["thin_axis"] = "xyz"[k]
        if r.get("bore_diameters_mm"):
            b["bore_diameters_mm"] = r["bore_diameters_mm"]
        b["holes"] = []
        bodies.append(b)
        by_id[b["id"]] = b
    for r in table:
        owner = by_id.get(str(r.get("in_part") or ""))
        if r.get("feature") and str(r.get("kind") or "") == "flange" and owner is not None:
            # NOTE-54: a flange - a plate-like region with bolt holes through it, and its thickness
            owner.setdefault("flanges", []).append(
                {"id": str(r["id"]), "name": str(r.get("name") or ""),
                 **({"thickness_mm": r["thickness_mm"]} if r.get("thickness_mm") else {})})
        if not r.get("feature") or str(r.get("kind") or "") not in ("hole", "hole group", "bore"):
            continue
        if owner is None:
            continue
        h: dict[str, Any] = {"id": str(r["id"]), "name": str(r.get("name") or ""), "count": int(r.get("count") or 1),
                             **({"bolt": True} if r.get("bolt") else {})}     # NOTE-54: holes a bolt would use
        m = _DIAM.search(h["name"])
        if m:
            h["diameter_mm"] = float(m.group(1))
        cs = [[round(float(v), 3) for v in s.get("c") or []] for s in spots.get(h["id"]) or [] if s.get("c")]
        if cs:
            h["centres_mm"] = cs[:200]
            ring = _ring(cs)
            if ring:
                h.update(ring=True, ring_diameter_mm=round(ring, 2),
                         centre_mm=[round(sum(c[i] for c in cs) / len(cs), 3) for i in range(3)])
        owner["holes"].append(h)
    confirmed_up = str(((check or {}).get("proposal") or {}).get("up_axis") or "z").lower()[-1:]
    return {"bodies": bodies, "neighbours": neighbours(bodies), "up": confirmed_up if confirmed_up in "xyz" else "z"}

def neighbours(bodies: Sequence[Mapping]) -> list[list[str]]:
    """Bodies whose boxes touch or stand within a small gap (bolted plates often stand a fraction of a millimetre apart):
    within 3 mm or 1% of the model's size, whichever is more."""
    boxed = [b for b in bodies if b.get("box_mm")]
    if len(boxed) < 2:
        return []
    lo = [min(b["box_mm"][0][i] for b in boxed) for i in range(3)]
    hi = [max(b["box_mm"][1][i] for b in boxed) for i in range(3)]
    tol = max(3.0, 0.01 * math.dist(lo, hi))
    out = []
    for i, a in enumerate(boxed):
        for b in boxed[i + 1:]:
            gap = max(max(0.0, a["box_mm"][0][k] - b["box_mm"][1][k], b["box_mm"][0][k] - a["box_mm"][1][k])
                      for k in range(3))
            if gap <= tol:
                out.append([str(a["id"]), str(b["id"])])
    return out


__all__ = ["facts_seen"]
