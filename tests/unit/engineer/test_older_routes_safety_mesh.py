# Responsibility: Verify the engineer's never-fatal rails (clean-out, 20 Dec): the safety mesh is sized from Opus's own sizes (never a fixed share of the part) and handed to Opus's review; a safety mesh Opus never looked at is labelled unreviewed in the words, the record, the result's check, the ledger and the run's verdict; a turn ended on a rail is told in Opus's words, and only a plain factual line when Opus cannot be reached - for FEA and for CFD, and in a talk turn before the plan step.
# Boundaries: real gmsh builds on synthetic parts behind a route whose planned builds fail; recorded model replies (tests/unit/engineer/recorded.py); no database.
# Collaborates with: engineer/session.py, engines/fea_engineer.py, agents/reviewer/visual.py.
from __future__ import annotations

import asyncio
import json

import pytest
from tests.unit.engineer.recorded import Recorded, reply

from meshpipeline.contracts.model_inference import ModelRoundResult
from meshpipeline.engineer import session as S
from meshpipeline.engineer.routes.base import BuildResult

gmsh_needed = pytest.mark.skipif(not __import__("importlib").util.find_spec("gmsh"), reason="gmsh")

LINE = {"id": "Q1", "says": "no inverted elements", "kind": "quality", "measure": {"what": "inverted"}, "at_most": 0}
DOWN = ModelRoundResult(failure_marker="the model is down")


class _NothingPlannedBuilds:
    """A real route, except its first `fail` builds come out with no mesh (a part where nothing Opus planned
    builds); every build's commands are kept for the test."""

    def __init__(self, inner, fail: int = 1):
        self.inner, self.fail, self.got = inner, fail, []
        self.name, self.purpose = inner.name, inner.purpose

    def __getattr__(self, k):
        return getattr(self.inner, k)

    def build(self, run_dir, build_id, controls, *, stall_s=S.STALL_S):
        self.got.append((build_id, [dict(c) for c in controls]))
        if len(self.got) <= self.fail:
            return BuildResult(build_id=build_id, ok=False, seconds=0.0, error="the volume could not be meshed")
        return self.inner.build(run_dir, build_id, controls, stall_s=stall_s)


def _fea(tmp_path, eng, **caps):
    from tests.unit.engineer import synthetic_parts as SP
    from tests.unit.engineer.recorded import checker_passes

    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    route = _NothingPlannedBuilds(GmshFea(SP.two_blocks(tmp_path)))
    s = S.EngineerSession(tmp_path / "run", purpose="fea", routes={"gmsh": route}, engineer=eng,
                          checker=checker_passes(), caps=S.Caps(**caps) if caps else None)
    return s, route


def _plan_and_build(*sizes):
    from tests.unit.engineer.recorded import derived
    return reply(*[("set_size", {"where": ["all"], "size_mm": mm, "sources": {"size_mm": derived(f"try {mm} mm")}})
                   for mm in sizes],
                 ("set_size", {"where": ["F1"], "size_mm": 1.0, "sources": {"size_mm": derived("finer at F1")}}),
                 ("state_plan", {"message": "Blocks at about 6 mm.", "acceptance": [LINE]}), ("build", {}))


def _tool_results(eng: Recorded, name: str) -> list[dict]:
    out = []
    for req in eng.requests:
        for m in req[0]:
            if m.get("role") == "tool" and m.get("name") == name:
                out.append(json.loads(m["content"]))
    return out


@gmsh_needed
def test_the_safety_mesh_is_sized_from_opus_own_sizes_and_goes_to_its_review(tmp_path):
    from tests.unit.engineer.recorded import decide
    eng = Recorded([
        _plan_and_build(5.0, 6.0),
        reply(decide("deliver", "nothing built and no rebuilds are left")),
        reply(("look_views", {"build": "b2", "show": ["iso"]}), decide("deliver", "the plain mesh is even")),
    ], when_empty=reply(("report", {"message": "Nothing I planned built, so this is a plain mesh of the whole part."})))
    s, route = _fea(tmp_path, eng, rebuilds=0)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    # SIZED FROM OPUS'S OWN SIZES: the coarsest whole-part size it set, never the part's diagonal over a fixed number;
    # its local size is left out of the plain mesh
    bid, controls = route.got[-1]
    assert bid == "b2" and [c["op"] for c in controls] == ["size"]
    assert controls[0]["size_mm"] == 6.0 and controls[0]["where"] == ["all"]
    assert "coarsest whole-part size Opus set" in controls[0]["sources"]["size_mm"]["how"]
    # HANDED TO OPUS: the decide that made it returns it to look at, and Opus's look makes it reviewed
    handed = next(r for r in _tool_results(eng, "decide") if r.get("safety_build"))
    assert handed["safety_build"] == "b2" and handed["size_mm"] == 6.0 and "LOOK at it" in handed["next"]
    assert s.s["builds"]["b2"]["safety"]["reviewed"] is True
    assert out.delivered == "b2"
    said = " ".join(out.messages)
    assert "not reviewed" not in said and "unreviewed" not in s.s["turns"][-1]


