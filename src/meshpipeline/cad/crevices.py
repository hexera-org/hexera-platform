# Responsibility: The slits of a staged fluid that are far too narrow for any cell (a step of a hundredth of a millimetre
# between two faces, the clearance of a fitted pin) shut where they open into the passage, the rest of the wall as drawn.
# Boundaries: geometry only, no model call; manifold3d does the cutting (its result is always closed). None when there is
# nothing to shut, when the library is missing, or when shutting would part openings a flow can pass between now, close
# something of any size, or not come out closed: the fluid then stays as it was staged, never a stop.
# Collaborates with: engines/netgen/staging.py and engines/vmtk/lumen_staging.py (call it with the staged patches and tell
# what was shut).
from __future__ import annotations

import logging
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

#: a slit is a crevice under this share of the narrowest opening's width: the flow through a slit goes with the cube of its
#: width, so next to the passage it carries under a hundred-thousandth, and the cells across it (12 at least) would be a
#: six-hundredth of the opening (mesh hunt, 22 Dec: three real parts were sized by slits of 0.004 to 0.02 mm - 8 million
#: cells, or none at all in 45 minutes)
CREVICE_SHARE = 1.0 / 50.0
#: no more of the fluid than this may go with the crevices: past it they are part of the passage
VOLUME_SHARE = 0.02
#: the strip a slit leaves at its mouth is drawn together when no wider than this share of the opening (wider, it is a
#: strip of the wall about it, and drawing it together would cut the corners off every round opening)
DRAWN_SHARE = 1.0 / 1000.0
#: a triangle partly over a crevice is halved this often to find where it begins
SPLITS = 5
#: more pieces of wall than this are not looked at (the cut's work grows with them)
PIECES_MAX = 60_000

#: where a triangle is looked at (its corners' weights): its middle, and near each corner and side
_AT = np.array([[1 / 3, 1 / 3, 1 / 3], [.9, .05, .05], [.05, .9, .05], [.05, .05, .9], [.48, .48, .04], [.04, .48, .48],
                [.48, .04, .48]])


def _normals(p: np.ndarray) -> np.ndarray:
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    return n / np.maximum(np.linalg.norm(n, axis=1), 1e-300)[:, None]


def _widths(tree, faces_out: np.ndarray, is_wall: np.ndarray, p: np.ndarray, out: np.ndarray, reach: float) -> np.ndarray:
    """(triangles, looks) the fluid's width straight in from each triangle, inf where no wall faces it within `reach`."""
    import vtk

    got = np.full((len(p), len(_AT)), np.inf)
    pts, ids = vtk.vtkPoints(), vtk.vtkIdList()
    at = np.einsum("lk,tkx->tlx", _AT, p)
    for t in range(len(p)):
        away = -out[t]
        for k in range(len(_AT)):
            a = at[t, k] + 1e-4 * reach * away
            tree.IntersectWithLine(a, at[t, k] + reach * away, pts, ids)
            far = [(float(np.linalg.norm(np.array(pts.GetPoint(i)) - at[t, k])), ids.GetId(i))
                   for i in range(pts.GetNumberOfPoints())]
            if far:
                d, c = min(far)
                if is_wall[c] and float(faces_out[c] @ away) > 0.5:
                    got[t, k] = d
    return got


def _narrow(tree, wall: np.ndarray, faces_out: np.ndarray, is_wall: np.ndarray, reach: float
            ) -> tuple[np.ndarray, np.ndarray]:
    """(triangles over a crevice, its width there): the wall's triangles, those partly over one halved."""
    kept, wide, todo = [], [], wall
    for level in range(SPLITS + 1):
        if not len(todo) or len(todo) > PIECES_MAX:
            break
        w = _widths(tree, faces_out, is_wall, todo, _normals(todo), reach)
        over = np.isfinite(w)
        whole = over.all(axis=1)
        kept.append(todo[whole])
        wide.append(w[whole].max(axis=1))
        part = todo[over.any(axis=1) & ~whole] if level < SPLITS else todo[:0]
        m = 0.5 * (part + np.roll(part, -1, axis=1))                        # (ab, bc, ca)
        todo = np.concatenate([np.stack(q, axis=1) for q in (
            (part[:, 0], m[:, 0], m[:, 2]), (m[:, 0], part[:, 1], m[:, 1]), (m[:, 2], m[:, 1], part[:, 2]),
            (m[:, 0], m[:, 1], m[:, 2]))]) if len(part) else part
    return (np.concatenate(kept), np.concatenate(wide)) if kept else (wall[:0], np.zeros(0))


