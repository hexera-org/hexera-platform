# Responsibility: Turn arrays of numbers into the text of a solver file, each number exactly as Python (and C) formats it, a whole block of rows at a time.
# Owns: the digits of whole numbers and of "%.NE" and "%.Ng" reals as byte columns, and the blocks written in order on this process's cores.
# Boundaries: pure numpy; it knows no file format. What a row holds and where its commas stand are the writer's.
# Collaborates with: engines/deck_rows.py (the FEA solver files' rows), engines/in_order.py (the blocks on the cores).
"""WHY (22 Dec). A solver file of a 2 M element mesh is 15 million numbers. Formatted one by one in Python they took 30 of
the 44 s between a finished mesh and its files, on one core however many there were. Here every number of a block becomes
its digits at once, and the blocks run side by side.

A REAL IS ROUNDED ONCE, AS C ROUNDS IT. x is brought to a whole number of N digits by one multiplication or division by a
power of ten the 80-bit float holds exactly, so the scaled value is off by at most one part in 2^63. A value that close to
a tie, past the exact powers, or not finite is given to Python itself, so every number is the one it would have been.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Iterator, Sequence
from typing import BinaryIO

import numpy as np

from meshpipeline.engines.in_order import in_order

#: rows made at a time: enough that the work is numpy's and not the loop's, few enough that a block on every core is
#: little memory (measured on 1 to 16 cores: 2^14 to 2^18 rows take the same time)
ROWS = 1 << 16
#: what a row's numbers take while they become text, for each byte of the text
_HELD = 10
_SPACE, _ZERO, _MINUS, _PLUS, _DOT = 32, 48, 45, 43, 46
#: powers of ten exact in the 80-bit float (its 64-bit mantissa holds 5^27); None where numpy has no such float
_TEN = np.array([10 ** k for k in range(28)], np.longdouble) if np.finfo(np.longdouble).nmant >= 63 else None
#: how near a tie the scaled value may be before Python decides: far more than its error (2^-63 of 10^17 is 0.01)
_NEAR = np.longdouble(0.02)
#: the most figures _NEAR holds for
MOST_FIGURES = 17


def digits(v: np.ndarray, out: np.ndarray, *, fill: int = _SPACE) -> None:
    """Each whole number of `v` (n,), not negative, right-aligned in `out` (n, width), `fill` in the places before it.
    ValueError when one has more digits than that."""
    v = np.asarray(v)
    if len(v) and (int(v.min()) < 0 or int(v.max()) >= 10 ** out.shape[1]):
        raise ValueError(f"a number of {int(v.min())} to {int(v.max())} does not fit {out.shape[1]} places")
    v = v.astype(np.uint32 if not len(v) or int(v.max()) < 1 << 32 else np.uint64, copy=True)
    last = out.shape[1] - 1
    for k in range(last, -1, -1):
        q = v // 10
        d = (v - q * 10).astype(np.uint8) + np.uint8(_ZERO)
        out[:, k] = d if k == last else np.where(v > 0, d, np.uint8(fill))
        v = q


def width(v: np.ndarray) -> int:
    """The digits of the largest whole number of `v`."""
    return len(str(int(np.max(v)))) if len(v) else 1


def joined(rows: np.ndarray) -> np.ndarray:
    """The rows' bytes end to end, the empty places (0) dropped."""
    flat = rows.ravel()
    return flat[flat != 0]


def put(out: np.ndarray, text: str) -> None:
    """The same `text` in every row of `out` (n, len(text))."""
    out[:] = np.frombuffer(text.encode("ascii"), np.uint8)


