# Responsibility: THE INSIDE OF A FLOW MESH FOR THE SECTION VIEW (Areen, 22 Dec: with Section on, a flow mesh looked
#   hollow - neither its cells nor its boundary layers could be seen): the faces between its cells, stored so that the page
#   fetches only those near the plane, whatever the mesh's size, and draws the whole cells of the kept side.
# Owns: the file (INSIDE_FILE), its form, and the rule that cuts it into slabs.
# Boundaries: reads the finished polyMesh as engines/cfd_cell_measures reads it and never writes to it; plain numpy and
#   zlib. It judges nothing: the colours' figures are render/face_quality's. Anything that goes wrong is logged and the
#   mesh is delivered without its inside: the view then cuts the surface only, and says so.
# Collaborates with: application/flow_inside.py (runs it and stores the file), api/v1/inside_reply.py (hands out a piece
#   at a time), apps/console/public/static/js/viewer/flow_section.js (draws it).
"""WHAT A CUT IS. A cell is kept when its centre is on the kept side of the plane, and it is kept whole. So a face is drawn
when the plane is between the centres of its two cells, and for each axis every inner face belongs to one range of plane
positions, the same for both sides of a cut (Flip). A face whose cells' centres are level is on no cut of that axis: in a
block of hexahedra each face is on one axis's cuts only.

POSITIONS. An axis's slider runs over the part (`box_of`) in POSITIONS steps. A cell's key is the first position that keeps
it (0: every one, POSITIONS: none), so a face is drawn at position p when low <= p < high, its two cells' keys.

SLABS. The positions are cut into slabs, each holding every face drawn anywhere in it. A slab ends where the faces that
start in it would outnumber STARTS times those already crossing its first position: that bounds what is fetched for a
plane by what the plane draws, and the file holds a face 1 + 1 / STARTS times for each axis it is on. The mesh's own count
decides how many slabs there are.

THE LAYERS. A cell of a stack that stands on a wall is marked, so that the boundary layer is seen before its rows are: the
layer census's own walk out from every wall face (engines/layer_census.py), as many cells of a stack as the run asked for.

THE FILE, little-endian:  b"HXFS" | uint32 N | the head, N bytes | zeros | the pieces, one after another

The head and every piece are gzip members of their own: the head is asked for first, then any piece by its place. The head
is JSON: {"version", "cells", "faces" (between cells), "positions", "layers": cells marked, "figures": [[key, its 256
levels]], "origin": [3], "step", "patches": [[name, faces]], "at": where the pieces begin, "skin": bytes, "axes": [{"lo",
"hi", "slabs": [[first position, faces, points, corners, bytes, bytes of each figure ...]]}]}. A slab ends where the next one begins, the last at "positions". The pieces lie in the head's order:
the skin, then each axis's slabs, each its faces and then its figures.

  a slab's faces    low, high  uint16 (F,)   the two cells' keys, from the slab's first position and within the slab
                    size       uint16 (F,)   corners of each face; and 0x4000 when the cell on its low side is a layer's,
                                             0x8000 when the one on its high side is
                    corner     uint32 (V,)   each corner, as how far it is under the next point not met yet (0: that one)
                    points     uint32 (3, P) x, then y, then z in whole "step"s from "origin", each as its difference from
                                             the point before it, 0, -1, 1, -2 ... written 0, 1, 2, 3 ...
  a slab's figure   uint8 (2, F)             the figure of the cell on the low side, then of the one on the high side, as
                                             which of its levels it is nearest to
  the skin          uint16 (3, S)            the key on each axis of the cell behind every boundary face, patch by patch in
                                             the mesh's order

Every array is stored by its bytes' places (all first bytes, then all second ones ...), which packs better.
"""
from __future__ import annotations

import json
import logging
import re
import struct
import threading
import time
import zlib
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

INSIDE_FILE = "viewer_inside.bin"
INSIDE_LOGICAL_KEY = "viewer_inside"
MAGIC = b"HXFS"
VERSION = 1
#: the slider's steps along an axis: all that two bytes hold beside "none"
POSITIONS = 65_535
#: how finely a point is placed: this share of the shortest edge that meets there (a tenth of a pixel on an edge that is
#: 50 pixels long on the screen)
EDGE_SHARE = 1.0 / 512.0
#: how many faces may start in a slab for each one that crosses its first position
STARTS = 3
#: what a face's size is marked with when the cell on its low side, or on its high side, is a layer's
LAYER_LOW, LAYER_HIGH = 0x4000, 0x8000
#: the boundary types layers stand on: a wall, and one shared with another region
WALLS = ("wall", "mappedwall")
#: the page frames the walls alone when everything else reaches this many times past them (viewer.js partBounds)
FAR = 3.0
#: a patch thinner than this share of its length is flat (viewer.js partBounds)
FLAT = 1e-3
#: faces whose edges are looked at together
_BLOCK = 1 << 20


