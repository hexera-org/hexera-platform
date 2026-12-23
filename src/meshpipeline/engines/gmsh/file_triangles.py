# Responsibility: THE PART A TRIANGLE FILE HOLDS, AS A FIX AT ONE SPOT OF A FINISHED MESH ASKS IT (the pipeline's step 9): new
#   nodes on the surface are put on the file's own triangles, as those of a CAD part are put on its faces.
# Owns: FileTriangles, which answers what fea_region_tools.Cad answers (faces, project, project_curve, curve_between), and the
#   flat pieces of a file that is one face (pieces).
# Boundaries: the triangles, faces and curves are the scene's (engineer/gmsh_facts.scene_facts keeps every triangle of such a
#   file), under the numbers the mesh carries; gmsh is not asked, so the file is not read and split into faces again. It
#   moves no node itself and holds no limit.
# Collaborates with: engines/gmsh/fea_region_tools.py, cell_script.py and local_window.py (they ask it), engineer/routes/
#   gmsh_fea.py (a rework picks it), cad/nearest_triangle.py.
"""A TRIANGLE FILE, ASKED LIKE A CAD.

gmsh gives the nearest place on a face read from triangles only where it could make a geometry on them. A file it could
not split into faces stays one face without one, and there it answered with a place on the far side of the part (22 Dec:
60 mm away on a bar 60 mm long): every size asked at a spot of such a mesh failed in the fill.

Such a mesh wears the file's own triangles as its skin, and one face tells no tool where the part folds. What it is made of
does: each flat piece of the file stands for a face and each fold between two for a curve, so a new node stays in its piece
or on its fold and the skin stays the file's, to the last digit."""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path

import numpy as np

from meshpipeline.cad.nearest_triangle import Ready

#: an STL keeps its numbers in single precision: what lies within a few of its last digits is the same place
LAST_DIGITS = 4 * float(np.finfo(np.float32).eps)


