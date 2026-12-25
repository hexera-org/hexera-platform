# Responsibility: Verify the colour-by measures of a build (render/quality_metrics): the list of every measure a stored
#   viewer payload can colour its mesh by, one measure's per-face values in the heatmap's layout, the further measures
#   the mesher's own pass packs (FEA tetrahedra, flow cells), and that the payload the browser loads whole is unchanged.
# Boundaries: small payloads and meshes built by hand, one real gmsh box; no worker, no store, no browser.
from __future__ import annotations

import base64
import json

import numpy as np
import pytest
from tests.foam_fixtures import write_row_of_hexes

from meshpipeline.render import quality_metrics as QM


def _b64(a) -> str:
    return base64.b64encode(np.asarray(a, dtype="<f4").tobytes()).decode("ascii")


def _f32(s: str) -> np.ndarray:
    return np.frombuffer(base64.b64decode(s), dtype="<f4")


def _surface() -> dict:
    """An FEA build's stored payload: the element shape and an aspect ratio with limits, a size-type measure, one
    further measure, one measure with metadata but no array, and one array that does not match its patch's count."""
    qf = {"noun": "element",
          "metrics": {"scaled_jacobian": {"label": "scaled Jacobian", "unit": "", "limit": 0.1, "low": True,
                                          "best": 1.0, "min": 0.05, "n_over": 2, "from": "the result's limit",
                                          "spread": {"edges": [1, 0.1, 0.05], "counts": [10, 2]}},
                      "aspect_ratio": {"label": "aspect ratio", "unit": "", "limit": 20.0, "max": 1.0e30,
                                       "n_over": 1},
                      "min_dihedral": {"label": "angle between faces", "unit": "°", "limit": 5.0, "low": True,
                                       "best": 70.5}},
          "workspace_metrics": {"size": {"label": "cell size", "unit": "m", "family": "size", "min": 0.001,
                                         "max": 0.004}},
          "patches": {"Face_1": {"scaled_jacobian_b64": _b64([0.9, 0.5, 0.05]), "aspect_ratio_b64": _b64([1.2, 3, 1e30]),
                                 "min_dihedral_b64": _b64([60, 40]),            # 2 values for 3 faces: not trusted
                                 "size_b64": _b64([0.002, 0.003, 0.002]), "count": 3},
                      "Face_2": {"scaled_jacobian_b64": _b64([0.7]), "aspect_ratio_b64": _b64([2]),
                                 "size_b64": _b64([0.004]), "count": 1}},
          "hotspots": [{"metric": "scaled_jacobian", "value": 0.04, "x": 0, "y": 0, "z": 0, "patch": None},
                       {"metric": "aspect_ratio", "value": 40, "x": 1, "y": 0, "z": 0, "patch": None}],
          "spreads": {"size": {"edges": [1, 2, 4], "counts": [3, 1]}}}
    QM.put_more(qf, "max_dihedral", {"label": "largest angle between faces", "unit": "°", "family": "shape",
                                     "low": False, "limit": 170.0, "min": 75.0, "max": 175.0, "n_over": 1,
                                     "from": "the result's limit"},
                {"Face_1": np.array([80, 120, 175], dtype=np.float32), "Face_2": np.array([90], dtype=np.float32)})
    return {"kind": "stl", "quality_fields": qf}


def test_every_measure_with_a_per_face_array_is_listed_in_order_and_nothing_else():
    got = QM.available(_surface())
    assert [m["key"] for m in got] == ["scaled_jacobian", "aspect_ratio", "size", "max_dihedral"]
    by = {m["key"]: m for m in got}
    sj = by["scaled_jacobian"]
    assert sj["label"] == "Element shape" and sj["better"] == "high" and sj["limit"] == 0.1
    assert sj["range"] == {"min": pytest.approx(0.05), "max": pytest.approx(0.9)}
    assert sj["family"] == "shape" and sj["n_over"] == 2 and sj["from"] == "the result's limit" and sj["histogram"]
    # an endless figure is the worst there is, but never a range's end
    assert by["aspect_ratio"]["range"] == {"min": pytest.approx(1.2), "max": pytest.approx(3.0)}
    assert by["aspect_ratio"]["better"] == "low" and by["aspect_ratio"]["histogram"] is False
    # a size has no better end and no limit; its range takes in the record's whole-mesh extremes
    sz = by["size"]
    assert sz["better"] is None and sz["limit"] is None and sz["family"] == "size" and sz["unit"] == "m"
    assert sz["range"] == {"min": pytest.approx(0.001), "max": pytest.approx(0.004)} and sz["histogram"]
    md = by["max_dihedral"]
    assert md["label"] == "Largest angle between faces" and md["limit"] == 170.0 and md["better"] == "low"
    assert md["range"] == {"min": pytest.approx(75.0), "max": pytest.approx(175.0)}


