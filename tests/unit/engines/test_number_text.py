# Responsibility: Verify the numbers of a solver file written from whole arrays read exactly as Python's own formatting of each would, and the rows laid out from them.
from __future__ import annotations

import io

import numpy as np
import pytest

from meshpipeline.engines import deck_rows as DR
from meshpipeline.engines import in_order as IO
from meshpipeline.engines import number_text as NT


def _hard(n: int = 4000) -> np.ndarray:
    """Numbers a rounding can go wrong on: every size of exponent, bit patterns at random, halves, the powers of ten and
    their neighbours, both zeros."""
    rng = np.random.default_rng(22)
    bits = rng.integers(0, 2 ** 64, n, dtype=np.uint64).view(np.float64)
    bits = bits[np.isfinite(bits) & (np.abs(bits) < 1e99) & (np.abs(bits) > 1e-99)]
    tens = 10.0 ** np.arange(-30, 31)
    return np.concatenate([rng.normal(size=n) * 0.1, rng.normal(size=n) * 10.0 ** rng.integers(-40, 40, n), bits,
                           rng.integers(-10 ** 6, 10 ** 6, n) / 2.0, rng.integers(-10 ** 6, 10 ** 6, n) / 1000.0,
                           tens, np.nextafter(tens, 0), np.nextafter(tens, np.inf), -tens, [0.0, -0.0, 1.0, 9.9999999999995]])


def _texts(width: int, n: int, fill) -> list[str]:
    """What a writer of number_text puts in its rows, the places it leaves empty dropped."""
    out = np.empty((n, width), np.uint8)
    fill(out)
    return [bytes(r).replace(b"\0", b"").decode("ascii") for r in out]


@pytest.mark.parametrize("figures", [6, 9, 13])
def test_every_number_reads_as_pythons_own_formatting(figures):
    v = _hard()
    got = _texts(NT.general_width(figures), len(v), lambda out: NT.general(v, figures, out))
    want = ["0" if x == 0 else f"{x:.{figures}g}" for x in v]
    wrong = [(repr(x), g, w) for x, g, w in zip(v.tolist(), got, want, strict=True) if g != w]
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("after, width", [(13, 21), (9, 16)])
def test_every_number_in_fixed_places_reads_as_pythons_own_formatting(after, width):
    v = _hard()
    got = _texts(width, len(v), lambda out: NT.scientific(v, after, out))
    # (one a figure too long for its places loses that figure, as Nastran's 16-place reals always did)
    want = [next(t for a in range(after, 0, -1) if len(t := f"{x:{width}.{a}E}") <= width) for x in v]
    wrong = [(repr(x), g, w) for x, g, w in zip(v.tolist(), got, want, strict=True) if g != w]
    assert not wrong, wrong[:5]


def test_whole_numbers_and_their_widths():
    n = np.array([0, 7, 10, 99, 100, 12345678, 2 ** 40])
    assert _texts(16, len(n), lambda out: NT.digits(n, out)) == [f"{int(x):>16d}" for x in n]
    assert NT.width(n) == len(str(2 ** 40))
    with pytest.raises(ValueError, match="does not fit 3 places"):
        NT.digits(n, np.empty((len(n), 3), np.uint8))


def test_a_pass_in_blocks_gives_every_row_once_and_in_order(monkeypatch):
    monkeypatch.setattr(IO, "BLOCK", 7)
    seen = [(s.start, s.stop) for s in IO.in_blocks(lambda s: s, 23, row_bytes=8.0)]
    assert seen == [(0, 7), (7, 14), (14, 21), (21, 23)] and list(IO.in_blocks(lambda s: s, 0, row_bytes=8.0)) == []


