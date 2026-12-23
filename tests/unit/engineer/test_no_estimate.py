# Responsibility: Verify there is NO ELEMENT ESTIMATE before the build (Areen, 21 Dec: "remove the premesh, remove
#   everything... Dont include the estimate of elements... Just make it plain and simple"): no count probe, no count
#   to expect in the tools, the prompt or the plan card, no finish options; a count target still lands in ONE build
#   (its sizes set from surface meshes inside the build); the gaps fact is given when the card meshes directly.
# Boundaries: real gmsh for the one-build target (child processes); no model, no database.
# Collaborates with: engineer/routes/gmsh_fea, engineer/session, engineer/tools, engineer/prompts,
#   application/engineer_chat, application/card_rule.
from __future__ import annotations

import importlib.util
import inspect
import json
import time
from types import SimpleNamespace

import pytest


def test_no_estimate_is_left_anywhere():
    from meshpipeline.engineer import prompts, routes, session, tools
    assert importlib.util.find_spec("meshpipeline.engineer.count_estimate") is None
    assert importlib.util.find_spec("meshpipeline.application.mesher_speed_store") is None
    assert importlib.util.find_spec("meshpipeline.application.family_probe") is None
    from pathlib import Path
    assert not any("def probe(" in f.read_text() for f in Path(routes.__file__).parent.glob("*.py"))
    text = json.dumps(tools.ALL) + json.dumps(tools.REPLY) + prompts.ENGINEER + inspect.getsource(session)
    for word in ("expect_elements", "expect_about", "finish_options", "_probe_estimate", "count_probe"):
        assert word not in text, word
    # (nor for a mesh family: its card and its tools once ran two test meshes to count cells before Proceed)
    from meshpipeline.application import version_service
    from meshpipeline.engineer.ws_tools import versions
    family = (inspect.getsource(version_service) + inspect.getsource(versions)).lower()
    for word in ("count probe", "count_probe", "count test", "count_test", "test mesh"):
        assert word not in family, word
    assert "the count is said after the build, from the mesh" in prompts.ENGINEER


def test_look_plan_gives_the_plan_with_no_count(tmp_path):
    from meshpipeline.engineer.session import Caps, EngineerSession
    me = EngineerSession.__new__(EngineerSession)
    me.s = {"engine": "gmsh", "builds": {}, "controls": [{"id": "C1", "op": "size", "where": ["all"], "size_mm": 3.0}],
            "looks": {}}
    me.t = {"builds": [], "rebuilds": 0, "sendbacks": 0, "locked": False}
    me.caps, me.clock = Caps(), time.monotonic
    me._look_id = lambda name, a: "L1"
    got = me._t_look_plan({}, None)
    assert not inspect.isawaitable(got) and got["commands"] and "expect_elements_now" not in got


def test_the_plan_card_says_no_count():
    from meshpipeline.application import engineer_chat as EC
    assert "Expected cells" not in inspect.getsource(EC._plan_card)


# ------------------------------------------------------------------------------------------ a count target
gmsh = pytest.importorskip("gmsh")


def test_a_count_target_lands_in_one_build(tmp_path):
    """Areen, 20 Dec: "aim for about 150k" took up to 3 whole meshes. The sizes come from surface meshes inside the
    build, the volume is meshed once; a second build only when the real count is far off, and its notes say so."""
    from tests.unit.engineer import synthetic_parts as SP

    from meshpipeline.engineer.routes.gmsh_fea import COUNT_BAND, GmshFea
    route = GmshFea(str(SP.bracket_with_holes(tmp_path)), 1.0, threads=1)
    route.scene(tmp_path)
    ctl = [{"id": "C1", "op": "size", "where": ["all"], "size_mm": 6.0},
           {"id": "C2", "op": "elements", "kind": "tetrahedra", "order": 1},
           {"id": "C3", "op": "count_target", "elements": 40000}]
    res = route.build(tmp_path, "b1", ctl)
    assert res.ok, res.error
    row = next(r for r in res.applied if r.get("op") == "count_target")
    result = json.loads((tmp_path / "builds" / "b1" / "result.json").read_text())
    assert result["count_aim"], "the factor comes from surface meshes"
    if "one build" in row["note"]:
        assert COUNT_BAND[0] <= res.elements / 40000 <= COUNT_BAND[1], res.elements
    else:      # (built twice only when the first landed far off: said)
        assert any("where 40,000 were asked" in n and "changed once" in n for n in res.notes)
    assert abs(res.elements / 40000 - 1) < 0.35, res.elements


