# Responsibility: A CAD edge that lies on a face without that face being split along it is given to the face, so both
#   sides are meshed with the same nodes there.
# Boundaries: runs inside a gmsh child, after the load and before the surface mesh. It never changes the CAD or a number:
#   gmsh only embeds the edge in the face's mesh. A part with no such edge is left exactly as it was.
# Collaborates with: engineer/gmsh_prep (which bodies are filled together), engineer/routes/gmsh_fea (the build).
"""Why: a notch whose corner just reaches the outside wall, a pipe's end on the bend beside it, a blade root on its hub.
The edge lies exactly on the other face, the CAD has no split there, and the two are meshed as if they never met: the
face's triangles pass over the edge at any size. The volume mesher then stops ("a segment and a facet intersect") or
crashes (mesh hunt, 22 Dec: a folding chair, two pipe fittings, a propeller; none of the parts that mesh had one)."""
from __future__ import annotations

from typing import Any

import numpy as np

#: an edge lies on a face when it is nearer than this share of the part's diagonal, all along
ON_SHARE = 1e-6
#: points looked at along the edge, its ends left out (an end may well be a corner of the face)
POINTS = 5
#: an edge this many times nearer the face's own outline than that is the outline's, drawn twice: not inside the face
OUTLINE_X = 10.0


def find(gmsh) -> list[tuple[int, int]]:
    """(edge, face) for every edge of the volumes that lies inside a face it does not bound, the two filled in the same
    volume step."""
    from meshpipeline.engineer.gmsh_prep import mesh_groups

    model = gmsh.model
    faces = [t for _d, t in model.getEntities(2) if len(model.getAdjacencies(2, t)[0])]
    if not faces or any(model.getType(2, f) == "Discrete surface" for f in faces):
        return []
    x = model.getBoundingBox(-1, -1)
    tol = ON_SHARE * float(np.linalg.norm(np.subtract(x[3:], x[:3])))
    box = np.array([model.getBoundingBox(2, f) for f in faces])
    of = {v: i for i, g in enumerate(mesh_groups(gmsh)) for v in g}
    group = {f: {of.get(int(v)) for v in model.getAdjacencies(2, f)[0]} for f in faces}
    outline = {f: {abs(c) for _d, c in model.getBoundary([(2, f)], combined=False, oriented=False)} for f in faces}
    bounds: dict[int, set[int]] = {}
    for f, cs in outline.items():
        for c in cs:
            bounds.setdefault(c, set()).add(f)

    def off(dim: int, tag: int, p: np.ndarray) -> np.ndarray:
        near = np.array(model.getClosestPoint(dim, tag, p.ravel().tolist())[0]).reshape(-1, 3)
        return np.linalg.norm(near - p, axis=1)

    out = []
    for c, mine in sorted(bounds.items()):
        lo, hi = model.getParametrizationBounds(1, c)
        u = np.linspace(lo[0], hi[0], POINTS + 2)[1:-1]
        p = np.array(model.getValue(1, c, u.tolist())).reshape(-1, 3)
        mid = p[POINTS // 2:POINTS // 2 + 1]
        where = set().union(*(group[f] for f in mine))
        near = (box[:, :3] <= p.min(axis=0) + tol).all(axis=1) & (box[:, 3:] >= p.max(axis=0) - tol).all(axis=1)
        for k in np.flatnonzero(near):
            f = faces[k]
            if f in mine or not where & group[f] or off(2, f, mid)[0] > tol or off(2, f, p).max() > tol:
                continue
            if not all(model.isInside(2, f, q.tolist()) for q in p):
                continue
            if any(off(1, o, p).min() < OUTLINE_X * tol for o in outline[f]):
                continue
            out.append((c, f))
    return out


def share(gmsh) -> dict[str, Any] | None:
    """Every such edge embedded in the face it lies on. None when there is none; else {"edges", "faces", "words"}. Never
    raises: an edge that could not be looked at is left as drawn."""
    try:
        pairs = find(gmsh)
        for c, f in pairs:
            gmsh.model.mesh.embed(1, [c], 2, f)
    except Exception as exc:  # noqa: BLE001 - LOCAL FIX, NEVER FATAL: meshed as drawn
        print(f"touching edges not looked for: {exc}")
        return None
    if not pairs:
        return None
    n, faces = len({c for c, _f in pairs}), sorted({f for _c, f in pairs})
    named = ", ".join(f"F{f}" for f in faces[:4]) + (f" and {len(faces) - 4} more" if len(faces) > 4 else "")
    return {"edges": n, "faces": faces, "words": (
        f"{n} edge{'s' if n != 1 else ''} of this part lie{'' if n != 1 else 's'} on a face that the CAD does not split "
        f"there ({named}): the mesh shares its nodes along {'them' if n != 1 else 'it'}, so the two sides meet")}
