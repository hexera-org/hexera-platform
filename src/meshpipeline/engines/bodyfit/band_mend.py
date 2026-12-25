# Responsibility: LAD-cfd-tmp95 (placeholder id) - bring the few worst faces of a hex core's tetrahedral band under the
# non-orthogonality limit by moving the band's own inner points, and where those cannot, the top of the wall layers.
# Owns: which points may move (those that belong solely to tetrahedra and lie on no boundary patch; then the layers' top
# points that touch no cube, no join and no patch), the local search
# that moves them, the guards a move must pass (every cell the right way out and not squashed, no face round it more
# out of square than max(it was, the limit), no face more skewed than max(it was, 4)), what a move may trade between the
# two figures (the worse of the two, each against its own line, has to get better), the sweeps and their stall, the
# record (faces over before/after, worst before/after, points moved, and for every face left over: where, which two
# cells, why), and writing the points back in the file's own format.
# Boundaries: moving points rewrites constant/polyMesh/points only (faces, cells and patches never change), through a temp file
# replaced in one step (after a join the whole mesh, by cell_join.write); never raises - a mend that cannot run or fails leaves the mesh exactly as it was and says why.
# Pure numpy: the same mesh in gives the same mesh out. Decides nothing about routes (the caller wires it in).
# Collaborates with: engines/cfd_cell_measures.py (the polyMesh reader, cell kinds, volumes and centres),
# engines/bodyfit/skew_mend.py (Patch: the local checkMesh measure over a batch of point moves).
"""LAD-cfd-tmp95, THE WORST BAND FACES SQUARED WHERE THEY ARE.

Lab (OpenFOAM v2412, hex core with cubes, five built meshes: two wings, a car body, a missile, a formula wing): the
mesh's worst non-orthogonality is 67.6-69.9 degrees and in every case it sits between two band tetrahedra (the band
between the prism layer top and the cube join). By kind: cubes <= 26.3, prisms <= 63.3, join polyhedra <= 41.1, band
tetrahedra 67.6-69.9. Only 20-65 cells per mesh are past 65 degrees, in pairs sharing one internal face. A user who asks
for "non-orthogonality under 65" is served by a small local mend there, not a rebuild:

* the points that may move are the band's inner points: every cell round them a tetrahedron, and on no boundary patch.
  A point on the join (a polyhedron, a cube or a pyramid) or on a patch is pinned, so the cubes and the walls keep
  exactly their shape;
* a face those cannot square is tried again with the TOP OF THE WALL LAYERS free there too (faces past
  70 degrees where a blade meets its hub. In a sharp inner corner the two stacks meet and the
  valley between their tops is filled by tetrahedra with every corner on that top, so no band point, no other fill and
  no smaller cube could change them; the top gives way by a fraction of a layer, and none is past 70). The wall
  and every layer under the outermost stay as they are;
* round each face past the limit, the free corners of its two cells (then of the next ring of cells) are moved by a
  deterministic pattern search: one point a step along an axis, the best step of all kept, halved when none helps. A
  move is kept only when the faces round the spot get better by the WORSE of their two figures, each held against its own
  line: the non-orthogonality past the aim (AIM_MARGIN under the limit), the skewness past what skew_mend brings a spot
  under before this step (SKEW_AIM, one number for the two). An angle is never bought with a face left just under the
  skewness line (a wall mesh had 3.96 turned into 3.9999 so). And every guard holds: every cell touching a moved point keeps its face pyramids the right way out and at least
  MIN_VOLUME_SHARE of its old volume, no face there rises past max(its old non-orthogonality, the limit) or past
  max(its old skewness, SKEWNESS_LIMIT);
* sweeps over the faces still past the limit repeat while a sweep lowers them (no clock): they end when no face is past
  the limit or when a sweep moved nothing (a stall);
* the whole mesh is measured again before anything is written: if a face anywhere is worse than the mend allows, the changed
  faces together are no better by the worse of the two figures, or a cell is under its volume share, nothing is written. The points file is written to a temp file in the same folder
  (ascii or binary as it was, the FoamFile header and every unmoved point byte for byte as they were), read back and
  checked, then put in place in one step;
* each face left past the limit is listed with its centre (mm), its two cells' kinds and why: no free point (its
  cells' corners all pinned - so many on the layer top, so many on the join, so many on a patch) or the free points
  could not lower it without breaking a guard (which guard stopped the best moves) or no move lowers it.
"""
from __future__ import annotations

import logging
import os
import re
import time
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.contracts.quality_limits import SKEWNESS_LIMIT
from meshpipeline.engines.bodyfit.skew_mend import SKEW_AIM

logger = logging.getLogger(__name__)

RULE = "LAD-cfd-tmp95"
#: a cell touching a moved point keeps at least this share of its old volume
MIN_VOLUME_SHARE = 0.5
#: the search aims this many degrees under the limit, so a face just squared is not back past it by rounding
AIM_MARGIN = 0.5
#: rings of cells round a bad face whose free points may move (1: the face's own two cells, 2: and the cells round them)
RINGS = 2
#: the first step, as a share of the spot's smallest cell size; halved until under STEP_END of the first step
STEP_START = 0.25
STEP_END = 1.0 / 256.0
#: the most moves one spot's search keeps per ring
MAX_MOVES = 96
#: the most sweeps over the faces still past the limit (a safety net; a sweep that moves nothing ends them sooner)
MAX_SWEEPS = 12
#: the most steep faces of one spot, squared one after another in one process. Few: a search takes about a second, a fork far
#: less, and the bigger the spots the fewer of them stand apart (22 Dec, 5,379 steep faces of a wing-body at 16 cores: 848
#: searches one after another at 16 faces a spot, 636 at 2, 497 at 1 in half as many waves again)
SPOT_FACES = 2
#: the faces shared out into spots at a time, the least steep first. After each wave of spots it is asked whether going on is
#: worth it (skew_mend's SHARE_AFTER and SHARE_MIN): when fewer than half of those gone to came under the limit - the ones with
#: nothing near that may move counted too - it is the layers there that have to change, which is not a small move's to do (the
#: wing-body: 1,600 of its 5,379 faces for six minutes on 16 cores, 2,129 with nothing near that may move)
TURN_FACES = 512
#: candidate moves are measured together, up to this many face corners a batch
CHUNK_VERTS = 400_000
#: the most faces left past the limit the record lists one by one
LEFT_MAX = 80

KIND_NAMES = ("hexahedron", "prism", "tetrahedron", "pyramid", "polyhedron")
#: why a point is pinned, as bits
PIN_PATCH, PIN_PRISM, PIN_JOIN = 1, 2, 4
_EPS_DEG = 1e-7
_EPS_SKEW = 1e-9
_DIRS = np.array([[1.0, 0, 0], [-1.0, 0, 0], [0, 1.0, 0], [0, -1.0, 0], [0, 0, 1.0], [0, 0, -1.0]])
_LIST_ASCII = re.compile(rb"\n\s*(\d+)\s*\n\s*\(")
_LIST_BINARY = re.compile(rb"\n\s*(\d+)\s*\n?\s*\(")
_GUARDS = ("inverted", "volume", "non_ortho", "skewness")