class FileTriangles:
    """The file's triangles (`X`, `T`, the face `F` of each) and curves (`curves`: the faces each one bounds; `L`, `Lc`: some
    points along each, and whose they are), in millimetres. Points come and go in metres."""

    def __init__(self, X: np.ndarray, T: np.ndarray, F: np.ndarray, curves: Mapping[int, Iterable[int]] | None = None,
                 L: np.ndarray | None = None, Lc: np.ndarray | None = None):
        self._X = np.asarray(X, float).reshape(-1, 3) * 1e-3
        self._T, self._F = np.asarray(T, np.int64).reshape(-1, 3), np.asarray(F, np.int64).reshape(-1)
        self.faces = {int(f) for f in np.unique(self._F)}
        self._bounds: dict[int, set[int]] = {f: set() for f in self.faces}
        self._between = {int(c): {int(f) for f in fs} for c, fs in (curves or {}).items()}
        for c, fs in self._between.items():
            for f in fs & self.faces:
                self._bounds[f].add(c)
        self._along = (np.asarray(L if L is not None else (), float).reshape(-1, 3) * 1e-3,
                       np.asarray(Lc if Lc is not None else (), np.int64).reshape(-1))
        self._ready: dict[int, Ready] = {}
        self._lines: dict[int, np.ndarray] = {}
        self._edges: tuple[np.ndarray, np.ndarray] | None = None
        self._flat: _Flat | None = None

    def close(self) -> None:
        """Nothing is open."""

    def project(self, face: int, P: np.ndarray) -> np.ndarray:
        """The points P (n, 3) put on the triangles of face (or flat piece) `face`, each at the nearest place on them."""
        P = np.asarray(P, float).reshape(-1, 3)
        f = int(face)
        if self._flat is not None and f >= self._flat.first:
            return self._flat.on_piece(f, P)
        if not len(P) or f not in self.faces:
            return P.copy()
        if f not in self._ready:
            self._ready[f] = Ready(self._X[self._T[self._F == f]])
        return self._ready[f].near(P)[2]

    def project_curve(self, curve: int, P: np.ndarray) -> np.ndarray:
        """The points P (n, 3) put on the file's own edges along the curve (or fold) `curve`."""
        P = np.asarray(P, float).reshape(-1, 3)
        S = self._flat.folds[int(curve)] if self._flat is not None and int(curve) in self._flat.folds else \
            self._edges_of(int(curve))
        if not len(P) or not len(S):
            return P.copy()
        return np.array([_on(S, p) for p in P])

    def curve_between(self, fa: int, fb: int, p: np.ndarray) -> int | None:
        """The curve faces `fa` and `fb` meet along nearest the point p (the fold, of two flat pieces); None when they
        share none."""
        if self._flat is not None and min(int(fa), int(fb)) >= self._flat.first:
            return self._flat.fold(int(fa), int(fb))
        both = sorted(self._bounds.get(int(fa), set()) & self._bounds.get(int(fb), set()))
        if len(both) < 2:
            return both[0] if both else None
        p = np.asarray(p, float).reshape(3)
        return both[int(np.argmin([float(np.linalg.norm(self.project_curve(c, p)[0] - p)) for c in both]))]

    def pieces(self, X: np.ndarray, T: np.ndarray, tag: np.ndarray) -> np.ndarray:
        """The flat piece of the file each surface triangle T (of the nodes X) of a mesh lies in, for its face `tag`: of a
        file that is one face, where the mesh wears the file's own triangles. Else the faces as they are."""
        if len(self.faces) != 1 or not len(T) or not np.isin(tag, list(self.faces)).all():
            return tag
        if self._flat is None:
            self._flat = _Flat(self._X, self._T, max(self.faces) + 1, max([0, *self._between]) + 1)
        f = next(iter(self.faces))
        self.project(f, X[T[:1, 0]])                     # (its triangles sorted once)
        far, on, _place = self._ready[f].near(X[T].mean(axis=1))
        off = np.abs(np.einsum("ijk,ik->ij", X[T] - self._flat.at[on][:, None], self._flat.normal[on])).max(axis=1)
        return self._flat.piece[on] if max(far.max(), off.max()) <= self._flat.same else tag

    def _edges_of(self, curve: int) -> np.ndarray:
        """The edges (n, 2, 3) of the file's triangles a curve runs along: those between its two faces, and where several
        curves run between the same two, the ones nearer its own points than any other's."""
        if curve in self._lines:
            return self._lines[curve]
        fs = sorted(self._between.get(curve, set()))
        if len(fs) != 2:                         # (a curve a face closes on by itself: its own points say where it is)
            got = self._drawn(curve)
        else:
            E, sides = self._edges_between()
            got = self._X[E[(sides == fs).all(axis=1)]]
            rivals = [c for c, other in self._between.items() if other == set(fs)]
            if len(rivals) > 1 and len(got):
                mid, far = got.mean(axis=1), np.full((len(rivals), len(got)), np.inf)
                for k, c in enumerate(rivals):
                    if len(S := self._drawn(c)):
                        far[k] = [np.linalg.norm(_on(S, m) - m) for m in mid]
                got = got[np.argmin(far, axis=0) == rivals.index(curve)]
        self._lines[curve] = got
        return got

    def _drawn(self, curve: int) -> np.ndarray:
        """A curve as the scene draws it: the steps (n, 2, 3) between its points."""
        at = self._along[0][self._along[1] == curve]
        return np.stack([at[:-1], at[1:]], axis=1) if len(at) > 1 else np.zeros((0, 2, 3))

    def _edges_between(self) -> tuple[np.ndarray, np.ndarray]:
        """(the edges two triangles of different faces share, by their nodes; those two faces, the lower first)."""
        if self._edges is None:
            E = np.sort(self._T[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
            own = np.repeat(self._F, 3)
            order = np.lexsort((own, E[:, 1], E[:, 0]))
            E, own = E[order], own[order]
            at = np.flatnonzero((E[1:] == E[:-1]).all(axis=1) & (own[1:] != own[:-1]))
            self._edges = E[at], np.column_stack([own[at], own[at + 1]])
        return self._edges


class _Flat:
    """The flat pieces of a triangle surface (numbered from `first`) and the folds between them (from `fold0`)."""

    def __init__(self, X: np.ndarray, T: np.ndarray, first: int, fold0: int):
        from scipy.sparse import coo_matrix
        from scipy.sparse.csgraph import connected_components

        self.X, self.T, self.first, self._fold0 = X, T, first, fold0
        self.same = LAST_DIGITS * float(np.abs(X).max())
        P = X[T]
        self.at, n = P[:, 0], np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
        twice = np.linalg.norm(n, axis=1)
        self.normal = n / np.maximum(twice, 1e-300)[:, None]
        # (a triangle no higher than the file's last digits has no side of its own: it joins nothing)
        thick = twice > self.same * np.linalg.norm(P - np.roll(P, 1, axis=1), axis=2).max(axis=1)
        E = np.sort(T[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
        own = np.repeat(np.arange(len(T)), 3)
        order = np.lexsort((own, E[:, 1], E[:, 0]))
        E, own = E[order], own[order]
        k = np.flatnonzero((E[1:] == E[:-1]).all(axis=1))
        a, b, E = own[k], own[k + 1], E[k]
        off = np.maximum(*(np.abs(np.einsum("ijk,ik->ij", P[j] - self.at[i][:, None], self.normal[i])).max(axis=1)
                           for i, j in ((a, b), (b, a))))
        flat = thick[a] & thick[b] & (off <= self.same) & (np.einsum("ij,ij->i", self.normal[a], self.normal[b]) > 0)
        one = coo_matrix((np.ones(int(flat.sum()), np.int8), (a[flat], b[flat])), shape=(len(T), len(T)))
        self.piece = first + connected_components(one, directed=False)[1].astype(np.int64)
        self._order = np.argsort(self.piece, kind="stable")
        self._sorted = self.piece[self._order]
        pair = np.sort(np.column_stack([self.piece[a], self.piece[b]]), axis=1)
        o = np.lexsort((pair[:, 1], pair[:, 0]))
        self._pair, self._edge = pair[o], E[o]
        self._ready: dict[int, Ready] = {}
        self._number: dict[tuple[int, int], int | None] = {}
        self.folds: dict[int, np.ndarray] = {}

    def on_piece(self, f: int, P: np.ndarray) -> np.ndarray:
        if f not in self._ready:
            a, b = np.searchsorted(self._sorted, (f, f + 1))
            if a == b:
                return P.copy()
            self._ready[f] = Ready(self.X[self.T[self._order[a:b]]])
        return self._ready[f].near(P)[2] if len(P) else P.copy()

    def fold(self, fa: int, fb: int) -> int | None:
        """The number of the fold two pieces share, its edges kept under it; None when they share none."""
        lo, hi = min(fa, fb), max(fa, fb)
        if (lo, hi) not in self._number:
            a, b = np.searchsorted(self._pair[:, 0], (lo, lo + 1))
            c, d = a + np.searchsorted(self._pair[a:b, 1], (hi, hi + 1))
            number = self._fold0 + len(self.folds) if d > c and lo != hi else None
            if number is not None:
                self.folds[number] = self.X[self._edge[c:d]]
            self._number[(lo, hi)] = number
        return self._number[(lo, hi)]


def _on(S: np.ndarray, p: np.ndarray) -> np.ndarray:
    """The place nearest p on the segments S (n, 2, 3)."""
    d = S[:, 1] - S[:, 0]
    L = np.einsum("ij,ij->i", d, d)
    s = np.clip(np.einsum("ij,ij->i", p - S[:, 0], d) / np.where(L > 0, L, 1.0), 0.0, 1.0)
    Q = S[:, 0] + s[:, None] * d
    return Q[int(np.argmin(np.linalg.norm(Q - p, axis=1)))]


def of_scene(scene_json: Path) -> FileTriangles | None:
    """The part of a run read from a triangle file, as its scene keeps it; None for a CAD."""
    facts = json.loads(scene_json.read_text(encoding="utf-8"))
    if not (facts.get("loaded") or {}).get("surface"):
        return None
    curves = {int(e["tag"]): [int(str(f)[1:]) for f in e.get("faces") or []] for e in facts.get("edges") or []}
    with np.load(scene_json.with_suffix(".npz")) as a:
        return FileTriangles(a["X"], a["T"], a["F"], curves, a["L"], a["Lc"])


__all__ = ["FileTriangles", "of_scene"]
