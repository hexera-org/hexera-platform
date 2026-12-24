"""The rows that are the same, as np.unique says it to the last number: a big triangle file waits on this at every step."""
from __future__ import annotations

import itertools

import numpy as np
import pytest

from meshpipeline.cad.ingest import surface as S
from meshpipeline.cad.same_rows import _one_number, unique_rows

RNG = np.random.default_rng(3)
TABLES = {
    "corners": RNG.integers(-3, 4, (400, 3)) * 0.1,
    "corners as a file holds them": (RNG.integers(-3, 4, (400, 3)) * 0.1).astype(np.float32),
    "sides": np.sort(RNG.integers(0, 12, (500, 2)), axis=1),
    "triangles and their group": np.c_[RNG.integers(0, 4, (500, 3)), RNG.integers(-1, 3, 500)],
    "too wide for one number": RNG.integers(0, 3, (300, 3)) * (2**62 // 2),
    "negative": RNG.integers(-9, -1, (200, 2)),
    "unsigned": RNG.integers(0, 5, (200, 2)).astype(np.uint32),
    "one column": RNG.integers(0, 5, (50, 1)),
    "one row": np.array([[1.0, 2.0, 3.0]]),
    "all the same": np.ones((7, 3)),
    "none": np.empty((0, 3)),
}


@pytest.mark.parametrize("name", TABLES)
def test_the_answer_is_numpys_own_in_every_part(name):
    a = TABLES[name]
    for asked in itertools.product((False, True), repeat=3):
        kw = dict(zip(("return_index", "return_inverse", "return_counts"), asked, strict=True))
        want, got = np.unique(a, axis=0, **kw), unique_rows(a, **kw)
        if not any(asked):
            want, got = (want,), (got,)
        assert len(want) == len(got)
        for w, g in zip(want, got, strict=True):
            assert np.ravel(w).tolist() == np.ravel(g).tolist(), (name, kw)
            assert w.dtype == g.dtype


def test_minus_zero_is_zero_as_it_is_for_numpy():
    a = np.array([[0.0, 1.0], [-0.0, 1.0], [0.0, 2.0]])
    assert unique_rows(a, return_inverse=True)[1].tolist() == np.ravel(np.unique(a, axis=0, return_inverse=True)[1]).tolist() == [0, 0, 1]


def test_whole_numbers_that_do_not_fit_together_are_never_forced_into_one():
    assert _one_number(TABLES["sides"]) is not None
    assert _one_number(TABLES["too wide for one number"]) is None
    assert _one_number(TABLES["corners"]) is None


def test_the_cleaning_of_a_triangle_file_compares_no_rows_one_by_one(monkeypatch):
    """np.unique(axis=0) took most of an upload's first minute at a million triangles."""
    n = 12
    x, y = np.meshgrid(np.arange(n + 1.0), np.arange(n + 1.0), indexing="ij")
    at = lambda i, j: i * (n + 1) + j  # noqa: E731
    t = [q for i in range(n) for j in range(n) for q in ([at(i, j), at(i + 1, j), at(i + 1, j + 1)], [at(i, j), at(i + 1, j + 1), at(i, j + 1)])]
    flat = np.c_[x.ravel(), y.ravel(), 0 * x.ravel()]
    corners = flat[np.array([*t, t[0], t[5][::-1]])]            # (one written twice, one the other way round)
    real = np.unique

    def slow(a, *args, axis=None, **kw):
        assert axis is None, "rows compared one by one"
        return real(a, *args, **kw)

    monkeypatch.setattr(S.np, "unique", slow)
    mesh = S.clean(S._from_corners(corners))
    assert mesh.n_triangles >= len(t) and S.stats(mesh)["open_edges"] == 4 * n


def _walked_alike(t: np.ndarray) -> int:
    """Sides two triangles share and walk the same way, so that one of them faces the wrong way."""
    he = np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]])
    _, edge, uses = np.unique(np.sort(he, axis=1), axis=0, return_inverse=True, return_counts=True)
    _, ways = np.unique(he[uses[np.ravel(edge)] == 2], axis=0, return_counts=True)
    return int((ways == 2).sum())


def _band(n: int, at: int, twisted: bool = False) -> list[list[int]]:
    v = np.arange(2 * n) + at
    out: list[list[int]] = []
    for i in range(n):
        j = (i + 1) % n
        c, d = (v[2 * j], v[2 * j + 1])[::-1 if twisted and j == 0 else 1]
        out += [[v[2 * i], c, v[2 * i + 1]], [v[2 * i + 1], c, d]]
    return out


def test_every_piece_is_turned_to_face_as_most_of_it_did():
    t = np.array([q for k in range(40) for q in _band(6, 100 * k)])
    turned = np.zeros(len(t), dtype=bool)
    turned[[0, 25, 26, *range(48, 58)]] = True           # one of the first piece, two of the third, ten of the fifth's twelve
    t[turned] = t[turned][:, ::-1]
    want = turned.copy()
    want[48:60] = ~want[48:60]
    assert S._consistent_flips(t).tolist() == want.tolist()


def test_a_band_with_a_twist_gets_an_answer_and_does_not_touch_its_neighbour():
    t = np.array([*_band(5, 0, twisted=True), *_band(5, 50)])
    t[12] = t[12][::-1]
    flips = S._consistent_flips(t)
    assert np.flatnonzero(flips[10:]).tolist() == [2] and flips[:10].sum() <= 5


def test_two_triangles_with_two_sides_in_common_are_one_pair_not_two():
    """Their agreement was added up and read as its opposite: the right one was turned (made up, no file known)."""
    t = np.array([[0, 1, 2], [1, 0, 3], [3, 0, 2], [3, 2, 0], [2, 1, 4], [7, 8, 9], [8, 7, 9][::-1]])
    t[4] = t[4][::-1]
    turned = np.where(S._consistent_flips(t)[:, None], t[:, ::-1], t)
    assert _walked_alike(turned) < _walked_alike(t) and _walked_alike(turned) == 0
