# Responsibility: Read the section file the FEA viewer is shipped (engines/fea_section) back, and cut it as the
# viewer's Section does (a crinkle cut), for the tests' round trip. Tests only: the viewer reads and cuts it in JS.
# Boundaries: pure over the bytes engines/fea_section.pack writes; nothing here is product code.
from __future__ import annotations

import gzip
from typing import Any

import numpy as np

from meshpipeline.engines.fea_section import FACES
from meshpipeline.render import mesh_wire as MW


def unpack(blob: bytes) -> dict[str, Any]:
    """The file read back: {"points", "tets", "nbr", "values": {key: array}, "patches"}."""
    head, got = MW.read(gzip.decompress(blob))
    tets = np.frombuffer(got[("tets",)], "<u4").reshape(-1, 4)
    return {"points": np.frombuffer(got[("points",)], "<f4").reshape(-1, 3), "tets": tets,
            "nbr": across(tets, np.frombuffer(got[("skin",)], "<i4")), "patches": head["patches"], "header": head,
            "values": {k: np.frombuffer(got[("values", k)], "<f4") for k in head["metrics"]}}


def across(tets: np.ndarray, skin: np.ndarray) -> np.ndarray:
    """(T, 4): the element across each face, or on the skin -2 - its drawn patch (-1: none) - what the page works out."""
    waiting: dict[tuple, int] = {}
    nbr = np.full(tets.size, -1, dtype=np.int64)
    for i, face in enumerate(np.sort(tets[:, FACES].reshape(-1, 3), axis=1).tolist()):
        j = waiting.pop(tuple(face), None)
        if j is None:
            waiting[tuple(face)] = i
        else:
            nbr[i], nbr[j] = j // 4, i // 4
    alone = np.flatnonzero(nbr < 0)
    assert len(alone) == len(skin)
    nbr[alone] = np.where(skin < 0, -1, -2 - skin)
    return nbr.reshape(-1, 4)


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

