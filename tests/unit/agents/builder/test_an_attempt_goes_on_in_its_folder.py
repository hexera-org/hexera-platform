# Responsibility: Verify that an attempt whose worker was lost in Opus's turn finds its folder as it was left.
# Boundaries: the builder's preparation; what the turn does then is tests/unit/engineer/test_a_build_goes_on.py.
from __future__ import annotations

import json

import pytest

from meshpipeline.agents.builder import attempt as A
from meshpipeline.engineer import goes_on as GO


@pytest.fixture()
def lost(tmp_path, monkeypatch):
    import meshpipeline.settings.runtime as rtcfg
    monkeypatch.setattr(rtcfg, "WORKSPACE_BASE", tmp_path)
    folder = tmp_path / "job-1" / "generation_1" / "attempt_1"
    (folder / "engineer").mkdir(parents=True)
    (folder / "part.step").write_text("the part")
    (folder / "port_declaration.json").write_text('[{"name": "as Opus set it"}]')
    (folder / "request.txt").write_text("what was asked")
    (folder / "engineer" / "session.json").write_text(json.dumps({
        "messages": [1, 2, 3], "next_build": 2, GO.OPENED: {"cad": str(folder / "part.step")},
        GO.KEY: {"job": "job-1", "attempt": "attempt_1", "over": False}}))
    staged = []
    for name in ("_stage_part", "_setup_workspace", "_stage_declared", "_context_files", "_carry_forward", "_ensure_part"):
        monkeypatch.setattr(A, name, lambda *a, _n=name, **k: staged.append(_n) or (_ for _ in ()).throw(RuntimeError(_n)))
    return folder, staged


STATE = {"execution_generation": 1, "engine": "snappy", "purpose": "external_cfd", "intake_patches": [{"name": "as the user gave it"}]}


@pytest.mark.parametrize("mode", ["initial", "retry"])
def test_the_part_is_not_staged_again_and_what_opus_set_stands(lost, mode):
    folder, staged = lost
    got = A.prepare(STATE, job_id="job-1", mode=mode)
    assert not staged and got.workspace == folder and got.request_txt == "what was asked"
    assert json.loads((folder / "port_declaration.json").read_text()) == [{"name": "as Opus set it"}]


@pytest.mark.parametrize("state", [{"retry_count": 1}, {"execution_generation": 2}])
def test_another_attempt_or_a_run_begun_anew_is_prepared_as_ever(lost, state):
    with pytest.raises(RuntimeError, match="_setup_workspace"):
        A.prepare({**STATE, **state}, job_id="job-1", mode="initial")


def test_how_far_a_turn_came_moves_with_every_call(lost):
    folder, _staged = lost
    run = folder.parent
    left, far = GO.how_far(run, "job-1")
    assert left and GO.how_far(run, "job-1") == (left, far)
    s = json.loads((folder / "engineer" / "session.json").read_text())
    (folder / "engineer" / "session.json").write_text(json.dumps({**s, "messages": [1, 2, 3, 4]}))
    assert GO.how_far(run, "job-1")[1] != far
    assert GO.how_far(run, "another job")[0] is False and GO.how_far(run / "none", "job-1") == (False, "")
