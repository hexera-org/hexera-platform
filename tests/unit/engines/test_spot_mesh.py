"""One area of a built flow mesh as a small mesh of its own, and put back (engines/bodyfit/spot_mesh.py)."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("gmsh")

from tests.unit.engines.test_local_rework import _hex_grid, _layered_box  # noqa: E402

from meshpipeline.engines import cfd_cell_measures as CM  # noqa: E402
from meshpipeline.engines import polymesh_edit as PE  # noqa: E402
from meshpipeline.engines.bodyfit import local_rework as LR  # noqa: E402
from meshpipeline.engines.bodyfit import spot_mesh as SP  # noqa: E402
from meshpipeline.engines.bodyfit.hexcore_block import read_boundary, write_boundary  # noqa: E402

MESH = ("points", "verts", "start", "size", "owner", "neighbour")


def _read(case: Path) -> tuple[dict, list[dict]]:
    pm = case / "constant" / "polyMesh"
    return CM.read(case), read_boundary(pm)


def _same(a: dict, b: dict) -> None:
    for k in MESH:
        assert np.array_equal(a[k], b[k]), k
    assert int(a["n_cells"]) == int(b["n_cells"])


def _rows(patches: list[dict]) -> list[tuple]:
    return [(p["name"], int(p["startFace"]), int(p["nFaces"])) for p in patches]


@pytest.mark.parametrize("make", [_hex_grid, _layered_box])
def test_a_small_mesh_put_back_unchanged_is_the_mesh_it_came_from(tmp_path, make):
    make(tmp_path)
    m, patches = _read(tmp_path)
    P = m["points"]
    lo = P.min(axis=0)
    cells = SP.with_room(m, lo, lo + 0.2 * np.ptp(P, axis=0), room=1.0)
    assert 0 < cells.sum() < m["n_cells"]
    S = SP.take(m, patches, cells)
    # a mesh of its own: every face points out of the cell that owns it, every cell is closed
    vol, _c = CM.volumes_and_centres(S["mesh"])
    whole, _c = CM.volumes_and_centres(m)
    assert np.allclose(vol, whole[S["cells"]], rtol=1e-12)
    assert [p["name"] for p in S["mesh"]["patches"]] == [p["name"] for p in patches] + [SP.EDGE]
    got = SP.put_back(m, patches, S, S["mesh"], S["mesh"]["patches"], np.zeros(len(S["cells"]), bool))
    _same(got, m)
    assert _rows(got["patches"]) == _rows(patches)
    assert not got["gone"].any() and not got["made"].any() and got["kept_points"].all() and not len(got["new_points"])


def _refill(m: dict, patches: list[dict], area: np.ndarray) -> tuple[dict, dict]:
    H = LR.hole(m, area, patches)
    F = LR.fill(m["points"], H["tris"], lambda *_a: 4.0)
    return H, F


@pytest.mark.parametrize("corner", [False, True])
def test_a_refill_made_on_the_small_mesh_is_the_whole_meshs_own(tmp_path, corner):
    """The same fill stitched into the small mesh and put back, and stitched into the whole mesh: one mesh, number for
    number - by the wall and away from it."""
    _hex_grid(tmp_path, n=9)
    m, patches = _read(tmp_path)
    _v, cc = CM.volumes_and_centres(m)
    mid = np.array([0.045, 0.045, 0.005 if corner else 0.045])
    area = np.all(np.abs(cc - mid) < 0.011, axis=1)
    lo, hi = cc[area].min(axis=0), cc[area].max(axis=0)
    S = SP.take(m, patches, SP.with_room(m, lo, hi, room=2.0))
    assert len(S["cells"]) < m["n_cells"]
    small, area_s = S["mesh"], area[S["cells"]]
    H, F = _refill(small, small["patches"], area_s)
    R = LR.stitch(small, small["patches"], area_s, H, F)
    got = SP.put_back(m, patches, S, {**R, "neighbour": R["neighbour"][:R["n_internal"]]}, R["patches"], area_s)
    # the whole mesh's own: the same tetrahedra on the whole mesh's numbers
    n_s, tets = len(small["points"]), np.asarray(F["tets"])
    tets = np.where(tets < n_s, S["points"][np.minimum(tets, n_s - 1)], len(m["points"]) + tets - n_s)
    own = LR.stitch(m, patches, area, LR.hole(m, area, patches), {**F, "tets": tets})
    _same(got, own)
    assert _rows(got["patches"]) == _rows(own["patches"])
    assert np.array_equal(got["gone"], area) and int(got["made"].sum()) == own["n_cells"] - own["kept_cells"]
    # and what is written is what was made, to the last bit
    pm = tmp_path / "constant" / "polyMesh"
    PE.rewrite(pm, got)
    write_boundary(pm, got["patches"])
    _same(CM.read(tmp_path), got)


def test_a_change_that_reaches_the_cut_faces_is_never_put_back(tmp_path):
    _hex_grid(tmp_path, n=9)
    m, patches = _read(tmp_path)
    _v, cc = CM.volumes_and_centres(m)
    area = np.all(np.abs(cc - 0.045) < 0.011, axis=1)
    S = SP.take(m, patches, area)                        # no room at all: the area is the whole small mesh
    small = S["mesh"]
    gone = np.ones(small["n_cells"], bool)
    gone[0] = False
    H, F = _refill(small, small["patches"], gone)
    R = LR.stitch(small, small["patches"], gone, H, F)
    with pytest.raises(SP.EdgeReached):
        SP.put_back(m, patches, S, {**R, "neighbour": R["neighbour"][:R["n_internal"]]}, R["patches"], gone)


def test_points_at_one_place_are_told_apart_by_their_order(tmp_path):
    a = np.array([[0.0, 0, 0], [1, 0, 0], [1, 0, 0], [2, 0, 0]])
    b = np.array([[1.0, 0, 0], [1, 0, 0], [2, 0, 0], [3, 0, 0], [-0.0, 0, 0]])
    assert SP._same_points(a, b).tolist() == [1, 2, 3, -1, 0]
    with pytest.raises(SP.EdgeReached):
        SP._same_points(a, b[1:])
