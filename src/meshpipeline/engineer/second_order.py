# Responsibility: the quadratic mesh of an FEA solid (10-node tetrahedra) made from the linear one, fast: gmsh curves the
#   curves and the faces onto the CAD as it always did, and the inside is made here.
# Boundaries: runs inside a gmsh child, after the shape passes. The mesh is the one gmsh's own setOrder makes, node for
#   node; it moves no corner. Volumes that hold anything but tetrahedra go to gmsh's own setOrder.
# Collaborates with: engineer/routes/gmsh_fea (the build's curving step), engineer/curved (frees what curving folded).
"""Why: gmsh's setOrder looks up every edge of every element in one table on one core, and a tetrahedral mesh has about seven
edges inside for each one on the skin that a CAD face really curves (22 Dec: 44 s on a 4-million-element assembly, 6.7 s of
the 8.3 s on a 250,000-element part went on straight edges). An inside edge's middle is the mean of its two ends, so
numpy makes them all at once."""
from __future__ import annotations

import logging

import numpy as np

from meshpipeline.engines.gmsh import as_one

logger = logging.getLogger(__name__)

TET4, TET10, TRI6, LINE3 = 4, 11, 9, 8
#: a 10-node tetrahedron's edges in gmsh's own node order (its nodes 4..9)
TET_EDGES = ((0, 1), (1, 2), (2, 0), (3, 0), (3, 2), (3, 1))
TRI_EDGES = ((0, 1), (1, 2), (2, 0))
#: gmsh's lines, triangles and quadrilaterals with middle nodes: (corners, the edge each middle node lies on)
_SIDES = {LINE3: (2, ((0, 1),)), TRI6: (3, TRI_EDGES), 16: (4, ((0, 1), (1, 2), (2, 3), (3, 0)))}


def _keys(a: np.ndarray, b: np.ndarray, base: int) -> np.ndarray:
    return np.minimum(a, b) * base + np.maximum(a, b)


def _skin_middles(mesh, base: int) -> tuple[np.ndarray, np.ndarray]:
    """(edge keys in order, their middle nodes) of every edge gmsh gave a middle node on a curve or a face."""
    keys, mids = [], []
    for kind, n, edges in ((TRI6, 6, TRI_EDGES), (LINE3, 3, ((0, 1),))):
        nodes = np.asarray(mesh.getElementsByType(kind)[1], dtype=np.int64).reshape(-1, n)
        corners = 3 if n == 6 else 2
        for k, (i, j) in enumerate(edges):
            keys.append(_keys(nodes[:, i], nodes[:, j], base))
            mids.append(nodes[:, corners + k])
    got, first = np.unique(np.concatenate(keys), return_index=True)
    return got, np.concatenate(mids)[first]


def curve(gmsh) -> dict[int, tuple[str, float, float]]:
    """The mesh made quadratic, its middle nodes on the CAD's curves and faces. gmsh works them out from where the two ends of
    an edge stand in the curve's or face's own parameters. A mesh from outside gmsh (a script's) has none, and can have a node
    filed on another curve than its element: gmsh died looking for them (22 Dec, a hinge: a segmentation fault). Then every
    edge is halved, and the middle put on the point nearest to it of the curve or face its element is on. So it is with faces or curves
    meshed as one: gmsh looked for the ends of the edges that run across them on faces they are not on, 18 s for 7,000 triangles, and put
    the middles elsewhere. The middle nodes
    with no place there, still on their straight edges because that point is further off than half the edge, which it is on no
    arc: {node: (the curve E or face F, how far off it is, how long the edge is)}, mm."""
    placed = [(d, t) for d in (1, 2) for _d, t in gmsh.model.getEntities(d) if "Discrete" not in gmsh.model.getType(d, t)]
    across: dict[tuple[int, int], dict[int, tuple[int, int]]] = {}
    for d, g in as_one.all_of(gmsh):
        on = {n: (d, t) for t in g for n in gmsh.model.mesh.getNodes(d, t)[0].tolist()}
        across.update({(d, t): on for t in g})
    if not across and not any(_unplaced(gmsh, d, t) for d, t in placed):
        make(gmsh)
        return {}
    straight(gmsh)
    return _onto(gmsh, placed, across)


