# Responsibility: THE INSIDE OF AN FEA SOLID FOR THE SECTION VIEW (Areen, 15 Dec): the delivered tetrahedra packed small, so the
# viewer's Section draws whole elements on the kept side of the plane (a crinkle cut, as ANSA and Abaqus do) and the
# elements across a wall can be counted by eye; and the same cut for the AI engineer's own pictures.
# Boundaries: packing and the cut only. It measures nothing itself (the per-element figures are fea_view_quality's, the
# ones the heatmap colours the skin with), reads no mesh file (engines/gmsh/viewer_surface.read_msh does) and decides
# nothing about the mesh. Anything that goes wrong is logged: the view then clips the surface as it always did.
# Collaborates with: engines/gmsh/spec.py (writes it beside the viewer payload), application/artifact_uploader.py (stores
# it), api/v1/simulation.py (serves it), apps/console/public/static/js/viewer/section_volume.js (draws it), engineer/pictures.py (the AI's cut).
"""ONE FILE, LITTLE-ENDIAN, GZIPPED:

    b"HXSV" | uint32 header length | header JSON (space-padded to 4 bytes)
    float32 points  (P, 3)      the corner nodes only (a second-order element is drawn by its corners)
    uint32  tets    (T, 4)      corner indices into the points
    int32   nbr     (T, 4)      across face f (FACES[f], the face opposite corner f): the tetrahedron there; on the
                                skin -2 - k for drawn patch k (header "patches"), -1 for a skin face on no patch
    float32 values  (T,) per measure in header "metrics", in the heatmap's own figures (not turned over)

The header: {"version", "n_points", "n_tets", "metrics": [keys], "patches": [names]}. About 70 bytes a tetrahedron
before gzip (a 405,213-element propeller: ~28 MB raw, read once, the first time Section is turned on). A mesh of any
size has one: in Chrome a 4.1 M-element solid's opened in 5 s with 0.6 GB in the page, a 14 M-element one's in 17 s with
1.9 GB (22 Dec); a browser without the room for it says so and cuts the surface.
"""
from __future__ import annotations

import gzip
import json
import logging
import struct
from collections.abc import Mapping, Sequence
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

#: the file beside the viewer payload, and its stored name
SECTION_FILE = "viewer_section.bin.gz"
SECTION_LOGICAL_KEY = "viewer_section"
MAGIC = b"HXSV"
VERSION = 1
#: a tetrahedron's faces, face f opposite corner f (the viewer's own table, apps/console/public/static/js/viewer/section_volume.js)
FACES = ((1, 2, 3), (0, 3, 2), (0, 1, 3), (0, 2, 1))


def _corner_tets(tets: Sequence[np.ndarray] | np.ndarray) -> np.ndarray:
    blocks = [np.asarray(b, dtype=np.int64) for b in (tets if isinstance(tets, (list, tuple)) else [tets]) if len(b)]
    if not blocks:
        return np.empty((0, 4), dtype=np.int64)
    return np.concatenate([b[:, :4] for b in blocks])


def _face_keys(rows: np.ndarray, n: int) -> np.ndarray:
    """One int64 per triangle of point indices (of `n` points), the same whatever the corner order."""
    s = np.sort(rows, axis=1).astype(np.int64)
    first = s[:, 0] * n + s[:, 1]
    if n ** 3 >= 2 ** 63:                                       # too many points for all three in one number: the first
        first = np.unique(first, return_inverse=True)[1].reshape(-1)       # two by their place among the pairs there are
    return first * n + s[:, 2]


