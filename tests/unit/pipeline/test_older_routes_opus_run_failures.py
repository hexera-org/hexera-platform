# Responsibility: Verify that every CFD run and every FEA-solid run is Opus's from its first attempt - read from the
#   payload, before any delivery mark and before any approval - so a failure or a check's refusal after the build goes
#   back to Opus (its next turn reads what the check measured) and never to the classifier, the fallback ladder or an
#   earlier attempt's mesh; while a kept route (a shell) keeps its old path.
# Boundaries: pipeline/opus_run, pipeline/graph routing and node_engineer_refused, the executor's true-size words; no
#   mesher, no model.
from __future__ import annotations

import asyncio
import json

import pytest

import meshpipeline.agents.builder.settings as bcfg
from meshpipeline.contracts.failure_cause import FailureCause
from meshpipeline.pipeline import graph as G
from meshpipeline.pipeline import opus_run as OR


def _cfd(**over) -> dict:
    # the payload as the first attempt sees it: nothing delivered, no engineer mark, no approval carried
    st = {"job_id": "j-opus", "purpose": "external_cfd", "flow_topology": "external", "engine": "bodyfit",
          "engine_source": "suggested_confirmed", "retry_count": 1, "executor_success": False,
          "executor_failed_gate": "finalize", "executor_failure_cause": FailureCause.NOT_BUILT.value,
          "executor_failure_facts": {}, "openfoam_workspace": "", "repair_handback": {}}
    st.update(over)
    return st


def _fea(**over) -> dict:
    return _cfd(**{"purpose": "structural", "flow_topology": "", "dimensionality": "3D", "engine": "gmsh", **over})


def _delivered_cfd(tmp_path) -> str:
    (tmp_path / "mesh_quality.json").write_text(json.dumps({"engineer": {"made_by": "engineer"}}))
    return str(tmp_path)


def _delivered_fea(tmp_path) -> str:
    (tmp_path / "quality.json").write_text(json.dumps({"fea": {"made_by": "engineer"}}))
    return str(tmp_path)


# whose run it is: the payload, from the first attempt

def test_every_cfd_run_and_every_fea_solid_is_opus_s_from_the_payload_before_any_delivery():
    assert OR.owns(_cfd())
    assert OR.owns(_cfd(purpose="internal_cfd", flow_topology="internal"))
    assert OR.owns(_cfd(engine="snappy", engine_source="user_direct"))     # a typed engine too
    assert OR.owns(_fea())
    # the kept routes are not: a shell, a 2D plane-stress case, an ECXML multi-region (thermal) model
    assert not OR.owns(_fea(fea_mesh_as="shell"))
    assert not OR.owns(_fea(dimensionality="2D"))
    assert not OR.owns(_cfd(purpose="conjugate_heat_transfer", flow_topology="", engine="snapgrid"))


# a failure goes back to Opus, never to the ladder

def test_an_opus_cfd_run_that_failed_ends_on_opus_s_words_never_on_the_ladder():
    st = _cfd()
    assert G.route_after_executor(st) == G.END
    # even with attempts and other engines left, and an earlier sound mesh on the list
    st = _cfd(retry_count=0, sound_attempts=[{"attempt": 0, "workspace": "/x", "manifest": {}}])
    assert G.route_after_executor(st) == G.END


def test_an_opus_fea_solid_failure_does_the_same():
    assert G.route_after_executor(_fea()) == G.END