# ------------------------------------------------------------------------------------------------- the mesh ----

def _polymesh(root: Path | None) -> Path | None:
    """The mesh the view is drawn from: the case's whole one, which a case of several regions keeps beside theirs."""
    pm = root / "constant" / "polyMesh" if root is not None else None
    return pm if pm is not None and (pm / "owner").is_file() else None


def box_of(boxes: Sequence[tuple[str, np.ndarray]]) -> np.ndarray:
    """(2, 3): what the slider runs over: the part, not the far field round it. `boxes`: each patch's type and box. The
    page's own rule (viewer.js partBounds): a flat patch far bigger than the rest is ground, and the walls alone are the
    part when everything else reaches FAR times past them."""
    def union(bs: Sequence[np.ndarray]) -> np.ndarray:
        a = np.asarray(bs)
        return np.stack([a[:, 0].min(axis=0), a[:, 1].max(axis=0)])

    def span(b: np.ndarray) -> float:
        return float(np.linalg.norm(b[1] - b[0]))
    everything = [b for _t, b in boxes]
    ground = []
    for i, b in enumerate(everything):
        rest, side = everything[:i] + everything[i + 1:], np.sort(b[1] - b[0])
        if rest and side[2] > 0 and side[0] <= FLAT * side[2] and span(b) >= FAR * span(union(rest)):
            ground.append(i)
    keep = [i for i in range(len(boxes)) if i not in ground]
    walls = [everything[i] for i in keep if boxes[i][0] == "wall"]
    if walls and any(t != "wall" for t, _b in boxes) and span(union(everything)) >= FAR * span(union(walls)):
        return union(walls)
    return union([everything[i] for i in keep] if keep else everything)


# --------------------------------------------------------------------------------------------- the arrangement ----

def _planes(a: np.ndarray) -> bytes:
    """Each number's first byte, then each one's second ... (neighbours are alike in their high bytes)."""
    a = np.ascontiguousarray(a)
    return a.reshape(-1).view(np.uint8).reshape(-1, a.itemsize).T.tobytes()


def _small(d: np.ndarray) -> np.ndarray:
    """int32 differences as small whole numbers, whichever way they go: 0, -1, 1, -2 ... as 0, 1, 2, 3 ..."""
    return ((d << 1) ^ (d >> 31)).view("<u4")


def _member(*parts: bytes) -> bytes:
    z = zlib.compressobj(1, zlib.DEFLATED, 31)
    return b"".join([*(z.compress(p) for p in parts), z.flush()])


def keys_of(x: np.ndarray, lo: float, hi: float) -> np.ndarray:
    """uint16: the first position that keeps each cell of centre `x` along an axis whose slider runs from lo to hi."""
    k = np.ceil((x - lo) * ((POSITIONS - 1) / max(hi - lo, 1e-300)))
    return np.clip(np.nan_to_num(k, nan=0.0), 0, POSITIONS).astype(np.uint16)


def slabs_of(low: np.ndarray, high: np.ndarray) -> list[int]:
    """The first position of every slab, from the faces' keys (those with low < high)."""
    starts = np.cumsum(np.bincount(low, minlength=POSITIONS + 1))
    crossing = (starts - np.cumsum(np.bincount(high, minlength=POSITIONS + 1)))[:POSITIONS]
    out = [0]
    while True:
        at = out[-1]
        # (from a stretch with no faces the slab goes on past where the next ones start)
        most = STARTS * int(crossing[at]) or 1
        end = int(np.searchsorted(starts, starts[at] + most, side="right"))
        if end >= POSITIONS:
            return out
        out.append(max(end, at + 1))


