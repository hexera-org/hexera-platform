# Opus's script on the triangles a mesher reads (engineer/surface_fix): what is wrong with a surface and where, what a
# script may change, and that every triangle mesher stops at a spot and takes one.
from __future__ import annotations

import json

import numpy as np
import pytest

from meshpipeline.cad.stl_io import write_stl_binary, write_stl_solids
from meshpipeline.engineer import surface_fix as SF
from meshpipeline.sandbox import picture_jail as JAIL


def _box(n: int = 4, at=(0.0, 0.0, 0.0), size: float = 1.0) -> np.ndarray:
    """A closed box of n x n squares a side, as corners (mm), facing out."""
    g = np.linspace(0, 1, n + 1)
    out = []
    for axis in range(3):
        for side in (0.0, 1.0):
            for i in range(n):
                for j in range(n):
                    q = np.array([[g[i], g[j]], [g[i + 1], g[j]], [g[i + 1], g[j + 1]], [g[i], g[j + 1]]])
                    c = np.insert(q, axis, side, axis=1)
                    flip = (side == 0.0) != (axis == 1)
                    for t in ((0, 1, 2), (0, 2, 3)):
                        out.append(c[list(t)][::-1] if flip else c[list(t)])
    return np.array(out) * size + np.array(at)


def _skin(C) -> SF.Skin:
    P, idx = np.unique(np.asarray(C, float).reshape(-1, 3).round(9), axis=0, return_inverse=True)
    return SF.Skin(P, idx.reshape(-1, 3), np.zeros(len(C), dtype=np.int64), ("solid",))


def _what(rows) -> list[str]:
    return [r["what"].split(" (")[0] for r in rows]


def test_a_sound_surface_has_no_faults_and_a_hole_a_crossing_and_a_second_sheet_are_placed():
    C = _box()
    assert SF.faults(_skin(C)) == []
    hole = SF.faults(_skin(C[1:]))
    assert _what(hole) == ["open edges"] and hole[0]["count"] == 3
    assert np.linalg.norm(hole[0]["at"] - C[0].mean(axis=0), axis=1).max() < 0.2
    assert SF.faults(_skin(C[1:]), rims=True) == []
    assert _what(SF.faults(_skin(np.concatenate([C, _box(4, (0.61, 0.13, 0.17))])))) == [
        "pairs of triangles that pass through each other"]
    assert _what(SF.faults(_skin(np.concatenate([C, C[:1] + 0.0, [[C[0][0], C[0][1], [0.3, 0.3, -2.0]]]])), rims=True))[0] \
        == "edges with more than two triangles"


def test_a_stl_is_read_and_written_as_it_was(tmp_path):
    f = tmp_path / "input.stl"
    write_stl_binary(f, _box() * 1e-3)
    s = SF.read(f)
    SF.write(f, s)
    t = SF.read(f)
    assert len(s.P) == 98 and np.allclose(s.P, t.P) and (s.T == t.T).all()
    g = tmp_path / "fluid.stl"
    C = [tuple(map(tuple, t)) for t in _box() * 1e-3]
    write_stl_solids(g, {"wall": C[:100], "inlet": C[100:]})
    s = SF.read(g)
    SF.write(g, s)
    assert SF.read(g).names == ("wall", "inlet") and (SF.read(g).L == s.L).all() and len(s.P) == 98


def test_a_script_may_change_only_its_spot_and_open_nothing():
    was, at = _skin(_box()), np.array([[1.0, 1.0, 1.0]])
    corner = int(np.linalg.norm(was.P - at, axis=1).argmin())
    P = was.P.copy()
    P[corner] -= 0.05
    from dataclasses import replace
    why, said = SF.check(was, replace(was, P=P), at, 0.6)
    assert why == "" and "moved" in said and "volume" in said
    why, _ = SF.check(was, replace(was, P=was.P + [0, 0, 0.01]), at, 0.6)
    assert "outside the spot" in why
    near = np.linalg.norm(was.P[was.T].mean(axis=1) - at, axis=1).argmin()
    why, _ = SF.check(was, replace(was, T=np.delete(was.T, near, axis=0), L=was.L[1:]), at, 0.6)
    assert "open edges" in why
    assert "changed no triangle" in SF.check(was, was, at, 0.6)[0]
    assert "PATCH" in SF.check(was, replace(was, L=was.L[1:]), at, 0.6)[0]