@gmsh_needed
def test_with_no_size_of_opus_the_safety_mesh_takes_the_size_measured_on_a_mesh_of_this_part(tmp_path):
    s, _route = _fea(tmp_path, Recorded([]))
    s.s["builds"]["b7"] = {"ok": True, "engine": "gmsh", "numbers": {"size_mm": {"median": 3.5}}}
    s.t = {"builds": []}
    size, how = s._safety_size("gmsh")
    assert size == 3.5 and "measured on an earlier mesh of this part" in how and "b7" not in how
    s.s["builds"].clear()
    size, how = s._safety_size("gmsh")
    assert size is None and "mesher's own sizes" in how


@gmsh_needed
def test_an_unreviewed_safety_mesh_is_labelled_unreviewed_everywhere(tmp_path):
    from meshpipeline.agents.reviewer.visual import node_reviewer
    from meshpipeline.contracts.workspace import ENGINEER_FILE
    from meshpipeline.engines import fea_engineer as FE

    # Opus plans, its build fails, then Opus cannot be reached - for the turn and for its ending
    eng = Recorded([_plan_and_build(6.0)])
    s, route = _fea(tmp_path, eng)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    t = s.s["turns"][-1]
    assert out.delivered == "b2" and s.s["builds"]["b2"]["safety"]["reviewed"] is False
    # THE WORDS: plainly not reviewed, the mesher, the size and why - in the plain line, since Opus could not be asked
    said = " ".join(out.messages)
    assert "plain mesh of the whole part and it was not reviewed" in said
    assert "it was meshed as a tetrahedral or shell mesh at 6 mm" in said \
        and "Opus could not be reached to review it" in said
    assert t["ending_by"] == "code" and t["unreviewed"]["build"] == "b2"
    # THE LEDGER
    ws = tmp_path / "ws"
    ws.mkdir()
    FE.keep_for_ledger(ws, s, out)
    led = json.loads((ws / ENGINEER_FILE).read_text())
    assert led["reviewed"] is False and led["safety"]["size_mm"] == 6.0
    # THE DELIVERY'S FILES, THE RESULT'S CHECK AND THE RUN'S VERDICT (as drive_with writes the floor)
    (ws / "quality.json").write_text(json.dumps({"fea": {"made_by": "engineer", "floor": {
        "reviewed": False, "checked_in_loop": False, "unreviewed": t["unreviewed"], "met": True}}}))
    assert FE.unreviewed_said(ws) == t["unreviewed"]["said"]
    res = FE.engineer_results(ws)
    assert res["reviewed"] is False and res["check"]["outcome"] == "note"
    assert t["unreviewed"]["said"] in res["check"]["words"]
    got = asyncio.run(node_reviewer({"executor_success": True, "openfoam_workspace": str(ws), "job_id": "j1"}))
    assert "not reviewed" in got["reviewer_result"] and "Opus's own review" not in got["reviewer_result"]


def test_a_reviewed_delivery_reads_as_reviewed(tmp_path):
    from meshpipeline.engines import fea_engineer as FE
    (tmp_path / "quality.json").write_text(json.dumps({"fea": {"made_by": "engineer", "floor": {
        "reviewed": True, "checked_in_loop": True, "met": True}}}))
    assert FE.unreviewed_said(tmp_path) == ""
    res = FE.engineer_results(tmp_path)
    assert res["reviewed"] is True and res["check"]["outcome"] == "pass"


def test_a_cfd_delivery_that_was_not_reviewed_is_read_from_its_case(tmp_path):
    from meshpipeline.engines import cfd_engineer as CE
    from meshpipeline.engines import fea_engineer as FE
    (tmp_path / "mesh_quality.json").write_text(json.dumps({CE.MARK_KEY: {"made_by": "engineer", "floor": {
        "reviewed": False, "unreviewed": {"said": "This is a plain mesh of the whole part and it was not reviewed."}}}}))
    assert "not reviewed" in FE.unreviewed_said(tmp_path)


