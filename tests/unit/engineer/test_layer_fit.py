# Responsibility: Before a hex core build is spent the layers asked are weighed against the wall cell: a step at the layer top or a first layer taller than the cell outside is sent to Opus with its numbers and what closes it, once planned; the plan made for that question is the one the build uses; building with even_so goes ahead and is on record.
# Boundaries: arithmetic on plans, a route whose child program is replaced (no mesher), and one recorded-reply session on a synthetic part.
# Collaborates with: meshpipeline.engineer.routes.layer_fit, meshpipeline.engineer.routes.hexcore, meshpipeline.engineer.session, tests/unit/engineer/recorded.py.
from __future__ import annotations

import asyncio
import json

import pytest
from tests.unit.engineer.recorded import Recorded, reply

from meshpipeline.engineer.routes import hexcore as HX
from meshpipeline.engineer.routes import layer_fit as LF
from meshpipeline.engineer.routes.base import BuildResult


def _plan(first_mm, n=5, g=1.2, wall_mm=6.25, **more):
    return {"wall_m": wall_mm / 1e3, "layers": n, "layer_growth": g, "first_m": first_mm / 1e3, **more}


def test_a_stack_that_meets_its_wall_cell_is_not_asked_about():
    rows = LF.of(_plan(1.2))
    assert [r["on"] for r in rows] == ["the whole wall"] and "says" not in rows[0] and LF.ask(rows) == ""
    assert LF.of({**_plan(1.2), "layers": 0}) == [] and LF.of({}) == []


def test_a_thin_stack_under_large_wall_cells_is_asked_with_every_way_out_right():
    plan = _plan(0.029)
    row = LF.of(plan)[0]
    assert row["step"] > 50 and row["first_layer_mm"] == 0.029
    said = LF.ask([row])
    assert said.startswith(LF.ASK) and "even_so" in said
    more, faster = row["choose"][:2]
    # each way said does close it: the plan with that change is not asked about again
    n = int(more.split(" layers")[0])
    g = float(faster.split("growing ")[1])
    assert "says" not in LF.of({**plan, "layers": n})[0] and "says" not in LF.of({**plan, "layer_growth": g + 0.01})[0]
    wall = float(row["choose"][2].split("cells of ")[1].split(" mm")[0])
    first = float(row["choose"][3].split("layer of ")[1].split(" mm")[0])
    assert "says" not in LF.of({**plan, "wall_m": wall * 0.99e-3})[0] and "says" not in LF.of(_plan(first * 1.01))[0]


def test_a_first_layer_taller_than_the_cell_outside_is_asked_too_and_a_tall_last_one_only_said():
    tall = LF.of(_plan(12.0))[0]
    assert "times as tall" in tall["says"] and "lower y+" in tall["choose"][0]
    last = LF.of(_plan(1.2, n=9))[0]                         # (the last 5.2 mm over a 4.7 mm cell)
    assert "says" not in last and "grow more slowly" in last["note"]


def test_each_group_of_faces_is_weighed_by_its_own_stack():
    rows = LF.of({**_plan(1.2), "layers_rest": 5, "layer_groups": [{"faces": ["F1", "F2"], "count": 3, "first_m": 2e-5, "growth": 1.2}]})
    assert [bool(r.get("says")) for r in rows] == [True, False] and rows[0]["on"] == "F1, F2"


def _route(tmp_path, monkeypatch, fit):
    ran = []

    def child(_module, args, *, log, watch, **_kw):
        ran.append(args[0])
        if args[0] == "plan":
            (watch / "result.json").write_text(json.dumps({"planned": True, "layer_fit": fit, "applied": [], "notes": []}))
        return 0, 0.0, ""
    monkeypatch.setattr(HX, "run_child", child)
    g = HX.HexCore(str(tmp_path / "a.step"), state={})
    g.spots = False
    return g, ran


def test_the_plan_is_made_once_for_the_question_and_the_build(tmp_path, monkeypatch):
    g, ran = _route(tmp_path, monkeypatch, LF.of(_plan(0.029)))
    ask = g.before(tmp_path, "b1", [{"id": "C1", "op": "layers"}])
    assert ask.startswith(LF.ASK) and g.before(tmp_path, "b1", [{"id": "C1", "op": "layers"}]) == ask
    assert ran == ["plan"]
    g.build(tmp_path, "b1", [{"id": "C1", "op": "layers"}])
    assert ran.count("plan") == 1
    # other commands are another plan
    g.before(tmp_path, "b2", [{"id": "C1", "op": "layers"}])
    g.build(tmp_path, "b2", [{"id": "C1", "op": "layers", "count": 9}])
    assert ran.count("plan") == 3
    # a rework goes on from a stack that stands: nothing is planned for it
    assert g.before(tmp_path, "b3", [{"id": "C1", "op": "rework"}]) == "" and ran.count("plan") == 3


def test_a_plan_that_fails_is_the_builds_own_to_say(tmp_path, monkeypatch):
    g, _ran = _route(tmp_path, monkeypatch, [])
    monkeypatch.setattr(HX, "run_child", lambda *_a, **_k: (1, 0.0, "boom"))
    assert g.before(tmp_path, "b1", []) == ""


@pytest.mark.skipif(not __import__("importlib").util.find_spec("gmsh"), reason="gmsh")
def test_opus_is_asked_before_the_build_and_even_so_goes_ahead_on_record(tmp_path):
    from tests.unit.engineer import synthetic_parts as SP
    from tests.unit.engineer.recorded import checker_passes, decide, derived, session
    cad = SP.two_blocks(tmp_path)
    line = {"id": "A1", "says": "blocks about 6 mm", "kind": "asked", "measure": {"what": "element_size", "where": ["all"]},
            "target": 6.0, "tolerance_pct": 10}
    size = ("set_size", {"where": ["all"], "size_mm": 6.0, "sources": {"size_mm": derived("asked 6 mm")}})
    plan = ("state_plan", {"message": "Blocks at about 6 mm.", "acceptance": [line]})
    eng = Recorded([reply(size, plan, ("build", {})), reply(("build", {"even_so": "the user asked for this y+"}))],
                   when_empty=reply(decide("deliver", "it stopped"), ("report", {"message": "It stopped."})))
    s = session(tmp_path, cad, eng, checker_passes())
    route = s.routes["gmsh"]
    asked, built = [], []

    def before(_run, build_id, _controls, **_kw):
        asked.append(build_id)
        return LF.ask(LF.of(_plan(0.029)))

    def build(_run, build_id, _controls, **_kw):
        built.append((build_id, len(asked)))
        return BuildResult(build_id=build_id, ok=False, seconds=0.0, error="stopped here")
    route.before, route.build = before, build
    asyncio.run(s.turn("mesh it with 6 mm elements"))
    assert asked[:2] == ["b1", "b1"] and built[0] == ("b1", 2)            # not built on the first call
    assert {"tool": "build", "warned": "layers_and_wall_size", "why": "the user asked for this y+"} in s.t["even_so"]
