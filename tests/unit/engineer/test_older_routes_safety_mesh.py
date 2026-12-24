# Responsibility: Verify the engineer's rails when nothing Opus planned came out clean (clean-out, 20 and 22 Dec): nothing is ever built in Opus's place and no mesh goes out that Opus did not build; an older project's plain mesh still reads as not reviewed; a turn ended on a rail is told in Opus's words, and only a plain factual line when Opus cannot be reached, in a build turn and in a talk turn before the plan step.
# Boundaries: real gmsh builds on synthetic parts behind a route whose planned builds fail; recorded model replies (tests/unit/engineer/recorded.py); no database.
# Collaborates with: engineer/session.py, engines/fea_engineer.py, agents/reviewer/visual.py.
from __future__ import annotations

import asyncio
import json

import pytest
from tests.unit.engineer.recorded import Recorded, reply

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.contracts.model_inference import ModelRoundResult
from meshpipeline.engineer import session as S
from meshpipeline.engineer.routes.base import BuildResult

gmsh_needed = pytest.mark.skipif(not __import__("importlib").util.find_spec("gmsh"), reason="gmsh")

LINE = {"id": "Q1", "says": "no inverted elements", "kind": "quality", "measure": {"what": "inverted"}, "at_most": 0}
DOWN = ModelRoundResult(failure_marker="non_transient: refused")


class _NothingPlannedBuilds:
    """A real route whose planned builds come out with no mesh; `skewed`: the mesh is there, and stopped only for its skewed
    faces. Every build's commands are kept for the test."""

    def __init__(self, inner, skewed: bool = False):
        self.inner, self.skewed, self.got = inner, skewed, []
        self.name, self.purpose = inner.name, inner.purpose

    def __getattr__(self, k):
        return getattr(self.inner, k)

    def build(self, run_dir, build_id, controls, *, stall_s=S.STALL_S):
        self.got.append((build_id, [dict(c) for c in controls]))
        if self.skewed:
            FX.write(run_dir / "builds" / build_id, {"why": "3 skewed faces", "kind": "finished",
                                                     "mesh_is_valid_but_for_skewed_faces": True})
        return BuildResult(build_id=build_id, ok=False, seconds=0.0, error="the volume could not be meshed")


def _fea(tmp_path, eng, *, skewed=False, **caps):
    from tests.unit.engineer import synthetic_parts as SP
    from tests.unit.engineer.recorded import checker_passes

    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    route = _NothingPlannedBuilds(GmshFea(SP.two_blocks(tmp_path)), skewed)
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
@pytest.mark.parametrize("skewed", [False, True])
def test_nothing_is_built_in_opus_s_place(tmp_path, skewed):
    # Opus plans, its build fails, then Opus cannot be reached: the user is told, and gets no mesh Opus never chose - also
    # where the build stopped only for skewed faces: keeping it so is Opus's word (fix_spot "as_is")
    s, route = _fea(tmp_path, Recorded([_plan_and_build(6.0)]), skewed=skewed)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert [b for b, _c in route.got] == ["b1"] and not out.delivered and not out.mesh_path
    assert "No mesh could be built for this part" in " ".join(out.messages)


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
    # Opus plans and its build fails, then answers in text with no tool three times: the rail ends the turn, and Opus
    # writes the ending from the facts on a thread of its own
    ending = "The mesh I planned did not come out, so there is no mesh to give you."
    eng = Recorded([_plan_and_build(6.0), reply(text="thinking"), reply(text="still thinking"),
                    reply(text="hmm"), reply(("report", {"message": ending}))])
    s, _route = _fea(tmp_path, eng)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    t = s.s["turns"][-1]
    assert out.messages[-1].startswith(ending) and t["ending_by"] == "engineer"
    msgs, tools = eng.requests[-1]
    assert tools == ["report"] and msgs[0]["content"] == S.ENDING_SYSTEM
    facts = json.loads(msgs[1]["content"].split("THE FACTS:\n", 1)[1])
    assert facts["nothing_delivered"] is True and facts["reviewed"] is None and not out.delivered
    assert facts["why_the_turn_ends"] == "the engineer stopped using its tools"


@gmsh_needed
def test_an_ending_with_a_number_not_in_the_record_is_asked_about_and_what_is_measured_is_said_beside_it(tmp_path):
    eng = Recorded([_plan_and_build(6.0), reply(text="a"), reply(text="b"), reply(text="c"),
                    reply(("report", {"message": "Delivered 123,456 elements, all reviewed."})),
                    reply(("report", {"message": "No mesh came out for your blocks."}))])
    s, _route = _fea(tmp_path, eng)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    said = " ".join(out.messages)
    assert "123,456 is not in the record" in eng.requests[-1][0][-1]["content"]
    assert said.count("No mesh came out for your blocks.") == 1 and "123,456" not in said
    assert s.s["turns"][-1]["ending_by"] == "engineer"


@gmsh_needed
def test_a_talk_turn_that_got_nothing_from_opus_says_nothing_in_its_name(tmp_path):
    # (the chat waits for Opus, or says what became of the message: application/engineer_chat, test_no_message_is_lost. Here
    # nobody was given to say it to; it used to ask a service that was away for an apology, and to tell the user to send it
    # again)
    for replies in ([DOWN, DOWN, reply(("reply", {"message": "Please send that again."}))], []):
        eng, here = Recorded(replies), tmp_path / str(len(replies))
        here.mkdir()
        s, _route = _fea(here, eng)
        out = asyncio.run(s.talk("what size would you use here?"))
        assert out.messages == [] and not out.delivered and not s.s["builds"]
        assert s.s["turns"][-1]["stopped_by"] == "the engineer could not be reached" and len(eng.requests) == 2


@gmsh_needed
def test_opus_own_report_over_a_turn_that_built_nothing_is_the_ending(tmp_path):
    # re-audit #3 end_to_end R1: every build fails; Opus reports in its own words. That report
    # is the turn's ending (engines/fea_engineer.drive_with keeps it as the run's reason, no guessed cause over it)
    from tests.unit.engineer.recorded import decide
    words = "Nothing built: every try stopped in the volume mesher at the thin wall between the blocks."
    eng = Recorded([_plan_and_build(6.0), reply(decide("deliver", "no rebuilds are left")),
                    reply(("report", {"message": words}))])
    s, _route = _fea(tmp_path, eng, rebuilds=0)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    t = s.s["turns"][-1]
    assert not out.mesh_path
    assert out.messages[-1].startswith(words) and t["ending_by"] == "engineer"


def test_an_older_projects_plain_mesh_is_not_reviewed(tmp_path):
    from tests.unit.engineer.recorded import checker_passes
    s = S.EngineerSession(tmp_path / "run", purpose="fea", routes={}, engineer=Recorded([]), checker=checker_passes())
    s.s["builds"]["b1"] = {"ok": True, "engine": "gmsh", "safety": {"size_mm": 6.0, "reviewed": False}}
    s.t = {"builds": []}
    assert not s.reviewed("b1") and s._unreviewed("b1")["said"].startswith("This mesh was not reviewed")