@gmsh_needed
def test_a_turn_ended_on_a_rail_is_told_in_opus_own_words(tmp_path):
    # Opus plans and its build fails, then answers in text with no tool three times: the rail ends the turn, the
    # safety mesh is made, and Opus writes the ending from the facts on a thread of its own
    ending = "Nothing I planned built, so you get a plain mesh of the whole part. It was not looked at."
    eng = Recorded([_plan_and_build(6.0), reply(text="thinking"), reply(text="still thinking"),
                    reply(text="hmm"), reply(("report", {"message": ending}))])
    s, _route = _fea(tmp_path, eng)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    t = s.s["turns"][-1]
    said = " ".join(out.messages)
    assert out.messages[-1].startswith(ending) and t["ending_by"] == "engineer"
    # the code's plain unreviewed line still follows Opus's words
    assert "it was not reviewed" in said and "Opus stopped working before it finished reviewing it" in said
    msgs, tools = eng.requests[-1]
    assert tools == ["report"] and msgs[0]["content"] == S.ENDING_SYSTEM
    facts = json.loads(msgs[1]["content"].split("THE FACTS:\n", 1)[1])
    assert facts["reviewed"] is False and facts["safety_mesh"]["size_mm"] == 6.0
    assert facts["why_the_turn_ends"] == "the engineer stopped using its tools"


@gmsh_needed
def test_an_ending_with_a_number_not_in_the_record_is_asked_about_and_what_is_measured_is_said_beside_it(tmp_path):
    eng = Recorded([_plan_and_build(6.0), reply(text="a"), reply(text="b"), reply(text="c"),
                    reply(("report", {"message": "Delivered 123,456 elements, all reviewed."})),
                    reply(("report", {"message": "I put a plain mesh on your blocks."}))])
    s, _route = _fea(tmp_path, eng)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    said = " ".join(out.messages)
    assert "123,456 is not in the record" in eng.requests[-1][0][-1]["content"]
    assert said.count("I put a plain mesh on your blocks.") == 1 and "123,456" not in said
    assert s.s["turns"][-1]["ending_by"] == "engineer" and "not reviewed" in said


@gmsh_needed
def test_a_talk_turn_before_the_plan_step_that_opus_could_not_answer_is_told_in_its_words(tmp_path):
    # THE STAGE BEFORE THE PLAN STEP: no Proceed, no card, a talk turn. The model fails both tries of the turn; the
    # ending is asked of Opus once more and its words go out
    eng = Recorded([DOWN, DOWN, reply(("reply", {"message": "I lost my connection for a moment. Please send that "
                                                            "again and I'll answer it."}))])
    s, _route = _fea(tmp_path, eng)
    out = asyncio.run(s.talk("what size would you use here?"))
    assert out.messages == ["I lost my connection for a moment. Please send that again and I'll answer it."]
    assert not out.delivered and not s.s["builds"]
    assert eng.requests[-1][1] == ["reply"]


@gmsh_needed
def test_a_talk_turn_opus_cannot_answer_at_all_gets_a_plain_line(tmp_path):
    s, _route = _fea(tmp_path, Recorded([]))
    out = asyncio.run(s.talk("what size would you use here?"))
    assert out.messages == ["The engineer could not answer just now. Please send that again."]
    assert s.s["turns"][-1]["stopped_by"] == "the engineer could not be reached"


@gmsh_needed
def test_a_cfd_session_takes_the_same_safety_path(tmp_path):
    from tests.unit.engineer import synthetic_parts as SP
    from tests.unit.engineer.recorded import checker_passes, decide, derived

    from meshpipeline.engineer.routes.gmsh_cfd import GmshCfd
    from meshpipeline.engineer.routes.gmsh_fea import GmshFea

    class _CfdOnGmsh(GmshCfd):
        """A CFD route (its purpose and floor) whose builds are real gmsh meshes of the part: the gmsh-only CFD
        build is gone (20 Dec), and the safety path is the session's, whatever mesher builds."""
        build = GmshFea.build
        defaults = GmshFea.defaults

    cad = SP.wing(tmp_path, chord=100, span=200)
    route = _NothingPlannedBuilds(_CfdOnGmsh(cad))
    eng = Recorded([
        reply(("set_flow", {"direction": "+x", "sources": {"direction": derived("along the chord")}}),
              ("set_size", {"where": ["all"], "size_mm": 8.0, "sources": {"size_mm": derived("the chord over 12")}}),
              # (a shape command the plain mesh leaves out: a safety mesh with the very settings that just failed is
              # never run - engineer/session._failed_before)
              ("set_elements", {"kind": "tetrahedra", "order": 1}),
              ("set_layers", {"where": ["all"], "count": 5, "first_mm": 0.1, "growth": 1.2,
                              "sources": {"count": derived("5"), "first_mm": derived("0.1"),
                                          "growth": derived("1.2")}}),
              ("state_plan", {"message": "Cells of about 8 mm on the wing.", "acceptance": [
                  {"id": "Q1", "says": "no inverted cells", "kind": "quality", "measure": {"what": "inverted"},
                   "at_most": 0}]}),
              ("build", {})),
        reply(decide("deliver", "nothing built and no rebuilds are left")),
        reply(("look_views", {"build": "b2", "show": ["iso"]}), decide("deliver", "the plain mesh will do")),
    ], when_empty=reply(("report", {"message": "Nothing I planned built, so this is a plain mesh of the whole part."})))
    s = S.EngineerSession(tmp_path / "run", purpose="cfd", routes={"bodyfit": route}, engineer=eng,
                          checker=checker_passes(), caps=S.Caps(rebuilds=0))
    out = asyncio.run(s.turn("mesh the air round this wing"))
    bid, controls = route.got[-1]
    # what the mesh is FOR stays (the flow); its sizes are Opus's own (the layers, a shape command, are left out)
    assert bid == "b2" and sorted(c["op"] for c in controls) == ["flow", "size"]
    assert next(c for c in controls if c["op"] == "size")["size_mm"] == 8.0
    handed = next(r for r in _tool_results(eng, "decide") if r.get("safety_build"))
    assert handed["safety_build"] == "b2" and handed["engine"] == "bodyfit"
    assert out.delivered == "b2" and s.s["builds"]["b2"]["safety"]["reviewed"] is True
    assert "not reviewed" not in " ".join(out.messages)


