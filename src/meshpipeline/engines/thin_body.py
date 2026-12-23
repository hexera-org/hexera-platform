# Responsibility: An external body's THIN PARTS get cells of their own size (docs/RULES.md CFDREQ-43, CFDREQ-44): find, on the staged wall, the regions thinner than a few wall cells (a wing, a fin, a blade, a strut, a trailing edge), give each its own refinement - about CELLS_ACROSS cells across its own local thickness, in a band round its own faces - and, when the one-job cell limit binds, give up cells where the part is thickest first.
# Owns: the regions, their levels, what they cost, how they are held to the cell limit and the plain words said about it; the thin faces written per level for the engines; the plan's record beside the case (FILE).
# Boundaries: measurement and planning only - each engine writes its own refinement from the plan (snappyHexMesh: a distance refinement round each level's surface; cfMesh: a surfaceMeshRefinement entry per level). It reads the shared thickness probe (cad/thin_features); it knows no part names and no part classes.
# Collaborates with: engines/snappy/snappy_runner.render_snappy_case, engines/cfmesh/cfmesh_runner.render_cfmesh_case (the callers), engines/thin_need (what a size asked would lose), cad/thin_features (measure_from_triangles, real_thickness, _cluster_boxes), cad/stl_io (write_stl_binary).
"""THIN PARTS OF AN EXTERNAL BODY, MESHED AT THEIR OWN SIZE.

The wall cell of an external body is chosen from its area, its length and the cell budget. None of
those sees a wing a few millimetres thick: a 1.3 m flying wing came out with 36 mm wall cells, about
25 along the body, the wings stair-stepped and up to 63 mm off the CAD. Making the WHOLE wall as fine
as the thinnest part needs spends the budget on the thick parts too, so the refinement is local:

  * the probe (cad/thin_features) reads every wall triangle's local thickness: the distance to the
    facing surface across it, made real (both faces agree; faces lying on each other are no thickness);
  * the triangles thinner than CELLS_ACROSS wall cells are grouped into compact regions (the internal
    plan's clusters), each face takes the levels for about CELLS_ACROSS cells across ITS OWN
    thickness, and a cluster is split by level - a region's thin tail is a region of its own
    (CFDREQ-53; one level on a region's 25th percentile left its thinner quarter under 2 across);
  * the plan says its cells across as the CAD check reads them (thin5_reading, shared with
    engines/cad_fidelity): the thinnest 5% of the wall, each face over the cell the plan gives it;
  * the refinement hugs the thin faces themselves: each level's faces are written as a surface of their
    own and the engine refines the cells within BAND_CELLS of them (snappyHexMesh's distance refinement,
    cfMesh's surfaceMeshRefinement) - the same device a size on picked faces uses (CFDREQ-34). A box
    round a trailing edge would refine the air round it whole: on an 840 mm wing the boxes priced at
    195 M cells, the band at a fraction of it;
  * a knife edge (a trailing edge closing to nothing) never drives the size to zero: no face goes past
    MAX_LEVEL_BUMP, so the edge is meshed at the cells of the wedge's thinnest strip beside it
    (CFDREQ-44, amended by CFDREQ-53);
  * where the wall's size was ASKED, it stands: only what cells of that size would lose goes finer, and only as fine as it
    takes to keep it (engines/thin_need), be it a thin part or a narrow groove or hole in one body. The rules above are for a size of our own;
  * the regions are priced (CELLS_PER_FACE cells per face they add, and the layers on them) and held to
    the cells left under the one-job limit: a level is given up where the part is THICKEST first, the
    thinnest last; a region that keeps no level is dropped, the thickest first.
"""
from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

