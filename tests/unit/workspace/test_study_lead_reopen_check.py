# Responsibility: Verify what carries out the words no rule reads any more (clean-out rule 3): the engineer's record goes on as
#   the new job when what the mesh is for changes, each of the user's asks has a tool, and Opus's reopen_part_check only
#   runs a part check that did not finish again (what the part is meshed for is its set_route: test_plan_is_the_card).
# Boundaries: no network, no model.
from __future__ import annotations

from types import SimpleNamespace

import pytest

import meshpipeline.application.study_service  # noqa: F401 - the card and Opus suite needs it
from meshpipeline.application import geometry_hold as gh
from meshpipeline.engineer import ws_registry as WR
from meshpipeline.engineer.ws_tools import study_lead as T

SID = "bbbb1111-2222-4333-8444-555566667777"


@pytest.mark.parametrize("t,refusal", [
    ({"words": "Study round 1 has finished. (Started by Hexera, not typed by the user.)"}, "not typed by the user"),
    ({"words": "check it again", "running": True}, "press Stop"),
    ({"words": "check it again"}, "set_route"),               # (it finished: nothing to run again)
])
def test_a_check_runs_again_only_on_the_user_s_words_and_only_when_it_did_not_finish(monkeypatch, t, refusal):
    monkeypatch.setattr(gh, "retry_step_now", lambda sid: None)
    s = SimpleNamespace(session_id=SID, role="lead", s={}, brief=None, t={**t, "context": {}})
    said = "has finished" if "finished" in t["words"] else "check it again"
    assert refusal in T.reopen_part_check(s, {"said": said, "why": "x"})["refused"]


def test_the_engineers_record_goes_on_as_the_new_job(tmp_path):
    from meshpipeline.engineer.session import EngineerSession
    s = EngineerSession(tmp_path, purpose="fea", routes={}, engineer=None, checker=None)
    s.s.update(controls=[{"id": "c1", "op": "size"}], messages=[{"role": "system", "content": "FEA"}],
               plan_to_build=True, card_plan="2 mm tets", delivered="b1", builds={"b1": {"ok": True}},
               chat=[{"role": "user", "text": "hello"}])
    s.save()
    same = EngineerSession(tmp_path, purpose="fea", routes={}, engineer=None, checker=None)
    assert same.s["controls"] and same.s["engine"] == "gmsh" and "changed_from" not in same.s
    new = EngineerSession(tmp_path, purpose="cfd", routes={}, engineer=None, checker=None)
    assert new.s["purpose"] == "cfd" and new.s["engine"] == "bodyfit" and new.s["changed_from"] == "FEA"
    assert new.s["controls"] == [] and new.s["messages"] == [] and not new.s["plan_to_build"]
    assert new.s["delivered"] is None and new.s["builds"] and new.s["chat"]          # kept to be read


def test_each_of_the_other_words_has_a_tool_that_carries_it_out(tmp_path):
    from meshpipeline.engineer import tools as TOOLS
    from meshpipeline.engineer.session import EngineerSession
    WR.load_all()
    lead = {t["function"]["name"] for t in WR.tools("lead")}
    engine = {t["function"]["name"] for t in TOOLS.EVERY}
    assert "reopen_part_check" in lead and "start_plan" not in lead         # (nothing Opus has starts a plan)
    assert {"set_unit", "look_y_plus", "set_layers", "set_flow"} <= engine
    prompt = WR.prompt_text("lead")
    for name in ("set_unit", "set_route", "set_stage_openings", "look_y_plus", "set_layers", "set_flow"):
        assert name in prompt, name
    # y+ with a named fluid and speed: the height set_layers takes; a fluid that is not air or water by its viscosity
    s = EngineerSession(tmp_path, purpose="cfd", routes={}, engineer=None, checker=None)
    s.t = {"looks": []}
    s._look_id = lambda *a, **k: "L1"
    ask = {"y_plus": 1, "speed_m_s": 3, "length_mm": 500}
    air, water = (s._t_look_y_plus({**ask, "fluid": f}, None)["first_layer_mm"] for f in ("air", "water"))
    oil = s._t_look_y_plus({**ask, "nu_m2_s": 1e-4}, None)["first_layer_mm"]
    assert 0 < water < air < oil
