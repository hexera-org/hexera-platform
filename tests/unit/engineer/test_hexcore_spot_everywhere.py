"""The spot stop inside a part, on several spaces, with no place named by gmsh, and seen by Opus without asking
(Areen, 22 Dec): engines/bodyfit/spot_fill, internal_run, engineer/routes/hexcore_spot."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer.routes import hexcore_spot as SC
from meshpipeline.engineer.routes.hexcore_internal import HexCoreInternal
from meshpipeline.engines.bodyfit import bodyfit_mesh as BM
from meshpipeline.engines.bodyfit import internal_plan as IP
from meshpipeline.engines.bodyfit import internal_run as IR
from meshpipeline.engines.bodyfit import plan as P
from meshpipeline.engines.bodyfit import spot_fill as SF

PLAN = {"wall_m": 0.004, "layers": 5, "first_m": 0.0002, "layer_growth": 1.2}


def _box(at=(0.0, 0.0, 0.0), side=(48.0, 48.0, 48.0), n: int = 8):
    V, T, m = [], [], 0
    for ax in range(3):
        u, v = [k for k in range(3) if k != ax]
        for end in (0.0, side[ax]):
            for i in range(n):
                for j in range(n):
                    q = np.zeros((4, 3))
                    q[:, ax] = end
                    q[:, u] = np.array([i, i + 1, i + 1, i]) * side[u] / n
                    q[:, v] = np.array([j, j, j + 1, j + 1]) * side[v] / n
                    for t in (q[[0, 1, 2]], q[[0, 2, 3]]):
                        out = np.cross(t[1] - t[0], t[2] - t[0])[ax] * (1.0 if end else -1.0) > 0
                        V.append(t if out else t[::-1])
                        T.append([m, m + 1, m + 2])
                        m += 3
    X, inv = np.unique((np.concatenate(V) + at).round(9), axis=0, return_inverse=True)
    return X, inv.reshape(-1)[np.array(T)]


def _together(*parts):
    X, T, n = [], [], 0
    for x, t in parts:
        X.append(x)
        T.append(t + n)
        n += len(x)
    return np.concatenate(X), np.concatenate(T)


def test_a_stop_gmsh_named_nothing_of_names_only_a_gap_with_no_room_for_a_cell(tmp_path):
    # two blocks 0.5 mm apart in a big box: the slot between them, not the blocks' own sharp edges, nor the thin plate
    # standing free (its two sides are close through the solid, not through the air)
    far = _box((-200, -200, -200), (500, 500, 500), 6)
    X, T = _together(far, _box(), _box((48.5, 0, 0)), _box((0, 120, 0), (48, 8.0, 48)))
    at = np.array([p for p, _g, _c in SF.narrow_gaps(X, T)])
    assert all(g < c for _p, g, c in SF.narrow_gaps(X, T)) and SF.narrow_gaps(X, T)[0][1] == pytest.approx(0.5)
    assert abs(at[0][0] - 48.25) < 0.3 and at[0][1] < 49
    assert not ((at[:, 1] > 119) & (at[:, 1] < 129) & (np.abs(at[:, 0] - 24) < 20) & (np.abs(at[:, 2] - 24) < 20)).any()
    # (the same with every normal turned round)
    assert np.allclose(SF.narrow_gaps(X, T[:, ::-1])[0][0][0], at[0][0], atol=0.51)
    # a body with room round it: no gap is narrow
    assert SF.narrow_gaps(*_together(far, _box())) == []
    rec: dict = {}
    SF.name_a_place(tmp_path, PLAN, rec, X, T)
    assert rec["fill_points_mm"] and rec["fill_place"]["suspected"] and (tmp_path / SF.FILL_SURFACE).is_file()
    named = {"fill_points_mm": [[1, 2, 3]]}
    SF.name_a_place(tmp_path, PLAN, named, X, T)
    assert named["fill_points_mm"] == [[1, 2, 3]] and "fill_place" not in named


def test_the_columns_are_built_once(tmp_path, monkeypatch):
    from meshpipeline.engines.bodyfit import prism_layers as PL
    X, T = _box()
    BM._write_stl(tmp_path / "bodyfit_surface.stl", X[T])
    built = PL.build
    calls = []
    monkeypatch.setattr(PL, "build", lambda *a, **k: calls.append(1) or built(*a, **k))
    first = BM.layered_wall(tmp_path, PLAN, {})
    n = len(calls)
    spot = {"id": "C1", "how": "layers", "count": 0, "places": [[24.0, 24.0, 0.0, 9.0, 0.0]]}
    rec: dict = {}
    again = BM.layered_wall(tmp_path, {**PLAN, SF.RESUME: True, SF.FIXES: [spot]}, rec)
    assert len(calls) == n and rec["columns_kept"] and rec["spot_layers"][0]["bare_now"] > 0
    whole = BM.layered_wall(tmp_path, {**PLAN, SF.FIXES: [spot]}, {})
    assert len(calls) > n and np.array_equal(whole.s, again.s) and np.array_equal(whole.points(), again.points())
    assert first.s.max() == 1.0
    # fewer layers there are the first ones of the same columns
    n, two = len(calls), {**spot, "count": 2}
    fewer = BM.layered_wall(tmp_path, {**PLAN, SF.RESUME: True, SF.FIXES: [two]}, {})
    assert len(calls) == n and np.array_equal(fewer.s, first.s) and sorted(set(fewer.counts())) == [2, 3, 4, 5]
    assert np.array_equal(BM.layered_wall(tmp_path, {**PLAN, SF.FIXES: [two]}, {}).counts(), fewer.counts())
    # another plan: other columns, so they are built
    assert SF.kept_stack(tmp_path, {**PLAN, SF.RESUME: True, "layers": 4}) is None


def test_inside_a_part_one_way_is_planned():
    at = {**PLAN, "flow": "internal"}
    assert SF._way(at, "") == "iP" and SF._way(at, "delaunay") == "iP1"
    assert SF._way({**at, "layers": 0}, "") == "iB" and SF._way({**at, "layer_route": "A"}, "") == "iA"
    assert SF.wall_file(at) == "bodyfit_isurface.msh" and HexCoreInternal.fixer is SC


def test_a_space_that_stops_is_fixed_and_the_ones_made_are_kept(tmp_path, monkeypatch):
    spaces = [{"openings": ["a"], "volume_m3": 1.0}, {"openings": ["b"], "volume_m3": 1.0}]
    spec = {**PLAN, "flow": "internal", "wall_name": "wall", "spaces": spaces, "ports": []}
    ran, stops = [], [True]

    def one(sub: Path, _spec, **_k):
        ran.append(sub.name)
        if sub.name == "s2" and stops:
            (sub / SF.KEPT).write_text("{}")
            return {"rc": 1, "bodyfit": {"spot": {"kind": "fill", "why": "no", "at_mm": [], "kept": ["wall"]}}}
        (sub / "constant" / "polyMesh").mkdir(parents=True)
        (sub / "constant" / "polyMesh" / "owner").write_text("x")
        return {"rc": 0, "bodyfit": {"pick": {"route": "iP"}, "built": {"cells": 5}}}

    monkeypatch.setattr(IR, "_run_one", one)
    out = IR.run_spaces(tmp_path, spec, spaces, bashrc="")
    rec = out["bodyfit"]
    assert rec["spot"]["space"] == 2 and rec["spot"]["openings"] == ["b"] and out["rc"] == 1
    assert "surface" not in rec and "space 2 (b) stopped at the fill" in rec["no_mesh_why"]
    stops.clear()
    from meshpipeline.engines.bodyfit import runner as R
    monkeypatch.setattr(R, "_foam", lambda *a, **k: 0)
    monkeypatch.setattr(R, "_check", lambda *a, **k: {"mesh_ok": True, "cells": 10})
    monkeypatch.setattr(R, "_census", lambda *a, **k: {})
    out = IR.run_spaces(tmp_path, {**spec, SF.RESUME: True}, spaces, bashrc="")
    assert ran == ["s1", "s2", "s2"] and out["rc"] == 0 and (tmp_path / "constant/polyMesh/owner").is_file()


def test_finer_cells_inside_are_regions_of_the_plan(tmp_path):
    ws = tmp_path / "builds" / "b1" / "case"
    ws.mkdir(parents=True)
    IP.write_sizes(ws / "sizes.txt", [[0, 0, 0]], [0.004], [0.01])
    plan = {**PLAN, "flow": "internal", "size_file": "sizes.txt", "min_m": 0.002}
    P.write_spec(ws, plan)
    (ws / "bodyfit_isurface.msh").write_text("x")
    for f, d in (("plan.json", plan), ("job.json", {"controls": []}), ("result.json", {}),
                 ("spot.json", {"all_mm": [[10, 0, 0]], "faces": []})):
        (ws.parent / f).write_text(json.dumps(d))
    fix = {"id": "C1", "op": "fix_spot", "base": "b1", "how": "finer_cells", "size_mm": 1.0}
    n = []
    for was, now in (("b1", "b2"), ("b2", "b3")):
        out = tmp_path / "builds" / now
        out.mkdir()
        (out / "job.json").write_text(json.dumps({"controls": []}))
        (out / "spot.json").write_text((ws.parent / "spot.json").read_text())
        f = {**fix, "base": was}
        assert SC.go_on(tmp_path, out, [f], {}) and SC.arm(tmp_path, out, [f], resumed=True) == ""
        spec = P.read_spec(out / "case")
        n.append(len(spec["regions"]))
        (reg,) = spec["regions"]                            # (each build's regions are set from the plan's, not added up)
        assert reg["sphere"][:3] == pytest.approx([0.01, 0, 0]) and reg["m"] == 0.001 and spec["min_m"] == 0.001
        assert len(IP.read_sizes(out / "case" / "sizes.txt")[0]) == 1          # (the plan's own sizes stay)
    assert n == [1, 1]


@pytest.mark.parametrize("fill, shows", [(True, "the surface the fill was given"), (False, "the part's own triangles")])
def test_opus_is_shown_the_spot_without_asking(tmp_path, monkeypatch, fill, shows):
    from meshpipeline.engineer.scene import Scene
    from meshpipeline.engineer.session import EngineerSession
    X, T = _box()
    (tmp_path / "scene").mkdir()
    out = tmp_path / "builds" / "b1"
    (out / "case").mkdir(parents=True)
    np.savez(tmp_path / "scene" / "scene.npz", X=X, T=T, F=np.ones(len(T), int), L=np.zeros((0, 3)), Lc=np.zeros(0, int))
    (tmp_path / "scene" / "scene.json").write_text(json.dumps(
        {"faces": [{"id": "F1", "tag": 1, "parts": ["P1"]}], "edges": [], "parts": [{"id": "P1"}],
         "box_mm": [0, 0, 0, 48, 48, 48], "diag_mm": 83.0}))
    if fill:
        np.savez(out / "case" / SF.FILL_SURFACE, X=X, T=T)
    (out / "spot.json").write_text(json.dumps({"kind": "fill", "faces": ["F1"], "wall_cell_mm": 4.0, "places": [
        {"at_mm": [24, 24, 0], "across_mm": 3.0, "face": "F1"}]}))
    s = EngineerSession.__new__(EngineerSession)
    s.dir, s.t, s.s = tmp_path, {}, {"engine": "bodyfit", "looks": {}, "turns": []}
    s.routes, s.scene = {"bodyfit": type("R", (), {"fixer": SC})()}, Scene(tmp_path / "scene" / "scene.json")
    pics: list[str] = []
    seen = s._spot_pictures("b1", pics)
    assert len(pics) == len(seen) == 2 and shows in seen[1]["shows"] and all(p.startswith("data:image/png") for p in pics)
    assert len(list((tmp_path / "pictures").glob("*.png"))) == 2


def test_bodies_that_only_touch_are_given_to_gmsh_apart():
    A, B = _box(), _box((48.0, 48.0, 0.0))                       # (they meet along one edge)
    X, T = _together(A, B, _box((200, 0, 0)))
    X, inv = np.unique(X, axis=0, return_inverse=True)
    T = inv.reshape(-1)[T]
    at = BM.bodies(T)
    n = len(A[1])
    assert at.max() == 2 and [set(at[k * n:(k + 1) * n]) for k in range(3)] == [{0}, {1}, {2}]


def test_hxt_fills_round_several_bodies(tmp_path):
    gmsh = pytest.importorskip("gmsh")
    X, T = _together(_box(n=3), _box((60, 0, 0), n=3), _box((0, 70, 0), n=3))
    far = _box((-60, -60, -60), (220, 220, 220), 5)
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("v")
        X, T = _together((X, T), far)
        tags = BM.add_bodies(gmsh, X, T)
        gmsh.model.geo.addVolume([gmsh.model.geo.addSurfaceLoop(tags)])
        gmsh.model.geo.synchronize()
        gmsh.option.setNumber("Mesh.Algorithm3D", 10)
        gmsh.model.mesh.generate(3)
        assert len(tags) == 4 and len(gmsh.model.mesh.getElementsByType(4)[0]) > 100
    finally:
        gmsh.finalize()


def test_the_fill_runs_on_the_jobs_cores(monkeypatch):
    from meshpipeline.engines import determinism as det
    monkeypatch.setattr(det, "_GMSH_THREADS", None)
    monkeypatch.setattr(det, "job_cpus", lambda: 16)
    assert BM._volume_threads({"estimated_cells": 9_000_000}) == 8 and BM._volume_threads({"estimated_cells": 900}) == 1
    monkeypatch.setattr(det, "_GMSH_THREADS", 1)
    assert BM._volume_threads({"estimated_cells": 9_000_000}) == 1


def test_every_failing_place_is_counted_carried_and_fixed(tmp_path):
    ws = tmp_path / "builds" / "b1" / "case"
    ws.mkdir(parents=True)
    X, T = _box(n=4)
    BM._write_stl(ws / "bodyfit_surface.stl", X[T])
    P.write_spec(ws, PLAN)
    (ws.parent / "plan.json").write_text(json.dumps(PLAN))
    np.savez(tmp_path / "scene.npz", X=X, T=T, F=np.where(X[T][:, :, 2].max(axis=1) == 0, 1, 2))
    (tmp_path / "scene.json").write_text(json.dumps({"faces": []}))
    # 500 places in 20 spots far apart, then 200 of them left
    spots = np.array([[100.0 * i, 0, 0] for i in range(20)])
    at = (spots[:, None] + np.random.default_rng(1).uniform(-2, 2, (1, 25, 3))).reshape(-1, 3)
    told = []
    for n in (500, 200):
        record: dict = {}
        SF._stop(ws, PLAN, record, "fill", "no", at[:n], [])
        assert record["spot"]["count"] == n and len(record["spot"]["at_mm"]) == n
        told.append(SC.say(ws.parent, record["spot"], tmp_path / "scene.json"))
    assert [len(t["places"]) for t in told] == [20, 8] and [len(t["all_mm"]) for t in told] == [500, 200]
    whole = SC.say(ws.parent, {"kind": "fill", "why": "no", "count": 500, "at_mm": at.tolist()}, tmp_path / "scene.json")
    assert len(whole["places"]) == 20 and "at 20 spots" in SC.words(whole)
    read = FX.told(whole, SC.step(whole), SC.ways(whole))
    assert read["places_in_all"] == 20 and sum(p["how_many"] for p in read["places"]) >= 250 and "more places" in read["the_rest"]
    for how, more in (("layers", {"count": 0}), ("finer_cells", {"size_mm": 1.0})):
        fix = {"id": "C1", "op": "fix_spot", "base": "b1", "how": how, **more}
        assert SC.arm(tmp_path, ws.parent, [fix], resumed=True) == ""
        spec = P.read_spec(ws)
        if how == "layers":
            assert len(spec["spot_fixes"][0]["places"]) == 500
        else:
            balls = np.array([r["sphere"] for r in spec["regions"]]) * 1e3
            d = np.linalg.norm(at[:, None] - balls[None, :, :3], axis=2) - balls[None, :, 3]
            assert len(balls) == 20 and (d.min(axis=1) <= 0).all()


def test_the_looks_for_a_place_keep_every_one():
    # 150 pairs of triangles, one through the other
    X = np.concatenate([np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [.2, .2, -1], [.3, .2, 1], [.2, .3, 1.0]])
                        + [3.0 * i, 0, 0] for i in range(150)])
    T = np.arange(900).reshape(-1, 3)
    assert len(BM.crossing_spots(X, T, {})) >= 150


def test_thinner_layers_by_gmsh_are_set_place_by_place(tmp_path):
    spec = {**PLAN, SF.FIXES: [{"id": "C1", "how": "layers", "count": 0,
                                                 "places": [[0, 0, 0, 1.0, 0.5], [50, 0, 0, 5.0, 0.2]]}]}
    assert SF._collapse(tmp_path, spec) == "A2"
    X = np.array([[0, 0, 0], [3, 0, 0], [50, 0, 0], [54, 0, 0], [60, 0, 0.0]])
    rec: dict = {}
    assert BM._collapse(tmp_path, X, np.ones(5), rec, np.zeros((0, 3), np.int64)).tolist() == [0.5, 1.0, 0.2, 0.2, 1.0]
    assert rec["spot_layers"][0]["columns"] == 3
    # none, or fewer, at a place: gmsh's extrusion cannot, the column builder can
    for f in ({"count": 0, "places": [[0, 0, 0, 1.0, 0.5], [9, 0, 0, 1.0, 0.0]]}, {"count": 2, "places": [[0, 0, 0, 1.0, 0.0]]}):
        assert SF._collapse(tmp_path, {**spec, SF.FIXES: [{"id": "C1", "how": "layers", **f}]}) == "P"
    r = {"id": "C1", "columns": 5, "of": 90, "tapered": 2, "bare_now": 5, "lower_already": 0, "by_columns": True}
    note = SC.fix_rows([{"id": "C1", "op": "fix_spot", "how": "layers"}], {"layer_shapes": [r]})[0]["note"]
    assert "5 with no layers now" in note and "column by column" in note and "as it was" not in note