# #
# the mesh as a whole: every internal face's non-orthogonality, which points may move
# #

def face_non_ortho(m: dict, X: np.ndarray, cc: np.ndarray) -> np.ndarray:
    """checkMesh's non-orthogonality (degrees) of every internal face with points X and cell centres cc, a block of
    faces at a time."""
    from meshpipeline.engines import cfd_cell_measures as CM
    own, nei = m["owner"], m["neighbour"]
    ni = len(nei)
    out = np.zeros(ni)
    for f0, f1 in CM._blocks(ni):
        _cf, Sf, _p, _f = CM._face_block(X, m["verts"], m["start"], m["size"], f0, f1)
        d = cc[nei[f0:f1]] - cc[own[f0:f1]]
        with np.errstate(divide="ignore", invalid="ignore"):
            cos = np.einsum("ij,ij->i", Sf, d) / (np.linalg.norm(Sf, axis=1) * np.linalg.norm(d, axis=1))
        out[f0:f1] = np.degrees(np.arccos(np.clip(np.nan_to_num(cos, nan=1.0), -1.0, 1.0)))
    return out


def pin_bits(m: dict, kind: np.ndarray) -> np.ndarray:
    """Each point's pin bits: PIN_PATCH on a boundary face, PIN_PRISM on a prism (the layer top), PIN_JOIN on a
    polyhedron, a cube or a pyramid (the join). 0: every cell round it a tetrahedron, off every patch - free."""
    own, nei, size = m["owner"], m["neighbour"], m["size"].astype(np.int64)
    ni, nf = len(nei), len(size)
    k_o = kind[own]
    k_n = np.full(nf, 2, np.int64)
    k_n[:ni] = kind[nei]
    bits = np.zeros(len(m["points"]), np.uint8)
    face_masks = (
        (PIN_PATCH, np.arange(nf) >= ni),
        (PIN_PRISM, (k_o == 1) | (k_n == 1)),
        (PIN_JOIN, np.isin(k_o, (0, 3, 4)) | np.isin(k_n, (0, 3, 4))),
    )
    for bit, fm in face_masks:
        if fm.any():
            bits[m["verts"][np.repeat(fm, size)].astype(np.int64)] |= bit
    return bits


def can_give(m: dict, kind: np.ndarray, bits: np.ndarray) -> np.ndarray:
    """The points that are not free but hold nothing that has to stand (bool): the outside of the wall layers, where they
    end too, and the tips of the pyramids on the cubes, each with a tetrahedron or a pyramid on it. Never a point of the
    wall, of another patch, or of a cube (whole, or cut where it meets cubes of another size)."""
    def on(cells: np.ndarray) -> np.ndarray:
        out = np.zeros(len(bits), bool)
        out[_points_of_faces(m, _faces_of_cells_global(m, np.flatnonzero(cells)))] = True
        return out
    ni = len(m["neighbour"])
    own, nei = m["owner"][:ni], m["neighbour"]
    # a cell of many sides is a cube cut at a size change, or the end of a layer stack: on the layers' own points, and
    # with no cube beside it
    many = np.flatnonzero(kind == 4)
    by_cube = np.zeros(len(kind), bool)
    by_cube[own[kind[nei] == 0]] = by_cube[nei[kind[own] == 0]] = True
    layer_end = np.zeros(len(kind), bool)
    if len(many):
        sel = np.zeros(len(kind), bool)
        sel[many] = ~by_cube[many]
        prism = (bits & PIN_PRISM) > 0
        face_on = np.logical_or.reduceat(prism[m["verts"]], m["start"].astype(np.int64))
        for c, f in ((m["owner"], slice(None)), (nei, slice(0, ni))):
            layer_end[c[face_on[f] & sel[c]]] = True
    return on((kind == 2) | (kind == 3)) & ~on((kind == 0) | (kind == 4) & ~layer_end) & ((bits & PIN_PATCH) == 0) & (bits != 0)


def _cells_touching(m: dict, pts: np.ndarray) -> np.ndarray:
    """Every cell with a corner among `pts` (one pass over the whole mesh)."""
    on = np.zeros(len(m["points"]), bool)
    on[pts] = True
    hit = np.logical_or.reduceat(on[m["verts"]], m["start"].astype(np.int64))
    ni = len(m["neighbour"])
    return np.unique(np.concatenate([m["owner"][hit], m["neighbour"][hit[:ni]]]).astype(np.int64))


def _faces_of_cells_global(m: dict, cells: np.ndarray) -> np.ndarray:
    on = np.zeros(int(m["n_cells"]), bool)
    on[cells] = True
    ni = len(m["neighbour"])
    hit = on[m["owner"]]
    hit[:ni] |= on[m["neighbour"]]
    return np.flatnonzero(hit)


def sub_mesh(m: dict, faces: np.ndarray, X: np.ndarray | None = None) -> dict:
    """The mesh cut down to the given faces (ascending, internal ones first as in m), same cell and point numbers:
    what is measured on it is right for every cell whose faces are all among them (LAD-cfd-tmp96: a local rework
    measures its area, not the whole mesh)."""
    faces = np.asarray(faces, np.int64)
    size = m["size"][faces].astype(np.int64)
    start = m["start"][faces].astype(np.int64)
    loc = np.arange(int(size.sum())) - np.repeat(np.cumsum(size) - size, size)
    ni = len(m["neighbour"])
    return {**m, "points": m["points"] if X is None else X, "owner": m["owner"][faces],
            "neighbour": m["neighbour"][faces[faces < ni]], "start": np.cumsum(size) - size, "size": size,
            "verts": m["verts"][np.repeat(start, size) + loc]}


def grow_cells(m: dict, cells: np.ndarray, rings: int) -> np.ndarray:
    """The cells within `rings` rings (by shared points) of the given ones, them included."""
    cells = np.unique(np.asarray(cells, np.int64))
    for _ in range(int(rings)):
        cells = _cells_touching(m, _points_of_faces(m, _faces_of_cells_global(m, cells)))
    return cells