RULE_REGIONS = "CFDREQ-43"
RULE_EDGES = "CFDREQ-44"
#: cells a thin region gets across its own local thickness - the CAD check's own bar (VER-22,
#: cad_fidelity.THIN_CELLS_ACROSS_MIN): 4 spent the whole one-job budget on nearly every thin body (a 173 mm wing
#: 1.5 M -> 7.4 M cells and 82 minutes a pass; a 1.3 m drone 6.7 M cells, three passes of 18-21 minutes)
CELLS_ACROSS = 2.0
#: the reading a region is sized on: this area-weighted percentile of its faces' thickness (a wedge thins to
#: its edge - its thinnest reading is the edge, not the part)
REGION_PERCENTILE = 25.0
#: CFDREQ-47: cfMesh's bands cost this many times the CELLS_PER_FACE estimate - its octree refines a thicker shell
#: than snappyHexMesh's distance band and grades 2:1 out of it. Measured on the lab's cfMesh meshes (cells with the
#: bands less cells without them, over the plan's band cells): abc 00054680 1.26 (levels 1-4), 00046824 1.62 (levels
#: 3-4) and, on its full-rule retry, 1.87 (levels 1-4: 3.69 M planned, the mesh came to 9.24 M over the 8 M limit)
CFMESH_BAND_SCALE = 1.9
#: CFDREQ-49: snappyHexMesh's bands, measured the same way on the lab's snappyHexMesh meshes: abc 00111789 0.72,
#: 00046824 0.83, 00054680 1.00, 00116175 1.14 (each against the same body without bands), 00049962 1.20 (its two
#: attempts, 1.23 M and 6.00 M planned) and the aircraft of 30 Nov 0.82 (1.58 M and 6.26 M planned, 4.88 M and 8.73 M
#: built). Priced at the highest, so a plan that fits by its price fits as built.
SNAPPY_BAND_SCALE = 1.2
#: the most levels a region is refined past the wall (each halves the cell: 16 times finer at 4)
MAX_LEVEL_BUMP = 4
#: the refinement reaches this many of the region's own cells off its faces (CFDREQ-34's picked-face band)
BAND_CELLS = 3.0
#: cells per face a band adds, before layers (CFDREQ-36's measured cfMesh band, CFMESH_PICKED_BAND_CELLS)
CELLS_PER_FACE = 7.5
#: grouping grid: this many wall cells (cad/thin_features._cluster_boxes, as the internal plan groups them)
BIN_CELLS = 3.0
#: the most regions one plan grades (the grid is made coarser past it)
MAX_REGIONS = 256
#: a triangle this near a face with a size of its own, in wall cells, is that face's (two tessellations of one face)
ON_THE_FACE = 0.05
#: the plan's record beside the case; the surfaces it writes, per level
FILE = "thin_regions.json"
SURFACE_PREFIX = "thin_level"


#: CFDREQ-53: each face is sized on its own thickness and the plan says its cells across the way the CAD check reads
#: them (thin5_reading, shared with engines/cad_fidelity, VER-22)
RULE_READING = "CFDREQ-53"

#: CFDREQ-tmp21: ONE LEVEL PER PANEL. Each face's thickness reading is the area-weighted median of the readings within
#: SMOOTH_CELLS wall cells of it before it sets a level. The probe reads each triangle on its own, and on a skin whose
#: thickness sits near a level's cut-off (or a noisy wrapped skin) neighbouring triangles land either side of it: the
#: hull of 4 Dec showed scattered blotches one level finer over smooth panels. A level grows a band BAND_CELLS deep,
#: so that is the neighbourhood: a real thin part wider than it keeps its level, a lone triangle takes its neighbours'.
SMOOTH_CELLS = 3.0
SMOOTH_NEIGHBOURS = 24
SMOOTH_SPREAD = 0.25
#: the share of the wall's area the reading is taken on: its thinnest 5%
THIN5_SHARE = 0.05


def thin5_reading(thickness, weight, cell=None) -> dict:
    """VER-22's reading, ONE definition for the CAD check (engines/cad_fidelity, on the built mesh's cells) and the
    thin plan (ThinPlan.reading, on the planned cells): over the thinnest THIN5_SHARE of the area (`weight`, every
    point or face - those with no thickness, inf, count in the area), each one's thickness over its `cell`, their
    area-weighted median. {"cad_thin5_m": the thickness at THIN5_SHARE} and, with the cells, {"thin5_m": the
    area-weighted median thickness of that share, "cells_across": the median cells across, "cell_m": the cell there}.
    A knife edge (thickness going to nothing) is one point of that share, never the whole of it."""
    t5 = np.asarray(thickness, dtype=float)
    w = np.asarray(weight, dtype=float)
    out: dict = {}
    if not len(t5) or len(w) != len(t5):
        return out
    o = np.argsort(t5)
    w5 = w[o]
    cum = np.cumsum(w5) / max(float(w5.sum()), 1e-300)
    k5 = int(np.searchsorted(cum, THIN5_SHARE))
    v = float(t5[o][min(k5, len(o) - 1)])
    if np.isfinite(v):
        out["cad_thin5_m"] = v
    if cell is None or len(cell) != len(t5):
        return out
    c = np.asarray(cell, dtype=float)
    sel = o[: max(1, k5 + 1)]
    sel = sel[np.isfinite(t5[sel]) & (w[sel] > 0)]
    if not len(sel):
        return out
    across = t5[sel] / np.maximum(c[sel], 1e-300)
    ws = w[sel]
    oo = np.argsort(across)
    cw = np.cumsum(ws[oo]) / max(float(ws.sum()), 1e-300)
    mid = int(oo[min(int(np.searchsorted(cw, 0.5)), len(oo) - 1)])
    oo_t = np.argsort(t5[sel])
    cw_t = np.cumsum(ws[oo_t]) / max(float(ws.sum()), 1e-300)
    out["thin5_m"] = float(t5[sel][oo_t[min(int(np.searchsorted(cw_t, 0.5)), len(oo_t) - 1)]])
    out["cells_across"] = float(across[mid])
    out["cell_m"] = float(c[sel][mid])
    return out


