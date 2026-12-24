# Responsibility: Count, on any OpenFOAM polyMesh, how many near-wall prism layers each wall face actually got - an engine-neutral measure for meshers that do not report it themselves.
# Boundaries: reads an ASCII polyMesh (points, faces, owner, neighbour, boundary); it meshes nothing. Above CENSUS_MAX_CELLS, or on a binary mesh, it measures nothing and says why.
# Collaborates with: engines/layer_walls (every mesher's record of this count, which the report, the checks, Opus and the page read), engines/layer_stacks (the cells that were layers before a finished mesh was changed).
"""HOW MANY LAYERS DID EACH WALL FACE GET?

A layer is a cell of the stack that grew from a wall face, and it is told by how the cells hang together, not by how flat
they are. This walks from every wall face into the mesh, from each cell to the one across it. A layer cell

  - has a face across from the one it was entered by, of as many corners, sharing none with it (_opposite). The cell where a
    stack ends, as tall as the stack at one corner and nothing at the next, has none: a bracket's 595 such faces (2.4% of
    its wall) once read 2 to 9 of 12 layers and "100% of the wall has a layer"; its builder had written 0;
  - GOES ON FROM THE CELL BELOW (_goes_on): the step across it points the same way and is longer by the column's own growth.
    Every mesher cuts a stack out of one straight line off each wall corner, so this holds however the column leans and
    however wide or narrow the wall face is; a cell of the fill has whatever step it has.

Three cells in a row that do this, the first flat against the wall, are a stack by themselves. Two are one, and so is a column
on a wall face too narrow for a flat cell, when it grows as the stacks of that wall do (_wall_of); one cell alone is a layer
when it is flat against a wall that has layers. A mesher that records its own layer cells
(extruded_layer_cells), or makes them as triangular prisms, which no fill does, is taken at its word for each cell that has a
face across. cfMesh cuts one wall cell into its layers, and the last is what is left of it (_cut_into). On a finished mesh that
was changed at a place, a cell that was a layer of its wall face before and stands on the same corners, moved or not, is one
still (engines/layer_stacks), and its height is read where it stands now. Until 22 Dec every cell had to be flat: a Snappy pipe whose five layers stand on every wall face read five on
4,696 of 10,080 faces (the fifth is 0.50 to 0.67 of the face's width) and six on 2,000.

It is reported the way snappy reports layers: the share of the requested layer cells that exist
(coverage_pct), per wall patch, plus area shares, the mean count, how the counts are spread, and the
first-layer height and stack thickness. The REQUESTED count is the user's (the request's "5 prism
layers", requested_layers_for) - not only what the mesher was told: the e2e meshes asked cfMesh for
2 where the request said 5, and "2.0 of 2 layers, 100%" hid "2 of 5".

On the HOME-TURF lab (2026-10-05) it read cfMesh's internal meshes at 99.9% of the wall area with a
layer and 98-99.6% with both requested layers. Until 2026-10-17 it refused every mesh over 4M cells
(the 5.5M-cell Circle of Willis among them), so the biggest meshes shipped with no layer figure at
all; now the only bound is the memory the walk may hold (CENSUS_BYTES_PER_CELL).
"""
from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any

import numpy as np

#: a layer cell's height against the square root of its wall face's area
FLAT_RATIO = 0.6
#: |cos| between the far face and the wall face for the cell to be a layer
PARALLEL_COS = 0.8
#: a layer cell is at most this many times as tall as the layer cell below it: prism stacks grow
#: by their expansion ratio (1.1-1.5); the jump to the background cell is far larger
GROWTH_MAX = 2.0
#: how far the step across a cell may be off the one its column asks for (_goes_on), and two cells' growth off their wall's, as
#: a share of it. Measured 22 Dec, 1st to 99th percentile of the wall faces, each row over the one below: three Snappy meshes
#: 1.10 to 1.10 and 1.25 to 1.25, three cfMesh ones 1.09 to 1.11 and 1.19 to 1.21; the first cell of the fill over the last
#: layer 0.18 to 2.7, and 3.7 to 33
GROWTH_TOL = 0.03
#: this many cells in a row, each going on from the one below, are a stack whatever else is on the wall
PROVEN_ROWS = 3
#: a wall's stacks share one growth when at least SHARED of them, by area, are within SAME_GROWTH of it. In a plain fill some
#: growth is the commonest too, but spread: a cfMesh wall asked for no layers had 1.05 to 1.16 (1st to 99th percentile), and
#: 6% of it read "3 layers"; where stacks stand they have 1.186 to 1.190
SHARED, SAME_GROWTH = 0.8, 0.01
#: a wall where no such growth can be read on columns that start flat has layers only when this share of it, by area, looks so
MOST = 0.5
#: the faces of a wall its growth is read on
GROWTH_FACES = 20_000
#: WHICH MESHES ARE WALKED is the memory's to say (CENSUS_BYTES_PER_CELL against CENSUS_MEMORY_SHARE of this process's
#: memory), and a walk the machine cannot hold is said: about 10 GB at 20 M cells, inside the 32 GB mesh job's share
#: (12.8 GB) and a big machine's, not the 16 GB worker's (6.4 GB: there a 20 M mesh reads "not walked", RUN-17)
#: RUN-17: the census's working set per cell, read lean and walked a block at a time (1.93 GB at its peak on a
#: 4.36 M-cell cfMesh mesh, a read and one walk - 4.88 GB before; with margin)
CENSUS_BYTES_PER_CELL = 500
#: ...and the share of this process's memory it may hold (the 16 GB worker: about 12.8 M cells, past the 8 M limit)
CENSUS_MEMORY_SHARE = 0.4
#: the deepest stack walked, whatever was asked
MAX_STACK = 30
#: CFDREQ-14: a wall face has the layer asked when its first cell is at most this many times the first layer the
#: mesher was given (the same 1.5 the resolved-wall target reads the first cell by)
PLAN_FIRST_TOL = 1.5
#: CFDREQ-48 amended: a first cell within this band of the height ASKED is at the ask (the wall share the
#: first-layer and y+ rows judge a stack sized on each face by)
ASK_BAND = (0.7, 1.3)
#: CFDREQ-52: a wall face narrower than this share of the plain wall cell is a thin part's (or a curve's, an edge's)
FINER_THAN = 0.7
#: ...and a cell holds a first layer at most this share of its width (snappyHexMesh's cap, cfd_requirements
#: FIRST_CAP_REL): a face whose share is under the ask cannot hold the layer asked
LAYER_FIT_SHARE = 0.6


def _boundary(path: Path) -> dict[str, tuple[int, int]]:
    from meshpipeline.engines.polymesh_surface import read_boundary_patches
    return {p["name"]: (p["start_face"], p["n_faces"]) for p in read_boundary_patches(path.parent)}


class _Geometry:
    """Face centres and area vectors, worked out only for the faces asked about."""

    def __init__(self, P: np.ndarray, offs: np.ndarray, dat: np.ndarray) -> None:
        self.P, self.offs, self.dat = P, offs, dat

    def of(self, ids) -> tuple[np.ndarray, np.ndarray]:
        ids = np.asarray(ids, dtype=np.int64)
        fc = np.zeros((len(ids), 3))
        fa = np.zeros((len(ids), 3))
        sizes = self.offs[ids + 1] - self.offs[ids]
        for s in np.unique(sizes):
            rows = np.flatnonzero(sizes == s)
            pts = self.P[self.dat[self.offs[ids[rows]][:, None] + np.arange(s)[None, :]]]
            fc[rows] = pts.mean(axis=1)
            a = np.zeros((len(rows), 3))
            for k in range(1, int(s) - 1):
                a += 0.5 * np.cross(pts[:, k] - pts[:, 0], pts[:, k + 1] - pts[:, 0])
            fa[rows] = a
        return fc, fa


def _median(values: np.ndarray, weights: np.ndarray) -> float | None:
    if not len(values):
        return None
    order = np.argsort(values)
    c = np.cumsum(weights[order])
    return float(values[order][int(np.searchsorted(c, 0.5 * c[-1]))])


def _quantile(values: np.ndarray, weights: np.ndarray, q: float) -> float | None:
    if not len(values):
        return None
    order = np.argsort(values)
    c = np.cumsum(weights[order])
    return float(values[order][min(len(values) - 1, int(np.searchsorted(c, q * c[-1])))])


def _steps(values: np.ndarray, weights: np.ndarray, k: int) -> list:
    """The weighted quantiles of `values` at 0, 1/k, ..., 1 (k + 1 values), one sort; [] when empty."""
    if not len(values):
        return []
    order = np.argsort(values)
    c = np.cumsum(weights[order])
    at = np.minimum(len(values) - 1, np.searchsorted(c, np.linspace(0.0, 1.0, k + 1) * c[-1]))
    return [float(x) for x in values[order][at]]


#: RUN-17: cells stepped through at a time, and what a step holds for each (~130 MB a block), so the blocks taken side by
#: side fit the census's share of the memory
WALK_BLOCK, WALK_BYTES = 1 << 16, 2000


def _far_face(owner, cstart, cf_face, geo, cells, centres, n0, entered=None):
    """One step out from the wall: for each cell (entered through the face centred at `centres`, the wall's outward
    normal `n0`), its face farthest in from that face - (face, height, how parallel it is to the wall, its centre).
    With `entered` (the face ids walked in through), a layer cell's OPPOSITE face - across from the face entered, no corner
    shared (a prism's other triangle, a hexahedron's far quad) - is taken instead.
    RUN-17: WALK_BLOCK cells at a time (one step over 651 k wall faces held 2.2 GB of temporaries)."""
    return _step(owner, cstart, cf_face, geo, cells, centres, n0, entered)[:4]


def _step(owner, cstart, cf_face, geo, cells, centres, n0, entered=None):
    """_far_face, and whether each cell is one a stack is made of: a face across from the one entered (_opposite)."""
    if len(cells) <= WALK_BLOCK:
        return _far_face_block(owner, cstart, cf_face, geo, cells, centres, n0, entered)
    from meshpipeline.engines.cfd_cell_measures import _limit_bytes
    from meshpipeline.engines.in_order import in_order
    parts = list(in_order(
        lambda i: _far_face_block(owner, cstart, cf_face, geo, cells[i:i + WALK_BLOCK], centres[i:i + WALK_BLOCK],
                                  n0[i:i + WALK_BLOCK], None if entered is None else entered[i:i + WALK_BLOCK]),
        range(0, len(cells), WALK_BLOCK), piece_bytes=WALK_BYTES * WALK_BLOCK,
        room_bytes=CENSUS_MEMORY_SHARE * _limit_bytes()))
    return tuple(np.concatenate([p[k] for p in parts]) for k in range(5))


#: THE STACK WALKED THROUGH ITS OWN CELLS (16 Dec): the step out of a cell goes through the face across from the one it came
#: in by (_opposite), not the one whose centre stands farthest from it. On a tall prism leaning off its face the farthest
#: centre can be a side face, and the walk left the stack there: the wing's 36 trailing-edge corner faces read 5-7 of 8
#: layers on v2412 with all 8 prisms standing on each (16 Dec, lab). 22 Dec: for a cell of any number of faces - where the
#: column beside it has more layers its sides are cut, 7 or 8 faces, and 1,952 faces of a wing-body with all four layers
#: read 0 to 3
#: ...and a triangular prism left through its other triangle is a layer cell however tall against its wall face's width
#: and however its top leans (FLAT_RATIO and PARALLEL_COS are for cells of the fill): the missile's nose cone, v2412
#: 16 Dec - 2,958 faces 0.45-0.64 mm wide under a 1.6 mm stack read 1-4 of 5 layers with all 5 prisms on each; 7 more
#: at the cone-body kink stopped on a leaning top


