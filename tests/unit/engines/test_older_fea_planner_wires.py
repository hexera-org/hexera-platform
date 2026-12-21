# Responsibility: Verify the tripwires at the older FEA planner's entries (re-audit 8 R4): the AI step
#   (engines/fea_ai.decide) and the stage's rule sizing (engines/fea_plan_options.bounded) trip on an Opus part, and
#   each kept caller passes them on real kept state - the shell run and Opus's own shell hand-off
#   (engines/fea_driver.drive), a 2D case, the kept surface route (fea_driver.surface_asks) and the plan step's costing
#   of a kept shell (tests/unit/agents/intake/test_plan_cost_wire.py) - and the sizing on a VM gives nothing
#   back to the worker once the part is Opus's (application/big_sizing.watch).
# Boundaries: the model is a fake router and the stores are in memory; ownership is read by the real checks
#   (pipeline/opus_run.owns on a run's state, application/engineer_chat.owns on a session row from
#   tests/unit/agents/intake/kept_part) - never stubbed. Only the row loader (engineer_chat._load_row) hands back the
#   row a session id names, as the database would.
from __future__ import annotations

import asyncio
import json
import uuid

import pytest
from tests.unit.agents.intake import kept_part as KP

from meshpipeline.application import engineer_chat as EC
from meshpipeline.contracts import model_inference as llm
from meshpipeline.contracts.model_inference import ModelRoundResult, ToolCallRequest
from meshpipeline.engines import fea_ai as FA
from meshpipeline.engines import fea_plan_options as PO
from meshpipeline.pipeline import opus_run as OR

DECIDE_WIRE = "the older FEA planner's AI step (fea_ai.decide)"
SIZING_WIRE = "the older FEA planner's stage sizing (fea_plan_options.bounded)"
RECORD = {"faces": {"Face_1": {}}, "bodies": 1}
COUNT = {"analysis": "static", "matters": "the count asked", "zones": [], "features": [], "joints": [],
         "target_elements": 40000, "target_min": 0, "target_max": 0, "words": ["About 40,000 elements."]}


class _Router:
    def __init__(self):
        self.calls = 0

    async def call_builder_model(self, messages, tools=None, tool_choice="auto", job_id="", user_id="",
                                 parallel_tool_calls=None, on_reasoning=None):
        self.calls += 1
        return ModelRoundResult(tool_calls=(ToolCallRequest(id="call_abcdef123", name=FA.TOOL_DECISION,
                                                            arguments=json.dumps(COUNT)),))


@pytest.fixture
def router(monkeypatch):
    from meshpipeline.contracts import decision_cache
    monkeypatch.setattr(decision_cache, "recorded_answer", lambda *a, **k: None)
    r = _Router()
    monkeypatch.setattr(llm, "_router", r)
    return r


def _run(**over) -> dict:
    st = {"job_id": "j-r4", "session_id": "s-r4", "purpose": "structural", "dimensionality": "3D", "engine": "gmsh",
          "user_id": "u1", "geometry": {"ref": KP.upload_ref()},
          "user_notes": [{"id": "n1", "text": "about 40000 elements please", "source": "chat"}]}
    st.update(over)
    return st


#: the kept routes' run states as fea_driver.drive receives them (driver_for: a shell or shell + solid; Opus's own
#: shell hand-off carries its HANDOFF_KEY, engines/fea_engineer) and a 2D plane-stress case
KEPT_RUNS = {
    "shell": _run(fea_mesh_as="shell"),
    "shell_and_solid": _run(fea_mesh_as="mixed"),
    "opus_shell_handoff": _run(fea_mesh_as="shell", **{OR.HANDOFF_KEY: {"mesh_as": "shell", "by": "fea_engineer",
                                                                        "why": "a thin plate"}}),
    "plane_stress_2d": _run(dimensionality="2D"),
}


def _decide(state, **kw):
    return asyncio.run(FA.decide(RECORD, state, [], diag_m=0.1, limit=5_000_000, job_id="j-r4", **kw))


# ------------------------------------------------------------------------------------------ the AI step's wire
def test_the_ai_step_trips_on_opus_s_solid_run(router):
    state = _run()                                   # an FEA solid with its upload: Opus's (kind_owns)
    assert OR.owns(state)
    with pytest.raises(OR.OpusTripwire, match=r"fea_ai\.decide"):
        _decide(state)
    assert router.calls == 0                         # tripped at the entry, before anything was asked
    OR.FIRED.clear()


def test_the_ai_step_trips_on_an_uploaded_run_with_no_kind(router):
    state = _run(purpose="")                         # wave 9 decision 3: an upload, nothing stated - Opus's
    assert OR.owns(state)
    with pytest.raises(OR.OpusTripwire, match=r"fea_ai\.decide"):
        _decide(state)
    OR.FIRED.clear()


