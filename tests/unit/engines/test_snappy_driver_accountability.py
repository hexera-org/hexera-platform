# Responsibility: Verify the engine-driver run record fabricates no round, and that no typed CFD mesher keeps a platform
#   driver since the clean-out (20 Dec: Opus builds snappyHexMesh and cfMesh).
# Boundaries: the driver-run record and the registry's build-driver seam; fakes only.
from __future__ import annotations

from meshpipeline.agents.builder.driver_run import (
    STRATEGY_CANONICAL_LOOP,
    STRATEGY_ENGINE_DRIVER,
    BuilderDriverRun,
)
from meshpipeline.contracts.agent_loop import LoopExit

# The gated contract, spelled out. No catch-all: the rationale path probes the publisher with
# getattr for its once-per-run bookkeeping, and a stand-in that answers every name defeats it.


# strategy selection
def test_no_typed_cfd_mesher_selects_a_deterministic_driver():
    from meshpipeline.engines.registry import get_spec
    resolved = {e: bool(get_spec(e).build_driver)
                for e in ("cfmesh", "snappy", "gmsh", "vmtk", "snappy_multiregion")}
    assert not any(resolved.values()), resolved


def test_the_two_strategies_are_mutually_exclusive_and_labelled():
    assert STRATEGY_ENGINE_DRIVER != STRATEGY_CANONICAL_LOOP
    run = BuilderDriverRun(job_id="j", engine="snappy", mode="initial")
    assert run.extension().strategy == STRATEGY_ENGINE_DRIVER
    from meshpipeline.agents.builder.loop_policy import BuilderLoopPolicy
    from meshpipeline.contracts.agent_loop import LoopLimits
    pol = BuilderLoopPolicy(engine="cfmesh", mode="initial", limits_=LoopLimits(), executor=None)
    assert pol.extension().strategy == STRATEGY_CANONICAL_LOOP


# fence ordering


# lost ownership stops work


# diagnostics


# model-call accounting


def test_a_path_with_no_provider_call_reports_zero_rounds(tmp_path):
    run = BuilderDriverRun(job_id="j", engine="snappy", mode="retry")
    record = run.finish(exit=LoopExit.terminal_action)
    assert record.tally.rounds == 0 and record.tally.tool_calls == 0
    assert record.extension.plan_calls == 0


# terminal convergence


# marker / readiness integrity


# submission identity: the pass fact
