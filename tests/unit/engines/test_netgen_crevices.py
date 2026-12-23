"""Netgen's cells sized by the passages, not by a slit or a wedge's tip (mesh hunt, 22 Dec): engines/netgen/plan.py and
engines/netgen/staging.close_crevices."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from meshpipeline.cad.stl_io import read_stl_corners, write_stl_binary
from meshpipeline.engines.netgen import plan as P
from meshpipeline.engines.netgen import staging


def _tube(radius: float, narrow: dict[float, int]) -> dict:
    """make_plan's inputs for a 0.2 m tube of that radius, some of its wall points reading a narrower half width."""
    a, x = np.meshgrid(np.linspace(0, 2 * np.pi, 24, endpoint=False), np.linspace(0, 0.2, 50))
    pts = np.column_stack([x.ravel(), radius * np.cos(a).ravel(), radius * np.sin(a).ravel()])
    i = np.arange(24 * 49).reshape(49, 24)
    j = np.roll(i, -1, axis=1)
    faces = np.concatenate([np.stack([i, j, j + 24], axis=-1), np.stack([i, j + 24, i + 24], axis=-1)]).reshape(-1, 3)
    r, k = np.full(len(pts), radius), 300
    for half, n in narrow.items():
        r[k:k + n] = half
        k += n
    return {"wall_points": pts, "wall_faces": faces, "radius": r, "port_diameters": [2 * radius], "volume": np.pi * radius ** 2 * 0.2,
                "wall_area": 2 * np.pi * radius * 0.2, "walls": ["wall"], "layers": 5, "cell_limit": 8_000_000}


def test_a_slit_does_not_size_the_layers_nor_ask_for_more_cells_than_the_budget():
    clean, slit = P.make_plan(**_tube(0.01, {})), P.make_plan(**_tube(0.01, {1e-6: 90}))
    assert slit["h_narrow_m"] == pytest.approx(clean["h_narrow_m"])
    assert slit["layer_stack_m"] == pytest.approx(clean["layer_stack_m"])
    assert slit["h_min_m"] > 5 * 2e-6 / (P.CELLS_ACROSS * P.EDGE_PER_H)
    assert len(slit["notes"]) == 1 and "0.002 mm wide" in slit["notes"][0]


def test_a_slit_the_budget_pays_for_is_meshed_as_it_asks():
    plan = P.make_plan(**_tube(0.01, {4e-4: 3}))
    assert min(plan["sizes"]) == pytest.approx(8e-4 / (P.CELLS_ACROSS * P.EDGE_PER_H)) and not plan["notes"]


def test_a_narrow_passage_that_holds_part_of_the_flow_keeps_its_cells():
    # a branch a quarter as wide on a fifth of the wall is a passage, whatever it costs
    plan = P.make_plan(**_tube(0.01, {2.5e-3: 240}))
    assert min(plan["sizes"]) == pytest.approx(5e-3 / (plan["cells_across"] * P.EDGE_PER_H))
    assert plan["h_narrow_m"] == pytest.approx(min(plan["sizes"]))


def test_the_plan_reads_each_passage_on_its_own_wall(tmp_path, monkeypatch):
    # (engines/radius_field: read within a whole radius, one slit of a bore sized the bore)
    from meshpipeline.engines import passage
    asked = {}

    def field(*_a, **kw):
        asked.update(kw)
    monkeypatch.setattr(passage, "staged_passage_field", field)
    monkeypatch.setattr(staging, "read_staging", lambda ws: {"wall_name": "wall"})
    monkeypatch.setattr(staging, "staged_triangles", lambda ws: ({}, np.zeros((4, 3, 3))))
    monkeypatch.setattr(staging, "staged_patch_files", lambda ws, rec: {})
    assert P.plan_staged(tmp_path, [], layers=5) is None and asked["own_passage"] is True


def _staged(ws: Path, slit: float) -> None:
    """A square duct 50 x 10 x 10 mm with a slit of that width going 5 mm into its wall, as the staging leaves a build."""
    M = pytest.importorskip("manifold3d")
    m = (M.Manifold.cube((0.05, 0.01, 0.01)) + M.Manifold.cube((slit, 0.004, 0.006)).translate((0.02, 0.003, 0.009))
         ).to_mesh64()
    t = np.asarray(m.vert_properties)[:, :3][np.asarray(m.tri_verts).astype(int)]
    lo, hi = (np.abs(t[:, :, 0]) < 1e-12).all(axis=1), (np.abs(t[:, :, 0] - 0.05) < 1e-12).all(axis=1)
    stls = {}
    for name, own in (("inlet", lo), ("outlet", hi), ("tube wall", ~(lo | hi))):
        stls[name] = str(ws / f"{name}.stl")
        write_stl_binary(ws / f"{name}.stl", t[own])
    staging.write_fluid_boundary(ws / staging.FLUID_BOUNDARY, {"stls": stls}, "tube wall")
    (ws / staging.STAGING_FACT).write_text(json.dumps({
        "wall_name": "tube wall", "stls": {("wall" if k == "tube wall" else k): Path(v).name for k, v in stls.items()},
        "openings": {"inlet": {"flow_area": 1e-4}, "outlet": {"flow_area": 1e-4}}}))


def _top(ws: Path) -> list[float]:
    """How high the wall goes in what Netgen reads and in what the plan is measured on."""
    rec = staging.read_staging(ws)
    return [float(staging.staged_triangles(ws)[0]["tube wall"][:, :, 2].max()),
            float(read_stl_corners(staging.staged_patch_files(ws, rec)["wall"])[:, :, 2].max())]


def test_a_slit_is_shut_when_opus_asks_and_what_was_shut_is_told(tmp_path):
    _staged(tmp_path, 1e-5)
    assert _top(tmp_path) == pytest.approx([0.015, 0.015])
    said = staging.close_crevices(tmp_path)
    assert said.startswith("1 crevice at most 0.01 mm wide shut")
    assert max(_top(tmp_path)) < 0.01005
    assert read_stl_corners(tmp_path / "tube wall.stl")[:, :, 2].max() == pytest.approx(0.015)     # (the staged one stands)


def test_a_wider_slit_is_shut_only_at_the_width_given(tmp_path):
    _staged(tmp_path, 4e-4)
    with pytest.raises(RuntimeError, match="none under 0.226 mm wide"):
        staging.close_crevices(tmp_path)
    assert max(_top(tmp_path)) == pytest.approx(0.015)
    assert "0.4 mm wide shut" in staging.close_crevices(tmp_path, 5e-4) and max(_top(tmp_path)) < 0.0105


def test_a_cut_netgen_could_not_read_is_not_taken(tmp_path, monkeypatch):
    from meshpipeline.cad import crevices
    _staged(tmp_path, 1e-5)
    real = crevices.shut

    def torn(*a, **kw):
        got = real(*a, **kw)
        got["solids"]["tube wall"] = got["solids"]["tube wall"][1:]
        return got
    monkeypatch.setattr(crevices, "shut", torn)
    with pytest.raises(RuntimeError, match=r"3 edges of the wall would not join two triangles \(0 now\)"):
        staging.close_crevices(tmp_path)
    assert max(_top(tmp_path)) == pytest.approx(0.015)


def test_the_staging_shuts_nothing_by_itself():
    import inspect
    assert "crevice" not in inspect.getsource(staging.stage_declared)
