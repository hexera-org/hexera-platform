# Responsibility: Verify OPUS'S BIG FLOW PLANS STILL RUN ON A BIGGER MACHINE (clean-out, 20 Dec; RUN-9 / RUN-13): the
#   snappy rules driver that called mesh_machine.route_cells left in wave 2, so a typed snappyHexMesh build through
#   engineer/routes/foam_cfd ran every plan on the standard machine. Each snappy build is routed on its case's
#   maxGlobalCells before it meshes; a cfMesh build keeps the decision its own run plan wrote; a move is told in the
#   build's notes. And the VMTK builder seams left are stubs (cfd D8).
# Boundaries: engineer/routes/foam_cfd (FoamCfd.build, planned_cells), contracts/mesh_machine.route_build; no mesher
#   runs, no VM starts (run_case is a fake that reads the decision the mesh executor would read).
from __future__ import annotations

import pytest

import meshpipeline.settings.policy as polcfg
from meshpipeline.contracts import mesh_machine as MM


@pytest.fixture(autouse=True)
def _standard_machine(monkeypatch):
    monkeypatch.setattr(polcfg, "CELL_HARD_LIMIT", 8_000_000)


def _build(route_cls, tmp_path, monkeypatch, configured: dict, *, before_run=None):
    """One build of `route_cls` with its configure step faked to `configured`; (result, the decision run_case saw)."""
    from meshpipeline.engineer.routes import foam_cfd as FC
    from meshpipeline.engineer.routes import hexcore as HC
    from meshpipeline.engines import registry
    route = route_cls(tmp_path / "part.step", job_id="job-machine")
    monkeypatch.setattr(registry, "get_spec", lambda name: type("S", (), {"scaffold_workspace": lambda self, c: None})())

    def configure(self, run_dir, case, *a):
        if before_run:
            before_run(case)
        return {"success": True, **configured}, {"engine": self.name}
    monkeypatch.setattr(FC.FoamCfd, "_configure", configure)
    monkeypatch.setattr(FC._Inside, "_configure", configure)
    monkeypatch.setattr(FC._Inside, "_staged_base", lambda self, run_dir: (str(tmp_path), ""))   # (the fluid is found)
    seen: dict = {}

    def run_case(case, **_k):
        seen["machine"] = MM.read(case)
        raise RuntimeError("no mesh machine here")
    monkeypatch.setattr(HC, "run_case", run_case)
    return route.build(tmp_path / "run", "b1", []), seen.get("machine")


def test_a_snappy_build_at_the_default_plan_runs_on_the_speed_machine_with_nothing_said(tmp_path, monkeypatch):
    from meshpipeline.contracts import decision_record as DR
    from meshpipeline.engineer.routes import foam_cfd as FC
    got, machine = _build(FC.SnappyCfd, tmp_path, monkeypatch, {"max_cells": 8_000_000})
    assert machine is not None and machine["where"] == "gce" and machine["machine"] == MM.SPEED_MACHINE_NAME
    assert machine["why"] == "speed"
    assert not any("machine" in n for n in got.notes)       # which machine is not Opus's or the user's to weigh
    cited = [e for e in DR.cited_for("job-machine") if e.get("stage") == "snappy_machine"]
    assert cited and cited[-1]["rule"] == "RUN-13" and cited[-1]["value"] == MM.SPEED_MACHINE_NAME


def test_a_small_snappy_plan_stays_on_the_standard_machine_with_nothing_said(tmp_path, monkeypatch):
    from meshpipeline.engineer.routes import foam_cfd as FC
    got, machine = _build(FC.SnappyCfd, tmp_path, monkeypatch, {"max_cells": 400_000})
    assert machine is None
    assert not any("machine" in n for n in got.notes)


def test_a_snappy_count_past_the_speed_machines_memory_runs_on_the_ladder_machine_that_holds_it(tmp_path,
                                                                                                monkeypatch):
    from meshpipeline.engineer.routes import foam_cfd as FC
    _got, machine = _build(FC.SnappyCfd, tmp_path, monkeypatch, {"max_cells": 60_000_000})
    assert machine["where"] == "gce" and machine["machine"] != MM.SPEED_MACHINE_NAME
    assert MM.cells_carried(machine) >= 60_000_000


def test_snappy_through_a_part_is_routed_on_its_cases_cells_too(tmp_path, monkeypatch):
    from meshpipeline.engineer.routes import foam_cfd as FC
    assert FC.SnappyInside.planned_cells(FC.SnappyInside.__new__(FC.SnappyInside), {"max_cells": 3_000_000}) \
        == 3_000_000
    _got, machine = _build(FC.SnappyInside, tmp_path, monkeypatch, {"max_cells": 3_000_000})
    assert machine is not None and machine["why"] == "speed"


@pytest.mark.parametrize("route", ["CfMeshCfd", "CfMeshInside"])
def test_a_cfmesh_build_keeps_the_decision_its_run_plan_wrote_and_tells_only_a_plan_made_coarser(route, tmp_path, monkeypatch):
    from meshpipeline.engineer.routes import foam_cfd as FC
    cls = getattr(FC, route)
    assert cls.planned_cells(cls.__new__(cls), {"max_cells": 30_000_000}) is None
    # cfmesh_runner.machine_for_plan writes it inside the configure step (RUN-13 on its estimate)
    planned = MM.for_time(MM.choose(process_gib=0.0, workspace_gib=0.5, why="cfMesh run plan"), planned_s=None,
                          wall_s=1e9, cells=4e6)
    got, machine = _build(cls, tmp_path, monkeypatch, {}, before_run=lambda case: MM.write(case, planned))
    assert machine == planned
    assert planned["words"] not in got.notes
    coarser = MM.choose(process_gib=5_000.0, workspace_gib=30.0)
    assert coarser["over_ceiling"]
    held, _m = _build(cls, tmp_path / "held", monkeypatch, {}, before_run=lambda case: MM.write(case, coarser))
    assert coarser["words"] in held.notes
    # nothing written by its plan: the standard machine, nothing said
    got2, machine2 = _build(cls, tmp_path / "small", monkeypatch, {})
    assert machine2 is None and not any("machine" in n for n in got2.notes)


def test_the_vmtk_builder_seams_are_stubs():
    from meshpipeline.engines.registry import get_spec
    sp = get_spec("vmtk")
    assert sp.authoring_tool is None and sp.validate_authoring({"edge_length_factor": 5}) == []
    assert "configure_mesh" not in sp.tool_names and sp.run_enricher is None
    assert "nothing for this builder to author" in sp.system_prompt
    assert "configure_mesh" not in sp.run_policy.fail_hint + sp.run_policy.submit_hint