def test_the_same_surface_in_other_triangles_is_not_a_change_elsewhere():
    """A big flat triangle that reaches into the spot may be split anywhere: the surface is where it was."""
    was, fine = _skin(_box(2)), _skin(_box(4))
    why, said = SF.check(was, fine, np.array([[1.0, 1.0, 1.0]]), 0.1)
    assert why == "" and "moved 0 mm" in said


@pytest.mark.skipif(not JAIL.available()[0], reason="no locked box on this machine")
def test_opus_script_runs_in_the_box_on_the_surface_the_mesher_reads(tmp_path):
    f = tmp_path / "case" / "input.stl"
    f.parent.mkdir()
    write_stl_binary(f, _box() * 1e-3)
    b1 = tmp_path / "builds" / "b1"
    b1.mkdir(parents=True)
    (b1 / "spot.json").write_text(json.dumps({"at_mm": [[1, 1, 1]], "all_mm": [[1, 1, 1]], "wall_cell_there_mm": 0.1}))
    fix = {"id": "X2", "op": "fix_spot", "how": "script", "base": "b1",
           "code": "d = np.linalg.norm(NODES - np.array(SPOT['at_mm'][0]), axis=1)\nNODES[d < 0.1] -= 0.04\n"}
    rows: list = []
    SF.scripts(tmp_path, f, [fix], rows)
    assert rows[0]["done"] and "your script" in rows[0]["note"]
    P = SF.read(f).P
    assert np.isclose(np.linalg.norm(P - 0.96, axis=1).min(), 0.0, atol=1e-6)         # (the corner, moved in)
    assert np.linalg.norm(P - 1.0, axis=1).min() > 0.06
    before = f.read_bytes()
    for code, says in (("NODES += 1", "outside the spot"), ("raise ValueError('no')", "ValueError: no"),
                       ("open('/etc/passwd')", "Permission")):
        with pytest.raises(RuntimeError, match=says):
            SF.scripts(tmp_path, f, [{**fix, "code": code}], [])
        assert f.read_bytes() == before


@pytest.mark.skipif(not JAIL.available()[0], reason="no locked box on this machine")
def test_a_script_is_tried_at_the_stop_on_the_surface_that_build_read(tmp_path):
    b1 = tmp_path / "builds" / "b1"
    f = b1 / "case" / "input.stl"
    f.parent.mkdir(parents=True)
    write_stl_binary(f, _box() * 1e-3)
    (b1 / "spot.json").write_text(json.dumps({"at_mm": [[1, 1, 1]], "all_mm": [[1, 1, 1]], "wall_cell_there_mm": 0.1}))
    fix = {"op": "fix_spot", "how": "script", "base": "b1",
           "code": "d = np.linalg.norm(NODES - np.array(SPOT['at_mm'][0]), axis=1)\nNODES[d < 0.1] -= 0.04\nprint('moved', (d < 0.1).sum())"}
    assert SF.CFMESH.try_script(fix, b1) is None            # (that build got to no surface)
    SF.leave(b1, f)
    was = f.read_bytes()
    got = SF.CFMESH.try_script(fix, b1)()
    assert "your script" in got["said"] and "moved 1" in got["said"] and len(got["surface"][1]) == len(SF.read(f).T)
    with pytest.raises(JAIL.Refused, match="outside the spot") as no:
        SF.CFMESH.try_script({**fix, "code": "NODES += 1\nprint('all of it')"}, b1)()
    assert "all of it" in str(no.value) and no.value.at == [[1, 1, 1]] and len(no.value.surface[1]) == len(SF.read(f).T) and not no.value.ours
    assert f.read_bytes() == was and [x.name for x in b1.iterdir() if "script" in x.name] == [SF.ROOM]


def test_a_script_that_is_not_taken_is_told_what_lies_in_its_reach_and_what_it_printed(tmp_path, monkeypatch):
    s = _skin(_box())
    assert "0 whole triangles and 0 nodes that no triangle outside shares: there is no node to move there" in SF.room(
        s, np.array([[1.0, 1.0, 1.0]]), 0.2)
    corner = SF.room(s, np.array([[1.0, 1.0, 1.0]]), 0.4)      # (its triangles are whole in reach, and only it is free)
    assert "and 1 nodes that no triangle outside shares" in corner and "no node to move" not in corner
    f = tmp_path / "input.stl"
    write_stl_binary(f, _box() * 1e-3)

    def ran(code, blob, told, keep, **_):
        keep.write_bytes(blob)
        return JAIL.Run(True, printed="moved 0 nodes")
    monkeypatch.setattr(JAIL, "run_surface", ran)
    was = f.read_bytes()
    with pytest.raises(RuntimeError, match="(?s)changed no triangle; within 0.2 mm .* no node to move there.*it printed:\nmoved 0 nodes"):
        SF.scripts(tmp_path, f, [{"how": "script", "code": "x", "at_mm": [[1, 1, 1]], "reach_mm": 0.2}], [])
    assert f.read_bytes() == was


