# Responsibility: Pin where a size asked for a whole sheet is measured - on its flats, away from every rim, bend and place that was asked finer and the elements still growing from them.
# Boundaries: flat plates meshed by gmsh in-process at sizes known beforehand; no mid-surface and no shell mesher.
from __future__ import annotations

import gmsh
import numpy as np
import pytest

from meshpipeline.engines import shell_requirements as SR
from meshpipeline.engines.shell_mesh import ShellMesh

ASKED, FINE, GROWTH = 3.0, 1.0, 1.25
REQ = {"sizes": {"global_mm": ASKED}, "rows": [{"id": "r1", "field": "global"}]}


def _plate(size: str, holes=(), split: float | None = None, side: float = 50.0) -> ShellMesh:
    """A plate of triangles sized by `size` (x, y in mm), with round holes 8 mm wide; `split`: two mid-faces, met at that x."""
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        o = gmsh.model.occ
        faces = [(2, o.addRectangle(0, 0, 0, split or side, side))] + ([(2, o.addRectangle(split, 0, 0, side - split, side))] if split else [])
        if holes:
            faces, _ = o.cut(faces, [(2, o.addDisk(x, y, 0, 4, 4)) for x, y in holes])
        elif split:
            faces, _ = o.fragment(faces[:1], faces[1:])
        o.synchronize()
        f = gmsh.model.mesh.field.add("MathEval")
        gmsh.model.mesh.field.setString(f, "F", size)
        gmsh.model.mesh.field.setAsBackgroundMesh(f)
        gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 0)
        gmsh.model.mesh.generate(2)
        tags, xyz, _ = gmsh.model.mesh.getNodes()
        at = {int(t): i for i, t in enumerate(tags)}
        rows, mid = [], []
        for n, (_d, face) in enumerate(sorted(faces), start=1):
            conn = np.array([at[int(t)] for t in gmsh.model.mesh.getElements(2, face)[2][0]]).reshape(-1, 3)
            rows.append(conn)
            mid += [f"Mid_{n}"] * len(conn)
        T = np.vstack(rows)
    finally:
        gmsh.finalize()
    return ShellMesh(xyz=xyz.reshape(-1, 3), quads=np.zeros((0, 4), np.int64), trias=T, wall=np.full(len(T), 2.0), mid=mid,
                     part=["Part_1"] * len(T))


def _row(mesh, places=None) -> dict:
    return SR._size_row(REQ["rows"][0], "global", mesh, {"growth": GROWTH}, REQ, places)


def _near(holes) -> str:
    away = [f"Sqrt((x-{x})^2+(y-{y})^2)-4" for x, y in holes]
    ruled = [f"{FINE}+{GROWTH - 1}*({a})" for a in away]
    size = ruled[0]
    for r in ruled[1:]:
        size = f"Min({size},{r})"
    return f"Min({ASKED},{size})"


def test_the_rings_round_the_holes_are_not_the_flats():
    # (22 Dec, sh2_d: 3 mm asked and built, 1 mm at the holes, and the note said 2.243 mm: "not applied")
    holes = [(12, 12), (38, 12), (12, 38), (38, 38)]
    mesh = _plate(_near(holes), holes)
    before = SR.flat_size(mesh)[0]
    got = _row(mesh)
    assert before < 0.95 * got["measured"]
    assert got["met"] is True and got["measured"] == pytest.approx(ASKED, rel=0.12)


def test_a_place_asked_its_own_size_is_not_measured_by_the_size_of_the_rest():
    mesh = _plate(f"Min({ASKED},{FINE}+{GROWTH - 1}*Max(0,25-x))", split=25.0)
    places = {"places": [{"mids": ["Mid_2"], "set_mm": FINE}]}
    assert _row(mesh)["met"] is not True
    got = _row(mesh, places)
    assert got["met"] is True and got["measured"] == pytest.approx(ASKED, rel=0.15)


def test_a_sheet_built_finer_than_asked_everywhere_is_still_a_miss():
    got = _row(_plate("1.8", [(25, 25)]))
    assert got["met"] is not True and got["measured"] == pytest.approx(1.8, rel=0.12)
