# Responsibility: Quadratic elements that folded when their midside nodes went onto the CAD: only those are straightened,
#   every other element keeps following the CAD.
# Boundaries: runs inside a gmsh child on the built order-2 mesh; moves midside nodes only (never a corner, never the
#   connectivity).
# Collaborates with: engineer/routes/gmsh_fea.py (the build, which straightens the whole mesh when this cannot).
from __future__ import annotations

from typing import Any

import numpy as np

#: gmsh's element types with midside nodes this straightens: (corners, the edge each midside node lies on, in gmsh's order)
MIDSIDES = {
    11: (4, ((0, 1), (1, 2), (2, 0), (3, 0), (3, 2), (3, 1))),
    17: (8, ((0, 1), (0, 3), (0, 4), (1, 2), (1, 5), (2, 3), (2, 6), (3, 7), (4, 5), (4, 7), (5, 6), (6, 7))),
    18: (6, ((0, 1), (0, 2), (0, 3), (1, 2), (1, 4), (2, 5), (3, 4), (3, 5), (4, 5))),
    19: (5, ((0, 1), (0, 3), (0, 4), (1, 2), (1, 4), (2, 3), (2, 4), (3, 4))),
}
#: rounds of straightening: straightening an element can fold the one beside it, which is straightened in the next
MAX_ROUNDS = 12
#: an element curving left flatter than this is straightened with the folded ones (minSICN; a hair above folded is no
#: better to a solver, and it cost no volume on the round parts measured)
FLAT = 0.05


def _volumes(gmsh, kinds) -> dict[int, float]:
    """Each volume's size by its curved elements (signed inside one element, so a folded one still counts true)."""
    out: dict[int, float] = {}
    for kind in kinds:
        uvw, w = gmsh.model.mesh.getIntegrationPoints(kind, "Gauss4")
        for _d, v in gmsh.model.getEntities(3):
            if len(gmsh.model.mesh.getElementsByType(kind, v)[0]):
                det = np.asarray(gmsh.model.mesh.getJacobians(kind, uvw, v)[1]).reshape(-1, len(w))
                out[v] = out.get(v, 0.0) + abs(float((det @ np.asarray(w)).sum()))
    return out


def unfold(gmsh) -> dict[str, Any] | None:
    """The folded elements' midside nodes put back on the middle of their edges, round by round until none is folded.
    A volume that ends further from its curved size than all-straight nodes would leave it is straightened whole (a
    thin tube: the bore's nodes went straight, the outside stayed round, and the wall grew by 9%). None when nothing was
    folded; else {"folded": how many elements were at first, "straight": how many midside nodes were straightened, "of":
    every midside node, "whole": the volumes straightened whole, "left": the elements still folded (then the caller
    straightens all)}."""
    mesh = gmsh.model.mesh
    kinds = []
    for kind, (corners, edges) in MIDSIDES.items():
        tags, nodes = mesh.getElementsByType(kind)
        if len(tags):
            kinds.append((kind, np.asarray(tags), np.asarray(nodes, dtype=np.int64).reshape(len(tags), -1), corners, edges))
    if not kinds:
        return None

    def shapes(tags):
        return np.asarray(mesh.getElementQualities(tags, "minSICN"))

    folded = sum(int((shapes(tags) <= 0.0).sum()) for _k, tags, _n, _c, _e in kinds)
    if not folded:
        return None
    ntags, xyz, _ = mesh.getNodes()
    at = np.zeros((int(ntags.max()) + 1, 3))
    at[np.asarray(ntags, dtype=np.int64)] = np.asarray(xyz, dtype=float).reshape(-1, 3)
    middle: dict[int, np.ndarray] = {}
    for _k, _t, nodes, corners, edges in kinds:
        for k, (a, b) in enumerate(edges):
            mids, first = np.unique(nodes[:, corners + k], return_index=True)
            middle.update(zip(mids.tolist(), 0.5 * (at[nodes[first, a]] + at[nodes[first, b]]), strict=True))
    straight: set[int] = set()

    def put(mids, back: bool = False) -> None:
        for m in mids:
            mesh.setNode(m, (at[m] if back else middle[m]).tolist(), [])

    def settle() -> int:
        """The folded and the flat straightened till none is left that can be; how many are still folded."""
        for i in range(MAX_ROUNDS + 1):
            left, go = 0, set()
            for _k, tags, nodes, corners, _e in kinds:
                q = shapes(tags)
                left += int((q <= 0.0).sum())
                go |= set(nodes[q <= FLAT][:, corners:].ravel().tolist())
            go -= straight
            if not go or i == MAX_ROUNDS:
                return left
            put(go)
            straight.update(go)
        return left

    names = [k[0] for k in kinds]
    true = _volumes(gmsh, names)
    left = settle()
    now = _volumes(gmsh, names)
    rest = set(middle) - straight
    put(rest)
    flat = _volumes(gmsh, names)
    put(rest, back=True)
    whole = [v for v in true if abs(now[v] - true[v]) > abs(flat[v] - true[v]) + 1e-9 * true[v]]
    if whole:
        go: set[int] = set()
        for v in whole:
            for kind, _t, _n, corners, _e in kinds:
                nodes = np.asarray(mesh.getElementsByType(kind, v)[1], dtype=np.int64)
                go |= set(nodes.reshape(-1, corners + len(MIDSIDES[kind][1]))[:, corners:].ravel().tolist())
        put(go - straight)
        straight |= go
        left = settle()
    return {"folded": folded, "straight": len(straight), "of": len(middle), "whole": len(whole), "left": left}
