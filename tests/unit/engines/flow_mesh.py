# Responsibility: One small flow mesh with a cell of every kind, written as an OpenFOAM case, for the tests of what is read from, measured on and written from a polyMesh.
# Boundaries: a test's own mesh; the program never imports it.
from __future__ import annotations

from pathlib import Path

HEAD = "FoamFile\n{{\n    version     2.0;\n    format      ascii;\n    class       {cls};\n{note}    object      {obj};\n}}\n\n"


def _hexahedron(v: list[int]) -> list[list[int]]:
    a, b, c, d, e, f, g, h = v
    return [[a, d, c, b], [e, f, g, h], [a, b, f, e], [b, c, g, f], [c, d, h, g], [d, a, e, h]]


def cells() -> tuple[list[tuple[float, float, float]], list[list[list[int]]]]:
    """(points, each cell's faces looking out): a hexahedron with a pyramid on it, a prism and a polyhedron at its
    sides and a tetrahedron on the prism, then a sheet of 5 x 5 hexahedra on their own - 30 cells."""
    pts = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1),
           (0.5, 0.45, 1.6), (1.8, 0, 0.5), (1.8, 1, 0.5), (1.3, -0.8, 0.5),
           (-0.7, 1.3, 0), (-1.2, 0.5, 0), (-0.7, -0.3, 0), (-0.7, 1.3, 1), (-1.2, 0.5, 1), (-0.7, -0.3, 1)]
    out = [_hexahedron([0, 1, 2, 3, 4, 5, 6, 7]),
           [[4, 7, 6, 5], [4, 5, 8], [5, 6, 8], [6, 7, 8], [7, 4, 8]],
           [[1, 5, 6, 2], [1, 9, 5], [2, 6, 10], [1, 2, 10, 9], [5, 9, 10, 6]],
           [[1, 5, 9], [1, 9, 11], [9, 5, 11], [5, 1, 11]],
           [[0, 3, 7, 4], [0, 14, 13, 12, 3], [4, 7, 15, 16, 17], [3, 12, 15, 7], [12, 13, 16, 15], [13, 14, 17, 16],
            [14, 0, 4, 17]]]
    n, at = 5, len(pts)
    pts += [(-1 + 0.7 * i ** 1.1, -2.5 + 0.3 * j + 0.01 * i * j, -3 + 0.21 * k) for k in range(2)
            for j in range(n + 1) for i in range(n + 1)]
    for j in range(n):
        for i in range(n):
            a = at + j * (n + 1) + i
            up = (n + 1) ** 2
            out.append(_hexahedron([a, a + 1, a + n + 2, a + n + 1, a + up, a + 1 + up, a + n + 2 + up, a + n + 1 + up]))
    return [(0.0137 * x, 0.0137 * y, 0.0137 * z) for x, y, z in pts], out


#: the boundary's patches in the file's order: (name, type)
PATCHES = (("inlet", "patch"), ("nothing", "patch"), ("sym", "symmetryPlane"), ("frame:016%16", "wall"), ("far", "patch"))


def _patch_of(cell: int, face: int) -> str:
    if cell == 4:
        return "inlet"
    if cell < 4:
        return "frame:016%16"
    return ("sym", "far", "far", "far", "far", "far")[face]


def _list(items: list[str]) -> str:
    return f"{len(items)}\n(\n" + "".join(f"{x}\n" for x in items) + ")\n"


def write(case: Path, *, note: bool = True) -> Path:
    """The mesh as `case`/constant/polyMesh with a system folder and a body surface beside it; the case."""
    pts, cell = cells()
    met: dict[tuple[int, ...], tuple[int, list[int]]] = {}
    inner: list[tuple[int, int, list[int]]] = []
    for c, faces in enumerate(cell):
        for f in faces:
            key = tuple(sorted(f))
            if key in met:
                o, first = met.pop(key)
                inner.append((o, c, first))
            else:
                met[key] = (c, f)
    inner.sort(key=lambda r: r[:2])
    outer: dict[str, list[tuple[int, list[int]]]] = {name: [] for name, _t in PATCHES}
    for c, faces in enumerate(cell):
        for i, f in enumerate(faces):
            if tuple(sorted(f)) in met:
                outer[_patch_of(c, i)].append((c, f))
    faces = [f for _o, _n, f in inner] + [f for name, _t in PATCHES for _c, f in outer[name]]
    owner = [o for o, _n, _f in inner] + [c for name, _t in PATCHES for c, _f in outer[name]]
    pm = Path(case) / "constant" / "polyMesh"
    pm.mkdir(parents=True)
    said = (f'    note        "nPoints:{len(pts)}  nCells:{len(cell)}  nFaces:{len(faces)}  nInternalFaces:{len(inner)}";\n'
            if note else "")

    def put(name: str, cls: str, body: str, note_: str = "") -> None:
        (pm / name).write_text(HEAD.format(cls=cls, obj=name, note=note_) + body)
    put("points", "vectorField", _list([f"({x:.12g} {y:.12g} {z:.12g})" for x, y, z in pts]))
    put("faces", "faceList", _list([f"{len(f)}({' '.join(map(str, f))})" for f in faces]))
    put("owner", "labelList", _list([str(o) for o in owner]), said)
    put("neighbour", "labelList", _list([str(n) for _o, n, _f in inner]), said)
    at, rows = len(inner), []
    for name, kind in PATCHES:
        rows.append(f"    {name}\n    {{\n        type            {kind};\n        nFaces          {len(outer[name])};\n"
                    f"        startFace       {at};\n    }}\n")
        at += len(outer[name])
    put("boundary", "polyBoundaryMesh", f"{len(rows)}\n(\n{''.join(rows)})\n")
    system = Path(case) / "system"
    system.mkdir()
    for name in ("controlDict", "fvSchemes", "fvSolution"):
        (system / name).write_text(HEAD.format(cls="dictionary", obj=name, note="") + _SYSTEM[name])
    (Path(case) / "constant" / "triSurface").mkdir()
    (Path(case) / "constant" / "triSurface" / "body.stl").write_text("solid body\nendsolid body\n")
    return Path(case)


_SYSTEM = {
    "controlDict": "application none;\nstartFrom startTime;\nstartTime 0;\nstopAt endTime;\nendTime 1;\ndeltaT 1;\n"
                   "writeControl timeStep;\nwriteInterval 1;\n",
    "fvSchemes": "ddtSchemes { default steadyState; }\ngradSchemes { default Gauss linear; }\n"
                 "divSchemes { default none; }\nlaplacianSchemes { default none; }\n"
                 "interpolationSchemes { default linear; }\nsnGradSchemes { default corrected; }\n",
    "fvSolution": "\n"}

__all__ = ["PATCHES", "cells", "write"]
