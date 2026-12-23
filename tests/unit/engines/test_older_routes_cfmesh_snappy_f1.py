# Responsibility: Verify what Opus's snappyHexMesh / cfMesh builds say: cfMesh takes no quality limit while meshing and
#   its row says so; the numbers in the route's words are the runners' own constants; the build's words state facts and
#   promise no typed reply; a builder-loop call the engineer's routes replaced builds nothing and says why.
# Boundaries: engineer/routes/foam_cfd (defaults, strategy), engines/cfmesh/cfmesh_runner,
#   engines/snappy/snappy_runner.configure_mesh; no mesher runs, fakes only.
from __future__ import annotations

import pytest

from meshpipeline.engines.cfmesh import cfmesh_runner as C

SCENE = {"parts": [{"id": "P1"}]}


def _route(name: str):
    from meshpipeline.engineer.routes import foam_cfd as FC
    cls = {"snappy": FC.SnappyCfd, "cfmesh": FC.CfMeshCfd, "cfmesh_inside": FC.CfMeshInside}[name]
    return cls.__new__(cls)


# ------------------------------------------------------------------------- before the plan step: what Opus reads
def test_before_the_plan_the_inside_defaults_read_cfmeshs_cells_across_constant():
    d = _route("cfmesh_inside").defaults(SCENE)
    assert f"about {C.CFMESH_CELLS_ACROSS:g} cells across" in d["wall_cells"]


# ---------------------------------------------------------------------- cfMesh takes no quality limit while meshing
def test_a_quality_limit_is_told_as_not_applied():
    applied: list = []
    s = _route("cfmesh").strategy([{"id": "q1", "op": "quality_limits", "max_non_ortho": 75}], SCENE, {}, applied, [])
    row = next(r for r in applied if r["id"] == "q1")
    assert "max_non_ortho" not in s and row["done"] is False and "no quality setting while meshing" in row["note"]


# ------------------------------------------------------------------------------------- words: facts, no promises
def test_snappy_strict_quality_words_read_the_dicts_own_skewness_bar(monkeypatch):
    from meshpipeline.engines.snappy import snappy_runner as R
    applied: list = []
    import meshpipeline.cad.analysis as A
    monkeypatch.setattr(A, "recommend_refinement", lambda analysis, max_cells=0: {"base_cell": 0.016, "afford_level": 2})
    s = _route("snappy").strategy([{"id": "q", "op": "quality_limits", "max_skewness": R.MAX_INTERNAL_SKEWNESS}],
                                  SCENE, {}, applied, [])
    assert s["quality"] == "strict"
    assert f"skewness under {R.MAX_INTERNAL_SKEWNESS:g}" in next(r for r in applied if r["id"] == "q")["note"]


# --------------------------------------------------------------------------- builder-loop calls the routes replaced
def test_cfmesh_internal_configure_is_the_engineers_route_only(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "_configure_external_3d", lambda ws, **kw: pytest.fail("must not mesh it as external"))
    (tmp_path / "flow_topology").write_text("internal")
    out = C.configure_mesh(tmp_path, geometry_file="input.stl", strategy={}, wall_patch="wall",
                           contract_patches=[{"name": "wall", "type": "wall"}], args={}, cell_budget=1_000_000)
    assert out["success"] is False and "configure_staged" in out["error"]


