# Responsibility: A MESH AS IT TRAVELS TO THE PAGE (22 Dec: a 5.6 M-cell flow mesh's view took 12 s to open, a 1.5 M-element
#   solid's inside 9 s on a 50 Mbit/s line). Its numbers go as numbers, not as text, each kind arranged so that gzip
#   finds what repeats, and what the first picture needs goes first: the page draws the part while the rest arrives.
# Owns: that form (framed) and its arrangements (CODES); reading it back (read).
# Boundaries: nothing is rounded, thinned or left out - every arrangement reads back to the very same bytes. It knows no
#   key of a payload and does no gzip (the routes and the packers do).
# Collaborates with: api/v1/mesh_reply.py (a build's view), engines/fea_section.py (a solid's inside), and
#   apps/console/public/static/js/api/mesh_wire.js, which reads it as it comes in.
"""LITTLE-ENDIAN:

    b"HXMW" | uint32 header length | header JSON | the arrays, one after another

The header: {"body": the payload without its arrays, "parts": [{"at": where the array belongs in the body, "code": how
it is arranged, "bytes": its length here}], "first": how many of them the first picture needs}.
"""
from __future__ import annotations

import json
import struct
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

MAGIC = b"HXMW"
MEDIA_TYPE = "application/x-hexera-mesh"
#: how much of an array is handed on at once
PIECE = 1024 * 1024


@dataclass(frozen=True)
class Part:
    """One array: where it belongs in the body, how it is arranged, its length arranged, and how to get its bytes."""
    at: tuple[str | int, ...]
    code: str
    bytes: int
    read: Callable[[], Any]


# ------------------------------------------------------------------------------------------------ arrangements ----
# Each is (arrange, put back), bytes to bytes.

def _u4(raw) -> np.ndarray:
    return np.frombuffer(raw, dtype="<u4")


def _planes(raw) -> bytes:
    """4-byte numbers: every first byte, then every second one ... (neighbours are alike in their high bytes)."""
    return np.frombuffer(raw, dtype=np.uint8).reshape(-1, 4).T.tobytes()


def _whole(raw) -> bytes:
    return np.frombuffer(raw, dtype=np.uint8).reshape(4, -1).T.tobytes()


def _small(d: np.ndarray) -> np.ndarray:
    """Differences (modulo 2**32) as small whole numbers, whichever way they go: 0, -1, 1, -2 ... as 0, 1, 2, 3 ..."""
    s = d.astype("<u4").view("<i4")
    return ((s << 1) ^ (s >> 31)).view("<u4")


def _signed(z: np.ndarray) -> np.ndarray:
    return (z >> np.uint32(1)) ^ (np.uint32(0) - (z & np.uint32(1)))


def _xyz(raw) -> bytes:
    """Points: every x, every y, every z, each as its step from the point before (the numbers' own bits: exact)."""
    c = _u4(raw).reshape(-1, 3).T
    d = c.copy()
    d[:, 1:] -= c[:, :-1]
    return _planes(_small(d))


def _xyz_back(raw) -> bytes:
    d = _signed(_u4(_whole(raw))).reshape(3, -1)
    return np.cumsum(d, axis=1, dtype=np.uint32).T.astype("<u4").tobytes()


def _polys(raw) -> bytes:
    """Cell records [n, v0 .. vn-1]: how many there are, their sizes, then every corner as how far it is under the next
    point not met yet (a mesh names its points in the order it meets them)."""
    u = _u4(raw)
    sizes, at, recs = [], 0, u.tolist()
    while at < len(recs):
        n = recs[at]
        sizes.append(n)
        at += n + 1
    n = np.asarray(sizes, dtype=np.int64)
    head = np.zeros(len(u) + 1, dtype=bool)
    head[np.concatenate([[0], np.cumsum(n + 1)])[:-1]] = True
    v = u[~head[:len(u)]].astype(np.int64)
    if at != len(u) or len(v) != int(n.sum()):
        raise ValueError("not whole cell records")
    new = np.maximum.accumulate(np.concatenate([[-1], v]))[:-1] + 1
    return struct.pack("<I", len(n)) + _planes(n.astype("<u4")) + _planes((new - v).astype("<u4"))


