# Responsibility: Verify a deterministic driver's attempt may use what the builder has left (PLAN-fea-13), while the model loop keeps its per-turn slice.
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from tests.unit.agents.intake import kept_part

from meshpipeline.agents.builder import invoke


def test_a_driver_gets_the_builders_remaining_budget_and_the_loop_its_slice(monkeypatch):
    seen = {}

    async def fake_driver_run(driver, attempt, state, *, job_id, publish, timeout_s):
        seen["driver"] = timeout_s
        return True, "", None

    async def fake_loop(attempt, state, *, job_id, publish, timeout_s):
        seen["loop"] = timeout_s
        return "", []

    monkeypatch.setattr(invoke, "_run_engine_driver", fake_driver_run)
    monkeypatch.setattr(invoke, "_run_shared_loop", fake_loop)
    # the one decision under test is whether this run has a driver: stand that in, and nothing else
    monkeypatch.setattr(invoke, "_driver_for", lambda _spec, _state: (lambda *a, **k: None))
    monkeypatch.setattr(invoke, "get_spec", lambda _e: None)
    attempt = SimpleNamespace(engine="gmsh")
    # a kept route's run (gmsh 2D with its upload): the builder model loop is the kept routes' (an Opus run with no
    # driver takes the rules plan)
    state = kept_part.kept_run("gmsh")
    asyncio.run(invoke.run_attempt(attempt, state, job_id="t", publish=None, timeout_s=3600, driver_timeout_s=9000))
    assert seen["driver"] == 9000
    monkeypatch.setattr(invoke, "_driver_for", lambda _spec, _state: None)
    asyncio.run(invoke.run_attempt(attempt, state, job_id="t", publish=None, timeout_s=3600, driver_timeout_s=9000))
    assert seen["loop"] == 3600
