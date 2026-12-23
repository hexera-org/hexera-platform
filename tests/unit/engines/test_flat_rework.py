"""One place changed on a finished 2D flow mesh (engines/flat_rework, CFD-flat1): the cells outside it are the base's to
the last digit, the wall layers keep their count and heights, no cell gets more than two on a side, and a change checkMesh
finds an error in is undone."""
from __future__ import annotations

import json
import math
import shutil
from pathlib import Path

import numpy as np
import pytest

from meshpipeline.engines import cfd_cell_measures as CM
from meshpipeline.engines import flat_rework as FR
from meshpipeline.engines.bodyfit import local_rework as LRW
from meshpipeline.engines.bodyfit.hexcore_block import read_boundary

NX, NY, SIZE, LAYERS, FIRST, GROWTH = 16, 12, 0.01, 3, 0.0005, 1.3
WALL = {"count": LAYERS, "first_m": FIRST, "growth": GROWTH}
_BODY = "\n        type {t};\n        nFaces 0;\n        startFace 0;\n    "


def _case(tmp: Path, axis: int = 2) -> Path:
    """A one-cell-deep box of squares on a wall with three layers under them, the section across `axis`."""
    heights = np.cumsum([0.0, *(FIRST * GROWTH ** k for k in range(LAYERS))]).tolist()
    ys = [*heights, *(heights[-1] + SIZE * (k + 1) for k in range(NY))]
    xs = [SIZE * k for k in range(NX + 1)]
    X = np.asarray([[x, y] for y in ys for x in xs])
    at = lambda i, j: j * (NX + 1) + i                                                       # noqa: E731
    cells = [[at(i, j), at(i + 1, j), at(i + 1, j + 1), at(i, j + 1)] for j in range(len(ys) - 1) for i in range(NX)]
    rim = {}
    for i in range(NX):
        rim[FR._key(at(i, 0), at(i + 1, 0))] = 1
        rim[FR._key(at(i, len(ys) - 1), at(i + 1, len(ys) - 1))] = 0
    for j in range(len(ys) - 1):
        rim[FR._key(at(0, j), at(0, j + 1))] = rim[FR._key(at(NX, j), at(NX, j + 1))] = 0
    across = ((axis + 1) % 3, (axis + 2) % 3)
    P = np.zeros((2 * len(X), 3))
    P[:len(X), list(across)] = P[len(X):, list(across)] = X
    P[len(X):, axis] = 0.004
    patches = [{"name": n, "type": t, "nFaces": 0, "startFace": 0, "body": _BODY.format(t=t)}
               for n, t in (("farfield", "patch"), ("wall", "wall"), ("frontAndBack", "empty"))]
    put = {"axis": axis, "across": across, "low": np.arange(len(X)), "high": np.arange(len(X)) + len(X)}
    pm = tmp / "case" / "constant" / "polyMesh"
    pm.mkdir(parents=True)
    LRW.write(pm, FR.back(FR.Section(X, cells, rim), put, {"points": P}, patches))
    return tmp / "case"


def _section(case: Path) -> tuple[FR.Section, list[dict]]:
    patches = read_boundary(case / "constant" / "polyMesh")
    m = CM.read(case)
    assert m is not None
    got = FR.read(m, patches)
    assert not isinstance(got, str), got
    return got[0], patches


def _shapes(s: FR.Section) -> set:
    return {tuple(sorted(map(tuple, s.X[p].tolist()))) for p in s.cells}


def _point(axis: int, x: float, y: float, r: float) -> dict:
    p = [0.0, 0.0, 0.0]
    p[(axis + 1) % 3], p[(axis + 2) % 3] = x * 1e3, y * 1e3
    return {"point": p, "radius_mm": r * 1e3}


def _stack(s: FR.Section) -> tuple[list[int], list[float]]:
    cols = FR.stacks(s, {1}, LAYERS, GROWTH, FIRST)
    return [len(c.layers) for c in cols], [c.height for c in cols]


def _two_to_one(s: FR.Section) -> None:
    for p in s.cells:
        assert all(len(side) <= 3 for side in FR.sides(s.X, p)), "a cell has more than two cells on a side"