def straight(gmsh) -> None:
    """The mesh made quadratic with every edge straight: the CAD is asked nothing."""
    was = gmsh.option.getNumber("Mesh.SecondOrderLinear")
    gmsh.option.setNumber("Mesh.SecondOrderLinear", 1)
    try:
        make(gmsh)
    finally:
        gmsh.option.setNumber("Mesh.SecondOrderLinear", was)


def _unplaced(gmsh, dim: int, tag: int) -> bool:
    """Whether a node of this curve or face has no parameters there."""
    nodes, _xyz, at = gmsh.model.mesh.getNodes(dim, tag, returnParametricCoord=True)
    return len(at) != dim * len(nodes)


def _onto(gmsh, placed: list[tuple[int, int]], across: dict[tuple[int, int], dict[int, tuple[int, int]]]) -> dict[int, tuple[str, float, float]]:
    """The middle nodes of the elements on these curves and faces, each put on the nearest point of its own (the curves
    first: an edge along one belongs to it). `across`: {one meshed with others as one: {a point on them: which it is on}}: an edge that
    ends on another of them has its middle on the nearest of the two."""
    mesh = gmsh.model.mesh
    tags, xyz, _ = mesh.getNodes()
    X = np.zeros((int(max(tags, default=0)) + 1, 3))
    X[np.asarray(tags, dtype=np.int64)] = np.asarray(xyz).reshape(-1, 3)
    done, off = np.zeros(len(X), dtype=bool), {}
    for d, t in placed:
        for kind, _tags, nodes in zip(*mesh.getElements(d, t), strict=True):
            if int(kind) not in _SIDES:
                continue
            corners, sides = _SIDES[int(kind)]
            T = np.asarray(nodes, dtype=np.int64).reshape(-1, corners + len(sides))
            rows = np.concatenate([T[:, [a, b, corners + k]] for k, (a, b) in enumerate(sides)])
            _m, first = np.unique(rows[:, 2], return_index=True)
            rows = rows[first][~done[rows[first][:, 2]]]
            if not len(rows):
                continue
            done[rows[:, 2]] = True
            a, b = X[rows[:, 0]], X[rows[:, 1]]
            mid = 0.5 * (a + b)
            near = np.asarray(gmsh.model.getClosestPoint(d, t, mid.ravel().tolist())[0], dtype=float).reshape(-1, 3)
            on = across.get((d, t), {})
            beside = [{on[n] for n in ends if n in on} - {(d, t)} for ends in rows[:, :2].tolist()] if on else []
            for e in sorted(set().union(*beside)):
                k = np.array([i for i, them in enumerate(beside) if e in them])
                there = np.asarray(gmsh.model.getClosestPoint(*e, mid[k].ravel().tolist())[0], dtype=float).reshape(-1, 3)
                nearer = np.linalg.norm(there - mid[k], axis=1) < np.linalg.norm(near[k] - mid[k], axis=1)
                near[k[nearer]] = there[nearer]
            away, long = np.linalg.norm(near - mid, axis=1), np.linalg.norm(b - a, axis=1)
            for n, x, w, e in zip(rows[:, 2].tolist(), near.tolist(), away.tolist(), long.tolist(), strict=True):
                if w <= 0.5 * e:
                    mesh.setNode(n, x, [])
                else:
                    off[n] = f"{'E' if d == 1 else 'F'}{t}", w, e
    return off


