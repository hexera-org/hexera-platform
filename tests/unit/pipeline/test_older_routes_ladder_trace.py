# Responsibility: Verify the fallback ladder after the wave-4 branch-by-branch trace (clean-out wave 4 C): on the kept routes' real requests only the conjugate heat-transfer case on multi-region snappyHexMesh with no prism layers planned has a same-contract rung, the rules that only other states reached are gone, and the ladder's offers and concerns are plain notices that point at the real next step.
# Boundaries: pipeline/engine_fallback (ladder, decide, offer, deliverable_refusal, delivered_note), pipeline/engine_select, contracts/decision_record, over real run states (the owner read by opus_run, never forged); nothing meshes.
from __future__ import annotations

import asyncio

import pytest

import meshpipeline.agents.builder.settings as bcfg
import meshpipeline.settings.policy as polcfg
from meshpipeline.application.final_result import GO_AGAIN
from meshpipeline.contracts import decision_record as dr
from meshpipeline.engines.registry import get_spec
from meshpipeline.pipeline import engine_fallback as lad
from meshpipeline.pipeline import engine_select as ES
from meshpipeline.pipeline import opus_run

_EMPTY = {"name": "frontAndBack", "type": "empty"}
_FIRST_PERSON = (" I ", "I'll", "I will", "I can", "I did", " me ", "Reply \"", "reply \"")


def _real(s: dict) -> dict:
    """The state as the run's start records it: its engine admits the request as declared, and the owner is read."""
    assert not get_spec(s["engine"]).admit(lad._declared_evidence(s, s["engine"])), s["engine"]
    owner = opus_run.owner_of(s)
    assert owner == opus_run.OWNER_KEPT, s
    return {**s, opus_run.RUN_OWNER: owner}


def _base(**kw) -> dict:
    s = {"job_id": "j", "engine_source": lad.SOURCE_SUGGESTED, "retry_count": 1, "executor_success": False,
         "executor_failed_gate": "finalize", "executor_failure_cause": "mesh_quality",
         "executor_failure_facts": {"meshers_started": 1}, "request_txt": "A mesh, standard detail.",
         "review_brief_txt": "", "engine_ladder": {}, "builder_deadline_epoch": 0.0, "pipeline_deadline_epoch": 0.0}
    s.update(kw)
    return s


def _cht(engine: str, upload: str = "board.ecxml", **kw) -> dict:
    """A kept conjugate heat-transfer case from an assembly confirmed as solid parts with the air among them
    (application/geometry_confirmation.declared_case), its engine's own resolved parameters (pipeline_run). The upload
    is an ECXML model (the snap grid reads only that) or a STEP assembly; the run's file is the STEP made from it."""
    from meshpipeline.engines.registry import resolve_engine_params
    return _real(_base(engine=engine, purpose="conjugate_heat_transfer", input_kind="solid-assembly",
                       dimensionality="3D", intake_patches=[], engine_params=resolve_engine_params(engine, {}),
                       geometry={"local_path": "/x/board.step", "ref": {"original_filename": upload}}, **kw))


def _real_kept_states() -> list[dict]:
    ext = [{"name": "body", "type": "wall"}, {"name": "farfield", "type": "farfield"}, _EMPTY]
    inn = [{"name": "inlet", "type": "inlet"}, {"name": "outlet", "type": "outlet"}, {"name": "wall", "type": "wall"},
           _EMPTY]
    two_d = [_real(_base(engine="cfmesh", purpose="external_cfd", input_kind=k, dimensionality="2D",
                         intake_patches=ext, engine_params={})) for k in ("body-surface", "solid-body")]
    two_d += [_real(_base(engine="gmsh", purpose=p, input_kind="fluid-domain", dimensionality="2D",
                          intake_patches=pp, engine_params={"element_order": "2"}))
              for p, pp in (("external_cfd", ext), ("internal_cfd", inn))]
    cht = [_cht(e, upload, **extra) for e, upload in (("snapgrid", "board.ecxml"), ("snappy_multiregion", "board.ecxml"),
                                                       ("snappy_multiregion", "board.step"))
           for extra in ({}, {"effective_mesh_fidelity": "draft"}, {"request_txt": "No layers, please."})]
    return two_d + cht