def test_opus_is_told_one_build_not_three_tries():
    from meshpipeline.engineer import prompts
    from meshpipeline.engineer.routes import gmsh_fea as GF
    d = GF.GmshFea.defaults(None, SimpleNamespace(diag=200.0))
    assert d["count_target"]["builds"] == 1 and "ONE volume build" in d["count_target"]["words"]
    assert "up to 3 tries" not in prompts.ENGINEER and "3 builds" not in prompts.ENGINEER


# ------------------------------------------------------------------------------------------ the gaps fact
def test_gaps_with_mesh_directly_give_opus_the_fact_once_and_block_nothing(monkeypatch):
    """Areen's run on shared dev (20 Dec, job e20d1a11): 238 gaps meshed directly cost an hour. When the part check
    found gaps and the card is on Mesh directly, Opus is GIVEN the fact and a guidance line - no code-written chat
    message, nothing blocked."""
    from meshpipeline.application import card_press as CP
    from meshpipeline.application import card_rule as CR
    from meshpipeline.engineer import ws_registry as R
    monkeypatch.setattr(CP, "repair_hint", lambda sid: (True, "The part check found gaps."))
    monkeypatch.setattr(CR, "front", lambda sid: None)                        # (no card yet: a new one starts direct)
    told = CR.repair_fact("s1")
    assert "GAPS IN THE CAD" in told and "a new card starts on Mesh directly" in told
    assert "may be slow or fail" in told and "Repair CAD first is the safer choice" in told
    assert "once" in told and "blocks nothing" in told
    card = {"state": CR.WAITING, "kind": "plan", "repair": {"choice": CR.DIRECT}}
    monkeypatch.setattr(CR, "front", lambda sid: card)
    assert "the card's repair choice is Mesh directly" in CR.repair_fact("s1")
    # repair picked, or no gaps: nothing is said
    card["repair"] = {"choice": CR.REPAIR}
    assert CR.repair_fact("s1") == ""
    card["repair"] = {"choice": CR.DIRECT}
    monkeypatch.setattr(CP, "repair_hint", lambda sid: (False, ""))
    assert CR.repair_fact("s1") == ""
    # the guidance line Opus gets, and the turn facts carry it
    R.load_all()
    assert "GAPS IN THE CAD" in R.prompt_text("lead") and "Repair CAD first is the safer choice" in R.prompt_text("lead")
    import inspect

    from meshpipeline.application import study_lead as LEAD
    assert "CR.repair_fact(sid)" in inspect.getsource(LEAD.turn_context)


def test_the_reading_never_falls_back_to_meshadapt():
    """21 Dec, ASM9 (9 bodies): gmsh's switch to MeshAdapt on a face Frontal-Delaunay failed looped for 30+ min on two
    cylinders while the plan card waited on the engineer's reading; without it the part read in ~20 s."""
    import gmsh

    from meshpipeline.engineer import gmsh_facts as GF
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("box")
        gmsh.model.occ.addBox(0, 0, 0, 10, 10, 10)
        gmsh.model.occ.synchronize()
        _X, T, F = GF.tessellate(gmsh, 17.3)
        assert gmsh.option.getNumber("Mesh.AlgorithmSwitchOnFailure") == 0
        assert len(T) and set(F.tolist()) == {t for _d, t in gmsh.model.getEntities(2)}
    finally:
        gmsh.finalize()
