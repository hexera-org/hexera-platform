# Responsibility: Verify the pipeline runtime's clean-out (wave 2, group C, 20 Dec): whose run it is is one answer for the
#   whole run (recorded at its start, moved only by a recorded mid-run shell <-> solid hand-off) and agrees with the
#   session's check before the plan step; a mesh on Opus's run that Opus did not build, or a safety mesh Opus never
#   looked at, is never recorded as reviewed (no PASS verdict, "delivered, not reviewed", the mesher named) and never
#   reaches the older reviewer; no rule-written ladder offer, layer regex, ladder measurement or engine-for-asks move
#   reaches Opus's run; an admission refusal on Opus's run goes to Opus (never a silent end); a mesher's refusal with
#   nothing repaired goes back to Opus while it has attempts left; Opus's earlier refused mesh is delivered rather
#   than nothing.
# Boundaries: pipeline/opus_run, graph routing, the reviewer node's guard, engine_fallback, engine_select,
#   geometry_admission, final_result's outcome words, review_delivery; no mesher, no model.
from __future__ import annotations

import asyncio
import json
import logging
from types import SimpleNamespace

import pytest

import meshpipeline.agents.builder.settings as bcfg
from meshpipeline.contracts.failure_cause import FailureCause
from meshpipeline.pipeline import graph as G
from meshpipeline.pipeline import opus_run as OR


def _cfd(**over) -> dict:
    st = {"job_id": "j-c", "purpose": "external_cfd", "flow_topology": "external", "engine": "bodyfit",
          "engine_source": "suggested_confirmed", "retry_count": 1, "executor_success": False,
          "executor_failed_gate": "finalize", "executor_failure_cause": FailureCause.NOT_BUILT.value,
          "executor_failure_facts": {}, "openfoam_workspace": "", "repair_handback": {}}
    st.update(over)
    return st


def _fea(**over) -> dict:
    return _cfd(**{"purpose": "structural", "flow_topology": "", "dimensionality": "3D", "engine": "gmsh", **over})


def _engineer_cfd_ws(path, controls=(), engine="bodyfit") -> str:
    path.mkdir(parents=True, exist_ok=True)
    (path / "mesh_quality.json").write_text(json.dumps(
        {"engineer": {"made_by": "engineer", "engine": engine, "controls": list(controls)}}))
    return str(path)


# ---- one ownership answer, from before the plan step to the end of the run

def test_before_the_plan_step_the_session_and_the_run_agree_on_whose_part_it_is():
    from meshpipeline.application import engineer_chat
    # a flow part uploaded, no plan approved yet (the stage before the plan step)
    session = SimpleNamespace(id="s1", job_id=None, purpose="external_cfd", dimensionality="3D", intake_patches=[],
                              user_notes=[], messages=[], intake_gate={},
                              geometry_source=SimpleNamespace(suffix_hint=".step", original_filename="car.step"))
    assert engineer_chat.owns(session) is True
    assert OR.owns({"purpose": session.purpose}) is True
    # an ECXML thermal model keeps its own route in both halves
    thermal = SimpleNamespace(**{**vars(session), "purpose": "conjugate_heat_transfer",
                                 "geometry_source": SimpleNamespace(suffix_hint=".ecxml",
                                                                    original_filename="board.ecxml")})
    assert engineer_chat.owns(thermal) is False
    assert OR.owns({"purpose": thermal.purpose}) is False


def test_the_owner_is_recorded_once_at_the_start_and_read_from_then_on():
    out = asyncio.run(G.node_engine_select_owned({"job_id": "j", "purpose": "external_cfd", "engine": "bodyfit",
                                             "engine_source": "system"}))
    assert out[OR.RUN_OWNER] == OR.OWNER_OPUS
    shell = asyncio.run(G.node_engine_select_owned(_fea(fea_mesh_as="shell")))
    assert shell[OR.RUN_OWNER] == OR.OWNER_KEPT
    # the record holds even when a later field would read otherwise (the run never flips between routes)
    assert OR.owns({**_fea(fea_mesh_as="shell"), OR.RUN_OWNER: OR.OWNER_OPUS})
    assert not OR.owns({**_cfd(), OR.RUN_OWNER: OR.OWNER_KEPT})


