# Responsibility: Verify that a wall size that was ASKED stands on an external body wherever it does not lose the part: a sheet thinner than its cells is made finer by the fewest halvings, a crest, a burr and all but the last cell of a wedge are not, a thin part of its own is however near another part lies, faces with a size of their own keep it, and the plan and the size's row say where, how fine and why.
# Boundaries: engines/thin_need.py and the asked side of engines/thin_body.py on synthetic metre triangles; no mesher runs.
from __future__ import annotations

import numpy as np
import pytest
from tests.unit.engines.test_thin_body import _box, _grid, _snappy_case

from meshpipeline.cad.stl_io import write_stl_binary
from meshpipeline.engineer.routes import foam_cfd as F
from meshpipeline.engines import thin_body as TB
from meshpipeline.engines import thin_need as TN
from meshpipeline.engines.snappy.snappy_runner import WALL_SET

CELL = 0.00276


def _levels(p, T):
    lv = np.zeros(len(T), int)
    for r in p.kept if p else []:
        lv[r.ids] = np.maximum(lv[r.ids], r.bump)
    return lv


def _area(T):
    return 0.5 * np.linalg.norm(np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]), axis=1)


def _ridged_block(high, wide=0.0003, pitch=0.0012, side=0.02):
    """A block whose top is a row of sharp ridges, `high` high, on a flat floor between them - a thread, unrolled."""
    xs, zs = [0.0], [0.0]
    while xs[-1] + pitch < side:
        x = xs[-1]
        xs += [x + 0.3 * pitch, x + 0.65 * pitch - wide / 2, x + 0.65 * pitch + wide / 2, x + pitch]
        zs += [0.0, high, high, 0.0]
    xs.append(side), zs.append(0.0)
    xs, zs = np.array(xs), np.array(zs) + side
    at = lambda x, _y: float(np.interp(x, xs, zs))  # noqa: E731
    out = []
    for a, b in zip(xs[:-1], xs[1:], strict=True):
        out += _grid(a, b, 0.0, side, at, 1, 40)
    out += _grid(0.0, side, 0.0, side, lambda _x, _y: 0.0, 16, 16, flip=True)
    B = _box((0, 0, 0), (side, side, side), n=15)
    upright = np.abs(np.cross(B[:, 1] - B[:, 0], B[:, 2] - B[:, 0])[:, 2]) < 1e-12
    for y, turn in ((0.0, False), (side, True)):                    # the ridges' ends
        for a, b, za, zb in zip(xs[:-1], xs[1:], zs[:-1], zs[1:], strict=True):
            q = [[a, y, side], [b, y, side], [b, y, zb], [a, y, za]]
            for t in ([q[0], q[1], q[2]], [q[0], q[2], q[3]]):
                out.append(t[::-1] if turn else t)
    T = np.concatenate([np.asarray(out, float), B[upright]])
    return T[_area(T) > 1e-14]


def test_a_sheet_the_cells_would_lose_gets_the_fewest_halvings_that_keep_it():
    T = _box((0, 0, 0), (0.03, 0.1, 0.00124), n=30)
    p = TB.plan(T, wall_cell=CELL, budget_cells=1e12, asked=True)
    # 0.69 mm: 1.8 cells across. One halving more is 3.6 across, further from two, at eight times the cells
    assert {r.bump for r in p.kept} == {2} and p.sizes()[0]["cells_across"] == pytest.approx(1.8, abs=0.05)
    ours = TB.plan(T, wall_cell=CELL, budget_cells=1e12)
    assert max(r.bump for r in ours.kept) == 3 and p.cells < 0.35 * ours.cells        # a size of our own: as before


@pytest.mark.parametrize("thick, halvings", [(0.0080, 0), (0.0040, 0), (0.0030, 1), (0.0020, 1), (0.0010, 2), (0.0005, 3)])
def test_the_halvings_follow_the_thickness(thick, halvings):
    T = _box((0, 0, 0), (0.04, 0.06, thick), n=24)
    lv = _levels(TB.plan(T, wall_cell=CELL, budget_cells=1e12, asked=True), T)
    a = _area(T)
    assert a[lv == halvings].sum() > 0.8 * a.sum() and lv.max() == halvings


