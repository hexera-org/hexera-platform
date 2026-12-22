# Responsibility: THE INSIDE OF AN FEA SOLID FOR THE SECTION VIEW (Areen, 15 Dec): the delivered tetrahedra packed small, so the
# viewer's Section draws whole elements on the kept side of the plane (a crinkle cut, as ANSA and Abaqus do) and the
# elements across a wall can be counted by eye; and the same cut for the AI engineer's own pictures.
# Boundaries: packing and the cut only. It measures nothing itself (the per-element figures are fea_view_quality's, the
# ones the heatmap colours the skin with), reads no mesh file (engines/gmsh/viewer_surface.read_msh does) and decides
# nothing about the mesh. Anything that goes wrong is logged: the view then clips the surface as it always did.
# Collaborates with: engines/gmsh/spec.py (writes it beside the viewer payload), application/artifact_uploader.py (stores
# it), render/mesh_wire.py (the form it travels in), api/v1/simulation.py (serves it), apps/console/public/static/js/viewer/section_volume.js (draws it), engineer/pictures.py (the AI's cut).
"""ONE FILE, GZIPPED: a mesh as it travels (render/mesh_wire), its body {"version", "n_points", "n_tets", "metrics":
[keys], "patches": [names]} and these arrays:

    points   float32 (P, 3)     the corner nodes only (a second-order element is drawn by its corners)
    tets     uint32  (T, 4)     corner indices into the points
    skin     int32   (S,)       every face with no element across it, in the elements' order (face f of an element is
                                FACES[f], opposite corner f): the drawn patch it lies on (header "patches"), -1 for none
    values   float32 (T,)       each measure's, in the heatmap's own figures (not turned over)

The first picture needs the first three; the page finds the element across each inner face itself, which takes it less
time than reading it (22 Dec: 1,547,437 elements, 0.3 s for 6.6 MB). Points and elements are put in an order that packs
small (mesh_wire.in_order). That solid's file: 25.6 MB, 6.8 of them before the first picture. A mesh of any size has one:
in Chrome a 4.1 M-element solid's opened with 0.6 GB in the page, a 14 M-element one's with 1.9 GB; a browser without
the room for it says so and cuts the surface.
"""
from __future__ import annotations

import gzip
import io
import json
import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.render import mesh_wire as MW

logger = logging.getLogger(__name__)

#: the file beside the viewer payload, and its stored name
SECTION_FILE = "viewer_section.bin.gz"
SECTION_LOGICAL_KEY = "viewer_section"
VERSION = 2
#: a tetrahedron's faces, face f opposite corner f (the viewer's own table, apps/console/public/static/js/viewer/section_volume.js)
FACES = ((1, 2, 3), (0, 3, 2), (0, 1, 3), (0, 2, 1))


#: how many faces are paired at a time: the pairing holds about 80 bytes for each of these
_AT_A_TIME = 2_000_000


def _corner_tets(tets: Sequence[np.ndarray] | np.ndarray) -> np.ndarray:
    blocks = [np.asarray(b) for b in (tets if isinstance(tets, (list, tuple)) else [tets]) if len(b)]
    if not blocks:
        return np.empty((0, 4), dtype=np.int32)
    return np.concatenate([b[:, :4].astype(np.int32) for b in blocks])


def _triangles(polys) -> np.ndarray:
    if isinstance(polys, np.ndarray) and polys.ndim == 2 and polys.shape[1] == 3:
        return polys
    return np.asarray([p for p in polys if len(p) == 3], dtype=np.int32).reshape(-1, 3)


def _face_keys(rows: np.ndarray, n: int, at: int) -> np.ndarray:
    """One int64 per triangle of point indices (of `n` points, the smallest of each counted from `at`), the same
    whatever the corner order."""
    s = np.sort(rows, axis=1).astype(np.int64)
    return ((s[:, 0] - at) * n + s[:, 1]) * n + s[:, 2]


