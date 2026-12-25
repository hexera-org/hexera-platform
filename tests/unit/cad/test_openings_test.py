# Responsibility: Verify THE OPENINGS' TEST (cad/openings_test, Areen 22 Dec): lids on, sealed or not, an inlet to an
#   outlet or not, with the place when it does not hold - and the mouths nobody named.
# Boundaries: triangles made here; no store, no model, no mesh.
from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np

from meshpipeline.cad.openings_test import _flooded
from meshpipeline.cad.openings_test import test as lids_on

R, WALL = 0.05, 0.006


def _ring(x, r, n=48):
    a = np.linspace(0, 2 * math.pi, n, endpoint=False)
    return np.stack([np.full(n, x), r * np.cos(a), r * np.sin(a)], axis=1)


def _band(a, b):
    a1, b1 = np.roll(a, -1, axis=0), np.roll(b, -1, axis=0)
    return np.concatenate([np.stack([a, b, b1], axis=1), np.stack([a, b1, a1], axis=1)])


def _pipe(x0, x1, rows=6):
    """A pipe with a wall: the bore, the outside and the two cut ends, facing out of the metal."""
    xs = np.linspace(x0, x1, rows + 1)
    out = []
    for a, b in zip(xs[:-1], xs[1:], strict=True):
        out += [_band(_ring(b, R + WALL), _ring(a, R + WALL)), _band(_ring(a, R), _ring(b, R))]
    out += [_band(_ring(x0, R + WALL), _ring(x0, R)), _band(_ring(x1, R), _ring(x1, R + WALL))]
    return np.concatenate(out)


def _port(name, role, x, d=2000 * R, y=0.0):
    return {"name": name, "type": role, "near_mm": [x * 1000.0, y, 0.0], "diameter_mm": d}


def test_a_pipe_with_its_two_ends_is_sealed_and_joins_them():
    got = lids_on(_pipe(0, 0.4), [_port("in", "inlet", 0), _port("out", "outlet", 0.4)])
    assert got["ok"] and got["sealed"] and got["connected"] and not got["closed_as_wall"]
    assert abs(got["volume_cm3"] - math.pi * R * R * 0.4e6) < 0.01 * got["volume_cm3"]


def test_a_pipe_in_two_pieces_never_joins_and_the_cut_ends_are_told():
    tris = np.concatenate([_pipe(0, 0.15), _pipe(0.165, 0.4)])
    got = lids_on(tris, [_port("in", "inlet", 0), _port("out", "outlet", 0.4)])
    assert not got["ok"] and not got["connected"] and "check" in got
    assert sorted(round(c["at_mm"][0]) for c in got["closed_as_wall"]) == [150, 165]


def test_the_flood_from_behind_an_opening_gets_out_at_the_gap():
    # (the pieces' cut ends not closed: what the staging leaves when it cannot read them as mouths)
    def disc(x):
        r = _ring(x, R)
        return np.stack([np.broadcast_to([x, 0.0, 0.0], r.shape), r, np.roll(r, -1, axis=0)], axis=1)
    lids = [disc(0.0), disc(0.4)]
    start = SimpleNamespace(centroid=np.array([0.4, 0, 0]), normal=np.array([1.0, 0, 0]), diameter=2 * R)
    gap = np.concatenate([_pipe(0, 0.15), _pipe(0.165, 0.4)])
    got = _flooded(gap, np.concatenate(lids), [(start, lids[1])])
    assert got and 145 <= got["at_mm"][0] <= 170 and 5 <= got["gap_mm"] <= 30
    assert _flooded(_pipe(0, 0.4), np.concatenate(lids), [(start, lids[1])]) is None


def test_an_opening_that_is_nowhere_on_the_part_is_said():
    got = lids_on(_pipe(0, 0.4), [_port("in", "inlet", 0), _port("out", "outlet", 0.2, y=400.0)])
    assert not got["ok"] and got["problem"] == "an opening is not on the part" and "out" in got["why"]


def test_two_pipes_a_mouth_nobody_named_is_the_way_out():
    two = np.concatenate([_pipe(0, 0.4), _pipe(0, 0.4) + [0, 0.3, 0]])
    ports = [_port("in", "inlet", 0), _port("a", "outlet", 0.4), _port("b", "outlet", 0.4, y=300.0)]
    got = lids_on(two, ports)
    assert not got["ok"] and got["sealed"] is False
    assert math.dist(got["at_mm"], [0, 300, 0]) < 10
    # named, it closes - and that pipe still has no inlet
    got = lids_on(two, [*ports, _port("c", "outlet", 0, y=300.0)])
    assert got["sealed"] and not got["connected"] and not got["ok"]
    assert {tuple(s["openings"]): s["inlet_to_outlet"] for s in got["spaces"]} == {("a", "in"): True, ("b", "c"): False}
