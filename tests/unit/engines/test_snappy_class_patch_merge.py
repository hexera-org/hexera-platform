# Responsibility: Verify the external snappyHexMesh case merges no patches: a surface's named solids (even ones named
# like the old layer policy's <wall>_thin class regions, which no caller makes any more) stay the user's own patches,
# a re-plan leaves no stale createPatchDict behind, and the native run calls createPatch only when a dict exists.
from __future__ import annotations

from pathlib import Path

from meshpipeline.engines.snappy import snappy_runner as R

_ANALYSIS = {"bbox_min": [0.0, -0.3, -0.3], "bbox_max": [0.1, 0.3, 0.3], "L": 0.1,
             "extent": [0.1, 0.6, 0.6]}
_REC = {"base_cell": 0.02, "surface_level": [3, 3], "feature_level": 4, "afford_level": 5,
        "distance_bands": [(0.04, 3), (0.12, 2)], "resolve_feature_angle": 30.0}


def _render(tmp_path: Path, regions):
    ws = tmp_path / "case"
    (ws / "system").mkdir(parents=True, exist_ok=True)
    summary = R.render_snappy_case(
        ws, surface_name="body", feature_file="body.eMesh", analysis=_ANALYSIS,
        recommendation=_REC, domain_min=[-1.0, -2.0, -2.0], domain_max=[2.0, 2.0, 2.0],
        strategy={"n_layers": 4}, surface_regions=regions)
    return ws, summary


def test_real_cad_solids_are_never_merged(tmp_path):
    ws, summary = _render(tmp_path, ["body", "body_thin", "fluid"])
    assert not (ws / "system" / "createPatchDict").exists()
    assert "merged_regions" not in summary


def test_a_plain_wall_authors_no_merge(tmp_path):
    ws, summary = _render(tmp_path, None)
    assert not (ws / "system" / "createPatchDict").exists()
    assert "merged_regions" not in summary


def test_a_replan_leaves_no_stale_merge_behind(tmp_path):
    ws = tmp_path / "case"
    (ws / "system").mkdir(parents=True)
    (ws / "system" / "createPatchDict").write_text("patches ();\n")
    _render(tmp_path, None)
    assert not (ws / "system" / "createPatchDict").exists()


def test_the_native_run_merges_only_when_the_dict_exists(tmp_path, monkeypatch):
    from meshpipeline.engines.snappy import native as N

    calls: list[str] = []

    class _Done:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(cmd, *a, **k):
        # the stage command is the last element of ["bash", "-lc", "source ...; <cmd>"]
        line = cmd[-1] if isinstance(cmd, (list, tuple)) else str(cmd)
        calls.append(line)
        ws = Path(k.get("cwd") or tmp_path)
        (ws / "constant" / "polyMesh").mkdir(parents=True, exist_ok=True)
        for f in ("points", "faces", "owner", "neighbour", "boundary"):
            (ws / "constant" / "polyMesh" / f).write_text("x\n")
            for k in "123" if "snappyHexMesh" in str(cmd[-1]) else "":       # (each stage writes a time of its own)
                (ws / k / "polyMesh").mkdir(parents=True, exist_ok=True)
                (ws / k / "polyMesh" / f).write_text("x\n")
        return _Done()

    monkeypatch.setattr(N, "run_guarded", fake_run)
    monkeypatch.setattr(N, "_foam_version", lambda *a, **k: "v2412")
    monkeypatch.setattr(N, "_rank_count", lambda: 1)          # the serial branch
    ws = tmp_path / "case"
    (ws / "system").mkdir(parents=True)

    N._run_snappy_local(ws)
    assert any("snappyHexMesh" in c for c in calls), calls
    assert not any("createPatch" in c for c in calls), "merged with nothing to merge"

    (ws / "system" / "createPatchDict").write_text("patches ();\n")
    calls.clear()
    N._run_snappy_local(ws)
    order = [c.split()[0] if "createPatch" not in c else "createPatch" for c in calls]
    assert "createPatch" in order
    assert order.index("createPatch") > max(i for i, c in enumerate(calls) if "snappyHexMesh" in c), \
        "createPatch must run AFTER snappyHexMesh - it merges the patches the layers needed"
