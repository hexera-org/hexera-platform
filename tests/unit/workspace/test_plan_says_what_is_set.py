# Responsibility: Verify the plan's line on the card promises only what is set: a number no command sets sends the reply back once and is then left off, and what a mesher makes by itself round a body (the cells behind it and far out) is on the card and set from there.
# Boundaries: the form, the reply check, the commands and the planned wake; no model, no mesher.
from __future__ import annotations

from types import SimpleNamespace

import pytest
from tests.unit.workspace.test_every_command_on_the_card import FACTS

from meshpipeline.application import card_details as CD
from meshpipeline.application import card_form as CF
from meshpipeline.contracts.workspace import CardForm
from meshpipeline.engineer import settable as ST
from meshpipeline.engineer.ws_tools import card_saved
from meshpipeline.engines.wake_region import plan_wake

LAYERS = {"op": "layers", "where": ["all"], "count": 16, "first_mm": 0.02, "growth": 1.2}
FLOW = {"op": "flow", "direction": "-x"}
BOX = {"op": "domain", "unit": "lengths", "upstream": 8, "sides": 8}
WALL = {"op": "size", "where": ["all"], "size_mm": 1.5}
AROUND = [m for m in ST.MESHERS if m[1] == "external"]


def _form(controls, engine="bodyfit", flow="external", purpose="cfd"):
    return CF.plan_form({"engine": engine, "controls": controls}, purpose=purpose, facts=FACTS, flow=flow)


@pytest.mark.parametrize(("line", "controls", "more"), [
    # (a size that was in the line and in no command)
    ("Hexahedra, 1.5 mm wall cells, 16 layers from 0.02 mm growing 1.2, flow along -x.", [LAYERS, FLOW, BOX], ["1.5"]),
    ("Hexahedra, 1.5 mm wall cells, 16 layers from 0.02 mm growing 1.2, flow along -x.", [LAYERS, FLOW, BOX, WALL], []),
    ("16 layers from 20 um, 0.15 cm at the wall, 8 body lengths ahead, a 2D look.", [LAYERS, BOX, WALL], []),
    ("16 layers for y+ 45 at 30 m/s.", [LAYERS], ["45", "30"]),
    ("About 2 million cells.", [{"op": "count_target", "elements": 2_000_000}], []),
    ("About 2 million cells.", [WALL], ["2 million"]),
    ("0.4 mm cells behind the part.", [{**BOX, "wake_cell_mm": 0.4}], []),
    ("0.4 mm cells behind the part.", [BOX], ["0.4"]),
    ("Hexahedra and prism layers.", [], [])])
def test_a_number_in_the_line_is_on_the_card(line, controls, more):
    assert CF.numbers_not_set(line, _form(controls)) == more


def _session(plan, controls):
    return SimpleNamespace(s={"engine": "bodyfit", "controls": controls, "flow": "external"}, t={"reply_plan": plan}, purpose="cfd",
                           session_id="", scene=SimpleNamespace(facts=FACTS))


def test_opus_is_told_once_and_a_line_that_still_says_more_is_left_off():
    s = _session("1.5 mm wall cells.", [LAYERS])
    got = card_saved.plan_line_agrees(s, "Here is the plan.")
    assert "1.5" in got["refused"] and "tool" in got["refused"] and not s.t.get("plan_line_off")
    s.s["controls"] = [LAYERS, WALL]                        # (it set the size it meant)
    assert card_saved.plan_line_agrees(s, "Here is the plan.") is None and not s.t.get("plan_line_off")
    s.s["controls"] = [LAYERS]
    assert card_saved.plan_line_agrees(s, "Here is the plan.") is None and s.t["plan_line_off"]
    running = _session("1.5 mm wall cells.", [])
    running.t["running"] = True
    assert card_saved.plan_line_agrees(running, "x") is None


# ---------------------------------------------------------------------------- what the mesher makes by itself
def _air(form):
    return next((d for d in form["details"] if d["id"] == "domain"), None)


@pytest.mark.parametrize("mesher", ST.MESHERS, ids=lambda m: f"{m[0]}-{m[1] or 'fea'}")
def test_the_cells_behind_the_part_are_on_the_card_of_every_flow_around_it(mesher):
    engine, flow = mesher[0], mesher[1]
    form = _form([], engine, flow, "cfd" if flow else "fea")
    CardForm.model_validate(CF.page_form(form))
    line = _air(form)
    assert (line is not None) == (flow == "external")
    if line:
        assert line["says"] == "Automatic" and "domain.wake_cell_mm" in {r["key"] for r in line["items"][0]["rows"]}