def _apart(geo, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Per row, whether the faces `a` and `b` share no corner."""
    na, nb = geo.offs[a + 1] - geo.offs[a], geo.offs[b + 1] - geo.offs[b]
    out = np.ones(len(a), bool)
    for i in range(int(na.max()) if len(a) else 0):
        on = np.flatnonzero(na > i)
        pi = geo.dat[geo.offs[a[on]] + i]
        for j in range(int(nb[on].max())):
            both = nb[on] > j
            out[on[both]] &= pi[both] != geo.dat[geo.offs[b[on[both]]] + j]
    return out


def _opposite(geo, faces: np.ndarray, valid: np.ndarray, entered: np.ndarray,
              normals: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Per row, the slot of the face across from `entered` and whether the cell is one a stack is made of. Across: of the
    valid faces sharing no corner with it, the one with as many corners that looks back at it more than it looks the way of
    any side of the cell (a piece of a cut side looks the way its side does; a triangle is never one), the straightest of
    several. Where there is none: the only face that shares no corner, else -1. `normals` (n, k, 3): the faces' area vectors,
    out of the cell."""
    r, c = np.nonzero(valid)
    f, e = faces[r, c], entered[r]
    far = _apart(geo, f, e)
    sides = np.zeros(valid.shape, bool)
    sides[r, c] = ~far & (f != e)
    r, c, f, e = r[far], c[far], f[far], e[far]
    unit = normals / np.maximum(np.linalg.norm(normals, axis=2), 1e-300)[:, :, None]
    back = -(unit[r, c] * unit[r, (faces == entered[:, None]).argmax(axis=1)[r]]).sum(axis=1)
    size = geo.offs[f + 1] - geo.offs[f]
    like = size == geo.offs[e + 1] - geo.offs[e]
    k = np.flatnonzero(like & (size > 3))
    along = (np.einsum("ij,ikj->ik", unit[r[k], c[k]], unit[r[k]]) * sides[r[k]]).max(axis=1, initial=0.0)
    like[k] = back[k] >= along
    out = np.full(len(faces), -1, dtype=np.int64)
    only = ~like & (np.bincount(r, minlength=len(faces))[r] == 1)
    out[r[only]] = c[only]
    k = np.flatnonzero(like)
    k = k[np.lexsort((back[k], r[k]))]                     # (each row's last is its straightest)
    out[r[k]] = c[k]
    column = np.zeros(len(faces), bool)
    column[r[k]] = True
    return out, column


def _far_face_block(owner, cstart, cf_face, geo, cells, centres, n0, entered=None):
    cnt = cstart[cells + 1] - cstart[cells]
    kmax = int(cnt.max())
    slot = cstart[cells][:, None] + np.arange(kmax)[None, :]
    valid = np.arange(kmax)[None, :] < cnt[:, None]
    faces = cf_face[np.minimum(slot, len(cf_face) - 1)]
    uniq, inv = np.unique(faces, return_inverse=True)
    inv = inv.reshape(faces.shape)
    ufc, ufa = geo.of(uniq)
    d = np.einsum("ijk,ik->ij", ufc[inv] - centres[:, None, :], -n0)
    d = np.where(valid, d, -np.inf)
    j = np.argmax(d, axis=1)
    column = np.zeros(len(cells), bool)
    if entered is not None:
        outward = np.where(owner[faces] == cells[:, None], 1.0, -1.0)[:, :, None]
        opp, column = _opposite(geo, faces, valid, np.asarray(entered, dtype=np.int64), ufa[inv] * outward)
        j = np.where(opp >= 0, opp, j)
    rows = np.arange(len(cells))
    nj = ufa[inv[rows, j]]
    nj = nj / np.maximum(np.linalg.norm(nj, axis=1), 1e-300)[:, None]
    par = np.abs((nj * n0).sum(axis=1))
    return faces[rows, j], d[rows, j], par, ufc[inv[rows, j]], column


#: LAD-cfd-tmp11 (placeholder id): A WALL-FUNCTION STACK IS JUDGED BY y+ ON WALL AREA. The ranges of the first cell
#: centre's y+: resolved under Y_PLUS_RESOLVED_MAX, the buffer layer up to WALL_FUNCTIONS_FLOOR, the wall-function band
#: up to WALL_FUNCTIONS_CEIL, over it past that. WALL_FUNCTIONS_FLOOR is cfd_requirements.WALL_FUNCTIONS_FLOOR once
#: that constant lands; until then this one
RULE_Y_PLUS_AREA = "LAD-cfd-tmp11"
Y_PLUS_RESOLVED_MAX = 5.0
WALL_FUNCTIONS_FLOOR = 27.0
WALL_FUNCTIONS_CEIL = 300.0


def wall_functions_floor() -> float:
    """The y+ where the wall-function band starts: cfd_requirements' own constant when it has one, else ours."""
    from meshpipeline.engines import cfd_requirements as CR
    return float(getattr(CR, "WALL_FUNCTIONS_FLOOR", WALL_FUNCTIONS_FLOOR))


def y_plus_area(yp, area) -> dict:
    """LAD-cfd-tmp11: {resolved, buffer, band, over} - the share of `area` whose y+ `yp` is in each range - and the
    area median ("median"). {} with no area."""
    yp = np.asarray(yp, float)
    area = np.asarray(area, float)
    tot = float(area.sum())
    if tot <= 0 or not len(yp):
        return {}
    lo = wall_functions_floor()
    cuts = {"resolved": yp < Y_PLUS_RESOLVED_MAX, "buffer": (yp >= Y_PLUS_RESOLVED_MAX) & (yp < lo),
            "band": (yp >= lo) & (yp <= WALL_FUNCTIONS_CEIL), "over": yp > WALL_FUNCTIONS_CEIL}
    out = {k: round(float(area[m].sum() / tot), 4) for k, m in cuts.items()}
    out["median"] = round(float(_median(yp, area) or 0.0), 2)
    return out


def y_plus_figures(per: dict) -> dict:
    """LAD-cfd-tmp11: the y+ ranges by wall area over every wall patch of census() (run with visc_m), with the floor
    used and the rule. {} when census() measured no y+."""
    rows = [v for v in (per or {}).values() if isinstance(v, dict) and v.get("y_plus_area") and v.get("area_m2")]
    area = sum(float(v["area_m2"]) for v in rows)
    if not rows or area <= 0:
        return {}
    out: dict[str, float | str] = {
        k: round(sum(float(v["y_plus_area"].get(k) or 0.0) * float(v["area_m2"]) for v in rows) / area, 4)
        for k in ("resolved", "buffer", "band", "over")}
    out["median"] = round(sum(float(v["y_plus_area"].get("median") or 0.0) * float(v["area_m2"]) for v in rows)
                          / area, 2)
    out.update(floor=wall_functions_floor(), ceiling=WALL_FUNCTIONS_CEIL, resolved_max=Y_PLUS_RESOLVED_MAX,
               rule=RULE_Y_PLUS_AREA)
    return out


#: LAD-cfd-tmp11: under this share of the wall in the wall-function band, the result says so and advises an all-y+
#: wall treatment (never a refusal: a solver runs the mesh)
Y_PLUS_BAND_SAY_BELOW = 0.9
ALL_Y_PLUS_ADVICE = ("use an all-y+ wall treatment (for example a Spalding-type wall function) rather than standard "
                     "wall functions")


def y_plus_words(fig: dict) -> str:
    """LAD-cfd-tmp11: the plain sentence for the y+ figures of a wall-function stack ("" when the band holds enough
    of the wall)."""
    if not fig or float(fig.get("band") or 0.0) >= Y_PLUS_BAND_SAY_BELOW:
        return ""
    lo = float(fig.get("floor") or WALL_FUNCTIONS_FLOOR)
    under = float(fig.get("buffer") or 0.0) + float(fig.get("resolved") or 0.0)
    said = (f"The first cell is in the wall-function range (y+ {lo:g} to {WALL_FUNCTIONS_CEIL:g}) on "
            f"{100 * float(fig.get('band') or 0.0):.0f}% of the wall")
    if under > 0:
        said += (f"; on {100 * under:.0f}% it sits lower (y+ under {lo:g}), where the wall cells must be fine to follow "
                 "the shape")
    if float(fig.get("over") or 0.0) > 0:
        said += f"; on {100 * float(fig['over']):.0f}% it is higher (y+ over {WALL_FUNCTIONS_CEIL:g})"
    return said + f". For this mesh, {ALL_Y_PLUS_ADVICE}."


#: LAD-cfd-tmp38, THE LAYERS ARE COUNTED FROM THE EXTRUSION'S OWN RECORD WHERE THERE IS ONE: a mesher that extrudes its
#: layers itself (the hex core's prism_layers.write_polymesh) writes which cells they are beside the polyMesh, with a few
#: of them by the mean of their corners. When every one of those matches this mesh (within LAYER_CELLS_TOL of its span),
#: a cell counts as a layer cell exactly when the record says so: the shape tests read a layer cell taller than
#: FLAT_RATIO of its wall face's width (a stack kept whole on a small face) as "no layer". With no record, or one that
#: does not match (another mesher's mesh in the same folder, a mesh renumbered since), the shape tests as before
LAYER_CELLS_FILE = "layerCells.json"
LAYER_CELLS_TOL = 1e-7


def stack_growth(ratio: np.ndarray, weight: np.ndarray) -> float | None:
    """The growth most of a wall's stacks share: of the second cells' heights over the first's (`ratio`), the one with the
    most wall (`weight`) within SAME_GROWTH of it; None where fewer than SHARED of them do."""
    fine = np.isfinite(ratio) & (ratio > 0) & (ratio <= GROWTH_MAX)
    if not fine.any():
        return None
    order = np.argsort(ratio[fine])
    r, w = ratio[fine][order], weight[fine][order]
    c = np.concatenate([[0.0], np.cumsum(w)])
    held = c[np.searchsorted(r, r * (1 + SAME_GROWTH), "right")] - c[np.searchsorted(r, r * (1 - SAME_GROWTH), "left")]
    k = int(np.argmax(held))
    in_it = np.abs(r - r[k]) <= SAME_GROWTH * r[k]
    return _median(r[in_it], w[in_it]) if held[k] >= SHARED * c[-1] else None


def extruded_layer_cells(polymesh, geo, cstart, cf_face) -> tuple[tuple[int, int], ...] | None:
    """LAD-cfd-tmp38: the extrusion's layer cells, (first cell, count) for each run of them, when its record (LAYER_CELLS_FILE)
    fits this mesh - every sampled cell's corners' mean where the record has it - else None. One run as a rule; "blocks" of
    them where several spaces were meshed one by one and put side by side."""
    import json
    p = Path(polymesh) / LAYER_CELLS_FILE
    try:
        r = json.loads(p.read_text())
        blocks = [(int(b["first"]), int(b["count"]), {int(k): np.asarray(v, float) for k, v in (b.get("samples") or {}).items()})
                  for b in r.get("blocks") or [r]]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    span = float(np.ptp(geo.P, axis=0).max()) if len(geo.P) else 0.0
    for first, count, samples in blocks:
        if count <= 0 or first < 0 or first + count > len(cstart) - 1 or not samples:
            return None
        for c, want in samples.items():
            if not first <= c < first + count:
                return None
            faces = cf_face[cstart[c]:cstart[c + 1]]
            pts = np.unique(np.concatenate([geo.dat[geo.offs[f]:geo.offs[f + 1]] for f in faces])) if len(faces) else []
            if not len(pts) or np.abs(geo.P[pts].mean(axis=0) - want).max() > LAYER_CELLS_TOL * max(span, 1e-300):
                return None
    return tuple((first, count) for first, count, _s in blocks)


def _recorded(runs: tuple[tuple[int, int], ...], cells: np.ndarray) -> np.ndarray:
    """Which of `cells` the extrusion's record (`runs`: extruded_layer_cells) names as layers."""
    on = np.zeros(len(cells), dtype=bool)
    for first, count in runs:
        on |= (cells >= first) & (cells < first + count)
    return on


def _places(geo, wall: np.ndarray, on: np.ndarray, wc: np.ndarray, A: np.ndarray, count: np.ndarray) -> list[dict]:
    """The places the wall faces `on` make, faces with a common corner one place, the largest first: {"faces", "area_share"
    of the wall, "at_m" the centre of the face nearest the place's middle, "layers": [fewest, most]}."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    k = np.flatnonzero(on)
    if not len(k):
        return []
    f = wall[k]
    size = geo.offs[f + 1] - geo.offs[f]
    row = np.repeat(np.arange(len(k)), size)
    pts = geo.dat[np.repeat(geo.offs[f] - (np.cumsum(size) - size), size) + np.arange(int(size.sum()))]
    pts = np.unique(pts, return_inverse=True)[1].reshape(-1)
    n = len(k) + int(pts.max()) + 1
    lab = connected_components(coo_matrix((np.ones(len(row), np.int8), (row, len(k) + pts)), shape=(n, n)), directed=False)[1]
    lab = np.unique(lab[:len(k)], return_inverse=True)[1].reshape(-1)
    a = np.bincount(lab, A[k])
    mid = np.column_stack([np.bincount(lab, A[k] * wc[k, i]) for i in range(3)]) / np.maximum(a, 1e-300)[:, None]
    near = np.linalg.norm(wc[k] - mid[lab], axis=1)
    first = np.lexsort((near, lab))
    at = first[np.flatnonzero(np.diff(lab[first], prepend=-1))]
    low, high = np.full(len(a), count.max(initial=0)), np.zeros(len(a), np.int64)
    np.minimum.at(low, lab, count[k])
    np.maximum.at(high, lab, count[k])
    num, total = np.bincount(lab), max(float(A.sum()), 1e-300)
    return [{"faces": int(num[i]), "area_share": round(float(a[i]) / total, 6), "at_m": [float(v) for v in wc[k[at[i]]]],
             "layers": [int(low[i]), int(high[i])]} for i in np.argsort(-a, kind="stable").tolist()]


def body_walls_of(ws, declared: list) -> list[str]:
    """The walls the layers are counted on: those the run declared, else (a part in the open air declares none) the mesh's
    own wall patches - the ground of a far field never."""
    from meshpipeline.engines.bodyfit.polymesh_surface import read_boundary_patches
    from meshpipeline.engines.ground_plane import is_ground
    walls = [str(p.get("name")) for p in declared or [] if str(p.get("type") or "") == "wall" and p.get("name")]
    if not walls:
        try:
            walls = [str(p["name"]) for p in read_boundary_patches(Path(ws) / "constant" / "polyMesh") if str(p.get("type") or "") == "wall"]
        except (OSError, ValueError, KeyError):
            walls = []
    return [w for w in walls if not is_ground(w, "wall")]


def census(polymesh, n_layers: int, patches, planned_first_m: float | None = None, *,
           plain_cell_m: float | None = None, wall_cell_m: float | None = None,
           visc_m: float | None = None, per_face: dict | None = None, beside: Collection[str] = ()) -> tuple[dict, str]:
    """(per-patch figures, "") - or ({}, why) when the mesh cannot be measured. Figures per named
    wall patch: faces, area_m2, area_with_any_layer, area_with_full_layers, area_with_fewer_layers and
    area_without_layers (with their places, fewer_at and none_at: _places), mean_layers (each face
    capped at `n_layers`), area_run_out (of the wall without layers, where a stack beside
    it runs out to nothing: _runs_out), mean_layers_found (uncapped), coverage_pct (mean_layers of the layers asked: by area, as
    every share here), layers_by_area {count: area share}, first_layer_m and stack_m (area-weighted medians over the faces with a layer), growth
    (median ratio of the second layer's height to the first's), and the wall's FIRST CELL on every
    face, layer or not (first_cell_m; first_cell_p10_m and first_cell_p90_m).

    BY HEIGHT (CFDREQ-14): with `planned_first_m` (the first layer the mesher was given) a layer counts only
    where the wall's first cell is at most PLAN_FIRST_TOL times that height: area_at_plan (share of the wall
    with such a layer), coverage_at_plan_pct (the layer cells asked that stand on such a first layer) and
    first_vs_plan (the median first cell over the plan). Counted by shape alone, a cfMesh mesh asked a
    0.021 mm first layer under 5.9 mm cells read "layers on 54% of the wall" where its first cell was
    3.2 mm (static_mixer_004, resolved wall): a stack 150 times the height asked is not the layer asked.

    A STACK SIZED ON EACH FACE (CFDREQ-33): with `plain_cell_m` (the plain wall cell of a relative snappyHexMesh
    stack, planned_plain_cell_of) a face k levels finer than that cell (its width, to the nearest level) was planned
    a first layer 2^k times thinner, and is judged against that: the first cell 4 times thinner on a face 4 times
    finer is the plan, not a miss.

    RESULT-9: `per_face`, a dict, is filled with each measured set's own faces: {name: {"ids": the global face ids in
    the order walked, "area", "count": the layers found on each (uncapped), "stack": their height together, "growth": the
    second layer's height over the first's}} - for the view that colours the walls and its plots.

    `beside`: names of `patches` counted like the others but kept out of the whole wall's first layer (WALL_FIRST_LAYER),
    as the ground under a part."""
    if n_layers <= 0:
        return {}, "no layers were asked for"
    m, mesh, why = _walkable(polymesh)
    if m is None or mesh is None:
        return {}, why
    owner, neigh, geo, bnd, cstart, cf_face, nI = mesh
    # LAD-cfd-tmp38: the extrusion's own record of its layer cells, when it fits this mesh (else the shape tests)
    rng = extruded_layer_cells(polymesh, geo, cstart, cf_face)
    # CFDREQ-new11: the first layer's height over the whole wall (every patch pooled), for its median and spread
    pool_h, pool_a, pool_total = [], [], 0.0
    pool_s, pool_at, pool_g, pool_ga = [], [], [], []
    # CFDREQ-65: `patches` may name sets of wall faces instead ({name: global face ids}, a picked place's faces)
    sets = {n: np.asarray(ids, dtype=np.int64).reshape(-1) for n, ids in (
        patches.items() if isinstance(patches, Mapping) else
        ((n, np.arange(bnd[n][0], bnd[n][0] + bnd[n][1])) for n in patches if n in bnd))}
    sets = {n: ids for n, ids in sets.items() if len(ids)}
    if not sets:
        return {}, ""
    asked_of = np.concatenate(list(sets.values()))
    if rng is None:
        mesh = _glued(m, mesh, asked_of, int(n_layers))[0]
        owner, neigh, geo, bnd, cstart, cf_face, nI = mesh
    W, res = _walked(m, mesh, asked_of, int(n_layers), rng, _cut_into(polymesh, bnd, asked_of), _known(polymesh, mesh, asked_of)), {}
    ends = _runs_out(mesh, asked_of, W, rng)
    end = 0
    for name, wall in sets.items():
        nf = int(len(wall))
        at, end = slice(end, end + nf), end + nf
        A, wc, n0, count, heights = W["area"][at], W["centre"][at], W["normal"][at], W["count"][at], W["heights"][at]
        first_cell, first_par = W["first_cell"][at], W["first_par"][at]
        first_far, first_far_c, top_jump = W["first_far"][at], W["first_far_c"][at], W["top_jump"][at]
        width = np.sqrt(A)
        capped = np.minimum(count, n_layers)
        if per_face is not None:
            # (the whole stack's height, and the second layer's over the first's: NaN where there is none)
            with np.errstate(divide="ignore", invalid="ignore"):
                per_face[name] = {"ids": np.asarray(wall, dtype=np.int64), "count": count.copy(), "area": A.copy(),
                                  "stack": np.where(count >= 1, heights.sum(axis=1), np.nan),
                                  "growth": np.where(count >= 2, heights[:, 1] / heights[:, 0], np.nan)}
        total = float(A.sum())
        with_any = count >= 1
        two = count >= 2
        if name not in beside:
            pool_h.append(heights[with_any, 0])
            pool_a.append(A[with_any])
            pool_s.append(heights[with_any].sum(axis=1))
            pool_at.append(wc[with_any])
            pool_g.append(heights[two, 1] / np.maximum(heights[two, 0], 1e-300))
            pool_ga.append(A[two])
            pool_total += total
        spread = {int(k): round(float(A[count == k].sum() / total), 4)
                  for k in range(0, int(count.max()) + 1) if (count == k).any()}
        res[name] = {
            "faces": int(nf), "area_m2": total,
            "area_with_any_layer": round(float(A[with_any].sum() / total), 4),
            "area_with_full_layers": round(float(A[count >= n_layers].sum() / total), 4),
            "mean_layers": round(float((capped * A).sum() / total), 3),
            "mean_layers_found": round(float((count * A).sum() / total), 3),
            "coverage_pct": round(float(100.0 * (capped * A).sum() / (n_layers * total)), 2),
            "layers_by_area": spread,
            # the wall with fewer layers than asked and with none, each with its places, the largest first
            "area_with_fewer_layers": round(float(A[with_any & (count < n_layers)].sum() / total), 4),
            "area_without_layers": round(float(A[~with_any].sum() / total), 4),
            "fewer_at": _places(geo, wall, with_any & (count < n_layers), wc, A, count),
            "none_at": _places(geo, wall, ~with_any, wc, A, count),
            # ...and, of the wall with none, where a stack beside it runs out to nothing
            "area_run_out": round(float(A[ends[at]].sum() / total), 4),
            "first_layer_m": _median(heights[with_any, 0], A[with_any]),
            "stack_m": _median(heights[with_any].sum(axis=1), A[with_any]),
            # LAD-cfd-tmp40: the whole stack's height over EVERY face (none: 0), by area - its 1%-steps (built_layers)
            "stack_all_q_m": _steps(heights.sum(axis=1), A, 100),
            "growth": _median(heights[two, 1] / np.maximum(heights[two, 0], 1e-300), A[two]),
            "first_cell_m": _median(first_cell, A),
            "first_cell_p10_m": _quantile(first_cell, A, 0.10),
            "first_cell_p90_m": _quantile(first_cell, A, 0.90),
            # LAD-cfd-tmp38: how a cell was told to be a layer cell - the extrusion's own record, or its shape
            "layer_count_basis": "extrusion" if rng is not None else "shape",
        }
        if visc_m and visc_m > 0.0:
            # LAD-cfd-tmp11: y+ at each wall face's first cell centre, its wall AREA in each range
            res[name]["y_plus_area"] = y_plus_area(0.5 * first_cell / float(visc_m), A)
        tj = np.isfinite(top_jump)
        if tj.any():
            res[name].update({"core_jump_area": round(float(A[tj].sum() / total), 4),
                              "core_jump_median": round(float(_median(top_jump[tj], A[tj]) or 0.0), 2),
                              "core_jump_p95": round(float(_quantile(top_jump[tj], A[tj], 0.95) or 0.0), 2),
                              "core_jump_max": round(float(top_jump[tj].max()), 2)})
        if planned_first_m and planned_first_m > 0.0:
            plan = np.full(nf, float(planned_first_m))
            if plain_cell_m and plain_cell_m > 0.0:
                finer = np.clip(np.round(np.log2(float(plain_cell_m) / np.maximum(width, 1e-300))), 0, None)
                plan = plan / 2.0 ** finer
            tall_ok = first_cell <= PLAN_FIRST_TOL * plan
            # CFDREQ-21: ONE LAYER AT THE HEIGHT ASKED IS TOLD BY ITS HEIGHT. A wall-function layer is built about
            # half the wall cell high (cfMesh's whole stack; snappyHexMesh's cap 0.6): past FLAT_RATIO of a face's
            # width on faces narrower than the cell, so the shape test read a single full layer as 0-3% of the wall
            # while its first cell sat at y+ 41-63 (yplab_14f21bdd). With a plan, a first cell at the planned height,
            # its far face parallel to the wall and no taller than the face is wide, is that layer
            one = (first_cell > 0) & (first_par > PARALLEL_COS) & (first_cell < width) & tall_ok
            at_plan = (with_any | one) & tall_ok
            capped_p = np.minimum(np.where(one & (count == 0), 1, count), n_layers)
            med = _median(first_cell, A)
            # CFDREQ-24: A FIRST CELL AT THE PLANNED HEIGHT, AND THE CELL ABOVE IT. A wall-function layer as tall as
            # its wall faces are wide fails both shape tests, so a 1.92 mm layer built exactly at plan read "layers
            # on 0% of the wall" (yplab_e11_7821cb5b, three snappyHexMesh parts) - and hid what was wrong there: the
            # cells above it were 0.35 mm, a jump of five times going away from the wall. With a plan, every face
            # whose first cell is at the planned height (within PLAN_FIRST_TOL either way, its far face parallel) is
            # read with the cell next out: under a cell more than GROWTH_MAX times thinner it stands under a jump
            at_height = ((first_cell > 0) & (first_par > PARALLEL_COS) & tall_ok
                         & (first_cell >= plan / PLAN_FIRST_TOL))
            ratio = np.full(nf, np.nan)
            look = np.flatnonzero((at_height | at_plan) & (first_far >= 0) & (first_far < nI))
            if len(look):
                bf = first_far[look]
                o, nb = owner[bf], neigh[bf]
                beyond = np.where(o == owner[wall][look], nb, o)
                _f, h2, _p, _c = _far_face(owner, cstart, cf_face, geo, beyond, first_far_c[look], n0[look])
                ratio[look] = np.maximum(h2, 0.0) / np.maximum(first_cell[look], 1e-300)
            # CFDREQ-52: A CELL SMALLER THAN THE ASK BECAUSE THE PART IS THIN THERE - a face too narrow to hold the
            # first layer asked (LAYER_FIT_SHARE of it under the ask), finer than the plain wall cell, its first cell
            # under the ask: no layer is possible or needed there, and
            # where such a cell sits on the wall with no layer the next cell out is its like (1:1), never a jump
            # (`wall_cell_m`, the plain wall cell the plan sized: a face finer than FINER_THAN of it is a thin part's,
            # curve's or edge's; a plain face whose own cell is under the ask is the plan's miss, said apart)
            ask = float(planned_first_m)
            under = (first_cell > 0) & (first_cell < ASK_BAND[0] * ask) & (width * LAYER_FIT_SHARE <= ask)
            wcell = float(wall_cell_m or plain_cell_m or 0.0)
            finer_face = width < FINER_THAN * wcell if wcell > 0.0 else np.ones(nf, dtype=bool)
            small = under & finer_face
            plain_small = under & ~finer_face
            jump = (at_height | at_plan) & np.isfinite(ratio) & (ratio < 1.0 / GROWTH_MAX) & ~small
            # the share: CFDREQ-21's layers at plan, and a first cell at the planned height taller than its faces are
            # wide - each only where no jump sits above it. CFDREQ-24: a layer at plan under a cell more than
            # GROWTH_MAX times thinner is not the wall-function cell, whatever its shape (yplab_wf_0e83ed87: a part
            # read the y+ met with 71% of its wall under a 3.3x jump); the jump is said, never counted as the layer
            y_share = (at_height | at_plan) & ~jump
            seen = np.isfinite(ratio) & (at_height | at_plan)
            # CFDREQ-48 amended: THE SHARE OF THE WALL AT THE FIRST LAYER ASKED - each face's first cell against the height
            # asked itself (ASK_BAND), never against a face's own thinner plan; and, on a stack sized on each face, the
            # plain faces and the finer ones (curves, edges, thin parts) apart, with their first cell over the ask
            at_ask = (first_cell >= ASK_BAND[0] * ask) & (first_cell <= ASK_BAND[1] * ask)
            res[name]["area_at_ask"] = round(float(A[at_ask].sum() / total), 4)
            # CFDREQ-52: the wall TREATED for a first-cell ask - at the height asked (a layer or a plain cell of that
            # height) or smaller than the ask because the part is thin there; the real misses are a first cell
            # thicker than the ask, and one thinner than it on a face wider than the ask (a collapsed stack, a cut cell)
            big = first_cell > ASK_BAND[1] * ask
            squashed = (first_cell > 0) & (first_cell < ASK_BAND[0] * ask) & ~under
            res[name]["area_treated"] = round(float(A[at_ask | small].sum() / total), 4)
            res[name]["small_cells_area"] = round(float(A[small].sum() / total), 4)
            res[name]["small_first_vs_ask"] = (round(float(_median(first_cell[small], A[small]) or 0.0) / ask, 3)
                                               if small.any() else None)
            res[name]["miss_thick_area"] = round(float(A[big].sum() / total), 4)
            res[name]["miss_thin_area"] = round(float(A[squashed].sum() / total), 4)
            res[name]["miss_plain_small_area"] = round(float(A[plain_small].sum() / total), 4)
            # CFDREQ-50: THE REST OF THE WALL, BY ITS OWN FIRST CELL - the share whose first cell is thinner than the ask
            # band and the share thicker, each with its median over the ask (the y+ row says what y+ they see)
            for tag, msk in (("under", (first_cell > 0) & (first_cell < ASK_BAND[0] * ask)),
                             ("over", first_cell > ASK_BAND[1] * ask)):
                res[name][f"{tag}_ask_area"] = round(float(A[msk].sum() / total), 4)
                res[name][f"{tag}_first_vs_ask"] = (round(float(_median(first_cell[msk], A[msk]) or 0.0) / ask, 3)
                                                    if msk.any() else None)
            if plain_cell_m:
                res[name]["planned_plain_cell_m"] = float(plain_cell_m)
                fin = finer >= 1
                for tag, msk in (("plain", ~fin), ("finer", fin)):
                    res[name][f"{tag}_area"] = round(float(A[msk].sum() / total), 4)
                    res[name][f"{tag}_first_vs_ask"] = (round(float(_median(first_cell[msk], A[msk]) or 0.0) / ask, 3)
                                                        if msk.any() else None)
            res[name].update({
                "planned_first_m": float(planned_first_m),
                "area_at_plan": round(float(A[at_plan].sum() / total), 4),
                # CFDREQ-905 (placeholder id): the wall area with every planned layer on a first cell at the plan
                "area_full_at_plan": round(float(A[at_plan & (capped_p >= n_layers)].sum() / total), 4),
                "coverage_at_plan_pct": round(float(100.0 * (capped_p * A)[at_plan].sum() / (n_layers * total)), 2),
                "first_vs_plan": (None if med is None else round(float(med) / float(planned_first_m), 2)
                                  if not plain_cell_m else round(float(_median(first_cell / plan, A) or 0.0), 2)),
                "area_first_at_plan": round(float(A[y_share].sum() / total), 4),
                "area_under_jump": round(float(A[jump].sum() / total), 4),
                "next_over_first": (round(nof, 3) if (nof := _median(ratio[seen], A[seen])) is not None else None),
            })
    if res:
        # CFDREQ-new11: THE FIRST LAYER AS BUILT, OVER THE WHOLE WALL - the height of the first layer cell on every
        # wall face that has a layer (area-weighted median, 10th and 90th percentile) and the share of the wall with
        # one. The same record on every patch's entry (one wall, however many patches name it)
        h_all = np.concatenate(pool_h) if pool_h else np.zeros(0)
        a_all = np.concatenate(pool_a) if pool_a else np.zeros(0)
        wall_spread: dict[str, Any] = {
            "median_m": _median(h_all, a_all), "p10_m": _quantile(h_all, a_all, 0.10),
            "p90_m": _quantile(h_all, a_all, 0.90),
            "growth": _median(np.concatenate(pool_g), np.concatenate(pool_ga)) if pool_g else None,
            "area_pct": round(float(100.0 * a_all.sum() / pool_total), 2) if pool_total > 0 else 0.0}
        if len(h_all):
            s_all, spots = np.concatenate(pool_s), np.vstack(pool_at)
            wall_spread.update(least_m=float(h_all.min()), least_at_m=[float(v) for v in spots[h_all.argmin()]],
                               stack={"median_m": _median(s_all, a_all), "p10_m": _quantile(s_all, a_all, 0.10),
                                      "p90_m": _quantile(s_all, a_all, 0.90), "least_m": float(s_all.min()),
                                      "least_at_m": [float(v) for v in spots[s_all.argmin()]]})
        for v in res.values():
            v[WALL_FIRST_LAYER] = wall_spread
    return res, ""


#: CFDREQ-new11: the key of census()'s whole-wall first-layer record (on every patch's entry)
WALL_FIRST_LAYER = "wall_first_layer"
#: its figures and their endings in the quality record (after layer_first_layer and layer_stack)
SPREAD = (("median_m", "_m"), ("p10_m", "_p10_m"), ("p90_m", "_p90_m"), ("least_m", "_least_m"),
          ("least_at_m", "_least_at_m"))


def first_layer_quality(per: dict) -> dict:
    """CFDREQ-new11: the quality record's keys for the first layer as built over the whole wall (census()'s
    WALL_FIRST_LAYER): layer_first_layer_m (median), layer_first_layer_p10_m, layer_first_layer_p90_m, the thinnest and
    where it is (layer_first_layer_least_m, _least_at_m), the whole stack's height the same way (layer_stack_...),
    layer_growth (the second layer's height over the first's, median) and layer_first_layer_area_pct (the share of the
    wall with a layer). {} when census() measured no wall."""
    rec = next((v.get(WALL_FIRST_LAYER) for v in (per or {}).values()
                if isinstance(v, dict) and isinstance(v.get(WALL_FIRST_LAYER), dict)), None)
    if not rec:
        return {}
    out = {"layer_first_layer_area_pct": rec.get("area_pct"),
           **({"layer_growth": round(float(rec["growth"]), 4)} if rec.get("growth") else {})}
    for of, name in ((rec, "layer_first_layer"), (rec.get("stack") or {}, "layer_stack")):
        for k, key in SPREAD:
            if of.get(k) is not None:
                out[name + key] = of[k]
    return out


def _read_mesh(polymesh) -> tuple[tuple | None, str]:
    """The polyMesh read for a walk out from the wall: ((owner, neighbour, geometry, boundary, cell -> face
    starts, the faces in cell order, internal face count), "") - or (None, why) when it cannot be read."""
    return _walkable(polymesh)[1:]


def too_big_to_walk(n_cells: int) -> str:
    """Why a mesh of this many cells is not walked in this process, or "" (RUN-17)."""
    from meshpipeline.engines.cfd_cell_measures import _limit_bytes
    need, have = CENSUS_BYTES_PER_CELL * n_cells, _limit_bytes()
    if need <= CENSUS_MEMORY_SHARE * have:
        return ""
    return (f"not walked: a mesh of {n_cells:,} cells needs about {need / 2**30:.1f} GB to walk, more than "
            f"{CENSUS_MEMORY_SHARE:.0%} of the {have / 2**30:.0f} GB here (RUN-17)")


def _walkable(polymesh) -> tuple[dict | None, tuple | None, str]:
    """_read_mesh, after the mesh itself as engines/cfd_cell_measures reads it."""
    from meshpipeline.engines import cfd_cell_measures as CM
    pm = Path(polymesh)
    try:
        # RUN-17: the walk's working set against this process's memory - on the 16 GB worker the census of a big mesh
        # must not be what kills it (measured: 1.93 GB at its peak on a 4.36 M-cell cfMesh mesh, a read and one walk)
        c = CM.counts_of(pm)
        if why := too_big_to_walk(int(c["cells"]) if c else 0):
            return None, None, why
        m = CM.read_polymesh(pm)
        if m is None:
            return None, None, "the polyMesh could not be read"
        bnd = _boundary(pm / "boundary")
        at, faces = CM.cell_faces(m)
    except (OSError, ValueError, IndexError) as exc:
        return None, None, f"the polyMesh could not be read ({type(exc).__name__})"
    offs = np.append(m["start"], len(m["verts"]))
    return m, (m["owner"], m["neighbour"], _Geometry(m["points"], offs, m["verts"]), bnd, at, faces,
               len(m["neighbour"])), ""


def layer_cells(m: dict, wall: np.ndarray, asked: int = 0, polymesh=None) -> np.ndarray:
    """Which cells of the mesh `m` (as cfd_cell_measures reads it) are layers on the faces `wall`: one bool a cell. The
    extrusion's record beside `polymesh` says it when there is one, else the walk census() counts by. With no count on
    record (`asked` 0) a stack is two cells or more: one flat cell alone on a wall is as often the fill's own."""
    from meshpipeline.engines import cfd_cell_measures as CM
    out = np.zeros(m["n_cells"], dtype=bool)
    if not len(wall):
        return out
    at, faces = CM.cell_faces(m)
    geo = _Geometry(m["points"], np.append(m["start"], len(m["verts"])), m["verts"])
    rng = extruded_layer_cells(polymesh, geo, at, faces) if polymesh is not None else None
    if rng is not None:
        return _recorded(rng, np.arange(len(out)))
    bnd = _boundary(Path(polymesh) / "boundary") if polymesh is not None else {}
    mesh, one = _glued(m, (m["owner"], m["neighbour"], geo, bnd, at, faces, len(m["neighbour"])), wall, asked or MAX_STACK)
    W = _walked(m, mesh, wall, asked or MAX_STACK, None, None if polymesh is None else _cut_into(polymesh, bnd, wall),
                _known(polymesh, mesh, wall))
    n = W["count"] if asked else np.where(W["count"] >= 2, W["count"], 0)
    for step in range(W["cells"].shape[1]):
        out[W["cells"][n > step, step]] = True
    return out if one is None else out[one]