def test_cfmesh_inside_tells_what_the_staging_decided_with_the_build(tmp_path, monkeypatch):
    # the engineer's route reads `told` and drops the builder's "next": the staging's own lines travel in `told`
    import meshpipeline.engines.workspace_facts as WF
    monkeypatch.setattr(WF, "read_input_kind", lambda ws: "fluid-domain")
    monkeypatch.setattr(C, "_stage_passages", lambda ws, srcs, wall, decl, feature_angle=30.0: {
        "srcs": srcs, "sizing": {}, "bbox": None, "notes": ["the closed piece no opening touches is left out"]})
    monkeypatch.setattr(C, "prepare_surface_internal", lambda ws, **kw: {
        "body_bbox": ([0.0, 0.0, 0.0], [1.0, 1.0, 1.0]), "surface_file": "geom.stl"})
    monkeypatch.setattr(C, "_passage_sizing", lambda *a, **kw: (0.01, None))
    monkeypatch.setattr(C, "_opening_widths", lambda *a, **kw: {})
    monkeypatch.setattr(C, "_wall_area_of", lambda *a, **kw: None)
    monkeypatch.setattr(C, "render_cfmesh_case", lambda ws, **kw: {"told": ["The budget line"]})
    out = C.configure_staged(tmp_path, t={"binding": {"size_notes": ["inlet: 8 mm given, 10 mm measured"]}},
                             srcs={"wall": "w.stl", "inlet": "i.stl"}, wall_key="wall", declaration=[],
                             sizing_declaration=[], strategy={}, wall_patch="wall",
                             contract_patches=[{"name": "wall", "type": "wall"}], args={}, cell_budget=1_000_000)
    assert out["success"] and "next" not in out
    assert out["told"][0] == "The budget line"
    assert out["told"][1] == "The closed piece no opening touches is left out"
    assert "the measured opening is used: inlet: 8 mm given, 10 mm measured" in out["told"][2]
    assert not any("Tell the user" in t for t in out["told"])


def test_an_opus_plan_past_the_standard_machine_is_priced_for_its_memory(tmp_path):
    # Opus's builds read no notes, so the plan carries no `over_limit` and no user count: its cells alone decide
    from meshpipeline.contracts import mesh_machine as MM
    cells = 50_000_000                                  # past what the speed machine's memory holds
    d = C.machine_for_plan(tmp_path, {"estimated_cells": cells, "estimated_seconds": 60.0})
    assert d.get("where") == "gce" and d.get("machine") != MM.SPEED_MACHINE_NAME, d
    assert MM.cells_carried(d) >= min(cells, MM.ceiling_cells()), d
    # one the speed machine holds still goes there (RUN-13), with the job to fall back to
    (tmp_path / "small").mkdir()
    s = C.machine_for_plan(tmp_path / "small", {"estimated_cells": 15_000_000, "estimated_seconds": 60.0})
    assert s["machine"] == MM.SPEED_MACHINE_NAME and s["cloud_fits"], s


def test_snappy_configure_on_the_engineers_route_carries_no_builder_directive(tmp_path, monkeypatch):
    # wave 11 (cfd D2): snappy is built only by the engineer's route, which reads the case and `told`; the builder-loop
    # "Call run_mesh NOW" line is gone from the result
    pytest.importorskip("OCP.STEPControl")
    from pathlib import Path

    from tests._geometry_support import materialized
    from tests.engine_workspaces import engineer_box
    from tests.unit.cad.test_surface_family_metres import _cube_stl

    from meshpipeline.cad.staging import prepare_surface
    from meshpipeline.contracts.geometry_units import LengthUnit
    from meshpipeline.engines.snappy import snappy_runner as R

    geom = materialized(tmp_path / "stl", unit=LengthUnit.metre, filename="body.stl")
    _cube_stl(Path(geom.local_path), 1.0)
    ws = tmp_path / "sn"
    surface = prepare_surface(geom, ws / "input.stl", engine="snappy")
    monkeypatch.setattr(R, "prepare_surface", lambda ws, **kw: {"surface_name": "body", "feature_file": "body.eMesh"})
    monkeypatch.setattr(R, "render_snappy_case", lambda ws, **kw: {"told": ["The wake line"]})
    out = R.configure_mesh(ws, geometry_file="input.stl", surface=surface, strategy={}, wall_patch="body",
                           contract_patches=[{"name": "body", "type": "wall"}], args=engineer_box(ws, surface),
                           cell_budget=1_000_000)
    assert out["success"] and out["told"] == ["The wake line"] and "next" not in out