@pytest.mark.parametrize("axis", [0, 1, 2])
def test_a_finer_place_off_the_wall_leaves_every_other_cell(tmp_path, axis):
    case = _case(tmp_path, axis)
    was, _ = _section(case)
    rec = FR.rework(case, {"tool": "remesh_size", "where": _point(axis, 0.08, 0.08, 0.015), "args": {"factor": 0.5}}, WALL)
    assert rec["changed"], rec
    now, _ = _section(case)
    gone = _shapes(was) - _shapes(now)
    assert len(gone) == rec["area"]["cells_redone"] + rec["outside"]["with_a_side_point"]
    assert rec["outside"]["kept_cells_after"] + rec["area"]["cells_made"] == len(now.cells)
    assert rec["after"]["size_mm"] == pytest.approx(SIZE * 1e3 / 2, rel=1e-6)
    assert _stack(now) == _stack(was)
    _two_to_one(now)
    assert sum(now.measures()[0]) == pytest.approx(sum(was.measures()[0]), rel=1e-12)


def test_two_steps_finer_come_with_a_row_of_the_size_between(tmp_path):
    case = _case(tmp_path)
    rec = FR.rework(case, {"tool": "remesh_size", "where": _point(2, 0.08, 0.08, 0.012), "args": {"size_mm": SIZE * 1e3 / 4}}, WALL)
    assert rec["changed"] and rec["after"]["size_mm"] == pytest.approx(SIZE * 1e3 / 4, rel=1e-6), rec
    _two_to_one(_section(case)[0])


def test_under_finer_cells_the_layers_are_halved_along_the_wall_and_never_in_height(tmp_path):
    case = _case(tmp_path)
    was, _ = _section(case)
    rec = FR.rework(case, {"tool": "remesh_size", "where": _point(2, 0.08, 0.0, 0.02), "args": {"factor": 0.5}}, WALL)
    assert rec["changed"], rec
    now, _ = _section(case)
    counts, heights = _stack(now)
    assert set(counts) == {LAYERS} and np.allclose(heights, FIRST, rtol=1e-9)
    assert len(counts) > NX and rec["layers"][0]["mean"] == rec["layers"][1]["mean"] == LAYERS
    assert set(map(tuple, was.X.tolist())) <= set(map(tuple, now.X.tolist())), "a point that stood is gone"
    assert "keep their count and heights, halved along the wall" in FR.words({}, rec, "b1")


def test_a_new_wall_point_lies_on_the_parts_own_surface_and_takes_the_layers_with_it(tmp_path):
    case = _case(tmp_path)
    sec, _ = _section(case)
    cols = FR.stacks(sec, {1}, LAYERS, GROWTH, FIRST)
    bump = np.array([0.0, -0.0002])
    top = {cols[7].layers[-1][0] + NX}
    now, _new, _took = FR.cut(sec, top, cols, lambda e, p: p + bump)
    fresh = now.X[len(sec.X):]
    wall = fresh[np.abs(fresh[:, 1] - bump[1]) < 1e-12]
    assert len(wall) == 1
    column = fresh[np.abs(fresh[:, 0] - wall[0, 0]) < 1e-12]
    assert np.diff(np.sort(column[:, 1]))[:LAYERS] == pytest.approx([FIRST * GROWTH ** k for k in range(LAYERS)], rel=1e-9)


def test_coarser_merges_four_into_one_and_keeps_two_to_one(tmp_path):
    case = _case(tmp_path)
    was, _ = _section(case)
    rec = FR.rework(case, {"tool": "remesh_size", "where": _point(2, 0.08, 0.07, 0.035), "args": {"factor": 2}}, WALL)
    assert rec["changed"] and rec["area"]["cells_redone"] == 4 * rec["area"]["cells_made"], rec
    assert rec["after"]["size_mm"] == pytest.approx(2 * SIZE * 1e3, rel=1e-6)
    now, _ = _section(case)
    _two_to_one(now)
    assert _shapes(was) - _shapes(now) and _stack(now) == _stack(was)


