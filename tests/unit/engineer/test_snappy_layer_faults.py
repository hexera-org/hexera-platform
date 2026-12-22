# Responsibility: Verify SNAPPYHEXMESH'S LAYER-STAGE FAULTS ARE MENDED ONCE (mesh hunt, cfd batch 1): a build with layers
#   under the balanced bars (tet check off in the layer stage) that checkMesh finds faults in is built once more with the
#   strict bars - never the same settings twice - and the build with fewer faults is kept and said; no second build
#   without such faults, without layers, or already strict.
# Boundaries: engineer/routes/foam_cfd.SnappyCfd.build with FoamCfd.build faked (no mesher, no customer file).
from __future__ import annotations

import pytest


# ------------------------------------------------------------------------------- snappy's layer-stage faults, once
def _fake_builds(monkeypatch, faults_by_call, strategy=None):
    """FoamCfd.build replaced: each call writes the build's plan and checkMesh record (`faults_by_call[i]` faults) and
    records whether the strict bars were asked for."""
    import json

    from meshpipeline.engineer.routes import foam_cfd as FC
    from meshpipeline.engineer.routes.base import BuildResult
    calls: list[bool] = []

    def build(self, run_dir, build_id, controls, *, stall_s=0):
        out = run_dir / "builds" / build_id
        (out / "case").mkdir(parents=True, exist_ok=True)
        n = faults_by_call[len(calls)]
        calls.append(bool(self.strict_again))
        st = dict(strategy if strategy is not None else {})
        if self.strict_again:
            st["quality"] = "strict"
        (out / "plan.json").write_text(json.dumps({"strategy": st}))
        (out / "case" / "mesh_quality.json").write_text(json.dumps(
            {"fatal": ["incorrectly oriented faces"] * n, "fatal_points": [[1.62808, -0.143875, 0.468548]] * n}))
        return BuildResult(build_id=build_id, ok=True, seconds=10.0, notes=[f"call {len(calls)}"])

    monkeypatch.setattr(FC.FoamCfd, "build", build)
    return calls


def test_snappy_layer_faults_are_built_again_once_with_the_cell_check_on(tmp_path, monkeypatch):
    from meshpipeline.engineer.routes.foam_cfd import SnappyCfd
    calls = _fake_builds(monkeypatch, [1, 0])
    r = SnappyCfd(tmp_path / "p.step").build(tmp_path, "b1", [])
    assert calls == [False, True]                      # the same settings are never sent twice
    assert r.notes[0] == "call 2" and r.seconds == 20.0
    assert "incorrectly oriented faces at (1628.1, -143.9, 468.5) mm" in r.notes[-1]
    assert r.notes[-1].endswith("0 checkMesh fault(s) left")
    assert not (tmp_path / "builds" / "b1_balanced").exists()


def test_a_strict_build_that_is_no_better_leaves_the_first_one(tmp_path, monkeypatch):
    import json

    from meshpipeline.engineer.routes.foam_cfd import SnappyCfd
    calls = _fake_builds(monkeypatch, [1, 1])
    r = SnappyCfd(tmp_path / "p.step").build(tmp_path, "b1", [])
    assert calls == [False, True] and r.notes[0] == "call 1" and "the first build stands" in r.notes[-1]
    plan = json.loads((tmp_path / "builds" / "b1" / "plan.json").read_text())
    assert plan["strategy"].get("quality") != "strict"          # the first build's case is the one kept


@pytest.mark.parametrize("strategy, faults", [({"n_layers": 0}, 1), ({"quality": "strict"}, 1), ({}, 0)])
def test_no_second_build_without_layer_faults_under_the_balanced_bars(tmp_path, monkeypatch, strategy, faults):
    from meshpipeline.engineer.routes.foam_cfd import SnappyCfd
    calls = _fake_builds(monkeypatch, [faults], strategy=strategy)
    r = SnappyCfd(tmp_path / "p.step").build(tmp_path, "b1", [])
    assert calls == [False] and r.notes == ["call 1"]
