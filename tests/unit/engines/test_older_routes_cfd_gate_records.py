# Responsibility: Pin wave 7 B: the one boundary_types gate of the OpenFOAM flow engines never publishes a pass it did
# not measure; the cell-limit note reads Opus's own count on Opus's builds (never the kept notes file) and does not
# pass an unmeasured count; Opus's engines' refusals and vmtk's surface scan name no builder knob (cfd.md R1, R2, R6). Gates run after a build,
# so the stage before the plan step does not apply here.
# Boundaries: pure over temporary workspaces; no mesher, no model, no executor run.
from __future__ import annotations

import json
from pathlib import Path

import pytest

from meshpipeline.engines.gates import GateCtx, facts_of, was_judged

_BOUNDARY = """
2
(
    body
    {
        type            wall;
        nFaces          10;
    }
    farfield
    {
        type            patch;
        nFaces          20;
    }
)
"""

_ENGINES = ("bodyfit", "snappy", "cfmesh", "netgen")


def _gate(engine: str):
    from meshpipeline.engines.registry import get_spec
    return next(g for g in get_spec(engine).gates if g.key == "boundary_types").check


def _boundary(ws: Path, text: str = _BOUNDARY) -> None:
    pm = ws / "constant" / "polyMesh"
    pm.mkdir(parents=True, exist_ok=True)
    (pm / "boundary").write_text(text)


# R1: boundary_types

@pytest.mark.parametrize("engine", _ENGINES)
def test_an_unreadable_boundary_is_not_judged_on_every_engine(engine, tmp_path):
    ok, fb = _gate(engine)(GateCtx(workspace=tmp_path, intake_patches=[{"name": "body", "type": "wall"}]))
    assert ok is True and not was_judged(fb)


@pytest.mark.parametrize("engine", _ENGINES)
def test_no_declared_role_to_compare_is_not_judged(engine, tmp_path):
    _boundary(tmp_path)
    for patches in ([], [{"name": "farfield", "type": "inlet"}], [{"name": "elsewhere", "type": "wall"}]):
        ok, fb = _gate(engine)(GateCtx(workspace=tmp_path, intake_patches=patches))
        assert ok is True and not was_judged(fb), patches


@pytest.mark.parametrize("engine", _ENGINES)
def test_a_compared_boundary_passes_and_a_mistyped_one_is_refused(engine, tmp_path):
    _boundary(tmp_path)
    ok, fb = _gate(engine)(GateCtx(workspace=tmp_path, intake_patches=[{"name": "body", "type": "wall"}]))
    assert ok is True and was_judged(fb)
    ok, fb = _gate(engine)(GateCtx(workspace=tmp_path, intake_patches=[{"name": "farfield", "type": "symmetry"}]))
    assert ok is False and "BOUNDARY_TYPE_MISMATCH" in fb
    assert facts_of(fb)["mistyped"] == [{"name": "farfield", "declared": "symmetry", "want": "symmetryPlane",
                                        "got": "patch"}]


def test_one_boundary_types_judge_serves_all_four_engines():
    import meshpipeline.engines.bodyfit.deliverable as B
    import meshpipeline.engines.cfmesh.deliverable as C
    import meshpipeline.engines.netgen.deliverable as N
    import meshpipeline.engines.snappy.finalize as S
    for mod in (B, C, N, S):
        assert not hasattr(mod, "reconcile_boundary_types"), mod.__name__


# R2: the cell limit

def _engineer_case(ws: Path, cells: int | None, controls: list) -> None:
    from meshpipeline.engines.cfd_engineer import MARK_KEY
    (ws / "mesh_manifest.json").write_text(json.dumps({"engine": "bodyfit",
                                                       **({"cell_count": cells} if cells is not None else {})}))
    (ws / "mesh_quality.json").write_text(json.dumps({MARK_KEY: {"made_by": "engineer", "engine": "bodyfit",
                                                                 "controls": controls}}))


def test_opus_own_count_raises_the_cell_limit_on_its_build(tmp_path):
    # Opus built to the count the user asked for (set_count_target): the note never calls that "over the limit"
    from meshpipeline.engines import resolution_policy as RP
    from meshpipeline.engines.cell_need import engine_limit
    over = int(engine_limit("bodyfit")) * 2
    _engineer_case(tmp_path, over, [{"op": "count_target", "elements": over}])
    ok, fb = RP.gate_cell_limit(GateCtx(workspace=tmp_path, engine="bodyfit"))
    assert ok is True and was_judged(fb)