class _Slab:
    """One slab's faces packed. Each thread keeps one table as long as the mesh's points."""

    def __init__(self, m: Mapping[str, Any], grid: np.ndarray, layer: np.ndarray, figures: Sequence[np.ndarray]) -> None:
        self.verts, self.start, self.size = m["verts"], m["start"], m["size"]
        self.grid, self.layer, self.figures, self.own = grid, layer, figures, threading.local()

    def __call__(self, slab: tuple) -> tuple[list[int], list[bytes]]:
        a, faces, low, high, cells = slab
        size = self.size[faces].astype(np.int64)
        ends = np.cumsum(size)
        n = int(ends[-1]) if len(ends) else 0
        # every corner of the slab's faces, end to end, and where in that row each one's point comes first
        corner = self.verts[np.repeat(self.start[faces] - (ends - size), size) + np.arange(n)]
        first = getattr(self.own, "first", None)
        if first is None:
            first = self.own.first = np.empty(len(self.grid), dtype=np.int32)
        here = np.arange(n, dtype=np.int32)
        first[corner[::-1]] = here[::-1]
        met_at = first[corner]
        new = met_at == here
        met = np.cumsum(new)
        under = (met - new) - (met - 1)[met_at]
        at = self.grid[corner[new]].T
        step = at.copy()
        step[:, 1:] -= at[:, :-1]
        marked = size + LAYER_LOW * self.layer[cells[0]] + LAYER_HIGH * self.layer[cells[1]]
        packed = [_member(_planes(low.astype("<u2")), _planes(high.astype("<u2")), _planes(marked.astype("<u2")),
                          _planes(under.astype("<u4")), _planes(_small(step)))]
        packed += [_member(v[cells].tobytes()) for v in self.figures]
        return [int(a), len(faces), int(new.sum()), n, *map(len, packed)], packed


def _slabs(m: Mapping[str, Any], keys: np.ndarray) -> Iterator[tuple]:
    """(first position, faces, low, high, (2, F) the cells on the low and the high side) of every slab of one axis."""
    nei = m["neighbour"]
    own = m["owner"][:len(nei)]
    ko, kn = keys[own], keys[nei]
    on = np.flatnonzero(ko != kn)
    low, high, owner_low = np.minimum(ko[on], kn[on]), np.maximum(ko[on], kn[on]), ko[on] < kn[on]
    del ko, kn
    cuts = slabs_of(low, high)
    order = np.argsort(low, kind="stable")
    upto = np.concatenate([[0], np.cumsum(np.bincount(low, minlength=POSITIONS + 1))])
    reaching = np.empty(0, dtype=np.int64)                       # the faces of earlier slabs that reach into this one
    for a, b in zip(cuts, [*cuts[1:], POSITIONS], strict=True):
        here = np.sort(np.concatenate([reaching[high[reaching] > a], order[upto[a]:upto[b]]]))
        faces, side = on[here], owner_low[here]
        o, n = own[faces], nei[faces]
        yield (a, faces, np.maximum(low[here], a) - a, np.minimum(high[here], b) - a,
               np.stack([np.where(side, o, n), np.where(side, n, o)]))
        reaching = here


def _grid(m: Mapping[str, Any]) -> tuple[np.ndarray, np.ndarray, float]:
    """(points in whole steps, origin, step): each point put on the coarsest grid that is EDGE_SHARE of the shortest edge
    meeting there, or finer (grids of powers of two, all of whole steps). Equal coordinates stay equal: a point where two
    small cells meet a large one's side is on that side's line, and no crack opens between them."""
    P, V, size, start = m["points"], m["verts"], m["size"], m["start"]
    short = np.full(len(P), np.inf)
    for f in range(0, len(size), _BLOCK):
        s = size[f:f + _BLOCK].astype(np.int64)
        ends = np.cumsum(s)
        v = V[int(start[f]):int(start[f]) + int(ends[-1])]
        nxt = np.arange(1, len(v) + 1)
        nxt[ends - 1] = ends - s
        w = v[nxt]
        d = np.sqrt(((P[v] - P[w]) ** 2).sum(axis=1))
        d[d <= 0] = np.inf
        np.minimum.at(short, v, d)
        np.minimum.at(short, w, d)
    origin, span = P.min(axis=0), float(np.ptp(P, axis=0).max()) or 1.0
    short[~np.isfinite(short)] = span
    finest = 2.0 ** np.ceil(np.log2(span / 2.0 ** 30))            # (a difference of two fits a whole number of 4 bytes)
    own = np.maximum(2.0 ** np.floor(np.log2(short * EDGE_SHARE)), finest)
    step = float(own.min())

    def placed(k: int) -> np.ndarray:
        order = np.argsort(P[:, k], kind="stable")
        x = P[order, k]
        begins = np.concatenate([[0], np.flatnonzero(x[1:] != x[:-1]) + 1])
        g = np.minimum.reduceat(own[order], begins)
        at = (np.round((x[begins] - origin[k]) / g) * (g / step)).astype(np.int32)
        out = np.empty(len(P), dtype=np.int32)
        out[order] = np.repeat(at, np.diff(np.append(begins, len(P))))
        return out
    return np.stack([placed(k) for k in range(3)], axis=1), origin, step


