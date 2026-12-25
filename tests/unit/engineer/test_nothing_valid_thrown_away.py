# Tests for a flow mesh as asked with two steep cells left in it; every fix had cured its place, a count called them no gain,
# the finished mesh was refused, and "The mesh is done" stood over "did not complete successfully".
from __future__ import annotations

import asyncio
import json

import numpy as np

from meshpipeline.engineer import session as S
from meshpipeline.engines import cfd_engineer as CE


def test_how_far_past_a_most_is_read_from_what_is_over_it():
    def miss(deg):
        return S._check_miss(CE.final_check({}, {"quality": {"mesh_ok": True, "max_non_ortho": deg}}))
    assert miss(69.9) == 0 and 0 < miss(71.0) == miss(84.9) < miss(86.4) < miss(88.1)


def test_another_fix_is_let_through_after_any_number_and_the_mesh_goes_out(tmp_path):
    s = S.EngineerSession(tmp_path / "run", purpose="cfd", routes={}, engineer=None, checker=None, final_check=CE.final_check)
    row = CE.final_check({}, {"quality": {"mesh_ok": True, "max_non_ortho": 86.4}})[0]
    fixes = [{"id": f"C{k}", "op": "rework", "base": f"b{k}", "tool": "improve_quality"} for k in (1, 2, 3)]
    s.s["builds"] = {f"b{k}": {"ok": True, "engine": "bodyfit", "controls": fixes[:k - 1], "final_check": [row], "elements": 900_000,
                               "numbers": {}, "mesh_path": "m"} for k in (1, 2, 3)}
    s.s["controls"] = fixes
    s.t = {"mode": "build", "builds": ["b1", "b2", "b3"], "best": "b3", "rebuilds": 2, "sendbacks": 0, "decisions": [], "lines": [],
           "looked": ["b1", "b2", "b3"], "started": s.clock(), "phase": "working",
           "checks": [{"build": "b3", "by": "checker", "verdicts": {}, "measured": {}, "notes": {}, "broken": [], "summary": ""}]}
    # the fourth fix, ready when a run was once ended, is let through
    got = asyncio.run(s._t_decide({"action": "rebuild", "why": "one more place", "status": "One more small place"}, S.TurnOutcome()))
    assert got["ok"] is True
    # nothing new helps: told once what is left, then believed, and the mesh goes out with its places first
    first = asyncio.run(s._t_decide({"action": "deliver", "why": "x"}, S.TurnOutcome()))
    assert "A place cured is a gain" in first["weigh"][0] and "86.4" in first["weigh"][0] and first["next"].startswith("decide again")
    last = asyncio.run(s._t_decide({"action": "deliver", "why": "x"}, S.TurnOutcome()))
    assert s.t["phase"] == "must_report" and "come first" in last["next"] and "refused" not in last


def test_a_mesh_nobody_could_measure_can_go_out_until_one_is_measured(tmp_path):
    """Its measuring ended the program twice: it is the only mesh there is, and "no mesh could be built" was said of it."""
    s = S.EngineerSession(tmp_path / "run", purpose="cfd", routes={}, engineer=None, checker=None, final_check=CE.final_check)
    s.s["builds"] = {"b1": {"ok": True, "engine": "bodyfit", "mesh_path": "m", "numbers": {}, "no_numbers": True,
                            "final_check": [{"what": S.NOT_JUDGED_CHECK, "measured": "nothing", "not_judged": True}]}}
    s.t = {"mode": "build", "builds": ["b1"], "best": "b1", "best_scores": {}, "rebuilds": 0, "sendbacks": 0, "decisions": [], "lines": [],
           "started": s.clock(), "phase": "working", "checks": [{"build": "b1", "by": "checker", "verdicts": {}, "measured": {}, "notes": {},
                                                                 "broken": [], "summary": ""}]}
    # it cannot be drawn either: asked for, that is said, and it no longer holds the mesh back
    assert "nobody could look at it" in s._t_look_views({}, S.TurnOutcome())["refused"]
    first = asyncio.run(s._t_decide({"action": "deliver", "why": "x"}, S.TurnOutcome()))
    assert S.NOT_JUDGED_CHECK in first["weigh"][0]
    asyncio.run(s._t_decide({"action": "deliver", "why": "x"}, S.TurnOutcome()))
    assert s.t["phase"] == "must_report" and s.t["decided"] == "b1"
    # one that was measured takes its place, whatever its numbers are
    assert s._keep_or_undo("b2", {"health": {"past_70": 9.0}}, {"product_check": 0.5}, {}) and s.t["best"] == "b2"