def test_every_measure_with_a_limit_says_which_side_of_it_is_red():
    # Areen, 21 Dec: red means past the limit on its bad side - below a floor, above a ceiling
    by = {m["key"]: m for m in QM.available(_surface())}
    assert (by["scaled_jacobian"]["past"], by["scaled_jacobian"]["best"]) == ("below", 1.0)
    assert by["aspect_ratio"]["past"] == "above" and by["max_dihedral"]["past"] == "above"
    assert by["size"]["past"] is None                      # no limit: nothing is red
    for m in by.values():
        assert (m["past"] is None) == (m["limit"] is None)


def test_one_measure_comes_in_the_heatmaps_own_layout_with_its_hotspots_and_spread():
    f = QM.field(_surface(), "scaled_jacobian")
    assert set(f["patches"]) == {"Face_1", "Face_2"}
    assert f["patches"]["Face_1"]["count"] == 3
    np.testing.assert_allclose(_f32(f["patches"]["Face_1"]["scaled_jacobian_b64"]), [0.9, 0.5, 0.05], rtol=1e-6)
    assert [h["metric"] for h in f["hotspots"]] == ["scaled_jacobian"]
    assert f["spread"]["counts"] == [10, 2] and f["counts"] is None
    assert QM.field(_surface(), "size")["counts"] == {"edges": [1, 2, 4], "counts": [3, 1]}
    more = QM.field(_surface(), "max_dihedral")
    np.testing.assert_allclose(_f32(more["patches"]["Face_1"]["max_dihedral_b64"]), [80, 120, 175])
    json.dumps(more, allow_nan=False)


@pytest.mark.parametrize("key", ["min_dihedral", "warp", "", "patches"])
def test_a_measure_not_computed_or_misaligned_is_none(key):
    assert QM.field(_surface(), key) is None


def test_a_payload_without_a_heatmap_lists_nothing():
    assert QM.available({"kind": "stl"}) == [] and QM.available(None) == []
    assert QM.field({"quality_fields": "odd"}, "size") is None


def test_put_more_packs_only_arrays_aligned_with_the_drawn_faces_and_never_touches_todays_fields():
    qf = {"metrics": {}, "patches": {"a": {"count": 2}, "b": {"count": 3}}}
    before = json.dumps(qf, sort_keys=True)
    assert not QM.put_more(qf, "x", {"label": "x"}, {"a": np.array([np.nan, np.nan]), "b": np.zeros(2)})
    assert json.dumps(qf, sort_keys=True) == before
    assert QM.put_more(qf, "x", {"label": "x"}, {"a": np.array([1.0, 2.0]), "b": np.zeros(2)})
    assert set(qf[QM.MORE]["patches"]) == {"a"} and qf["patches"] == {"a": {"count": 2}, "b": {"count": 3}}


def test_the_payload_the_browser_loads_whole_carries_no_further_measures():
    from meshpipeline.render.surface_extras import for_workspace
    s = _surface()
    assert QM.MORE in s["quality_fields"]
    out = for_workspace(s)
    assert QM.MORE not in out["quality_fields"] and QM.MORE in s["quality_fields"]     # a copy; the store is unchanged
    assert QM.MORE not in QM.surface_without_more(s)["quality_fields"]
    assert QM.surface_without_more({"kind": "stl"}) == {"kind": "stl"}


# --------------------------------------------------------------------------- what the meshers' passes pack ----

