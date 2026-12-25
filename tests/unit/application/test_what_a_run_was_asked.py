# Responsibility: Verify which differences between two workers of one run make what the first one finished count for nothing, and which don't.
# Boundaries: the digest of what a run was asked; that a run goes on by it is tests/integration/test_a_run_goes_on.py.
from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

import meshpipeline.settings.runtime as rtcfg
from meshpipeline.application.run_goes_on import settings_of

ASKED = {"job_id": "j", "engine": "bodyfit", "purpose": "external_cfd", "request_txt": "4 mm on the wall", "user_notes": [{"text": "5 layers"}],
         "engine_params": {"layers": 5}, "intake_patches": [{"name": "wall", "type": "wall"}], "repair_goal": {},
         "geometry": {"local_path": "/disk-a/j/part.step"}, "staged": "{base}/j/geometry/part.step", "execution_generation": 1,
         "pipeline_deadline_epoch": 100.0, "agent_model_configs": {"builder": "one"}, "openfoam_workspace": ""}
SOURCE, READ = SimpleNamespace(sha256="abc", path="/disk-a/part.step", mtime=1), SimpleNamespace(unit="mm", scale_to_metres=0.001)


def _asked(monkeypatch, base="/disk-a", source=SOURCE, read=READ, **other):
    monkeypatch.setattr(rtcfg, "WORKSPACE_BASE", base)
    state = {**copy.deepcopy(ASKED), **other}
    return settings_of({**state, "staged": state["staged"].format(base=base)}, source=source, interpretation=read)


MAY = {
    "another claim": {"execution_generation": 2},
    "a new deadline": {"pipeline_deadline_epoch": 900.0},
    "a deployment that calls other models": {"agent_model_configs": {"builder": "two"}},
    "where the part lies on this machine": {"geometry": {"local_path": "/disk-b/j/part.step"}, "base": "/disk-b"},
    "when this machine wrote the file": {"source": SimpleNamespace(sha256="abc", path="/disk-b/part.step", mtime=2)},
    "a field a later version has, that nobody filled": {"a_new_choice": None, "another": [], "one_more": False},
}
MUST = {
    "the part": {"source": SimpleNamespace(sha256="abd")},
    "its unit": {"read": SimpleNamespace(unit="inch", scale_to_metres=0.0254)},
    "the mesher": {"engine": "snappy"},
    "the user's words": {"user_notes": [{"text": "8 layers"}]},
    "a mesher's setting": {"engine_params": {"layers": 8}},
    "an opening": {"intake_patches": [{"name": "wall", "type": "inlet"}]},
    "a setting taken away": {"engine_params": {}},
    "a field nobody thought of here": {"a_new_choice": "finer"},
}


@pytest.mark.parametrize("what", MAY)
def test_what_differs_from_one_worker_to_the_next_does_not_count(monkeypatch, what):
    assert _asked(monkeypatch, **MAY[what]) == _asked(monkeypatch)


@pytest.mark.parametrize("what", MUST)
def test_what_is_asked_counts(monkeypatch, what):
    assert _asked(monkeypatch, **MUST[what]) != _asked(monkeypatch)