def test_every_triangle_mesher_has_a_fixer_that_takes_a_script():
    from meshpipeline.engineer import controls as C
    from meshpipeline.engineer.routes.foam_cfd import INSIDE_ROUTES, ROUTES
    from meshpipeline.engineer.routes.netgen_cfd import NetgenCfd
    from meshpipeline.engineer.routes.vmtk_cfd import VmtkCfd
    for route in (*ROUTES.values(), *INSIDE_ROUTES.values(), NetgenCfd, VmtkCfd):
        assert "script" in route.fixer.HOWS, route
        assert route.fixer.problems({"how": "script", "code": "NODES += 0"}) == []
        assert route.fixer.problems({"how": "script"}) and route.fixer.problems({"how": "fill_apart"})
    assert all("script" not in m.HOWS or m.problems({"how": "script"}) for m in C.spot_modules())


def test_a_stop_that_names_no_place_says_apart_what_is_wrong_on_the_surface(tmp_path):
    from meshpipeline.engineer.routes.base import BuildResult
    out = tmp_path / "builds" / "b1"
    (out / "case").mkdir(parents=True)
    (tmp_path / "scene").mkdir()
    C = _box()
    write_stl_binary(out / "case" / "input.stl", C[1:] * 1e-3)
    s = _skin(C)
    np.savez(tmp_path / "scene" / "scene.npz", X=s.P, T=s.T, F=np.ones(len(s.T), dtype=int))
    (tmp_path / "scene" / "scene.json").write_text(json.dumps({"faces": [{"id": "F1", "parts": ["P1"]}]}))
    (out / "native.json").write_text("{}")
    r = SF.stopped(tmp_path, "b1", BuildResult(build_id="b1", ok=False, seconds=1.0, error="cfMesh made no mesh"), makes="cfMesh: x",
                   surface=out / "case" / "input.stl", cell_mm=0.1, fixes=False)
    spot = SF.CFMESH.read(out)
    # (told as a fault of the surface, with its places: never as the place the mesher stopped at)
    assert not r.ok and "3 open edges" in spot["the_surface_it_was_given"] and spot["at_mm"] == [] and spot["count"] == 0
    assert sum(p["how_many"] for p in spot["faults_of_that_surface"]) == 3
    # stopped for its size: the counts, never a fault of the surface it was given
    (out / "native.json").write_text(json.dumps({"rc": -1, "oversize": {"stage": "from the octree", "cells": 90_000_000, "budget": 2_500_000}}))
    r = SF.stopped(tmp_path, "b1", BuildResult(build_id="b1", ok=False, seconds=1.0, error="cfMesh made no mesh"), makes="cfMesh: x",
                   surface=out / "case" / "input.stl", cell_mm=0.1, fixes=False)
    spot = SF.CFMESH.read(out)
    assert spot["kind"] == "too big" and "90,000,000" in r.error and "2,500,000" in r.error and "open edges" not in r.error


def test_places_the_mesher_named_itself_are_the_stop(tmp_path):
    from meshpipeline.engineer.routes.base import BuildResult
    out = tmp_path / "builds" / "b1"
    (out / "case").mkdir(parents=True)
    (tmp_path / "scene").mkdir()
    C = _box()
    write_stl_binary(out / "case" / "input.stl", C * 1e-3)
    s = _skin(C)
    np.savez(tmp_path / "scene" / "scene.npz", X=s.P, T=s.T, F=np.ones(len(s.T), dtype=int))
    (tmp_path / "scene" / "scene.json").write_text(json.dumps({"faces": [{"id": "F1", "parts": ["P1"]}]}))
    (out / "native.json").write_text("{}")
    r = SF.stopped(tmp_path, "b1", BuildResult(build_id="b1", ok=False, seconds=1.0, error="outlet_3 has no faces"), makes="cfMesh: x",
                   surface=out / "case" / "input.stl", cell_mm=0.1, fixes=False, at_mm=[[0.5, 0.5, 1.0]])
    spot = SF.CFMESH.read(out)
    assert not r.ok and "outlet_3 has no faces" in spot["why"] and spot["all_mm"] == [[0.5, 0.5, 1.0]] and spot["count"] == 1
    assert "script" in SF.CFMESH.ways(spot) and not SF.CFMESH.ways(spot)["script"].cannot