def columns(m: dict, wall: np.ndarray, asked: int, polymesh) -> np.ndarray | None:
    """The layer cells on each face of `wall`, from the wall out, as census() counts them against the layers `asked` (-1: no
    more). None where a layer is several cells (_glued)."""
    from meshpipeline.engines import cfd_cell_measures as CM
    at, faces = CM.cell_faces(m)
    geo, bnd = _Geometry(m["points"], np.append(m["start"], len(m["verts"])), m["verts"]), _boundary(Path(polymesh) / "boundary")
    rng = extruded_layer_cells(polymesh, geo, at, faces)
    mesh: tuple = (m["owner"], m["neighbour"], geo, bnd, at, faces, len(m["neighbour"]))
    if rng is None:
        mesh, one = _glued(m, mesh, wall, asked)
        if one is not None:
            return None
    W = _walked(m, mesh, wall, asked, rng, _cut_into(polymesh, bnd, wall), _known(polymesh, mesh, wall))
    most = max(1, int(W["count"].max(initial=0)))
    return np.where(np.arange(most)[None, :] < W["count"][:, None], W["cells"][:, :most], -1).astype(np.int64)


def _known(polymesh, mesh: tuple, wall: np.ndarray) -> np.ndarray | None:
    from meshpipeline.engines import layer_stacks
    return layer_stacks.known(polymesh, mesh[0], len(mesh[4]) - 1, wall)


