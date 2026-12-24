# Responsibility: A flow mesh cut through by a plane, as a picture the AI reads (Areen, 16 Dec: the AI must see the layers and the grading of its own flow mesh, not only numbers): the cells cut by the plane drawn straight on, coloured by their size with the picture's own scale strip, the layer cells' top drawn as a line, cells past the non-orthogonality limit outlined in magenta and the worst one in the view in orange, and the CAD's own line on the plane in red.
# Boundaries: reads the OpenFOAM polyMesh the hex core wrote (any cell kinds, polyhedra included) with the product's own
#             reader; draws with the engineer's numpy renderer (no display, no GPU). A cut that shows nothing is said.
# Collaborates with: engineer/pictures.py (renderer, size colours, scale strip), render/face_quality.py (polyMesh reader
#             and geometry), engineer/session.py (look_picture's section and look_views' cuts on a hex core build).
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.contracts.quality_limits import NON_ORTHO_LIMIT
from meshpipeline.engineer import pictures as PIC

# (the limit a cell is outlined past when the user set none: the product's own, contracts/quality_limits)
logger = logging.getLogger(__name__)

LAYER_TOP = np.array([20, 30, 120], np.uint8)
#: the lines between two dark cells, and how bright a cell's colour is to be dark (0 to 255): the grey of the other lines is
#: exactly as bright as the blue of the finest cells, so the rows of the layers could not be told apart in the picture
LINE_ON_DARK, DARK = np.array([205, 215, 235], np.uint8), 125.0
CAD_LINE = np.array([224, 20, 30], np.uint8)
#: the edge of a redone area (local rework), and the case file saying which rework made each cell
AREA_EDGE = np.array([15, 15, 15], np.uint8)
MADE_FILE = "rework_cells.npy"
AXES = {"x": 0, "y": 1, "z": 2}


@dataclass
class Volume:
    """A flow mesh as the cut reads it: points (mm), faces (flat vertex list with offsets), owner / neighbour, and
    per cell its size (engines/cell_size, mm), whether it is a layer cell (engines/layer_walls.cells, the cells the count of
    the layers is made of; None where it cannot name them, `unmarked` says why) and its worst non-orthogonality (deg)."""
    P: np.ndarray
    flat: np.ndarray
    off: np.ndarray
    owner: np.ndarray
    neighbour: np.ndarray
    size: np.ndarray
    layer: np.ndarray | None
    cell_no: np.ndarray
    face_no: np.ndarray
    unmarked: str = ""
    row: np.ndarray | None = None        # each layer cell's row, from 1 on the wall; 0 for every other cell
    high: np.ndarray | None = None       # and its height (mm)

    @property
    def cells(self) -> int:
        return len(self.size)


def read(polymesh_dir: Path | str, to_mm: float = 1e3) -> Volume:
    """A flow mesh's polyMesh (written in metres) read for cutting."""
    from meshpipeline.engines import layer_walls
    from meshpipeline.engines.cell_size import of_cells
    from meshpipeline.engines.cfd_cell_measures import kind_of_cells
    from meshpipeline.render import face_quality as FQ

    m = FQ.read_polymesh(Path(polymesh_dir))
    fC, fA = FQ._face_geometry(m.points, m.face_flat, m.face_off)
    nc = int(max(m.owner.max(), m.neighbour.max() if len(m.neighbour) else 0)) + 1
    cC, _nfc, cV = FQ._cell_geometry(fC, fA, m.owner, m.neighbour, nc)
    no = FQ._non_orthogonality(cC, fA, m.owner, m.neighbour)
    ni = len(m.neighbour)
    cell_no = np.zeros(nc)
    np.maximum.at(cell_no, m.owner[:ni], no)
    np.maximum.at(cell_no, m.neighbour, no)
    cells = {"points": np.asarray(m.points, float), "verts": m.face_flat, "start": np.asarray(m.face_off)[:-1], "size": np.diff(m.face_off),
             "owner": m.owner, "neighbour": m.neighbour, "n_cells": nc}
    try:
        layer, unmarked = layer_walls.cells(Path(polymesh_dir), m.read or cells)
    except Exception as exc:     # noqa: BLE001 - a picture without its layers marked, and said so, is still the picture
        logger.warning("cut: the layer cells could not be named", exc_info=True)
        layer, unmarked = None, f"the count of the layers could not be made ({type(exc).__name__})"
    row, high = _rows(m, layer, layer_walls.wall_faces(Path(polymesh_dir)), np.linalg.norm(fA, axis=1), np.abs(cV))         if layer is not None else (None, None)
    return Volume(P=np.asarray(m.points, float) * to_mm, flat=np.asarray(m.face_flat, np.int64),
                  off=np.asarray(m.face_off, np.int64), owner=np.asarray(m.owner, np.int64),
                  neighbour=np.asarray(m.neighbour, np.int64), size=of_cells(cells, cV, kind_of_cells(cells)) * to_mm, layer=layer,
                  cell_no=cell_no, face_no=no, unmarked=unmarked, row=row,
                  high=None if high is None else high * to_mm)


