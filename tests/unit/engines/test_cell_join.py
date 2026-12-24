"""A steep face taken out by joining its two cells (engines/bodyfit/cell_join.py): the end of a layer to the layer under it, on
small polyMeshes written here (no OpenFOAM needed)."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from meshpipeline.engines import cfd_cell_measures as CM
from meshpipeline.engines import layer_census as LC
from meshpipeline.engines.bodyfit import band_mend as B
from meshpipeline.engines.bodyfit import cell_join as CJ
from meshpipeline.engines.bodyfit import prism_layers as PL
from meshpipeline.engines.bodyfit.hexcore_block import read_boundary


def _strip(ws: Path, counts: list[int], *, thin: float = 0.025, n: int = 3) -> Path:
    """A strip of wall one unit wide, its columns' layers by `counts` (one a row of nodes): every level a prism, the end of a
    layer the tetrahedron or pyramid prism_layers makes of it, and over the tops a lid of tetrahedra to a point above."""
    k = len(counts)
    V = np.array([[i, j, 0.0] for i in range(k) for j in range(3)], float)
    T = np.array([t for i in range(k - 1) for j in range(2) for a in [3 * i + j] for t in ((a, a + 3, a + 1), (a + 1, a + 3, a + 4))])
    H = np.concatenate([[0.0], np.cumsum(thin * 1.3 ** np.arange(n))])
    st = PL.LayerStack(V=V, T=T, D=np.tile([0, 0, 1.0], (len(V), 1)), s=np.ones(len(V)), H=H, layered=np.ones(len(T), bool),
                       cut=np.repeat(np.asarray(counts), 3))
    P, top = st.points(), st.column_ids()[:, n]
    apex = np.arange(len(T)) + len(P)          # a tetrahedron on every top, its point straight above the middle of it
    P = np.vstack([P, P[top[T]].mean(axis=1) + [0, 0, 0.6]])
    tets = np.column_stack([top[T], apex])
    prisms = st.prisms()[st.prism_live()]
    pm = ws / "constant" / "polyMesh"
    PL.write_polymesh(pm, P, tets, prisms, np.zeros((len(prisms), 3), bool),
                      lambda f: np.where((f < len(V)).all(axis=1), 0, 1), ["body", "far"], ["wall", "patch"])
    return pm


def _angles(case: Path) -> np.ndarray:
    m = CM.read(case)
    return B.face_non_ortho(m, m["points"], CM.volumes_and_centres(m)[1])


def _per_wall_face(pm: Path, n: int) -> dict:
    r, why = LC.census(pm, n, ["body"])
    assert not why, why
    return r["body"]


def test_the_end_of_a_layer_is_joined_to_the_layer_under_it(tmp_path):
    pm = _strip(tmp_path, [2, 2, 3, 3])
    old = CM.read(tmp_path)
    assert _angles(tmp_path).max() > 80
    before = _per_wall_face(pm, 3)
    rec = B.mend_non_ortho(tmp_path, 70.0)
    m = CM.read(tmp_path)
    # the four triangles between 2 and 3 layers each end one: four cells fewer, no point moved, nothing steep left
    assert rec["joined_layer_ends"] == 4 and m["n_cells"] == old["n_cells"] - 4 and rec["points_moved"] == 0
    assert _angles(tmp_path).max() <= 70 and rec["faces_over_after"] == 0
    assert np.array_equal(m["points"], old["points"])
    vol, _cc = CM.volumes_and_centres(m)
    assert vol.min() > 0 and vol.sum() == pytest.approx(CM.volumes_and_centres(old)[0].sum(), rel=1e-9)
    assert "joining 4 cells where a layer ends to the layer under them" in B.words(rec)
    # the faces as OpenFOAM wants them: the owner the lower cell, in order, no two cells sharing two faces, the patches whole
    a, b = m["owner"][:len(m["neighbour"])], m["neighbour"]
    assert (a < b).all() and (np.lexsort((b, a)) == np.arange(len(a))).all() and len(np.unique(np.column_stack([a, b]), axis=0)) == len(a)
    assert [(p["name"], p["nFaces"]) for p in read_boundary(pm)[:1]] == [("body", 12)]
    assert read_boundary(pm)[0]["startFace"] == len(b) and sum(p["nFaces"] for p in read_boundary(pm)) == len(m["owner"]) - len(b)
    # the layers are counted by the record as before: every whole layer is there
    after = _per_wall_face(pm, 3)
    assert after["first_layer_m"] == pytest.approx(before["first_layer_m"]) and after["mean_layers"] >= 2


def test_the_end_of_a_layer_under_the_limit_is_left_as_it_is(tmp_path):
    """Thicker layers: two of the four ends stand past the limit and are joined, the other two are not touched."""
    _strip(tmp_path, [2, 2, 3, 3], thin=0.05)
    steep, n = int((_angles(tmp_path) > 70).sum()), CM.read(tmp_path)["n_cells"]
    rec = B.mend_non_ortho(tmp_path, 70.0)
    assert steep == 2 and rec["joined_layer_ends"] == 2 and CM.read(tmp_path)["n_cells"] == n - 2 and rec["faces_over_after"] == 0


def test_two_whole_layers_are_never_made_one(tmp_path):
    _strip(tmp_path, [3, 3, 3])
    m = CM.read(tmp_path)
    kind = CM.kind_of_cells(m)
    layer = np.zeros(m["n_cells"], bool)
    layer[slice(*CJ.layer_range(tmp_path / "constant" / "polyMesh", m["n_cells"]))] = True
    a, b = m["owner"][:len(m["neighbour"])], m["neighbour"]
    both = (kind[a] == CJ.PRISM) & (kind[b] == CJ.PRISM)
    assert both.any() and not CJ.step_cells(m, kind, layer)[both].any() and not CJ.filler_cells(m, kind, layer)[both].any()


def test_a_join_that_breaks_a_guard_is_taken_back(tmp_path):
    """Asked for every face, with a limit nothing meets: what stands is only what no guard holds against."""
    pm = _strip(tmp_path, [1, 1, 3, 3])
    m = CM.read(tmp_path)
    kind = CM.kind_of_cells(m)
    M, rec = CJ.join_steep(m, read_boundary(pm), 20.0, lambda mm, k, ly: np.ones(len(mm["neighbour"]), bool), kind, np.zeros(m["n_cells"], bool))
    vol, cc = CM.volumes_and_centres(M)
    assert rec["tried"] > rec["joined"] and M["n_cells"] == m["n_cells"] - rec["joined"] and vol.min() > 0
    assert B.face_non_ortho(M, M["points"], cc).max() <= _angles(tmp_path).max() + 1e-6


def test_a_mesh_whose_cells_are_named_by_number_is_not_renumbered(tmp_path):
    pm = _strip(tmp_path, [2, 2, 3, 3])
    (pm / "cellZones").write_text("zones")
    n = CM.read(tmp_path)["n_cells"]
    rec = B.mend_non_ortho(tmp_path, 70.0)
    assert "cellZones" in rec["not_joined"] and CM.read(tmp_path)["n_cells"] == n


def test_the_layer_cells_record_follows_the_new_numbers(tmp_path):
    pm = _strip(tmp_path, [2, 2, 3, 3])
    was = json.loads((pm / LC.LAYER_CELLS_FILE).read_text())
    B.mend_non_ortho(tmp_path, 70.0)
    now = json.loads((pm / LC.LAYER_CELLS_FILE).read_text())
    assert now["first"] == was["first"] and now["count"] == was["count"] - 4 and now["samples"]
