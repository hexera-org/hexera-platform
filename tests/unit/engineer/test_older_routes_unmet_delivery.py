# Responsibility: Verify wave 7 end_to_end R1: a line Opus's own checker failed on the mesh Opus delivered anyway (an ask
# the user typed, a broken thing it named; never a target Opus set itself: test_own_targets) reaches the delivery's record (engines/fea_engineer
# delivery_floor -> floor["unmet"], read back by unmet_said) and the run's status reads concerns ("asks_not_met" /
# "delivered_with_concerns", final_result.review_outcome_of), never "passed"; the result panel's check is a note.
# Boundaries: a real gmsh build on a synthetic part with recorded model replies; the terminal rules are the real ones; no
# database. (Delivery stage only: there is no pre-plan-step stage for a delivered mesh.)
# Collaborates with: engineer/session.py (unmet_of), engines/fea_engineer.py, application/final_result.py.
from __future__ import annotations

import asyncio
import json

import pytest
from tests.unit.engineer.recorded import Recorded, decide, derived, reply

from meshpipeline.application import final_result as F
from meshpipeline.engines import fea_engineer as FE

gmsh_needed = pytest.mark.skipif(not __import__("importlib").util.find_spec("gmsh"), reason="gmsh")

ASK = {"id": "A1", "says": "blocks about 2.2 mm", "kind": "asked", "measure": {"what": "element_size", "where": ["all"]},
       "target": 2.2, "tolerance_pct": 3}
Q1 = {"id": "Q1", "says": "no inverted elements", "kind": "quality", "measure": {"what": "inverted"}, "at_most": 0}


def _status(ws, **extra) -> tuple[str | None, list[str]]:
    """The run's review outcome and listed concerns, worked out by the real terminal rules from the delivery's files."""
    state = {"openfoam_workspace": str(ws), "executor_success": True, "executor_failed_gate": "",
             "reviewer_verdict": "PASS", "engine": "gmsh", "purpose": "fea", "run_owner": "opus", **extra}
    outcome = F.RunOutcome.from_graph_state(state)
    caveat = F.measured_verdict_caveat(outcome)
    assert caveat is not None
    fr = {"status": F.TerminalStatus.succeeded.value, "reviewer_verdict": "PASS", "requirement_caveats": [caveat]}
    return F.review_outcome_of(fr), F.review_concerns_of(fr)


def _delivered(tmp_path, floor: dict):
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    (ws / "quality.json").write_text(json.dumps({"fea": {"made_by": "engineer", "floor": floor}}))
    return ws


@gmsh_needed
def test_an_ask_opus_s_checker_failed_and_opus_delivered_anyway_reads_concerns_never_passed(tmp_path):
    from tests.unit.engineer import synthetic_parts as SP
    from tests.unit.engineer.recorded import checker_always_fails, session

    eng = Recorded([reply(("set_size", {"where": ["all"], "size_mm": 6.0, "sources": {"size_mm": derived("6 mm")}}),
                          ("state_plan", {"message": "Blocks at about 2.2 mm.", "acceptance": [ASK, Q1]}),
                          ("build", {})),
                    reply(("look_views", {"build": "b1", "show": ["iso"]}), decide()),
                    reply(("report", {"message": "Delivered: the size is not met, 6 mm against 2.2 mm asked."}))],
                   when_empty=reply(("report", {"message": "Delivered."})))
    s = session(tmp_path, SP.two_blocks(tmp_path), eng, checker_always_fails(), rebuilds=0)
    out = asyncio.run(s.turn("blocks about 2.2 mm"))
    assert out.delivered == "b1" and s.t["unmet"]          # Opus delivered with its checker's lines failed

    floor = FE.delivery_floor(s, out.delivered, "report")
    assert floor["reviewed"] is True
    assert floor["unmet"]["asks"] == {"total": 1, "missed": 1}
    assert any("blocks about 2.2 mm" in x for x in floor["unmet"]["lines"])

    ws = _delivered(tmp_path, floor)
    status, concerns = _status(ws)
    assert status == "asks_not_met"
    assert any("blocks about 2.2 mm" in c for c in concerns)
    check = FE.engineer_results(ws)["check"]
    assert check["outcome"] == "note" and "blocks about 2.2 mm" in check["words"]


def test_something_the_review_found_broken_reads_delivered_with_concerns(tmp_path):
    ws = _delivered(tmp_path, {"reviewed": True, "met": True, "misses": [],
                               "unmet": {"asks": {"total": 0, "missed": 0},
                                         "lines": ["Found broken: no layers on the inside of the bend (12 %)"]}})
    status, concerns = _status(ws)
    assert status == "delivered_with_concerns"
    assert "Found broken: no layers on the inside of the bend (12 %)" in concerns


def test_a_reviewed_delivery_with_nothing_open_still_passes(tmp_path):
    ws = _delivered(tmp_path, {"reviewed": True, "met": True, "misses": []})
    assert FE.unmet_said(ws) == {}
    status, _ = _status(ws)
    assert status == "passed"


def test_a_run_with_no_workspace_reads_no_unmet_record():
    assert F.RunOutcome.from_graph_state({"executor_success": True}).opus_unmet == {}