@pytest.mark.parametrize("nodes", [4, 10])
def test_the_measures_are_the_same_in_blocks_as_in_one_pass(monkeypatch, nodes):
    """The delivered figures and the worst element's place read the same however the elements are cut up."""
    from types import SimpleNamespace

    from meshpipeline.engines import fea_quality as FQ
    from meshpipeline.engines import solid_shape as SS
    rng = np.random.default_rng(3)
    base = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1.0]])
    if nodes == 10:
        base = np.vstack([base, [(base[a] + base[b]) / 2 for a, b in FQ._EDGES]])
    n = 203
    X = (base[None] + 0.25 * rng.normal(size=(n, nodes, 3))).reshape(-1, 3)
    els = np.arange(n * nodes).reshape(n, nodes)
    mesh = SimpleNamespace(node_ids=np.arange(1, len(X) + 1), xyz=X, elements=els + 1, element_nodes=None,
                           element_tags=np.arange(1, n + 1))
    whole, shape = FQ.measure(mesh), SS.element_measures(X, els, "CTETRA")
    assert whole["fea_inverted"] > 0 and any(whole["over_limit"].values()), "the case has bad elements to place"
    monkeypatch.setattr(IO, "BLOCK", 17)
    monkeypatch.setattr(SS, "BLOCK", 17)
    assert FQ.measure(mesh) == whole
    cut = SS.element_measures(X, els, "CTETRA")
    assert set(cut) == set(shape) and all(np.array_equal(cut[k], shape[k], equal_nan=True) for k in shape)


def _written(fn, *a, **k) -> list[str]:
    out = io.BytesIO()
    fn(out, *a, **k)
    return out.getvalue().decode("ascii").splitlines()


def test_a_decks_rows_are_laid_out_as_each_solvers_format_says():
    """The formats themselves, a row at a time: Abaqus's free fields, Nastran's large-field GRID* and small-field cards,
    Ansys's NBLOCK (3i9,6e21.13e3) and EBLOCK (19i9)."""
    from meshpipeline.engines.fea_writers import _cards, _f16
    from meshpipeline.engines.gmsh.abaqus_deck import _coord
    ids = np.array([1, 22, 333, 40404])
    xyz = np.array([[0.0, -0.0, 1.5], [1e-7, -12.25, 3.0], [1 / 3, 2e5, -1e-12], [-1e-101, 7.0, 0.1]])
    assert _written(DR.inp_nodes, ids, xyz) == [f"{i}, " + ", ".join(_coord(x) for x in p) for i, p in zip(ids, xyz, strict=True)]
    want = []
    for i, (x, y, z) in zip(ids, xyz, strict=True):
        want += [f"{'GRID*':<8}{i:>16d}{'':>16}{_f16(x)}{_f16(y)}*", f"{'*':<8}{_f16(z)}"]
    assert _written(DR.bdf_nodes, ids, xyz) == want
    assert _written(DR.cdb_nodes, ids[:3], xyz[:3]) == [
        f"{i:>9d}{0:>9d}{0:>9d}{x:21.13E}{y:21.13E}{z:21.13E}" for i, (x, y, z) in zip(ids[:3], xyz[:3], strict=True)]
    for nodes in (4, 6, 8, 10, 20):
        conn = np.arange(1, 3 * nodes + 1).reshape(3, nodes) * 37
        inp = []
        for e, row in enumerate(conn, start=99):
            cells = [str(e), *map(str, row)]
            cut = [", ".join(cells[i:i + DR.MAX_ENTRIES]) for i in range(0, len(cells), DR.MAX_ENTRIES)]
            inp += [t + ("," if i < len(cut) - 1 else "") for i, t in enumerate(cut)]
        assert _written(DR.inp_elements, 99, conn) == inp, nodes
        assert _written(DR.bdf_elements, "CTETRA", 99, 1, conn) == [
            t for e, row in enumerate(conn, start=99) for t in _cards("CTETRA", [e, 1, *row.tolist()])], nodes
        cdb = []
        for e, row in enumerate(conn, start=99):
            head = [1, 1, 1, 1, 0, 0, 0, 0, nodes, 0, e]
            cdb.append("".join(f"{v:>9d}" for v in [*head, *row[:8]]))
            cdb += ["".join(f"{v:>9d}" for v in row[8:])] if nodes > 8 else []
        assert _written(DR.cdb_elements, 99, conn) == cdb, nodes
    assert _written(DR.inp_elements, 1, np.zeros((0, 4), np.int64)) == []