def _cut_into(polymesh, bnd: Mapping[str, tuple[int, int]], wall: np.ndarray) -> np.ndarray | None:
    """CFMESH CUTS ONE CELL AT THE WALL INTO ITS LAYERS. Told how thick the first may be (maxFirstLayerThickness), it cuts
    them from the wall up at the growth asked and leaves the last one what remains of that cell: 2.3 to 4.6 times the one
    below on the 2D sections of 22 Dec, whose fifth layer read as the fill. The number of layers each face of `wall` was cut
    into so, by its patch (a patch the dictionary has no name for: the number all its patches share), 0 where that is not
    known; None for a mesh cfMesh did not cut."""
    try:
        text = (Path(polymesh).parent.parent / "system" / "meshDict").read_text(errors="replace")
    except OSError:
        return None
    of = {name.strip('"'): int(said.group(1))
          for name, body in re.findall(r"([^\s{};]+)\s*\{([^{}]*\bmaxFirstLayerThickness\b[^{}]*)\}", text)
          if (said := re.search(r"\bnLayers\s+(\d+)\s*;", body))}
    if not of:
        return None
    out = np.full(len(wall), min(of.values()) if len(set(of.values())) == 1 else 0, dtype=np.int64)
    for name, n in of.items():
        start, faces = bnd.get(name, (0, 0))
        out[(wall >= start) & (wall < start + faces)] = n
    return out


