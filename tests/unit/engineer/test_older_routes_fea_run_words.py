# Responsibility: Verify the lines an FEA engineer run says by itself (clean-out wave 3, group E): no promise of a word
#   action nothing acts on ("say build it", "say deliver it", "answer here and I will build it"), never the assistant's
#   first person, no internal build id; Opus's own ending stands as the reason when no mesh came;
#   the numbers the gmsh
#   route applies on its own are told to Opus (high-order pass, count tries) or are Opus's (a rework's growth); the
#   bundle's gmsh_spec.json is Opus's own commands.
# Boundaries: the run's turn is stood in for (EngineerSession.turn patched) on a real staged part; the models are
#   recorded; no graph, no object store.
from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace

import pytest

#: a word action the run would promise and nothing acts on, an id, the assistant's own voice
_PROMISE = re.compile(r"say \"|\bI will\b|\bI'll\b|\btell me\b|\(build b?\d|\bbuild b\d", re.I)


def _clean(line: str) -> None:
    assert not _PROMISE.search(line), line
    assert not re.search(r"\b(I|me|my)\b", line), line


# ------------------------------------------------------------------------------------------------ the fixed lines
def test_the_runs_own_lines_promise_only_what_happens():
    from meshpipeline.engines import fea_engineer as FE
    for line in (FE.NEXT_STEP, FE.FAULT_BEFORE_BUILD, FE.WRITE_FAILED, FE.EngineerJob.triangles_open):
        _clean(line)
    # the next step is the real one: words to Opus, the card's Proceed builds
    assert "Proceed" in FE.NEXT_STEP and "Opus" in FE.NEXT_STEP
    assert FE.FAULT_BEFORE_BUILD.endswith(FE.NEXT_STEP) and FE.WRITE_FAILED.endswith(FE.NEXT_STEP)


def test_a_question_says_what_an_answer_leads_to_and_never_a_canned_question():
    from meshpipeline.engines.fea_engineer import NEXT_STEP, asked_words
    s = SimpleNamespace(t={"question": "Which face carries the load?", "readings": ["the top face", "the boss"]},
                        s={"builds": {"b2": {"ok": True}}, "delivered": "b2"})
    got = asked_words(s)
    assert got.splitlines() == ["Which face carries the load?", "- the top face", "- the boss",
                                "Your last mesh is unchanged. " + NEXT_STEP]
    _clean(got.splitlines()[-1])
    # no question kept (session._t_ask_user refuses an empty one): no code-written question stands in for Opus's
    bare = asked_words(SimpleNamespace(t={}, s={"builds": {}}))
    assert bare == NEXT_STEP and "?" not in bare


# ------------------------------------------------------------------------------------------- the numbers told to Opus
def test_the_numbers_the_gmsh_build_applies_on_its_own_are_told():
    from meshpipeline.engineer.routes import gmsh_fea as GF
    d = GF.GmshFea.defaults(None, SimpleNamespace(diag=200.0))
    assert "keep straight edges" in d["curved_elements"]["words"] and "straight_midsides" in d["curved_elements"]["words"]
    assert d["count_target"] == {**d["count_target"], "builds": 1, "most_builds": GF.COUNT_BUILDS}
    assert "surface mesh" in d["count_target"]["words"] and "set_growth" in d["rework_growth"]["words"]


def test_a_rework_regrades_at_the_growth_opus_set(monkeypatch):
    from meshpipeline.engineer.gmsh_sizes import DEFAULT_GROWTH
    from meshpipeline.engines.fea_engineer import build_growth
    from meshpipeline.engines.gmsh import fea_region_tools as RT
    seen: list[float] = []
    monkeypatch.setitem(RT.REGION_TOOLS, "probe", {"args": (), "run": lambda mesh, cad, args: (
        seen.append((RT.growth_now(), float(RT.graded_reach(1.0, 2.0)))) or RT.ToolResult(True, mesh))})
    RT.apply_tool(None, None, "probe", {"growth": 1.15})
    RT.apply_tool(None, None, "probe", {})
    (g1, reach1), (g0, reach0) = seen
    assert g1 == 1.15 and reach1 == pytest.approx((1.15 ** 5 - 1) / 0.15)     # 5 whole layers at 1.15 to double
    assert g0 == RT.GROWTH and reach0 == pytest.approx((1.3 ** 3 - 1) / 0.3)
    # the rework passes the build's own growth: the last set_growth, else the sizer's default
    assert build_growth([{"op": "growth", "rate": 1.2}, {"op": "growth", "rate": 1.1}]) == 1.1
    assert build_growth([]) == DEFAULT_GROWTH
    import inspect

    from meshpipeline.engineer.routes import gmsh_fea as GF
    src = inspect.getsource(GF._rework)
    assert "build_growth(controls)" in src and '"growth": rate' in src


# ---------------------------------------------------------------------------- a run that delivers nothing, end to end
pytest.importorskip("gmsh")


@pytest.fixture
def staged(tmp_path, monkeypatch):
    """A bracket staged as the product stages it, the run's chat lines and remarks caught."""
    from tests.unit.engineer import synthetic_parts as SP
    from tests.unit.engineer.recorded import Recorded, checker_passes
    from tests.unit.engineer.test_engineer_live import _stage

    from meshpipeline.contracts import narration
    from meshpipeline.engineer import ports
    said: list[tuple[str, str]] = []

    async def asay(publish, text, *, op_id="", quoted=()):
        said.append((op_id, text))
        return True
    monkeypatch.setattr(narration, "asay", asay)
    monkeypatch.setattr(ports, "router_engineer", lambda job_id="", user_id="": Recorded([]))
    monkeypatch.setattr(ports, "router_checker", lambda job_id="", user_id="": checker_passes())
    ws = tmp_path / "ws"
    _stage(SP.bracket_with_holes(tmp_path), ws)
    return ws, said


