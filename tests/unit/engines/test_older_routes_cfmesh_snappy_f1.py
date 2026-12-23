# Responsibility: Verify wave 4 F1 on Opus's snappyHexMesh / cfMesh builds: before the plan step Opus reads cfMesh's
#   near-edge rescue edge with its defaults; a max_non_ortho Opus sets in quality_limits is the edge the rescue judges
#   the built mesh by (looser or tighter than the engine's own), written beside the case and read on the mesh machine;
#   the numbers in the route's words are the runners' own constants; the build's words state facts and promise no
#   typed reply ("in the notes"); a builder-loop call the engineer's routes replaced builds nothing and says why.
# Boundaries: engineer/routes/foam_cfd (defaults, strategy), engines/cfmesh/{cfmesh_runner,native,rescue},
#   engines/snappy/snappy_runner.configure_mesh; no mesher runs, fakes only.
from __future__ import annotations

import json

import pytest

from meshpipeline.engines.cfmesh import cfmesh_runner as C
from meshpipeline.engines.cfmesh import native as N
from meshpipeline.engines.cfmesh import rescue as RS

SCENE = {"parts": [{"id": "P1"}]}


def _route(name: str):
    from meshpipeline.engineer.routes import foam_cfd as FC
    cls = {"snappy": FC.SnappyCfd, "cfmesh": FC.CfMeshCfd, "cfmesh_inside": FC.CfMeshInside}[name]
    return cls.__new__(cls)


# ------------------------------------------------------------------------- before the plan step: what Opus reads
def test_before_the_plan_opus_reads_cfmeshs_rescue_edge_from_the_rescue_itself():
    d = _route("cfmesh").defaults(SCENE)
    assert f"past {RS.NEAR_EDGE_NON_ORTHO:g} degrees" in d["added_by_the_mesher"]
    assert "max_non_ortho of quality_limits" in d["added_by_the_mesher"]


def test_before_the_plan_the_inside_defaults_read_cfmeshs_cells_across_constant():
    d = _route("cfmesh_inside").defaults(SCENE)
    assert f"about {C.CFMESH_CELLS_ACROSS:g} cells across" in d["wall_cells"]


# ---------------------------------------------------------------------- Opus's quality limit is the rescue's edge
def test_opus_max_non_ortho_reaches_the_strategy_and_is_said_applied():
    applied: list = []
    s = _route("cfmesh").strategy([{"id": "q1", "op": "quality_limits", "max_non_ortho": 75}], SCENE, {}, applied, [])
    assert s["max_non_ortho"] == 75.0
    row = next(r for r in applied if r["id"] == "q1")
    assert row["done"] is True and "past 75 degrees" in row["note"]
    applied = []
    s = _route("cfmesh").strategy([{"id": "q2", "op": "quality_limits", "max_skewness": 3}], SCENE, {}, applied, [])
    assert "max_non_ortho" not in s
    assert next(r for r in applied if r["id"] == "q2")["done"] is False


def test_the_limit_is_written_beside_the_case_and_read_back(tmp_path):
    C.write_quality_limit(tmp_path, {"max_non_ortho": 72})
    assert C.quality_limit(tmp_path) == 72.0
    C.write_quality_limit(tmp_path, {})                         # a later build that set none leaves no stale edge
    assert C.quality_limit(tmp_path) is None and not (tmp_path / C.QUALITY_LIMIT_FILE).exists()


def test_render_writes_opus_limit_with_the_case(tmp_path):
    C.render_cfmesh_case(tmp_path, surface_file="geom.fms", wall_patch="body",
                         patches=[{"name": "body", "type": "wall"}, {"name": "farfield", "type": "farfield"}],
                         body_bbox=([0, 0, 0], [1, 1, 1]), L=1.0, domain_min=[-5, -5, -5], domain_max=[5, 5, 5],
                         strategy={"max_non_ortho": 68})
    assert json.loads((tmp_path / C.QUALITY_LIMIT_FILE).read_text()) == {"max_non_ortho": 68.0}


def test_opus_limit_is_the_edge_looser_or_tighter_than_ours():
    ours = RS.NEAR_EDGE_NON_ORTHO
    just_past_ours = {"max_non_ortho": ours + 2.0}
    assert RS.near_edge(just_past_ours)                                        # ours fires
    assert RS.near_edge(just_past_ours, ours + 5.0, opus=True) == ""            # Opus's looser limit holds
    why = RS.near_edge({"max_non_ortho": ours - 2.0}, ours - 5.0, opus=True)    # Opus's tighter one fires
    assert why.endswith(f"(over {ours - 5.0:.0f}, the limit Opus set)")
    # the notes' limit on the kept 2D route only ever tightens ours, and says whose it is in plain words
    assert RS.near_edge(just_past_ours, ours + 5.0) != ""
    assert "you" not in RS.near_edge({"max_non_ortho": ours - 2.0}, ours - 5.0)


def test_the_mesh_machine_rescue_takes_opus_limit(tmp_path, monkeypatch):
    C.write_quality_limit(tmp_path, {"max_non_ortho": RS.NEAR_EDGE_NON_ORTHO + 5.0})
    seen = {}
    monkeypatch.setattr(RS, "rescue", lambda ws, q, **kw: seen.update(kw) or q)
    q = {"max_non_ortho": RS.NEAR_EDGE_NON_ORTHO + 2.0}
    # past ours but inside Opus's: no rescue is run at all
    assert N._rescued(tmp_path, q, bashrc="", timing={}, t0=0.0, timeout=100, is_2d=False) is q and not seen
    C.write_quality_limit(tmp_path, {"max_non_ortho": RS.NEAR_EDGE_NON_ORTHO - 5.0})
    q = {"max_non_ortho": RS.NEAR_EDGE_NON_ORTHO - 2.0}
    N._rescued(tmp_path, q, bashrc="", timing={}, t0=0.0, timeout=100, is_2d=False)
    assert seen["limit"] == RS.NEAR_EDGE_NON_ORTHO - 5.0 and seen["opus_limit"] is True


# ------------------------------------------------------------------------------------- words: facts, no promises
def test_the_dropped_opening_words_state_the_fact_and_promise_no_typed_reply():
    assert "notes" not in N.PORT_REGION_WAY_OUT and "ask for" not in N.PORT_REGION_WAY_OUT
    assert "a smaller cell size near that opening" in N.PORT_REGION_WAY_OUT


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
