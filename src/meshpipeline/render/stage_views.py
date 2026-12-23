# Responsibility: THE LIGHT STAGE VIEWS (v3 Pipeline, integration 21 Dec: "no empty stage boxes"): from one build's own
#   volume mesh, whatever its cells (tetrahedra, hexahedra, prisms, polyhedra), the small payloads the Pipeline draws a
#   stage by - the build's surface with each face's quality (its Surface and Quality steps, every round, not only the
#   delivered one), the mesh cut open by the plane the Section uses (Volume), the far-field box as an outline round the
#   part's skin (Far field) and the walls with the layers each face got (Layers).
# Owns: the payload shape (VERSION; one JSON object per file, gzipped), the face budget a payload keeps (MAX_FACES; a
#   bigger surface is merged down and says `decimated`, so no element edge is drawn that the mesh does not have), the
#   cut plane (square to the part's longest axis, through its middle: section_volume / stage_pictures' choice) and
#   which faces are the part's (walls) and which bound the fluid (domain).
# Boundaries: reads one build's mesh file (a gmsh mesh.msh through engines/gmsh/viewer_surface.read_msh, an OpenFOAM
#   polyMesh through render/face_quality.read_polymesh) and measures with the product's own figures (fea_quality's
#   scaled Jacobian on tetrahedra, face_quality's non-orthogonality otherwise; layer_census for the layers). It stores
#   nothing (engineer/ws_tools/stage_views_hook does) and decides nothing about the mesh. A value it cannot measure is
#   left out, never guessed.
# Collaborates with: engineer/ws_tools/stage_views_hook.py (after every build), api/v1/workspace/builds.py (serves the
#   files), application/build_graph_detail.py (LIGHT_KINDS: which step each one pictures),
#   apps/console/public/static/js/workspace/pipeline/stage_views_light.js (draws them).
"""ONE PAYLOAD (JSON, gzipped in the store and on the wire):

    {"version": 1, "kind": "surface" | "volume_cut" | "far_field" | "layers", "units": "mm",
     "cells": total cells, "faces": boundary faces measured, "decimated": bool,
     "surfaces": [{"role": "part" | "cut", "side": -1 | 0 | 1, "decimated": bool, "n": polygons,
                   "box": [x0, x1, y0, y1, z0, z1],          # points are uint16 across this box
                   "points_b64": uint16 (P, 3), "sizes_b64": uint8 (n,), "conn_b64": uint16 | uint32,
                   "index": "u2" | "u4", "values_b64": float32 (n,) (when measured)}],
     "lines": [{"role": "domain", "box": [...], "points_b64": uint16, "lines_b64": uint32 (E, 2)}],
     "measure": {key, label, unit, limit, low, best, min, max},       # the values' measure (surface, layers)
     "domain_mm": [x0, x1, y0, y1, z0, z1],                           # far field: the fluid's box
     "cut": {"axis": 0 | 1 | 2, "at": mm, "flow": bool}}              # volume cut: the plane (a flow mesh's?)

A volume cut keeps BOTH halves' skins (side -1 below the plane, +1 above) and the plane's cell faces once (side 0):
the faces across the plane are the same seen from either half, so the picture keeps the half whose cut faces its
camera without a second file.
"""
from __future__ import annotations

import logging
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

VERSION = 1
#: the most polygons one payload keeps (all its surfaces together): ~250-350 kB gzipped. A bigger surface is merged
#: down to it; at that count a picture's elements are a pixel or two each, so nothing is lost on screen.
MAX_FACES = 24_000
#: the share of a volume cut's budget the plane's own cell faces may take before they too are merged down
CUT_SHARE = 0.6
#: the memory reading a mesh takes, per byte of its files (measured: 3.3 GB for a 0.85 GB mesh.msh of 4.1 M second-order
#: tetrahedra; 9.8 GB for a 2.4 GB polyMesh of 17.7 M cells), and how long room for it is waited for. A machine without
#: that room is left to the build: pictures never cost a run its memory.
READ_BYTES_PER_BYTE = 4.5
ROOM_WAIT_S = 240.0
#: a boundary patch that bounds the fluid, not the part (stage_pictures.js DOMAIN_RE: the manifest's patch roles)
DOMAIN_RE = re.compile(r"inlet|outlet|far.?field|freestream|symmetry|frontandback|empty", re.I)
#: an edge of the far field's outline: two of its faces meet at more than this, or two patches meet
OUTLINE_DEG = 30.0
#: around a flow part, how far the volume cut's plane faces reach past the part (share of its largest size across the
#: plane): its layers and the cells next to them, not the whole box
CUT_REACH = 0.15
#: the files a build keeps, by payload kind
FILES = ("surface", "volume_cut", "far_field", "layers", "stop")
#: a place a build stopped at is red at least this share of the part round it: less is not seen in a step's small picture
PLACE_SHARE = 0.04


@dataclass
class Volume:
    """A volume mesh as the views read it, face based (OpenFOAM's convention: internal faces first, owner /
    neighbour), points in mm. `wall` marks the boundary faces that are the part's (True) and those that bound a fluid
    (False); `tets` the corner tetrahedra when every cell is one (measured by the FEA scaled Jacobian)."""
    points: np.ndarray
    face_flat: np.ndarray
    face_off: np.ndarray
    owner: np.ndarray
    neighbour: np.ndarray
    wall: np.ndarray
    patch_of: np.ndarray                         # (boundary faces,) patch index, -1 for none
    patch_names: list[str] = field(default_factory=list)
    tets: np.ndarray | None = None
    tet_order: int = 1
    quality: tuple[np.ndarray, dict[str, Any]] | None = None     # cell_quality's answer, once measured (payloads)

    @property
    def n_faces(self) -> int:
        return len(self.face_off) - 1

    @property
    def n_internal(self) -> int:
        return len(self.neighbour)

    @property
    def n_cells(self) -> int:
        n = int(self.owner.max()) + 1 if len(self.owner) else 0
        return max(n, int(self.neighbour.max()) + 1) if len(self.neighbour) else n


