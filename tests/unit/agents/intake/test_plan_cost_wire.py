# Responsibility: Verify that the plan step's costing (application/plan_cost.stand -> planned -> _ai) hands the session
#   it costs for to the older FEA planner's AI step (engines/fea_ai.decide, re-audit 8 R4), so the step's tripwire reads
#   the session's own owner and not the brief's inputs (which carry no upload and no kind): a kept shell's card count
#   runs the AI step with no trip; on Opus's part the wire trips (stand never raises: the trip is recorded).
# Boundaries: a knuckle-like part and its fakes (built and planned in-process, the model a fake router answering the AI
#   step, the store in memory; the stage's sizing faked as done); the standard and the store from test_plan_cost_chain;
#   sessions from kept_part, ownership read by engineer_chat.owns (never stubbed -
#   only the row loader hands back the row a session id names, as the database would).
from __future__ import annotations

import pytest

pytest.importorskip("OCP.BRepPrimAPI")
pytest.importorskip("gmsh")

import json  # noqa: E402

from tests import fea_fixtures as fx  # noqa: E402
from tests.unit.agents.intake import kept_part as KP  # noqa: E402
from tests.unit.agents.intake.test_plan_cost_chain import _standard, _Store  # noqa: E402
from tests.unit.engines.test_fea_driver import _stage  # noqa: E402
from tests.unit.engines.test_fea_requirements import _Router  # noqa: E402

from meshpipeline.application import engineer_chat as EC  # noqa: E402
from meshpipeline.application import plan_cost as PC  # noqa: E402
from meshpipeline.contracts import model_inference as llm  # noqa: E402
from meshpipeline.contracts.model_inference import ModelRoundResult, ToolCallRequest  # noqa: E402
from meshpipeline.engines import fea_ai as FA  # noqa: E402
from meshpipeline.engines import fea_driver as FD  # noqa: E402
from meshpipeline.engines import fea_plan_options as PO  # noqa: E402
from meshpipeline.engines import mesh_requirements as MR  # noqa: E402
from meshpipeline.pipeline import opus_run as OR  # noqa: E402

DECIDE_WIRE = "the older FEA planner's AI step (fea_ai.decide)"


def _decision(refine: bool) -> str:
    """The AI step's answer: the fillet (H1) refined for its stress, or nothing refined."""
    return json.dumps({"analysis": "static", "matters": "the fillet carries the load",
                       "zones": [{"id": "H1", "priority": "refine", "reason": "the load path turns there"}] if refine
                       else [], "features": [], "joints": [], "target_elements": 0, "target_min": 0, "target_max": 0,
                       "words": ["Refined the fillet."] if refine else []})


class _ModelRouter(_Router):
    """The AI step (`refine`: whether it refines the fillet) and the notes' reader (nothing typed); any other model
    call finds the model down."""

    def __init__(self, refine: bool = True):
        super().__init__()
        self.refine = refine

    async def call_builder_model(self, messages, tools=None, tool_choice="auto", job_id="", user_id="",
                                 parallel_tool_calls=None, on_reasoning=None):
        name = tools[0]["function"]["name"] if tools else ""
        if name == FA.TOOL_DECISION:
            args = _decision(self.refine)
        elif name == MR.TOOL:
            # (the card's count has nothing typed: the notes' reader finds no requirement)
            args = json.dumps({"stated_unit": "none", "element_kind": [], "other": [], "limits": [], "sizes": [],
                               "local": []})
        else:
            raise TimeoutError()
        self.calls += 1
        return ModelRoundResult(tool_calls=(ToolCallRequest(id="call_abcdef123", name=name, arguments=args),))