def skin_of(tets: np.ndarray, n_points: int, patches: Sequence[tuple[str, Sequence]] = ()) -> np.ndarray:
    """(S,) int32: each face no other element shares, in the elements' order: the drawn patch it lies on, -1 for none.
    (A face three elements claim - a broken mesh - is the third one's skin: the page pairs them as it meets them.)"""
    tets, corners, T = np.asarray(tets), np.asarray(FACES), len(tets)
    drawn = [_triangles(polys) for _name, polys in patches]
    tris = np.concatenate([np.empty((0, 3), dtype=np.int32), *drawn])
    of = np.repeat(np.arange(len(drawn), dtype=np.int32), [len(d) for d in drawn])
    # FACES WITH THEIR SMALLEST CORNER IN ONE RANGE AT A TIME: two that are one face are in the same range, a range's
    # three corners fit one number, and a mesh of any size is paired in the same memory
    low = np.empty((T, 4), dtype=np.int32)                      # face f of tet t at 4t + f
    for f, c in enumerate(corners):
        low[:, f] = np.minimum(np.minimum(tets[:, c[0]], tets[:, c[1]]), tets[:, c[2]])
    low, low_drawn = low.reshape(-1), tris.min(axis=1) if len(tris) else np.empty(0, np.int32)
    step = max(1, min((2 ** 62) // max(1, n_points) ** 2, -(-n_points // max(1, -(-4 * T // _AT_A_TIME)))))
    skins, ons = [np.empty(0, np.int64)], [np.empty(0, np.int32)]
    for at in range(0, int(low.max(initial=-1)) + 1, step):
        here = np.flatnonzero((low >= at) & (low < at + step))
        if not len(here):
            continue
        keys = _face_keys(tets[(here >> 2)[:, None], corners[here & 3]], n_points, at)
        order = np.argsort(keys, kind="stable")
        k = keys[order]
        starts = np.flatnonzero(np.concatenate([[True], k[1:] != k[:-1]]))
        ends = np.concatenate([starts[1:], [len(k)]])
        alone = ends[(ends - starts) % 2 == 1] - 1
        on = np.full(len(alone), -1, dtype=np.int32)
        mine = np.flatnonzero((low_drawn >= at) & (low_drawn < at + step))
        if len(mine) and len(alone):
            pk, sk = _face_keys(tris[mine], n_points, at), k[alone]
            to = np.minimum(np.searchsorted(sk, pk), len(sk) - 1)
            hit = sk[to] == pk
            on[to[hit]] = of[mine][hit]                         # (one drawn by two patches is the last one's)
        skins.append(here[order[alone]])
        ons.append(on)
    return np.concatenate(ons)[np.argsort(np.concatenate(skins), kind="stable")]


def pack(points, tets: Sequence[np.ndarray] | np.ndarray, patches: Sequence[tuple[str, Any]] = (),
         values: Mapping[str, np.ndarray] | None = None) -> bytes | None:
    """The section file's bytes (gzipped) for a tetrahedral solid, or None when it has no tetrahedra. `points` the mesh's
    points, `tets` its tetrahedra (corners first: a second-order block is drawn by its corners), `patches` the drawn surface [(name, triangles as point indices)], `values` each measure's
    figure per tetrahedron in the order of `tets`."""
    T0 = _corner_tets(tets)
    if not len(T0):
        return None
    P0 = np.asarray(points, dtype=np.float64)
    used = np.unique(T0)
    remap = np.full(len(P0), -1, dtype=np.int32)
    remap[used] = np.arange(len(used))
    tet = remap[T0]
    pts = P0[used]
    drawn = []
    for name, polys in patches:
        tri = _triangles(polys)
        tri = remap[tri] if len(tri) else tri
        drawn.append((str(name), tri[(tri >= 0).all(axis=1)] if len(tri) else tri))
    near, order, tet = MW.in_order(pts, tet)
    pts = pts[near]
    new = np.empty(len(near), dtype=np.int32)
    new[near] = np.arange(len(near))
    skin = skin_of(tet, len(pts), [(n, new[t]) for n, t in drawn])
    keys = [k for k, v in (values or {}).items() if v is not None and len(v) == len(tet)]
    body = json.dumps({"version": VERSION, "n_points": int(len(pts)), "n_tets": int(len(tet)),
                       "metrics": keys, "patches": [n for n, _t in drawn], "values": {}}, sort_keys=True).encode("utf-8")
    parts = [_part(("points",), "xyz", np.ascontiguousarray(pts, dtype="<f4")),
             _part(("tets",), "tets", np.ascontiguousarray(tet, dtype="<u4")),
             _part(("skin",), "planes", skin.astype("<i4"))]
    parts += [_part(("values", k), "planes", np.asarray(values[k], dtype=np.float64)[order].astype("<f4")) for k in keys]
    # (the quickest level: the numbers pack no smaller at a slower one)
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode="wb", compresslevel=1, mtime=0) as z:
        for piece in MW.framed([body], parts, first=3):
            z.write(piece)
    return out.getvalue()


def _part(at: tuple, code: str, a: np.ndarray) -> MW.Part:
    return MW.Part(at=at, code=code, bytes=MW.length(code, a.nbytes), read=lambda: a.reshape(-1).view(np.uint8))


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


__all__ = ["FACES", "SECTION_FILE", "SECTION_LOGICAL_KEY", "pack", "skin_of", "write"]