def make(gmsh) -> None:
    """The mesh made quadratic, on the CAD (or with straight sides, as Mesh.SecondOrderLinear says)."""
    mesh = gmsh.model.mesh
    vols = [v for _d, v in gmsh.model.getEntities(3)]
    held = {}
    for v in vols:
        kinds, tags, nodes = mesh.getElements(3, v)
        if any(int(k) != TET4 for k in kinds):
            held = {}
            break
        if len(kinds):
            held[v] = (np.asarray(tags[0]), np.asarray(nodes[0], dtype=np.int64).reshape(-1, 4))
    if not held:
        mesh.setOrder(2)
        return
    inside = {v: mesh.getNodes(3, v)[:2] for v in held}
    try:
        _fast(gmsh, held, inside)
    except Exception as exc:  # noqa: BLE001 - gmsh's own way, from the same linear mesh
        logger.warning("quadratic mesh: made by gmsh's own setOrder (%s)", str(exc)[:200])
        _linear_again(gmsh, held, inside)
        mesh.setOrder(2)


def _linear_again(gmsh, held, inside) -> None:
    """The linear mesh as it was before `_fast` stopped part way."""
    mesh = gmsh.model.mesh
    mesh.clear([(3, v) for v in held])
    was = gmsh.option.getNumber("Mesh.Renumber")
    gmsh.option.setNumber("Mesh.Renumber", 0)
    try:
        mesh.setOrder(1)
    finally:
        gmsh.option.setNumber("Mesh.Renumber", was)
    for v, (els, T) in held.items():
        tags, xyz = inside[v]
        if len(tags):
            mesh.addNodes(3, v, tags, xyz)
        mesh.addElementsByType(v, TET4, els, T.ravel())


def _fast(gmsh, held, inside) -> None:
    mesh = gmsh.model.mesh
    # (gmsh drops the inside nodes of a volume that holds no element: they are put back under the same numbers)
    for v in held:
        mesh.removeElements(3, v)
    was = gmsh.option.getNumber("Mesh.Renumber")
    gmsh.option.setNumber("Mesh.Renumber", 0)              # (the tetrahedra held here name their corners)
    try:
        mesh.setOrder(2)                                   # the curves and the faces, onto the CAD
    finally:
        gmsh.option.setNumber("Mesh.Renumber", was)
    for v, (tags, xyz) in inside.items():
        if len(tags) and not len(mesh.getNodes(3, v)[0]):
            mesh.addNodes(3, v, tags, xyz)
    nxt = int(mesh.getMaxNodeTag()) + 1
    skin, middle = _skin_middles(mesh, nxt)
    tags, xyz, _ = mesh.getNodes()
    X = np.zeros((nxt, 3))
    X[np.asarray(tags, dtype=np.int64)] = np.asarray(xyz).reshape(-1, 3)
    del tags, xyz
    # (volume by volume; an inside edge two volumes both hold - two corners they share, no face between - is one node)
    seen, seen_mid = np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64)
    free = nxt
    for v, (els, T) in held.items():
        on = np.column_stack([_keys(T[:, i], T[:, j], nxt) for i, j in TET_EDGES]).ravel()
        edges, at = np.unique(on, return_inverse=True)
        mids = np.zeros(len(edges), dtype=np.int64)
        for known, node in ((skin, middle), (seen, seen_mid)):
            if len(known):
                p = np.minimum(np.searchsorted(known, edges), len(known) - 1)
                hit = known[p] == edges
                mids[hit] = node[p[hit]]
        new = np.flatnonzero(mids == 0)
        mids[new] = np.arange(free, free + len(new))
        free += len(new)
        a, b = np.divmod(edges[new], nxt)
        if len(new):
            mesh.addNodes(3, v, mids[new], (0.5 * (X[a] + X[b])).ravel())
        mesh.addElementsByType(v, TET10, els, np.column_stack([T, mids[np.asarray(at).reshape(-1, 6)]]).ravel())
        if len(held) > 1 and len(new):
            seen, seen_mid = _joined(seen, seen_mid, edges[new], mids[new])


def _joined(a: np.ndarray, am: np.ndarray, b: np.ndarray, bm: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    keys = np.concatenate([a, b])
    order = np.argsort(keys, kind="stable")
    return keys[order], np.concatenate([am, bm])[order]
