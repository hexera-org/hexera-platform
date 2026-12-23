# Responsibility: VER-mark24 - a TRUE LOCAL change on a finished solid FEA (tetrahedral) mesh: one area re-meshed (finer, coarser, a given size, n elements through its wall, or better shapes) while every element outside it stays exactly as it was - the "hands" a marked-region change and an AI fix loop call.
# Boundaries: works on a copy of the route's own mesh (engines/gmsh/abaqus_deck.SolidMesh, metres, 4- or 10-node tets in solver order) and the staged CAD read by gmsh; it never changes the mesh it is given, never raises out of apply_tool, and every gmsh fill runs in a child process with a time limit. It plans nothing and writes no deck itself (write_msh writes the gmsh mesh the route's writers read).
# Collaborates with: engines/fea_quality (the element measures and limits the route delivers with), engines/fea_grading (the size-jump measure), engines/fea_engineer + engineer/routes/gmsh_fea (Opus's local fixes and marked-region changes that call it), docs/RULES.md VER-mark24.
"""LOCAL RE-MESH OF A SOLID FEA MESH (VER-mark24).

CONTRACT (what a caller passes and gets back; an AI fix loop codes against this and nothing else here)

Objects
- mesh: `meshpipeline.engines.gmsh.abaqus_deck.SolidMesh` - metres; node_ids (N,), xyz (N, 3), elements (E, 4|10) node
  ids in SOLVER order (corners, then the midside nodes of edges 1-2, 2-3, 3-1, 1-4, 2-4, 3-4), element_volume (E,),
  faces {CAD face tag: (M, 3) corner node ids of the boundary triangles on it}, element_tags (E,). ELEMENT ID = the
  0-based row in `elements`. Ids are valid only for the mesh they were read from: every tool returns a NEW mesh (its
  kept elements first, in their old order, then the new ones) - re-pick regions on `result.mesh`.
- cad: a `Cad` (below) - the staged solid read by gmsh, the same face tags as the mesh. `project(face, P)` puts points
  on a CAD face. None is allowed: surface nodes then stay on the old surface's triangles and on_cad_gap_mm is None.
- Region: `Region(elements=frozenset[int])` - element ids of one mesh.

Load a delivered run (the route's workspace: mesh.msh + geometry.step):
    mesh, cad = load_run(ws)

Calls
- region_from_ball(mesh, centre_m, radius_m) -> Region: the elements whose middle is inside the ball
- region_from_faces(mesh, face_tags, layers=2) -> Region: the elements standing on those CAD faces, grown `layers`
- region_from_box(mesh, lo_m, hi_m) -> Region
- grow(mesh, region, layers=1) -> Region: plus every element sharing a node, `layers` times
- with_room(mesh, region, size_m) -> Region: grown until the size can grade from the mesh round it at the build's
  growth (growth_now: Opus's `growth` argument, else GROWTH, per element layer) before it meets the kept elements -
  the area a size change needs
  (remesh_size adds it itself when given no core)
- worst_cluster(mesh, layers=2) -> Region: the worst-shaped element and the elements round it
- apply_tool(mesh, cad, name, args) -> ToolResult. NEVER raises, never changes `mesh`. Fields:
  ok (the tool made a change and it passed every hard check), status ("done" | "partly" | "not_done"), mesh (the new
  mesh; the same object as the input when not ok), touched (element ids in the NEW mesh that are new), frozen_ok (every
  element outside the region is identical, node ids and coordinates bit for bit - checked, never assumed),
  on_cad_gap_mm (the largest distance of the new surface elements from the CAD), note (plain words: what was done, or
  why not, with the numbers), limits_before / limits_after ({"past": n, "by_check": {key: n}, "inverted": n} over the
  WHOLE mesh, the route's own limits for its element order), measured ({"size_mm": [before, after] at the target,
  "worst_shape": [before, after] in the region, "jump": [before, after] at the region's edge, "elements": [in, out]}).
  A result with an inverted element, with more elements past a limit than before, that is not conforming, or whose
  surface stands further off the CAD than the rule allows is refused (not ok, mesh unchanged, the reason in note).
- Tools (REGION_TOOLS is the menu, plain words): remesh_size {region, size_mm | factor, core?}, improve_quality
  {region?}, move_nodes {region, sizes?} (VER-any9: nodes moved, elements kept as joined), smooth_sizes {region,
  core}, n_through_wall {region, n}, edge_band {region, faces?, n | size_mm, reach_mm?} (VER-mark31: an area
  along an edge re-meshed in bands parallel to it; edge_of(mesh, region) finds the edge, plan_edge_band the bands).
- Time: every gmsh fill runs in a child process with a time limit scaled to the elements it makes; a stall is not ok.
- write_msh(mesh, cad, path): the mesh as gmsh's .msh (the route's viewer file; the decks are written from the model it
  leaves loaded, engines/gmsh/driver._write_deck).

Example
    from meshpipeline.engines.gmsh import fea_region_tools as RT
    mesh, cad = RT.load_run(ws)
    reg = RT.with_room(mesh, RT.region_from_ball(mesh, (0.05, 0.02, 0.008), 0.01), 0.002)
    res = RT.apply_tool(mesh, cad, "remesh_size", {"region": reg, "size_mm": 2.0,
                                                   "core": RT.region_from_ball(mesh, (0.05, 0.02, 0.008), 0.01)})
    if res.ok and res.frozen_ok:
        mesh = res.mesh                       # keep it; else keep the old mesh and read res.note
"""
from __future__ import annotations

import hashlib
import logging
import math
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    from meshpipeline.engines.gmsh.local_window import _Rest

logger = logging.getLogger(__name__)

#: the growth per element layer when the caller (Opus's `growth` argument) sets none; VER-mark27: the new
#: elements are sized with it and with_room gives the area the room it needs, so the size meets the kept elements' at
#: the seam
GROWTH = 1.3
#: the growth this tool call grades at: the caller's own (apply_tool's "growth" arg - Opus's set_growth on its rework,
#: clean-out fea R1, 20 Dec), else GROWTH
_GROWTH: ContextVar[float] = ContextVar("region_growth", default=GROWTH)


def growth_now() -> float:
    """The growth per element layer the running tool grades at (apply_tool's "growth", else GROWTH)."""
    return float(_GROWTH.get())
#: the 6 edges of a tetrahedron in the solver's midside order
EDGES = ((0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3))
#: a tetrahedron's faces, face k opposite corner k
TET_FACES = ((1, 2, 3), (0, 2, 3), (0, 1, 3), (0, 1, 2))
#: an edge is split above this share of the size wanted at its middle, collapsed under the other (Botsch-Kobbelt)
SPLIT_AT, COLLAPSE_AT = 4.0 / 3.0, 4.0 / 5.0
#: a MILD finer ask (the elements there under MILD_FINER times the size, e.g. 0.52 mm for 0.4 mm, whose surface edges
#: the remesher mostly leaves alone) has its surface re-meshed at SURFACE_FINER of the size, so it is reached there too.
#: VER-mark30: only for a size we chose; a size the user TYPED is re-meshed at the size typed, and the step under it is
#: tried only when the surface stays short of it, the nearer of the two kept and the size reached said
SURFACE_FINER, MILD_FINER = 0.85, 1.6
#: rounds of split / collapse / flip / smooth on the surface patch
SURFACE_ROUNDS = 10
SEED_AT = 1.6
SEED_LEVELS = 3
#: a size is reached when the measure there is within this share of the size asked
REACHED = 0.15
#: the surface gap rule (the shell tools' own): refused past min(GAP_REFUSE x size, max(GAP_KEEP x the old gap,
#: GAP_SMALL x size))
GAP_REFUSE, GAP_KEEP, GAP_SMALL = 0.2, 1.25, 0.02
#: the fill's time limit: this many seconds, plus this many per element it is expected to make
FILL_BASE_S, FILL_PER_ELEMENT_S = 60.0, 0.004
#: the most layers with_room / the region clean-up grows a region
MAX_GROW = 30
#: a new curved element is eased towards straight when its shape is under this share of its straight shape and under
#: SETTLE_AT (1 is perfect), by these steps
SETTLE_SHARE, SETTLE_AT, SETTLE_BLENDS = 0.5, 0.3, (0.5, 1.0)
#: the size jump at the region's edge is said to break the route's rule only past it (and past what it was) by this
JUMP_SLACK = 0.05


# ------------------------------------------------------------------------------------------------ objects
@dataclass(frozen=True)
class Region:
    elements: frozenset[int]


@dataclass
class ToolResult:
    ok: bool
    #: the mesh after the tool: a SolidMesh, or a mesh-like stand-in with the same fields (duck-typed)
    mesh: Any
    status: str = "not_done"
    touched: list[int] = field(default_factory=list)
    frozen_ok: bool = True
    on_cad_gap_mm: float | None = None
    note: str = ""
    limits_before: dict = field(default_factory=dict)
    limits_after: dict = field(default_factory=dict)
    measured: dict = field(default_factory=dict)
    #: the mesh the tool started from, when it was a cut of a larger one (engines/gmsh/local_window)
    base: Any = None


# --------------------------------------------------------------------------------- a cut of a larger mesh
class PastTheRim(BaseException):
    """A tool on a cut of a larger mesh came to where the cut ends: the cut must be wider. Not an Exception, so no
    "that try did not work" on the way takes it for a refusal of the change."""


@dataclass
class Rim:
    """Where a cut of a larger mesh ends, and what the elements outside it count (engines/gmsh/local_window)."""

    #: the element tags next to the cut, sorted: no tool may take one
    tags: np.ndarray
    #: the nodes elements outside hold too
    nodes: np.ndarray
    #: the elements outside past each limit, and their worst shape (_limits' own form)
    outside: dict
    #: the larger mesh's elements outside the cut, to walk on in (local_window._Rest)
    rest: _Rest | None = None
    #: the last mesh whose neighbours were read, they, and its node and element tags (_across)
    known: tuple[Any, np.ndarray, np.ndarray, np.ndarray] | None = None


_RIM: ContextVar[Rim | None] = ContextVar("region_rim", default=None)


@contextmanager
def inside(rim: Rim | None):
    """The tools run on a cut with this rim (None: on a whole mesh)."""
    was = _RIM.set(rim)
    try:
        yield
    finally:
        _RIM.reset(was)


def _edge_within_rim(mesh, a: np.ndarray, b: np.ndarray) -> None:
    """PastTheRim when an edge of the part (its nodes' rows) runs on outside the cut: its length is read whole."""
    rim = _RIM.get()
    if rim is not None and np.isin(np.asarray(mesh.node_ids, np.int64)[np.r_[a, b]], rim.nodes).any():
        raise PastTheRim


def _within_rim(mesh, rows) -> None:
    """PastTheRim when the elements `rows` hold one next to the cut."""
    rim = _RIM.get()
    if rim is not None and np.isin(np.asarray(mesh.element_tags, np.int64)[rows], rim.tags).any():
        raise PastTheRim


