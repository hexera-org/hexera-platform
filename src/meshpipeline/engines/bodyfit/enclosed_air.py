# Responsibility: For flow round a body (LAD-cfd-tmp63), the rooms inside the body that the outside air reaches only through
# openings a few wall cells wide: measured and told (how many, where, their volume, the openings' width). Never cut out.
# Owns: the voxel reading of the air round the wall (rooms behind narrow necks, never a thin slot without a room), the
# record and its words.
# Boundaries: reads the wall surface only; no cell is taken out of the mesh here (22 Dec: a room's cells were taken out of
# a finished, sound mesh - 148,669 of a blower's 1,805,800, the air between half of its blades - and nobody was told).
# Collaborates with: engines/bodyfit/runner.py (one call on a finished mesh).
from __future__ import annotations

import time
from pathlib import Path

import numpy as np

RULE = "LAD-cfd-tmp63"
#: an opening narrower than this many wall cells has too few cells across it to resolve the flow through it. Probed on the CAD at the run's wall cell (lab, 5 Dec): a hollow blade with
#: holes in its tip 8 rooms (4 cm3) at 2 cells, 11 (30 cm3) at 3; a hollow truck body 0 at 2, 1 (4 cm3) at 3; three
#: solid controls (a heat sink's fins, a manifold, a body model) none at 2 or 3
OPENING_CELLS = 3.0
#: the voxel edge, a share of the wall cell
VOXEL_SHARE = 0.5
#: never more voxels than this: the voxel is made coarser (the openings' bound is said with the voxel used)
VOXELS_MAX = 60_000_000
#: a room counts when its core (past the necks' closing) holds at least this many voxels
ROOM_MIN_VOXELS = 8
#: at most this many rooms are named with their place
PLACES = 8


def _surface_voxels(tris: np.ndarray, lo: np.ndarray, h: float, shape: tuple) -> np.ndarray:
    """Voxels the wall triangles (n, 3, 3) pass through, sampled at h / 2 on every triangle."""
    S = np.zeros(shape, bool)
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    L = np.max(np.stack([np.linalg.norm(b - a, axis=1), np.linalg.norm(c - b, axis=1), np.linalg.norm(a - c, axis=1)]),
               axis=0)
    n = np.maximum(1, np.ceil(L / (0.5 * h))).astype(np.int64)
    for k in np.unique(n):
        sel = n == k
        u, v = np.meshgrid(np.arange(k + 1), np.arange(k + 1), indexing="ij")
        keep = (u + v) <= k
        u, v = u[keep] / k, v[keep] / k
        p = (a[sel, None, :] * (1 - u - v)[None, :, None] + b[sel, None, :] * u[None, :, None]
             + c[sel, None, :] * v[None, :, None]).reshape(-1, 3)
        ijk = np.clip(np.floor((p - lo) / h).astype(np.int64), 0, np.array(shape) - 1)
        S[ijk[:, 0], ijk[:, 1], ijk[:, 2]] = True
    return S


def sealed_width_mm(wrap_rec: dict | None) -> float | None:
    """The width an opening is told under, on a wrapped wall: the wrap's sealed gap (its stage
    record's "sealed_gap_mm", 2 x the wrap size; the smallest-gap step's when it held finer); None when not wrapped.
    The same reading as the wall stage's cad/alpha_wrap/enclosed.sealed_width_mm."""
    if not isinstance(wrap_rec, dict):
        return None
    g = wrap_rec.get("gap")
    gap: dict = g if isinstance(g, dict) else {}
    for v in (gap.get("sealed_gap_mm"), wrap_rec.get("sealed_gap_mm")):
        if v is not None and float(v) > 0:
            return float(v)
    return None


