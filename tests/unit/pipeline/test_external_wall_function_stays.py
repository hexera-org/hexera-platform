"""CFDREQ-27 (rulebook 98): the wall-function layer gate never moves an EXTERNAL run to another engine. Once cfMesh
refined the external wake (CFDREQ-28) it counted as the same external mesh, and the gate sent abc 00000646_002 to it
for 3.8 minutes and the same mesh delivered. An internal run is not held by the external rule.
On the kept 2D flow route's real state (cfMesh from a body surface, recorded kept - tests/unit/pipeline/
test_engine_fallback_ladder._external). The layer-stack gate's move of an external snappyHexMesh run to cfMesh went
with clean-out decision 9 (20 Dec): every snappyHexMesh run is Opus's, and no ladder walks there."""
from __future__ import annotations

from tests.unit.pipeline.test_engine_fallback_ladder import _external

from meshpipeline.pipeline import engine_fallback as lad


def _refused(gate: str, **kw) -> dict:
    return _external(retry_count=0, executor_failed_gate=gate, executor_failure_cause="mesh_quality", **kw)


def test_the_wall_function_gate_keeps_an_external_run_on_its_engine():
    st = _refused("wall_function_layer", executor_failure_facts={"under_jump_pct": 71.1})
    assert lad.stays_on_external(st)
    d = lad.decide(st, record=lad.with_attempt(st, lad.classify(st)))
    assert not d.switch_to
    assert not lad.another_engine_takes_over(st)


def test_an_internal_run_is_not_held_by_the_external_rule():
    st = _refused("wall_function_layer", purpose="internal_cfd")
    assert not lad.stays_on_external(st)
    assert not lad.stays_on_external({**_refused("wall_function_layer"), "executor_success": True})
