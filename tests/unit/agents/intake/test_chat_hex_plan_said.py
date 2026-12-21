# Responsibility: Verify CHAT-F5 (dev, 11 Dec, session e1289dce, l_bracket, "FEA, static stress, hex mesh, 4 mm on the
# whole part"): the card said "Engine: hex mesh (bricks where the part sweeps)" and "Base size 4 mm: from you", and the
# chat's "what will the mesh be?" said "Second-order 10-node tetrahedral elements". Three ways the tetrahedra reached
# the model: the part check's own "a solid (tetrahedra)" for an FEA part, the notes' "Not applied: hex mesh" (no setting
# of the notes' reading matches it - the user's model does), and the turn before the first reading of the words is held
# (plan_kinds empty: the stage's tetrahedral plan said as the plan). Through the real plan-step writer.
# The dev part was one hex solid - an FEA solid, Opus's part, which this writer no longer answers; so the part check's
# own "a solid (tetrahedra)" (part_check_of on an FEA record with no shell line) is not pinned here any more. The
# same story is told on the kept route that still makes bricks (re-audit 8 tests ROUTE 7): a shell + solid model whose
# bracket is hex, on a real upload with Opus's set_route opus_meshes false and the stage's settled shell + solid
# (kept_part), checked kept by the one ownership check.
# Boundaries: the model spec, the card read, the checklist's view and the stores stubbed; nothing calls a model.
from __future__ import annotations

import asyncio
import json

import pytest
from tests.unit.agents.intake import kept_part as KP

from meshpipeline.agents.intake import plan_reply as PR
from meshpipeline.agents.intake import reply_writer as RW
from meshpipeline.application import card_read
from meshpipeline.application import model_spec as SPEC
from meshpipeline.application import shell_check as SC

TET = "10-node (quadratic) tetrahedra"
WORDS = "FEA, static stress, the plate as a shell and the bracket as a hex mesh, 4 mm on the whole part"
KINDS = ["shell", "solid_hex"]
ENGINE = SPEC.plan_engine_words(KINDS)
EACH = {"each_part": [{"part": "plate", "meshed_as": RW._TREATMENT_WORDS["shell"]},
                      {"part": "l_bracket", "meshed_as": RW._TREATMENT_WORDS["solid_hex"]}]}
# the stage's record of the confirmed part check for the kept shell + solid model (the per-part mix declaration)
CHECK = ("GEOMETRY CHECK (confirmed by the user): a solid part for structural analysis (FEA) (bracket on plate), "
         "input_kind solid-body: the part itself is meshed, with no fluid around it. 2 bodies. Parts connected: bonded. "
         "Clean check: The geometry is clean. Part size: 120 x 50 x 60 mm. "
         + SC.mix_declaration_words("Shell: plate; solid: l_bracket"))
# the checklist's view as dev held it: the costing with the typed 4 mm, and "hex mesh" matched to no setting of its own
VIEW = {"status": "done", "rows": [],
        "cost": {"after": {"elements": 18414, "plan": {"base_mm": 4.0, "element": TET, "from_you": ["sizes"],
                                                       "not_applied": ["hex mesh"]}}},
        "asks": [{"what": "global element size 4 mm", "quote": "4 mm on the whole part", "how": "set",
                  "field": "global", "mm": 4.0},
                 {"what": "hex mesh", "quote": "hex mesh", "how": "no_setting",
                  "why": "no mesh setting matches it, so the mesh is built without it"}]}


@pytest.fixture
def stores(monkeypatch):
    from meshpipeline.agents.intake import plan_talk as PT
    from meshpipeline.application import fea_check
    monkeypatch.setattr(RW, "part_facts", lambda _sid: {"body_count": 1})
    monkeypatch.setattr(fea_check, "planned_sizes", lambda _sid, facts=None: {
        "coarsest_mm": 6.1, "elements": 9100, "element_order": 2})
    monkeypatch.setattr(PR, "cost_state", lambda _s, _v: PR.COST_CURRENT)
    monkeypatch.setattr(RW, "reader_question", lambda _sid: "")
    KP.settle_a_shell(monkeypatch, "mixed")
    monkeypatch.setattr(RW, "parts_as_set", lambda _sid: None)       # no per-part rows unless a test sets them
    monkeypatch.setattr(RW, "part_names", lambda _sid: {})
    monkeypatch.setattr(RW, "_has_pictures", lambda _sid: False)
    monkeypatch.setattr(PT, "fixed_reply", lambda _n, _v: "")
    monkeypatch.setattr(RW, "card_view", lambda _s: {"status": "ready", "rows": []})
    monkeypatch.setattr(SPEC, "plan_sizes", lambda _s: {})