def test_opus_build_over_its_own_count_and_the_limit_still_gets_the_note(tmp_path):
    from meshpipeline.engines import resolution_policy as RP
    from meshpipeline.engines.cell_need import engine_limit
    lim = int(engine_limit("bodyfit"))
    _engineer_case(tmp_path, lim * 3, [{"op": "count_target", "elements": lim * 2}])
    ok, fb = RP.gate_cell_limit(GateCtx(workspace=tmp_path, engine="bodyfit"))
    assert ok is False and facts_of(fb)["limit"] == lim * 2


def test_opus_build_never_reads_the_kept_notes_count(monkeypatch, tmp_path):
    from meshpipeline.engines import cfd_requirements as CR
    from meshpipeline.engines import resolution_policy as RP
    from meshpipeline.engines.cell_need import engine_limit
    lim = int(engine_limit("bodyfit"))
    monkeypatch.setattr(CR, "requirements_for", lambda ws: {"cells": {"ceiling": lim * 10}})
    _engineer_case(tmp_path, lim * 2, [])
    ok, fb = RP.gate_cell_limit(GateCtx(workspace=tmp_path, engine="bodyfit"))
    assert ok is False and facts_of(fb)["limit"] == lim


def test_no_cell_count_on_record_is_not_judged(tmp_path):
    from meshpipeline.engines import resolution_policy as RP
    (tmp_path / "mesh_manifest.json").write_text(json.dumps({"engine": "snappy"}))
    ok, fb = RP.gate_cell_limit(GateCtx(workspace=tmp_path, engine="snappy"))
    assert ok is True and not was_judged(fb)
    _engineer_case(tmp_path, None, [{"op": "count_target", "elements": 1_000_000}])
    ok, fb = RP.gate_cell_limit(GateCtx(workspace=tmp_path, engine="bodyfit"))
    assert ok is True and not was_judged(fb)


# R6: no builder knob named in the refusals of Opus's engines

def _short_ctx(ws: Path, engine: str) -> GateCtx:
    c = GateCtx(workspace=ws, engine=engine)
    c.manifest = {"quality": {"passage_cells_across_local": {"median": 14.0, "p05": 6.0, "min": 6.0},
                              "min_quality": 0.001, "cells": 10, "fatal": ["inverted"]},
                  "cell_count": 1_000_000}
    return c


def test_opus_engines_refusals_name_no_builder_knob(tmp_path):
    from meshpipeline.engines.cfmesh import flow_gates as CG
    from meshpipeline.engines.snappy import flow_gates as SG
    from meshpipeline.engines.vmtk import gates as VG
    for gate, engine in ((SG._gate_resolution_floor, "snappy"), (CG._gate_resolution_floor, "cfmesh"),
                         (VG._gate_resolution_floor, "vmtk"), (VG._gate_tet_quality_floor, "vmtk")):
        ok, fb = gate(_short_ctx(tmp_path, engine))
        assert ok is False
        for knob in ("cells_across_diameter", "surface_level", "edge_length_factor", "boundary_layers", "meshDict",
                     "run_mesh", "cap_openings"):
            assert knob not in fb, (engine, knob)


def test_the_kept_2d_cfmesh_builder_keeps_its_meshdict_advice(tmp_path):
    from meshpipeline.engines.cfmesh import flow_gates as CG
    (tmp_path / "dimensionality").write_text("2D\n")
    ok, fb = CG._gate_resolution_floor(_short_ctx(tmp_path, "cfmesh"))
    assert ok is False and "meshDict" in fb


def test_vmtk_surface_scan_note_is_a_fact_not_a_builder_knob(tmp_path):
    # vmtk is Opus's engine only: its surface scan says what the openings are, never which strategy value to keep
    import pyvista as pv

    from meshpipeline.engines.vmtk.vmtk_runner import inspect_stl
    pv.Cylinder(radius=0.01, height=0.1, capping=False).triangulate().save(str(tmp_path / "lumen.vtp"))
    got = inspect_stl(tmp_path)
    assert got["n_open_profiles"] == 2
    assert "cap_openings" not in got["note"] and "caps every opening" in got["note"]