def _ensure_gmsh() -> bool:
    """gmsh started when it is not (without its Ctrl-C handler, so a worker thread may call it); True when started
    here."""
    import gmsh
    if gmsh.isInitialized():
        return False
    gmsh.initialize(["-noenv"], readConfigFiles=False, interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    return True


class Cad:
    """The staged solid read by gmsh (OpenCASCADE), in its own gmsh model: the same face and curve tags as the mesh
    the route made from it. `load`: reads the part into a gmsh model of its own, in millimetres, as the mesh's build
    did - bonding an assembly numbers its faces anew, so its file read plainly puts a node on another face (89 of the
    111 faces of a bolted joint, 22 Dec)."""

    def __init__(self, step: str | Path, scale: float = 1.0, load: Callable[[], object] | None = None):
        import gmsh
        self._mine = _ensure_gmsh()
        self._g = gmsh
        prev = gmsh.model.getCurrent() if gmsh.model.list() else None
        self.model = f"fea_region_cad_{id(self)}"
        #: the model's own unit over the metres every point comes and goes in
        self._per_m = 1.0 if load is None else 1e3
        gmsh.model.add(self.model)
        gmsh.option.setNumber("Geometry.OCCScaling", 1.0 if load is not None else float(scale))
        try:
            if load is not None:
                gmsh.model.remove()
                load()
                self.model = gmsh.model.getCurrent()
            try:
                if load is None:
                    gmsh.model.occ.importShapes(str(step))
                    gmsh.model.occ.synchronize()
            finally:
                gmsh.option.setNumber("Geometry.OCCScaling", 1.0)
        except Exception:
            # a CAD gmsh cannot read leaves no model behind (and no gmsh this read started)
            self.close()
            if prev and gmsh.isInitialized() and prev in gmsh.model.list():
                gmsh.model.setCurrent(prev)
            raise
        self.faces = {int(t) for _d, t in gmsh.model.getEntities(2)}
        self._bounds: dict[int, set[int]] = {}
        for f in self.faces:
            self._bounds[f] = {abs(int(t)) for _d, t in gmsh.model.getBoundary([(2, f)], oriented=False)}
        if prev:
            gmsh.model.setCurrent(prev)

    def close(self) -> None:
        """Its gmsh model removed (and gmsh finalized when this Cad started it). Never raises."""
        try:
            g = self._g
            if g.isInitialized() and self.model in g.model.list():
                g.model.setCurrent(self.model)
                g.model.remove()
            if self._mine and g.isInitialized():
                g.finalize()
        except Exception:  # noqa: BLE001 - nothing to close
            pass

    def _at(self):
        g = self._g
        prev = g.model.getCurrent() if g.model.list() else None
        g.model.setCurrent(self.model)
        return prev

    def _back(self, prev) -> None:
        if prev and prev != self.model:
            self._g.model.setCurrent(prev)

    def project(self, face: int, P: np.ndarray) -> np.ndarray:
        """The points P (n, 3) put on CAD face `face` (the nearest point of its surface)."""
        P = np.asarray(P, float).reshape(-1, 3)
        if not len(P) or int(face) not in self.faces:
            return P.copy()
        prev = self._at()
        try:
            q, _uv = self._g.model.getClosestPoint(2, int(face), (P * self._per_m).ravel().tolist())
            return np.asarray(q, float).reshape(-1, 3) / self._per_m
        finally:
            self._back(prev)

    def project_curve(self, curve: int, P: np.ndarray) -> np.ndarray:
        P = np.asarray(P, float).reshape(-1, 3)
        if not len(P):
            return P.copy()
        prev = self._at()
        try:
            q, _t = self._g.model.getClosestPoint(1, int(curve), (P * self._per_m).ravel().tolist())
            return np.asarray(q, float).reshape(-1, 3) / self._per_m
        finally:
            self._back(prev)

    def curve_between(self, fa: int, fb: int, p: np.ndarray) -> int | None:
        """The CAD curve faces `fa` and `fb` meet along nearest the point p; None when they share none."""
        both = sorted(self._bounds.get(int(fa), set()) & self._bounds.get(int(fb), set()))
        if not both:
            return None
        if len(both) == 1:
            return both[0]
        d = [float(np.linalg.norm(self.project_curve(c, p)[0] - p)) for c in both]
        return both[int(np.argmin(d))]


def _slides_on(cad, X: np.ndarray, T: np.ndarray, tag: np.ndarray) -> np.ndarray:
    """What the nodes of each surface triangle may slide on: its CAD face; of a triangle file that is one face, the flat
    piece of it the triangle lies in (file_triangles), for one face tells nobody where the part folds."""
    ask = getattr(cad, "pieces", None)
    return tag if ask is None else ask(X, T, tag)


#: the CAD files a finished run is read with, in turn (the staged STEP, then the route's own OpenCASCADE copy)
CAD_FILES = ("geometry.step", "geometry.brep")


def load_run(ws: str | Path, scale: float = 1.0):
    """(the route's mesh of a finished run as a SolidMesh, its Cad) from the workspace's mesh.msh and its CAD. A CAD
    gmsh cannot read ("Could not fix wire") never ends the change (VER-mark26): the run's .brep is read instead, else
    the change runs with no CAD (cad None: surface nodes stay on the old surface; why is logged). A CAD whose
    faces are not the mesh's is not used. Raises only when the mesh itself cannot be read."""
    import gmsh

    from meshpipeline.engines.gmsh.abaqus_deck import from_gmsh
    ws = Path(ws)
    started = _ensure_gmsh()
    prev = gmsh.model.getCurrent() if gmsh.model.list() else None
    gmsh.model.add(f"fea_region_mesh_{id(ws)}_{len(gmsh.model.list())}")
    try:
        gmsh.merge(str(ws / "mesh.msh"))
        vols = [int(t) for _d, t in gmsh.model.getEntities(3)]
        mesh = from_gmsh(gmsh, vols, by_tag=True)
    finally:
        gmsh.model.remove()
        if prev and prev in gmsh.model.list():
            gmsh.model.setCurrent(prev)
    cad, why = None, []
    tags = {int(k) for k in getattr(mesh, "faces", {})}
    for fname in CAD_FILES:
        path = ws / fname
        if not path.is_file():
            continue
        try:
            c = Cad(path, scale)
        except Exception as exc:  # noqa: BLE001 - the next file, else no CAD
            why.append(f"the {path.suffix[1:].upper()} could not be read ({str(exc)[:100]})")
            continue
        if tags and not tags <= c.faces:
            why.append(f"the {path.suffix[1:].upper()}'s faces are not the mesh's")
            c.close()
            continue
        cad = c
        break
    if started:
        if cad is not None:
            cad._mine = True                     # its close() ends the gmsh this read started
        elif gmsh.isInitialized():
            gmsh.finalize()
    if why:
        logger.info("fea region tools: %s", "; ".join(why))
    return mesh, cad


# ------------------------------------------------------------------------------------------------ the mesh as rows
class _Ix:
    """The mesh by row: corner rows (E, 4), midside rows (E, 6) or None, boundary triangles (B, 3) rows and their
    CAD face tags."""

    def __init__(self, mesh):
        if getattr(mesh, "element_nodes", None) is not None:
            # the region tools rebuild tetrahedra: a mesh with hexahedra, prisms or pyramids is said, not misread
            raise ValueError("the region tools work on tetrahedral meshes; this mesh holds hexahedra, prisms or "
                             "pyramids")
        ids = np.asarray(mesh.node_ids, np.int64)
        self.of = mesh.elements                  # which mesh this is (_across)
        self.ids, self.el_tags = ids, np.asarray(getattr(mesh, "element_tags", ()), np.int64)
        self.row = np.full(int(ids.max()) + 1, -1, np.int64)
        self.row[ids] = np.arange(len(ids))
        el = self.row[np.asarray(mesh.elements, np.int64)]
        self.C = el[:, :4]
        self.M = el[:, 4:10] if el.shape[1] == 10 else None
        self.X = np.asarray(mesh.xyz, float)
        self.vol = np.asarray(getattr(mesh, "element_volume", np.zeros(len(el))), np.int64)
        tris, tags = [], []
        for t, rows in sorted((mesh.faces or {}).items()):
            r = np.asarray(rows, np.int64)
            r = r.reshape(len(r), -1)[:, :3] if len(r) else np.zeros((0, 3), np.int64)
            if len(r):
                tris.append(self.row[r])
                tags.append(np.full(len(r), int(t), np.int64))
        self.T = np.concatenate(tris) if tris else np.zeros((0, 3), np.int64)
        self.tag = np.concatenate(tags) if tags else np.zeros(0, np.int64)


def _in_its_body(ix: _Ix, was: np.ndarray, sel: np.ndarray) -> np.ndarray:
    """`sel`, an area grown from `was`, held to the bodies `was` lies in: grown over a bonded face it would take in
    elements of the next body, whose shared triangles then belong to neither side."""
    return sel & np.isin(ix.vol, np.unique(ix.vol[was])) if len(ix.vol) == len(sel) else sel


def _key3(F: np.ndarray, n: int) -> np.ndarray:
    s = np.sort(F, axis=1).astype(np.int64)
    return (s[:, 0] * n + s[:, 1]) * n + s[:, 2]


def _key2(a: np.ndarray, b: np.ndarray, n: int) -> np.ndarray:
    a, b = np.asarray(a, np.int64), np.asarray(b, np.int64)
    return np.minimum(a, b) * n + np.maximum(a, b)


def _node_tets(C: np.ndarray, n: int) -> tuple[np.ndarray, np.ndarray]:
    """(tets sorted by node, each node's first row) - the tets round every node."""
    nodes = C.ravel()
    tets = np.repeat(np.arange(len(C)), 4)
    o = np.argsort(nodes, kind="stable")
    return tets[o], np.searchsorted(nodes[o], np.arange(n + 1))


# ------------------------------------------------------------------------------------------------ regions
def _rows(region) -> np.ndarray:
    if isinstance(region, Region):
        return np.asarray(sorted(region.elements), np.int64)
    return np.asarray(sorted({int(e) for e in region or ()}), np.int64)


def region_from_ball(mesh, centre_m, radius_m: float) -> Region:
    ix = _Ix(mesh)
    mid = ix.X[ix.C].mean(axis=1)
    inside = np.linalg.norm(mid - np.asarray(centre_m, float), axis=1) <= float(radius_m)
    return Region(frozenset(np.flatnonzero(inside).tolist()))


def region_from_box(mesh, lo_m, hi_m) -> Region:
    ix = _Ix(mesh)
    mid = ix.X[ix.C].mean(axis=1)
    inside = np.all((mid >= np.asarray(lo_m, float)) & (mid <= np.asarray(hi_m, float)), axis=1)
    return Region(frozenset(np.flatnonzero(inside).tolist()))


def region_from_faces(mesh, face_tags: Iterable[int], layers: int = 2) -> Region:
    ix = _Ix(mesh)
    want = {int(f) for f in face_tags}
    on = np.isin(ix.tag, list(want))
    nodes = np.zeros(len(ix.X), bool)
    nodes[ix.T[on].ravel()] = True
    # the elements with a face on them: all three corners of one of the face's triangles
    keys = set(_key3(ix.T[on], len(ix.X)).tolist())
    fk = _key3(ix.C[:, TET_FACES].reshape(-1, 3), len(ix.X)).reshape(-1, 4)
    hit = np.isin(fk, list(keys)).any(axis=1) if keys else np.zeros(len(ix.C), bool)
    reg = Region(frozenset(np.flatnonzero(hit).tolist()))
    return grow(mesh, reg, layers) if layers > 0 else reg


def grow(mesh, region, layers: int = 1) -> Region:
    ix = _Ix(mesh)
    sel = np.zeros(len(ix.C), bool)
    sel[_rows(region)] = True
    for _ in range(int(layers)):
        on = np.zeros(len(ix.X), bool)
        on[ix.C[sel].ravel()] = True
        sel = _in_its_body(ix, sel, sel | on[ix.C].any(axis=1))
    return Region(frozenset(np.flatnonzero(sel).tolist()))


def _edge_len(X: np.ndarray, C: np.ndarray) -> np.ndarray:
    return np.stack([np.linalg.norm(X[C[:, a]] - X[C[:, b]], axis=1) for a, b in EDGES], axis=1)


def graded_reach(h_a, h_b, rate: float | None = None):
    """VER-mark27: the distance a size needs to grade from h_a to h_b (either way) at `rate` a layer (the running
    tool's growth() when None): n whole layers from the smaller to the larger, h_small x (rate^n - 1) / (rate - 1).
    Element-wise on arrays."""
    growth = growth_now() if rate is None else float(rate)
    a, b = np.maximum(np.asarray(h_a, float), 1e-12), np.maximum(np.asarray(h_b, float), 1e-12)
    lo, hi = np.minimum(a, b), np.maximum(a, b)
    n = np.ceil(np.log(hi / lo) / np.log(growth) - 1e-9)
    return lo * (growth ** n - 1.0) / (growth - 1.0)


def with_room(mesh, region, size_m: float) -> Region:
    """VER-mark27: the region grown until the size asked at it has room to grade, at GROWTH a layer, to the size of
    the kept elements round it BEFORE it meets them: a kept element of size h_k joins the area when its middle is
    within graded_reach(size, h_k) (plus half of it) of the area asked - n layers from the size asked to the kept size,
    h_target x (GROWTH^n - 1) / (GROWTH - 1) beyond the core; the same in reverse for a coarser size. So the new elements
    at the seam are the size of the kept ones they meet (no small new triangles on long kept edges)."""
    ix = _Ix(mesh)
    core = _rows(region)
    if not len(core):
        return Region(frozenset())
    sel = np.zeros(len(ix.C), bool)
    sel[core] = True
    from scipy.spatial import cKDTree
    tree = cKDTree(ix.X[np.unique(ix.C[core].ravel())])
    h = float(size_m)
    for _ in range(MAX_GROW):
        on = np.zeros(len(ix.X), bool)
        on[ix.C[sel].ravel()] = True
        ring = np.flatnonzero(_in_its_body(ix, sel, on[ix.C].any(axis=1)) & ~sel)
        if not len(ring):
            break
        h_k = _edge_len(ix.X, ix.C[ring]).mean(axis=1)            # each kept element's own size
        need = graded_reach(h, h_k) + 0.5 * h_k
        d = tree.query(ix.X[ix.C[ring]].mean(axis=1))[0]
        add = ring[d < need]
        if not len(add):
            break
        sel[add] = True
    return Region(frozenset(np.flatnonzero(sel).tolist()))


def worst_cluster(mesh, layers: int = 2) -> Region:
    from meshpipeline.engines.fea_quality import element_measures
    ix = _Ix(mesh)
    X = ix.X[np.concatenate([ix.C, ix.M], axis=1)] if ix.M is not None else ix.X[ix.C]
    sj = element_measures(X)["scaled_jacobian_curved"]
    return grow(mesh, Region(frozenset([int(np.argmin(sj))])), layers)


def _clean(ix: _Ix, sel: np.ndarray) -> np.ndarray:
    """The region made a set the cavity of which is a closed manifold surface: an element is added while it holds an
    edge the cavity surface meets more than twice round, or a node whose cavity triangles fall in two fans."""
    n = len(ix.X)
    for _ in range(MAX_GROW):
        faces = ix.C[sel][:, TET_FACES].reshape(-1, 3)
        k = _key3(faces, n)
        u, inv, cnt = np.unique(k, return_inverse=True, return_counts=True)
        cav = faces[cnt[inv] == 1]
        e = np.sort(np.concatenate([cav[:, [0, 1]], cav[:, [1, 2]], cav[:, [2, 0]]]), axis=1)
        ek, ec = np.unique(e[:, 0] * n + e[:, 1], return_counts=True)
        bad_nodes = set()
        for kk in ek[ec != 2].tolist():
            bad_nodes |= {kk // n, kk % n}
        # a pinched node: its cavity triangles in more than one fan (joined by cavity edges at it)
        tri_of: dict[int, list[int]] = {}
        for i, f in enumerate(cav.tolist()):
            for v in f:
                tri_of.setdefault(v, []).append(i)
        for v, ts in tri_of.items():
            if v in bad_nodes or len(ts) < 3:
                continue
            others = {t: {w for w in cav[t].tolist() if w != v} for t in ts}
            seen, stack = {ts[0]}, [ts[0]]
            while stack:
                t = stack.pop()
                for t2 in ts:
                    if t2 not in seen and others[t] & others[t2]:
                        seen.add(t2)
                        stack.append(t2)
            if len(seen) != len(ts):
                bad_nodes.add(v)
        if not bad_nodes:
            return sel
        on = np.zeros(n, bool)
        on[list(bad_nodes)] = True
        more = _in_its_body(ix, sel, sel | on[ix.C].any(axis=1))
        if np.array_equal(more, sel):
            return sel
        sel = more
    return sel


# ------------------------------------------------------------------------------------------------ the surface patch
class _Patch:
    """The part's surface inside the region, re-meshed to a size on the CAD (split / collapse / flip / smooth, after
    Botsch and Kobbelt 2004): its locked nodes - every node of an element kept - never move, are never removed and
    none of their edges is changed; a node on a CAD curve moves along it; a node where curves meet is locked."""

    def __init__(self, X: np.ndarray, tris: np.ndarray, tags: np.ndarray, locked: np.ndarray, cad, size: Callable,
                 kept_pairs: set[tuple[int, int]]):
        self.P = [np.asarray(p, float) for p in X]
        self.lock = [bool(v) for v in locked]
        self.T = [list(map(int, t)) for t in tris]
        slides = _slides_on(cad, np.asarray(X, float), np.asarray(tris, np.int64).reshape(-1, 3), np.asarray(tags))
        self._face_of = dict(zip(slides.tolist(), np.asarray(tags).tolist(), strict=True))
        self.tag = [int(t) for t in slides]
        self.alive = [True] * len(self.T)
        self.cad = cad
        self.size = size
        #: edges of kept elements between two of the patch's nodes: never split, flipped away or collapsed
        self._kept_pairs = set(kept_pairs)
        self.curve: dict[int, int] = {}        # node -> CAD curve it lies on
        self._classify()
        #: ...and the ones that are not on the surface: never made a surface edge
        self._fpairs = self._kept_pairs - set(self._edges())

    # topology, rebuilt each pass
    def _edges(self) -> dict[tuple[int, int], list[int]]:
        out: dict[tuple[int, int], list[int]] = {}
        for i, t in enumerate(self.T):
            if not self.alive[i]:
                continue
            for k in range(3):
                a, b = t[k], t[(k + 1) % 3]
                out.setdefault((min(a, b), max(a, b)), []).append(i)
        return out

    def _node_tris(self) -> dict[int, list[int]]:
        out: dict[int, list[int]] = {}
        for i, t in enumerate(self.T):
            if self.alive[i]:
                for v in t:
                    out.setdefault(v, []).append(i)
        return out

    def _feature(self, e, ts) -> bool:
        return len(ts) != 2 or self.tag[ts[0]] != self.tag[ts[1]]

    def _classify(self) -> None:
        E = self._edges()
        feat: dict[int, list[tuple[int, int]]] = {}
        for e, ts in E.items():
            if len(ts) == 1:
                self.lock[e[0]] = self.lock[e[1]] = True       # the patch's own edge: the kept surface meets it
            elif self._feature(e, ts):
                for v in e:
                    feat.setdefault(v, []).append(e)
        self.ecurve: dict[tuple[int, int], int | None] = {}
        for e, ts in E.items():
            if len(ts) == 2 and self._feature(e, ts):
                mid = 0.5 * (self.P[e[0]] + self.P[e[1]])
                c = self.cad.curve_between(self.tag[ts[0]], self.tag[ts[1]], mid) if self.cad is not None else None
                self.ecurve[e] = c
        for v, es in feat.items():
            cs = {self.ecurve.get(e) for e in es}
            only = next(iter(cs)) if len(cs) == 1 else None
            if len(es) == 2 and only is not None:
                self.curve[v] = only
            else:
                self.lock[v] = True

    def _h(self, P: np.ndarray) -> np.ndarray:
        return np.asarray(self.size(np.asarray(P, float).reshape(-1, 3)), float)

    def _put(self, v: int, p: np.ndarray, face: int | None) -> np.ndarray:
        if self.cad is None:
            return p
        if v in self.curve:
            return self.cad.project_curve(self.curve[v], p)[0]
        if face is not None:
            return self.cad.project(face, p)[0]
        return p

    # (VER-mark34: plain float arithmetic - numpy's cross and norm on one 3-vector at a time were four fifths of the
    # re-mesher's time: 39 of 49 s on a 4,000-triangle patch)
    def _normal(self, a, b, c) -> np.ndarray:
        nx, ny, nz, ln = _tri_normal(a, b, c)
        return np.array((nx / ln, ny / ln, nz / ln))

    def _min_angle(self, a, b, c) -> float:
        ax, ay, az = float(a[0]), float(a[1]), float(a[2])
        bx, by, bz = float(b[0]), float(b[1]), float(b[2])
        cx, cy, cz = float(c[0]), float(c[1]), float(c[2])
        ux, uy, uz = bx - ax, by - ay, bz - az            # a -> b
        vx, vy, vz = cx - bx, cy - by, cz - bz            # b -> c
        wx, wy, wz = ax - cx, ay - cy, az - cz            # c -> a
        lu = math.sqrt(ux * ux + uy * uy + uz * uz)
        lv = math.sqrt(vx * vx + vy * vy + vz * vz)
        lw = math.sqrt(wx * wx + wy * wy + wz * wz)
        # the angle at a (between a->b and a->c), at b, at c
        ca = -(ux * wx + uy * wy + uz * wz) / max(lu * lw, 1e-300)
        cb = -(ux * vx + uy * vy + uz * vz) / max(lu * lv, 1e-300)
        cc = -(vx * wx + vy * wy + vz * wz) / max(lv * lw, 1e-300)
        return math.degrees(math.acos(max(-1.0, min(1.0, max(ca, cb, cc)))))

    def _mids(self, keys: list[tuple[int, int]]) -> tuple[np.ndarray, np.ndarray]:
        """(each edge's middle, its length)."""
        X, e = np.array(self.P), np.array(keys, np.int64)
        A, B = X[e[:, 0]], X[e[:, 1]]
        return 0.5 * (A + B), np.linalg.norm(A - B, axis=1)

    def _add(self, p) -> int:
        self.P.append(np.asarray(p, float))
        self.lock.append(False)
        return len(self.P) - 1

    # the passes
    def split(self) -> int:
        E = self._edges()
        keys = list(E)
        if not keys:
            return 0
        mids, L = self._mids(keys)
        h = self._h(mids)
        order = np.argsort(-(L / np.maximum(h, 1e-300)))
        busy: set[int] = set()
        done = 0
        for i in order.tolist():
            if L[i] <= SPLIT_AT * h[i]:
                break
            (a, b), ts = keys[i], E[keys[i]]
            if len(ts) != 2 or any(t in busy for t in ts) or (a, b) in self._kept_pairs:
                continue
            feat = self._feature((a, b), ts)
            c_ab = self.ecurve.get((a, b))
            if feat and c_ab is None:
                continue
            m = self._add(mids[i])
            if feat and c_ab is not None:          # (always set for a feature edge: see just above)
                self.curve[m] = c_ab
                self.P[m] = self._put(m, self.P[m], None)
            else:
                self.P[m] = self._put(m, self.P[m], self.tag[ts[0]])
            for t in ts:
                tri = self.T[t]
                k = [j for j in range(3) if {tri[j], tri[(j + 1) % 3]} == {a, b}][0]
                p, q, r = tri[k], tri[(k + 1) % 3], tri[(k + 2) % 3]
                self.T[t] = [p, m, r]
                self.T.append([m, q, r])
                self.tag.append(self.tag[t])
                self.alive.append(True)
                busy.add(t)
                busy.add(len(self.T) - 1)
            if feat:
                self.ecurve[(min(a, m), max(a, m))] = self.ecurve[(a, b)]
                self.ecurve[(min(m, b), max(m, b))] = self.ecurve[(a, b)]
            done += 1
        return done

    def seed(self) -> int:
        """VER-mark34, ROWS STAY ROWS: where the size wanted is about half the triangles' own or less, each such
        triangle is cut into four like it (its three edges halved, the new nodes put on the CAD) before the passes,
        up to SEED_LEVELS times; a triangle beside them with one or two halved edges is cut in two or three to fit.
        The passes after it then only have the fringe to tidy - splitting edge by edge, longest first, left the
        inside of a band a patchwork of sizes. Returns the triangles cut in four."""
        total = 0
        for _ in range(SEED_LEVELS):
            E = self._edges()
            keys = list(E)
            if not keys:
                break
            mids, L = self._mids(keys)
            h = self._h(mids)
            can: dict[tuple[int, int], int] = {}
            for i, e in enumerate(keys):
                ts = E[e]
                if L[i] <= SEED_AT * h[i] or len(ts) != 2 or e in self._kept_pairs:
                    continue
                if self._feature(e, ts) and self.ecurve.get(e) is None:
                    continue
                can[e] = i
            alive = [i for i, a in enumerate(self.alive) if a]

            def edges_of(tri):
                return [(min(tri[k], tri[(k + 1) % 3]), max(tri[k], tri[(k + 1) % 3])) for k in range(3)]

            red = [i for i in alive if all(e in can for e in edges_of(self.T[i]))]
            if not red:
                break
            mid_of: dict[tuple[int, int], int] = {}
            for i in red:
                for e in edges_of(self.T[i]):
                    if e in mid_of:
                        continue
                    ts = E[e]
                    m = self._add(mids[can[e]])
                    if self._feature(e, ts):
                        c_e = self.ecurve[e]
                        assert c_e is not None, "a feature edge in `can` always has its curve"
                        self.curve[m] = c_e
                        self.P[m] = self._put(m, self.P[m], None)
                        self.ecurve[(min(e[0], m), max(e[0], m))] = self.ecurve[e]
                        self.ecurve[(min(e[1], m), max(e[1], m))] = self.ecurve[e]
                    else:
                        self.P[m] = self._put(m, self.P[m], self.tag[ts[0]])
                    mid_of[e] = m
            for i in alive:
                tri = self.T[i]
                ms = [mid_of.get(e) for e in edges_of(tri)]
                n = sum(m is not None for m in ms)
                if not n:
                    continue
                new: list[list[int]]
                if n == 3:
                    p, q, r = tri
                    s0, s1, s2 = ms
                    assert s0 is not None and s1 is not None and s2 is not None
                    new = [[p, s0, s2], [s0, q, s1], [s2, s1, r], [s0, s1, s2]]
                elif n == 1:
                    k = [j for j in range(3) if ms[j] is not None][0]
                    p, q, r = tri[k], tri[(k + 1) % 3], tri[(k + 2) % 3]
                    mk = ms[k]
                    assert mk is not None
                    new = [[p, mk, r], [mk, q, r]]
                else:
                    k = [j for j in range(3) if ms[j] is None][0]          # the edge left whole: r -> p
                    p, q, r = tri[(k + 1) % 3], tri[(k + 2) % 3], tri[k]
                    m0, m1 = ms[(k + 1) % 3], ms[(k + 2) % 3]              # on p -> q and on q -> r
                    assert m0 is not None and m1 is not None
                    new = [[m0, q, m1]]
                    if np.linalg.norm(self.P[p] - self.P[m1]) <= np.linalg.norm(self.P[m0] - self.P[r]):
                        new += [[p, m0, m1], [p, m1, r]]
                    else:
                        new += [[p, m0, r], [m0, m1, r]]
                self.T[i] = new[0]
                for tr in new[1:]:
                    self.T.append(tr)
                    self.tag.append(self.tag[i])
                    self.alive.append(True)
            total += len(red)
        return total

    def collapse(self) -> int:
        E = self._edges()
        NT = self._node_tris()
        nb: dict[int, set[int]] = {}
        for (a, b) in E:
            nb.setdefault(a, set()).add(b)
            nb.setdefault(b, set()).add(a)
        keys = list(E)
        if not keys:
            return 0
        mids, L = self._mids(keys)
        h = self._h(mids)
        order = np.argsort(L / np.maximum(h, 1e-300))
        busy: set[int] = set()
        done = 0
        for i in order.tolist():
            if L[i] >= COLLAPSE_AT * h[i]:
                break
            a, b = keys[i]
            ts = E[keys[i]]
            if len(ts) != 2 or a in busy or b in busy:
                continue
            feat = self._feature((a, b), ts)
            for u, w in ((a, b), (b, a)):
                if self.lock[u]:
                    continue
                if u in self.curve and not (feat and self.ecurve.get((a, b)) == self.curve[u]):
                    continue
                if u not in self.curve and feat:
                    continue
                if self._can_collapse(u, w, ts, NT, nb, h[i]):
                    self._do_collapse(u, w, ts, NT)
                    busy |= nb.get(u, set()) | nb.get(w, set()) | {u, w}
                    done += 1
                    break
        return done

    def _can_collapse(self, u, w, ts, NT, nb, h) -> bool:
        opp = {v for t in ts for v in self.T[t] if v not in (u, w)}
        if (nb.get(u, set()) & nb.get(w, set())) != opp:
            return False                       # the link condition: the surface stays a surface
        pw = self.P[w]
        for x in nb.get(u, set()) - {w}:
            if np.linalg.norm(self.P[x] - pw) > SPLIT_AT * h:
                return False
            if (min(w, x), max(w, x)) in self._fpairs:
                return False
        for t in NT.get(u, []):
            if t in ts:
                continue
            tri = self.T[t]
            old = [self.P[v] for v in tri]
            new = [pw if v == u else self.P[v] for v in tri]
            n0, n1 = self._normal(*old), self._normal(*new)
            if float(np.dot(n0, n1)) < 0.5 or self._min_angle(*new) < 12.0:
                return False
        return True

    def _do_collapse(self, u, w, ts, NT) -> None:
        for t in ts:
            self.alive[t] = False
        for t in NT.get(u, []):
            if self.alive[t]:
                self.T[t] = [w if v == u else v for v in self.T[t]]

    def flip(self) -> int:
        E = self._edges()
        X = np.array(self.P)
        # every edge measured at once: a flip turns two triangles no other flip of the pass may touch, so what was
        # measured at its start holds for each
        cand = [(e, ts) for e, ts in E.items() if len(ts) == 2 and self.tag[ts[0]] == self.tag[ts[1]]
                and e not in self._kept_pairs]
        if not cand:
            return 0
        ab = np.array([e for e, _ts in cand], np.int64)
        T1, T2 = (np.array([self.T[ts[i]] for _e, ts in cand], np.int64) for i in (0, 1))
        row = np.arange(len(cand))
        i0, j0 = (np.argmax((T != ab[:, :1]) & (T != ab[:, 1:]), axis=1) for T in (T1, T2))
        c, d = T1[row, i0], T2[row, j0]
        # as the first triangle runs: (p, q, c), its edge p -> q; the second runs (q, p, d)
        p, q = T1[row, (i0 + 1) % 3], T1[row, (i0 + 2) % 3]
        old1, old2, new1, new2 = (X[np.column_stack(t)] for t in ((p, q, c), (q, p, d), (p, d, c), (q, c, d)))
        better = (np.minimum(_min_angles(new1), _min_angles(new2))
                  > np.minimum(_min_angles(old1), _min_angles(old2)) + 0.5)
        m0 = _unit(_unit(_normals(old1)) + _unit(_normals(old2)))
        for t in (new1, new2):
            better &= np.einsum("ij,ij->i", _unit(_normals(t)), m0) >= 0.7
        made: set[tuple[int, int]] = set()     # edges this pass made (E is the pass's start)
        busy: set[int] = set()
        done = 0
        for k in np.flatnonzero(better).tolist():
            ts = cand[k][1]
            c_, d_, p_, q_ = int(c[k]), int(d[k]), int(p[k]), int(q[k])
            cd = (min(c_, d_), max(c_, d_))
            if ts[0] in busy or ts[1] in busy or cd in E or cd in made or cd in self._fpairs:
                continue
            self.T[ts[0]], self.T[ts[1]] = [p_, d_, c_], [q_, c_, d_]
            made.add(cd)
            busy |= set(ts)
            done += 1
        return done

    def smooth(self) -> int:
        """Each free node to the middle of the triangles round it, on the CAD, where no triangle there turns or gets a
        sharper corner. Nodes that share no triangle are moved together, so each still sees its neighbours where they
        are (22 Dec: one node at a time, each its own call to the CAD, was two thirds of the re-mesher's time)."""
        X = np.array(self.P)
        rows = np.flatnonzero(self.alive)
        T = np.array([self.T[i] for i in rows], np.int64).reshape(-1, 3)
        tag = np.array([self.tag[i] for i in rows], np.int64)
        tri = np.repeat(np.arange(len(T)), 3)
        o = np.argsort(T.ravel(), kind="stable")
        tri_at, first = tri[o], np.searchsorted(T.ravel()[o], np.arange(len(X) + 1))
        # a node on a CAD curve moves between its two neighbours on it
        beside: dict[int, list[int]] = {}
        for (a, b), ts in self._edges().items():
            if len(ts) == 2 and self.tag[ts[0]] != self.tag[ts[1]]:
                beside.setdefault(a, []).append(b)
                beside.setdefault(b, []).append(a)
        free = [v for v in np.unique(T).tolist() if not self.lock[v]
                and (v not in self.curve or len(beside.get(v, ())) == 2)]
        moved = 0
        for vs in _apart(lambda v: tri_at[first[v]:first[v + 1]], T, np.asarray(free, np.int64)):
            count = first[vs + 1] - first[vs]
            starts = np.r_[0, np.cumsum(count)[:-1]]
            ts = np.concatenate([tri_at[first[v]:first[v + 1]] for v in vs])
            own = np.repeat(np.arange(len(vs)), count)
            at = np.argmax(T[ts] == vs[own][:, None], axis=1)
            Q, k = X[T[ts]], np.arange(len(ts))
            here, nrm = X[vs], _normals(Q)
            area = np.maximum(np.linalg.norm(nrm, axis=1), 1e-300)          # (twice each triangle's)
            n0 = nrm / area[:, None]
            goal = np.add.reduceat(area[:, None] * Q.mean(axis=1), starts, axis=0) / np.add.reduceat(area, starts)[:, None]
            up = _unit(np.add.reduceat(n0, starts, axis=0))
            goal -= np.einsum("ij,ij->i", goal - here, up)[:, None] * up     # along the surface
            curve = np.array([self.curve.get(v, -1) for v in vs.tolist()], np.int64)
            for i in np.flatnonzero(curve >= 0).tolist():
                a, b = beside[int(vs[i])]
                goal[i] = 0.5 * (X[a] + X[b])
            face = tag[ts[starts]]
            before = np.minimum.reduceat(_min_angles(Q), starts)
            todo = np.ones(len(vs), bool)
            for step in (1.0, 0.5):
                spot = here + step * (goal - here)
                self._land(spot, todo, face, curve)
                Q[k, at] = spot[own]
                turned = np.einsum("ij,ij->i", _unit(_normals(Q)), n0) <= 0.5
                ok = todo & ~np.logical_or.reduceat(turned, starts) & (
                    np.minimum.reduceat(_min_angles(Q), starts) >= before - 1e-9)
                X[vs[ok]] = spot[ok]
                todo &= ~ok
                if not todo.any():
                    break
            moved += int((~todo).sum())
        self.P = list(X)
        return moved

    def _land(self, spot: np.ndarray, which: np.ndarray, face: np.ndarray, curve: np.ndarray) -> None:
        """The places `spot` put on the CAD, each on its curve or its face (in place)."""
        if self.cad is None:
            return
        for of, put in ((np.where(curve >= 0, curve, -1), self.cad.project_curve),
                        (np.where(curve >= 0, -1, face), self.cad.project)):
            for t in np.unique(of[which & (of >= 0)]).tolist():
                its = which & (of == t)
                spot[its] = put(int(t), spot[its])

    def run(self, rounds: int = SURFACE_ROUNDS) -> None:
        from meshpipeline.settings.env import optional_env
        dbg = optional_env("FEA_REGION_TRACE", "")
        self.seed()                                       # VER-mark34: rows stay rows
        for r in range(int(rounds)):
            changed = 0
            for name, step in (("split", self.split), ("collapse", self.collapse), ("flip", self.flip),
                               ("smooth", self.smooth)):
                k = step()
                if name != "smooth":
                    changed += k
                if dbg:
                    P, T, _t = self.result()
                    print("trace", r, name, k, "folds", _folds(P, T), file=sys.stderr)
            if not changed:
                break
        for _ in range(3):
            if not self.flip():
                break
            self.smooth()

    def result(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        keep = [i for i, a in enumerate(self.alive) if a]
        return (np.array(self.P), np.array([self.T[i] for i in keep], np.int64).reshape(-1, 3),
                np.array([self._face_of[self.tag[i]] for i in keep], np.int64))


def _normals(Q: np.ndarray) -> np.ndarray:
    """Of triangles (n, 3, 3): their normals, as long as twice their areas."""
    return np.cross(Q[:, 1] - Q[:, 0], Q[:, 2] - Q[:, 0])


def _unit(v: np.ndarray) -> np.ndarray:
    return v / np.maximum(np.linalg.norm(v, axis=1), 1e-300)[:, None]


def _min_angles(Q: np.ndarray) -> np.ndarray:
    """_Patch._min_angle of triangles (n, 3, 3)."""
    u, v, w = Q[:, 1] - Q[:, 0], Q[:, 2] - Q[:, 1], Q[:, 0] - Q[:, 2]
    lu, lv, lw = (np.linalg.norm(x, axis=1) for x in (u, v, w))
    most = np.full(len(Q), -1.0)
    for a, b, la, lb in ((u, w, lu, lw), (u, v, lu, lv), (v, w, lv, lw)):
        most = np.maximum(most, -np.einsum("ij,ij->i", a, b) / np.maximum(la * lb, 1e-300))
    return np.degrees(np.arccos(np.clip(most, -1.0, 1.0)))


def _tri_normal(a, b, c) -> tuple[float, float, float, float]:
    """(the cross product of b - a and c - a, its length - never 0) in plain floats."""
    ax, ay, az = float(a[0]), float(a[1]), float(a[2])
    ux, uy, uz = float(b[0]) - ax, float(b[1]) - ay, float(b[2]) - az
    vx, vy, vz = float(c[0]) - ax, float(c[1]) - ay, float(c[2]) - az
    nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    return nx, ny, nz, max(math.sqrt(nx * nx + ny * ny + nz * nz), 1e-300)


def _folds(P: np.ndarray, T: np.ndarray, cos_at: float = 0.95) -> int:
    """Edges where the two triangles on it fold onto each other (their third corners on the same side, nearly in
    one plane): a surface that overlaps itself there."""
    if not len(T):
        return 0
    a = np.concatenate([T[:, 0], T[:, 1], T[:, 2]])
    b = np.concatenate([T[:, 1], T[:, 2], T[:, 0]])
    c = np.concatenate([T[:, 2], T[:, 0], T[:, 1]])
    n = int(T.max()) + 1
    k = np.minimum(a, b) * n + np.maximum(a, b)
    o = np.argsort(k, kind="stable")
    k, a, b, c = k[o], a[o], b[o], c[o]
    pair = np.flatnonzero(k[1:] == k[:-1])
    if not len(pair):
        return 0
    i, j = pair, pair + 1
    e = P[b[i]] - P[a[i]]
    e /= np.maximum(np.linalg.norm(e, axis=1), 1e-300)[:, None]

    def perp(x):
        u = P[x] - P[a[i]]
        return u - np.einsum("ij,ij->i", u, e)[:, None] * e

    uc, ud = perp(c[i]), perp(c[j])
    cs = np.einsum("ij,ij->i", uc, ud) / np.maximum(np.linalg.norm(uc, axis=1) * np.linalg.norm(ud, axis=1), 1e-300)
    return int(np.count_nonzero(cs > cos_at))


def _sheet_ok(T: np.ndarray) -> bool:
    """A surface sheet: every edge on one or two triangles, run opposite ways by the two (one consistent turn)."""
    if not len(T):
        return True
    a = np.concatenate([T[:, 0], T[:, 1], T[:, 2]])
    b = np.concatenate([T[:, 1], T[:, 2], T[:, 0]])
    n = int(T.max()) + 1
    directed = a * n + b
    if len(np.unique(directed)) != len(directed):
        return False                            # an edge run the same way twice: a fold or a turned triangle
    _k, c = np.unique(np.minimum(a, b) * n + np.maximum(a, b), return_counts=True)
    return bool((c <= 2).all())


# ------------------------------------------------------------------------------------------------ the fill (a child)
#: the fills made so far in the change being made, by what was filled
_FILLED: ContextVar[dict | None] = ContextVar("region_filled", default=None)


@contextmanager
def remembering():
    """Every fill made inside is made once. A tool that comes to the edge of its cut starts again on a wider one with
    the very same cavities to fill (22 Dec: 116 fills for one wall, 60 of them for the second or third time)."""
    if _FILLED.get() is not None:
        yield
        return
    was = _FILLED.set({})
    try:
        yield
    finally:
        _FILLED.reset(was)


def _fill(points: np.ndarray, tris: np.ndarray, samples: np.ndarray, sizes: np.ndarray, *, optimise: bool,
          timeout_s: float) -> tuple[np.ndarray, np.ndarray] | str:
    """_fill_made, once for the same cavity and sizes."""
    known = _FILLED.get()
    if known is None:
        return _fill_made(points, tris, samples, sizes, optimise=optimise, timeout_s=timeout_s)
    h = hashlib.blake2b(b"1" if optimise else b"0")
    for a in (points, tris, samples, sizes):
        h.update(np.ascontiguousarray(a).tobytes())
    key = h.digest()
    if key not in known:
        known[key] = _fill_made(points, tris, samples, sizes, optimise=optimise, timeout_s=timeout_s)
    return known[key]


def _fill_made(points: np.ndarray, tris: np.ndarray, samples: np.ndarray, sizes: np.ndarray, *, optimise: bool,
               timeout_s: float) -> tuple[np.ndarray, np.ndarray] | str:
    """The cavity bounded by `tris` (rows of `points`, one closed surface) filled with tetrahedra by gmsh in a child
    process: (the new inside points, the tets as rows of [points, new points]) or the reason it was not."""
    with tempfile.TemporaryDirectory(prefix="fea_region_") as d:
        src, out = Path(d) / "in.npz", Path(d) / "out.npz"
        np.savez(src, points=points, tris=tris, samples=samples, sizes=sizes, optimise=int(bool(optimise)))
        try:
            p = subprocess.run([sys.executable, "-m", "meshpipeline.engines.gmsh.fea_region_tools", "fill", str(src),
                                str(out)], capture_output=True, text=True, timeout=float(timeout_s),
                               check=False)
        except subprocess.TimeoutExpired:
            return f"the fill did not finish in {timeout_s:.0f} s"
        if p.returncode != 0 or not out.exists():
            tail = (p.stderr or p.stdout or "").strip().splitlines()[-1:] or ["no message"]
            return f"the fill failed ({tail[0][:200]})"
        got = np.load(out)
        if "why" in got.files:
            return str(got["why"])
        return np.asarray(got["inner"], float).reshape(-1, 3), np.asarray(got["tets"], np.int64).reshape(-1, 4)


def _fill_main(src: str, dst: str) -> int:
    import gmsh
    from scipy.spatial import cKDTree
    d = np.load(src)
    P, T = np.asarray(d["points"], float), np.asarray(d["tris"], np.int64)
    S, H = np.asarray(d["samples"], float), np.asarray(d["sizes"], float)
    tree = cKDTree(S) if len(S) else None
    from meshpipeline.settings.env import optional_env
    debug_to = optional_env("FEA_REGION_DEBUG", "")
    gmsh.initialize(["-noenv"], readConfigFiles=False)
    try:
        gmsh.option.setNumber("General.Terminal", 1 if debug_to else 0)
        gmsh.model.add("fill")
        if debug_to:
            np.savez(debug_to, points=P, tris=T)
        s = gmsh.model.addDiscreteEntity(2)
        gmsh.model.mesh.addNodes(2, s, list(range(1, len(P) + 1)), P.ravel().tolist())
        gmsh.model.mesh.addElementsByType(s, 2, [], (T + 1).ravel().tolist())
        loop = gmsh.model.geo.addSurfaceLoop([s])
        v = gmsh.model.geo.addVolume([loop])
        gmsh.model.geo.synchronize()
        gmsh.option.setNumber("Mesh.Algorithm3D", 1)
        gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 1)
        gmsh.option.setNumber("Mesh.MeshSizeFromPoints", 1)
        gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 0)
        gmsh.option.setNumber("Mesh.Optimize", 1)
        gmsh.option.setNumber("Mesh.OptimizeNetgen", int(d["optimise"]))

        def cb(_dim, _tag, x, y, z, lc):
            if tree is None:
                return lc
            dist, i = tree.query((x, y, z), k=min(4, len(S)))
            dist, i = np.atleast_1d(dist), np.atleast_1d(i)
            w = 1.0 / np.maximum(dist, 1e-12) ** 2
            return float(min(lc, float((w * H[i]).sum() / w.sum())))

        gmsh.model.mesh.setSizeCallback(cb)
        gmsh.model.mesh.generate(3)
        for how in (optional_env("FEA_REGION_OPT", "Relocate3D,,Netgen").split(",") if int(d["optimise"]) else []):
            gmsh.model.mesh.optimize(how, niter=2)
        tags, xyz, _ = gmsh.model.mesh.getNodes()
        tags = np.asarray(tags, np.int64)
        X = np.asarray(xyz, float).reshape(-1, 3)
        row = np.full(int(tags.max()) + 1, -1, np.int64)
        old = tags <= len(P)
        if not np.array_equal(np.sort(tags[old]), np.arange(1, len(P) + 1)):
            np.savez(dst, why="the fill lost a node of the boundary")
            return 0
        if np.abs(X[old] - P[tags[old] - 1]).max() > 0.0:
            np.savez(dst, why="the fill moved a node of the boundary")
            return 0
        row[tags[old]] = tags[old] - 1
        new = np.flatnonzero(~old)
        row[tags[new]] = len(P) + np.arange(len(new))
        et, en = gmsh.model.mesh.getElementsByType(4, v)
        tets = row[np.asarray(en, np.int64).reshape(-1, 4)]
        np.savez(dst, inner=X[new], tets=tets)
        return 0
    except Exception as exc:  # noqa: BLE001 - said to the parent as the reason
        np.savez(dst, why=f"the fill failed ({type(exc).__name__}: {str(exc)[:160]})")
        return 0
    finally:
        gmsh.finalize()


# ------------------------------------------------------------------------------------------------ measures
#: the route's limit checks -> engines/fea_quality.element_measures fields
FIELD_OF = {"fea_min_scaled_jacobian": "scaled_jacobian", "fea_max_jacobian_ratio": "jac_ratio",
            "fea_max_aspect_ratio": "aspect", "fea_min_dihedral_deg": "min_dihedral",
            "fea_max_dihedral_deg": "max_dihedral"}


def _past_rows(mesh, rows: np.ndarray, order: int) -> np.ndarray:
    """The elements of `rows` past any of the route's limits, or inside out."""
    from meshpipeline.engines.fea_quality import element_measures, limits_for
    rows = np.asarray(rows, np.int64)
    if not len(rows):
        return rows
    ix = _Ix(mesh)
    m = element_measures(_el_X(ix.X, ix.C[rows], ix.M[rows] if ix.M is not None else None))
    bad = m["min_detj"] <= 0
    for k, _l, op, v, _s in limits_for(order):
        a = m[FIELD_OF[k]]
        bad |= (a < v) if op == ">=" else (a > v)
    return rows[bad]


def _past_each(X: np.ndarray, order: int) -> np.ndarray:
    """Per element, how many of the route's limits it is past; an inside-out one counts past them all."""
    from meshpipeline.engines.fea_quality import element_measures, limits_for
    lims = limits_for(order)
    out = np.zeros(len(X), np.int64)
    for s in range(0, len(X), 50_000):
        m = element_measures(X[s:s + 50_000])
        for k, _l, op, v, _s in lims:
            a = m[FIELD_OF[k]]
            out[s:s + 50_000] += (a < v) if op == ">=" else (a > v)
        out[s:s + 50_000] += (len(lims) + 1) * (m["min_detj"] <= 0)
    return out


def _smooth_new(X: np.ndarray, C: np.ndarray, first_inner: int) -> np.ndarray:
    """VER-mark26: the new elements' own inside points (rows from `first_inner` on) moved, a few rounds, each move
    raising the worst element round its point (_shift_nodes); the cut-out's boundary never
    moves. Kept only when no more of the new elements are past a limit or inside out; X as it was otherwise."""
    n_inner = len(X) - int(first_inner)
    if n_inner <= 0 or n_inner > SMOOTH_MAX_NODES or not len(C):
        return X
    try:
        Y, moved = _shift_nodes(X, C, np.arange(int(first_inner), len(X)), sweeps=SMOOTH_SWEEPS)
        if not moved:
            return X
        a, b = _limits(X[C], 1), _limits(Y[C], 1)
        if b["inverted"] > a["inverted"] or b["past"] > a["past"]:
            return X
        return Y
    except Exception:  # noqa: BLE001 - not smoothed: as gmsh left it
        return X


#: the rounds of quality-driven smoothing of a fill's inside points, and the most points smoothed (a larger fill is
#: left as gmsh's optimisers made it)
SMOOTH_SWEEPS = 4
SMOOTH_MAX_NODES = 20_000


#: the most threads one whole-mesh measure uses (numpy's own copies fill the memory bandwidth past this)
MEASURE_THREADS = 8


def _limits(mesh_or_X, order: int) -> dict:
    """Elements past each of the route's limits (engines/fea_quality.limits_for), and the inverted ones."""
    from meshpipeline.engines.fea_quality import element_measures, limits_for
    X = mesh_or_X
    if not len(X):
        return {"past": 0, "by_check": {}, "inverted": 0, "worst_shape": None}
    lim = {k: (op, v) for k, _l, op, v, _s in limits_for(order)}
    by = dict.fromkeys(lim, 0)
    inv = 0
    worst = math.inf
    field_of = FIELD_OF
    from concurrent.futures import ThreadPoolExecutor
    cuts = range(0, len(X), 50_000)
    with ThreadPoolExecutor(max(1, min(len(cuts), len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity")
                                       else os.cpu_count() or 1, MEASURE_THREADS))) as pool:
        measured = list(pool.map(lambda s: element_measures(X[s:s + 50_000]), cuts))
    for m in measured:
        inv += int(np.count_nonzero(m["min_detj"] <= 0))
        worst = min(worst, float(m["scaled_jacobian_curved"].min()))   # the hold's own figure (_sj)
        for k, (op, v) in lim.items():
            a = m[field_of[k]]
            by[k] += int(np.count_nonzero(a < v if op == ">=" else a > v))
    return {"past": int(sum(by.values())), "by_check": by, "inverted": inv, "worst_shape": worst}


def past_bits(m: dict[str, np.ndarray], order: int) -> np.ndarray:
    """Per element of element_measures' own figures, which limits it is past: bit k for the k-th limit, the next bit
    for an inside-out element."""
    from meshpipeline.engines.fea_quality import limits_for
    lims = limits_for(order)
    out = (np.asarray(m["min_detj"]) <= 0).astype(np.uint16) << len(lims)
    for j, (k, _l, op, v, _s) in enumerate(lims):
        a = np.asarray(m[FIELD_OF[k]])
        out |= ((a < v) if op == ">=" else (a > v)).astype(np.uint16) << j
    return out


def limits_of_bits(bits: np.ndarray, held_shape: np.ndarray) -> dict:
    """_limits, from what past_bits and the held shape (scaled_jacobian_curved) say of the elements."""
    from meshpipeline.engines.fea_quality import limits_for
    lims = limits_for(2)
    by = {row[0]: int(np.count_nonzero(bits & (1 << j))) for j, row in enumerate(lims)}
    return {"past": sum(by.values()), "by_check": by, "inverted": int(np.count_nonzero(bits & (1 << len(lims)))),
            "worst_shape": float(held_shape.min()) if len(held_shape) else math.inf}


#: the meshes last measured whole -> their limits: every try of a local change starts from the same mesh
_MEASURED: list[tuple[Any, Any, int, dict]] = []


def known_limits(mesh, order: int, limits: dict) -> None:
    """The mesh's limits as measured elsewhere, so they are not measured again."""
    _MEASURED.insert(0, (mesh, mesh.xyz, order, limits))
    del _MEASURED[2:]


def _mesh_limits(mesh, ix: _Ix, order: int) -> dict:
    for m, xyz, o, got in _MEASURED:
        if m is mesh and xyz is mesh.xyz and o == order:
            return got
    got = _limits(_el_X(ix.X, ix.C, ix.M), order)
    rim = _RIM.get()
    if rim is not None:                   # (a cut: the whole mesh's figures, the elements outside it counted before)
        out = rim.outside
        got = {"past": got["past"] + out["past"], "inverted": got["inverted"] + out["inverted"],
               "by_check": {k: v + out["by_check"].get(k, 0) for k, v in got["by_check"].items()},
               "worst_shape": min(got["worst_shape"], out["worst_shape"])}
    _MEASURED.insert(0, (mesh, mesh.xyz, order, got))
    del _MEASURED[2:]
    return got


def _el_X(X: np.ndarray, C: np.ndarray, M: np.ndarray | None) -> np.ndarray:
    return X[np.concatenate([C, M], axis=1)] if M is not None else X[C]


def _surface_size(X: np.ndarray, T: np.ndarray, sel: np.ndarray) -> float | None:
    """The mean edge (m) of the surface triangles `sel` - the route's size measure (engines/mark_measure.size_at)."""
    if not sel.any():
        return None
    p = X[T[sel]]
    e = np.concatenate([np.linalg.norm(p[:, a] - p[:, b], axis=1) for a, b in ((0, 1), (1, 2), (2, 0))])
    return float(e.mean())


def _patch_size(P, T, core_pts: np.ndarray, reach: float) -> float | None:
    """The mean edge (m) of a re-meshed surface patch's triangles at the core - the run's check's own measure (a
    triangle whose middle is within half the old core size of a core node)."""
    from scipy.spatial import cKDTree
    P, T = np.asarray(P, float), np.asarray(T, np.int64).reshape(-1, 3)
    if not len(T) or not len(core_pts):
        return None
    near = cKDTree(core_pts).query(P[T].mean(axis=1))[0] <= 0.5 * reach
    return _surface_size(P, T, near)


def _jumps(X: np.ndarray, C: np.ndarray) -> dict:
    from meshpipeline.engines.fea_grading import size_jumps
    return size_jumps(X, C) if len(C) else {}


#: the most rays wall_thickness walks
WALL_RAYS = 300


def _neighbours(C: np.ndarray, n: int) -> np.ndarray:
    """(E, 4): the tet across each face (face k opposite corner k), -1 on the part's surface."""
    fk = _key3(C[:, TET_FACES].reshape(-1, 3), n)
    o = np.argsort(fk, kind="stable")
    same = np.flatnonzero(fk[o][1:] == fk[o][:-1])
    nb = np.full(len(fk), -1, np.int64)
    a, b = o[same], o[same + 1]
    nb[a], nb[b] = b // 4, a // 4
    return nb.reshape(-1, 4)


#: across this face the mesh goes on, outside the cut
CUT_AWAY = -2


#: the neighbours of the last meshes asked about, by the mesh
_NEAR: list[tuple] = []


def _joined(ix: _Ix) -> np.ndarray:
    """_neighbours of a mesh, read once."""
    for of, nb in tuple(_NEAR):
        if of is ix.of:
            return nb
    nb = _neighbours(ix.C, len(ix.X))
    _NEAR[:] = [(ix.of, nb), *_NEAR[:1]]
    return nb


def _across(ix: _Ix) -> np.ndarray:
    """_neighbours; on a cut, a face it goes through reads CUT_AWAY, never the part's surface."""
    rim = _RIM.get()
    if rim is None:
        return _joined(ix)
    if rim.known is None or rim.known[0] is not ix.of:
        nb = _joined(ix).copy()
        fk = _key3(ix.C[:, TET_FACES].reshape(-1, 3), len(ix.X)).reshape(-1, 4)
        nb[(nb < 0) & ~np.isin(fk, _key3(ix.T, len(ix.X)))] = CUT_AWAY
        rim.known = (ix.of, nb, ix.ids, ix.el_tags)
    return rim.known[1]


class _Cells:
    """A mesh to walk through, element by element. On a cut the walk goes on in the larger mesh where the cut ends, and
    comes back where it enters the cut again (22 Dec: one line running the long way through a part made the cut five
    times wider, until it was the whole mesh of 2 million, and every step after that cost the whole mesh)."""

    def __init__(self, X: np.ndarray, C: np.ndarray, nb: np.ndarray):
        self.X, self.C, self.nb = X, C, nb
        rim = _RIM.get()
        self.rim = rim if rim is not None and rim.known is not None and rim.known[1] is nb else None
        self._row: dict[int, int] | None = None

    def corners(self, t: int) -> np.ndarray:
        return self.X[self.C[t]]

    def across(self, t: int, k: int) -> tuple | None:
        """(the mesh, the element behind face `k` of `t`, the face of it that is); None on the part's surface."""
        nxt = int(self.nb[t, k])
        if nxt == CUT_AWAY:
            if self.rim is None or self.rim.rest is None or self.rim.known is None:
                raise PastTheRim
            return self.rim.rest.enter(self, self.rim.known[2][self.C[t][list(TET_FACES[k])]])
        return None if nxt < 0 else (self, nxt, int(np.flatnonzero(self.nb[nxt] == t)[0]))

    def row_of(self, tag: int) -> int:
        if self._row is None:
            assert self.rim is not None and self.rim.known is not None, "rows are read only on a cut"
            self._row = {int(v): i for i, v in enumerate(self.rim.known[3].tolist())}
        return self._row[int(tag)]


def _leave(P: np.ndarray, s: tuple, d: tuple, skip: int) -> tuple[float, int, tuple | None]:
    """(how far along the line s + x d it leaves the tetrahedron P, the face it leaves by, that face's outward normal);
    never by the face `skip` it came in through. (Plain floats: a line through a part is hundreds of these.)"""
    best, k_out, n_out = math.inf, -1, None
    Q = P.tolist()
    for k, (i, j, m) in enumerate(TET_FACES):
        if k == skip:
            continue
        (ax, ay, az), (bx, by, bz), (cx, cy, cz), (ox, oy, oz) = Q[i], Q[j], Q[m], Q[k]
        ux, uy, uz, vx, vy, vz = bx - ax, by - ay, bz - az, cx - ax, cy - ay, cz - az
        nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        if nx * (ox - ax) + ny * (oy - ay) + nz * (oz - az) > 0:
            nx, ny, nz = -nx, -ny, -nz                   # outward: away from the corner opposite
        den = nx * d[0] + ny * d[1] + nz * d[2]
        if den <= 1e-300:
            continue
        x = (nx * (ax - s[0]) + ny * (ay - s[1]) + nz * (az - s[2])) / den
        if x > 1e-12 and x < best:
            best, k_out, n_out = x, k, (nx, ny, nz)
    return best, k_out, n_out


def _walk(cells, t0: int, s: np.ndarray, d: np.ndarray, max_steps: int = 20_000, stop: float = math.inf,
          path: list | None = None):
    """Along the line s + x d (starting inside tet t0's face on the surface) to where it leaves the part: (the distance,
    the element layers, the outward normal of the face it leaves by, the elements met) - each element passed counted by
    the share of its own depth along the line that the line runs inside it (one crossed face to face counts 1, one
    clipped at a corner a fraction), so a wall one element layer thick reads 1 however many tets that layer is cut into
    (VER-mark29: the same count as clipping the line against every element by hand). `stop`: the count ends there (a
    line of known length), the normal then None. None when the line cannot be followed. `path` gets the elements met
    (-1 for one outside a cut)."""
    t, skip, x0, layers, met = t0, -1, 0.0, 0.0, 0
    home = cells
    s_, d_ = tuple(float(v) for v in s), tuple(float(v) for v in d)
    for _ in range(max_steps):
        P = cells.corners(t)
        best, k_out, n_out = _leave(P, s_, d_, skip)
        if k_out < 0:
            return None
        proj = P @ d
        depth = max(float(proj.max() - proj.min()), 1e-300)
        met += 1
        if path is not None:
            path.append(t if cells is home else -1)
        if best >= stop:
            return stop, layers + (stop - x0) / depth, None, met
        layers += (best - x0) / depth
        x0 = best
        got = cells.across(t, k_out)
        if got is None:
            n = np.asarray(n_out)
            return best, layers, n / max(float(np.linalg.norm(n)), 1e-300), met
        cells, t, skip = got
    return None


#: VER-mark29: the thin end of a wall - the n_through_wall tool, the AI finder's figure and the AI loop's verdict all
#: read this low percentile of the per-line element layer counts across an area. The median let a wall's thick part
#: hide its thin end (blade S2: median 1.8 while a tenth of the lines read under 1.54, lowest 1.17, so "3 through"
#: was sized on a 1.1 mm wall where 0.55-0.86 mm was flagged); the single lowest line is one line's luck.
WALL_PCT = 10.0
#: a line counts as across a wall only when it leaves through a face turned against the one it entered by (a wall,
#: not a corner or along a plate's length): the finder's own test
WALL_OPPOSED = 0.5


def through_layers(X: np.ndarray, C: np.ndarray, starts, o: np.ndarray, d: np.ndarray,
                   nb: np.ndarray | None = None, length: np.ndarray | None = None, met: list | None = None,
                   paths: list | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """VER-mark29, the one through-wall measure (the tool, the AI finder and the AI loop): per line from origin o[i]
    (on a wall face of tet starts[i]) along the unit inward direction d[i] to where it leaves the part (or for
    length[i] when given): (the wall's thickness, the element layers crossed - see _walk, across a wall or not). NaN
    where a line could not be walked. Any length unit (X's). `met`, a list, gets how many elements each line met, `paths`
    which."""
    X = np.asarray(X, float)
    C = np.asarray(C)[:, :4]
    cells = _Cells(X, C, _neighbours(C, len(X)) if nb is None else nb)
    m = len(o)
    th, ly, across = np.full(m, np.nan), np.full(m, np.nan), np.zeros(m, bool)
    for i in range(m):
        stop = math.inf if length is None else float(length[i])
        path: list | None = None if paths is None else []
        r = _walk(cells, int(starts[i]), np.asarray(o[i], float), np.asarray(d[i], float), stop=stop, path=path)
        if paths is not None:
            paths.append(path)
        if met is not None:
            met.append(0 if r is None else r[3])
        if r is not None:
            th[i], ly[i] = r[0], r[1]
            across[i] = r[2] is None or float(np.dot(r[2], d[i])) > WALL_OPPOSED
    return th, ly, across


def wall_layers(mesh, region, under: float | None = None) -> dict | None:
    """VER-mark29: the wall across an area, measured on lines from its surface triangles inward (at most WALL_RAYS),
    only those across a wall: {"wall_m": thickness at the thin end (WALL_PCT), "layers": element layers at the thin
    end (WALL_PCT), "lowest": the fewest on one line, "median": the median, "lines": how many}; None when no line
    crosses a wall there. `under`: "short", the rows of the elements on the lines with fewer layers than that, too."""
    ix = _Ix(mesh)
    rows = _rows(region)
    on = np.zeros(len(ix.X), bool)
    on[ix.C[rows].ravel()] = True
    tsel = on[ix.T].all(axis=1)
    if not tsel.any():
        return None
    fk = _key3(ix.C[:, TET_FACES].reshape(-1, 3), len(ix.X))
    o = np.argsort(fk)
    tk = _key3(ix.T, len(ix.X))
    at = o[np.clip(np.searchsorted(fk[o], tk), 0, len(fk) - 1)]
    found = fk[at] == tk
    tet = at // 4
    A, B, Cc = ix.X[ix.T[:, 0]], ix.X[ix.T[:, 1]], ix.X[ix.T[:, 2]]
    n = np.cross(B - A, Cc - A)
    n /= np.maximum(np.linalg.norm(n, axis=1), 1e-300)[:, None]
    inside = ix.X[ix.C[tet]].mean(axis=1) - (A + B + Cc) / 3.0
    n *= np.where(np.einsum("ij,ij->i", n, inside) < 0, -1.0, 1.0)[:, None]
    pick = np.flatnonzero(tsel & found)
    if len(pick) > WALL_RAYS:
        pick = pick[np.linspace(0, len(pick) - 1, WALL_RAYS).astype(int)]
    s = (A[pick] + B[pick] + Cc[pick]) / 3.0
    paths: list | None = None if under is None else []
    th, ly, across = through_layers(ix.X, ix.C, tet[pick], s, n[pick], nb=_across(ix), paths=paths)
    ok = across & np.isfinite(th) & np.isfinite(ly)
    if not ok.any():
        return None
    out: dict[str, Any] = {"wall_m": float(np.percentile(th[ok], WALL_PCT)), "layers": float(np.percentile(ly[ok], WALL_PCT)),
           "lowest": float(ly[ok].min()), "median": float(np.median(ly[ok])), "lines": int(ok.sum())}
    if paths is not None:
        out["short"] = np.array(sorted({t for i in np.flatnonzero(ok & (ly < under)).tolist() for t in paths[i]}),
                                np.int64)
        if len(out["short"]) and out["short"][0] < 0:
            raise PastTheRim
    return out


# ------------------------------------------------------------------------------------------------ the rebuild
def _surface_capped(ix: _Ix, hs: np.ndarray) -> np.ndarray:
    """VER-mark28: a surface node's size is at most its own surface edges' mean - its tets' edges into a coarser
    inside overstate it, and on a small round (a bolt hole beside a plate) the finer cap then let the new chords sag
    further off the CAD than the old ones."""
    if not len(ix.T):
        return hs
    E = ix.T[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
    L = np.linalg.norm(ix.X[E[:, 0]] - ix.X[E[:, 1]], axis=1)
    s, c = np.zeros(len(ix.X)), np.zeros(len(ix.X))
    np.add.at(s, E.ravel(), np.repeat(L, 2))
    np.add.at(c, E.ravel(), 1.0)
    on = c > 0
    out = np.array(hs, float, copy=True)
    out[on] = np.minimum(out[on], s[on] / c[on])
    return out


def _kept_faces(ix: _Ix, on_r: np.ndarray, core_pts: np.ndarray | None, hs: np.ndarray):
    """VER-mark28: a coarser ask coarsens the CAD faces it was marked on and the plain faces round them; a face its
    room reaches that the mesh holds finer than the marked one (a bolt hole's bore beside the plate marked: a
    feature the route refined) keeps its own size - (a tree of their surface nodes, their sizes) or
    (None, None). Without it the room took the target too and a hole beside the mark lost its ring."""
    from scipy.spatial import cKDTree
    if core_pts is None or not len(core_pts) or not len(ix.T):
        return None, None
    tri_r = on_r[ix.T].all(axis=1)
    rt = np.flatnonzero(tri_r)
    if not len(rt):
        return None, None
    nodes = np.unique(ix.T[rt].ravel())
    d, i = cKDTree(core_pts).query(ix.X[nodes])
    on_core = np.zeros(len(ix.X), bool)
    on_core[nodes[d <= 1e-12]] = True
    marked = np.unique(ix.tag[rt[on_core[ix.T[rt]].any(axis=1)]])
    if not len(marked):
        return None, None
    h_marked = float(np.median(hs[np.unique(ix.T[rt[np.isin(ix.tag[rt], marked)]].ravel())]))
    finer = [t for t in np.unique(ix.tag[rt]).tolist() if t not in set(marked.tolist())
             and float(np.median(hs[np.unique(ix.T[rt[ix.tag[rt] == t]].ravel())])) < h_marked / growth_now()]
    keep = rt[np.isin(ix.tag[rt], finer)]
    if not len(keep):
        return None, None
    pn = np.unique(ix.T[keep].ravel())
    pn = pn[~on_core[pn]]
    if not len(pn):
        return None, None
    return cKDTree(ix.X[pn]), hs[pn]


def _sizing(ix: _Ix, sel: np.ndarray, target: float | None, core_pts: np.ndarray | None, mode: str,
            law: Callable | None = None) -> Callable:
    """The size wanted at any point of the region: from the kept elements' own size at the region's edge, growing
    by GROWTH per layer, to `target` at the core ("finer": never coarser than either; "coarser": up to the target;
    "same": the old elements' own size there, smoothed). VER-mark27: at the growth with_room gives the area room for,
    so the size reaches the kept elements' own at the seam. VER-mark31: `law`, when given, is the size wanted at
    any point in place of the target round the core (bands along an edge); the old elements' own size and the
    grading from the kept ones still bound it."""
    from scipy.spatial import cKDTree

    from meshpipeline.engines.fea_grading import node_sizes
    kept = ~sel
    on_k = np.zeros(len(ix.X), bool)
    on_k[ix.C[kept].ravel()] = True
    on_r = np.zeros(len(ix.X), bool)
    on_r[ix.C[sel].ravel()] = True
    edge_nodes = np.flatnonzero(on_k & on_r)
    hs, _e = node_sizes(ix.X, ix.C)
    hs = _surface_capped(ix, hs)
    g = growth_now() - 1.0
    tb = cKDTree(ix.X[edge_nodes]) if len(edge_nodes) else None
    hb = hs[edge_nodes] if len(edge_nodes) else np.zeros(0)
    tc = cKDTree(core_pts) if core_pts is not None and len(core_pts) else None
    # a point inside the core is within about half an old edge of one of its nodes: that far counts as inside
    inside_reach = 0.0
    if tc is not None and core_pts is not None and len(core_pts) > 1:
        dd = tc.query(core_pts, k=2)[0][:, 1]
        inside_reach = 0.6 * float(np.median(dd))
    rn = np.flatnonzero(on_r)
    to = cKDTree(ix.X[rn])
    ho = hs[rn]
    tp, hp = _kept_faces(ix, on_r, core_pts, hs) if mode == "coarser" else (None, None)

    # VER-any8: "smooth" averages the old sizes over many more neighbours - the size field there is smoothed
    k_old = SMOOTH_NEIGHBOURS if mode == "smooth" else 6

    def old(P: np.ndarray) -> np.ndarray:
        d, i = to.query(P, k=min(k_old, len(rn)))
        d, i = np.atleast_2d(d), np.atleast_2d(i)
        w = 1.0 / np.maximum(d, 1e-12)
        return (w * ho[i]).sum(axis=1) / w.sum(axis=1)

    def old_min(P: np.ndarray) -> np.ndarray:
        # VER-mark28: the finest of the old nodes round a point - the averaged size let a finer ask put coarser
        # elements than before on a small curved face beside a large flat one (the surface then left the CAD further)
        i = np.atleast_2d(to.query(P, k=min(6, len(rn)))[1])
        return ho[i].min(axis=1)

    def size(P: np.ndarray) -> np.ndarray:
        P = np.asarray(P, float).reshape(-1, 3)
        if mode in ("same", "smooth") or target is None:
            h = old(P)
        elif law is not None:
            h = np.asarray(law(P), float)
        elif tc is not None:
            dc = np.maximum(tc.query(P)[0] - inside_reach, 0.0)
            h = target + g * dc if mode == "finer" else np.full(len(P), float(target))
        else:
            h = np.full(len(P), float(target))
        if mode == "finer":
            h = np.minimum(h, old_min(P))       # a finer ask never makes any spot coarser than it was
        elif mode == "coarser" and target is not None:
            # VER-any7: a coarser ask never makes any spot finer than it was - the room round the area (deep inside the
            # part, where the elements were larger than the size asked) kept its own size. Before, the whole room was
            # filled at the size asked: at the c04 spot on cs_00005044 "even it out" at 1.97 mm replaced 4,373
            # elements by 22,553 and left a worst shape of 0.09, so it was refused
            h = np.maximum(h, old(P))
        if tb is not None:
            db, ib = tb.query(P)
            h = np.minimum(h, hb[ib] + g * db)  # graded from the kept elements round it
        if tp is not None and hp is not None:
            dp, ip = tp.query(P)
            h = np.minimum(h, hp[ip] + g * dp)  # the faces not marked keep their own size, graded from them
        return np.maximum(h, 1e-9)

    return size


def region_cap(mesh, rows: np.ndarray) -> int:
    """The most elements the area `rows` may hold after a change: the build's limit (_MOST) less the elements kept."""
    most = _MOST.get()
    if not most:
        from meshpipeline.settings.policy import CELL_BUILD_WITHOUT_ASKING
        most = int(CELL_BUILD_WITHOUT_ASKING)
    return int(most) - (len(np.asarray(mesh.elements)) - len(np.asarray(rows)))


def region_asks(mesh, rows: np.ndarray, target_m: float) -> float:
    """About how many elements the area `rows` holds once filled at `target_m`: its own count, times the cube of how
    much finer the size is than its own (median edge) now - measured on this mesh, no rule of thumb."""
    ix = _Ix(mesh)
    r = np.asarray(rows, np.int64)
    if not len(r):
        return 0.0
    h = float(np.median(_edge_len(ix.X, ix.C[r])))
    return float(len(r)) * (h / float(target_m)) ** 3


def region_fits(mesh, rows: np.ndarray, target_m: float) -> tuple[float, int, float]:
    """(what the size asks, the room the build leaves, the finest size that fits in it - inf when none does)."""
    asks, room = region_asks(mesh, rows, target_m), region_cap(mesh, rows)
    fits = float(target_m) * (asks / room) ** (1.0 / 3.0) * (1.0 + 1e-9) if room > 0 else math.inf
    return asks, room, fits


def _count_words(n: float) -> str:
    return f"{n / 1e6:.1f} M" if n >= 1e6 else f"{int(round(n)):,}"


def _rebuild(mesh, cad, rows: np.ndarray, *, target_m: float | None, mode: str, core_rows: np.ndarray | None,
             surface: bool, optimise: bool, typed: bool = False,
             law: Callable | None = None) -> tuple[object, dict] | str:
    """The region's elements replaced: its part of the surface re-meshed on the CAD (unless `surface` is off), the
    cavity filled. (the new mesh, facts) or the plain reason it could not be. `typed`: the size is the user's own,
    met as typed (no step under it unless the surface would stay short of it). A size that would make more elements
    than one local change may (region_cap) is refused before the mesher starts, with the size that fits."""
    if target_m:
        asks, room, fits = region_fits(mesh, rows if core_rows is None else core_rows, target_m)
        if asks > room:
            return (f"{float(target_m) * 1e3:.3g} mm there would make about {_count_words(asks)} elements, more than "
                    f"the {_count_words(max(room, 0))} this build has room for"
                    + (f"; {fits * 1e3:.3g} mm or more fits" if math.isfinite(fits) else ""))
    ix = _Ix(mesh)
    n = len(ix.X)
    sel = np.zeros(len(ix.C), bool)
    sel[rows] = True
    sel = _clean(ix, sel)
    _within_rim(mesh, sel)
    if sel.all():
        return "the region is the whole part; a whole-part change is a new mesh, not a local one"
    kept = ~sel
    on_k = np.zeros(n, bool)
    on_k[ix.C[kept].ravel()] = True
    faces = ix.C[sel][:, TET_FACES].reshape(-1, 3)
    fk = _key3(faces, n)
    u, inv, cnt = np.unique(fk, return_inverse=True, return_counts=True)
    cav = faces[cnt[inv] == 1]
    cav_k = fk[cnt[inv] == 1]
    tk = _key3(ix.T, n)
    is_surf = np.isin(cav_k, tk)
    iface = cav[~is_surf]
    patch_rows = np.flatnonzero(np.isin(tk, cav_k))
    patch_T, patch_tag = ix.T[patch_rows].copy(), ix.tag[patch_rows]
    # a face two bodies share is turned for one of them: every triangle here is turned as the area's elements see it
    # (and back when the surface is written), or the sheet reads as folded
    seen = cav.copy()
    inward = np.isin(np.flatnonzero(cnt[inv] == 1) % 4, (1, 3))            # TET_FACES runs these two inwards
    seen[inward] = seen[inward][:, [0, 2, 1]]
    seen = seen[is_surf][np.argsort(cav_k[is_surf])]
    seen = seen[np.searchsorted(np.sort(cav_k[is_surf]), _key3(patch_T, n))] if len(patch_T) else patch_T
    first = np.argmax(seen == patch_T[:, :1], axis=1) if len(patch_T) else np.zeros(0, np.int64)
    turned = np.zeros(int(ix.tag.max()) + 1 if len(ix.tag) else 1, bool)
    if len(patch_T):
        away = seen[np.arange(len(seen)), (first + 1) % 3] != patch_T[:, 1]
        votes = np.bincount(patch_tag, weights=np.where(away, 1.0, -1.0), minlength=len(turned))
        turned = votes > 0
        flip_rows = turned[patch_tag]
        patch_T[flip_rows] = patch_T[flip_rows][:, [0, 2, 1]]
    kc = ix.C[kept]
    target_core = None
    if core_rows is not None and len(core_rows):
        target_core = ix.X[np.unique(ix.C[core_rows].ravel())]
    size = _sizing(ix, sel, target_m, target_core, mode, law)
    # the surface patch, re-meshed on the CAD
    used = np.unique(patch_T.ravel()) if len(patch_T) else np.zeros(0, np.int64)
    loc = np.full(n, -1, np.int64)
    loc[used] = np.arange(len(used))
    if surface and len(patch_T):
        # the kept elements' edges between two of the patch's nodes (as the patch numbers them)
        ka = np.concatenate([kc[:, a] for a, _b in EDGES]) if len(kc) else np.zeros(0, np.int64)
        kb = np.concatenate([kc[:, b] for _a, b in EDGES]) if len(kc) else np.zeros(0, np.int64)
        both = (loc[ka] >= 0) & (loc[kb] >= 0)
        la_, lb_ = loc[ka[both]], loc[kb[both]]
        kp = {(int(x), int(y)) for x, y in zip(np.minimum(la_, lb_).tolist(), np.maximum(la_, lb_).tolist(),
                                                strict=True)}
        mild = False
        if mode == "finer" and target_m and core_rows is not None and len(core_rows):
            cn = np.zeros(len(ix.X), bool)
            cn[ix.C[core_rows].ravel()] = True
            h_old = _surface_size(ix.X, ix.T, cn[ix.T].all(axis=1))       # the size the check measures there
            if h_old is None:
                h_old = float(np.median(_edge_len(ix.X, ix.C[core_rows])))
            mild = h_old < MILD_FINER * float(target_m)
        # (VER-mark31: bands along an edge are sized band by band for their own walls - met as sized, like a typed
        # size: the step under cost a blade's band 1.6 times the elements it needed)
        typed = typed or law is not None
        s_size = (lambda P: SURFACE_FINER * size(P)) if mild and not typed else size
        pa = _Patch(ix.X[used], loc[patch_T], patch_tag, on_k[used], cad, s_size, kp)
        pa.run()
        PP, PT, Ptag = pa.result()
        if mild and typed and target_core is not None and target_m is not None:
            # VER-mark30: the typed size first; the step under it only when the surface stays short of the size,
            # and then whichever lands nearer the size typed (the run's check says the size reached either way)
            reach = float(np.median(_edge_len(ix.X, ix.C[core_rows])))
            got = _patch_size(PP, PT, target_core, reach)
            if got is not None and got > (1.0 + REACHED) * float(target_m):
                pb = _Patch(ix.X[used], loc[patch_T], patch_tag, on_k[used], cad,
                            lambda P: SURFACE_FINER * size(P), kp)
                pb.run()
                Q = pb.result()
                q = _patch_size(Q[0], Q[1], target_core, reach)
                if q is not None and _sheet_ok(Q[1]) and \
                        abs(np.log(q / float(target_m))) < abs(np.log(got / float(target_m))):
                    PP, PT, Ptag = Q
        if not _sheet_ok(PT):
            return "the surface there could not be re-meshed as one clean sheet"
    else:
        PP, PT, Ptag = ix.X[used], loc[patch_T], patch_tag
    # the patch's nodes as mesh rows: old nodes keep their rows, new ones after every old row
    prow = np.empty(len(PP), np.int64)
    prow[: len(used)] = used
    prow[len(used):] = n + np.arange(len(PP) - len(used))
    X_all = np.concatenate([ix.X, PP[len(used):]]) if len(PP) > len(used) else ix.X.copy()
    # the patch's old nodes where it left them (only the unlocked ones move: no kept element holds them)
    X_all[used] = PP[: len(used)]
    PT_rows = prow[PT] if len(PT) else np.zeros((0, 3), np.int64)
    closed = np.concatenate([iface, PT_rows]) if len(PT_rows) else iface
    bn = np.unique(closed.ravel())
    lb = np.full(len(X_all), -1, np.int64)
    lb[bn] = np.arange(len(bn))
    # closed and manifold: every edge on exactly two triangles
    nn = len(X_all)
    e = np.sort(np.concatenate([closed[:, [0, 1]], closed[:, [1, 2]], closed[:, [2, 0]]]), axis=1)
    _ek, ec = np.unique(e[:, 0] * nn + e[:, 1], return_counts=True)
    if (ec != 2).any():
        return "the region's boundary is not one closed surface after the surface was re-meshed"
    # the size inside: sampled on the old region's nodes and the new surface
    on_r = np.zeros(n, bool)
    on_r[ix.C[sel].ravel()] = True
    samp = np.concatenate([ix.X[on_r], PP])
    hs = size(samp)
    expect = max(1.0, float(sel.sum()) * (np.median(_edge_len(ix.X, ix.C[sel])) / max(float(np.median(hs)), 1e-12)) ** 3)
    filled = _fill(X_all[bn], lb[closed], samp, hs, optimise=optimise,
                   timeout_s=FILL_BASE_S + FILL_PER_ELEMENT_S * expect)
    if isinstance(filled, str):
        return filled
    inner, tets = filled
    # tets as mesh rows
    trow = np.concatenate([bn, len(X_all) + np.arange(len(inner))])
    newC = trow[tets]
    X_all = np.concatenate([X_all, inner]) if len(inner) else X_all
    # every new tet turned to a positive volume (gmsh fills with either turn)
    P0, P1, P2, P3 = (X_all[newC[:, k]] for k in range(4))
    vol = np.einsum("ij,ij->i", np.cross(P1 - P0, P2 - P0), P3 - P0)
    flip = vol < 0
    newC[flip] = newC[flip][:, [0, 2, 1, 3]]
    if optimise and len(inner):
        X_all = _smooth_new(X_all, newC, len(X_all) - len(inner))
    # the new tets' boundary is exactly the cavity
    nf = newC[:, TET_FACES].reshape(-1, 3)
    nk = _key3(nf, len(X_all))
    uq, nc = np.unique(nk, return_counts=True)
    ck = np.sort(_key3(closed, len(X_all)))
    if (nc > 2).any() or not np.array_equal(np.sort(uq[nc == 1]), ck):
        miss = len(np.setdiff1d(ck, uq[nc == 1]))
        return (f"the new elements do not meet the kept ones face to face ({miss} of {len(ck)} boundary triangles "
                f"not on one new element; {int((nc > 2).sum())} faces on three or more)")
    return put_in(mesh, cad, ix, X_all, sel, newC, PT_rows, Ptag, patch_rows, turned)


def put_in(mesh, cad, ix: _Ix, X_all: np.ndarray, sel: np.ndarray, newC: np.ndarray, PT_rows: np.ndarray, Ptag: np.ndarray,
           patch_rows: np.ndarray, turned: np.ndarray, vols: np.ndarray | None = None) -> tuple[object, dict]:
    """(the mesh with the elements `sel` taken out and the tetrahedra `newC` in, what _checks reads). Rows: the mesh's own
    nodes, then the new ones (`X_all`). `patch_rows`: the surface triangles that go, `PT_rows` those that come, each on CAD
    face `Ptag`; `turned`: the CAD faces whose triangles look the other way. `vols`: the body each new one is of (left out:
    the one most of the old were of)."""
    from meshpipeline.engines.gmsh.abaqus_deck import SolidMesh
    n, kept = len(ix.X), ~sel
    # midside nodes
    newM = None
    order = 2 if ix.M is not None else 1
    nn = len(X_all)                             # every corner row now (the inner nodes too): edge keys stay unique
    if ix.M is not None:
        km = {}
        by_it = np.zeros(n, bool)
        by_it[newC[newC < n]] = True
        near = kept & (by_it[ix.C].sum(axis=1) >= 2)
        kC, kM = ix.C[near], ix.M[near]
        for j, (a, b) in enumerate(EDGES):
            for key, m in zip(_key2(kC[:, a], kC[:, b], nn).tolist(), kM[:, j].tolist(), strict=True):
                km[key] = m
        surf_e: dict[int, list[int]] = {}
        for i, t in enumerate(PT_rows.tolist()):
            for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
                surf_e.setdefault(int(_key2(a, b, nn)), []).append(int(Ptag[i]))
        mids: list[np.ndarray] = []
        newM = np.empty((len(newC), 6), np.int64)
        made: dict[int, int] = {}
        base = len(X_all)
        want_face: dict[int, list[int]] = {}
        want_curve: dict[int, list[int]] = {}
        for j, (a, b) in enumerate(EDGES):
            ka = _key2(newC[:, a], newC[:, b], nn)
            for r, key in enumerate(ka.tolist()):
                if key in km:
                    newM[r, j] = km[key]
                    continue
                if key not in made:
                    pa_, pb_ = X_all[newC[r, a]], X_all[newC[r, b]]
                    made[key] = base + len(mids)
                    mids.append(0.5 * (pa_ + pb_))
                    tg = surf_e.get(key)
                    if tg and cad is not None:
                        if len(set(tg)) == 1:
                            want_face.setdefault(tg[0], []).append(len(mids) - 1)
                        else:
                            c = cad.curve_between(tg[0], tg[1], mids[-1])
                            if c is not None:
                                want_curve.setdefault(c, []).append(len(mids) - 1)
                newM[r, j] = made[key]
        Mx = np.array(mids).reshape(-1, 3)
        straight = Mx.copy()
        for f, idx in want_face.items():
            Mx[idx] = cad.project(f, Mx[idx])
        for c, idx in want_curve.items():
            Mx[idx] = cad.project_curve(c, Mx[idx])
        # a midside node is put on the CAD only a short way (a curve's sag), never across the part
        if len(Mx):
            half = np.empty(len(Mx))
            for key, i in made.items():
                a_, b_ = divmod(key, nn)
                half[i - base] = 0.5 * float(np.linalg.norm(X_all[a_] - X_all[b_]))
            far = np.linalg.norm(Mx - straight, axis=1) > 0.5 * half
            Mx[far] = straight[far]
        X_all = np.concatenate([X_all, Mx]) if len(Mx) else X_all
        # PLAN-fea-11 as the route settles: a curved element that is not valid is made straight there
        from meshpipeline.engines.fea_quality import element_measures
        for _ in range(2):
            m = element_measures(_el_X(X_all, newC, newM))
            bad = np.flatnonzero(m["min_detj"] <= 0)
            if not len(bad):
                break
            ms = np.unique(newM[bad].ravel())
            ms = ms[ms >= base]
            X_all[ms] = straight[ms - base]
        # a new element its curving leaves far worse shaped than it is straight (a fine element on a coarse curved
        # face) has its new midside nodes eased towards straight - half way, then all the way
        curved = X_all[base:base + len(Mx)].copy()
        s_straight = element_measures(X_all[newC])["scaled_jacobian"]
        for blend in SETTLE_BLENDS:
            # the CURVED figure against the straight one: "scaled_jacobian" is the corner shape for 10-node elements too
            # since #1130, so it would only ever be compared with itself here and no midside node would be eased
            m = element_measures(_el_X(X_all, newC, newM))["scaled_jacobian_curved"]
            bad = np.flatnonzero(m < np.minimum(SETTLE_SHARE * s_straight, SETTLE_AT))
            if not len(bad):
                break
            ms = np.unique(newM[bad].ravel())
            ms = ms[ms >= base]
            X_all[ms] = (1.0 - blend) * curved[ms - base] + blend * straight[ms - base]
    # the new mesh: the nodes still used (old rows in their order, then the new), the kept elements as they were
    keepC = ix.C[kept]
    usedC = np.concatenate([keepC.ravel(), newC.ravel()] + ([ix.M[kept].ravel(), newM.ravel()]
                                                             if newM is not None else []))
    alive = np.zeros(len(X_all), bool)
    alive[usedC] = True
    ids_old = np.asarray(mesh.node_ids, np.int64)
    nid = np.zeros(len(X_all), np.int64)
    nid[:n] = ids_old
    extra = np.flatnonzero(alive[n:]) + n
    nid[extra] = int(ids_old.max()) + 1 + np.arange(len(extra))
    keep_rows = np.flatnonzero(alive)
    old_el = np.asarray(mesh.elements, np.int64)[kept]
    new_el = nid[np.concatenate([newC, newM], axis=1)] if newM is not None else nid[newC]
    vt = np.asarray(mesh.element_volume, np.int64)
    if vols is None:
        vols = np.full(len(new_el), int(np.bincount(vt[sel]).argmax()) if sel.any() else int(vt[0]), np.int64)
    et = np.asarray(mesh.element_tags, np.int64)
    new_tags = (int(et.max()) + 1 + np.arange(len(new_el))) if len(et) else np.zeros(0, np.int64)
    # the surface: kept triangles as they were, the patch's new ones on their faces
    faces_new: dict[int, np.ndarray] = {}
    keep_tri = np.ones(len(ix.T), bool)
    keep_tri[patch_rows] = False
    for t in sorted(set(ix.tag.tolist()) | set(Ptag.tolist())):
        parts = [np.asarray(mesh.node_ids, np.int64)[ix.T[keep_tri & (ix.tag == t)]]]
        if len(PT_rows):
            its = PT_rows[Ptag == t]
            parts.append(nid[its[:, [0, 2, 1]] if t < len(turned) and turned[t] else its])
        faces_new[int(t)] = np.concatenate(parts).reshape(-1, 3)
    new = SolidMesh(node_ids=nid[keep_rows], xyz=X_all[keep_rows], elements=np.concatenate([old_el, new_el]),
                    element_volume=np.concatenate([vt[kept], np.asarray(vols, np.int64)]),
                    faces=faces_new, element_tags=np.concatenate([et[kept], new_tags]) if len(et) else et,
                    by_tag=getattr(mesh, "by_tag", True))
    facts = {"sel": sel, "kept": kept, "newC": newC, "newM": newM, "X": X_all, "order": order, "nid": nid,
             "patch_rows": patch_rows, "PT_rows": PT_rows, "Ptag": Ptag, "n_old_el": int(kept.sum())}
    return new, facts


def _gap(cad, X: np.ndarray, T: np.ndarray, tags: np.ndarray) -> float | None:
    """The largest distance (m) from the CAD faces of the triangles T (rows of X), at their corners and middles."""
    if cad is None or not len(T):
        return None
    out = 0.0
    for t in np.unique(tags).tolist():
        tri = T[tags == t]
        pts = np.concatenate([X[np.unique(tri.ravel())], X[tri].mean(axis=1)])
        q = cad.project(int(t), pts)
        out = max(out, float(np.linalg.norm(q - pts, axis=1).max()))
    return out


def _misjoined(ix: _Ix, mesh) -> set[tuple[int, int, int]]:
    """The faces, by their node tags, that do not join as they should: on more than two elements, on one and not on the
    surface, or on the surface and on no element."""
    n = len(ix.X)
    F, ids = ix.C[:, TET_FACES].reshape(-1, 3), np.asarray(mesh.node_ids, np.int64)
    tk = _key3(ix.T, n)
    u, at, c = np.unique(_key3(F, n), return_index=True, return_counts=True)
    bad = np.concatenate([F[at[(c > 2) | ((c == 1) & ~np.isin(u, tk))]], ix.T[~np.isin(tk, u)]])
    return {tuple(r) for r in np.sort(ids[bad], axis=1).tolist()}


def _checks(mesh, new, facts: dict, cad, core_rows: np.ndarray | None, target_m: float | None) -> dict:
    """The hard checks on a rebuilt mesh, and what was measured."""
    ix0, ix1 = _Ix(mesh), _Ix(new)
    sel, kept = facts["sel"], facts["kept"]
    order = facts["order"]
    nk = facts["n_old_el"]
    out: dict = {}
    # frozen: the kept elements' node ids, and those nodes' coordinates, bit for bit
    same_ids = np.array_equal(np.asarray(new.elements)[:nk], np.asarray(mesh.elements)[kept])
    kn = np.unique(np.asarray(mesh.elements)[kept].ravel())
    r0, r1 = ix0.row[kn], ix1.row[kn]
    out["frozen_ok"] = bool(same_ids and (r1 >= 0).all()
                            and np.array_equal(np.asarray(mesh.xyz)[r0], np.asarray(new.xyz)[r1]))
    # limits over the whole mesh: before, and after = before less the elements taken out plus the new ones
    lb = _mesh_limits(mesh, ix0, order)
    l_out = _limits(_el_X(ix0.X, ix0.C[sel], ix0.M[sel] if ix0.M is not None else None), order)
    X1n = _el_X(ix1.X, ix1.C[nk:], ix1.M[nk:] if ix1.M is not None else None)
    l_in = _limits(X1n, order)
    la = {"past": lb["past"] - l_out["past"] + l_in["past"],
          "by_check": {k: lb["by_check"][k] - l_out["by_check"].get(k, 0) + l_in["by_check"].get(k, 0)
                       for k in lb["by_check"]},
          "inverted": lb["inverted"] - l_out["inverted"] + l_in["inverted"]}
    out["limits_before"] = {k: lb[k] for k in ("past", "by_check", "inverted")}
    out["limits_after"] = la
    out["worst_shape"] = [l_out["worst_shape"], l_in["worst_shape"]]
    # conforming: every face of the whole new mesh on one or two elements, the ones on one all on the surface
    n1 = len(ix1.X)
    # (a triangle between two bonded bodies is on an element of each, and is on the surface too: read as a fault, it
    # refused every re-lay on an assembly, 22 Dec)
    # (only a fault this change made counts: one triangle between two parts that only touch refused every re-lay
    # anywhere on an assembly of 2.5 million elements, 22 Dec)
    made = _misjoined(ix1, new)
    out["conforming"] = not made or made <= _misjoined(ix0, mesh)
    if ix1.M is not None:
        # one midside node per edge, shared by every element on it
        ek = np.concatenate([_key2(ix1.C[:, a], ix1.C[:, b], n1) for a, b in EDGES])
        mk = np.concatenate([ix1.M[:, j] for j in range(6)])
        o = np.lexsort((mk, ek))
        ek, mk = ek[o], mk[o]
        first = np.r_[True, ek[1:] != ek[:-1]]
        grp = np.cumsum(first) - 1
        mn = np.minimum.reduceat(mk, np.flatnonzero(first))
        out["conforming"] &= bool(np.array_equal(mk, mn[grp]))
    # the surface's gap to the CAD: the new patch against the old one
    PT, Ptag = facts["PT_rows"], facts["Ptag"]
    Xf = facts["X"]
    out["gap_m"] = _gap(cad, Xf, PT, Ptag)
    out["gap_was_m"] = _gap(cad, ix0.X, ix0.T[facts["patch_rows"]], ix0.tag[facts["patch_rows"]])
    # the size at the target: the surface triangles (else the volume edges) of the core, before and after
    out["size_m"] = [None, None]
    if core_rows is not None and len(core_rows):
        cn = np.zeros(len(ix0.X), bool)
        cn[ix0.C[core_rows].ravel()] = True
        b_tri = cn[ix0.T].all(axis=1)
        cpts = ix0.X[np.unique(ix0.C[core_rows].ravel())]
        from scipy.spatial import cKDTree
        tr = cKDTree(cpts)
        reach = float(np.median(_edge_len(ix0.X, ix0.C[core_rows])))
        d1 = tr.query(ix1.X[ix1.T].mean(axis=1))[0]
        new_tri = d1 <= 0.5 * reach
        b_s = _surface_size(ix0.X, ix0.T, b_tri)
        a_s = _surface_size(ix1.X, ix1.T, new_tri)
        if b_s is None or a_s is None:
            # no surface there: the volume's own edges in the core
            b_s = float(np.mean(_edge_len(ix0.X, ix0.C[core_rows])))
            dm = tr.query(ix1.X[ix1.C[nk:]].mean(axis=1))[0]
            inn = ix1.C[nk:][dm <= 0.5 * reach]
            a_s = float(np.mean(_edge_len(ix1.X, inn))) if len(inn) else None
        out["size_m"] = [b_s, a_s]
    # the size jump at the region's edge: the new elements and one ring of kept ones round them, before and after
    ring0 = np.zeros(len(ix0.X), bool)
    ring0[ix0.C[sel].ravel()] = True
    z0 = ring0[ix0.C].any(axis=1)
    on1 = np.zeros(len(ix1.X), bool)
    on1[ix1.C[nk:].ravel()] = True
    z1 = on1[ix1.C].any(axis=1)
    j0, j1 = _jumps(ix0.X, ix0.C[z0]), _jumps(ix1.X, ix1.C[z1])
    out["jump"] = [j0.get("p999"), j1.get("p999")]
    out["jump_max"] = [j0.get("max"), j1.get("max")]
    out["elements"] = [int(sel.sum()), int(len(new.elements) - nk)]
    return out


def _mm(v: float | None) -> str:
    return "?" if v is None else f"{v * 1e3:.3g}"


def _rebuilt(mesh, cad, asked: np.ndarray, **kw) -> tuple[tuple | str, str]:
    """_rebuild on the area `asked` with its edge evened out, and, where the fill does not meet the kept mesh face to
    face, with it moved out a layer or two: (its answer, what to say of it)."""
    got = _rebuild(mesh, cad, _evened_rows(mesh, asked, 0), **kw)
    if isinstance(got, str) and any(w in got for w in SEAM_RETRY_ON):
        for k in range(1, SEAM_RETRY + 1):
            rows = _evened_rows(mesh, asked, k)
            if len(rows) > len(asked) + _seam_room(asked):
                break                                     # past that it is no longer a change at this spot
            again = _rebuild(mesh, cad, rows, **kw)
            if not isinstance(again, str):
                return again, (f"; the first fill did not meet the kept mesh face to face, so the area's edge was "
                               f"moved out {k} layer(s) and filled again")
    return got, ""


def _run(mesh, cad, rows: np.ndarray, *, target_m, mode, core_rows, surface, optimise, what: str,
         asked_words: str, need_better: bool = False, typed: bool = False,
         law: Callable | None = None, made: tuple | None = None) -> ToolResult:
    """The area rebuilt, mended where it broke a limit, and every hard check. `made`: the rebuild itself, when the caller
    has it already (_rebuilt's own answer)."""
    lim_note, asked = "", rows
    got, seam_note = made or _rebuilt(mesh, cad, rows, target_m=target_m, mode=mode, core_rows=core_rows,
                                      surface=surface, optimise=optimise, typed=typed, law=law)
    if isinstance(got, str):
        return ToolResult(False, mesh, note=f"{what} was not made: {got}; the mesh is as it was")
    new, facts = got
    ch = _checks(mesh, new, facts, cad, core_rows, target_m)
    mended = ""
    excess = ch["limits_after"]["past"] - ch["limits_before"]["past"]
    if excess > 0 and ch["frozen_ok"] and ch["conforming"]:
        fixed = _mend_past(mesh, cad, new, facts, ch, core_rows, target_m)
        if fixed is not None:
            new, ch, tries = fixed
            mended = (f"; {excess} new element(s) past a limit mended where they are "
                      f"({tries} tr{'y' if tries == 1 else 'ies'})")
        if ch["limits_after"]["past"] > ch["limits_before"]["past"]:
            at_seam = _seam_past(mesh, cad, new, facts, ch, core_rows, target_m, _seam_room(asked))
            if at_seam is not None:
                new, facts, ch, k = at_seam
                mended = (f"; {excess} new element(s) past a limit mended with the kept elements round them "
                          f"({k} spot{'' if k == 1 else 's'})")
    lb, la = ch["limits_before"], ch["limits_after"]
    measured = {"size_mm": [None if v is None else v * 1e3 for v in ch["size_m"]],
                "worst_shape": ch["worst_shape"], "jump": ch["jump"], "jump_max": ch["jump_max"],
                "elements": ch["elements"], **_spread(mesh, new, facts)}
    nk = facts["n_old_el"]
    touched = list(range(nk, len(new.elements)))
    gap_mm = None if ch["gap_m"] is None else ch["gap_m"] * 1e3
    base = {"limits_before": lb, "limits_after": la, "measured": measured, "on_cad_gap_mm": gap_mm}

    def refuse(why: str) -> ToolResult:
        return ToolResult(False, mesh, frozen_ok=ch["frozen_ok"], note=f"{what}: refused, nothing changed - {why}",
                          **base)

    if not ch["frozen_ok"]:
        return refuse("an element outside the region would have changed")
    if not ch["conforming"]:
        return refuse("the new elements would not meet the kept ones node to node")
    if la["inverted"] > lb["inverted"]:
        return refuse(f"{la['inverted'] - lb['inverted']} new element(s) would be inside out")
    past_warn = ""
    if la["past"] > lb["past"]:
        worse = {k: v - lb["by_check"].get(k, 0) for k, v in la["by_check"].items() if v > lb["by_check"].get(k, 0)}
        why = (f"{la['past'] - lb['past']} more element(s) past the route's limits ("
               + ", ".join(f"{k} +{v}" for k, v in worse.items()) + ")")
        if not typed:
            return refuse(why.replace(" past", " would be past", 1))
        # the user's typed size beats our minimums (#1130, 16 Dec): built as typed, and the elements past said
        past_warn = f"; built at the size you typed, with {why}"
    gap_note = ""
    if ch["gap_m"] is not None:
        h = float(target_m or (ch["size_m"][1] or 0.0) or 1e-3)
        was = float(ch["gap_was_m"] or 0.0)
        if mode == "coarser":
            # a chord's sag on a round grows with the size squared: a coarser size asked stands further off by its
            # nature (the person's ask wins over the rules' minimum, said); only a gap no chord of that size makes
            # (a fifth of it) is a wrong surface
            allowed = GAP_REFUSE * h
        else:
            allowed = min(GAP_REFUSE * h, max(GAP_KEEP * was, GAP_SMALL * h))
        # a surface no further off than it was is never a reason to refuse (a kept chord can stay the largest gap)
        allowed = max(allowed, GAP_KEEP * was)
        if ch["gap_m"] > allowed:
            return refuse(f"the new surface would stand {_mm(ch['gap_m'])} mm off the CAD, where the old stood "
                          f"{_mm(was)} mm (allowed {_mm(allowed)} mm)")
        if ch["gap_m"] > GAP_KEEP * was + 1e-6 and ch["gap_m"] > GAP_SMALL * h:
            gap_note = (f"; the surface there now stands up to {_mm(ch['gap_m'])} mm off the CAD (it was "
                        f"{_mm(was)} mm): a coarser size follows a curved face less closely")
    ws0, ws1 = ch["worst_shape"]
    evener = ""
    if need_better and (ws1 is None or ws0 is None or ws1 <= ws0 + 1e-6):
        evener = more_even(measured)
        if not evener:
            return refuse(f"the worst element there would not be better ({ws0:.3g} -> {ws1:.3g}, 1 is perfect)"
                          if ws0 is not None and ws1 is not None else "nothing better was made")
    # the size reached, said with the numbers
    b, a = ch["size_m"]
    status, said = "done", ""
    if target_m and a:
        off = abs(a - target_m) / target_m
        beyond = (a < target_m) if mode == "finer" else (mode == "coarser" and a > target_m)
        if off > REACHED and beyond and typed:
            # VER-mark30: a typed size is the size wanted, not a bound: past it is the nearest the surface gave
            status = "partly"
            said = (f"; {_mm(a)} mm there, the nearest to the {_mm(target_m)} mm typed that the surface gave (an "
                    f"edge a little longer than the size can only be halved)")
        elif off > REACHED and beyond:
            # past the size asked, the way it was asked (a surface edge a little longer than the size can only be
            # halved): the ask is met, and the size said
            said =f"; {_mm(a)} mm there, finer than the {_mm(target_m)} mm asked" if mode == "finer" else \
                f"; {_mm(a)} mm there, coarser than the {_mm(target_m)} mm asked"
        elif off > REACHED:
            moved_right = b is not None and ((a < b) if target_m < b else (a > b))
            status = "partly" if moved_right else "not_done"
            said = (f"; reached {_mm(a)} mm there, not {_mm(target_m)} mm: the region gives the size "
                    f"{_mm(target_m)} mm too little room to grade from the kept elements round it at "
                    f"{growth_now():g}x a layer" if moved_right else
                    f"; the size there is {_mm(a)} mm, the {_mm(target_m)} mm asked was not reached")
    jb, ja = ch["jump"]
    if ja is not None and jb is not None and ja > max(jb, round(growth_now() * 1.15, 3)) + JUMP_SLACK:
        lim_note = (f"; the size steps by up to {ja:.2f}x between neighbours at the region's edge (it was "
                    f"{jb:.2f}x; the route's rule is {growth_now():g}x a layer)")
        if status == "done":
            status = "partly"
    grown = ch["elements"][0] - len(asked)
    if grown > 0:
        asked_words += f" (the area grown by {grown} element(s) so it cuts out cleanly)"
    note = (f"{what}: {asked_words} - {ch['elements'][0]} elements replaced by {ch['elements'][1]}, every other "
            f"element as it was; size there {_mm(b)} -> {_mm(a)} mm; worst shape there "
            f"{(ws0 if ws0 is not None else float('nan')):.3g} -> {(ws1 if ws1 is not None else float('nan')):.3g}"
            f" (1 is perfect); elements past a limit {lb['past']} -> {la['past']}" + seam_note + mended + said
            + lim_note + gap_note + past_warn + (f"; {evener}" if evener else ""))
    return ToolResult(status != "not_done", new if status != "not_done" else mesh, status=status,
                      touched=touched if status != "not_done" else [], frozen_ok=True, note=note, **base)


#: VER-any6: an element shape (scaled Jacobian) under this is a poor one, counted in the area before and after
SHAPE_LOW = 0.4
#: VER-any6: a better-quality re-lay whose worst element is not better is still kept when the area's shapes are
#: clearly more even: the poor ones (under SHAPE_LOW) down by at least this share, the 5th percentile and the mean not
#: lower, and the worst no more than WORST_GIVE under what it was (said with its numbers). The worst element of a
#: tetrahedral area is one draw of its tail - it hid real gains (c04 / c14-c16 on cs_00005044, 11 Dec: 18 of 1,231
#: elements under 0.4, every re-lay refused on its one worst)
LOW_DROP = 0.25
WORST_GIVE = 0.05
#: VER-any8: the size spread there (90th over 10th percentile of the element size) must fall by this share
SPREAD_DROP = 0.03
#: VER-any8: the neighbours whose old sizes are averaged for "smooth" (6 for "same")
SMOOTH_NEIGHBOURS = 32


def _spread(mesh, new, facts: dict) -> dict:
    """The area's shapes and sizes before (the elements taken out) and after (the ones put in): the share under
    SHAPE_LOW, the 5th percentile and mean shape, the count of elements, and the size spread (p90 / p10 of the
    elements' mean edge). {} when unmeasured."""
    try:
        from meshpipeline.engines.fea_quality import element_measures
        ix0, ix1 = _Ix(mesh), _Ix(new)
        sel = np.asarray(facts["sel"], bool)
        nk = int(facts["n_old_el"])

        def stats(ix, rows):
            if not len(rows):
                return None
            X = _el_X(ix.X, ix.C[rows], ix.M[rows] if ix.M is not None else None)
            sj = np.asarray(element_measures(X)["scaled_jacobian"], float)
            P = ix.X[ix.C[rows][:, :4]]
            h = np.mean([np.linalg.norm(P[:, a] - P[:, b], axis=1) for a, b in EDGES], axis=0)
            return {"low": float((sj < SHAPE_LOW).mean()), "low_n": int((sj < SHAPE_LOW).sum()),
                    "p5": float(np.percentile(sj, 5)), "mean": float(sj.mean()),
                    "spread": float(np.percentile(h, 90) / max(np.percentile(h, 10), 1e-12))}
        b = stats(ix0, np.flatnonzero(sel))
        a = stats(ix1, np.arange(nk, len(ix1.C)))
        if b is None or a is None:
            return {}
        return {"shape_low_share": [round(b["low"], 5), round(a["low"], 5)],
                "shape_low_n": [b["low_n"], a["low_n"]], "shape_p5": [round(b["p5"], 4), round(a["p5"], 4)],
                "shape_mean": [round(b["mean"], 4), round(a["mean"], 4)],
                "size_spread": [round(b["spread"], 4), round(a["spread"], 4)]}
    except Exception:  # noqa: BLE001 - unmeasured
        return {}


def more_even(measured: dict) -> str:
    """VER-any6: the plain words for an area whose shapes are clearly more even though its one worst element is not
    better ("" when they are not): the poor ones fewer, the 5th percentile and the mean not lower, the worst held
    within WORST_GIVE."""
    try:
        lo, p5, mn = measured["shape_low_share"], measured["shape_p5"], measured["shape_mean"]
        w0, w1 = measured["worst_shape"]
        n0, n1 = measured.get("shape_low_n") or [None, None]
        if not (lo[0] > 0 and lo[1] <= lo[0] * (1 - LOW_DROP) and p5[1] >= p5[0] and mn[1] >= mn[0]
                and w1 >= w0 - WORST_GIVE):
            return ""
        return (f"the shapes there are more even: elements under {SHAPE_LOW:g} {n0} -> {n1} "
                f"({100 * lo[0]:.1f}% -> {100 * lo[1]:.1f}%), 5th percentile {p5[0]:.2f} -> {p5[1]:.2f}, mean "
                f"{mn[0]:.2f} -> {mn[1]:.2f}; the single worst element {w0:.2f} -> {w1:.2f}")
    except Exception:  # noqa: BLE001 - not more even
        return ""


#: fill failures where the cavity's own shape is at fault (gmsh split a seam triangle to recover it, or lost it)
SEAM_RETRY_ON = ("face to face", "lost a node", "moved a node", "the fill failed")
#: VER-mark28 tries: the area's edge moved out 1 layer, then 2. (It is evened out before the first fill: made on the
#: edge as it came, the first fill failed in every one of the walls thickened on two real parts, 22 Dec, and each was
#: made twice over.)
SEAM_RETRY = 2


def _evened_rows(mesh, rows: np.ndarray, layers: int) -> np.ndarray:
    """VER-mark28: the area with an even edge, for a fill that meets the kept mesh face to face (gmsh splits a seam
    triangle while recovering a cavity's surface with notches in it): the area grown by `layers`, then every kept
    element held in a notch of it (two or more of its faces on the area) taken in too, until none is. Sorted element
    rows. """
    reg = Region(frozenset(int(r) for r in np.asarray(rows).tolist()))
    if layers:
        reg = grow(mesh, reg, layers)
    ix = _Ix(mesh)
    sel = np.zeros(len(ix.C), bool)
    sel[np.fromiter(reg.elements, np.int64)] = True
    nb = _joined(ix)
    for _ in range(6):
        inside = np.where(nb >= 0, sel[np.maximum(nb, 0)], False).sum(axis=1)
        notch = ~sel & (inside >= 2)
        if not notch.any():
            break
        sel = _in_its_body(ix, sel, sel | notch)
    return np.flatnonzero(sel)


def _moved_round(m, cad, bad, nk: int, limits: dict | None) -> ToolResult | None:
    """The bad elements `bad` bettered by moving the nodes round them (their joins kept), among the elements from row
    `nk` on alone: every other element stays as it was, bit for bit. The cheapest mend there is, so tried first.
    `limits`: the mesh's counts past a limit, known already."""
    clus = [e for e in grow(m, Region(frozenset(int(b) for b in bad)), 2).elements if e >= nk]
    got = _move_nodes(m, cad, {"region": Region(frozenset(clus)), "limits": limits})
    return got if got.ok else None


def _mend_past(mesh0, cad, new, facts: dict, ch: dict, core_rows, target_m):
    """VER-mark26: the few new elements past a limit mended where they are, cheapest first: the nodes round them moved,
    then what is still past one refilled with two element layers round it, its inside alone and then its surface too
    (a sliver under a surface triangle at the seam), at the sizes the elements there have. (22 Dec: refilled at set
    shares of their middle size instead, one size over a place that grades, each of six refills on a 4 M mesh left more
    elements past a limit than it mended.) Each step is kept only when fewer limits are broken; a round that does not
    at least halve what is over ends it. (the mended mesh, its checks against `mesh0`, tries); None when nothing was
    bettered. Never raises."""
    try:
        nk, order = int(facts["n_old_el"]), int(facts["order"])
        allowed = ch["limits_before"]["past"]
        m, cur, tries = new, ch, 0
        while (over := cur["limits_after"]["past"] - allowed) > 0:
            for how in ("moved", "inside", "surface"):
                bad = _past_rows(m, np.arange(nk, len(m.elements)), order)
                if not len(bad) or cur["limits_after"]["past"] <= allowed:
                    break
                tries += 1
                if how == "moved":
                    got = _moved_round(m, cad, bad, nk, cur["limits_after"])
                    if got is None:
                        continue
                    m2, gap = got.mesh, None if got.on_cad_gap_mm is None else got.on_cad_gap_mm * 1e-3
                else:
                    clus = np.array(sorted(e for e in grow(m, Region(frozenset(bad.tolist())), 2).elements if e >= nk),
                                    np.int64)
                    rb = _rebuild(m, cad, clus, target_m=None, mode="same", core_rows=clus, surface=how == "surface",
                                  optimise=True)
                    if isinstance(rb, str) or (~rb[1]["kept"][:nk]).any():
                        continue                               # it would reach a kept element: not this way
                    m2, g2 = rb
                    gap = _gap(cad, g2["X"], g2["PT_rows"], g2["Ptag"]) if how == "surface" else None
                f2 = dict(facts, X=_Ix(m2).X, PT_rows=np.zeros((0, 3), np.int64), Ptag=np.zeros(0, np.int64))
                ch2 = _checks(mesh0, m2, f2, cad, core_rows, target_m)
                ch2["gap_m"] = max((x for x in (cur["gap_m"], gap) if x is not None), default=None)
                ch2["gap_was_m"] = cur["gap_was_m"]
                a1, a2 = cur["limits_after"], ch2["limits_after"]
                if ch2["frozen_ok"] and ch2["conforming"] and a2["inverted"] <= a1["inverted"] and a2["past"] < a1["past"]:
                    m, cur = m2, ch2
            if 2 * (cur["limits_after"]["past"] - allowed) > over:
                break
        return (m, cur, tries) if m is not new else None
    except Exception:  # noqa: BLE001 - not mended: refused as before
        return None


def _facts_after(mesh0, m, kept: np.ndarray, order: int) -> dict:
    """_rebuild's facts, read from the two meshes: `kept` says which elements of `mesh0` are still there, the first of
    `m`; every other element of `m` is new."""
    ix0, ix1, nk = _Ix(mesh0), _Ix(m), int(kept.sum())

    def on(ix, C):
        return np.isin(_key3(ix.T, len(ix.X)), _key3(C[:, TET_FACES].reshape(-1, 3), len(ix.X)))
    now = on(ix1, ix1.C[nk:])
    return {"sel": ~kept, "kept": kept, "order": order, "n_old_el": nk, "X": ix1.X,
            "patch_rows": np.flatnonzero(on(ix0, ix0.C[~kept])), "PT_rows": ix1.T[now], "Ptag": ix1.tag[now]}


def _refills(m, cad, clus: np.ndarray):
    """The elements `clus` refilled at the sizes they have: the inside alone, then - only where they stand on the part's
    surface, for elsewhere it is the same fill again - that patch of the surface re-meshed too. (the mesh, its facts)
    of each that could be made and lies on the CAD as well as the route asks."""
    ix = _Ix(m)
    n = len(ix.X)
    stands = np.isin(_key3(ix.T, n), _key3(ix.C[clus][:, TET_FACES].reshape(-1, 3), n)).any()
    for surface in (False, True) if stands else (False,):
        got = _rebuild(m, cad, clus, target_m=None, mode="same", core_rows=clus, surface=surface, optimise=True)
        if isinstance(got, str):
            continue
        g = got[1]
        if surface and cad is not None:
            was = _gap(cad, ix.X, ix.T[g["patch_rows"]], ix.tag[g["patch_rows"]]) or 0.0
            h = float(np.median(_edge_len(ix.X, ix.C[clus])))
            if (_gap(cad, g["X"], g["PT_rows"], g["Ptag"]) or 0.0) > max(GAP_KEEP * was, GAP_SMALL * h):
                continue
        yield got


def _mend_outward(cad, m, nk: int, room: int, judge: Callable) -> tuple:
    """The bad spots among the elements from row `nk` on, worst first, each refilled with the elements round it - kept
    ones too: a sliver that stands on a kept element can be mended no other way - on the mesh as made, never by making
    the whole change again (22 Dec: one wall's change was made 10 times over, 11 s each, for a few slivers at its edge,
    and none of the ten was the one kept; before, 11 Dec, a blade's band the same, 650 of 1,016 s). Two layers round
    the spot, then one more while no refill betters it (MEND_PAST_GROW widths). `judge(mesh, its new rows)`: (a score,
    higher is better, and the element to mend first), or None when nothing is bad. It ends there, when a spot cannot
    be bettered, or when it would take out more than `room` kept elements. (the mesh, its first new row, which of the
    `nk` elements are still there, the spots mended)"""
    still, done = np.ones(nk, bool), 0
    now = judge(m, np.arange(nk, len(m.elements)))
    while now is not None:
        best = None
        for layers in range(2, 2 + MEND_PAST_GROW):
            clus = np.array(sorted(grow(m, Region(frozenset([now[1]])), layers).elements), np.int64)
            if int((~still).sum()) + int((clus < nk).sum()) > room:
                break                                     # past that it is no longer a change at this spot
            for m2, g in _refills(m, cad, clus):
                kept = np.asarray(g["kept"], bool)[:nk]
                left = int(kept.sum())
                then = judge(m2, np.arange(left, len(m2.elements)))
                if then is None or (then[0] > now[0] and (best is None or then[0] > best[3][0])):
                    best = (m2, left, kept, then)
                    if then is None:
                        break
            if best is not None:
                break
        if best is None:
            break
        still[np.flatnonzero(still)[~best[2]]] = False
        m, nk, now, done = best[0], best[1], best[3], done + 1
    return m, nk, still, done


def _seam_room(asked: np.ndarray) -> int:
    """How many kept elements a change of the area `asked` may take in besides."""
    return int(EDGE_OUT_MAX * len(asked))


def _seam_past(mesh0, cad, new, facts: dict, ch: dict, core_rows, target_m, room: int):
    """VER-mark26: new elements past a limit that could not be mended among the new ones alone sit where the area meets
    the kept mesh: refilled there with the kept ones round them (_mend_outward). (new mesh, facts, checks, spots) when
    the whole change then breaks no more limits than the mesh did before; None otherwise. Never raises."""
    try:
        nk, order = int(facts["n_old_el"]), int(facts["order"])
        over = ch["limits_after"]["past"] - ch["limits_before"]["past"]
        allowed = len(_past_rows(new, np.arange(nk, len(new.elements)), order)) - over

        def past(m, rows):
            bad = _past_rows(m, rows, order)
            return None if len(bad) <= allowed else (-len(bad), int(bad[0]))
        m, _nk, still, done = _mend_outward(cad, new, nk, room, past)
        if not done:
            return None
        kept = np.asarray(facts["kept"], bool).copy()
        kept[np.flatnonzero(kept)[~still]] = False
        f2 = _facts_after(mesh0, m, kept, order)
        ch2 = _checks(mesh0, m, f2, cad, core_rows, target_m)
        lb, la = ch2["limits_before"], ch2["limits_after"]
        if ch2["frozen_ok"] and ch2["conforming"] and la["inverted"] <= lb["inverted"] and la["past"] <= lb["past"]:
            return m, f2, ch2, done
        return None
    except Exception:  # noqa: BLE001 - not mended: refused as before
        return None


#: how many widths a spot at the seam with the kept mesh is refilled at, before it is said that it cannot be mended
MEND_PAST_GROW = 3
#: a change takes in at most this share of the area asked besides it (it stays a change at that spot)
EDGE_OUT_MAX = 1.0


# ------------------------------------------------------------------------------------------------ the tools
def _remesh_size(mesh, cad, args) -> ToolResult:
    rows = _rows(args["region"])
    core = _rows(args.get("core") or args["region"])
    ix = _Ix(mesh)
    h0 = float(np.median(_edge_len(ix.X, ix.C[core])))
    if args.get("size_mm"):
        target = float(args["size_mm"]) * 1e-3
        words = f"{float(args['size_mm']):.3g} mm asked"
    else:
        f = float(args.get("factor") or 0.5)
        target = h0 * f
        words = f"{'finer' if f < 1 else 'coarser'} ({f:g}x of {_mm(h0)} mm) asked"
    # A SIZE THAT WOULD RUN AWAY (lab plate, 19 Dec: 0.05 mm on a 30 mm sliver face, some 13 M elements): the next
    # best - the finest size one local change may make there - and said
    asks, room, fits = region_fits(mesh, core, target)
    if asks > room:
        words = (f"{words}; that would make about {_count_words(asks)} elements there, more than the "
                 f"{_count_words(max(room, 0))} this build has room for"
                 + (f", so it is {fits * 1e3:.3g} mm, the finest that fits" if math.isfinite(fits) else ""))
        if fits >= h0:
            return ToolResult(False, mesh, note=f"re-mesh to a size: refused, nothing changed - {words}, and that is "
                                                "no finer than the area has")
        target = fits
    mode = "finer" if target < h0 else "coarser"
    if args.get("core") is None:
        # VER-mark27: the area asked is the core; the room to grade to the kept size round it is added here
        rows = _rows(with_room(mesh, Region(frozenset(core.tolist())), target))
    hold = _hold_at(mesh, rows, mode)
    # VER-mark30: a size the user typed (args "typed") is met as typed, never stepped under on purpose
    typed = bool(args.get("typed")) and bool(args.get("size_mm"))

    def at(t: float, said: str) -> ToolResult:
        r = _run(mesh, cad, rows, target_m=t, mode=mode, core_rows=core, surface=True, optimise=True,
                 what="re-mesh to a size", asked_words=said, typed=typed, made=args.get("made") if t == target else None)
        return _mended(mesh, cad, r, hold, rows)

    res = at(target, words)
    if not res.ok or _new_worst(res) >= hold - SHAPE_SLACK:
        return res
    # the size asked would leave a worse worst element than the mesh had there: the nearest size that holds it
    w_asked = _new_worst(res)
    kept_w = hold - SHAPE_SLACK
    if typed:
        # the user's typed size beats our minimums (#1130, 16 Dec): never refused or stepped back for shape; built as
        # typed, and the worse worst element said
        res.note += (f"; built at the size you typed - its worst element is {w_asked:.3g}, worse than the mesh's "
                     f"worst before, {kept_w:.3g} (1 is perfect)")
        return res
    whose = "the mesh's worst shape"
    # THE NEXT SIZE COMES FROM WHAT WAS MEASURED (22 Dec; it was set shares of the way back). First the smallest change
    # that is a change to this tool (REACHED): when even that does not hold the shape no larger one will. Then the size
    # where the worst shape would just hold, read between a size that holds it and one that does not, each try moving
    # one of the two ends, until they are one size to the tool
    good, one = None, math.log(1.0 + REACHED)
    lo, hi, w_lo, w_hi = math.log(h0), math.log(target), kept_w, w_asked
    x = lo + math.copysign(one, hi - lo)
    while abs(hi - lo) > one * (1.0 if good is None else 2.0):
        r = at(math.exp(x), words)
        w = _new_worst(r)
        if r.ok and w >= kept_w:
            good, lo, w_lo = r, x, w
        elif good is None:
            break
        else:
            hi, w_hi = x, w
        share = (w_lo - kept_w) / (w_lo - w_hi) if w_lo > w_hi else 0.5
        x = lo + math.copysign(min(max(share * abs(hi - lo), one), max(abs(hi - lo) - one, one)), hi - lo)
    if good is not None:
        good.status = "partly"
        good.note += (f"; stopped at {_mm(math.exp(lo))} mm, the {'coarsest' if mode == 'coarser' else 'finest'} size "
                      f"found that keeps {whose} at {kept_w:.3g} or better ({_mm(target)} mm would leave a worst "
                      f"element of {w_asked:.3g})")
        return good
    return ToolResult(False, mesh, note=f"re-mesh to a size: refused, nothing changed - {words}, but every size "
                                        f"tried from {_mm(target)} mm back towards {_mm(h0)} mm leaves a worse worst "
                                        f"element than {whose}, {kept_w:.3g} ({w_asked:.3g} at the size asked)",
                      limits_before=res.limits_before, limits_after=res.limits_before, measured=res.measured)


#: a new worst shape this much under the one held still counts as held (the measure's own scatter)
SHAPE_SLACK = 0.005
#: HOW MANY ELEMENTS ONE LOCAL CHANGE MAY MAKE (19 Dec lab plate study, 12 mm level: remesh_size 0.05 mm on the 30 mm
#: long, 0.02 mm high sliver face asked gmsh for millions of tetrahedra on a 2,365-cell level; gmsh worked 20 minutes
#: without a log line until the build was stopped as stalled, and the family's round waited on it): no more than the
#: build may have. The engineer passes its own limit as the tool's "most_elements" (a family level: its planned count
#: and its share of the ratio's tolerance; else the study's ceiling); with none, the policy's count built without asking.
_MOST: ContextVar[int | None] = ContextVar("region_most_elements", default=None)
#: the rounds of local mending (the worst new element's cluster refilled) before a size is stepped back
MEND_ROUNDS = 3


def _sj(mesh, rows: np.ndarray) -> np.ndarray:
    from meshpipeline.engines.fea_quality import element_measures
    ix = _Ix(mesh)
    if not len(rows):
        return np.zeros(0)
    return element_measures(_el_X(ix.X, ix.C[rows], ix.M[rows] if ix.M is not None else None))["scaled_jacobian_curved"]


def _hold_at(mesh, rows: np.ndarray, mode: str = "finer") -> float:
    """The worst shape a change must keep: the whole mesh's worst - it never drops. VER-mark28: a coarser ask keeps it
    too (it used to keep the area's own worst, so a coarser size on a thin wall - where larger elements are naturally
    flatter - was refused after minutes of tries although the mesh's worst and its limits held; the user's size wins
    over our own minimums, and the note says how the area's worst moved). `mode` is kept for the callers."""
    ix = _Ix(mesh)
    whole = float(_mesh_limits(mesh, ix, 2 if ix.M is not None else 1)["worst_shape"])
    return whole + SHAPE_SLACK   # SHAPE_SLACK is taken off again where it is compared


def _new_worst(res: ToolResult) -> float:
    w = (res.measured.get("worst_shape") or [None, None])[1]
    return float(w) if w is not None else -1.0


def _mended(mesh0, cad, res: ToolResult, hold: float, rows: np.ndarray) -> ToolResult:
    """`res`, a change of the area `rows`, with every new element under the shape to keep mended where it is: among the
    new elements first, then with the kept ones round it."""
    if res.ok:
        res = _mend(mesh0, cad, res, hold)
    if res.ok and _new_worst(res) < hold - SHAPE_SLACK:
        res = _seam_mend(cad, res, hold, _seam_room(rows))
    return res


def _mend(mesh0, cad, res: ToolResult, hold: float) -> ToolResult:
    """The new elements' worst spots mended - the nodes round them moved, then refilled (connections may change), up to
    MEND_ROUNDS times, while the worst new element is under `hold` - only among the new elements: every element kept from `mesh0`
    stays as it was (checked). `res` as it was when nothing better is made."""
    try:
        m = res.mesh
        counts: dict | None = res.limits_after
        nk = len(m.elements) - len(res.touched)
        done = 0
        for _ in range(MEND_ROUNDS):
            new = np.arange(nk, len(m.elements))
            sj = _sj(m, new)
            if not len(sj) or float(sj.min()) >= hold - SHAPE_SLACK:
                break
            low = new[sj < hold - SHAPE_SLACK]
            moved = _moved_round(m, cad, low, nk, counts)
            if moved is not None:
                s2 = _sj(moved.mesh, new)
                if float(s2.min()) > float(sj.min()) + 1e-6:
                    m, sj, done, counts = moved.mesh, s2, done + 1, moved.limits_after
                    if float(sj.min()) >= hold - SHAPE_SLACK:
                        break
            seed = int(new[int(np.argmin(sj))])
            clus = np.array(sorted(e for e in grow(m, Region(frozenset([seed])), 2).elements if e >= nk), np.int64)
            better = None
            for m2, g in _refills(m, cad, clus):
                if (~g["kept"][:nk]).any():
                    continue                                 # it would reach a kept element: not this way
                w2 = float(_sj(m2, np.arange(nk, len(m2.elements))).min())
                if w2 > float(sj.min()) + 1e-6 and (better is None or w2 > better[1]):
                    better = (m2, w2)
                    if w2 >= hold - SHAPE_SLACK:
                        break
            if better is None:
                break
            m, done, counts = better[0], done + 1, None
        if not done:
            return res
        # the kept elements as they were, bit for bit
        e0, e1 = np.asarray(res.mesh.elements)[:nk], np.asarray(m.elements)[:nk]
        i0, i1 = _Ix(res.mesh), _Ix(m)
        ids = np.unique(e0.ravel())
        if not (np.array_equal(e0, e1) and np.array_equal(i0.X[i0.row[ids]], i1.X[i1.row[ids]])):
            return res
        order = 2 if i1.M is not None else 1
        lb = res.limits_before
        l_old = _limits(_el_X(i0.X, i0.C[nk:], i0.M[nk:] if i0.M is not None else None), order)
        l_new = _limits(_el_X(i1.X, i1.C[nk:], i1.M[nk:] if i1.M is not None else None), order)
        la = dict(res.limits_after)
        la["past"] = la["past"] - l_old["past"] + l_new["past"]
        la["inverted"] = la["inverted"] - l_old["inverted"] + l_new["inverted"]
        la["by_check"] = {k: v - l_old["by_check"].get(k, 0) + l_new["by_check"].get(k, 0)
                          for k, v in la.get("by_check", {}).items()}
        if la["inverted"] > lb.get("inverted", 0) or la["past"] > lb.get("past", 0):
            return res
        measured = dict(res.measured)
        ws = list(measured.get("worst_shape") or [None, None])
        was_new = ws[1]
        ws[1] = l_new["worst_shape"]
        measured["worst_shape"] = ws
        measured["elements"] = [measured.get("elements", [0, 0])[0], len(m.elements) - nk]
        import re
        note = res.note
        if was_new is not None:
            note = re.sub(r"(worst shape there \S+ -> )\S+", lambda mt: f"{mt.group(1)}{ws[1]:.3g}", note, count=1)
            note += f"; {done} bad spot(s) among the new elements mended (their worst was {was_new:.3g})"
        return ToolResult(True, m, status=res.status, touched=list(range(nk, len(m.elements))), frozen_ok=True,
                          on_cad_gap_mm=res.on_cad_gap_mm, note=note, limits_before=lb, limits_after=la,
                          measured=measured)
    except Exception:  # noqa: BLE001 - not mended: the result as it was
        return res


def _seam_mend(cad, res: ToolResult, hold: float, room: int) -> ToolResult:
    """VER-mark34: the new elements under `hold` that _mend could not better among the new elements alone, each refilled
    with the elements round it - kept ones too, `room` of them at most (_mend_outward). The kept elements it takes out
    join the change (said); every other element stays as it was (checked). `res` as it was when nothing better is
    made. Never raises."""
    try:
        m = res.mesh
        nk0 = len(m.elements) - len(res.touched)
        el0 = np.asarray(m.elements)[:nk0].copy()
        order = 2 if _Ix(m).M is not None else 1
        zero = {"past": 0, "inverted": 0, "by_check": {}}

        def plus(a: dict, b: dict, sign: int = 1) -> dict:
            by = dict(a.get("by_check", {}))
            for k, v in b.get("by_check", {}).items():
                by[k] = by.get(k, 0) + sign * v
            return {"past": a["past"] + sign * b["past"], "inverted": a["inverted"] + sign * b["inverted"],
                    "by_check": by}

        def lim(mm, rows) -> dict:
            i = _Ix(mm)
            rows = np.asarray(rows, np.int64)
            return _limits(_el_X(i.X, i.C[rows], i.M[rows] if i.M is not None else None), order)

        def worst(mm, rows) -> tuple | None:
            sj = _sj(mm, rows)
            low = len(sj) and float(sj.min()) < hold - SHAPE_SLACK
            return (float(sj.min()), int(rows[int(np.argmin(sj))])) if low else None

        first = worst(m, np.arange(nk0, len(m.elements)))
        m, nk, still, done = _mend_outward(cad, m, nk0, room, worst)
        if not done or first is None:          # (first None: as before, nothing to say was bettered)
            return res
        was, l_new0, l_gone = first[0], lim(res.mesh, np.arange(nk0, len(res.mesh.elements))), dict(zero)
        if not still.all():
            l_gone = lim(res.mesh, np.flatnonzero(~still))
        # every element kept is one of the mesh's own, its nodes where they were
        e1 = np.asarray(m.elements)[:nk]
        i0, i1 = _Ix(res.mesh), _Ix(m)
        ids = np.unique(e1.ravel())
        if not (np.array_equal(e1, el0[still]) and np.array_equal(i0.X[i0.row[ids]], i1.X[i1.row[ids]])):
            return res
        l_new = lim(m, np.arange(nk, len(m.elements)))
        la = plus(plus(plus({**zero, **res.limits_after}, l_new0, -1), l_gone, -1), l_new)
        lb = res.limits_before
        if la["inverted"] > lb.get("inverted", 0) or la["past"] > lb.get("past", 0):
            return res
        measured = dict(res.measured)
        ws = list(measured.get("worst_shape") or [None, None])
        ws[1] = l_new["worst_shape"]
        measured["worst_shape"] = ws
        n_gone = int((~still).sum())
        measured["elements"] = [int(measured.get("elements", [0, 0])[0]) + n_gone, len(m.elements) - nk]
        import re
        note = re.sub(r"(worst shape there \S+ -> )\S+", lambda mt: f"{mt.group(1)}{ws[1]:.3g}", res.note, count=1)
        note += (f"; {done} badly shaped spot(s) where the area met the kept mesh refilled there with the {n_gone} kept "
                 f"element(s) round them (their worst was {was:.3g})")
        return ToolResult(True, m, status=res.status, touched=list(range(nk, len(m.elements))), frozen_ok=True,
                          on_cad_gap_mm=res.on_cad_gap_mm, note=note, limits_before=lb, limits_after=la,
                          measured=measured)
    except Exception:  # noqa: BLE001 - not mended: the result as it was
        return res


def _limited_by(mesh, cad, rows: np.ndarray) -> str:
    """Plain words for what holds the worst element of `rows` where it is: a CAD face narrower than the elements, the
    kept elements' faces it leans on, or neither."""
    try:
        ix = _Ix(mesh)
        sj = _sj(mesh, rows)
        w = int(rows[int(np.argmin(sj))])
        corners = ix.C[w]
        h = float(np.median(_edge_len(ix.X, ix.C[w:w + 1])))
        on = np.zeros(len(ix.X), bool)
        on[corners] = True
        tri = np.flatnonzero(on[ix.T].all(axis=1))
        for t in np.unique(ix.tag[tri]).tolist():
            ft = ix.T[ix.tag == t]
            p = ix.X[np.unique(ft.ravel())]
            area = float(0.5 * np.linalg.norm(np.cross(ix.X[ft[:, 1]] - ix.X[ft[:, 0]],
                                                       ix.X[ft[:, 2]] - ix.X[ft[:, 0]]), axis=1).sum())
            width = area / max(float(np.ptp(p, axis=0).max()), 1e-12)
            if width < 0.5 * h:
                return (f"the CAD has a {width * 1e3:.2g} mm wide face here (face {t}), narrower than the "
                        f"{h * 1e3:.2g} mm elements on it; its elements cannot be better shaped without changing it")
        sel = np.zeros(len(ix.C), bool)
        sel[rows] = True
        kept_nodes = np.zeros(len(ix.X), bool)
        kept_nodes[ix.C[~sel].ravel()] = True
        if int(kept_nodes[corners].sum()) >= 3:
            return "its worst element stands on a face of the kept mesh round the area"
        return ""
    except Exception:  # noqa: BLE001 - no words
        return ""


#: VER-any9: the sweeps of in-place node moves, the steps tried towards each goal, the most nodes moved
SHIFT_SWEEPS = 8
SHIFT_STEPS = (1.0, 0.5, 0.25, 0.1)
SHIFT_MAX_NODES = 20_000


def _apart(tets_of: Callable, C: np.ndarray, movable: np.ndarray) -> list[np.ndarray]:
    """The movable nodes in groups, no two nodes of a group on one element: a group's nodes can all be moved at once
    and each move still changes only its own elements."""
    group: dict[int, int] = {}
    is_m = set(movable.tolist())
    for v in movable.tolist():
        taken = {group.get(w) for w in np.unique(C[tets_of(v)]).tolist() if w in is_m}
        g = 0
        while g in taken:
            g += 1
        group[v] = g
    out: dict[int, list[int]] = {}
    for v, g in group.items():
        out.setdefault(g, []).append(v)
    return [np.asarray(out[g], np.int64) for g in sorted(out)]


def _corner_shape(P: np.ndarray) -> np.ndarray:
    """element_measures' scaled_jacobian of straight tetrahedra (n, 4, 3), alone: the only figure a node move reads."""
    L0, L1, L2 = P[:, 1] - P[:, 0], P[:, 2] - P[:, 1], P[:, 0] - P[:, 2]
    L3, L4, L5 = P[:, 3] - P[:, 0], P[:, 3] - P[:, 1], P[:, 3] - P[:, 2]
    n0, n1, n2, n3, n4, n5 = (np.sqrt(np.einsum("ij,ij->i", v, v)) for v in (L0, L1, L2, L3, L4, L5))
    jac = np.einsum("ij,ij->i", L3, np.cross(L2, L0))
    most = np.maximum(np.maximum(n0 * n2 * n3, n0 * n1 * n4), np.maximum(n1 * n2 * n5, n3 * n4 * n5))
    sj = np.where(most > 0, jac * math.sqrt(2.0) / np.maximum(most, 1e-300), 0.0)
    return np.where(jac > 0, sj, np.minimum(sj, 0.0) - 1.0)


def _shift_nodes(X: np.ndarray, C: np.ndarray, movable: np.ndarray, sweeps: int = SHIFT_SWEEPS,
                 slide: dict | None = None, sizes: bool = False, land: Callable | None = None) -> tuple[np.ndarray, int]:
    """(X with the `movable` nodes moved, the moves kept): each node moved towards the middle of its neighbours or the
    place that makes its elements regular, a move kept only when the worst shape (scaled Jacobian) of the elements
    round it rises - so no element round a moved node ends worse than the worst it had. Nodes that share no element
    are moved together. `slide`: node -> (its surface normal, its CAD face) - such a node moves along its face only
    and lands on the CAD (`land(face, points)`). `sizes`: a move is kept instead when the elements round the node are
    more alike in size (their largest over smallest mean edge falls) and their worst shape does not drop."""
    from meshpipeline.engines.gmsh.fea_mark_quality import _ideal
    slide = slide or {}
    X = np.array(X, float)
    movable = np.unique(np.asarray(movable, np.int64))
    if not len(movable):
        return X, 0
    tets, first = _node_tets(C, len(X))
    movable = movable[first[movable + 1] > first[movable]]

    def tets_of(v: int) -> np.ndarray:
        return tets[first[v]:first[v + 1]]

    def score(P: np.ndarray, starts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        w = np.minimum.reduceat(_corner_shape(P), starts)
        if not sizes:
            return w, np.zeros(len(w))
        h = np.mean([np.linalg.norm(P[:, a] - P[:, b], axis=1) for a, b in EDGES], axis=0)
        return w, np.maximum.reduceat(h, starts) / np.maximum(np.minimum.reduceat(h, starts), 1e-300)

    def gain(new, old) -> np.ndarray:
        if not sizes:
            return new[0] > old[0] + 1e-6
        # sizes more alike, the shapes round the node never under SHAPE_LOW (nor worse, when already under it)
        return (new[1] < old[1] * (1.0 - 1e-3)) & (new[0] >= np.minimum(old[0], SHAPE_LOW) - 1e-9)

    plan = []
    for vs in _apart(tets_of, C, movable):
        count = first[vs + 1] - first[vs]
        starts = np.r_[0, np.cumsum(count)[:-1]]
        ts = np.concatenate([tets_of(int(v)) for v in vs])
        own = np.repeat(np.arange(len(vs)), count)
        # each node's neighbours, once each
        pair = np.unique(np.column_stack([np.repeat(own, 4), C[ts].ravel()]), axis=0)
        pair = pair[pair[:, 1] != vs[pair[:, 0]]]
        plan.append((vs, ts, own, starts, count, np.argmax(C[ts] == vs[own][:, None], axis=1), pair))

    kept = 0
    fresh = np.ones(len(X), bool)               # nodes whose surroundings changed since they were last tried
    for _ in range(int(sweeps)):
        moved, changed = 0, np.zeros(len(X), bool)
        for vs, ts, own, starts, count, at_k, pair in plan:
            if not fresh[vs].any():
                continue
            P = X[C[ts]]
            rows = np.arange(len(ts))
            here = X[vs].copy()
            cur = score(P, starts)
            best, spot, better = (cur[0].copy(), cur[1].copy()), here.copy(), np.zeros(len(vs), bool)
            mean = np.zeros_like(here)
            np.add.at(mean, pair[:, 0], X[pair[:, 1]])
            mean /= np.bincount(pair[:, 0], minlength=len(vs))[:, None]
            goals = [mean]
            if not sizes:
                goals.append(np.add.reduceat(_ideal(P, at_k), starts, axis=0) / count[:, None])
            on = np.array([k for k, v in enumerate(vs.tolist()) if v in slide], np.int64)
            nrm = np.array([slide[int(vs[k])][0] for k in on]) if len(on) else None

            def tried(pts, P=P, rows=rows, at_k=at_k, own=own, starts=starts):
                P[rows, at_k] = pts[own]
                return score(P, starts)

            for g in goals:
                d = g - here
                if nrm is not None:                   # (set exactly when `on` holds a node)
                    d[on] -= np.einsum("ij,ij->i", d[on], nrm)[:, None] * nrm      # along the face only
                for s in SHIFT_STEPS:
                    pts = here + s * d
                    q = tried(pts)
                    up = gain(q, best)
                    spot[up], better[up] = pts[up], True
                    best[0][up], best[1][up] = q[0][up], q[1][up]
            if len(on) and better[on].any() and land is not None:
                face = np.array([slide[int(vs[k])][1] for k in on])
                go = better[on]
                for f in np.unique(face[go]).tolist():
                    w = on[go & (face == f)]
                    spot[w] = land(int(f), spot[w])                 # on the CAD, and still better there
                better[on] &= gain(tried(spot), cur)[on]
            if better.any():
                X[vs[better]] = spot[better]
                moved += int(better.sum())
                changed[pair[better[pair[:, 0]], 1]] = True
                changed[vs[better]] = True
        kept += moved
        fresh = changed
        if not moved:
            break
    return X, kept


def _moves_that_hold(ix: _Ix, cad, rows: np.ndarray, Y: np.ndarray, order: int) -> tuple[np.ndarray, np.ndarray]:
    """(the coordinates with the moved corners' midside nodes set, the corners moved): a move that leaves an element
    past more of the route's limits than it was, or inside out, is put back, and only that one - one bad spot does not
    cost the area its other moves."""
    n = len(ix.X)
    surf_e: dict[int, int] = {}
    if ix.M is not None and cad is not None:
        near = np.zeros(n, bool)
        near[ix.C[rows].ravel()] = True
        on = near[ix.T].any(axis=1)
        for (a, b) in ((0, 1), (1, 2), (2, 0)):
            surf_e.update(zip(_key2(ix.T[on, a], ix.T[on, b], n).tolist(), ix.tag[on].tolist(), strict=True))
    C, M = ix.C[rows], None if ix.M is None else ix.M[rows]
    was = _past_each(_el_X(ix.X, C, M), order)
    Y = Y.copy()
    while True:
        went = np.flatnonzero(np.any(Y[:n] != ix.X, axis=1) & np.isin(np.arange(n), C))
        Z = Y.copy()
        if M is not None and len(went):
            hit = np.isin(C, went)
            by_face: dict[int, list[np.ndarray]] = {}
            for j, (a, b) in enumerate(EDGES):
                r = np.flatnonzero(hit[:, a] | hit[:, b])
                Z[M[r, j]] = 0.5 * (Y[C[r, a]] + Y[C[r, b]])
                if surf_e:
                    f = np.array([surf_e.get(k, -1) for k in _key2(C[r, a], C[r, b], n).tolist()], np.int64)
                    for t in np.unique(f[f >= 0]).tolist():
                        by_face.setdefault(t, []).append(M[r[f == t], j])
            for t, ms in by_face.items():
                m = np.unique(np.concatenate(ms))
                Z[m] = cad.project(t, Z[m])
        if not len(went):
            return Z, went
        worse = _past_each(_el_X(Z, C, M), order) > was
        back = np.intersect1d(C[worse].ravel(), went)
        if not len(back):
            return Z, went
        Y[back] = ix.X[back]


def _relocate(mesh, cad, rows: np.ndarray, *, what: str, asked_words: str, sizes: bool = False,
              limits: dict | None = None) -> ToolResult:
    """VER-any9: the area's elements kept as they are joined, their nodes moved for better shapes. Only nodes whose
    every element is in `rows` move, so every other element stays exactly as it was; a node inside one CAD face slides
    along it and lands on the CAD (one on a CAD edge or corner stays). A midside node on an edge of a moved node goes
    to the edge's middle (on the CAD face for a surface edge). Kept when the worst shape there rises, or (VER-any6) the
    shapes there are clearly more even; never with more elements past a limit or inside out, nor the surface further
    off the CAD than the route keeps. The worst shapes of a thin area sit on its surface (c04 on cs_00005044: 160 of
    its nodes were inside, the worst elements stood on the bore)."""
    from meshpipeline.engines.gmsh.abaqus_deck import SolidMesh
    rows = np.asarray(rows, np.int64)
    _within_rim(mesh, rows)
    ix = _Ix(mesh)
    order = 2 if ix.M is not None else 1
    sel = np.zeros(len(ix.C), bool)
    sel[rows] = True
    out_nodes = np.zeros(len(ix.X), bool)
    out_nodes[ix.C[~sel].ravel()] = True
    if ix.M is not None:
        out_nodes[ix.M[~sel].ravel()] = True
    # the surface nodes inside one CAD face may slide on it; on two or more faces (a CAD edge) they stay
    face_of = np.full(len(ix.X), -1, np.int64)
    tag, here = ix.tag.copy(), np.zeros(len(ix.X), bool)
    here[ix.C[rows].ravel()] = True
    here = here[ix.T].any(axis=1)
    tag[here] = _slides_on(cad, ix.X, ix.T[here], ix.tag[here])
    on = np.unique(np.column_stack([ix.T.ravel(), np.repeat(tag, 3)]), axis=0)
    n_faces = np.bincount(on[:, 0], minlength=len(ix.X))
    face_of[on[:, 0]] = on[:, 1]
    if cad is None:
        out_nodes[n_faces > 0] = True
    else:
        known = np.union1d(sorted(cad.faces), tag[tag != ix.tag])
        out_nodes[(n_faces > 1) | ((n_faces == 1) & ~np.isin(face_of, known))] = True
    movable = np.unique(ix.C[rows].ravel())
    movable = movable[~out_nodes[movable]]
    if not len(movable) or len(movable) > SHIFT_MAX_NODES:
        return ToolResult(False, mesh, note=f"{what}: no node of the area could be moved; the mesh is as it was")
    slide: dict = {}
    on_surf = movable[n_faces[movable] == 1]
    if len(on_surf):
        F = ix.T
        nrm = np.cross(ix.X[F[:, 1]] - ix.X[F[:, 0]], ix.X[F[:, 2]] - ix.X[F[:, 0]])
        acc = np.zeros_like(ix.X)
        for k in range(3):
            np.add.at(acc, F[:, k], nrm)
        for v in on_surf.tolist():
            nv = acc[v] / max(float(np.linalg.norm(acc[v])), 1e-300)
            f = int(face_of[v])
            slide[int(v)] = (nv, f)
    Y, moved = _shift_nodes(ix.X, ix.C, movable, slide=slide, sizes=sizes,
                            land=None if cad is None else cad.project)
    if not moved:
        return ToolResult(False, mesh, note=f"{what}: no node move made a better shape; the mesh is as it was")
    Y, went = _moves_that_hold(ix, cad, rows, Y, order)
    if not len(went):
        return ToolResult(False, mesh, note=f"{what}: refused, nothing changed - every node move would put more "
                                             "elements past the route's limits")
    # the surface there no further off the CAD than the route keeps (its triangles' corners and middles)
    gap0 = gap1 = None
    if cad is not None:
        tri = np.flatnonzero(np.isin(ix.T, went).any(axis=1))
        if len(tri):
            gap0, gap1 = _gap(cad, ix.X, ix.T[tri], ix.tag[tri]), _gap(cad, Y, ix.T[tri], ix.tag[tri])
            h = float(np.median(_edge_len(ix.X, ix.C[rows])))
            if gap1 is not None and gap1 > max(GAP_KEEP * float(gap0 or 0.0), GAP_SMALL * h) + 1e-12:
                return ToolResult(False, mesh, note=f"{what}: refused, nothing changed - the surface there would stand "
                                                     f"{_mm(gap1)} mm off the CAD (it was {_mm(gap0)} mm)")
    # the new mesh: the same nodes and elements, the area's elements last (they are the ones touched)
    keep = np.flatnonzero(~sel)
    perm = np.concatenate([keep, rows])
    el = np.asarray(mesh.elements, np.int64)
    et = np.asarray(mesh.element_tags, np.int64)
    new = SolidMesh(node_ids=np.asarray(mesh.node_ids, np.int64), xyz=Y, elements=el[perm],
                    element_volume=np.asarray(mesh.element_volume, np.int64)[perm], faces=mesh.faces,
                    element_tags=et[perm] if len(et) else et, by_tag=getattr(mesh, "by_tag", True))
    nk = len(keep)
    lb = limits or _mesh_limits(mesh, ix, order)
    l_out = _limits(_el_X(ix.X, ix.C[rows], ix.M[rows] if ix.M is not None else None), order)
    l_in = _limits(_el_X(Y, ix.C[rows], ix.M[rows] if ix.M is not None else None), order)
    la = {"past": lb["past"] - l_out["past"] + l_in["past"],
          "by_check": {k: lb["by_check"][k] - l_out["by_check"].get(k, 0) + l_in["by_check"].get(k, 0)
                       for k in lb["by_check"]},
          "inverted": lb["inverted"] - l_out["inverted"] + l_in["inverted"]}
    lb = {k: lb[k] for k in ("past", "by_check", "inverted")}
    h0 = float(np.mean(_edge_len(ix.X, ix.C[rows])))
    h1 = float(np.mean(_edge_len(Y, ix.C[rows])))
    j0, j1 = _jumps(ix.X, ix.C[rows]), _jumps(Y, ix.C[rows])
    ws0, ws1 = l_out["worst_shape"], l_in["worst_shape"]
    facts = {"sel": sel, "kept": ~sel, "n_old_el": nk, "order": order}
    measured = {"size_mm": [h0 * 1e3, h1 * 1e3], "worst_shape": [ws0, ws1], "jump": [j0.get("p999"), j1.get("p999")],
                "jump_max": [j0.get("max"), j1.get("max")], "elements": [len(rows), len(rows)],
                **_spread(mesh, new, facts)}
    if la["inverted"] > lb["inverted"] or la["past"] > lb["past"]:
        return ToolResult(False, mesh, note=f"{what}: refused, nothing changed - moving the nodes would put more "
                                             "elements past the route's limits", limits_before=lb, limits_after=la, measured=measured)
    evener = ""
    if sizes:
        # VER-any8: the sizes there more alike (their spread or the largest step falls), the shapes no worse off
        sb, sa = (measured.get("size_spread") or [None, None])[:2]
        jb, ja = measured["jump"]
        lo = measured.get("shape_low_n") or [0, 0]
        spread_fell = bool(sb and sa and sa <= sb * (1 - SPREAD_DROP))
        step_fell = jb is not None and ja is not None and ja < jb - SMOOTH_GAIN
        if not (spread_fell or step_fell) or lo[1] > lo[0] or (ws0 is not None and ws1 is not None
                                                              and ws1 < ws0 - 1e-6):
            return ToolResult(False, mesh, note=f"{what}: refused, nothing changed - moving the nodes left the "
                                                 f"sizes there as uneven as they were (spread {sb}x -> {sa}x, "
                                                 f"largest step {jb}x -> {ja}x)", limits_before=lb, limits_after=la, measured=measured)
        evener = (f"the size spread there {sb:.2f}x -> {sa:.2f}x (90th over 10th percentile), the largest step "
                  f"between neighbours {jb:.2f}x -> {ja:.2f}x")
    elif ws1 is None or ws0 is None or ws1 <= ws0 + 1e-6:
        evener = more_even(measured)
        if not evener:
            return ToolResult(False, mesh, note=f"{what}: refused, nothing changed - moving the nodes left the "
                                                 f"worst element there at {ws0:.3g} -> {ws1:.3g} (1 is perfect)",
                              limits_before=lb, limits_after=la, measured=measured)
    n_surf = int((n_faces[went] == 1).sum())
    note = (f"{what}: {asked_words} - {len(went)} node(s) of the area moved ({n_surf} of them along the part's "
            f"surface, kept on the CAD), its {len(rows)} elements kept as they are joined, every other element as it "
            f"was; worst shape there {ws0:.3g} -> {ws1:.3g} (1 is perfect); elements past a limit {lb['past']} -> "
            f"{la['past']}" + (f"; the surface there stands up to {_mm(gap1)} mm off the CAD (it was {_mm(gap0)} mm)"
                               if gap1 is not None else "") + (f"; {evener}" if evener else ""))
    return ToolResult(True, new, status="done", touched=list(range(nk, len(perm))), frozen_ok=True, note=note,
                      on_cad_gap_mm=None if gap1 is None else gap1 * 1e3, limits_before=lb, limits_after=la, measured=measured)


def _move_nodes(mesh, cad, args) -> ToolResult:
    """VER-any9: the tool form of _relocate - better shapes, or (sizes) sizes more alike, by moving nodes only."""
    sizes = bool(args.get("sizes"))
    return _relocate(mesh, cad, _rows(args["region"]), what="smoother sizes" if sizes else "better shapes",
                     asked_words="the nodes moved for sizes more alike" if sizes else
                     "the nodes moved for better shapes", sizes=sizes, limits=args.get("limits"))


def _relay_past(cad, moved: ToolResult) -> ToolResult:
    """After the node moves, the elements still past a limit: only the few layers round them are made anew, on the
    surface too, and the new nodes moved in turn; kept when fewer are past one and the worst is no worse. (A move
    cannot mend an element whose corners all stand on the part's edges.) `moved` as it was when that wins nothing."""
    order = 2 if np.asarray(moved.mesh.elements).shape[1] == 10 else 1
    best, made = moved, 0
    for _ in range(RELAY_ROUNDS):
        rows = np.asarray(best.touched, np.int64)
        bad = _past_rows(best.mesh, rows, order)
        if not len(bad):
            break
        r = _rows(grow(best.mesh, Region(frozenset(bad.tolist())), 2))
        res = _run(best.mesh, cad, r, target_m=None, mode="same", core_rows=r, surface=True, optimise=True,
                   what="the elements past a limit", asked_words="made anew at the same size")
        if not res.ok:
            break
        tags = np.asarray(best.mesh.element_tags, np.int64)[rows]
        mesh, new, limits = res.mesh, np.asarray(res.touched, np.int64), res.limits_after
        fresh = np.asarray(mesh.element_tags, np.int64)[new]
        after = _move_nodes(mesh, cad, {"region": grow(mesh, Region(frozenset(new.tolist())), 1)})
        if after.ok:
            mesh, limits = after.mesh, after.limits_after
        its = np.flatnonzero(np.isin(np.asarray(mesh.element_tags, np.int64), np.concatenate([tags, fresh])))
        if (len(_past_rows(mesh, its, order)) >= len(bad)
                or _sj(mesh, its).min() < _sj(best.mesh, rows).min() - 1e-6):
            break
        n = len(r)
        made += n
        best = ToolResult(True, mesh, status=moved.status, touched=its.tolist(), on_cad_gap_mm=moved.on_cad_gap_mm,
                          limits_before=moved.limits_before, limits_after=limits, measured=dict(moved.measured))
    if best is moved:
        return moved
    was, now = moved.limits_before.get("past"), best.limits_after.get("past")
    best.measured["worst_shape"] = [(moved.measured.get("worst_shape") or [None])[0],
                                    float(_sj(best.mesh, np.asarray(best.touched, np.int64)).min())]
    best.note = (moved.note + f"; then the {made:,} elements round the ones still past a limit were made anew at the "
                 f"same size: elements past a limit {was} -> {now}, worst shape there "
                 f"{best.measured['worst_shape'][1]:.3g}")
    return best


#: the most times the elements still past a limit are made anew, each round on the ones the last left
RELAY_ROUNDS = 3


def _improve_quality(mesh, cad, args) -> ToolResult:
    reg = args.get("region") or worst_cluster(mesh)
    rows = _rows(reg)
    # VER-any9: the nodes moved first (the elements kept as they are joined): it never makes an element worse than
    # the worst round it, and a re-lay rarely beats the shapes the first mesh's optimisers left (c04 on cs_00005044:
    # each re-lay's 5th percentile 0.38-0.39 against 0.47 kept; the moves 0.31 -> 0.37, under 0.4: 38 -> 7)
    moved = _move_nodes(mesh, cad, {"region": reg})
    if moved.ok:
        moved = _relay_past(cad, moved)
        why = _limited_by(moved.mesh, cad, np.asarray(moved.touched, np.int64))
        if why:
            moved.note += f"; what limits it: {why}"
        return moved
    tries, best, last = [moved.note], None, None
    # the inside alone first (its surface as it is), then the surface too, then the area grown layer by layer -
    # the best kept; grown further while the worst element leans on the kept mesh round the area
    plan = [(False, 0), (True, 0), (True, 1), (True, 2)]
    i = 0
    while i < len(plan):
        surface, more = plan[i]
        i += 1
        r = _rows(grow(mesh, Region(frozenset(rows.tolist())), more)) if more else rows
        res = _run(mesh, cad, r, target_m=None, mode="same", core_rows=r, surface=surface, optimise=True,
                   what="better shapes", asked_words="the same size, better shapes", need_better=True)
        if res.ok and (best is None or _new_worst(res) > _new_worst(best)):
            best = res
        got = _new_worst(res)
        if more and best is None and last is not None and abs(got - last) <= 1e-6:
            break                               # a wider area leaves the same worst element: a wider one yet will too
        last = got
        if not res.ok:
            tries.append(res.note)
        if i == len(plan) and more < 4 and "kept mesh" in _limited_by(mesh, cad, r):
            plan.append((True, more + 1))
    why = _limited_by(mesh, cad, rows)
    if best is not None:
        if why:
            best.note += f"; what limits it: {why}"
        return best
    return ToolResult(False, mesh, note="better shapes were not made: " + (f"{why}; " if why else "")
                      + " | ".join(t.split(" - ", 1)[-1] for t in tries[-2:]),
                      limits_before=res.limits_before, limits_after=res.limits_before, measured=res.measured)


#: VER-any8: a smoother re-lay must lower the largest size step there by at least this much (x between neighbours)
SMOOTH_GAIN = 0.02


def _smooth_sizes(mesh, cad, args) -> ToolResult:
    """VER-any8: the area re-laid with its sizes smoothed (the old sizes averaged over their neighbours, graded from the
    kept elements round it at GROWTH a layer), grown a layer at a time while that does not lower the largest size step
    there; kept only when the step falls and the mesh's worst shape holds."""
    rows = _rows(args["region"])
    core = _rows(args.get("core") or args["region"])
    hold = _hold_at(mesh, rows)
    tries: list[str] = []
    last = None
    for more in (0, 1, 2):
        r = _rows(grow(mesh, Region(frozenset(rows.tolist())), more)) if more else rows
        res = _run(mesh, cad, r, target_m=None, mode="smooth", core_rows=core, surface=True, optimise=True,
                   what="smoother sizes", asked_words="a gentler change of size through the area")
        last = res
        if not res.ok:
            tries.append(res.note.split(" - ", 1)[-1])
            continue
        jb, ja = (res.measured.get("jump") or [None, None])[:2]
        sb, sa = (res.measured.get("size_spread") or [None, None])[:2]
        holds = _new_worst(res) >= hold - SHAPE_SLACK
        # success is the sizes there changing more gently: their spread falls, or the largest step between neighbours
        if holds and sb and sa and sa <= sb * (1 - SPREAD_DROP) and (ja is None or jb is None or ja <= jb + JUMP_SLACK):
            res.status = "done"
            res.note += (f"; the size spread there {sb:.2f}x -> {sa:.2f}x (90th over 10th percentile)"
                         + (f", the largest step between neighbours {jb:.2f}x -> {ja:.2f}x" if ja and jb else ""))
            return res
        if holds and jb is not None and ja is not None and ja < jb - SMOOTH_GAIN:
            res.status = "done"
            res.note += f"; the largest size step there {jb:.2f}x -> {ja:.2f}x between neighbours"
            return res
        tries.append(f"the largest size step there stayed {ja:.2f}x (it was {jb:.2f}x)" if ja is not None and
                     jb is not None else "no smoother sizes were made")
    # VER-any9: the area's nodes moved for sizes more alike, its elements kept as they are joined
    moved = _move_nodes(mesh, cad, {"region": Region(frozenset(rows.tolist())), "sizes": True})
    if moved.ok:
        return moved
    tries.append(moved.note.split(" - ", 1)[-1])
    lb = last.limits_before if last is not None else {}
    return ToolResult(False, mesh, note="smoother sizes: refused, nothing changed - " + " | ".join(tries[-2:]),
                      limits_before=lb, limits_after=lb, measured=last.measured if last is not None else {})


def _n_through_wall(mesh, cad, args) -> ToolResult:
    n = int(args.get("n") or 3)
    # VER-mark28: measured where it was marked (the core), not across the room round it, which can reach a thicker
    # wall (a 7.1 mm wall marked read 9 mm, so 11 through it came out coarser than the mesh there)
    # VER-mark29: element layers counted on lines across the wall, read at its thin end (WALL_PCT) - the same measure
    # the AI finder flags on - not the median wall over the median edge
    area = args.get("core") or args["region"]
    p = n_through_size(mesh, area, n)
    if not p and args.get("core"):
        area = args["region"]                 # no wall at the core itself: the one across the room round it
        p = n_through_size(mesh, area, n)
    if not p:
        return ToolResult(False, mesh, note="no wall was found at the region, so no size could be set from it")
    w, h_now, size = p["wall"], p["h_now_m"], p["size_m"]
    t = w["wall_m"]
    core = _rows(area)
    said = (f"the {t * 1e3:.3g} mm thin end of the wall there has {w['layers']:.1f} elements through it (median "
            f"{w['median']:.1f}, fewest {w['lowest']:.1f}, on {w['lines']} lines across it)")
    if w["layers"] >= n - 0.25:
        return ToolResult(False, mesh, status="done", note=f"{said}; {n} asked, nothing changed",
                          measured={"wall_mm": t * 1e3, "size_mm": [h_now * 1e3, h_now * 1e3],
                                    "layers": [w["layers"], w["layers"]]})
    # THE SIZE IS SET WHERE THE COUNT IS READ (22 Dec): on every element of the lines across the wall that have too few,
    # out to the wall's other side. Set on the area marked alone it graded back to the old size part way through the
    # wall (a duct's: 5.4 of 7 there, 6.0 and 6.7 at two smaller sizes); set on all the room round it, as a second
    # try did, it made three times the elements the wall needed
    short = wall_layers(mesh, area, under=n - 0.25)
    assert short is not None, "the same lines were measured across this wall just above"
    set_at = Region(frozenset(core.tolist()) | frozenset(short["short"].tolist()))
    # VER-mark29: a small area's inside fills coarser than the size set (the plate: 1.5 mm set, 2 mm inside, 2.9 of 4
    # through), so the count is read on the area's first fill - before anything on it is mended or checked, for a fill
    # that falls short is not the one kept (22 Dec) - and short of the ask the size is set smaller by what fell short
    # (by no less than a change that counts, REACHED: 0.384 and 0.353 mm gave a heat sink the same 6.4 of 7), for as
    # long as each fill counts more than the last
    sizes, best, args = [], None, {**args, "core": set_at}
    asked = frozenset(_rows(args["region"]).tolist())
    while True:
        sizes.append(size)
        region = Region(asked | with_room(mesh, set_at, size).elements)
        made = _rebuilt(mesh, cad, _rows(region), target_m=size, mode="finer", core_rows=_rows(set_at), surface=True,
                        optimise=True)
        new = None if isinstance(made[0], str) else made[0]
        after = None if new is None else _wall_after(mesh, core, ToolResult(
            True, new[0], touched=list(range(int(new[1]["n_old_el"]), len(new[0].elements)))))
        layers = 0.0 if after is None else after["layers"]
        more = best is None or layers > best[0]
        if more:
            best = (layers, size, region, made)
        if after is None or not more or layers >= n - 0.25:
            break
        size *= max(min(layers / n, 1.0 / (1.0 + REACHED)), 0.5)
    assert best is not None, "the first fill always sets best"
    _l, size, region, made = best
    res = _remesh_size(mesh, cad, {**args, "region": region, "size_mm": size * 1e3, "made": made})
    after = _wall_after(mesh, core, res) if res.ok and res.touched else None
    if after is not None and after["layers"] <= w["layers"]:
        # (22 Dec: a size stepped back for its worst shape left 5.4 layers where there were 5.6, and was kept)
        res = ToolResult(False, mesh, limits_before=res.limits_before, limits_after=res.limits_before,
                         measured=res.measured, note=f"refused, nothing changed - what could be made there has "
                                                     f"{after['layers']:.1f} through it, no more than it had ({res.note})")
        after = None
    res.measured["wall_mm"] = t * 1e3
    res.measured["layers"] = [w["layers"], None if after is None else after["layers"]]
    res.note = (f"{n} elements through the wall asked: {said}; set "
                + " then ".join(f"{s * 1e3:.3g}" for s in sizes) + " mm"
                + (f", now {after['layers']:.1f} through it (fewest {after['lowest']:.1f})" if after else "")
                + ": " + res.note)
    return res


def n_through_size(mesh, area, n: int) -> dict | None:
    """VER-mark29: the size n_through_wall sets on an area, known before it runs (the AI loop plans its share with
    it): {"wall": wall_layers(...), "h_now_m": the median edge there, "size_m"}; None when no wall crosses it. The
    size gives n layers where the thin end has wall["layers"] at the size there (a tet's depth across a wall is not
    its edge), never coarser than the plain thickness / n."""
    w = wall_layers(mesh, area)
    if not w:
        return None
    ix = _Ix(mesh)
    h_now = float(np.median(_edge_len(ix.X, ix.C[_rows(area)])))
    return {"wall": w, "h_now_m": h_now, "size_m": min(w["wall_m"] / n, h_now * w["layers"] / n)}


def _wall_after(mesh0, core_rows: np.ndarray, res: ToolResult) -> dict | None:
    """VER-mark29: the wall measured again on the new mesh where the core was (its new elements whose middles lie
    within one old element size of the core's middles)."""
    from scipy.spatial import cKDTree
    ix0, ix1 = _Ix(mesh0), _Ix(res.mesh)
    mid0 = ix0.X[ix0.C[core_rows]].mean(axis=1)
    h0 = float(np.median(_edge_len(ix0.X, ix0.C[core_rows])))
    new = np.asarray(res.touched, np.int64)
    mid1 = ix1.X[ix1.C[new]].mean(axis=1)
    d = cKDTree(mid0).query(mid1)[0]
    sel = new[d <= h0]
    return wall_layers(res.mesh, Region(frozenset(sel.tolist()))) if len(sel) else None


# ------------------------------------------------------------------------------------------------ bands along an edge
EDGE_LONG = 3.0
EDGE_REACH_PCT = 95.0
EDGE_WHOLE_SHARE = 0.5
#: the lines across the wall the bands are sized on (wall_layers reads WALL_RAYS for one figure; bands need a few each)
EDGE_WALL_LINES = 600
#: a band counts as having its n layers at this share of n - the AI finder's own bar for "too few through a wall"
#: (volume_ai_find: under 0.95 of the count needed), so a wall the finder flags is never "already met" here
EDGE_MET = 0.95
#: ...and a second try is never finer than this share of the first's sizes
EDGE_RETRY_MIN = 0.6
#: VER-mark33: the WHOLE edge through an area is followed from the area on, piece by piece, through every joint that
#: turns by less than this (degrees): a curved rim comes back to itself, a corner of the part ends it
EDGE_TURN = 30.0


def _edge_points(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """The edge's segments as points close enough to stand for it: both ends and the quarter points."""
    return np.concatenate([a + f * (b - a) for f in (0.0, 0.25, 0.5, 0.75, 1.0)])


def edge_of(mesh, region, faces: Iterable[int] | None = None, *, whole: bool = False) -> dict | None:
    """VER-mark31: the edge of the part an area runs along: {"faces": the two CAD faces that meet there, "a", "b": its
    segments (metres; the stretch beside the area only, when "stretch"), "reach_m": how far in from it the area
    reaches, "length_m": the edge beside the area, "whole_m": the whole edge, "stretch": bool}. The edge two given
    `faces` share, else the one with the most of its length inside the area. None when the area touches no edge
    between two faces or is not EDGE_LONG times longer along it than it reaches in (a spot, not a run).
    whole (VER-mark33): the edge THROUGH the area, all of it - followed from the area on through every joint that
    turns under EDGE_TURN degrees, across CAD faces, until the part turns a corner; a spot on it is enough."""
    from scipy.spatial import cKDTree
    ix = _Ix(mesh)
    rows = _rows(region)
    if not len(rows) or not len(ix.T):
        return None
    n = len(ix.X)
    # the surface's edges between two CAD faces: a triangle edge whose two triangles carry different face tags
    e = np.concatenate([ix.T[:, [0, 1]], ix.T[:, [1, 2]], ix.T[:, [2, 0]]])
    tg = np.tile(ix.tag, 3)
    k = _key2(e[:, 0], e[:, 1], n)
    o = np.argsort(k, kind="stable")
    k, e, tg = k[o], e[o], tg[o]
    at = np.flatnonzero((k[1:] == k[:-1]) & (tg[1:] != tg[:-1]))
    if not len(at):
        return None
    a, b = e[at, 0], e[at, 1]
    t1, t2 = np.minimum(tg[at], tg[at + 1]), np.maximum(tg[at], tg[at + 1])
    seg_len = np.linalg.norm(ix.X[a] - ix.X[b], axis=1)
    want = sorted({int(f) for f in faces}) if faces is not None else []
    inside = np.ones(len(a), bool)
    if len(want) == 2:
        keep = (t1 == want[0]) & (t2 == want[1])
    else:
        on = np.zeros(n, bool)
        on[ix.C[rows].ravel()] = True
        inside = on[a] & on[b]
        if not inside.any():
            return None
        key = t1 * (int(ix.tag.max()) + 2) + t2
        u, inv = np.unique(key[inside], return_inverse=True)
        keep = key == u[int(np.argmax(np.bincount(inv, weights=seg_len[inside])))]
    if not keep.any():
        return None
    if whole:
        from meshpipeline.engines.cfd_edge_band import follow
        took = follow(ix.X, np.c_[a, b], np.flatnonzero(keep & inside), EDGE_TURN)
        _edge_within_rim(mesh, a[took], b[took])
        A, B, L = ix.X[a[took]], ix.X[b[took]], seg_len[took]
        mid = ix.X[ix.C[rows]].mean(axis=1)
        reach = float(np.percentile(cKDTree(_edge_points(A, B)).query(mid)[0], EDGE_REACH_PCT))
        return {"faces": (int(t1[keep][0]), int(t2[keep][0])), "a": A, "b": B, "reach_m": reach,
                "length_m": float(L.sum()), "whole_m": float(L.sum()), "stretch": False}
    _edge_within_rim(mesh, a[keep], b[keep])
    A, B, L = ix.X[a[keep]], ix.X[b[keep]], seg_len[keep]
    mid = ix.X[ix.C[rows]].mean(axis=1)
    reach = float(np.percentile(cKDTree(_edge_points(A, B)).query(mid)[0], EDGE_REACH_PCT))
    # the edge beside the area: the segments its elements stand nearest to, and those between them (within a
    # segment's length of one) - the area's own shadow on the edge, never the edge out to the area's depth past its
    # ends (a ball at an edge read as a run twice its width)
    M = 0.5 * (A + B)
    hit = np.unique(cKDTree(M).query(mid)[1])
    beside = cKDTree(M[hit]).query(M)[0] <= 1.01 * float(L.max())
    # (its length ALONG the edge, so an area round a whole rim reads the rim's length, not its diameter)
    if float(L[beside].sum()) < EDGE_LONG * reach:
        return None
    stretch = float(L[beside].sum()) < EDGE_WHOLE_SHARE * float(L.sum())
    if stretch:
        A, B = A[beside], B[beside]
    return {"faces": (int(t1[keep][0]), int(t2[keep][0])), "a": A, "b": B, "reach_m": reach,
            "length_m": float(L[beside].sum()), "whole_m": float(L.sum()), "stretch": stretch}


def _wall_lines(ix: _Ix, rows: np.ndarray, cap: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Lines across the wall from the surface triangles of `rows` inward (at most `cap`), those across a wall only:
    (where each starts, the wall's thickness on it, the element layers it crosses) - wall_layers' own measure, line
    by line."""
    on = np.zeros(len(ix.X), bool)
    on[ix.C[rows].ravel()] = True
    tsel = on[ix.T].all(axis=1)
    none = (np.zeros((0, 3)), np.zeros(0), np.zeros(0))
    if not tsel.any():
        return none
    fk = _key3(ix.C[:, TET_FACES].reshape(-1, 3), len(ix.X))
    o = np.argsort(fk)
    tk = _key3(ix.T, len(ix.X))
    at = o[np.clip(np.searchsorted(fk[o], tk), 0, len(fk) - 1)]
    found = fk[at] == tk
    tet = at // 4
    A, B, Cc = ix.X[ix.T[:, 0]], ix.X[ix.T[:, 1]], ix.X[ix.T[:, 2]]
    nrm = np.cross(B - A, Cc - A)
    nrm /= np.maximum(np.linalg.norm(nrm, axis=1), 1e-300)[:, None]
    inside = ix.X[ix.C[tet]].mean(axis=1) - (A + B + Cc) / 3.0
    nrm *= np.where(np.einsum("ij,ij->i", nrm, inside) < 0, -1.0, 1.0)[:, None]
    pick = np.flatnonzero(tsel & found)
    if len(pick) > cap:
        pick = pick[np.linspace(0, len(pick) - 1, cap).astype(int)]
    s = (A[pick] + B[pick] + Cc[pick]) / 3.0
    th, ly, across = through_layers(ix.X, ix.C, tet[pick], s, nrm[pick], nb=_across(ix))
    ok = across & np.isfinite(th) & np.isfinite(ly)
    return (s[ok], th[ok], ly[ok]) if ok.any() else none


def plan_edge_band(mesh, args: dict) -> dict | str:
    """VER-mark31: the bands a change along an edge would make, known before it runs (the AI loop plans its share with
    it): {"edge": edge_of(...), "bands": [(reach_m, size_m)] nearest the edge first, "core": Region (the band nearest
    the edge), "band": Region (every band), "region": Region (with the room to grade to the kept mesh), "h0_m",
    "target_m" (the finest size), "share", "layers": the elements through the wall's thin end beside the edge now (n
    asked) or None, "est_added": about how many elements it adds, "law": the size wanted at any point}; a plain
    sentence when there is nothing to make.
    args: region, faces?, size_mm? (the size at the edge, held out to reach_mm) | n? (elements through the wall,
    band by band; default 2), reach_mm? (default: as far as the area reaches in), whole_edge? (VER-mark33: the whole edge
    through the area, see edge_of)."""
    from scipy.spatial import cKDTree
    edge = edge_of(mesh, args["region"], args.get("faces"), whole=bool(args.get("whole_edge")))
    if edge is None and args.get("whole_edge"):
        return "no edge of the part runs through the area"
    if edge is None:
        return ("the area runs along no edge of the part (it must run at least "
                f"{EDGE_LONG:g} times farther along an edge than it reaches in from it)")
    ix = _Ix(mesh)
    tree = cKDTree(_edge_points(edge["a"], edge["b"]))
    d = tree.query(ix.X[ix.C].mean(axis=1))[0]
    reach = float(args["reach_mm"]) * 1e-3 if args.get("reach_mm") else float(edge["reach_m"])
    band = np.flatnonzero(d <= reach)
    if not len(band):
        return "no element lies that near the edge"
    h0 = float(np.median(_edge_len(ix.X, ix.C[band])))
    layers = None
    if args.get("size_mm"):
        bands = [(reach, float(args["size_mm"]) * 1e-3)]
    else:
        from meshpipeline.cad.fea_features import taper_bands
        n = int(args.get("n") or 2)
        s, th, ly = _wall_lines(ix, band, EDGE_WALL_LINES)
        if not len(s):
            return "no wall was found along the edge, so no size could be set from it"
        ds = tree.query(s)[0]
        layers = float(np.percentile(ly, WALL_PCT))
        bands, inner = [], 0.0
        for tb in taper_bands(ds, th, h0):
            out = min(float(tb["reach"]), reach)
            here = (ds >= inner) & (ds <= out)
            el = band[(d[band] >= inner) & (d[band] <= out)]
            if here.any() and len(el):
                # n layers where the band's thin end has `have` at the size there (a tet's depth across a wall is
                # not its edge), never coarser than the plain thickness / n - n_through_size's own law, band by band
                h_k = float(np.median(_edge_len(ix.X, ix.C[el])))
                have = float(np.percentile(ly[here], WALL_PCT))
                bands.append((out, h_k if have >= EDGE_MET * n else min(float(tb["thickness"]) / n, h_k * have / n)))
            inner = out
            if out >= reach:
                break
        if not bands:
            return "no wall was found along the edge, so no size could be set from it"
        bands[-1] = (reach, bands[-1][1])
    R, S = np.array([r for r, _ in bands]), np.array([v for _, v in bands])
    g = growth_now() - 1.0

    def law_at(f: float) -> Callable:
        """The size wanted at any point, every band at `f` times its size."""
        def law(P: np.ndarray) -> np.ndarray:
            dd = tree.query(np.asarray(P, float).reshape(-1, 3))[0]
            return (f * S[None, :] + g * np.maximum(dd[:, None] - R[None, :], 0.0)).min(axis=1)
        return law

    law = law_at(1.0)

    first = band[d[band] <= R[0]]
    core = Region(frozenset((first if len(first) else band).tolist()))
    whole = Region(frozenset(band.tolist()))
    region = with_room(mesh, whole, float(S.max()))
    # about how many elements it adds: each band element's own size against the size wanted where it is
    h_el = _edge_len(ix.X, ix.C[band]).mean(axis=1)
    want = np.minimum(law(ix.X[ix.C[band]].mean(axis=1)), h_el)
    added = int(np.sum((h_el / np.maximum(want, 1e-12)) ** 3 - 1.0))
    return {"edge": edge, "bands": bands, "core": core, "band": whole, "region": region, "h0_m": h0,
            "target_m": float(S.min()), "share": len(region.elements) / max(len(ix.C), 1), "layers": layers,
            "est_added": added, "law": law, "law_at": law_at}


def _edge_band(mesh, cad, args) -> ToolResult:
    p = args.get("plan") if isinstance(args.get("plan"), dict) else plan_edge_band(mesh, args)
    if isinstance(p, str):
        return ToolResult(False, mesh, note=f"bands along an edge: {p}; nothing changed")
    edge, bands = p["edge"], p["bands"]
    n = None if args.get("size_mm") else int(args.get("n") or 2)
    where = (f"the edge Face_{edge['faces'][0]} and Face_{edge['faces'][1]} share"
             + (f" ({edge['length_m'] * 1e3:.3g} mm of its {edge['whole_m'] * 1e3:.3g} mm)" if edge["stretch"] else ""))
    said = "; ".join(f"{_mm(v)} mm out to {_mm(r)} mm" for r, v in bands)
    asked = (f"{n} elements through the wall along {where}" if n is not None else
             f"{float(args['size_mm']):.3g} mm along {where}") + f", in {len(bands)} band(s) from the edge: {said}"
    core = _rows(p["core"])
    if n is not None and p["layers"] is not None and p["layers"] >= EDGE_MET * n and \
            max(v for _r, v in bands) >= p["h0_m"] * (1.0 - REACHED):
        return ToolResult(False, mesh, status="done",
                          note=f"bands along an edge: the wall beside the edge already has {p['layers']:.1f} "
                               f"elements through its thin end; {n} asked, nothing changed",
                          measured={"layers": [p["layers"], p["layers"]], "bands_mm": [[r * 1e3, v * 1e3]
                                                                                       for r, v in bands]})
    rows = _rows(p["region"])
    hold = _hold_at(mesh, rows, "finer")
    typed = bool(args.get("typed")) and bool(args.get("size_mm"))

    def attempt(f: float) -> ToolResult:
        """The bands made with every size at `f` times the plan's; ok only when the worst shape is held."""
        r = _run(mesh, cad, rows, target_m=f * p["target_m"], mode="finer", core_rows=core, surface=True,
                 optimise=True, what="bands along an edge", asked_words=asked, typed=typed,
                 law=p["law_at"](f) if p.get("law_at") else p["law"])
        r = _mended(mesh, cad, r, hold, rows)
        if r.ok and _new_worst(r) < hold - SHAPE_SLACK and typed:
            # the user's typed size beats our minimums (#1130, 16 Dec): built as typed, the worse worst element said
            r.note += (f"; built at the size you typed - its worst element is {_new_worst(r):.3g}, worse than the "
                       f"mesh's worst before, {hold - SHAPE_SLACK:.3g} (1 is perfect)")
            return r
        if r.ok and _new_worst(r) < hold - SHAPE_SLACK:
            return ToolResult(False, mesh, note=f"bands along an edge: refused, nothing changed - {asked}, but it "
                                                f"would leave a worse worst element ({_new_worst(r):.3g}) than the "
                                                f"mesh's worst shape, {hold - SHAPE_SLACK:.3g}",
                              limits_before=r.limits_before, limits_after=r.limits_before, measured=r.measured)
        return r

    res, f_used = attempt(1.0), 1.0
    after = _wall_after(mesh, _rows(p["band"]), res) if res.ok and res.touched and n is not None else None
    again = ""
    if n is not None and after is not None and after["layers"] < EDGE_MET * n and p.get("law_at"):
        # SHORT OF THE COUNT (a tet's depth across a wall is not its edge): once more from the mesh as it was, every
        # band finer by the share it fell short - n_through_wall's own second try - and the nearer of the two kept
        f = max(after["layers"] / n, EDGE_RETRY_MIN)
        res2 = attempt(f)
        after2 = _wall_after(mesh, _rows(p["band"]), res2) if res2.ok and res2.touched else None
        if after2 is not None and after2["layers"] > after["layers"]:
            res, after, f_used = res2, after2, f
            again = " (made a second time, every band finer by the share the first fell short)"
    if res.ok and res.touched:
        res.measured["bands_mm"] = [[r * 1e3, f_used * v * 1e3] for r, v in bands]
        if n is not None:
            res.measured["layers"] = [p["layers"], None if after is None else after["layers"]]
            if after is not None:
                res.note += (f"; the wall beside the edge now has {after['layers']:.1f} elements through its thin end "
                             f"(it had {p['layers']:.1f}; fewest {after['lowest']:.1f}){again}")
    return res


REGION_TOOLS: dict[str, dict] = {
    "remesh_size": {"run": _remesh_size,
                    "description": "Re-mesh one area at a size: finer, coarser or a size in mm; the elements outside "
                                   "it stay exactly as they were. Given no core, the area is the core and the room "
                                   "to grade to the kept size round it is added (with_room).",
                    "args": {"region": {"type": "Region"}, "size_mm": {"type": "float", "about": "the size asked"},
                             "factor": {"type": "float", "range": [0.1, 5.0], "default": 0.5,
                                        "about": "the size there times this, when no size is given"},
                             "core": {"type": "Region", "about": "where the size must be reached (default: all)"},
                             "typed": {"type": "bool", "default": False,
                                       "about": "size_mm is the user's own typed size: met as typed"}}},
    "improve_quality": {"run": _improve_quality,
                        "description": "Re-mesh one area at the size it has with better shapes (its connections "
                                       "may change); kept only when its worst element is better.",
                        "args": {"region": {"type": "Region", "default": "the worst element and two layers"}}},
    "move_nodes": {"run": _move_nodes,
                   "description": "Move one area's nodes for better shapes (or, with sizes, sizes more alike); its "
                                  "elements stay joined as they are, surface nodes slide on their CAD face, every "
                                  "other element stays exactly as it was. Kept only when the area is better.",
                   "args": {"region": {"type": "Region"},
                            "sizes": {"type": "bool", "default": False, "about": "sizes more alike, not shapes"}}},
    "smooth_sizes": {"run": _smooth_sizes,
                     "description": "Re-mesh one area with its sizes smoothed and graded from the kept mesh round it; "
                                    "kept only when its largest size step falls and the worst shape holds.",
                     "args": {"region": {"type": "Region"}, "core": {"type": "Region"}}},
    "n_through_wall": {"run": _n_through_wall,
                       "description": "Re-mesh one area so n elements span its measured wall thickness.",
                       "args": {"region": {"type": "Region"}, "n": {"type": "int", "range": [1, 12], "default": 3},
                                "core": {"type": "Region"}}},
    "edge_band": {"run": _edge_band,
                  "description": "Re-mesh an area that runs along an edge of the part in bands parallel to that "
                                 "edge: finest at the edge, growing smoothly away from it. Use it for a wall that "
                                 "thins towards an edge or any change wanted along an edge (never a row of round "
                                 "patches). The elements outside it stay exactly as they were.",
                  "args": {"region": {"type": "Region", "about": "the area along the edge"},
                           "faces": {"type": "list[int]", "about": "the two CAD faces that meet at the edge "
                                                                   "(default: found from the area)"},
                           "n": {"type": "int", "range": [1, 12], "default": 2,
                                 "about": "elements through the wall, band by band"},
                           "size_mm": {"type": "float", "about": "instead of n: the size at the edge"},
                           "reach_mm": {"type": "float", "about": "how far in from the edge the bands hold "
                                                                  "(default: as far as the area reaches)"},
                           "typed": {"type": "bool", "default": False,
                                     "about": "size_mm is the user's own typed size: met as typed"}}},
}


def bodies_of(vol, rows: np.ndarray) -> list[tuple[int, np.ndarray]]:
    """The bonded bodies an area reaches into (`vol`: every element's body), each with its rows, most elements first;
    one body, or none known: []."""
    vol = np.asarray(vol, np.int64)
    if not len(vol) or not len(rows):
        return []
    bodies, count = np.unique(vol[rows], return_counts=True)
    return [(int(b), rows[vol[rows] == b]) for b in bodies[np.argsort(-count)]] if len(bodies) > 1 else []


def together(mesh, results: list[tuple[int, ToolResult]], touched: list[int]) -> ToolResult:
    """The answer on an area of several bodies, from the answer on each."""
    each = [g for _b, g in results]
    won = [g for g in each if g.ok]
    lead = (won or each)[0]
    return ToolResult(bool(won), mesh, status="not_done" if not won else
                      "done" if len(won) == len(each) and all(g.status == "done" for g in won) else "partly",
                      touched=touched, frozen_ok=all(g.frozen_ok for g in each),
                      note="; ".join(f"body {b}: {g.note}" for b, g in results),
                      on_cad_gap_mm=max((g.on_cad_gap_mm for g in won if g.on_cad_gap_mm is not None), default=None),
                      limits_before=each[0].limits_before, limits_after=(won or each)[-1].limits_after,
                      measured=lead.measured)


def _body_by_body(mesh, cad, run: Callable, args: dict) -> ToolResult:
    """The tool on an area that reaches into several bonded bodies, one body after the other, most elements first: the
    triangles two bodies share belong to both, so each body is worked up to them and they stay as they are. A body the
    tool cannot better keeps its elements; the others keep what was won."""
    rows = _rows(args.get("region"))
    vol = getattr(mesh, "element_volume", ())
    bodies = bodies_of(vol, rows)
    if not bodies or len(mesh.element_tags) != len(vol):
        return run(mesh, cad, args)
    tags = np.asarray(mesh.element_tags, np.int64)
    core = set(_rows(args.get("core")).tolist())
    now, results, touched = mesh, [], set()
    for b, mine in bodies:
        cur = np.asarray(now.element_tags, np.int64)
        a = {**args, "region": Region(frozenset(np.flatnonzero(np.isin(cur, tags[mine])).tolist()))}
        if core:
            its = [r for r in mine.tolist() if r in core]
            if not its:
                continue
            a["core"] = Region(frozenset(np.flatnonzero(np.isin(cur, tags[its])).tolist()))
        got = run(now, cad, a)
        results.append((b, got))
        if got.ok:
            now = got.mesh
            t = np.asarray(now.element_tags, np.int64)
            touched |= set(t[np.asarray(got.touched, np.int64)].tolist())
    return together(now, results, np.flatnonzero(np.isin(np.asarray(now.element_tags), sorted(touched))).tolist())


def apply_tool(mesh, cad, name: str, args: dict) -> ToolResult:
    """Run one region tool. Never raises; never changes `mesh`."""
    try:
        spec = REGION_TOOLS.get(str(name))
        if spec is None:
            return ToolResult(False, mesh, note=f"no tool named {name!r}; tools: {', '.join(REGION_TOOLS)}")
        args = dict(args or {})
        _MOST.set(int(args.pop("most_elements")) if args.get("most_elements") else None)
        _GROWTH.set(float(args.pop("growth")) if args.get("growth") else GROWTH)
        if "region" in spec["args"] and name != "improve_quality" and not len(_rows(args.get("region"))):
            return ToolResult(False, mesh, note="the region is empty")
        with remembering():
            return _body_by_body(mesh, cad, spec["run"], args)
    except Exception as exc:  # noqa: BLE001 - one bad spot never ends a run: the mesh as it was, said
        return ToolResult(False, mesh, note=f"{name} could not run ({type(exc).__name__}: {str(exc)[:200]}); the "
                                            "mesh is as it was")


# ------------------------------------------------------------------------------------------------ writing
def write_msh(mesh, cad: Cad | None, path: str | Path | None, *, keep_model: bool = False) -> None:
    """The mesh as a gmsh .msh in a model on the CAD's entities (one volume per element volume, the boundary
    triangles on their CAD faces; 6-node triangles for a 10-node mesh), as the route's viewer reads it. `path` None: the
    model alone (with keep_model), for the caller to add its groups and write."""
    import gmsh

    from meshpipeline.engines.gmsh.abaqus_deck import GMSH_TET10_TO_SOLVER, non_tet
    if non_tet(mesh):
        _write_msh_mixed(mesh, path, keep_model=keep_model)
        return
    mine = _ensure_gmsh() and not keep_model
    ix = _Ix(mesh)
    gmsh.model.add(f"fea_region_out_{id(mesh)}")
    vols = sorted({int(v) for v in np.asarray(mesh.element_volume).tolist()})
    tags = sorted((mesh.faces or {}).keys())
    for t in tags:
        gmsh.model.addDiscreteEntity(2, int(t))
    bound = _bounding_faces(mesh, vols, tags)
    for v in vols:
        gmsh.model.addDiscreteEntity(3, v, bound[v])
    ids = np.asarray(mesh.node_ids, np.int64)
    gmsh.model.mesh.addNodes(3, vols[0], ids.tolist(), np.asarray(mesh.xyz, float).ravel().tolist())
    el = np.asarray(mesh.elements, np.int64)
    inv = np.argsort(np.asarray(GMSH_TET10_TO_SOLVER))
    et = np.asarray(mesh.element_tags, np.int64)
    for v in vols:
        m = np.asarray(mesh.element_volume) == v
        conn = el[m][:, inv] if el.shape[1] == 10 else el[m]
        gmsh.model.mesh.addElementsByType(v, 11 if el.shape[1] == 10 else 4, et[m].tolist(), conn.ravel().tolist())
    # the triangles with their midside nodes (the elements' own) when quadratic
    mid = {}
    if ix.M is not None:
        n = len(ix.X)
        for j, (a, b) in enumerate(EDGES):
            for k, mm in zip(_key2(ix.C[:, a], ix.C[:, b], n).tolist(), ix.M[:, j].tolist(), strict=True):
                mid[k] = mm
    nxt = int(et.max()) + 1 if len(et) else 1
    for t in tags:
        tri = ix.row[np.asarray(mesh.faces[t], np.int64)[:, :3]]
        if ix.M is not None:
            n = len(ix.X)
            ms = [[mid.get(int(_key2(a, b, n)), -1) for a, b in ((r[0], r[1]), (r[1], r[2]), (r[2], r[0]))]
                  for r in tri.tolist()]
            if bare := [k for k, m in enumerate(ms) if -1 in m]:
                x, y, z = np.asarray(mesh.xyz, float)[tri[bare[0]]].mean(axis=0).tolist()
                raise ValueError(f"{len(bare)} surface triangles of F{t} stand on no element, the first at "
                                 f"({x:.6g}, {y:.6g}, {z:.6g}) in the mesh file's own unit")
            conn = np.concatenate([tri, np.asarray(ms, np.int64).reshape(-1, 3)], axis=1)
            etype = 9
        else:
            conn, etype = tri, 2
        gmsh.model.mesh.addElementsByType(int(t), etype, list(range(nxt, nxt + len(conn))),
                                          ids[conn].ravel().tolist())
        nxt += len(conn)
    gmsh.model.addPhysicalGroup(3, vols, name="solid")
    gmsh.model.addPhysicalGroup(2, [int(t) for t in tags], name="free")
    if path is not None:
        gmsh.write(str(path))
    if not keep_model:
        gmsh.model.remove()
    if mine:
        gmsh.finalize()


def _bounding_faces(mesh, vols: list[int], tags: list[int]) -> dict[int, list[int]]:
    """Each solid's bounding faces: the faces whose triangles lie on its own elements' nodes (a face two solids
    share bounds both). One solid is bounded by every face. Without this a written assembly's faces belonged to no
    solid, so a mesh read back (from_gmsh) had no face sets at all."""
    if len(vols) == 1:
        return {vols[0]: [int(t) for t in tags]}
    el = np.asarray(mesh.elements, np.int64)
    vol = np.asarray(mesh.element_volume)
    big = int(np.asarray(mesh.node_ids, np.int64).max()) + 1
    out: dict[int, list[int]] = {}
    for v in vols:
        has = np.zeros(big, dtype=bool)
        c = el[vol == v]
        has[c[c > 0]] = True
        out[v] = [int(t) for t in tags
                  if len(mesh.faces[t]) and has[np.asarray(mesh.faces[t], np.int64)[:, :3]].all(axis=1).mean() > 0.5]
    return out


def _write_msh_mixed(mesh, path: str | Path | None, *, keep_model: bool = False) -> None:
    """write_msh for a mesh holding hexahedra, prisms or pyramids (abaqus_deck.SolidMesh.element_nodes): every kind
    as gmsh's own element type in gmsh's node order, and the boundary triangles and quadrilaterals on their CAD faces
    (6-node triangles and 8-node quadrilaterals, on the elements' own midside nodes, for a quadratic mesh)."""
    import gmsh

    from meshpipeline.engines.gmsh.abaqus_deck import EDGES as KIND_EDGES
    from meshpipeline.engines.gmsh.abaqus_deck import KINDS
    _ensure_gmsh()
    gmsh.model.add(f"fea_region_out_{id(mesh)}")
    vol = np.asarray(mesh.element_volume)
    vols = sorted({int(v) for v in vol.tolist()})
    tags = sorted((mesh.faces or {}).keys())
    for t in tags:
        gmsh.model.addDiscreteEntity(2, int(t))
    bound = _bounding_faces(mesh, vols, tags)
    for v in vols:
        gmsh.model.addDiscreteEntity(3, v, bound[v])
    ids = np.asarray(mesh.node_ids, np.int64)
    gmsh.model.mesh.addNodes(3, vols[0], ids.tolist(), np.asarray(mesh.xyz, float).ravel().tolist())
    el = np.asarray(mesh.elements, np.int64)
    en = np.asarray(mesh.element_nodes, np.int64)
    et = np.asarray(mesh.element_tags, np.int64)
    if len(et) != len(el):
        et = np.arange(1, len(el) + 1, dtype=np.int64)
    for v in vols:
        for n, kind in KINDS.items():
            m = (vol == v) & (en == n)
            if m.any():
                conn = el[m][:, :n][:, np.argsort(np.asarray(kind.gmsh_to_solver))]
                gmsh.model.mesh.addElementsByType(v, kind.gmsh, et[m].tolist(), conn.ravel().tolist())
    # the faces' midside nodes are the elements' own: edge (sorted corner pair) -> its midside node
    quadratic = any(KINDS[n].quadratic for n in np.unique(en).tolist())
    keys = mids = None
    big = int(ids.max()) + 1
    if quadratic:
        a, b, mm = [], [], []
        for n, kind in KINDS.items():
            rows = el[en == n]
            if kind.quadratic and len(rows):
                for j, (p, q) in enumerate(KIND_EDGES[kind.family]):
                    a.append(rows[:, p])
                    b.append(rows[:, q])
                    mm.append(rows[:, kind.corners + j])
        k = _key2(np.concatenate(a), np.concatenate(b), big)
        keys, first = np.unique(k, return_index=True)
        mids = np.concatenate(mm)[first]
    nxt = int(et.max()) + 1 if len(et) else 1
    for t in tags:
        r = np.asarray(mesh.faces[t], np.int64)
        r = r.reshape(len(r), -1)
        if r.shape[1] < 4:
            r = np.pad(r, ((0, 0), (0, 4 - r.shape[1])))
        is_quad = r[:, 3] != 0
        for quad, nc in ((False, 3), (True, 4)):
            rows = r[is_quad == quad][:, :nc]
            if not len(rows):
                continue
            if keys is not None and mids is not None:          # (both set exactly when quadratic)
                ms = np.stack([mids[np.searchsorted(keys, _key2(rows[:, i], rows[:, (i + 1) % nc], big))]
                               for i in range(nc)], axis=1)
                conn, etype = np.concatenate([rows, ms], axis=1), (16 if quad else 9)
            else:
                conn, etype = rows, (3 if quad else 2)
            gmsh.model.mesh.addElementsByType(int(t), etype, list(range(nxt, nxt + len(conn))), conn.ravel().tolist())
            nxt += len(conn)
    gmsh.model.addPhysicalGroup(3, vols, name="solid")
    gmsh.model.addPhysicalGroup(2, [int(t) for t in tags], name="free")
    if path is not None:
        gmsh.write(str(path))
    if not keep_model:
        gmsh.model.remove()


__all__ = ["region_asks", "region_cap", "region_fits", "WALL_PCT", "Cad", "REGION_TOOLS", "Region", "ToolResult", "apply_tool", "grow", "load_run", "n_through_size",
           "edge_of", "plan_edge_band", "region_from_ball", "region_from_box", "region_from_faces", "through_layers", "wall_layers",
           "with_room", "worst_cluster", "write_msh"]


if __name__ == "__main__" and len(sys.argv) == 4 and sys.argv[1] == "fill":
    sys.exit(_fill_main(sys.argv[2], sys.argv[3]))