def _levelled(v: np.ndarray) -> tuple[list[float], np.ndarray]:
    """(256 levels, uint8: the one each number is nearest to). They run from the least number to the greatest: even up to
    about the middle one, and by equal shares past it, so that the few far out are told apart as well as the many."""
    v = np.asarray(v, dtype=np.float64)
    real = v[np.isfinite(v)]
    if not len(real) or real.max() <= real.min():
        return [float(real.min()) if len(real) else 0.0] * 256, np.zeros(len(v), dtype=np.uint8)
    lo, hi = float(real.min()), float(real.max())
    mid = float(np.median(real)) - lo or hi - lo
    top = np.arcsinh((hi - lo) / mid)
    at = np.arcsinh((np.nan_to_num(v, nan=lo, posinf=hi, neginf=lo) - lo) / mid) * (255.0 / top)
    levels = lo + mid * np.sinh(np.linspace(0.0, top, 256))
    return [float(f"{x:.7g}") for x in levels], np.clip(np.round(at), 0, 255).astype(np.uint8)


# ------------------------------------------------------------------------------------------------- the file ----

def make(m: Mapping[str, Any], centres: np.ndarray, patches: Sequence[Mapping[str, Any]], layer: np.ndarray,
         figures: Mapping[str, np.ndarray], out: Path) -> dict | None:
    """The file of a mesh as cfd_cell_measures reads it, and its head. `centres`: its cells' middles; `patches`: its
    boundary, as read_boundary_patches gives it; `layer`: whether each cell is a layer's; `figures`: one number a cell for each measure the page colours by. None when no two
    of its cells meet."""
    from meshpipeline.engines.cfd_cell_measures import MEMORY_SHARE, _limit_bytes
    from meshpipeline.engines.in_order import in_order
    patches = sorted((p for p in patches if p["n_faces"]), key=lambda p: p["start_face"])
    ni = len(m["neighbour"])
    if not ni or not patches:
        return None
    boxes = []
    for p in patches:
        a, b = p["start_face"], p["start_face"] + p["n_faces"]
        q = m["points"][m["verts"][int(m["start"][a]):int(m["start"][b - 1]) + int(m["size"][b - 1])]]
        boxes.append((str(p["type"]).lower(), np.stack([q.min(axis=0), q.max(axis=0)])))
    box = box_of(boxes)
    grid, origin, step = _grid(m)
    keys = [keys_of(centres[:, k], box[0, k], box[1, k]) for k in range(3)]
    levels = {k: _levelled(v) for k, v in figures.items()}
    behind = np.concatenate([m["owner"][p["start_face"]:p["start_face"] + p["n_faces"]] for p in patches])
    skin = _member(*(_planes(k[behind].astype("<u2")) for k in keys))
    head: dict[str, Any] = {
        "version": VERSION, "cells": int(m["n_cells"]), "faces": int(ni), "positions": POSITIONS,
        "layers": int(np.count_nonzero(layer)), "figures": [[k, v[0]] for k, v in levels.items()],
        "origin": origin.tolist(), "step": step, "patches": [[p["name"], int(p["n_faces"])] for p in patches],
        "skin": len(skin), "axes": []}
    pieces, pack = out.with_name(out.name + ".pieces"), _Slab(m, grid, layer, [v[1] for v in levels.values()])
    # what a slab holds while it is packed: about 200 bytes for each of its faces' corners, and its thread's table
    holds = 200.0 * 4 * 4 * ni ** (2.0 / 3.0) + 4.0 * len(grid)
    try:
        with pieces.open("wb") as fh:
            fh.write(skin)
            for k in range(3):
                rows = []
                for row, packed in in_order(pack, _slabs(m, keys[k]), piece_bytes=holds,
                                            room_bytes=MEMORY_SHARE * _limit_bytes()):
                    rows.append(row)
                    fh.writelines(packed)
                head["axes"].append({"lo": float(box[0, k]), "hi": float(box[1, k]), "slabs": rows})
        # (the head says where the pieces begin, which hangs on its own length: some room is left behind it)
        head["at"] = 0
        head["at"] = 8 + len(_member(json.dumps(head).encode("utf-8"))) + 64
        top = _member(json.dumps(head).encode("utf-8"))
        with out.open("wb") as fh, pieces.open("rb") as rest:
            fh.write((MAGIC + struct.pack("<I", len(top)) + top).ljust(head["at"], b"\0"))
            while piece := rest.read(1 << 24):
                fh.write(piece)
    finally:
        pieces.unlink(missing_ok=True)
    return head


