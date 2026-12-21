# Responsibility: Verify the shared builder loop is handed the user's notes only off Opus's run (re-audit 9
# reviewer_render D2, wave 10 decision 12): Opus's typed engine with no Opus route is built by the rules plan through
# the same loop, and no builder surface is offered the user's words there.
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from meshpipeline.agents.builder import invoke
from meshpipeline.agents.builder import loop as builder_loop
from meshpipeline.pipeline import opus_run

NOTES = [{"text": "keep the fillet at the root fine"}]


def _loop_kwargs(monkeypatch, state) -> dict:
    seen: dict = {}

    async def fake_tool_loop(messages, workspace, **kwargs):
        seen.update(kwargs)
        return "", []

    monkeypatch.setattr(builder_loop, "_run_tool_loop", fake_tool_loop)
    attempt = SimpleNamespace(messages=[], workspace="/tmp/ws", max_rounds=1, mode="initial", tool_calls=[],
                              engine="gmsh", geometry=None, generation=0)
    asyncio.run(invoke._run_shared_loop(attempt, state, job_id="j", publish=None, timeout_s=60,
                                        provider_call=object()))
    return seen


def test_opus_run_hands_the_loop_no_user_notes(monkeypatch):
    state = {opus_run.RUN_OWNER: opus_run.OWNER_OPUS, "user_notes": list(NOTES)}
    assert opus_run.owns(state)
    assert "user_notes" not in _loop_kwargs(monkeypatch, state)


def test_a_kept_run_still_hands_the_loop_its_notes(monkeypatch):
    state = {opus_run.RUN_OWNER: opus_run.OWNER_KEPT, "user_notes": list(NOTES)}
    assert not opus_run.owns(state)
    assert _loop_kwargs(monkeypatch, state)["user_notes"] == NOTES


def test_a_kept_run_with_no_notes_passes_none(monkeypatch):
    state = {opus_run.RUN_OWNER: opus_run.OWNER_KEPT}
    assert "user_notes" not in _loop_kwargs(monkeypatch, state)