def _polys_back(raw) -> bytes:
    (F,) = struct.unpack_from("<I", raw)
    n = _u4(_whole(raw[4:4 + 4 * F])).astype(np.int64)
    under = _u4(_whole(raw[4 + 4 * F:])).view("<i4").tolist()
    v, new = np.empty(len(under), dtype=np.int64), 0
    for i, d in enumerate(under):
        v[i] = new - d
        new = max(new, new - d + 1)
    out = np.empty(len(v) + F, dtype="<u4")
    head = np.zeros(len(out), dtype=bool)
    head[np.concatenate([[0], np.cumsum(n + 1)])[:-1].astype(np.int64)] = True
    out[head], out[~head] = n, v
    return out.tobytes()


def _tets(raw) -> bytes:
    """Tetrahedra as in_order leaves them: every first corner as its step from the element before, then each other corner
    as its step from the one before it."""
    t = _u4(raw).reshape(-1, 4)
    d = t.copy()
    d[1:, 0] -= t[:-1, 0]
    d[:, 1:] -= t[:, :-1]
    return _planes(np.ascontiguousarray(_small(d).T))


def _tets_back(raw) -> bytes:
    d = _signed(_u4(_whole(raw))).reshape(4, -1)
    d[0] = np.cumsum(d[0], dtype=np.uint32)
    return np.cumsum(d, axis=0, dtype=np.uint32).T.astype("<u4").tobytes()


CODES: dict[str, tuple[Callable[[Any], bytes], Callable[[Any], bytes]]] = {
    "raw": (bytes, bytes), "planes": (_planes, _whole), "xyz": (_xyz, _xyz_back), "polys": (_polys, _polys_back),
    "tets": (_tets, _tets_back),
}


def length(code: str, n: int) -> int:
    """How long an array of `n` bytes is once arranged."""
    return n + 4 if code == "polys" else n


# -------------------------------------------------------------------------------------------- the order of a solid ----

#: a tetrahedron's corners turned so that corner k comes first, and then so that the lowest of the other three is second:
#: the same element, facing the same way
_FIRST = np.array([[0, 1, 2, 3], [1, 0, 3, 2], [2, 3, 0, 1], [3, 2, 1, 0]])
_SECOND = np.array([[0, 1, 2, 3], [0, 2, 3, 1], [0, 3, 1, 2]])


def in_order(points: np.ndarray, tets: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(the points' order, the elements' order, the elements in it): points near each other in space have near numbers,
    and elements follow them - half the size on the way. No point moves and no element changes."""
    P = np.asarray(points, dtype=np.float64)
    q = ((P - P.min(0)) / max(float(np.ptp(P, axis=0).max()), 1e-300) * (2 ** 20 - 1)).astype(np.uint64)
    key = np.zeros(len(P), dtype=np.uint64)
    for bit in range(20):
        for k in range(3):
            key |= ((q[:, k] >> np.uint64(bit)) & np.uint64(1)) << np.uint64(3 * bit + k)
    at = np.argsort(key, kind="stable")
    new = np.empty(len(P), dtype=np.int32)
    new[at] = np.arange(len(P))
    t = new[tets]
    t = np.take_along_axis(t, _FIRST[np.argmin(t, axis=1)], axis=1)
    t = np.take_along_axis(t, _SECOND[np.argmin(t[:, 1:], axis=1)], axis=1)
    order = np.lexsort((t[:, 1], t[:, 0]))
    return at, order, t[order]


# -------------------------------------------------------------------------------------------------------- the form ----

def framed(body: Iterable[bytes], parts: Sequence[Part], *, first: int) -> Iterator[bytes]:
    """`body` (the payload's JSON without its arrays, in pieces) and its arrays as one stream."""
    told = json.dumps([{"at": list(p.at), "code": p.code, "bytes": p.bytes} for p in parts], separators=(",", ":"))
    head = b"".join([b'{"body":', *body, b',"parts":', told.encode(), b',"first":%d}' % first])
    yield MAGIC + struct.pack("<I", len(head)) + head
    for p in parts:
        out = memoryview(CODES[p.code][0](p.read()))
        for at in range(0, len(out), PIECE):
            yield bytes(out[at:at + PIECE])


def read(raw: bytes) -> tuple[dict, dict[tuple, bytes]]:
    """(the body, each array's own bytes by where it belongs)."""
    if raw[:4] != MAGIC:
        raise ValueError("not a mesh as it travels")
    (n,) = struct.unpack_from("<I", raw, 4)
    head, at, got = json.loads(raw[8:8 + n]), 8 + n, {}
    for p in head["parts"]:
        got[tuple(p["at"])] = CODES[p["code"]][1](raw[at:at + p["bytes"]])
        at += p["bytes"]
    return head["body"], got


__all__ = ["CODES", "MAGIC", "MEDIA_TYPE", "Part", "framed", "in_order", "length", "read"]
