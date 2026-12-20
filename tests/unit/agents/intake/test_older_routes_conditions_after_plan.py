# Responsibility: Prove the intake's conditions-after-plan branch (agent.node_intake: _cfd_plan -> then_ask, else
#   conditions_reply.said_back) is reachable on a real kept part, at the stage before the plan step (wave 6 J item 6):
#   it needs a flow-stage declaration (so an upload and a confirmed part check - never a session with no upload) on a
#   part Opus does not own (agent._opus_part reads engineer_chat.owns). Two real kept states reach it: a 3D flow Opus
#   handed off (set_route opus_meshes false; owns False since the item-1 fix) asks the conditions under the plan, and a
#   2D flow Opus handed to the kept 2D route says the typed conditions back (the 3D question is never asked on 2D).
# Boundaries: the branch's own predicates on real conversations; no model, no store beyond an empty in-memory one.
from __future__ import annotations

import pytest
from tests.unit.agents.intake import kept_part as K

from meshpipeline.agents.intake import flow
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application.geometry_confirmation import CONFIRMED_MARK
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
                       f"{kind} it."}


def test_a_session_with_no_upload_never_reaches_it():
    said = [{"role": "user", "content": "CFD around my car please"}]
    assert not flow.cfd_declared(said)          # no stage, no declaration: _cfd_plan is False


def test_a_3d_flow_opus_handed_off_asks_the_conditions_under_the_plan():
    msgs = K.opus_off([{"role": "user", "content": "Only a drawing of the airflow round it."}], "external_cfd")
    msgs.append(_stage())
    s = K.session(messages=msgs, purpose="external_cfd", dimensionality="3D")
    assert not EC.owns(s)                       # _opus False
    assert flow.cfd_declared(msgs) and flow.conditions_ask_after_plan(msgs)   # -> then_ask


def test_a_2d_flow_says_the_conditions_back_and_is_never_asked_the_3d_question():
    msgs = K.opus_off_2d([{"role": "user", "content": "A 2D section of the flow round the wing, air at 30 m/s."}])
    msgs.append(_stage())
    s = K.session(messages=msgs, purpose="external_cfd", dimensionality="2D")
    assert not EC.owns(s)
    assert flow.cfd_declared(msgs) and not flow.conditions_ask_after_plan(msgs)   # -> said_back