# ------------------------------------------------------------------------------------------------------- reading
def _is_wall(name: str, kind: str) -> bool:
    if kind:
        k = kind.lower()
        if "wall" in k:
            return True
        if k in ("patch", "symmetry", "symmetryplane", "empty", "wedge", "cyclic", "cyclicami", "inlet", "outlet",
                 "farfield", "freestream"):
            return False
    return not DOMAIN_RE.search(name or "")


def from_cells(points_mm: np.ndarray, cells: Sequence[np.ndarray],
               groups: Sequence[tuple[str, Sequence[Sequence[int]]]] = (), *, order: int = 1) -> Volume:
    """A volume from its cells by corner nodes (blocks of 4, 5, 6 or 8 corners, gmsh / VTK order), points in mm.
    `groups`: the named boundary polygons (a gmsh mesh's physical surfaces) - a flow mesh's inlet / outlet / far field
    are named there; with none, or none that sit on the volume, every boundary face is the part's."""
    from meshpipeline.render.face_quality import UnreadableMesh
    from meshpipeline.render.volume_quality import mesh_from_volume
    blocks = [np.asarray(b, dtype=np.int64) for b in cells if len(b)]
    try:
        m = mesh_from_volume(points_mm, blocks, list(groups), overlaps=True)
    except UnreadableMesh:
        if not groups:
            raise
        m = mesh_from_volume(points_mm, blocks, [], overlaps=True)
    ni = len(m.neighbour)
    nb = m.n_faces - ni
    patch_of = np.full(nb, -1, dtype=np.int64)
    names = []
    for i, p in enumerate(m.patches):
        names.append(p.name)
        if p.face_ids is not None and len(p.face_ids):
            patch_of[np.asarray(p.face_ids, dtype=np.int64) - ni] = i
    wall = np.ones(nb, dtype=bool)
    for i, nm in enumerate(names):
        if not _is_wall(nm, ""):
            wall[patch_of == i] = False
    tets = None
    if blocks and all(b.shape[1] == 4 for b in blocks):
        tets = np.concatenate(blocks)
    return Volume(np.asarray(m.points, float), np.asarray(m.face_flat, np.int64), np.asarray(m.face_off, np.int64),
                  np.asarray(m.owner, np.int64), np.asarray(m.neighbour, np.int64), wall, patch_of, names, tets,
                  order)


_TYPE_RE = re.compile(rb"(\w+)\s*\{[^{}]*?\btype\s+(\w+)\s*;", re.S)


def _patch_types(boundary: Path) -> dict[str, str]:
    try:
        data = boundary.read_bytes()
    except OSError:
        return {}
    return {m.group(1).decode(): m.group(2).decode() for m in _TYPE_RE.finditer(data)}


def from_polymesh(polymesh_dir: Path | str, *, to_mm: float = 1000.0) -> Volume:
    """An OpenFOAM polyMesh (written in metres: `to_mm` 1000) as a volume; a patch is the part's by its type (wall),
    else by its name."""
    from meshpipeline.render.face_quality import read_polymesh
    d = Path(polymesh_dir)
    m = read_polymesh(d)
    types = _patch_types(d / "boundary")
    ni = len(m.neighbour)
    nb = m.n_faces - ni
    patch_of = np.full(nb, -1, dtype=np.int64)
    wall = np.ones(nb, dtype=bool)
    names = []
    for i, p in enumerate(m.patches):
        names.append(p.name)
        lo, hi = p.start - ni, p.start - ni + p.n
        if lo < 0 or hi > nb:
            continue
        patch_of[lo:hi] = i
        wall[lo:hi] = _is_wall(p.name, types.get(p.name, ""))
    return Volume(np.asarray(m.points, float) * to_mm, np.asarray(m.face_flat, np.int64),
                  np.asarray(m.face_off, np.int64), np.asarray(m.owner, np.int64), np.asarray(m.neighbour, np.int64),
                  wall, patch_of, names)


#: how long the reading of one build's mesh.msh may take: it catches a hang, it is not a budget
READ_MSH_S = 600.0

_READ_MSH = """
import json, pickle, sys
sys.path[:0] = json.loads(sys.argv[3])          # (the parent's own path: an installed package or a checkout)
from meshpipeline.engines.gmsh.viewer_surface import read_msh
got = read_msh(sys.argv[1], by_face=False)
with open(sys.argv[2], "wb") as f:
    pickle.dump(got, f, protocol=pickle.HIGHEST_PROTOCOL)
"""


def _read_msh_apart(folder: Path) -> dict | None:
    """mesh.msh as read_msh gives it, read IN A PROCESS OF ITS OWN. gmsh keeps one model for the whole process and is not
    thread-safe, and these views are made on a thread of their own while the run goes on to write its delivery with
    gmsh: two threads in it at once end the worker with a segmentation fault. UnreadableMesh when that process gave none."""
    import json
    import pickle
    import subprocess
    import sys
    import tempfile

    from meshpipeline.render.face_quality import UnreadableMesh
    with tempfile.TemporaryDirectory(prefix="stage_views_") as tmp:
        out = Path(tmp) / "mesh.pickle"
        try:
            run = subprocess.run([sys.executable, "-c", _READ_MSH, str(folder), str(out),
                                  json.dumps([p for p in sys.path if p])], capture_output=True, text=True, timeout=READ_MSH_S)
        except subprocess.TimeoutExpired:
            raise UnreadableMesh(f"reading the mesh took over {READ_MSH_S:.0f} s") from None
        if run.returncode or not out.exists():
            raise UnreadableMesh(f"the mesh was not read (rc {run.returncode}): {(run.stderr or '')[-300:]}")
        return pickle.loads(out.read_bytes())  # noqa: S301 - written just now by our own child process


