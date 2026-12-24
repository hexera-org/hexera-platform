from __future__ import annotations

import threading

import numpy as np
import pytest

from meshpipeline.engines import in_order as IO


@pytest.fixture
def cores(monkeypatch):
    from meshpipeline.cad import fork_map
    monkeypatch.setattr(fork_map, "limits", lambda: {"cpus": 6, "free_mb": 64_000})
    monkeypatch.setattr(IO, "ROWS", 50)


@pytest.mark.parametrize("columns", [2, 3, 4])
def test_rows_sorted_on_many_cores_come_in_the_order_of_one(cores, columns):
    rng = np.random.default_rng(columns)
    for key in (rng.integers(0, 40, (5000, columns)),                       # many equal rows: they keep their order
                np.where(rng.random((5000, columns)) < 0.9, 7, rng.integers(0, 9, (5000, columns))),   # nearly all alike
                rng.integers(0, 2 ** 31 - 1, (5000, columns)).astype(np.int32),
                np.zeros((5000, columns), np.int64), np.zeros((0, columns), np.int64)):
        assert np.array_equal(IO.row_order(key), np.lexsort(key.T[::-1]))


def test_the_rows_are_shared_out(cores, monkeypatch):
    seen = set()
    one = np.lexsort
    monkeypatch.setattr(IO.np, "lexsort", lambda k: seen.add((threading.get_ident(), k.shape[1])) or one(k))
    IO.row_order(np.random.default_rng(0).integers(0, 10 ** 6, (6000, 3)))
    assert len(seen) > 1 and max(n for _t, n in seen) < 2000