def test_better_shapes_move_only_the_places_own_points(tmp_path):
    case = _case(tmp_path)
    sec, patches = _section(case)
    m = CM.read(case)
    i = int(np.argmin(np.linalg.norm(sec.X - [0.08, 0.0818], axis=1)))
    bent = sec.X.copy()
    bent[i] += [0.004, 0.003]
    put = FR.read(m, patches)[1]
    LRW.write(case / "constant" / "polyMesh", FR.back(FR.Section(bent, sec.cells, sec.rim), put, m, patches))
    was, _ = _section(case)
    rec = FR.rework(case, {"tool": "improve_quality", "where": _point(2, 0.08, 0.08, 0.025), "args": {}}, WALL)
    assert rec["changed"] and rec["after"]["area_worst_non_ortho"] < rec["before"]["area_worst_non_ortho"] - 5, rec
    now, _ = _section(case)
    far = [p for p in was.cells if np.linalg.norm(was.X[p].mean(axis=0) - [0.08, 0.08]) > 0.04]
    assert {tuple(sorted(map(tuple, was.X[p].tolist()))) for p in far} <= _shapes(now)
    again = FR.rework(case, {"tool": "improve_quality", "where": _point(2, 0.02, 0.10, 0.01), "args": {}}, WALL)
    assert again["ok"] and not again["changed"] and "as even as" in again["why"]


def test_a_change_the_check_refuses_is_undone_and_said(tmp_path):
    case = _case(tmp_path)
    was = {p.name: p.read_bytes() for p in (case / "constant" / "polyMesh").iterdir()}
    (case / "system").mkdir()
    (case / LRW.REWORK_FILE).write_text(json.dumps({"base": "b1", "layers": WALL, "reworks": [
        {"id": "C9", "tool": "remesh_size", "where": _point(2, 0.08, 0.08, 0.015), "args": {"factor": 0.5}}]}))
    n0 = len(_section(case)[0].cells)

    def check(ws, *, bashrc):
        cells = CM.read(ws)["n_cells"]
        return {"cells": cells, "mesh_ok": cells == n0, "failed_check_names": [] if cells == n0 else ["skewness"]}
    said, q = FR.run(case, bashrc="", check=check)
    assert {p.name: p.read_bytes() for p in (case / "constant" / "polyMesh").iterdir()} == was
    assert q["cells"] == n0 and "undone" in said[0] and "as it was in b1" in said[0]
    row = json.loads((case / LRW.RESULTS_FILE).read_text())["rows"][0]
    assert row["id"] == "C9" and row["done"] is False


def test_the_cells_a_rework_made_are_marked_for_the_pictures(tmp_path):
    case = _case(tmp_path)
    (case / "system").mkdir()
    (case / LRW.REWORK_FILE).write_text(json.dumps({"base": "b1", "layers": WALL, "reworks": [
        {"id": "C9", "tool": "remesh_size", "where": _point(2, 0.04, 0.08, 0.012), "args": {"factor": 0.5}},
        {"id": "C10", "tool": "remesh_size", "where": _point(2, 0.12, 0.08, 0.012), "args": {"factor": 0.5}}]}))
    FR.run(case, bashrc="", check=lambda ws, *, bashrc: {"cells": 1, "mesh_ok": True})
    made, s = np.load(case / LRW.MADE_FILE), _section(case)[0]
    assert len(made) == len(s.cells)
    _a, c = s.measures()
    assert c[made == 1][:, 0].mean() == pytest.approx(0.04, abs=0.006) and c[made == 2][:, 0].mean() == pytest.approx(0.12, abs=0.006)


def test_a_bent_side_point_is_no_corner():
    q = math.tan(math.radians(12))
    X = np.array([[0, 0], [1, 0], [1 + q / 2, 0.5], [1, 1], [0, 1.0]])
    assert [len(s) for s in FR.sides(X, [0, 1, 2, 3, 4])] == [2, 3, 2, 2]
    five = np.array([[math.cos(t), math.sin(t)] for t in np.linspace(0, 2 * math.pi, 5, endpoint=False)])
    assert len(FR.sides(five, range(5))) == 5


@pytest.mark.parametrize("tool,args,said", [("thinner_layers", {}, "not thinner_layers"), ("remesh_size", {"size_mm": 2, "first_mm": 0.1}, "not first_mm"),
                                            ("remesh_size", {}, "takes size_mm, or factor")])