def test_ridges_lower_than_a_tenth_of_a_cell_stay_at_the_size_asked_and_higher_ones_do_not():
    low, high = _ridged_block(0.8 * TN.TELL * CELL), _ridged_block(0.0008)
    assert TB.plan(low, wall_cell=CELL, budget_cells=1e12).kept                                   # (a size of our own)
    assert TB.plan(low, wall_cell=CELL, budget_cells=1e12, asked=True) is None
    p = TB.plan(high, wall_cell=CELL, budget_cells=1e12, asked=True)
    assert p is not None and p.sizes()[-1]["thinnest_mm"] < 1.0


@pytest.mark.parametrize("scale", [1.0, 30.0])
def test_a_wedge_is_kept_to_within_a_cell_of_its_edge(scale):
    # 6 degrees, closing to nothing; the same part and cell 30 times larger gives the same answer
    chord, root, cell = 0.1 * scale, 0.0105 * scale, 0.004 * scale
    top = _grid(0, chord, 0, 0.6 * chord, lambda x, _y: root * (1 - x / chord), 160, 40)
    bot = _grid(0, chord, 0, 0.6 * chord, lambda _x, _y: 0.0, 160, 40, flip=True)
    T = np.asarray(top + bot, float)
    lv = _levels(TB.plan(T, wall_cell=cell, budget_cells=1e15, asked=True), T)
    x = T.mean(axis=1)[:, 0]
    thick = root * (1 - x / chord)
    kept = thick > cell / 2.0 ** lv / 1.6                            # a cell this size holds the part there
    assert chord - x[kept].max() < cell and kept[x < chord - 1.5 * cell].all()
    assert 2 <= lv.max() <= 4 and lv[x < 0.1 * chord].max() == 0


def test_a_thin_part_of_its_own_is_kept_however_near_a_thick_one_lies():
    block, washer = _box((0, 0, 0), (0.03, 0.03, 0.02), n=20), _box((0.005, 0.005, 0.0205), (0.025, 0.025, 0.0215), n=16)
    T = np.concatenate([block, washer])
    lv = _levels(TB.plan(T, wall_cell=CELL, budget_cells=1e12, asked=True), T)
    a, own = _area(T), np.arange(len(T)) >= len(block)
    assert a[own & (lv == 2)].sum() > 0.8 * a[own].sum() and not lv[~own].any()


def test_bodies_that_run_into_each_other_are_judged_one_by_one():
    # a 10 mm pin with a fine thread's height of overlap into the sheet it goes through: neither is thinner for it
    sheet, pin = _box((0, 0, 0), (0.05, 0.05, 0.006), n=26), _box((0.02, 0.02, -0.01), (0.03, 0.03, 0.0052), n=20)
    T = np.concatenate([sheet, pin])
    assert sorted((len(b), own) for b, own in TN.parts(T)) == sorted([(len(sheet), True), (len(pin), True)])
    assert TB.plan(T, wall_cell=CELL, budget_cells=1e12, asked=True) is None
    # bodies that are not closed are judged together, with all their wall
    hole = np.ones(len(T), bool)
    hole[[3, len(sheet) + 3]] = False
    assert [(len(b), own) for b, own in TN.parts(T[hole])] == [(len(T) - 2, False)]


def test_faces_given_a_size_of_their_own_are_left_at_it(tmp_path):
    T = _box((0, 0, 0), (0.03, 0.1, 0.00124), n=30)
    top = np.isclose(T[:, :, 2], 0.00124).all(axis=1)
    write_stl_binary(tmp_path / "sized_0.stl", T[top])
    p = TB.plan(T, wall_cell=CELL, budget_cells=1e12, asked=True, sized=(tmp_path / "sized_0.stl",))
    assert not _levels(p, T)[top].any()