def knuckle_like():
    """A 160 x 80 x 90 mm L bracket: its inside corner filleted at 6 mm, 11 holes in 4 sizes (4 of 8 mm and 2 of 20 mm
    through the base, 3 of 12 mm through the upright, 2 of 6 mm) - "4 areas" of holes, as on the C5 knuckle."""
    s = fx._fuse(fx._box(0, 0, 0, 160, 80, 16), fx._box(0, 0, 0, 18, 80, 90))
    inner = fx._edges_where(s, lambda b: abs(b[0] - 18) < 1e-3 and abs(b[3] - 18) < 1e-3
                            and abs(b[2] - 16) < 1e-3 and abs(b[5] - 16) < 1e-3)
    s = fx._fillet(s, inner, 6.0)
    for x, y in [(40, 15), (40, 65), (70, 15), (70, 65)]:
        s = fx._cut(s, fx._cyl(x, y, -1, 4, 20))
    for x, y in [(110, 25), (110, 55)]:
        s = fx._cut(s, fx._cyl(x, y, -1, 10, 20))
    for y, z in [(20, 50), (40, 70), (60, 50)]:
        s = fx._cut(s, fx._cyl(-1, y, z, 6, 22, axis=(1, 0, 0)))
    for x, y in [(145, 20), (145, 60)]:
        s = fx._cut(s, fx._cyl(x, y, -1, 3, 20))
    return s


@pytest.fixture(scope="module")
def part(tmp_path_factory):
    ws = _stage(knuckle_like(), tmp_path_factory.mktemp("knuckle_like"))
    record, surface, diag = FD.measure_staged(ws)
    return {"ws": ws, "record": record, "surface": surface, "diag": diag}


def _router(monkeypatch, router):
    from meshpipeline.contracts import decision_cache
    monkeypatch.setattr(decision_cache, "recorded_answer", lambda *a, **k: None)
    monkeypatch.setattr(llm, "_router", router)


def _wire(monkeypatch, part):
    """The stage's answers, faked: the stage sized the part, nothing picked, no plans kept."""
    from meshpipeline.application import fea_check as FC
    monkeypatch.setattr(PC, "stage_sized", lambda sid: True)
    monkeypatch.setattr(PC, "_measured", lambda sid, stored, work: (part["record"], part["surface"], part["diag"], ""))
    monkeypatch.setattr(FC, "_kept_plans", lambda sid: {})


def _sized_facts(part) -> dict:
    """The check's facts with the stage's own sizing of the part (PLAN-fea-22), as the card shows it."""
    from meshpipeline.application import fea_check as FC
    card, _plans = PO.options_and_plans(part["record"], part["surface"], part["diag"])
    return {FC.PLAN_FACT_KEY: {"sized": True, **card}}


def _world(monkeypatch, part, row):
    from meshpipeline.application import geometry_check as GC
    from meshpipeline.contracts import object_storage
    _wire(monkeypatch, part)
    _router(monkeypatch, _ModelRouter(refine=True))
    store = _Store()
    monkeypatch.setattr(object_storage, "get_object_store", lambda: store)
    monkeypatch.setattr(GC, "read_check", lambda sid: {"source": {"x": 1}, "facts": _sized_facts(part)})
    monkeypatch.setattr(EC, "_load_row", lambda sid: (row, False))


def test_the_card_s_count_on_a_kept_shell_runs_the_ai_step_without_a_trip(monkeypatch, part):
    row = KP.session(messages=KP.opus_off([{"role": "user", "content": "a shell model of this bracket"}]),
                     purpose="structural")
    KP.settle_a_shell(monkeypatch)
    KP.assert_kept(row)
    _world(monkeypatch, part, row)
    got = PC.stand(str(row.id), standard=_standard(), owner_id="u1")
    assert got and int(got["side"]["elements"]) > 0
    assert OR.FIRED == []


def test_the_card_s_count_on_a_kept_2d_part_runs_the_ai_step_without_a_trip(monkeypatch, part):
    row = KP.session(messages=KP.opus_off_2d([{"role": "user", "content": "a plane stress model of this plate"}],
                                             "fea"), purpose="structural", dimensionality="2D")
    KP.assert_kept(row)
    _world(monkeypatch, part, row)
    got = PC.stand(str(row.id), standard=_standard(), owner_id="u1")
    assert got and int(got["side"]["elements"]) > 0
    assert OR.FIRED == []


def test_the_card_s_count_on_opus_s_part_trips_the_ai_step(monkeypatch, part):
    row = KP.session(messages=[{"role": "user", "content": "a stress check of this bracket"}], purpose="structural")
    assert EC.owns(row)
    _world(monkeypatch, part, row)
    assert PC.stand(str(row.id), standard=_standard(), owner_id="u1") is None    # (stand never raises: logged)
    assert (DECIDE_WIRE, str(row.id)) in OR.FIRED
    OR.FIRED.clear()
