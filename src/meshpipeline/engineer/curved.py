# Responsibility: THE CURVED ELEMENTS OF A QUADRATIC MESH: which of them are folded, where each one is and how far it is
#   folded, and what can be done to their middle nodes (laid straight, or put where a script says).
# Boundaries: runs inside a gmsh child on the built order-2 mesh; moves middle nodes only (never a corner, never the
#   connectivity). It measures and does what it is told (engineer/curve_spot says what, and to which elements).
# Collaborates with: engineer/curve_spot.py (the step that stops and its fixes).
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from meshpipeline.engineer.gmsh_prep import SAME_POINT

#: gmsh's element types with middle nodes: (name, corners, the edge each middle node lies on, in gmsh's order)
MIDSIDES = {
    11: ("tetrahedra", 4, ((0, 1), (1, 2), (2, 0), (3, 0), (3, 2), (3, 1))),
    17: ("hexahedra", 8, ((0, 1), (0, 3), (0, 4), (1, 2), (1, 5), (2, 3), (2, 6), (3, 7), (4, 5), (4, 7), (5, 6), (6, 7))),
    18: ("prisms", 6, ((0, 1), (0, 2), (0, 3), (1, 2), (1, 4), (2, 5), (3, 4), (3, 5), (4, 5))),
    19: ("pyramids", 5, ((0, 1), (0, 3), (0, 4), (1, 2), (1, 4), (2, 3), (2, 4), (3, 4))),
}
#: the triangles that close a tetrahedron, for whether it reaches into a place
_SIDES = {4: ((0, 1, 2), (0, 1, 3), (0, 2, 3), (1, 2, 3)),
          8: ((0, 1, 2), (0, 2, 3), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)),
          6: ((0, 1, 2), (3, 4, 5), (0, 1, 4), (0, 4, 3), (1, 2, 5), (1, 5, 4), (2, 0, 3), (2, 3, 5)),
          5: ((0, 1, 2), (0, 2, 3), (0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4))}
#: elements whose volume is worked out at a time
_CHUNK = 200_000


def worst(gmsh) -> float | None:
    """The worst shape (minSICN) of the solid elements as they stand, None when there are none. 0 or less: folded."""
    mesh = gmsh.model.mesh
    got = [float(np.min(mesh.getElementQualities(tags, "minSICN")))
           for tags in (mesh.getElementsByType(k)[0] for k in mesh.getElementTypes(3)) if len(tags)]
    return min(got, default=None)


def _thick(C: np.ndarray) -> float:
    """How thick a tetrahedron is with straight edges (mm): its height over the largest of its faces, below 0 inside out."""
    a, b, c = C[1:] - C[0]
    return float(np.linalg.det(C[1:] - C[0])) / (max(float(np.linalg.norm(np.cross(*s))) for s in ((a, b), (b, c), (c, a), (b - a, c - a))) or 1.0)


@dataclass
class Kind:
    """The curved elements of one kind: `shape` their minSICN, `part` the volume each is in."""
    number: int
    name: str
    corners: int
    edges: np.ndarray
    tags: np.ndarray
    nodes: np.ndarray
    part: np.ndarray
    shape: np.ndarray


