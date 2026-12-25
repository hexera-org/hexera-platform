# Responsibility: Verify what a run goes on with in place of a step that ended two workers, and where it ends.
# Boundaries: the steps' own answers here; that two workers really died is tests/integration/test_a_run_goes_on.py.
from __future__ import annotations

import inspect
import json
import pickle
import re

import pytest
from tests.unit.engines.test_openfoam_deliverable_contract import _polymesh

from meshpipeline.contracts import ended_twice as ET
from meshpipeline.errors import FailureClass, user_message_for
from meshpipeline.pipeline import ended_twice as P
from meshpipeline.pipeline import opus_run

pytestmark = pytest.mark.asyncio


async def test_a_step_nobody_was_lost_in_runs():
    assert await P.instead("node_executor", {"job_id": "a"}) is None


async def test_a_step_is_left_out_once_and_only_in_its_own_job():
    ET.not_again("a", "node_repair_attempt")
    assert await P.instead("node_repair_attempt", {"job_id": "b"}) is None
    assert await P.instead("node_repair_inspect", {"job_id": "a"}) is None
    got = await P.instead("node_repair_attempt", {"job_id": "a"})
    assert got["repair_attempt"]["attempted"] is False and "the CAD repair" in got["repair_attempt"]["reason"]
    assert await P.instead("node_repair_attempt", {"job_id": "a"}) is None
    # Opus reads it too: the part it meshes is not a repaired one
    from meshpipeline.engines.fea_engineer import unrepaired_told
    assert "ended twice in the same step (the CAD repair)" in unrepaired_told(got["repair_attempt"])
    assert unrepaired_told({**got["repair_attempt"], "detail": {}}) == unrepaired_told(None) == ""


def _delivered(ws, engine: str) -> dict:
    """The folder of a run as Opus's build leaves it, before the last check of it wrote anything."""
    if engine == "gmsh":
        (ws / "mesh.inp").write_text("*NODE\n1, 0, 0, 0\n")
        (ws / "quality.json").write_text(json.dumps({"cells": 7, "fatal": [], "groups": {}, "default_group_used": False}))
        return {"purpose": "structural"}
    _polymesh(ws)
    (ws / "mesh_quality.json").write_text(json.dumps({"cells": 7, "fatal": []}))
    return {"purpose": "external_cfd", "flow_topology": "external",
            "intake_patches": [{"name": "body", "type": "wall"}, {"name": "farfield", "type": "farfield"}]}


@pytest.mark.parametrize("engine", ["gmsh", "bodyfit", "snappy"])
async def test_the_mesh_that_goes_out_so_can_be_packed(monkeypatch, tmp_path, engine):
    """A mesh is packed from its own list, and the check that ended the program is what writes it."""
    from meshpipeline.application.artifact_uploader import resolve_engine
    monkeypatch.setattr(opus_run, "builds", lambda state: True)
    state = {"job_id": "a", "engine": engine, "openfoam_workspace": str(tmp_path), **_delivered(tmp_path, engine)}
    ET.not_again("a", "node_executor")
    assert (await P.instead("node_executor", state))["executor_success"] is True
    listed = json.loads((tmp_path / "mesh_manifest.json").read_text())
    assert listed["cell_count"] == 7 and listed["mesh_written"]
    if engine != "gmsh":
        assert listed["patch_types"] == {"body": "wall", "farfield": "farfield"}
    assert resolve_engine(tmp_path, engine).name == engine
    # ... and one the check had written already stands
    (tmp_path / "mesh_manifest.json").write_text('{"as": "the check wrote it"}')
    ET.not_again("a", "node_executor")
    await P.instead("node_executor", state)
    assert json.loads((tmp_path / "mesh_manifest.json").read_text()) == {"as": "the check wrote it"}


@pytest.mark.parametrize("built", [True, False])
async def test_the_finished_mesh_goes_out_with_its_last_check_told_as_not_known(monkeypatch, built):
    from meshpipeline.pipeline.engine_fallback import GATE_CONCERN
    monkeypatch.setattr(opus_run, "builds", lambda state: built)
    monkeypatch.setattr(P, "_listed", lambda state: None)
    ET.not_again("a", "node_executor")
    if not built:
        with pytest.raises(ET.StepEndedTwice):
            await P.instead("node_executor", {"job_id": "a"})
        return
    got = await P.instead("node_executor", {"job_id": "a"})
    (row,) = got["requirement_caveats"]
    assert got["executor_success"] is True and row["kind"] == GATE_CONCERN and row["not_judged"]
    assert "ended twice" in row["words"] and "not known" in row["words"]


async def test_the_run_ends_there_when_there_is_nothing_to_go_on_with():
    ET.not_again("a", "node_geometry_admission")
    with pytest.raises(ET.StepEndedTwice) as got:
        await P.instead("node_geometry_admission", {"job_id": "a"})
    assert got.value.failure_class is FailureClass.ENDED_TWICE and "the check of the part" in str(got.value)
    assert pickle.loads(pickle.dumps(got.value)).node == "node_geometry_admission"
    assert "ended twice in the same step" in user_message_for(FailureClass.ENDED_TWICE)


async def test_every_step_of_the_run_has_a_name_a_person_can_read():
    from meshpipeline.pipeline.graph import build_graph
    nodes = re.findall(r'add_node\("(node_\w+)"', inspect.getsource(build_graph))
    assert len(nodes) > 10 and "node_builder" in nodes
    for node in nodes:
        assert "_" not in ET.said(node) and "node" not in ET.said(node)
