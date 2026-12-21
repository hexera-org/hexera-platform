# Responsibility: Read the section file the FEA viewer is shipped (engines/fea_section) back, and cut it as the
# viewer's Section does (a crinkle cut), for the tests' round trip. Tests only: the viewer reads and cuts it in JS.
# Boundaries: pure over the bytes engines/fea_section.pack writes; nothing here is product code.
from __future__ import annotations

import gzip
import json
import struct
from typing import Any

import numpy as np

from meshpipeline.engines.fea_section import MAGIC


def unpack(blob: bytes) -> dict[str, Any]:
    """The file read back: {"points", "tets", "nbr", "values": {key: array}, "patches"} (tests, the AI's pictures)."""
    raw = gzip.decompress(blob)
    if raw[:4] != MAGIC:
        raise ValueError("not a section file")
    (hl,) = struct.unpack("<I", raw[4:8])
    head = json.loads(raw[8:8 + hl].decode("utf-8"))
    at = 8 + hl
    P, T = int(head["n_points"]), int(head["n_tets"])

    def take(dtype: str, count: int) -> np.ndarray:
        nonlocal at
        a = np.frombuffer(raw, dtype=dtype, count=count, offset=at)
        at += a.nbytes
        return a
    pts = take("<f4", P * 3).reshape(P, 3)
    tet = take("<u4", T * 4).reshape(T, 4)
    nbr = take("<i4", T * 4).reshape(T, 4)
    values = {k: take("<f4", T) for k in head.get("metrics") or []}
    return {"points": pts, "tets": tet, "nbr": nbr, "values": values, "patches": list(head.get("patches") or []),
            "header": head}


def crinkle(points: np.ndarray, tets: np.ndarray, nbr: np.ndarray, axis: int, at: float, *,
            flip: bool = False) -> dict[str, np.ndarray]:
    """THE CUT: every tetrahedron whose centre is on the kept side (below `at` along `axis`; above it with `flip`) is
    kept whole. Returns the faces to draw as (tet, face) pairs: `skin` (on the part's surface) and `cut` (shared with a
    tetrahedron cut away - the plane's own face, made of real element faces)."""
    c = points[tets].mean(axis=1)[:, axis]
    keep = c > at if flip else c <= at
    t, f = np.nonzero(keep[:, None] & np.ones((1, 4), dtype=bool))
    other = nbr[t, f]
    inner = other >= 0
    cut = inner & ~keep[np.maximum(other, 0)]
    skin = ~inner
    return {"keep": keep, "skin": np.stack([t[skin], f[skin]], axis=1), "cut": np.stack([t[cut], f[cut]], axis=1)}

