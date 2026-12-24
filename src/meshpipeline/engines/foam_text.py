# Responsibility: Read the ascii lists of an OpenFOAM polyMesh (points, faces, owner, neighbour) as arrays, a piece of the file at a time on every core, each number exactly the one the C library reads.
# Owns: how a list's text becomes numbers.
# Boundaries: numpy only, no OpenFOAM; it measures nothing and changes no file. Which arrays a mesh is, and its binary form, are engines/cfd_cell_measures'.
# Collaborates with: engines/cfd_cell_measures.py (its reader), engines/in_order.py (the pieces on the cores).
"""WHY NOT np.fromstring (22 Dec). It holds the interpreter's lock, so a mesh was read on one core however many there
were, and one CFD build read its mesh about ten times over: 4 to 7 s each on 2.3 M cells. The steps here leave the lock,
so the pieces run side by side.

A decimal number m x 10^k is read exactly by one multiplication or division of two exact doubles whenever m has at most
53 bits and |k| is at most 22 (both are then exact, and one operation rounds once - the C library's own short way). The
few numbers outside that are given to the C library itself.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

import numpy as np

from meshpipeline.engines.in_order import in_order

#: bytes of the file read at a time (22 Dec, measured on 1 to 16 cores: smaller pieces lose to their number, larger ones to
#: the memory they walk over), and what a piece holds while its text becomes numbers, for each of those bytes
PIECE = 1 << 20
_HELD = 24
_COUNT = re.compile(rb"\n\s*(\d+)\s*\n?\s*\(")
_ASCII = re.compile(rb"format\s+ascii\s*;")
_HEAD, _TAIL = 1 << 16, 1 << 12
#: the powers of ten a double holds exactly, and those an int64 does
_TEN = 10.0 ** np.arange(23)
_TEN_INT = 10 ** np.arange(19, dtype=np.int64)
_EXACT = 1 << 53
_OPEN, _CLOSE, _MINUS, _DOT, _E = 40, 41, 45, 46, 101


def span(path: Path) -> tuple[int, int, int] | None:
    """(the entries the list declares, where its first starts, where its last ends) of an ascii foam list; None when the
    file is not ascii or holds no list."""
    with open(path, "rb") as fh:
        head = fh.read(_HEAD)
        foam = b"FoamFile" in head[:4096]
        if foam and not _ASCII.search(head[:4096]):
            return None
        m = _COUNT.search(head, head.find(b"}", head.find(b"FoamFile")) + 1 if foam else 0)
        if m is None:
            return None
        size = fh.seek(0, 2)
        at = max(m.end(), size - _TAIL)
        fh.seek(at)
        close = fh.read().rfind(b")")
    return int(m.group(1)), m.end(), at + close if close >= 0 else size


def _pieces(path: Path, start: int, stop: int, ends: bytes) -> Iterator[tuple[int, int]]:
    """The file's bytes start..stop cut into pieces of about PIECE, each ending on one of `ends` (or at `stop`)."""
    with open(path, "rb") as fh:
        a = start
        while a < stop:
            b = min(a + PIECE, stop)
            while b < stop:
                fh.seek(b)
                more = fh.read(min(_HEAD, stop - b))
                cuts = [i for i in (more.find(c) for c in (ends[k:k + 1] for k in range(len(ends)))) if i >= 0]
                if cuts:
                    b += min(cuts) + 1
                    break
                b += len(more)
            yield a, b
            a = b


def _text(path: Path, a: int, b: int) -> np.ndarray:
    with open(path, "rb") as fh:
        fh.seek(a)
        return np.frombuffer(b" " + fh.read(b - a) + b" ", np.uint8)