def test_a_surface_left_inside_out_is_turned_and_one_given_so_is_told(tmp_path, monkeypatch):
    """The inside skin of a wall, kept alone, faces the wall: which side is out is no choice, so it is turned and said."""
    C = _box() * 1e-3
    inner = (C - C.mean(axis=(0, 1))) * 0.5 + C.mean(axis=(0, 1))
    f = tmp_path / "s.stl"
    write_stl_solids(f, {"wall": [tuple(map(tuple, t)) for t in np.concatenate([C, inner[:, ::-1]])]})
    was = SF.read(f)
    assert SF.volume(was) > 0 and not SF.faults(was)

    def keeps_the_hole(code, buf, told, keep, **kw):
        hole = np.isin(was.T, np.flatnonzero(np.abs(was.P - was.P.mean(axis=0)).max(axis=1)
                                             < 0.75 * np.ptp(was.P, axis=0).max() / 2)).all(axis=1)
        np.savez(keep, P=was.P, T=was.T[hole], L=was.L[hole])
        return JAIL.Run(True)
    monkeypatch.setattr(JAIL, "run_surface", keeps_the_hole)
    applied: list = []
    SF.scripts(tmp_path, f, [{"id": "C1", "how": "script", "code": "x", "at_mm": [was.P.mean(axis=0).tolist()],
                              "reach_mm": 2 * was.diag}], applied)
    now = SF.read(f)
    assert len(now.T) == len(inner) and SF.volume(now) > 0 and f"{len(inner)} of its triangles" in applied[0]["note"], applied
    # one the mesher was given inside out: told, with no place (it is the whole of it)
    write_stl_solids(f, {"wall": [tuple(map(tuple, t)) for t in inner[:, ::-1]]})
    at, _n, said = SF.on_surface(f)
    assert at == [] and "inside out" in said
    # one triangle turned round: its three neighbours are the places
    C[0] = C[0][::-1]
    write_stl_solids(f, {"wall": [tuple(map(tuple, t)) for t in C]})
    (row,) = SF.faults(SF.read(f))
    assert row["count"] == 3 and "opposite sides" in row["what"]


def test_every_sheet_of_a_closed_surface_faces_out_of_what_it_encloses():
    """Three boxes one in another, a box beside them, and triangles turned at random: solid, hole, solid, and solid."""
    C = _box()
    c = C.mean(axis=(0, 1))
    sheets = [(C - c) * k + c for k in (1.0, 0.6, 0.3)] + [C + [3.0, 0.0, 0.0]]
    X = np.concatenate(sheets)
    P, idx = np.unique(X.reshape(-1, 3).round(9), axis=0, return_inverse=True)
    T = idx.reshape(-1, 3)
    at = np.random.default_rng(1).random(len(T)) < 0.4
    T[at] = T[at][:, ::-1]
    s, turned = SF.facing_out(SF.Skin(P, T, np.zeros(len(T), dtype=np.int64), ("wall",)))
    assert turned and not SF.faults(s)
    each = [SF.volume(SF.Skin(P, t, s.L[:len(t)], s.names)) for t in np.split(s.T, 4)]
    assert np.allclose(each, [1.0, -0.6 ** 3, 0.3 ** 3, 1.0]), each
    assert SF.facing_out(s)[1] == 0
    assert SF.facing_out(SF.Skin(P, s.T[1:], s.L[1:], s.names))[1] == 0       # (one that is not closed: as it is)


def test_bad_cells_are_told_with_what_is_wrong_on_the_surface_at_them(tmp_path):
    C = _box() * 1e-3
    through = (C - C.mean(axis=(0, 1))) * 0.2 + np.array([1.013, 0.507, 0.511]) * 1e-3        # (a small box half in the big one)
    f = tmp_path / "s.stl"
    write_stl_solids(f, {"wall": [tuple(map(tuple, t)) for t in np.concatenate([C, through])]})
    assert "pass through each other" in SF.at_places(f, [[1.0, 0.5, 0.5]], 0.1)
    assert SF.at_places(f, [[0.0, 0.0, 0.0]], 0.05) == "" and SF.at_places(f, [], 0.1) == ""
