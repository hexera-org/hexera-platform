# Responsibility: THE FACE UNDER A CLICK, as data (split out of cad/face_map and application/face_pick, text unchanged;
#   both import these back): which face a click on the skin lies on (face_at, _closest_on_triangles), the nearest of
#   named faces (answer_among), a face's words and signature for the chip (label, plain_label, signature) and its
#   triangles for the highlight (highlight); with the data wrappers rust/face-hits-rs ports.
# Boundaries: pure - numpy over the map's arrays; no store, no session. Reproduced in Rust against numpy with OpenBLAS
#   pinned to one kernel (rust/RULES.md): face_at weighs a normal through ddot and dgemv.
"""The face under a click on the model, and a face's words, as data (see cad/face_map, application/face_pick)."""
from __future__ import annotations

import base64
import math
from collections.abc import Mapping
from typing import Any

import numpy as np

#: How far (a share of the part's diagonal) a click may sit from a face: the viewer draws a simplified skin.
PICK_TOL_SHARE = 0.02
MAX_LABEL = 80


def _closest_on_triangles(p: np.ndarray, a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
    """The closest point to p on each triangle (a, b, c), vectorised (Ericson, Real-Time Collision Detection 5.1.5)."""
    ab, ac, ap = b - a, c - a, p - a
    d1, d2 = np.einsum("ij,ij->i", ab, ap), np.einsum("ij,ij->i", ac, ap)
    bp = p - b
    d3, d4 = np.einsum("ij,ij->i", ab, bp), np.einsum("ij,ij->i", ac, bp)
    cp = p - c
    d5, d6 = np.einsum("ij,ij->i", ab, cp), np.einsum("ij,ij->i", ac, cp)
    va, vb, vc = d3 * d6 - d5 * d4, d5 * d2 - d1 * d6, d1 * d4 - d3 * d2
    denom = va + vb + vc
    with np.errstate(divide="ignore", invalid="ignore"):
        v = np.where(denom != 0, vb / denom, 0.0)
        w = np.where(denom != 0, vc / denom, 0.0)
        out = a + ab * v[:, None] + ac * w[:, None]
        # the seven regions, last wins: edges and corners override the inside
        e_bc = (va <= 0) & (d4 - d3 >= 0) & (d5 - d6 >= 0)
        t = np.where(e_bc, (d4 - d3) / ((d4 - d3) + (d5 - d6)), 0.0)
        out = np.where(e_bc[:, None], b + (c - b) * t[:, None], out)
        e_ac = (vb <= 0) & (d2 >= 0) & (d6 <= 0)
        t = np.where(e_ac, d2 / (d2 - d6), 0.0)
        out = np.where(e_ac[:, None], a + ac * t[:, None], out)
        e_ab = (vc <= 0) & (d1 >= 0) & (d3 <= 0)
        t = np.where(e_ab, d1 / (d1 - d3), 0.0)
        out = np.where(e_ab[:, None], a + ab * t[:, None], out)
    out = np.where(((d6 >= 0) & (d5 <= d6))[:, None], c, out)
    out = np.where(((d3 >= 0) & (d4 <= d3))[:, None], b, out)
    out = np.where(((d1 <= 0) & (d2 <= 0))[:, None], a, out)
    return out


def face_at(fm, point_m, normal=None, *, scale: float = 1.0) -> int | None:
    """The index of the face a click at `point_m` (the viewer's ray hit, on the skin) lies on, or None when no face
    is within PICK_TOL_SHARE of the part's size. `scale`: the skin's unit over the map's (a unit confirmed since).
    `normal`: the skin's normal there; of two faces equally near (an edge), the one facing the same way wins."""
    if not len(fm.tris):
        return None
    p = np.asarray(point_m, dtype=float).reshape(3) / float(scale)
    if not np.all(np.isfinite(p)):
        return None
    xyz = fm.xyz.astype(float)
    tol = PICK_TOL_SHARE * max(fm.diag_m, 1e-12)
    a, b, c = (xyz[fm.tris[:, k]] for k in range(3))
    lo = np.minimum(np.minimum(a, b), c) - tol
    hi = np.maximum(np.maximum(a, b), c) + tol
    near = np.nonzero(np.all((lo <= p) & (p <= hi), axis=1))[0]
    if not len(near):
        return None
    q = _closest_on_triangles(p, a[near], b[near], c[near])
    dist = np.linalg.norm(q - p, axis=1)
    score = dist.copy()
    if normal is not None:
        n = np.asarray(normal, dtype=float).reshape(3)
        nn = float(np.linalg.norm(n))
        if nn > 0 and math.isfinite(nn):
            cross = np.cross(b[near] - a[near], c[near] - a[near])
            unit = cross / np.maximum(np.linalg.norm(cross, axis=1), 1e-300)[:, None]
            # a face turned away from the viewer's normal costs a little distance, never a near face's win
            score = dist + 0.1 * tol * (1.0 - np.abs(unit @ (n / nn)))
    best = int(np.argmin(score))
    if dist[best] > tol:
        return None
    return int(fm.label[near[best]])


def _n(v: float) -> str:
    v = float(v)
    if v >= 100:
        return f"{v:.0f}"
    return f"{v:.3g}"


def label(fm, k: int, names: Mapping[str, str] | None = None) -> str:
    """The chip's words for face k: its name as a person reads it and what it is - "Face 12 · round Ø20 mm",
    "Face 7 · flat 40 × 25 mm", "Part 2 face 5 · curved R3 mm", "Region 4 · flat 120 × 80 mm". `names`: the parts'
    own names (id -> name): a part with a real one is said by it, as the Parts list shows it ("Block face 5", NOTE-52)."""
    from meshpipeline.contracts.body_names import readable
    name = fm.names[k]
    head, sep, tail = name.rpartition("_Face_")
    if sep:
        who = f"{readable((names or {}).get(head)) or head.replace('_', ' ')} face {tail}"
    else:
        who = name.replace("_", " ")
    kind = fm.kind[k] if k < len(fm.kind) else ""
    r = float(fm.radius_mm[k])
    e1, e2 = (float(x) for x in fm.extent_mm[k])
    size = f"{_n(e1)} × {_n(e2)} mm"
    if kind == "plane" or (not kind and bool(fm.flat[k])):
        what = f"flat {size}"
    elif kind == "cylinder" and math.isfinite(r):
        what = f"round Ø{_n(2 * r)} mm"
    elif kind == "sphere" and math.isfinite(r):
        what = f"ball Ø{_n(2 * r)} mm"
    elif kind == "cone":
        what = f"tapered {size}"
    elif kind == "torus" and math.isfinite(r):
        what = f"rounded edge R{_n(r)} mm"
    elif math.isfinite(r):
        what = f"curved R{_n(r)} mm"
    else:
        what = f"curved {size}"
    return f"{who} · {what}"[:MAX_LABEL]


#: VER-mark14: the plain words for a face in a reply - "the round face, Ø6.35 mm" - never its number ("Face 27")
_PLAIN_KIND = {"flat": "flat face", "round": "round face", "ball": "ball-shaped face", "tapered": "tapered face",
               "rounded": "rounded edge", "curved": "curved face"}


def plain_label(text: str) -> str:
    """A face's label (`label`: "Face 27 · round Ø6.35 mm") in the words a reply uses: "the round face, Ø6.35 mm"
    ("the flat face, 40 × 25 mm", "the rounded edge, R3 mm"); the label as given when it is not one of ours."""
    s = str(text or "")
    _who, sep, what = s.partition(" · ")
    if not sep:
        return s
    word, _sp, rest = what.partition(" ")
    if word == "rounded" and rest.startswith("edge"):
        rest = rest[4:].strip()
    kind = _PLAIN_KIND.get(word)
    if not kind:
        return s
    return f"the {kind}, {rest}" if rest else f"the {kind}"


def signature(fm, k: int, *, scale: float = 1.0) -> dict:
    """What a run re-checks to know face k is still the face the user picked: its area, centre and normal, in the
    skin's unit (`scale` as in face_at)."""
    return {"area_m2": float(fm.area_m2[k]) * scale * scale,
            "centroid_m": [float(v) * scale for v in fm.centroid_m[k]],
            "normal": [float(v) for v in fm.normal[k]]}


def highlight(fm, k: int, *, scale: float = 1.0) -> tuple[np.ndarray, np.ndarray]:
    """Face k's own triangles for the viewer to tint: (points float32 (n, 3) in the skin's unit, tris uint32)."""
    sel = fm.tris[fm.label == k]
    used, local = np.unique(sel.ravel(), return_inverse=True)
    pts = fm.xyz[used].astype(np.float64) * scale
    return pts.astype(np.float32), local.reshape(-1, 3).astype(np.uint32)


def _b64(arr) -> str:
    return base64.b64encode(arr.tobytes()).decode("ascii")


def answer_at(fm, scale: float, point_m, normal, names_of) -> dict:
    """face_pick.face_at once the session's face map is read: the face under the click as the route answers it.
    `names_of`: the parts' own names, read only when the face is a part's (face_pick.part_names)."""
    from meshpipeline.cad import face_map as FM

    k = FM.face_at(fm, point_m, normal, scale=scale)
    if k is None:
        return {"id": None}
    pts, tris = FM.highlight(fm, k, scale=scale)
    names = names_of() if "_Face_" in fm.names[k] else {}
    return {"id": fm.names[k], "label": FM.label(fm, k, names), "sig": FM.signature(fm, k, scale=scale),
            "highlight": {"points_b64": _b64(pts), "tris_b64": _b64(tris), "units": "m"}}


def answer_among(fm, scale: float, point_m, names) -> dict:
    """face_pick.face_among once the session's face map is read."""
    import numpy as np

    from meshpipeline.cad import face_map as FM

    ks = [fm.names.index(str(n)) for n in names or () if str(n) in fm.names]
    try:
        p = np.asarray(point_m, dtype=float).reshape(3) / float(scale)
    except (TypeError, ValueError):
        return {"id": None}
    if not ks or not np.all(np.isfinite(p)):
        return {"id": None}
    xyz = fm.xyz.astype(float)
    best, best_d = None, float("inf")
    for k in ks:
        tris = fm.tris[fm.label == k]
        if not len(tris):
            continue
        q = FM._closest_on_triangles(p, xyz[tris[:, 0]], xyz[tris[:, 1]], xyz[tris[:, 2]])
        d = float(np.min(np.linalg.norm(q - p, axis=1)))
        if d < best_d:
            best, best_d = k, d
    if best is None:
        return {"id": None}
    pts, tris = FM.highlight(fm, best, scale=scale)
    return {"id": fm.names[best], "label": FM.label(fm, best), "sig": FM.signature(fm, best, scale=scale),
            "highlight": {"points_b64": _b64(pts), "tris_b64": _b64(tris), "units": "m"}}


# ------------------------------------------------------------------------------------------ the data wrappers ----
#: the arrays of a face map as plain lists, with their width (0: a flat list) and what each item is
_LISTS = (("xyz", 3, "float"), ("tris", 3, "int"), ("label", 0, "int"), ("names", 0, "str"), ("kind", 0, "str"),
          ("radius_mm", 0, "float"), ("area_m2", 0, "float"), ("centroid_m", 3, "float"), ("normal", 3, "float"),
          ("extent_mm", 2, "float"), ("flat", 0, "bool"))
_INT32 = 2 ** 31


def _of_kind(x, kind: str) -> bool:
    return type(x) is {"float": float, "int": int, "str": str, "bool": bool}[kind] and \
        (kind != "int" or -_INT32 <= x < _INT32)


def _map_of(face_map):
    """The FaceMap of arrays given as plain lists (rust/face-map-read's reading of a stored map), or None when they are
    not one's: every array present, of its own items and widths (floats as floats, indices as ints), the per-face
    arrays as long as the names, each triangle's corners and label in range, the unit a float and the basis a text."""
    from meshpipeline.cad.face_map import FaceMap

    if not isinstance(face_map, dict):
        return None
    got = {}
    for key, width, kind in _LISTS:
        rows = face_map.get(key)
        if not isinstance(rows, list):
            return None
        for row in rows:
            items = row if width else [row]
            if width and (not isinstance(row, list) or len(row) != width):
                return None
            if not all(_of_kind(x, kind) for x in items):
                return None
        got[key] = rows
    f = len(got["names"])
    if any(len(got[k]) != f for k in ("kind", "radius_mm", "area_m2", "centroid_m", "normal", "extent_mm", "flat")):
        return None
    if len(got["label"]) != len(got["tris"]) or not all(0 <= v < f for v in got["label"]):
        return None
    if not all(0 <= i < len(got["xyz"]) for t in got["tris"] for i in t):
        return None
    if type(face_map.get("scale_to_m")) is not float or type(face_map.get("basis")) is not str:
        return None
    return FaceMap(xyz=np.array(got["xyz"], dtype=np.float32).reshape(-1, 3),
                   tris=np.array(got["tris"], dtype=np.int32).reshape(-1, 3),
                   label=np.array(got["label"], dtype=np.int32), names=list(got["names"]), kind=list(got["kind"]),
                   radius_mm=np.array(got["radius_mm"], dtype=float), area_m2=np.array(got["area_m2"], dtype=float),
                   centroid_m=np.array(got["centroid_m"], dtype=float).reshape(-1, 3),
                   normal=np.array(got["normal"], dtype=float).reshape(-1, 3),
                   extent_mm=np.array(got["extent_mm"], dtype=float).reshape(-1, 2),
                   flat=np.array(got["flat"], dtype=bool), scale_to_m=face_map["scale_to_m"], basis=face_map["basis"])


def _three(v) -> bool:
    return isinstance(v, list) and len(v) == 3 and all(type(x) is float for x in v)


def _names(v) -> bool:
    return isinstance(v, dict) and all(type(k) is str and type(x) is str for k, x in v.items())


#: what a wrapper answers for arguments no route passes (a map that is not one, a point that is not three floats)
INVALID = "invalid"


def face_at_data(face_map: Any, scale: float, point_m: Any, normal: Any, part_names: Any) -> Any:
    """face_pick.face_at on a face map given as plain lists (`_map_of`), the click's point and normal as three floats
    (normal None for none) and the parts' own names (face_pick.part_names): the route's answer. INVALID for arguments
    no route passes."""
    fm = _map_of(face_map)
    if fm is None or not _three(point_m) or not (normal is None or _three(normal)) or not _names(part_names):
        return INVALID
    return answer_at(fm, scale, point_m, normal, lambda: part_names)


def face_among_data(face_map: Any, scale: float, point_m: Any, names: Any) -> Any:
    """face_pick.face_among on a face map given as plain lists, the click's point as three floats and the faces a
    drawn patch stands for (a list): the route's answer. INVALID for arguments no route passes."""
    fm = _map_of(face_map)
    if fm is None or not _three(point_m) or not isinstance(names, list):
        return INVALID
    return answer_among(fm, scale, point_m, names)


def label_data(face_map: Any, k: int, names: Any) -> Any:
    """label of face k of a face map given as plain lists, with the parts' own names (None for none). INVALID for a
    map that is not one, a face not on it, or names that are not texts."""
    fm = _map_of(face_map)
    if fm is None or not 0 <= k < len(fm.names) or not (names is None or _names(names)):
        return INVALID
    return label(fm, k, names)


def signature_data(face_map: Any, k: int, scale: float) -> Any:
    """signature of face k of a face map given as plain lists. INVALID for a map that is not one or a face not on it."""
    fm = _map_of(face_map)
    if fm is None or not 0 <= k < len(fm.names):
        return INVALID
    return signature(fm, k, scale=scale)


def plain_data(text: Any) -> str:
    """plain_label, for any value the caller passes."""
    return plain_label(text)


__all__ = ["face_among_data", "face_at_data", "label_data", "plain_data", "signature_data"]