@dataclass
class Region:
    lo: list
    hi: list
    thickness_m: float
    need: int                 # levels past the wall for CELLS_ACROSS across
    bump: int                 # levels given (0 = dropped)
    area_m2: float
    ids: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64), repr=False)
    #: the engine's own measured cells per band face over CELLS_PER_FACE (CFMESH_BAND_SCALE; snappyHexMesh 1)
    scale: float = 1.0

    def cell_m(self, wall_cell: float) -> float:
        return wall_cell / 2.0 ** self.bump

    def cost(self, wall_cell: float, n_layers: int, bump: int | None = None) -> float:
        b = self.bump if bump is None else bump
        if b <= 0:
            return 0.0
        h = wall_cell / 2.0 ** b
        return (self.scale * (CELLS_PER_FACE + max(0, int(n_layers))) * self.area_m2
                * (1.0 / h ** 2 - 1.0 / wall_cell ** 2))


@dataclass
class ThinPlan:
    wall_cell: float
    regions: list[Region] = field(default_factory=list)
    budget: float = 0.0
    n_layers: int = 0
    knife_triangles: int = 0
    tris: np.ndarray | None = field(default=None, repr=False)
    #: every wall face's thickness (inf where the probe reads none) and area: the CAD check's own reading is taken on
    #: them (reading)
    thick: np.ndarray | None = field(default=None, repr=False)
    area: np.ndarray | None = field(default=None, repr=False)
    #: the wall's size was asked: only what it would lose goes finer (engines/thin_need)
    asked: bool = False
    #: ...each face's own reading there: how thick the part is, or, where `gap`, how wide the groove or hole in it
    width: np.ndarray | None = None
    gap: np.ndarray | None = None

    @property
    def kept(self) -> list[Region]:
        return [r for r in self.regions if r.bump > 0]

    def face_cells(self) -> np.ndarray | None:
        """The cell the plan gives each wall face: the wall cell, halved once per level of the finest kept region
        the face is in."""
        if self.thick is None:
            return None
        lvl = np.zeros(len(self.thick), dtype=int)
        for r in self.kept:
            if len(r.ids):
                lvl[r.ids] = np.maximum(lvl[r.ids], int(r.bump))
        return self.wall_cell / 2.0 ** lvl

    def reading(self) -> dict:
        """CFDREQ-53: the CAD check's reading (VER-22, thin5_reading) taken on the plan - the thinnest THIN5_SHARE of
        the wall's area, each face's thickness over the cell the plan gives it - so what the plan says and what the
        check reads on the built mesh cannot disagree by their definition. {} without the faces."""
        cells = self.face_cells()
        if cells is None or self.area is None:
            return {}
        return thin5_reading(self.thick, self.area, cells)

    @property
    def cells(self) -> float:
        return sum(r.cost(self.wall_cell, self.n_layers) for r in self.regions)

    @property
    def full_cells(self) -> float:
        return sum(r.cost(self.wall_cell, self.n_layers, r.need) for r in self.regions)

    @property
    def held(self) -> bool:
        return any(r.bump < r.need for r in self.regions)

    def thinnest(self) -> Region | None:
        return min(self.regions, key=lambda r: r.thickness_m) if self.regions else None

    def thinnest_m(self) -> float | None:
        """The thickness of the thinnest part as the CAD check reads it (its thinnest 5%, reading); the thinnest
        region's own reading without the faces."""
        v = self.reading().get("thin5_m")
        if v is not None:
            return float(v)
        r = self.thinnest()
        return None if r is None else r.thickness_m

    def across_at_thinnest(self) -> float | None:
        """The cells across the thinnest part as the CAD check reads them (reading); the thinnest region's own
        without the faces."""
        v = self.reading().get("cells_across")
        if v is not None:
            return float(v)
        r = self.thinnest()
        return None if r is None else r.thickness_m / (self.wall_cell / 2.0 ** max(0, r.bump))

    def note(self, *, base_cells: float | None = None, limit: float | None = None) -> str:
        """The plain line: what the thin parts got, and - when the cell limit held them - what the full rule needs."""
        if self.asked:
            return self.asked_words(limit=limit)
        thin_m = self.thinnest_m()
        if thin_m is None:
            return ""
        got = self.across_at_thinnest() or 0.0
        head = (f"the thin parts of your model (down to about {thin_m * 1e3:.3g} mm thick) are meshed with "
                f"finer cells of their own, {across_words(got)} the thinnest")
        if not self.held:
            return head
        full = self.full_cells + float(base_cells or 0.0)
        lim = f" one job builds ({limit / 1e6:.3g} M)" if limit else " one job builds"
        return (f"{head}, not the {CELLS_ACROSS:.0f} the rule asks for: that would need about {full / 1e6:.3g} M cells, "
                f"more than{lim}; the thickest of them gave up cells first")

    def sizes(self) -> list[dict]:
        """Where the wall is finer than the size asked: for each size built, what share of the wall has it, how thick the
        part is there (its middle value by area, and the least but for a twentieth; how wide its groove or hole, with
        "gap", where most of it is that), the cells across that and where the largest of it lies. Finest last."""
        out: list[dict] = []
        if self.width is None or self.gap is None or self.area is None or self.tris is None:
            return out
        for b in sorted({r.bump for r in self.kept}):
            R = [r for r in self.kept if r.bump == b]
            ids = np.concatenate([r.ids for r in R])
            a_gap = bool(self.area[ids[self.gap[ids]]].sum() > 0.5 * self.area[ids].sum())
            told = ids[self.gap[ids] == a_gap]
            told = told[np.argsort(self.width[told])]
            share = np.cumsum(self.area[told]) / max(float(self.area[told].sum()), 1e-300)
            least, middle = (float(self.width[told[min(int(np.searchsorted(share, s)), len(told) - 1)]]) for s in (0.05, 0.5))
            cell = self.wall_cell / 2.0 ** b
            big = max(R, key=lambda r: r.area_m2)
            at = self.tris[big.ids[np.argmax(self.area[big.ids])]].mean(axis=0)
            out.append({"cell_mm": float(f"{cell * 1e3:.3g}"), "wall_pct": round(100.0 * float(self.area[ids].sum() / self.area.sum()), 1),
                        **({"thick_mm": float(f"{middle * 1e3:.3g}"), "thinnest_mm": float(f"{least * 1e3:.3g}"),
                            "cells_across": round(middle / cell, 1)} if np.isfinite(middle) else {}),
                        **({"gap": True} if a_gap else {}),
                        "at_mm": [round(float(x) * 1e3, 2) for x in at]})
        return out

    def asked_words(self, limit: float | None = None) -> str:
        """Where the wall is finer than the size asked, how fine, and why."""
        got = self.sizes()
        if not got and not self.held:
            return ""
        def one(s: dict) -> str:
            here = f"{s['cell_mm']:g} mm on {s['wall_pct']:g}% of the wall"
            if "thick_mm" not in s:
                return here
            what = f"a gap in the part is about {s['thick_mm']:g} mm wide" if s.get("gap") else f"the part is about {s['thick_mm']:g} mm thick"
            return f"{here}, where {what} ({s['cells_across']:g} cells across)"
        out = (f"Finer only where cells of {self.wall_cell * 1e3:.3g} mm would lose {'thin parts and narrow gaps' if any(s.get('gap') for s in got) else 'thin parts'}: "
               + ("; ".join(one(s) for s in got if s["wall_pct"] >= 0.1) or "under 0.1% of the wall"))
        if self.held:
            out += (f". The thin parts are held back: all of them would add {self.full_cells / 1e6:.3g} M cells, more than "
                    "one job has room for" + (f" ({limit / 1e6:.3g} M in all)" if limit else "") + "; the thickest gave up theirs first")
        return out + ". A size set on those faces is built there instead"

    def finer(self, *, base_cells: float | None = None, limit: float | None = None) -> dict:
        """What the size's row is given by both meshers: the sentence and the sizes under it."""
        return {"told": self.note(base_cells=base_cells, limit=limit), "sizes": self.sizes()}

    def record(self) -> dict:
        thin = self.thinnest()
        thin_m = self.thinnest_m()
        return {"rule": RULE_REGIONS, "edges_rule": RULE_EDGES, "reading_rule": RULE_READING,
                "wall_cell_m": self.wall_cell,
                "cells_across_asked": CELLS_ACROSS, "regions": len(self.regions), "kept": len(self.kept),
                "held": self.held, "cells": int(self.cells), "full_cells": int(self.full_cells),
                "budget": int(self.budget), "knife_triangles": int(self.knife_triangles),
                "n_layers": int(self.n_layers),
                # CFDREQ-53: the thinnest 5% of the wall as the CAD check reads it, at the cells the plan gives it
                "thinnest_mm": round(thin_m * 1e3, 4) if thin_m is not None else None,
                "across_at_thinnest": round(self.across_at_thinnest() or 0.0, 2) if thin_m is not None else None,
                "thinnest_region_mm": round(thin.thickness_m * 1e3, 4) if thin is not None else None,
                "levels": sorted({r.bump for r in self.regions}),
                **({"asked": True, "sizes": self.sizes()} if self.asked else {})}

    def write(self, workspace, **extra) -> None:
        try:
            (Path(workspace) / FILE).write_text(json.dumps({**self.record(), **extra}, indent=1, default=str))
        except OSError:
            logger.warning("thin regions: the record could not be written", exc_info=True)

    def surfaces(self, tri_dir) -> list[tuple[str, int]]:
        """Each refined level's faces written as a surface of its own (binary STL) in `tri_dir`: [(name, bump)]."""
        from meshpipeline.cad.stl_io import write_stl_binary
        if self.tris is None:
            return []
        d = Path(tri_dir)
        if d.is_dir():
            for old in d.glob(f"{SURFACE_PREFIX}*.stl"):
                old.unlink()          # a level an earlier pass wrote and this one does not
        out = []
        for b in sorted({r.bump for r in self.kept}):
            ids = np.concatenate([r.ids for r in self.kept if r.bump == b])
            name = f"{SURFACE_PREFIX}{b}"
            Path(tri_dir).mkdir(parents=True, exist_ok=True)
            write_stl_binary(Path(tri_dir) / f"{name}.stl", self.tris[ids])
            out.append((name, b))
        return out