def _run(ws, turn, monkeypatch):
    from tests.unit.engineer.test_engineer_live import _Run

    from meshpipeline.engineer.session import EngineerSession
    from meshpipeline.engines import fea_engineer as FE
    monkeypatch.setattr(EngineerSession, "turn", turn)
    state = {"purpose": "structural", "user_notes": [{"text": "Mesh it.", "source": "chat", "turn": 1}]}
    return asyncio.run(FE.drive(ws, state, job_id="j1", publish=SimpleNamespace(), run=_Run()))


def _remarks(ws) -> list[str]:
    from meshpipeline.contracts.user_notes import read_remarks
    return [str(r.get("text") or "") for r in read_remarks(ws, raw=True)]


def test_a_fault_before_any_build_says_the_real_next_step(staged, monkeypatch):
    from meshpipeline.engines import fea_engineer as FE
    ws, said = staged

    async def turn(self, words, **kw):
        self.t = {"best": None}
        raise RuntimeError("the model route fell over")
    ok, _marker, _outcome = _run(ws, turn, monkeypatch)
    assert not ok
    assert (FE.OP_STOPPED, FE.FAULT_BEFORE_BUILD) in said


def test_a_build_whose_files_cannot_be_written_says_the_real_next_step(staged, monkeypatch, tmp_path):
    from meshpipeline.engineer.session import TurnOutcome
    from meshpipeline.engines import fea_engineer as FE
    ws, said = staged
    mesh = tmp_path / "b4.msh"
    mesh.write_text("$MeshFormat")

    async def turn(self, words, **kw):
        self.t = {"best": "b4", "builds": ["b4"]}
        self.s["builds"]["b4"] = {"ok": True, "mesh_path": str(mesh), "controls": []}
        return TurnOutcome(messages=["Done."], delivered="b4", mesh_path=str(mesh))

    def deliver(self, *a, **k):
        raise OSError("disk full")
    asked = []

    async def files_failed(self, bid, error):
        # (Opus is asked before the run ends on it - THE PIPELINE, 22 Dec; here it takes the same mesh again)
        asked.append((bid, error))
        return TurnOutcome(messages=["Done."], delivered="b4", mesh_path=str(mesh))
    from meshpipeline.engineer.session import EngineerSession
    monkeypatch.setattr(EngineerSession, "files_failed", files_failed)
    monkeypatch.setattr(FE.EngineerJob, "deliver", deliver)
    ok, _marker, _outcome = _run(ws, turn, monkeypatch)
    assert not ok and asked == [("b4", "OSError: disk full")]
    stops = [t for op, t in said if op == FE.OP_STOPPED]
    assert stops == [FE.WRITE_FAILED] and "b4" not in stops[0]


def test_no_mesh_stops_on_opus_own_ending_shown_once(staged, monkeypatch):
    from meshpipeline.engineer.session import TurnOutcome
    from meshpipeline.engines import fea_engineer as FE
    ws, said = staged
    ending = "Nothing meshed: the thin rib between the two holes stopped every build. A coarser size there may pass."

    async def turn(self, words, **kw):
        self.t = {"best": None, "ending_by": "engineer"}
        return TurnOutcome(messages=[ending])
    ok, _marker, _outcome = _run(ws, turn, monkeypatch)
    assert not ok
    # Opus's words are the reason kept for the run; the guessed cause in code words is not said over them
    assert not [t for op, t in said if op == FE.OP_STOPPED]
    assert ending in _remarks(ws) and not any("usually" in r for r in _remarks(ws))


def test_no_mesh_with_the_codes_ending_shown_guesses_no_cause_over_it(staged, monkeypatch):
    # re-audit 4 end_to_end R1: the code's facts line (session.no_mesh_words) was flushed to the chat already - the run
    # stops on it, with no second, guessed cause ("the CAD has a defect ...") said over it
    from meshpipeline.engineer.session import TurnOutcome, no_mesh_words
    from meshpipeline.engines import fea_engineer as FE
    ws, said = staged
    shown = no_mesh_words({}, {})

    async def turn(self, words, **kw):
        self.t = {"best": None, "ending_by": "code"}
        return TurnOutcome(messages=[shown])
    ok, _marker, _outcome = _run(ws, turn, monkeypatch)
    assert not ok
    assert not [t for op, t in said if op == FE.OP_STOPPED] and shown in _remarks(ws)
    assert not any("usually" in r or "defect" in r for r in _remarks(ws))


def test_no_mesh_with_no_words_shown_says_the_facts_and_the_way_on(staged, monkeypatch):
    from meshpipeline.engineer.session import TurnOutcome
    from meshpipeline.engines import fea_engineer as FE
    ws, said = staged

    async def turn(self, words, **kw):
        self.t = {"best": None, "builds": ["b1"]}
        self.s["builds"]["b1"] = {"ok": False, "engine": "gmsh"}
        return TurnOutcome(messages=[])
    ok, _marker, _outcome = _run(ws, turn, monkeypatch)
    assert not ok
    stops = [t for op, t in said if op == FE.OP_STOPPED]
    assert len(stops) == 1 and stops[0].startswith("No mesh could be built for this part (tried: ")
    assert stops[0].endswith(FE.NEXT_STEP) and "usually" not in stops[0] and "defect" not in stops[0]
