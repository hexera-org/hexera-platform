# Responsibility: Verify what the layer passes keep between them: the wall's net (its edges, the two triangles at each, the triangles round a node) against counting them one by one, an answer handed out again only for the same question, and the crossing search asked again after a change - on one core or many - finding what every pair judged afresh finds.
# Boundaries: pure numpy on small synthetic walls; no mesher.
from __future__ import annotations

from collections import defaultdict

import numpy as np
import pytest
from tests.unit.engines.test_bodyfit_prism_layers import _box, _grid

from meshpipeline.engines import in_order as IO
from meshpipeline.engines import vec3
from meshpipeline.engines.bodyfit import crossings as X
from meshpipeline.engines.bodyfit import prism_layers as PL
from meshpipeline.engines.bodyfit import wall_net as WN


def _cores(monkeypatch, n):
    monkeypatch.setattr("meshpipeline.cad.fork_map.limits", lambda: {"cpus": float(n), "free_mb": 1e6})


def test_the_net_holds_every_edge_pair_and_ring_of_a_wall():
    V, T = _box([0, 0, 0], [3, 2, 1], 4)
    T = np.vstack([T[5:], T[:5]])
    net = WN.WallNet(T, len(V))
    sides = defaultdict(list)
    for t, r in enumerate(T.tolist()):
        for k in range(3):
            sides[tuple(sorted((r[k], r[(k + 1) % 3])))].append((t, (r[k], r[(k + 1) % 3])))
    assert net.edges.tolist() == [list(e) for e in sorted(sides)]
    t1, t2, e1, e2 = net.pairs
    got = {tuple(sorted(e)): {(int(a), tuple(e)), (int(b), tuple(f))}
           for a, b, e, f in zip(t1, t2, e1.tolist(), e2.tolist(), strict=True)}
    assert got == {k: set(v) for k, v in sides.items() if len(v) == 2} and len(got) == len(t1) > 0
    start, faces = net.faces_at
    for i in range(len(V)):
        assert sorted(faces[start[i]:start[i + 1]].tolist()) == np.flatnonzero((T == i).any(axis=1)).tolist()
    ask = np.array([7, 0, 3])
    assert net.faces_of(ask).tolist() == np.flatnonzero(np.isin(T, ask).any(axis=1)).tolist()
    at, far, edge = WN.ends_at(net.edges, len(V))
    for i in range(len(V)):
        assert {(i, int(j)) for j in far[at[i]:at[i + 1]]} == {(i, a + b - i) for a, b in net.edges.tolist() if i in (a, b)}
        assert all(i in net.edges[e] for e in edge[at[i]:at[i + 1]])


def test_the_same_wall_has_one_net_and_a_kept_answer_only_for_the_same_question():
    V, T = _box([0, 0, 0], [1, 1, 1], 3)
    WN.let_go()
    net = WN.net_of(T, len(V))
    assert WN.net_of(T, len(V)) is net and WN.net_of(T, 0) is net and WN.net_of(T.copy(), len(V)) is not net
    made = []

    def make():
        made.append(1)
        return len(made)
    a = np.arange(4.0)
    assert net.once("x", make, a, 1.0, None) == 1 and net.once("x", make, a.copy(), 1.0, None) == 1
    a[2] = 9.0                                                     # changed in place: another question
    assert net.once("x", make, a, 1.0, None) == 2
    assert net.once("x", make, a, 1.0, (a, a)) == 3 and net.once("x", make, a, 1.0, (a, a)) == 3
    assert net.once("y", make, a, 1.0, (a, a)) == 4


def test_two_stacks_on_one_wall_are_the_stacks_each_would_be_alone():
    V, T = _grid(16, 14, lambda a, b: [10 * a, 8 * b, 1.5 * np.sin(4 * a) * np.cos(3 * b)])
    kw = [{"first": 0.05, "growth": 1.3, "n": 4}, {"first": 0.05, "growth": 1.3, "n": 4, "stepped": True},
          {"first": 0.1, "growth": 1.2, "n": 3}]
    WN.let_go()
    after = [PL.build(V, T, **k) for k in kw]
    for st, k in zip(after, kw, strict=True):
        WN.let_go()
        alone = PL.build(V, T, **k)
        assert np.array_equal(st.s, alone.s) and np.array_equal(st.D, alone.D) and st.record == alone.record
        assert np.array_equal(st.layered, alone.layered)


@pytest.mark.parametrize("cores", [1, 6])
def test_the_crossing_search_asked_again_after_a_change_finds_what_a_fresh_one_finds(cores, monkeypatch):
    _cores(monkeypatch, cores)
    monkeypatch.setattr(X, "SLAB_ROWS", 60)
    monkeypatch.setattr(X, "NEAR_CELLS", 16)
    rng = np.random.default_rng(3)
    Va, Ta = _grid(22, 20, lambda a, b: [10 * a, 10 * b, 3 * a])
    Vb, Tb = _grid(19, 23, lambda a, b: [10 * a, 10 * b, 3 * a + 0.15 + 0.2 * np.sin(9 * a)])
    P, F = np.vstack([Va, Vb]), np.vstack([Ta, Tb + len(Va)])
    kept, seen = X.Crossings(), set()
    for _ in range(6):
        i, j = np.triu_indices(len(F), 1)
        shared = (F[i][:, :, None] == F[j][:, None, :]).sum(axis=(1, 2))
        i, j = i[shared == 0], j[shared == 0]
        Q = P[F]
        hit = np.zeros(len(i), bool)
        for a, b in ((i, j), (j, i)):
            for k in range(3):
                hit |= X.seg_hits_tri(Q[a, k], Q[a, (k + 1) % 3], Q[b, 0], Q[b, 1], Q[b, 2])
        want = np.unique(np.concatenate([i[hit], j[hit]]))
        assert set(want) <= set(kept(P, F).tolist())              # (and those that share one corner)
        assert np.array_equal(kept(P, F), X.crossing_triangles(P, F))
        seen.add(len(want))
        # some points move, some triangles go, the rest change places
        P = P.copy()
        m = rng.choice(len(P), 12, replace=False)
        P[m, 2] += rng.normal(0, 0.2, 12)
        F = F[rng.permutation(len(F))[3:]]
    assert len(seen) > 1 and max(seen) > 0


def test_the_rows_are_shared_out_once_each_in_order(monkeypatch):
    for cores in (1, 5):
        _cores(monkeypatch, cores)
        with IO.Rows(1003, least=50) as rows:
            for _ in range(3):
                got = rows(lambda lo, hi: np.arange(lo, hi))
                assert np.array_equal(np.concatenate(got), np.arange(1003))
        assert (len(got) > 1) == (cores > 1)
    with IO.Rows(0) as rows:
        assert rows(lambda lo, hi: hi - lo) == [0]


def test_the_products_are_numpys():
    a, b = np.random.default_rng(1).normal(size=(2, 50, 3))
    assert np.allclose(vec3.cross(a, b), np.cross(a, b), atol=1e-15) and np.allclose(vec3.dot(a, b), (a * b).sum(axis=1))
    assert np.allclose(vec3.length(a), np.linalg.norm(a, axis=1))
    assert np.allclose(vec3.length(vec3.unit(a)), 1.0) and not vec3.unit(np.zeros((2, 3))).any()