def full_budget(base_cells: float, job_cells: float) -> float:
    """RUN-18: the thin parts' budget at their full rule - all the one-job limit leaves over the plan without them
    (no share of the plan, no half of the limit, not the pass's own budget)."""
    return max(0.0, float(job_cells) - max(0.0, float(base_cells)))


def across_words(n: float) -> str:
    """Cells across a part in plain words: "about 2.1 cells across", and under a tenth of a cell - where "about 0.0"
    reads as nothing at all - "less than a tenth of a cell across"."""
    n = max(0.0, float(n))
    return "less than a tenth of a cell across" if n < 0.1 else f"about {n:.1f} cells across"


def sizes_typed(ask) -> bool:
    """A cell size the user typed (overall, smallest, largest, at the walls, in a place, on a part): theirs wins."""
    if ask is None:
        return False
    return bool(getattr(ask, "global_m", None) or getattr(ask, "min_m", None) or getattr(ask, "max_m", None)
                or getattr(ask, "wall_m", None) or getattr(ask, "local", None)
                or getattr(ask, "region_levels", None))


_PROBE: dict = {}


def _probe(T: np.ndarray, key):
    """(real thickness, knife edge) per triangle; kept per surface for the passes of one run."""
    if key is not None and key in _PROBE:
        return _PROBE[key]
    from meshpipeline.cad.thin_features import measure_from_triangles, real_thickness
    f = measure_from_triangles(T)
    if not f.measured:
        out = None
    else:
        t, coincident = real_thickness(T, f)
        t = np.where(coincident, np.inf, t)
        out = (t, np.asarray(f.sharp, dtype=bool))
    if key is not None:
        _PROBE.clear()
        _PROBE[key] = out
    return out