def test_what_it_cannot_do_is_refused_and_said(tmp_path, tool, args, said):
    case = _case(tmp_path)
    rec = FR.rework(case, {"tool": tool, "where": _point(2, 0.08, 0.08, 0.015), "args": args}, WALL)
    assert not rec["changed"] and said in rec["why"] and said in FR.words({}, rec, "b1")


def test_past_the_limit_set_the_step_before_stands_and_it_is_said(tmp_path, monkeypatch):
    case = _case(tmp_path)
    ask = {"tool": "remesh_size", "where": _point(2, 0.08, 0.08, 0.015), "args": {"size_mm": SIZE * 1e3 / 4}}
    once = FR.rework(shutil.copytree(case, tmp_path / "once"), {**ask, "args": {"factor": 0.5}}, WALL)["after"]
    twice = FR.rework(shutil.copytree(case, tmp_path / "twice"), ask, WALL)["after"]
    rec = FR.rework(shutil.copytree(case, tmp_path / "none"), ask, WALL, limit_deg=1.0)
    assert not rec["changed"] and "limit 1" in rec["why"]
    real = FR._mended
    assert twice["cells"] > once["cells"]
    calls: list[int] = []

    def second_is_bad(sec, new, held, limit):
        calls.append(1)
        now, worst = real(sec, new, held, limit)
        return now, 80.0 if len(calls) == 2 else worst
    monkeypatch.setattr(FR, "_mended", second_is_bad)
    rec = FR.rework(case, ask, WALL)
    assert rec["changed"] and rec["after"]["size_mm"] == pytest.approx(SIZE * 1e3 / 2, rel=1e-6)
    said = FR.words({}, rec, "b1")
    assert "2.5 mm asked" in said and "to 80 degrees (limit 65)" in said


def test_one_wall_edge_that_loses_a_layer_stops_the_change(tmp_path, monkeypatch):
    case, real = _case(tmp_path), FR.cut

    def pressed(sec, place, columns, on_wall):
        now, step, took = real(sec, place, columns, on_wall)
        X = now.X.copy()                                 # (the new points of the first layer's top pressed to the wall)
        low = np.flatnonzero((np.arange(len(X)) >= len(sec.X)) & (np.abs(X[:, 1] - FIRST) < 1e-9))
        assert len(low)
        X[low[0], 1] = FIRST * 0.8
        return FR.Section(X, now.cells, now.rim), step, took
    ask = {"tool": "remesh_size", "where": _point(2, 0.08, 0.0, 0.02), "args": {"factor": 0.5}}
    monkeypatch.setattr(FR, "cut", pressed)
    rec = FR.rework(case, ask, WALL)
    assert not rec["changed"] and "keep their count and heights" in rec["why"]
    monkeypatch.setattr(FR, "cut", real)
    assert FR.rework(case, ask, WALL)["changed"]


def test_a_last_layer_near_the_counting_limit_is_still_the_same_layer(tmp_path):
    case = _case(tmp_path)
    sec, patches = _section(case)
    m = CM.read(case)
    X, top = sec.X.copy(), FIRST * sum(GROWTH ** k for k in range(LAYERS))
    over = np.abs(X[:, 1] - top) < 1e-9                    # (the last layer as high as the counting allows, rising to one side)
    lift = (FR._TALL - 1) * FIRST * GROWTH ** (LAYERS - 1)
    X[over, 1] += lift * (0.79 + 0.4 * (np.arange(over.sum()) % 2))
    LRW.write(case / "constant" / "polyMesh", FR.back(FR.Section(X, sec.cells, sec.rim), FR.read(m, patches)[1], m, patches))
    counts, _h = _stack(_section(case)[0])
    assert set(counts) == {LAYERS}
    for factor in (0.5, 0.25):
        there = tmp_path / str(factor)
        shutil.copytree(case, there)
        rec = FR.rework(there, {"tool": "remesh_size", "where": _point(2, 0.08, 0.0, 0.03), "args": {"factor": factor}}, WALL)
        assert rec["changed"], rec
