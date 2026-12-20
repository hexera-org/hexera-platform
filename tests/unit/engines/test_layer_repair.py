# Responsibility: Verify the LOCAL layer repair - a pass whose prism layers folded loses its layers
# only round the spots checkMesh located, never across whole classifier classes - and the layer
# controls every snappy case is authored with.
# Boundaries: the policy, the located evidence and the dict this system authors; the mesher's own
# response is measured in the lab (production image), not here.
from __future__ import annotations

import pytest

from meshpipeline.agents.reviewer.context import layer_policy_line
from meshpipeline.engines.snappy import foam_exec as FE
from meshpipeline.engines.snappy import snappy_runner as R

# base_cell 1/24, level 2 -> intended wall cell 1/96 ~ 0.0104 m
REC = {"base_cell": 1.0 / 24, "surface_level": (2, 2), "afford_level": 3,
       "feature_level": 3, "feature_level_true": 3, "budget_capped": False,
       "distance_bands": [(0.0625, 2), (0.25, 1)], "resolve_feature_angle": 35.0,
       "min_feature": 0.001, "surface_area": 1.0, "cells_across_min_feature": 8}
STRATEGY = {"n_layers": 3, "last_layer_rel": 0.35, "max_cells": 2_000_000}
H = (1.0 / 24) / 4
ANALYSIS = {"bbox_min": [0.0, 0.0, 0.0], "bbox_max": [1.0, 1.0, 1.0],
            "extent": [1.0, 1.0, 1.0], "diag": 1.7320508, "L": 1.0,
            "surface_area": 6.0, "min_feature": 0.05, "curvature_hi": 0.05}


def plate(n=20, size=1.0, z=0.0):
    """A flat square of 2*n*n triangles in the z plane, as prepare_surface hands them over."""
    tris = []
    s = size / n
    for i in range(n):
        for j in range(n):
            a, b = (i * s, j * s, z), ((i + 1) * s, j * s, z)
            c, d = ((i + 1) * s, (j + 1) * s, z), (i * s, (j + 1) * s, z)
            tris += [[a, b, c], [a, c, d]]
    return tris


# -- every case: the layer controls ----------------------------------------------------------


def test_every_snappy_case_asks_snappy_to_try_every_layer_point(tmp_path):
    (tmp_path / "system").mkdir()
    R.render_snappy_case(tmp_path, surface_name="body", feature_file="body.eMesh",
                         analysis=ANALYSIS, recommendation=REC, domain_min=[-4.0, -3.0, -3.0],
                         domain_max=[7.0, 4.0, 4.0], strategy=STRATEGY)
    d = (tmp_path / "system" / "snappyHexMeshDict").read_text()
    assert f"layerTerminationAngle {R.LAYER_TERMINATION_ANGLE};" in d
    assert R.LAYER_TERMINATION_ANGLE == -180
    assert "nBufferCellsNoExtrude 0;" in d and "featureAngle 130;" in d


def _quality_block(d: str) -> tuple[str, str]:
    q = d[d.index("meshQualityControls"):]
    return q[:q.index("relaxed")], q[q.index("relaxed"):]


def test_balanced_keeps_the_tet_check_for_the_snap_and_relaxes_it_for_layers_only(tmp_path):
    (tmp_path / "system").mkdir()
    R.render_snappy_case(tmp_path, surface_name="body", feature_file="body.eMesh",
                         analysis=ANALYSIS, recommendation=REC, domain_min=[-4.0, -3.0, -3.0],
                         domain_max=[7.0, 4.0, 4.0], strategy=STRATEGY)
    d = (tmp_path / "system" / "snappyHexMeshDict").read_text()
    main, relaxed = _quality_block(d)
    # the snap reads the main set: inverted cells are refused there
    assert "minTetQuality 1e-13;" in main
    # the layer stage reads the relaxed set from its first iteration, tet check off there only
    assert "nRelaxedIter 0;" in d and "minTetQuality -1e30;" in relaxed
    # the snap keeps 65; the layer stage sits just under the limit the verdict judges the mesh by (VER-2, 70)
    assert "maxNonOrtho 65;" in main and "maxNonOrtho 68;" in relaxed
    from meshpipeline.engines.verdict_limits import PRODUCTION_LIMITS
    limit = next(lim for lim in PRODUCTION_LIMITS if lim.key == "max_non_ortho" and "snappy" in lim.engines)
    assert R.LAYER_MAX_NON_ORTHO == limit.limit - R.LAYER_NON_ORTHO_MARGIN


