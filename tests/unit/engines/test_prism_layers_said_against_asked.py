# Responsibility: Verify LAY-tmp1 on the layer stack: the full stack is said against the count asked (prism_layers.build `asked`, layer_census.built_layers). LAD-cfd-tmp42..tmp44 (re-spaced columns, the room-tops cut, the counted band) were switches off and are gone (20 Dec).
# Boundaries: pure numpy (vtk for the gap rays); no mesher.
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.engines.bodyfit import prism_layers as PL


def _grid(nx, ny, f):
    u, v = np.meshgrid(np.linspace(0, 1, nx), np.linspace(0, 1, ny), indexing="ij")
    V = np.array([f(a, b) for a, b in zip(u.ravel(), v.ravel(), strict=True)], dtype=float)
    T = []
    for i in range(nx - 1):
        for j in range(ny - 1):
            p, q, r, s = i * ny + j, (i + 1) * ny + j, (i + 1) * ny + j + 1, i * ny + j + 1
            T += [(p, q, r), (p, r, s)]
    return V, np.array(T)


def _graded_box(n=10, power=2.5):
    """A closed box 0..10 x 0..4 x 0..4 mm facing out, its cells far smaller near x = 0 than near x = 10."""
    lo, hi = np.zeros(3), np.array([10.0, 4.0, 4.0])
    faces = [
        (lambda a, b: [lo[0], lo[1] + a * hi[1], lo[2] + b * hi[2]], True),
        (lambda a, b: [hi[0], lo[1] + a * hi[1], lo[2] + b * hi[2]], False),
        (lambda a, b: [a * hi[0], lo[1], b * hi[2]], False),
        (lambda a, b: [a * hi[0], hi[1], b * hi[2]], True),
        (lambda a, b: [a * hi[0], b * hi[1], lo[2]], True),
        (lambda a, b: [a * hi[0], b * hi[1], hi[2]], False),
    ]
    Vs, Ts, off = [], [], 0
    for f, flip in faces:
        V, T = _grid(n, n, f)
        Vs.append(V)
        Ts.append((T[:, [0, 2, 1]] if flip else T) + off)
        off += len(V)
    key, inv = np.unique(np.round(np.vstack(Vs), 9), axis=0, return_inverse=True)
    V, T = key, inv.ravel()[np.vstack(Ts)]
    V[:, 0] = 10.0 * (V[:, 0] / 10.0) ** power
    return V, T


def test_lay_tmp1_the_full_stack_is_said_against_the_count_asked():
    V, T = _graded_box()
    full = PL.build(V, T, first=0.05, growth=1.2, n=4)
    short = PL.build(V, T, first=0.05, growth=1.2, n=4, asked=6)
    r, s = full.record, short.record
    # the count asked is built: one share, the same both ways
    assert r["stack_layers_asked"] == r["stack_layers_built"] == 4
    assert r["wall_full_stack_share"] == r["wall_full_built_share"] > 0.5
    # four built of six asked: no full stack against the asked count; the share with every built layer said apart
    assert (s["stack_layers_asked"], s["stack_layers_built"]) == (6, 4)
    assert s["wall_full_stack_share"] == 0.0
    assert s["wall_full_built_share"] == r["wall_full_built_share"]
    assert s["full_stack_rule"] == PL.RULE_FULL_ASKED
    # an asked count under the built one never lowers it
    assert PL.build(V, T, first=0.05, growth=1.2, n=4, asked=2).record["stack_layers_asked"] == 4


def test_lay_tmp1_the_census_full_stack_is_the_asked_count():
    from meshpipeline.engines import layer_census as LC
    per = {"body": {"area_m2": 1.0, "layers_by_area": {0: 0.2, 6: 0.3, 12: 0.5}, "layer_count_basis": "extrusion"}}
    b = LC.built_layers(per, 12, asked=15)
    # 12 aimed of 15 asked: no full stack; the aimed stack on half the wall said apart; half of 15 is 8
    assert b["full_area_pct"] == 0.0 and b["full_aimed_area_pct"] == pytest.approx(50.0)
    assert b["half_of_asked"] == 8 and b["half_area_pct"] == pytest.approx(50.0)
    same = LC.built_layers(per, 12)
    assert same["full_area_pct"] == same["full_aimed_area_pct"] == pytest.approx(50.0)