def neighbours(tets: np.ndarray, n_points: int, patches: Sequence[tuple[str, Sequence | np.ndarray]] = ()) -> np.ndarray:
    """(T, 4) int32: the tetrahedron across each face, or -2 - k for a skin face on drawn patch k, -1 for one on none."""
    T = len(tets)
    drawn = [np.asarray([p for p in polys if len(p) == 3], dtype=np.int64).reshape(-1, 3) for _name, polys in patches]
    faces = tets[:, FACES].reshape(-1, 3)                       # (4T, 3), face f of tet t at 4t + f
    every = _face_keys(np.concatenate([faces, *drawn]), n_points)
    keys, of_drawn = every[:4 * T], np.split(every[4 * T:], np.cumsum([len(d) for d in drawn])[:-1]) if drawn else []
    order = np.argsort(keys, kind="stable")
    k = keys[order]
    nbr = np.full(4 * T, -1, dtype=np.int64)
    same = np.flatnonzero(k[1:] == k[:-1])                      # an inner face: two in a row
    a, b = order[same], order[same + 1]
    nbr[a] = b // 4
    nbr[b] = a // 4
    skin = np.flatnonzero(nbr < 0)
    if len(skin):
        skin_keys = keys[skin]
        so = np.argsort(skin_keys)
        sk = skin_keys[so]
        for i, pk in enumerate(of_drawn):
            if not len(pk):
                continue
            at = np.searchsorted(sk, pk)
            ok = at < len(sk)
            ok[ok] = sk[at[ok]] == pk[ok]
            nbr[skin[so[at[ok]]]] = -2 - i
    return nbr.reshape(T, 4).astype(np.int32)


def pack(points, tets: Sequence[np.ndarray] | np.ndarray, patches: Sequence[tuple[str, Sequence]] = (),
         values: Mapping[str, np.ndarray] | None = None) -> bytes | None:
    """The section file's bytes (gzipped) for a tetrahedral solid, or None when it has no tetrahedra. `points` the mesh's points, `tets` its tetrahedra (corners first: a second-order block
    is drawn by its corners), `patches` the drawn surface [(name, triangles as point indices)], `values` each measure's
    figure per tetrahedron in the order of `tets`."""
    T0 = _corner_tets(tets)
    if not len(T0):
        return None
    P0 = np.asarray(points, dtype=np.float64)
    used = np.unique(T0)
    remap = np.full(len(P0), -1, dtype=np.int64)
    remap[used] = np.arange(len(used))
    tet = remap[T0]
    pts = P0[used]
    drawn: list[tuple[str, np.ndarray]] = []
    for name, polys in patches:
        tri = np.asarray([p for p in polys if len(p) == 3], dtype=np.int64).reshape(-1, 3)
        tri = remap[tri] if len(tri) else tri
        drawn.append((str(name), tri[(tri >= 0).all(axis=1)] if len(tri) else tri))
    nbr = neighbours(tet, len(pts), drawn)
    vals = values or {}
    keys = [k for k, v in vals.items() if v is not None and len(v) == len(tet)]
    header = json.dumps({"version": VERSION, "n_points": int(len(pts)), "n_tets": int(len(tet)),
                         "metrics": keys, "patches": [n for n, _t in drawn]}, sort_keys=True).encode("utf-8")
    header += b" " * (-len(header) % 4)
    parts = [MAGIC, struct.pack("<I", len(header)), header,
             np.ascontiguousarray(pts, dtype="<f4").tobytes(),
             np.ascontiguousarray(tet, dtype="<u4").tobytes(),
             np.ascontiguousarray(nbr, dtype="<i4").tobytes()]
    parts += [np.ascontiguousarray(np.asarray(vals[k], dtype=np.float64), dtype="<f4").tobytes() for k in keys]
    # (the quickest level: the numbers pack no smaller at a slower one - 4.1 M elements, 140.9 MB in 4.6 s, 140.4 in 11.3)
    return gzip.compress(b"".join(parts), compresslevel=1, mtime=0)


def write(workspace, mesh: Mapping | None, values: Mapping[str, np.ndarray] | None = None) -> bool:
    """Write the section file beside the viewer payload for an FEA solid in read_msh's by-face form, or leave none.
    Never raises: a section that cannot be packed only means the view clips the surface."""
    path = Path(workspace) / SECTION_FILE
    try:
        if not mesh or not mesh.get("tets"):
            return False
        blob = pack(mesh["points"], mesh["tets"], mesh.get("patches") or (), values)
        if blob is None:
            path.unlink(missing_ok=True)
            return False
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(blob)
        tmp.replace(path)
        logger.info("section view: %d bytes for %d tetrahedra", len(blob), len(_corner_tets(mesh["tets"])))
        return True
    except Exception:  # noqa: BLE001 - the section is a view; the mesh is the deliverable
        logger.warning("section view not packed; the view clips the surface", exc_info=True)
        return False


__all__ = ["FACES", "SECTION_FILE", "SECTION_LOGICAL_KEY", "neighbours", "pack",
           "write"]
