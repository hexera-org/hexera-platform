# Responsibility: Verify CHAT-llm13's plan facts on a model of bricks (dev, 11 Dec, ae02afd5: "FEA, static stress, hex
# mesh, 4 mm on the whole part" answered "Say go ... the quadratic tetrahedral mesh ... 10-node (quadratic) tetrahedra"
# beside a card saying "Engine: hex mesh (bricks where the part sweeps)"): through the real plan-step writer, the plan
# the model reads names the card's engine and elements and the size typed for the whole mesh, and the tetrahedral
# costing is there only under a label saying it is not this plan; the plan lead and the intake loop are told the same.
# A single-body hex solid (the dev case) is an FEA solid, Opus's part: this writer never answers it now. The same story
# is told here on the kept route that still makes bricks - a shell + solid model whose solid body is hex (re-audit 8
# tests ROUTE 7): a real upload, Opus's set_route with opus_meshes false and the stage's settled shell + solid
# (kept_part), checked kept by the one ownership check.
# Boundaries: the model spec, the checklist's view and the stores stubbed; the card's own rows are intake_brief's tests.
from __future__ import annotations

import asyncio
import json

import pytest
from tests.unit.agents.intake import kept_part as KP

from meshpipeline.agents.intake import plan_reply as PR
from meshpipeline.agents.intake import reply_writer as RW
from meshpipeline.application import model_spec as SPEC

TET = "10-node (quadratic) tetrahedra"
# the checklist's view as the plan step holds it: the costing with the typed 4 mm (tetrahedra), and the notes' ask
VIEW = {"status": "done", "rows": [],
        "cost": {"after": {"elements": 18414, "plan": {"base_mm": 4.0, "element": TET, "finest_mm": 1.2,
                                                       "finest_where": "the holes", "from_you": ["sizes"]}}},
        "asks": [{"what": "global element size 4 mm", "quote": "4 mm on the whole part", "how": "set",
                  "field": "global", "mm": 4.0}]}
WORDS = "FEA, static stress, the plate as a shell and the bracket as a hex mesh, 4 mm on the whole part"
#: the user's model: the plate a shell, the bracket a hex solid (model_spec.plan_kinds)
KINDS = ["shell", "solid_hex"]
#: the card's engine for that model
ENGINE = SPEC.plan_engine_words(KINDS)
EACH = [{"part": "plate", "meshed_as": "a shell (mid-surface, plate elements)"},
        {"part": "l_bracket", "meshed_as": "a solid, hex asked"}]


def _kept(sid="s-hex", messages=()):
    """The kept part: its upload, Opus's set_route with opus_meshes false on the first message, and the stage's settled
    shell + solid (KP.settle_a_shell in `stores`); the real check says it is not Opus's."""
    session = KP.session(sid=sid, messages=KP.opus_off([{"role": "user", "content": WORDS}, *messages]))
    KP.assert_kept(session)
    return session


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
    monkeypatch.setattr(RW, "parts_as_set", lambda _sid: {"each_part": list(EACH)})
    monkeypatch.setattr(RW, "part_names", lambda _sid: {})
    monkeypatch.setattr(RW, "_has_pictures", lambda _sid: False)
    monkeypatch.setattr(PT, "fixed_reply", lambda _n, _v: "")
    monkeypatch.setattr(RW, "card_view", lambda _s: {"status": "ready", "rows": []})
    monkeypatch.setattr(SPEC, "plan_kinds", lambda _s: list(KINDS))
    monkeypatch.setattr(SPEC, "plan_sizes", lambda _s: {})


def _note(sent) -> dict:
    return json.loads(sent[0][-1]["content"].split("\n", 1)[1])


def test_the_plan_step_writer_reads_the_bricks_the_card_shows_never_the_tetrahedra_as_the_plan(stores):
    sent = []

    async def ask(messages, *, job_id="", user_id=""):
        sent.append(messages)
        return "ok"
    session = _kept()
    asyncio.run(PR.say(session, words="what will the mesh be?", did=[RW.item("what will the mesh be?", RW.NOTHING)],
                       plain="x", owner_id="u", where="plan_question", view=VIEW, ask_fn=ask))
    note = _note(sent)
    plan = note["plan"]
    assert ENGINE == "shell and hex mesh"
    assert plan["engine"] == ENGINE and plan["element"] == SPEC.PLAN_HEX_ELEMENTS
    assert plan["size_mm"] == 4.0
    apart = plan["tetrahedral_costing_not_this_plan"]
    assert apart["element"] == TET and apart["elements"] == 18414 and "NOT this plan" in apart["what_this_is"]
    outside = json.dumps({k: v for k, v in plan.items() if k != "tetrahedral_costing_not_this_plan"})
    assert "tetrahedra where it does not" in outside and TET not in outside and "18414" not in outside
    # one story: a part's "hex asked" row stands beside a plan of bricks (it was put back to the plan's tetrahedra)
    told = RW.one_story({"part": {"each_part": {"each_part": list(EACH), "joins": ["x"]}}, "plan": plan})
    assert told["part"]["each_part"]["each_part"] == EACH


def test_the_plan_lead_and_the_intake_loop_are_told_the_same_engine(stores, monkeypatch):
    sent = []

    async def ask(messages, *, job_id="", user_id=""):
        sent.append(messages)
        return "Bricks at about 4 mm where the bracket sweeps."
    monkeypatch.setattr("meshpipeline.application.part_matches.view", lambda _s, **k: VIEW)
    session = _kept()
    said = asyncio.run(RW.plan_lead(session.messages, session_id=session.id, user_id="u", ask_fn=ask))
    assert said.startswith("Bricks")
    plan = _note(sent)["plan"]
    assert plan["engine"] == ENGINE and plan["size_mm"] == 4.0
    assert plan["tetrahedral_costing_not_this_plan"]["element"] == TET
    block = RW.model_engine_block(RW.model_plan(session, VIEW))
    assert ENGINE in block and '"size_mm": 4.0' in block and "not this plan" in block


def test_a_tetrahedral_model_keeps_its_plan_as_it_was_and_no_typed_size_is_worked_out_at_the_run():
    plan = {"size_mm": 5.0, "element": TET, "elements": 9000, "planned": "x"}
    assert RW.with_model_engine(plan, {}) == plan
    assert RW.with_model_engine(plan, {"kinds": ["solid"]}) == plan
    bare = RW.with_model_engine({"coarsest_mm": 6.1, "elements": 9100, "element": TET}, {"kinds": ["solid_hex"]})
    assert bare["size"] == RW.BRICK_SIZE_LATER and "size_mm" not in bare
    assert bare["tetrahedral_costing_not_this_plan"]["coarsest_mm"] == 6.1
    own = RW.with_model_engine({"size_mm": 4.0, "element": TET}, {"kinds": ["solid_hex"], "sizes": {"Part_1": 3.0}})
    assert own["size_mm"] == 3.0
    mix = RW.with_model_engine({"last_worked_out_plan": {"size_mm": 4.0, "element": TET, "elements": 9}},
                               {"kinds": ["shell", "solid"]})
    assert mix["engine"] == "shell and solid mesh" and "plate elements" in mix["element"]
    assert mix["last_worked_out_plan"]["tetrahedral_costing_not_this_plan"]["elements"] == 9