def test_one_core_or_many_give_the_same_halvings(monkeypatch):
    T = np.concatenate([_ridged_block(0.0008), _box((0.03, 0, 0), (0.07, 0.03, 0.0011), n=24)])
    t = TN.read_through(T, 2 * CELL)
    many = TN.levels(T, t, CELL, across=2.0, most=4)
    monkeypatch.setenv("HEXERA_SHELL_WORKERS", "0")
    assert np.array_equal(TN.read_through(T, 2 * CELL), t)
    assert np.array_equal(TN.levels(T, t, CELL, across=2.0, most=4), many) and many.max() == 3


def test_the_thickness_is_the_parts_never_a_gaps():
    # two blocks 0.3 mm apart, and a 1.1 mm sheet that touches one of them
    a, b = _box((0, 0, 0), (0.03, 0.03, 0.02), n=20), _box((0, 0, 0.0203), (0.03, 0.03, 0.04), n=20)
    sheet = _box((0, 0, 0.04), (0.03, 0.03, 0.0411), n=26)
    T = np.concatenate([a, b, sheet])
    t = TN.read_through(T, 2 * CELL)
    own = np.arange(len(T)) >= len(a) + len(b)
    flat = np.isclose(np.ptp(T[:, :, 2], axis=1), 0)
    assert np.isinf(t[~own & flat]).all() and t[own & flat] == pytest.approx(0.0011, rel=1e-3)


def test_the_row_of_the_size_says_where_it_is_finer_and_why():
    T = np.concatenate([_box((0, 0, 0), (0.03, 0.1, 0.00124), n=30), _box((0.05, 0, 0), (0.09, 0.04, 0.03), n=20)])
    p = TB.plan(T, wall_cell=CELL, budget_cells=1e12, asked=True)
    row = {"note": "cells of 2.76 mm on the body"}
    got = {"finer_than_asked": p.finer()}
    F._finer(row, got)
    F._finer(row, got)                                              # (the rows are written twice: said once)
    assert row["note"].count("0.69 mm on") == 1 and "1.24 mm thick (1.8 cells across)" in row["note"]
    (one,) = row["finer"]
    assert one["cell_mm"] == 0.69 and 30 < one["wall_pct"] < 60 and one["at_mm"][0] < 31
    # nothing finer: nothing said
    bare = {"note": "cells of 2.76 mm on the body"}
    F._finer(bare, {})
    assert bare == {"note": "cells of 2.76 mm on the body"}


def test_thin_parts_past_one_job_are_held_back_and_said():
    T = _box((0, 0, 0), (0.3, 0.3, 0.0012), n=30)
    p = TB.plan(T, wall_cell=CELL, budget_cells=1e4, asked=True)
    assert p.held and "held back" in p.note(limit=1e4)


def test_snappys_case_holds_the_size_asked_where_it_does_not_lose_the_part(tmp_path):
    # 2.5 mm asked on a 1.2 mm plate: two halvings, 1.9 cells across; a size of our own takes a third
    plate = ((0.0, -0.3, 0.0), (0.1, 0.3, 0.0012))
    _ws, told, dict_ = _snappy_case(tmp_path / "asked", plate, n=20, **{WALL_SET: 0.0025})
    assert "thin_level2 {" in dict_ and "thin_level3 {" not in dict_
    assert told["finer_than_asked"]["sizes"][0]["cell_mm"] == pytest.approx(0.625) and "1.9 cells across" in told["finer_than_asked"]["told"]
    _ws, told, dict_ = _snappy_case(tmp_path / "ours", plate, n=20)
    assert "thin_level3 {" in dict_ and "finer_than_asked" not in told


