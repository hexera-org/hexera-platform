# Responsibility: Clean-out decision 5 (20 Dec): the hex core's wrapped-attempt time is lifted by the minutes the
# engineer (Opus) states on the build - set_time_allowance - and never by a phrase list over the user's words. Checked
# before the plan step: the tool and its check, the command written over the plan, what the engineer is told first,
# and the plan the hex core makes from the run's state alone.
# Boundaries: pure functions and the planner on a staged triangle box; no mesher runs.
from __future__ import annotations

import numpy as np

from meshpipeline.engineer import controls as CTL
from meshpipeline.engineer import tools as TL
from meshpipeline.engineer.routes import hexcore as HC
from meshpipeline.engines.bodyfit import wrapped_run as WRP

SCENE = {"parts": [{"id": "P1"}], "faces": [{"id": "F1", "parts": ["P1"]}], "edges": []}
PLAN = {"wall_m": 0.006, "far_m": 0.2, "min_m": 1e-4, "layers": 5, "first_m": 1e-4, "layer_growth": 1.2,
        "estimated_cells": 1000, "wrap": {"allowed": True, "attempt_max_s": 3600, "attempt_lifted": ""}}
SAID = ["Hex core please, I don't mind waiting however long it takes"]


def test_the_engineer_has_a_time_allowance_tool_and_is_told_the_usual_minutes():
    names = [t["function"]["name"] for t in TL.ACT]
    assert "set_time_allowance" in names
    told = HC.mesher_defaults([0, 0, 0, 100, 50, 20])["wrapped_attempt_minutes"]
    import meshpipeline.settings.policy as polcfg
    assert told["value"] == round(polcfg.BODYFIT_WRAPPED_ATTEMPT_MAX_S / 60.0, 1)
    assert "set_time_allowance" in told["rule"]


def test_the_allowance_needs_minutes_and_a_source():
    chk = CTL.Checker(lambda r: r in ("F1", "P1"), 100.0, SAID, set(), {})
    bad, _w = chk.review({"op": "time_allowance", "minutes": 0, "sources": {}})
    assert bad and "minutes" in bad[0]
    unsourced, _w = chk.review({"op": "time_allowance", "minutes": 180, "sources": {}})
    assert unsourced and "source" in unsourced[0]
    ok, _w = chk.review({"op": "time_allowance", "minutes": 180,
                         "sources": {"minutes": {"from": "user", "quote": "however long it takes"}}})
    assert ok == []


def test_the_allowance_is_written_over_the_plan_with_its_row():
    applied: list = []
    plan = HC.plan_overrides(dict(PLAN), [{"id": "C1", "op": "time_allowance", "minutes": 180}], SCENE, applied)
    assert plan["wrap"]["attempt_max_s"] == 180 * 60
    assert plan["wrap"]["attempt_lifted"] == "the engineer's time allowance of 180 minutes"
    assert plan["wrap"]["allowed"] is True                       # the rest of the plan's wrap kept
    row = next(r for r in applied if r["id"] == "C1")
    assert row["done"] and "180 minutes (usually 60)" in row["note"]
    # ...and the wrapped run keeps to exactly those minutes, uncapped
    assert WRP.attempt_minutes(6 * 3600.0, plan["wrap"]) == (180.0, None)
    # with no allowance the setting's cap holds
    assert WRP.attempt_minutes(6 * 3600.0, PLAN["wrap"]) == (60.0, 60.0)


def test_the_planner_reads_no_words_for_the_time(tmp_path):
    # the run's state may still carry the user's words on an old record: the plan never reads them for the time
    from meshpipeline.engines.bodyfit.driver import plan_case
    s = 0.1
    v = np.array([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)], float) * s
    f = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6),
         (3, 0, 4), (3, 4, 7)]
    rows = ["solid b"]
    for a, b, c in f:
        rows.append("facet normal 0 0 0\nouter loop\n" + "\n".join(
            "vertex {:.6f} {:.6f} {:.6f}".format(*v[k]) for k in (a, b, c)) + "\nendloop\nendfacet")
    rows.append("endsolid b")
    (tmp_path / "input.stl").write_text("\n".join(rows) + "\n")
    state = {"intake_patches": [{"name": "body", "type": "wall"}, {"name": "farfield", "type": "farfield"}],
             "request_txt": SAID[0], "user_notes": SAID[0], "notes": SAID[0], "effective_mesh_fidelity": "fine"}
    plan = plan_case(tmp_path, state, wrap_reason="stl")
    assert plan is not None
    assert plan["wrap"]["attempt_lifted"] == "" and "budget_lifted" not in plan["wrap"]
    assert "planned_minutes" not in plan and "long_plan_words" not in plan
    assert plan["layers_typed"] is False