def _runs_out(mesh: tuple, wall: np.ndarray, W: dict[str, np.ndarray], rng: tuple[tuple[int, int], ...] | None) -> np.ndarray:
    """WHERE A STACK RUNS OUT: the faces of `wall` with no layer whose cell is the one a stack ends with - as tall as the stack
    at one edge or corner of the face and nothing at another, so no face of it is across from the wall. By the mesher's record
    (`rng`) where there is one, else such a cell beside a layer. The rest of the wall without layers is bare."""
    owner, neigh, _geo, _bnd, cstart, cf_face, nI = mesh
    ends = (W["count"] == 0) & ~W["across"]
    own = owner[wall]
    if rng is not None:
        return ends & _recorded(rng, own)
    k = np.flatnonzero(ends)
    if len(k):
        layer = np.zeros(len(cstart) - 1, dtype=bool)
        for step in range(W["cells"].shape[1]):
            layer[W["cells"][W["count"] > step, step]] = True
        size = cstart[own[k] + 1] - cstart[own[k]]
        row = np.repeat(np.arange(len(k)), size)
        f = cf_face[np.repeat(cstart[own[k]] - (np.cumsum(size) - size), size) + np.arange(int(size.sum()))]
        inside = f < nI
        row, f = row[inside], f[inside]
        beside = np.where(owner[f] == own[k][row], neigh[f], owner[f])
        ends[k] = np.bincount(row, layer[beside], minlength=len(k)) > 0
    return ends


def _glued(m: dict, mesh: tuple, wall: np.ndarray, n_layers: int) -> tuple[tuple, np.ndarray | None]:
    """A LAYER CUT INTO TETRAHEDRA IS ONE CELL TO THE WALK. VMTK cuts each prism of its layers into three tetrahedra, and a
    tetrahedron has no face across. On a mesh whose cells at the wall are all tetrahedra: from each wall triangle, three
    tetrahedra at a time, each putting its one new corner over one corner of the triangle below, are the prism they were
    cut from. (the mesh with those as one cell each - the first of the three, by its number -, the cell each cell is now
    part of); the mesh itself and None where nothing is glued."""
    from meshpipeline.engines import cfd_cell_measures as CM
    owner, neigh, geo, bnd, at, faces, nI = mesh
    whole = [np.arange(s, s + n) for s, n in bnd.values() if n and ((wall >= s) & (wall < s + n)).any()]
    ids = np.concatenate(whole) if whole else np.asarray(wall, dtype=np.int64)
    corners = np.diff(geo.offs)
    beside = np.unique(owner[ids])
    if (at[beside + 1] - at[beside] != 4).any() or (corners[ids] != 3).any():
        return mesh, None

    def make() -> tuple[tuple, np.ndarray]:
        one = np.arange(len(at) - 1)
        nf, row = len(ids), np.arange(len(ids))
        base = geo.dat[geo.offs[ids][:, None] + np.arange(3)]        # each column's triangle, as far up as it is glued
        cell, on, alive = owner[ids].copy(), ids.astype(np.int64).copy(), np.ones(nf, dtype=bool)
        taken = np.zeros(len(at) - 1, dtype=np.int32)
        groups = []
        for _layer in range(min(MAX_STACK, n_layers + 2)):
            top, left, got = base.copy(), np.ones((nf, 3), dtype=bool), np.full((nf, 3), -1, dtype=np.int64)
            up = np.cross(geo.P[base[:, 1]] - geo.P[base[:, 0]], geo.P[base[:, 2]] - geo.P[base[:, 0]])
            side = np.zeros(nf)
            for k in range(3):
                go = np.flatnonzero(alive)
                go = go[at[cell[go] + 1] - at[cell[go]] == 4]        # (another kind of cell: the stack ends here)
                alive[np.setdiff1d(row[alive], go)] = False
                if not len(go):
                    break
                four = faces[at[cell[go]][:, None] + np.arange(4)]   # its faces and their corners
                of = geo.dat[geo.offs[four][:, :, None] + np.arange(3)]
                new = ~(of[:, :, :, None] == top[go][:, None, None, :]).any(axis=3)
                apex = np.where(new, of, -1).max(axis=(1, 2))
                rise = geo.P[apex][:, None, :] - geo.P[top[go]]
                if k == 0:
                    side[go] = np.sign((rise.mean(axis=1) * up[go]).sum(axis=1))
                    up[go] *= side[go][:, None]
                # (the corner it stands over: the one its edge to rises most straight from the triangle below)
                straight = (rise * up[go][:, None, :]).sum(axis=2) / np.maximum(np.linalg.norm(rise, axis=2), 1e-300)
                over = np.where(left[go], straight, -np.inf).argmax(axis=1)
                gone = top[go, over]
                through = (of == gone[:, None, None]).any(axis=2).argmin(axis=1)      # the face without that corner
                f = four[np.arange(len(go)), through]
                got[go, k], left[go, over], top[go, over] = cell[go], False, apex
                on[go] = f
                inside = f < nI
                far = np.where(inside, np.where(owner[f] == cell[go], neigh[np.minimum(f, nI - 1)], owner[f]), -1)
                cell[go] = far
                alive[go[~inside]] = k == 2                          # (a stack may end on another wall, a prism may not)
            made = np.flatnonzero((got >= 0).all(axis=1))
            np.add.at(taken, got[made].ravel(), 1)
            sound = (taken[got[made]] == 1).all(axis=1)              # (cells two columns lay claim to are no stack's)
            groups.append(got[made[sound]])
            keep = np.zeros(nf, dtype=bool)
            keep[made[sound]] = True
            alive &= keep & (cell >= 0)
            base = top
            if not alive.any():
                break
        for g in groups:
            g = g[(taken[g] == 1).all(axis=1)]
            one[g[:, 1]] = one[g[:, 2]] = g[:, 0]
        own, nei = one[owner], one[neigh]
        shown = np.ones(len(own), dtype=bool)
        shown[:nI] = own[:nI] != nei
        f = np.concatenate([np.flatnonzero(shown), np.flatnonzero(shown[:nI])])
        c = np.concatenate([own[shown], nei[shown[:nI]]])
        order = np.argsort(c, kind="stable")
        starts = np.concatenate([[0], np.cumsum(np.bincount(c, minlength=len(at) - 1))])
        return (own, nei, geo, bnd, starts, f[order], nI), one

    return CM.kept(m, f"glued {n_layers} {ids[0]} {len(ids)}", make)


