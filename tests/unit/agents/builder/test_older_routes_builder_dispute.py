# Responsibility: Verify a kept route's dispute rebuild offers submit_mesh's per-flag declaration (flag_responses) -
#                 the property submit_mesh requires on that build - and an ordinary build is offered the plain roster.
# Boundaries: the builder tool loop's offered tools (agents/builder/loop._run_tool_loop -> tools._active_tools); the
#             model is a stub that ends its turn at once.
from __future__ import annotations

import asyncio
from pathlib import Path

import meshpipeline.agents.builder.loop as bl
from meshpipeline.contracts.model_inference import ModelRoundResult, ProviderAttemptInfo

_DISPUTE = {"flags": [{"x": 0.0, "y": 0.0, "z": 0.0, "note": "the wall is coarse here"},
                      {"x": 1.0, "y": 0.0, "z": 0.0, "note": "and here"}],
            "comment": "refine these"}


def _offered_submit(tmp_path: Path, monkeypatch, **loop_kw) -> dict:
    monkeypatch.setattr("meshpipeline.agents.builder.context_prep._count_message_tokens", lambda _m: 0)
    seen: list = []

    async def _provider(*, messages, tools, **_kw):
        seen.append(tools)
        return ModelRoundResult(tool_calls=(), assistant_text="", finish_reason="stop",
                                provider=ProviderAttemptInfo(1, "p", "m"))

    asyncio.run(bl._run_tool_loop([{"role": "system", "content": "s"}], Path(tmp_path), job_id="j", user_id="u",
                                  max_rounds=1, engine="cfmesh", loop_timeout=60, provider_call=_provider,
                                  **loop_kw))
    assert seen, "the model was never asked"
    return next(t for t in seen[0] if t["function"]["name"] == "submit_mesh")


def test_a_dispute_rebuild_is_offered_the_per_flag_declaration(tmp_path, monkeypatch):
    submit = _offered_submit(tmp_path, monkeypatch, user_dispute=_DISPUTE)
    params = submit["function"]["parameters"]
    assert "flag_responses" in params["properties"] and "flag_responses" in params["required"]
    assert "Exactly 2 entries" in params["properties"]["flag_responses"]["description"]


def test_an_ordinary_build_keeps_the_plain_submit(tmp_path, monkeypatch):
    submit = _offered_submit(tmp_path, monkeypatch)
    params = submit["function"]["parameters"]
    assert "flag_responses" not in params.get("properties", {})
    assert "notes_remark" not in params.get("properties", {})


def test_notes_and_a_dispute_are_offered_together(tmp_path, monkeypatch):
    submit = _offered_submit(tmp_path, monkeypatch, user_dispute=_DISPUTE, user_notes=[{"text": "keep the fillets"}])
    props = submit["function"]["parameters"]["properties"]
    assert "flag_responses" in props and "notes_remark" in props
