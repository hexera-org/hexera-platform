# Responsibility: Verify the external snappyHexMesh case carries no sealed-space points: no caller hands the
# renderer any since the rules driver left, so the dictionary writes no leak closure and the summary no record.
# Boundaries: the renderer only; the reading is tested in test_sealed_cavities.
from __future__ import annotations

from meshpipeline.engines.snappy import snappy_runner as R

RENDER_REC = {"base_cell": 0.041666666666666664, "surface_level": (2, 2), "afford_level": 3,
              "feature_level": 3, "feature_level_true": 3, "budget_capped": False,
              "distance_bands": [(0.0625, 2), (0.25, 1)], "resolve_feature_angle": 35.0,
              "min_feature": 0.001, "surface_area": 1.0, "cells_across_min_feature": 8}


def _render(tmp_path, **kw):
    (tmp_path / "system").mkdir(parents=True, exist_ok=True)
    return R.render_snappy_case(
        tmp_path, surface_name="body", feature_file="body.eMesh",
        analysis={"bbox_min": [0, 0, 0], "bbox_max": [1, 1, 1], "L": 1.0},
        recommendation=RENDER_REC, domain_min=[-4.0, -3.0, -3.0], domain_max=[7.0, 4.0, 4.0],
        strategy={"n_layers": 5, "last_layer_rel": 0.35, "max_cells": 2_000_000}, **kw)


def test_no_sealed_points_leave_no_trace(tmp_path):
    summary = _render(tmp_path)
    text = (tmp_path / "system" / "snappyHexMeshDict").read_text()
    assert "locationsOutsideMesh" not in text and "useLeakClosure" not in text
    assert "sealed_points" not in summary