def test_a_check_s_refusal_of_opus_s_delivered_mesh_goes_back_to_opus(tmp_path):
    st = _cfd(openfoam_workspace=_delivered_cfd(tmp_path), executor_failed_gate="true_size",
              executor_failure_cause=FailureCause.TRUE_SIZE.value,
              executor_failure_facts={"true_size": {"status": "unit_factor", "confirmed_mm": [443, 443, 60],
                                                    "measured_mm": [17.4, 17.4, 2.4], "factor": 0.0394}})
    assert G.route_after_executor(st) == "node_engineer_refused"
    out = asyncio.run(G.node_engineer_refused(st))
    rec = out[OR.REFUSAL_KEY]
    assert rec["gate"] == "true_size" and rec["facts"]["true_size"]["status"] == "unit_factor"
    # Opus's next turn reads what the check measured, and is the one that tells the user
    words = OR.handback_words({**st, **out})
    assert "443" in words and "17.4" in words and "tell the user plainly" in words and "ask them" in words
    # the run's attempts are spent: it ends on Opus's own result, never on another engine
    assert G.route_after_executor({**st, "retry_count": bcfg.MAX_BUILDER_RETRIES + 1}) == G.END


def test_a_refusal_an_earlier_turn_read_is_never_read_again(tmp_path):
    # the record is never cleared: the turn after it reads it once (and a replay of that same turn again), while a
    # later build - the re-mesh after a scoped repair - is not told a refusal of a mesh it never made
    st = _cfd(openfoam_workspace=_delivered_cfd(tmp_path), executor_failed_gate="true_size", retry_count=1)
    out = asyncio.run(G.node_engineer_refused(st))
    assert OR.handback_words({**st, **out})                                   # attempt 2's turn reads it
    assert OR.handback_words({**st, **out, "retry_count": 1})                 # ... and its replay, stepped back
    assert OR.handback_words({**st, **out, "retry_count": 2}) == ""           # attempt 3 never does


def test_a_refusal_of_an_opus_fea_mesh_goes_back_to_opus_too(tmp_path):
    st = _fea(openfoam_workspace=_delivered_fea(tmp_path), executor_failed_gate="true_size")
    assert G.route_after_executor(st) == "node_engineer_refused"


def test_no_hand_back_words_when_no_check_refused():
    assert OR.handback_words(_cfd()) == ""
    assert OR.handback_words({OR.REFUSAL_KEY: {}}) == ""


def test_the_hand_back_node_goes_on_to_opus_s_next_build():
    from pathlib import Path
    src = Path(G.__file__).read_text(encoding="utf-8")
    assert 'b.add_node("node_engineer_refused"' in src and '"node_engineer_refused": "node_engineer_refused"' in src
    assert 'b.add_edge("node_engineer_refused", "node_builder")' in src
    assert "node_cfd_wrap" not in src


def test_a_guard_trip_on_opus_s_run_replays_once_then_ends(monkeypatch):
    trip = {"executor_failure_cause": FailureCause.ENGINE_TIMED_OUT.value,
            "executor_failure_facts": {"guard": {"where": "builder.attempt", "guard_s": 3600.0}}}
    monkeypatch.setattr(G, "_after_guard_trip", lambda s: "replay" if not s.get("guard_replay_count") else "end")
    assert G.route_after_executor(_cfd(**trip)) == "node_guard_replay"
    assert G.route_after_executor(_cfd(guard_replay_count=1, **trip)) == G.END


def test_a_mesher_handback_on_opus_s_run_re_meshes_through_opus_or_ends_on_its_result(monkeypatch):
    monkeypatch.setattr(G._handback_mod, "wanted", lambda s: (True, ""))
    assert G.route_after_executor(_fea()) == "node_repair_handback"
    # a committed repair goes back through admission to Opus's next build; nothing committed ends on Opus's result
    assert G.route_after_handback(_fea(repair_handback={"committed": True})) == "node_geometry_admission"
    assert G.route_after_handback(_fea(repair_handback={"committed": False, "outcome": "x"})) == G.END


def test_opus_s_run_is_never_sent_to_the_old_reviewer_s_second_look():
    assert G.route_after_engine_select(_cfd(user_dispute={"mode": "accept"})) != "node_reviewer"
    assert G.route_after_reviewer(_cfd(executor_success=True, api_failure="x")) == G.END


# the executor: on Opus's run the size check's words are the measured facts, and Opus writes the rest

