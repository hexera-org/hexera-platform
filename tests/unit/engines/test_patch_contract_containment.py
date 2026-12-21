# Responsibility: Verify only a validated mesh reaches the reviewer, and a contract failure terminates honestly.
# The routes below are the kept routes' rule ladder: the run is a real kept one (re-audit 8 tests ROUTE 23) - the
# conjugate heat-transfer case on multi-region snappyHexMesh whose patch contract the multiregion gate checks, from an
# ECXML model, the owner read by opus_run.owner_of.
from __future__ import annotations

from langgraph.graph import END
from tests.unit.agents.intake import kept_part as KP

import meshpipeline.agents.builder.settings as bcfg
from meshpipeline.pipeline import opus_run
from meshpipeline.pipeline.graph import route_after_executor


def _cht(**over) -> dict:
    from meshpipeline.engines.registry import resolve_engine_params
    s = {"job_id": "j", "engine": "snappy_multiregion", "purpose": "conjugate_heat_transfer",
         "input_kind": "solid-assembly", "dimensionality": "3D", "intake_patches": [],
         "engine_params": resolve_engine_params("snappy_multiregion", {}),
         "geometry": {"local_path": "/x/board.step", "ref": KP.upload_ref("board.ecxml")}, **over}
    assert opus_run.owner_of(s) == opus_run.OWNER_KEPT
    return {**s, opus_run.RUN_OWNER: opus_run.OWNER_KEPT}


def test_a_failed_executor_never_routes_to_the_reviewer():
    # a contract failure is an executor-gate failure → executor_success=False
    for attempt in range(0, bcfg.MAX_BUILDER_RETRIES + 1):
        dest = route_after_executor(_cht(executor_success=False, retry_count=attempt))
        assert dest != "node_reviewer", "an un-validated mesh must never reach the reviewer"
        assert dest == "node_classifier"   # rebuild while attempts remain


def test_exhausted_contract_failure_terminates_honestly_bypassing_the_reviewer():
    dest = route_after_executor(_cht(executor_success=False, retry_count=bcfg.MAX_BUILDER_RETRIES + 1))
    assert dest == END, "exhausted attempts report failure, not a reviewer PASS"


def test_the_executor_flags_a_multiregion_patch_contract_failure_as_contract_failed():
    import inspect

    import meshpipeline.pipeline.executor as ex
    src = inspect.getsource(ex._judge)  # (node_executor puts a recorded hand-off on state, then judges)
    assert 'contract_failed = (_gate_key == "patch_contract")' in src
    # the multiregion gate is keyed 'patch_contract', so this flag fires for it too
    from meshpipeline.engines.registry import get_spec
    assert any(g.key == "patch_contract" for g in get_spec("snappy_multiregion").gates)


def test_only_a_validated_mesh_reaches_the_reviewer():
    assert route_after_executor(_cht(executor_success=True, retry_count=0)) == "node_reviewer"
