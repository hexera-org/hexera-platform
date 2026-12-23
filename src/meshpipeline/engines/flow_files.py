# Responsibility: Write a finished flow mesh as the files other solvers read - the Ansys Fluent mesh and the EnSight Gold case - straight from its polyMesh, byte for byte as OpenFOAM's foamMeshToFluent and foamToEnsight (v2412) write them, on any machine, in blocks on all its cores.
# Owns: the two formats' layout, and the zip whose entries are deflated in parallel.
# Boundaries: pure numpy over engines/cfd_cell_measures.read's arrays; it runs no OpenFOAM, checks nothing and decides nothing. Which files a mesh offers, their names and their record are engines/cfd_exports'.
# Collaborates with: engines/cfd_exports.py (calls it), engines/cfd_cell_measures.py (the mesh as read), engines/in_order.py (the blocks on the cores).
"""WHY OUR OWN WRITERS (22 Dec).

OpenFOAM's converters take one core and read the mesh again each: 34 s and 37 s on a fan of 4.4 M cells, on every build
Opus made, on the mesh machine, before anyone saw the mesh. These write the same bytes from the arrays, a block of
faces or cells at a time on every core, and need no OpenFOAM - so the files are written once, for the mesh delivered,
on the worker that delivers it.

THE ONE DIFFERENCE. A point is the number its text in the mesh stands for, rounded once. OpenFOAM reads some of those texts
one bit off, and where the eleventh figure is a tie that turns it over: 71 of the 2.8 million points of a fan (lab, 22 Dec),
1e-12 m each. These have the mesh's own.

Every number below is the format's own: Fluent's section numbers, EnSight's 80-character records and its element order.
"""
from __future__ import annotations

import os
import zipfile
import zlib
from collections.abc import Callable, Iterable, Iterator
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.engines.cfd_cell_measures import cell_faces, kept, kind_of_cells
from meshpipeline.engines.in_order import in_order

#: faces, cells or points worked on at a time: small enough that a few on every core is little memory, large enough
#: that the work is numpy's and not the loop's
BLOCK = 1 << 17
#: the text of one block, at most: a Fluent face of 4 corners is about 60 bytes, a point about 58
_BLOCK_BYTES = 40 * BLOCK * 8
#: a file already packed (a zip) or tiny gains nothing from a stronger level
ZIP_LEVEL = 1
_HEX = np.frombuffer(b"0123456789abcdef", np.uint8)
_SPACE, _NL, _ZERO = 32, 10, 48

Piece = Callable[[], "bytes | np.ndarray"]