def test_the_true_size_refusal_on_opus_s_run_carries_the_measures_not_the_rule_s_sentence():
    from meshpipeline.contracts.true_size import SizeVerdict
    from meshpipeline.pipeline import true_size_gate as TSG
    v = SizeVerdict("mismatch", confirmed_mm=(443.0, 443.0, 60.0), measured_mm=(90.0, 90.0, 12.0), ratio=0.2)
    said = v.words()
    assert "443" in said and "90" in said
    assert "not delivered" not in said and "not delivered" in TSG.reason(v, {})


# a kept route keeps its old path

def test_a_kept_route_s_failure_keeps_its_old_path(monkeypatch):
    shell = _fea(fea_mesh_as="shell", retry_count=1)
    monkeypatch.setattr(bcfg, "MAX_BUILDER_RETRIES", 1)
    assert G.route_after_executor(shell) == "node_classifier"
    # its earlier sound mesh is still delivered when the attempts are spent (LAD-cfd-3)
    from meshpipeline.engines import resolution_policy as rp
    monkeypatch.setattr(rp, "deliverable_sound", lambda s: {"attempt": 1})
    assert G.route_after_executor({**shell, "retry_count": 2}) == "node_deliver_sound"
    # and its second look still goes to the reviewer
    assert G.route_after_engine_select({**shell, "user_dispute": {"mode": "accept"}}) == "node_reviewer"


@pytest.mark.parametrize("purpose", ["external_cfd", "internal_cfd", "structural"])
def test_the_stage_before_the_plan_step_already_marks_the_run_opus_s(purpose):
    """Before the plan step (no intake approval, no engine settled, nothing measured) the payload alone decides."""
    st = {"purpose": purpose, "dimensionality": "3D"}
    assert OR.owns(st)


# wave 6 decision 4: a run whose kind cannot be read is Opus's once it has an upload

def _unreadable(monkeypatch):
    def _boom(state):
        raise ValueError("payload unreadable")
    # (owns reads kind_owns where it lives now: pipeline/run_owner, split out of opus_run)
    from meshpipeline.pipeline import run_owner as RO
    monkeypatch.setattr(RO, "kind_owns", _boom)


@pytest.mark.parametrize("ref, mine", [
    ({"original_filename": "bracket.step"}, True),          # a CAD upload: Opus's
    ({"original_filename": "body.stl", "suffix_hint": ".stl"}, True),
    ({"original_filename": "thing.unknownext"}, True),      # a file the formats table does not know: Opus's
    ({"original_filename": "board.ecxml"}, False),          # a whole thermal model keeps its own route
])
def test_an_unreadable_run_with_an_upload_is_opus_s_unless_the_file_has_its_own_route(monkeypatch, ref, mine):
    _unreadable(monkeypatch)
    # the stage before the plan step: no approval, no owner recorded yet
    assert OR.owns({"job_id": "j", "geometry": {"ref": ref}}) is mine
    assert OR.owner_of({"job_id": "j", "geometry": {"ref": ref}}) == (OR.OWNER_OPUS if mine else OR.OWNER_KEPT)


def test_an_unreadable_run_with_no_upload_keeps_the_kept_route(monkeypatch):
    _unreadable(monkeypatch)
    assert OR.owns({"job_id": "j"}) is False
    assert OR.owns({"job_id": "j", "geometry": {}}) is False


def test_an_upload_whose_record_cannot_be_read_is_opus_s(monkeypatch):
    _unreadable(monkeypatch)

    class _Odd(dict):
        def get(self, *a, **k):
            raise RuntimeError("record unreadable")
    assert OR.owns({"job_id": "j", "geometry": _Odd(ref={"original_filename": "x.step"})}) is True


def test_a_recorded_owner_still_wins_over_an_unreadable_payload(monkeypatch):
    _unreadable(monkeypatch)
    st = {"job_id": "j", "geometry": {"ref": {"original_filename": "bracket.step"}}, OR.RUN_OWNER: OR.OWNER_KEPT}
    assert OR.owns(st) is False