def _with_steep_faces(tmp_path, tried=()):
    """A flow mesh whose every line passed its review, with 49 faces past 70 degrees in two places, on a route that can change
    it in place."""
    from types import SimpleNamespace
    s = S.EngineerSession(tmp_path / "run", purpose="cfd", routes={}, engineer=None, checker=None, final_check=CE.final_check)
    s._route = lambda: SimpleNamespace(in_place=lambda _run, _bid: {"kind": "flow"})
    built = s.dir / "builds" / "b1"
    built.mkdir(parents=True)
    bad = {"cfd": True, "bad_cells": 5, "over_70_deg": 5, "worst": [{"at_mm": [0.0, 0.0, 0.0], "size_mm": 1.0, "touches": ["F4"]}]}
    (built / "mesh_facts.json").write_text(json.dumps({"bad_elements": bad}))
    at = np.array([[0, 0, 0], [1, 0, 0], [2, 0, 0], [90, 0, 0], [91, 0, 0]], float)
    np.savez(built / "mesh_facts.npz", BC=at, BH=np.ones(5), BQ_non_ortho_deg=np.full(5, 78.0))
    final = CE.final_check({}, {"quality": {"mesh_ok": True, "max_non_ortho": 78.0, "past_limit_faces": 49}, "bad_elements": bad})
    s.s["builds"] = {"b1": {"ok": True, "engine": "bodyfit", "final_check": final, "elements": 900_000, "numbers": {}, "mesh_path": "m",
                            "measured": {"A1": 1.0}, "verdicts": {"A1": True},
                            "controls": [{"id": "C1", "op": "rework", "base": "b0", "tool": t} for t in tried]}}
    line = {"id": "A1", "says": "about 1 mm", "kind": "asked", "source": "words", "measure": {"what": "median_size"}, "target": 1.0}
    s.t = {"mode": "build", "builds": ["b1"], "best": "b1", "rebuilds": 0, "sendbacks": 0, "decisions": [], "lines": [line], "looked": ["b1"],
           "started": s.clock(), "phase": "working", "checks": [{"build": "b1", "by": "checker", "verdicts": {"A1": True}, "measured": {"A1": 1.0},
                                                                "notes": {}, "broken": [], "summary": "all met"}]}
    return s


def test_faces_past_a_limit_are_never_passed_over_and_opus_reads_which_ways_are_still_open(tmp_path):
    """49 of them stood at a blade and its hub, the review said "passed every line", and only one of the ways was tried."""
    s = _with_steep_faces(tmp_path, tried=("improve_quality",))
    first = asyncio.run(s._t_decide({"action": "deliver", "why": "x"}, S.TurnOutcome()))
    assert first["review"] == "failed" and "49 faces" in first["weigh"][0] and "78" in first["weigh"][0]
    assert first["if_you_deliver_now"]["meets_everything_asked"] is False
    left = first["bad_cells"]
    assert left["count"] == 5 and [g["cells"] for g in left["they_lie_in"]] == [3, 2]
    assert left["ways_there"] == {"size": "not used yet", "improve": "used this turn", "new_layers": "not used yet", "script": "not used yet"}
    # Opus stays free to leave them: told once, then believed, and the report says them and why
    last = asyncio.run(s._t_decide({"action": "deliver", "why": "x"}, S.TurnOutcome()))
    assert last["review"] == "failed" and s.t["phase"] == "must_report" and "come first" in last["next"]


def test_a_check_that_holds_with_something_to_say_is_no_miss(tmp_path):
    s = _with_steep_faces(tmp_path)
    s.s["builds"]["b1"]["final_check"] = [{"check": "cad", "what": "the check holds, with this said", "words": "the gap was read on one side",
                                           "measured": None, "where": {}, "holds": True, "said_only": True}]
    got = asyncio.run(s._t_decide({"action": "deliver", "why": "x"}, S.TurnOutcome()))
    assert got["review"] == "passed every line" and "the gap was read on one side" in got["weigh"][0]
    assert S._check_miss(s.s["builds"]["b1"]["final_check"]) == 0


def test_a_mesh_the_run_could_not_give_is_never_said_as_ready(tmp_path):
    from meshpipeline.application import pipeline_run as RUN
    from meshpipeline.contracts.user_notes import record_remark
    state = {"openfoam_workspace": str(tmp_path)}
    record_remark(tmp_path, "The mesh is done.", by="mesh_engineer", whole=True, lines=True, of_mesh=True)
    assert RUN._engineer_said(state, delivered=True) == ["The mesh is done."] and RUN._engineer_said(state, delivered=False) == []
    record_remark(tmp_path, "No mesh came out: the fill stopped.", by="mesh_engineer", whole=True, lines=True)
    assert RUN._engineer_said(state, delivered=False) == ["No mesh came out: the fill stopped."]