def _key(path) -> tuple | None:
    try:
        st = Path(path).stat()
        return (str(path), st.st_size, st.st_mtime_ns)
    except OSError:
        return None


def smoothed_reading(T: np.ndarray, t: np.ndarray, area: np.ndarray, radius: float) -> np.ndarray:
    """CFDREQ-tmp21: each face's reading as the area-weighted median of the readings of the faces whose centroids lie
    within `radius` of its own (itself always among them; at most SMOOTH_NEIGHBOURS) - on a panel, where those readings
    agree to within SMOOTH_SPREAD; elsewhere its own. No reading (inf) counts as thick. Unchanged when `radius` is not
    positive."""
    t = np.asarray(t, dtype=float)
    if not radius > 0.0 or len(t) < 2:
        return t
    from scipy.spatial import cKDTree
    c = np.asarray(T, dtype=float).mean(axis=1)
    k = int(min(SMOOTH_NEIGHBOURS, len(t)))
    d, idx = cKDTree(c).query(c, k=k)
    d, idx = np.atleast_2d(d), np.atleast_2d(idx)
    w = np.where(d <= radius, np.asarray(area, dtype=float)[idx], 0.0)
    w[:, 0] = np.maximum(w[:, 0], 1e-300)                       # the face itself always counts
    v = np.where(np.isfinite(t), t, np.inf)[idx]
    o = np.argsort(v, axis=1)
    vs, ws = np.take_along_axis(v, o, axis=1), np.take_along_axis(w, o, axis=1)
    cum = np.cumsum(ws, axis=1)
    rows = np.arange(len(t))

    def q(share: float) -> np.ndarray:
        return vs[rows, np.argmax(cum >= share * cum[:, -1:], axis=1)]
    med, lo, hi = q(0.5), q(0.25), q(0.75)
    # only a PANEL is smoothed: where the readings around a face agree to within SMOOTH_SPREAD (their middle half,
    # against their median) the face's own is the noise of one skin; where they spread wider the thickness really
    # changes there (a wing closing to its trailing edge) and each face keeps its own reading (CFDREQ-53)
    with np.errstate(invalid="ignore", divide="ignore"):
        spread = np.where(np.isfinite(hi) & (med > 0.0), (hi - lo) / med, np.inf)
    return np.where(spread <= SMOOTH_SPREAD, med, t)