def measure_cells(m: dict, X: np.ndarray, cells: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(volumes, centres) as cfd_cell_measures.volumes_and_centres gives them, right on `cells` (0 elsewhere)."""
    from meshpipeline.engines import cfd_cell_measures as CM
    return CM.volumes_and_centres(sub_mesh(m, _faces_of_cells_global(m, cells), X))


def non_ortho_faces(m: dict, X: np.ndarray, cc: np.ndarray, faces: np.ndarray) -> np.ndarray:
    """face_non_ortho of the given internal faces only (in their order: ascending)."""
    faces = np.asarray(faces, np.int64)
    if not len(faces):
        return np.zeros(0)
    return face_non_ortho(sub_mesh(m, faces, X), X, cc)


def _points_of_faces(m: dict, faces: np.ndarray) -> np.ndarray:
    faces = np.asarray(faces, np.int64)
    size = m["size"][faces].astype(np.int64)
    start = m["start"][faces].astype(np.int64)
    loc = np.arange(int(size.sum())) - np.repeat(np.cumsum(size) - size, size)
    return np.unique(m["verts"][np.repeat(start, size) + loc].astype(np.int64))


class Region:
    """The cells within `rings` rings of the bad faces, with their faces and local lookups (point -> faces, cell ->
    faces) built once, so a spot's search never walks the whole mesh."""

    def __init__(self, m: dict, bad: np.ndarray, rings: int):
        self.m = m
        ni = len(m["neighbour"])
        cells = np.unique(np.concatenate([m["owner"][bad], m["neighbour"][bad]]).astype(np.int64))
        for _ in range(rings):
            cells = _cells_touching(m, _points_of_faces(m, _faces_of_cells_global(m, cells)))
        self.cells = cells
        f = _faces_of_cells_global(m, cells)
        size = m["size"][f].astype(np.int64)
        start = m["start"][f].astype(np.int64)
        loc = np.arange(int(size.sum())) - np.repeat(np.cumsum(size) - size, size)
        pv = m["verts"][np.repeat(start, size) + loc].astype(np.int64)
        self.pkeys, self.p_faces, self.p_ptr = self._csr(pv, np.repeat(f, size))
        inner = f < ni
        ck = np.concatenate([m["owner"][f].astype(np.int64), m["neighbour"][f[inner]].astype(np.int64)])
        self.ckeys, self.c_faces, self.c_ptr = self._csr(ck, np.concatenate([f, f[inner]]))

    @staticmethod
    def _csr(keys: np.ndarray, vals: np.ndarray):
        order = np.lexsort((vals, keys))
        k, v = keys[order], vals[order]
        uk, first = np.unique(k, return_index=True)
        return uk, v, np.append(first, len(k)).astype(np.int64)

    @staticmethod
    def _get(ukeys, vals, ptr, ids) -> np.ndarray:
        ids = np.asarray(ids, np.int64)
        if not len(ukeys) or not len(ids):
            return np.zeros(0, np.int64)
        pos = np.searchsorted(ukeys, ids)
        pos = pos[(pos < len(ukeys)) & (ukeys[np.minimum(pos, len(ukeys) - 1)] == ids)]
        a, b = ptr[pos], ptr[pos + 1]
        n = b - a
        loc = np.arange(int(n.sum())) - np.repeat(np.cumsum(n) - n, n)
        return np.unique(vals[np.repeat(a, n) + loc])

    def faces_of_points(self, pts) -> np.ndarray:
        return self._get(self.pkeys, self.p_faces, self.p_ptr, pts)

    def faces_of_cells(self, cells) -> np.ndarray:
        return self._get(self.ckeys, self.c_faces, self.c_ptr, cells)

    def cells_of_faces(self, faces) -> np.ndarray:
        m, ni = self.m, len(self.m["neighbour"])
        faces = np.asarray(faces, np.int64)
        return np.unique(np.concatenate([m["owner"][faces], m["neighbour"][faces[faces < ni]]]).astype(np.int64))

    def cells_of_points(self, pts) -> np.ndarray:
        return self.cells_of_faces(self.faces_of_points(pts))

    def points_of_cells(self, cells) -> np.ndarray:
        return _points_of_faces(self.m, self.faces_of_cells(cells))

    def ring_cells(self, face: int, ring: int) -> np.ndarray:
        """The face's two cells (ring 1) and the cells sharing a corner with them (each further ring)."""
        cells = self.cells_of_faces(np.array([face], np.int64))
        for _ in range(ring - 1):
            cells = self.cells_of_points(self.points_of_cells(cells))
        return cells


# #
# the search round one face
# #

def _past(no: np.ndarray, skew: np.ndarray, limit: float) -> np.ndarray:
    """How far each face is past its aim, by the worse of its two figures, each as a share of its own line: its angle past
    `limit` less AIM_MARGIN, its skewness past SKEW_AIM."""
    return np.maximum(np.maximum((no - (limit - AIM_MARGIN)) / limit, (skew - SKEW_AIM) / SKEWNESS_LIMIT), 0.0)


def search(patch, X: np.ndarray, movable: np.ndarray, *, limit: float, vol_floor: np.ndarray | None = None,
           no_cap: np.ndarray | None = None, skew_cap: np.ndarray | None = None,
           only: np.ndarray | None = None) -> tuple[np.ndarray, dict, int, dict]:
    """The pattern search on the local points `movable` of `patch` (skew_mend.Patch) from local points X: (points,
    their measure, moves kept, how often each guard stopped a better move at the last step tried). A move is kept only
    when it lowers what the faces are past their aims (`_past`) and every guard holds (module docstring). `vol_floor` (over the
    patch's cells) and `no_cap` (over its faces) are taken from the mesh as built when given, so several searches over
    one spot never add up past a guard; else from X. A face with no bound on its skewness (`skew_cap` inf) counts by its
    angle alone. `only` (local face indices): score those faces alone."""
    from meshpipeline.engines.bodyfit.skew_mend import CELLS_AT_A_POINT, _Tries
    start = patch.measure(X)
    blocked = dict.fromkeys(_GUARDS, 0)
    if not start["ok"] or not len(movable):
        return X, start, 0, blocked
    aim = limit - AIM_MARGIN
    vol_floor = MIN_VOLUME_SHARE * start["vol"] if vol_floor is None else vol_floor
    no_cap = (np.maximum(start["non_ortho"], limit) if no_cap is None else no_cap) + _EPS_DEG
    skew_cap = (np.maximum(start["skew"], SKEWNESS_LIMIT) if skew_cap is None else skew_cap) + _EPS_SKEW
    by_skew = np.where(np.isfinite(skew_cap), 1.0, 0.0)
    sc = slice(None) if only is None else only
    h0 = STEP_START * float(np.cbrt(np.min(np.abs(start["vol"]))))
    best = start
    was = _past(best["non_ortho"], best["skew"] * by_skew, limit) ** 2
    b_sum = float(was[sc].sum())
    h, kept = h0, 0
    mv = np.asarray(movable, np.int64)
    counted = np.zeros(len(patch.faces), bool)
    counted[sc] = True
    # the points tried together (skew_mend: only the cells each one touches are measured), in groups that keep the arrays small
    group = max(1, int(CHUNK_VERTS // (len(_DIRS) * max(1, len(patch.fv) // max(1, len(patch.cells)) * CELLS_AT_A_POINT))))
    tries = [_Tries(patch, mv[i:i + group]) for i in range(0, len(mv), group)]
    while h >= h0 * STEP_END and best["non_ortho"][sc].max() > aim and kept < MAX_MOVES:
        t_best, move = b_sum * (1.0 - 1e-9), None
        last = dict.fromkeys(_GUARDS, 0)
        for g, t in enumerate(tries):
            pts = mv[g * group:(g + 1) * group]
            t.now(best["cc"])
            r = t.measure_batch(np.concatenate([np.repeat(X[None], len(_DIRS), axis=0),
                                                X[pts][None] + h * _DIRS[:, None]], axis=1))

            def every(fine: np.ndarray, start: np.ndarray) -> np.ndarray:
                return np.logical_and.reduceat(fine, start, axis=1)
            holds = {"inverted": every(r["faces_ok"], t.face_from) & every(r["vol"] > 0, t.cell_from),
                     "volume": every(r["vol"] >= vol_floor[t.of_cell], t.cell_from),
                     "non_ortho": every(r["non_ortho"] <= no_cap[t.of_face], t.face_from),
                     "skewness": every(r["skew"] <= skew_cap[t.of_face], t.face_from)}
            over = _past(r["non_ortho"], r["skew"] * by_skew[t.of_face], limit)
            t_raw = b_sum + np.add.reduceat((over * over - was[t.of_face]) * counted[t.of_face], t.face_from, axis=1)
            better = t_raw < t_best
            for name in _GUARDS:
                last[name] += int(np.sum(better & ~holds[name]))
            t_sum = np.where(np.logical_and.reduce(list(holds.values())), t_raw, np.inf).T.ravel()    # (by point, then by step)
            j = int(np.argmin(t_sum))
            if t_sum[j] < t_best:
                # the best move of all (the first on a tie): the same mesh in gives the same mesh out
                t_best, move = float(t_sum[j]), (int(pts[j // len(_DIRS)]), _DIRS[j % len(_DIRS)])
        if move is None:
            blocked = last
            h *= 0.5
            continue
        Y = X.copy()
        Y[move[0]] += h * move[1]
        r = patch.measure(Y)
        if not r["ok"]:
            h *= 0.5
            continue
        X, best = Y, r
        was = _past(best["non_ortho"], best["skew"] * by_skew, limit) ** 2
        b_sum = float(was[sc].sum())
        kept += 1
    return X, best, kept, blocked


# #
# the mend on a mesh already read
# #

def _pinned_words(bits: np.ndarray) -> str:
    """'2 on the layer top, 1 on the join' for the pin bits of some points (a point on both: the layer top)."""
    prism = (bits & PIN_PRISM) > 0
    join = ((bits & PIN_JOIN) > 0) & ~prism
    patch = ((bits & PIN_PATCH) > 0) & ~prism & ~join
    parts = [(int(prism.sum()), "on the layer top"), (int(join.sum()), "on the join"),
             (int(patch.sum()), "on a boundary patch")]
    return ", ".join(f"{n} {w}" for n, w in parts if n)


def _blocked_words(b: dict | None) -> str:
    if not b or not any(b.values()):
        return "no small move of a free point lowers it further (a local best)"
    names = {"inverted": "a cell turned inside out", "volume": f"a cell under {MIN_VOLUME_SHARE:.0%} of its volume",
             "non_ortho": "a neighbouring face past max(its own value, the limit)",
             "skewness": f"a face past max(its own skewness, {SKEWNESS_LIMIT:g})"}
    top = sorted(((v, k) for k, v in b.items() if v), reverse=True)
    return "the moves that would lower it were stopped by " + ", ".join(f"{names[k]} (x{v})" for v, k in top)


def reach_unguarded(m: dict, reg: Region, f: int, X: np.ndarray, cc: np.ndarray, free: np.ndarray,
                    limit: float) -> float | None:
    """The lowest non-orthogonality face f reaches when the free corners of its own two cells move with every guard
    off but 'every cell the right way out' (a diagnosis, never applied); None when its cells have no free corner. Over
    the limit: the face is out of reach of its free points whatever the guards (for two tetrahedra the line between
    their centres is the line between their far corners over 4, so pinned far corners fix it)."""
    from meshpipeline.engines.bodyfit.skew_mend import Patch
    pts = reg.points_of_cells(reg.ring_cells(f, 1))
    mov = pts[free[pts]]
    if not len(mov):
        return None
    pcells = reg.cells_of_points(mov)
    patch = Patch(m, pcells, reg.faces_of_cells(pcells), cc)
    at = int(np.searchsorted(patch.faces, f))
    # only the face itself scored: a patch whose other faces are all far under the aim
    cap = np.full(len(patch.faces), np.inf)
    _L, after, _k, _b = search(patch, X[patch.points].copy(), np.searchsorted(patch.points, mov), limit=limit,
                               vol_floor=np.full(len(patch.cells), 1e-300), no_cap=cap, skew_cap=cap,
                               only=np.array([at]))
    return float(after["non_ortho"][at])


def tet_pair_floor(m: dict, f: int, X: np.ndarray, bits: np.ndarray, kind: np.ndarray, reg: Region) -> float | None:
    """For a face between two tetrahedra whose far corners are both pinned and with exactly two of its three corners
    pinned: the squarest it can ever be by moving its free corner, degrees (None for any other face). A tetrahedron's
    centre is the mean of its corners, so the line between the two centres is (far corner 2 - far corner 1) / 4 and
    stays put; the face always holds its pinned edge, so its normal is square to that edge, and the face can be no
    squarer than 90 degrees less the angle between the edge and the centre line."""
    o, n = int(m["owner"][f]), int(m["neighbour"][f])
    if kind[o] != 2 or kind[n] != 2 or int(m["size"][f]) != 3:
        return None
    fp = m["verts"][int(m["start"][f]):int(m["start"][f]) + 3].astype(np.int64)
    far = [np.setdiff1d(reg.points_of_cells(np.array([c])), fp) for c in (o, n)]
    if any(len(a) != 1 for a in far) or bits[far[0][0]] == 0 or bits[far[1][0]] == 0:
        return None
    pinned = fp[bits[fp] != 0]
    if len(pinned) != 2:
        return None
    d = X[far[1][0]] - X[far[0][0]]
    e = X[pinned[1]] - X[pinned[0]]
    cos = abs(float(np.dot(d, e))) / max(float(np.linalg.norm(d) * np.linalg.norm(e)), 1e-300)
    return 90.0 - float(np.degrees(np.arccos(min(cos, 1.0))))


def _why_left(m: dict, reg: Region, f: int, X: np.ndarray, cc: np.ndarray, bits: np.ndarray, limit: float,
              blocked: dict | None, kind: np.ndarray) -> tuple[str, int, int, float | None]:
    """(why face f is still past the limit, free corners of its two cells, pinned corners, the lowest it reaches with
    the guards off)."""
    corners = reg.points_of_cells(reg.ring_cells(f, 1))
    free = bits == 0
    free_own = free[corners]
    n_free = int(free_own.sum())
    pinned = _pinned_words(bits[corners][~free_own]) or "none"
    if not n_free:
        ring_pts = reg.points_of_cells(reg.ring_cells(f, RINGS))
        head = f"no free point: all {len(corners)} corners of its two cells are pinned ({pinned})"
        if not np.any(free[ring_pts]):
            return head + f", and so is every corner of the cells round them ({len(ring_pts)} points)", 0, len(corners), None
        return (head + "; moving the free points of the cells round them changes neither of its cells, so it cannot "
                "lower it"), 0, len(corners), None
    best = reach_unguarded(m, reg, f, X, cc, free, limit)
    head = f"{n_free} of the {len(corners)} corners of its two cells are free (pinned: {pinned})"
    floor = tet_pair_floor(m, f, X, bits, kind, reg)
    if floor is not None and floor > limit:
        return (head + f"; the free corner is on the face itself, and the face's pinned edge runs at {90 - floor:.2f} "
                "degrees to the line between the two cell centres (fixed by the two pinned far corners), so no move "
                f"of it can bring the face under {floor:.2f} degrees (guards off: {best:.2f})"), n_free, \
            len(corners) - n_free, best
    if best is not None and best > limit:
        return (head + f"; even with every guard off the free corners bring it only to {best:.2f} degrees: the pinned "
                "corners fix it past the limit"), n_free, len(corners) - n_free, best
    return (head + (f"; with the guards off they could bring it to {best:.2f} degrees, but " if best is not None
                    else "; ") + _blocked_words(blocked)), n_free, len(corners) - n_free, best


def _beside(at: np.ndarray, P: np.ndarray) -> list[np.ndarray]:
    """`at` (rows of P) in groups of SPOT_FACES at most that lie together: halved across its longest side until small enough."""
    if len(at) <= SPOT_FACES:
        return [at]
    side = int(np.argmax(np.ptp(P[at], axis=0)))
    order, half = at[np.argsort(P[at][:, side], kind="stable")], len(at) // 2
    return [*_beside(order[:half], P), *_beside(order[half:], P)]


def _apart(m: dict, reg: Region, X: np.ndarray, todo: list[int]):
    """The faces `todo` (worst first) as waves of spots: a spot is a few faces beside each other, and the spots of one wave
    share no cell that any of them moves or reads, so they can be squared at the same time, each as if it were alone. (22
    Dec, a wing-body with 5,379 faces past 70 degrees: one after another they were not through after a quarter of an hour.)"""
    faces = np.asarray(todo, np.int64)
    size, start = m["size"][faces].astype(np.int64), m["start"][faces].astype(np.int64)
    corner = np.arange(int(size.sum())) - np.repeat(np.cumsum(size) - size, size)
    P = np.add.reduceat(X[m["verts"][np.repeat(start, size) + corner]], np.cumsum(size) - size, axis=0) / size[:, None]
    left = []
    for at in sorted((np.sort(g) for g in _beside(np.arange(len(faces)), P)), key=lambda g: int(g[0])):
        cells = reg.cells_of_faces(faces[at])
        for _ in range(RINGS):
            cells = reg.cells_of_points(reg.points_of_cells(cells))
        left.append((faces[at].tolist(), reg.cells_of_faces(reg.faces_of_cells(cells))))      # (and the cells beside, whose centres are read)
    while left:
        busy, now, later = np.zeros(int(m["n_cells"]), bool), [], []
        for spot, reach in left:
            if busy[reach].any():
                later.append((spot, reach))
            else:
                busy[reach] = True
                now.append(spot)
        yield now
        left = later


def mend_points(m: dict, limit: float, *, kind: np.ndarray | None = None,
                faces: np.ndarray | None = None, local: bool = False) -> tuple[np.ndarray, dict]:
    """The mesh's points with its internal faces past `limit` degrees squared where they can be by moving free band
    points, and the record. `m` as cfd_cell_measures.read gives it. `faces` (bool per internal face): only these are
    worked on (a local rework's area; every face still guards the moves). Raises on a mesh it cannot measure or when
    the whole-mesh check after the mend fails (mend_non_ortho turns that into the record's "why", nothing written).
    `local` (with `faces`): measured on a band of cells round those faces, wider than any search reaches, not on the
    whole mesh - the same answer (a cell away from every moved point does not change), in a fraction of the time."""
    from meshpipeline.cad.fork_map import fork_map
    from meshpipeline.engines import cfd_cell_measures as CM
    from meshpipeline.engines.bodyfit.skew_mend import SHARE_AFTER, SHARE_MIN, Patch
    X = np.array(m["points"], float, copy=True)
    kind = CM.kind_of_cells(m) if kind is None else kind
    ni = len(m["neighbour"])
    band = None
    if local and faces is not None:
        fsel = np.flatnonzero(np.asarray(faces, bool)[:ni])
        band = np.zeros(int(m["n_cells"]), bool)
        if len(fsel):
            band[grow_cells(m, np.concatenate([m["owner"][fsel], m["neighbour"][fsel]]), RINGS + 3)] = True
        vol0, cc0 = measure_cells(m, X, np.flatnonzero(band))
        fin = np.flatnonzero(band[m["owner"][:ni]] & band[m["neighbour"]])
        no = np.zeros(ni)
        no[fin] = non_ortho_faces(m, X, cc0, fin)
    else:
        vol0, cc0 = CM.volumes_and_centres(m)
        no = face_non_ortho(m, X, cc0)
    cc = cc0.copy()
    bad = np.flatnonzero((no > limit) if faces is None else (no > limit) & np.asarray(faces, bool)[:len(no)])
    rec: dict = {"faces_over_before": int(len(bad)), "max_before": round(float(no.max()) if len(no) else 0.0, 4),
                 "changed": False, "points_moved": 0}
    if not len(bad):
        rec.update(faces_over_after=0, max_after=rec["max_before"], sweeps=0, stalled=False, left=[])
        return X, rec
    bits = pin_bits(m, kind)
    free = bits == 0
    gives = can_give(m, kind, bits)
    top = gives & ((bits & PIN_PRISM) > 0)
    bits[gives] = 0               # (what holds a face is told of what was not tried)
    reg = Region(m, bad, RINGS)
    face_no = {int(f): float(no[f]) for f in bad}
    blocked_of: dict[int, dict] = {}
    sweeps, stalled, gave_up = 0, False, None
    todo = sorted(face_no, key=lambda f: (-face_no[f], f))
    # (a face already as square as its pinned corners let it be is not searched, nor one again round which nothing moved)
    held = {f for f in todo if (tet_pair_floor(m, f, X, bits, kind, reg) or 0.0) > max(limit, face_no[f] - AIM_MARGIN)}
    moved_at, tick = np.zeros(len(X), np.int64), 0
    tried_at: dict[Any, Any] = {}

    def square(spot: tuple[int, list[int]]) -> tuple:
        """The faces of one spot, one after another; every point and cell it changed, as they are now."""
        first, faces_here = spot
        tried: dict[int, int | None] = {}
        blocked_here: dict[int, dict] = {}
        pts_changed, cells_changed, moves = [np.zeros(0, np.int64)], [np.zeros(0, np.int64)], 0
        gone_to = squared = 0
        for turn, f in enumerate(faces_here, first):
            if f in tried_at and moved_at[reg.points_of_cells(reg.ring_cells(f, RINGS + 1))].max() <= tried_at[f]:
                continue
            tried[f] = turn
            gone_to += 1
            if f in held:
                continue
            now = None
            for may, ring in ((may, ring) for ring in range(1, RINGS + 1) for may in (free, free | gives)):
                pts = reg.points_of_cells(reg.ring_cells(f, ring))
                mov = pts[may[pts]]
                if not len(mov) or (may is not free and not gives[pts].any()):
                    continue
                pcells = reg.cells_of_points(mov)
                if not np.isin((m["owner"][f], m["neighbour"][f]), pcells).any():
                    # (every corner of its own two cells is held: these points move neither: a blade's root)
                    continue
                patch = Patch(m, pcells, reg.faces_of_cells(pcells), cc)
                L = X[patch.points]
                at = int(np.searchsorted(patch.faces, f))
                now = patch.measure(L)
                if float(now["non_ortho"][at]) <= limit - AIM_MARGIN:
                    break
                pf = patch.faces
                cap = np.full(len(pf), float(limit))
                inner = pf < len(no)
                cap[inner] = np.maximum(no[pf[inner]], limit)
                L2, after, kept, blocked = search(patch, L.copy(), np.searchsorted(patch.points, mov), limit=limit,
                                                  vol_floor=MIN_VOLUME_SHARE * vol0[patch.cells], no_cap=cap)
                blocked_here[f] = blocked
                if kept and after["ok"]:
                    went = patch.points[np.any(L2 != L, axis=1)]
                    moved_at[went] = turn
                    tried[f] = None
                    X[patch.points] = L2
                    cc[patch.cells] = after["cc"]
                    pts_changed.append(went)
                    cells_changed.append(patch.cells)
                    moves += kept
                    now = after
                if float(now["non_ortho"][at]) <= limit:
                    break
            if now is not None:
                squared += float(now["non_ortho"][at]) <= limit
        p, c = np.unique(np.concatenate(pts_changed)), np.unique(np.concatenate(cells_changed))
        return p, X[p], moved_at[p], c, cc[c], tried, blocked_here, (moves, gone_to, squared)

    while todo and sweeps < MAX_SWEEPS and not gave_up:
        sweeps += 1
        did = np.zeros(3, np.int64)             # (moves kept, faces gone to, faces brought under the limit)
        ahead = len(todo)
        for wave in (w for k in range(len(todo), 0, -TURN_FACES) for w in _apart(m, reg, X, todo[max(0, k - TURN_FACES):k])):
            if did[1] >= SHARE_AFTER and did[2] < SHARE_MIN * did[1]:
                gave_up = {"gone_to": int(did[1]), "squared": int(did[2]), "not_tried": ahead}
                break
            spots = [(tick + 1 + sum(len(x) for x in wave[:n]), w) for n, w in enumerate(wave)]
            tick += sum(len(w) for w in wave)
            ahead -= sum(len(w) for w in wave)
            for p, x, when, c, centre, tried, why, tally in fork_map(square, spots, what="steep places", min_items=2):
                X[p], moved_at[p], cc[c] = x, when, centre
                blocked_of.update(why)
                tried_at.update({f: at for f, at in tried.items() if at is not None})
                for f in (f for f, at in tried.items() if at is None):
                    tried_at.pop(f, None)
                did += tally
        # the faces still past the limit, measured on the mesh as it now is
        left = []
        for f in todo:
            c = reg.cells_of_faces(np.array([f]))
            patch = Patch(m, c, reg.faces_of_cells(c), cc)
            face_no[f] = float(patch.measure(X[patch.points])["non_ortho"][int(np.searchsorted(patch.faces, f))])
            if face_no[f] > limit:
                left.append(f)
        todo = sorted(left, key=lambda f: (-face_no[f], f))
        if todo and not did[0]:
            stalled = True
            break
    # the whole mesh measured again with the moved points: the guards checked everywhere before anything is written
    moved = np.any(X != m["points"], axis=1)
    if band is not None:
        vol_new, cc_new, no_new = vol0.copy(), cc0.copy(), no.copy()
        if moved.any():
            ct = _cells_touching(m, np.flatnonzero(moved))
            v_t, c_t = measure_cells(m, X, ct)
            vol_new[ct], cc_new[ct] = v_t[ct], c_t[ct]
            ft = _faces_of_cells_global(m, ct)
            ft = ft[ft < ni]
            no_new[ft] = non_ortho_faces(m, X, cc_new, ft)
    else:
        vol_new, cc_new = CM.volumes_and_centres({**m, "points": X})
        no_new = face_non_ortho(m, X, cc_new)
    over_after = np.flatnonzero(no_new > limit)
    if gave_up:
        rec["gave_up"] = gave_up
    rec.update(changed=bool(moved.any()), points_moved=int(moved.sum()), sweeps=sweeps, stalled=stalled,
               faces_over_after=int(len(over_after)), max_after=round(float(no_new.max()), 4))
    if moved.any():
        cells_t = _cells_touching(m, np.flatnonzero(moved))
        faces_t = _faces_of_cells_global(m, cells_t)
        worse = np.flatnonzero(no_new > np.maximum(no, limit) + 1e-6)
        share = vol_new[cells_t] / vol0[cells_t]
        p0 = Patch(m, cells_t, faces_t, cc0).measure(m["points"][Patch(m, cells_t, faces_t, cc0).points])
        pt = Patch(m, cells_t, faces_t, cc_new)
        p1 = pt.measure(X[pt.points])
        sk_cap = np.maximum(p0["skew"], SKEWNESS_LIMIT) + 1e-6
        p_was, p_now = (float(np.sum(_past(p["non_ortho"], p["skew"], limit) ** 2)) for p in (p0, p1))
        if (len(worse) or not p1["ok"] or np.any(share < MIN_VOLUME_SHARE - 1e-9) or np.any(p1["skew"] > sk_cap)
                or p_now > p_was * (1.0 + 1e-9)):
            raise ValueError(f"the whole-mesh check after the mend failed ({len(worse)} faces past max(their own "
                             "non-orthogonality, the limit), or a cell turned, squashed or too skewed, or the worse of "
                             "the changed faces' two figures grew): nothing written")
        far = np.linalg.norm(X - m["points"], axis=1) * 1000.0
        rec.update(moved_max_mm=round(float(far.max()), 5), layer_top_moved=int((moved & top).sum()),
                   layer_top_moved_max_mm=round(float(far[top].max(initial=0.0)), 5),
                   cells_changed=int(len(cells_t)),
                   cells_changed_kinds={KIND_NAMES[k]: int(v) for k, v in
                                        enumerate(np.bincount(kind[cells_t], minlength=5)) if v},
                   faces_changed=int(len(faces_t)),
                   skew_max_changed_before=round(float(p0["skew"].max()), 4),
                   skew_max_changed_after=round(float(p1["skew"].max()), 4),
                   volume_share_min=round(float(share.min()), 4))
    if faces is not None:
        over_after = over_after[np.asarray(faces, bool)[over_after]]

    def told(f: int) -> dict:
        o, n = int(m["owner"][f]), int(m["neighbour"][f])
        why, n_free, n_pin, best = _why_left(m, reg, f, X, cc_new, bits, limit, blocked_of.get(f), kind)
        fp = m["verts"][int(m["start"][f]):int(m["start"][f]) + int(m["size"][f])]
        return {"face": f, "centre_mm": [round(float(v) * 1000.0, 3) for v in X[fp].mean(0)],
                "kinds": [KIND_NAMES[int(kind[o])], KIND_NAMES[int(kind[n])]],
                "non_ortho_before": round(float(no[f]), 3), "non_ortho_after": round(float(no_new[f]), 3),
                "corners_free": n_free, "corners_pinned": n_pin,
                "unguarded_best": None if best is None else round(best, 3), "why": why}
    worst_left = over_after[np.argsort(-no_new[over_after], kind="stable")][:LEFT_MAX]
    rec["left"] = fork_map(told, [int(f) for f in worst_left], what="reasons for the faces left", min_items=2)
    return X, rec


# #
# the points file, written back in its own format
# #

def _is_binary_points(raw: bytes) -> bool:
    head = raw[:4096]
    if re.search(rb"format\s+binary\s*;", head) is None:
        return False
    if re.search(rb"scalar\s*=\s*32", head):
        raise ValueError("binary points with 32-bit scalars are not written by this mend")
    return True


def _list_span(raw: bytes, binary: bool) -> tuple[int, int, int]:
    """(count, where the list's items start, where its closing ')' is) of the points list after the FoamFile header."""
    fo = raw.find(b"FoamFile")
    end = raw.find(b"}", fo) + 1 if 0 <= fo < 4096 else 0
    mt = (_LIST_BINARY if binary else _LIST_ASCII).search(raw, end)
    if mt is None:
        raise ValueError("the points file has no list")
    n, s = int(mt.group(1)), mt.end()
    if binary:
        close = s + n * 24
        if raw[close:close + 1] != b")":
            raise ValueError("the binary points list is not 3 x 8-byte scalars a point")
        return n, s, close
    return n, s, raw.rfind(b")")


def points_bytes(raw: bytes, X: np.ndarray, moved: np.ndarray) -> bytes:
    """The points file `raw` with the points `moved` (bool) set to X: the FoamFile header, the count, every unmoved
    point and the trailer byte for byte as they were; ascii stays ascii (shortest exact numbers), binary stays binary."""
    binary = _is_binary_points(raw)
    n, s, close = _list_span(raw, binary)
    if n != len(X):
        raise ValueError(f"the points file lists {n} points, the mesh has {len(X)}")
    if binary:
        return raw[:s] + np.ascontiguousarray(X, dtype="<f8").tobytes() + raw[close:]
    lines = raw[s:close].split(b"\n")
    keep = [i for i, ln in enumerate(lines) if ln.strip()]
    if len(keep) != n:
        # not one point a line: the whole list written again (exact numbers)
        text = "\n".join(f"({x!r} {y!r} {z!r})" for x, y, z in X.tolist())
        return raw[:s] + b"\n" + text.encode() + b"\n" + raw[close:]
    for i in np.flatnonzero(moved):
        x, y, z = (float(v) for v in X[i])
        lines[keep[i]] = f"({x!r} {y!r} {z!r})".encode()
    return raw[:s] + b"\n".join(lines) + raw[close:]


def read_points_bytes(raw: bytes) -> np.ndarray:
    """The points of a points file's bytes (to check what is about to be put in place)."""
    binary = _is_binary_points(raw)
    n, s, close = _list_span(raw, binary)
    if binary:
        return np.frombuffer(raw[s:close], dtype="<f8").reshape(n, 3).astype(float)
    a = np.fromstring(raw[s:close].translate(bytes.maketrans(b"()", b"  ")), dtype=float, sep=" ")
    if len(a) != 3 * n:
        raise ValueError(f"the points file lists {n} points but holds {len(a) // 3}")
    return a.reshape(n, 3)


def write_points(pm: Path, X: np.ndarray, moved: np.ndarray) -> str:
    """constant/polyMesh/points rewritten with X through a temp file in the same folder, read back and checked, then
    put in place in one step (os.replace). Returns the format ('ascii' / 'binary'). Raises, the file untouched, on any
    failure."""
    p = Path(pm) / "points"
    raw = p.read_bytes()
    out = points_bytes(raw, X, moved)
    tmp = p.with_name(".points.band_mend.tmp")
    try:
        tmp.write_bytes(out)
        back = read_points_bytes(tmp.read_bytes())
        if back.shape != X.shape or not np.array_equal(back, X):
            raise ValueError("the points read back from the temp file are not the mended points")
        os.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)
    return "binary" if _is_binary_points(raw) else "ascii"


# #
# on a case
# #

def _skew_of(m: dict, cells: np.ndarray) -> float:
    """The worst skewness on the faces of these cells (bool, each cell of the mesh), read there and nowhere else."""
    from meshpipeline.engines.bodyfit.skew_mend import Patch
    at = np.flatnonzero(cells)
    if not len(at):
        return 0.0
    faces = _faces_of_cells_global(m, at)
    beside = np.concatenate([m["owner"][faces], m["neighbour"][faces[faces < len(m["neighbour"])]]])
    patch = Patch(m, at, faces, measure_cells(m, m["points"], np.unique(beside))[1])
    return round(float(patch.measure(m["points"][patch.points])["skew"].max()), 4)


def _joined_and_moved(pm: Path, m: dict, limit: float) -> tuple[dict, dict, dict | None]:
    """The mesh with its steep faces taken out, in the order that changes least: the ends of layers joined to the layer under
    them (cell_join: no point could cure those), then points moved, then the fill's own cells joined where no point helped.
    (the mesh, the record, the joins' {"cell": each cell's new number, "range": the layer cells before} or None)."""
    from meshpipeline.engines import cfd_cell_measures as CM
    from meshpipeline.engines.bodyfit import cell_join as CJ
    from meshpipeline.engines.bodyfit.hexcore_block import read_boundary
    vol, cc = CM.volumes_and_centres(m)
    no = face_non_ortho(m, m["points"], cc)
    before = {"faces_over_before": int((no > limit).sum()), "max_before": round(float(no.max()) if len(no) else 0.0, 4)}
    zones = [z for z in CJ.ZONES if (pm / z).exists() or (pm / f"{z}.gz").exists()]
    if not before["faces_over_before"] or zones:
        X, r = mend_points(m, limit)
        return {**m, "points": X}, {**r, **({"not_joined": f"{zones[0]} names the cells by number"} if zones else {})}, None
    patches = read_boundary(pm)
    rng = CJ.layer_range(pm, int(m["n_cells"]))
    layer = np.zeros(int(m["n_cells"]), bool)
    if rng:
        layer[rng[0]:rng[1]] = True
    kind = CM.kind_of_cells(m)
    m1, a = CJ.join_steep(m, patches, limit, CJ.step_cells, kind, layer)
    X, r = mend_points(m1, limit, kind=a["kind"])
    m2 = {**m1, "points": X}
    b: dict = {"joined": 0, "cell": np.arange(int(m1["n_cells"]))}
    m3 = m2
    if r["faces_over_after"] and not r.get("gave_up"):
        m3, b = CJ.join_steep(m2, m2.get("patches") or patches, limit, CJ.filler_cells, a["kind"], a["layer"])
    if not a["joined"] and not b["joined"]:
        return m2, r, None
    no3 = face_non_ortho(m3, m3["points"], CM.volumes_and_centres(m3)[1])
    over = np.flatnonzero(no3 > limit)
    r.update(before, changed=True, faces_over_after=int(len(over)), max_after=round(float(no3.max()), 4),
             joined_layer_ends=int(a["joined"]), joined_in_the_fill=int(b["joined"]), cells_before=int(m["n_cells"]),
             cells_after=int(m3["n_cells"]))
    # (the other figure of every cell changed, joined or moved, before and after)
    new = b["cell"][a["cell"]]
    changed = np.bincount(new, minlength=int(m3["n_cells"])) > 1
    changed[b["cell"][_cells_touching(m1, np.flatnonzero(np.any(X != m1["points"], axis=1)))]] = True
    r.update(skew_max_changed_before=_skew_of(m, changed[new]), skew_max_changed_after=_skew_of(m3, changed))
    if b["joined"]:
        # (the faces still there, by where they are: their numbers changed; one a join left in the place of a steeper one has no
        # try of its own to tell of)
        was, k3 = {tuple(x["centre_mm"]): x for x in r.get("left") or []}, b["kind"]
        r["left"] = []
        for f in over[np.argsort(-no3[over], kind="stable")][:LEFT_MAX].tolist():
            at = m3["points"][m3["verts"][int(m3["start"][f]):int(m3["start"][f]) + int(m3["size"][f])]].mean(0) * 1000.0
            mid = tuple(round(float(v), 3) for v in at)
            r["left"].append({**was.get(mid, {"why": "of a cell joined here: less steep than the face that was there"}), "face": f,
                              "centre_mm": list(mid), "kinds": [KIND_NAMES[int(k3[m3[s][f]])] for s in ("owner", "neighbour")],
                              "non_ortho_after": round(float(no3[f]), 3)})
    return m3, r, {"cell": b["cell"][a["cell"]], "range": rng}


def mend_non_ortho(case_dir, limit_deg: float, rec: dict | None = None) -> dict:
    """LAD-cfd-tmp95 on the case's constant/polyMesh: the internal faces past `limit_deg` degrees of
    non-orthogonality squared where they can be by moving free band points (every cell round them a tetrahedron, on no
    patch) and, where those cannot, the top of the wall layers; the points file rewritten only when a point moved. Never raises: any failure leaves the mesh as it
    was and says why. Returns the record, also written into `rec` when one is given:

    rule, limit_deg, changed, faces_over_before, faces_over_after, max_before, max_after (degrees), points_moved,
    moved_max_mm, sweeps, stalled, faces_touched, skew_max_touched_before / _after, volume_share_min, format, seconds,
    left (each face still past the limit: face, centre_mm, kinds, non_ortho_before / _after, corners_free /
    _pinned, why), why (only when the mend could not run, or ran and wrote nothing)."""
    from meshpipeline.engines import cfd_cell_measures as CM
    t0 = time.monotonic()
    out = rec if rec is not None else {}
    out.update(rule=RULE, limit_deg=float(limit_deg), changed=False, points_moved=0)
    pm = Path(case_dir) / "constant" / "polyMesh"
    try:
        if not (pm / "points").exists():
            out["why"] = ("the points file is compressed (points.gz): not mended" if (pm / "points.gz").exists()
                          else "the case has no constant/polyMesh/points")
            return out
        m = CM.read(case_dir)
        if m is None:
            out["why"] = "the mesh could not be read"
            return out
        M, r, J = _joined_and_moved(pm, m, float(limit_deg))
        out.update(r)
        if J is not None:
            from meshpipeline.engines.bodyfit import cell_join as CJ
            CJ.write(pm, M, J["cell"], J["range"])
            out["format"] = "ascii"
        elif r.get("changed"):
            out["format"] = write_points(pm, M["points"], np.any(M["points"] != m["points"], axis=1))
        elif r.get("faces_over_before"):
            out["why"] = "no two cells could be joined and no free band point moved within the guards: nothing written"
    except Exception as exc:  # noqa: BLE001 - local fix, never fatal: the mesh stays exactly as it was
        logger.warning("band mend: not applied", exc_info=True)
        out.update(changed=False, points_moved=0, why=f"{type(exc).__name__}: {str(exc)[:300]}")
        out.pop("format", None)
        if "faces_over_before" in out:
            out.update(faces_over_after=out["faces_over_before"], max_after=out.get("max_before"))
    finally:
        out["seconds"] = round(time.monotonic() - t0, 2)
    return out


def words(rec: dict | None) -> str:
    """The mend's plain sentence (empty when nothing changed)."""
    if not rec or not rec.get("changed"):
        return ""
    lim = float(rec.get("limit_deg") or 0)
    b, a = int(rec.get("faces_over_before") or 0), int(rec.get("faces_over_after") or 0)
    ends, fill, moved = (int(rec.get(k) or 0) for k in ("joined_layer_ends", "joined_in_the_fill", "points_moved"))
    how = [w for w in (f"joining {ends} cells where a layer ends to the layer under them" if ends else "",
                       f"moving {moved} band points a little" if moved else "",
                       f"joining {fill} pairs of cells of the fill" if fill else "") if w]
    s = (f"{b - a} of the {b} cell faces past {lim:g} degrees of non-orthogonality between the layers and the cubes were "
         f"cured by {' and '.join(how)} (worst "
         f"{float(rec.get('max_before') or 0):.1f} -> {float(rec.get('max_after') or 0):.1f} degrees); "
         + (f"the top of the wall layers gave way there by up to {float(rec['layer_top_moved_max_mm']):.2g} mm; the wall, "
            "the layers under it and the cubes did not move." if rec.get("layer_top_moved") else
            "the layers, the cubes and the walls did not move."))
    was, now = (rec.get(f"skew_max_changed_{k}") for k in ("before", "after"))
    if was is not None and now is not None:
        s += f" The worst skewness of the cells it changed: {float(was):.2f} before, {float(now):.2f} after (the line is {SKEWNESS_LIMIT:g})."
    if a:
        s += f" {a} stay past it: the points there are held by the join or the wall, or every move breaks a guard."
        g = rec.get("gave_up")
        if g:
            s += (f" {g['not_tried']} of them were not tried: of the {g['gone_to']} gone to first, the least steep, moving "
                  f"points cured only {g['squared']}, so it is the layers or the wall cells there that have to change.")
    return s


__all__ = ["RULE", "mend_non_ortho", "mend_points", "words"]
