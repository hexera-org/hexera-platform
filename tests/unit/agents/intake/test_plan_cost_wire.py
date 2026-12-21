# Responsibility: Verify that the plan step's costing (application/plan_cost.stand -> planned -> _ai) hands the session
#   it costs for to the older FEA planner's AI step (engines/fea_ai.decide, re-audit 8 R4), so the step's tripwire reads
#   the session's own owner and not the brief's inputs (which carry no upload and no kind): a kept shell's card count
#   runs the AI step with no trip; on Opus's part the wire trips (stand never raises: the trip is recorded).
# Boundaries: the knuckle-like part and its fakes from test_plan_cost_chain (built and planned in-process, the model a
#   fake router, the store in memory); sessions from kept_part, ownership read by engineer_chat.owns (never stubbed -
#   only the row loader hands back the row a session id names, as the database would).
from __future__ import annotations

import pytest

pytest.importorskip("OCP.BRepPrimAPI")
pytest.importorskip("gmsh")

from tests.unit.agents.intake import kept_part as KP  # noqa: E402
from tests.unit.agents.intake.test_plan_cost_chain import (  # noqa: E402,F401 - `part` is the module's fixture
    _ModelRouter,
    _router,
    _sized_facts,
    _standard,
    _Store,
    _wire,
    part,
)

from meshpipeline.application import engineer_chat as EC  # noqa: E402
from meshpipeline.application import plan_cost as PC  # noqa: E402
from meshpipeline.pipeline import opus_run as OR  # noqa: E402

DECIDE_WIRE = "the older FEA planner's AI step (fea_ai.decide)"


def _world(monkeypatch, part, row):  # noqa: F811 - the imported fixture
    from meshpipeline.application import geometry_check as GC
    from meshpipeline.contracts import object_storage
    _wire(monkeypatch, part)
    _router(monkeypatch, _ModelRouter(refine=True))
    store = _Store()
    monkeypatch.setattr(object_storage, "get_object_store", lambda: store)
    monkeypatch.setattr(GC, "read_check", lambda sid: {"source": {"x": 1}, "facts": _sized_facts(part)})
    monkeypatch.setattr(EC, "_load_row", lambda sid: (row, False))


def test_the_card_s_count_on_a_kept_shell_runs_the_ai_step_without_a_trip(monkeypatch, part):  # noqa: F811
    row = KP.session(messages=KP.opus_off([{"role": "user", "content": "a shell model of this bracket"}]),
                     purpose="structural")
    KP.settle_a_shell(monkeypatch)
    KP.assert_kept(row)
    _world(monkeypatch, part, row)
    got = PC.stand(str(row.id), standard=_standard(), owner_id="u1")
    assert got and int(got["side"]["elements"]) > 0
    assert OR.FIRED == []


def test_the_card_s_count_on_a_kept_2d_part_runs_the_ai_step_without_a_trip(monkeypatch, part):  # noqa: F811
    row = KP.session(messages=KP.opus_off_2d([{"role": "user", "content": "a plane stress model of this plate"}],
                                             "fea"), purpose="structural", dimensionality="2D")
    KP.assert_kept(row)
    _world(monkeypatch, part, row)
    got = PC.stand(str(row.id), standard=_standard(), owner_id="u1")
    assert got and int(got["side"]["elements"]) > 0
    assert OR.FIRED == []


def test_the_card_s_count_on_opus_s_part_trips_the_ai_step(monkeypatch, part):  # noqa: F811
    row = KP.session(messages=[{"role": "user", "content": "a stress check of this bracket"}], purpose="structural")
    assert EC.owns(row)
    _world(monkeypatch, part, row)
    assert PC.stand(str(row.id), standard=_standard(), owner_id="u1") is None    # (stand never raises: logged)
    assert (DECIDE_WIRE, str(row.id)) in OR.FIRED
    OR.FIRED.clear()