def _rows(m, layer: np.ndarray, f: np.ndarray, area: np.ndarray, volume: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Each layer cell's row, counted from the wall faces `f` out through the layer cells, and its height: its volume over the
    face it was entered by."""
    row, high = np.zeros(len(layer), np.int32), np.zeros(len(layer))
    ni = len(m.neighbour)
    a, b = np.asarray(m.owner)[:ni], np.asarray(m.neighbour)
    inside = np.flatnonzero(layer[a] & layer[b])
    a, b = a[inside], b[inside]
    f = f[layer[m.owner[f]]]
    cell = m.owner[f]
    k = 0
    while len(f):
        k += 1
        row[cell] = k
        high[cell] = volume[cell] / np.maximum(area[f], 1e-300)
        up, down = (row[a] == k) & (row[b] == 0), (row[b] == k) & (row[a] == 0)
        f, cell = np.concatenate([inside[up], inside[down]]), np.concatenate([b[up], a[down]])
    return row, high


def _layers_told(vol: Volume, cells: np.ndarray) -> str:
    """The layers among the `cells` a cut goes through, in words: how many rows, each row's height. A layer's size here is its
    width along the wall: without its height, three thin rows read as cells of one size right down to the wall."""
    if vol.layer is None:
        return f"not marked: {vol.unmarked}"
    if not vol.layer[cells].any():
        return "no layer cell in this window"
    if vol.row is None or vol.high is None or not (rows := np.unique(vol.row[cells][vol.row[cells] > 0]).tolist()):
        return ""
    high = [f"{np.median(vol.high[cells][vol.row[cells] == k]):.3g}" for k in rows]
    said = ", ".join(high) if len(high) <= 8 else f"{', '.join(high[:3])} ... {', '.join(high[-2:])}"
    return (f"{len(rows)} row{'s' if len(rows) > 1 else ''} of layer cells on the wall in this cut, {said} mm high from the wall "
            "out (each row's middle one); the sizes and the colours are the cells' widths along the wall, not these heights")


def _segments(vol: Volume, k: int, at: float, lo2: np.ndarray, hi2: np.ndarray, oth: list[int]):
    """Every face the plane cuts inside the window, as one segment (its two crossing points) with its face id."""
    d = vol.P[:, k] - at
    s = d >= 0
    cnt = np.diff(vol.off)
    pos = np.add.reduceat(s[vol.flat].astype(np.int64), vol.off[:-1])
    cut = (pos > 0) & (pos < cnt)
    # in the window: a face with a corner inside it (on the other two axes)
    Q = vol.P[vol.flat][:, oth]
    inwin = np.all((Q >= lo2) & (Q <= hi2), axis=1).astype(np.int64)
    cut &= np.add.reduceat(inwin, vol.off[:-1]) > 0
    f = np.nonzero(cut)[0]
    if not len(f):
        return np.zeros((0, 2, 3)), f
    # each cut face's edges (vertex i to i+1, wrapping) where the sign changes
    n = cnt[f]
    start = vol.off[f]
    rep = np.repeat(np.arange(len(f)), n)
    i = np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n)
    a = vol.flat[start[rep] + i]
    b = vol.flat[start[rep] + (i + 1) % n[rep]]
    ch = s[a] != s[b]
    a, b, rep = a[ch], b[ch], rep[ch]
    t = d[a] / (d[a] - d[b])
    X = vol.P[a] + (vol.P[b] - vol.P[a]) * t[:, None]
    # two crossings per face (a convex face); a face crossed more often keeps its first two
    first = np.r_[True, rep[1:] != rep[:-1]]
    idx0 = np.nonzero(first)[0]
    cnt2 = np.bincount(rep, minlength=len(f))
    ok = cnt2 >= 2
    seg = np.stack([X[idx0[ok]], X[idx0[ok] + 1]], axis=1)
    return seg, f[ok]


def _clip(P0: np.ndarray, P1: np.ndarray, oth: list[int], lo2: np.ndarray, hi2: np.ndarray):
    """Segments cut to the window (on the other two axes); the ones wholly outside dropped. The renderer pins a pixel
    off the picture to its border, so a segment running out of the frame would smear along the edge."""
    if not len(P0):
        return P0, P1
    a, b = P0[:, oth], P1[:, oth]
    d = b - a
    t0, t1 = np.zeros(len(a)), np.ones(len(a))
    for j in range(2):
        for bound, sign in ((lo2[j], -1.0), (hi2[j], 1.0)):
            p = sign * d[:, j]
            q = sign * (bound - a[:, j])
            par = np.abs(p) < 1e-15
            out = par & (q < 0)
            t0[out], t1[out] = 1.0, 0.0
            r = np.where(par, 0.0, q / np.where(par, 1.0, p))
            enter = ~par & (p < 0)
            leave = ~par & (p > 0)
            t0 = np.where(enter, np.maximum(t0, r), t0)
            t1 = np.where(leave, np.minimum(t1, r), t1)
    keep = t0 <= t1
    D = P1 - P0
    return (P0 + D * t0[:, None])[keep], (P0 + D * t1[:, None])[keep]


def cut_image(scene, vol: Volume, *, axis: str = "x", at_mm: float | None = None,
              centre_mm: list[float] | None = None, radius_mm: float | None = None,
              limit_deg: float | None = None, cad: tuple[np.ndarray, np.ndarray] | None = None,
              redone: np.ndarray | None = None,
              width: int = 960, height: int = 720) -> tuple[np.ndarray, dict[str, Any]]:
    """The cut as an image and what it shows. `centre_mm` (a point; the part's middle unless set) and `radius_mm`
    (half the window's width; the part's size unless set) frame it; the plane passes through `at_mm` on `axis`, else
    through the centre. `cad`: a fine tessellation of the part (nodes mm, triangles) for its red line; without one the
    scene's light tessellation is used and the picture says so."""
    k = AXES.get(str(axis).lower(), 0)
    oth = [i for i in range(3) if i != k]
    box = np.asarray(scene.box, float)
    mid = (box[:3] + box[3:]) / 2
    c = np.asarray(centre_mm, float) if centre_mm is not None else mid
    at = float(at_mm) if at_mm is not None else float(c[k])
    r = float(radius_mm) if radius_mm else float(scene.diag) * 0.6
    asp = height / width
    lo2 = np.array([c[oth[0]] - r, c[oth[1]] - r * asp])
    hi2 = np.array([c[oth[0]] + r, c[oth[1]] + r * asp])
    limit = float(limit_deg) if limit_deg else NON_ORTHO_LIMIT
    seg, f = _segments(vol, k, at, lo2, hi2, oth)
    info: dict[str, Any] = {"cut": {"axis": "xyz"[k], "at_mm": round(at, 4),
                                    "window_mm": {"xyz"[oth[0]]: [round(lo2[0], 4), round(hi2[0], 4)],
                                                  "xyz"[oth[1]]: [round(lo2[1], 4), round(hi2[1], 4)]}}}
    img = np.tile(PIC.BG, (height, width, 1))
    if not len(f):
        return img, {**info, "note": "the plane cuts no cell inside this window"}
    ni = len(vol.neighbour)
    # each segment belongs to the face's owner and (inside) its neighbour
    inner = f < ni
    cells = np.concatenate([vol.owner[f], vol.neighbour[f[inner]]])
    segs = np.concatenate([seg, seg[inner]])
    # a cell's section: its crossing points in angle order round their middle, fanned into triangles
    pts = segs.reshape(-1, 3)
    pc = np.repeat(cells, 2)
    u, inv = np.unique(pc, return_inverse=True)
    ctr = np.stack([np.bincount(inv, weights=pts[:, j]) for j in range(3)], axis=1) / np.bincount(inv)[:, None]
    rel = pts - ctr[inv]
    ang = np.arctan2(rel[:, oth[1]], rel[:, oth[0]])
    o = np.lexsort((ang, inv))
    inv_o, pts_o = inv[o], pts[o]
    nxt = np.arange(len(o)) + 1
    last = np.r_[inv_o[1:] != inv_o[:-1], True]
    head = np.r_[0, np.nonzero(last)[0][:-1] + 1]
    nxt[last] = head[np.cumsum(np.r_[0, last[:-1].astype(int)])][last]
    X = np.concatenate([pts_o, ctr])
    T = np.stack([np.arange(len(o)), nxt, len(o) + inv_o], axis=1)
    size = vol.size[u]
    lo, hi = float(size.min()), float(max(size.max(), size.min() * 1.01))
    col = PIC._size_colour(size[inv_o], lo, hi)
    # straight on, the first of the other two axes to the right and the second up (x right z up across Y ...)
    right, up = np.zeros(3), np.zeros(3)
    right[oth[0]], up[oth[1]] = 1.0, 1.0
    forward = np.cross(right, up)
    target = c.copy()
    target[k] = at
    basis = {"eye": target - forward * float(scene.diag) * 2, "target": target, "forward": forward,
             "right": right, "up": up, "diag": float(scene.diag),
             "source": f"straight on to the cut across {'xyz'[k].upper()} at {at:.4g} mm, "
                       f"{'xyz'[oth[0]]} to the right, {'xyz'[oth[1]]} up"}
    corners = np.array([[0.0, 0.0, 0.0]] * 4)
    for j, (p, q) in enumerate([(lo2[0], lo2[1]), (hi2[0], lo2[1]), (lo2[0], hi2[1]), (hi2[0], hi2[1])]):
        corners[j, oth[0]], corners[j, oth[1]], corners[j, k] = p, q, at
    cv = PIC.Canvas(basis, corners, width, height)
    cv.scale /= 0.88                                     # the window fills the picture
    cv.triangles(X, T, col, np.full(len(T), -1, dtype=np.int64))
    tol = float(scene.diag) * 10

    def draw(S: np.ndarray, colour, w: int) -> None:
        a_, b_ = _clip(S[:, 0], S[:, 1], oth, lo2, hi2)
        cv.lines(a_, b_, colour, w, tol)

    bright = np.zeros(vol.cells)
    bright[u] = PIC._size_colour(size, lo, hi) @ np.array([0.299, 0.587, 0.114])
    dark = np.maximum(bright[vol.owner[f]], np.where(inner, bright[vol.neighbour[np.minimum(f, ni - 1)]], 0.0)) < DARK
    draw(seg[~dark], PIC.LINE, 1)
    draw(seg[dark], LINE_ON_DARK, 1)
    # the layer top: a face between a layer cell and a cell that is not one
    lay = vol.layer
    if lay is not None:
        top = inner & (lay[vol.owner[f]] != lay[np.where(inner, vol.neighbour[np.minimum(f, ni - 1)], 0)])
        if top.any():
            draw(seg[top], LAYER_TOP, 3)
    # a redone area's edge (black): a face between a new cell of that rework and a cell that is not one
    edge_cut = 0
    if redone is not None and len(redone) == vol.cells:
        nb = np.where(inner, vol.neighbour[np.minimum(f, ni - 1)], 0)
        edge = inner & (redone[vol.owner[f]] != redone[nb])
        edge_cut = int(edge.sum())
        if edge.any():
            draw(seg[edge], AREA_EDGE, 3)
    # the CAD's own line on the plane
    fine = cad is not None
    X_cad, T_cad = cad if cad is not None else (np.asarray(scene.X, float), np.asarray(scene.T, np.int64))
    line = _cad_line(X_cad, T_cad, k, at)
    if len(line):
        draw(line, CAD_LINE, 2)
    # cells past the limit (magenta) and the worst in the view (orange)
    past = u[vol.cell_no[u] > limit]
    worst = int(u[np.argmax(vol.cell_no[u])])
    outline: list[dict[str, Any]] = []
    for cell, colour, w in [(int(x), PIC.ELEMENT_OUTLINE[0], 3) for x in past[:200]] + \
            [(worst, PIC.ELEMENT_OUTLINE[1], 3)]:
        m_ = cells == cell
        draw(segs[m_], colour, w)
    outline.append({"worst_in_view_deg": round(float(vol.cell_no[worst]), 2),
                    "at_mm": [round(float(v), 3) for v in ctr[np.searchsorted(u, worst)]],
                    "size_mm": round(float(vol.size[worst]), 4), **({} if lay is None else {"layer_cell": bool(lay[worst])})})
    img = cv.img
    PIC.scale_strip(img, lo, hi)
    info.update(view=basis["source"], cells_cut=int(len(u)),
                **({} if lay is None else {"layer_cells_cut": int(lay[u].sum())}), layers=_layers_told(vol, u),
                size_mm={"min": round(lo, 4), "max": round(hi, 4)},
                colour_scale=f"deep blue = {lo:.3g} mm cells, yellow = {hi:.3g} mm (log scale, each cell's own spacing)",
                past_limit={"limit_deg": limit, "cells": int(len(past))}, outlined=outline,
                how=("cells cut by the plane, straight on; "
                     + ("" if lay is None else "dark blue line = the top of the layer cells; ")
                     + "red = the CAD's line; magenta = a cell past the non-orthogonality limit; orange = the worst cell in view"
                     + ("; black = the edge of the redone area (its new cells on one side, kept cells on the other)"
                        if redone is not None else "")))
    if redone is not None:
        info["redone_cells_cut"] = int(redone[u].sum())
        info["area_edge_faces_cut"] = edge_cut
    if not fine:
        info["cad_line"] = ("from the light view tessellation (it can sit a little off a curved or thin wall); the "
                            "fine one could not be made")
    return img, info


def _cad_line(X: np.ndarray, T: np.ndarray, k: int, at: float) -> np.ndarray:
    """The part's own surface (a tessellation: nodes mm, triangles) cut by the plane: segments (n, 2, 3) in mm."""
    d = X[:, k] - at
    s = d[T] >= 0
    n = s.sum(axis=1)
    hit = (n == 1) | (n == 2)
    T, s = T[hit], s[hit]
    pts, chs = [], []
    for i, j in ((0, 1), (1, 2), (2, 0)):
        ch = s[:, i] != s[:, j]
        a, b = T[:, i], T[:, j]
        t = np.where(ch, d[a] / np.where(ch, d[a] - d[b], 1.0), 0.0)
        pts.append(X[a] + (X[b] - X[a]) * t[:, None])
        chs.append(ch)
    pts, chs = np.stack(pts), np.stack(chs)           # (3 edges, n, 3), (3, n)
    two = chs.sum(axis=0) >= 2
    if not two.any():
        return np.zeros((0, 2, 3))
    idx = np.argsort(~chs[:, two], axis=0, kind="stable")[:2]     # the first two crossed edges of each triangle
    rows = np.nonzero(two)[0]
    return np.stack([pts[idx[0], rows], pts[idx[1], rows]], axis=1)


class Cutter:
    """One build's cuts: its polyMesh read once, the part's fine tessellation made once per run (in a child process,
    kept beside the scene as cad_fine.npz), the non-orthogonality limit the user set (else checkMesh's 70)."""

    def __init__(self, scene, polymesh_dir: Path | str, limit_deg: float | None = None):
        self.scene = scene
        self.polymesh = Path(polymesh_dir)
        self.limit = limit_deg
        self._vol: Volume | None = None

    def volume(self) -> Volume:
        if self._vol is None:
            self._vol = read(self.polymesh)
        return self._vol

    def fine_cad(self) -> tuple[np.ndarray, np.ndarray] | None:
        from meshpipeline.engineer.cad_gap import fine_cad
        return fine_cad(self.scene.path)

    def __call__(self, params: dict[str, Any], *, width: int = 960, height: int = 720):
        try:
            cad = self.fine_cad()
        except Exception:     # noqa: BLE001 - the light tessellation stands in, and the picture says so
            cad = None
        kw: dict[str, Any] = {k: params.get(k) for k in ("axis", "at_mm", "centre_mm", "radius_mm") if params.get(k) is not None}
        redone = None
        if params.get("rework_index"):
            # the cells this rework made (the case's record of which rework made each cell)
            try:
                made = np.load(self.polymesh.parent.parent / MADE_FILE)
                redone = made == int(params["rework_index"])
            except (OSError, ValueError):
                redone = None
        return cut_image(self.scene, self.volume(), limit_deg=self.limit, cad=cad, redone=redone, width=width,
                         height=height, **kw)