def test_a_tetrahedral_solid_packs_its_other_figures_of_the_same_elements():
    from meshpipeline.engines import fea_view_quality as FV
    from meshpipeline.engines.fea_quality import element_measures
    pts = np.array([[0, 0, 0], [1, 0, 0], [0.5, 0.87, 0], [0.5, 0.29, 0.82], [0.5, 0.29, -0.01]], dtype=float)
    tets = np.array([[0, 1, 2, 3], [0, 2, 1, 4]])
    f = FV.solid_fields(pts, tets, [("Face_1", [[0, 1, 3], [1, 2, 3], [2, 0, 3]]),
                                    ("Face_2", [[0, 1, 4], [1, 2, 4], [2, 0, 4]])], {})
    json.dumps(f, allow_nan=False)
    more = f[QM.MORE]
    # a straight mesh has no Jacobian ratio worth colouring by (1 everywhere)
    assert set(more["metrics"]) == {"max_dihedral", "edge_ratio", "min_face_angle", "max_face_angle", "size_step"}
    m = element_measures(pts[tets])
    for key in ("max_dihedral", "edge_ratio", "min_face_angle", "max_face_angle"):
        np.testing.assert_allclose(_f32(more["patches"]["Face_2"][f"{key}_b64"]), m[key][1], rtol=1e-5)
        np.testing.assert_allclose(_f32(more["patches"]["Face_1"][f"{key}_b64"]), m[key][0], rtol=1e-5)
    md = more["metrics"]["max_dihedral"]
    assert md["limit"] == 170.0 and md["n_over"] == int((m["max_dihedral"] > 170).sum()) and md["from"]
    assert md["measured_on"] == "whole" and "counts" in md
    assert more["metrics"]["min_face_angle"]["low"] is True and more["metrics"]["min_face_angle"]["best"] == 60.0
    assert "limit" not in more["metrics"]["edge_ratio"]
    # the two tetrahedra share a face, so each has a neighbour: the growth between them is their size ratio
    step = _f32(more["patches"]["Face_1"]["size_step_b64"])
    assert np.allclose(step, step[0]) and step[0] > 1.0
    # today's fields are as they were
    assert set(f["metrics"]) == {"aspect_ratio", "scaled_jacobian", "min_dihedral"}
    listed = [e["key"] for e in QM.available({"quality_fields": f})]
    assert listed[:3] == ["aspect_ratio", "scaled_jacobian", "min_dihedral"] and "max_dihedral" in listed


def test_the_edge_ratio_is_not_packed_twice_when_the_map_already_reads_it():
    from meshpipeline.engines import fea_view_quality as FV
    specs = [{"figure": "edge_ratio"}, {"figure": "scaled_jacobian"}]
    assert "edge_ratio" not in {m["key"] for m in FV._more_specs(specs, 4)}
    assert "jac_ratio" in {m["key"] for m in FV._more_specs(specs, 10)}


def test_a_flow_mesh_packs_each_cells_growth_to_its_neighbours(tmp_path):
    from meshpipeline.render import face_quality as FQ
    write_row_of_hexes(tmp_path / "polyMesh", last_cell_length=10.0)
    q = FQ.quality_fields(tmp_path / "polyMesh", non_ortho_limit=65.0)
    more = q[QM.MORE]
    assert set(more["metrics"]) == {"size_step"}
    jump = 10.0 ** (1.0 / 3.0)                          # cube-root sizes 1, 1, 10^(1/3)
    assert _f32(more["patches"]["inlet"]["size_step_b64"])[0] == pytest.approx(1.0, abs=1e-5)
    assert _f32(more["patches"]["outlet"]["size_step_b64"])[0] == pytest.approx(jump, rel=1e-5)
    assert more["patches"]["wall"]["count"] == q["patches"]["wall"]["count"]
    assert more["metrics"]["size_step"]["max"] == pytest.approx(jump, rel=1e-5)
    assert set(q["metrics"]) == {"non_ortho", "skewness", "aspect_ratio"}       # today's, unchanged


gmsh = pytest.importorskip("gmsh")


def test_a_real_gmsh_solid_lists_every_measure_and_a_thinned_view_keeps_them(tmp_path):
    from meshpipeline.engines import fea_view_quality as FV
    from meshpipeline.engines.gmsh import viewer_surface as VS
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("box")
        gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1)
        gmsh.model.occ.synchronize()
        gmsh.model.addPhysicalGroup(2, [t for _d, t in gmsh.model.getEntities(2)])
        gmsh.model.addPhysicalGroup(3, [1])
        gmsh.option.setNumber("Mesh.MeshSizeMax", 0.15)
        gmsh.option.setNumber("Mesh.ElementOrder", 2)
        gmsh.model.mesh.generate(3)
        gmsh.write(str(tmp_path / "mesh.msh"))
    finally:
        gmsh.finalize()
    mesh = VS.read_msh(tmp_path, by_face=True)
    fields = FV.fields_for(mesh, tmp_path, shell=False)
    keys = [e["key"] for e in QM.available({"quality_fields": fields})]
    assert {"scaled_jacobian", "aspect_ratio", "min_dihedral", "max_dihedral", "jac_ratio", "edge_ratio",
            "min_face_angle", "max_face_angle", "size_step"} <= set(keys)
    for name, polys in mesh["patches"]:
        assert fields[QM.MORE]["patches"][name]["count"] == len(polys)
    # thinned (a mesh kept in the bucket): the further measures follow every drawn triangle, the worst near it
    shown = VS.downsample(mesh, 200)
    thin = FV.remap(fields, mesh, shown)
    for name, polys in shown["patches"]:
        got = _f32(thin[QM.MORE]["patches"][name]["max_dihedral_b64"])
        full = _f32(fields[QM.MORE]["patches"][name]["max_dihedral_b64"])
        assert len(got) == len(polys) < len(full) and np.nanmax(got) == pytest.approx(full.max())
