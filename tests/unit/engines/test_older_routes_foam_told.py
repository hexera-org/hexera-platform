# Responsibility: Verify NUMBERS INSIDE OPUS'S snappyHexMesh / cfMesh BUILDS ARE OPUS'S OR TOLD (clean-out, 20 Dec; lead
#   decision 4): before the plan step Opus reads each mesher's own numbers and what it adds by itself from the runner
#   that uses them; Opus's growth is the expansionRatio snappyHexMesh writes; Opus's cell count is never raised by the
#   mesher's own refinement; what the mesher's plan and run decided by itself (wake, near-body box, budget raises, the
#   cfMesh count drive and near-edge rescue) reaches the build's notes; a size Opus set is never rescaled by the drive.
# Boundaries: engineer/routes/foam_cfd (defaults, strategy, build's notes), engines/snappy/snappy_runner.render_snappy_case,
#   engines/cfmesh/{count_drive,native}; no mesher runs, fakes only.
from __future__ import annotations

import json
from pathlib import Path

import pytest

from meshpipeline.engines import far_field as FF
from meshpipeline.engines.cfmesh import cfmesh_runner as C
from meshpipeline.engines.cfmesh import count_drive as CD
from meshpipeline.engines.cfmesh import native as N
from meshpipeline.engines.size_brake import SIZE_BRAKE_MARGIN
from meshpipeline.engines.snappy import snappy_runner as R
from meshpipeline.engines.wake_region import WakeRequest

SCENE = {"parts": [{"id": "P1"}]}


def _route(name: str):
    from meshpipeline.engineer.routes import foam_cfd as FC
    cls = {"snappy": FC.SnappyCfd, "cfmesh": FC.CfMeshCfd}[name]
    return cls.__new__(cls)


# ------------------------------------------------------------------------- before the plan step: what Opus reads
def test_before_the_plan_opus_reads_snappys_own_numbers_from_its_runner():
    d = _route("snappy").defaults(SCENE)
    assert d["layers"]["count"] == R.EXTERNAL_LAYERS and d["layers"]["growth"] == R.EXTERNAL_EXPANSION
    assert f"the last {R.EXTERNAL_LAST_LAYER_REL:g} of the wall cell" in d["layers"]["rule"]
    assert d["cells"]["planned"] == R.EXTERNAL_MAX_CELLS
    from meshpipeline.engines.cell_need import build_without_asking
    assert d["cells"]["most_without_asking"] == build_without_asking()
    # what it adds by itself is said before the build, not found after it
    assert "wake" in d["added_by_the_mesher"] and "corrected by a first coarse cut" in d["added_by_the_mesher"]
    assert "far_field" in d


def test_before_the_plan_opus_reads_that_cfmesh_lays_no_layers_unless_set():
    d = _route("cfmesh").defaults(SCENE)
    assert d["layers"].startswith("no boundary layers unless set")
    assert f"{C.DEFAULT_LAYER_GROWTH:g}" in d["layers"]
    assert f"{C.EXTERNAL_MAX_HALVINGS} halvings" in d["sizes"]
    assert "count driven to the plan" in d["added_by_the_mesher"] and "second tries" in d["added_by_the_mesher"]


# ------------------------------------------------------------------------------------- Opus's growth, as written
def _strategy(controls, monkeypatch):
    import meshpipeline.cad.analysis as A
    monkeypatch.setattr(A, "recommend_refinement", lambda analysis, max_cells=0: {"base_cell": 0.016, "afford_level": 2})
    applied: list = []
    s = _route("snappy").strategy(controls, SCENE, {}, applied, [])
    return s, {r["id"]: r for r in applied}


ANALYSIS = {"bbox_min": [0.0, 0.0, 0.0], "bbox_max": [1.0, 0.4, 0.3], "L": 1.0, "extent": [1.0, 0.4, 0.3]}
REC = {"base_cell": 0.1, "surface_level": [4, 4], "afford_level": 4, "feature_level": 5,
       "distance_bands": [(0.2, 3), (0.8, 2)], "resolve_feature_angle": 30}
MARGINS = {"domain_margin": {"up": 5, "down": 10, "side": 5, "vert": 5}}


def _render(ws: Path, strategy: dict, wake=None) -> tuple[dict, str]:
    (ws / "system").mkdir(parents=True, exist_ok=True)
    s = {**MARGINS, **strategy}
    dmin, dmax = FF.far_field_box(ANALYSIS["bbox_min"], ANALYSIS["bbox_max"], MARGINS["domain_margin"], flow_axis="+x")
    out = R.render_snappy_case(ws, surface_name="body", feature_file="body.eMesh", analysis=ANALYSIS,
                               recommendation=REC, domain_min=dmin, domain_max=dmax, strategy=s, wake=wake)
    return out, (ws / "system" / "snappyHexMeshDict").read_text()


