"""AILOOP-11: where Opus is asked from in a sheet's run - no switch, the model's role, where the run is made, what it is
handed, and how a round is read."""
from __future__ import annotations

import json

import pytest

from meshpipeline.engines import shell_ai_fix as SAF
from meshpipeline.engines import shell_ai_settings as S


# ------------------------------------------------------------------------------------------------ who fixes
def _key(monkeypatch, value: str) -> None:
    """The key of the model a shell run asks, held by this process or not ("")."""
    import meshpipeline.settings.providers as provcfg
    monkeypatch.setattr(provcfg, provcfg.LLM_PROVIDER_KEY_ENV[S.SHELL_FIXER_ROUTE.primary.provider], value)


def test_there_is_no_switch_and_the_retired_names_say_so():
    from meshpipeline.settings.inventory import ROUTE_MATRIX, all_vars, retired_reason
    every = {v.name: v for v in all_vars()}
    assert not [n for n in every if n.startswith("SHELL_AI_FIX")]
    assert "nothing to switch" in str(retired_reason("SHELL_AI_FIX"))
    assert every["SHELL_FIXER_EFFORT"].default == "medium"
    row = next(r for r in ROUTE_MATRIX if r[0] == "shell_fixer")
    assert row[1:4] == ("SHELL_FIXER", "openai", "gpt-5.6-terra")


def test_the_role_has_its_own_route_and_call_spec():
    from meshpipeline.adapters.model_inference.call_kwargs import spec_for
    assert S.SHELL_FIXER_ROUTE.primary.provider == "openai"
    assert S.SHELL_FIXER_ROUTE.primary.model == "gpt-5.6-terra"
    assert spec_for("shell_fixer") is not None


def test_a_run_is_started_so_that_opus_can_be_asked_wherever_the_key_is(monkeypatch):
    argv = ["python", "-m", "meshpipeline.engines.shell_run", "ws", "step"]
    _key(monkeypatch, "")
    assert SAF.no_key() and SAF.placed(argv) is None         # nobody to ask: the run is as it always was
    _key(monkeypatch, "sk-test-not-a-key")
    assert SAF.no_key() == "" and SAF.placed(argv) == ["python", "-m", SAF.ENTRY, "meshpipeline.engines.shell_run", "ws", "step"]
    assert SAF.placed(["python", "-m", "meshpipeline.engines.fea_driver", "ws"]) is None


def test_a_sheet_opus_drives_is_started_so_that_its_spots_are_opus_s_to_fix(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from meshpipeline.engineer.routes import base, sheet_fea
    seen: list = []
    monkeypatch.setattr(base, "run_child", lambda mod, args, **k: (seen.append([mod, *args]), (1, 0.1, "stopped"))[1])
    for key, start in (("sk-test-not-a-key", [SAF.ENTRY, sheet_fea.MODULE]), ("", [sheet_fea.MODULE])):
        _key(monkeypatch, key)
        sheet_fea.build(SimpleNamespace(cad="a.step", k=1.0, name="gmsh"), tmp_path, "b1", [], stall_s=1.0)
        assert seen[-1][:-1] == start


def test_the_hand_over_names_the_job_and_its_owner(monkeypatch, tmp_path):
    _key(monkeypatch, "sk-test-not-a-key")
    SAF.hand_over(tmp_path, job_id="j1", owner="u1")
    assert SAF.read(tmp_path) == {"job_id": "j1", "owner": "u1"}
    assert SAF.read(tmp_path / "nowhere") == {}


@pytest.mark.parametrize("entered, installed, key, can", [(True, True, "sk-test-not-a-key", True), (False, True, "sk-test-not-a-key", False),
                                                          (True, False, "sk-test-not-a-key", False), (True, True, "", False)])
def test_opus_can_be_asked_only_from_a_run_started_for_it(monkeypatch, entered, installed, key, can):
    from meshpipeline.contracts import model_inference as mi
    _key(monkeypatch, key)
    monkeypatch.setattr(SAF, "ENTERED", [entered])
    monkeypatch.setattr(SAF, "NOT_INSTALLED", [""])
    monkeypatch.setattr(mi, "router_installed", lambda: installed)
    assert SAF.ready() is can


def test_an_answer_is_read_from_the_call_or_from_the_text():
    from meshpipeline.contracts.model_inference import ModelRoundResult, ToolCallRequest
    calls = (ToolCallRequest(id="1", name="fix_spot", arguments=json.dumps({"how": "again"})),)
    assert SAF.answer(ModelRoundResult(tool_calls=calls), "fix_spot")[0] == {"how": "again"}
    assert SAF.answer(ModelRoundResult(assistant_text='so: {"how": "again"}'), "fix_spot")[0] == {"how": "again"}
    assert SAF.answer(None, "fix_spot") == (None, "")