# ----------------------------------------------------------------------------------------------- numbers as text
def _digits(v: np.ndarray, base: int, out: np.ndarray) -> None:
    """Each value of `v` (n,) right-aligned in `out` (n, width) in base 10 or 16, no leading zeros (their places are
    left 0, the byte _joined drops)."""
    v = v.astype(np.uint32, copy=True)
    for k in range(out.shape[1] - 1, -1, -1):
        d = (v & 15) if base == 16 else (v % 10)
        ch = _HEX[d]
        if k < out.shape[1] - 1:
            ch = np.where(v > 0, ch, 0)
        out[:, k] = ch
        v = (v >> 4) if base == 16 else (v // 10)


def _width(top: int, base: int) -> int:
    return len(f"{int(top):x}") if base == 16 else len(str(int(top)))


def _joined(rows: np.ndarray) -> np.ndarray:
    """The rows' bytes end to end, the empty places (0) dropped."""
    flat = rows.ravel()
    return flat[flat != 0]


#: exact powers of ten in the 80-bit float (its 64-bit mantissa holds 5^27)
_TEN = np.array([10 ** k for k in range(28)], np.longdouble) if np.finfo(np.longdouble).nmant >= 63 else None
_SCI_DIGITS = 10


def _scientific(x: np.ndarray, out: np.ndarray) -> None:
    """C's "%.10e" of each value of `x` (n,), right-aligned in `out` (n, 17), the sign's place 0 where there is none.
    The 11 digits come from the 80-bit float, where the scaled value carries a rounding error of at most one part in
    2^63; a value that near to a tie (and one past the exact powers, or not finite) is written by the C library."""
    out[:] = 0
    a = np.abs(x)
    ok = np.isfinite(x) & (a > 0)
    e = np.zeros(len(x), np.int64)
    e[ok] = np.floor(np.log10(a[ok])).astype(np.int64)
    hard = ~np.isfinite(x)
    n = np.zeros(len(x), np.int64)
    if _TEN is None:
        hard |= ok
    else:
        shift = _SCI_DIGITS - e
        hard |= ok & (np.abs(shift) >= len(_TEN) - 1)
        for _ in range(2):                          # (log10 may land one off at a power of ten: once more there)
            use = np.flatnonzero(ok & ~hard)
            s = shift[use]
            v = a[use].astype(np.longdouble)
            t = np.where(s >= 0, v * _TEN[np.maximum(s, 0)], v / _TEN[np.maximum(-s, 0)])
            r = np.floor(t + np.longdouble(0.5))
            near = np.abs(np.abs(t - np.floor(t)) - np.longdouble(0.5)) < np.longdouble(1e-6)
            n[use] = r.astype(np.int64)
            hard[use[near]] = True
            low, high = n[use] < 10 ** _SCI_DIGITS, n[use] >= 10 ** (_SCI_DIGITS + 1)
            if not (low | high).any():
                break
            shift[use[low]] += 1
            shift[use[high]] -= 1
            e[use[low]] -= 1
            e[use[high]] += 1
        else:
            use = np.flatnonzero(ok & ~hard)
            hard[use[(n[use] < 10 ** _SCI_DIGITS) | (n[use] >= 10 ** (_SCI_DIGITS + 1))]] = True
    neg = np.signbit(x)
    out[neg, 0] = ord("-")
    d = n.copy()
    for k in range(12, 2, -1):
        out[:, k] = _ZERO + d % 10
        d //= 10
    out[:, 2] = ord(".")
    out[:, 1] = _ZERO + d
    out[:, 13] = ord("e")
    out[:, 14] = np.where(e < 0, ord("-"), ord("+"))
    ae = np.abs(e)
    out[:, 15] = _ZERO + ae // 10
    out[:, 16] = _ZERO + ae % 10
    for i in np.flatnonzero(hard | (ae > 99)):
        t = np.frombuffer(b"%.10e" % float(x[i]), np.uint8)
        out[i] = 0
        if len(t) <= out.shape[1]:
            out[i, :len(t)] = t
        else:
            raise ValueError(f"a point at {x[i]} m cannot be written")


# ------------------------------------------------------------------------------------------------------- Fluent
#: a boundary's kind in the zone line and its code in the face header, as foamMeshToFluent writes them
FLUENT_KIND = {"wall": ("wall", 3), "symmetryPlane": ("symmetry", 7), "symmetry": ("symmetry", 7)}
FLUENT_OTHER = ("pressure-outlet", 4)
#: the first boundary zone's number (1 the cells, 2 the inner faces)
_FLUENT_FIRST_ZONE = 10
#: each cell kind's number (cell_census.KINDS' order: hexahedron, prism, tetrahedron, pyramid, polyhedron)
_FLUENT_CELL = np.array([4, 6, 2, 5, 7], np.uint8)
#: how many cell kinds stand on a line, and in a group of it
_FLUENT_LINE, _FLUENT_GROUP = 25, 5


def _fluent_points(m: dict, a: int, b: int) -> np.ndarray:
    P = m["points"][a:b]
    rows = np.zeros((len(P), 4 + 3 * 18), np.uint8)
    rows[:, :4] = _SPACE
    for k in range(3):
        at = 4 + 18 * k
        _scientific(np.asarray(P[:, k], np.float64), rows[:, at:at + 17])
        rows[:, at + 17] = _SPACE if k < 2 else _NL
    return _joined(rows)


def _fluent_faces(m: dict, a: int, b: int) -> np.ndarray:
    """"    n v1 .. vn c0 c1" of faces a..b, every number in hex from 1: an inner face's neighbour and its owner; a
    boundary face's owner and 0, its corners last to first."""
    size, first, V = np.asarray(m["size"][a:b]), np.asarray(m["start"][a:b]), m["verts"]
    ni, n = len(m["neighbour"]), b - a
    k = int(size.max())
    wv, wc, wn = _width(len(m["points"]), 16), _width(m["n_cells"], 16), _width(k, 16)
    rows = np.zeros((n, 4 + wn + 1 + k * (wv + 1) + 2 * (wc + 1)), np.uint8)
    rows[:, :4] = _SPACE
    at = 4
    _digits(size, 16, rows[:, at:at + wn])
    at += wn
    rows[:, at] = _SPACE
    at += 1
    v = V[int(first[0]): int(first[-1]) + int(size[-1])]
    first = first - int(first[0])
    whole = bool((size == k).all())
    inner = a < ni                                   # (the pieces never cross from the inner faces to a boundary)
    for c in range(k):
        if whole:
            _digits(v[(c if inner else k - 1 - c)::k] + 1, 16, rows[:, at:at + wv])
            rows[:, at + wv] = _SPACE
        else:
            on = np.flatnonzero(size > c)
            part = np.zeros((len(on), wv + 1), np.uint8)
            _digits(v[first[on] + (c if inner else size[on] - 1 - c)] + 1, 16, part[:, :wv])
            part[:, wv] = _SPACE
            rows[on, at:at + wv + 1] = part
        at += wv + 1
    one, two = at, at + wc + 1
    _digits(np.asarray(m["owner"][a:b]) + 1, 16, rows[:, (two if inner else one):][:, :wc])
    if inner:
        _digits(np.asarray(m["neighbour"][a:b]) + 1, 16, rows[:, one:one + wc])
    else:
        rows[:, two + wc - 1] = _ZERO
    rows[:, one + wc] = _SPACE
    rows[:, two + wc] = _NL
    return _joined(rows)


def _fluent_cells(kind: np.ndarray, a: int, b: int) -> np.ndarray:
    """The cells' kinds a..b, `_FLUENT_LINE` to a line, a second space between the groups (a starts a line)."""
    ch = _ZERO + _FLUENT_CELL[kind[a:b]]
    n = len(ch)
    lines = -(-n // _FLUENT_LINE)
    full = np.zeros(lines * _FLUENT_LINE, np.uint8)
    full[:n] = ch
    full = full.reshape(lines, _FLUENT_LINE)
    rows = np.zeros((lines, 4 + 2 * _FLUENT_LINE + (_FLUENT_LINE // _FLUENT_GROUP - 1)), np.uint8)
    rows[:, :4], rows[:, -1] = _SPACE, _NL
    at = 4
    for c in range(_FLUENT_LINE):
        if c:
            for _ in range(2 if c % _FLUENT_GROUP == 0 else 1):
                rows[:, at] = np.where(full[:, c] > 0, _SPACE, 0)
                at += 1
        rows[:, at] = full[:, c]
        at += 1
    return _joined(rows)


def fluent(m: dict, patches: list[dict], kind: np.ndarray, *, zones: dict[str, tuple[str, str, int]] | None = None,
           ) -> Iterator[Piece]:
    """The Fluent mesh of `m` in pieces, in the file's order. `patches`: {name, type, start_face, n_faces} in the
    boundary file's order; `zones`: per patch the (zone name, Fluent type, face code) to write in place of the
    converter's own (cfd_exports: a confirmed role)."""
    np_, nc, nf, ni = len(m["points"]), m["n_cells"], len(m["size"]), len(m["neighbour"])
    head = ('(0 "OpenFOAM to Fluent Mesh File")\n\n(0 "Dimension:")\n(2 3)\n\n(0 "Grid dimensions:")\n'
            f"(10 (0 1 {np_:x} 0 3))\n(12 (0 1 {nc:x} 0 0))\n(13 (0 1 {nf:x} 0 0))\n\n(10 (3 1 {np_:x} 1 3)\n(\n")
    yield lambda: head.encode()
    for a, b in _spans(0, np_):
        yield partial(_fluent_points, m, a, b)
    yield lambda: f"))\n\n(13 (2 1 {ni:x} 2 0)\n(\n".encode()
    for a, b in _spans(0, ni):
        yield partial(_fluent_faces, m, a, b)
    yield lambda: b"))\n"
    lines = ["(39 (1 fluid fluid-1)())", "(39 (2 interior interior-1)())"]
    for i, p in enumerate(patches):
        word, code = FLUENT_KIND.get(str(p["type"]), FLUENT_OTHER)
        name = str(p["name"])
        if zones and name in zones:
            name, word, code = zones[name]
        a, n = int(p["start_face"]), int(p["n_faces"])
        zone = _FLUENT_FIRST_ZONE + i
        lines.append(f"(39 ({zone} {word} {name})())")
        yield partial(str.encode, f"(13 ({zone:x} {a + 1:x} {a + n:x} {code:x} 0)\n(\n")
        for f0, f1 in _spans(a, a + n):
            yield partial(_fluent_faces, m, f0, f1)
        yield lambda: b"))\n"
    yield lambda: f"(12 (1 1 {nc:x} 1 0)\n(\n".encode()
    for a, b in _spans(0, nc, _FLUENT_LINE):
        yield partial(_fluent_cells, kind, a, b)
    yield lambda: b"))\n"
    yield lambda: ("\n".join(lines) + "\n").encode()


def _spans(a: int, b: int, whole: int = 1) -> Iterator[tuple[int, int]]:
    step = max(1, BLOCK // whole) * whole
    for i in range(a, b, step):
        yield i, min(b, i + step)


# ------------------------------------------------------------------------------------------------------ EnSight
_RECORD = 80


def _word(s: str) -> bytes:
    return s.encode()[:_RECORD].ljust(_RECORD, b"\0")


def _int(*v: int) -> bytes:
    return np.asarray(v, "<i4").tobytes()


def _count(word: str, n: int) -> bytes:
    return _word(word) + _int(n)


def _singles(P: np.ndarray, a: int, b: int, k: int) -> np.ndarray:
    return P[a:b, k].astype("<f4")


def _after(head: bytes, v: np.ndarray, at: int, many: int) -> bytes:
    return head + v[at:at + many].tobytes()


class _CellFaces:
    """Each cell's faces in OpenFOAM's order: those it owns, then those it is the neighbour of, each by number."""

    def __init__(self, m: dict) -> None:
        self.at, self.faces = cell_faces(m)
        self.n_own = np.bincount(m["owner"], minlength=m["n_cells"])

    def of(self, cells: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray]:
        """(the k faces of each of `cells`, whether the cell owns each)."""
        at = self.at[cells][:, None] + np.arange(k)
        return self.faces[at], np.arange(k)[None, :] < self.n_own[cells][:, None]


def _corners(m: dict, faces: np.ndarray, own: np.ndarray, k: int) -> np.ndarray:
    """The k corners of each face (n,), first corner first, going round so that the face looks into the cell (the way
    OpenFOAM's shapes number a base): backwards for the cell that owns it."""
    f = m["verts"][m["start"][faces][:, None] + np.arange(k)]
    back = f[:, np.r_[0, np.arange(k - 1, 0, -1)]]
    return np.where(own[:, None], back, f)


def _over(m: dict, sides: np.ndarray, size: np.ndarray, base: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(the corner each corner of `base` (n, k) is joined to by an edge of the other faces that leaves the base, how
    often a row's faces walk such an edge: twice for each one)."""
    n, k = base.shape
    top = np.full((n, k), -1, np.int64)
    walked = np.zeros(n, np.int64)
    kmax = int(size.max())
    for c in range(kmax):
        for s in range(sides.shape[1]):
            f, sz = sides[:, s], size[:, s]
            on = np.flatnonzero(sz > c)
            st = m["start"][f[on]]
            p, q = m["verts"][st + c], m["verts"][st + (c + 1) % sz[on]]
            isp, isq = p[:, None] == base[on], q[:, None] == base[on]
            hp, hq = isp.any(1), isq.any(1)
            r = np.flatnonzero(hp & ~hq)
            top[on[r], np.argmax(isp[r], 1)] = q[r]
            walked[on[r]] += 1
            r = np.flatnonzero(hq & ~hp)
            top[on[r], np.argmax(isq[r], 1)] = p[r]
            walked[on[r]] += 1
    return top, walked


def _shapes(m: dict, cf: _CellFaces, cells: np.ndarray, kind: int) -> tuple[np.ndarray, np.ndarray]:
    """(the corners of `cells`, all of one kind, numbered as OpenFOAM's cell shapes: the base (a hexahedron's, a
    tetrahedron's first face, a prism's first triangle, a pyramid's square), then the corners over it; whether the cell
    is that shape). One edge must leave each base corner, to a corner of its own or, under a point, all to the one: a
    cell with the shape's count of faces put together some other way has no such numbering."""
    n_faces, n_base = {0: (6, 4), 1: (5, 3), 2: (4, 3), 3: (5, 4)}[kind]
    faces, own = cf.of(cells, n_faces)
    size = m["size"][faces]
    b = np.argmax(size == n_base, axis=1)
    rows = np.arange(len(cells))
    base = _corners(m, faces[rows, b], own[rows, b], n_base).astype(np.int64)
    others = np.arange(n_faces)[None, :].repeat(len(cells), 0)
    others = others[others != b[:, None]].reshape(len(cells), n_faces - 1)
    sides, ssize = np.take_along_axis(faces, others, 1), np.take_along_axis(size, others, 1)
    top, walked = _over(m, sides, ssize, base)
    ok = (top >= 0).all(1) & (walked == 2 * n_base)
    if kind in (2, 3):                              # one corner over them all
        ok &= (top == top[:, :1]).all(1)
        top = top[:, :1]
    else:
        for c in range(1, n_base):
            ok &= (top[:, c:] != top[:, :-c]).all(1)
    return np.concatenate([base, top], axis=1), ok


def true_kinds(m: dict, room_bytes: float) -> np.ndarray:
    """The cells' kinds (cell_census.KINDS) as OpenFOAM's converters see them: a cell counted by its faces as one of the
    plain shapes but put together some other way is a polyhedron."""
    def make() -> np.ndarray:
        kind = np.array(kind_of_cells(m))
        cf = _CellFaces(m)

        def fits(number: int, c: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            return c, _shapes(m, cf, c, number)[1]
        for number in range(4):
            cells = np.flatnonzero(kind == number)
            parts = (cells[a:b] for a, b in _spans(0, len(cells)))
            for c, ok in in_order(partial(fits, number), parts, piece_bytes=_BLOCK_BYTES, room_bytes=room_bytes):
                kind[c[~ok]] = 4
        return kind
    return kept(m, "true_kinds", make)


#: the elements in the order EnSight's part lists them, with cell_census.KINDS' number
_ENSIGHT_CELLS = (("tetra4", 2), ("pyramid5", 3), ("penta6", 1), ("hexa8", 0))


def _ensight_cells(m: dict, cf: _CellFaces, cells: np.ndarray, number: int) -> np.ndarray:
    return (_shapes(m, cf, cells, number)[0] + 1).astype("<i4")


def _ensight_poly(m: dict, cf: _CellFaces, cells: np.ndarray, part: str) -> np.ndarray:
    n = (cf.at[cells + 1] - cf.at[cells]).astype(np.int64)
    if part == "faces":
        return n.astype("<i4")
    run = np.arange(int(n.sum())) - np.repeat(np.cumsum(n) - n, n)
    at = np.repeat(cf.at[cells], n) + run
    faces = cf.faces[at]
    size = m["size"][faces].astype(np.int64)
    if part == "sizes":
        return size.astype("<i4")
    own = run < np.repeat(cf.n_own[cells], n)
    k = np.arange(int(size.sum())) - np.repeat(np.cumsum(size) - size, size)
    sz, fwd = np.repeat(size, size), np.repeat(own, size)
    at = np.repeat(m["start"][faces], size) + np.where(fwd, k, (sz - k) % sz)
    return (m["verts"][at] + 1).astype("<i4")


def ensight(m: dict, patches: list[dict], kind: np.ndarray) -> Iterator[Piece]:
    """The EnSight Gold geometry of `m` (C binary, 32-bit): the cells as one part, then one part for each patch."""
    yield lambda: b"".join(_word(s) for s in ("C Binary", "Ensight Geometry File", "Written by OpenFOAM 2412",
                                              "node id assign", "element id assign"))
    P = m["points"]
    yield lambda: _word("part") + _int(1) + _word("internalMesh") + _word("coordinates") + _int(len(P))
    for k in range(3):
        for a, b in _spans(0, len(P)):
            yield partial(_singles, P, a, b, k)
    cf = _CellFaces(m)
    for word, number in _ENSIGHT_CELLS:
        cells = np.flatnonzero(kind == number)
        if len(cells):
            yield partial(_count, word, len(cells))
            for a, b in _spans(0, len(cells)):
                yield partial(_ensight_cells, m, cf, cells[a:b], number)
    cells = np.flatnonzero(kind == 4)
    if len(cells):
        yield partial(_count, "nfaced", len(cells))
        for part in ("faces", "sizes", "corners"):
            for a, b in _spans(0, len(cells)):
                yield partial(_ensight_poly, m, cf, cells[a:b], part)
    # (a patch of no faces, and a 2D mesh's front and back, are no part: as foamToEnsight)
    shown = (p for p in patches if int(p["n_faces"]) and p["type"] != "empty")
    for number, p in enumerate(shown, 2):
        yield from _ensight_patch(m, p, number)


def _ensight_patch(m: dict, p: dict, number: int) -> Iterator[Piece]:
    a, n = int(p["start_face"]), int(p["n_faces"])
    size = np.asarray(m["size"][a:a + n]).astype(np.int64)
    groups = [(w, f) for w, f in (("tria3", np.flatnonzero(size == 3)), ("quad4", np.flatnonzero(size == 4)),
                                  ("nsided", np.flatnonzero((size != 3) & (size != 4)))) if len(f)]
    # the part's own points, in the order its elements first name them
    order = np.concatenate([f for _w, f in groups])
    sz = size[order]
    k = np.arange(int(sz.sum())) - np.repeat(np.cumsum(sz) - sz, sz)
    v = np.asarray(m["verts"][np.repeat(m["start"][a + order], sz) + k])
    uniq, first, back = np.unique(v, return_index=True, return_inverse=True)
    rank = np.empty(len(uniq), np.int64)
    by = np.argsort(first)
    rank[by] = np.arange(1, len(uniq) + 1)
    local = rank[back].astype("<i4")
    pts = m["points"][uniq[by]].astype("<f4")
    yield lambda: (_word("part") + _int(number) + _word(str(p["name"])) + _word("coordinates") + _int(len(pts))
                   + pts.T.tobytes())
    at = 0
    for word, f in groups:
        head = _word(word) + _int(len(f))
        if word == "nsided":
            head += size[f].astype("<i4").tobytes()
        many = int(size[f].sum())
        yield partial(_after, head, local, at, many)
        at += many


def ensight_entries(m: dict, patches: list[dict], kind: np.ndarray, *, name: str) -> Iterator[tuple[str, Iterable[Piece]]]:
    """The EnSight case's files (name in the zip, its pieces), as foamToEnsight lays them out under one folder."""
    yield f"ensight/{name}.case", [lambda: ensight_case("data/constant/geometry").encode()]
    yield "ensight/data/00000000/time", [lambda: b"#  index  time\n00000000 0\n"]
    yield "ensight/data/constant/geometry", ensight(m, patches, kind)


def ensight_case(geometry: str) -> str:
    """The .case file of one geometry at one time, 0."""
    return (f"FORMAT\ntype: ensight gold\n\nGEOMETRY\nmodel:          {geometry}\n\nTIME\ntime set:               1\n"
            "number of steps:        1\nfilename start number:  0\nfilename increment:     1\ntime values:\n"
            " 0.00000e+00 \n# end\n")


# --------------------------------------------------------------------------------------------------------- the zip
def of_file(path: Path) -> Iterator[Piece]:
    """A file's own bytes in pieces."""
    size = path.stat().st_size

    def read(at: int) -> bytes:
        with path.open("rb") as fh:
            fh.seek(at)
            got = fh.read(_FILE_BLOCK)
        if len(got) != min(_FILE_BLOCK, size - at):
            raise OSError(f"{path.name} changed while it was packed")
        return got
    for at in range(0, size, _FILE_BLOCK):
        yield partial(read, at)


#: a file is read and deflated in pieces of this size
_FILE_BLOCK = 8 << 20


def _deflated(piece: Piece) -> tuple[bytes, int, int]:
    """A piece as raw DEFLATE ending on a sync flush, so pieces made apart join as one stream (pigz's way); its CRC-32
    and its length."""
    data = piece()
    data = data if isinstance(data, bytes) else np.ascontiguousarray(data).tobytes()
    z = zlib.compressobj(ZIP_LEVEL, zlib.DEFLATED, -15)
    return z.compress(data) + z.flush(zlib.Z_SYNC_FLUSH), zlib.crc32(data), len(data)


def write_zip(dest: Path, entries: Iterable[tuple[str, Iterable[Piece]]], *, room_bytes: float) -> int:
    """A zip of `entries` (name, its pieces in order), the pieces made and deflated on every core within `room_bytes` of
    memory, through a temporary name: a zip that is there is a whole one. Its bytes."""
    from meshpipeline.engines.bucket_files import crc32_combine
    tmp = dest.with_name(dest.name + ".part")
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
            fh: Any = zf.fp
            for name, pieces in entries:
                info = zipfile.ZipInfo(name, date_time=_NO_TIME)
                info.compress_type, info.external_attr = zipfile.ZIP_DEFLATED, 0o644 << 16
                info.header_offset = fh.tell()
                info.CRC = info.file_size = info.compress_size = 0
                fh.write(info.FileHeader(zip64=True))
                crc = size = packed = 0
                for out, c, n in in_order(_deflated, pieces, piece_bytes=_BLOCK_BYTES, room_bytes=room_bytes):
                    fh.write(out)
                    crc, size, packed = crc32_combine(crc, c, n), size + n, packed + len(out)
                last = zlib.compressobj(ZIP_LEVEL, zlib.DEFLATED, -15).flush(zlib.Z_FINISH)
                fh.write(last)
                info.CRC, info.file_size, info.compress_size = crc, size, packed + len(last)
                end = fh.tell()
                fh.seek(info.header_offset)
                fh.write(info.FileHeader(zip64=True))
                fh.seek(end)
                # (what ZipFile keeps of an entry written through it: its place in the list at the zip's end)
                zf.filelist.append(info)
                zf.NameToInfo[info.filename] = info
                zf.start_dir = end
                zf._didModify = True  # type: ignore[attr-defined]
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    return dest.stat().st_size


#: the zip format's first day: the same mesh gives the same zip
_NO_TIME = (1980, 1, 1, 0, 0, 0)

__all__ = ["FLUENT_KIND", "FLUENT_OTHER", "Piece", "ensight", "ensight_case", "ensight_entries", "fluent", "of_file",
           "true_kinds", "write_zip"]