def _free_bytes() -> int | None:
    """The memory this machine can still give, None where it does not say."""
    try:
        for ln in Path("/proc/meminfo").read_text().splitlines():
            if ln.startswith("MemAvailable:"):
                return int(ln.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def _wait_for_room(mesh_path: Path) -> None:
    """Returns once the machine has the memory reading this mesh takes; MemoryError when it does not come free in time."""
    import time
    files = [mesh_path] if mesh_path.is_file() else [f for f in mesh_path.glob("*") if f.is_file()]
    need = READ_BYTES_PER_BYTE * sum(f.stat().st_size for f in files)
    end = time.monotonic() + ROOM_WAIT_S
    while (free := _free_bytes()) is not None and free < need:
        if time.monotonic() >= end:
            raise MemoryError(f"reading the mesh takes about {need / 1e9:.1f} GB and the machine has {free / 1e9:.1f} GB free")
        time.sleep(5.0)


def read_build(mesh_path: str | Path, *, scale_hint: float | None = None) -> Volume | None:
    """The build's own mesh (its record's mesh_path): a polyMesh folder or a gmsh mesh.msh. None when there is none to
    read. `scale_hint`: the part's diagonal in mm (the scene's), to tell the mesh's unit when the file does not."""
    p = Path(str(mesh_path or ""))
    if p.name == "polyMesh" or (p / "faces").exists():
        if not (p / "faces").exists():
            return None
        v = from_polymesh(p)
    elif p.suffix == ".msh" and p.exists() and p.stat().st_size:
        got = _read_msh_apart(p.parent)
        if not got or not got.get("cells"):
            return None
        order = 2 if any(len(t) and np.asarray(t).shape[1] == 10 for t in got.get("tets") or []) else 1
        v = from_cells(np.asarray(got["points"], float), got["cells"], got.get("patches") or [], order=order)
    else:
        return None
    if scale_hint:
        _rescale(v, float(scale_hint))
    return v


def _rescale(v: Volume, diag_mm: float) -> None:
    """The mesh's unit from the part's own size: of 1, 1000 (a mesh in metres), 25.4 (inches) and 0.001, the factor
    that brings the part's diagonal nearest the scene's - applied in place."""
    b = part_box(v)
    if b is None or diag_mm <= 0:
        return
    d = math.dist(b[::2], b[1::2])
    if d <= 0:
        return
    k = min((1.0, 1000.0, 25.4, 0.001), key=lambda f: abs(math.log(d * f / diag_mm)))
    if k != 1.0:
        v.points = v.points * k


# ------------------------------------------------------------------------------------------------------ geometry
def _faces_of(v: Volume, ids: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The polygons of faces `ids`: (flat vertex ids, sizes)."""
    ids = np.asarray(ids, dtype=np.int64)
    sizes = (v.face_off[ids + 1] - v.face_off[ids]).astype(np.int64)
    if not len(ids):
        return np.empty(0, np.int64), sizes
    starts = np.repeat(v.face_off[ids], sizes)
    within = np.arange(int(sizes.sum())) - np.repeat(np.cumsum(sizes) - sizes, sizes)
    return v.face_flat[starts + within], sizes


def _face_centres(v: Volume, ids: np.ndarray | None = None) -> np.ndarray:
    ids = np.arange(v.n_faces) if ids is None else np.asarray(ids, np.int64)
    flat, sizes = _faces_of(v, ids)
    if not len(ids):
        return np.zeros((0, 3))
    s = np.add.reduceat(v.points[flat], np.concatenate([[0], np.cumsum(sizes)[:-1]]), axis=0)
    return s / sizes[:, None]


def _cell_centres(v: Volume, fc: np.ndarray) -> np.ndarray:
    """Each cell's centre as the mean of its faces' centres (a cut's side only needs which side it is on)."""
    nc, ni = v.n_cells, v.n_internal
    n = np.bincount(v.owner, minlength=nc) + np.bincount(v.neighbour, minlength=nc)
    c = np.zeros((nc, 3))
    for k in range(3):
        c[:, k] = np.bincount(v.owner, weights=fc[:, k], minlength=nc) + np.bincount(
            v.neighbour, weights=fc[:ni, k], minlength=nc)
    return c / np.maximum(n, 1)[:, None]


def _box(pts: np.ndarray) -> list[float]:
    """The box of some points (at least one), [x0, x1, y0, y1, z0, z1]."""
    lo, hi = pts.min(0), pts.max(0)
    return [float(lo[0]), float(hi[0]), float(lo[1]), float(hi[1]), float(lo[2]), float(hi[2])]


def part_box(v: Volume) -> list[float] | None:
    """The box of the part's own faces (the walls), in mm."""
    ids = v.n_internal + np.flatnonzero(v.wall)
    flat, _s = _faces_of(v, ids)
    return _box(v.points[np.unique(flat)]) if len(flat) else None


# -------------------------------------------------------------------------------------------------------- quality
def cell_quality(v: Volume) -> tuple[np.ndarray, dict[str, Any]] | None:
    """Each cell's quality and its measure: the FEA scaled Jacobian when every cell is a tetrahedron (fea_quality's
    own figure and limit), else the cell's worst non-orthogonality over its faces (face_quality's, OpenFOAM's
    formula, against the product's limit). None when it cannot be measured."""
    try:
        if v.tets is not None and len(v.tets):
            from meshpipeline.engines.fea_quality import element_measures, limits_for
            lim = next(x[3] for x in limits_for(v.tet_order) if x[0] == "fea_min_scaled_jacobian")
            out = np.empty(len(v.tets))
            for s in range(0, len(v.tets), 200_000):
                out[s:s + 200_000] = element_measures(v.points[v.tets[s:s + 200_000]])["scaled_jacobian"]
            out = np.nan_to_num(out, nan=-1.0, posinf=1.0, neginf=-1.0)
            return out, {"key": "scaled_jacobian", "label": "Element shape", "unit": "", "limit": float(lim),
                         "low": True, "best": 1.0}
        from meshpipeline.contracts.quality_limits import NON_ORTHO_LIMIT
        from meshpipeline.render import face_quality as FQ
        fC, fA = FQ._face_geometry(v.points, v.face_flat, v.face_off)
        cC, _nfc, _vol = FQ._cell_geometry(fC, fA, v.owner, v.neighbour, v.n_cells)
        no = np.nan_to_num(FQ._non_orthogonality(cC, fA, v.owner, v.neighbour), nan=0.0, posinf=0.0, neginf=0.0)
        cell = np.zeros(v.n_cells)
        np.maximum.at(cell, v.owner[:v.n_internal], no)
        np.maximum.at(cell, v.neighbour, no)
        return cell, {"key": "non_ortho", "label": "non-orthogonality", "unit": "°", "limit": float(NON_ORTHO_LIMIT),
                      "low": False}
    except Exception:  # noqa: BLE001 - the surface is drawn without its colours
        logger.info("stage views: the cells were not measured", exc_info=True)
        return None


# -------------------------------------------------------------------------------------------------------- packing
def _b64(a: np.ndarray, dt: str) -> str:
    import base64
    return base64.b64encode(np.ascontiguousarray(a, dtype=dt).tobytes()).decode("ascii")


def _fan(flat: np.ndarray, sizes: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Polygons as fan triangles (T, 3) and the polygon each came from."""
    starts = np.concatenate([[0], np.cumsum(sizes)[:-1]]).astype(np.int64)
    ntri = np.maximum(sizes - 2, 0)
    poly = np.repeat(np.arange(len(sizes)), ntri)
    k = np.arange(int(ntri.sum())) - np.repeat(np.cumsum(ntri) - ntri, ntri)
    s = starts[poly]
    return np.stack([flat[s], flat[s + k + 1], flat[s + k + 2]], 1), poly


def _merge_down(pts: np.ndarray, flat: np.ndarray, sizes: np.ndarray, values: np.ndarray | None, budget: int,
                low: bool) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray | None]:
    """A surface over `budget` polygons merged down by clustering its points on a grid (coarser until it fits): the
    shape kept, its elements not - the result is triangles. A merged triangle keeps the worst value among the faces
    that made it (a face merged into a point is gone with its value: the payload's `measure` keeps the true range)."""
    tri, poly = _fan(flat, sizes)
    lo = pts.min(0)
    diag = float(np.linalg.norm(pts.max(0) - lo)) or 1.0
    n = max(8.0, math.sqrt(budget) * 1.4)
    for _ in range(24):
        cell = diag / n
        g = np.floor((pts - lo) / cell).astype(np.int64)
        key = (g[:, 0] * 2_000_003 + g[:, 1]) * 2_000_003 + g[:, 2]
        _u, inv = np.unique(key, return_inverse=True)
        inv = inv.reshape(-1)
        t = inv[tri]
        ok = (t[:, 0] != t[:, 1]) & (t[:, 1] != t[:, 2]) & (t[:, 0] != t[:, 2])
        t, src = t[ok], poly[ok]
        srt = np.sort(t, axis=1)
        _k, first, back = np.unique(srt, axis=0, return_index=True, return_inverse=True)
        if len(first) <= budget:
            nu = len(_u)
            cnt = np.bincount(inv, minlength=nu).astype(float)
            P = np.stack([np.bincount(inv, weights=pts[:, k], minlength=nu) / np.maximum(cnt, 1) for k in range(3)], 1)
            vals = None
            if values is not None:
                vals = np.full(len(first), np.inf if low else -np.inf)
                fn = np.minimum.at if low else np.maximum.at
                fn(vals, back.reshape(-1), values[src])
            T = t[first]
            return P, T.reshape(-1), np.full(len(T), 3, np.int64), vals
        n *= 0.8
    raise ValueError("the surface could not be merged down")


def pack(pts_all: np.ndarray, flat: np.ndarray, sizes: np.ndarray, values: np.ndarray | None = None, *,
         budget: int = MAX_FACES, low: bool = True, role: str = "part", side: int = 0) -> dict[str, Any]:
    """One surface of a payload: polygons (flat ids into `pts_all`, sizes; at least one) with their values, merged
    down past `budget`, its points kept as uint16 across its own box."""
    if not len(sizes):
        raise ValueError("a surface with no faces")
    used, local = np.unique(flat, return_inverse=True)
    pts = pts_all[used]
    local = local.reshape(-1)
    dec = len(sizes) > budget
    if dec:
        pts, local, sizes, values = _merge_down(pts, local, sizes, values, max(1, budget), low)
    b = _box(pts)
    lo = np.array(b[::2])
    ext = np.maximum(np.array(b[1::2]) - lo, 1e-12)
    q = np.round((pts - lo) / ext * 65535).clip(0, 65535)
    wide = len(pts) > 65535
    out = {"role": role, "side": int(side), "decimated": bool(dec), "n": int(len(sizes)), "box": b,
           "points_b64": _b64(q, "<u2"), "sizes_b64": _b64(np.minimum(sizes, 255), "u1"),
           "index": "u4" if wide else "u2", "conn_b64": _b64(local, "<u4" if wide else "<u2")}
    if values is not None:
        out["values_b64"] = _b64(np.asarray(values, np.float32), "<f4")
    return out


def _lines(pts_all: np.ndarray, edges: np.ndarray, role: str) -> dict[str, Any] | None:
    if not len(edges):
        return None
    used, local = np.unique(edges.reshape(-1), return_inverse=True)
    pts = pts_all[used]
    b = _box(pts)
    lo = np.array(b[::2])
    ext = np.maximum(np.array(b[1::2]) - lo, 1e-12)
    q = np.round((pts - lo) / ext * 65535).clip(0, 65535)
    return {"role": role, "n": int(len(edges)), "box": b, "points_b64": _b64(q, "<u2"),
            "lines_b64": _b64(local.reshape(-1, 2), "<u4")}


def _measure_of(meta: Mapping[str, Any], vals: np.ndarray) -> dict[str, Any]:
    fin = vals[np.isfinite(vals)]
    out = dict(meta)
    if len(fin):
        out["min"], out["max"] = float(fin.min()), float(fin.max())
        lim = meta.get("limit")
        if lim is not None:
            out["n_past"] = int(np.count_nonzero(fin < lim) if meta.get("low") else np.count_nonzero(fin > lim))
    return out


def _head(v: Volume, kind: str, **kw: Any) -> dict[str, Any]:
    return {"version": VERSION, "kind": kind, "units": "mm", "cells": int(v.n_cells),
            "faces": int(v.n_faces - v.n_internal), **kw}


# ------------------------------------------------------------------------------------------------------ the payloads
def surface(v: Volume, quality: tuple[np.ndarray, Mapping[str, Any]] | None = None) -> dict[str, Any] | None:
    """THE BUILD'S SURFACE, each face coloured by the quality of the cell behind it (Surface and Quality steps)."""
    ids = v.n_internal + np.flatnonzero(v.wall)
    if not len(ids):
        return None
    flat, sizes = _faces_of(v, ids)
    vals = meta = None
    if quality is not None:
        vals, meta = quality[0][v.owner[ids]], quality[1]
    s = pack(v.points, flat, sizes, vals, low=bool((meta or {}).get("low", True)))
    out = _head(v, "surface", surfaces=[s], decimated=s["decimated"])
    if vals is not None and meta is not None:
        out["measure"] = _measure_of(meta, vals)
    return out


def _wall_cell(v: Volume) -> float:
    """The size of the cells on the part's wall: the median length of its faces' first edges (mm)."""
    walls = v.n_internal + np.flatnonzero(v.wall)
    if not len(walls):
        return 0.0
    a, b = v.face_flat[v.face_off[walls]], v.face_flat[v.face_off[walls] + 1]
    return float(np.median(np.linalg.norm(v.points[b] - v.points[a], axis=1)))


def cut_plane(v: Volume) -> tuple[int, float] | None:
    """The plane the Section uses: square to the part's longest axis, through the middle of the part."""
    b = part_box(v)
    if b is None:
        return None
    ext = [b[1] - b[0], b[3] - b[2], b[5] - b[4]]
    ax = int(np.argmax(ext))
    return ax, (b[2 * ax] + b[2 * ax + 1]) / 2.0


def volume_cut(v: Volume, plane: tuple[int, float] | None = None) -> dict[str, Any] | None:
    """THE MESH CUT OPEN (Volume step): the cells on each side of the plane, their skins (side -1 / +1), and the cell
    faces on the plane (side 0) - whole cells, as the Section's crinkle cut shows them. Around a flow part only the
    plane's cells near the part are kept, and the domain's own boundary is left out. `plane` (axis, mm): the cut Opus
    chose (render/stage_looks); the middle of the longest axis when it chose none."""
    pl = plane or cut_plane(v)
    if pl is None:
        return None
    ax, at = pl
    fc = _face_centres(v)
    cc = _cell_centres(v, fc)
    below = cc[:, ax] < at
    ni = v.n_internal
    cut = np.flatnonzero(below[v.owner[:ni]] != below[v.neighbour])
    if not len(cut) and v.n_cells:
        # (the middle falls between an assembly's bodies: the plane moves through the middle of the stretch of
        # material nearest it - the cells' centres along the axis, split where they leave a gap)
        x = np.sort(cc[:, ax])
        gap = np.diff(x) > max(2.0 * _wall_cell(v), 1e-9)
        starts = np.concatenate([[0], np.flatnonzero(gap) + 1])
        ends = np.concatenate([np.flatnonzero(gap) + 1, [len(x)]])
        near = int(np.argmin([min(abs(x[a] - at), abs(x[b - 1] - at)) for a, b in zip(starts, ends)]))
        at = float(np.median(x[starts[near]:ends[near]]))
        below = cc[:, ax] < at
        cut = np.flatnonzero(below[v.owner[:ni]] != below[v.neighbour])
    flow = not bool(v.wall.all())
    if flow and len(cut):
        b = np.array(part_box(v))
        ext = b[1::2] - b[::2]
        # (at least a few of the cells on the wall: a coarse mesh's first cells reach further than a share of the part)
        reach = max(CUT_REACH * float(np.delete(ext, ax).max()), 3.0 * _wall_cell(v))
        lo, hi = b[::2] - reach, b[1::2] + reach
        c = fc[cut]
        cut = cut[np.all((c >= lo) & (c <= hi), axis=1)]
    walls = ni + np.flatnonzero(v.wall)
    side = np.where(below[v.owner[walls]], -1, 1)
    budget_cut = int(MAX_FACES * CUT_SHARE)
    surfaces = []
    if len(cut):
        flat, sizes = _faces_of(v, cut)
        surfaces.append(pack(v.points, flat, sizes, budget=budget_cut, role="cut", side=0))
    left = MAX_FACES - (surfaces[0]["n"] if surfaces else 0)
    for sd in (-1, 1):
        ids = walls[side == sd]
        if len(ids):
            flat, sizes = _faces_of(v, ids)
            surfaces.append(pack(v.points, flat, sizes, budget=max(1000, left // 2), role="part", side=sd))
    if not surfaces:
        return None
    return _head(v, "volume_cut", surfaces=surfaces, decimated=any(s["decimated"] for s in surfaces),
                 cut={"axis": ax, "at": float(at), "flow": flow})


def _outline(v: Volume, ids: np.ndarray) -> np.ndarray:
    """The outline of a set of boundary faces: its open rims, where two of its patches meet, and its creases."""
    flat, sizes = _faces_of(v, ids)
    starts = np.concatenate([[0], np.cumsum(sizes)[:-1]]).astype(np.int64)
    poly = np.repeat(np.arange(len(ids)), sizes)
    nxt = np.arange(len(flat)) + 1
    nxt[starts + sizes - 1] = starts
    a, b = flat, flat[nxt]
    e = np.sort(np.stack([a, b], 1), axis=1)
    _u, inv, cnt = np.unique(e, axis=0, return_inverse=True, return_counts=True)
    inv = inv.reshape(-1)
    # each face's normal (Newell's), its patch
    p = v.points[flat]
    q = v.points[flat[nxt]]
    n = np.stack([np.add.reduceat((p[:, 1] - q[:, 1]) * (p[:, 2] + q[:, 2]), starts),
                  np.add.reduceat((p[:, 2] - q[:, 2]) * (p[:, 0] + q[:, 0]), starts),
                  np.add.reduceat((p[:, 0] - q[:, 0]) * (p[:, 1] + q[:, 1]), starts)], 1)
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-30)
    patch = v.patch_of[ids - v.n_internal]
    order = np.argsort(inv, kind="stable")
    first = np.concatenate([[0], np.cumsum(cnt)[:-1]])
    keep = cnt != 2
    two = np.flatnonzero(cnt == 2)
    f1, f2 = poly[order[first[two]]], poly[order[first[two] + 1]]
    crease = np.einsum("ij,ij->i", n[f1], n[f2]) < math.cos(math.radians(OUTLINE_DEG))
    keep[two] = crease | (patch[f1] != patch[f2])
    return _u[keep]


def far_field(v: Volume) -> dict[str, Any] | None:
    """THE FAR FIELD (Far field step): the box of the fluid as its outline, round the part's skin, one frame."""
    dom = v.n_internal + np.flatnonzero(~v.wall)
    walls = v.n_internal + np.flatnonzero(v.wall)
    if not len(dom) or not len(walls):
        return None
    flat, sizes = _faces_of(v, walls)
    skin = pack(v.points, flat, sizes, budget=MAX_FACES, role="part")
    edges = _outline(v, dom)
    dflat, _ds = _faces_of(v, dom)
    out = _head(v, "far_field", surfaces=[skin], decimated=skin["decimated"],
                lines=[x for x in [_lines(v.points, edges, "domain")] if x],
                domain_mm=_box(v.points[np.unique(dflat)]))
    names = sorted({v.patch_names[i] for i in np.unique(v.patch_of[dom - v.n_internal]) if i >= 0})
    if names:
        out["patches"] = names
    return out


def layers(v: Volume, counts: np.ndarray | None, asked: int | None, cover_pct: float | None = None) -> dict[str, Any] | None:
    """THE LAYERS (Layers step): the walls, each face with the layers it got (`counts`, over the wall faces in order;
    None when they were not counted - the walls alone, then) against the `asked` count, and the part's own figure."""
    walls = v.n_internal + np.flatnonzero(v.wall)
    if not len(walls):
        return None
    flat, sizes = _faces_of(v, walls)
    vals = None if counts is None else np.asarray(counts, float)
    s = pack(v.points, flat, sizes, vals, low=True)
    out = _head(v, "layers", surfaces=[s], decimated=s["decimated"])
    if vals is not None:
        meta = {"key": "layers", "label": "layers", "unit": "", "low": True}
        if asked:
            meta.update(limit=float(asked), best=float(asked), asked=int(asked))
            if cover_pct is not None:
                out["cover_pct"] = round(cover_pct, 1)
        out["measure"] = _measure_of(meta, vals)
    return out


def layer_counts(polymesh_dir: Path | str, v: Volume, asked: int) -> tuple[np.ndarray | None, float | None]:
    """How many layers each wall face got (engines/layer_census, the product's own walk), over v's wall faces in order, and
    the share of the layers asked on the part's walls, by area (the ground it stands on apart); (None, None) when the mesh
    cannot be walked (a binary polyMesh, too big) or no layers were asked."""
    if not asked or asked <= 0:
        return None, None
    from meshpipeline.engines.ground_plane import is_ground
    from meshpipeline.engines.layer_census import census
    from meshpipeline.engines.layer_walls import shares
    walls = [v.patch_names[i] for i in range(len(v.patch_names))
             if np.any(v.wall[v.patch_of == i])]
    per: dict = {}
    try:
        res, why = census(Path(polymesh_dir), int(asked), walls, per_face=per)
    except Exception:  # noqa: BLE001 - the walls are drawn without their counts
        logger.info("stage views: the layers were not counted", exc_info=True)
        return None, None
    if why or not per:
        return None, None
    out = np.full(v.n_faces, np.nan)
    for got in per.values():
        ids = np.asarray(got.get("ids", []), np.int64)
        cnt = np.asarray(got.get("count", []), float)
        if len(ids) == len(cnt):
            out[ids] = cnt
    own = shares({n: r for n, r in res.items() if not is_ground(n, "wall")}, int(asked))
    return out[v.n_internal + np.flatnonzero(v.wall)], own.get("layer_coverage_pct")


def asked_layers(controls: Sequence[Mapping[str, Any]] | None) -> int | None:
    """The layer count the build was asked for (its `layers` command), None when none."""
    for c in controls or []:
        if isinstance(c, Mapping) and c.get("op") == "layers":
            for k in ("count", "layers", "n"):
                if isinstance(c.get(k), int | float) and c[k] > 0:
                    return int(c[k])
    return None


def payloads(v: Volume, *, polymesh: Path | str | None = None, asked: int | None = None) -> dict[str, dict]:
    """Every payload one build has, by file name (FILES). Each made on its own: one that fails is logged and left
    out, never the others."""
    out: dict[str, dict] = {}
    q = v.quality = cell_quality(v)
    makers = {"surface": lambda: surface(v, q), "volume_cut": lambda: volume_cut(v), "far_field": lambda: far_field(v)}
    if polymesh is not None and asked:
        def _layers() -> dict | None:
            counts, cover = layer_counts(polymesh, v, asked)
            return layers(v, counts, asked, cover)
        makers["layers"] = _layers
    for name, make in makers.items():
        try:
            got = make()
        except Exception:  # noqa: BLE001 - a view that fails is skipped, never the build
            logger.warning("stage views: the %s view was not made", name, exc_info=True)
            continue
        if got:
            out[name] = got
    return out


__all__ = ["CUT_REACH", "FILES", "MAX_FACES", "VERSION", "Volume", "asked_layers", "cell_quality",
           "cut_plane", "far_field", "from_cells", "from_polymesh", "layer_counts", "layers", "pack", "part_box",
           "payloads", "read_build", "surface", "volume_cut"]


# ------------------------------------------------------------------------------------------------------- storing
_INDEX_LOCK = __import__("threading").Lock()
_LOG_LOCK = __import__("threading").Lock()
#: the lines a run's picture record keeps, newest last
MAX_NOTES = 400
#: a build id as the record names it (b1, b2 ...): the only shape a stored view's key is built from
BUILD_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")


def _put(store: Any, key: str, data: bytes, folder: Path, content_type: str) -> None:
    import tempfile
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=folder, delete=False, suffix=".tmp") as fh:
        fh.write(data)
        tmp = Path(fh.name)
    try:
        store.upload_file(local_path=tmp, object_key=key, content_type=content_type)
    finally:
        tmp.unlink(missing_ok=True)


def note(job_id: str, build_id: str, what: str, folder: Path, *, store: Any = None, **row: Any) -> None:
    """ONE LINE OF THE RUN'S PICTURE RECORD (jobs/<job>/stage_views/log.json): what was kept or why nothing was. A
    worker's own log is gone with its machine; this stays with the run. Never raises."""
    import json
    import time

    from meshpipeline.artifact_keys import stage_views_log_key
    try:
        if store is None:
            from meshpipeline.contracts.object_storage import get_object_store
            store = get_object_store()
        key = stage_views_log_key(str(job_id))
        with _LOG_LOCK:
            try:
                rows = json.loads(store.get_bytes(object_key=key))
            except Exception:  # noqa: BLE001 - the first line
                rows = []
            rows = [*(rows if isinstance(rows, list) else []),
                    {"at": round(time.time(), 1), "build": str(build_id), "what": what, **row}]
            _put(store, key, json.dumps(rows[-MAX_NOTES:], default=str).encode(), Path(folder), "application/json")
    except Exception:  # noqa: BLE001 - a note, never the run
        logger.warning("stage views: the note %r of job %s was not kept", what, job_id, exc_info=True)


def why_of(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:400]


def read_index(job_id: str, *, store: Any = None) -> dict[str, dict[str, int]]:
    """{build: {name: bytes}} of the views a run kept; {} when none (an older run, a store not reachable)."""
    import json

    from meshpipeline.artifact_keys import stage_views_index_key
    try:
        if store is None:
            from meshpipeline.contracts.object_storage import get_object_store
            store = get_object_store()
        got = json.loads(store.get_bytes(object_key=stage_views_index_key(str(job_id))))
    except Exception:  # noqa: BLE001 - none kept: the graph offers none
        return {}
    if not isinstance(got, dict):
        return {}
    return {str(b): {str(k): int(n) for k, n in v.items() if k in FILES and isinstance(n, int)}
            for b, v in got.items() if isinstance(v, dict) and BUILD_ID_RE.match(str(b))}


def store_views(job_id: str, build_id: str, made: Mapping[str, Mapping[str, Any]], folder: Path, *,
                store: Any = None) -> dict[str, int]:
    """Each payload gzipped under its key, then the run's index updated: {name: bytes} of what was stored."""
    import gzip
    import json

    from meshpipeline.artifact_keys import stage_view_key, stage_views_index_key
    if store is None:
        from meshpipeline.contracts.object_storage import get_object_store
        store = get_object_store()
    kept: dict[str, int] = {}
    for name, payload in made.items():
        try:
            data = gzip.compress(json.dumps(payload, separators=(",", ":")).encode(), compresslevel=6)
            _put(store, stage_view_key(job_id, build_id, name), data, folder, "application/gzip")
            kept[name] = len(data)
        except Exception:  # noqa: BLE001 - that view is not offered; the others are
            logger.warning("stage views: %s of build %s not stored", name, build_id, exc_info=True)
    if kept:
        with _INDEX_LOCK:
            index = read_index(job_id, store=store)
            index[build_id] = {**index.get(build_id, {}), **kept}
            _put(store, stage_views_index_key(job_id), json.dumps(index).encode(), folder, "application/json")
    return kept


def keep_surface(job_id: str, build_id: str, path: Path, folder: Path, *, choose: Any = None, still: Any = None,
                 store: Any = None) -> dict[str, int]:
    """THE SURFACE STEP OF A BUILD STILL AT WORK on its volume: the finished surface mesh the mesher wrote (gmsh_prep.
    STAGE_SURFACE), stored as the build's surface view until its own at the end takes its place. `still()`: whether the
    build is still running - one that has ended meanwhile is not written over."""
    from meshpipeline.render import stage_looks as SL
    with np.load(path) as z:
        P, T = z["P"], z["T"]
    flat, sizes = T.reshape(-1), np.full(len(T), 3, np.int64)
    s = pack(P, flat, sizes)
    made = {"surface": {"version": VERSION, "kind": "surface", "units": "mm", "cells": 0, "faces": int(len(T)),
                        "surfaces": [s], "decimated": s["decimated"]}}
    if still is not None and not still():
        return {}
    kept = store_views(job_id, build_id, made, folder, store=store)
    if choose is not None:
        Q, tri, _bad = SL._tris(P, flat, sizes, MAX_FACES)
        looks = choose([("the surface mesh from the numbered sides", SL.sheet_of(Q, tri))], _box(P), ["surface"])
        if still is None or still():
            SL.keep(job_id, build_id, looks, folder, store=store)
    return kept


def wall(X: np.ndarray, T: np.ndarray) -> dict[str, Any]:
    """The surface mesh a build made before it stopped, as its Surface step's picture (points in mm, triangles)."""
    s = pack(X, T.reshape(-1), np.full(len(T), 3, np.int64))
    return {"version": VERSION, "kind": "surface", "units": "mm", "cells": 0, "faces": int(len(T)), "surfaces": [s],
            "decimated": s["decimated"]}


def place_red(X: np.ndarray, T: np.ndarray, at: np.ndarray, reach: float) -> tuple[np.ndarray, np.ndarray, np.ndarray, bool]:
    """(points, triangles, 1 where a triangle lies within `reach` of a place `at` else 0, whether any was cut): long triangles
    are cut up there first, so that a strip as long as the part is not red from end to end."""
    from scipy.spatial import cKDTree
    X, left, places, kept = np.asarray(X, float), np.asarray(T, np.int64), cKDTree(at), []
    for _ in range(24):                                    # (each round halves the sides of what is too long at a place)
        P = X[left]
        mid = P.mean(axis=1)
        out = np.linalg.norm(P - mid[:, None], axis=2).max(axis=1)
        big = (places.query(mid)[0] <= reach + out) & (out > reach / 2)
        kept.append(left[~big])
        B = left = left[big]
        if not len(B):
            break
        n, k = len(X), len(B)
        X = np.vstack([X, *((X[B[:, i]] + X[B[:, (i + 1) % 3]]) / 2 for i in range(3))])
        a, b, c = (np.arange(n + i * k, n + (i + 1) * k) for i in range(3))
        left = np.vstack([np.stack(t, 1) for t in ((B[:, 0], a, c), (a, B[:, 1], b), (c, b, B[:, 2]), (a, b, c))])
    cut, T = len(kept) > 1, np.vstack([*kept, left])
    red = places.query(X[T].mean(axis=1))[0] <= reach
    red[cKDTree(X[T].mean(axis=1)).query(at)[1]] = True
    return X, T, red.astype(float), cut


def stopped(X: np.ndarray, T: np.ndarray, places: Sequence[Mapping[str, Any]], look: Mapping[str, Any]) -> dict[str, Any] | None:
    """THE PLACE A BUILD STOPPED AT (the step it stopped in): what the build left, or the part, whole, every place it stopped at
    red, from the side Opus was shown it from (`look`). Points in mm."""
    at = np.asarray([p["at_mm"] for p in places if p.get("at_mm")], float).reshape(-1, 3)
    if not len(at) or not len(T):
        return None
    b = _box(X[np.unique(T)])
    across = max([float(p.get("across_mm") or 0.0) for p in places] + [0.0])
    X, T, red, cut = place_red(X, T, at, max(PLACE_SHARE * math.dist(b[::2], b[1::2]), min(across, math.dist(b[::2], b[1::2]) / 4) / 2))
    s = pack(X, T.reshape(-1), np.full(len(T), 3, np.int64), red, low=False)
    # (no edge is shown that the mesh does not have)
    s["decimated"] = bool(s["decimated"] or cut)
    return {"version": VERSION, "kind": "stop", "units": "mm", "cells": 0, "faces": int(len(T)), "surfaces": [s],
            "decimated": s["decimated"], "places": len(at), "look": dict(look)}


def _choose_looks(v: Volume, made: Mapping[str, Mapping[str, Any]], choose: Any) -> dict[str, dict[str, Any]]:
    """Opus's view of each step this build has a payload for (render/stage_looks)."""
    from meshpipeline.render import stage_looks as SL
    steps = [s for s, name in (("surface", "surface"), ("volume", "volume_cut"), ("layers", "layers"),
                               ("far_field", "far_field"), ("quality", "surface")) if name in made]
    box = part_box(v)
    if not steps or box is None:
        return {}
    ids = v.n_internal + np.flatnonzero(v.wall)
    q = v.quality
    bad = None
    if q is not None:
        vals = q[0][v.owner[ids]]
        k = min(len(vals) - 1, 60)          # (the worst faces, whatever the measure: enough to be seen as a place)
        low = bool(q[1].get("low", True))
        edge = np.partition(vals if low else -vals, k)[k]
        bad = (vals if low else -vals) <= edge
    P, T, red = SL._tris(v.points, *_faces_of(v, ids), MAX_FACES, bad)
    sheets = [("the surface mesh from the numbered sides, the worst elements red", SL.sheet_of(P, T, red))]
    if "volume" in steps:
        cuts = SL.cut_sheet(v)
        if cuts is not None:
            sheets.append(("the volume mesh cut open through its middle: across x, across y, across z (the cut is yellow)", cuts))
    return choose(sheets, box, steps)


def keep_build(job_id: str, build: Mapping[str, Any], folder: Path, *, diag_mm: float | None = None,
               store: Any = None, choose: Any = None) -> dict[str, int]:
    """THE VIEWS OF ONE FINISHED BUILD (any route: its record's mesh_path), made and stored. {name: bytes} stored, {}
    when it has no mesh to read. Never raises: a view that fails is logged and skipped, never the build."""
    import time
    bid = str(build.get("id") or "")
    t0, kept, looks = time.monotonic(), {}, {}
    try:
        if not job_id or not BUILD_ID_RE.match(bid) or not build.get("ok") or not build.get("mesh_path"):
            return {}
        _wait_for_room(Path(str(build["mesh_path"])))
        v = read_build(build["mesh_path"], scale_hint=diag_mm)
        if v is None:
            note(job_id, bid, "not kept", Path(folder), store=store,
                 why=f"no mesh could be read at {Path(str(build['mesh_path'])).name}")
            return {}
        mp = Path(str(build["mesh_path"]))
        poly = mp if mp.name == "polyMesh" else None
        made = payloads(v, polymesh=poly, asked=asked_layers(build.get("controls")))
        kept = store_views(str(job_id), bid, made, Path(folder), store=store)
        if choose is not None and made:
            from meshpipeline.render import stage_looks as SL
            looks = _choose_looks(v, made, choose)
            cut = (looks.get("volume") or {}).get("cut")
            if cut and "volume_cut" in made:
                # (the plane it chose, cut and stored before the look that names it)
                again = volume_cut(v, (int(cut["axis"]), float(cut["at"])))
                if again is not None:
                    kept.update(store_views(str(job_id), bid, {"volume_cut": again}, Path(folder), store=store))
            SL.keep(str(job_id), bid, looks, Path(folder), store=store)
        took = round(time.monotonic() - t0, 1)
        logger.info("stage views: build %s of job %s kept %s in %.1fs", bid, job_id, kept, took)
        note(job_id, bid, "kept" if kept else "not kept", Path(folder), store=store, views=sorted(kept),
             looks=sorted(looks), cells=v.n_cells, seconds=took)
        return kept
    except Exception as exc:  # noqa: BLE001
        logger.warning("stage views: build %s of job %s stopped with %s kept", bid, job_id, sorted(kept), exc_info=True)
        note(job_id, bid, "stopped", Path(folder), store=store, views=sorted(kept), why=why_of(exc),
             seconds=round(time.monotonic() - t0, 1))
        return kept