def test_only_the_cht_multiregion_case_with_no_layers_planned_has_a_same_contract_rung():
    # the trace the deletions stand on: every other kept request has its own engine alone, or rungs that are offers
    for st in _real_kept_states():
        rungs = lad.ladder(st)
        assert rungs[0].engine == st["engine"] and rungs[0].same_contract
        others = [(r.engine, r.same_contract) for r in rungs[1:]]
        no_layers = (st.get("effective_mesh_fidelity") == "draft" or "No layers" in st["request_txt"])
        step = str(((st.get("geometry") or {}).get("ref") or {}).get("original_filename", "")).endswith(".step")
        if st["engine"] == "snappy_multiregion" and step:
            # lead decision 6 (wave 5): the snap grid reads ECXML only, so a STEP upload has no rung to it at all
            assert others == [], st
        elif st["engine"] == "snappy_multiregion" and no_layers:
            assert others == [("snapgrid", True)], st
        elif st["purpose"] == "conjugate_heat_transfer":
            assert [e for e, same in others if same] == [] and len(others) == 1, (st["engine"], others)
        else:
            assert others == [], (st["engine"], st["input_kind"], others)
        assert not hasattr(rungs[0], "kind_only")


def test_a_broken_multiregion_mesh_still_moves_to_the_snap_grid_on_a_no_layer_plan(monkeypatch):
    # SW-1 stays: the one real same-contract rung the trace found
    monkeypatch.setattr(polcfg, "ENGINE_FALLBACK_ENABLED", True)
    monkeypatch.setattr(bcfg, "MAX_BUILDER_RETRIES", 1)
    st = _cht("snappy_multiregion", effective_mesh_fidelity="draft",
              executor_failure_facts={"meshers_started": 1, "fatal": ["negative-volume cells"]})
    d = lad.decide(st, record=lad.with_attempt(st, lad.classify(st)))
    assert d.switch_to == "snapgrid" and dr.switch_rule(d.why) == "SW-1"
    assert not hasattr(d, "changes")
    # ...and with prism layers planned it stays: the snap grid builds none, so it is only an offer
    st = _cht("snappy_multiregion", executor_failure_facts={"meshers_started": 1, "fatal": ["negative-volume cells"]})
    assert not lad.decide(st, record=lad.with_attempt(st, lad.classify(st))).switch_to


def test_a_broken_multiregion_mesh_from_a_step_upload_is_never_moved_to_the_snap_grid(monkeypatch):
    # lead decision 6 (wave 5, pipeline K2): the snap grid cannot open a STEP assembly (its adapter reads the ECXML
    # model beside the file), so the switch would spend the run's attempt on an engine that refuses the part; neither
    # the switch nor the offer names it
    monkeypatch.setattr(polcfg, "ENGINE_FALLBACK_ENABLED", True)
    monkeypatch.setattr(bcfg, "MAX_BUILDER_RETRIES", 1)
    st = _cht("snappy_multiregion", "board.step", effective_mesh_fidelity="draft",
              executor_failure_facts={"meshers_started": 1, "fatal": ["negative-volume cells"]})
    assert not lad.reads_the_upload("snapgrid", st) and lad.reads_the_upload("snappy_multiregion", st)
    assert not lad.decide(st, record=lad.with_attempt(st, lad.classify(st))).switch_to
    assert "snapgrid" not in lad.able_engines(st)
    offer = lad.final_record({**st, "engine_source": "user_direct"}, succeeded=False, system_failure=False)["offer"]
    assert offer is None or "snap" not in str(offer.get("text", "")).lower(), offer


