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


#: elements whose volume is worked out at a time
_CHUNK = 200_000


def _signed(gmsh, kind: int, nodes: np.ndarray, X: np.ndarray) -> float:
    """The signed volume of these curved elements, their nodes standing at X."""
    mesh = gmsh.model.mesh
    uvw, w = mesh.getIntegrationPoints(kind, "Gauss4")
    grad = np.asarray(mesh.getBasisFunctions(kind, uvw, "GradLagrange")[1]).reshape(len(w), nodes.shape[1], 3)
    total = 0.0
    for i in range(0, len(nodes), _CHUNK):
        J = np.einsum("pni,enj->epij", grad, X[nodes[i:i + _CHUNK]], optimize=True)
        total += float((np.linalg.det(J) @ np.asarray(w)).sum())
    return total


def unfold(gmsh) -> dict[str, Any] | None:
    """The folded elements' midside nodes put back on the middle of their edges, round by round until none is folded.
    A volume that ends further from its curved size than all-straight nodes would leave it is straightened whole (a
    thin tube: the bore's nodes went straight, the outside stayed round, and the wall grew by 9%). None when nothing was
    folded; else {"folded": how many elements were at first, "straight": how many midside nodes were straightened, "of":
    every midside node, "whole": the volumes straightened whole, "left": the elements still folded (then the caller
    straightens all), "worst": the worst shape (minSICN) of each kind now}.

    Only what can differ is worked on (22 Dec: a minute of a two-million-element build went on moving every midside node
    to and fro and measuring the whole mesh again): an element whose midside nodes already lie on the middle of its
    edges, nearly all of them inside a part, has the same volume curved or straight, and an element none of whose nodes
    moved has the shape it had."""
    mesh = gmsh.model.mesh
    kinds = []
    for kind, (corners, edges) in MIDSIDES.items():
        rows = []
        for _d, v in gmsh.model.getEntities(3):
            tags, nodes = mesh.getElementsByType(kind, v)
            if len(tags):
                rows.append((np.asarray(tags), np.asarray(nodes, dtype=np.int64).reshape(len(tags), -1),
                             np.full(len(tags), v)))
        if rows:
            tags, nodes, own = (np.concatenate([r[i] for r in rows]) for i in range(3))
            q = np.array(mesh.getElementQualities(tags, "minSICN"))
            kinds.append((kind, tags, nodes, own, corners, edges, q))
    folded = sum(int((k[-1] <= 0.0).sum()) for k in kinds)
    if not folded:
        return None
    ntags, xyz, _ = mesh.getNodes()
    at = np.zeros((int(ntags.max()) + 1, 3))
    at[np.asarray(ntags, dtype=np.int64)] = np.asarray(xyz, dtype=float).reshape(-1, 3)
    middle, is_mid = at.copy(), np.zeros(len(at), dtype=bool)
    for _k, _t, nodes, _o, corners, edges, _q in kinds:
        for k, (a, b) in enumerate(edges):
            middle[nodes[:, corners + k]] = 0.5 * (at[nodes[:, a]] + at[nodes[:, b]])
            is_mid[nodes[:, corners + k]] = True
    off = np.abs(at - middle).max(axis=1) > 1e-12 * float(np.abs(at).max())     # (the nodes curving really moved)
    straight = np.zeros(len(at), dtype=bool)

    def put(go: np.ndarray) -> None:
        for m in np.flatnonzero(go & off).tolist():
            mesh.setNode(m, middle[m].tolist(), [])
        straight[go] = True
        for _k, tags, nodes, _o, corners, _e, q in kinds:
            on = np.flatnonzero((go & off)[nodes[:, corners:]].any(axis=1))
            if len(on):
                q[on] = mesh.getElementQualities(tags[on], "minSICN")

    def settle() -> int:
        """The folded and the flat straightened till none is left that can be; how many are still folded."""
        for i in range(MAX_ROUNDS + 1):
            left, go = 0, np.zeros(len(at), dtype=bool)
            for _k, _t, nodes, _o, corners, _e, q in kinds:
                left += int((q <= 0.0).sum())
                go[nodes[q <= FLAT][:, corners:]] = True
            go &= ~straight
            if not go.any() or i == MAX_ROUNDS:
                return left
            put(go)
        return left

    left = settle()
    now_at = np.where(straight[:, None], middle, at)
    whole = []
    for v in {int(v) for k in kinds for v in np.unique(k[3])}:
        true = now = flat = 0.0
        for kind, _t, nodes, own, corners, _e, _q in kinds:
            bent = nodes[(own == v) & off[nodes[:, corners:]].any(axis=1)]
            if len(bent):
                # (one kind may be numbered inside out: its size counts, as it always did)
                sa, sb, sc = (_signed(gmsh, kind, bent, X) for X in (at, now_at, middle))
                true, now, flat = true + abs(sa), now + abs(sb), flat + abs(sc)
        if abs(now - true) > abs(flat - true) + 1e-9 * true:
            whole.append(v)
    if whole:
        go = np.zeros(len(at), dtype=bool)
        for _k, _t, nodes, own, corners, _e, _q in kinds:
            go[nodes[np.isin(own, whole)][:, corners:]] = True
        put(go & ~straight)
        left = settle()
    return {"folded": folded, "straight": int(straight.sum()), "of": int(is_mid.sum()), "whole": len(whole),
            "left": left, "worst": {k[0]: float(k[-1].min()) for k in kinds}}