def _session():
    """The kept part (see the header); the real check says it is not Opus's."""
    session = KP.session(sid="s-f5", messages=[*KP.opus_off([{"role": "user", "content": WORDS}]),
                                               {"role": "assistant", "content": CHECK},
                                               {"role": "user", "content": "what will the mesh be?"}])
    KP.assert_kept(session)
    return session


def _note(session) -> dict:
    sent = []

    async def ask(messages, *, job_id="", user_id=""):
        sent.append(messages)
        return "ok"
    asyncio.run(PR.say(session, words="what will the mesh be?", did=[RW.item("what will the mesh be?", RW.NOTHING)],
                       plain="x", owner_id="u", where="plan_question", view=VIEW, ask_fn=ask))
    return json.loads(sent[0][-1]["content"].split("\n", 1)[1])


def test_a_hex_model_is_told_as_bricks_with_hex_mesh_applied_and_no_tetrahedra_beside_it(stores, monkeypatch):
    monkeypatch.setattr(SPEC, "plan_kinds", lambda _s: list(KINDS))
    monkeypatch.setattr(RW, "parts_as_set", lambda _sid: EACH)
    note = _note(_session())
    plan = note["plan"]
    assert plan["engine"] == ENGINE and plan["element"] == SPEC.PLAN_HEX_ELEMENTS
    assert plan["size_mm"] == 4.0
    # "hex mesh" is applied - by the user's model - never "not matched by any setting"
    assert "not_matched_by_any_setting" not in plan
    assert plan["applied_by_your_model"]["quotes"] == ["hex mesh"] and "ARE applied" in plan[
        "applied_by_your_model"]["what_this_is"]
    # the part check says each part as the user set it - the bracket hex - and no "(tetrahedra)" beside the bricks
    assert note["part"]["part_check"]["meshed_as"] == "each part as the user set it (each_part)"
    assert note["part"]["each_part"]["each_part"] == EACH["each_part"]
    outside = json.dumps({k: v for k, v in note.items() if k != "plan"})
    assert "(tetrahedra)" not in outside
    assert TET not in json.dumps({k: v for k, v in plan.items() if k != "tetrahedral_costing_not_this_plan"})


def test_before_the_first_reading_is_held_no_element_is_said_as_the_plan(stores, monkeypatch):
    monkeypatch.setattr(SPEC, "plan_kinds", lambda _s: [])
    monkeypatch.setattr(card_read, "first_read_pending", lambda _s: True)
    note = _note(_session())
    plan = note["plan"]
    assert plan["engine_and_elements"] == RW.ENGINE_BEING_READ
    assert "element" not in plan and "elements" not in plan
    assert plan["tetrahedral_costing_not_this_plan"]["element"] == TET
    assert "(tetrahedra)" not in json.dumps({k: v for k, v in note.items() if k != "plan"})
    assert "being read" in RW.model_engine_block({"reading": True})


def test_a_tetrahedral_part_keeps_its_words(stores, monkeypatch):
    monkeypatch.setattr(SPEC, "plan_kinds", lambda _s: [])
    monkeypatch.setattr(card_read, "first_read_pending", lambda _s: False)
    assert RW.model_plan(_session(), VIEW) == {}
    told = RW.one_story({"part": {"part_check": {"meshed_as": "a solid (tetrahedra)"}},
                         "plan": {"element": TET, "planned": "x"}})
    assert told["part"]["part_check"]["meshed_as"] == "a solid (tetrahedra)"
    plan = {"size_mm": 5.0, "element": TET, "not_matched_by_any_setting": ["hex mesh"], "planned": "x"}
    assert RW.with_model_engine(plan, {}) == plan
    # a shell-and-solid model takes the shell words, leaves another unmatched quote standing
    mix = RW.with_model_engine({"element": TET, "not_matched_by_any_setting": ["mid-surface shell", "curvy"]},
                               {"kinds": ["shell", "solid"]})
    assert mix["applied_by_your_model"]["quotes"] == ["mid-surface shell"]
    assert mix["not_matched_by_any_setting"] == ["curvy"]