def _sized(T: np.ndarray, surfaces, wall_cell: float) -> np.ndarray:
    """The triangles of the wall T that lie on one of `surfaces` (STL files): faces with a size of their own."""
    from meshpipeline.cad.stl_io import read_stl_triangles
    from meshpipeline.engines.thin_need import surface
    on = np.zeros(len(T), dtype=bool)
    if surfaces:
        import pyvista as pv
        middle = pv.PolyData(T.mean(axis=1))
        for s in surfaces:
            d = middle.compute_implicit_distance(surface(np.asarray(read_stl_triangles(Path(s)), dtype=float))).point_data["implicit_distance"]
            on |= np.abs(np.asarray(d)) < ON_THE_FACE * wall_cell
    return on


def plan(tris, *, wall_cell: float, budget_cells: float, n_layers: int = 0, key=None,
         cost_scale: float = 1.0, asked: bool = False, sized: tuple = ()) -> ThinPlan | None:
    """The thin regions of the wall `tris` (metres) for a wall meshed at `wall_cell`, held to `budget_cells`
    (the cells left under the one-job limit). None when no part of the wall is thinner than CELLS_ACROSS wall
    cells, or the probe could not run: the plan is then exactly what it was. `asked`: the size was the user's or
    Opus's, so it stands wherever it does not lose the part (engines/thin_need); `sized`: the surfaces (STL files) of the
    faces given a size of their own, which stands whatever it loses."""
    try:
        wall_cell = float(wall_cell)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(wall_cell) and wall_cell > 0.0):
        return None
    T = np.asarray(tris, dtype=float)
    if T.ndim != 3 or len(T) < 4:
        return None
    if asked:
        from meshpipeline.engines.thin_need import levels, parts, read_through
        bodies, t, sharp = parts(T), np.full(len(T), np.inf), np.zeros(len(T), dtype=bool)
        for body, _own in bodies:
            t[body] = read_through(T[body], CELLS_ACROSS * wall_cell)
    else:
        probe = _probe(T, key)
        if probe is None:
            return None
        t, sharp = probe
    area = 0.5 * np.linalg.norm(np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]), axis=1)
    # CFDREQ-tmp21: the levels are set on the smoothed reading; the thickness the plan reports (and the CAD check
    # reads, VER-22) stays each face's own
    ts = smoothed_reading(T, t, area, SMOOTH_CELLS * wall_cell)
    # every thin face takes part: the probe's "sharp" also marks both faces of a plate thinner than its own
    # facets are wide, so it cannot be left out. A knife edge is held by the region's percentile instead - its
    # zero reading lies under it - and by the level cap
    thin = np.isfinite(ts) & (ts < CELLS_ACROSS * wall_cell)
    width, gap = t, np.zeros(len(T), dtype=bool)
    if asked:
        stands = _sized(T, sized, wall_cell)
        ts[stands] = np.inf
        theirs = np.zeros(len(T), dtype=int)
        for body, _own in bodies:
            theirs[body] = levels(T[body], ts[body], wall_cell, across=CELLS_ACROSS, most=MAX_LEVEL_BUMP)
        # a groove or a hole of a body is its shape too: the same is asked of the air, body by body
        width = t.copy()
        for body in (b for b, own in bodies if own):
            air = T[body][:, ::-1]
            wide = read_through(air, CELLS_ACROSS * wall_cell)
            over = smoothed_reading(air, wide, area[body], SMOOTH_CELLS * wall_cell)
            over[stands[body]] = np.inf
            need_air = levels(air, over, wall_cell, across=CELLS_ACROSS, most=MAX_LEVEL_BUMP)
            more = need_air > theirs[body]
            theirs[body[more]], width[body[more]], gap[body[more]] = need_air[more], wide[more], True
            ts[body[more]] = over[more]
        thin = theirs > 0
    if not bool(thin.any()):
        return None
    from meshpipeline.cad.thin_features import _cluster_boxes
    idx_thin = np.flatnonzero(thin)
    bin_m = BIN_CELLS * wall_cell
    groups = _cluster_boxes(T[idx_thin], bin_m)
    while len(groups) > MAX_REGIONS:
        bin_m *= 1.5
        groups = _cluster_boxes(T[idx_thin], bin_m)
    # CFDREQ-53: EACH FACE'S OWN LEVEL - the levels that put CELLS_ACROSS cells across its own thickness (a reading of
    # nothing, a knife edge, takes the cap) - and a cluster is split by level, so a region's thin tail is a region of
    # its own. One level for a whole cluster, sized on its 25th percentile, left the thinner quarter of it under 2
    # across: the aircraft of 1 Dec planned 2.02 across at its thinnest region while the CAD check read 1.7 across
    # the thinnest 5% of the body (1.37 mm thick at level-3 cells, 0.85 mm; level 4 would have been 0.425 mm)
    with np.errstate(divide="ignore", invalid="ignore"):
        lv = np.ceil(np.log2(np.maximum(wall_cell * CELLS_ACROSS / np.where(ts > 0.0, ts, 1e-300), 1.0)) - 1e-9)
    face_need = np.clip(np.nan_to_num(lv, nan=MAX_LEVEL_BUMP, posinf=MAX_LEVEL_BUMP), 1, MAX_LEVEL_BUMP).astype(int)
    if asked:
        face_need = theirs
    regions: list[Region] = []
    for g in groups:
        for need in sorted(set(face_need[idx_thin[g]].tolist())):
            ids = idx_thin[g][face_need[idx_thin[g]] == need]
            tt, aa = np.where(np.isfinite(width[ids]), width[ids], ts[ids]), area[ids]
            o = np.argsort(tt)
            cum = np.cumsum(aa[o])
            tk = float(tt[o][min(int(np.searchsorted(cum, REGION_PERCENTILE / 100.0 * cum[-1])), len(o) - 1)])
            if not tk > 0.0:
                pos = tt[tt > 0.0]
                if not len(pos):
                    continue
                tk = float(pos.max())
            v = T[ids].reshape(-1, 3)
            regions.append(Region(lo=v.min(axis=0).tolist(), hi=v.max(axis=0).tolist(), thickness_m=tk,
                                  need=int(need), bump=int(need), area_m2=float(aa.sum()), ids=ids,
                                  scale=float(cost_scale)))
    if not regions:
        return None
    p = ThinPlan(wall_cell=wall_cell, regions=regions, budget=max(0.0, float(budget_cells)),
                 n_layers=int(n_layers), knife_triangles=int((thin & sharp).sum()), tris=T,
                 thick=np.where(np.isfinite(t), t, np.inf), area=area, asked=asked, width=width, gap=gap)
    _hold(p)
    from meshpipeline.engines.gates import rss_words
    logger.info("thin regions (%s): %d region(s), thinnest 5%% %.4g m at %.3g cells across, levels %s, about %d "
                "cells (full rule %d, budget %d), %d faces probed, %s", RULE_REGIONS, len(regions),
                p.thinnest_m() or 0.0, p.across_at_thinnest() or 0.0, sorted({r.bump for r in regions}),
                int(p.cells), int(p.full_cells), int(p.budget), len(T), rss_words())
    return p