def _runs(on: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(where each run of True starts, where it ends, one past) - `on` is False at both ends."""
    edge = np.flatnonzero(on[1:] != on[:-1]) + 1
    return edge[::2], edge[1::2]


def _whole_numbers(t: np.ndarray, s: np.ndarray, e: np.ndarray) -> np.ndarray:
    """The digits t[s:e] of each number as an int64 (at most 18 digits)."""
    n = e - s
    out = np.zeros(len(s), np.int64)
    for k in range(int(n.max(initial=0))):
        d = t[np.maximum(e - 1 - k, 0)].astype(np.int64) - 48
        out += np.where(n > k, d, 0) * _TEN_INT[k]
    return out


def _integers(t: np.ndarray, dtype) -> tuple[np.ndarray, np.ndarray]:
    """(every whole number in the text, where each ends)."""
    s, e = _runs((t - np.uint8(48)) < 10)
    if len(s) and int((e - s).max()) >= len(_TEN_INT):
        raise ValueError("a whole number of more digits than a list's entry has")
    v = _whole_numbers(t, s, e)
    neg = t[s - 1] == _MINUS
    if neg.any():
        v[neg] *= -1
    return v.astype(dtype), e


def _reals(t: np.ndarray) -> np.ndarray:
    """Every number in the text as the C library reads it."""
    s, e = _runs((t > 32) & (t != _OPEN) & (t != _CLOSE))
    if not len(s):
        return np.zeros(0)
    low = t | 32
    power = np.zeros(len(s), np.int64)
    mant_end = e.copy()
    at = np.flatnonzero(low == _E)
    odd = np.zeros(len(s), bool)
    if len(at):
        i = np.searchsorted(s, at, "right") - 1
        mant_end[i] = at
        sign = t[at + 1]
        d0 = at + 1 + ((sign == _MINUS) | (sign == 43))
        odd[i] = (e[i] - d0 > 4) | (e[i] <= d0)
        ok = ~odd[i]
        power[i[ok]] = _whole_numbers(t, d0[ok], e[i[ok]]) * np.where(sign[ok] == _MINUS, -1, 1)
    first = s + ((t[s] == _MINUS) | (t[s] == 43))
    dot = np.full(len(s), -1, np.int64)
    at = np.flatnonzero(t == _DOT)
    if len(at):
        dot[np.searchsorted(s, at, "right") - 1] = at
    after = np.where(dot >= 0, mant_end - dot - 1, 0)
    digits = mant_end - first - (dot >= 0)
    odd |= (digits > 18) | (digits < 1)
    m = np.zeros(len(s), np.int64)
    for k in range(min(18, int(digits.max(initial=0)))):
        p = mant_end - 1 - k - ((dot >= 0) & (k >= after))
        d = t[np.maximum(p, 0)].astype(np.int64) - 48
        m += np.where((digits > k) & ~odd, d, 0) * _TEN_INT[k]
    power -= after
    odd |= (m >= _EXACT) | (np.abs(power) >= len(_TEN))
    v = m.astype(np.float64)
    p = np.where(odd, 0, power)
    v = np.where(p < 0, v / _TEN[np.maximum(-p, 0)], v * _TEN[np.maximum(p, 0)])
    v = np.where(t[s] == _MINUS, -v, v)
    for i in np.flatnonzero(odd):
        v[i] = float(t[s[i]:e[i]].tobytes())
    return v


def _room() -> float:
    from meshpipeline.engines.cfd_cell_measures import MEMORY_SHARE, _limit_bytes
    return MEMORY_SHARE * _limit_bytes()


def numbers(path: Path, dtype) -> np.ndarray | None:
    """Every number of an ascii foam list, parentheses read as spaces; None when the file is not ascii."""
    got = span(path)
    if got is None:
        return None
    _n, start, stop = got
    real = np.issubdtype(np.dtype(dtype), np.floating)

    def one(ab: tuple[int, int]) -> np.ndarray:
        t = _text(path, *ab)
        return _reals(t).astype(dtype, copy=False) if real else _integers(t, dtype)[0]
    parts = list(in_order(one, _pieces(path, start, stop, b" \n)"), piece_bytes=_HELD * PIECE, room_bytes=_room()))
    return np.concatenate(parts) if parts else np.zeros(0, dtype)


def _compact(path: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """faces() of an ascii faceCompactList: where each face starts, then every corner."""
    raw = path.read_bytes()
    v, _ends = _integers(np.frombuffer(b" " + raw[raw.find(b"}", raw.find(b"FoamFile")) + 1:] + b" ", np.uint8), np.int64)
    n = int(v[0])
    first = v[1:n + 1]
    many = int(v[n + 1])
    verts = v[n + 2:n + 2 + many]
    if len(first) != n or len(verts) != many or int(first[-1]) != many:
        raise ValueError(f"{path.name}: its two lists do not agree")
    return verts.astype(np.int32), first[:-1], np.diff(first).astype(np.int32)


def faces(path: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """(every face's corners end to end, each face's first, each face's count) of an ascii face list, in any way OpenFOAM
    writes one ("4(a b c d)"; a long face with each number on its own line; the compact form); None when it is not
    ascii. ValueError when the text is not a list of faces."""
    got = span(path)
    if got is None:
        return None
    n, start, stop = got
    with open(path, "rb") as fh:
        if b"faceCompactList" in fh.read(4096):
            return _compact(path)

    def one(ab: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
        t = _text(path, *ab)
        v, ends = _integers(t, np.int32)
        head = np.searchsorted(ends, np.flatnonzero(t == _OPEN), "right") - 1       # the number before each "("
        if len(head) and (head[0] != 0 or (np.diff(head) < 1).any()):
            raise ValueError(f"{path.name}: a face without its count")
        keep = np.ones(len(v), bool)
        keep[head] = False
        size = v[head]
        if not np.array_equal(np.diff(np.r_[head, len(v)]) - 1, size):
            raise ValueError(f"{path.name}: a face whose corners are not its count")
        return v[keep], size
    parts = list(in_order(one, _pieces(path, start, stop, b")"), piece_bytes=_HELD * PIECE, room_bytes=_room()))
    verts = np.concatenate([v for v, _s in parts]) if parts else np.zeros(0, np.int32)
    size = np.concatenate([s for _v, s in parts]) if parts else np.zeros(0, np.int32)
    if len(size) != n:
        raise ValueError(f"{path.name}: {len(size)} faces, its header says {n}")
    first = np.cumsum(size.astype(np.int64)) - size
    return verts, first, size


__all__ = ["PIECE", "faces", "numbers", "span"]