def test_the_ai_step_trips_on_opus_s_session_when_the_caller_names_it(router, monkeypatch):
    row = KP.session(messages=[{"role": "user", "content": "about 40000 elements"}], purpose="structural")
    assert EC.owns(row)
    monkeypatch.setattr(EC, "_load_row", lambda sid: (row, False))
    # (the plan step's costing hands its brief inputs as `state` - no upload, no kind - and the session as `owner`)
    with pytest.raises(OR.OpusTripwire, match=r"fea_ai\.decide"):
        _decide({"user_id": "u1", "user_notes": []}, owner=str(row.id))
    OR.FIRED.clear()


@pytest.mark.parametrize("kind", sorted(KEPT_RUNS))
def test_the_ai_step_runs_on_each_kept_run_without_a_trip(kind, router):
    state = KEPT_RUNS[kind]
    assert not OR.owns(state), f"the fixture {kind} is Opus's"
    ai = _decide(FA.with_rules_asks(state, None))
    assert ai["status"] == "used" and router.calls == 1
    assert OR.FIRED == []


def test_the_kept_surface_route_reads_its_count_without_a_trip(router, monkeypatch, tmp_path):
    """fea_driver.surface_asks (SURF-11), on the shell run's own state as fea_driver.drive hands it over."""
    from meshpipeline.engines import fea_driver as FD
    from meshpipeline.engines import fea_plan as P
    from meshpipeline.engines import mesh_requirements as MR
    (tmp_path / P.STAGED_SOLIDS[-1]).write_text("ISO-10303-21;\n", encoding="utf-8")   # the staged surface file

    monkeypatch.setattr(FD, "_metre_box", lambda _step: ([0.0, 0.0, 0.0, 0.1, 0.05, 0.002], 0.112))
    monkeypatch.setattr(FD, "_cite", lambda job_id, entries: None)

    async def requirements(ws, state, **_k):
        return MR.section("none")
    monkeypatch.setattr(FD, "read_requirements", requirements)
    state = KEPT_RUNS["shell"]
    assert not OR.owns(state)
    target, _asked = asyncio.run(FD.surface_asks(tmp_path, state, job_id="j-r4"))
    assert router.calls == 1 and target and int(target["elements"]) == 40000
    assert OR.FIRED == []


# ------------------------------------------------------------------------------------- the stage sizing's wire
def test_the_stage_sizing_trips_on_opus_s_part(monkeypatch, tmp_path):
    row = KP.session(messages=[{"role": "user", "content": "a stress check of this bracket"}], purpose="structural")
    assert EC.owns(row)
    monkeypatch.setattr(EC, "_load_row", lambda sid: (row, False))
    with pytest.raises(OR.OpusTripwire, match=r"fea_plan_options\.bounded"):
        PO.bounded(tmp_path / "geometry.step", to_metres=0.001, budget_s=1.0, owner=str(row.id))
    assert [w for w, _sid in OR.FIRED] == [SIZING_WIRE]
    OR.FIRED.clear()


def test_the_stage_sizing_runs_on_a_kept_shell_without_a_trip(monkeypatch, tmp_path):
    row = KP.session(messages=KP.opus_off([{"role": "user", "content": "a shell model of this bracket"}]),
                     purpose="structural")
    KP.settle_a_shell(monkeypatch)
    KP.assert_kept(row)
    monkeypatch.setattr(EC, "_load_row", lambda sid: (row, False))
    # (no file there: the child sizes nothing, and the stage then says it is sized when the mesh runs)
    assert PO.bounded(tmp_path / "missing.step", to_metres=0.001, budget_s=30.0, owner=str(row.id)) is None
    assert OR.FIRED == []


# --------------------------------------------------------- the VM's sizing gives nothing back once the part is Opus's
def test_a_vm_sizing_of_a_part_that_became_opus_s_is_released_and_not_sized_on_the_worker(monkeypatch):
    from meshpipeline.application import big_sizing as BS
    from meshpipeline.application import geometry_check as GC
    from meshpipeline.application.fea_check import PLAN_FACT_KEY
    released: list[str] = []
    sized: list[str] = []

    class _Remote:
        def release(self, handle, why=""):
            released.append(why)

        def look(self, handle):
            return {"state": "failed", "why": "its VM was lost"}

    monkeypatch.setattr(BS, "_remote", lambda: _Remote())
    monkeypatch.setattr(GC, "read_check", lambda sid: {"status": GC.STATUS_READY, "facts": {
        PLAN_FACT_KEY: {"sizing": True, "token": "t1", "where": BS.ON_VM}}})
    monkeypatch.setattr(GC, "read_opus_stage", lambda sid: {})          # Opus's marker: the part is Opus's now
    monkeypatch.setattr(GC, "size_fea_plan", lambda *a, **k: sized.append("worker") or {})
    assert BS.watch(str(uuid.uuid4()), "t1", {"machine": "m"}) == "moved on"
    assert sized == [] and released and "Opus's" in released[0]
    assert OR.FIRED == []
