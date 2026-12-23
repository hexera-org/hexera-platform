# Every criterion of the several-region engine reads a key its quality record carries (one that reads none is a check that
# never runs), and its layers are counted on each region's own mesh, on the walls given layers.
from __future__ import annotations

from pathlib import Path

from tests.unit.engines.test_layer_census import _write_column_mesh

from meshpipeline.engines.quality_criteria import evaluate, measurements_from_manifest
from meshpipeline.engines.snappy_multiregion.criteria import CRITERIA_ROWS
from meshpipeline.engines.snappy_multiregion.multiregion_runner import layers_onto


def _row(rows, key):
    return next(r for r in rows if r["key"] == key)


def test_layer_coverage_criterion_reads_the_manifest_key():
    manifest = {"quality": {"layer_coverage_pct": 46.1, "rc": 0, "timed_out": False},
                "patch_face_counts": {}, "patch_types": {}}
    rows = evaluate("snappy_multiregion", measurements_from_manifest(manifest))
    row = _row(rows, "layer_coverage_pct")
    assert row["measured"] == 46.1
    assert row["passed"] is True


def test_zero_coverage_now_measurably_fails_the_advisory():
    manifest = {"quality": {"layer_coverage_pct": 0.0},
                "patch_face_counts": {}, "patch_types": {}}
    rows = evaluate("snappy_multiregion", measurements_from_manifest(manifest))
    row = _row(rows, "layer_coverage_pct")
    assert row["measured"] == 0.0
    assert row["passed"] is False            # advisory, but it now SAYS so with a number


def test_every_multiregion_criterion_key_is_a_manifest_quality_key():
    # The generalized lesson: a criterion whose key matches no manifest field is a check that
    # never runs. rc/timed_out are build-time keys write_manifest records from the native run;
    # every other criterion must read a key check_mesh() or layers_onto() writes.
    manifest_quality_keys = {"rc", "timed_out",
                             # check_mesh()
                             "cells", "fatal", "skew_fraction", "max_non_ortho", "regions",
                             "regions_missing", "regions_undeclared", "interface_ok",
                             "interfaces", "interface_mismatch", "mesh_ok",
                             # layers_onto()
                             "layer_coverage_pct"}
    for c in CRITERIA_ROWS:
        assert c.key in manifest_quality_keys, (
            f"criterion {c.key!r} reads a key the manifest never carries - it can never "
            "evaluate")


def _case(ws: Path) -> None:
    (ws / "system").mkdir(parents=True)
    (ws / "system" / "snappyHexMeshDict").write_text(
        'castellatedMesh true;\naddLayers true;\naddLayersControls { relativeSizes true; layers { "fluid_to_plate" '
        '{ nSurfaceLayers 3; } } expansionRatio 1.2; }')
    for name, heights, wall in (("fluid", [0.05, 0.06, 0.072, 1.0], "fluid_to_plate"), ("plate", [1.0, 1.0], "plate_to_fluid")):
        pm = ws / "constant" / name / "polyMesh"
        _write_column_mesh(pm, heights)
        (pm / "boundary").write_text((pm / "boundary").read_text().replace("wall { type wall;", f"{wall} {{ type wall;"))


def test_the_layers_are_counted_on_the_walls_that_were_given_them(tmp_path, monkeypatch):
    from meshpipeline.engines.snappy_multiregion import multiregion_runner as MR
    _case(tmp_path)
    monkeypatch.setattr(MR, "_region_dirs", lambda ws: ["fluid", "plate"])
    q = {"cells": 10000}
    layers_onto(tmp_path, q)
    assert q["cells"] == 10000 and q["layer_coverage_pct"] == 100.0 and q["layers_requested"] == 3
    assert set(q["per_patch_layers"]) == {"fluid_to_plate"}                 # (the solid's side of the wall was given none)
    rows = evaluate("snappy_multiregion", measurements_from_manifest({"quality": q}))
    assert _row(rows, "layer_coverage_pct")["passed"] is True


def test_a_case_without_layers_leaves_the_record_as_it_was(tmp_path):
    q = {"cells": 5}                                    # absent evidence reads as not measured, never as a number
    layers_onto(tmp_path, q)
    assert q == {"cells": 5}
    row = _row(evaluate("snappy_multiregion", measurements_from_manifest({"quality": q})), "layer_coverage_pct")
    assert row["measured"] is None and row["passed"] is None