def test_the_retired_rules_have_no_reason_left_in_the_record():
    assert dr.switch_rule("the system's own pick made no usable mesh, so the next ranked engine takes over") == ""
    assert dr.switch_rule("no untried engine meshes 3 separate passages in one job") == ""
    assert "SW-16" not in dr._MOVES_ON and not hasattr(dr, "STAGE_ENGINE_FOR_ASKS")
    for gone in ("stays_on_external", "EXTERNAL_STAYS", "held_back_by_passages", "_passages_offer",
                 "with_staged_passages", "_kind_changes", "remaining_seconds",
                 # wave 5 B: no kept ladder has an internal-flow rung a passage count could rule out
                 "passages_of", "covers_case", "PASSAGES_MEASURED", "SOURCE_USER"):
        assert not hasattr(lad, gone), gone
    assert not hasattr(ES, "engine_for_asks")


def test_the_run_s_start_keeps_the_engine_picked_whatever_the_notes_ask(monkeypatch):
    # ENG-10 is retired: no rule moves a kept run's engine for the notes' asks, and no reading of them is made here
    monkeypatch.setattr(ES, "_log_selection", lambda *a, **k: None)

    async def _no_order(state, engine):
        return {}

    monkeypatch.setattr(ES, "_measured_ladder", _no_order)
    st = _cht("snappy_multiregion", request_txt="y+ of 1 on the heat sink, 5 prism layers")
    assert asyncio.run(ES.node_engine_select(st)) == {}


def _failed_offer(st: dict) -> dict:
    return lad.final_record(st, succeeded=False, system_failure=False)["offer"]


@pytest.mark.parametrize("st", [
    # the same-contract offer, the user's own engine: the snap grid can build the same mesh
    pytest.param(lambda: _cht("snappy_multiregion", engine_source="user_direct", effective_mesh_fidelity="draft"),
                 id="same-contract"),
    # another engine with what it changes stated
    pytest.param(lambda: _cht("snapgrid"), id="other-kind"),
    # the same engine with fewer layers
    pytest.param(lambda: _cht("snappy_multiregion", engine_source="user_direct",
                              request_txt="6 prism layers on every wall",
                              executor_failure_facts={"meshers_started": 1, "fatal": ["negative-volume cells"]}),
                 id="fewer-layers"),
])
def test_a_kept_run_s_closing_offer_is_a_plain_notice_with_the_real_next_step(st):
    # decision 2: no first person, no typed reply promised; the next step is the chat and the card's Proceed
    got = _failed_offer(st())
    assert got is not None and "reply" not in got
    text = f" {got['text']} "
    assert not [w for w in _FIRST_PERSON if w in text], text
    assert text.strip().endswith(GO_AGAIN), text


def test_a_refused_sound_mesh_s_way_on_is_said_without_a_first_person():
    for gate, facts in (("some_new_gate", {"checks": [{"key": "skew_fraction", "measured": 0.2}]}),
                        ("patch_contract", {"missing": [], "extra": ["baffle"]})):
        c = lad.deliverable_refusal(gate, {"fatal": [], "cells": 10}, facts)
        assert c is not None
        way = f" {c['way_on']} "
        assert not [w for w in (*_FIRST_PERSON, "tell me", "say in this chat") if w in way], way
        # the plain concern points at the real next step; the group check's way on is the solver's case alone
        assert ("Proceed" in way) is (gate == "some_new_gate")


def test_a_switched_run_s_delivered_line_names_no_other_kind_of_mesh():
    rec = {"delivered_by": "snapgrid", "switches": [{"attempt": 2, "from": "snappy_multiregion", "to": "snapgrid",
                                                     "reason": "it stopped before it finished the mesh",
                                                     "changes": ["hex-dominant cells instead of tetrahedral ones"]}]}
    note = lad.delivered_note(rec)
    assert "same boundaries, same units, same settings you approved." in note and "instead of" not in note