def test_strict_is_unchanged(tmp_path):
    (tmp_path / "system").mkdir()
    R.render_snappy_case(tmp_path, surface_name="body", feature_file="body.eMesh",
                         analysis=ANALYSIS, recommendation=REC, domain_min=[-4.0, -3.0, -3.0],
                         domain_max=[7.0, 4.0, 4.0], strategy={**STRATEGY, "quality": "strict"})
    d = (tmp_path / "system" / "snappyHexMeshDict").read_text()
    main, relaxed = _quality_block(d)
    assert "minTetQuality 1e-13;" in main and "minTetQuality" not in relaxed
    assert "nRelaxedIter 6;" in d and "maxThicknessToMedialRatio 0.3;" in d


# -- where the mesh is invalid ------------------------------------------------------------------


def test_obj_face_centres_reads_writemeshobj_output():
    text = ("v 4.62182 0.775399 0.748599\nv 4.62181 0.775306 0.746923\n"
            "v 4.61535 0.775646 0.749095\nv 4.61591 0.774761 0.742294\nf 1 2 3 4 1\n")
    (c,) = FE._obj_face_centres(text)
    assert c == pytest.approx([4.6187225, 0.775278, 0.74672775])
    # a file of bare vertices (no face records) still places the spot
    assert FE._obj_face_centres("v 1 2 3\n") == [[1.0, 2.0, 3.0]]
    assert FE._obj_face_centres("") == []


def test_fatal_points_turns_checkmesh_sets_into_spots(tmp_path, monkeypatch):
    sets = tmp_path / "constant" / "polyMesh" / "sets"
    sets.mkdir(parents=True)
    (sets / "wrongOrientedFaces").write_text("1\n(\n7\n)\n")
    calls = []

    def fake_run(cmd, cwd, **kw):
        calls.append(cmd[-1])
        (tmp_path / "meshPoints_constant_wrongOrientedFaces.obj").write_text(
            "v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf 1 2 3 4 1\n")

    monkeypatch.setattr(FE, "run_guarded", fake_run)
    pts = FE.fatal_points(tmp_path)
    assert pts == [[0.5, 0.5, 0.0]]
    assert len(calls) == 1 and "writeMeshObj -constant -faceSet wrongOrientedFaces" in calls[0]
    assert not list(tmp_path.glob("*.obj")), "the tool's output is cleaned up"
    # no set written -> nothing located, nothing run
    (sets / "wrongOrientedFaces").unlink()
    assert FE.fatal_points(tmp_path) == [] and len(calls) == 1


def test_fatal_points_are_capped_to_a_sample(tmp_path, monkeypatch):
    sets = tmp_path / "constant" / "polyMesh" / "sets"
    sets.mkdir(parents=True)
    (sets / "zeroVolumeCells").write_text("x")

    def fake_run(cmd, cwd, **kw):
        (tmp_path / "cells.obj").write_text("".join(f"v {i} 0 0\n" for i in range(50)))

    monkeypatch.setattr(FE, "run_guarded", fake_run)
    assert len(FE.fatal_points(tmp_path, limit=10)) == 10


# -- the repair --------------------------------------------------------------------------------


def test_the_repair_region_is_folded_back_into_the_declared_wall(tmp_path):
    (tmp_path / "system").mkdir()
    out = R.render_snappy_case(tmp_path, surface_name="car", feature_file="car.eMesh",
                               analysis=ANALYSIS, recommendation=REC,
                               domain_min=[-4.0, -3.0, -3.0], domain_max=[7.0, 4.0, 4.0],
                               strategy=STRATEGY, surface_regions=["car", "car_repair"],
                               layer_counts={"car": 3, "car_repair": 0}, class_regions=True)
    d = (tmp_path / "system" / "snappyHexMeshDict").read_text()
    assert "car { nSurfaceLayers 3; } car_repair { nSurfaceLayers 0; }" in d
    cp = (tmp_path / "system" / "createPatchDict").read_text()
    assert "patches (car car_repair)" in cp
    assert out["merged_regions"] == ["car_repair"]


def test_the_reviewer_is_told_exactly_what_the_repair_left_out():
    line = layer_policy_line({"mode": "split", "requested_layers": 3, "repair_stage": 1,
                              "classes": {"normal": {"n_layers": 3, "area_frac": 0.9},
                                          "repair": {"n_layers": 0, "area_frac": 0.0123,
                                                     "points": 2, "radius_m": 0.05}}})
    assert "2 spot(s)" in line and "50.0 mm" in line and "1.2% of the wall area" in line
    assert "full 3 layers" in line and "real finding" in line


# -- the driver's decision ---------------------------------------------------------------------


FATAL = {"fatal": ["incorrectly oriented faces"], "fatal_points": [[0.5, 0.5, 0.002]]}