def _hold(p: ThinPlan) -> None:
    """Held to the budget: one level at a time off the THICKEST region still refined (a region at no level is
    dropped), until the plan fits or nothing is left."""
    total = p.cells
    while total > p.budget:
        live = [r for r in p.regions if r.bump > 0]
        if not live:
            break
        r = max(live, key=lambda x: (x.thickness_m, x.cost(p.wall_cell, p.n_layers)))
        before = r.cost(p.wall_cell, p.n_layers)
        r.bump -= 1
        total += r.cost(p.wall_cell, p.n_layers) - before


def snappy_regions(p: ThinPlan, *, wall_level: int, max_level: int, base_cell: float,
                   tri_dir, rel_dir: str = "refine") -> tuple[str, str]:
    """snappyHexMesh's geometry and refinementRegions entries: each level's thin faces as a surface of its own (in
    triSurface/refine, beside the narrow spots' surfaces: shipped with the case, never taken for the body), refined at
    its level within BAND_CELLS of its cells (a distance refinement: never a patch)."""
    geom = refine = ""
    for name, b in p.surfaces(tri_dir):
        lvl = min(int(max_level), int(wall_level) + int(b))
        band = BAND_CELLS * float(base_cell) / 2.0 ** lvl
        geom += f" {name} {{ type triSurfaceMesh; file \"{rel_dir}/{name}.stl\"; name {name}; }}"
        refine += f" {name} {{ mode distance; levels (({band:.6g} {lvl})); }}"
    return geom, refine


