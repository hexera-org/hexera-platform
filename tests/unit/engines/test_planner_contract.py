# Responsibility: Verify the planner clamps its budget, returns nothing on any failure, and reads its own settings.
from __future__ import annotations

import importlib

import pytest

from meshpipeline.contracts.model_routing import RouteTarget

# Max_cells budget clamp (non-finite / non-positive rejected; excessive clamped)


# Make_mesh_plan failure/parse semantics (optional; None on any failure)


# Config independence from the Builder
#: A chat target, named here rather than read from PLANNER_ROUTE. What these two cases prove is
#: that the planner's sampling comes from PLANNER_* and not from BUILDER_* - a statement about
#: two settings modules, true on every wire format. Reading the live route would make it a
#: statement about whichever provider the planner is pointed at today, and since the OpenAI
#: cutover that provider speaks Responses, for which kwargs_for has no builder at all. Which
#: model serves the planner is asserted in tests/unit/infra/test_invocation_equivalence.py.
_CHAT_TARGET = RouteTarget(provider="deepinfra", model="zai-org/GLM-5.2",
                           account="default", circuit_group="planner")


def test_planner_call_kwargs_read_planner_settings_not_builder():
    import meshpipeline.engines.snappy.settings as pcfg
    from meshpipeline.adapters.model_inference.call_kwargs import kwargs_for, spec_for
    target = _CHAT_TARGET
    pk = kwargs_for(target, spec_for("planner"))
    # Nothing is shared with the builder any more - each role's kwargs are built fresh, so the
    # builder's call can neither alias nor mutate the planner's, even on the same target.
    bk = kwargs_for(target, spec_for("builder"))
    assert pk is not bk and pk["extra_body"] is not bk["extra_body"]
    assert set(pk) >= {"model", "temperature", "max_tokens", "top_p", "extra_body"}
    # the VALUES are the planner's own, sourced from PLANNER_* (a builder-temp mutation would break this)
    assert pk["temperature"] == pcfg.PLANNER_TEMPERATURE
    assert pk["max_tokens"] == pcfg.PLANNER_MAX_TOKENS
    assert pk["top_p"] == pcfg.PLANNER_TOP_P
    assert pk["extra_body"]["min_p"] == pcfg.PLANNER_MIN_P
    # `model` comes from the RESOLVED TARGET now, not from PLANNER_MODEL: the route says which
    # model serves the planner, and PLANNER_MODEL only seeds that route's primary.
    assert pk["model"] == target.model


def test_planner_kwargs_follow_a_distinct_planner_temperature(monkeypatch):
    import meshpipeline.engines.snappy.settings as pcfg
    from meshpipeline.adapters.model_inference.call_kwargs import kwargs_for, spec_for
    monkeypatch.setenv("PLANNER_TEMPERATURE", "0.71")
    importlib.reload(pcfg)
    try:
        kw = kwargs_for(_CHAT_TARGET, spec_for("planner"))
        assert kw["temperature"] == pytest.approx(0.71)
    finally:
        monkeypatch.delenv("PLANNER_TEMPERATURE", raising=False)
        importlib.reload(pcfg)


def test_changing_builder_temperature_does_not_change_the_planner(monkeypatch):
    import meshpipeline.agents.builder.settings as bcfg
    import meshpipeline.engines.snappy.settings as pcfg
    monkeypatch.setenv("BUILDER_TEMPERATURE", "1.7")
    _b = importlib.reload(bcfg)
    _p = importlib.reload(pcfg)
    try:
        assert _b.BUILDER_TEMPERATURE == pytest.approx(1.7)
        assert _p.PLANNER_TEMPERATURE == pytest.approx(0.3)   # unmoved
    finally:
        monkeypatch.delenv("BUILDER_TEMPERATURE", raising=False)
        importlib.reload(bcfg)
        importlib.reload(pcfg)


def test_changing_planner_temperature_does_not_change_the_builder(monkeypatch):
    import meshpipeline.agents.builder.settings as bcfg
    import meshpipeline.engines.snappy.settings as pcfg
    monkeypatch.setenv("PLANNER_TEMPERATURE", "0.9")
    _p = importlib.reload(pcfg)
    try:
        assert _p.PLANNER_TEMPERATURE == pytest.approx(0.9)
        assert bcfg.BUILDER_TEMPERATURE == pytest.approx(0.3)   # unmoved (not reloaded, not coupled)
    finally:
        monkeypatch.delenv("PLANNER_TEMPERATURE", raising=False)
        importlib.reload(pcfg)


def test_out_of_range_planner_temperature_raises_at_import(monkeypatch):
    import meshpipeline.engines.snappy.settings as pcfg
    from meshpipeline.settings.env import ConfigurationError
    monkeypatch.setenv("PLANNER_TEMPERATURE", "3.0")
    with pytest.raises(ConfigurationError):
        importlib.reload(pcfg)
    monkeypatch.delenv("PLANNER_TEMPERATURE", raising=False)
    importlib.reload(pcfg)


# Structural - the planner writes no PipelineState and has no state authority