def test_opus_growth_is_the_expansion_ratio_snappy_writes(monkeypatch, tmp_path):
    s, rows = _strategy([{"id": "C1", "op": "layers", "count": 5, "growth": 1.35, "where": ["all"]}], monkeypatch)
    assert s["expansion_ratio"] == 1.35 and "growing 1.35" in rows["C1"]["note"]
    out, d = _render(tmp_path / "a", s)
    assert "expansionRatio 1.35;" in d and out["expansion_ratio"] == 1.35
    # with a first layer, the height asked goes into the dict in metres, with the growth asked
    s, rows = _strategy([{"id": "C2", "op": "size", "size_mm": 2.0, "where": ["all"]},
                         {"id": "C1", "op": "layers", "count": 4, "first_mm": 0.1, "growth": 1.3, "where": ["all"]}],
                        monkeypatch)
    assert s["expansion_ratio"] == 1.3 and s["first_layer_m"] == pytest.approx(0.1e-3)
    assert rows["C1"]["note"].count("growing") == 1
    # no growth set: the mesher's own, the number its defaults told
    _out, d = _render(tmp_path / "b", {"n_layers": 3})
    assert f"expansionRatio {R.EXTERNAL_EXPANSION:g};" in d


# -------------------------------------------------------------------------- Opus's count, never raised past
def test_opus_count_is_never_raised_by_the_meshers_own_refinement(monkeypatch, tmp_path):
    ours, _d = _render(tmp_path / "ours", {"max_cells": 400_000}, wake=WakeRequest(flow_axis="+x"))
    assert ours["max_cells"] > 400_000, "the near wake and the box round the body raise a plan nobody counted"
    assert any("budget was raised" in t for t in ours["told"])
    s, rows = _strategy([{"id": "C1", "op": "count_target", "elements": 400_000}], monkeypatch)
    assert s[R.COUNT_SET] is True and s["max_cells"] == 400_000
    theirs, d = _render(tmp_path / "theirs", s, wake=WakeRequest(flow_axis="+x"))
    # (the count sets the wall cell, engines/snappy/count_case; this is only where the mesher gives up cutting)
    assert theirs["max_cells"] == 400_000 and f"maxGlobalCells {int(SIZE_BRAKE_MARGIN * 400_000)};" in d
    assert not any("budget was raised" in t for t in theirs["told"])


# ------------------------------------------------------------------------ what the mesher did, in the notes
def test_snappys_own_plan_is_told_and_reaches_the_builds_notes(monkeypatch, tmp_path):
    out, _d = _render(tmp_path / "case", {"max_cells": 400_000}, wake=WakeRequest(flow_axis="+x"))
    assert out["told"][0].startswith("Wake refined") and all(t[0].isupper() for t in out["told"])

    from meshpipeline.engineer.routes import foam_cfd as FC
    from meshpipeline.engineer.routes import hexcore as HC
    from meshpipeline.engines import registry
    route = FC.SnappyCfd(tmp_path / "part.step")
    monkeypatch.setattr(registry, "get_spec", lambda name: type("S", (), {"scaffold_workspace": lambda self, c: None})())
    monkeypatch.setattr(FC.FoamCfd, "_configure", lambda self, *a: ({"success": True, **out}, {"engine": "snappy"}))

    def no_machine(*_a, **_k):
        raise RuntimeError("no mesh machine here")
    monkeypatch.setattr(HC, "run_case", no_machine)
    got = route.build(tmp_path / "run", "b1", [])
    assert not got.ok and all(t in got.notes for t in out["told"])


def test_a_size_opus_set_is_never_rescaled_by_the_count_drive(tmp_path):
    ws = tmp_path / "case"
    (ws / "system").mkdir(parents=True)
    (ws / "flow_topology").write_text("external")
    (ws / C.RUN_PLAN_FILE).write_text(json.dumps({"estimated_cells": 4_000_000}))
    assert CD.drivable(ws), "no size set: the mesher's own sizes may be driven to the plan (and told)"
    CD.mark_sizes_given(ws)
    assert CD.sizes_given(ws) and not CD.drivable(ws)
    assert json.loads((ws / C.RUN_PLAN_FILE).read_text())["estimated_cells"] == 4_000_000


def test_the_count_drive_and_the_near_edge_rescue_are_told_with_the_mesh(tmp_path):
    ws = tmp_path / "case"
    (ws / "system").mkdir(parents=True)
    from meshpipeline.engines.cfmesh import budgets as B
    B.record(ws, count_drive={"predicted": 1_000_000, "planned": 4_000_000, "factor": 0.5, "rule": CD.COUNT_RULE})
    rescue = {"trigger": "worst non-orthogonality 82.4 degrees", "tried": [{"step": "re-mesh"}, {"step": "optimise"}],
              "kept": "re-mesh"}
    q = N._with_told(ws, {"cells": 3_900_000, "rescue": rescue}, 4_000_000)
    assert q["told"][0] == CD.driven_line(B.read_record(ws)["count_drive"])
    assert "scaled by 0.5" in q["told"][0] and "planned" in q["told"][0]
    assert q["told"][-1] == N.rescue_line(rescue)
    assert "quality limit (worst non-orthogonality 82.4 degrees)" in q["told"][-1] and "re-mesh mesh is kept" in q["told"][-1]
    # never a tool's name in these lines
    assert not any("cfMesh" in t or "cartesianMesh" in t for t in q["told"])


@pytest.mark.parametrize("kept,words", [("as built", "the mesh as built is kept"), ("optimised", "optimised mesh")])
def test_a_rescue_line_says_which_mesh_was_kept(kept, words):
    assert words in N.rescue_line({"trigger": "x", "tried": [{"step": "optimise"}], "kept": kept})