def _asked(ws: Path, root: Path) -> int:
    """How many layers the run asked for on the walls, from what it recorded; 0 with nothing on record."""
    from meshpipeline.engines.place_index_cfd import _layers_asked
    q = {}
    try:
        q = json.loads((ws / "mesh_quality.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    if n := _layers_asked({"quality": q}, ws)[0]:
        return n
    try:
        said = (root / "system" / "snappyHexMeshDict").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0
    return max((int(x) for x in re.findall(r"\bnSurfaceLayers\s+(\d+)\s*;", said)), default=0)


#: what write holds at its most: the process itself, and for each face, point and cell of the mesh (measured: need_bytes)
PROCESS_BYTES, FACE_BYTES, POINT_BYTES, CELL_BYTES = 400_000_000, 140, 50, 130


def need_bytes(workspace) -> int:
    """The most memory write() holds at once for the mesh in `workspace`, reading it included, from the counts its files
    declare. 0 with no mesh to count."""
    from meshpipeline.engines.cfd_cell_measures import counts_of
    from meshpipeline.engines.cfd_exports import case_root
    pm = _polymesh(case_root(workspace))
    c = counts_of(pm) if pm is not None else None
    return int(PROCESS_BYTES + FACE_BYTES * c["faces"] + POINT_BYTES * c["points"] + CELL_BYTES * c["cells"]) if c else 0


def write(workspace, out: Path | None = None) -> dict | None:
    """The inside of the finished flow mesh in `workspace`, as `out` (beside its other files when not said): {"file",
    "bytes", "cells", "seconds"}, or None, with a line in the log that says why. Never raises: a view of the inside is
    never worth a delivery."""
    from meshpipeline.engines import cfd_cell_measures as CM
    from meshpipeline.engines.cfd_exports import case_root
    from meshpipeline.engines.layer_census import layer_cells
    from meshpipeline.engines.polymesh_surface import read_boundary_patches
    from meshpipeline.render.face_quality import cells_of
    t0, ws = time.monotonic(), Path(workspace)
    to = Path(out) if out is not None else ws / INSIDE_FILE
    try:
        to.unlink(missing_ok=True)
        root = case_root(ws)
        pm = _polymesh(root)
        mesh = CM.read_polymesh(pm) if pm is not None else None
        if root is None or pm is None or mesh is None:
            logger.warning("the inside of the flow mesh was not made: %s",
                           "there is no polyMesh" if pm is None else "its polyMesh could not be read")
            return None
        boundary = read_boundary_patches(pm)
        walls = [np.arange(p["start_face"], p["start_face"] + p["n_faces"]) for p in boundary
                 if str(p["type"]).lower() in WALLS]
        layer = layer_cells(mesh, np.concatenate(walls) if walls else np.empty(0, dtype=np.int64), _asked(ws, root), pm)
        centres, figures = cells_of(mesh)
        got = make(mesh, centres, boundary, layer, figures, to)
        if got is None:
            logger.warning("the inside of the flow mesh was not made: no two of its cells meet")
            return None
        said = {"file": to.name, "bytes": to.stat().st_size, "cells": got["cells"],
                "seconds": round(time.monotonic() - t0, 1)}
        logger.info("the inside of the flow mesh: %s", said)
        return said
    except Exception:  # noqa: BLE001 - said in the log; the mesh is delivered without it
        logger.warning("the inside of the flow mesh was not made", exc_info=True)
        to.unlink(missing_ok=True)
        return None


__all__ = ["INSIDE_FILE", "INSIDE_LOGICAL_KEY", "MAGIC", "POSITIONS", "VERSION", "box_of", "keys_of", "make", "need_bytes",
           "slabs_of", "write"]