class Curved:
    """Every curved solid element of the model, and where its nodes stand (`X`, by node number)."""

    def __init__(self, gmsh, off: dict[int, tuple[str, float, float]] | None = None):
        #: the middle nodes with no place on their curve or face (second_order.curve), until something is done about them
        self.gmsh, self.kinds, self.off = gmsh, [], dict(off or {})
        mesh = gmsh.model.mesh
        for number, (name, corners, edges) in MIDSIDES.items():
            rows = [(v, *mesh.getElementsByType(number, v)) for _d, v in gmsh.model.getEntities(3)]
            rows = [(v, np.asarray(t), np.asarray(n, dtype=np.int64).reshape(len(t), -1)) for v, t, n in rows if len(t)]
            if rows:
                tags = np.concatenate([t for _v, t, _n in rows])
                self.kinds.append(Kind(number, name, corners, np.array(edges), tags, np.concatenate([n for _v, _t, n in rows]),
                                       np.concatenate([np.full(len(t), v) for v, t, _n in rows]),
                                       np.array(mesh.getElementQualities(tags, "minSICN"))))
        tags, xyz, _ = mesh.getNodes()
        self.X = np.zeros((int(max(tags, default=0)) + 1, 3))
        self.X[np.asarray(tags, dtype=np.int64)] = np.asarray(xyz, dtype=float).reshape(-1, 3)
        self.middle = np.zeros(len(self.X), dtype=bool)
        self.straight = self.X.copy()           # (where each middle node stands with its edge straight)
        for k in self.kinds:
            for i, (a, b) in enumerate(k.edges):
                m = k.nodes[:, k.corners + i]
                self.straight[m], self.middle[m] = 0.5 * (self.X[k.nodes[:, a]] + self.X[k.nodes[:, b]]), True

    def __len__(self) -> int:
        return sum(len(k.tags) for k in self.kinds)

    def folded(self) -> int:
        return sum(int((k.shape <= 0).sum()) for k in self.kinds)

    def wrong(self) -> list[np.ndarray]:
        """The elements that are folded or have a middle node with no place, a True for each."""
        loose = np.zeros(len(self.X), dtype=bool)
        loose[list(self.off)] = True
        return [(k.shape <= 0) | loose[k.nodes[:, k.corners:]].any(axis=1) for k in self.kinds]

    def nowhere(self) -> list[np.ndarray]:
        return [np.zeros(len(k.tags), dtype=bool) for k in self.kinds]

    # --------------------------------------------------------------------------------------------- where they are folded
    def places(self) -> list[dict[str, Any]]:
        """Every wrong element, the worst first: its middle, the part and the CAD faces its middle nodes stand on, its
        shape, and the middle node furthest from its straight edge (how far, and how long that edge is); for one with a
        middle node that has no place, the curve or face it should be on and how far away that is."""
        out: list[dict[str, Any]] = []
        on: dict[int, list[int]] = {}
        for k, wrong in zip(self.kinds, self.wrong(), strict=True):
            for i in np.flatnonzero(wrong).tolist():
                C, mids = self.X[k.nodes[i, :k.corners]], k.nodes[i, k.corners:]
                a, b = C[k.edges[:, 0]], C[k.edges[:, 1]]
                long, off = np.linalg.norm(b - a, axis=1), np.linalg.norm(self.X[mids] - 0.5 * (a + b), axis=1)
                w = int(off.argmax())
                flat = k.corners == 4 and _thick(C) <= SAME_POINT
                out.append({**self._row(k, i, on), "across_mm": float(f"{long.max():.4g}"),
                            "curved_edge_mm": float(f"{long[w]:.4g}"), "off_straight_mm": float(f"{off[w]:.4g}"),
                            **({"folded_with_straight_edges": True} if flat else {}),
                            **({"no_place_on": sorted({r[0] for r in none}), "away_mm": float(f"{max(r[1] for r in none):.4g}")}
                               if (none := [self.off[m] for m in mids.tolist() if m in self.off]) else {})})
        return sorted(out, key=lambda r: r["shape"])

    def _row(self, k: Kind, i: int, on: dict[int, list[int]]) -> dict[str, Any]:
        """One element: its middle, its part, the faces its middle nodes stand on and its shape."""
        return {"at_mm": [round(float(x), 4) for x in self.X[k.nodes[i, :k.corners]].mean(axis=0)], "part": f"P{int(k.part[i])}",
                "faces": sorted({f"F{f}" for m in k.nodes[i, k.corners:].tolist() for f in self._faces(m, on)}, key=lambda f: int(f[1:])),
                "shape": float(f"{k.shape[i]:.4g}")}

    def _faces(self, node: int, on: dict[int, list[int]]) -> list[int]:
        if node not in on:
            _x, _p, dim, tag = self.gmsh.model.mesh.getNode(node)
            on[node] = [int(tag)] if dim == 2 else [int(f) for f in self.gmsh.model.getAdjacencies(1, tag)[0]] if dim == 1 else []
        return on[node]

    # -------------------------------------------------------------------------------------------- the elements of a place
    def within(self, area: Any, parts: list[int]) -> list[np.ndarray]:
        """The elements of an area (fix_args.Area) and these parts, a True for each. A place with no radius is the element
        whose middle is nearest; so is a ball or a box smaller than the element round it."""
        from meshpipeline.cad.nearest_triangle import into
        pick = self.nowhere()
        for k, go in zip(self.kinds, pick, strict=True):
            go |= np.isin(k.part, parts)
        lone = [list(p) for p in area.at]
        for ball, box in [(b, None) for b in area.balls] + [(None, b) for b in area.boxes]:
            lo, hi = (np.subtract(ball[:3], ball[3]), np.add(ball[:3], ball[3])) if ball else (np.array(box[:3]), np.array(box[3:]))
            any_ = False
            for k, go in zip(self.kinds, pick, strict=True):
                C = self.X[k.nodes[:, :k.corners]]
                near = np.flatnonzero(((C.min(axis=1) <= hi) & (C.max(axis=1) >= lo)).all(axis=1))
                sides = np.array(_SIDES[k.corners])
                hit = into(C[near][:, sides].reshape(-1, 3, 3), **({"balls": [ball]} if ball else {"boxes": [box]}))
                hit = near[hit.reshape(len(near), len(sides)).any(axis=1)]
                go[hit], any_ = True, any_ or bool(len(hit))
            if not any_:
                lone.append(list(ball[:3] if ball else (lo + hi) / 2))
        for p in lone:
            far = [np.linalg.norm(self.X[k.nodes[:, :k.corners]].mean(axis=1) - p, axis=1) for k in self.kinds]
            at = min(range(len(far)), key=lambda j: far[j].min())
            pick[at][int(far[at].argmin())] = True
        for f in (int(f[1:]) for f in area.faces):
            inner, all_ = (np.zeros(len(self.X), dtype=bool) for _ in range(2))
            inner[np.asarray(self.gmsh.model.mesh.getNodes(2, f)[0], dtype=np.int64)] = True
            all_[np.asarray(self.gmsh.model.mesh.getNodes(2, f, includeBoundary=True)[0], dtype=np.int64)] = True
            for k, go in zip(self.kinds, pick, strict=True):
                mids = k.nodes[:, k.corners:]
                go |= inner[mids].any(axis=1) | (all_[mids].sum(axis=1) >= 3)
        return pick

    # ------------------------------------------------------------------------------------------------ what is done to them
    def lay_straight(self, pick: list[np.ndarray], beside: bool) -> dict[str, Any]:
        """The middle nodes of these elements put on the middle of their edges. `beside`: an element that folds because of
        it is laid straight too, and so on until none does. {"elements", "beside": how many of each, "nodes": the middle
        nodes that moved, "of": those that were off their straight edge, "furthest_mm", "which": a True for each element}."""
        bent = self.middle & (np.abs(self.X - self.straight).max(axis=1) > 1e-12 * float(np.abs(self.X).max()))
        first, laid = sum(int(p.sum()) for p in pick), np.zeros(len(self.X), dtype=bool)
        done, moved, furthest = [p.copy() for p in pick], 0, 0.0
        while True:
            for k, p in zip(self.kinds, pick, strict=True):
                laid[k.nodes[p][:, k.corners:]] = True
            go = np.flatnonzero(laid & bent)
            if len(go):
                furthest = max(furthest, float(np.linalg.norm(self.X[go] - self.straight[go], axis=1).max()))
                moved += len(go)
                self.put(go, self.straight[go])
                bent[go] = False
            pick = [(k.shape <= 0) & ~d for k, d in zip(self.kinds, done, strict=True)]
            if not beside or not any(p.any() for p in pick):
                break
            for d, p in zip(done, pick, strict=True):
                d |= p
        self.off = {n: r for n, r in self.off.items() if not laid[n]}
        return {"elements": first, "beside": sum(int(d.sum()) for d in done) - first, "nodes": moved,
                "of": moved + int(bent.sum()), "furthest_mm": furthest, "which": done}

    def finish(self) -> dict[str, Any]:
        """CURVING'S OWN FINISHING: the elements that are folded on the CAD keep straight edges, and no other. {} when there are
        none; else what is known of them: how many of how many, how far their middle nodes stand off the part's own surface, and
        each one with its part, faces, size, shape as it is now and its own mm off, the furthest first. `at_mm` is the node of it
        that stands furthest off, never a place inside the part; `middle_mm` is the element's own middle."""
        was, off, wrong = self.X.copy(), dict(self.off), self.wrong()
        if not any(p.any() for p in wrong):
            return {}
        got = self.lay_straight(wrong, beside=True)
        most = {n: float(np.linalg.norm(self.X[n] - was[n])) for n in np.flatnonzero((self.X != was).any(axis=1)).tolist()}
        away = self._from_the_part({**most, **{n: r[1] for n, r in off.items()}})        # (`off`: never on the CAD, moved by nothing)
        rows: list[dict[str, Any]] = []
        on: dict[int, list[int]] = {}
        for k, laid in zip(self.kinds, got["which"], strict=True):
            for i in np.flatnonzero(laid).tolist():
                C, mids = self.X[k.nodes[i, :k.corners]], k.nodes[i, k.corners:]
                row = self._row(k, i, on)
                skin = [n for n in mids.tolist() if on[n]] or mids.tolist()
                far = max(skin, key=lambda n: away[n])
                rows.append({**row, "middle_mm": row["at_mm"], "at_mm": [round(float(x), 4) for x in self.X[far]],
                             "off_the_cad_mm": float(f"{away[far]:.4g}"),
                             "size_mm": float(f"{np.linalg.norm(C[k.edges[:, 1]] - C[k.edges[:, 0]], axis=1).mean():.4g}")})
        return {"elements": len(rows), "of": len(self), "off_the_cad_mm": max(r["off_the_cad_mm"] for r in rows),
                "places": sorted(rows, key=lambda r: -r["off_the_cad_mm"]), "was": was}

    def _from_the_part(self, nodes: dict[int, float]) -> np.ndarray:
        """How far these nodes stand from the surface of the part they are on (mm, by node number); `nodes`: each with the most it
        can be. NEVER HOW FAR THEY MOVED, NOR HOW FAR THEIR CURVE IS (22 Dec: 11 mm told on a hinge where gmsh had thrown a node along
        its face; 0.39 mm told on a triangle file for a node 0.39 mm along the wall from the line between two faces and 0.006 mm
        off the wall)."""
        model, out = self.gmsh.model, np.zeros(len(self.X))
        on: dict[tuple[int, int], list[int]] = {}
        for n in nodes:
            _x, _p, dim, tag = model.mesh.getNode(n)
            if dim in (1, 2):
                on.setdefault((int(dim), int(tag)), []).append(n)
        boxes: dict[tuple[int, int], np.ndarray] = {}
        for (d, t), these in on.items():
            X, best = self.X[these], np.array([nodes[n] for n in these])
            own = [t] if d == 2 else [int(f) for f in model.getAdjacencies(1, t)[0]]
            parts = {int(v) for f in own for v in model.getAdjacencies(2, f)[0]}
            rest = sorted({int(f) for v in parts for f in model.getAdjacencies(3, v)[1]} - set(own))
            for e in [(d, t), *((2, f) for f in own if (2, f) != (d, t)), *((2, f) for f in rest)]:
                if e not in boxes:
                    boxes[e] = np.array(model.getBoundingBox(*e)).reshape(2, 3)
                lo, hi = boxes[e]
                # (a face read from triangles has the box of its mesh, which can be short of it: looked at up to twice as far)
                near = np.arange(len(X)) if e == (d, t) else np.flatnonzero(
                    np.linalg.norm(np.maximum(np.maximum(lo - X, X - hi), 0.0), axis=1) < 2.0 * best)
                if len(near):
                    best[near] = np.minimum(best[near], self._to(*e, X[near]))
            out[these] = best
        return out

    def _to(self, dim: int, tag: int, X: np.ndarray) -> np.ndarray:
        """How far these points are from a curve or a face, inf where gmsh gives no nearest point on it. A CAD face's is the
        nearest of the surface it was cut from, so one outside its edges is none."""
        model, out = self.gmsh.model, np.full(len(X), np.inf)
        try:
            near = np.asarray(model.getClosestPoint(dim, tag, X.ravel().tolist())[0], dtype=float).reshape(-1, 3)
            whole = dim == 1 or "Discrete" in model.getType(2, tag)
            there = np.array([whole or model.isInside(2, tag, p) > 0 for p in near.tolist()], dtype=bool)
            out[there] = np.linalg.norm(near - X, axis=1)[there]
        except Exception:  # noqa: BLE001 - gmsh has none there
            return np.full(len(X), np.inf)
        return out

    def put(self, nodes: np.ndarray, to: np.ndarray) -> None:
        """These nodes put there, and the shape of every element that has one read again."""
        for n, x in zip(nodes.tolist(), np.asarray(to, dtype=float).tolist(), strict=True):
            self.gmsh.model.mesh.setNode(n, x, [])
        self.X[nodes] = to
        there = np.zeros(len(self.X), dtype=bool)
        there[nodes] = True
        for k in self.kinds:
            on = np.flatnonzero(there[k.nodes[:, k.corners:]].any(axis=1))
            if len(on):
                k.shape[on] = self.gmsh.model.mesh.getElementQualities(k.tags[on], "minSICN")

    def grown(self, was: np.ndarray) -> dict[int, float]:
        """What each part's volume changed by (mm3) since its nodes stood at `was`, by the elements a node of which moved."""
        moved, out = (self.X != was).any(axis=1), {}
        for k in self.kinds:
            on = moved[k.nodes].any(axis=1)
            for v in np.unique(k.part[on]).tolist():
                these = k.nodes[on & (k.part == v)]
                out[v] = out.get(v, 0.0) + abs(self._volume(k.number, these, self.X)) - abs(self._volume(k.number, these, was))
        return out

    def _volume(self, kind: int, nodes: np.ndarray, X: np.ndarray) -> float:
        mesh = self.gmsh.model.mesh
        uvw, w = mesh.getIntegrationPoints(kind, "Gauss4")
        grad = np.asarray(mesh.getBasisFunctions(kind, uvw, "GradLagrange")[1]).reshape(len(w), nodes.shape[1], 3)
        total = 0.0
        for i in range(0, len(nodes), _CHUNK):
            J = np.einsum("pni,enj->epij", grad, X[nodes[i:i + _CHUNK]], optimize=True)
            total += float((np.linalg.det(J) @ np.asarray(w)).sum())
        return total