@gmsh_needed
def test_opus_own_report_over_a_turn_that_built_nothing_is_the_ending(tmp_path):
    # re-audit #3 end_to_end R1: every build fails, the safety mesh too; Opus reports in its own words. That report
    # is the turn's ending (engines/fea_engineer.drive_with keeps it as the run's reason, no guessed cause over it)
    from tests.unit.engineer.recorded import decide
    words = "Nothing built: every try stopped in the volume mesher at the thin wall between the blocks."
    eng = Recorded([_plan_and_build(6.0), reply(decide("deliver", "no rebuilds are left")),
                    reply(("report", {"message": words}))])
    s, route = _fea(tmp_path, eng, rebuilds=0)
    route.fail = 99
    out = asyncio.run(s.turn("blocks about 6 mm"))
    t = s.s["turns"][-1]
    assert not out.mesh_path and t.get("safety_tried")
    assert out.messages[-1].startswith(words) and t["ending_by"] == "engineer"


@pytest.mark.parametrize("keeps", [True, False])
def test_a_mesh_that_stopped_only_for_skewed_faces_is_kept_before_a_plainer_one_is_made(tmp_path, keeps):
    """22 Dec: a Snappy mesh with some skewed faces is a mesh; the same commands were refused as "failed before"."""
    from tests.unit.engineer.recorded import checker_passes

    from meshpipeline.contracts import fix_spot as FX

    class Route:
        name, purpose, spots, got = "snappy", "cfd", True, []

        def build(self, run_dir, bid, controls, *, stall_s=0):
            self.got.append((bid, controls, self.spots))
            ok = keeps if controls and controls[-1].get("how") == "as_is" else True
            return BuildResult(build_id=bid, ok=ok, seconds=1.0, engine="snappy", error="" if ok else "it is gone")
    route = Route()
    route.got = []
    s = S.EngineerSession(tmp_path / "run", purpose="cfd", routes={"snappy": route}, engineer=Recorded([]), checker=checker_passes())
    s.s.update(engine="snappy", next_build=2, controls=[{"id": "C1", "op": "size", "where": ["all"], "size_mm": 4.0},
                                                         {"id": "C2", "op": "size", "where": ["F1"], "size_mm": 1.0}])
    s.s["builds"]["b1"] = {"ok": False, "engine": "snappy", "controls": list(s.s["controls"]), "error": "3 skewed faces", "turn": 0}
    FX.write(s.dir / "builds" / "b1", {"why": "3 skewed faces", "kind": "finished", "mesh_is_valid_but_for_skewed_faces": True})
    s.t = {"builds": ["b1"], "lines": [], "rebuilds": 0, "best": None}

    async def after(bid):
        return None
    s._after_build = after
    bid = asyncio.run(s._safety_build("the mesh built this turn did not come out"))
    first = route.got[0]
    assert first[1][-1]["how"] == "as_is" and first[1][-1]["base"] == "b1" and first[2] is True
    if keeps:
        assert bid == "b2" and len(route.got) == 1
        assert "kept with the skewed faces" in s._safety_handed("b2")["next"] and "kept with the skewed faces" in s._unreviewed("b2")["said"]
    else:
        # (it could not be kept: the plain mesh, with every way the route has)
        assert bid == "b3" and route.got[1][1][-1]["op"] == "size" and route.got[1][2] is False
