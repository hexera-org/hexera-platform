# Responsibility: Pin that no clock makes a mesh coarser: an Opus build planned long after its run started is the build
#   planned at the start, on snappyHexMesh and cfMesh, whatever files an older version left beside the run.
# Boundaries: the builder's real node (agents/builder/agent.node_builder) with a stand-in for Opus that plans the case;
#   no mesher runs.
from __future__ import annotations

import asyncio
import json
import time
import types
from pathlib import Path

import pytest
from tests._geometry_support import prepared_surface
from tests.cad_fixtures import write_stl

import meshpipeline.agents.builder.agent as agent
import meshpipeline.agents.builder.attempt_capture as attempt_capture
import meshpipeline.agents.builder.invoke as invoke
import meshpipeline.settings.policy as polcfg
import meshpipeline.settings.runtime as rtcfg

#: how long after the run's start each plan is made (minutes): the old clock cut the plan at every one of these
LATER_MIN = (10, 20, 40, 300)
BOX = {"domain_min": [-5.0, -5.0, -5.0], "domain_max": [15.0, 5.0, 5.0]}


def _snappy(ws: Path) -> dict:
    from meshpipeline.engines.snappy import snappy_runner as R
    out = R.configure_mesh(ws, geometry_file="input.stl", strategy={}, wall_patch="body",
                           contract_patches=["body", "inlet", "outlet"], args=dict(BOX),
                           cell_budget=polcfg.CELL_HARD_LIMIT, surface=prepared_surface(ws / "input.stl"))
    assert out.get("success"), out
    return {p: (ws / p).read_text() for p in ("system/blockMeshDict", "system/snappyHexMeshDict")}


def _cfmesh(ws: Path) -> dict:
    from meshpipeline.engines.cfmesh import cfmesh_runner as C
    out = C.configure_mesh(ws, geometry_file="input.stl", strategy={}, wall_patch="body",
                           contract_patches=["body", "inlet", "outlet"], args=dict(BOX),
                           cell_budget=polcfg.CELL_HARD_LIMIT, surface=prepared_surface(ws / "input.stl"))
    assert out.get("success"), out
    return {"system/meshDict": (ws / "system" / "meshDict").read_text()}


PLANS = {"snappy": _snappy, "cfmesh": _cfmesh}


@pytest.fixture
def planned(tmp_path, monkeypatch):
    """What one engine plans inside a real builder attempt whose run started `minutes` ago."""
    from tests.execution_publisher_double import install
    install(monkeypatch, agent)
    monkeypatch.setattr(rtcfg, "WORKSPACE_BASE", tmp_path / "workspaces")
    monkeypatch.setattr(attempt_capture, "TrainingLogger",
                        lambda *a, **k: types.SimpleNamespace(log=lambda *a, **k: None))
    monkeypatch.setattr("meshpipeline.agents.loop.diagnostics.emit", lambda rec: {})

    def run(engine: str, minutes: float) -> dict:
        got: dict = {}

        async def _opus(workspace, state, *, job_id, publish, source_path, run):
            from meshpipeline.engines.cell_need import job_limit
            write_stl(Path(workspace) / "input.stl")
            got["most_cells"] = await asyncio.to_thread(job_limit)
            got.update(await asyncio.to_thread(PLANS[engine], Path(workspace)))
            return False, "", run.outcome(produced_deliverable=False, exhausted=True, failure_marker="planned")

        monkeypatch.setattr(invoke, "get_spec", lambda *_a, **_k: types.SimpleNamespace(build_driver=_opus),
                            raising=False)
        job = f"{engine}-{minutes}"
        root = tmp_path / "workspaces" / job
        root.mkdir(parents=True)
        # the clock file a version before 22 Dec left at the job's root
        (root / "run_clock.json").write_text(json.dumps(
            {"start": time.time() - 60.0 * minutes, "bound_s": 5400, "planned": True, "said": True, "attempts": 0}))
        asyncio.run(agent.node_builder({
            "job_id": job, "engine": engine, "retry_count": 0, "builder_mode": "initial", "geometry": {},
            "request_txt": "Flow round a body.", "review_brief_txt": "", "engine_params": {},
            "purpose": "external_cfd", "dimensionality": "3D", "input_kind": "body-surface",
            "intake_patches": [{"name": "body", "type": "wall"}, {"name": "inlet", "type": "inlet"},
                               {"name": "outlet", "type": "outlet"}]}))
        assert got, "the stand-in for Opus never planned"
        return got
    return run


@pytest.mark.parametrize("engine", sorted(PLANS))
def test_a_mesh_planned_late_in_a_run_is_the_mesh_planned_at_its_start(planned, engine):
    fresh = planned(engine, 0)
    for minutes in LATER_MIN:
        assert planned(engine, minutes) == fresh, f"{minutes} minutes into the run"