def test_a_shell_run_handed_to_opus_as_a_solid_is_opus_s_and_never_reaches_the_ladder(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    st = _fea(fea_mesh_as="shell", retry_count=0, openfoam_workspace=str(ws), **{OR.RUN_OWNER: OR.OWNER_KEPT})
    assert not OR.owns(st) and G.route_after_executor(st) == "node_classifier"     # the shell route as it was
    OR.note_handoff(ws, mesh_as="solid", by="fea_solid_instead", why="the walls could not be measured")
    patch = OR.handoff_patch(st)
    assert patch[OR.HANDOFF_KEY]["mesh_as"] == "solid" and patch["fea_mesh_as"] == "solid"
    assert patch[OR.SOLID_INSTEAD_KEY] == "the walls could not be measured"    # never handed twice
    moved = {**st, **patch}
    assert OR.owns(moved)
    assert G.route_after_executor(moved) != "node_classifier"                 # Opus's run: never the ladder
    assert OR.handoff_patch(moved) == {}                                       # recorded once


def test_a_solid_opus_handed_to_the_shell_route_is_the_shell_route_s(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    st = _fea(openfoam_workspace=str(ws), **{OR.RUN_OWNER: OR.OWNER_OPUS})
    assert OR.owns(st)
    OR.note_handoff(ws, mesh_as="shell", by="engineer_handoff")
    moved = {**st, **OR.handoff_patch(st)}
    assert not OR.owns(moved) and moved["fea_mesh_as"] == "shell"
    # the shell route's own retries are its own again: a failure with attempts left goes to its ladder
    assert G.route_after_executor({**moved, "retry_count": 0}) == "node_classifier"


def test_the_shell_route_s_hand_over_to_opus_is_recorded_in_the_workspace(tmp_path, monkeypatch):
    from meshpipeline.engines import fea_driver as FD
    from meshpipeline.engines import fea_engineer as FE
    seen = {}

    async def _drive(ws, state, **kw):
        seen["state"] = state
        return True, "", None
    monkeypatch.setattr(FD, "staged_solid", lambda ws: tmp_path / "part.step")
    monkeypatch.setattr(FE, "drive", _drive)
    asyncio.run(FD.solid_instead(tmp_path, {"fea_mesh_as": "shell"}, why="no mid-surface", job_id="j",
                                 publish=None, run=None))
    assert OR.handoff_of(tmp_path)["mesh_as"] == "solid"
    assert seen["state"][FD.SOLID_INSTEAD] == "no mid-surface"


# ---- nothing is shown as reviewed when it was not

def test_a_mesh_on_opus_s_run_that_opus_did_not_build_is_not_reviewed_and_never_by_the_older_reviewer(
        tmp_path, monkeypatch, caplog):
    from meshpipeline.agents.reviewer import visual

    async def _never(*a, **k):
        raise AssertionError("the older reviewer ran on Opus's run")
    monkeypatch.setattr(visual, "run_unified_review", _never)
    notes = []

    class _Pub:
        async def anote(self, text, op_id=""):
            notes.append(text)
    monkeypatch.setattr(visual, "execution_publisher", lambda job_id, agent="": _Pub())
    ws = tmp_path / "ws"
    ws.mkdir()
    # a typed engine Opus has no route for yet: its own driver built the mesh, no engineer mark in the workspace
    st = _cfd(purpose="internal_cfd", flow_topology="internal", engine="gmsh", engine_source="user_direct",
              executor_success=True, executor_failed_gate="", openfoam_workspace=str(ws))
    assert G.route_after_executor(st) == "node_reviewer"
    got = asyncio.run(visual.node_reviewer(st))
    assert got["reviewer_verdict"] == "" and "Opus did not review it" in got["review_not_done"]
    assert "Opus's own review" not in got["reviewer_result"]
    assert notes == [got["review_not_done"]]          # said live, plainly: which mesher, and that Opus did not review
    with caplog.at_level(logging.INFO, logger=G.__name__):
        assert G.route_after_reviewer({**st, **got}) == G.END
    said = " ".join(r.getMessage() for r in caplog.records)
    assert "own review stands" not in said and "not reviewed by Opus" in said


def test_a_safety_mesh_opus_never_looked_at_is_never_recorded_as_a_pass(tmp_path):
    from meshpipeline.agents.reviewer import visual
    (tmp_path / "quality.json").write_text(json.dumps({"fea": {"made_by": "engineer", "floor": {
        "reviewed": False, "unreviewed": {"said": "This is a plain mesh of the whole part and it was not reviewed."}}}}))
    got = asyncio.run(visual.node_reviewer({"executor_success": True, "openfoam_workspace": str(tmp_path),
                                            "job_id": "j"}))
    assert got["reviewer_verdict"] != "PASS" and got["review_not_done"].startswith("This is a plain mesh")


def test_a_mesh_nobody_reviewed_reads_delivered_not_reviewed_never_passed():
    from meshpipeline.application import final_result as fr
    line = "Snappy built this mesh, as you asked, and Opus did not review it."
    record = {"status": "succeeded", "requirement_caveats": [
        {"kind": fr.MEASURED_VERDICT, "outcome": "pass", "missed": [], fr.NOT_REVIEWED: line}]}
    assert fr.review_outcome_of(record) == "delivered_not_reviewed"
    reviewed = {"status": "succeeded", "requirement_caveats": [{"kind": fr.MEASURED_VERDICT, "outcome": "pass",
                                                                "missed": []}]}
    assert fr.review_outcome_of(reviewed) == "passed"
    # the closing's verdict line says it, with the mesher, once
    res = fr.FinalResult(schema_version=fr.FINAL_RESULT_SCHEMA_VERSION, job_id="j", owner_id="o",
                         status=fr.TerminalStatus.succeeded, engine="snappy", purpose="internal_cfd",
                         executor_success=True, required_ready=True,
                         requirement_caveats=record["requirement_caveats"])
    verdict = next(x for x in fr.render_message(res).splitlines() if x.startswith("Verdict: "))
    assert verdict.startswith("Verdict: delivered, not reviewed") and "Opus did not review it" in verdict
    # the run's outcome carries it from the reviewer's state field
    out = fr.RunOutcome.from_graph_state({"review_not_done": line, "executor_success": True})
    assert out.not_reviewed == line


# ---- no rule written over Opus's run

def test_a_failed_opus_cfd_run_closes_with_no_rule_written_try_another_engine_offer():
    from meshpipeline.application import final_result as fr
    from meshpipeline.pipeline import engine_fallback as EF
    # the system's pick on a flow round a body failed: before, the ladder offered another engine in its own words
    st = _cfd(executor_failed_gate="manifest_valid", executor_failure_cause=FailureCause.ENGINE_CRASHED.value,
              retry_count=bcfg.MAX_BUILDER_RETRIES + 1)
    assert EF.offer(st, {}) is None and EF.improvement_offer({**st, "executor_success": True}) is None
    rec = EF.final_record(st, succeeded=False, system_failure=False)
    assert rec["offer"] is None
    res = fr.with_engine_ladder(fr.FinalResult(schema_version=fr.FINAL_RESULT_SCHEMA_VERSION, job_id="j",
                                               owner_id="o", status=fr.TerminalStatus.failed, engine="bodyfit",
                                               purpose="external_cfd"), rec)
    text = fr.render_message(res)
    assert "Reply \"use" not in text and "can build the same mesh" not in text


def test_on_opus_s_run_the_layer_limit_is_read_from_opus_s_own_commands_never_the_words(tmp_path):
    from meshpipeline.pipeline import engine_fallback as EF
    words = {"request_txt": "five prism layers on the body please", "review_brief_txt": ""}
    # Opus set no stack (count 0) although the words ask for one: Opus read the words, its plan stands
    ws = _engineer_cfd_ws(tmp_path / "a", controls=[{"op": "layers", "where": ["all"], "count": 0}])
    assert EF.plan_requirements(_cfd(openfoam_workspace=ws, **words)) == ()
    ws = _engineer_cfd_ws(tmp_path / "b", controls=[{"op": "layers", "where": ["all"], "count": 4}])
    assert EF.plan_requirements(_cfd(openfoam_workspace=ws, request_txt="no layers")) == (EF.REQ_PRISM_LAYERS,)
    # nothing delivered by Opus: nothing planned to hold the mesh to
    assert EF.plan_requirements(_cfd(**words)) == ()


def test_opus_s_run_is_never_measured_for_the_ladder_nor_moved_for_the_words(monkeypatch):
    from meshpipeline.pipeline import engine_fallback as EF
    from meshpipeline.pipeline import engine_select as ES

    async def _never(*a, **k):
        raise AssertionError("measured for a ladder on Opus's run")
    monkeypatch.setattr(EF, "seed_measured_order", _never)
    assert asyncio.run(ES._measured_ladder(_cfd(), "bodyfit")) == {}
    # (ENG-10's move for the words is gone on every route, clean-out wave 4 C)
    assert not hasattr(ES, "engine_for_asks")


def test_review_delivery_never_moves_opus_s_run_onto_another_attempt():
    from meshpipeline.application import review_delivery as RD
    st = _cfd(executor_success=True, review_history=[{"attempt": 0, "workspace": "/elsewhere", "verdict": "PASS"}])
    assert RD.select(st) == dict(st)


# ---- no dead ends on Opus's run

def test_an_admission_refusal_on_an_engine_opus_builds_goes_to_opus_before_it_builds(monkeypatch):
    from meshpipeline.pipeline import geometry_admission as GA
    said = []

    async def _pub(job_id, kind, text):
        said.append(text)
    monkeypatch.setattr(GA, "_publish", _pub)
    rejection = SimpleNamespace(message="The surface crosses itself at 3 places.", phase="measured",
                                code="self_intersection")
    out = asyncio.run(GA._refuse(_cfd(retry_count=0), "j", "bodyfit", [rejection], analysis=None))
    assert "geometry_unsuitable_reason" not in out and not said
    rec = out[OR.REFUSAL_KEY]
    assert rec["before_build"] and "crosses itself" in OR.handback_words(out)


def test_an_admission_refusal_on_a_typed_engine_opus_has_no_route_for_is_said_never_silent(monkeypatch):
    from meshpipeline.pipeline import geometry_admission as GA
    said = []

    async def _pub(job_id, kind, text):
        said.append(text)
    monkeypatch.setattr(GA, "_publish", _pub)
    rejection = SimpleNamespace(message="The tube mesh takes a CAD solid.", phase="declared", code=GA.FORM_REFUSED)
    st = _cfd(purpose="internal_cfd", flow_topology="internal", engine="gmsh", engine_source="user_direct",
              retry_count=0)
    assert OR.owns(st) and not OR.drives(st)
    out = asyncio.run(GA._refuse(st, "j", "gmsh", [rejection], analysis=None))
    assert said == [GA.typed_no_route_line("gmsh", rejection.message)]
    # pipeline R4: the mesher asked for, that Opus neither built nor reviewed, and no rule's offer of other engines
    assert "Nothing was built" in said[0] and "You asked for a tetrahedral or shell mesh, and" in said[0]
    # the mesher by what it builds, never its catalog key (a tool name on screen: WORD-tmp9, wave 12 B)
    assert "gmsh" not in said[0].lower()
    assert "did not build or review" in said[0] and "no other mesher was tried" in said[0]
    assert out["retry_count"] == bcfg.MAX_BUILDER_RETRIES + 1      # no ladder will move it: told, not waited on
    # the same refusal on a measured surface: one line, the same words, never "could not take this surface"
    said.clear()
    measured = SimpleNamespace(message="The surface crosses itself at 3 places.", phase="measured",
                               code="self_intersection")
    asyncio.run(GA._refuse(st, "j", "gmsh", [measured], analysis=None))
    assert said == [GA.typed_no_route_line("gmsh", measured.message)]


def test_a_mesher_refusal_nothing_repaired_goes_back_to_opus_while_attempts_are_left(tmp_path):
    ws = _engineer_cfd_ws(tmp_path / "ws")
    st = _cfd(openfoam_workspace=ws, retry_count=0, repair_handback={"committed": False, "outcome": "nothing"})
    assert G.route_after_handback(st) == "node_engineer_refused"
    assert G.route_after_handback({**st, "retry_count": bcfg.MAX_BUILDER_RETRIES + 1}) == G.END


def test_opus_s_earlier_mesh_a_check_refused_is_delivered_rather_than_nothing(tmp_path):
    ws = _engineer_cfd_ws(tmp_path / "a0")
    (tmp_path / "a0" / "mesh_manifest.json").write_text(json.dumps({"quality": {"cells": 1000}}))
    kept = [{"attempt": 0, "workspace": ws, "refused": "port_areas", "requirement_caveats": []}]
    st = _cfd(retry_count=bcfg.MAX_BUILDER_RETRIES + 1, sound_attempts=kept)
    assert G.route_after_executor(st) == "node_deliver_sound"
    # another mesher's mesh is never the one delivered in Opus's name
    other = tmp_path / "b0"
    other.mkdir()
    (other / "mesh_manifest.json").write_text(json.dumps({"quality": {"cells": 1000}}))
    st = _cfd(retry_count=bcfg.MAX_BUILDER_RETRIES + 1,
              sound_attempts=[{**kept[0], "workspace": str(other)}])
    assert G.route_after_executor(st) == G.END


def test_opus_s_earlier_mesh_is_said_as_opus_s_never_as_a_try_that_would_not_have_changed_it(tmp_path, monkeypatch):
    # pipeline R3: Opus did try again - the record and the line say its last attempt did not deliver, and which check
    # did not pass on the earlier mesh delivered
    import meshpipeline.application.execution_publisher as EP
    said = []

    class _Pub:
        async def anote(self, text, **_k):
            said.append(text)
    monkeypatch.setattr(EP, "execution_publisher", lambda *_a, **_k: _Pub())
    ws = _engineer_cfd_ws(tmp_path / "a1")
    (tmp_path / "a1" / "mesh_manifest.json").write_text(json.dumps({"quality": {"cells": 1000}}))
    kept = [{"attempt": 1, "workspace": ws, "refused": "port_areas", "requirement_caveats": [], "engine": "bodyfit"}]
    st = _cfd(retry_count=bcfg.MAX_BUILDER_RETRIES + 1, sound_attempts=kept, run_owner="opus")
    assert OR.owns(st)
    out = asyncio.run(G.node_deliver_sound(st))
    why = out["engine_ladder"]["delivered_from"]["why"]
    assert why == G.opus_earlier_mesh_line(st, kept[0])
    assert "Opus's last attempt" in why and "earlier mesh from attempt 1" in why and "did not pass" in why
    assert "same settings" not in why
    assert said and said[0].startswith(G.opus_earlier_mesh_line(st, kept[0]))
    assert out["openfoam_workspace"] == ws and out["executor_success"] is True


@pytest.mark.parametrize("typed", [True, False])
@pytest.mark.parametrize("engine", ["gmsh", "cfmesh", "snappy", "netgen", "vmtk", "bodyfit"])
def test_the_no_route_line_names_no_tool(engine, typed):
    """Wave 12 B (pipeline_runtime D3): the line said on Opus's run for an engine with no Opus route names the mesher
    by what it builds, never by its catalog key (contracts/display_names.TOOL_NAMES)."""
    import re

    from meshpipeline.contracts import display_names as DN
    from meshpipeline.pipeline import geometry_admission as GA
    tool = re.compile(r"(?<![\w-])(?:" + "|".join(re.escape(t) for t in DN.TOOL_NAMES) + r")(?![\w-])", re.I)
    line = GA.typed_no_route_line(engine, "The surface crosses itself.", typed=typed)
    assert not tool.search(line), line
    assert GA._engine_label(engine) in line