def _plugs(M, p: np.ndarray, width: np.ndarray, spare: float) -> list[Any]:
    """One prism over each triangle, through the slit and a little into the metal both sides. Neighbours on one smooth wall
    lean alike at the corners they share, so no fluid is left between them."""
    n = _normals(p)
    key = np.round(p.reshape(-1, 3) / max(spare * 1e-3, 1e-12)).astype(np.int64)
    _u, at = np.unique(key, axis=0, return_inverse=True)
    at = np.asarray(at).reshape(-1, 3)
    beside: dict[int, list[int]] = {}
    for t, row in enumerate(at.tolist()):
        for v in row:
            beside.setdefault(v, []).append(t)
    area = 0.5 * np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)
    out = []
    for t in range(len(p)):
        corners = np.empty((6, 3))
        for k in range(3):
            near = [o for o in beside[int(at[t, k])] if n[o] @ n[t] > 0.9]
            lean = (n[near] * area[near, None]).sum(axis=0)
            lean = lean / max(float(np.linalg.norm(lean)), 1e-300)
            corners[k] = p[t, k] + spare * lean                              # (into the metal behind)
            corners[k + 3] = p[t, k] - (float(width[near].max()) + spare) * lean
        # (the corners' hull: across a round hole the lines from one side cross at its axis, and the prism turns inside out)
        h = M.Manifold.hull_points(corners).to_mesh64()
        f = np.asarray(h.tri_verts)
        if len(f):
            out.append(M.Manifold(M.Mesh64(np.asarray(h.vert_properties)[:, :3], f, face_id=np.zeros(len(f), np.uint64))))
    return out


def _one_body(M, cut, close: float):
    """The cut fluid with the steps of under `close` along the plugs' edges drawn together: the library keeps every edge
    between two bodies it was cut from, so it is handed back as one body first."""
    m = cut.to_mesh64()
    one = M.Manifold(M.Mesh64(np.asarray(m.vert_properties)[:, :3], np.asarray(m.tri_verts), face_id=np.asarray(m.face_id)))
    if one.status() != M.Error.NoError:
        return cut
    got = one.simplify(close)
    return got if got.status() == M.Error.NoError and abs(got.volume() / cut.volume() - 1.0) < 1e-3 else cut


def _openings(solid) -> frozenset[int]:
    return frozenset(np.unique(np.asarray(solid.to_mesh64().face_id)).tolist()) - {0}


def shut(solids: dict[str, np.ndarray], wall: str, opening: float, *, width: float = 0.0) -> dict[str, Any] | None:
    """{"solids": every patch's triangles with the crevices shut, "count", "width" the widest of them, "volume_share" of the
    fluid that went, "at" a place in the largest}, lengths in the triangles' own unit. `solids`: the closed fluid boundary,
    (n, 3, 3) per patch, `wall` its wall; `opening`: the narrowest opening's width; `width`: what a crevice is under, where the
    mesher's own smallest cells are wider than CREVICE_SHARE of it (a blind hole under two of them across is a dent in the wall
    that no surface mesh can follow)."""
    try:
        import manifold3d as M
    except ImportError:
        logger.warning("crevices: manifold3d is not installed; they are left as drawn")
        return None
    try:
        return _shut(M, solids, wall, max(CREVICE_SHARE * float(opening), float(width)))
    except Exception:  # noqa: BLE001 - LOCAL FIX, NEVER FATAL: the fluid as it was staged
        logger.warning("crevices: not shut, the fluid is meshed as staged", exc_info=True)
        return None


