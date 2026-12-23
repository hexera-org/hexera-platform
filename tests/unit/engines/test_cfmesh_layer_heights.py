# Responsibility: Verify that cfMesh's wall layers stand at the heights the meshDict names (22 Dec: a plate asked for a first
#   layer of 0.2 mm and got 0.12, because cfMesh's one setting for it is an upper limit): every stack where there is room, a
#   lower stack only where there is none, a move that harms a cell taken back there and nowhere else, and the difference told.
# Boundaries: real: the step on small meshes written here in OpenFOAM's own files (test_layer_census), its record and words.
from __future__ import annotations

import numpy as np
import pytest
from tests.unit.engines.test_layer_census import _write_column_mesh

from meshpipeline.engines.cfmesh import layer_heights as LH
from meshpipeline.engines.foam_write import write_points
from meshpipeline.engines.layer_census import _read_mesh, census

#: as cfMesh leaves three layers whose one cell came out 0.364 tall: the first at 0.1, not at the 0.2 asked
BUILT, ASKED = [0.1, 0.12, 0.144], [0.2, 0.24, 0.288]


def _case(ws, heights=(*BUILT, 1.0, 1.0, 1.0), first: float | None = 0.2, nx: int = 8, room=lambda x: 1.0):
    """A workspace with the mesh and the meshDict that asks for three layers from `first` growing 1.2. `room`: how much of the
    height over the layers is left at x."""
    pm = ws / "constant" / "polyMesh"
    _write_column_mesh(pm, list(heights), nx=nx)
    P, top = _points(ws), sum(BUILT)
    over = P[:, 2] > top + 1e-9
    P[over, 2] = top + (P[over, 2] - top) * np.array([room(x) for x in P[over, 0]])
    write_points(pm, P)
    (ws / "system").mkdir()
    limit = f"maxFirstLayerThickness {first};" if first else ""
    (ws / "system" / "meshDict").write_text(
        f"boundaryLayers\n{{\n  patchBoundaryLayers\n  {{\n    wall\n    {{ nLayers 3; thicknessRatio 1.2; {limit} }}\n  }}\n}}\n")
    return ws


def _points(ws) -> np.ndarray:
    return _read_mesh(ws / "constant" / "polyMesh")[0][2].P.copy()


def _first(ws) -> np.ndarray:
    """The height of the first layer at every corner of the wall, by (x, y)."""
    P = _points(ws)
    n = int((P[:, 2] == 0).sum())
    return P[n:2 * n, 2]


def test_every_stack_is_as_tall_as_asked(tmp_path):
    ws = _case(tmp_path)
    stands = LH.hold(ws)
    got = census(ws / "constant" / "polyMesh", 3, ["wall"])[0]["wall"]
    assert got["first_layer_m"] == pytest.approx(0.2, rel=1e-6) and got["stack_m"] == pytest.approx(sum(ASKED), rel=1e-6)
    assert got["area_with_full_layers"] == 1.0
    assert stands["first_was_m"] == pytest.approx(0.1) and stands["first_as_asked_pct"] == 100.0 and LH.told(ws) == ""
    # the wall itself and the far end of the fluid stay
    z = _points(ws)[:, 2]
    assert z.min() == 0 and z.max() == pytest.approx(sum(BUILT) + 3) and (z == 0).sum() == 81


def test_a_stack_taller_than_asked_is_pressed(tmp_path):
    ws = _case(tmp_path, first=0.05)
    LH.hold(ws)
    assert _first(ws) == pytest.approx(0.05, rel=1e-6)


def test_no_height_asked_leaves_the_mesh_as_it_is(tmp_path):
    ws = _case(tmp_path, first=None)
    was = (ws / "constant" / "polyMesh" / "points").read_bytes()
    assert LH.hold(ws) is None and (ws / "constant" / "polyMesh" / "points").read_bytes() == was and LH.told(ws) == ""


def test_only_the_place_without_room_is_lower_and_it_is_told(tmp_path):
    # the fluid over the layers is 0.15 high at one end and 3 at the other
    ws = _case(tmp_path, room=lambda x: 0.05 + 0.95 * min(max(x - 1, 0) / 3, 1))
    stands = LH.hold(ws)
    P = _points(ws)
    x = P[P[:, 2] == 0][:, 0]
    first = _first(ws)
    assert first[x >= 4] == pytest.approx(0.2, rel=0.02)
    assert (first[x <= 1] < 0.19).all() and (first > 0.0).all()
    words = LH.told(ws)
    assert "200 mm high as asked on" in words and "do not allow more" in words and stands["off"]["at_m"][0] <= 2


def test_a_move_that_harms_cells_is_taken_back_there_and_nowhere_else(tmp_path, monkeypatch):
    # the room read far too large: the stacks would go through the far end of the fluid where it is near
    real = LH._room
    monkeypatch.setattr(LH, "_room", lambda *a: (lambda over, room, rings: (over, room + 10.0, rings))(*real(*a)))
    ws = _case(tmp_path, room=lambda x: 0.05 + 0.95 * min(max(x - 1, 0) / 3, 1))
    assert "undone" not in LH.hold(ws)
    from meshpipeline.engines import cfd_cell_measures as CM
    owner, neigh, geo, *_ = _read_mesh(ws / "constant" / "polyMesh")[0]
    m = {"points": geo.P, "verts": geo.dat, "start": geo.offs[:-1], "size": np.diff(geo.offs), "owner": owner,
         "neighbour": neigh, "n_cells": int(owner.max()) + 1}
    got = CM._measure(m)
    assert got["min_volume"].min() > 0 and got["non_orthogonality"].max() <= LH.NON_ORTHO
    x = geo.P[geo.P[:, 2] == 0][:, 0]
    assert _first(ws)[x >= 7] == pytest.approx(0.2, rel=0.02) and (_first(ws)[x <= 1] < 0.2).all()


def test_where_nothing_can_be_moved_the_mesh_stays_and_that_is_told(tmp_path, monkeypatch):
    from meshpipeline.engines import cfd_cell_measures as CM
    real = CM._measure
    calls = []

    def worse(m, *a, **k):
        calls.append(1)
        out = real(m, *a, **k)
        return out if len(calls) == 1 else {**out, "min_volume": out["min_volume"] - 1e3}
    monkeypatch.setattr(CM, "_measure", worse)
    ws = _case(tmp_path)
    was = _points(ws)
    assert LH.hold(ws)["undone"] and np.array_equal(_points(ws), was)
    assert "have the heights cfMesh gave them" in LH.told(ws)


@pytest.mark.parametrize("junk", ["", "patchBoundaryLayers { wall { nLayers 0; maxFirstLayerThickness 1; } }"])
def test_a_dict_that_names_no_height_asks_for_none(junk):
    assert LH.asked(junk) == {}