def _grooved(wide, deep, side=0.03):
    """A block with one straight groove in its top, right through from end to end."""
    a, b, z, n = 0.5 * (side - wide), 0.5 * (side + wide), side - deep, 24
    flat = lambda h: lambda _x, _y: h  # noqa: E731
    out = [*_grid(0, a, 0, side, flat(side), n, n), *_grid(b, side, 0, side, flat(side), n, n),
           *_grid(a, b, 0, side, flat(z), 4, n), *_grid(0, side, 0, side, flat(0.0), n, n, flip=True)]
    for x, away, lo in ((0.0, False, 0.0), (side, True, 0.0), (a, True, z), (b, False, z)):
        for t in np.asarray(_grid(lo, side, 0, side, flat(0.0), n if lo == 0.0 else 8, n))[:, :, [2, 1, 0]] + [x, 0, 0]:
            out.append(t if (np.cross(t[1] - t[0], t[2] - t[0])[0] > 0) == away else t[::-1])
    ends = [[(0, 0), (a, 0), (a, z), (a, side), (0, side)], [(a, 0), (b, 0), (b, z), (a, z)],
            [(b, 0), (side, 0), (side, side), (b, side), (b, z)]]
    for e in ends:
        for i in range(1, len(e) - 1):
            t = np.array([[e[k][0], 0.0, e[k][1]] for k in (0, i, i + 1)])
            out += [t, t[::-1] + [0, side, 0]]
    T = np.asarray([np.asarray(t, float) for t in out])
    return T[_area(T) > 1e-14]


@pytest.mark.parametrize("wide, deep, halvings", [(0.002, 0.006, 1), (0.001, 0.006, 2), (0.002, 0.001, 1), (0.002, 0.0002, 0), (0.006, 0.006, 0)])
def test_a_groove_the_cells_would_close_is_kept_unless_it_is_shallow(wide, deep, halvings):
    T = _grooved(wide, deep)
    p = TB.plan(T, wall_cell=CELL, budget_cells=1e12, asked=True)
    assert _levels(p, T).max() == halvings
    if halvings:
        got = p.sizes()[-1]
        assert got["gap"] and got["thick_mm"] == pytest.approx(wide * 1e3, rel=0.02) and "a gap in the part is about" in p.note()


def test_the_gap_between_two_parts_that_nearly_touch_is_no_shape_of_either():
    low, high = _box((0, 0, 0), (0.03, 0.03, 0.02), n=16), _box((0, 0, 0.0203), (0.03, 0.03, 0.04), n=16)
    assert TB.plan(np.concatenate([low, high]), wall_cell=CELL, budget_cells=1e12, asked=True) is None


def _wire(radius, long=0.06, around=24, along=40):
    """A round bar, its ends flat."""
    a = np.linspace(0, 2 * np.pi, around + 1)
    ring = np.stack([np.zeros(around + 1), radius * np.cos(a), radius * np.sin(a)], axis=1)
    x = np.linspace(0, long, along + 1)
    out = []
    for i in range(around):
        p, q = ring[i], ring[i + 1]
        for u, v in zip(x[:-1], x[1:], strict=True):
            A, B, C, D = p + [u, 0, 0], q + [u, 0, 0], q + [v, 0, 0], p + [v, 0, 0]
            out += [[A, C, B], [A, D, C]]
        out += [[[0, 0, 0], p, q], [[long, 0, 0], q + [long, 0, 0], p + [long, 0, 0]]]
    return np.asarray(out, float)


@pytest.mark.parametrize("thick, sheet, bar", [(0.0045, 0, 1), (0.0028, 1, 2), (0.0014, 2, 3)])
def test_a_round_bar_turns_by_less_than_an_edge_from_cell_to_cell_and_a_flat_sheet_gets_the_nearest_halving(thick, sheet, bar):
    flat, wire = _box((0, 0, 0), (0.04, 0.06, thick), n=24), _wire(0.5 * thick)
    assert _levels(TB.plan(flat, wall_cell=CELL, budget_cells=1e12, asked=True), flat).max() == sheet
    lv = _levels(TB.plan(wire, wall_cell=CELL, budget_cells=1e12, asked=True), wire)
    a = _area(wire)
    assert a[lv == bar].sum() > 0.8 * a.sum() and lv.max() == bar
    turn = lambda k: np.degrees(CELL / 2.0 ** k / (0.5 * thick))          # noqa: E731
    assert turn(bar) <= TN.ROUND_DEG < turn(bar - 1)


