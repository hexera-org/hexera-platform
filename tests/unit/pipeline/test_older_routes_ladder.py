# Responsibility: Verify the fallback ladder's rule tables speak only for kept routes' engines, and that no ladder claim is made of Opus's run (clean-out wave 3, lead decision 9; pipeline D4, R2).
# Boundaries: pipeline/engine_fallback.classify, lever_bears and the lever tables, pipeline/engine_select._ladder_facts,
# over real run states (the owner read by opus_run, never forged); nothing meshes.
from __future__ import annotations

from tests.unit.agents.intake import kept_part as KP

from meshpipeline.engines.registry import get_spec
from meshpipeline.pipeline import engine_fallback as lad
from meshpipeline.pipeline import engine_select as ES
from meshpipeline.pipeline import opus_run

_EXT = [{"name": "body", "type": "wall"}, {"name": "farfield", "type": "farfield"}]
_EMPTY = {"name": "frontAndBack", "type": "empty"}
_NO_LEVER = "nothing its next attempt changes bears on that"


def _refused(engine: str, dimensionality: str, gate: str, **facts) -> dict:
    s = {"job_id": "j", "engine": engine, "engine_source": lad.SOURCE_SUGGESTED, "purpose": "external_cfd",
         "input_kind": "body-surface", "dimensionality": dimensionality,
         "intake_patches": [*_EXT, _EMPTY] if dimensionality == "2D" else list(_EXT),
         "request_txt": "External flow around a body.", "retry_count": 1, "executor_success": False,
         "executor_failed_gate": gate, "executor_failure_cause": "mesh_quality",
         "executor_failure_facts": dict(facts), "engine_ladder": {}}
    # a 2D flow is one the older path started; the 3D one starts now
    return KP.older_run(s) if dimensionality == "2D" else {**s, opus_run.RUN_OWNER: opus_run.owner_of(s)}


def test_the_lever_tables_name_only_engines_a_kept_flow_run_can_be_on():
    # decision 9: every 3D flow run is Opus's, so a rule table column for a 3D-only engine (snappyHexMesh) is no run's
    named = set(lad.RULES_PLANNED) | set(lad.HARD_NON_ORTHO_LEVERS)
    for row in lad.GATE_LEVERS.values():
        named |= set(row)
    assert named == {"cfmesh"}
    for engine in named:
        assert "2D" in get_spec(engine).input_contract.dimensionalities
    assert not hasattr(lad, "LAYER_STACK_RELATIVE_LEVER")
    # a stack "relative next" refusal is no lever of its own any more: the table alone answers
    assert lad.lever_bears("layer_stack", "cfmesh", {"relative_next": True}) is False


def test_a_kept_run_is_told_nothing_its_next_attempt_changes_bears_on_the_refusal():
    st = _refused("cfmesh", "2D", "cad_fidelity")
    assert st[opus_run.RUN_OWNER] == opus_run.OWNER_KEPT
    f = lad.classify(st)
    assert f.kind == lad.ENGINE and _NO_LEVER in f.reason
    assert lad.refusal_without_lever(st)


def test_opus_s_run_is_never_told_the_rule_table_has_no_lever():
    # Opus plans its next attempt from the refusal: the rule table's "nothing bears on that" is not said of its run,
    # on any engine - cfMesh's empty rows, a 3D-only engine, or a mesh past the solver's hard non-orthogonality
    past_hard = {"checks": [{"key": "max_non_ortho", "measured": 88.0}]}
    for engine, gate, facts in (("cfmesh", "cad_fidelity", {}), ("snappy", "layer_stack", {}),
                                ("snappy", "quality_floor", past_hard), ("gmsh", "quality_floor", past_hard)):
        st = _refused(engine, "3D", gate, **facts)
        assert st[opus_run.RUN_OWNER] == opus_run.OWNER_OPUS
        f = lad.classify(st)
        assert _NO_LEVER not in f.reason, (engine, gate, f.reason)
        assert f.kind == lad.FIXABLE


def test_the_run_s_start_logs_no_ladder_for_opus_s_run_and_the_kept_one_for_a_kept_run():
    # pipeline R2: the corpus is told rungs only for a run a ladder can walk (who chose the engine is still said)
    assert ES._ladder_facts(_refused("cfmesh", "3D", ""), "cfmesh") == {"engine_source": lad.SOURCE_SUGGESTED}
    kept = ES._ladder_facts(_refused("cfmesh", "2D", ""), "cfmesh")
    assert kept["engine_source"] == lad.SOURCE_SUGGESTED and [r["engine"] for r in kept["ladder"]] == ["cfmesh"]


def _one_mesh_record(why: str) -> dict:
    return {"delivered_by": "cfmesh",
            "attempts": [{"attempt": 1, "engine": "cfmesh", "built": True}, {"attempt": 2, "engine": "cfmesh", "built": False}],
            "delivered_from": {"attempt": 1, "refused": "layer_stack", "why": why}}


def test_opus_s_earlier_mesh_line_is_never_dropped_when_it_is_the_one_mesh_built():
    # pipeline R3 (group H): on Opus's run the why says Opus's last attempt built nothing, so it is said even when the
    # earlier, check-refused mesh is the only one the run built
    why = ("Opus's last attempt (attempt 2) did not deliver a mesh, so the run delivers Opus's earlier mesh from "
           "attempt 1; the boundary-layer check did not pass on that mesh")
    note = lad.delivered_note(_one_mesh_record(why))
    assert "did not deliver a mesh" in note and "attempt 1" in note


def test_a_kept_run_s_one_refused_mesh_still_says_nothing_more_than_its_check():
    # RESULT-1 stands on a kept route: the rule's own why adds nothing to the check's line
    why = "the boundary-layer check did not pass on it, and another try with the same settings would not have changed that"
    assert lad.delivered_note(_one_mesh_record(why)) == ""
    assert lad.delivered_note(_one_mesh_record("")) == ""
