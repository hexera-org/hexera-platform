# Responsibility: cfMesh keeps its feature edges on every surface it meshes (the wrap rung's skin, meshed without them, is gone).
from __future__ import annotations

import subprocess

from meshpipeline.engines.cfmesh import cfmesh_runner as R


def _ws(tmp_path):
    (tmp_path / "geom.stl").write_text("solid wall\nendsolid wall\n")
    return tmp_path


def _feature_edges_ran(monkeypatch) -> list:
    calls: list = []

    def fake(cmd, cwd=None, **_kw):
        calls.append(cmd)
        if "surfaceFeatureEdges" in " ".join(cmd):
            (R.Path(cwd) / "geom.fms").write_text("fms")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(R, "run_guarded", fake)
    return calls


def test_a_surface_keeps_its_feature_edges(tmp_path, monkeypatch):
    ws = _ws(tmp_path)
    calls = _feature_edges_ran(monkeypatch)
    assert R._to_fms(ws, 30.0, "/x/bashrc") == "geom.fms"
    assert any("surfaceFeatureEdges -angle 30" in " ".join(c) for c in calls)


def test_the_case_reads_the_surface_it_was_given(tmp_path, monkeypatch):
    ws = _ws(tmp_path)
    _feature_edges_ran(monkeypatch)
    prep = R.prepare_surface_internal(ws, surfaces_src={"wall": str(_tri(tmp_path))})
    assert prep["surface_file"] == "geom.fms"


def _tri(tmp_path):
    p = tmp_path / "src_wall.stl"
    p.write_text("solid wall\nfacet normal 0 0 1\n outer loop\n  vertex 0 0 0\n  vertex 1 0 0\n  vertex 0 1 0\n"
                 " endloop\nendfacet\nendsolid wall\n")
    return p