def test_a_groove_with_a_slanted_side_is_as_fine_as_its_floor_needs():
    # 1.3 mm wide at its floor, 2.4 mm at its mouth, 1.1 mm deep: a ball that fits the mouth never gets into its corners
    side, x = 0.12, [0.0, 0.012, 0.012, 0.0133, 0.0144, 0.03]
    top = [0.02, 0.02, 0.0189, 0.0189, 0.02, 0.02]
    out = []
    for i in range(5):
        out += _grid_wall(x[i], x[i + 1], top[i], top[i + 1], side)
    ends = [[x[i], top[i]] for i in range(6)] + [[x[5], 0.0], [0.0, 0.0]]
    for i in range(5):
        for p, q in (((x[i], 0.0), (x[i + 1], 0.0)),):
            quad = np.array([[p[0], 0, 0], [q[0], 0, 0], [q[0], 0, top[i + 1]], [p[0], 0, top[i]]])
            if q[0] > p[0]:
                out += [quad[[0, 1, 2]], quad[[0, 2, 3]], (quad + [0, side, 0])[[0, 2, 1]], (quad + [0, side, 0])[[0, 3, 2]]]
    out += _flat_side(ends[5], ends[6], side) + _flat_side(ends[6], ends[7], side) + _flat_side(ends[7], ends[0], side)
    T = np.asarray(out, float)
    p = TB.plan(T, wall_cell=0.0042, budget_cells=1e12, asked=True)
    assert p is not None and _levels(p, T).max() >= 2


def _flat_side(p, q, side, n=8):
    """The wall along y between two points of a profile (x, z), the part on its right."""
    out = []
    for y0, y1 in zip(np.linspace(0, side, n + 1)[:-1], np.linspace(0, side, n + 1)[1:], strict=True):
        A, B = [p[0], y0, p[1]], [p[0], y1, p[1]]
        C, D = [q[0], y1, q[1]], [q[0], y0, q[1]]
        out += [np.array([A, C, B], float), np.array([A, D, C], float)]
    return out


def _grid_wall(x0, x1, z0, z1, side, n=8):
    return _flat_side((x0, z0), (x1, z1), side, n)


def _bent_sheet(thick, inner, side=0.06, leg=0.03, around=16):
    """A sheet bent by 90 degrees round `inner`, the radius of the bend's inner side."""
    a = np.linspace(0, 0.5 * np.pi, around + 1)
    low = [(leg, 0.0)] + [(inner + thick - (inner + thick) * np.sin(u), inner + thick - (inner + thick) * np.cos(u)) for u in a] + [(0.0, leg)]
    top = [(leg, thick)] + [(inner + thick - inner * np.sin(u), inner + thick - inner * np.cos(u)) for u in a] + [(thick, leg)]
    out = []
    for i in range(len(low) - 1):
        out += _flat_side(low[i], low[i + 1], side) + _flat_side(top[i + 1], top[i], side)
        for y, turn in ((0.0, 1), (side, -1)):
            A, B, C, D = ([q[0], y, q[1]] for q in (low[i], low[i + 1], top[i + 1], top[i]))
            out += [np.array([A, B, C][::turn], float), np.array([A, C, D][::turn], float)]
    out += _flat_side(top[0], low[0], side) + _flat_side(low[-1], top[-1], side)
    T = np.asarray(out)
    inside = np.einsum("ij,ij->i", T[:, 0], np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])).sum() < 0
    return T[:, ::-1] if inside else T


def test_a_bend_in_a_sheet_is_no_bead():
    # the inner side of a tight bend is as round as the sheet is thin, but it curves in: the sheet's own size holds it
    T = _bent_sheet(0.00124, 0.0006)
    lv = _levels(TB.plan(T, wall_cell=CELL, budget_cells=1e12, asked=True), T)
    a = _area(T)
    assert a[lv == 2].sum() > 0.8 * a.sum() and lv.max() == 2