def _last_digit(P: np.ndarray) -> float:
    """How finely a mesh's points are written, in their own unit: one of the last digit of a middling coordinate, with as many
    digits as most have (OpenFOAM writes a set number of them). A step is no straighter, and no closer to its growth, than
    this."""
    x = np.abs(P.reshape(-1)[::max(1, P.size // 4000)])
    x = x[x > 0]
    if not len(x):
        return 0.0
    digits = [len(np.format_float_scientific(v).partition("e")[0].replace(".", "").rstrip("0")) for v in x]
    return float(10.0 ** (np.floor(np.log10(np.median(x))) + 1 - np.quantile(digits, 0.95)))


def _goes_on(step: np.ndarray, last: np.ndarray, before: np.ndarray | None, digit: float) -> np.ndarray:
    """Whether each `step` across a cell (centre to centre) goes on from the `last` one below it: the same way, and longer by
    the growth from the one `before` that; for a column's second cell (`before` None), the same way and no shorter."""
    long, was = np.linalg.norm(step, axis=1), np.maximum(np.linalg.norm(last, axis=1), 1e-300)
    grow = (long if before is None else was) / (was if before is None else np.maximum(np.linalg.norm(before, axis=1), 1e-300))
    off = np.linalg.norm(step - grow[:, None] * last, axis=1)
    return (off <= GROWTH_TOL * long + 2.0 * digit * (1.0 + 2.0 * grow)) & (grow >= 1.0 - GROWTH_TOL - 2.0 * digit / was)


def _proven(W: dict[str, np.ndarray], growth: np.ndarray, layered: np.ndarray) -> np.ndarray:
    """The layers of each column of _climb's, from the cells it goes through: all of them where they are prisms or grow as
    their wall's stacks do (`growth`), two at the least, or are a stack by themselves (PROVEN_ROWS, the first flat against the
    wall), or are all the wall cell was cut into (W["whole"]); else the first cell alone where it is flat against a wall that has layers (`layered`)."""
    count, flat = W["count"], W["flat"]
    two = (count >= 2) & (W["prism"] | (np.abs(W["grew"] - growth) <= GROWTH_TOL * growth))
    return np.where(two | flat & (count >= PROVEN_ROWS) | flat & layered & W["whole"], count, np.where(flat & layered, 1, 0))


def _climb(mesh: tuple, wall: np.ndarray, n_layers: int, rng: tuple[tuple[int, int], ...] | None, digit: float,
           cut: np.ndarray | None = None, known: np.ndarray | None = None) -> dict[str, np.ndarray]:
    """THE CLIMB OUT FROM THE WALL: from each face of `wall`, cell after cell straight out for as long as they can be one
    stack. Per face: its area, centre and normal, the cells gone through ("cells", "count" of them) and each one's height,
    the wall's own first cell ("first_cell", layer or not), how parallel its far face is to the wall ("first_par"), that
    face and its centre, whether that cell is flat against the wall ("flat") and all of them prisms ("prism"), the second
    step over the first ("grew") and the cell over a whole stack against its last layer ("top_jump", CFDREQ-910); whether the
    wall's own cell has a face across from it ("across"), and whether the climb went through every layer its face was `cut` into
    ("whole": _cut_into); how many cells from the wall on are `known` to be its layers ("sure": engines/layer_stacks), which are
    gone through however they stand."""
    owner, neigh, geo, _bnd, cstart, cf_face, nI = mesh
    depth, nf = min(MAX_STACK, n_layers + 2), len(wall)
    wc, wa = geo.of(wall)
    A = np.linalg.norm(wa, axis=1)
    n0 = wa / np.maximum(A, 1e-300)[:, None]             # out of the domain
    width = np.sqrt(A)
    count = np.zeros(nf, dtype=np.int64)
    heights = np.zeros((nf, depth))
    cells = np.full((nf, depth), -1, dtype=np.int32)
    first_cell = np.zeros(nf)
    first_par = np.zeros(nf)
    cur_cell = owner[wall].copy()
    cur_f = wall.astype(np.int64).copy()                  # the face entered through
    cur_c = wc.copy()                                     # centre of the face entered through
    prev_h = np.full(nf, np.inf)
    last, before = np.zeros((nf, 3)), np.zeros((nf, 3))   # the column's last two steps
    grew = np.full(nf, np.nan)
    flat, prism = np.zeros(nf, dtype=bool), np.ones(nf, dtype=bool)
    alive = np.ones(nf, dtype=bool)
    first_far = np.full(nf, -1, dtype=np.int64)          # the first cell's far face (CFDREQ-24)
    first_far_c = np.zeros((nf, 3))
    top_jump = np.full(nf, np.nan)
    across = np.zeros(nf, dtype=bool)
    cut = np.zeros(nf, dtype=np.int64) if cut is None else cut
    sure = np.zeros(nf, dtype=np.int64)
    for step in range(depth):
        if not alive.any():
            break
        idx = np.flatnonzero(alive)
        best_f, h, par, far_c, column = _step(owner, cstart, cf_face, geo, cur_cell[idx], cur_c[idx], n0[idx], cur_f[idx])
        c_now, over = cur_cell[idx], far_c - cur_c[idx]
        if step == 0:
            first_cell[idx] = np.maximum(h, 0.0)
            first_par[idx] = par
            first_far[idx], first_far_c[idx] = best_f, far_c
            across[idx] = column
        layer = column & (h > 0)
        if rng is not None:
            # LAD-cfd-tmp38: of the cells with a face across, those the extrusion made, and no other
            tri = layer = layer & _recorded(rng, c_now)
        else:
            # A PRISM WALKED TRIANGLE TO TRIANGLE IS A LAYER CELL however tall against its wall face, and however its top
            # leans where the wall bends: no fill makes triangular prisms, only the extrusion does
            tri = layer & ((cstart[c_now + 1] - cstart[c_now]) == 5) & ((geo.offs[best_f + 1] - geo.offs[best_f]) == 3)
            if step == 0:
                flat[idx] = layer & ((h < FLAT_RATIO * width[idx]) & (par > PARALLEL_COS) | tri)
            else:
                # (past the layers asked only a prism is one more)
                layer &= (h <= GROWTH_MAX * prev_h[idx]) & (tri | (step < n_layers) & _goes_on(
                    over, last[idx], before[idx] if step > 1 else None, digit))
                # (cfMesh's last layer is what is left of the wall cell; past it there is none)
                layer = np.where(cut[idx] > step + 1, layer, layer & (cut[idx] == 0) | (cut[idx] == step + 1)
                                 & (h >= (1.0 - GROWTH_TOL) * prev_h[idx]))
        if known is not None:
            mine = column & (h > 0) & (known[idx] == c_now[:, None]).any(axis=1)
            layer = layer | mine
            sure[idx[mine & (sure[idx] == step)]] += 1
        # CFDREQ-910: a whole stack (every layer asked) ends where the climb meets a cell that is no layer: its height
        # over the last layer's is the jump the fill starts with
        top = ~layer & (h > 0) & (count[idx] >= n_layers) & np.isfinite(prev_h[idx])
        top_jump[idx[top]] = h[top] / np.maximum(prev_h[idx[top]], 1e-300)
        hit = idx[layer]
        if step == 1:
            grew[hit] = np.linalg.norm(over[layer], axis=1) / np.maximum(np.linalg.norm(last[hit], axis=1), 1e-300)
        prism[hit] &= tri[layer]
        before[hit], last[hit] = last[hit], over[layer]
        cells[hit, step] = c_now[layer]
        count[hit] += 1
        heights[hit, step] = h[layer]
        prev_h[hit] = h[layer]
        go = layer & (best_f < nI)
        alive[idx[~go]] = False
        nxt = idx[go]
        bf = best_f[go]
        o, nb = owner[bf], neigh[bf]
        cur_cell[nxt] = np.where(o == cur_cell[nxt], nb, o)
        cur_f[nxt] = bf
        cur_c[nxt] = far_c[go]
    return {"area": A, "centre": wc, "normal": n0, "count": count, "heights": heights, "cells": cells,
            "first_cell": first_cell, "first_par": first_par, "first_far": first_far, "first_far_c": first_far_c,
            "flat": flat, "prism": prism, "grew": grew, "top_jump": top_jump, "across": across,
            "whole": (cut > 0) & (count == cut), "sure": sure}


def _wall_of(mesh: tuple, wall: np.ndarray, n_layers: int, digit: float) -> tuple[np.ndarray, np.ndarray]:
    """For each face of `wall`, of the wall it belongs to (its patch, whichever of its faces are asked about: a face has one
    count, on its own and with all the others): the growth its stacks share, NaN where they share none, and whether it has
    layers at all. Read on GROWTH_FACES of the patch, evenly spread, on the columns that start flat - PROVEN_ROWS cells or
    more, or two where none is taller. Where none start flat, on the others, when they stand on MOST of the wall and grow (a
    plain fill has cells of one height)."""
    growth, layered = np.full(len(wall), np.nan), np.zeros(len(wall), dtype=bool)
    patches = [(s, n) for s, n in mesh[3].values() if n] or [(int(wall.min()), int(wall.max() - wall.min()) + 1)]
    for start, n in patches:
        on = (wall >= start) & (wall < start + n)
        if not on.any():
            continue
        some = start + np.unique(np.linspace(0, n - 1, min(n, GROWTH_FACES)).astype(np.int64))
        C = _climb(mesh, some, n_layers, None, digit)
        A, count, grew, flat = C["area"], C["count"], C["grew"], C["flat"]
        most = MOST * float(A.sum())
        two = count >= 2
        k = flat & two
        if not k.any():
            k = two & (grew > 1.0 + GROWTH_TOL)
            k &= A[k].sum() >= most
        k &= count >= min(PROVEN_ROWS, int(count[k].max(initial=0)))
        g = stack_growth(grew[k], A[k])
        growth[on] = np.nan if g is None else g
        layered[on] = g is not None or A[flat].sum() >= most
    return growth, layered


def _walk(mesh: tuple, wall: np.ndarray, n_layers: int, rng: tuple[tuple[int, int], ...] | None,
          cut: np.ndarray | None = None, known: np.ndarray | None = None) -> dict[str, np.ndarray]:
    """THE LAYERS ON EACH FACE OF `wall`: _climb's figures, with "count" and the heights those of the layers only (_proven)."""
    digit = 0.0 if rng is not None else _last_digit(mesh[2].P)
    W = _climb(mesh, wall, n_layers, rng, digit, cut, known)
    if rng is None and n_layers > 1:
        W["count"] = np.maximum(_proven(W, *_wall_of(mesh, wall, n_layers, digit)), W["sure"])
        W["heights"][np.arange(W["heights"].shape[1])[None, :] >= W["count"][:, None]] = 0.0
        W["top_jump"][W["count"] < n_layers] = np.nan
    elif rng is None:
        none = ~W["flat"] & (W["sure"] == 0)
        W["count"] = np.where(none, 0, W["count"])
        W["heights"][none] = 0.0
        W["top_jump"][none] = np.nan
    return W


def _walked(m: dict, mesh: tuple, wall: np.ndarray, n_layers: int, rng: tuple[tuple[int, int], ...] | None,
            cut: np.ndarray | None = None, known: np.ndarray | None = None) -> dict[str, np.ndarray]:
    """_walk of `wall`; on a mesh held for several readers (cfd_cell_measures.read_once) a wall face is walked once - the
    view counts the layers patch by patch, then place by place."""
    from meshpipeline.engines import cfd_cell_measures as CM
    held: dict = CM.kept(m, f"walk of {n_layers}, {rng}", dict)
    ids = held.get("ids")
    if ids is not None and len(ids):
        row = np.minimum(np.searchsorted(ids, wall), len(ids) - 1)
        if np.array_equal(ids[row], wall):
            return {k: v[held["row"][row]] for k, v in held["walk"].items()}
    walk = _walk(mesh, wall, n_layers, rng, cut, known)
    row = np.argsort(wall, kind="stable")
    held.update(ids=wall[row], row=row, walk=walk)
    return walk


#: CFDREQ-22: the most cells a walk across a boundary layer counts (well past the 10 a resolved one is planned with)
BL_WALK_MAX = 40


def bl_cells(polymesh, patches, delta_m: float, *, met_at: float) -> tuple[dict, str]:
    """CFDREQ-22: THE CELLS ACROSS A BOUNDARY LAYER, COUNTED ON THE BUILT MESH. From every face of the wall
    `patches`, cell after cell straight out (each cell's far face along the wall's normal, the walk census() makes
    up a layer stack) - layer cells and core cells alike - the whole cells under `delta_m` and the share of the one
    its edge cuts; a walk that meets another boundary first counts what it crossed. Summed over the patches by area:
    ({"bl_delta_m", "bl_cells_median", "bl_cells_p10", "bl_area_met_pct" (the share of the wall with at least
    `met_at` cells across), "bl_faces"}, "") - or ({}, why) when the mesh cannot be read or has no such wall."""
    delta = float(delta_m)
    if not delta > 0.0:
        return {}, "no boundary layer thickness"
    mesh, why = _read_mesh(polymesh)
    if mesh is None:
        return {}, why
    owner, neigh, geo, bnd, cstart, cf_face, nI = mesh
    ks, As = [], []
    for name in patches:
        if name not in bnd or bnd[name][1] == 0:
            continue
        s0, nf = bnd[name]
        wall = np.arange(s0, s0 + nf)
        wc, wa = geo.of(wall)
        A = np.linalg.norm(wa, axis=1)
        n0 = wa / np.maximum(A, 1e-300)[:, None]             # out of the domain
        k, z = np.zeros(nf), np.zeros(nf)
        cur_cell, cur_c = owner[wall].copy(), wc.copy()
        alive = np.ones(nf, dtype=bool)
        for _ in range(BL_WALK_MAX):
            if not alive.any():
                break
            idx = np.flatnonzero(alive)
            # RUN-17: the same step as the census's own (_far_face), a block of cells at a time
            best_f, h, _par, far_c = _far_face(owner, cstart, cf_face, geo, cur_cell[idx], cur_c[idx], n0[idx])
            step = h > 0
            reach = step & (z[idx] + h >= delta)
            k[idx] += np.where(reach, (delta - z[idx]) / np.maximum(h, 1e-300), np.where(step, 1.0, 0.0))
            z[idx] += np.where(step, h, 0.0)
            go = step & ~reach & (best_f < nI)
            alive[idx[~go]] = False
            nxt, bf = idx[go], best_f[go]
            o, nb = owner[bf], neigh[bf]
            cur_cell[nxt] = np.where(o == cur_cell[nxt], nb, o)
            cur_c[nxt] = far_c[go]
        ks.append(k)
        As.append(A)
    if not ks:
        return {}, "no wall faces"
    k, A = np.concatenate(ks), np.concatenate(As)
    total = float(A.sum()) or 1.0
    return {"bl_delta_m": delta, "bl_cells_median": round(float(_median(k, A) or 0.0), 2),
            "bl_cells_p10": round(float(_quantile(k, A, 0.10) or 0.0), 2),
            "bl_area_met_pct": round(float(100.0 * A[k >= float(met_at)].sum() / total), 2),
            "bl_faces": int(len(k))}, ""


#: the plans the hex core and Netgen build from, with their keys for (the layers, the first one's height, the growth)
SPECS = (("bodyfit_spec.json", ("layers", "first_m", "layer_growth")), ("netgen_spec.json", ("layers", "first_layer_m", "growth")))
#: the layers and the growth in the other meshers' dictionaries (the first height: PLANNED_FIRST_IN)
DICTS = (("system/meshDict", ("nLayers", "thicknessRatio")), ("system/snappyHexMeshDict", ("nSurfaceLayers", "expansionRatio")))


def _spec_value(ws: Path, which: int) -> float | None:
    """One of SPECS' three from the plan the case was built from; None with no such plan or none above 0."""
    import json
    for name, keys in SPECS:
        try:
            v = float(json.loads((ws / name).read_text())[keys[which]] or 0.0)
        except (OSError, ValueError, TypeError, KeyError):
            continue
        return v if v > 0.0 else None
    return None


def _dict_value(ws: Path, which: int) -> float | None:
    """One of DICTS' two from the mesher's dictionary: the largest, if several."""
    for rel, keys in DICTS:
        try:
            text = (ws / rel).read_text(errors="replace")
        except OSError:
            continue
        if re.search(r"\baddLayers\s+(false|no|off)\s*;", text):
            return None
        found = [float(v) for v in re.findall(rf"\b{keys[which]}\s+(\d+(?:\.\d+)?)\s*;", text)]
        return max(found, default=0.0) or None
    return None


def wall_visc_of(workspace) -> float | None:
    """The wall's viscous length in metres the hex core's plan was sized on, or None."""
    import json
    try:
        v = float(json.loads((Path(workspace) / SPECS[0][0]).read_text()).get("wall_visc_m") or 0.0)
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    return v if v > 0.0 else None


def planned_growth_of(workspace) -> float | None:
    """The growth from one layer to the next the mesher was given, or None."""
    ws = Path(workspace)
    return _spec_value(ws, 2) or _dict_value(ws, 1)


#: where each mesher's case carries the first layer height it was given, and the key (CFDREQ-6's reading too)
PLANNED_FIRST_IN = (("system/snappyHexMeshDict", "firstLayerThickness"), ("system/meshDict", "maxFirstLayerThickness"))


#: CFDREQ-33: the comment a relative snappyHexMesh stack sized on the plain wall cell carries in its dictionary
#: (cfd_requirements writes it): "/* plainWallCell <metres>; */" - the cell its firstLayerThickness is a share of
PLAIN_CELL_KEY = "plainWallCell"


def planned_plain_cell_of(workspace) -> float | None:
    """CFDREQ-33: the plain wall cell (metres) a relative snappyHexMesh stack was sized on, or None (an absolute
    stack, another mesher, or a relative stack the plan did not size on a height)."""
    try:
        text = (Path(workspace) / "system" / "snappyHexMeshDict").read_text(errors="replace")
    except OSError:
        return None
    if not re.search(r"relativeSizes\s+(true|on|yes)\s*;", text):
        return None
    m = re.search(rf"\b{PLAIN_CELL_KEY}\s+([-+\d.eE]+)\s*;", text)
    try:
        v = float(m.group(1)) if m else 0.0
    except ValueError:
        return None
    return v if v > 0.0 else None


def plain_wall_cell_of(workspace) -> float | None:
    """CFDREQ-52: the plain wall cell (metres) the plan sized the wall on - a relative stack's (planned_plain_cell_of),
    else the thin-body plan's record (both engines), else snappyHexMesh's relativeOnRetry note; None unknown."""
    got = planned_plain_cell_of(workspace)
    if got:
        return got
    import json as _json
    try:
        rec = _json.loads((Path(workspace) / "thin_regions.json").read_text())
        v = float(rec.get("wall_cell_m") or 0.0) if isinstance(rec, dict) else 0.0
        if v > 0.0:
            return v
    except (OSError, ValueError, TypeError):
        pass
    try:
        text = (Path(workspace) / "system" / "snappyHexMeshDict").read_text(errors="replace")
    except OSError:
        return None
    m = re.search(r"relativeOnRetry\s+([-+\d.eE]+)\s*;", text)
    try:
        v = float(m.group(1)) if m else 0.0
    except ValueError:
        return None
    return v if v > 0.0 else None


def planned_first_of(workspace) -> float | None:
    """The first layer height the mesher's dictionary was given (metres), or None when it was given none. A
    snappyHexMesh case with relativeSizes on reads None (its height is a share of each cell, not a height) -
    unless the plan sized it on a plain wall cell (CFDREQ-33): then the height on that cell, the share times it. The
    hex core and Netgen keep it in their plan (SPECS)."""
    ws = Path(workspace)
    if planned := _spec_value(ws, 1):
        return planned
    for rel, key in PLANNED_FIRST_IN:
        try:
            text = (ws / rel).read_text(errors="replace")
        except OSError:
            continue
        plain = None
        if key == "firstLayerThickness" and re.search(r"relativeSizes\s+(true|on|yes)\s*;", text):
            plain = planned_plain_cell_of(ws)
            if plain is None:
                return None
        m = re.search(rf"\b{key}\s+([-+\d.eE]+)\s*;", text)
        if m:
            try:
                v = float(m.group(1)) * (plain or 1.0)
            except ValueError:
                return None
            return v if v > 0.0 else None
    return None


#: CFDREQ-910 (placeholder id): the median jump from a whole stack's last layer to the cell over it past which the result
#: warns. The CFD board's last-layer-to-core band starts at 0.3 by cell volume; by height a tetrahedron over a triangle
#: of side a is 0.82 a high and the hex core's stack aims its last layer at 0.15 a (plan.TOP_MIN_REL), a jump of 5.4 -
#: so past 5 the stack stops short of what the plan itself aims at (lab, 3 Dec: 5 layers from 0.05 mm typed on the
#: straight pipe end near 0.1 mm under 3.3 mm cells, about 30 times)
CORE_JUMP_WARN = 5.0
# LAD-cfd-tmp5: one measure for the jump (core_jump's middle value), foreseen by the plan, judged by the verdict


def core_jump(per: dict) -> dict:
    """CFDREQ-910: {median, p95, worst, area_pct} of the jump from a whole stack's last layer to the cell over it, over
    every wall patch of census() (median and p95 area-weighted by patch, worst the largest), plus "words" - a plain
    warning when the median is past CORE_JUMP_WARN. {} when no whole stack was measured."""
    rows = [v for v in (per or {}).values() if isinstance(v, dict) and v.get("core_jump_median") is not None]
    if not rows:
        return {}
    w = np.array([float(v["area_m2"]) * float(v.get("core_jump_area") or 0.0) for v in rows])
    if w.sum() <= 0:
        return {}
    med = float(np.dot(w, [float(v["core_jump_median"]) for v in rows]) / w.sum())
    p95 = float(np.dot(w, [float(v["core_jump_p95"]) for v in rows]) / w.sum())
    worst = max(float(v["core_jump_max"]) for v in rows)
    area = sum(float(v["area_m2"]) for v in (per or {}).values() if isinstance(v, dict) and v.get("area_m2")) or 1.0
    out = {"median": round(med, 1), "p95": round(p95, 1), "worst": round(worst, 1),
           "area_pct": round(100.0 * float(w.sum()) / area, 1), "warn_above": CORE_JUMP_WARN, "rule": "CFDREQ-910"}
    if med > CORE_JUMP_WARN:
        # LAD-cfd-tmp5: ONE FIGURE, SAID AS WHAT IT IS - the cell just above the last layer, its height over the last
        # layer's, the middle value over the wall (the worst is kept in the record, never said beside it)
        out["words"] = (f"The cells just above the wall layers are about {med:.0f} times the last layer's height "
                        f"(the middle value over the wall). A jump over {CORE_JUMP_WARN:g} times can spoil the flow "
                        "near the wall: use more layers or a larger growth so the last layer ends closer to the cell "
                        "size.")
    return out


#: two heights are told as the same number (three digits) down to this share of the larger
TOLD_SAME = 0.995


def _stack_over(rows: list, planned_m: float) -> dict:
    """LAD-cfd-tmp40: from census()'s stack_all_q_m (each patch's whole-stack height at even steps of its area): the
    middle height built over the walls (bare counted 0), the share of the wall at least half `planned_m` tall, and the
    share where it stands lower than `planned_m` (lower as the figures are told, in three digits: no bar of ours)."""
    hs, ws = [], []
    for v in rows:
        q = v.get("stack_all_q_m")
        if not isinstance(q, list) or len(q) < 2 or any(x is None for x in q):
            return {}
        # each step of the patch's area stands at the height between its two ends
        steps = len(q) - 1
        hs += [0.5 * (float(q[i]) + float(q[i + 1])) for i in range(steps)]
        ws += [float(v["area_m2"]) / steps] * steps
    h, w = np.asarray(hs), np.asarray(ws)
    o = np.argsort(h)
    c = np.cumsum(w[o]) / max(float(w.sum()), 1e-300)
    return {"stack_planned_m": float(planned_m),
            "stack_built_p50_m": float(h[o][min(len(o) - 1, int(np.searchsorted(c, 0.5)))]),
            "stack_half_height_pct": round(100.0 * float(w[h >= 0.5 * planned_m].sum()) / max(float(w.sum()), 1e-300), 1),
            "stack_lower_pct": round(100.0 * float(w[h < TOLD_SAME * planned_m].sum()) / max(float(w.sum()), 1e-300), 1)}


def built_layers(per: dict, n_layers: int, asked: int | None = None, planned_stack_m: float | None = None) -> dict:
    """LAD-cfd-tmp39: the layers BUILT, over every wall patch of census(), the way the stack is reported: {asked (the
    user's count, else the plan's), aimed (`n_layers`, the count the mesher was given), the middle count built by wall
    area (median_built), the share of the wall with at least half the asked (half_area_pct, half rounded up), the
    share with all the ASKED (full_area_pct, LAY-tmp1: 0 when fewer were aimed), the share with all the aimed
    (full_aimed_area_pct), how the cells were told (basis)}; with `planned_stack_m` (LAD-cfd-tmp40)
    the stack's height too (_stack_over). {} when nothing was measured."""
    rows = [v for v in (per or {}).values() if isinstance(v, dict) and v.get("area_m2") and v.get("layers_by_area")]
    n = int(n_layers)
    if not rows or n <= 0:
        return {}
    want = int(asked) if asked and int(asked) > 0 else n
    area: dict[int, float] = {}
    for v in rows:
        for k, sh in v["layers_by_area"].items():
            area[int(k)] = area.get(int(k), 0.0) + float(sh) * float(v["area_m2"])
    tot = sum(area.values())
    if tot <= 0:
        return {}
    ks = sorted(area)
    acc, med = 0.0, ks[-1]
    for k in ks:
        acc += area[k]
        if acc >= 0.5 * tot:
            med = k
            break
    half = (want + 1) // 2
    bases = {str(v.get("layer_count_basis") or "shape") for v in rows}
    out = {"rule": "LAD-cfd-tmp39", "asked": want, "aimed": n, "median_built": int(min(med, n)), "half_of_asked": half,
           # a count over the aimed is not counted (the census stops there): half of an ask past it is never met
           "half_area_pct": (round(100.0 * sum(a for k, a in area.items() if k >= half) / tot, 2) if half <= n
                             else 0.0),
           # LAY-tmp1: ONE full stack - every ASKED layer (none where fewer were aimed); every aimed one said apart
           "full_area_pct": (round(100.0 * sum(a for k, a in area.items() if k >= want) / tot, 2) if want <= n
                             else 0.0),
           "full_aimed_area_pct": round(100.0 * sum(a for k, a in area.items() if k >= n) / tot, 2),
           "basis": bases.pop() if len(bases) == 1 else "mixed"}
    if planned_stack_m and planned_stack_m > 0:
        out.update(_stack_over(rows, float(planned_stack_m)))
    return out


def height_quality(per: dict) -> dict:
    """CFDREQ-14: the quality record's figures for the wall's first cell against the planned first layer, from
    census() with a plan: the first cell (median), the plan, their ratio, the share of the wall at the plan and the
    layers asked that stand on such a first layer (layer_coverage_at_plan_pct - the height's own figure, never the
    count's). Without a plan: the first cell and the first layer as built."""
    s = wall_summary(per)
    if "planned_first_m" not in s:
        return {**{k: v for k, v in (("layer_first_cell_m", s.get("first_cell_m")),) if v is not None},
                **first_layer_quality(per)}
    out = {**first_layer_quality(per), "layer_first_planned_m": s["planned_first_m"],
           "layer_area_at_plan_pct": s["area_at_plan_pct"], "layer_coverage_at_plan_pct": s["coverage_at_plan_pct"]}
    if s.get("area_full_at_plan_pct") is not None:
        out["layer_area_full_at_plan_pct"] = s["area_full_at_plan_pct"]
    if s.get("first_cell_m") is not None:
        out["layer_first_cell_m"] = s["first_cell_m"]
        out["layer_first_vs_plan"] = s.get("first_vs_plan")
    for k in ("area_first_at_plan_pct", "area_under_jump_pct", "next_over_first", "area_at_ask_pct",
              "plain_area_pct", "plain_first_vs_ask", "finer_area_pct", "finer_first_vs_ask", "under_ask_area_pct",
              "under_first_vs_ask", "over_ask_area_pct", "over_first_vs_ask", "area_treated_pct",
              "small_cells_area_pct", "small_first_vs_ask", "miss_thick_area_pct", "miss_thin_area_pct",
              "miss_plain_small_area_pct"):
        if s.get(k) is not None:
            out[f"layer_{k}"] = s[k]
    return out


def wall_summary(per: dict) -> dict:
    """The figures of census() over all its wall patches, weighted by area: the
    first cell (median of the patches' medians by area), and, with a plan, the share of the wall at it,
    the coverage there and the first cell over the plan. {} when nothing was measured."""
    rows = [v for v in (per or {}).values() if isinstance(v, dict) and v.get("area_m2")]
    if not rows:
        return {}
    area = sum(float(v["area_m2"]) for v in rows) or 1.0
    meds = [v for v in rows if v.get("first_cell_m") is not None]
    out: dict = {}
    if meds:
        meds.sort(key=lambda v: float(v["first_cell_m"]))
        c, half = 0.0, 0.5 * sum(float(v["area_m2"]) for v in meds)
        for v in meds:
            c += float(v["area_m2"])
            if c >= half:
                out["first_cell_m"] = float(v["first_cell_m"])
                break
    planned = [v for v in rows if v.get("planned_first_m")]
    if planned:
        p = float(planned[0]["planned_first_m"])
        out["planned_first_m"] = p
        out["area_at_plan_pct"] = round(100.0 * sum(float(v.get("area_at_plan") or 0.0) * float(v["area_m2"])
                                                    for v in planned) / area, 2)
        out["coverage_at_plan_pct"] = round(sum(float(v.get("coverage_at_plan_pct") or 0.0) * float(v["area_m2"])
                                                for v in planned) / area, 2)
        if all("area_full_at_plan" in v for v in planned):
            out["area_full_at_plan_pct"] = round(100.0 * sum(float(v["area_full_at_plan"]) * float(v["area_m2"])
                                                             for v in planned) / area, 2)
        if out.get("first_cell_m") is not None:
            out["first_vs_plan"] = round(out["first_cell_m"] / p, 2)
        # CFDREQ-24: the wall share at the planned height with no jump to the cell above, the share under one, and
        # the cell above over the first cell (the largest patch's median)
        if all("area_at_ask" in v for v in planned):
            out["area_at_ask_pct"] = round(100.0 * sum(float(v["area_at_ask"]) * float(v["area_m2"])
                                                       for v in planned) / area, 2)
        if all("area_treated" in v for v in planned):
            out["area_treated_pct"] = round(100.0 * sum(float(v["area_treated"]) * float(v["area_m2"])
                                                        for v in planned) / area, 2)
            for k in ("miss_thick_area", "miss_thin_area", "miss_plain_small_area"):
                out[f"{k}_pct"] = round(100.0 * sum(float(v.get(k) or 0.0) * float(v["area_m2"]) for v in planned)
                                        / area, 2)
        for tag, key in (("plain", "plain_area"), ("finer", "finer_area"), ("under", "under_ask_area"),
                         ("over", "over_ask_area"), ("small", "small_cells_area")):
            have = [v for v in planned if v.get(key) is not None]
            if have:
                a = sum(float(v[key]) * float(v["area_m2"]) for v in have)
                out[f"{key}_pct"] = round(100.0 * a / area, 2)
                big = max(have, key=lambda v: float(v[key]) * float(v["area_m2"]))
                out[f"{tag}_first_vs_ask"] = big.get(f"{tag}_first_vs_ask")
        if all("area_first_at_plan" in v for v in planned):
            for k in ("area_first_at_plan", "area_under_jump"):
                out[f"{k}_pct"] = round(100.0 * sum(float(v.get(k) or 0.0) * float(v["area_m2"])
                                                    for v in planned) / area, 2)
            ratios = [v for v in planned if v.get("next_over_first") is not None]
            if ratios:
                out["next_over_first"] = float(max(ratios, key=lambda v: float(v["area_m2"]))["next_over_first"])
    return out


_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
          "nine": 9, "ten": 10, "twelve": 12, "fifteen": 15, "twenty": 20}
_NUM = r"\b(\d{1,2}|" + "|".join(_WORDS) + r")"
#: a layer word near a bare "N layers": only then is it a near-wall layer count
_LAYER_CONTEXT = re.compile(r"prism|boundary|inflation|near[- ]wall|y\+|\bwall", re.I)
_STATED = (
    # "5 prism layers", "five boundary layers", "10 inflation layers", "5 near-wall layers"
    # "5 prism boundary layers", "five wall boundary layers": up to three layer words in a row
    re.compile(_NUM + r"\s+(?:(?:prism(?:atic)?|boundary|inflation|near[- ]wall|wall)[\s-]*){1,3}"
               r"layers?\b", re.I),
    # "5 layers" - counted only with a layer word around it
    re.compile(_NUM + r"\s+layers\b", re.I),
    # "n_layers = 5", "nLayers 5"
    re.compile(r"\bn_?layers\s*[:=]?\s*(\d{1,2})\b", re.I),
)


def stated_layers(text: str) -> int:
    """The number of near-wall layers a request states ("Resolve the near-wall flow with 5 prism
    layers"), or 0 when it states none. The largest stated count wins: a request that asks for
    "5 prism layers" is not met by 2."""
    text = str(text or "")
    found: list[int] = []
    for i, rx in enumerate(_STATED):
        for m in rx.finditer(text):
            if i == 1 and not _LAYER_CONTEXT.search(text[max(0, m.start() - 80):m.end() + 80]):
                continue
            tok = m.group(1).lower()
            n = _WORDS[tok] if tok in _WORDS else int(tok)
            if 0 < n <= 50:
                found.append(n)
    return max(found) if found else 0


def _opus_case(ws: Path) -> bool:
    """The case is Opus's: its delivery mark (engines/cfd_engineer.is_engineer_cfd), or the run's request is the fixed
    engineer request every Opus run is dispatched with (agents/intake/approval.ENGINEER_REQUEST) - so the mark not
    written yet at finalize still reads Opus's. An owner that cannot be read is Opus's (wave 5 decision 2, wave 12
    decision 6): no regex reads the request of a case whose owner is unknown. Never raises."""
    try:
        from meshpipeline.engines.cfd_engineer import is_engineer_cfd
        if is_engineer_cfd(ws):
            return True
        from meshpipeline.agents.intake.approval import ENGINEER_REQUEST
        from meshpipeline.engines.workspace_facts import read_request_txt
        return read_request_txt(ws).strip().startswith(ENGINEER_REQUEST)
    except Exception:  # noqa: BLE001 - unknown: Opus's (no request words read)
        return True


def requested_layers_for(workspace) -> tuple[int, int, int]:
    """(target, stated in the request, written for the mesher) for a finished case of any mesher that makes layers. The
    target is the request's count when it states one, else the mesher's own plan or dictionary: what the user asked for
    is what the delivered layers are measured against."""
    from meshpipeline.engines.workspace_facts import read_request_txt

    ws = Path(workspace)
    # (contracts R1, wave 9: ON OPUS'S CASE the user's words in request.txt are never read by these regexes - Opus read
    # them and set its own layers; stated 0. cfd.md R10: every hex core run is Opus's)
    stated = 0 if (ws / SPECS[0][0]).exists() or _opus_case(ws) else stated_layers(read_request_txt(ws))
    planned = any((ws / name).exists() for name, _keys in SPECS)
    written = int((_spec_value(ws, 0) if planned else _dict_value(ws, 0)) or 0)
    return (stated or written), stated, written


__all__ = ["ASK_BAND", "CORE_JUMP_WARN", "GROWTH_MAX", "LAYER_CELLS_FILE", "PLAIN_CELL_KEY", "PLANNED_FIRST_IN",
           "PLAN_FIRST_TOL", "body_walls_of", "built_layers", "census", "columns", "core_jump", "extruded_layer_cells",
           "height_quality", "planned_first_of", "planned_growth_of", "planned_plain_cell_of", "requested_layers_for",
           "stated_layers", "wall_summary", "wall_visc_of"]