def _figures(x: np.ndarray, n: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(m, e, hard) with |x| rounded to m x 10^(e - n + 1), m of exactly `n` digits (0 for 0); `hard`: Python's to say."""
    if n > MOST_FIGURES:
        raise ValueError(f"{n} figures are more than a double holds")
    a = np.abs(x)
    hard = ~np.isfinite(x)
    some = ~hard & (a > 0)
    e = np.zeros(len(x), np.int64)
    e[some] = np.floor(np.log10(a[some])).astype(np.int64)
    m = np.zeros(len(x), np.int64)
    if _TEN is None:
        return m, e, hard | some
    hard |= some & (np.abs(n - 1 - e) >= len(_TEN) - 1)
    use = np.flatnonzero(some & ~hard)
    for _ in range(3):                             # (log10 lands one off near a power of ten: those once more)
        s = n - 1 - e[use]
        v = a[use].astype(np.longdouble)
        t = np.where(s >= 0, v * _TEN[np.maximum(s, 0)], v / _TEN[np.maximum(-s, 0)])
        low = np.floor(t)
        part = t - low
        m[use] = (low + (part > np.longdouble(0.5))).astype(np.int64)
        hard[use[np.abs(part - np.longdouble(0.5)) < _NEAR]] = True
        short, tall = t < _TEN[n - 1], t >= _TEN[n]
        e[use[short]] -= 1
        e[use[tall]] += 1
        use = use[short | tall]
        if not len(use):
            up = m == 10 ** n                      # 9.99.. rounded up to 10
            m[up] //= 10
            e[up] += 1
            return m, e, hard
    hard[use] = True
    return m, e, hard


def _digit_rows(m: np.ndarray, n: int) -> np.ndarray:
    out = np.empty((len(m), n), np.uint8)
    digits(m, out, fill=_ZERO)
    return out


def scientific(x: np.ndarray, after: int, out: np.ndarray, *, fill: int = _SPACE) -> None:
    """f"{v:{width}.{after}E}" of each value of `x`, right-aligned in `out` (n, width). One too long for its places (a
    three-figure exponent) loses its last figures, never its exponent."""
    x = np.asarray(x, float)
    w, need = out.shape[1], after + 7                # -d.ddE+dd
    out[:] = fill
    if not len(x):
        return
    m, e, hard = _figures(x, after + 1)
    hard |= np.abs(e) > 99
    if w < need - 1:
        raise ValueError(f"{after} figures after the point do not fit {w} places")
    neg = np.signbit(x)
    if w == need - 1:
        hard |= neg
    D = _digit_rows(m, after + 1)
    at = w - (need - 1)
    if at:
        out[:, at - 1] = np.where(neg, np.uint8(_MINUS), np.uint8(fill))
    out[:, at] = D[:, 0]
    out[:, at + 1] = _DOT
    out[:, at + 2:at + 2 + after] = D[:, 1:]
    out[:, w - 4] = ord("E")
    out[:, w - 3] = np.where(e < 0, np.uint8(_MINUS), np.uint8(_PLUS))
    ae = np.minimum(np.abs(e), 99)
    out[:, w - 2] = _ZERO + ae // 10
    out[:, w - 1] = _ZERO + ae % 10
    for i in np.flatnonzero(hard):
        t, a = f"{float(x[i]):.{after}E}", after
        while len(t) > w and a:
            a -= 1
            t = f"{float(x[i]):.{a}E}"
        if len(t) > w:
            raise ValueError(f"{float(x[i])} does not fit {w} places")
        out[i] = fill
        out[i, w - len(t):] = np.frombuffer(t.encode("ascii"), np.uint8)


def general_width(n: int) -> int:
    """The most characters general() writes for `n` figures: -d.ddde-308."""
    return n + 7


def general(x: np.ndarray, n: int, out: np.ndarray) -> None:
    """f"{v:.{n}g}" of each value of `x` in `out` (n, general_width(n)), the places it does not use left 0 (joined()
    drops them); 0 and -0 are "0"."""
    x = np.asarray(x, float)
    out[:] = 0
    if not len(x):
        return
    m, e, hard = _figures(x, n)
    zero = x == 0
    out[zero, 0] = _ZERO
    D = _digit_rows(m, n)
    some = ~zero & ~hard
    last = n - 1 - np.argmax(D[:, ::-1] != _ZERO, axis=1)            # each value's last digit that is not a 0
    out[some & np.signbit(x), 0] = _MINUS
    for k in np.unique(e[some]).tolist():
        r = np.flatnonzero(some & (e == k))
        d = np.where(np.arange(n) <= last[r][:, None], D[r], np.uint8(0))
        row = np.zeros((len(r), out.shape[1] - 1), np.uint8)
        if -4 <= k < 0:                                              # 0.000ddd
            lead = 1 - k
            put(row[:, :lead], "0." + "0" * (-k - 1))
            row[:, lead:lead + n] = d
        else:
            whole = k + 1 if 0 <= k < n else 1                       # ddd.ddd, or d.ddde-dd
            row[:, :whole] = D[r][:, :whole]
            row[:, whole] = np.where(last[r] >= whole, np.uint8(_DOT), np.uint8(0))
            row[:, whole + 1:n + 1] = d[:, whole:]
            if whole != k + 1:
                tail = f"e{k:+03d}"
                put(row[:, n + 1:n + 1 + len(tail)], tail)
        out[r, 1:] = row
    for i in np.flatnonzero(hard):
        t = f"{float(x[i]):.{n}g}".encode("ascii")
        out[i] = 0
        out[i, :len(t)] = np.frombuffer(t, np.uint8)


def spans(n: int) -> Iterator[tuple[int, int]]:
    """0..n in blocks of ROWS."""
    for a in range(0, n, ROWS):
        yield a, min(n, a + ROWS)


def write_rows(fh: BinaryIO, n: int, block: Callable[[int, int], np.ndarray], row_bytes: int) -> None:
    """block(a, b) - the text of rows a..b, about `row_bytes` each - of `n` rows to `fh`, made on every core, in order."""
    for text in in_order(lambda ab: block(*ab), spans(n), piece_bytes=_HELD * ROWS * row_bytes, room_bytes=math.inf):
        fh.write(text.data)


def write_lines(fh: BinaryIO, lines: Sequence[str]) -> None:
    if lines:
        fh.write(("\n".join(lines) + "\n").encode("ascii"))


def fixed_lines(first: str, more: str, fields: np.ndarray, per: int) -> np.ndarray:
    """One entry of many fields, as fixed-width lines: `fields` (F, w) bytes each, `per` to a line, the first line after
    `first`, every other after `more` (as long)."""
    n, w = fields.shape
    if not n:
        return np.frombuffer((first + "\n").encode("ascii"), np.uint8)
    lines = -(-n // per)
    at = len(first)
    out = np.empty((lines, at + per * w + 1), np.uint8)
    put(out[:, :at], more)
    put(out[:1, :at], first)
    full = np.zeros((lines * per, w), np.uint8)
    full[:n] = fields
    out[:, at:-1] = full.reshape(lines, per * w)
    out[:, -1] = 10
    end = (lines - 1) * out.shape[1] + at + (n - (lines - 1) * per) * w
    return np.concatenate([out.ravel()[:end], out.ravel()[-1:]])


def listed(v: np.ndarray, per: int) -> np.ndarray:
    """Whole numbers as "a, b, c" lines, `per` to a line."""
    v = np.asarray(v, np.int64)
    if not len(v):
        return np.zeros(0, np.uint8)
    w = width(v)
    out = np.zeros((len(v), w + 2), np.uint8)
    digits(v, out[:, :w], fill=0)
    put(out[:, w:], ", ")
    ends = np.arange(len(v)) % per == per - 1
    ends[-1] = True
    out[ends, w] = 10
    out[ends, w + 1] = 0
    return joined(out)


__all__ = ["MOST_FIGURES", "ROWS", "digits", "fixed_lines", "general", "general_width", "joined", "listed", "put", "scientific",
           "spans", "width", "write_lines", "write_rows"]
