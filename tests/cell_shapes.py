# Responsibility: Cells whose size is known by construction, as a flow mesh is read (engines/cfd_cell_measures.read) and as it is written to disk: what the tests of element size stand on.
# Boundaries: shapes only; it measures nothing.
# Collaborates with: tests/unit/engines/test_cell_size.py and the tests of a flow mesh's regions.
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import numpy as np

BOX = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]], float)
#: the faces of a cell by its number of corners, wound out of it
SIDES = {4: [(0, 2, 1), (0, 1, 3), (1, 2, 3), (2, 0, 3)], 5: [(0, 3, 2, 1), (0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4)],
         6: [(0, 2, 1), (3, 4, 5), (0, 1, 4, 3), (1, 2, 5, 4), (2, 0, 3, 5)],
         8: [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]}


class Points:
    """Points numbered as they are asked for, the same place always the same number."""

    def __init__(self):
        self.P: list[tuple] = []
        self.at: dict[tuple, int] = {}

    def __call__(self, *x) -> int:
        x = tuple(float(v) for v in x)
        if x not in self.at:
            self.at[x] = len(self.P)
            self.P.append(x)
        return self.at[x]

    def box(self, corner, size) -> list[tuple[int, ...]]:
        """The faces of a box at `corner`, `size` along each axis (one number: a cube)."""
        c = [self(*(np.asarray(corner, float) + k * size)) for k in BOX]
        return [tuple(c[i] for i in f) for f in SIDES[8]]


def of_faces(points, cells: Sequence[Sequence[tuple[int, ...]]]) -> dict:
    """The mesh of cells given as their faces (corner numbers, wound outwards)."""
    seen: dict[tuple, list] = {}
    for c, faces in enumerate(cells):
        for f in faces:
            seen.setdefault(tuple(sorted(f)), []).append((c, tuple(f)))
    inner = sorted((v for v in seen.values() if len(v) == 2), key=lambda v: (v[0][0], v[1][0]))
    outer = sorted((v for v in seen.values() if len(v) == 1), key=lambda v: v[0][0])
    rows = [(a[1], a[0], b[0]) for a, b in inner] + [(v[0][1], v[0][0], None) for v in outer]
    size = np.array([len(f) for f, _o, _n in rows], np.int32)
    return {"points": np.asarray(points, float), "verts": np.array([p for f, _o, _n in rows for p in f], np.int32),
            "start": np.cumsum(size) - size, "size": size, "owner": np.array([o for _f, o, _n in rows], np.int32),
            "neighbour": np.array([n for _f, _o, n in rows if n is not None], np.int32), "n_cells": len(cells)}


def cubes(corners, sizes) -> dict:
    """Cubes (`corners`, `sizes`, in one unit), those that share a whole side joined."""
    p = Points()
    return of_faces(p.P, [p.box(at, h) for at, h in zip(corners, sizes, strict=True)])


def write_case(folder: Path, mesh: dict, wall: int, scale: float = 1e-3) -> Path:
    """The mesh on disk as a solver's case, its first `wall` outer faces the part's wall (`scale`: its unit in metres)."""
    from tests.foam_fixtures import _foam
    pm = folder / "constant" / "polyMesh"
    pm.mkdir(parents=True)
    ni, nf = len(mesh["neighbour"]), len(mesh["size"])
    faces = [f"{n}(" + " ".join(map(str, mesh["verts"][s:s + n].tolist())) + ")" for s, n in zip(mesh["start"], mesh["size"], strict=True)]
    _foam(pm / "points", "vectorField", "points", len(mesh["points"]), [f"({x!r} {y!r} {z!r})" for x, y, z in (mesh["points"] * scale).tolist()])
    _foam(pm / "faces", "faceList", "faces", nf, faces)
    _foam(pm / "owner", "labelList", "owner", nf, [str(o) for o in mesh["owner"].tolist()])
    _foam(pm / "neighbour", "labelList", "neighbour", ni, [str(o) for o in mesh["neighbour"].tolist()])
    rows = [("wall", "wall", wall, ni), ("rest", "patch", nf - ni - wall, ni + wall)]
    _foam(pm / "boundary", "polyBoundaryMesh", "boundary", 2,
          [f"    {n}\n    {{\n        type {t};\n        nFaces {k};\n        startFace {s};\n    }}" for n, t, k, s in rows])
    return folder