@pytest.mark.parametrize("mesher", AROUND, ids=lambda m: m[0])
@pytest.mark.parametrize("had", [[], [BOX]], ids=["nothing-set", "a-box-set"])
def test_a_save_of_it_is_the_command_the_run_gets_and_automatic_takes_it_away(mesher, had):
    form = _form([dict(c) for c in had], mesher[0])
    row = next(r for r in _air(form)["items"][0]["rows"] if r["key"] == "domain.wake_cell_mm")
    op = {"op": "set_detail", "id": row["id"], "value": 0.6}
    said = CF._set_detail(form, op)
    assert "automatic" in said and "0.6" in said
    controls = [{"id": f"C{n}", **c} for n, c in enumerate(had)]
    gone, come = CD.change(controls, op, {"from": "card", "change": "S1"})
    assert gone == controls and [c["wake_cell_mm"] for c in come] == [0.6] and come[0]["sources"]["wake_cell_mm"]["from"] == "card"
    assert all(come[0].get(k) == v for c in had for k, v in c.items()), "a side of the box went"
    back = {**op, "of": {k: v for k, v in come[0].items() if k != "sources"}, "value": ""}
    gone, left = CD.change(come, back, {})
    assert gone == come and left == ([] if not had else [had[0]])


def _wake(knobs, budget=8e6):
    return plan_wake(body_min=[0, 0, 0], body_max=[1, 0.4, 0.3], domain_min=[-10, -10, -10], domain_max=[21, 10, 10],
                     flow_axis="+x", base_cell=0.2, surface_level=5, budget_cells=budget, knobs=knobs)


@pytest.mark.parametrize("cell", [0.02, 0.006, 0.05])
@pytest.mark.parametrize("budget", [8e6, 1e4])
def test_the_wake_is_built_at_the_cell_that_was_set_whatever_it_costs(cell, budget):
    got = _wake({"cell_m": cell}, budget)
    assert cell / 2 < got.tiers[0].cell_m <= cell and got.changes == [] and got.record()["requested"]["cell_m"] == cell
    assert (got.raised > 0) == (got.cells > got.allowance)


def test_a_wake_as_coarse_as_the_air_is_no_wake():
    assert not _wake({"cell_m": 0.5}).active and _wake(None).active


def test_a_number_that_is_no_setting_never_sends_the_plan_back(monkeypatch):
    from meshpipeline.engineer.ws_tools import plan_check as PC
    # (an assumed speed and y+, a stack's height, a wall as measured)
    s = _session("16 layers from 0.02 mm, 1.75 mm in all, y+ 45 at 30 m/s, round the 6.4 mm wall.", [LAYERS])
    assert "6.4" in card_saved.plan_line_agrees(s, "Here is the plan.")["refused"]
    s.t = {"reply_plan": s.t["reply_plan"]}
    s.s["looks"] = {"L1": {"tool": "look_y_plus", "args": {"y_plus": 45, "speed_m_s": 30, "length_mm": 600.0}}}
    s.scene = SimpleNamespace(facts={**FACTS, "walls": {"thinnest_mm": 6.4}})
    monkeypatch.setattr(PC, "facts_now", lambda _s: "16 layers: 1.75 mm in all")
    assert card_saved.plan_line_agrees(s, "Here is the plan.") is None and not s.t.get("plan_line_off")
    s.t, s.live = {"reply_plan": "A shell of the 2.3 mm wall."}, [{"role": "tool", "name": "look_parts", "content": '{"wall_mm": 2.3}'}]
    assert card_saved.plan_line_agrees(s, "Here is the plan.") is None
    s.live[0]["name"] = "look_engines"                      # (a size a tool offers is not one the part has)
    assert "2.3" in card_saved.plan_line_agrees(s, "Here is the plan.")["refused"]
    s.t = {"reply_plan": "First layer 0.44 mm."}            # (said as something the mesh has, and nothing has it)
    assert "0.44" in card_saved.plan_line_agrees(s, "Here is the plan.")["refused"]
