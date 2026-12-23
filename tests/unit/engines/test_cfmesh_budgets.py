# Responsibility: Pin LAD-cfd-32 (a plan that cannot fit the machine's memory is not started) and that cfMesh has no clock
# of its own: a mesher that keeps showing progress is never stopped, a rescue's optimiser that stops improving is.
from __future__ import annotations

import json

import pytest

from meshpipeline.engines.cfmesh import budgets as B
from meshpipeline.engines.cfmesh import native as N


def test_a_plan_that_cannot_fit_the_machine_is_not_started():
    stop = B.memory_stop(17_542_437, allowed_gib=18.0)                 # the lab wing on an 18 GB slot
    assert stop and stop["rule"] == "LAD-cfd-32" and stop["need_gib"] > 40
    assert "more than the 18 GB this machine has" in stop["words"]
    assert B.memory_stop(2_000_000, allowed_gib=32.0) is None         # 5 GiB on a 32 GiB machine fits
    assert B.memory_stop(None, allowed_gib=8.0) is None               # no plan: nothing is guessed


def _case(ws, cells: int):
    (ws / "system").mkdir(parents=True, exist_ok=True)
    (ws / "system" / "meshDict").write_text('surfaceFile "geom.stl";\nmaxCellSize 0.1;\n')
    (ws / "system" / "run_plan.json").write_text(json.dumps({"estimated_cells": cells}))
    return ws


@pytest.mark.parametrize("cells", [1, 100_000_000])
def test_the_mesher_gets_the_machines_wall_whatever_its_plan(tmp_path, monkeypatch, cells):
    """No clock from the plan's cells: a small plan's mesher may run as long as a big one's while it shows progress."""
    ws = _case(tmp_path / "case", cells)
    monkeypatch.setattr(B, "memory_stop", lambda *_a, **_k: None)
    seen: list = []

    class _Done:
        returncode = 1
    monkeypatch.setattr(N, "run_guarded", lambda argv, **k: seen.append(k) or _Done())
    out = N._run_cartesian_mesh_local(ws, bashrc="/nowhere/bashrc", timeout=72_000)
    assert len(seen) == 1 and 71_900 < seen[0]["timeout"] <= 72_000 and seen[0]["stall_s"]
    assert "budget_tripped" not in out


def test_a_run_not_started_for_memory_moves_the_ladder_on_with_its_words():
    from tests.unit.agents.intake import kept_part as KP

    from meshpipeline.pipeline import opus_run
    from meshpipeline.pipeline.engine_fallback import classify
    words = "a mesh of about 17.5 million cells needs about 44 GB of memory, more than the 18 GB this machine has"
    # the ladder is a kept route's: a 2D external flow round a section on cfMesh, with its upload, the owner read by
    # opus_run.owner_of (re-audit 8 tests ROUTE 23)
    state = {"job_id": "j", "engine": "cfmesh", "purpose": "conjugate_heat_transfer", "input_kind": "body-surface",
             "dimensionality": "3D", "geometry": {"ref": KP.upload_ref("section.ecxml")},
             "intake_patches": [{"name": "body", "type": "wall"}, {"name": "farfield", "type": "farfield"},
                                {"name": "frontAndBack", "type": "empty"}],
             "executor_success": False, "executor_failed_gate": "finalize",
             "executor_failure_cause": "engine_crashed",
             "executor_failure_facts": {"stepped_aside": True, "reason": words, "early_stop": True,
                                        "deterministic": True, "meshers_started": 0}}
    assert opus_run.owner_of(state) == opus_run.OWNER_KEPT
    f = classify({**state, opus_run.RUN_OWNER: opus_run.OWNER_KEPT})
    assert f is not None and f.stepped_aside and words in f.reason


def test_a_plan_past_the_machine_is_not_started_and_reads_as_out_of_memory(tmp_path, monkeypatch):
    ws = _case(tmp_path / "case", 17_542_437)
    monkeypatch.setattr(B, "machine_gib", lambda: 18.0)
    called = []
    monkeypatch.setattr(N, "run_guarded", lambda *a, **k: called.append(a))
    out = N._run_cartesian_mesh_local(ws, bashrc="/nowhere/bashrc", timeout=3600)
    assert called == []                                                # nothing started
    assert out["out_of_memory"] is True and out["early_stop"]["rule"] == "LAD-cfd-32"
    assert out["used_gib"] > 40
