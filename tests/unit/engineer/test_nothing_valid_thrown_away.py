# Tests for the live fan of 22 Dec: 1,248,369 cells as asked, two at 86.8 degrees; every fix had cured its place, a count called them no gain,
# the finished mesh was refused, and "The mesh is done" stood over "did not complete successfully".
from __future__ import annotations

import asyncio

from meshpipeline.engineer import session as S
from meshpipeline.engines import cfd_engineer as CE


def test_how_far_past_a_most_is_read_from_what_is_over_it():
    def miss(deg):
        return S._check_miss(CE.final_check({}, {"quality": {"mesh_ok": True, "max_non_ortho": deg}}))
    assert miss(84.9) == 0 and 0 < miss(86.8) < miss(88.6)


def test_a_fix_that_cured_its_place_never_counts_as_no_gain_and_the_mesh_goes_out(tmp_path):
    s = S.EngineerSession(tmp_path / "run", purpose="cfd", routes={}, engineer=None, checker=None, final_check=CE.final_check)
    row = CE.final_check({}, {"quality": {"mesh_ok": True, "max_non_ortho": 86.8}})[0]
    fixes = [{"id": f"C{k}", "op": "rework", "base": f"b{k}", "tool": "improve_quality"} for k in (1, 2, 3)]
    s.s["builds"] = {f"b{k}": {"ok": True, "engine": "bodyfit", "controls": fixes[:k - 1], "final_check": [row], "elements": 1_248_369,
                               "numbers": {}, "mesh_path": "m"} for k in (1, 2, 3)}
    s.s["controls"] = fixes
    s.t = {"mode": "build", "builds": ["b1", "b2", "b3"], "best": "b3", "rebuilds": 2, "sendbacks": 0, "decisions": [], "lines": [],
           "looked": ["b1", "b2", "b3"], "started": s.clock(), "phase": "working",
           "checks": [{"build": "b3", "by": "checker", "verdicts": {}, "measured": {}, "notes": {}, "broken": [], "summary": ""}]}
    # the fourth fix, ready when the live run was ended, is let through
    assert s._mends_a_place()
    got = asyncio.run(s._t_decide({"action": "rebuild", "why": "one more place", "status": "One more small place"}, S.TurnOutcome()))
    assert got["ok"] is True
    # nothing new helps: told once what is left, then believed, and the mesh goes out with its places first
    first = asyncio.run(s._t_decide({"action": "deliver", "why": "x"}, S.TurnOutcome()))
    assert "A place cured is a gain" in first["weigh"][0] and "86.8" in first["weigh"][0] and first["next"].startswith("decide again")
    last = asyncio.run(s._t_decide({"action": "deliver", "why": "x"}, S.TurnOutcome()))
    assert s.t["phase"] == "must_report" and "come first" in last["next"] and "refused" not in last


def test_a_mesh_the_run_could_not_give_is_never_said_as_ready(tmp_path):
    from meshpipeline.application import pipeline_run as RUN
    from meshpipeline.contracts.user_notes import record_remark
    state = {"openfoam_workspace": str(tmp_path)}
    record_remark(tmp_path, "The mesh is done.", by="mesh_engineer", whole=True, lines=True, of_mesh=True)
    assert RUN._engineer_said(state, delivered=True) == ["The mesh is done."] and RUN._engineer_said(state, delivered=False) == []
    record_remark(tmp_path, "No mesh came out: the fill stopped.", by="mesh_engineer", whole=True, lines=True)
    assert RUN._engineer_said(state, delivered=False) == ["No mesh came out: the fill stopped."]