def rooms(tris_mm: np.ndarray, wall_mm: float, floor: tuple | None = None, opening_mm: float | None = None) -> dict:
    """The voxel reading: {"h", "lo", "enclosed" (bool grid), "rooms", "opening_mm", "volume_mm3",
    "places": [{"at_mm", "volume_mm3"}], the largest first}. `floor`: (axis, mm,
    up) of a body on the ground - the floor is a wall too, and nothing under it is air. `opening_mm`: the width under
    which an opening is told (a wrapped wall's sealed width); else OPENING_CELLS wall cells."""
    from scipy import ndimage
    lo0, hi0 = tris_mm.reshape(-1, 3).min(0), tris_mm.reshape(-1, 3).max(0)
    r_mm = 0.5 * (float(opening_mm) if opening_mm else OPENING_CELLS * wall_mm)
    # at least four voxels across the closing radius (the wall's own voxels eat about one a side), never coarser than
    # half the wall cell
    h = min(VOXEL_SHARE * wall_mm, 0.25 * r_mm)
    while True:
        pad = r_mm + 3 * h
        lo, hi = lo0 - pad, hi0 + pad
        shape = tuple(int(x) for x in np.ceil((hi - lo) / h) + 1)
        if int(np.prod(shape)) <= VOXELS_MAX:
            break
        h *= 1.26
    S = _surface_voxels(tris_mm, lo, h, shape)
    if floor is not None:
        ax, at, up = int(floor[0]), float(floor[1]), int(floor[2])
        k = int(np.clip(np.floor((at - lo[ax]) / h), 0, shape[ax] - 1))
        sl: list = [slice(None)] * 3
        sl[ax] = slice(0, k + 1) if up > 0 else slice(k, None)
        S[tuple(sl)] = True
    r = max(1, int(round(r_mm / h)))
    ball = ndimage.generate_binary_structure(3, 1)
    D = ndimage.binary_dilation(S, ball, iterations=r)
    lab0, _n0 = ndimage.label(~S)
    border = np.unique(np.concatenate([lab0[0].ravel(), lab0[-1].ravel(), lab0[:, 0].ravel(), lab0[:, -1].ravel(),
                                       lab0[:, :, 0].ravel(), lab0[:, :, -1].ravel()]))
    A0 = np.isin(lab0, border[border > 0])
    lab1, n1 = ndimage.label(~D)
    b1 = np.unique(np.concatenate([lab1[0].ravel(), lab1[-1].ravel(), lab1[:, 0].ravel(), lab1[:, -1].ravel(),
                                   lab1[:, :, 0].ravel(), lab1[:, :, -1].ravel()]))
    outside1 = np.isin(lab1, b1[b1 > 0])
    # a room: a core of air the necks' closing left apart from the outside, inside the air the outside reaches
    sizes = np.bincount(lab1.ravel(), minlength=n1 + 1)
    in_air = np.bincount(lab1[A0].ravel(), minlength=n1 + 1) > 0
    outer = set(b1.tolist())
    room_ids = [i for i in range(1, n1 + 1) if i not in outer and in_air[i] and sizes[i] >= ROOM_MIN_VOXELS]
    out = {"h": h, "lo": lo, "rooms": len(room_ids), "opening_mm": round(2 * r * h, 3), "enclosed": None,
           "volume_mm3": 0.0, "places": []}
    if not room_ids:
        return out
    R = np.isin(lab1, room_ids)
    grow_room = ndimage.binary_dilation(R, ball, iterations=r + 1)
    grow_out = ndimage.binary_dilation(outside1, ball, iterations=r + 1)
    E = A0 & grow_room & ~grow_out
    out.update(enclosed=E, volume_mm3=round(float(E.sum()) * h ** 3, 1))
    # each room's place: the voxel of it farthest from its walls (a point in the air, never in the metal between)
    deep = ndimage.distance_transform_edt(R)
    at = ndimage.maximum_position(deep, lab1, room_ids)
    rows: list[dict] = [{"at_mm": [round(float(x), 3) for x in lo + (np.array(p) + 0.5) * h],
             "volume_mm3": round(float(sizes[i]) * h ** 3, 1)} for i, p in zip(room_ids, at, strict=True)]
    out["places"] = sorted(rows, key=lambda x: -x["volume_mm3"])[:PLACES]
    return out


def measure(ws: Path, spec: dict, wrap_rec: dict | None = None) -> dict:
    """LAD-cfd-tmp63: the rooms of this external mesh's wall that the outside air reaches only through narrow openings, as
    facts: {"rooms", "opening_mm", "width_from", "volume_mm3", "places", "words"}. The mesh keeps every cell of them."""
    from meshpipeline.engines.bodyfit import bodyfit_mesh as BM
    t0 = time.monotonic()
    V, T = BM._read_wall(ws)
    sealed = sealed_width_mm(wrap_rec) if spec.get("wrapped") else None
    got = rooms(V[T], float(spec["wall_m"]) * BM.MM, BM.floor_mm(spec) if spec.get("ground") else None, sealed)
    rec = {"rule": RULE, "rooms": got["rooms"], "opening_mm": got["opening_mm"], "opening_cells": OPENING_CELLS,
           "voxel_mm": round(got["h"], 4), "volume_mm3": got["volume_mm3"], "places": got["places"],
           "width_from": "the wrap's sealed width" if sealed else f"{OPENING_CELLS:g} wall cells"}
    rec["words"] = words(rec)
    rec["seconds"] = round(time.monotonic() - t0, 1)
    return rec


def words(rec: dict) -> str:
    """LAD-cfd-tmp63 in plain words (beside the wall stage's enclosed_words, in its shape)."""
    n = int((rec or {}).get("rooms") or 0)
    if not n:
        return ""
    return (f"{n} space{'s' if n != 1 else ''} inside the body {'are' if n != 1 else 'is'} reached only through openings "
            f"narrower than {float(rec['opening_mm']):.3g} mm ({rec.get('width_from') or 'a few wall cells'}); "
            f"{'they are' if n != 1 else 'it is'} meshed like the rest of the air.")


__all__ = ["OPENING_CELLS", "RULE", "measure", "rooms", "sealed_width_mm", "words"]
