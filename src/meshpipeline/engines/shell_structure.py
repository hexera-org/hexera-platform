# Responsibility: Measure how STRUCTURED a shell mesh is - the look an engineer's hand-made mesh has: interior nodes
# with four quads round them, quads near rectangular, element edges running along the nearest boundary, and a ring of
# quads round each hole - so a change to the mesher is judged by numbers, not by eye (SHMESH-44). The run uses
# `holes`; the whole read-out (`measure`) lives with the tests in tests/shell_structure_measure.py.
# Boundaries: pure numpy (+ scipy's KD-tree). It meshes nothing and changes nothing.
# Collaborates with: engines/shell_mesh.py (the mesh), engines/gmsh/shell_adapter.py (writes it into the record).
from __future__ import annotations

import numpy as np

from meshpipeline.engines.shell_mesh import ShellMesh

#: a free-edge loop is a hole's circle when its nodes lie within CIRCLE_TOL of their mean distance from its centre
#: and in one plane (within the same share of the radius)
CIRCLE_TOL = 0.02
#: a hole has a RING when every element touching its circle is a quad lying on it by one edge, and the quads' far
#: corners lie on one circle (within RING_TOL of its radius)
RING_TOL = 0.10


def _edges(mesh: ShellMesh) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Every element edge once: (sorted node pairs (m, 2), how many elements use each, for each element corner-edge
    its index into the pairs)."""
    parts = []
    for conn in (mesh.quads, mesh.trias):
        if len(conn):
            parts.append(np.stack([conn, np.roll(conn, -1, axis=1)], axis=2).reshape(-1, 2))
    if not parts:
        return np.zeros((0, 2), dtype=np.int64), np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64)
    raw = np.sort(np.vstack(parts), axis=1)
    pairs, inverse, counts = np.unique(raw, axis=0, return_inverse=True, return_counts=True)
    return pairs, counts, inverse.ravel()


def _loops(pairs: np.ndarray) -> list[list[int]]:
    """Closed node loops of a set of edges where every node has exactly two of them (others skipped)."""
    nbr: dict[int, list[int]] = {}
    for a, b in pairs.tolist():
        nbr.setdefault(a, []).append(b)
        nbr.setdefault(b, []).append(a)
    seen: set[int] = set()
    out: list[list[int]] = []
    for start in sorted(nbr):
        if start in seen or len(nbr[start]) != 2:
            continue
        loop, prev, cur, ok = [start], -1, start, True
        seen.add(start)
        while True:
            nxt = [v for v in nbr[cur] if v != prev]
            if len(nbr[cur]) != 2 or not nxt:
                ok = False
                break
            prev, cur = cur, nxt[0]
            if cur == start:
                break
            if cur in seen:
                ok = False
                break
            seen.add(cur)
            loop.append(cur)
        if ok and len(loop) >= 3:
            out.append(loop)
    return out


def _circle(xyz: np.ndarray) -> tuple[np.ndarray, float, np.ndarray] | None:
    """(centre, radius, normal) of points on a circle, else None."""
    c0 = xyz.mean(axis=0)
    _u, _s, vt = np.linalg.svd(xyz - c0, full_matrices=False)
    n = vt[2]
    # the centre: a least-squares circle in the loop's plane (its nodes need not be evenly spaced)
    xy = np.column_stack([(xyz - c0) @ vt[0], (xyz - c0) @ vt[1]])
    sol, *_r = np.linalg.lstsq(np.column_stack([2 * xy, np.ones(len(xy))]), (xy ** 2).sum(axis=1), rcond=None)
    c = c0 + sol[0] * vt[0] + sol[1] * vt[1]
    rel = xyz - c
    r = np.linalg.norm(rel, axis=1)
    rm = float(r.mean())
    if rm <= 0 or float(np.abs(r - rm).max()) > CIRCLE_TOL * rm or float(np.abs(rel @ n).max()) > CIRCLE_TOL * rm:
        return None
    return c, rm, n


#: SHMESH-51: the whole rings of quads round a hole are counted out to this many
RINGS_MAX = 4


def _ring_loops(loop: list[int], conns: list, node_els: dict[int, list[int]]) -> list[list[int]]:
    """SHMESH-51: the outer nodes of each whole ring of quads round a hole, out from it: a ring is as many quads as the
    hole has edges, each on the loop inside it by one edge (two corners side by side on it), their other corners one
    closed loop of as many nodes, which the next ring starts from."""
    on = set(loop)
    used: set[int] = set()
    n = len(loop)
    out: list[list[int]] = []
    while len(out) < RINGS_MAX:
        touching = sorted({e for v in on for e in node_els.get(v, []) if e not in used})
        if len(touching) != n:
            break
        far: dict[int, int] = {}
        ok = True
        for e in touching:
            conn = conns[e].tolist()
            ins = [i for i, v in enumerate(conn) if v in on]
            if len(conn) != 4 or len(ins) != 2 or (ins[1] - ins[0]) % 4 not in (1, 3):
                ok = False
                break
            for v in conn:
                if v not in on:
                    far[v] = far.get(v, 0) + 1
        if not ok or len(far) != n or any(c != 2 for c in far.values()):
            break
        used.update(touching)
        on = set(far)
        out.append(sorted(far))
    return out


def round_bands(mesh: ShellMesh) -> dict[int, tuple[np.ndarray, float, float]]:
    """{node: (its hole's centre, the least and most distance from it)} for every node of a ring round a hole: within
    them the ring stays a ring by the measure that counts it (RING_TOL), wherever its nodes move."""
    out: dict[int, tuple[np.ndarray, float, float]] = {}
    for h in holes(mesh, nodes=True):
        c = np.asarray(h["centre"], dtype=float)
        for ring in h["ring_nodes"]:
            rr = np.linalg.norm(mesh.xyz[ring] - c, axis=1)
            mid = 0.5 * float(rr.max() + rr.min())
            half = max(0.5 * float(rr.max() - rr.min()), 0.5 * RING_TOL * mid * (1.0 - 0.5 * RING_TOL))
            for v in ring:
                out[int(v)] = (c, mid - half, mid + half)
    return out


def holes(mesh: ShellMesh, pairs: np.ndarray | None = None, counts: np.ndarray | None = None,
          nodes: bool = False) -> list[dict]:
    """Every hole of the mesh - a free-edge loop that is a circle - with: its diameter (mm), the elements round it,
    and whether they make a RING (a washer): each a quad on the hole by one edge, nothing touching it by a corner
    alone, the quads' far corners on one circle (its diameter too); SHMESH-51: `rings`, the whole rings of quads
    round it (_ring_loops; `nodes`: their nodes too, `ring_nodes`)."""
    if pairs is None or counts is None:
        pairs, counts, _inv = _edges(mesh)
    free = pairs[counts == 1]
    out: list[dict] = []
    if not len(free):
        return out
    nq = len(mesh.quads)
    # each node's elements
    conns = mesh.elements()
    node_els: dict[int, list[int]] = {}
    for e, conn in enumerate(conns):
        for v in conn.tolist():
            node_els.setdefault(v, []).append(e)
    for loop in _loops(free):
        got = _circle(mesh.xyz[loop])
        if got is None:
            continue
        c, r, n = got
        on = set(loop)
        touching = sorted({e for v in loop for e in node_els.get(v, [])})
        ring = len(touching) == len(loop)
        far: list[int] = []
        for e in touching:
            conn = conns[e].tolist()
            k = sum(1 for v in conn if v in on)
            if e >= nq or k != 2:
                ring = False
                continue
            far += [v for v in conn if v not in on]
        outer = None
        if ring and far:
            rr = np.linalg.norm(mesh.xyz[sorted(set(far))] - c, axis=1)
            ring = float(rr.max() - rr.min()) <= RING_TOL * float(rr.mean())
            outer = 2.0 * float(rr.mean())
        out.append({"centre": [float(f"{x:.6g}") for x in c], "diameter_mm": float(f"{2 * r:.4g}"),
                    "around": len(loop), "elements": len(touching), "ring": bool(ring),
                    "ring_diameter_mm": float(f"{outer:.4g}") if ring and outer else None,
                    "rings": len(_ring_loops(loop, conns, node_els)) if ring else 0,
                    **({"ring_nodes": _ring_loops(loop, conns, node_els) if ring else []} if nodes else {})})
    return sorted(out, key=lambda h: (h["centre"], h["diameter_mm"]))


__all__ = ["holes", "round_bands"]
