# Responsibility: Pin wave 11 lead decision 1 (re-audit 10 intake D1-D3): the older intake plans no 3D flow and asks
#   no fixed flow-conditions question. The one kept state that could reach the old scripted CFD plan - a 3D flow Opus
#   handed off (set_route opus_meshes false; engineer_chat.owns False) and later confirmed on the flow stage - is
#   Opus's to take back (purpose_map._route_back_to_opus); the questionnaire owns no turn on it, plans nothing and
#   closes no answer with a conditions question. The kept 2D flow likewise stays the intake model's own.
# Boundaries: the questionnaire's own predicates and its scripted plan turn on real kept conversations; no model, no
#   store beyond an empty in-memory one.
from __future__ import annotations

import pytest
from tests.unit.agents.intake import kept_part as K

from meshpipeline.agents.intake import flow, plan_submission
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application.geometry_confirmation import CONFIRMED_MARK
from meshpipeline.application.geometry_hold import CONTINUE_TEXT
from meshpipeline.contracts import object_storage


class _Empty:
    def get_bytes(self, *, object_key):
        raise object_storage.ObjectNotFound(object_key)


@pytest.fixture(autouse=True)
def _store(monkeypatch):
    monkeypatch.setattr(object_storage, "get_object_store", lambda: _Empty())


def _stage(kind: str = "around") -> dict:
    return {"role": "assistant",
            "content": f"{CONFIRMED_MARK} the file is the part's surface, input_kind body-surface; the fluid flows "
                       f"{kind} it. The fluid travels along +x."}


@pytest.mark.parametrize("kind", ["around", "through"])
def test_a_3d_flow_opus_handed_off_gets_no_scripted_plan_and_no_conditions_question(kind):
    msgs = K.opus_off([{"role": "user", "content": "Only a drawing of the airflow round it."}], "external_cfd")
    msgs += [_stage(kind), {"role": "user", "content": CONTINUE_TEXT}]
    s = K.session(messages=msgs, purpose="external_cfd", dimensionality="3D")
    assert not EC.owns(s)                       # the residual kept state, real ownership check
    assert not flow.owned(msgs)                 # the questionnaire owns no turn on a 3D flow
    assert flow.turn_mode(msgs, approval_live=False) == flow.MODE_FREE
    assert not flow.plan_due(msgs, approval_live=False)
    assert flow.return_line(msgs, approval_live=False) == ""      # no conditions question closes an answer
    turn = plan_submission.ScriptedPlanTurn(exec_state=None, messages=msgs, model=None, mode=flow.MODE_PLAN)
    assert turn.next_call("") is None           # no "snappy" picked, no CFD plan written by the application


def test_a_2d_flow_is_the_intake_models_own_as_before():
    msgs = K.opus_off_2d([{"role": "user", "content": "A 2D section of the flow round the wing, air at 30 m/s."}])
    msgs.append(_stage())
    s = K.session(messages=msgs, purpose="external_cfd", dimensionality="2D")
    assert not EC.owns(s)
    assert not flow.owned(msgs) and flow.turn_mode(msgs, approval_live=False) == flow.MODE_FREE


def test_a_repair_only_part_confirmed_on_the_flow_stage_is_still_planned_by_the_application():
    """The repair-only plan (REPAIR_CASE) is kept: "Repair CAD only" chosen on the flow stage meshes nothing, so it is
    no 3D flow plan - the questionnaire still owns it and submits the repair plan itself."""
    msgs = K.opus_off([{"role": "user", "content": "Only a drawing of the airflow round it."}], "external_cfd")
    msgs += [{"role": "assistant", "content": _stage()["content"] + " (repair_goal standalone)"},
             {"role": "user", "content": CONTINUE_TEXT}]
    assert flow.repair_only(msgs) and flow.owned(msgs)
    assert flow.turn_mode(msgs, approval_live=False) == flow.MODE_PLAN