def _shut(M, solids: dict[str, np.ndarray], wall: str, unit: float) -> dict[str, Any] | None:
    import pyvista as pv
    import vtk

    names = [wall, *sorted(k for k in solids if k != wall and len(solids[k]))]
    if not unit > 0.0 or not len(solids.get(wall, ())):
        return None
    # (in units of the widest crevice, about its own place: vtk finds no wall 0.00002 m away, its tolerance is 0.01)
    tris = np.concatenate([np.asarray(solids[k], dtype=float).reshape(-1, 3, 3) for k in names])
    origin = tris.reshape(-1, 3).min(axis=0)
    tris, reach = (tris - origin) / unit, 1.0
    patch = np.concatenate([np.full(len(solids[k]), i, np.uint64) for i, k in enumerate(names)])
    pts, f = np.unique(tris.reshape(-1, 3), axis=0, return_inverse=True)
    f = np.asarray(f).reshape(-1, 3)
    ok = (f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 2] != f[:, 0])
    f, patch = f[ok], patch[ok]
    if float(np.einsum("ij,ij->i", pts[f[:, 0]], np.cross(pts[f[:, 1]], pts[f[:, 2]])).sum()) < 0.0:
        f = f[:, ::-1]
    fluid = M.Manifold(M.Mesh64(pts, f.astype(np.uint64), face_id=patch))
    if fluid.status() != M.Error.NoError or fluid.volume() <= 0.0:
        logger.info("crevices: the staged fluid is not one closed skin (%s); not looked at", fluid.status())
        return None
    skin = pv.PolyData(pts, np.hstack([np.full((len(f), 1), 3), f]).ravel())
    tree = vtk.vtkOBBTree()
    tree.SetDataSet(skin)
    tree.SetTolerance(1e-6)
    tree.BuildLocator()
    p = pts[f]
    over, width = _narrow(tree, p[patch == 0], _normals(p), patch == 0, reach)
    if not len(over):
        return None
    spare = 0.1 * float(width.max())
    plug = M.Manifold.batch_boolean(_plugs(M, over, width, spare), M.OpType.Add)
    close = min(1.05 * float(width.max()), DRAWN_SHARE / CREVICE_SHARE)
    left = _one_body(M, (fluid - plug).simplify(close), close)
    before = [_openings(s) for s in fluid.decompose()]
    after = [(s, _openings(s)) for s in left.decompose()]
    if any(b and not any(b <= a for _s, a in after) for b in before):
        logger.info("crevices: one of them is the only way between two openings; left as drawn")
        return None
    keep = [s for s, a in after if a]
    went = 1.0 - sum(s.volume() for s in keep) / fluid.volume()
    if not keep or not -1e-3 <= went <= VOLUME_SHARE:
        logger.info("crevices: shutting them would take %.1f%% of the fluid; left as drawn", 100.0 * went)
        return None
    out: dict[str, list[np.ndarray]] = {k: [] for k in names}
    for s in keep:
        m = s.to_mesh64()
        q, own = np.asarray(m.vert_properties)[:, :3][np.asarray(m.tri_verts).astype(int)], np.asarray(m.face_id)
        q = q * unit + origin
        for i, k in enumerate(names):
            out[k].append(q[own == i])
    got = {k: np.concatenate(v) for k, v in out.items()}
    if any(not len(got[k]) for k in names):
        return None
    big = int(np.argmax(0.5 * np.linalg.norm(np.cross(over[:, 1] - over[:, 0], over[:, 2] - over[:, 0]), axis=1)))
    return {"solids": got, "count": len(plug.decompose()), "width": float(width.max()) * unit, "volume_share": max(went, 0.0),
            "at": (over[big].mean(axis=0) * unit + origin).tolist()}


__all__ = ["CREVICE_SHARE", "shut"]