def cfmesh_surfaces(p: ThinPlan, *, max_cell: float, tri_dir, rel_dir: str = "constant/triSurface") -> str:
    """cfMesh surfaceMeshRefinement entries: each level's thin faces as a surface of its own, refined to the
    level's cell (nudged up onto its octree level: cfMesh refines a cell while it is larger than the size asked)
    within BAND_CELLS of it."""
    from meshpipeline.engines.cfmesh.cfmesh_runner import octree_cell
    text = ""
    for name, b in p.surfaces(tri_dir):
        cs = octree_cell(max_cell, p.wall_cell / 2.0 ** b) * 1.001
        text += (f'    {name} {{ surfaceFile "{rel_dir}/{name}.stl"; cellSize {cs:.6g}; '
                 f"refinementThickness {BAND_CELLS * cs:.6g}; }}\n")
    return text


def for_stl(path, *, wall_cell: float, budget_cells: float, n_layers: int = 0,
            cost_scale: float = 1.0, asked: bool = False, sized: tuple = (), said: list[str] | None = None) -> ThinPlan | None:
    """plan() on a staged STL (degenerate facets dropped, as the probe's other readers stage it). Never raises: a part that
    could not be measured has no plan, and `said` tells the build so."""
    try:
        from meshpipeline.cad.thin_features import staged_triangles
        return plan(staged_triangles(path), wall_cell=wall_cell, budget_cells=budget_cells, n_layers=n_layers,
                    key=_key(path), cost_scale=cost_scale, asked=asked, sized=sized)
    except Exception as exc:  # noqa: BLE001 - told; the mesh is made with the wall's own cells
        logger.warning("thin regions: not planned", exc_info=True)
        if said is not None:
            said.append(f"how thin the part is could not be measured ({type(exc).__name__}: {exc})"[:300]
                        + ", so no finer cells are planned at thin places")
        return None


def typed_words(ask, wall_cell: float, path) -> str:
    """A size the user typed wins: when it leaves thin parts with under CELLS_ACROSS cells across, said once."""
    said: list[str] = []
    p = for_stl(path, wall_cell=wall_cell, budget_cells=float("inf"), said=said)
    r = p.thinnest() if p is not None else None
    if r is None:
        return " ".join(said)
    return (f"with the cell sizes you gave, the thin parts of your model (down to about {r.thickness_m * 1e3:.3g} mm "
            f"thick) get {across_words(r.thickness_m / wall_cell)}; give a smaller size there if you want "
            "them followed more closely")


__all__ = ["RULE_READING", "THIN5_SHARE", "thin5_reading", "across_words", "CFMESH_BAND_SCALE", "full_budget",
           "BAND_CELLS", "CELLS_ACROSS", "FILE", "RULE_EDGES", "RULE_REGIONS", "Region", "SURFACE_PREFIX",
           "ThinPlan", "cfmesh_surfaces", "for_stl", "plan", "sizes_typed", "snappy_regions", "typed_words"]
