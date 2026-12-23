# Responsibility: Verify the older model loop's budget is its own - set once, spent by model time only, cut by no other clock - and that a driver's attempt (Opus's included) reads none of it.
from __future__ import annotations

import inspect

import meshpipeline.agents.builder.settings as bcfg
from meshpipeline.agents.builder import budget, invoke


def test_the_model_loops_budget_is_its_own(monkeypatch):
    monkeypatch.setattr(bcfg, "BUILDER_TOTAL_TIMEOUT_SECONDS", 7200)
    now = 1_000_000.0
    first = budget.settle(carried_epoch=0.0, now=now)
    assert first.remaining_s == 7200 and first.attempt_timeout_s == min(7200, bcfg.BUILDER_LOOP_TIMEOUT)
    later = budget.settle(carried_epoch=first.deadline_epoch, now=now + 7000, native_s=5000)
    assert later.remaining_s == 5200 and later.deadline_epoch == first.deadline_epoch


def test_a_drivers_attempt_is_given_no_time_limit():
    # (fw_case, 24 Oct: the builder's budget ended the FEA mesher after 108 min while it was still making progress)
    assert "timeout_s" not in inspect.signature(invoke._run_engine_driver).parameters
    assert not any("driver" in f for f in budget.AttemptBudget.__dataclass_fields__)
